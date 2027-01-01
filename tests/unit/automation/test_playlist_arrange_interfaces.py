"""0.9.11: the Playlists page's operations on every interface, with made-up playlists."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.fake_playlists import FakePlaylists

from beatneat.application.playlist_arranger import PlaylistArranger
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.automation import playlist_arrange_operations
from beatneat.automation import service as service_module
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.playlist_arrange_operations import (
    PLAYLIST_ARRANGE_CALLS,
    PLAYLIST_ARRANGE_CATALOG,
    playlist_arranger,
)
from beatneat.automation.playlist_export_operations import (
    PLAYLIST_EXPORT_CALLS,
    PLAYLIST_EXPORT_CATALOG,
)
from beatneat.automation.playlist_nightly_operations import (
    PLAYLIST_NIGHTLY_CALLS,
    PLAYLIST_NIGHTLY_CATALOG,
)
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import RootRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.scope import ScanRoot
from beatneat.ui import tool_server_service

pytestmark = pytest.mark.allow_loopback

HEADERS = {"Authorization": "Bearer playlists-token"}
LIST, READ = "library.playlists.list", "library.playlists.read"
ARRANGE = "library.playlists.arrange."


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    forget_playlist_indexes()
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def plex(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> FakePlaylists:
    """The real service, confirmations and right to write, with a made-up program."""

    fake = FakePlaylists()

    def arranger(opened: AutomationService, operation: str) -> PlaylistArranger:
        real = playlist_arranger(opened, operation)
        return PlaylistArranger([fake], [fake], real.previews, real.facts, real.writing)

    monkeypatch.setattr(service_module, "playlist_arranger", arranger)
    # The fake keeps its journal in memory; the confirmation is claimed in a real transaction.
    execute = fake.execute

    def with_session(order: Any, plan: Any, claim: Any, controls: Any) -> Any:
        def use(_session: Any) -> None:
            with service.session_factory.begin() as session:
                claim(session)

        return execute(order, plan, use, controls)

    monkeypatch.setattr(fake, "execute", with_session)
    return fake


def _tool(service: AutomationService, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(create_mcp_server(service)) as client:
            return await client.call_tool(name, arguments)

    result = asyncio.run(call())
    return json.loads("".join(getattr(item, "text", "") for item in result.content))


def test_http_mcp_and_the_generic_call_agree(service: AutomationService, plex: Any) -> None:
    ref = str(plex.add("Long drive", "aabbccAB"))
    web = TestClient(create_api_app(service, api_token="playlists-token"), headers=HEADERS)
    base = "/v1/library/playlists/"
    listed = service.invoke(LIST, {})
    assert listed == web.get(base + "list").json() == _tool(service, "library_playlists_list", {})
    asked = {"playlist": ref, "spread_by": "album", "limit": 3}
    read = service.invoke(READ, asked)
    assert len(read["entries"]) == 3 and read["songs"] == 8
    assert read == web.post(base + "read", json=asked).json()
    assert read == _tool(service, "library_playlists_read", asked)

    switches = {"spread": True, "remove_repeats": True, "seed": 4, "include_order": True}
    pinned = {
        "playlist": ref,
        "digest": read["digest"],
        "pinned": [read["entries"][0]["entry"]],
    }
    asked = {"playlists": [pinned], **switches}
    answers = [
        service.invoke(ARRANGE + "preview", asked),
        web.post(base + "arrange/preview", json=asked).json(),
        _tool(service, "library_playlists_arrange_preview", asked),
    ]
    rows = [answer["playlists"][0] for answer in answers]
    confirmations = [row.pop("confirmation_id") for row in rows]
    assert rows[0] == rows[1] == rows[2] and rows[0]["leaves"] == 2
    assert len(set(confirmations)) == 3  # only the last preview of a playlist counts
    stale = web.post(base + "arrange/execute", json={"confirmation_ids": confirmations[:1]})
    assert stale.status_code == 400 and "replaced" in stale.text

    done = web.post(base + "arrange/execute", json={"confirmation_ids": confirmations[2:]}).json()
    assert done["all_applied"] and done["playlists"][0]["change_id"] == confirmations[2][:32]
    changes = service.invoke(ARRANGE + "changes", {"limit": 5})
    assert changes == web.get(base + "arrange/changes?limit=5").json()
    assert changes == _tool(service, "library_playlists_arrange_changes", {"limit": 5})
    change = {"change_id": confirmations[2][:32]}
    assert _tool(service, "library_playlists_arrange_undo", change)["status"] == "undone"
    late = {**change, "choice": "continue"}
    assert web.post(base + "arrange/resolve", json=late).status_code == 400
    assert web.post(base + "read", json={"playlist": ref, "sort": "x"}).status_code == 422


def test_without_the_right_to_write_nothing_is_saved_or_changed(
    service: AutomationService, plex: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = str(plex.add("Long drive", "aabb"))
    asked = {"playlists": [ref], "spread": True}
    row = service.invoke(ARRANGE + "preview", asked)["playlists"][0]
    monkeypatch.setattr(service, "derived_writes_allowed", lambda: False)
    for operation, arguments in (
        ("preview", asked),
        ("execute", {"confirmation_ids": [row["confirmation_id"]]}),
    ):
        with pytest.raises(WriterLeaseUnavailableError):
            service.invoke(ARRANGE + operation, arguments)
    assert plex.steps == [] and plex.journal == {}
    assert service.invoke(READ, {"playlist": ref})["songs"] == 4
    monkeypatch.undo()


def test_a_program_without_a_writer_is_read_but_not_changed(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(playlist_arrange_operations, "playlist_writers", lambda _service: ())
    listed = service.invoke(LIST, {})
    assert {row["code"] for row in listed["problems"]} == {"not_set_up", "not_checked"}
    file = tmp_path / "Drive.m3u8"
    file.write_text("a.mp3\na.mp3\nb.mp3\n", encoding="utf-8")
    with service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(tmp_path, recursive=False), available=True)
    asked = {"playlists": [f"file:{file}"], "remove_repeats": True, "include_order": True}
    row = service.invoke(ARRANGE + "preview", asked)["playlists"][0]
    assert row["status"] == "blocked" and row["blocked"]["code"] == "not_yet"
    assert row["order"] == ["1", "3"] and row["confirmation_id"] is None
    assert file.read_text(encoding="utf-8") == "a.mp3\na.mp3\nb.mp3\n"


def test_every_operation_is_known_everywhere_it_must_be() -> None:
    calls = (
        PLAYLIST_ARRANGE_CALLS.keys() | PLAYLIST_EXPORT_CALLS.keys() | PLAYLIST_NIGHTLY_CALLS.keys()
    )
    rows = (*PLAYLIST_ARRANGE_CATALOG, *PLAYLIST_EXPORT_CATALOG, *PLAYLIST_NIGHTLY_CATALOG)
    names = {name for name, _summary, _flags in rows}
    assert names == calls and names <= tool_server_service._INVOKE
    quick = {"export.targets", "copies.list", "copies.set"}
    long = names - {LIST, ARRANGE + "changes", *(f"library.playlists.{name}" for name in quick)}
    assert long == tool_server_service._PLAYLIST_ARRANGE_RUNS and long <= set(RUN_SPECS)
