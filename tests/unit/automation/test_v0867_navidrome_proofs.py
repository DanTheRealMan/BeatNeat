"""T0867-NAVILAB-3: plays that the real Navidrome 0.65.0 lost after two ordinary steps.

Red on 5da60c8e7, for reading. A file moves and gets new tags before Navidrome has read the move.
Holding the second step, or asking first, is as good as keeping the plays: both pass here."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.automation.test_move_after_tags import _Navidrome
from tests.unit.automation.test_move_after_tags import library as library
from tests.unit.automation.test_v0861_repair_on_apply import _apply

from beatneat.automation import navidrome_operations
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel


def _rename(service: Any, path: Path) -> Path:
    service.update_settings({"naming_template": "{artist}/{album}/Moved {title}.mp3"})
    preview = service.preview_filename_rename([path])
    result = service.execute_filename_rename([path], confirmation_id=preview["confirmation_id"])
    return Path(result["changes"][0]["target"])


def _new_tags(service: Any, path: Path) -> str:
    """Another title and album artist in the tag editor. What it says about the plays."""

    service.update_settings({"tag_editor_enabled": True})
    with service.session_factory() as session:
        number = (
            session.query(InventoryRecordModel.id)
            .filter(InventoryRecordModel.normalized_path == normalize_path(path))
            .scalar()
        )
    actions = [
        {"action": "set", "field": "title", "value": "Another title"},
        {"action": "set", "field": "album_artist", "value": "Another artist"},
    ]
    tracks = [{"inventory_id": number, "path": str(path), "actions": actions}]
    preview = service.invoke("library.tags.preview", {"tracks": tracks})
    result = service.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
    return f"{preview} {result}"


def _held(write: Callable[[], str]) -> bool:
    """Whether the second step was refused, or named the risk for the person to decide."""

    try:
        return "lose" in write()
    except Exception:
        return True


def _slow(server: _Navidrome, monkeypatch: pytest.MonkeyPatch, seconds: float = 36.0) -> None:
    """A healthy server whose quick scan takes this long. It reads this song at its end."""

    read, scan = server.read_status, server.request_scan
    waiting: list[float] = []

    def status(**kwargs: Any) -> Any:
        if waiting and server.now >= waiting[0]:
            waiting.clear()
            scan()
        answer = read(**kwargs)
        return type(answer)("running", True, "quick", answer.last_scan) if waiting else answer

    # The patience counts on the same clock as the scan.
    monkeypatch.setattr(navidrome_operations, "time", SimpleNamespace(monotonic=lambda: server.now))
    monkeypatch.setattr(server, "read_status", status)
    monkeypatch.setattr(
        server,
        "request_scan",
        lambda **_kwargs: None if waiting else waiting.append(server.now + seconds),
    )


def _finish(service: Any, server: _Navidrome) -> None:
    server.away = False
    server.now += 600
    server.read_status()
    service.media_server_operations.navidrome.scan_now()


def test_a_rename_and_then_new_tags_while_navidrome_is_away(library: Any) -> None:
    seeded, service, server = library
    server.away = True
    moved = _rename(service, seeded.source_path)
    if not _held(lambda: _new_tags(service, moved)):
        _finish(service, server)
        assert server.plays(moved) == 5


def test_a_rename_and_then_new_tags_while_a_scan_takes_36_seconds(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, server = library
    _slow(server, monkeypatch)
    moved = _rename(service, seeded.source_path)
    if not _held(lambda: _new_tags(service, moved)):
        _finish(service, server)
        assert server.plays(moved) == 5


def test_the_undo_of_an_apply_never_costs_the_plays_without_asking_before(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, server = library
    result = _apply(service, seeded.source_path, seeded.candidate_id)
    service.media_server_operations.navidrome.scan_now()
    _slow(server, monkeypatch)
    try:
        service.undo_review_apply(result["operation_id"])
    except Exception:
        return  # held, or asked before anything changed
    _finish(service, server)
    assert server.plays(seeded.source_path) == 5
