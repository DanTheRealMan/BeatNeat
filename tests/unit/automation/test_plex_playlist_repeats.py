"""The repeat tool only reads the selected synthetic Plex playlist."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.plex_integration import (
    PlexIntegrationError,
    PlexPlaylist,
    PlexPlaylistItem,
    PlexServerStatus,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.plex_playlist_repeats import PlexPlaylistRepeats
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError


class ReadOnlyPlex:
    server_url = "https://synthetic.example.test"

    def status(self) -> PlexServerStatus:
        return PlexServerStatus("Test only", "0.1", "synthetic", True)

    def __init__(self) -> None:
        self.playlist = PlexPlaylist("10", "Mix", False, 4)
        self.entries = tuple(
            PlexPlaylistItem(entry_id, key, None, "Same title", "Same artist", ("/synthetic.mp3",))
            for entry_id, key in [(5, "40"), (13, "41"), (6, "40"), (15, "42")]
        )

    def list_static_audio_playlists(self) -> tuple[PlexPlaylist, ...]:
        return (self.playlist,)

    def list_playlist_items(self, playlist_key: str) -> tuple[PlexPlaylistItem, ...]:
        assert playlist_key == "10"
        return self.entries


def _tool(client: ReadOnlyPlex, **settings: Any) -> PlexPlaylistRepeats:
    values = UserSettings.model_validate({"plex_playlist_repeat_write_enabled": True, **settings})
    result = PlexPlaylistRepeats(SimpleNamespace(_configured_plex=lambda: (values, client, None)))
    result._repository = lambda: SimpleNamespace(verified_receipt=lambda *_: None)
    return result


def test_audit_reads_exact_original_order_and_groups_without_media_paths() -> None:
    tool = _tool(ReadOnlyPlex())
    assert [row["rating_key"] for row in tool.audit()["playlists"]] == ["10"]
    result = tool.audit("10")
    assert result["repeat_count"] == 1
    assert result["repeat_groups"] == [
        {
            "rating_key": "40",
            "occurrences": [
                {"position": 1, "playlist_item_id": 5},
                {"position": 3, "playlist_item_id": 6},
            ],
        }
    ]
    assert [row["playlist_item_id"] for row in result["entries"]] == [5, 13, 6, 15]
    assert "/synthetic.mp3" not in str(result)


@pytest.mark.parametrize(
    ("settings", "kept", "removed", "after"),
    [
        ({}, (1, 5), (3, 6), [5, 13, 15]),
        ({"plex_playlist_repeat_keep": "last"}, (3, 6), (1, 5), [13, 6, 15]),
    ],
)
def test_preview_shows_exact_decisions_and_plain_reason_while_unverified(
    settings: dict[str, str], kept: tuple[int, int], removed: tuple[int, int], after: list[int]
) -> None:
    tool = _tool(ReadOnlyPlex(), **settings)
    result = tool.preview("10")
    assert result["decisions"] == [
        {
            "rating_key": "40",
            "kept": {"position": kept[0], "playlist_item_id": kept[1]},
            "removed": [{"position": removed[0], "playlist_item_id": removed[1]}],
        }
    ]
    assert [row["playlist_item_id"] for row in result["after"]] == after
    assert [row["position"] for row in result["after"]] == [1, 2, 3]
    assert [row["original_position"] for row in result["after"]] == (
        [1, 2, 4] if kept[0] == 1 else [2, 3, 4]
    )
    assert result["removal_available"] is False
    assert "restores its original position" in result["reason"]


@pytest.mark.parametrize("server", ["disabled", "unverified", "unknown"])
def test_no_repeats_does_not_require_write_access_or_server_proof(server: str) -> None:
    plex = ReadOnlyPlex()
    plex.entries = plex.entries[:2]
    plex.playlist = PlexPlaylist("10", "Mix", False, 2)
    if server == "unknown":
        plex.status = lambda: PlexServerStatus("Test only", "0.1", "unknown", True)
    preview = _tool(plex, plex_playlist_repeat_write_enabled=server != "disabled").preview("10")
    assert preview["reason"] == "This playlist has no repeated Plex tracks."
    assert not preview["removal_available"] and preview["plan_id"] is None


def test_audit_refuses_non_static_or_inconsistent_playlist_read() -> None:
    plex = ReadOnlyPlex()
    tool = _tool(plex)
    with pytest.raises(ValueError, match="static"):
        tool.preview("11")
    plex.playlist = PlexPlaylist("10", "Mix", False, 3)
    with pytest.raises(ValueError, match="different playlist item count"):
        tool.audit("10")


class SyntheticPlex(ReadOnlyPlex):
    def __init__(self) -> None:
        super().__init__()
        self.lists = {"10": (self.playlist.title, list(self.entries))}
        self.version = "0.1"
        self.machine = "synthetic"
        self.ignore_repeats = False
        self.commands: list[tuple[str, str, int | str]] = []
        self.entry_number = 100
        self.known_keys = {"40", "41", "42"}
        self.steal_scratch = False
        self.interrupt_action: str | None = None
        self.interrupt_after = False

    def status(self) -> PlexServerStatus:
        return PlexServerStatus("Test only", self.version, self.machine, True)

    def list_static_audio_playlists(self) -> tuple[PlexPlaylist, ...]:
        return tuple(
            PlexPlaylist(key, title, False, len(entries))
            for key, (title, entries) in self.lists.items()
        )

    def list_playlist_items(self, playlist_key: str) -> tuple[PlexPlaylistItem, ...]:
        return tuple(self.lists[playlist_key][1])

    def list_tracks_by_rating_keys(self, keys: tuple[str, ...]) -> tuple[Any, ...]:
        return tuple(SimpleNamespace(rating_key=key) for key in keys if key in self.known_keys)

    def create_static_audio_playlist(self, title: str) -> PlexPlaylist:
        key = str(len(self.lists) + 20)
        self.commands.append(("create", key, title))
        self.lists[key] = (title, [])
        return PlexPlaylist(key, title, False, 0)

    def delete_static_audio_playlist(self, key: str) -> None:
        self.commands.append(("delete", key, key))
        del self.lists[key]

    def playlist_exists(self, key: str) -> bool:
        return key in self.lists

    def add_playlist_item(self, key: str, rating_key: str, *, machine_identifier: str) -> None:
        assert machine_identifier == self.machine
        self.commands.append(("append", key, rating_key))
        self._interrupt("append", after=False)
        rows = self.lists[key][1]
        if self.ignore_repeats and any(row.rating_key == rating_key for row in rows):
            return
        self.entry_number += 1
        rows.append(PlexPlaylistItem(self.entry_number, rating_key, None, None, None, ()))
        if self.steal_scratch:
            self.lists[key] = ("Unrelated playlist", rows)
        self._interrupt("append", after=True)

    def move_playlist_item(self, key: str, item: int, *, after_item_id: int | None) -> None:
        self.commands.append(("move", key, item))
        self._interrupt("move", after=False)
        rows = self.lists[key][1]
        moving = next(row for row in rows if row.playlist_item_id == item)
        rows.remove(moving)
        offset = next(
            (i + 1 for i, row in enumerate(rows) if row.playlist_item_id == after_item_id), 0
        )
        rows.insert(offset, moving)
        self._interrupt("move", after=True)

    def remove_playlist_item(self, key: str, item: int) -> None:
        self.commands.append(("remove", key, item))
        self._interrupt("remove", after=False)
        rows = self.lists[key][1]
        rows[:] = [row for row in rows if row.playlist_item_id != item]
        self._interrupt("remove", after=True)

    def _interrupt(self, action: str, *, after: bool) -> None:
        if self.interrupt_action == action and self.interrupt_after is after:
            self.interrupt_action = None
            if after:
                raise RuntimeError("Synthetic process interruption")
            raise PlexIntegrationError("Synthetic request interruption")

    def order(self, key: str = "10") -> list[tuple[int, str]]:
        return [(row.playlist_item_id, row.rating_key) for row in self.list_playlist_items(key)]


@pytest.fixture
def repeat_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    paths = AppPaths.from_base(tmp_path)
    with closing(AutomationService.open(paths)) as service:
        client = SyntheticPlex()
        settings = SimpleNamespace(
            plex_playlist_repeat_keep="first", plex_playlist_repeat_write_enabled=True
        )
        monkeypatch.setattr(service, "_settings", lambda: settings)
        monkeypatch.setattr(service, "_configured_plex", lambda: (settings, client, None))
        yield PlexPlaylistRepeats(service), client, settings


def _verify(tool: PlexPlaylistRepeats, plex: SyntheticPlex) -> dict[str, Any]:
    preview = tool.verify_preview("10")
    assert all(
        word in " ".join(preview["actions"]).lower()
        for word in ("create", "delete", "compare", "re-add")
    )
    assert plex.commands == []
    result = tool.verify_execute("10", preview["confirmation_id"])
    with pytest.raises(ValueError, match=r"already used|already in use"):
        tool.verify_execute("10", preview["confirmation_id"])
    return result


def _prepare(tool: PlexPlaylistRepeats) -> str:
    preview = tool.preview("10")
    assert preview["removal_available"] is True
    return str(tool.prepare("10", preview["plan_id"])["confirmation_id"])


@pytest.mark.parametrize("size,stop", [(501, 1), (10_000, 2), (100_000, 3)])
@pytest.mark.parametrize("crash", [False, True])
def test_long_repeat_receipts_survive_a_stop_and_interrupted_undo(repeat_case, size, stop, crash):
    tool, plex, _ = repeat_case
    _verify(tool, plex)
    rows = plex.lists["10"][1]
    rows[:] = [
        PlexPlaylistItem(
            1000 + i,
            "40" if i in {0, 3, size // 2, size - 2} else str(i + 1000),
            None,
            None,
            None,
            (),
        )
        for i in range(size)
    ]
    original = plex.order()
    confirmation = _prepare(tool)
    progress = []
    if crash:

        def interrupt(done, total, note):
            if done == stop - 1:
                plex.interrupt_action, plex.interrupt_after = "remove", True

        with pytest.raises(RuntimeError, match="interruption"):
            tool.execute("10", confirmation, progress=interrupt)
        change = confirmation.split(".")[0]
    else:
        result = tool.execute(
            "10",
            confirmation,
            progress=lambda done, total, _: progress.append((done, total)),
            is_cancelled=lambda: (stop, 3) in progress,
        )
        assert result["removed_count"] == stop
        assert result["status"] == ("removed" if stop == 3 else "stopped")
        change = result["change_id"]
    events = tool._repository().journal.events(change)
    assert sum(len(event.details.get("backup", [])) for event in events) == size
    assert not any(event.details.get("before") for event in events)
    plex.interrupt_action, plex.interrupt_after = "move", True
    with pytest.raises(RuntimeError, match="interruption"):
        tool.undo(change)
    assert tool.undo(change)["restored_count"] == stop
    assert [key for _, key in plex.order()] == [key for _, key in original]
    assert len({entry for entry, _ in plex.order()}) == size
    assert all(row == original[i] for i, row in enumerate(plex.order()) if row[1] != "40")


def test_interrupted_undo_uses_the_actual_subset_of_approved_repeats(repeat_case, monkeypatch):
    tool, plex, _ = repeat_case
    _verify(tool, plex)
    rows = plex.lists["10"][1]
    rows[:] = [
        PlexPlaylistItem(
            1000 + i, "40" if i in {0, 3, 499} else str(i + 1000), None, None, None, ()
        )
        for i in range(501)
    ]
    original = plex.order()
    # An equivalent receipt lists approved occurrences in playlist order. Only the
    # last one actually left. The verified order at Undo decides which one it was.
    begin = tool._begin

    def save(kind, key, confirmation, server, details):
        details["removed"] = tuple(reversed(details["removed"]))
        begin(kind, key, confirmation, server, details)

    monkeypatch.setattr(tool, "_begin", save)
    confirmation = _prepare(tool)
    plex.interrupt_action, plex.interrupt_after = "remove", True
    with pytest.raises(RuntimeError, match="interruption"):
        tool.execute("10", confirmation)
    change = confirmation.split(".")[0]
    plex.interrupt_action, plex.interrupt_after = "move", True
    with pytest.raises(RuntimeError, match="interruption"):
        tool.undo(change)
    assert tool.undo(change)["restored_count"] == 1
    assert [key for _, key in plex.order()] == [key for _, key in original]
    assert plex.order()[3] == original[3]


def test_long_repeat_undo_rejects_foreign_entry_and_incomplete_backup(repeat_case, monkeypatch):
    tool, plex, _ = repeat_case
    _verify(tool, plex)
    rows = plex.lists["10"][1]
    rows.extend(PlexPlaylistItem(i, str(i), None, None, None, ()) for i in range(1000, 3000))
    change = tool.execute("10", _prepare(tool))["change_id"]
    commands = list(plex.commands)
    rows.reverse()
    with pytest.raises(ValueError, match="changed"):
        tool.undo(change)
    rows.reverse()
    repo = tool._repository()
    events = repo.journal.events(change)
    monkeypatch.setattr(tool, "_repository", lambda: repo)
    monkeypatch.setattr(repo.journal, "events", lambda _: events[2:])
    with pytest.raises(ValueError, match="incomplete"):
        tool.undo(change)
    assert plex.commands == commands


_WRITES = (
    ("prepare", {"playlist_key": "10", "plan_id": "a" * 64}),
    ("execute", {"playlist_key": "10", "confirmation_id": "a" * 32 + "." + "b" * 64}),
    ("verify.execute", {"playlist_key": "10", "confirmation_id": "a" * 32 + "." + "b" * 64}),
)
_OPT_IN_LABEL = "Allow removing repeats from Plex playlists"


@pytest.mark.allow_loopback
def test_plex_repeat_writes_require_opt_in_in_http_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:

        def refuse_plex(*_args, **_kwargs):
            pytest.fail("The disabled write attempted to configure a Plex client")

        monkeypatch.setattr(service, "_configured_plex", refuse_plex)
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            for operation, arguments in _WRITES:
                response = client.post(
                    f"/v1/plex/playlists/repeats/{operation.replace('.', '/')}",
                    json=arguments,
                    headers={"Authorization": "Bearer test-token"},
                )
                assert response.status_code == 400, response.text
                assert _OPT_IN_LABEL in response.text

        async def check_mcp() -> None:
            async with Client(create_mcp_server(service)) as mcp:
                for operation, arguments in _WRITES:
                    result = await mcp.call_tool(
                        f"plex_playlists_repeats_{operation.replace('.', '_')}", arguments
                    )
                    assert result.is_error
                    assert _OPT_IN_LABEL in str(result.content)

        asyncio.run(check_mcp())


@pytest.mark.parametrize(("operation", "arguments"), _WRITES)
def test_plex_repeat_writes_require_opt_in_in_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    operation: str,
    arguments: dict[str, str],
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path))
    )
    qualified = f"plex.playlists.repeats.{operation}"
    assert main(["automation", "call", qualified, "--input", json.dumps(arguments)]) != 0
    capture = capsys.readouterr()
    assert _OPT_IN_LABEL in capture.out + capture.err


def test_disabling_repeat_removal_blocks_prepared_changes_but_allows_undo(repeat_case: Any) -> None:
    tool, plex, settings = repeat_case
    _verify(tool, plex)
    confirmation = _prepare(tool)
    original = plex.order()
    settings.plex_playlist_repeat_write_enabled = False

    preview = tool.preview("10")
    assert not preview["removal_available"]
    assert _OPT_IN_LABEL in preview["reason"]
    assert tool.audit("10")["repeat_count"] == 1
    with pytest.raises(ValueError, match=_OPT_IN_LABEL):
        tool.execute("10", confirmation)
    assert plex.order() == original

    settings.plex_playlist_repeat_write_enabled = True
    receipt = tool.execute("10", _prepare(tool))
    settings.plex_playlist_repeat_write_enabled = False
    assert tool.undo(receipt["change_id"])["status"] == "undone"
    assert [key for _, key in plex.order()] == [key for _, key in original]


def test_unstopped_preview_never_records_a_wait_or_closes_an_earlier_change(
    repeat_case: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.batch_planning import plan_digest
    from beatneat.automation import plex_playlist_hold as holds

    tool, plex, _ = repeat_case
    _verify(tool, plex)
    head = SimpleNamespace(change_id="1" * 32, started={}, latest={}, open=False)
    monkeypatch.setattr(holds.PlexArrangeJournal, "waiting", lambda _journal: [head])
    monkeypatch.setattr(holds, "_written", lambda *_: {"10"})

    head.started["machine"] = plan_digest([plex.machine])

    def count(_journal, _head, *, note=True):
        assert not note

    monkeypatch.setattr(holds, "counted", count)
    monkeypatch.setattr(holds, "look_at", lambda *_: pytest.fail("preview closed a change"))
    assert tool.preview("10")["removal_available"]


@pytest.mark.allow_loopback
def test_stopped_preview_is_read_only_on_all_transports(
    repeat_case: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from beatneat.automation.service import changes_library
    from beatneat.ui.messages_tools_plex import PLAYLIST_CARRY_INTERRUPTED

    tool, plex, settings = repeat_case
    plex.lists["10"][1].append(PlexPlaylistItem(18, "41", None, "Another repeat", None, ()))
    _verify(tool, plex)
    stop = []
    result = tool.execute(
        "10", _prepare(tool), progress=lambda n, *_: stop.append(n), is_cancelled=lambda: 1 in stop
    )
    head = tool._repository().journal.entry(result["change_id"])
    operation = "plex.playlists.repeats.preview"
    assert not changes_library(operation)
    reason = PLAYLIST_CARRY_INTERRUPTED.text.format(name=plex.lists["10"][0], position=5)
    args = {"playlist_key": "10"}
    lease = WriterLease(tool.service.engine, kind="synthetic writer")
    try:
        assert lease.start()
        with TestClient(create_api_app(tool.service, api_token="test-token")) as client:
            response = client.post(
                "/v1/plex/playlists/repeats/preview",
                json=args,
                headers={"Authorization": "Bearer test-token"},
            )
            assert response.status_code == 200 and response.json()["reason"] == reason

        async def check_mcp() -> None:
            async with Client(create_mcp_server(tool.service)) as mcp:
                name = operation.replace(".", "_")
                (item,) = [item for item in (await mcp.list_tools()).tools if item.name == name]
                assert item.annotations.read_only_hint
                reply = await mcp.call_tool(name, args)
                assert not reply.is_error and reply.structured_content["reason"] == reason

        asyncio.run(check_mcp())
        monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: tool.service.paths))
        monkeypatch.setattr(
            AutomationService, "_configured_plex", lambda self: (settings, plex, None)
        )
        capsys.readouterr()
        assert main(["automation", "call", operation, "--input", json.dumps(args)]) == 0
        assert reason in json.loads(capsys.readouterr().out)["reason"]
        assert tool._repository().journal.entry(result["change_id"]) == head
    finally:
        lease.stop()


def test_stop_leaves_verified_removal_receipt_and_needs_a_fresh_preview(repeat_case: Any) -> None:
    tool, plex, _ = repeat_case
    plex.lists["10"][1].append(PlexPlaylistItem(18, "41", None, "Another repeat", None, ()))
    original = plex.order()
    _verify(tool, plex)
    confirmation = _prepare(tool)
    counters: list[tuple[int, int]] = []

    def progress(done: int, total: int, _message: str) -> None:
        counters.append((done, total))

    result = tool.execute(
        "10",
        confirmation,
        progress=progress,
        is_cancelled=lambda: (1, 2) in counters,
    )
    assert result["status"] == "stopped"
    assert result["removed_count"] == 1
    assert counters == [(0, 2), (1, 2)]
    assert plex.order() == original[:-1]
    with pytest.raises(ValueError, match="stopped at song 5"):
        tool.execute("10", confirmation)

    new_preview = tool.preview("10")
    assert new_preview["remove_count"] == 1
    assert tool.undo(result["change_id"])["status"] == "undone"
    assert plex.order()[:-1] == original[:-1]
    assert plex.order()[-1][1] == original[-1][1]


@pytest.mark.parametrize("keep", ["first", "last"])
def test_scratch_proof_and_exact_remove_and_undo(repeat_case: Any, keep: str) -> None:
    tool, plex, settings = repeat_case
    settings.plex_playlist_repeat_keep = keep
    original = plex.order()
    before = tool.preview("10")
    assert before["plan_id"] is None
    with pytest.raises(ValueError, match="restores its original position"):
        tool.execute("10", "0" * 32 + "." + "0" * 64)
    proof = _verify(tool, plex)
    assert proof["order_restored"] and proof["scratch_deleted"]
    assert plex.lists.keys() == {"10"}
    assert plex.order() == original
    assert all(key != "10" for _, key, _ in plex.commands)
    plex.commands.clear()
    confirmation = _prepare(tool)
    assert plex.commands == []
    result = tool.execute("10", confirmation)
    assert result["status"] == "removed"
    removed = 6 if keep == "first" else 5
    assert plex.commands == [("remove", "10", removed)]
    assert plex.order() == [entry for entry in original if entry[0] != removed]
    with pytest.raises(ValueError):
        tool.execute("10", confirmation)
    assert tool.undo(result["change_id"])["restored_count"] == 1
    assert [key for _, key in plex.order()] == [key for _, key in original]
    assert [entry for entry in plex.order() if entry[0] < 100] == [
        entry for entry in original if entry[0] != removed
    ]
    with pytest.raises(ValueError, match="already been undone"):
        tool.undo(result["change_id"])


def test_repeat_suppression_stops_without_deleting_unconfirmed_scratch(repeat_case: Any) -> None:
    tool, plex, _ = repeat_case
    original = plex.order()
    assert _verify(tool, plex)["status"] == "verified"
    plex.commands.clear()
    plex.ignore_repeats = True
    proof = _verify(tool, plex)
    assert proof["status"] == "failed"
    assert proof["scratch_deleted"] is False
    assert proof["order_restored"] is False
    assert plex.order() == original
    assert all(key != "10" for _, key, _ in plex.commands)
    assert tool.preview("10")["removal_available"] is False


def test_renamed_scratch_is_retained_when_ownership_cannot_be_proved(repeat_case: Any) -> None:
    tool, plex, _ = repeat_case
    plex.steal_scratch = True
    proof = _verify(tool, plex)
    assert proof["status"] == "failed"
    assert proof["scratch_deleted"] is False
    assert [action for action, _, _ in plex.commands] == ["create", "append"]
    assert tool.preview("10")["removal_available"] is False


def test_changed_server_or_tracks_prevent_unsafe_removal(
    repeat_case: Any,
) -> None:
    tool, plex, _ = repeat_case
    assert _verify(tool, plex)["status"] == "verified"
    confirmation = _prepare(tool)
    plex.commands.clear()
    plex.version = "0.2"
    assert tool.preview("10")["removal_available"] is False
    with pytest.raises(ValueError, match="restores its original position"):
        tool.execute("10", confirmation)
    plex.version = "0.1"
    plex.machine = "foreign"
    assert tool.preview("10")["removal_available"] is False
    plex.machine = "synthetic"
    plex.known_keys.remove("40")
    with pytest.raises(ValueError, match="verify every track"):
        tool.execute("10", confirmation)
    assert plex.commands == []


def test_does_not_restore_over_an_external_edit(repeat_case: Any) -> None:
    tool, plex, _ = repeat_case
    _verify(tool, plex)
    receipt = tool.execute("10", _prepare(tool))["change_id"]
    plex.lists["10"][1].reverse()
    plex.commands.clear()
    with pytest.raises(ValueError, match="Undo cannot safely continue"):
        tool.undo(receipt)
    assert plex.commands == []


@pytest.mark.parametrize("after", [False, True])
def test_undo_pauses_after_an_interrupted_append_without_creating_an_extra_repeat(
    repeat_case: Any, after: bool
) -> None:
    tool, plex, _ = repeat_case
    _verify(tool, plex)
    original = plex.order()
    receipt = tool.execute("10", _prepare(tool))["change_id"]
    plex.commands.clear()
    plex.interrupt_action = "append"
    plex.interrupt_after = after
    failure = RuntimeError if after else PlexIntegrationError
    with pytest.raises(failure, match="Synthetic"):
        tool.undo(receipt)
    with pytest.raises(ValueError, match="couldn't confirm"):
        tool.undo(receipt)
    assert len(plex.order()) == len(original) - (not after)
    assert sum(action == "append" for action, _, _ in plex.commands) == 1


def test_removal_refuses_the_replaced_confirmation_and_a_stale_preview(repeat_case: Any) -> None:
    tool, plex, settings = repeat_case
    _verify(tool, plex)
    first = _prepare(tool)
    second = _prepare(tool)
    plex.commands.clear()
    with pytest.raises(ValueError, match="replaced, expired or already used"):
        tool.execute("10", first)
    settings.plex_playlist_repeat_keep = "last"
    with pytest.raises(ValueError, match="preview changed"):
        tool.execute("10", second)
    assert plex.commands == []


def test_interrupted_removal_can_undo_the_actual_subset(repeat_case: Any) -> None:
    tool, plex, _ = repeat_case
    _verify(tool, plex)
    rows = plex.lists["10"][1]
    rows.insert(1, PlexPlaylistItem(88, "40", None, "Repeat", None, ()))
    original = plex.order()
    confirmation = _prepare(tool)
    plex.interrupt_action = "remove"
    plex.interrupt_after = True
    with pytest.raises(RuntimeError, match="process interruption"):
        tool.execute("10", confirmation)
    assert plex.order() == [row for row in original if row[0] != 6]
    assert tool.undo(confirmation.partition(".")[0])["restored_count"] == 1
    assert [key for _, key in plex.order()] == [key for _, key in original]


def test_multiple_repeats_recover_after_a_move_was_sent(repeat_case: Any) -> None:
    tool, plex, _ = repeat_case
    _verify(tool, plex)
    rows = plex.lists["10"][1]
    rows.insert(1, PlexPlaylistItem(88, "40", None, "Repeat", None, ()))
    rows.insert(3, PlexPlaylistItem(89, "42", None, "Repeat", None, ()))
    original = plex.order()
    receipt = tool.execute("10", _prepare(tool))["change_id"]
    kept = plex.order()
    assert len(kept) == 3
    plex.commands.clear()
    plex.interrupt_action = "move"
    plex.interrupt_after = True
    with pytest.raises(RuntimeError, match="Synthetic"):
        tool.undo(receipt)
    assert tool.undo(receipt)["restored_count"] == 3
    assert [key for _, key in plex.order()] == [key for _, key in original]
    assert [row for row in plex.order() if row in kept] == kept
    assert sum(action == "append" for action, _, _ in plex.commands) == 3


def test_uses_the_existing_writer_and_refuses_when_desktop_is_in_safe_mode(
    repeat_case: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, plex, _ = repeat_case
    lease = WriterLease(tool.service.engine, kind="synthetic test")
    try:
        assert lease.start()
        tool.service.writer_lease = lease
        monkeypatch.setattr(tool.service, "derived_writes_gate", lambda: False)
        assert tool.preview("10")["removal_available"] is False
        with pytest.raises(WriterLeaseUnavailableError, match="cannot write"):
            tool.verify_preview("10")
        monkeypatch.setattr(tool.service, "derived_writes_gate", lambda: True)
        assert _verify(tool, plex)["status"] == "verified"
        assert lease.held
    finally:
        lease.stop()
