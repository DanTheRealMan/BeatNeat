"""0.9.9: the long Plex changes of these tools have the time they need on another server.

A plan of 256 merges reads each album again, and a merge waits until Plex shows it. As one request
of 30 seconds they ended in "no answer" while the server went on.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0744_plex_album_duplicates import _library

from beatneat.automation import AutomationService
from beatneat.automation.desktop_server import LONG_PREVIEW_TIMEOUT_SECONDS
from beatneat.automation.runs import spec_of, stop_note
from beatneat.ui.tool_server_service import ToolServerService


class Server:
    def __init__(self) -> None:
        self.requests: list[tuple[str, float | None]] = []
        self.runs: list[str] = []

    def call(self, operation: str, _arguments: Any, *, timeout: float | None = None) -> Any:
        self.requests.append((operation, timeout))
        return {}

    def run_operation(self, operation: str, _arguments: Any, **_more: Any) -> dict[str, Any]:
        self.runs.append(operation)
        return {}


def routes() -> tuple[Any, Server]:
    server = Server()
    local = AutomationService.__new__(AutomationService)
    return ToolServerService(local, server), server  # type: ignore[arg-type]


def told(*_args: Any) -> None:
    pass


def test_every_long_change_runs_with_progress() -> None:
    tools, server = routes()
    tools.execute_plex_album_consolidation(["g:1"], confirmation_id="c", progress=told)
    tools.execute_plex_artist_merge(["1"], confirmation_id="c", progress=told)
    tools.execute_plex_artist_repair(["1"], confirmation_id="c", progress=told)
    tools.preview_plex_various_artists_splits_repair(
        folders=["M:/Hits"], progress=told, is_cancelled=lambda: False
    )
    tools.execute_plex_various_artists_splits_repair(
        [Path("M:/Hits/01.mp3")], confirmation_id="c", progress=told
    )
    assert not server.requests
    assert server.runs == [
        "plex.album_duplicates.consolidate.execute",
        "plex.artists.merge.execute",
        "plex.artists.repair.execute",
        "plex.various_artists_splits.repair.preview",
        "plex.various_artists_splits.repair.execute",
    ]


def test_every_plan_and_the_undo_of_repairs_get_fifteen_minutes() -> None:
    tools, server = routes()
    tools.preview_plex_album_consolidation(["g:1"])
    tools.preview_plex_artist_merge(["1"])
    tools.preview_plex_artist_repair(["1"])
    tools.undo_plex_artist_repair("b" * 32)
    assert not server.runs
    assert server.requests == [
        ("plex.album_duplicates.consolidate.preview", LONG_PREVIEW_TIMEOUT_SECONDS),
        ("plex.artists.merge.preview", LONG_PREVIEW_TIMEOUT_SECONDS),
        ("plex.artists.repair.preview", LONG_PREVIEW_TIMEOUT_SECONDS),
        ("plex.artists.repair.undo", LONG_PREVIEW_TIMEOUT_SECONDS),
    ]


@pytest.mark.parametrize(
    ("operation", "method", "argument"),
    [
        ("plex.album_duplicates.consolidate.execute", "execute_plex_album_consolidation", "g:1"),
        ("plex.artists.repair.execute", "execute_plex_artist_repair", "1"),
    ],
)
def test_the_run_passes_its_progress_and_says_why_it_cannot_pause(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, operation: str, method: str, argument: str
) -> None:
    seen: list[dict[str, Any]] = []

    def written(_self: Any, names: Any, **more: Any) -> dict[str, Any]:
        seen.append({"names": list(names), **more})
        return {}

    monkeypatch.setattr(AutomationService, method, written)

    class Controls:
        def hooks(self, kind: str) -> dict[str, Any]:
            assert kind == "progress"
            return {"progress": told}

    spec = spec_of(operation)
    assert (spec.hooks, spec.stop) == ("progress", "at_end")
    assert "can't pause or be cancelled part-way" in str(stop_note(operation))
    service, _plex, _music = _library(tmp_path)
    values = {str(spec.items): [argument], "confirmation_id": "c"}
    service.invoke(operation, values, controls=Controls())
    assert seen[0]["names"] == [argument] and seen[0]["progress"] is told
    service.invoke(operation, values)
    assert "progress" not in seen[1]


def test_a_large_album_preview_runs_with_progress() -> None:
    tools, server = routes()
    tools.preview_plex_album_consolidation(
        [f"{i}:a" for i in range(257)], progress=told, is_cancelled=lambda: False
    )
    assert server.runs == ["plex.album_duplicates.consolidate.preview"]
