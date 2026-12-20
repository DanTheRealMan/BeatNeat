"""0.7.99 (unreleased): the duplicates' user-data audit and restore without the repeated work.

Example: ``library.duplicates.user_data.audit`` over 29,342 journaled removals with
a 1 GB backup on a hard disk took ~25 minutes, ``.restore.preview`` 22, and ``.restore.execute``
re-planned for as long before writing. Now a backup is read once per identity, the retained
copies' Plex data is read by the backup's rating keys (confirmed by path), the network-share reads
run in parallel and are cached, and the execute reuses the preview's plan when nothing it depends
on changed, still checking each target first. Synthetic backups and the in-process fake Plex of
the 0.7.98 tests only (``scripts/benchmark_user_data_restore.py`` measures the timings).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library
from tests.unit.automation.test_v0798a_user_data_restore import _backup, _past_removal

from beatneat.application import plex_backup_user_data
from beatneat.application.plex_backup_user_data import (
    clear_backup_cache,
    read_backup_user_data_cached,
)
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.automation.duplicate_user_data_operations import clear_user_data_caches


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    clear_backup_cache()
    clear_user_data_caches()
    yield from make_library(tmp_path, monkeypatch)
    clear_backup_cache()


def _invoke(library: _Library, operation: str, **arguments: Any) -> dict[str, Any]:
    return library.service.invoke(operation, arguments)


def test_a_backup_is_read_once_per_identity(
    library: _Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    reads: list[int] = []
    real = plex_backup_user_data.read_backup_user_data

    def counting(*arguments: Any, **options: Any) -> Any:
        reads.append(1)
        return real(*arguments, **options)

    monkeypatch.setattr(plex_backup_user_data, "read_backup_user_data", counting)

    first = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))
    second = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))
    preview = _invoke(
        library, "library.duplicates.user_data.restore.preview", backup_path=str(backup)
    )

    assert len(reads) == 1
    assert first["backup"]["cached"] is False and second["backup"]["cached"] is True
    assert first["counts"] == second["counts"] and preview["target_count"] == 1
    assert set(first["timings"]) >= {"removals", "retained_copies", "backup_read", "live_plex"}
    # A changed backup (another modification time) is read again.
    stat = backup.stat()
    os.utime(backup, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
    _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))
    assert len(reads) == 2
    # Off: every call reads it.
    library.service.update_settings({"duplicate_user_data_backup_cache": "off"})
    _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))
    assert len(reads) == 3


def test_the_cache_serves_fewer_files_and_never_another_mapping(tmp_path: Path) -> None:
    from tests.unit.automation.test_v0798a_user_data_restore import plex_backup

    clear_backup_cache()
    backup = plex_backup(
        tmp_path / "library.db-2026-10-28",
        [
            {
                "id": 1,
                "guid": "local://1",
                "file": "/music/A.mp3",
                "settings": {1: {"view_count": 2}},
            },
            {
                "id": 2,
                "guid": "local://2",
                "file": "/music/B.mp3",
                "settings": {1: {"view_count": 5}},
            },
        ],
    )
    mapper = PlexPathMapper(str(tmp_path / "Music"), "/music")
    both = [str(tmp_path / "Music" / "A.mp3"), str(tmp_path / "Music" / "B.mp3")]
    full = read_backup_user_data_cached(backup, both, to_windows=mapper.to_windows, mapping="m")
    part = read_backup_user_data_cached(backup, both[:1], to_windows=mapper.to_windows, mapping="m")
    other = read_backup_user_data_cached(
        backup, both[:1], to_windows=mapper.to_windows, mapping="x"
    )

    assert full.facts["cached"] is False and len(full.user_data) == 2
    assert part.facts["cached"] is True and len(part.user_data) == 1
    assert other.facts["cached"] is False
    clear_backup_cache()


def test_the_retained_copy_is_read_by_the_backups_key_without_a_path_lookup(
    library: _Library, tmp_path: Path
) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    library.plex.requests.clear()

    audit = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))
    path_lookups = [r for r in library.plex.requests if r[1].startswith("/library/sections/")]

    assert audit["plex"]["read_by_backup_key"] == 1
    assert audit["plex"]["looked_up_by_path"] == 0
    assert audit["counts"]["restorable"] == 1
    assert path_lookups == []
    # Under paths, the 0.7.98 path lookup.
    library.service.update_settings({"duplicate_user_data_live_lookup": "paths"})
    again = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))
    assert again["plex"]["read_by_backup_key"] == 0 and again["plex"]["looked_up_by_path"] == 1
    assert again["counts"] == audit["counts"]


def test_a_backup_key_that_names_another_file_now_falls_back_to_the_path(
    library: _Library, tmp_path: Path
) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    # Plex re-added the retained copy as item 555; the backup's key 101 is another file now.
    library.plex.tracks["555"] = library.plex.tracks.pop("101")
    library.plex.add_track("101", "/music/Elsewhere/Other.mp3")

    audit = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))

    assert audit["plex"]["read_by_backup_key"] == 0
    assert audit["plex"]["looked_up_by_path"] == 1
    (item,) = audit["items"]
    assert item["status"] == "restorable"
    assert item["plex_plan"]["target_rating_key"] == "555"


def test_the_execute_reuses_the_preview_and_still_checks_each_target(
    library: _Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    operations_module = __import__(
        "beatneat.automation.duplicate_user_data_operations", fromlist=["x"]
    )
    plans: list[int] = []
    real = operations_module.DuplicateUserDataOperations._retro_plan

    def counting(self: Any, **options: Any) -> Any:
        plans.append(1)
        return real(self, **options)

    monkeypatch.setattr(operations_module.DuplicateUserDataOperations, "_retro_plan", counting)

    preview = _invoke(
        library, "library.duplicates.user_data.restore.preview", backup_path=str(backup)
    )
    # A listener plays the retained copy between the preview and the execute.
    library.plex.set_user("101", viewCount=1)
    skipped = _invoke(
        library,
        "library.duplicates.user_data.restore.execute",
        backup_path=str(backup),
        confirmation_id=preview["confirmation_id"],
    )
    assert skipped["reused_plan"] is True and len(plans) == 1
    assert skipped["status"] == "failed" and skipped["counts"] == {"SKIPPED": 1}
    assert skipped["items"][0]["reason"] == "target_changed_since_preview"
    assert library.plex.user["101"].get("userRating") is None  # nothing was written

    library.plex.set_user("101", viewCount=0)
    library.plex.user["101"].pop("viewCount", None)
    fresh = _invoke(
        library, "library.duplicates.user_data.restore.preview", backup_path=str(backup)
    )
    done = _invoke(
        library,
        "library.duplicates.user_data.restore.execute",
        backup_path=str(backup),
        confirmation_id=fresh["confirmation_id"],
    )
    assert done["reused_plan"] is True and done["status"] == "completed", done
    assert library.plex.user["101"]["userRating"] == 8.0
    assert len(plans) == 2  # the two previews; neither execute planned again

    # replan: the execute plans again (0.7.98).
    library.service.update_settings({"duplicate_user_data_restore_plan": "replan"})
    undo = _invoke(
        library, "library.duplicates.user_data.restore.undo", operation_id=done["run_id"]
    )
    assert undo["status"] in {"completed", "partial"}
    again = _invoke(
        library, "library.duplicates.user_data.restore.preview", backup_path=str(backup)
    )
    replanned = _invoke(
        library,
        "library.duplicates.user_data.restore.execute",
        backup_path=str(backup),
        confirmation_id=again["confirmation_id"],
    )
    assert replanned["reused_plan"] is False and len(plans) == 4


def test_a_journal_change_after_the_preview_replans(library: _Library, tmp_path: Path) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    preview = _invoke(
        library, "library.duplicates.user_data.restore.preview", backup_path=str(backup)
    )
    # A carry journaled since the preview (here: the same restore done twice) changes the
    # carry journal's high-water mark; the second execute must plan again.
    first = _invoke(
        library,
        "library.duplicates.user_data.restore.execute",
        backup_path=str(backup),
        confirmation_id=preview["confirmation_id"],
    )
    assert first["reused_plan"] is True
    with pytest.raises(ValueError):
        _invoke(
            library,
            "library.duplicates.user_data.restore.execute",
            backup_path=str(backup),
            confirmation_id=preview["confirmation_id"],
        )


def test_one_reader_or_many_give_the_same_audit(library: _Library, tmp_path: Path) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    library.service.update_settings({"duplicate_user_data_read_workers": 1})
    serial = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))
    clear_user_data_caches()
    library.service.update_settings({"duplicate_user_data_read_workers": 16})
    parallel = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))

    assert serial["counts"] == parallel["counts"]
    assert [item["frames_source"] for item in serial["items"]] == [
        item["frames_source"] for item in parallel["items"]
    ]
