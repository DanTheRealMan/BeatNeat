"""Synthetic, one-use M3U previews, verified creation, interruption and guarded Undo."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from beatneat.application.plex_integration import (
    PlaylistIdentity,
    PlexIntegrationError,
    PlexItemPlays,
    PlexPathMapper,
    PlexPlaylist,
    PlexPlaylistItem,
)
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.writer_lease import WriterLeaseUnavailableError


class FakePlex:
    server_url = "https://plex.example.test"

    def __init__(self) -> None:
        self.machine = "synthetic"
        self.rows = {"45": "/music/West.mp3", "46": "/music/East.mp3"}
        self.existing = [PlaylistIdentity("1", "First", False, 0, "a", "a")]
        self.created = None
        self.items = []
        self.writes = []
        self.reads = 0
        self.stop_after = None
        self.lost_delete = False
        self.nonempty_reads = []
        self.windows = []

    def status(self):
        return SimpleNamespace(machine_identifier=self.machine)

    def iter_track_plays(self, library, **_kwargs):
        self.reads += 1
        yield tuple(PlexItemPlays(key, 0, None, (path,)) for key, path in self.rows.items())

    def playlist_inventory(self):
        return (*self.existing, *((self.created,) if self.created else ()))

    def playlist_gone(self, key):
        return all(item.rating_key != key for item in self.playlist_inventory())

    def playlist_exists(self, key):
        return any(item.rating_key == key for item in self.playlist_inventory())

    def list_playlist_items(self, key):
        assert key == "77"
        if self.items:
            self.nonempty_reads.append(len(self.items))
        return tuple(self.items)

    def playlist_item_page(self, key, *, offset, limit):
        assert key == "77" and offset <= len(self.items) <= offset + limit
        self.windows.append((offset, limit))
        return tuple(self.items[offset:])

    def create_static_audio_playlist(self, title):
        self.writes.append("create")
        assert not self.created
        self.created = PlaylistIdentity("77", title, True, 0, "original", "empty")
        return PlexPlaylist("77", title, False, 0)

    def add_playlist_items(self, key, page, *, machine_identifier):
        assert key == "77" and machine_identifier == self.machine
        self.writes.append(len(page))
        for rating in page:
            if self.stop_after == len(self.items):
                raise PlexIntegrationError("Interrupted")
            self.items.append(
                PlexPlaylistItem(
                    len(self.items) + 1,
                    rating,
                    "guid-" + rating,
                    "Song",
                    None,
                    (self.rows[rating],),
                )
            )
            self.created = replace(self.created, count=len(self.items), digest=str(len(self.items)))

    def delete_static_audio_playlist(self, key):
        assert key == "77" and self.created
        self.writes.append("delete")
        self.created = None
        self.items.clear()
        if self.lost_delete:
            raise PlexIntegrationError("Lost reply")


@pytest.fixture
def case(tmp_path, monkeypatch):
    from beatneat.automation.m3u_playlists import M3uPlaylists

    source = tmp_path / "Sunrise.m3u8"
    source.write_text("#EXTM3U\nEast.mp3\nWest.mp3\nEast.mp3\n", encoding="utf8")
    (tmp_path / "West.mp3").write_bytes(b"west")
    (tmp_path / "East.mp3").write_bytes(b"east")
    client = FakePlex()
    mapper = PlexPathMapper(str(tmp_path), "/music")
    settings = SimpleNamespace(plex_library_key="11", plex_windows_root=str(tmp_path))
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "test-app"))) as service:
        monkeypatch.setattr(service, "_configured_plex", lambda: (settings, client, mapper))
        yield SimpleNamespace(
            client=client,
            settings=settings,
            service=service,
            ops=M3uPlaylists(service),
            source=source,
        )


def test_default_keeps_first_paging_is_stable_and_undo_never_touches_music(case):
    before = case.source.read_bytes()
    result = case.ops.preview(path=str(case.source), limit=2)
    assert result["status"] == "ready" and result["name"] == "Sunrise"
    assert result["total"] == 3 and result["repeats"] == 1 and result["tracks"] == 2
    assert [r["line"] for r in result["entries"]] == [2, 3]
    last = case.ops.preview(preview_id=result["preview_id"], offset=2)
    assert last["entries"][0]["outcome"] == "repeat"
    assert case.client.reads == 1 and not case.client.writes
    assert last["confirmation_id"] == result["confirmation_id"]
    applied = case.ops.execute(result["confirmation_id"])
    assert [i.rating_key for i in case.client.items] == ["46", "45"]
    assert applied["tracks"] == 2
    with pytest.raises(ValueError):
        case.ops.execute(result["confirmation_id"])
    # A generic recipe Undo cannot bypass this format's stricter identity checks.
    with pytest.raises(ValueError):
        PlexPlaylistRecipes(case.service).undo(applied["change_id"])
    case.client.lost_delete = True
    assert case.ops.undo(applied["change_id"])["status"] == "undone"
    assert case.client.existing[0].title == "First"
    assert case.client.writes == ["create", 2, "delete"]
    assert case.source.read_bytes() == before
    assert (case.source.parent / "West.mp3").read_bytes() == b"west"
    with pytest.raises(ValueError):
        case.ops.undo(applied["change_id"])


def test_missing_entries_need_explicit_choice_and_every_omission_is_journaled(case):
    lines = [str(i) + "x" * 120 + ".mp3" for i in range(600)]
    case.source.write_text("West.mp3\nWest.mp3\n" + "\n".join(lines), encoding="utf8")
    result = case.ops.preview(path=str(case.source))
    assert result["status"] == "blocked" and result["missing"] == 600
    assert not result["confirmation_id"] and result["tracks"] == 1
    with pytest.raises(ValueError):
        case.ops.execute(result["preview_id"])
    preview = case.ops.preview(path=str(case.source), allow_missing=True)
    assert preview["first_skipped"] == 1
    page = case.ops.preview(preview_id=preview["preview_id"], skipped_only=True, offset=600)
    assert page["total"] == 601
    assert [row["line"] for row in page["entries"]] == [602]
    assert page["confirmation_id"] == preview["confirmation_id"]
    applied = case.ops.execute(preview["confirmation_id"])
    events = PlexPlaylistRecipes(case.service).journal.events(applied["change_id"])
    skips = [row for event in events for row in event.details.get("omissions", [])]
    assert [row["line"] for row in skips] == list(range(2, 603))
    assert skips[0]["outcome"] == "repeat" and skips[-1]["path"] == lines[-1]
    assert all(row["reason"] for row in skips)
    assert case.ops.undo(applied["change_id"])["status"] == "undone"


def test_name_conflicts_use_all_playlists_and_require_a_fresh_choice(case):
    case.client.existing.append(PlaylistIdentity("2", "FIRST (2)", True, 0, "a", "a"))
    result = case.ops.preview(path=str(case.source), name="first")
    assert result["suggested_name"] == "first (3)"
    assert not result["confirmation_id"] and result["status"] == "blocked"
    preview = case.ops.preview(path=str(case.source), name=result["suggested_name"])
    assert preview["status"] == "ready"
    case.client.existing.append(PlaylistIdentity("3", "first (3)", False, 0, "z", "z"))
    with pytest.raises(ValueError):
        case.ops.execute(preview["confirmation_id"])
    assert not case.client.writes


@pytest.mark.parametrize("changed", ["source", "library", "order", "machine", "writer"])
def test_stale_or_unauthorized_preview_cannot_start(case, changed):
    result = case.ops.preview(path=str(case.source))
    if changed == "source":
        case.source.write_bytes(case.source.read_bytes() + b"# changed")
    elif changed == "library":
        case.settings.plex_library_key = "2"
    elif changed == "machine":
        case.client.machine = "other"
    elif changed == "writer":
        case.service.derived_writes_gate = lambda: False
    else:
        case.client.rows = {"45": "/music/East.mp3", "46": "/music/West.mp3"}
    with pytest.raises((ValueError, WriterLeaseUnavailableError)):
        case.ops.execute(result["confirmation_id"])
    assert not case.client.writes


@pytest.mark.parametrize("change", ["identity", "order", "entry", "smart", "machine"])
def test_even_partial_undo_refuses_external_edits(case, change):
    preview = case.ops.preview(path=str(case.source))
    applied = case.ops.execute(preview["confirmation_id"])
    client = case.client
    if change == "identity":
        client.created = replace(client.created, stable_digest="replacement")
    elif change == "order":
        client.items.reverse()
    elif change == "entry":
        client.items[0] = replace(client.items[0], playlist_item_id=58)
    elif change == "smart":
        client.created = replace(client.created, static_audio=False)
    else:
        client.machine = "different"
    with pytest.raises(ValueError):
        case.ops.undo(applied["change_id"])
    assert "delete" not in client.writes


def test_metadata_changes_do_not_block_undo_if_entry_and_song_ids_match(case):
    preview = case.ops.preview(path=str(case.source))
    result = case.ops.execute(preview["confirmation_id"])
    case.client.created = replace(case.client.created, digest="new date")
    case.client.items[0] = replace(
        case.client.items[0], title="Corrected", artist="New", file_paths=("/music/moved.mp3",)
    )
    assert case.ops.undo(result["change_id"])["status"] == "undone"


def test_unicode_spaces_and_joiners_in_playlist_names_are_kept(case):
    name = "\u3000Night\u3000Time\u00a0A\u00adB\u200d\u00a0"
    preview = case.service.invoke(
        "plex.playlists.m3u.preview", {"path": str(case.source), "name": name}
    )
    assert preview["name"] == name
    case.ops.execute(preview["confirmation_id"])
    assert case.client.created.title == name


@pytest.mark.parametrize("invalid", ["bad\tname", "line\nend", "line\u2029end", "\x00", "name\t"])
def test_control_characters_and_line_breaks_in_a_name_are_refused(case, invalid):
    with pytest.raises(ValueError):
        case.service.invoke(
            "plex.playlists.m3u.preview", {"path": str(case.source), "name": invalid}
        )


def test_changing_section_offers_readable_retry_and_starts_no_creation(case, monkeypatch):
    from beatneat.application.plex_integration import PlexListingChangedError

    def changing(*_args, **_kwargs):
        raise PlexListingChangedError("Songs moved.")

    monkeypatch.setattr(case.client, "iter_track_plays", changing)
    with pytest.raises(ValueError, match="Plex kept changing"):
        case.ops.preview(path=str(case.source))
    assert not case.client.writes


def test_unsupported_long_line_round_trips_through_bounded_journal_events(case):
    line = "x" * 90_000
    case.source.write_text("West.mp3\n" + line, encoding="utf8")
    preview = case.ops.preview(path=str(case.source), allow_missing=True)
    assert preview["entries"][1]["path"] == line
    result = case.ops.execute(preview["confirmation_id"])
    events = case.ops.journal.events(result["change_id"])
    skipped = [part for event in events for part in event.details.get("omissions", ())]
    assert "".join(part["path"] for part in skipped) == line
    assert [part["line"] for part in skipped] == [2] * len(skipped)
    assert case.ops.undo(result["change_id"])["status"] == "undone"


def test_interrupt_inside_a_page_can_be_undone_only_while_unchanged(case):
    preview = case.ops.preview(path=str(case.source))
    case.client.stop_after = 1
    result = case.ops.execute(preview["confirmation_id"])
    assert result["status"] == "interrupted" and result["tracks"] == 1
    original = case.client.items[0]
    case.client.items[0] = replace(original, playlist_item_id=22)
    with pytest.raises(ValueError):
        case.ops.undo(result["change_id"])
    assert "delete" not in case.client.writes
    case.client.items[0] = original
    assert case.ops.undo(result["change_id"])["status"] == "undone"


def test_cancel_before_write_does_not_consume_the_preview(case):
    preview = case.ops.preview(path=str(case.source))
    result = case.ops.execute(preview["confirmation_id"], begin_write=lambda message: False)
    assert result["status"] == "cancelled" and not case.client.writes
    assert case.ops.execute(preview["confirmation_id"])["status"] == "applied"


def test_rechecks_song_evidence_after_the_final_plex_read(case):
    preview = case.ops.preview(path=str(case.source))

    def swap(_message):
        (case.source.parent / "West.mp3").write_bytes(b"replacement at same path")
        return True

    with pytest.raises(ValueError, match="changed"):
        case.ops.execute(preview["confirmation_id"], begin_write=swap)
    assert not case.client.writes


def test_cancel_during_section_scan_stops_before_another_page(case, monkeypatch):
    import threading

    entered, release = threading.Event(), threading.Event()
    pages = []

    def catalog(*_args, **_kwargs):
        pages.append(1)
        entered.set()
        if not release.wait(15):
            raise TimeoutError("The test did not release the first page.")
        yield (PlexItemPlays("45", 0, None, ("/music/West.mp3",)),)
        pages.append(2)
        yield (PlexItemPlays("46", 0, None, ("/music/East.mp3",)),)

    monkeypatch.setattr(case.client, "iter_track_plays", catalog)
    case.service.operation_runs.background = True
    run = case.service.submit_operation_run(
        "plex.playlists.m3u.preview", {"path": str(case.source)}
    )
    try:
        assert entered.wait(15)
        assert case.service.cancel_operation_run(run["run_id"])["outcome"] == "requested"
    finally:
        release.set()
    assert case.service.get_operation_run(run["run_id"], wait_seconds=15)["status"] == "cancelled"
    assert pages == [1] and not case.client.writes


def test_scale_large_numeric_ids_are_never_cut_and_a_half_write_can_be_undone(case, monkeypatch):
    from beatneat.application import m3u_import

    # Replace only the file attributes of synthetic songs for this scale test.
    info = (case.source.parent / "West.mp3").stat()
    monkeypatch.setattr(m3u_import, "_file", lambda path: info)
    case.client.rows = {str(100_000_000_000 + i): f"/music/Track {i}.mp3" for i in range(10_001)}
    lines = [f"Track {i}.mp3" for i in range(10_001)]
    case.source.write_text("\n".join(lines), encoding="utf8")
    blocked = case.ops.preview(path=str(case.source))
    assert not blocked["confirmation_id"] and "10,001" in blocked["reason"]
    case.source.write_text("\n".join(lines[:-1]), encoding="utf8")
    for interrupted in [True, False]:
        case.client.stop_after = 5000 if interrupted else None
        result = case.ops.preview(path=str(case.source))
        assert result["tracks"] == 10000
        last = case.ops.preview(preview_id=result["preview_id"], offset=9999)
        assert last["entries"][0]["line"] == 10000
        observed = []
        case.client.windows.clear()
        case.client.nonempty_reads.clear()
        messages = []
        applied = case.ops.execute(
            result["confirmation_id"],
            progress=messages.append,
            position=lambda done, total, _message, counts=observed: counts.append((done, total)),
        )
        count = 5000 if interrupted else 10000
        assert any("BeatNeat's other playlist work waits until then" in m for m in messages)
        assert case.client.nonempty_reads == ([] if interrupted else [10000])
        assert case.client.windows == [
            (i, 250) for i in range(0, count + (250 if interrupted else 0), 250)
        ]
        assert observed[0] == (0, 10000)
        assert observed[-1] == (count, 10000)
        assert observed == sorted(observed)
        assert applied["status"] == ("interrupted" if interrupted else "applied")
        assert [row.rating_key for row in case.client.items] == list(case.client.rows)[:count]
        with case.service.session_factory() as session:
            assert (
                session.scalar(
                    text(
                        "SELECT max(length(CAST(payload_document AS BLOB))) "
                        "FROM plex_playlist_recipe_events"
                    )
                )
                <= 65536
            )
        if interrupted:
            created = case.client.created
            case.client.created = replace(created, stable_digest="replacement")
            with pytest.raises(ValueError):
                case.ops.undo(applied["change_id"])
            case.client.created = created
            case.client.items.reverse()
            with pytest.raises(ValueError):
                case.ops.undo(applied["change_id"])
            case.client.items.reverse()
            assert "delete" not in case.client.writes
        assert case.ops.undo(applied["change_id"])["status"] == "undone"


def test_rechecks_after_writer_admission_and_rejects_a_late_conflict(case):
    preview = case.ops.preview(path=str(case.source))

    def late(_message):
        case.client.existing.append(PlaylistIdentity("2", "Sunrise", False, 0, "x", "x"))
        return True

    with pytest.raises(ValueError):
        case.ops.execute(preview["confirmation_id"], begin_write=late)
    assert not case.client.writes


def test_duplicate_name_after_create_is_reported_without_touching_the_other_list(case, monkeypatch):
    client = case.client
    create = client.create_static_audio_playlist
    other = PlaylistIdentity("50", "SUNRISE", False, 0, "other", "other")

    def raced(title):
        playlist = create(title)
        client.existing.append(other)
        return playlist

    monkeypatch.setattr(client, "create_static_audio_playlist", raced)
    result = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    assert result["status"] == "applied"
    assert result["same_name"] and "another playlist with the same name" in result["message"]
    assert case.ops.undo(result["change_id"])["status"] == "undone"
    assert other in client.existing


def test_tail_checks_cannot_authorize_undo_after_earlier_entries_change(case, monkeypatch):
    from beatneat.application import m3u_import

    client = case.client
    info = (case.source.parent / "West.mp3").stat()
    monkeypatch.setattr(m3u_import, "_file", lambda path: info)
    client.rows = {str(i): f"/music/Track {i}.mp3" for i in range(1, 300)}
    case.source.write_text("\n".join(f"Track {i}.mp3" for i in range(1, 300)), encoding="utf8")
    send = client.add_playlist_items

    def changed(key, page, **kwargs):
        if client.items:
            client.items[0], client.items[1] = client.items[1], client.items[0]
        send(key, page, **kwargs)

    monkeypatch.setattr(client, "add_playlist_items", changed)
    result = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    assert result["status"] == "interrupted"
    assert client.windows == [(0, 250), (250, 49)]
    assert client.nonempty_reads == [299]
    with pytest.raises(ValueError):
        case.ops.undo(result["change_id"])
    assert client.writes == ["create", 250, 49]


def test_rechecks_each_page_before_sending_to_a_changed_list(case):
    preview = case.ops.preview(path=str(case.source))

    def edit(_message):
        if case.client.created:
            case.client.items.append(
                PlexPlaylistItem(123, "454", "added", "Song", None, ("/music/Other.mp3",))
            )

    result = case.ops.execute(preview["confirmation_id"], progress=edit)
    assert result["status"] == "interrupted"
    assert case.client.writes == ["create"]
    with pytest.raises(ValueError):
        case.ops.undo(result["change_id"])


def test_no_confirmed_key_means_no_delete_authority(case, monkeypatch):
    preview = case.ops.preview(path=str(case.source))
    monkeypatch.setattr(
        case.client,
        "create_static_audio_playlist",
        lambda title: PlexPlaylist("1", title, False, 0),
    )
    interrupted = case.ops.execute(preview["confirmation_id"])
    assert interrupted["status"] == "interrupted"
    assert case.ops.undo(interrupted["change_id"])["status"] == "abandoned"
    assert not case.client.writes


@pytest.mark.allow_loopback
def test_paging_and_changes_use_the_same_cli_http_and_mcp_contract(case, monkeypatch, capsys):
    import asyncio
    import json

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server
    from beatneat.automation.runs import RUN_SPECS
    from beatneat.cli import main

    async def tool(action, arguments):
        async with Client(create_mcp_server(case.service)) as client:
            result = await client.call_tool("plex_playlists_m3u_" + action, arguments)
        assert not result.is_error
        return json.loads("".join(getattr(item, "text", "") for item in result.content))

    for action in ("preview", "execute", "undo"):
        assert RUN_SPECS["plex.playlists.m3u." + action].stop == "before_write"
    operation = "plex.playlists.m3u.preview"
    preview = case.service.invoke(operation, {"path": str(case.source), "limit": 1})
    args = {"preview_id": preview["preview_id"], "skipped_only": True, "limit": 1}
    expected = case.service.invoke(operation, args)
    assert expected["entries"][0]["line"] == 4
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: case.service.paths))
    assert main(["automation", "call", operation, "--input", json.dumps(args)]) == 0
    assert json.loads(capsys.readouterr().out) == expected
    assert asyncio.run(tool("preview", args)) == expected
    headers = {"Authorization": "Bearer synthetic-test"}
    prefix = "/v1/plex/playlists/m3u/"
    with TestClient(create_api_app(case.service, api_token="synthetic-test")) as client:
        assert client.post(prefix + "preview", json=args).status_code in {401, 403}
        page = client.post(prefix + "preview", json=args, headers=headers)
        assert page.status_code == 200 and page.json() == expected
        applied = client.post(
            prefix + "execute",
            json={"confirmation_id": preview["confirmation_id"]},
            headers=headers,
        )
        assert applied.status_code == 200 and applied.json()["status"] == "applied"
    change_id = applied.json()["change_id"]
    assert asyncio.run(tool("undo", {"change_id": change_id}))["status"] == "undone"
    case.client.stop_after = 1
    interrupted = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    args = {"change_id": interrupted["change_id"], "mode": "preview_keep"}
    confirmation = asyncio.run(tool("undo", args))
    assert confirmation["status"] == "confirm_keep"
    with TestClient(create_api_app(case.service, api_token="synthetic-test")) as client:
        keep = {**args, "mode": "keep", "confirmation_id": confirmation["confirmation_id"]}
        assert (
            client.post(prefix + "undo", json={**keep, "mode": "undo"}, headers=headers).status_code
            == 400
        )
        assert client.post(prefix + "undo", json=keep, headers=headers).json()["status"] == "kept"
    assert len(case.client.items) == 1


def test_changed_library_requires_the_original_number_only_for_undo(case):
    case.client.stop_after = 1
    result = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    change = result["change_id"]
    case.settings.plex_library_key = "22"
    with pytest.raises(ValueError, match="library 11"):
        case.ops.undo(change)
    preview = case.ops.undo(change, mode="preview_keep")
    case.client.machine = "different"
    with pytest.raises(ValueError, match="server"):
        case.ops.undo(change, mode="keep", confirmation_id=preview["confirmation_id"])
    case.client.machine = "synthetic"
    result = case.ops.undo(change, mode="keep", confirmation_id=preview["confirmation_id"])
    assert result["status"] == "kept"
    assert case.client.writes == ["create", 2]


def test_manual_deletion_waits_for_another_open_change(case):
    change = _import_again(case)
    case.client.created, case.client.items = None, []
    case.client.stop_after = 1
    second = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    case.client.created, case.client.items = None, []
    with pytest.raises(ValueError, match="Finish the other playlist change"):
        case.ops.undo(change)
    assert case.ops.journal.entry(change).state == "EDITED"
    assert case.ops.undo(second["change_id"])["status"] == "gone"
    assert case.ops.undo(change)["status"] == "gone"
    assert "delete" not in case.client.writes


@pytest.mark.parametrize("direct", ["404", "empty"])
@pytest.mark.parametrize("lost", [False, True])
def test_confirmed_m3u_delete_only_needs_the_complete_inventory(case, monkeypatch, direct, lost):
    from tests.playlist_absence import absence_replies

    change = _import_again(case)
    seen = absence_replies(monkeypatch, case.client, "77", direct, lost)
    assert case.ops.undo(change)["status"] == "undone"
    assert case.client.writes.count("delete") == 1
    assert seen == (["/playlists/77", "/playlists"] if lost else ["/playlists"])


def test_keep_an_interrupted_playlist_is_one_use_and_never_deletes(case):
    client = case.client
    client.stop_after = 1
    result = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    change = result["change_id"]
    client.items[0] = replace(client.items[0], rating_key="999")
    before = tuple(client.items)
    with pytest.raises(ValueError):
        case.ops.undo(change)
    assert PlexPlaylistRecipes(case.service).listing()["changes"][0]["recovery"] == ["undo", "keep"]
    approval = case.ops.undo(change, mode="preview_keep")
    assert approval["message"] == (
        "BeatNeat stops tracking this unfinished change. The playlist stays in Plex as it is now. "
        "You can't undo it here afterwards."
    )
    token = approval["confirmation_id"]
    with pytest.raises(ValueError):
        case.ops.execute(token)
    with pytest.raises(ValueError):
        case.ops.preview(preview_id=token)
    with pytest.raises(ValueError):
        case.ops.undo(change, confirmation_id=token)
    with pytest.raises(ValueError):
        case.ops.undo(change, mode="keep")
    with pytest.raises(ValueError):
        case.ops.undo(change, mode="unknown")
    token2 = case.ops.undo(change, mode="preview_keep")["confirmation_id"]
    with pytest.raises(ValueError):
        case.ops.undo(change, mode="keep", confirmation_id=token)
    client.machine = "another"
    with pytest.raises(ValueError):
        case.ops.undo(change, mode="keep", confirmation_id=token2)
    client.machine = "synthetic"
    assert (
        case.ops.undo(change, mode="keep", confirmation_id=token2, begin_write=lambda _: False)[
            "status"
        ]
        == "cancelled"
    )
    assert case.ops.undo(change, mode="keep", confirmation_id=token2)["status"] == "kept"
    with pytest.raises(ValueError):
        case.ops.undo(change, mode="keep", confirmation_id=token2)
    assert tuple(client.items) == before and client.writes == ["create", 2]
    assert case.ops.journal.entry(change).outcome["kept"] is True
    client.existing.append(replace(client.created, rating_key="65"))
    client.created, client.items, client.stop_after = None, [], None
    fresh = case.ops.preview(path=str(case.source), name="Later")
    applied = case.ops.execute(fresh["confirmation_id"])
    assert applied["status"] == "applied"
    with pytest.raises(ValueError):
        case.ops.undo(applied["change_id"], mode="preview_keep")
    assert PlexPlaylistRecipes(case.service).listing()["changes"][0]["recovery"] == ["undo"]


def test_keep_cannot_replace_undo_after_playlist_work_resumes(case):
    client = case.client
    client.stop_after = 1
    result = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    change = result["change_id"]
    token = case.ops.undo(change, mode="preview_keep")["confirmation_id"]
    from beatneat.automation.m3u_playlists import _event

    entry = case.ops.journal.entry(change)
    case.ops.journal.append(_event(change, entry.scope, "EDIT_STEP", entry.outcome))
    with pytest.raises(ValueError):
        case.ops.undo(change, mode="keep", confirmation_id=token)
    assert client.writes == ["create", 2]
    assert case.ops.undo(change)["status"] == "undone"


def _import_again(case):
    case.client.stop_after = None
    result = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    assert result["status"] == "applied"
    return result["change_id"]


@pytest.mark.parametrize("landed", [0, 1, 2])
def test_lost_append_and_readback_recovers_only_an_exact_page_prefix(case, monkeypatch, landed):
    client = case.client
    send = client.add_playlist_items

    def unavailable(_key, **_kwargs):
        raise PlexIntegrationError("Synthetic read interruption")

    def interrupted(key, page, **kwargs):
        send(key, page[:landed], **kwargs)
        patch.setattr(client, "list_playlist_items", unavailable)
        patch.setattr(client, "playlist_item_page", unavailable)
        raise PlexIntegrationError("Synthetic lost command reply")

    with monkeypatch.context() as patch:
        patch.setattr(client, "add_playlist_items", interrupted)
        result = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    assert result["status"] == "interrupted" and result["tracks"] == 0
    assert len(client.items) == landed
    change = result["change_id"]
    assert case.ops.journal.entry(change).outcome["adding"] == ["46", "45"]
    original = list(client.items)
    header = client.created
    client.items.append(PlexPlaylistItem(500, "999", "other", "Other", None, ()))
    client.created = replace(header, count=len(client.items))
    with pytest.raises(ValueError):
        case.ops.undo(change)
    client.created = header
    client.items[:] = original
    client.machine = "other"
    with pytest.raises(ValueError):
        case.ops.undo(change)
    client.machine = "synthetic"
    if landed == 2:
        client.items.reverse()
        with pytest.raises(ValueError):
            case.ops.undo(change)
        client.items.reverse()
        client.items[1] = replace(client.items[1], playlist_item_id=1)
        with pytest.raises(ValueError):
            case.ops.undo(change)
        client.items[:] = original
    assert "delete" not in client.writes
    assert case.ops.undo(change)["status"] == "undone"
    _import_again(case)


@pytest.mark.parametrize("removed", [True, False])
def test_interruption_during_delete_requires_proof_before_releasing_change(
    case, monkeypatch, removed
):
    change = _import_again(case)
    client = case.client
    delete = client.delete_static_audio_playlist

    def lost_delete(key):
        if removed:
            delete(key)
        raise PlexIntegrationError("Lost command reply")

    def unavailable(_key):
        raise PlexIntegrationError("Cannot reach server")

    with monkeypatch.context() as patch:
        patch.setattr(client, "delete_static_audio_playlist", lost_delete)
        patch.setattr(client, "playlist_gone", unavailable)
        with pytest.raises(PlexIntegrationError):
            case.ops.undo(change)
        assert case.ops.journal.entry(change).state == "UNDO_STARTED"
    assert case.ops.undo(change)["status"] == "undone"
    _import_again(case)


@pytest.mark.parametrize("partial", [True, False])
def test_manual_removal_requires_both_proofs_on_the_same_machine(case, monkeypatch, partial):
    client = case.client
    if partial:
        client.stop_after = 1
    change = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])[
        "change_id"
    ]
    client.created, client.items = None, []
    with monkeypatch.context() as patch:
        patch.setattr(client, "playlist_gone", lambda _: False)
        with pytest.raises(ValueError, match="Keep the list and close this change"):
            case.ops.undo(change)

        def swapped(_key):
            client.machine = "another"
            return True

        patch.setattr(client, "playlist_gone", swapped)
        with pytest.raises(ValueError):
            case.ops.undo(change)
        client.machine = "synthetic"
    result = case.ops.undo(change)
    assert result["status"] == "gone"
    assert result["message"] == (
        "The playlist is no longer in Plex, or this Plex account can't see it. "
        "There is nothing left to undo here."
    )
    assert "delete" not in client.writes
    _import_again(case)
