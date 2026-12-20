"""Review probes for 0.8.65 "Plex after Apply": Plex history across two moves and a stopped batch.

Written by the independent reviewer of ``codex/v08x-0865-plex-apply`` (head ``46604e356``).
Tests named ``test_probe_`` fail on that head and show a finding; tests named ``test_check_``
pass and record what was checked and found sound.

Synthetic files, a temporary database and the in-process fake Plex of the Apply-safety tests;
no Plex is contacted.
"""

from __future__ import annotations

from os.path import commonpath
from pathlib import Path

import pytest
from tests.unit.automation import test_v0865_plex_history_repair as repair_tests
from tests.unit.automation.test_v0863_rolled_back_approvals import _library as approved_library
from tests.unit.automation.test_v0865_plex_history_repair import Mapper, UserDataPlex, _Library
from tests.unit.automation.test_v0865_stopped_batch_undo import _stopped_batch

from beatneat.application.plex_integration import PlexClient
from beatneat.ui.plex_sync_controller import _HistoryCaptureFence

# The Apply-safety tests' fixture: a service, a music folder and the fake Plex.
library = repair_tests.library


def _verified(path: Path, rating_key: str) -> dict[str, object]:
    """What a Plex synchronization hands the two carries once it has found ``path``."""

    return {"items": [{"source_path": str(path), "rating_key": rating_key}]}


def _carry(library: _Library, path: Path, rating_key: str) -> None:
    """The end of ``AutomationService._execute_plex_sync``: the playlist carry, then the
    ratings and plays carry, for the files the synchronization verified."""

    service = library.service
    service._plex_playlists().apply_after_sync(_verified(path, rating_key))
    service._rename_user_data().apply_after_sync(_verified(path, rating_key))


def _first_move(library: _Library) -> Path:
    """One Apply renames a rated, played, playlisted song; Plex indexes the new file."""

    old = library.song("Old Name.mp3", "201", playlist="10")
    with library.service._plex_playlists().scope([old], operation_kind="review.apply") as carry:
        receipt = library.write(old, "Renamed/First Name.mp3")
        carry.moved(receipt.source_path, receipt.target_path)
    library.indexed("201", "305", receipt.target_path)
    return receipt.target_path


def _second_move(library: _Library, first: Path, *, carry_lands: str) -> Path:
    """A second Apply renames the file again. ``carry_lands`` says when the first move's
    carry runs: ``before`` the second Apply starts, ``between`` its capture and its move, or
    ``after`` it finished (what the fence in the desktop is meant to guarantee)."""

    service = library.service
    if carry_lands == "before":
        _carry(library, first, "305")
    with service._plex_playlists().scope([first], operation_kind="review.apply") as carry:
        if carry_lands == "between":
            _carry(library, first, "305")
        receipt = library.write(first, "Renamed/Second Name.mp3")
        carry.moved(receipt.source_path, receipt.target_path)
    library.indexed("305", "410", receipt.target_path)
    _carry(library, receipt.target_path, "410")
    return receipt.target_path


@pytest.mark.parametrize("carry_lands", ["before", "after"])
def test_check_a_second_move_keeps_plex_history_when_the_first_carry_is_not_in_its_way(
    library: _Library, carry_lands: str
) -> None:
    first = _first_move(library)

    _second_move(library, first, carry_lands=carry_lands)

    assert library.plex.keys("10") == ["a", "410", "b"]
    assert library.plex.user["410"]["userRating"] == 8.0
    assert library.plex.user["410"]["viewCount"] == 5


def test_a_carry_between_capture_and_a_second_move_keeps_the_playlist_place(
    library: _Library,
) -> None:
    """A carry reaching the first successor during a second move leaves its place open."""

    first = _first_move(library)
    fence = _HistoryCaptureFence()
    generation = fence.generation()
    assert fence.can_carry(generation)  # the running synchronization's early check
    fence.start_capture()  # the second Apply begins before the carry reads the playlists

    _second_move(library, first, carry_lands="between")
    fence.finish_capture()

    assert library.plex.user["410"]["viewCount"] == 5
    assert library.plex.keys("10") == ["a", "410", "b"]


def test_playlist_carry_rechecks_the_fence_after_repair(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import plex_history_repair

    first = _first_move(library)
    fence = _HistoryCaptureFence()
    generation = fence.generation()
    assert fence.can_carry(generation)
    monkeypatch.setattr(plex_history_repair, "repair_once", lambda _service: fence.start_capture())

    deferred = library.service._plex_playlists().apply_after_sync(
        _verified(first, "305"), can_carry_history=lambda: fence.can_carry(generation)
    )

    assert deferred == {"status": "deferred"}
    assert "305" not in library.plex.keys("10")
    assert len(library.service._plex_playlists()._store().open_carries()) == 1


def test_check_a_kept_file_of_a_stopped_batch_keeps_its_plex_history(library: _Library) -> None:
    """What both Bulk Apply call sites now do for ``stopped.kept_moves``: name the move inside
    the scope before the error leaves it. The real scope then keeps both records open."""

    class _Stopped(Exception):
        pass

    kept = library.song("Kept.mp3", "201", playlist="10")
    stays = library.song("Stays.mp3", "202")
    service = library.service
    with (
        pytest.raises(_Stopped),
        service._plex_playlists().scope([kept, stays], operation_kind="review.bulk_apply") as carry,
    ):
        receipt = library.write(kept, "Renamed/Kept.mp3")
        try:
            raise _Stopped  # the batch stops at its second file
        except _Stopped:
            carry.moved(receipt.source_path, receipt.target_path)
            raise
    states = {Path(entry.scope).name: entry.state for entry in library.user_data()}
    assert states == {"Kept.mp3": "MOVED", "Stays.mp3": "ABANDONED"}

    library.indexed("201", "305", receipt.target_path)
    _carry(library, receipt.target_path, "305")

    assert library.plex.keys("10") == ["a", "305", "b"]
    assert library.plex.user["305"]["userRating"] == 8.0
    assert library.plex.user["305"]["viewCount"] == 5


@pytest.mark.parametrize("indexed_before_undo", [False, True], ids=["old-item", "new-item"])
def test_immediate_undo_of_a_stopped_rename_retains_plex_history_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, indexed_before_undo: bool
) -> None:
    service, selections = approved_library(tmp_path, "stopped-plex", 2)
    root = Path(commonpath([str(Path(item["path"]).parent) for item in selections]))
    original = Path(selections[0]["path"])
    original_bytes = original.read_bytes()
    plex = UserDataPlex()
    mapper = Mapper(root)
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(root),
            "plex_server_root": "/music",
        }
    )
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, mapper)
    )
    plex.add_track("201", mapper.to_plex(original))
    plex.set_user("201", userRating=8.0, viewCount=5, lastViewedAt=1792537644)
    for neighbour in ("a", "b"):
        plex.add_track(neighbour, f"/music/{neighbour}.mp3")
    plex.add_playlist("10", "Invented List", ["a", "201", "b"])
    scenario = _Library(service, root, plex)

    try:
        second = service.approve_values(
            Path(selections[1]["path"]),
            title="Other Song",
            artist="Other Artists",
            album="Other Album",
            evidence_note="Synthetic second song",
            lock_filename=True,
        )
        selections[1]["candidate_id"] = str(second["candidate_id"])
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=1)
        preview = service.preview_stopped_batch_undo(operation_id)
        assert preview["offered"]
        (kept,) = preview["files"]
        moved = Path(kept["target"])
        assert moved != original and moved.is_file() and not original.exists()
        if indexed_before_undo:
            scenario.indexed("201", "305", moved)
        result = service.execute_stopped_batch_undo(operation_id, str(preview["confirmation_id"]))
        assert result["undone_count"] == 1
        assert original.read_bytes() == original_bytes and not moved.exists()
        assert not service.preview_stopped_batch_undo(operation_id)["offered"]
        if indexed_before_undo:
            scenario.indexed("305", "410", original)
        key = "410" if indexed_before_undo else "201"
        _carry(scenario, original, key)
        assert plex.keys("10") == ["a", key, "b"]
        assert plex.user[key]["userRating"] == 8.0
        assert plex.user[key]["viewCount"] == 5
        writes = plex.writes()
        scrobbles = plex.scrobbles
        assert scrobbles == (5 if indexed_before_undo else 0)
        _carry(scenario, original, key)
        assert plex.writes() == writes
        assert plex.scrobbles == scrobbles
    finally:
        service.close()
