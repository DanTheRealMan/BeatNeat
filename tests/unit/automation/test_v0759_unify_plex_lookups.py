"""0.7.59: a batch writer's Plex sync finds its renamed files without one query per file.

Example (read-only, from the journal and the run receipts): an artist-name
unification batch of 94-184 files took 627-877 s, of which the post-write Plex work was about
85 %. The sync's preview looked every renamed file up before Plex had scanned it (one ``file=``
query, a pass over every media part, 0.6 s per file: 113 s for 184 files), the wait for the
targeted scans probed 64 files at a time the same way (33-37 s per probe) until its five-minute
bound, and the bound then cut a wait for which Plex was still indexing the batch. These tests
run the real service against the in-process Plex of ``scripts/benchmark_unify_plex_sync.py``
(it indexes a renamed file only when a scan of its folder ran, serially, on a fake clock).
"""

from __future__ import annotations

import time as real_time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from scripts.benchmark_unify_plex_sync import (
    BusyPlex,
    FakeClock,
    Scenario,
    benchmark_service,
    build_scenario,
    plex_for,
)

import beatneat.automation.service as automation_module
from beatneat.automation.service import (
    _extended_scan_deadline,
    _plex_stage_seconds,
    _PlexConvergenceProbe,
)

ALL_FIELDS = {"album", "album_artist", "artist", "artwork", "date", "title"}


def _scan_roots(scenario: Scenario) -> list[Path]:
    return sorted({path.parent for path in scenario.targets})


def _sync(
    service: Any,
    scenario: Scenario,
    *,
    hints: bool,
    watermark: str | None = None,
    fields: set[str] | None = None,
    automatic_followup: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    targets = list(scenario.targets)
    options: dict[str, Any] = {"scan_roots": _scan_roots(scenario), "scan_required": True}
    if hints:
        options |= {"new_items_after": watermark, "pending_discovery": targets}
    if automatic_followup:
        options["automatic_followup"] = True
    preview = service.preview_plex_sync(targets, **options)
    result = service.execute_plex_sync(
        targets,
        confirmation_id=str(preview["confirmation_id"]),
        allowed_fields=fields or ALL_FIELDS,
        **options,
    )
    return preview, result


def _run(
    tmp_path: Path,
    name: str,
    *,
    folders: tuple[int, ...] = (1, 1, 2, 3, 8),
    hints: bool,
    settings: dict[str, Any] | None = None,
    automatic_followup: bool = False,
    **plex_options: Any,
) -> tuple[dict[str, Any], dict[str, Any], BusyPlex, Counter[str]]:
    # One synthetic library path for every run (no file is written), separate services.
    scenario = build_scenario(tmp_path / "library", folders)
    clock = FakeClock()
    plex = plex_for(scenario, clock, **plex_options)
    with benchmark_service(tmp_path / name, scenario, plex, clock) as (service, _operations):
        if settings:
            service.update_settings(settings)
        watermark = service._configured_plex()[1].latest_track_rating_key("1") if hints else None
        before_sync = Counter(plex.requests)
        preview, result = _sync(
            service,
            scenario,
            hints=hints,
            watermark=watermark,
            automatic_followup=automatic_followup,
        )
    return preview, result, plex, plex.requests - before_sync


def test_the_preview_does_not_look_up_files_plex_has_not_scanned(tmp_path: Path) -> None:
    preview, _result, _plex, _requests = _run(tmp_path, "preview", hints=True)
    old_preview, _old, _old_plex, _old_requests = _run(tmp_path, "old-preview", hints=False)

    comparisons = preview["preview"]["comparisons"]
    assert {item["status"] for item in comparisons} == {"not_in_plex"}
    assert {item.get("lookup") for item in comparisons} == {"pending_discovery"}
    assert all("not yet scanned" in item["match_diagnostic"] for item in comparisons)
    assert preview["preview"]["pending_discovery_count"] == len(comparisons)
    assert preview["preview"]["new_items_after_rating_key"]
    # The same files and scans, a different confirmed scope.
    assert preview["preview"]["scan_roots"] == old_preview["preview"]["scan_roots"]
    assert preview["confirmation_id"] != old_preview["confirmation_id"]


def test_the_sync_finds_every_renamed_file_in_the_new_item_listing(tmp_path: Path) -> None:
    _preview, result, plex, requests = _run(tmp_path, "hinted", hints=True)
    _old_preview, old, old_plex, old_requests = _run(tmp_path, "plain", hints=False)

    files = 15
    # 0.7.58: every renamed file looked up before the scan, again while waiting, again after.
    assert old_requests["file_query"] > 2 * files
    # 0.7.59: not one file= query, a listing per probe instead.
    assert requests["file_query"] == 0
    assert requests["new_item_page"] >= 1
    telemetry = result["lookup_telemetry"]
    assert telemetry["new_item_identity_hits"] == files
    assert telemetry["indexed_path_lookups"] == 0
    assert result["scan_wait_probed_track_count"] >= files
    assert result["verification"]["counts"] == {
        "synchronized": files,
        "different": 0,
        "not_in_plex": 0,
    }
    assert result["status"] == old["status"] == "accepted"
    assert all(
        plex.tracks[item["rating_key"]]["locks"]["originallyAvailableAt"] == 1
        for item in result["verification"]["items"]
    )
    # The same files end on the same Plex items, with the files' values.
    assert [item["rating_key"] for item in result["verification"]["items"]] == [
        item["rating_key"] for item in old["verification"]["items"]
    ]
    assert {key: track["date"] for key, track in plex.tracks.items()} == {
        key: track["date"] for key, track in old_plex.tracks.items()
    }
    assert set(result["stage_seconds"]) >= {"scanning", "resolving", "verifying"}
    assert result["elapsed_seconds"] >= 0


def test_the_wait_goes_on_while_plex_still_indexes_the_batch(tmp_path: Path) -> None:
    # 40 folders at 9 s each: Plex needs about six minutes, past the five-minute bound.
    folders = (1,) * 40
    _p, result, _plex, requests = _run(
        tmp_path, "slow", folders=folders, hints=True, scan_request_seconds=9.0
    )
    _p, bounded, _b, bounded_requests = _run(
        tmp_path,
        "slow-bounded",
        folders=folders,
        hints=True,
        scan_request_seconds=9.0,
        settings={"plex_scan_progress_wait_seconds": 0},
    )

    assert result["scan_wait_extended_count"] == 1
    assert result["scan_wait_seconds"] > 300
    assert result["library_scan_fallback_count"] == 0
    assert not [item for item in result["failed_items"] if item["path"] == "Plex library scan"]
    assert result["verification"]["counts"]["synchronized"] == 40
    assert requests["file_query"] == 0
    # With the extension off the wait stops at five minutes, as before 0.7.59.
    assert bounded["scan_wait_extended_count"] == 0
    assert any(item["path"] == "Plex library scan" for item in bounded["failed_items"])
    assert bounded_requests["scan_request"] >= requests["scan_request"]


def test_without_progress_the_wait_keeps_its_bound(tmp_path: Path) -> None:
    # With chosen fields, a stalled scan still stays within the two reviewed folders.
    _p, result, _plex, requests = _run(
        tmp_path, "stuck", folders=(1, 2), hints=True, scan_request_seconds=10_000.0
    )

    assert result["scan_wait_extended_count"] == 0
    assert 300 <= result["scan_wait_seconds"] < 1_000
    assert result["library_scan_fallback_count"] == 0
    assert requests["scan_request"] == 2
    assert any(item["path"] == "Plex library scan" for item in result["failed_items"])
    assert result["verification"]["counts"]["not_in_plex"] == 3


def test_plex_verify_defers_both_history_carries_until_the_latest_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.plex_playlist_operations import PlexPlaylistOperations
    from beatneat.automation.rename_user_data import RenameUserDataOperations

    carries: list[str] = []
    monkeypatch.setattr(
        PlexPlaylistOperations,
        "apply_after_sync",
        lambda *_, **_kwargs: carries.append("playlists"),
    )
    monkeypatch.setattr(
        RenameUserDataOperations, "apply_after_sync", lambda *_: carries.append("user data")
    )
    scenario = build_scenario(tmp_path / "library", (1,))
    clock = FakeClock()
    plex = plex_for(scenario, clock)
    with benchmark_service(tmp_path / "service", scenario, plex, clock) as (service, _ops):
        paths = list(scenario.targets)
        options = {
            "scan_roots": _scan_roots(scenario),
            "automatic_followup": True,
            "pending_discovery": paths,
        }
        first = service.preview_plex_sync(paths, **options)
        deferred = service.execute_plex_sync(
            paths,
            confirmation_id=first["confirmation_id"],
            can_carry_history=lambda: False,
            **options,
        )
        assert deferred["history_carries_deferred"] is True
        assert not carries

        current = service.preview_plex_sync(paths, automatic_followup=True, scan_required=False)
        completed = service.execute_plex_sync(
            paths,
            confirmation_id=current["confirmation_id"],
            automatic_followup=True,
            scan_required=False,
            can_carry_history=lambda: True,
        )
        assert not completed.get("history_carries_deferred")
        assert carries == ["playlists", "user data"]


def test_automatic_followup_keeps_the_whole_section_out_of_the_foreground(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        automation_module,
        "diagnostic_event",
        lambda name, **data: captured.append(data) if name == "plex_automatic_lookup" else None,
    )
    preview, result, _plex, requests = _run(
        tmp_path,
        "stuck-followup",
        folders=(1, 2),
        hints=True,
        scan_request_seconds=10_000.0,
        automatic_followup=True,
    )
    assert preview["preview"]["pending_discovery_count"] == 3
    assert result["library_scan_fallback_count"] == 0
    assert requests["scan_request"] == 2
    assert requests["catalog_pass"] == requests["catalog_page"] == 0
    assert result["verification"]["counts"]["not_in_plex"] == 3
    assert [entry["stage"] for entry in captured] == ["preview", "execute"]
    assert captured[0]["pending_discovery_skips"] == 3
    assert captured[0]["catalog_path_lookups"] == 0
    assert captured[1]["compare_calls"] > 0
    for entry in captured:
        assert all(
            isinstance(value, (int, float)) for key, value in entry.items() if key != "stage"
        )


@pytest.mark.parametrize("catalog_check", [False, True])
def test_automatic_in_place_update_can_use_title_or_explicit_catalog_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, catalog_check: bool
) -> None:
    scenario = build_scenario(tmp_path / "in-place", (1,))
    clock = FakeClock()
    plex = plex_for(scenario, clock)
    destination, tags = next(
        (path, tags) for path, tags in scenario.disk.items() if path not in scenario.indexed_before
    )
    plex.index(destination, tags, keep_date=True)
    respond = BusyPlex._respond

    def missing_fast_lookup(
        self: BusyPlex, method: str, path: str, query: dict[str, list[str]], headers: Any
    ) -> bytes:
        if path.endswith("/all") and ("file" in query or (catalog_check and "title" in query)):
            return self._container([])
        return respond(self, method, path, query, headers)

    monkeypatch.setattr(BusyPlex, "_respond", missing_fast_lookup)
    with benchmark_service(tmp_path / "service", scenario, plex, clock) as (service, _ops):
        paths = list(scenario.targets)
        options = {"automatic_followup": True, "scan_required": False}
        if catalog_check:
            options["check_catalog"] = True
        preview = service.preview_plex_sync(paths, **options)
        result = service.execute_plex_sync(
            paths, confirmation_id=preview["confirmation_id"], **options
        )

    assert result["verification"]["counts"]["synchronized"] == 1
    assert plex.requests["title_query"] >= 1
    assert plex.requests["catalog_pass"] == int(catalog_check)


def test_a_targeted_followup_confirmation_cannot_authorize_a_section_scan(tmp_path: Path) -> None:
    scenario = build_scenario(tmp_path / "followup-library", (1,))
    clock = FakeClock()
    plex = plex_for(scenario, clock)
    with benchmark_service(tmp_path / "bound-followup", scenario, plex, clock) as (service, _ops):
        paths = list(scenario.targets)
        options = {"scan_roots": _scan_roots(scenario), "pending_discovery": paths}
        manual = service.preview_plex_sync(paths, **options)
        automatic = service.preview_plex_sync(paths, automatic_followup=True, **options)
        assert manual["confirmation_id"] != automatic["confirmation_id"]
        explicit = service.preview_plex_sync(
            paths, automatic_followup=True, check_catalog=True, **options
        )
        assert explicit["confirmation_id"] != automatic["confirmation_id"]
        with pytest.raises(ValueError, match="current exact preview"):
            service.execute_plex_sync(
                paths,
                confirmation_id=automatic["confirmation_id"],
                automatic_followup=True,
                check_catalog=True,
                **options,
            )
        for preview, followup in ((automatic, False), (manual, True)):
            with pytest.raises(ValueError, match="current exact preview"):
                service.execute_plex_sync(
                    paths,
                    confirmation_id=preview["confirmation_id"],
                    automatic_followup=followup,
                    **options,
                )
    assert plex.requests["scan_request"] == 0


def test_automatic_followup_batches_thirty_renames_by_folder(tmp_path: Path) -> None:
    scenario = build_scenario(tmp_path / "batch-followup-library", (10, 10, 10))
    clock = FakeClock()
    plex = plex_for(scenario, clock)
    tags = next(iter(scenario.disk.values()))
    for index in range(150_000 - len(plex.tracks)):
        plex.index(f"/music/Synthetic catalog/{index:06d}.mp3", tags, keep_date=True)
    with benchmark_service(tmp_path / "batch-followup", scenario, plex, clock) as (service, _ops):
        watermark = service._configured_plex()[1].latest_track_rating_key("1")
        targets = list(scenario.targets)
        options = {
            "scan_roots": _scan_roots(scenario),
            "scan_required": True,
            "new_items_after": watermark,
            "pending_discovery": targets,
            "automatic_followup": True,
        }
        started = clock.monotonic()
        preview = service.preview_plex_sync(targets, **options)
        assert clock.monotonic() - started < 5.0
        result = service.execute_plex_sync(
            targets, confirmation_id=preview["confirmation_id"], **options
        )

    assert result["verification"]["counts"]["synchronized"] == 30
    assert plex.requests["scan_request"] == 3
    assert plex.requests["catalog_pass"] == plex.requests["catalog_page"] == 0
    assert plex.requests["file_query"] == 0


def test_automatic_followup_finds_a_renamed_file_without_a_watermark(tmp_path: Path) -> None:
    scenario = build_scenario(tmp_path / "no-watermark-library", (1,))
    clock = FakeClock()
    plex = plex_for(scenario, clock)
    with benchmark_service(tmp_path / "no-watermark", scenario, plex, clock) as (service, _ops):
        preview, result = _sync(service, scenario, hints=True, automatic_followup=True)

    assert preview["preview"]["pending_discovery_count"] == 1
    assert result["verification"]["counts"]["synchronized"] == 1
    assert plex.requests["scan_request"] == 1
    assert plex.requests["file_query"] > 0


def test_a_failed_listing_falls_back_to_the_path_lookups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.plex_integration import PlexClient, PlexIntegrationError

    def broken(*_args: object, **_kwargs: object) -> object:
        raise PlexIntegrationError("Plex returned an invalid track response.")

    monkeypatch.setattr(PlexClient, "list_tracks_added_after", broken)
    scenario = build_scenario(tmp_path / "broken-library", (2, 1))
    clock = FakeClock()
    plex = plex_for(scenario, clock)
    with benchmark_service(tmp_path / "broken", scenario, plex, clock) as (service, _ops):
        targets = list(scenario.targets)
        for path, tags in scenario.disk.items():
            if path not in {track["file"] for track in plex.tracks.values()}:
                plex.index(path, tags, keep_date=True)
        comparison = service.compare_plex(targets, new_items_after="1")

    assert comparison["counts"]["synchronized"] == 3
    assert comparison["lookup_performance"]["new_item_listing_complete"] is False
    assert plex.requests["file_query"] >= 1


def test_pending_discovery_needs_a_scan_that_covers_the_file(tmp_path: Path) -> None:
    scenario = build_scenario(tmp_path / "cover-library", (1, 1))
    clock = FakeClock()
    plex = plex_for(scenario, clock)
    first, second = scenario.targets
    with benchmark_service(tmp_path / "cover", scenario, plex, clock) as (service, _ops):
        preview = service.preview_plex_sync(
            [first, second],
            scan_roots=[first.parent],
            scan_required=True,
            pending_discovery=[first, second],
        )
        unscanned = service.preview_plex_sync(
            [first], scan_required=False, pending_discovery=[first]
        )

    items = {item["source_path"]: item for item in preview["preview"]["comparisons"]}
    assert items[str(first)].get("lookup") == "pending_discovery"
    # The second file's folder is not scanned: it keeps its lookup.
    assert "lookup" not in items[str(second)]
    assert preview["preview"]["pending_discovery_count"] == 1
    assert "lookup" not in unscanned["preview"]["comparisons"][0]


def test_unchanged_identities_do_not_rewrite_the_cache_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenario = build_scenario(tmp_path / "cache-library", (3,))
    clock = FakeClock()
    plex = plex_for(scenario, clock)
    for path, tags in scenario.disk.items():
        if path not in {track["file"] for track in plex.tracks.values()}:
            plex.index(path, tags, keep_date=True)
    with benchmark_service(tmp_path / "cache", scenario, plex, clock) as (service, _ops):
        writes: list[int] = []
        original = service._persist_plex_path_identity_cache

        def counting() -> None:
            writes.append(1)
            original()

        monkeypatch.setattr(service, "_persist_plex_path_identity_cache", counting)
        targets = list(scenario.targets)
        service.compare_plex(targets)
        first = len(writes)
        for _ in range(3):
            service.compare_plex(targets)
        later = len(writes) - first
        # Two days on, a confirmation refreshes the expiry on disk once.
        two_days_on = real_time.time() + 2 * 24 * 3600
        monkeypatch.setattr(automation_module.time, "time", lambda: two_days_on, raising=False)
        service.compare_plex(targets)
        service.compare_plex(targets)
        refreshed = len(writes) - first - later

    assert first == 1
    # The same identities confirmed three times more: the 35 MB file is not rewritten...
    assert later == 0
    # ...until their expiry on disk is a day stale.
    assert refreshed == 1


def test_stage_seconds_add_up_each_stage() -> None:
    events = [
        {"stage": "scanning", "elapsed_seconds": 0.0},
        {"stage": "scanning", "elapsed_seconds": 5.0},
        {"stage": "resolving", "elapsed_seconds": 10.0},
        {"stage": "scanning", "elapsed_seconds": 12.0},
        {"stage": "completed", "elapsed_seconds": 20.0},
        "ignored",
    ]

    assert _plex_stage_seconds(events) == {
        "scanning": 18.0,
        "resolving": 2.0,
        "completed": 0.0,
    }
    assert _plex_stage_seconds(None) == {}


def test_an_extension_needs_recent_progress_and_stops_at_the_hard_bound() -> None:
    probe = _PlexConvergenceProbe([Path("a")], lambda chunk: set())

    assert _extended_scan_deadline(probe, now=400, grace_seconds=120, hard_deadline=2_000) is None
    probe.last_progress_at = 350.0
    assert _extended_scan_deadline(probe, now=400, grace_seconds=120, hard_deadline=2_000) == 470
    assert _extended_scan_deadline(probe, now=400, grace_seconds=120, hard_deadline=420) == 420
    assert _extended_scan_deadline(probe, now=480, grace_seconds=120, hard_deadline=2_000) is None
    assert _extended_scan_deadline(probe, now=400, grace_seconds=0, hard_deadline=2_000) is None
    assert _extended_scan_deadline(None, now=400, grace_seconds=120, hard_deadline=2_000) is None
