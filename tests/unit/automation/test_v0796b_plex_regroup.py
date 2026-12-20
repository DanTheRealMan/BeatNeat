"""0.7.96 part B: Plex regrouping after tag writes (follow-up g: LaserLight Digital's
Halloween Sound Effects, each track in its own one-track container under "[unknown]") and the
Plex check's album splits in detail (follow-up f finding 3). A fake Plex only."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0749_plex_album_splits import SplittingPlex, _service

import beatneat.automation.plex_regroup_operations as regroup_module
from beatneat.automation.service import AutomationService

ALBUM = "Halloween Sound Effects"
LABEL = "LaserLight Digital"
TITLES = ("Witch Cackle", "Creaking Door", "Thunder")


class ModuleTime:
    """The ``time`` the module under test sees: ``sleep`` replaced, the rest the real module.

    Patching ``time.sleep`` itself would reach every thread of the process (under xdist, the
    threads other tests left running), so only the regroup module's ``time`` name is replaced.
    """

    def __init__(self, sleep: Callable[[float], object]) -> None:
        self.sleep = sleep

    def __getattr__(self, name: str) -> Any:
        return getattr(time, name)


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(regroup_module, "time", ModuleTime(lambda _seconds: None))
    monkeypatch.setattr(regroup_module, "SCAN_WAIT_SECONDS", 0.0)


def _files() -> dict[str, dict[str, Any]]:
    return {
        f"Halloween/{LABEL} - {title}.mp3": {
            "title": title,
            "artist": LABEL,
            "album_artist": LABEL,
            "album": ALBUM,
            "date": "1999",
            "track": index,
        }
        for index, title in enumerate(TITLES, start=1)
    }


def _paths(library: Path) -> list[Path]:
    return [library / "Halloween" / f"{LABEL} - {title}.mp3" for title in TITLES]


def _one_track_containers(plex: SplittingPlex, library: Path, *, exact: bool) -> list[str]:
    unknown = plex.artist("[unknown]")
    paths = _paths(library)
    keys = []
    first = 0
    if exact:
        label = plex.artist(LABEL, guid="plex://artist/laserlight")
        album = plex.album(label, ALBUM, guid="plex://album/halloween", year=1999)
        plex.track(album, paths[0])
        keys.append(album)
        first = 1
    for path in paths[first:]:
        album = plex.album(unknown, ALBUM)
        plex.track(album, path)
        keys.append(album)
    return keys


def test_one_track_containers_are_merged_into_the_album_the_tags_name(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, _files())
    try:
        containers = _one_track_containers(plex, library, exact=True)
        paths = _paths(library)
        check = service.plex_check(paths)
        preview = service.invoke("plex.regroup.preview", {"paths": [str(path) for path in paths]})
        result = service.invoke(
            "plex.regroup.execute",
            {"paths": [str(path) for path in paths], "confirmation_id": preview["confirmation_id"]},
        )
        journal = service.invoke("plex.regroup.journal", {"run_id": result["run_id"]})
        held = {plex.album_of(path) for path in paths}
        undone = service.invoke("plex.regroup.undo", {"run_id": result["run_id"]})
        after_undo = {plex.album_of(path) for path in paths}
    finally:
        service.close()

    splits = check["album_splits"]
    assert splits and splits[0]["containers"][0]["guid"]
    assert "original_date_frames" in splits[0]["containers"][0]
    assert splits[0]["next_step"]["operation"] == "plex.regroup.preview"
    (album,) = preview["albums"]
    assert album["target_choice"] == "exact"
    assert album["target"]["rating_key"] == containers[0]
    assert sorted(container["rating_key"] for container in album["merge"]) == sorted(containers[1:])
    assert result["counts"] == {"MERGED": 1}
    assert held == {containers[0]}
    assert plex.merges[0][0] == containers[0]
    assert sorted(plex.merges[0][1]) == sorted(containers[1:])
    (entry,) = journal["entries"]
    assert entry["state"] == "MERGED"
    assert entry["started"]["target"]["guid"] == "plex://album/halloween"
    assert undone["results"][0]["state"] == "UNDONE"
    assert len(after_undo) == 3  # each moved track back in a container named as before


def test_a_title_only_target_and_a_shared_container(tmp_path: Path) -> None:
    # 0.8.0's refusal (plex_regroup_shared_containers = refuse); 0.8.1's default moves the
    # album's track out of the shared container instead
    # (tests/unit/automation/test_v0801_regroup_shared_containers.py).
    service, library, plex = _service(tmp_path, _files(), plex_regroup_shared_containers="refuse")
    try:
        containers = _one_track_containers(plex, library, exact=False)
        paths = _paths(library)
        # The last container also holds another album's track: never merged.
        other = library / "Halloween" / "Other.mp3"
        from tests.unit.automation.test_v0749_plex_album_splits import write_mp3

        write_mp3(other, title="Other", artist="Someone", album_artist="Someone", album="Other")
        plex.track(containers[-1], other)
        preview = service.invoke("plex.regroup.preview", {"paths": [str(path) for path in paths]})
    finally:
        service.close()

    (album,) = preview["albums"]
    assert album["target_choice"] == "title_only"
    refused = {item["rating_key"]: item["reason"] for item in album["refused"]}
    assert refused.get(containers[-1]) == "shared_container"


def test_a_missing_album_is_reported_with_the_folder_round_trip(tmp_path: Path) -> None:
    # Tracks in "[unknown]"'s "Spooky" are tracks whose tags Plex did not take; reported only
    # here (plex_regroup_ignored_tags = report), the album without a container is reported.
    service, library, plex = _service(
        tmp_path,
        _files(),
        plex_regroup_missing_album="report",
        plex_regroup_ignored_tags="report",
    )
    try:
        unknown = plex.artist("[unknown]")
        for path in _paths(library):
            plex.track(plex.album(unknown, "Spooky"), path)
        preview = service.invoke(
            "plex.regroup.preview", {"paths": [str(path) for path in _paths(library)]}
        )
    finally:
        service.close()

    (album,) = preview["albums"]
    assert album["status"] == "target_missing"
    assert "never renames" in album["advice"]
    assert preview["executable"] is False


def test_the_resync_regroups_after_its_sync(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, _files())
    try:
        containers = _one_track_containers(plex, library, exact=True)
        paths = _paths(library)
        regroup = service._plex_regroup().after_resync(paths, origin="test")
        off: AutomationService = service
        settings = off._settings().model_copy(update={"plex_regroup_after_write": "off"})
        off._settings = lambda: settings  # type: ignore[method-assign]
        nothing = off._plex_regroup().after_resync(paths, origin="test")
    finally:
        service.close()

    assert regroup is not None and regroup["mode"] == "regroup"
    assert regroup["result"]["counts"] == {"MERGED": 1}
    assert {plex.album_of(path) for path in paths} == {containers[0]}
    assert nothing is None
