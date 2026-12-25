"""v0.7.22: Plex scan waits end early for lanes of any size and each scan is waited for once.

Example (v0.7.21): a write of 767 tracks in four Full Auto batches of about 192: Full Auto
spent 6,941 s, Plex 2,989 s, and ``timing.plex_scan_wait_seconds`` totalled 1,724 s (866, 248, 305
and 305 s per batch). v0.7.21 ended the renamed lane's scan wait early only for at most 64 targeted
tracks; larger lanes waited for Plex's library-wide scan flag, which a busy 190k-track library keeps
set for minutes, and every other wait of the batch (each lane's Artist-refresh wait, the regroup and
delayed settles) waited for the same flag again.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.automation.test_v0721_plex_post_apply_waits import _Clock
from tests.unit.automation.test_v0721_renamed_reverification import _PortablePlexPathMapper

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import PlexClient, PlexTrack, _resolve_track_matches
from beatneat.automation.service import (
    AutomationService,
    _plex_settle_wait_seconds,
    _PlexConvergenceProbe,
    _PlexScanWaitStats,
    _PlexScanWatch,
)
from beatneat.config import AppPaths
from beatneat.db.inventory_scope import normalize_path

_TRACKS = 150  # more than the 64 tracks v0.7.21 probed; three probe chunks


class _IndexingPlex:
    """A busy Plex library: the scan flag stays set while a folder scan indexes one file at a time.

    File ``i`` is indexed ``first_seconds + i * step_seconds`` after the first scan request (fake
    clock); files in ``never`` are never indexed. ``stale`` files start with an old Plex artist.
    """

    compare = PlexClient.compare

    def __init__(
        self,
        clock: _Clock,
        plex_paths: list[str],
        *,
        first_seconds: float = 20.0,
        step_seconds: float = 0.4,
        preindexed: bool = False,
        never: frozenset[int] = frozenset(),
        stale: bool = False,
    ) -> None:
        self.clock = clock
        self.plex_paths = plex_paths
        self.first_seconds = first_seconds
        self.step_seconds = step_seconds
        self.preindexed = preindexed
        self.never = never
        self.scan_started_at: float | None = None
        self.scan_requests: list[str] = []
        self.artist = ["Old Artist" if stale else "Artist" for _path in plex_paths]
        self.refreshed: list[str] = []
        self.probe_sizes: list[int] = []

    # --- index state -------------------------------------------------------------------------
    def indexed_at(self, index: int) -> float | None:
        if self.preindexed:
            return float("-inf")
        if self.scan_started_at is None or index in self.never:
            return None
        return self.scan_started_at + self.first_seconds + index * self.step_seconds

    def is_indexed(self, index: int) -> bool:
        indexed_at = self.indexed_at(index)
        return indexed_at is not None and self.clock.now >= indexed_at

    @property
    def last_indexed_at(self) -> float:
        times = [self.indexed_at(index) for index in range(len(self.plex_paths))]
        return max(value for value in times if value is not None)

    def _track(self, index: int) -> PlexTrack:
        return PlexTrack(
            rating_key=str(1_000 + index),
            file_path=self.plex_paths[index],
            title=f"Track {index}",
            artist=self.artist[index],
            album="Album",
            date="2024",
            has_artwork=False,
            album_artist=self.artist[index],
            parent_rating_key="album-1",
            artist_rating_key=f"artist-{self.artist[index]}",
        )

    def _indexed(self, wanted: set[str] | None = None) -> list[PlexTrack]:
        return [
            self._track(index)
            for index, path in enumerate(self.plex_paths)
            if (wanted is None or path in wanted) and self.is_indexed(index)
        ]

    # --- PlexClient surface ------------------------------------------------------------------
    def status(self) -> dict[str, str]:
        return {"status": "ready"}

    def scan_directory(self, _library_key: str, directory: str) -> None:
        self.scan_requests.append(directory)
        if self.scan_started_at is None:
            self.scan_started_at = self.clock.now

    def scan_library(self, _library_key: str) -> None:
        self.scan_directory(_library_key, "<library>")

    def library_is_scanning(self, _library_key: str) -> bool:
        return True

    def list_tracks_for_paths(
        self, _library_key: str, *, path_titles: dict[str, str | None], **_kwargs: object
    ) -> tuple[PlexTrack, ...]:
        self.probe_sizes.append(len(path_titles))
        candidates = self._indexed(set(path_titles))
        return tuple(_resolve_track_matches(tuple(path_titles), candidates).values())

    def list_tracks(self, _library_key: str, **kwargs: Any) -> tuple[PlexTrack, ...]:
        wanted = kwargs.get("wanted_paths")
        return tuple(self._indexed(set(wanted) if wanted else None))

    def list_tracks_by_rating_keys(
        self, rating_keys: list[str], **_kwargs: object
    ) -> tuple[PlexTrack, ...]:
        wanted = set(rating_keys)
        return tuple(track for track in self._indexed() if track.rating_key in wanted)

    def update_track_metadata(
        self, _library_key: str, rating_key: str, *, values: dict[str, str]
    ) -> None:
        index = int(rating_key) - 1_000
        self.artist[index] = values.get("artist", values.get("album_artist", self.artist[index]))

    def clear_track_metadata(self, _library_key: str, _rating_key: str, **_kwargs: object) -> None:
        return None

    def refresh_item(self, rating_key: str) -> None:
        self.refreshed.append(rating_key)

    def set_item_artwork(self, _rating_key: str, _data: bytes, _mime_type: str) -> None:
        return None


def _large_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, **plex_options: Any
) -> tuple[AutomationService, _IndexingPlex, list[Path], _Clock]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / name))
    music = tmp_path / f"{name}-music"
    album = music / "Album"
    album.mkdir(parents=True)
    paths = [album / f"track-{index:03}.mp3" for index in range(_TRACKS)]
    records = {
        str(path).casefold(): SimpleNamespace(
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
        for index, path in enumerate(paths)
    }

    def inventory_records(selected: list[Path], *, maximum: int) -> list[Any]:
        assert 1 <= len(selected) <= maximum
        found = []
        for path in selected:
            record = records.get(str(Path(path)).casefold())
            if record is None:
                raise ValueError(f"Unknown inventory path: {path}")
            found.append(record)
        return found

    clock = _Clock()
    plex = _IndexingPlex(clock, [f"/music/Album/{path.name}" for path in paths], **plex_options)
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
        }
    )
    monkeypatch.setattr(automation_module, "time", clock)
    return service, plex, paths, clock


def _converged_at(clock: _Clock, moments: list[float]) -> Any:
    def progress(_completed: int, _total: int, message: str) -> None:
        if "Every targeted track converged" in message:
            moments.append(clock.now)

    return progress


def test_a_large_renamed_lane_stops_waiting_once_every_track_is_indexed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, paths, clock = _large_service(tmp_path, monkeypatch, "large-lane")
    converged_at: list[float] = []
    try:
        result = service._automatic_plex_after_apply(
            paths,
            scan_required=True,
            scan_roots=[paths[0].parent],
            progress=_converged_at(clock, converged_at),
        )
    finally:
        service.close()

    assert result is not None
    assert result["status"] == "accepted"
    assert result["verification"]["counts"]["synchronized"] == _TRACKS
    assert result["library_scan_fallback_count"] == 0
    assert not [item for item in result["failed_items"] if "did not settle" in item["message"]]
    # The wait ended once every track was indexed, well before the five-minute bound...
    assert result["scan_wait_count"] == 1
    assert result["scan_wait_converged_early_count"] == 1
    assert result["scan_wait_seconds"] < 120
    # ...and never before Plex had indexed the last of them.
    (moment,) = converged_at
    assert moment >= plex.last_indexed_at
    # Every probe checked at most one chunk of 64 paths, rotating through the lane (the first
    # lookup is the preview's; the probes cached each identity, so later lookups use them).
    assert plex.probe_sizes[0] == _TRACKS
    assert max(plex.probe_sizes[1:]) <= 64
    assert result["scan_wait_probe_count"] >= 3
    assert result["scan_wait_probed_track_count"] <= 64 * result["scan_wait_probe_count"]
    assert result["scan_wait_probed_track_count"] >= _TRACKS


def test_a_large_lane_with_a_track_plex_never_indexes_still_waits_to_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _plex, paths, _clock = _large_service(
        tmp_path, monkeypatch, "large-lane-missing", never=frozenset({77})
    )
    try:
        result = service._automatic_plex_after_apply(
            paths, scan_required=True, scan_roots=[paths[0].parent]
        )
    finally:
        service.close()

    assert result is not None
    counts = result["verification"]["counts"]
    assert (counts["synchronized"], counts["not_in_plex"]) == (_TRACKS - 1, 1)
    # The first wait ran to its bound; the full-library fallback scan is a new scan and was
    # waited for once more, again to its bound, and it still never counted the missing track.
    assert result["library_scan_fallback_count"] == 1
    assert result["scan_wait_count"] == 2
    assert result["scan_wait_converged_early_count"] == 0
    assert result["scan_wait_shared_count"] == 0
    assert result["scan_wait_seconds"] >= 600
    assert result["status"] == "attention"
    assert len([item for item in result["failed_items"] if "did not settle" in item["message"]])
    # Probing went on to the bound, one bounded chunk at a time; once the others converged,
    # each probe re-checked only the one pending track.
    assert result["scan_wait_probe_count"] >= 90
    assert result["scan_wait_probed_track_count"] < 20 * result["scan_wait_probe_count"]


def test_the_artist_refresh_wait_follows_the_lane_that_waited_for_the_same_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, paths, _clock = _large_service(
        tmp_path, monkeypatch, "shared-in-lane", stale=True
    )
    try:
        result = service._automatic_plex_after_apply(
            paths, scan_required=True, scan_roots=[paths[0].parent]
        )
    finally:
        service.close()

    assert result is not None
    assert result["verification"]["counts"]["synchronized"] == _TRACKS
    assert result["artist_metadata_refresh_count"] == 1
    assert plex.refreshed == ["artist-Artist"]
    # Before 0.7.22 the Artist-refresh wait waited up to 300 s more for the same scan flag.
    assert result["scan_wait_count"] == 2
    assert result["scan_wait_converged_early_count"] == 1
    assert result["scan_wait_shared_count"] == 1
    assert result["artist_metadata_refresh_settled"] is True
    assert result["scan_wait_seconds"] < 120


@pytest.mark.parametrize("shared", [True, False], ids=["one-watch", "separate-watches"])
def test_lanes_of_one_batch_wait_for_one_scan_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shared: bool
) -> None:
    service, plex, paths, clock = _large_service(tmp_path, monkeypatch, "shared-lanes")
    renamed, stable = paths[:100], paths[100:]
    watch = _PlexScanWatch()
    try:
        renamed_lane = service._automatic_plex_after_apply(
            renamed, scan_required=True, scan_roots=[paths[0].parent], scan_watch=watch
        )
        # A path-stable lane whose tracks Plex already has, with an Artist change to publish,
        # while the same library-wide scan still runs.
        clock.now += 100
        for index in range(100, _TRACKS):
            plex.artist[index] = "Old Artist"
        stable_lane = service._automatic_plex_after_apply(
            stable, scan_required=False, scan_watch=watch if shared else None
        )
    finally:
        service.close()

    assert renamed_lane is not None and stable_lane is not None
    assert renamed_lane["scan_wait_converged_early_count"] == 1
    assert stable_lane["verification"]["counts"]["synchronized"] == len(stable)
    assert stable_lane["artist_metadata_refresh_count"] == 1
    assert stable_lane["scan_wait_count"] == 1
    if shared:
        # The renamed lane's tracks converged during this scan: nothing left to wait for.
        assert stable_lane["scan_wait_shared_count"] == 1
        assert stable_lane["scan_wait_seconds"] < 5
        assert stable_lane["artist_metadata_refresh_settled"] is True
    else:
        # Without a shared watch, the lane waited for the same library-wide flag again.
        assert stable_lane["scan_wait_shared_count"] == 0
        assert stable_lane["scan_wait_seconds"] >= 300
        assert stable_lane["artist_metadata_refresh_settled"] is False


def test_a_large_regroup_settle_ends_once_nothing_needs_a_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _plex, paths, _clock = _large_service(
        tmp_path, monkeypatch, "large-settle", preindexed=True
    )
    try:
        lane, summary = service._plex_regroup_pass(
            paths,
            allowed_fields_by_path=None,
            progress=None,
            is_cancelled=None,
            settle_early=True,
        )
    finally:
        service.close()

    assert lane is None
    assert summary["status"] == "converged"
    assert summary["settled_early"] is True
    assert summary["settle_shared"] is False
    # Three chunks of at most 64 tracks; v0.7.21 waited 120 s for scopes above 64 tracks.
    assert summary["settle_probe_count"] == 3
    assert summary["settle_seconds"] < 30


def test_a_regroup_settle_with_a_track_to_repair_waits_its_bound_then_repairs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, paths, _clock = _large_service(
        tmp_path, monkeypatch, "large-settle-repair", preindexed=True
    )
    plex.artist[5] = "Frou Frou"
    try:
        lane, summary = service._plex_regroup_pass(
            paths,
            allowed_fields_by_path=None,
            progress=None,
            is_cancelled=None,
            settle_early=True,
        )
    finally:
        service.close()

    assert summary["settled_early"] is False
    assert summary["scan_settled"] is False
    assert summary["settle_seconds"] >= 120
    assert summary["candidate_paths"] == [str(paths[5])]
    assert lane is not None
    assert summary["repaired_paths"] == [str(paths[5])]
    assert plex.artist[5] == "Artist"


def test_a_wait_ends_when_the_batch_already_waited_five_minutes_for_the_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)

    class Busy:
        def library_is_scanning(self, _library_key: str) -> bool:
            return True

    class Tracker:
        def emit(self, *_args: object, **_kwargs: object) -> None:
            return None

    def wait(watch: _PlexScanWatch | None, stats: _PlexScanWaitStats, **options: Any) -> bool:
        return AutomationService._wait_for_plex_scan(
            Busy(),  # type: ignore[arg-type]
            "1",
            is_cancelled=None,
            tracker=Tracker(),  # type: ignore[arg-type]
            watch=watch,
            stats=stats,
            **options,
        )

    watch = _PlexScanWatch()
    first, second, third = _PlexScanWaitStats(), _PlexScanWaitStats(), _PlexScanWaitStats()
    # A settle wait (120 s bound) sees the scan first; 200 s later another wait joins the same
    # scan and ends when the scan has been waited for 300 s in total, not 300 s after it began.
    assert wait(watch, first, timeout_seconds=120) is False
    clock.now += 80
    assert wait(watch, second) is False
    assert (round(first.seconds), round(second.seconds)) == (120, 100)
    assert (first.shared_count, second.shared_count) == (0, 1)
    # A new scan request starts a new scan: it is waited for again, to its own bound.
    watch.scan_requested("1")
    assert wait(watch, third) is False
    assert round(third.seconds) == 300
    assert third.shared_count == 0


def test_only_a_wait_without_its_own_targets_follows_another_waits_convergence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)

    class Plex:
        scanning = True

        def library_is_scanning(self, _library_key: str) -> bool:
            return self.scanning

    class Tracker:
        def emit(self, *_args: object, **_kwargs: object) -> None:
            return None

    plex = Plex()

    def wait(watch: _PlexScanWatch, stats: _PlexScanWaitStats, **options: Any) -> bool:
        return AutomationService._wait_for_plex_scan(
            plex,  # type: ignore[arg-type]
            "1",
            is_cancelled=None,
            tracker=Tracker(),  # type: ignore[arg-type]
            watch=watch,
            stats=stats,
            **options,
        )

    watch = _PlexScanWatch()
    lead, follower, settle = _PlexScanWaitStats(), _PlexScanWaitStats(), _PlexScanWaitStats()
    assert wait(watch, lead, converged=lambda: True) is True
    assert lead.converged_early_count == 1
    # The Artist-refresh wait follows at once; a settle without targets keeps waiting (120 s).
    assert wait(watch, follower, follow=True) is True
    assert (follower.shared_count, round(follower.seconds)) == (1, 0)
    assert wait(watch, settle, timeout_seconds=120) is False
    assert (settle.shared_count, round(settle.seconds)) == (0, 120)
    # Once a wait sees the flag clear, the next scan is a new one: nothing is followed.
    plex.scanning = False
    assert wait(watch, _PlexScanWaitStats()) is True
    plex.scanning = True
    later = _PlexScanWaitStats()
    assert wait(watch, later, follow=True, timeout_seconds=30) is False
    assert (later.shared_count, round(later.seconds)) == (0, 30)


def test_the_rotating_probe_counts_a_track_only_once_plex_indexed_it() -> None:
    paths = [Path(f"C:/Music/track-{index:02}.mp3") for index in range(10)]
    indexed: set[str] = set()
    checked: list[list[Path]] = []
    failures = iter([False, True, False, False, False, False, False])

    def check(chunk: list[Path]) -> set[str]:
        checked.append(chunk)
        if next(failures):
            raise ValueError("Plex unavailable")
        return {normalize_path(path) for path in chunk if str(path) in indexed}

    probe = _PlexConvergenceProbe(paths, check, chunk_tracks=4)

    assert probe() is False  # nothing indexed yet
    indexed.update(str(path) for path in paths[:9])
    with pytest.raises(ValueError):
        probe()  # a failing check counts nothing
    assert probe.pending_count == 10
    assert probe() is False
    assert probe() is False
    assert probe() is False
    assert probe.pending_count == 1  # only the unindexed track is left
    assert probe() is False
    assert checked[-1] == [paths[9]]
    indexed.add(str(paths[9]))
    assert probe() is True
    assert all(len(chunk) <= 4 for chunk in checked)
    assert [chunk[0] for chunk in checked[:4]] == [paths[0], paths[4], paths[8], paths[2]]
    assert probe.probed_track_count == sum(len(chunk) for chunk in checked)


def test_full_auto_lanes_share_one_scan_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    service = object.__new__(AutomationService)
    seen: list[object] = []

    def after_apply(_paths: list[Path], **options: Any) -> dict[str, Any]:
        seen.append(options["scan_watch"])
        return {"status": "accepted", "track_count": 1}

    def regroup(_paths: list[Path], **options: Any) -> tuple[None, dict[str, Any]]:
        seen.append(options["scan_watch"])
        return None, {"status": "converged", "checked_paths": []}

    monkeypatch.setattr(service, "_automatic_plex_after_apply", after_apply)
    monkeypatch.setattr(service, "_plex_regroup_pass", regroup)
    monkeypatch.setattr(service, "_wait_for_plex_recheck_delay", lambda *_args: True)
    watch = _PlexScanWatch()

    service._automatic_plex_after_full_auto(
        stable_paths=[Path("C:/Music/a.mp3")],
        renamed_paths=[Path("C:/Music/b.mp3")],
        scan_roots=None,
        event_callback=None,
        is_cancelled=None,
        scan_watch=watch,
    )
    service._delayed_plex_rechecks(
        artwork_paths=[],
        metadata_paths=[Path("C:/Music/b.mp3")],
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=1,
        scan_watch=watch,
    )

    # path_stable lane, renamed lane, immediate regroup pass, delayed re-check round.
    assert len(seen) == 4
    assert all(value is watch for value in seen)


def test_the_settle_waits_of_a_batch_are_summed() -> None:
    immediate = {"settle_seconds": 12.5}
    delayed = {"rounds": [{"settle_seconds": 120.0}, {"settle_seconds": 7.25}, {"round": 3}]}

    assert _plex_settle_wait_seconds(immediate, delayed) == 139.75
    assert _plex_settle_wait_seconds(None, None) == 0.0
