"""An Undo can pause safely between returning the file and restoring its earlier tags."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_move_after_tags import _music, _with_navidrome
from tests.unit.automation.test_move_after_tags import library as library
from tests.unit.automation.test_v0861_repair_on_apply import _apply, _second_track, _seeded

from beatneat.automation.move_after_tags import move_after_tags
from beatneat.automation.service import AutomationService


@pytest.mark.parametrize("field", ["title", "genre"])
@pytest.mark.parametrize("already_returned", [False, True])
def test_undo_waits_only_if_the_old_tags_change_the_songs_identity(
    library: Any, field: str, already_returned: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, server = library
    path = seeded.source_path
    before = path.read_bytes()
    service.update_settings(
        {"tag_editor_enabled": True, "naming_template": "{artist}/{album}/Moved {title}.mp3"}
    )
    track = {
        "inventory_id": service.get_inventory(path)["id"],
        "path": str(path),
        "actions": [{"action": "set", "field": field, "value": "New value"}],
    }
    preview = service.invoke("library.tags.preview", {"tracks": [track]})
    applied = service.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
    edited = path.read_bytes()
    assert edited != before
    target = Path(service.preview_filename_rename([path])["changes"][0]["target"])
    moves = move_after_tags(
        service,
        {path: target},
        applied={path: applied["operation_id"]},
        synchronize_plex=False,
    )
    assert moves["moved_count"] == 1
    if already_returned:
        service.undo_filename_rename(moves["moves"][0]["operation_id"])
    server.away = True
    where = path if already_returned else target
    assert service.unread_navidrome_moves([where]) == {where}
    if field == "title":
        with pytest.raises(ValueError, match="Navidrome"):
            service.undo_review_apply(applied["operation_id"])
        assert where.read_bytes() == edited
    else:

        def no_scan(**_kwargs: Any) -> None:
            pytest.fail("An Undo of genre alone does not need Navidrome.")

        monkeypatch.setattr(server, "read_status", no_scan)
        service.undo_review_apply(applied["operation_id"])
        assert path.read_bytes() == before and not target.exists()


def test_preflight_counts_songs_once_and_stop_keeps_the_move(library: Any) -> None:
    seeded, service, _server = library
    applied = _apply(service, seeded.source_path, seeded.candidate_id)
    place = Path(applied["current_path"])
    written = place.read_bytes()
    progress: list[str] = []
    started: list[str] = []
    result = service.undo_review_apply(
        applied["operation_id"],
        progress=progress.append,
        is_cancelled=lambda: any("Waiting for Navidrome" in note for note in progress),
        begin_write=lambda label: started.append(label) is None,
    )
    assert result["status"] == "cancelled"
    assert any("for 1 song." in note for note in progress)
    assert not started
    assert place.read_bytes() == written and not seeded.source_path.exists()


@pytest.mark.parametrize("bulk", [False, True])
def test_undo_resumes_only_the_tags_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bulk: bool
) -> None:
    seeded, service = _seeded(tmp_path, "navidrome-undo")
    operation = "review.bulk_undo" if bulk else "review.undo"
    with closing(service):
        paths = {seeded.source_path: seeded.candidate_id}
        if bulk:
            second, candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
            paths[second] = candidate
        server = _with_navidrome(service, _music(service))
        before = {path: path.read_bytes() for path in paths}
        if bulk:
            selections = [
                {"path": str(path), "candidate_id": candidate} for path, candidate in paths.items()
            ]
            preview = service.preview_bulk_review_apply(selections)
            applied = service.execute_bulk_review_apply(
                selections, confirmation_id=preview["confirmation_id"]
            )
        else:
            applied = _apply(service, seeded.source_path, seeded.candidate_id)
        arguments = {"operation_id": applied["operation_id"]}
        moves = {
            Path(change["source"]): Path(change["target"])
            for change in applied["navidrome_moves"]["moves"]
        }
        assert moves.keys() == paths.keys()
        changed = {path: target.read_bytes() for path, target in moves.items()}
        assert all(changed[path] != before[path] for path in paths)
        assert service.media_server_operations.navidrome.scan_now()["status"] == "proven"
        assert all(server.plays(target) == 5 for target in moves.values())

        with pytest.raises(ValueError, match="navidrome_write_now"):
            service.invoke(operation, {**arguments, "navidrome_write_now": None})
        assert all(target.read_bytes() == changed[path] for path, target in moves.items())

        # A server that was reachable at confirmation goes away after the first write.
        original = service.undo_filename_rename

        def disconnect_after_rename(*args: Any, **kwargs: Any) -> object:
            result = original(*args, **kwargs)
            server.away = True
            return result

        monkeypatch.setattr(service, "undo_filename_rename", disconnect_after_rename)
        with pytest.raises(ValueError, match="Undo the rest when Navidrome answers"):
            service.invoke(operation, arguments)
        assert not any(target.exists() for target in moves.values())
        assert {path: path.read_bytes() for path in paths} == changed

    # The restarted service gets the same server-side song history, no in-memory Undo state.
    with closing(AutomationService.open(seeded.app_paths)) as resumed:
        same = _with_navidrome(resumed, server.music)
        same.songs, same.scans, same.now = server.songs, server.scans, server.now
        same.away = True
        with pytest.raises(ValueError, match="Navidrome"):
            resumed.invoke(operation, arguments)
        assert {path: path.read_bytes() for path in paths} == changed
        same.away = False
        resumed.invoke(operation, arguments)
        assert {path: path.read_bytes() for path in paths} == before
        assert not any(target.exists() for target in moves.values())
        same.request_scan()
        assert all(same.plays(path) == 5 for path in paths)
