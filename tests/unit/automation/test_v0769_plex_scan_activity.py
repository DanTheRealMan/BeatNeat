"""v0.7.69: a Plex scan wait ends when Plex has finished scanning; sibling folders share a scan.

Example on 0.7.68 (70 Full Auto batches of 100+ files): the wait for Plex to index a batch's
files ran to its 300 s bound in 55 batches (median 306 s), because a busy library keeps its
refreshing flag set for minutes after the scans finished and a file Plex never indexes keeps the
convergence probe pending. Sync time fitted 50 s + 2.5 s per folder scan (r = 0.96). Synthetic
Plex fakes only.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.automation import test_v0722_plex_scan_waits as v0722
from tests.unit.automation.test_v0721_plex_post_apply_waits import _Clock, _Tracker
from tests.unit.automation.test_v0721_renamed_reverification import _PortablePlexPathMapper

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import (
    PlexActivity,
    PlexClient,
    PlexIntegrationError,
)
from beatneat.automation.service import (
    AutomationService,
    _merge_sibling_scan_roots,
    _PlexScanWaitStats,
    _PlexScanWatch,
)
from beatneat.config import AppPaths, UserSettings

# --- the client ---------------------------------------------------------------------------------


def test_the_client_lists_the_library_scans_from_plex_activities() -> None:
    seen: list[str] = []

    def transport(method: str, url: str, *_args: Any) -> bytes:
        seen.append(f"{method} {url}")
        return json.dumps(
            {
                "MediaContainer": {
                    "size": 4,
                    "Activity": [
                        {
                            "uuid": "a",
                            "type": "library.update.section",
                            "title": "Scanning Music",
                            "subtitle": "Artist/Album",
                            "progress": 40,
                            "Context": {"librarySectionID": "5"},
                        },
                        {
                            "uuid": "b",
                            "type": "library.update.section",
                            "Context": {"librarySectionID": "7"},
                        },
                        {"uuid": "c", "type": "library.refresh.items", "Context": {}},
                        {"uuid": "d", "type": "library.update.section"},
                    ],
                }
            }
        ).encode()

    client = PlexClient("http://127.0.0.1:32400", token="t", transport=transport)

    activities = client.list_activities()
    scans = client.library_scan_activities("5")

    assert seen[0] == "GET http://127.0.0.1:32400/activities"
    assert [item.uuid for item in activities] == ["a", "b", "c", "d"]
    assert activities[0] == PlexActivity(
        "a", "library.update.section", "Scanning Music", "Artist/Album", 40, "5"
    )
    assert activities[0].document()["type"] == "library.update.section"
    # Section 5's scan and a scan without a section; not section 7, not a metadata refresh.
    assert [item.uuid for item in scans] == ["a", "d"]


def test_an_unreadable_activity_list_is_an_integration_error() -> None:
    client = PlexClient(
        "http://127.0.0.1:32400",
        transport=lambda *_args: json.dumps({"MediaContainer": {"Activity": "x"}}).encode(),
    )
    with pytest.raises(PlexIntegrationError):
        client.list_activities()


# --- the wait -----------------------------------------------------------------------------------


class _StuckFlagPlex:
    """A library whose refreshing flag stays set; the activity list shows the scan until
    ``scan_ends`` (fake clock), then nothing (or ``gaps``: moments the list is briefly empty)."""

    def __init__(self, clock: _Clock, scan_ends: float, *, gaps: tuple[float, ...] = ()) -> None:
        self.clock = clock
        self.scan_ends = scan_ends
        self.gaps = gaps
        self.activity_reads = 0
        self.server_url = "http://plex.test:32400"

    def library_is_scanning(self, _library_key: str) -> bool:
        return True

    def library_scan_activities(self, library_key: str) -> tuple[PlexActivity, ...]:
        self.activity_reads += 1
        now = self.clock.now
        in_gap = any(start <= now < start + 2.0 for start in self.gaps)
        if now < self.scan_ends and not in_gap:
            return (
                PlexActivity("scan", "library.update.section", "Scanning", None, 1, library_key),
            )
        return ()


def _wait(client: Any, clock: _Clock, **options: Any) -> tuple[bool, float, _PlexScanWaitStats]:
    stats = _PlexScanWaitStats()
    started = clock.now
    result = AutomationService._wait_for_plex_scan(
        client,
        "1",
        is_cancelled=None,
        tracker=_Tracker(),  # type: ignore[arg-type]
        stats=stats,
        **options,
    )
    return result, clock.now - started, stats


def test_the_wait_ends_once_plex_lists_no_scan_any_more(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)
    plex = _StuckFlagPlex(clock, scan_ends=clock.now + 40)
    watch = _PlexScanWatch()
    watch.scan_requested("1")

    done, elapsed, stats = _wait(
        plex, clock, watch=watch, follow_activities=True, converged=lambda: False
    )

    assert done is True
    assert 40 <= elapsed <= 40 + 6 + 2.5  # the scan, the confirmation, one poll
    assert stats.activity_done_count == 1 and stats.wait_count == 1
    assert stats.document()["scan_wait_activity_done_count"] == 1
    # A later wait of the same batch (the regroup settle) knows the scan finished.
    again, elapsed_again, _stats = _wait(plex, clock, watch=watch, follow_activities=True)
    assert again is True and elapsed_again <= 2.5


def test_a_brief_gap_between_queued_scans_does_not_end_the_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)
    plex = _StuckFlagPlex(clock, scan_ends=clock.now + 60, gaps=(clock.now + 20,))
    watch = _PlexScanWatch()
    watch.scan_requested("1")

    done, elapsed, _stats = _wait(plex, clock, watch=watch, follow_activities=True)

    assert done is True and elapsed >= 60


def test_without_a_scan_activity_seen_the_flag_still_decides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Plex that never lists scans as activities: the wait is as before 0.7.69."""

    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)
    plex = _StuckFlagPlex(clock, scan_ends=0.0)  # never lists a scan
    watch = _PlexScanWatch()
    watch.scan_requested("1")

    done, elapsed, stats = _wait(plex, clock, watch=watch, follow_activities=True)

    assert done is False and elapsed >= 300
    assert stats.activity_done_count == 0

    # Once this server has seen Plex list a scan of the library, an empty list after the start
    # grace means the requested scan has finished.
    watch.activity_memory.mark(("http://plex.test:32400", "1"))
    watch.scan_requested("1")
    done, elapsed, stats = _wait(plex, clock, watch=watch, follow_activities=True)
    assert done is True and 20 + 6 <= elapsed <= 20 + 6 + 2.5
    # A batch watch of another service knows nothing of it.
    assert not _PlexScanWatch().activity_memory.seen(("http://plex.test:32400", "1"))
    assert stats.activity_done_count == 1


def test_the_setting_off_or_a_failing_list_keeps_the_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)
    plex = _StuckFlagPlex(clock, scan_ends=clock.now + 20)
    watch = _PlexScanWatch()
    watch.scan_requested("1")

    done, elapsed, _stats = _wait(plex, clock, watch=watch, follow_activities=False)
    assert done is False and elapsed >= 300 and plex.activity_reads == 0

    class FailingPlex(_StuckFlagPlex):
        def library_scan_activities(self, library_key: str) -> tuple[PlexActivity, ...]:
            self.activity_reads += 1
            raise PlexIntegrationError("Plex returned HTTP 404.")

    failing = FailingPlex(clock, scan_ends=clock.now + 20)
    watch.scan_requested("1")
    done, elapsed, _stats = _wait(failing, clock, watch=watch, follow_activities=True)
    assert done is False and elapsed >= 300 and failing.activity_reads == 1


def test_a_client_without_the_activity_list_waits_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)

    class FlagOnly:
        def library_is_scanning(self, _library_key: str) -> bool:
            return True

    done, elapsed, _stats = _wait(FlagOnly(), clock, follow_activities=True)
    assert done is False and elapsed >= 300


# --- a whole sync (the v0.7.22 large lane with a track Plex never indexes) ------------------------


class _ActivityPlex(v0722._IndexingPlex):
    """The busy library of 0.7.22, which also lists its scan while it indexes."""

    server_url = "http://plex.test:32400"

    def library_scan_activities(self, library_key: str) -> tuple[PlexActivity, ...]:
        if self.scan_started_at is None or self.clock.now >= self.last_indexed_at + 1.0:
            return ()
        return (PlexActivity("scan", "library.update.section", "Scanning", None, 1, library_key),)


def test_a_lane_with_a_track_plex_never_indexes_ends_when_plex_stops_scanning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(v0722, "_IndexingPlex", _ActivityPlex)
    service, plex, paths, _clock = v0722._large_service(
        tmp_path, monkeypatch, "activity-lane", never=frozenset({77})
    )
    try:
        result = service._automatic_plex_after_apply(
            paths, scan_required=True, scan_roots=[paths[0].parent]
        )
    finally:
        service.close()

    assert result is not None
    counts = result["verification"]["counts"]
    assert (counts["synchronized"], counts["not_in_plex"]) == (v0722._TRACKS - 1, 1)
    # 0.7.68 waited 300 s twice (the scan and the fallback scan); each wait now ends a few
    # seconds after Plex stopped scanning.
    assert result["scan_wait_activity_done_count"] >= 1
    assert result["scan_wait_seconds"] < 200
    assert not [item for item in result["failed_items"] if "did not settle" in item["message"]]
    assert plex.last_indexed_at > 0


def test_with_the_setting_off_the_same_lane_waits_to_the_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(v0722, "_IndexingPlex", _ActivityPlex)
    service, _plex, paths, _clock = v0722._large_service(
        tmp_path, monkeypatch, "activity-lane-off", never=frozenset({77})
    )
    service.update_settings({"plex_scan_end_on_activity": False})
    try:
        result = service._automatic_plex_after_apply(
            paths, scan_required=True, scan_roots=[paths[0].parent]
        )
    finally:
        service.close()

    assert result is not None
    assert result["scan_wait_activity_done_count"] == 0
    assert result["scan_wait_seconds"] >= 600


# --- sibling folders share one parent scan --------------------------------------------------------


def test_sibling_folders_are_scanned_through_their_parent() -> None:
    # The roots are made absolute before they merge: an absolute folder on this host.
    root = Path("C:/Music") if os.name == "nt" else Path("/Music")
    artist = root / "Main Library" / "Artist"
    albums = [artist / f"Album {index}" for index in range(4)]
    counts = {str(artist): 6, str(root / "Main Library"): 900}

    def count(folder: Path) -> int | None:
        return counts.get(str(folder))

    merged, merges = _merge_sibling_scan_roots(
        albums, min_siblings=3, max_subfolders=40, floors=[root], count_subfolders=count
    )
    assert merged == (artist,)
    assert merges == ({"parent": str(artist), "folders": 4, "subfolders": 6},)

    # Two siblings are scanned each; 0 never merges; too many subfolders, unreadable or a
    # parent at or above a library root does not merge.
    assert _merge_sibling_scan_roots(
        albums[:2], min_siblings=3, max_subfolders=40, floors=[root], count_subfolders=count
    ) == (tuple(albums[:2]), ())
    assert _merge_sibling_scan_roots(
        albums, min_siblings=0, max_subfolders=40, floors=[root], count_subfolders=count
    ) == (tuple(albums), ())
    assert _merge_sibling_scan_roots(
        albums, min_siblings=3, max_subfolders=5, floors=[root], count_subfolders=count
    ) == (tuple(albums), ())
    assert _merge_sibling_scan_roots(
        albums, min_siblings=3, max_subfolders=40, floors=[root], count_subfolders=lambda _f: None
    ) == (tuple(albums), ())
    assert _merge_sibling_scan_roots(
        albums, min_siblings=3, max_subfolders=40, floors=[artist], count_subfolders=count
    ) == (tuple(albums), ())
    assert _merge_sibling_scan_roots(
        albums, min_siblings=3, max_subfolders=40, floors=[], count_subfolders=count
    ) == (tuple(albums), ())

    # A merged parent merges again with its own siblings; nested roots collapse.
    artists = [root / "Main Library" / f"Artist {index}" for index in range(3)]
    nested = [folder / f"Album {index}" for folder in artists for index in range(3)]
    sizes = {str(folder): 3 for folder in artists} | {str(root / "Main Library"): 3}
    merged, merges = _merge_sibling_scan_roots(
        [*nested, artists[0] / "Album 0" / "CD1"],
        min_siblings=3,
        max_subfolders=40,
        floors=[root],
        count_subfolders=lambda folder: sizes.get(str(folder)),
    )
    assert merged == (root / "Main Library",)
    assert [item["parent"] for item in merges] == [*map(str, artists), str(root / "Main Library")]


class _FolderPlex(v0722._IndexingPlex):
    """Plex for four album folders of one artist; a scan of the artist folder indexes them."""


def _artist_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **settings: Any
) -> tuple[AutomationService, Any, list[Path], list[Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "music"
    artist = music / "Main Library" / "Artist"
    albums = [artist / f"Album {index}" for index in range(4)]
    paths: list[Path] = []
    records: dict[str, Any] = {}
    for index, album in enumerate(albums):
        album.mkdir(parents=True)
        path = album / "01 Song.mp3"
        paths.append(path)
        records[str(path).casefold()] = SimpleNamespace(
            path=path,
            title=f"Track {index}",
            artist="Artist",
            album_artist="Artist",
            album="Album",
            date="2024",
            year=2024,
            artwork_count=0,
            status="ok",
            size_bytes=1_000 + index,
            modified_time_ns=1,
        )

    def inventory_records(selected: list[Path], *, maximum: int) -> list[Any]:
        return [records[str(Path(path)).casefold()] for path in selected]

    clock = _Clock()
    plex = _FolderPlex(
        clock,
        [f"/music/Main Library/Artist/Album {index}/01 Song.mp3" for index in range(4)],
        first_seconds=5.0,
        step_seconds=1.0,
    )
    monkeypatch.setattr(service, "_inventory_records", inventory_records)
    monkeypatch.setattr(service, "_provider_backed_artist_aliases", lambda *_a, **_k: ())
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: plex)
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_sync_mode": "automatic",
            "plex_refresh_metadata": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
            **settings,
        }
    )
    monkeypatch.setattr(automation_module, "time", clock)
    return service, plex, paths, albums


def test_a_sync_scans_the_shared_parent_of_its_sibling_folders_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, paths, albums = _artist_service(tmp_path, monkeypatch)
    try:
        preview = service.preview_plex_sync(paths, scan_roots=albums, scan_required=True)
        result = service.execute_plex_sync(
            paths,
            confirmation_id=preview["preview_id"],
            scan_roots=albums,
            scan_required=True,
        )
    finally:
        service.close()

    assert preview["preview"]["scan_parent_policy"] == {"min_siblings": 3, "max_subfolders": 40}
    assert len(preview["preview"]["target_directories"]) == 4
    assert plex.scan_requests == ["/music/Main Library/Artist"]
    assert result["targeted_scan_count"] == 1 and result["scan_folder_count"] == 4
    assert result["scan_parent_merges"] == [
        {"parent": str(albums[0].parent), "folders": 4, "subfolders": 4}
    ]
    assert result["verification"]["counts"]["synchronized"] == 4


def test_with_parent_scans_off_each_folder_is_scanned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, paths, albums = _artist_service(
        tmp_path, monkeypatch, plex_scan_parent_min_siblings=0
    )
    try:
        preview = service.preview_plex_sync(paths, scan_roots=albums, scan_required=True)
        result = service.execute_plex_sync(
            paths,
            confirmation_id=preview["preview_id"],
            scan_roots=albums,
            scan_required=True,
        )
    finally:
        service.close()

    assert sorted(plex.scan_requests) == [
        f"/music/Main Library/Artist/Album {index}" for index in range(4)
    ]
    assert result["targeted_scan_count"] == 4 and result["scan_parent_merges"] == []


def test_the_new_settings_are_validated() -> None:
    defaults = UserSettings()
    assert defaults.plex_scan_end_on_activity is True
    assert (defaults.plex_scan_parent_min_siblings, defaults.plex_scan_parent_max_subfolders) == (
        3,
        40,
    )
    for field, value in (
        ("plex_scan_parent_min_siblings", -1),
        ("plex_scan_parent_min_siblings", 65),
        ("plex_scan_parent_max_subfolders", 1),
        ("plex_scan_parent_max_subfolders", 501),
    ):
        with pytest.raises(ValueError):
            UserSettings(**{field: value})
