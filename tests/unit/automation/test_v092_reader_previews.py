"""An unchanged album can be previewed while a separate desktop holds the writing role."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from sqlalchemy import event
from tests.unit.automation.test_review_album_mode import album as album

from beatneat import cli
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.writer_lease import WriterLease

pytestmark = [pytest.mark.ai_apps_default, pytest.mark.allow_loopback]

type Album = tuple[AutomationService, tuple[Path, ...], Path]


def _prepare(album: Album, tmp_path: Path) -> dict[str, Any]:
    service, (first, second, _), _other = album
    service.update_settings(
        {"backup_directory": str(tmp_path / "backups"), "path_update_mode": "keep_current"}
    )
    path = {"path": str(first)}
    view = service.invoke("review.album.inspect", path)
    service.invoke("review.album.approve", {**path, "review_id": view["review_id"]})
    selections = []
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        for song in (first, second):
            decision = review.get_latest_decision(song)
            assert decision
            selections.append({"path": str(song), "candidate_id": decision.candidate_id})
    return {
        "review.apply.preview": selections[0],
        "review.apply.bulk_preview": {"selections": selections},
        "review.album.apply.preview": {
            **path,
            "review_id": service.invoke("review.album.inspect", path)["review_id"],
        },
    }


@pytest.mark.parametrize("may_apply", [False, True])
def test_independent_mcp_reader(album: Album, tmp_path: Path, may_apply: bool) -> None:
    owner, _, _ = album
    owner.invoke("settings.ai_apps.update", {"may_apply": may_apply})
    arguments = _prepare(album, tmp_path)
    desktop = WriterLease(owner.engine, kind="desktop", heartbeat_seconds=3600)
    assert desktop.start()
    reader = AutomationService.open(owner.paths)
    lease = cli._start_writer_lease(reader, "automation MCP server", "automation mcp")
    try:
        assert not lease.held and reader.ai_app_access().may_apply is may_apply
        changes = []

        def observe(_conn: Any, _cursor: Any, statement: str, *args: Any) -> None:
            if (
                statement.lstrip()
                .upper()
                .startswith(("INSERT", "UPDATE", "DELETE", "REPLACE", "BEGIN IMMEDIATE"))
            ):
                changes.append(statement.split()[0])

        event.listen(reader.engine, "before_cursor_execute", observe)

        async def run() -> None:
            async with Client(create_mcp_server(reader)) as client:
                for op, values in arguments.items():
                    for tool, params in (
                        ("operation_call", {"operation": op, "arguments": values}),
                        (op.replace(".", "_"), values),
                    ):
                        result = await client.call_tool(tool, params)
                        assert not result.is_error, (tool, result.content)
                        assert result.structured_content["confirmation_id"]

        asyncio.run(run())
        assert not changes and not lease.held and desktop.held
    finally:
        lease.stop()
        desktop.stop()
        reader.close()


@pytest.mark.parametrize(
    "operation", ["review.apply.preview", "review.apply.bulk_preview", "review.album.apply.preview"]
)
def test_terminal_reader(
    album: Album,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    operation: str,
) -> None:
    owner, _, _ = album
    arguments = _prepare(album, tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: owner.paths))
    desktop = WriterLease(owner.engine, kind="desktop", heartbeat_seconds=3600)
    assert desktop.start()
    try:
        capsys.readouterr()
        status = cli.main(
            ["automation", "call", operation, "--input", json.dumps(arguments[operation])]
        )
        result = capsys.readouterr()
        assert status == 0, result.err
        assert json.loads(result.out)["confirmation_id"] and desktop.held
    finally:
        desktop.stop()
