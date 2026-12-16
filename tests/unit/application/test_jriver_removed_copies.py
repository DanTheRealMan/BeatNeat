"""A removed duplicate copy's JRiver history goes to the kept copy (0.8.64, phase 2).

Every test runs against the fake MCWS server (``tests/fake_mcws.py``) on 127.0.0.1 and a
synthetic database. The fake fails, and records, any change without the "don't touch the file"
flag, any delete with a ``Mode`` (or of an entry whose file is still there) and any playlist
call on a Smartlist, so each test ends by checking it recorded none.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from tests.fake_mcws import FakeMCWS

from beatneat.application.jriver_follow_up import (
    FollowUpRefused,
    JRiverFollowUp,
    duplicate_removal,
)
from beatneat.config import UserSettings
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers import media_server_jriver
from beatneat.providers.media_server_jriver import DELETE, SET_INFO

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
SERVER_ROOT = r"M:\Music"
RECEIPT = "a" * 32
RESTORE_RECEIPT = "b" * 32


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
    settings: dict[str, Any]
    exists: set[str] = field(default_factory=set)
    removals: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    restores: dict[tuple[str, str], str] = field(default_factory=dict)
    # 0.8.64 (bus 0120): what each receipt's write set, its writer, and file identities.
    fields: WrittenFields = field(default_factory=lambda: WrittenFields())
    writers: dict[str, str] = field(default_factory=dict)
    identities: dict[str, tuple[int, int]] = field(default_factory=dict)

    def local_path(self, *parts: str) -> str:
        return str(self.local.joinpath(*parts))

    def server_path(self, *parts: str) -> str:
        return "\\".join((SERVER_ROOT, *parts))

    def remove(
        self,
        removed: tuple[str, ...],
        kept: tuple[str, ...],
        *,
        receipt: str = RECEIPT,
        destination: str = "managed_recovery",
        playlist_target: tuple[str, ...] | None = None,
    ) -> Any:
        """A duplicate removal took ``removed`` away for ``kept``, and its receipt arrives."""

        path = self.local_path(*removed)
        self.removals[(receipt, path)] = {
            "kept_path": self.local_path(*kept),
            "playlist_target": self.local_path(*(playlist_target or kept)),
            "destination": destination,
        }
        self.fake.disk.discard(self.server_path(*removed))
        self.exists.discard(path)
        return self.engine.queue({receipt: ([(path, "deleted")], [])})

    def restore(
        self,
        restored: tuple[str, ...],
        *,
        receipt: str = RESTORE_RECEIPT,
        removal: str = RECEIPT,
    ) -> Any:
        """Duplicates' Undo puts ``restored`` back (the removal ``removal`` took it away), and
        its receipt arrives."""

        path = self.local_path(*restored)
        self.restores[(receipt, path)] = removal
        self.exists.add(path)
        self.fake.disk.add(self.server_path(*restored))
        return self.engine.queue({receipt: ([(path, "created")], [])})


def _world(tmp_path: Path, fake: FakeMCWS, **settings: Any) -> tuple[World, Any]:
    database = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(database)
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
    removals: dict[tuple[str, str], dict[str, Any]] = {}
    restores: dict[tuple[str, str], str] = {}
    fields = WrittenFields()
    writers: dict[str, str] = {}
    identities: dict[str, tuple[int, int]] = {}
    follow_up = JRiverFollowUp(
        factory,
        lambda: UserSettings.model_validate(values),
        credentials=Password(),
        pace=lambda _per_second: None,
        file_exists=lambda path: path in exists,
        removal=lambda receipt, path: removals.get((receipt, path)),
        restore=lambda receipt, path: restores.get((receipt, path)),
        fields_set=fields.of,
        writer=writers.get,
        file_identity=identities.get,
    )
    world = World(
        fake, follow_up, local, values, exists, removals, restores, fields, writers, identities
    )
    return world, database


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def world(tmp_path: Path, fake: FakeMCWS) -> Iterator[World]:
    built, database = _world(tmp_path, fake, jriver_old_entries="remove")
    try:
        yield built
    finally:
        database.dispose()


@pytest.fixture
def deletes_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake's build as if the real-install check had verified File/Delete for it."""

    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", frozenset({(34, 0, 31)}))


def _events(world: World, follow_up: str) -> list[str]:
    return [event.event_type for event in world.engine.journal.events(follow_up)]


def _deletes(world: World) -> list[dict[str, str]]:
    return [params for path, params in world.fake.requests if path == DELETE]


def _two_copies(world: World) -> tuple[int, int]:
    old = world.fake.add(
        world.server_path("A", "01 - Song.mp3"), rating=4, plays=10, last_played=1_600_000_000
    )
    kept = world.fake.add(
        world.server_path("A", "01 - Song.flac"), rating=0, plays=2, last_played=1_500_000_000
    )
    return old, kept


def test_a_removed_copy_gives_its_history_to_the_kept_copy_and_undo_takes_it_back(
    world: World,
) -> None:
    old, kept = _two_copies(world)
    queued = world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    assert queued["status"] == "waiting" and world.fake.requests == []
    preview = world.engine.preview()
    # 0.8.64 (bus 0120): every carry goes after the imports, so the waiting removal is listed first.
    waits, carry = preview["lines"]
    assert carry["action"] == "carry" and carry["removed_copy"] is True
    assert (carry["key"], carry["source_key"]) == (kept, old)
    assert carry["now"] == {"Rating": "", "Number Plays": "2", "Last Played": "1500000000"}
    # The kept copy had no rating (prefer_kept takes the removed one), the plays add up and
    # the later last-played time wins.
    assert carry["new"] == {"Rating": "4", "Number Plays": "12", "Last Played": "1600000000"}
    # The old entry's removal waits until the JRiver build is verified for it.
    assert (waits["action"], waits["reason"], waits["key"]) == (
        "report",
        "delete_not_verified",
        old,
    )
    assert "1 step waits for a verified build" in preview["headline"]

    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (4, 12, 1_600_000_000)
    assert old in world.fake.entries and _deletes(world) == []
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    assert _events(world, follow_up) == [
        "STARTED",
        "PREVIEWED",
        "ENTRY_BACKUP",
        "ENTRY_APPLIED",
        "COMPLETED",
    ]
    fields = [params["Field"] for path, params in world.fake.requests if path == SET_INFO]
    assert fields == ["Rating", "Number Plays", "Last Played"]  # one field per call

    undone = world.engine.undo(follow_up)
    assert undone["status"] == "undone" and undone["undone_count"] == 1
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_the_old_entry_goes_once_its_carry_is_verified(world: World) -> None:
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["carry", "forget"]
    forget = preview["lines"][1]
    assert (forget["key"], forget["carry_n"]) == (old, 0)
    assert "remove 1 old entry of removed copies" in preview["headline"]
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    assert old not in world.fake.entries and world.fake.deleted == [old]
    # By its key alone: never a Mode, which could delete or recycle the file.
    assert _deletes(world) == [{"File": str(old), "FileType": "Key"}]
    assert world.fake.entries[kept].plays == 12
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    backup = [
        event
        for event in world.engine.journal.events(follow_up)
        if event.event_type == "ENTRY_BACKUP"
    ][-1]
    # The old entry's values are the verified backup.
    assert backup.details["values"]["Number Plays"] == "10"
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
@pytest.mark.parametrize(
    "at",
    [pytest.param(1, id="between-two-history-fields"), pytest.param(3, id="before-the-delete")],
)
def test_a_send_interrupted_by_an_anonymous_log_in_logs_in_again_and_finishes(
    world: World, at: int
) -> None:
    # Another program on this computer logs in to JRiver without credentials mid-send: JRiver's
    # one token turns anonymous and the next change gets 401. Nothing of it was applied; the
    # client logs in again, reads the entry again and sends the rest.
    world.fake.everyone_can_read = True
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    world.fake.anonymous_login_before_change = [at]
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed" and sent["done_count"] == 2
    assert world.fake.anonymous_login_before_change == []  # it did happen
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (4, 12, 1_600_000_000)
    assert old not in world.fake.entries
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    assert "ENTRY_FAILED" not in _events(world, follow_up)
    assert world.fake.violations == []


def test_a_line_refused_for_a_new_log_in_twice_pauses_and_continue_finishes_it(
    world: World,
) -> None:
    world.fake.everyone_can_read = True
    _old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    # The change of Number Plays is refused, and refused again after the new log-in.
    world.fake.anonymous_login_before_change = [1, 1]
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "paused"
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    events = world.engine.journal.events(follow_up)
    assert events[-1].event_type == "STOPPED" and events[-1].details["reason"] == "token_refused"
    assert "ENTRY_FAILED" not in _events(world, follow_up)
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays) == (4, 2)  # the rating went; the plays didn't
    continued = world.engine.continue_stopped()
    assert continued["status"] == "completed"
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (4, 12, 1_600_000_000)
    assert "ENTRY_FAILED" not in _events(world, follow_up)
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_undo_keeps_the_carried_history_while_the_copy_is_still_in_recovery(
    world: World,
) -> None:
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    undone = world.engine.undo(follow_up)
    assert undone["status"] == "partial" and undone["undone_count"] == 0
    reasons = [item["reason"] for item in undone["left_alone"]]
    assert "still in recovery" in reasons[0]
    assert "keeps the history it was given" in reasons[1]
    # Nothing is lost: the kept copy keeps the plays the old entry gave it.
    assert world.fake.entries[kept].plays == 12 and old not in world.fake.entries
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
@pytest.mark.parametrize("revived", [True, False])
def test_undo_after_the_copy_is_restored_brings_the_old_entry_back_with_its_history(
    world: World, revived: bool
) -> None:
    # MC 34.0.71: the import revives the deleted entry under its old key with its history, so
    # Undo has nothing to write to it; a build that makes a new entry gets the history from
    # the journal.
    world.fake.revive_deleted_entries = revived
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    # The duplicate was restored to its folder.
    world.exists.add(world.local_path("A", "01 - Song.mp3"))
    world.fake.disk.add(world.server_path("A", "01 - Song.mp3"))
    undone = world.engine.undo(follow_up)
    assert undone["status"] == "undone" and undone["undone_count"] == 2
    back = world.fake.by_name(world.server_path("A", "01 - Song.mp3"))
    assert back is not None and (back.key == old) is revived
    assert (back.rating, back.plays, back.last_played) == (4, 10, 1_600_000_000)
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    # 0.8.64 (bus 0120): the Undo imports the restored copy alone, never its folder.
    assert world.fake.imports == [world.server_path("A", "01 - Song.mp3")]
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_undo_after_the_restored_copy_was_read_again_still_gives_the_kept_copy_its_history(
    world: World,
) -> None:
    # A restore some other way queues only "re-read 1 folder": sent first, it revives the old
    # entry with the plays the kept copy was given (JRiver counts them twice) until Undo, but
    # not its rating (saved in file tags, read from the file again). Undo of the removal's
    # follow-up gives the revived entry its rating back, from the forget's backup.
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    world.exists.add(world.local_path("A", "01 - Song.mp3"))
    world.fake.disk.add(world.server_path("A", "01 - Song.mp3"))
    world.engine.queue({"b" * 32: ([(world.local_path("A", "01 - Song.mp3"), "created")], [])})
    restore = world.engine.preview()
    assert [line["action"] for line in restore["lines"]] == ["import"]
    world.engine.send(restore["confirmation_id"])
    assert world.fake.entries[old].plays == 10 and world.fake.entries[kept].plays == 12
    assert world.fake.entries[old].rating == 0
    undone = world.engine.undo(follow_up)
    assert undone["status"] == "undone" and undone["undone_count"] == 2
    revived, entry = world.fake.entries[old], world.fake.entries[kept]
    assert (revived.rating, revived.plays, revived.last_played) == (4, 10, 1_600_000_000)
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
@pytest.mark.parametrize(("since", "rating"), [(None, 4), (2, 2)])
def test_undo_fills_in_only_what_a_revived_entry_lost(
    world: World, since: int | None, rating: int
) -> None:
    # JRiver took the old entry back before the Undo (Auto-Import), without its rating, and it
    # was played once since. Undo gives back the rating only where the entry reads none (a
    # rating set in JRiver since stays), and leaves its own plays alone.
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    world.exists.add(world.local_path("A", "01 - Song.mp3"))
    world.fake.disk.add(world.server_path("A", "01 - Song.mp3"))
    assert world.fake.auto_import(world.server_path("A", "01 - Song.mp3")) == old
    revived = world.fake.entries[old]
    assert revived.rating == 0
    revived.plays = 11
    if since is not None:
        revived.rating = since
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone" and undone["undone_count"] == 2
    revived, entry = world.fake.entries[old], world.fake.entries[kept]
    assert (revived.rating, revived.plays, revived.last_played) == (rating, 11, 1_600_000_000)
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    assert world.fake.violations == []


SONG = ("A", "01 - Song.mp3")
FLAC = ("A", "01 - Song.flac")


@pytest.mark.usefixtures("deletes_verified")
def test_a_key_that_comes_back_is_carried_again_for_a_new_removal(world: World) -> None:
    # MC 34.0.71 gives a path's deleted key back on re-import (and a new library starts its keys
    # again): the copy comes back some other way, gathers history and is removed again. Its
    # carry is this removal's own: a bare key carried before never counts.
    old, kept = _two_copies(world)
    world.remove(SONG, FLAC)
    world.engine.send(world.engine.preview()["confirmation_id"])
    assert old not in world.fake.entries and world.fake.entries[kept].plays == 12
    world.exists.add(world.local_path(*SONG))
    world.fake.disk.add(world.server_path(*SONG))
    assert world.fake.auto_import(world.server_path(*SONG)) == old
    revived = world.fake.entries[old]
    revived.rating, revived.plays, revived.last_played = 3, 5, 1_700_000_000
    world.remove(SONG, FLAC, receipt="c" * 32)
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["carry", "forget"]
    assert preview["lines"][0]["source_key"] == old
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (4, 17, 1_700_000_000)
    assert old not in world.fake.entries and world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_an_old_entry_whose_history_was_not_carried_stays(world: World) -> None:
    # Nothing to carry under the rules (the kept copy's own rating wins, the removed copy has
    # no plays), yet the old entry holds a rating: it is never removed with it.
    old = world.fake.add(world.server_path(*SONG), rating=4)
    kept = world.fake.add(world.server_path(*FLAC), rating=5, plays=2)
    world.remove(SONG, FLAC)
    preview = world.engine.preview()
    assert [(line["action"], line.get("reason")) for line in preview["lines"]] == [
        ("report", "history_not_carried")
    ]
    world.engine.send(preview["confirmation_id"])
    assert old in world.fake.entries and _deletes(world) == []
    assert world.fake.entries[kept].rating == 5


@pytest.mark.usefixtures("deletes_verified")
def test_an_old_entry_with_no_history_goes_without_a_carry(world: World) -> None:
    old = world.fake.add(world.server_path(*SONG))
    world.fake.add(world.server_path(*FLAC), rating=5, plays=2)
    world.remove(SONG, FLAC)
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["forget"]
    world.engine.send(preview["confirmation_id"])
    assert old not in world.fake.entries and _deletes(world) == [
        {"File": str(old), "FileType": "Key"}
    ]


def _carried_but_kept_for_a_playlist(world: World) -> tuple[int, int, int]:
    """The removal's carry went; its old entry stayed for a playlist place, which was then given
    away elsewhere; the same removal is queued again (as a playlist repair does)."""

    old, kept = _two_copies(world)
    road = world.fake.add_playlist("Road trip", [old])
    world.remove(SONG, FLAC)
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["follow_ups"][0]["refused"] == 1 and old in world.fake.entries
    world.fake.playlists[road].keys = [kept]
    world.engine.queue({RECEIPT: ([(world.local_path(*SONG), "deleted")], [])})
    return old, kept, road


@pytest.mark.usefixtures("deletes_verified")
def test_the_same_removal_is_never_carried_twice_and_its_old_entry_then_goes(
    world: World,
) -> None:
    old, kept, _road = _carried_but_kept_for_a_playlist(world)
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["forget"]
    world.engine.send(preview["confirmation_id"])
    assert old not in world.fake.entries and world.fake.entries[kept].plays == 12


@pytest.mark.usefixtures("deletes_verified")
def test_an_old_entry_that_changed_since_its_carry_stays(world: World) -> None:
    old, kept, _road = _carried_but_kept_for_a_playlist(world)
    preview = world.engine.preview()
    world.fake.entries[old].plays = 11  # played once more in JRiver since the carry
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["follow_ups"][0]["refused"] == 1
    assert old in world.fake.entries and world.fake.entries[kept].plays == 12
    # Seen at the preview (the removal queued again, as a playlist repair does), it is a report:
    # the entry stays.
    world.engine.queue({RECEIPT: ([(world.local_path(*SONG), "deleted")], [])})
    again = world.engine.preview()
    assert [(line["action"], line.get("reason")) for line in again["lines"]] == [
        ("report", "changed_since_carry")
    ]


@pytest.mark.usefixtures("deletes_verified")
def test_the_same_removal_in_another_jriver_library_is_carried_again(world: World) -> None:
    _old, _kept, _road = _carried_but_kept_for_a_playlist(world)
    world.fake.library_name = "Another library"
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["carry", "forget"]


@pytest.mark.usefixtures("deletes_verified")
def test_a_send_or_undo_in_another_jriver_library_is_refused(world: World) -> None:
    old, kept = _two_copies(world)
    world.remove(SONG, FLAC)
    preview = world.engine.preview()
    world.fake.library_name = "Another library"
    sent = world.engine.send(preview["confirmation_id"])
    assert (sent["status"], sent["reason"]) == ("waiting", "library_changed")
    assert world.fake.entries[kept].plays == 2 and old in world.fake.entries
    world.fake.library_name = "Main Library"
    done = world.engine.send(preview["confirmation_id"])
    assert done["status"] == "completed"
    world.fake.library_name = "Another library"
    with pytest.raises(FollowUpRefused, match="another library"):
        world.engine.undo(done["follow_ups"][0]["follow_up_id"])


AMBIGUOUS = (
    "Two JRiver libraries are named Main Library; rename one in JRiver so BeatNeat can tell "
    "them apart."
)


@pytest.mark.usefixtures("deletes_verified")
def test_two_jriver_libraries_with_one_name_refuse_sends_and_undo(world: World) -> None:
    old, kept = _two_copies(world)
    world.remove(SONG, FLAC)
    preview = world.engine.preview()
    world.fake.other_libraries = [("Main Library", "dlna", "")]  # no path to tell them apart
    sent = world.engine.send(preview["confirmation_id"])
    assert (sent["status"], sent["reason"], sent["message"]) == (
        "waiting",
        "library_ambiguous",
        AMBIGUOUS,
    )
    assert world.fake.entries[kept].plays == 2 and old in world.fake.entries
    world.fake.other_libraries = []
    done = world.engine.send(preview["confirmation_id"])
    assert done["status"] == "completed"
    world.fake.other_libraries = [("Main Library", "local", world.fake.library_path)]
    with pytest.raises(FollowUpRefused) as refused:
        world.engine.undo(done["follow_ups"][0]["follow_up_id"])
    assert str(refused.value) == AMBIGUOUS


@pytest.mark.usefixtures("deletes_verified")
def test_journal_lines_that_name_only_the_library_still_count(world: World) -> None:
    # Lines journaled with the library's name alone (before its path was read) are compared by
    # name: the same removal is not carried twice, and a preview made then still sends.
    world.fake.library_description = "the description of another build"
    old, kept, _road = _carried_but_kept_for_a_playlist(world)
    preview = world.engine.preview()
    world.fake.library_description = None  # the path is read from now on
    assert [line["action"] for line in preview["lines"]] == ["forget"]
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    assert old not in world.fake.entries and world.fake.entries[kept].plays == 12


@pytest.mark.usefixtures("deletes_verified")
def test_an_old_entry_that_still_holds_playlist_places_stays(world: World) -> None:
    old, kept = _two_copies(world)
    static = world.fake.add_playlist("Road trip", [old, kept])
    smart = world.fake.add_playlist("Top rated", [old], kind="Smartlist")
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "partial" and sent["follow_ups"][0]["refused"] == 1
    assert old in world.fake.entries and _deletes(world) == []
    assert world.fake.playlists[static].keys == [old, kept]
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    refused = world.engine.journal.events(follow_up)[-2]
    assert refused.event_type == "ENTRY_REFUSED"
    assert refused.details["reason"] == "in_playlists"
    assert refused.details["playlists"] == ["Road trip"]
    # The Smartlist was never read (the fake records any playlist call on one).
    assert world.fake.playlists[smart].keys == [old]
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_an_old_entry_changed_since_the_preview_or_back_on_disk_stays(world: World) -> None:
    old, _kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    world.fake.entries[old].plays = 11  # played in JRiver since the preview
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["follow_ups"][0]["refused"] == 1 and old in world.fake.entries

    other = world.fake.add(world.server_path("B", "02.mp3"), plays=5)
    world.fake.add(world.server_path("B", "02.flac"))
    world.remove(("B", "02.mp3"), ("B", "02.flac"), receipt="b" * 32)
    preview = world.engine.preview()
    world.exists.add(world.local_path("B", "02.mp3"))  # the copy is back at its old name
    sent = world.engine.send(preview["confirmation_id"])
    refused = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])[-2]
    assert refused.details["reason"] == "file_present" and other in world.fake.entries
    assert _deletes(world) == []
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_a_carry_that_fails_keeps_the_old_entry(world: World) -> None:
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    world.fake.entries[kept].plays = 3  # the kept copy changed since the preview
    sent = world.engine.send(preview["confirmation_id"])
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    events = world.engine.journal.events(follow_up)
    reasons = [
        event.details.get("reason") for event in events if event.event_type == "ENTRY_REFUSED"
    ]
    assert reasons == ["changed", "history_not_carried"]
    assert old in world.fake.entries and _deletes(world) == []
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_old_entries_stay_by_default_so_no_delete_is_sent(tmp_path: Path, fake: FakeMCWS) -> None:
    world, database = _world(tmp_path, fake)  # jriver_old_entries: keep, the default
    try:
        old, _kept = _two_copies(world)
        world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
        preview = world.engine.preview()
        assert [line["action"] for line in preview["lines"]] == ["carry"]
        world.engine.send(preview["confirmation_id"])
        assert old in world.fake.entries and _deletes(world) == []
    finally:
        database.dispose()


@pytest.mark.usefixtures("deletes_verified")
def test_a_copy_sent_to_the_recycle_bin_carries_but_keeps_its_entry(world: World) -> None:
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"), destination="windows_recycle_bin")
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["carry"]
    world.engine.send(preview["confirmation_id"])
    assert world.fake.entries[kept].plays == 12 and old in world.fake.entries


def test_the_carry_follows_duplicate_copies_user_data(tmp_path: Path, fake: FakeMCWS) -> None:
    world, database = _world(
        tmp_path,
        fake,
        duplicate_copies_user_data_rating="prefer_removed",
        duplicate_copies_user_data_play_counts="highest",
        duplicate_copies_user_data_target="same_class",
    )
    try:
        old = world.fake.add(world.server_path("A", "01.mp3"), rating=2, plays=10)
        world.fake.add(world.server_path("A", "01.flac"), rating=5, plays=4)
        same_class = world.fake.add(world.server_path("A", "01 (2).mp3"), plays=1)
        world.remove(("A", "01.mp3"), ("A", "01 (2).mp3"), playlist_target=("A", "01.flac"))
        carry = world.engine.preview()["lines"][0]
        # same_class: the copy it was removed for, not the playlist target.
        assert carry["key"] == same_class and carry["source_key"] == old
        assert carry["new"]["Rating"] == "2"  # prefer_removed
        assert carry["new"]["Number Plays"] == "10"  # highest
    finally:
        database.dispose()


def test_nothing_is_carried_while_duplicate_copies_user_data_is_off(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    world, database = _world(tmp_path, fake, duplicate_copies_carry_user_data="off")
    try:
        _two_copies(world)
        world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
        preview = world.engine.preview()
        assert [(line["action"], line["reason"]) for line in preview["lines"]] == [
            ("report", "carry_off")
        ]
        assert not preview["sends"] or preview["counts"] == {"report": 1}
        before = len(world.fake.requests)
        world.engine.send(preview["confirmation_id"])
        assert all(path != SET_INFO for path, _params in world.fake.requests[before:])
    finally:
        database.dispose()


def test_the_daily_copy_gives_the_history_when_the_old_entry_is_gone(world: World) -> None:
    from beatneat.db.media_server_follow_up import HistoryRow

    kept = world.fake.add(world.server_path("A", "01.flac"))
    store = world.engine.history
    copy = store.begin("jriver", world.engine.view().scope)
    store.add(
        copy,
        [
            HistoryRow(
                world.local_path("A", "01.mp3"),
                world.server_path("A", "01.mp3"),
                "7",
                6.0,
                9,
                1_650_000_000,
            )
        ],
    )
    store.finish(copy, "completed")
    world.remove(("A", "01.mp3"), ("A", "01.flac"))
    (carry,) = world.engine.preview()["lines"]
    assert carry["source"] == "copy" and carry["key"] == kept
    assert carry["new"] == {"Rating": "3", "Number Plays": "9", "Last Played": "1650000000"}


def test_own_fields_go_only_into_empty_fields_and_never_tag_fields(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    fake.user_field("Mood Notes")
    fake.user_field("Where Bought")
    fake.user_field("Tagged Note", saved_in_tags=True)
    world, database = _world(
        tmp_path,
        fake,
        jriver_history_to_carry="also_own_fields",
        jriver_own_fields="Mood Notes, Where Bought, Tagged Note",
    )
    try:
        old, kept = _two_copies(world)
        fake.set_field(old, "Mood Notes", "calm, late night")
        fake.set_field(old, "Where Bought", "a record fair")
        fake.set_field(old, "Tagged Note", "never sent")
        fake.set_field(kept, "Where Bought", "online")  # the kept copy's own value stays
        world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
        preview = world.engine.preview()
        assert preview["own_fields"] == {
            "allowed": ["Mood Notes", "Where Bought"],
            "refused": [{"field": "Tagged Note", "reason": "saved_in_tags"}],
        }
        carry = preview["lines"][0]
        assert carry["fields"] == ["Mood Notes"]
        assert carry["now"]["Mood Notes"] == "" and carry["new"]["Mood Notes"] == "calm, late night"
        sent = world.engine.send(preview["confirmation_id"])
        assert sent["status"] == "completed"
        tags = world.fake.entries[kept].tags
        assert tags == {"Mood Notes": "calm, late night", "Where Bought": "online"}
        undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
        assert undone["status"] == "undone"
        assert world.fake.entries[kept].tags == {"Mood Notes": "", "Where Bought": "online"}
        assert world.fake.violations == []
    finally:
        database.dispose()


def test_an_own_field_now_saved_in_tags_is_refused_at_the_send(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    fake.user_field("Mood Notes")
    world, database = _world(
        tmp_path, fake, jriver_history_to_carry="also_own_fields", jriver_own_fields="Mood Notes"
    )
    try:
        old, kept = _two_copies(world)
        fake.set_field(old, "Mood Notes", "calm")
        world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
        preview = world.engine.preview()
        fake.user_field("Mood Notes", saved_in_tags=True)  # ticked "Save in file tags" since
        sent = world.engine.send(preview["confirmation_id"])
        assert sent["follow_ups"][0]["refused"] == 1
        assert (
            world.fake.entries[kept].plays == 2
            and "Mood Notes" not in world.fake.entries[kept].tags
        )
        assert world.fake.violations == []
    finally:
        database.dispose()


@pytest.mark.usefixtures("deletes_verified")
def test_a_drop_before_the_delete_continues_at_the_old_entry(world: World) -> None:
    old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    world.fake.drop_after_changes = 3  # the three history fields go, then JRiver drops
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "paused"
    world.fake.wait_closed()
    world.fake.drop_after_changes = None
    world.fake.reopen()
    world.settings["media_server_jriver"]["url"] = world.fake.url
    resumed = world.engine.continue_stopped()
    assert resumed["status"] == "completed"
    assert old not in world.fake.entries and world.fake.entries[kept].plays == 12
    assert world.fake.violations == []


def test_the_removal_journal_names_the_kept_copy(tmp_path: Path) -> None:
    database = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(database)
        store = DuplicateRecoveryEventStore(factory)
        removed = str(tmp_path / "Music" / "A" / "01.mp3")
        kept = str(tmp_path / "Music" / "A" / "01.flac")
        operation = "c" * 32
        for event_type in ("STARTED", "COMPLETED"):
            store.append(
                operation_id=operation,
                transaction_kind="duplicate_remove",
                event_type=event_type,  # type: ignore[arg-type]
                source_path=removed,
                message="Removed a duplicate copy.",
                details={
                    "path": removed,
                    "destination": "managed_recovery",
                    "duplicate_run_id": "d" * 32,
                    "duplicate_group_id": "group-1",
                    "duplicate_kept_path": kept,
                    "duplicate_playlist_target": kept,
                }
                if event_type == "COMPLETED"
                else None,
            )
        found = duplicate_removal(factory, operation, removed)
        assert found is not None and found["kept_path"] == kept
        assert found["destination"] == "managed_recovery"
        assert duplicate_removal(factory, operation, kept) is None
        assert duplicate_removal(factory, "e" * 32, removed) is None
    finally:
        database.dispose()


def test_a_carry_line_gives_at_most_1024_characters_of_own_fields(
    tmp_path: Path, fake: FakeMCWS
) -> None:
    fake.user_field("Note A")
    fake.user_field("Note B")
    world, database = _world(
        tmp_path,
        fake,
        jriver_history_to_carry="also_own_fields",
        jriver_own_fields="Note A, Note B",
    )
    try:
        old, _kept = _two_copies(world)
        fake.set_field(old, "Note A", "a" * 700)
        fake.set_field(old, "Note B", "b" * 700)
        world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
        carry = world.engine.preview()["lines"][0]
        # Each preview fits one journal event: the second note waits for another carry.
        assert carry["fields"] == ["Note A"]
    finally:
        database.dispose()


def test_a_copy_whose_history_cannot_be_carried_is_named_until_it_is(world: World) -> None:
    # JRiver's entry for the removed copy is already gone and no copy of ratings and plays has
    # it: the history can't be carried.
    world.fake.add(world.server_path("A", "01.flac"))
    world.remove(("A", "01.mp3"), ("A", "01.flac"))
    preview = world.engine.preview()
    assert [(line["action"], line["reason"]) for line in preview["lines"]] == [
        ("report", "no_history")
    ]
    assert world.engine.not_carried() == []  # nothing is final until the follow-up is sent
    world.engine.send(preview["confirmation_id"])
    assert world.engine.not_carried() == [world.local_path("A", "01.mp3")]

    # A refused carry counts too, and a later carry of the same copy clears it.
    old = world.fake.add(world.server_path("B", "02.mp3"), plays=3)
    kept = world.fake.add(world.server_path("B", "02.flac"))
    world.remove(("B", "02.mp3"), ("B", "02.flac"), receipt="b" * 32)
    preview = world.engine.preview()
    world.fake.entries[kept].plays = 9  # changed since the preview: refused
    world.engine.send(preview["confirmation_id"])
    assert world.local_path("B", "02.mp3") in world.engine.not_carried()
    world.remove(("B", "02.mp3"), ("B", "02.flac"), receipt="c" * 32)
    world.engine.send(world.engine.preview()["confirmation_id"])
    assert world.engine.not_carried() == [world.local_path("A", "01.mp3")]
    assert world.fake.entries[kept].plays == 12 and old in world.fake.entries


def test_a_kept_entry_jriver_removed_since_the_preview_is_refused_as_gone(world: World) -> None:
    _old, kept = _two_copies(world)
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    world.fake.remove(kept)  # JRiver's Fix broken links removed it; GetInfo still answers
    sent = world.engine.send(preview["confirmation_id"])
    events = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])
    refused = [event for event in events if event.event_type == "ENTRY_REFUSED"]
    assert refused[0].details["reason"] == "gone"
    assert [path for path, _params in world.fake.requests if path == SET_INFO] == []
    assert world.fake.violations == []
