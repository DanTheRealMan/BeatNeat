"""0.7.96 part B: the post-scan sweep. Later Plex scans (one of them a scan of a whole
personal-collection folder) filed written tracks under "Ice MC" in
containers titled after other acts' albums ("No match for hash" -> "Found existing artist by name"
-> "Creating album ... for artist 'Ice MC'"), and no tool step checked them again. The sweep checks
the tracks Plex created above its watermark and repairs the misfiled ones. A fake Plex only."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0749_plex_album_splits import SplittingPlex, _service
from tests.unit.automation.test_v0796b_plex_regroup import ModuleTime

import beatneat.automation.plex_regroup_operations as regroup_module
import beatneat.automation.service as service_module
from beatneat.automation.plex_scan_sweep_operations import PlexScanSweepMonitor

FOLDER = "Alex's Music/80s Hits"
FILES: dict[str, dict[str, Any]] = {
    f"{FOLDER}/Huey Lewis and the News - I Want a New Drug.mp3": {
        "title": "I Want a New Drug",
        "artist": "Huey Lewis and the News",
        "album_artist": "Huey Lewis and the News",
        "album": "Sports",
        "date": "1983-09-13",
    },
    f"{FOLDER}/Tears for Fears - Shout.mp3": {
        "title": "Shout",
        "artist": "Tears for Fears",
        "album_artist": "Tears for Fears",
        "album": "Songs from the Big Chair",
        "date": "1985-02-25",
    },
}


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    # The sweep's resync polls Plex through the service, which waits between comparisons.
    monkeypatch.setattr(regroup_module, "time", ModuleTime(lambda _seconds: None))
    monkeypatch.setattr(service_module, "time", ModuleTime(lambda _seconds: None))
    monkeypatch.setattr(regroup_module, "SCAN_WAIT_SECONDS", 0.0)


def _newest_first(plex: SplittingPlex) -> None:
    """Plex's ``sort=id:desc`` track listing, paged by the container headers."""

    original = plex._handle

    def handle(
        method: str, path: str, query: dict[str, list[str]], headers: Mapping[str, str]
    ) -> bytes:
        if (
            method == "GET"
            and path == "/library/sections/1/all"
            and query.get("type") == ["10"]
            and query.get("sort") == ["id:desc"]
        ):
            keys = sorted(plex.tracks, key=int, reverse=True)
            start = int(headers.get("X-Plex-Container-Start", "0"))
            size = int(headers.get("X-Plex-Container-Size", "50"))
            return plex._container(
                [plex._track_item(key) for key in keys[start : start + size]], sizes=False
            )
        return original(method, path, query, headers)

    plex._handle = handle  # type: ignore[method-assign]


def _paths(library: Path) -> list[Path]:
    return [library / Path(relative) for relative in FILES]


def _synchronized_shout(plex: SplittingPlex, library: Path) -> None:
    tears = plex.artist("Tears for Fears")
    plex.track(plex.album(tears, "Songs from the Big Chair"), _paths(library)[1])


def _later_scan_misfiles_huey(plex: SplittingPlex, library: Path) -> str:
    ice = plex.artist("Ice MC", guid="plex://artist/ice-mc")
    return plex.track(plex.album(ice, "Bananarama"), _paths(library)[0])


def _container(plex: SplittingPlex, path: Path) -> tuple[str, str]:
    album = plex.albums[plex.album_of(path)]
    return album["title"], plex.artists[album["artist"]]["title"]


def test_the_sweep_repairs_what_a_later_scan_misfiled(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, FILES, plex_sync_mode="automatic")
    try:
        _newest_first(plex)
        _synchronized_shout(plex, library)
        sweep = service._plex_scan_sweep()
        first = service.invoke("plex.post_scan_sweep.preview", {})
        recorded = service.invoke(
            "plex.post_scan_sweep.execute", {"confirmation_id": first["confirmation_id"]}
        )
        huey_key = _later_scan_misfiles_huey(plex, library)
        preview = service.invoke("plex.post_scan_sweep.preview", {})
        result = service.invoke(
            "plex.post_scan_sweep.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        after = _container(plex, _paths(library)[0])
        state = sweep.state()
        again = service.invoke("plex.post_scan_sweep.preview", {})
    finally:
        service.close()

    assert first["status"] == "no_watermark"
    assert recorded["status"] == "watermark_recorded"
    assert preview["status"] == "checked" and preview["new_tracks"] == 1
    assert preview["repair_paths"] == [str(_paths(library)[0])]
    assert preview["counts"] == {"misfiled": 1}
    assert result["mode"] == "repair" and "resync" in result
    assert after == ("Sports", "Huey Lewis and the News")
    assert int(state["watermark"]) >= int(huey_key)
    assert state["last_summary"]["repaired"] == 1
    assert again["status"] == "nothing_new"


def test_report_only_lists_and_moves_the_watermark(tmp_path: Path) -> None:
    service, library, plex = _service(
        tmp_path, FILES, plex_sync_mode="automatic", plex_post_scan_sweep="report"
    )
    try:
        _newest_first(plex)
        _synchronized_shout(plex, library)
        service.invoke(
            "plex.post_scan_sweep.execute",
            {
                "confirmation_id": service.invoke("plex.post_scan_sweep.preview", {})[
                    "confirmation_id"
                ]
            },
        )
        _later_scan_misfiles_huey(plex, library)
        preview = service.invoke("plex.post_scan_sweep.preview", {})
        result = service.invoke(
            "plex.post_scan_sweep.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        after = _container(plex, _paths(library)[0])
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke("plex.post_scan_sweep.execute", {"confirmation_id": "nope"})
    finally:
        service.close()

    assert result["mode"] == "report"
    assert result["report_reason"] == "The check after a Plex scan is set to report only."
    assert after == ("Bananarama", "Ice MC")
    assert plex.reparent_edits == []


def test_manual_plex_sync_reports_instead_of_repairing(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, FILES, plex_sync_mode="manual")
    try:
        _newest_first(plex)
        _synchronized_shout(plex, library)
        watermark = max(plex.tracks, key=int)
        _later_scan_misfiles_huey(plex, library)
        preview = service.invoke("plex.post_scan_sweep.preview", {"after_rating_key": watermark})
        result = service.invoke(
            "plex.post_scan_sweep.execute",
            {"confirmation_id": preview["confirmation_id"], "after_rating_key": watermark},
        )
    finally:
        service.close()

    assert result["mode"] == "report"
    assert "requires a confirmed manual sync" in result["report_reason"]
    assert plex.reparent_edits == []


def test_the_monitor_ticks_only_when_the_server_is_free(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, FILES, plex_sync_mode="automatic")
    try:
        _newest_first(plex)
        _synchronized_shout(plex, library)
        sweep = service._plex_scan_sweep()
        service._may_sweep_plex = lambda: False  # type: ignore[method-assign]
        busy = sweep.tick()
        service._may_sweep_plex = lambda: True  # type: ignore[method-assign]
        recorded = sweep.tick()
        idle = sweep.tick()
        _later_scan_misfiles_huey(plex, library)
        swept = sweep.tick()
        after = _container(plex, _paths(library)[0])
        off_settings = service._settings().model_copy(update={"plex_post_scan_sweep": "off"})
        service._settings = lambda: off_settings  # type: ignore[method-assign]
        off = sweep.tick()
    finally:
        service.close()

    assert busy is None
    assert recorded is not None and recorded["status"] == "watermark_recorded"
    assert idle == {"status": "nothing_new", "watermark": recorded["watermark_after"]}
    assert swept is not None and swept["mode"] == "repair"
    assert after == ("Sports", "Huey Lewis and the News")
    assert off is None


def test_the_monitor_thread_steps_and_pauses() -> None:
    ticks: list[int] = []
    paused = {"value": True}
    monitor = PlexScanSweepMonitor(
        tick=lambda: ticks.append(1) or {"status": "nothing_new"},
        paused=lambda: paused["value"],
        poll_seconds=5.0,
    )
    monitor.step()
    paused["value"] = False
    monitor.step()

    assert ticks == [1]
    assert monitor.status() == {"running": False, "ticks": 1, "last_outcome": "nothing_new"}
    monitor.start()
    assert monitor.stop(timeout=5.0)
