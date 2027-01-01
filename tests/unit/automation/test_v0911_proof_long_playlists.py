"""0.9.11 proof: long Plex playlists that are written in parts, stopped at the first, a middle and
the last part.

BeatNeat ends there (just before or just after Plex did the part), Plex's answer gets lost, or a
person presses Cancel. Then BeatNeat starts anew, and perhaps somebody changed the playlist
meanwhile. After Continue, Put back or Undo the playlist has exactly the promised order, or BeatNeat
says clearly why it stops, and no song is lost. The lists of 10,000 and 100,000 songs are in
``tests/performance/test_v0911_proof_long_playlists_scale.py``."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest
from tests.arranged_playlists import World, new_world
from tests.fake_plex_server import Crash, FakePlexServer, Fault

from beatneat.application.playlist_contract import ArrangeOrder, PlaylistControls
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.application.plex_playlist_refill import song_pages
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.playlist_settlements import PlaylistSettlements
from beatneat.automation.plex_playlist_operations import PlexPlaylistOperations
from beatneat.automation.plex_playlist_repeats import PlexPlaylistRepeats
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_arrange_journal import PlexArrangeJournal

NEW = "7777777"
PARTS = ("first", "middle", "last")
STOPS: tuple[Fault, ...] = ("crash_before", "crash_after", "lost")
MEANWHILE = ("nobody", "adds", "adds again", "removes", "moves")


@dataclass
class PartsPlex(FakePlexServer):
    """The project's made-up Plex. ``stop``: which command of this kind to the watched playlist
    goes wrong, and how. The song of an entry is made up once, so long lists are read faster."""

    watched: str = ""
    kind: tuple[str, str] = ("PUT", "/items")
    stop: tuple[int, Fault] | None = None
    seen: int = 0
    known: dict[str, dict[str, Any]] = field(default_factory=dict)

    def watch(self, key: str, kind: tuple[str, str], stop: tuple[int, Fault] | None) -> None:
        self.watched, self.kind, self.stop, self.seen = key, kind, stop, 0

    def answer(self, method: str, url: str, *rest: Any) -> bytes:
        path = urlsplit(url).path
        how, end = self.kind
        if (
            method == how
            and path.startswith(f"/playlists/{self.watched}/items")
            and (path.endswith(end) if end else True)
        ):
            self.seen += 1
            if self.stop is not None and self.stop[0] == self.seen:
                self.fault, self.stop = (self._count + 1, self.stop[1]), None
        return super().answer(method, url, *rest)

    def _song(self, song: str) -> dict[str, Any]:
        if song not in self.known:
            self.known[song] = super()._song(song)
        return self.known[song]


def long_list(size: int) -> list[str]:
    """Some songs stand there several times: far apart, next to each other, and across the ends
    of the parts."""

    songs = [str(100_000 + place) for place in range(size)]
    for place in (3, 4, 249, 250, 251, size // 2, size // 2 + 1, size - 2, size - 1):
        songs[place] = songs[0]
    songs[size // 3] = songs[size // 3 + 7]
    return songs


def shuffled(size: int) -> list[int]:
    step = next(step for step in (7_919, 7_927, 7_933) if size % step and step % size)
    order = sorted(range(size), key=lambda place: (place * step) % 1_000_003)
    return order if order != list(range(size)) else order[::-1]


def number_of(part: str, parts: int) -> int:
    return {"first": 1, "middle": parts // 2 + 1, "last": parts}[part]


def somebody(plex: FakePlexServer, key: str, what: str) -> list[str]:
    """What another person does in Plex; the songs that came."""

    rows = plex.lists[key].rows
    if what in {"adds", "adds again"}:
        song = NEW if what == "adds" else "100000"
        plex.library.setdefault(song, "Another song")
        rows.append((int(plex._number()), song))
        return [song]
    if what == "removes" and rows:
        del rows[len(rows) // 2]
    if what == "moves" and len(rows) > 1:
        rows.insert(0, rows.pop(len(rows) // 2))
    return []


def whole(plex: FakePlexServer, songs: Sequence[str]) -> bool:
    """Whether one playlist in Plex holds every one of these entries, also the repeats."""

    return any(not Counter(songs) - Counter(row.songs) for row in plex.lists.values())


# ---- the Playlists page: a new order in pages of 250 -------------------------------------------
@dataclass
class Long:
    """One long playlist, its new order, and a BeatNeat that can start anew."""

    world: World
    folder: Path
    size: int
    old: list[str] = field(default_factory=list)
    wanted: list[str] = field(default_factory=list)
    order: ArrangeOrder | None = None

    @property
    def plex(self) -> PartsPlex:
        assert isinstance(self.world.plex, PartsPlex)
        return self.world.plex

    @property
    def change(self) -> str:
        assert self.order is not None
        return self.order.change_id

    def begin(self) -> Any:
        self.old = long_list(self.size)
        self.world.fresh(self.old)
        after = shuffled(self.size)
        self.wanted = [self.old[place] for place in after]
        self.order = self.world.order(after)
        plan = self.world.writer().plan(self.order)
        assert plan.method == "refill", plan
        return plan

    def stop_at(self, part: str, how: Fault, songs: Sequence[str]) -> None:
        pages = len(list(song_pages(songs)))
        self.plex.watch(self.world.key, ("PUT", "/items"), (number_of(part, pages), how))

    def run(self, act: Callable[[], Any], how: Fault) -> Any:
        """Until the fault. A lost answer leaves a result, the end of BeatNeat none."""

        if how == "lost":
            result = act()
            assert result.status == "interrupted", result
            # Stopped by the lost answer, and not before by anything else.
            assert self.plex.stop is None, result
            return result
        with pytest.raises(Crash):
            act()
        return None

    def apply(self, plan: Any, controls: PlaylistControls | None = None) -> Any:
        assert self.order is not None
        return self.world.writer().execute(
            self.order, plan, lambda _session: None, controls or PlaylistControls()
        )

    def start_anew(self) -> None:
        """Another BeatNeat opens the same database."""

        self.world.factory.kw["bind"].dispose()
        self.world.factory = create_session_factory(create_database(self.folder / "app.db"))
        self.plex.arm()
        self.plex.watch("", ("PUT", "/items"), None)
        assert PlexArrangeJournal(self.world.factory).close_unwritten() == 0

    def choose(self, choice: Any) -> Any:
        return self.world.settle(self.change, choice)

    def tidy(self, *results: Any) -> None:
        self.world.tidy(*(f"{row.message} {row.help}" for row in results if row is not None))


def new_long(folder: Path, monkeypatch: pytest.MonkeyPatch, size: int) -> Long:
    world = new_world(folder, monkeypatch)
    world.plex = PartsPlex()
    return Long(world, folder, size)


@pytest.fixture
def long(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Long:
    return new_long(tmp_path, monkeypatch, 501)


def promised(long: Long, songs: list[str], came: list[str], what: str) -> bool:
    """``songs``, with what came at their end. Nobody can tell a repeat that somebody adds to a
    half filled playlist from one that is still missing there, so it may count as that one."""

    now = long.world.songs
    return now == [*songs, *came] or (what == "adds again" and now == songs)


def finish(long: Long, came: list[str], choice: str, what: str) -> Any:
    """Make the choice. What somebody else did meanwhile is never lost and never overwritten
    without a word: then only the way back is open."""

    before = long.world.songs
    result = long.choose(choice)
    if choice == "continue":
        if result.status == "applied":
            assert promised(long, long.wanted, came, what), (what, result)
            return result
        assert what != "nobody" and result.status == "refused", (what, result)
        assert long.world.songs == before and "put_back" in result.choices, result
        assert "song" in result.message, result
        result = long.choose("put_back")
    assert result.status == "undone", (what, result)
    assert promised(long, long.old, came, what), (what, result)
    return result


@pytest.mark.parametrize("how", STOPS)
@pytest.mark.parametrize("part", PARTS)
def test_a_new_order_that_stops_in_a_part_goes_on_or_back(
    long: Long, part: str, how: Fault
) -> None:
    for what in MEANWHILE:
        for choice in ("continue", "put_back"):
            plan = long.begin()
            long.stop_at(part, how, long.wanted)
            stopped = long.run(partial(long.apply, plan), how)
            assert whole(long.plex, long.old), (what, choice)
            long.start_anew()
            change = long.world.writer().change(long.change)
            assert change is not None and choice in change.choices, change
            came = somebody(long.plex, long.world.key, what)
            result = finish(long, came, choice, what)
            long.tidy(stopped, result)
            if result.status == "applied":
                undone = long.choose("undo")
                assert undone.status == "undone" and long.world.songs[: long.size] == long.old
                long.tidy(stopped, result, undone)


@pytest.mark.parametrize("how", STOPS)
@pytest.mark.parametrize("part", PARTS)
def test_an_undo_that_stops_in_a_part_ends_in_the_old_order(
    long: Long, part: str, how: Fault
) -> None:
    for what in MEANWHILE:
        plan = long.begin()
        assert long.apply(plan).status == "applied" and long.world.songs == long.wanted
        long.stop_at(part, how, long.old)
        stopped = long.run(
            lambda: long.world.writer().settle(long.change, "undo", PlaylistControls()), how
        )
        assert whole(long.plex, long.old), what
        long.start_anew()
        change = long.world.writer().change(long.change)
        assert change is not None and "put_back" in change.choices, change
        came = somebody(long.plex, long.world.key, what)
        result = long.choose("put_back")
        assert result.status == "undone", (what, result)
        assert promised(long, long.old, came, what), (what, result)
        long.tidy(stopped, result)


@pytest.mark.parametrize("part", PARTS)
def test_cancel_during_the_parts_never_leaves_half_a_playlist(long: Long, part: str) -> None:
    """Once the first command is sent, Cancel waits for the end of this playlist."""

    plan = long.begin()
    pages = len(list(song_pages(long.wanted)))
    long.plex.watch(long.world.key, ("PUT", "/items"), None)
    pressed = PlaylistControls(is_cancelled=lambda: long.plex.seen >= number_of(part, pages))
    result = long.apply(plan, pressed)
    assert result.status == "applied" and long.world.songs == long.wanted
    long.tidy(result)

    # Before the first command it stops the change, and nothing was sent.
    plan = long.begin()
    start = len(long.plex.requests)
    stopped = long.apply(plan, PlaylistControls(begin_write=lambda _what: False))
    assert stopped.status == "stopped" and long.world.songs == long.old
    assert not long.plex.writes_since(start)


# ---- repeats that are taken out one by one ------------------------------------------------------
@dataclass
class Repeats:
    """A long playlist with repeats, the tool that takes them out, and a new start."""

    folder: Path
    patch: pytest.MonkeyPatch
    size: int
    plex: PartsPlex = field(default_factory=PartsPlex)
    service: Any = None
    key: str = ""
    old: list[tuple[int, str]] = field(default_factory=list)

    def open(self) -> None:
        settings = SimpleNamespace(
            plex_playlist_repeat_keep="first", plex_playlist_repeat_write_enabled=True
        )
        self.service = AutomationService.open(AppPaths.from_base(self.folder))
        self.patch.setattr(self.service, "_settings", lambda: settings)
        self.patch.setattr(
            self.service, "_configured_plex", lambda: (settings, self.plex.client(), None)
        )

    def start_anew(self) -> None:
        self.service.close()
        self.plex.arm()
        self.plex.watch("", ("DELETE", ""), None)
        self.open()
        recover_media_transactions(self.service.session_factory)

    @property
    def tool(self) -> PlexPlaylistRepeats:
        return PlexPlaylistRepeats(self.service)

    @property
    def rows(self) -> list[tuple[int, str]]:
        return self.plex.lists[self.key].rows

    @property
    def songs(self) -> list[str]:
        return self.plex.lists[self.key].songs

    def fresh(self, places: Sequence[int]) -> None:
        """A playlist whose first song stands again at these places."""

        songs = [str(100_000 + place) for place in range(self.size)]
        for place in places:
            songs[place] = songs[0]
        self.key = self.plex.add("Evening Drive", songs)
        self.old = list(self.rows)

    def prove(self) -> None:
        """The check on a small playlist that BeatNeat asks for first. Each time on another
        server, because a stopped removal holds up the next one on its own."""

        self.plex.machine += "x"
        asked = self.tool.verify_preview(self.key)
        done = self.tool.verify_execute(self.key, asked["confirmation_id"])
        assert done["status"] == "verified", done

    def confirm(self) -> str:
        shown = self.tool.preview(self.key)
        assert shown["removal_available"], shown["reason"]
        return str(self.tool.prepare(self.key, shown["plan_id"])["confirmation_id"])


REPEAT_PLACES = (3, 4, 250, 251, 500)
KEPT = len(REPEAT_PLACES)


@pytest.fixture
def repeats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Repeats]:
    made = Repeats(tmp_path, monkeypatch, 501)
    made.open()
    try:
        yield made
    finally:
        made.service.close()


def _undo(repeats: Repeats, change: str) -> str:
    """Undo; "" when it is done, otherwise what BeatNeat says."""

    try:
        result = repeats.tool.undo(change)
    except (ValueError, PlexIntegrationError) as exc:
        return str(exc)
    assert result["status"] == "undone", result
    return ""


@pytest.mark.parametrize("how", (*STOPS, "cancel"))
@pytest.mark.parametrize("part", PARTS)
def test_repeats_that_stop_in_a_part_come_back_in_their_places(
    repeats: Repeats, part: str, how: str
) -> None:
    for what in MEANWHILE:
        repeats.fresh(REPEAT_PLACES)
        repeats.prove()
        token, number = repeats.confirm(), number_of(part, KEPT)
        change = token.partition(".")[0]
        done: list[int] = []
        if how == "cancel":
            result = repeats.tool.execute(
                repeats.key,
                token,
                progress=lambda at, _of, _note, seen=done: seen.append(at),
                is_cancelled=lambda seen=done, last=number: seen[-1:] == [last],
            )
            assert result["removed_count"] == number, result
            assert result["status"] == ("removed" if number == KEPT else "stopped")
        else:
            repeats.plex.watch(repeats.key, ("DELETE", ""), (number, how))  # type: ignore[arg-type]
            if how == "lost":
                # The answer is lost, but the playlist shows that Plex did it.
                assert repeats.tool.execute(repeats.key, token)["status"] == "removed"
            else:
                with pytest.raises(Crash):
                    repeats.tool.execute(repeats.key, token)
        repeats.start_anew()
        left = list(repeats.rows)
        came = somebody(repeats.plex, repeats.key, what)
        now = list(repeats.rows)
        said = _undo(repeats, change)
        if what == "nobody":
            assert not said and repeats.songs == [song for _entry, song in repeats.old], said
            kept = set(left)
            assert [row for row in repeats.rows if row in kept] == left
        else:
            # Somebody else's order is never overwritten, and BeatNeat says so.
            assert "changed" in said and repeats.rows == now, (what, said, came)
            with suppress(ValueError):
                repeats.tool.undo(change)
            assert repeats.rows == now


@pytest.mark.parametrize("how", STOPS)
@pytest.mark.parametrize("command", (("PUT", "/items"), ("PUT", "/move")))
@pytest.mark.parametrize("part", PARTS)
def test_an_undo_of_repeats_that_stops_in_a_part_goes_on_or_asks(
    repeats: Repeats, part: str, command: tuple[str, str], how: Fault
) -> None:

    repeats.fresh(REPEAT_PLACES)
    repeats.prove()
    songs = [song for _entry, song in repeats.old]
    token = repeats.confirm()
    change = token.partition(".")[0]
    assert repeats.tool.execute(repeats.key, token)["status"] == "removed"
    # The last repeat stands at the end, so it needs no move.
    of = KEPT if command[1] == "/items" else KEPT - 1
    repeats.plex.watch(repeats.key, command, (number_of(part, of), how))
    with suppress(Crash):
        said = _undo(repeats, change)
        assert said or command[1] == "/move"
        if not said:
            assert repeats.songs == songs
            return
    repeats.start_anew()
    said = _undo(repeats, change)
    if said:
        # An Add without an answer proves nothing, so a person chooses.
        assert command[1] == "/items", said
        settle = PlaylistSettlements(repeats.service)
        operations = PlexPlaylistOperations(repeats.service)
        (row,) = settle.rows()
        assert row["choices"] == ["restore", "leave"], row
        shown = settle.choose(operations, row["carry_id"], "restore", None)
        settle.choose(operations, row["carry_id"], "restore", shown["confirmation_id"])
    assert repeats.songs == songs


def _stopped(repeats: Repeats, after: int) -> tuple[str, dict[str, Any]]:
    """A removal that a person cancels after so many repeats."""

    repeats.fresh([i for i in REPEAT_PLACES if i < repeats.size])
    repeats.prove()
    token = repeats.confirm()
    done: list[int] = []
    result = repeats.tool.execute(
        repeats.key,
        token,
        progress=lambda at, _of, _note: done.append(at),
        is_cancelled=lambda: done[-1:] == [after],
    )
    assert (result["status"], result["removed_count"]) == ("stopped", after), result
    return token.partition(".")[0], result


@pytest.mark.parametrize("after", [0, 2])
@pytest.mark.parametrize("choice", ["restore", "leave"])
def test_stopped_removal_waits_for_an_explicit_choice(
    repeats: Repeats, after: int, choice: str
) -> None:
    from beatneat.ui.messages_tools_plex import PLAYLIST_CARRY_INTERRUPTED

    if not after:
        repeats.size = 20  # a STARTED receipt without backup pages
    change, stopped = _stopped(repeats, after)
    repeats.start_anew()
    ops = PlexPlaylistOperations(repeats.service, PlaylistSettlements(repeats.service))
    now = list(repeats.rows)
    head = repeats.tool._repository().journal.entry(change)
    assert head and head.state == ("EDIT_STEP" if after else "STARTED")
    (row,) = ops.recovery_rows()
    assert row["choices"] == ["restore", "leave"] and not row["unconfirmed_add"]
    position = 252 if after else 1
    assert row["name"] == "Evening Drive" and row["position"] == position
    reason = PLAYLIST_CARRY_INTERRUPTED.text.format(name=row["name"], position=position)
    preview = repeats.tool.preview(repeats.key)
    assert preview["reason"] == reason
    assert not preview["removal_available"] and preview["plan_id"] is None
    assert "Preview again to continue" not in stopped["reason"]
    with pytest.raises(ValueError):
        repeats.tool.prepare(repeats.key, "0" * 64)
    assert repeats.tool._repository().journal.entry(change) == head
    assert repeats.rows == now
    args = {"carry_ids": [change], "settle": choice}
    plan = ops.preview_run(**args)
    assert repeats.rows == now
    ops.execute_run(**args, confirmation_id=plan["confirmation_id"])
    if choice == "restore":
        assert repeats.songs == [song for _, song in repeats.old]
        assert repeats.tool.preview(repeats.key)["remove_count"] == len(repeats.old) - len(
            set(repeats.songs)
        )
    else:
        assert repeats.rows == now
        count = len(now) - len(set(repeats.songs))
        assert repeats.tool.preview(repeats.key)["remove_count"] == count
        result = repeats.tool.execute(repeats.key, repeats.confirm())
        assert result["status"] == "removed" and result["removed_count"] == count
        assert repeats.tool.undo(result["change_id"])["restored_count"] == count
        assert repeats.songs == [song for _, song in now]


def test_window_names_the_stopped_removal_in_the_arrangement_preview(repeats: Repeats) -> None:
    from beatneat.application.playlist_contract import PlaylistRef
    from beatneat.automation.plex_playlist_arrange import PlexPlaylistWriter
    from beatneat.ui.messages_tools_plex import PLAYLIST_CARRY_INTERRUPTED
    from beatneat.ui.playlist_arrange_model import notice_text

    _stopped(repeats, 2)
    writer = PlexPlaylistWriter(repeats.service.session_factory, repeats.service._configured_plex)
    before = tuple((str(entry), song) for entry, song in repeats.rows)
    after = tuple(entry for entry, _ in reversed(before))
    plan = writer.plan(
        ArrangeOrder(
            "1" * 32, PlaylistRef("plex", repeats.key), "Evening Drive", "digest", before, after
        )
    )
    assert plan.blocked
    assert notice_text(plan.blocked.document()) == PLAYLIST_CARRY_INTERRUPTED.text.format(
        name="Evening Drive", position=252
    )


def _other_process_restore(folder: Path, change: str, confirmation: str) -> None:
    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    service = AutomationService.open(AppPaths.from_base(folder))
    try:
        ops = PlexPlaylistOperations(service, PlaylistSettlements(service))
        with pytest.raises(WriterLeaseUnavailableError):
            ops.execute_run(carry_ids=[change], settle="restore", confirmation_id=confirmation)
    finally:
        service.close()


def test_running_removal_cannot_be_settled_in_either_process(repeats: Repeats) -> None:
    from multiprocessing import get_context

    repeats.fresh(REPEAT_PLACES)
    repeats.prove()
    token = repeats.confirm()
    change = token.partition(".")[0]
    waiting, resume, trying = Event(), Event(), Event()
    ops = PlexPlaylistOperations(repeats.service, PlaylistSettlements(repeats.service))

    def pause(at: int, _total: int, _message: str) -> None:
        if at == 1:
            waiting.set()
            assert resume.wait(40)

    def restore(confirmation: str) -> None:
        trying.set()
        ops.execute_run(carry_ids=[change], settle="restore", confirmation_id=confirmation)

    with ThreadPoolExecutor(max_workers=2) as pool:
        removal = pool.submit(repeats.tool.execute, repeats.key, token, progress=pause)
        try:
            assert waiting.wait(10)
            (row,) = ops.recovery_rows()
            assert "restore" in row["choices"] and row["carry_id"] == change
            plan = ops.preview_run(carry_ids=[change], settle="restore")
            confirmation = plan["confirmation_id"]
            other = get_context("spawn").Process(
                target=_other_process_restore, args=(repeats.folder, change, confirmation)
            )
            other.start()
            try:
                other.join(25)
                assert other.exitcode == 0
            finally:
                if other.is_alive():
                    other.terminate()
                    other.join()
                other.close()
            attempted = pool.submit(restore, confirmation)
            assert trying.wait(5)
            with pytest.raises(TimeoutError):
                attempted.result(timeout=0.2)
            assert repeats.rows == repeats.old[:-1]
        finally:
            resume.set()
        assert removal.result(timeout=10)["status"] == "removed"
        with pytest.raises(ValueError):
            attempted.result(timeout=5)
    assert repeats.rows == [r for i, r in enumerate(repeats.old) if i not in REPEAT_PLACES]
    assert not ops.recovery_rows()


@pytest.mark.parametrize("what", ("adds", "removes", "moves"))
def test_a_stopped_removal_that_somebody_else_crossed_can_be_closed(
    repeats: Repeats, what: str
) -> None:
    """Undo rightly refuses then. A person must still be able to choose what becomes of it, and
    the other playlists of this Plex server must not wait for it for good."""

    change, _result = _stopped(repeats, 2)
    repeats.start_anew()
    somebody(repeats.plex, repeats.key, what)
    now = list(repeats.rows)
    assert "changed" in _undo(repeats, change) and repeats.rows == now
    choices = [row["choices"] for row in PlaylistSettlements(repeats.service).rows()]
    repeats.fresh(REPEAT_PLACES)
    try:
        other = repeats.tool.execute(repeats.key, repeats.confirm())["status"]
    except ValueError as exc:
        other = str(exc)
    assert choices or other == "removed", other


@pytest.mark.parametrize("choice", ["restore", "leave"])
def test_a_crossed_removal_needs_a_fresh_choice(repeats: Repeats, choice: str) -> None:

    change, _ = _stopped(repeats, 2)
    somebody(repeats.plex, repeats.key, "moves")
    now = list(repeats.rows)
    assert not repeats.tool.preview(repeats.key)["removal_available"]
    settle = PlaylistSettlements(repeats.service)
    operations = PlexPlaylistOperations(repeats.service)
    (row,) = settle.rows()
    assert row["choices"] == ["restore", "leave"]
    token = settle.choose(operations, change, choice, None)["confirmation_id"]
    with pytest.raises(ValueError):
        settle.choose(operations, change, choice, "wrong")
    assert repeats.rows == now
    settle.choose(operations, change, choice, token)
    if choice == "restore":
        assert repeats.songs == [song for _, song in repeats.old]
        restore = settle.choose(operations, change, "undo", None)
        settle.choose(operations, change, "undo", restore["confirmation_id"])
        assert repeats.songs == [song for _, song in now]
    else:
        assert repeats.rows == now
    repeats.fresh(REPEAT_PLACES)
    assert repeats.tool.execute(repeats.key, repeats.confirm())["status"] == "removed"


def test_a_repeat_taken_out_by_hand_ends_undo_before_its_first_command(repeats: Repeats) -> None:
    """The safety review feared an Undo that starts there and can then never go on (L3)."""

    change, _result = _stopped(repeats, 2)
    first = repeats.old[0][1]
    by_hand = [place for place, row in enumerate(repeats.rows) if row[1] == first][-1]
    del repeats.rows[by_hand]
    now, start = list(repeats.rows), len(repeats.plex.requests)
    assert "changed" in _undo(repeats, change)
    assert repeats.rows == now and not repeats.plex.writes_since(start)


__all__ = [
    "MEANWHILE",
    "NEW",
    "Long",
    "PartsPlex",
    "Repeats",
    "long_list",
    "new_long",
    "number_of",
    "shuffled",
    "somebody",
    "whole",
]
