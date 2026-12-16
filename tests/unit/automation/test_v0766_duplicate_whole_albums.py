"""0.7.66: duplicate copies keep whole albums together.

The duplicate-albums rule: a singular track with better characteristics than the same track
in a whole album is kept beside it; of two (or more) entire albums, the album with the best
characteristics is kept. Example (an audit of 15,079 removed copies): 2,264 removals
broke 260 whole albums; per-track picks split "Rush - A Farewell To Kings" between Shared
Archive\\Rush and Main Library\\My Music\\Rush (tracks 1, 2, 3, 5 and 6 from one copy, track 4
from the other).

Synthetic libraries of real MPEG Layer III frames: rule 1 (a better loose copy is kept too, worse
and several loose copies), rule 2 (a full duplicate album removed whole and executed, partial
overlap kept, mixed per-track quality never split), the all-or-nothing selection (extension,
album_split_selection, album_removal_blocked), same-folder copies, the sync-backup rank, the
setting off (the 0.7.63 per-track rule) and the read-only audit of the albums past removals
broke. Synthetic fixtures only.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _audit,
    _copies,
    _fingerprint,
    _network,
    _scan,
    library,
)

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.duplicate_audit_memory import forget_audit_pages
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

TITLES = (
    "A Farewell to Kings",
    "Xanadu",
    "Closer to the Heart",
    "Cinderella Man",
    "Madrigal",
    "Cygnus X-1",
)


def _track(
    path: Path,
    *,
    title: str,
    number: int | None,
    total: int | None = 6,
    kbps: int = 128,
    album: str = "A Farewell To Kings",
    artist: str = "Rush",
    album_artist: str | None = "Rush",
    frames: int | None = None,
    marker: bytes | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=[album]))
    if album_artist:
        tags.add(TPE2(encoding=3, text=[album_artist]))
    if number is not None:
        tags.add(TRCK(encoding=3, text=[f"{number}/{total}" if total else str(number)]))
    tags.save(path, v2_version=3)
    index = TITLES.index(title) + 1 if title in TITLES else 9
    audio = bytearray(mpeg_frames(layer=3, frames=frames or 300 + 20 * index, kbps=kbps))
    tag = marker or f"T{index:02d}".encode()
    audio[200 : 200 + len(tag)] = tag
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


def _album(
    folder: Path,
    kbps: int | Sequence[int] = 128,
    *,
    numbers: Sequence[int] = range(1, 7),
    total: int = 6,
) -> list[Path]:
    rates = [kbps] * 6 if isinstance(kbps, int) else list(kbps)
    return [
        _track(
            folder / f"{number:02d} {TITLES[number - 1]}.mp3",
            title=TITLES[number - 1],
            number=number,
            total=total,
            kbps=rates[number - 1],
        )
        for number in numbers
    ]


def _prove(service: AutomationService, *copies: Sequence[Path]) -> None:
    """The same stored fingerprint for each position's copies (different bit rates)."""

    for position, paths in enumerate(zip(*copies, strict=False)):
        _fingerprint(service, list(paths), f"{position:x}" * 64)


def _group(items: list[dict[str, Any]], path: Path) -> dict[str, Any]:
    return next(
        item for item in items if str(path) in [member["path"] for member in item["members"]]
    )


def _member(group: dict[str, Any], path: Path) -> dict[str, Any]:
    return next(member for member in group["members"] if member["path"] == str(path))


# -- rule 1: a copy in a whole album and loose copies ------------------------------------------


def test_a_better_loose_copy_is_kept_together_with_the_album_copy(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    album = _album(music / "Main Library" / "Rush" / "A Farewell To Kings", 128)
    loose = _track(music / "Assorted" / "Rush - Xanadu.mp3", title="Xanadu", number=None, kbps=320)
    _scan(service, music)
    _prove(service, [album[1]], [loose])

    group = _group(_copies(_audit(service)), loose)

    assert group["album_rule"] == "whole_album"
    assert set(group["kept_paths"]) == {str(album[1]), str(loose)}
    assert group["kept_path"] == str(loose) and group["remove_paths"] == []
    assert not group["removable"] and group["not_removable"] == ["album_and_loose_kept"]
    copy = _member(group, album[1])
    assert copy["album_role"] == "album_copy" and copy["album_decision"] == "album_kept"
    unit = copy["album_unit"]
    assert unit["whole"] is True and unit["track_count"] == 6
    assert unit["folder"] == str(album[1].parent) and unit["album"] == "A Farewell To Kings"
    assert unit["discs"] == [{"disc": 1, "tracks": 6}]
    assert unit["position"] == {"disc": 1, "track": 2}
    assert "never removed for a loose copy" in copy["kept_because"]
    better = _member(group, loose)
    assert better["album_role"] == "loose_copy" and better["album_decision"] == "loose_kept_too"
    assert "both are kept" in better["kept_because"]
    assert "A loose copy has better audio" in group["kept_because"]
    (decision,) = group["album_units"]
    assert decision["decision"] == "kept_only" and decision["unit_id"] == unit["unit_id"]

    # Off: the 0.7.63 per-track rule removes the album's copy for the better loose one.
    service.update_settings({"duplicate_copies_keep_whole_albums": False})
    old = _group(_copies(_audit(service)), loose)
    assert old["remove_paths"] == [str(album[1])] and old["removable"]
    assert old["album_rule"] is None and old["members"][0]["album_role"] is None


def test_worse_and_several_loose_copies_are_removed_for_the_kept_copies(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    album = _album(music / "Main Library" / "Rush" / "A Farewell To Kings", 192)
    better = _track(music / "Assorted" / "Rush - Xanadu.mp3", title="Xanadu", number=None, kbps=320)
    worse = _track(
        music / "Device Copies" / "iPod-1" / "Xanadu.mp3", title="Xanadu", number=None, kbps=128
    )
    _scan(service, music)
    _prove(service, [album[1]], [better], [worse])

    group = _group(_copies(_audit(service)), worse)
    assert set(group["kept_paths"]) == {str(album[1]), str(better)}
    assert group["remove_paths"] == [str(worse)] and group["removable"]
    removed = _member(group, worse)
    assert removed["album_decision"] == "loose_removed"
    assert removed["successor_path"] == str(better)
    assert "ranks below the copy kept in the whole album" in removed["removed_because"]

    # Only a worse loose copy: the album's copy is the one it is removed for.
    service.update_settings({"duplicate_copies_carry_metadata": False})
    _network(monkeypatch)
    paths = [album[1], better, worse]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    (planned,) = plan["groups"]
    assert planned["remove_paths"] == [str(worse)] and plan["files_removed"] == 1
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )
    assert result["status"] == "completed", result
    (outcome,) = result["groups"]
    assert set(outcome["kept_paths"]) == {str(album[1]), str(better)}
    (entry,) = outcome["removed"]
    assert entry["successor_path"] == str(better)
    details = (
        DuplicateRecoveryEventStore(service.session_factory)
        .load_operation(str(entry["operation_id"]))[-1]
        .payload["details"]
    )
    assert isinstance(details, dict)
    assert details["duplicate_kept_path"] == str(better)
    assert details["duplicate_album_decision"] == "loose_removed"
    assert details["duplicate_album_rule"] == "whole_album"
    assert album[1].is_file() and better.is_file() and not worse.exists()


# -- rule 2: two or more whole albums -----------------------------------------------------------


def _rush(music: Path) -> tuple[list[Path], list[Path]]:
    """The case: per track, the Shared Archive copy wins tracks 1, 2, 3, 5 and 6
    (320 kbps) and Main Library's copy track 4 (320 kbps)."""

    filed = _album(
        music / "Main Library" / "My Music" / "Rush" / "A Farewell To Kings",
        [128, 128, 128, 320, 128, 128],
    )
    archive = _album(
        music / "Shared Archive" / "Rush" / "A Farewell To Kings", [320, 320, 320, 128, 320, 320]
    )
    return filed, archive


def test_mixed_track_quality_never_splits_the_albums_the_best_album_is_kept_whole(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    filed, archive = _rush(music)
    _scan(service, music)
    _prove(service, filed, archive)

    groups = [_group(_copies(_audit(service)), path) for path in filed]

    for group, kept, removed in zip(groups, archive, filed, strict=True):
        assert group["album_rule"] == "album_vs_album"
        assert group["kept_paths"] == [str(kept)] and group["remove_paths"] == [str(removed)]
        assert group["removable"], group["not_removable"]
        decisions = {unit["folder"]: unit for unit in group["album_units"]}
        assert decisions[str(archive[0].parent)]["decision"] == "kept_best"
        lost = decisions[str(filed[0].parent)]
        assert lost["decision"] == "removed_whole"
        assert lost["decided_by"] == "bitrate" and lost["beaten_by_folder"] == str(
            archive[0].parent
        )
        assert lost["characteristics"]["mean_bitrate_kbps"] == 160.0
        assert "removed whole" in _member(group, removed)["removed_because"]
    assert len({group["album_cluster_id"] for group in groups}) == 1
    # Track 4's copy in Main Library is better on its own, and still goes with its album.
    fourth = _member(groups[3], filed[3])
    assert fourth["rank"] == 1 and fourth["decided_by"] == "album"

    # Off: the 0.7.63 per-track rule splits both albums, as in the example.
    service.update_settings({"duplicate_copies_keep_whole_albums": False})
    old = [_group(_copies(_audit(service)), path) for path in filed]
    assert [group["kept_path"] for group in old] == [
        str(archive[0]),
        str(archive[1]),
        str(archive[2]),
        str(filed[3]),
        str(archive[4]),
        str(archive[5]),
    ]


def test_a_full_duplicate_album_is_removed_whole_and_restored(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed = _album(music / "Main Library" / "My Music" / "Rush" / "A Farewell To Kings")
    archive = music / "Shared Archive" / "Rush" / "A Farewell To Kings"
    archive.mkdir(parents=True)
    copies = [Path(shutil.copy2(path, archive / path.name)) for path in filed]
    _scan(service, music)
    _network(monkeypatch)

    groups = [_group(_copies(_audit(service)), path) for path in filed]
    assert {group["proof_kind"] for group in groups} == {"identical_file"}
    assert all(group["remove_paths"] == [str(copies[i])] for i, group in enumerate(groups))
    lost = next(unit for unit in groups[0]["album_units"] if unit["folder"] == str(archive))
    assert lost["decision"] == "removed_whole" and lost["decided_by"] == "location"

    paths = [*filed, *copies]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    assert plan["group_count"] == 6 and plan["files_removed"] == 6
    assert all(group["album_rule"] == "album_vs_album" for group in plan["groups"])
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )

    assert result["status"] == "completed" and result["files_removed"] == 6
    assert all(path.is_file() for path in filed) and not any(p.exists() for p in copies)
    by_path = {entry["path"]: entry for outcome in result["groups"] for entry in outcome["removed"]}
    for kept, removed in zip(filed, copies, strict=True):
        assert by_path[str(removed)]["successor_path"] == str(kept)

    restored = service.restore_duplicate_copies(str(result["run_id"]))
    assert restored["restored_count"] == 6 and all(path.is_file() for path in copies)


def test_albums_that_only_partly_overlap_are_both_kept_whole(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    # The standard edition (4 tracks, 320 kbps) is better than the deluxe one (6 tracks, 128).
    standard = _album(
        music / "Shared Archive" / "Rush" / "A Farewell To Kings", 320, numbers=range(1, 5), total=4
    )
    deluxe = _album(music / "Main Library" / "Rush" / "A Farewell To Kings (Deluxe)", 128)
    _scan(service, music)
    _prove(service, standard, deluxe[:4])

    groups = [_group(_copies(_audit(service)), path) for path in standard]

    for group in groups:
        assert group["remove_paths"] == [] and not group["removable"]
        assert group["not_removable"] == ["album_overlap_kept"]
        decisions = {unit["folder"]: unit for unit in group["album_units"]}
        overlap = decisions[str(deluxe[0].parent)]
        assert overlap["decision"] == "overlap_kept"
        assert overlap["detail"]["positions_without_proven_copy"] == [[1, 5], [1, 6]]
        assert "only partly overlap" in group["kept_because"]

    service.update_settings({"duplicate_copies_keep_whole_albums": False})
    old = [_group(_copies(_audit(service)), path) for path in standard]
    assert [group["remove_paths"] for group in old] == [[str(path)] for path in deluxe[:4]]


# -- all or nothing ----------------------------------------------------------------------------


def test_a_selection_takes_the_losing_albums_other_groups_or_is_refused(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    service.update_settings({"duplicate_copies_carry_metadata": False})
    filed = _album(music / "Main Library" / "My Music" / "Rush" / "A Farewell To Kings")
    archive = music / "Shared Archive" / "Rush" / "A Farewell To Kings"
    archive.mkdir(parents=True)
    copies = [Path(shutil.copy2(path, archive / path.name)) for path in filed]
    _scan(service, music)
    _network(monkeypatch)
    groups = [_group(_copies(_audit(service)), path) for path in filed]
    paths = [*filed, *copies]

    # group_ids naming two of the album's six groups take the other four (within the paths).
    extended = service.preview_duplicate_copies_removal(
        paths=paths, group_ids=[groups[0]["group_id"], groups[1]["group_id"]]
    )
    assert extended["group_count"] == 6 and extended["files_removed"] == 6
    assert extended["not_selected"] == []
    assert (
        sorted(group["album_extended"] for group in extended["groups"]) == [False] * 2 + [True] * 4
    )

    # The paths of three tracks only: the losing album would be split; it is refused.
    partial = service.preview_duplicate_copies_removal(paths=[*filed[:3], *copies[:3]])
    assert partial["group_count"] == 0 and partial["confirmation_id"] is None
    assert partial["refused_by_reason"] == {"album_split_selection": 3}

    # One file of the losing album changed since the scan: every group of it is refused.
    stat = copies[4].stat()
    os.utime(copies[4], ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    blocked = service.preview_duplicate_copies_removal(paths=paths)
    assert blocked["group_count"] == 0
    assert blocked["refused_by_reason"] == {"album_removal_blocked": 5, "changed_since_scan": 1}
    refusal = next(
        group
        for group in blocked["refused"]
        if group["refused"][0]["code"] == "album_removal_blocked"
    )
    assert refusal["refusal_detail"]["album"]["folder"] == str(archive)


def test_a_second_copy_in_the_album_folder_is_removed_and_the_album_stays_whole(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    album = _album(music / "Main Library" / "Rush" / "A Farewell To Kings")
    copy = Path(shutil.copy2(album[2], album[2].with_name("03 Closer to the Heart-Copy(1).mp3")))
    _scan(service, music)

    group = _group(_copies(_audit(service)), copy)

    assert group["album_rule"] == "whole_album" and group["removable"]
    assert group["kept_paths"] == [str(album[2])] and group["remove_paths"] == [str(copy)]
    removed = _member(group, copy)
    assert removed["album_decision"] == "album_copy_removed"
    assert removed["album_unit"]["files"] == 7 and removed["album_unit"]["track_count"] == 6
    assert "second copy" in removed["removed_because"]


# -- the sync-backup folder rank -----------------------------------------------------------------


def test_a_copy_in_a_sync_tools_version_folder_ranks_last(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    saved = _track(
        music / "Main Library" / "_gsdata_" / "_saved_" / "Rush" / "Xanadu.mp3",
        title="Xanadu",
        number=None,
    )
    other = music / "Main Library" / "Misc" / "Collection" / "Xanadu.mp3"
    other.parent.mkdir(parents=True)
    shutil.copy2(saved, other)
    _scan(service, music)

    (group,) = _copies(_audit(service))
    assert group["kept_path"] == str(other)
    assert _member(group, saved)["folder_fit"] == "sync_backup_folder"
    assert "sync tool's version or backup folder (_gsdata_)" in group["kept_because"]

    service.update_settings({"duplicate_copies_rank_sync_backups_last": False})
    (old,) = _copies(_audit(service))
    assert old["kept_path"] == str(saved) and _member(old, saved)["folder_fit"] == "artist"
    assert old["members"][0]["decided_by"] == "folder_fit"


# -- the albums past removals broke --------------------------------------------------------------


def test_the_audit_lists_the_albums_past_per_track_removals_broke(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    service.update_settings(
        {"duplicate_copies_keep_whole_albums": False, "duplicate_copies_carry_metadata": False}
    )
    filed, archive = _rush(music)
    _scan(service, music)
    _prove(service, filed, archive)
    _network(monkeypatch)
    # A per-track run of 0.7.65: the Rush albums are split.
    paths = [*filed, *archive]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    run = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )
    assert run["files_removed"] == 6

    service.update_settings({"duplicate_copies_keep_whole_albums": True})
    audit = service.audit_duplicate_album_breaks()

    assert audit["read_only"] is True and audit["summary"]["albums_broken"] == 2
    assert audit["summary"]["removals_breaking"] == 6
    assert audit["summary"]["by_kept_kind"]["album_same"] == 6
    assert audit["summary"]["albums_still_broken"] == 2
    by_folder = {item["folder"]: item for item in audit["items"]}
    lost_archive = by_folder[str(archive[0].parent)]
    assert lost_archive["status"] == "broken" and lost_archive["whole"] is True
    # Track 4 left the Shared Archive copy, tracks 1, 2, 3, 5 and 6 left Main Library's.
    assert [entry["position"]["track"] for entry in lost_archive["removals"]] == [4]
    lost_organized = by_folder[str(filed[0].parent)]
    assert [entry["position"]["track"] for entry in lost_organized["removals"]] == [1, 2, 3, 5, 6]
    assert lost_organized["positions_missing_now"] == [[1, 1], [1, 2], [1, 3], [1, 5], [1, 6]]
    entry = by_folder[str(filed[0].parent)]["removals"][0]
    assert entry["run_id"] == run["run_id"] and entry["restorable"] is True
    assert entry["restore"] == {
        "operation": "duplicates.restore",
        "operation_id": entry["operation_id"],
    }
    assert entry["kept_kind"] == "album_same" and entry["kept_album"]["whole"] is True
    assert audit["next_action"] == "duplicates.restore"

    # Restored: whole again.
    service.restore_duplicate_copies(str(run["run_id"]))
    again = service.audit_duplicate_album_breaks(run_ids=[str(run["run_id"])])
    assert again["summary"]["albums_whole_again"] == 2
    assert all(
        entry["restored"] and entry["present_now"] and not entry["restorable"]
        for item in again["items"]
        for entry in item["removals"]
    )
    assert again["next_action"] is None
    report = service.audit_duplicate_album_breaks(report=True)
    lines = [
        json.loads(line)
        for line in Path(report["report"]["path"]).read_text(encoding="utf-8").splitlines()
    ]
    assert [line["kind"] for line in lines] == ["header", "album", "album", "summary"]
    with pytest.raises(ValueError, match="32-hex"):
        service.audit_duplicate_album_breaks(run_ids=["nope"])


def test_the_audit_names_a_whole_album_lost_to_a_better_loose_copy(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    service.update_settings(
        {"duplicate_copies_keep_whole_albums": False, "duplicate_copies_carry_metadata": False}
    )
    album = _album(music / "Main Library" / "Rush" / "A Farewell To Kings", 128)
    loose = _track(music / "Assorted" / "Rush - Xanadu.mp3", title="Xanadu", number=None, kbps=320)
    _scan(service, music)
    _prove(service, [album[1]], [loose])
    _network(monkeypatch)
    plan = service.preview_duplicate_copies_removal(paths=[album[1], loose])
    service.execute_duplicate_copies_removal(
        paths=[album[1], loose], confirmation_id=str(plan["confirmation_id"])
    )

    (item,) = service.invoke("library.duplicates.albums.audit", {})["items"]

    assert item["folder"] == str(album[0].parent) and item["positions_broken"] == [[1, 2]]
    (entry,) = item["removals"]
    assert entry["path"] == str(album[1]) and entry["kept_path"] == str(loose)
    assert entry["kept_kind"] == "loose" and entry["kept_album"] is None


@pytest.mark.allow_loopback
def test_every_interface_reaches_the_broken_albums_audit(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    import anyio
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service, _music = library
    direct = service.audit_duplicate_album_breaks()
    generic = service.invoke("library.duplicates.albums.audit", {"limit": 5})
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        headers = {"Authorization": "Bearer test-token"}
        http = client.post("/v1/library/duplicates/albums/audit", json={}, headers=headers)
        bad = client.post(
            "/v1/library/duplicates/albums/audit", json={"run_ids": ["x"]}, headers=headers
        )
    server = create_mcp_server(service)

    async def call() -> Any:
        return await server.call_tool("library_duplicates_albums_audit", {})

    mcp = anyio.run(call)
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}

    assert direct["summary"]["albums_broken"] == 0 and generic["limit"] == 5
    assert http.status_code == 200 and http.json()["read_only"] is True
    assert bad.status_code == 400
    assert "albums_broken" in json.dumps(mcp.structured_content or {}, default=str)
    entry = catalog["library.duplicates.albums.audit"]
    assert entry["mutates_media"] is False and entry["mutates_database"] is False
    assert "whole_again" in entry["summary"]
    assert "whole albums" in catalog["library.duplicates.audit"]["summary"]
    assert "album_split_selection" in catalog["library.duplicates.remove.preview"]["summary"]


# -- an audit page and the report ------------------------------------------------------------------


def test_a_page_decides_its_albums_with_every_copy_and_the_report_holds_them_to_the_end(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.application import duplicate_albums

    service, music = library
    filed = _album(music / "Main Library" / "My Music" / "Rush" / "A Farewell To Kings")
    archive = music / "Shared Archive" / "Rush" / "A Farewell To Kings"
    archive.mkdir(parents=True)
    for path in filed:
        shutil.copy2(path, archive / path.name)
    _scan(service, music)

    # One look-alike cluster per page: the other five tracks' clusters are compared too.
    page = service.audit_duplicate_copies(limit=1)
    (group,) = page["items"]
    assert group["album_rule"] == "album_vs_album" and group["removable"]
    assert page["album_rules"]["context_clusters"] == 5
    assert page["album_rules"]["context_truncated"] is False
    assert page["album_rules"]["whole_albums_in_library"] == 2
    assert page["summary"]["by_status"]["copies"] == 1
    assert page["summary"]["album_decisions"] == {"kept_best": 1, "removed_whole": 1}

    # A page that cannot reach every copy decides nothing.
    monkeypatch.setattr(duplicate_albums, "CONTEXT_MINIMUM", 0)
    monkeypatch.setattr(duplicate_albums, "CONTEXT_FACTOR", 1)
    forget_audit_pages()  # 0.8.15: another page size rule, compared again
    truncated = service.audit_duplicate_copies(limit=1)
    (held,) = truncated["items"]
    assert truncated["album_rules"]["context_truncated"] is True
    assert held["not_removable"] == ["album_context_incomplete"] and held["remove_paths"] == []
    monkeypatch.undo()

    report = service.audit_duplicate_copies(report=True)
    lines = [
        json.loads(line)
        for line in Path(report["report"]["path"]).read_text(encoding="utf-8").splitlines()
    ]
    groups = [line for line in lines if line["kind"] == "group"]
    assert len(groups) == 6 and {line["album_rule"] for line in groups} == {"album_vs_album"}
    assert all(line["removable"] for line in groups)
    assert report["summary"]["by_album_rule"] == {"album_vs_album": 6}
    assert report["summary"]["album_copy_decisions"] == {
        "album_kept": 6,
        "album_removed_whole": 6,
    }


def test_an_album_whose_group_cannot_be_removed_is_kept_whole(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    from tests.unit.automation.test_v0761_duplicate_copies import _integrity

    service, music = library
    # The 320 kbps album wins on the bit rate, but its copy of track 3 is damaged: removing the
    # other album's track 3 for it is refused, so no track of the other album is removed.
    better = _album(music / "Shared Archive" / "Rush" / "A Farewell To Kings", 320)
    worse = _album(music / "Main Library" / "Rush" / "A Farewell To Kings", 128)
    _scan(service, music)
    _prove(service, better, worse)
    _integrity(service, better[2], "fail", "mpeg_frame_sync_lost")

    groups = [_group(_copies(_audit(service)), path) for path in worse]

    assert all(group["remove_paths"] == [] for group in groups)
    assert {code for group in groups for code in group["not_removable"]} == {
        "album_removal_blocked"
    }
    kept = {unit["folder"]: unit["decision"] for unit in groups[0]["album_units"]}
    assert kept == {str(better[0].parent): "kept_best", str(worse[0].parent): "blocked_kept"}
    assert "cannot be removed" in groups[0]["kept_because"]
