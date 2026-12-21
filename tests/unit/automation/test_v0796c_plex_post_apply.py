"""0.7.96 part C: the Plex tail of a Full Auto batch (P3-2).

Example (follow-up f, 0.7.94's F9 timing receipt): a 21-track rest batch (15
written) spent 305.6 s on Plex after its last write (20.4 s per written track) and the job's plex
step 568.6 s more. A code audit of the Plex tail showed the tail to be a fixed
per-batch cost (median 178 s): two 45 s re-check sleeps, an Artist-enrichment wait on Plex's
library-wide busy flag (up to 300 s), and syncs repeating differences Plex's agent keeps
("Harry Nilsson" for files billed "Nilsson"), although the tranche's plex step compares every
written file afterwards.

These tests measure the tail on a simulated Plex with Plex's timing on a virtual clock
(``tests/unit/automation/plex_simulation.py``; a busy library that keeps its flag set two
minutes after a scan or an Artist refresh): the same files and Plex state, 0.7.95's behaviour
(``tranche_plex_rechecks`` per_batch, ``plex_artist_wait`` flag, ``plex_retry_kept_differences``
every_pass, ``plex_poster_upload`` per_track) against 0.7.96's defaults, one setting at a time
and all together. Run with ``-s`` to see the figures (the hand-off quotes them).
"""

from __future__ import annotations

import io
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TPE2
from PIL import Image
from tests.unit.automation.plex_path_cases import plex_path_cases
from tests.unit.automation.plex_simulation import SimulatedPlex, VirtualClock
from tests.unit.automation.test_v0721_renamed_reverification import _PortablePlexPathMapper

import beatneat.automation.service as automation_module
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.plex_batch_memory import KeptDifferences
from beatneat.automation.service import (
    AutomationService,
    _combine_plex_lane_results,
    _plex_poster_recheck_paths,
    _PlexScanWatch,
)

_OLD_SETTINGS = {
    "tranche_plex_rechecks": "per_batch",
    "plex_artist_wait": "flag",
    "plex_retry_kept_differences": "every_pass",
    "plex_poster_upload": "per_track",
}


def _cover(colour: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), colour).save(buffer, format="JPEG")
    return buffer.getvalue()


def _tag(path: Path, values: dict[str, str], cover: bytes) -> None:
    tags = ID3(path)
    tags.delall("APIC")
    tags.add(TIT2(encoding=3, text=[values["title"]]))
    tags.add(TPE1(encoding=3, text=[values["artist"]]))
    tags.add(TPE2(encoding=3, text=[values["album_artist"]]))
    tags.add(TALB(encoding=3, text=[values["album"]]))
    tags.add(TDRC(encoding=3, text=[values["date"]]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Front", data=cover))
    tags.save(path, v2_version=3)


@dataclass
class Batch:
    service: AutomationService
    plex: SimulatedPlex
    clock: VirtualClock
    renamed: list[Path]
    stable: list[Path]
    folders: list[Path]
    syncs: list[int]

    @property
    def written(self) -> list[Path]:
        return [*self.renamed, *self.stable]


@contextmanager
def opened_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Batch]:
    """Follow-up f's batch in miniature: four renamed files of one folder (two billed
    "Nilsson", whose Plex album artist the agent keeps as "Harry Nilsson"), eight path-stable
    files of two albums whose album, date and cover changed."""

    tmp_path.mkdir(parents=True, exist_ok=True)
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-tail")
    service = AutomationService.open(seeded.app_paths)
    root = seeded.media_directory
    clock = VirtualClock()
    plex = SimulatedPlex(
        clock,
        windows_root=root,
        agent_artists={"Nilsson": "Harry Nilsson"},
        # A busy library: the flag stays set two minutes after a scan or an Artist refresh.
        flag_tail_seconds=120.0,
        artist_refresh_seconds=120.0,
    )
    renamed: list[Path] = []
    stable: list[Path] = []
    for folder, count in (("A", 4), ("B", 4), ("C", 4)):
        (root / folder).mkdir()
        new_cover = _cover({"A": (200, 30, 30), "B": (30, 200, 30), "C": (30, 30, 200)}[folder])
        for index in range(1, count + 1):
            target = root / folder / f"{folder}{index} - Song {index}.mp3"
            shutil.copyfile(seeded.source_path, target)
            billed = "Nilsson" if folder == "A" and index <= 2 else f"Act {folder}"
            values = {
                "title": f"Song {folder}{index}",
                "artist": billed,
                "album_artist": billed,
                "album": f"Album {folder}",
                "date": "1971",
            }
            _tag(target, values, new_cover)
            if folder == "A":
                # Renamed by the write: Plex lists the old file until a scan finds the new one.
                plex.add(
                    root / folder / f"old {index}.mp3",
                    values={**values, "artist": f"Harry {billed}", "album_artist": "Old Act"},
                    poster=_cover((90, 90, 90)),
                )
                renamed.append(target)
            else:
                # B: a new album, date and cover; C: a corrected track artist (the sync then
                # refreshes the Artist entry and waits for it) and a cover for an album Plex
                # shows without a poster (each track's first pass uploads it to the album).
                plex.add(
                    target,
                    values=(
                        {**values, "album": f"Old Album {folder}", "date": "1980"}
                        if folder == "B"
                        else {**values, "artist": f"{billed} (old)"}
                    ),
                    poster=_cover((10, 10, 10)) if folder == "B" else None,
                )
                stable.append(target)
    service.scan(selected_files=[*renamed, *stable])
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_sync_mode": "automatic",
            "plex_refresh_metadata": True,
            "plex_library_key": "1",
            "plex_windows_root": str(root),
            "plex_server_root": "/music",
        }
    )
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: plex)
    monkeypatch.setattr(automation_module, "time", clock)
    # The real settle delay (the test suite's conftest sets 0).
    monkeypatch.setattr(AutomationService, "plex_artwork_recheck_delay_seconds", 45.0)
    syncs: list[int] = []
    original = service.execute_plex_sync

    def counted(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        syncs.append(len(paths))
        return original(paths, **kwargs)

    monkeypatch.setattr(service, "execute_plex_sync", counted)
    try:
        yield Batch(service, plex, clock, renamed, stable, [root / "A"], syncs)
    finally:
        service.close()


def _tail(batch: Batch, *, deferred: bool) -> dict[str, Any]:
    """The Plex work after a batch's last write, as ``_execute_full_auto_in_scope`` runs it,
    then what the tranche job's plex step adds for it."""

    service, clock = batch.service, batch.clock
    settings = service._settings()
    watch = _PlexScanWatch(activity_memory=service._plex_activity_memory)
    started = clock.monotonic()
    post = service._automatic_plex_after_full_auto(
        stable_paths=list(batch.stable),
        renamed_paths=list(batch.renamed),
        scan_roots=list(batch.folders),
        event_callback=None,
        is_cancelled=None,
        restricted_fields_by_path=None,
        regroup_stable_paths=[],
        scan_watch=watch,
    )
    assert isinstance(post, dict)
    lanes: dict[str, dict[str, Any] | None] = {}
    post_lanes = post.get("lanes")
    if isinstance(post_lanes, dict):
        lanes.update({name: lane for name, lane in post_lanes.items() if isinstance(lane, dict)})
    else:
        lanes["post_apply"] = post
    regroup = post.get("renamed_regroup")
    combined = _combine_plex_lane_results(lanes)
    renamed = list(batch.renamed)
    metadata = list(
        dict.fromkeys(
            [*(Path(path) for path in regroup.get("checked_paths", [])), *renamed]
            if isinstance(regroup, dict)
            and regroup.get("status") not in {"skipped", "failed", "cancelled"}
            else renamed
        )
    )
    posters = _plex_poster_recheck_paths(list(batch.written), combined)
    if not deferred:
        service._delayed_plex_rechecks(
            artwork_paths=posters,
            metadata_paths=metadata,
            metadata_fields_by_path=None,
            is_cancelled=None,
            renamed_paths=renamed,
            scan_watch=watch,
            second_poster_recheck=settings.plex_second_poster_recheck,
            verdict_at=watch.lanes_finished_at,
        )
    tail_seconds = clock.monotonic() - started
    # The tranche's plex step: when the batch deferred its re-checks (plex_step), one settle
    # delay after the lanes' verdict (the record of the items and the step's start take about a
    # second; the regroup pass ran meanwhile), then in both flows the check of every written
    # file (posters included) and the re-sync of those that differ.
    step_started = clock.monotonic()
    delay = service._plex_recheck_delay_seconds()
    if deferred:
        assert watch.lanes_finished_at is not None
        clock.sleep(max(0.0, delay - (clock.monotonic() + 1.0 - watch.lanes_finished_at)))
    check = service.compare_plex(list(batch.written), verify_artwork_content=True)
    different = [
        Path(str(item["source_path"]))
        for item in check["items"]
        if item.get("status") in {"different", "not_in_plex"}
    ]
    if different:
        service._automatic_plex_after_apply(different, scan_required=False)
    step_seconds = clock.monotonic() - step_started
    written = len(batch.written)
    return {
        "tail_seconds": round(tail_seconds, 1),
        "plex_step_seconds": round(step_seconds, 1),
        "total_seconds": round(tail_seconds + step_seconds, 1),
        "tail_per_track": round(tail_seconds / written, 2),
        "total_per_track": round((tail_seconds + step_seconds) / written, 2),
        "poster_uploads": batch.plex.requests["set_item_artwork"],
        "artist_refreshes": batch.plex.requests["refresh_item"],
        "syncs": len(batch.syncs),
        "requests": sum(batch.plex.requests.values()),
        "kept": watch.kept_differences.document(),
        "final_differences": sorted(
            str(Path(str(item["source_path"])).name)
            for item in service.compare_plex(list(batch.written), verify_artwork_content=False)[
                "items"
            ]
            if item.get("status") != "synchronized"
        ),
    }


def test_the_defaults_cut_the_tail_and_keep_the_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results: dict[str, dict[str, Any]] = {}
    for name, settings, deferred in (
        ("0.7.95", _OLD_SETTINGS, False),
        ("plex_step", {**_OLD_SETTINGS, "tranche_plex_rechecks": "plex_step"}, True),
        ("artist follow_activity", {**_OLD_SETTINGS, "plex_artist_wait": "follow_activity"}, False),
        (
            "kept once_per_batch",
            {**_OLD_SETTINGS, "plex_retry_kept_differences": "once_per_batch"},
            False,
        ),
        ("poster once_per_album", {**_OLD_SETTINGS, "plex_poster_upload": "once_per_album"}, False),
        ("0.7.96 defaults", {}, True),
    ):
        folder = tmp_path / name.replace(" ", "-").replace(".", "")
        with opened_batch(folder, monkeypatch) as opened:
            opened.service.update_settings(settings)
            results[name] = _tail(opened, deferred=deferred)
    for name, result in results.items():
        print(f"\n{name}: {result}")
    old, new = results["0.7.95"], results["0.7.96 defaults"]
    # The same Plex state at the end: only the agent-kept album artists differ, as before.
    assert new["final_differences"] == old["final_differences"]
    assert new["final_differences"] == ["A1 - Song 1.mp3", "A2 - Song 2.mp3"]
    # Each setting alone shortens the tail or the work, and none changes the outcome.
    for name in ("plex_step", "kept once_per_batch"):
        assert results[name]["tail_seconds"] < old["tail_seconds"], name
        assert results[name]["final_differences"] == old["final_differences"], name
    assert results["kept once_per_batch"]["syncs"] < old["syncs"]
    assert results["poster once_per_album"]["poster_uploads"] < old["poster_uploads"]
    assert new["poster_uploads"] < old["poster_uploads"]
    # Together: the batch's tail drops to a fraction; the tranche (tail and plex step) is
    # shorter by at least the two settle delays it no longer sleeps per batch.
    assert new["tail_seconds"] <= old["tail_seconds"] / 3
    assert new["total_seconds"] <= old["total_seconds"] - 60


@plex_path_cases
def test_kept_differences_are_remembered_only_while_plex_keeps_them(case_variant: bool) -> None:
    kept = KeptDifferences()
    path = "C:/Music/A/Nilsson - Coconut.mp3"
    verification = {
        "items": [
            {
                "source_path": path,
                "status": "different",
                "differences": {"album_artist": ["Nilsson", "Harry Nilsson"]},
            },
            {"source_path": "C:/Music/A/other.mp3", "status": "synchronized", "differences": {}},
        ]
    }
    assert kept.note(verification, attempted_fields=lambda _source: {"album_artist"}) == 1
    same = {
        "source_path": path.upper() if case_variant else path,
        "status": "different",
        "differences": {"album_artist": ["Nilsson", "Harry Nilsson"]},
    }
    assert kept.kept(same, {"album_artist", "album"})
    # Plex re-filed it under another album artist: a new difference, repaired again.
    moved = {**same, "differences": {"album_artist": ["Nilsson", "Kid Ory"]}}
    assert not kept.kept(moved, {"album_artist"})
    # Another difference besides the kept one is repaired too.
    more = {**same, "differences": {**same["differences"], "album": ["A", "B"]}}
    assert not kept.kept(more, {"album_artist", "album"})
    # A field the sync was not allowed to send is never remembered as kept.
    assert kept.note(verification, attempted_fields=lambda _source: {"title"}) == 0
    assert not kept.kept(same, {"album_artist"})
    # A track that converged is forgotten.
    kept.note(verification, attempted_fields=lambda _source: {"album_artist"})
    kept.note(
        {"items": [{"source_path": path, "status": "synchronized", "differences": {}}]},
        attempted_fields=lambda _source: {"album_artist"},
    )
    assert not kept.kept(same, {"album_artist"})


def test_the_artist_wait_follows_plex_activity_in_a_busy_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch whose only Plex edits are track artists of path-stable files: no other wait of
    the batch converges, so 0.7.95's Artist-enrichment wait waited for the library-wide busy
    flag (here two minutes; a real server up to the 300 s cap); following Plex's activity list it
    ends a few seconds after Plex lists no scan."""

    results: dict[str, dict[str, Any]] = {}
    for name, wait in (("flag", "flag"), ("follow_activity", "follow_activity")):
        with opened_batch(tmp_path / name, monkeypatch) as opened:
            opened.service.update_settings({**_OLD_SETTINGS, "plex_artist_wait": wait})
            # This server has seen Plex list its scans before (as a running server has).
            opened.service._plex_activity_memory.mark((opened.plex.server_url, "1"))
            opened.renamed.clear()
            opened.folders.clear()
            opened.stable[:] = [path for path in opened.stable if path.parent.name == "C"]
            results[name] = _tail(opened, deferred=False)
    for name, result in results.items():
        print(f"artist wait {name}: {result}")
    flag, follow = results["flag"], results["follow_activity"]
    assert flag["artist_refreshes"] == follow["artist_refreshes"] == 1
    assert follow["final_differences"] == flag["final_differences"] == []
    assert follow["tail_seconds"] <= flag["tail_seconds"] - 60
