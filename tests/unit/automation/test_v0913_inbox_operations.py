"""Inbox folders over HTTP, MCP and the generic call: everything but the permission itself."""

from __future__ import annotations

import ast
import asyncio
import json
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

import beatneat
from beatneat.application.ai_app_access import save_ai_app_access
from beatneat.application.inbox_rules import InboxRules, running
from beatneat.automation.ai_app_limits import REFUSED_CODE
from beatneat.automation.api import create_api_app
from beatneat.automation.inbox_operations import INBOX_CATALOG, LIST, PREVIEW, UPDATE, WITHDRAW
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths
from beatneat.db.inbox_repository import InboxRepository
from beatneat.db.repositories import RootRepository
from beatneat.domain.inbox import ArrivedSong
from beatneat.domain.scope import ScanRoot

pytestmark = [pytest.mark.ai_apps_default, pytest.mark.allow_loopback]


@pytest.fixture
def folders(tmp_path: Path) -> tuple[Path, Path]:
    inbox, music = tmp_path / "Inbox", tmp_path / "Music"
    inbox.mkdir()
    music.mkdir()
    return inbox, music


@pytest.fixture
def service(tmp_path: Path, folders: tuple[Path, Path]) -> Iterator[AutomationService]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as opened:
        with opened.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(folders[1]), available=True)
        opened.update_settings({"intake_folders": [str(folders[0])]})
        yield opened


def _click(service: AutomationService, folder: Path) -> None:
    rules = InboxRules(service.session_factory)
    rules.give_permission(folder, rules.preview_permission(folder).confirmation_id)


def _tool(service: AutomationService, name: str, arguments: dict[str, Any]) -> tuple[bool, Any]:
    async def exercise() -> Any:
        async with Client(create_mcp_server(service)) as client:
            return await client.call_tool(name, arguments)

    answer = asyncio.run(exercise())
    text = answer.content[0].text
    return bool(answer.is_error), json.loads(
        text.partition(": ")[2] if answer.is_error and not text.startswith("{") else text
    )


def test_a_folder_is_listed_changed_shown_and_stopped(
    service: AutomationService, folders: tuple[Path, Path]
) -> None:
    inbox, music = folders
    with service.session_factory.begin() as session:
        InboxRepository(session).add([ArrivedSong(inbox / "a.flac", inbox, 10, 20)])
    client = TestClient(
        create_api_app(service, api_token="made-up-token"),
        headers={"Authorization": "Bearer made-up-token"},
    )
    base = "/v1/library/intake"
    (item,) = client.get(f"{base}/folders/list").json()["items"]
    assert item["folder"] == str(inbox)
    assert (item["permission"], item["works_by_itself"]) == ("none", False)
    assert item["choices"]["destination"] == str(music)
    assert (item["songs"], item["arrived_today"]) == ({"arriving": 1}, 1)

    shown = client.post(f"{base}/permission/preview", json={"folder": str(inbox)}).json()
    assert (shown["problem"], shown["given_in"]) == (None, "window")
    assert [item["problem"] for item in service.invoke(LIST, {})["items"]] == [None]
    assert shown["never"][0]["key"] == "delete"
    # The id of a preview stays in the window, so nobody takes it for a way in.
    assert not {key for key in shown if "confirm" in key or "id" in key.split("_")}

    _click(service, inbox)
    asked = {"folder": str(inbox), "choices": {"check_schedule": "hourly"}}
    changed = client.post(f"{base}/folders/update", json=asked).json()
    assert (changed["saved"], changed["works_by_itself"]) == (["check_schedule"], True)
    asked = {"folder": str(inbox), "choices": {"copies": "new"}}
    changed = client.post(f"{base}/folders/update", json=asked).json()
    assert (changed["permission"], changed["works_by_itself"]) == ("asks", False)
    assert changed["new"] == [{"name": "copies", "allowed": "ask", "now": "new"}]
    asked = {"folder": str(inbox), "choices": {"copies": None}}
    changed = client.post(f"{base}/folders/update", json=asked).json()
    assert (changed["permission"], changed["own"]) == ("given", ["check_schedule", "destination"])

    stopped = client.post(f"{base}/permission/withdraw", json={"folder": str(inbox)}).json()
    assert (stopped["permission"], stopped["works_by_itself"]) == ("withdrawn", False)


@pytest.mark.parametrize(
    "body",
    (
        {"choices": {"copies": "new"}, "in_window": True},
        {"choices": {"copies": "new"}, "confirmation_id": "0" * 64},
        {"choices": {}},
        {"choices": {"permission": "given"}},
        {"choices": {"settle_minutes": 2}},
        {"choices": {"copies": "shred"}},
    ),
)
def test_a_call_with_anything_else_is_refused(
    service: AutomationService, folders: tuple[Path, Path], body: dict[str, Any]
) -> None:
    client = TestClient(
        create_api_app(service, api_token="made-up-token"),
        headers={"Authorization": "Bearer made-up-token"},
    )
    answer = client.post(
        "/v1/library/intake/folders/update", json={"folder": str(folders[0]), **body}
    )
    assert answer.status_code in (400, 422)
    with pytest.raises((ValueError, TypeError)):
        service.invoke(UPDATE, {"folder": str(folders[0]), **body})
    assert service.invoke(LIST, {})["items"][0]["own"] == []


def test_no_operation_route_or_tool_gives_a_permission(
    service: AutomationService, folders: tuple[Path, Path]
) -> None:
    names = {item.name for item in _CAPABILITIES}
    assert {name for name in names if name.startswith("library.intake.permission")} == {
        PREVIEW,
        WITHDRAW,
    }
    assert {name for name, _summary, _flags in INBOX_CATALOG} == {LIST, UPDATE, PREVIEW, WITHDRAW}
    app = create_api_app(service, api_token="made-up-token")
    client = TestClient(app, headers={"Authorization": "Bearer made-up-token"})
    shown = InboxRules(service.session_factory).preview_permission(folders[0])
    given = {"folder": str(folders[0]), "confirmation_id": shown.confirmation_id}
    for word in ("give", "grant", "confirm", "execute", "allow"):
        with pytest.raises(ValueError, match=r"nknown|not"):
            service.invoke(f"library.intake.permission.{word}", given)
        answer = client.post(f"/v1/library/intake/permission/{word}", json=given)
        assert answer.status_code in (404, 405)
    assert InboxRules(service.session_factory).grant(folders[0]) is None


def test_only_the_window_may_call_what_gives_a_permission() -> None:
    """``give_permission`` and ``in_window=True`` in the program's own code."""

    root = Path(beatneat.__file__).parent
    found: set[str] = set()
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "give_permission" not in text and "in_window" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            window = any(
                item.arg == "in_window"
                and not (isinstance(item.value, ast.Constant) and item.value.value is False)
                for item in node.keywords
            )
            if name == "give_permission" or window:
                found.add(path.relative_to(root).as_posix())
    # inbox_rules hands its own argument on to the record of the folder.
    assert {name for name in found if not name.startswith("ui/")} <= {"application/inbox_rules.py"}


def test_settings_from_anywhere_stop_a_folder_and_never_start_one(
    service: AutomationService, folders: tuple[Path, Path]
) -> None:
    service.update_settings({"full_auto_reviewed_metadata": "automatic"})
    assert service.invoke(LIST, {})["items"][0]["permission"] == "none"
    _click(service, folders[0])
    service.update_settings({"naming_template": "{artist}/{title}.mp3"})
    item = service.invoke(LIST, {})["items"][0]
    assert (item["permission"], [row["name"] for row in item["new"]]) == (
        "asks",
        ["naming_template"],
    )
    # A list without the folder ends the permission, also when the folder comes back.
    service.update_settings({"intake_folders": []})
    service.update_settings({"intake_folders": [str(folders[0])]})
    assert service.invoke(LIST, {})["items"][0]["permission"] == "ended"


def test_an_ai_app_looks_and_stops_but_changes_nothing_while_it_may_not_apply(
    service: AutomationService, folders: tuple[Path, Path]
) -> None:
    folder = str(folders[0])
    _click(service, folders[0])
    refused, detail = _tool(
        service, "library_intake_folders_update", {"folder": folder, "choices": {"tags": False}}
    )
    assert refused and detail["error"] == REFUSED_CODE
    assert not _tool(service, "library_intake_folders_list", {})[0]
    assert not _tool(service, "library_intake_permission_preview", {"folder": folder})[0]
    refused, stopped = _tool(service, "library_intake_permission_withdraw", {"folder": folder})
    assert not refused and stopped["permission"] == "withdrawn"
    with service.session_factory.begin() as session:
        save_ai_app_access(session, True)
    refused, changed = _tool(
        service, "library_intake_folders_update", {"folder": folder, "choices": {"tags": False}}
    )
    assert not refused and changed["saved"] == ["tags"]
    assert changed["permission"] == "withdrawn"


def test_full_auto_lets_only_the_songs_of_a_running_folder_through(
    service: AutomationService, folders: tuple[Path, Path]
) -> None:
    inbox, _music = folders
    song = inbox / "Album" / "a.flac"
    _click(service, inbox)
    rules = InboxRules(service.session_factory)
    grant = rules.grant(inbox)
    assert grant is not None
    refusal = "Full Auto is off for intake files"
    with pytest.raises(ValueError, match=refusal):
        service._require_intake_full_auto([song])
    with running(grant):
        service._require_intake_full_auto([song])
        # Another folder's song in the same run is refused with the whole run.
        other = inbox.parent / "Second"
        other.mkdir()
        service.update_settings({"intake_folders": [str(inbox), str(other)]})
        with pytest.raises(ValueError, match="permission of this Inbox folder"):
            service._require_intake_full_auto([song, other / "b.flac"])
        rules.withdraw_permission(inbox)
        with pytest.raises(ValueError, match="permission of this Inbox folder"):
            service._require_intake_full_auto([song])


def test_a_run_under_a_permission_touches_nothing_else_whatever_the_settings_say(
    service: AutomationService, folders: tuple[Path, Path]
) -> None:
    """A click started every other run. Here nobody clicked, so only the folder's songs pass."""

    inbox, music = folders
    song, library_song = inbox / "a.flac", music / "b.flac"
    _click(service, inbox)
    rules = InboxRules(service.session_factory)
    grant = rules.grant(inbox)
    assert grant is not None
    for by_hand in (False, True):
        service.update_settings({"intake_full_auto": by_hand})
        service._require_intake_full_auto([library_song])  # a run that a person confirmed
        grant = rules.grant(inbox)
        assert grant is not None
        with running(grant):
            service._require_intake_full_auto([song])
            for paths in ([library_song], [song, library_song]):
                with pytest.raises(ValueError, match="Inbox folder"):
                    service._require_intake_full_auto(paths)
    # "Full Auto by hand may include Inbox folders" doesn't replace a permission taken back.
    with running(grant):
        rules.withdraw_permission(inbox)
        with pytest.raises(ValueError, match="Inbox folder"):
            service._require_intake_full_auto([song])


def test_shared_limits_and_folder_schedule(
    service: AutomationService, folders: tuple[Path, Path]
) -> None:
    rules = InboxRules(service.session_factory)
    assert rules.folders()[0].choices.check_schedule == "every_15_minutes"
    shared = dict(
        run_songs=25,
        daily_limit=500,
        settle_minutes=2,
        source_retry_days=7,
        playlist_wait_hours=72,
        remove_empty=False,
        pause_full_screen=False,
    )
    service.update_settings({"intake_" + k: v for k, v in shared.items()})
    choices = rules.folders()[0].choices
    assert {k: getattr(choices, k) for k in shared} == shared
    assert rules.grant(folders[0]) is None


def test_run_controls_and_arrivals(service: AutomationService, folders: tuple[Path, Path]) -> None:
    service.derived_writes_gate = lambda: True
    folder = str(folders[0])
    prefix = "library.intake."
    assert service.invoke(prefix + "pause", {"folder": folder})["paused"]
    assert service.invoke(prefix + "status")["folders"][0]["reason"] == "person"
    assert not service.invoke(prefix + "resume", {"folder": folder})["paused"]
    assert service.invoke(prefix + "arrivals.list", {"folder": folder}) == {"total": 0, "items": []}
    assert service.invoke(prefix + "undo.preview", {"run_id": "missing"})["status"] == "empty"
    assert (
        service.invoke(prefix + "undo.execute", {"confirmation_id": "missing"})["status"]
        != "undone"
    )


def test_missing_choice_explained_before_permission(service, folders, tmp_path):
    path = {"folder": str(folders[0])}
    for choices, word in [
        ({"playlist": "Sunrise"}, "program"),
        ({"playlist_programs": ["playlist_file"]}, "folder"),
    ]:
        result = service.invoke(UPDATE, {**path, "choices": choices})
        shown = service.invoke(PREVIEW, path)
        assert result["problem"] and word in result["problem"].lower()
        assert shown["problem"] == result["problem"]
        assert (
            not InboxRules(service.session_factory).preview_permission(folders[0]).confirmation_id
        )
    service.invoke(UPDATE, {**path, "choices": {"playlist_folder": str(tmp_path)}})
    shown = service.invoke(PREVIEW, path)
    assert not shown["problem"]
    assert any(str(tmp_path) in line["text"] for line in shown["may"])


def test_shared_playlist_is_local_and_applies_until_a_folder_overrides_it(
    service, folders, tmp_path
):
    shared = {
        "intake_playlist": "Daybreak",
        "intake_playlist_programs": ["playlist_file"],
        "intake_playlist_folder": str(tmp_path),
    }
    service.update_settings(shared)
    (item,) = service.invoke(LIST, {})["items"]
    assert item["choices"]["playlist"] == "Daybreak"
    assert item["choices"]["playlist_folder"] == str(tmp_path)
    assert item["choices"]["playlist_programs"] == ["playlist_file"]
    changed = service.invoke(UPDATE, {"folder": str(folders[0]), "choices": {"playlist": ""}})
    assert not changed["choices"]["playlist"]
    with pytest.raises(ValueError):
        service.update_settings({"intake_playlist_folder": "relative"})
