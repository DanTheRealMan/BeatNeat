"""JRiver keeps up with moves: waiting, exact preview, verified backup, Continue and Undo (0.8.63).

Every test runs against the fake MCWS server (``tests/fake_mcws.py``) on 127.0.0.1 and a
synthetic database. The fake fails, and records, any change without the "don't touch the file"
flag, so each test ends by checking it recorded none.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from tests.fake_mcws import FakeMCWS

from beatneat.application.jriver_follow_up import FollowUpRefused, JRiverFollowUp
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.media_server_follow_up import HistoryRow
from beatneat.providers.media_server_http import MediaServerRequestError

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
SERVER_ROOT = r"M:\Music"


class Password:
    def resolve(self, _reference: str) -> str:
        return '["mp3cleaner", "test-password"]'


class WrittenFields(dict[str, dict[str, frozenset[str]]]):
    """0.8.64 (bus 0120): what each test receipt's write set, path by path. A receipt the test
    didn't name set no tag field (a rename, a managed restore); ``unknown`` names receipts
    whose writer recorded nothing."""

    def __init__(self) -> None:
        super().__init__()
        self.unknown: set[str] = set()

    def of(self, receipt: str) -> dict[str, frozenset[str]]:
        if receipt in self.unknown:
            return {}
        return self.get(receipt) or _SetNothing()


class _SetNothing(dict[str, frozenset[str]]):
    def get(self, key: str, default: object = None) -> frozenset[str]:  # type: ignore[override]
        return frozenset()


@dataclass
class World:
    fake: FakeMCWS
    engine: JRiverFollowUp
    local: Path
    settings: dict[str, Any] = field(default_factory=dict)
    exists: set[str] = field(default_factory=set)
    # 0.8.64 (bus 0120): what each receipt's write set (unnamed: nothing, as a rename).
    fields: WrittenFields = field(default_factory=lambda: WrittenFields())

    def local_path(self, *parts: str) -> str:
        return str(self.local.joinpath(*parts))

    def server_path(self, *parts: str) -> str:
        return "\\".join((SERVER_ROOT, *parts))

    def move(self, old: tuple[str, ...], new: tuple[str, ...], receipt: str = "a" * 32) -> Any:
        before, after = self.local_path(*old), self.local_path(*new)
        # The moved file is on JRiver's disk at its new name (a single-file import reads it).
        self.fake.disk.add(self.server_path(*new))
        return self.engine.queue(
            {receipt: ([(before, "deleted"), (after, "created")], [(before, after)])}
        )


def _world(tmp_path: Path, fake: FakeMCWS, **settings: Any) -> World:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    local = tmp_path / "Music"
    values: dict[str, Any] = {
        "media_server_jriver": {
            "enabled": True,
            "url": fake.url,
            "mappings": [{"local_root": str(local), "server_root": SERVER_ROOT}],
        },
        **settings,
    }
    exists: set[str] = set()
    fields = WrittenFields()
    follow_up = JRiverFollowUp(
        factory,
        lambda: UserSettings.model_validate(values),
        credentials=Password(),
        pace=lambda _per_second: None,
        file_exists=lambda path: path in exists,
        fields_set=fields.of,
        writer=lambda _receipt: None,
        file_identity=lambda _path: None,
    )
    world = World(fake, follow_up, local, values, exists, fields)
    world._database = engine  # type: ignore[attr-defined]
    return world


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def world(tmp_path: Path, fake: FakeMCWS) -> Iterator[World]:
    built = _world(tmp_path, fake)
    try:
        yield built
    finally:
        built._database.dispose()  # type: ignore[attr-defined]


def _events(world: World, follow_up: str) -> list[str]:
    return [event.event_type for event in world.engine.journal.events(follow_up)]


def test_a_rename_points_the_entry_over_with_an_exact_preview_backup_and_undo(
    world: World,
) -> None:
    key = world.fake.add(
        world.server_path("A", "01 - Song.mp3"), rating=4, plays=37, last_played=1_700_000_000
    )
    queued = world.move(("A", "01 - Song.mp3"), ("A", "01 - Song (Remastered).mp3"))
    assert queued["status"] == "waiting"
    # Waiting needs no request to JRiver.
    assert world.fake.requests == []
    assert world.engine.waiting()["headline"] == "JRiver: 1 change waiting"

    preview = world.engine.preview()
    point = preview["lines"][0]
    assert (point["action"], point["field"], point["now"], point["new"]) == (
        "point",
        "Filename",
        world.server_path("A", "01 - Song.mp3"),
        world.server_path("A", "01 - Song (Remastered).mp3"),
    )
    # 0.8.64 (bus 0120): a rename sets no tag field, so nothing is read again (and never a folder).
    assert len(preview["lines"]) == 1
    assert preview["headline"] == "JRiver: point 1 entry at new file names."
    assert world.fake.entries[key].filename.endswith("01 - Song.mp3")  # the preview changed nothing
    world.fake.disk.remove(point["now"])
    world.fake.disk.add(point["new"])

    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    entry = world.fake.entries[key]
    assert entry.filename == world.server_path("A", "01 - Song (Remastered).mp3")
    assert (entry.rating, entry.plays, entry.last_played) == (4, 37, 1_700_000_000)
    assert world.fake.imports == []
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    assert _events(world, follow_up) == [
        "STARTED",
        "PREVIEWED",
        "ENTRY_BACKUP",
        "ENTRY_APPLIED",
        "COMPLETED",
    ]
    backup = world.engine.journal.events(follow_up)[2]
    assert backup.details["values"]["Filename"] == world.server_path("A", "01 - Song.mp3")

    # The file is back at its old name (its own Undo): JRiver's entry goes back too.
    world.exists.add(world.local_path("A", "01 - Song.mp3"))
    undone = world.engine.undo(follow_up)
    assert undone == {
        "status": "undone",
        "follow_up_id": follow_up,
        "undone_count": 1,
        "left_alone": [],
    }
    assert world.fake.entries[key].filename == world.server_path("A", "01 - Song.mp3")
    assert world.fake.violations == []


def test_undo_checks_before_it_restores(world: World) -> None:
    key = world.fake.add(world.server_path("A", "01.mp3"))
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    # The file is still at its new name: pointing JRiver back would break it.
    undone = world.engine.undo(follow_up)
    assert (
        undone["status"] == "partial"
        and "still at its new name" in undone["left_alone"][0]["reason"]
    )
    assert world.fake.entries[key].filename == world.server_path("B", "01.mp3")
    with pytest.raises(FollowUpRefused):
        world.engine.undo(follow_up)  # already undone (what could be)

    other = world.fake.add(world.server_path("C", "02.mp3"))
    world.move(("C", "02.mp3"), ("D", "02.mp3"), receipt="b" * 32)
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    world.fake.rename(other, world.server_path("Elsewhere", "02.mp3"))  # changed in JRiver since
    world.exists.add(world.local_path("C", "02.mp3"))
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert "changed in JRiver since" in undone["left_alone"][0]["reason"]
    assert world.fake.entries[other].filename == world.server_path("Elsewhere", "02.mp3")


def test_an_entry_changed_since_the_preview_is_refused(world: World) -> None:
    key = world.fake.add(world.server_path("A", "01.mp3"))
    world.move(("A", "01.mp3"), ("A", "01 (2).mp3"))
    preview = world.engine.preview()
    world.fake.rename(key, world.server_path("A", "someone else.mp3"))
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "partial" and sent["follow_ups"][0]["refused"] == 1
    assert world.fake.entries[key].filename == world.server_path("A", "someone else.mp3")
    with pytest.raises(FollowUpRefused, match="Preview the JRiver changes again"):
        world.engine.send(preview["confirmation_id"])


def test_auto_import_first_carries_the_history_to_the_new_entry(world: World) -> None:
    old = world.fake.add(
        world.server_path("A", "01.mp3"), rating=4, plays=10, last_played=1_600_000_000
    )
    new = world.fake.auto_import(world.server_path("A", "01 (2).mp3"))
    world.move(("A", "01.mp3"), ("A", "01 (2).mp3"))
    preview = world.engine.preview()
    actions = [line["action"] for line in preview["lines"]]
    # 0.8.64 (bus 0120): the new file JRiver lists is not read again (a rename sets nothing).
    assert actions == ["report", "carry"]
    assert preview["lines"][0]["reason"] == "old_entry_kept"
    carry = preview["lines"][1]
    assert carry["now"] == {"Rating": "", "Number Plays": "0", "Last Played": ""}
    assert carry["new"] == {"Rating": "4", "Number Plays": "10", "Last Played": "1600000000"}
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    entry = world.fake.entries[new]
    assert (entry.rating, entry.plays, entry.last_played) == (4, 10, 1_600_000_000)
    assert world.fake.entries[old].plays == 10  # the old entry is removed in phase 2
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone"
    assert (world.fake.entries[new].rating, world.fake.entries[new].plays) == (0, 0)
    assert world.fake.violations == []


def test_a_gone_entry_gets_its_history_from_the_copy(world: World) -> None:
    gone = world.fake.add(world.server_path("A", "01.mp3"))
    world.fake.remove(gone)  # JRiver's Fix broken links removed it with its history
    new = world.fake.auto_import(world.server_path("B", "01.mp3"))
    store = world.engine.history
    copy = store.begin("jriver", world.engine.view().scope)
    store.add(
        copy,
        [
            HistoryRow(
                world.local_path("A", "01.mp3"),
                world.server_path("A", "01.mp3"),
                "1",
                6.0,
                21,
                1_650_000_000,
            )
        ],
    )
    store.finish(copy, "completed")
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    carry = next(line for line in preview["lines"] if line["action"] == "carry")
    assert carry["source"] == "copy" and carry["new"]["Rating"] == "3"
    world.engine.send(preview["confirmation_id"])
    assert (world.fake.entries[new].rating, world.fake.entries[new].plays) == (3, 21)


def test_without_an_entry_or_a_copy_the_move_is_reported(world: World) -> None:
    world.move(("A", "never.mp3"), ("B", "never.mp3"))
    preview = world.engine.preview()
    assert [line.get("reason") for line in preview["lines"]] == ["no_history", None]


@pytest.mark.parametrize("head", ["ENTRY_BACKUP", "ENTRY_APPLIED"])
@pytest.mark.parametrize("action", ["continue", "undo", "cancel_and_undo"])
def test_a_cut_off_send_stays_recoverable(
    world: World, monkeypatch: pytest.MonkeyPatch, head: str, action: str
) -> None:
    key = world.fake.add(world.server_path("A", "01.mp3"))
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    follow_up = world.engine.preview()["follow_up_ids"][0]
    append = world.engine.journal.append

    def interrupted_append(*args: Any, **kwargs: Any) -> Any:
        if args[2] == "ENTRY_APPLIED" and head == "ENTRY_BACKUP":
            raise RuntimeError("simulated exit")
        event = append(*args, **kwargs)
        if args[2] == "ENTRY_APPLIED" and head == "ENTRY_APPLIED":
            raise RuntimeError("simulated exit")
        return event

    with monkeypatch.context() as disruption:
        disruption.setattr(world.engine.journal, "append", interrupted_append)
        with pytest.raises(RuntimeError, match="simulated exit"):
            confirmation = world.engine.journal.events(follow_up)[1].details["confirmation_id"]
            world.engine.send(confirmation)

    assert _events(world, follow_up)[-1] == head
    assert world.engine.waiting()["items"][0]["follow_up_id"] == follow_up
    assert world.fake.entries[key].filename == world.server_path("B", "01.mp3")
    assert world.fake.changes == 1
    if action == "continue":
        assert world.engine.continue_stopped()["status"] == "completed"
        assert world.fake.changes == 1
    else:
        if action == "cancel_and_undo":
            world.engine.cancel(follow_up)
            assert world.engine.waiting()["items"] == []
            assert world.fake.imports == []
        world.exists.add(world.local_path("A", "01.mp3"))
        assert world.engine.undo(follow_up)["undone_count"] == 1
        assert world.fake.entries[key].filename == world.server_path("A", "01.mp3")
    assert _events(world, follow_up).count("ENTRY_BACKUP") == 1


@pytest.mark.parametrize("during", ["send", "undo"])
def test_history_stays_bound_to_the_file_even_if_the_key_stays_the_same(
    world: World, during: str
) -> None:
    world.fake.add(world.server_path("A", "01.mp3"), rating=4, plays=10)
    key = world.fake.auto_import(world.server_path("B", "01.mp3"))
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    if during == "undo":
        assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    writes = world.fake.changes
    world.fake.rename(key, world.server_path("C", "01.mp3"))
    result = (
        world.engine.send(preview["confirmation_id"])
        if during == "send"
        else world.engine.undo(preview["follow_up_ids"][0])
    )
    assert result["status"] == "partial"
    assert world.fake.changes == writes


def test_carry_refuses_fresh_history_on_an_entry_missing_at_preview(world: World) -> None:
    world.settings["jriver_moved_files"] = "import_and_carry"
    world.fake.add(world.server_path("A", "01.mp3"), rating=5, plays=3)
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    key = world.fake.add(world.server_path("B", "01.mp3"), rating=2, plays=8)
    result = world.engine.send(preview["confirmation_id"])
    assert result["status"] == "partial"
    assert world.fake.entries[key].plays == 8
    assert world.fake.changes == 0


def test_send_refuses_a_preview_after_the_folder_mapping_changes(world: World) -> None:
    key = world.fake.add(world.server_path("A", "01.mp3"))
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    world.settings["media_server_jriver"]["mappings"][0]["server_root"] = r"M:\Other"
    result = world.engine.send(preview["confirmation_id"])
    assert result["status"] == "partial"
    assert world.fake.entries[key].filename == world.server_path("A", "01.mp3")
    assert world.fake.changes == 0 and world.fake.imports == []


def test_undo_verifies_last_played_and_recognizes_an_exact_prior_restore(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.fake.add(world.server_path("A", "01.mp3"), rating=4, plays=10, last_played=1_700_000_000)
    key = world.fake.add(
        world.server_path("B", "01.mp3"), rating=2, plays=1, last_played=1_600_000_000
    )
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    restore = world.fake._set_info

    def keep_last_played(params: dict[str, str]) -> tuple[int, str, bytes]:
        kept = world.fake.entries[key].last_played
        response = restore(params)
        world.fake.entries[key].last_played = kept
        return response

    monkeypatch.setattr(world.fake, "_set_info", keep_last_played)
    follow_up = preview["follow_up_ids"][0]
    assert world.engine.undo(follow_up)["status"] == "partial"
    assert world.fake.entries[key].last_played == 1_700_000_000


def test_undo_recognizes_an_entry_already_restored(world: World) -> None:
    world.fake.add(world.server_path("A", "01.mp3"), rating=4, plays=10)
    key = world.fake.add(world.server_path("B", "01.mp3"), rating=2, plays=1)
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    world.fake.entries[key].plays = 1
    assert world.engine.undo(preview["follow_up_ids"][0])["status"] == "undone"
    assert world.fake.changes == 1


def test_import_and_carry_imports_then_gives_the_new_entry_its_history(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    world = _world(tmp_path, fake, jriver_moved_files="import_and_carry")
    try:
        old = fake.add(world.server_path("A", "01.mp3"), rating=5, plays=3)
        fake.disk.add(world.server_path("B", "01.mp3"))
        world.move(("A", "01.mp3"), ("B", "01.mp3"))
        preview = world.engine.preview()
        assert [line["action"] for line in preview["lines"]] == ["import", "carry"]
        assert preview["lines"][1]["key"] is None  # the entry is made by the import
        sent = world.engine.send(preview["confirmation_id"])
        assert sent["status"] == "completed"
        new = fake.by_name(world.server_path("B", "01.mp3"))
        assert new is not None and (new.rating, new.plays) == (5, 3)
        assert fake.entries[old].filename == world.server_path("A", "01.mp3")
        assert fake.violations == []
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


def test_report_only_sends_nothing(tmp_path: Path, fake: FakeMCWS) -> None:
    world = _world(tmp_path, fake, jriver_moved_files="report")
    try:
        fake.add(world.server_path("A", "01.mp3"))
        world.move(("A", "01.mp3"), ("B", "01.mp3"))
        preview = world.engine.preview()
        assert [line["reason"] for line in preview["lines"]] == ["report_only"]
        world.engine.send(preview["confirmation_id"])
        assert not [path for path, _ in fake.requests if path.endswith(("SetInfo", "Import"))]
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


def test_a_tag_only_write_reads_its_file_again(world: World) -> None:
    # 0.8.64 (bus 0120): one file, never its folder, where the write set tag fields.
    world.fake.add(world.server_path("A", "01.mp3"))
    path = world.local_path("A", "01.mp3")
    world.fields["a" * 32] = {path: frozenset({"title", "genre"})}
    world.engine.queue({"a" * 32: ([(path, "modified")], [])})
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["import"]
    world.engine.send(preview["confirmation_id"])
    assert world.fake.imports == [world.server_path("A", "01.mp3")]


def test_unmapped_files_and_companions_are_left_out(world: World) -> None:
    outside = str(world.local.parent / "Elsewhere" / "01.mp3")
    cover = world.local_path("A", "cover.jpg")
    assert world.engine.queue({"a" * 32: ([(outside, "modified"), (cover, "modified")], [])}) == {
        "status": "unmapped"
    }


def test_a_closed_jriver_leaves_the_changes_waiting(world: World) -> None:
    world.fake.add(world.server_path("A", "01.mp3"))
    world.fake.close()
    queued = world.move(("A", "01.mp3"), ("A", "02.mp3"))
    assert queued["status"] == "waiting"  # the file write is never held back
    with pytest.raises(MediaServerRequestError):
        world.engine.preview()
    assert world.engine.waiting()["change_count"] == 1
    world.fake.reopen()
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed" and world.engine.waiting()["items"] == []


def test_a_drop_mid_batch_stops_and_continue_picks_up_at_the_first_unfinished_entry(
    world: World,
) -> None:
    keys = [world.fake.add(world.server_path("A", f"{n:02d}.mp3")) for n in range(1, 4)]
    world.engine.queue(
        {
            "a" * 32: (
                [
                    change
                    for n in range(1, 4)
                    for change in (
                        (world.local_path("A", f"{n:02d}.mp3"), "deleted"),
                        (world.local_path("B", f"{n:02d}.mp3"), "created"),
                    )
                ],
                [
                    (world.local_path("A", f"{n:02d}.mp3"), world.local_path("B", f"{n:02d}.mp3"))
                    for n in range(1, 4)
                ],
            )
        }
    )
    preview = world.engine.preview()
    world.fake.drop_after_changes = 1
    stopped = world.engine.send(preview["confirmation_id"])
    assert stopped["status"] == "paused" and stopped["done_count"] == 1
    follow_up = stopped["follow_ups"][0]["follow_up_id"]
    assert _events(world, follow_up)[-1] == "STOPPED"
    assert world.engine.waiting()["items"][0]["state"] == "paused"

    world.fake.drop_after_changes = None
    world.fake.wait_closed()
    world.fake.reopen()
    continued = world.engine.send(preview["confirmation_id"])
    assert continued["status"] == "completed"
    assert [world.fake.entries[key].filename for key in keys] == [
        world.server_path("B", f"{n:02d}.mp3") for n in range(1, 4)
    ]
    changes = [params for path, params in world.fake.requests if path.endswith("SetInfo")]
    # The dropped change was read again before it was sent: each entry changed once.
    assert len({params["File"] for params in changes}) == 3
    assert world.fake.violations == []


def _carry_of_three_fields(world: World) -> tuple[int, dict[str, Any]]:
    """A carry whose Rating, Number Plays and Last Played all change."""

    world.fake.add(world.server_path("A", "01.mp3"), rating=4, plays=10, last_played=1_600_000_000)
    new = world.fake.auto_import(world.server_path("A", "01 (2).mp3"))
    world.move(("A", "01.mp3"), ("A", "01 (2).mp3"))
    preview = world.engine.preview()
    carry = next(line for line in preview["lines"] if line["action"] == "carry")
    assert all(carry["now"][name] != carry["new"][name] for name in carry["new"])
    return new, preview


def _history_of(world: World, key: int) -> tuple[int, int, int]:
    entry = world.fake.entries[key]
    return entry.rating, entry.plays, entry.last_played


def _set_info_calls(world: World, key: int) -> list[dict[str, str]]:
    return [
        params
        for path, params in world.fake.requests
        if path.endswith("SetInfo") and params["File"] == str(key)
    ]


def _one_field_with_the_flag(calls: list[dict[str, str]]) -> bool:
    names = {"File", "FileType", "Field", "Value", "Formatted", "Dirty"}
    return all(
        set(params) == names and "," not in params["Field"] and params["Dirty"] == "0"
        for params in calls
    )


@pytest.mark.parametrize("then", ["continue_then_undo", "undo"])
def test_a_history_change_cut_off_after_its_first_field_finishes_and_undoes_all_three(
    world: World, then: str
) -> None:
    new, preview = _carry_of_three_fields(world)
    world.fake.drop_after_changes = 1  # Rating goes through; the connection drops on the next
    stopped = world.engine.send(preview["confirmation_id"])
    assert stopped["status"] == "paused"
    follow_up = stopped["follow_ups"][0]["follow_up_id"]
    assert _events(world, follow_up)[-1] == "STOPPED"
    assert _history_of(world, new) == (4, 0, 0)

    world.fake.drop_after_changes = None
    world.fake.wait_closed()
    world.fake.reopen()
    if then == "continue_then_undo":
        assert world.engine.continue_stopped()["status"] == "completed"
        assert _history_of(world, new) == (4, 10, 1_600_000_000)
        # Read again first, then only the two fields still to change were sent.
        assert [params["Field"] for params in _set_info_calls(world, new)] == [
            "Rating",
            "Number Plays",  # the call the drop cut off
            "Number Plays",
            "Last Played",
        ]
        assert _events(world, follow_up).count("ENTRY_BACKUP") == 1
    undone = world.engine.undo(follow_up)
    assert (undone["status"], undone["undone_count"]) == ("undone", 1)
    assert _history_of(world, new) == (0, 0, 0)
    assert _one_field_with_the_flag(_set_info_calls(world, new))
    assert world.fake.violations == []


def test_an_undo_cut_off_between_fields_finishes_on_the_next_undo(world: World) -> None:
    new, preview = _carry_of_three_fields(world)
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    assert _history_of(world, new) == (4, 10, 1_600_000_000)
    follow_up = sent["follow_ups"][0]["follow_up_id"]

    world.fake.drop_after_changes = world.fake.changes + 1  # Undo restores Rating, then drops
    assert world.engine.undo(follow_up)["status"] == "stopped"
    assert _history_of(world, new) == (0, 10, 1_600_000_000)

    world.fake.drop_after_changes = None
    world.fake.wait_closed()
    world.fake.reopen()
    again = world.engine.undo(follow_up)
    assert (again["status"], again["undone_count"]) == ("undone", 1)
    assert _history_of(world, new) == (0, 0, 0)
    assert _one_field_with_the_flag(_set_info_calls(world, new))
    assert world.fake.violations == []


def test_a_field_changed_in_jriver_during_a_cut_off_send_is_refused(world: World) -> None:
    new, preview = _carry_of_three_fields(world)
    world.fake.drop_after_changes = 1
    follow_up = world.engine.send(preview["confirmation_id"])["follow_ups"][0]["follow_up_id"]
    world.fake.drop_after_changes = None
    world.fake.wait_closed()
    world.fake.reopen()
    world.fake.entries[new].plays = 99  # neither the backed-up nor the sent value
    writes = world.fake.changes
    assert world.engine.continue_stopped()["status"] == "partial"
    assert world.fake.changes == writes
    assert world.engine.undo(follow_up)["left_alone"][0]["reason"].startswith("The entry")
    assert _history_of(world, new) == (4, 99, 0)
    assert world.fake.violations == []


def test_stop_ends_the_batch_between_entries_and_continue_finishes_it(world: World) -> None:
    for n in (1, 2):
        world.fake.add(world.server_path("A", f"{n}.mp3"))
        world.move(("A", f"{n}.mp3"), ("B", f"{n}.mp3"), receipt=str(n) * 32)
    preview = world.engine.preview()
    calls = {"count": 0}

    def stop_after_one() -> bool:
        calls["count"] += 1
        return calls["count"] > 1

    progress: list[tuple[int, int]] = []
    stopped = world.engine.send(
        preview["confirmation_id"],
        is_cancelled=stop_after_one,
        progress=lambda done, total, _text: progress.append((done, total)),
    )
    assert stopped["status"] == "paused"
    assert progress[0] == (1, 2)  # 0.8.64 (bus 0120): two points, nothing read again
    continued = world.engine.continue_stopped()
    assert continued["status"] == "completed"
    assert world.engine.waiting()["items"] == []


def test_an_expired_token_mid_batch_logs_in_again_and_reads_before_sending(
    world: World,
) -> None:
    key = world.fake.add(world.server_path("A", "01.mp3"))
    world.move(("A", "01.mp3"), ("A", "02.mp3"))
    preview = world.engine.preview()
    world.fake.expire_before_next_change = True
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    assert world.fake.entries[key].filename == world.server_path("A", "02.mp3")
    assert world.fake.logins >= 2 and world.fake.violations == []


def test_an_untested_newer_version_keeps_its_changes_waiting(
    tmp_path: Path,
) -> None:
    fake = FakeMCWS(version="37.0.2").start()
    world = _world(tmp_path, fake)
    try:
        key = fake.add(world.server_path("A", "01.mp3"))
        world.move(("A", "01.mp3"), ("A", "02.mp3"))
        preview = world.engine.preview()
        assert preview["lines"][0]["action"] == "point"
        held = world.engine.send(preview["confirmation_id"])
        assert held["status"] == "waiting" and held["reason"] == "version_not_tested"
        assert fake.entries[key].filename == world.server_path("A", "01.mp3")
        assert world.engine.waiting()["change_count"] == 1
    finally:
        world._database.dispose()  # type: ignore[attr-defined]
        fake.close()


def test_a_build_without_the_flag_only_imports_and_reports(tmp_path: Path) -> None:
    fake = FakeMCWS(version="34.0.10").start()
    world = _world(tmp_path, fake)
    try:
        key = fake.add(world.server_path("A", "01.mp3"), plays=5)
        world.move(("A", "01.mp3"), ("A", "02.mp3"))
        preview = world.engine.preview()
        assert [(line["action"], line.get("reason")) for line in preview["lines"]] == [
            ("report", "no_flag"),
            ("import", None),
        ]
        assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
        assert not [path for path, _ in fake.requests if path.endswith("SetInfo")]
        assert fake.entries[key].filename == world.server_path("A", "01.mp3")
        assert fake.violations == []
    finally:
        world._database.dispose()  # type: ignore[attr-defined]
        fake.close()


def test_with_each_apply_sends_right_after_the_write(tmp_path: Path, fake: FakeMCWS) -> None:
    world = _world(tmp_path, fake, jriver_update_mode="with_apply")
    try:
        key = fake.add(world.server_path("A", "01.mp3"))
        world.move(("A", "01.mp3"), ("A", "02.mp3"))
        result = world.engine.send_waiting_automatically()
        assert result["status"] == "completed"
        assert fake.entries[key].filename == world.server_path("A", "02.mp3")
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


def test_a_follow_up_needs_the_connection_settled(tmp_path: Path, fake: FakeMCWS) -> None:
    world = _world(tmp_path, fake)
    try:
        world.settings["media_server_jriver"] = {
            **world.settings["media_server_jriver"],
            "enabled": False,
        }
        assert world.engine.queue({"a" * 32: ([], [])}) == {"status": "disabled"}
        with pytest.raises(FollowUpRefused, match="off in Settings"):
            world.engine.client()
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


def test_the_same_receipt_waits_once(world: World) -> None:
    world.fake.add(world.server_path("A", "01.mp3"))
    assert world.move(("A", "01.mp3"), ("A", "02.mp3"))["status"] == "waiting"
    assert world.move(("A", "01.mp3"), ("A", "02.mp3"))["status"] == "already_waiting"
    assert len(world.engine.waiting()["items"]) == 1


def test_a_large_write_waits_as_several_follow_ups_that_one_preview_covers(
    world: World,
) -> None:
    names = [f"{n:03d}.mp3" for n in range(60)]
    keys = [world.fake.add(world.server_path("A", name)) for name in names]
    before = [world.local_path("A", name) for name in names]
    after = [world.local_path("B", name) for name in names]
    queued = world.engine.queue(
        {
            "a" * 32: (
                [
                    c
                    for pair in zip(before, after, strict=True)
                    for c in ((pair[0], "deleted"), (pair[1], "created"))
                ],
                list(zip(before, after, strict=True)),
            )
        }
    )
    assert len(queued["follow_up_ids"]) == 3 and queued["change_count"] == 60
    assert world.engine.waiting()["change_count"] == 60
    preview = world.engine.preview()
    assert preview["counts"] == {"point": 60}  # 0.8.64 (bus 0120): renames read nothing again
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    assert all(world.fake.entries[key].filename.startswith(world.server_path("B")) for key in keys)
    assert world.fake.violations == []
