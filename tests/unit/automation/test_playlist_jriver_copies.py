"""0.9.12: a playlist copied to a playlist in JRiver. Made-up songs and the fake JRiver server,
which fails and records any call a Smartlist must not get."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from tests.fake_mcws import FakeMCWS

from beatneat.application.jriver_follow_up import PLAYLIST_REPAIR_KIND
from beatneat.application.jriver_playlists import keys_digest
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.providers import media_server_jriver
from beatneat.ui.messages_playlist_additions import ADD_KEPT

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]

EXPORT, ARRANGE = "library.playlists.export.", "library.playlists.arrange."
NAMES = ("Jazz/01 Tide.flac", "Jazz/02 Ebb.flac", "Rock/03 Naive.mp3", "Jazz/01 Tide.flac")


class Password:
    def resolve(self, _reference: str) -> str:
        return '["mp3cleaner", "test-password"]'


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def service(
    tmp_path: Path, fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> Iterator[AutomationService]:
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset({(34, 0, 31)})
    )
    forget_playlist_indexes()
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        opened.update_settings(
            {
                "backup_directory": str(tmp_path / "Recovery"),
                "media_server_jriver": {
                    "enabled": True,
                    "url": fake.url,
                    "mappings": [
                        {"local_root": str(tmp_path / "Music"), "server_root": r"M:\Music"}
                    ],
                },
            }
        )
        with opened.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(tmp_path / "Music"), available=True)
        follow_up = opened._jriver().follow_up
        follow_up._credentials = Password()
        follow_up._pace = lambda _per_second: None
        yield opened
    finally:
        opened.close()


@pytest.fixture
def music(tmp_path: Path) -> Path:
    root = tmp_path / "Music"
    for name in set(NAMES):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"song")
    _playlist(root, NAMES)
    return root


def _playlist(root: Path, names: tuple[str, ...]) -> None:
    lines = "".join(f"#EXTINF:9,Song {n}\r\n{name}\r\n" for n, name in enumerate(names, 1))
    (root / "Drive.m3u8").write_bytes(("#EXTM3U\r\n" + lines).encode())


@pytest.fixture
def keys(fake: FakeMCWS, music: Path) -> dict[str, int]:
    return {name: fake.add("M:\\Music\\" + name.replace("/", "\\")) for name in set(NAMES)}


def _look(service: AutomationService, music: Path, **more: Any) -> dict[str, Any]:
    asked = {"playlist": f"file:{music / 'Drive.m3u8'}", "program": "jriver", **more}
    result: dict[str, Any] = service.invoke(EXPORT + "preview", asked)
    return result


def _write(service: AutomationService, row: dict[str, Any], **more: Any) -> dict[str, Any]:
    asked = {"confirmation_id": row["confirmation_id"], **more}
    result: dict[str, Any] = service.invoke(EXPORT + "execute", asked)
    return result


def _changes(service: AutomationService) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = service.invoke(ARRANGE + "changes", {})["changes"]
    return result


def _undo(service: AutomationService, change_id: str) -> dict[str, Any]:
    result: dict[str, Any] = service.invoke(ARRANGE + "undo", {"change_id": change_id})
    return result


def test_jriver_is_a_place_a_playlist_can_go(service: AutomationService, music: Path) -> None:
    (target,) = service.invoke(EXPORT + "targets", {})["targets"]
    assert target == {"program": "jriver", "device": None, "folder": None, "blocked": None}
    service.update_settings({"media_server_jriver": {"enabled": False}})
    assert service.invoke(EXPORT + "targets", {})["targets"] == []
    assert _look(service, music)["blocked"]["code"] == "not_set_up"


def test_an_empty_playlist_is_filled_and_emptied_again(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = fake.add_playlist("Drive")
    row = _look(service, music)
    assert (row["status"], row["written"], row["left_out"]) == ("ready", 4, [])
    assert row["path"] is None and row["copy_name"] == "Drive" and row["replaces"] is None
    assert "4 songs" in row["message"] and '"Drive" in JRiver' in row["message"]
    assert fake.playlists[listed].keys == []  # a preview changes nothing

    done = _write(service, row)
    assert done["status"] == "applied" and "compared every song" in done["message"]
    assert fake.playlists[listed].keys == [keys[name] for name in NAMES]
    (change,) = _changes(service)
    assert change["change_id"] == done["change_id"] == row["confirmation_id"][:32]
    assert (change["state"], change["choices"]) == ("done", ["undo"])
    assert (change["name"], change["copy_name"]) == ("Drive", "Drive")
    assert "JRiver" in change["message"]
    assert _look(service, music)["status"] == "unchanged"

    back = _undo(service, done["change_id"])
    assert back["status"] == "undone" and fake.playlists[listed].keys == []
    assert _changes(service)[0]["state"] == "undone"
    assert fake.violations == []


def test_songs_jriver_does_not_list_are_named(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int], tmp_path: Path
) -> None:
    outside = tmp_path / "Else" / "Far.mp3"
    outside.parent.mkdir()
    outside.write_bytes(b"song")
    (music / "Jazz" / "New.flac").write_bytes(b"song")
    _playlist(music, (*NAMES[:2], "Jazz/New.flac", str(outside), "https://radio.example/live"))
    listed = fake.add_playlist("Car")
    row = _look(service, music, name="Car")
    assert (row["status"], row["written"]) == ("ready", 2)
    assert [(song["place"], song["reason"]) for song in row["left_out"]] == [
        (3, "not_listed"),
        (4, "outside"),
        (5, "no_file"),
    ]
    assert "JRiver" in row["left_out"][0]["message"]
    assert "leaves out 3 songs" in row["message"]
    done = _write(service, row)
    assert [song["place"] for song in done["left_out"]] == [3, 4, 5]
    assert fake.playlists[listed].keys == [keys[name] for name in NAMES[:2]]


def test_a_new_copy_replaces_only_its_own_unchanged_one(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = fake.add_playlist("Drive")
    first = _write(service, _look(service, music))
    _playlist(music, NAMES[:3])
    row = _look(service, music)
    assert row["status"] == "ready" and row["replaces"]["songs"] == 4
    assert "replaces the copy" in row["message"]
    with pytest.raises(ValueError, match="is there already"):
        _write(service, row)
    second = _write(service, row, replace=True)
    assert second["status"] == "applied"
    assert fake.playlists[listed].keys == [keys[name] for name in NAMES[:3]]
    # An older change is no longer what is there.
    late = _undo(service, first["change_id"])
    assert late["status"] == "refused" and "wrote this copy again" in late["message"]
    assert _undo(service, second["change_id"])["status"] == "undone"
    assert fake.playlists[listed].keys == [keys[name] for name in NAMES]
    # It is the first copy again, so that one can still be undone.
    assert _undo(service, first["change_id"])["status"] == "undone"
    assert fake.playlists[listed].keys == []


def test_a_playlist_somebody_changed_is_left_alone(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = fake.add_playlist("Drive")
    done = _write(service, _look(service, music))
    changed = [keys[NAMES[2]], *fake.playlists[listed].keys]
    fake.playlists[listed].keys = list(changed)
    row = _look(service, music)
    assert (row["status"], row["blocked"]["code"]) == ("blocked", "copy_not_ours")
    assert '"Drive"' in row["blocked"]["reason"] and row["confirmation_id"] is None
    # The Undo leaves it alone too, and can still be tried once the playlist is back.
    late = _undo(service, done["change_id"])
    assert late["status"] == "refused" and "changed" in late["message"]
    assert fake.playlists[listed].keys == changed
    fake.playlists[listed].keys = changed[1:]
    assert _undo(service, done["change_id"])["status"] == "undone"


def test_a_change_of_beatneat_itself_leaves_the_copy_its_own(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    """The kept copy of a song takes the removed one's place in JRiver. That is no other hand."""

    listed = fake.add_playlist("Drive")
    _write(service, _look(service, music))
    follow_up = service._jriver().follow_up
    now, kept = fake.playlists[listed].keys, fake.add(r"M:\Music\Rock\04 Kept.mp3")
    line = {
        "n": 0,
        "action": "playlist",
        "file": "Drive",
        "playlist_id": listed,
        "name": "Drive",
        "count": len(now),
        "sha256": keys_digest(now),
        "changes": [[2, now[2], kept]],
    }
    client = follow_up.client()
    client.login()
    scope, repair = follow_up.view().scope, uuid4().hex
    details = {"server": "jriver", "kind": PLAYLIST_REPAIR_KIND, "receipts": [], "changes": []}
    journal = follow_up.journal
    entry = journal.start(scope, "Repair.", {**details, "repair_id": repair})
    more = {
        "confirmation_id": repair,
        "lines": [line],
        "version": follow_up.support(client).document(),
        "kind": PLAYLIST_REPAIR_KIND,
        "library": client.library().identity,
    }
    journal.append(entry.entry_id, scope, "PREVIEWED", "Repair.", more)
    assert follow_up.send(repair, continuing=True)["status"] == "completed"
    assert fake.playlists[listed].keys[2] == kept
    row = _look(service, music)
    assert row["status"] == "ready" and row["replaces"]["songs"] == 4
    fake.playlists[listed].keys.append(kept)
    assert _look(service, music)["blocked"]["code"] == "copy_not_ours"


@pytest.mark.parametrize(
    ("made", "code"),
    [
        ((), "copy_missing"),
        ((("Drive", "Smartlist"),), "copy_smart"),
        ((("Drive", "Playlist"), ("Drive", "Playlist")), "copy_several"),
    ],
)
def test_only_one_ordinary_playlist_of_that_name_is_filled(
    service: AutomationService,
    fake: FakeMCWS,
    music: Path,
    keys: dict[str, int],
    made: tuple[tuple[str, str], ...],
    code: str,
) -> None:
    for name, kind in made:
        fake.add_playlist(name, kind=kind)
    row = _look(service, music)
    assert (row["status"], row["blocked"]["code"]) == ("blocked", code)
    assert row["confirmation_id"] is None and row["blocked"]["help"]
    assert fake.violations == []


def test_no_answer_a_reader_and_an_untested_version_are_said(
    service: AutomationService,
    fake: FakeMCWS,
    music: Path,
    keys: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listed = fake.add_playlist("Drive")
    row = _look(service, music)
    with monkeypatch.context() as patched:
        patched.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset())
        assert _look(service, music)["blocked"]["code"] == "cannot_fill"
    fake.close()
    late = _write(service, row)
    assert late["status"] == "refused" and "didn't answer" in late["message"]
    assert _look(service, music)["blocked"]["code"] == "no_answer"
    fake.reopen()
    assert fake.playlists[listed].keys == [] and _changes(service) == []


def test_what_changed_after_the_preview_is_refused(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = fake.add_playlist("Drive")
    row = _look(service, music)
    fake.playlists[listed].keys = [keys[NAMES[1]]]
    assert _write(service, row)["status"] == "refused"
    fake.playlists[listed].keys = []
    row = _look(service, music)
    _playlist(music, NAMES[:2])
    late = _write(service, row)
    assert late["status"] == "refused" and "changed after" in late["message"]
    assert fake.playlists[listed].keys == [] and _changes(service) == []


def test_a_copy_that_stopped_can_go_on_or_be_put_back(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = fake.add_playlist("Drive")
    _write(service, _look(service, music))
    whole = [keys[name] for name in NAMES]
    for choice, after in (("continue", whole[:3]), ("put_back", whole)):
        _playlist(music, NAMES[:3])
        row = _look(service, music)
        fake.drop_after_changes = fake.changes + 1  # it is emptied, and then JRiver is gone
        cut = _write(service, row, replace=True)
        assert (cut["status"], cut["choices"]) == ("interrupted", ["continue", "put_back"])
        fake.wait_closed()
        fake.drop_after_changes = None
        fake.reopen()
        assert fake.playlists[listed].keys == []
        assert _changes(service)[0]["state"] == "open"
        # Nothing else is written there before a person decided.
        blocked = _look(service, music)["blocked"]
        assert (blocked["code"], blocked["change_id"]) == ("open_change", cut["change_id"])
        asked = {"change_id": cut["change_id"], "choice": choice}
        ended = service.invoke(ARRANGE + "resolve", asked)
        assert ended["status"] == ("applied" if choice == "continue" else "undone")
        assert fake.playlists[listed].keys == after
        if choice == "continue":
            assert _undo(service, cut["change_id"])["status"] == "undone"
            assert fake.playlists[listed].keys == whole
    assert fake.violations == []


def test_activity_names_the_copy_and_can_undo_it(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = fake.add_playlist("Car")
    done = _write(service, _look(service, music, name="Car"))
    row = _activity(service)
    assert (row["title"], row["detail"]) == ("JRiver · Playlist copy · Car", "4 songs")
    assert row["undo_operation"] == ARRANGE + "undo" and row["outcome"] == "done"
    assert row["undo_operation_id"] == done["change_id"]
    assert _undo(service, done["change_id"])["status"] == "undone"
    assert _activity(service)["outcome"] == "undone" and fake.playlists[listed].keys == []


def _activity(service: AutomationService) -> dict[str, Any]:
    rows = service.invoke("history.activity", {})["entries"]
    (row,) = [row for row in rows if "JRiver" in row["title"]]
    return dict(row)


def test_the_other_jriver_tools_leave_a_waiting_copy_alone(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    fake.add_playlist("Drive")
    row = _look(service, music)
    fake.drop_after_changes = fake.changes + 1
    cut = _write(service, row)
    fake.wait_closed()
    fake.drop_after_changes = None
    fake.reopen()
    follow_up = service._jriver().follow_up
    assert follow_up.preview()["status"] == "no_changes"
    service.update_settings({"jriver_update_mode": "with_apply"})
    follow_up.send_waiting_automatically()
    assert _changes(service)[0]["state"] == "open" and cut["status"] == "interrupted"


def test_a_nightly_renewal_writes_only_its_own_copy(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    copies, listed = "library.playlists.copies.", fake.add_playlist("Drive")
    _write(service, _look(service, music))

    def renew() -> dict[str, Any]:
        (row,) = service.invoke(copies + "renew", {})["copies"]
        return dict(row["last"])

    (copy,) = service.invoke(copies + "list", {})["copies"]
    assert (copy["program"], copy["name"], copy["path"]) == ("jriver", "Drive", None)
    assert copy["every_night"] is False
    service.invoke(copies + "set", {"copy_id": copy["copy_id"], "every_night": True})
    _playlist(music, NAMES[:2])
    done = renew()
    assert (done["status"], done["written"]) == ("renewed", 2)
    assert fake.playlists[listed].keys == [keys[name] for name in NAMES[:2]]
    (again,) = service.invoke(copies + "list", {})["copies"]
    assert again["copy_id"] == copy["copy_id"] and again["change_id"] == done["change_id"]
    assert again["every_night"] is True and again["last"]["status"] == "renewed"
    # Undone once, it stays so until the playlist changes.
    assert _undo(service, done["change_id"])["status"] == "undone"
    assert renew()["code"] == "copy_undone"
    assert fake.playlists[listed].keys == [keys[name] for name in NAMES]

    _playlist(music, NAMES[1:3])
    fake.close()
    off = renew()
    assert (off["status"], off["code"]) == ("kept", "no_answer") and "JRiver" in off["message"]
    fake.reopen()
    theirs = [keys[NAMES[2]]]
    for found in (theirs, []):
        fake.playlists[listed].keys = list(found)
        left = renew()
        assert (left["status"], left["code"]) == ("left", "copy_changed")
        assert fake.playlists[listed].keys == found
    fake.playlists[listed].name = "Other"
    assert renew()["code"] == "copy_gone" and fake.violations == []


def test_a_nightly_copy_takes_no_added_songs(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    copies, listed = "library.playlists.copies.", fake.add_playlist("Drive")
    _write(service, _look(service, music))

    def ask(**more: Any) -> dict[str, Any]:
        asked = {"program": "jriver", **more}
        result: dict[str, Any] = service.invoke("playlists.songs.add.preview", asked)
        return result

    [row] = ask()["playlists"]
    assert row["available"]
    [copy] = service.invoke(copies + "list", {})["copies"]
    service.invoke(copies + "set", {"copy_id": copy["copy_id"], "every_night": True})
    [row] = ask()["playlists"]
    assert (row["available"], row["reason"]) == (False, ADD_KEPT())
    answer = ask(playlist_id=str(listed), paths=[str(music / NAMES[0])])
    assert answer == {"status": "blocked", "message": ADD_KEPT()}


def test_a_renewal_that_stopped_waits_for_the_person(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    copies = "library.playlists.copies."
    fake.add_playlist("Drive")
    _write(service, _look(service, music))
    (copy,) = service.invoke(copies + "list", {})["copies"]
    service.invoke(copies + "set", {"copy_id": copy["copy_id"], "every_night": True})
    _playlist(music, NAMES[:2])
    fake.drop_after_changes = fake.changes + 1
    (row,) = service.invoke(copies + "renew", {})["copies"]
    assert row["last"]["status"] == "failed" and row["last"]["change_id"]
    fake.wait_closed()
    fake.drop_after_changes = None
    fake.reopen()
    (row,) = service.invoke(copies + "renew", {})["copies"]
    assert (row["last"]["status"], row["last"]["code"]) == ("kept", "open_change")
    (listed,) = service.invoke(copies + "list", {})["copies"]
    assert listed["every_night"] is True and listed["last"]["help"]


def test_the_route_takes_jriver_and_refuses_what_is_not_for_it(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    fake.add_playlist("Drive")
    headers = {"Authorization": "Bearer made-up-token"}
    client = TestClient(create_api_app(service, api_token="made-up-token"), headers=headers)
    playlist = f"file:{music / 'Drive.m3u8'}"
    path = "/v1/library/playlists/export/preview"
    answer = client.post(path, json={"playlist": playlist, "program": "jriver"})
    assert answer.status_code == 200 and answer.json()["status"] == "ready"
    for wrong in ({"format": "csv"}, {"device": "Den"}, {"folder": "C:\\Music"}):
        refused = client.post(path, json={"playlist": playlist, "program": "jriver", **wrong})
        assert refused.status_code == 400
