"""Preview one ordered set of paths. Only the reviewed addition or its Undo can write."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from time import time
from typing import Final, Protocol

from beatneat.application.media_server_settings import absolute_media_server_path
from beatneat.application.playlist_contract import PlaylistControls
from beatneat.db.engine import SessionFactory
from beatneat.db.inbox_repository import InboxRepository
from beatneat.db.m3u_previews import SavedArrangements
from beatneat.db.playlist_additions import Additions, Document, Entries, digest
from beatneat.ui import messages_playlist_additions as words

# The programs that answer over the network. The others are folders with files.
_SERVERS: Final = frozenset({"plex", "jellyfin", "emby", "jriver"})

# For how many seconds a program can still do what it did not answer, as for a new order in Plex.
LATE: Final = 30 * 60


@dataclass(frozen=True)
class Target:
    key: str
    name: str
    count: int | None
    smart: bool = False
    ours: bool = True
    identity: str = ""
    busy: bool = False
    # A copy that BeatNeat makes anew every night.
    kept: bool = False

    def row(self) -> Document:
        return dict(
            playlist_id=self.key,
            name=self.name,
            count=self.count,
            available=self.ours and not self.smart and not self.busy and not self.kept,
            reason=words.ADD_WAIT()
            if self.busy
            else words.ADD_KEPT()
            if self.kept
            else words.ADD_SMART()
            if self.smart
            else ""
            if self.ours
            else words.ADD_OTHER(),
        )


class Program(Protocol):
    scope: str

    def playlists(self) -> list[Target]: ...
    def resolve(self, paths: list[str]) -> dict[str, str]: ...
    def read(self, key: str) -> Entries: ...
    def create(self, name: str) -> str: ...
    def append(self, key: str, items: list[str]) -> None: ...
    def remove(self, key: str, entries: Entries) -> None: ...


_CREATED: ContextVar[Callable[[str, str], None] | None] = ContextVar(
    "playlist_created", default=None
)


@contextmanager
def remember_created(callback: Callable[[str, str], None]) -> Iterator[None]:
    """Save the server's returned ID before even the first read of an empty list."""
    token = _CREATED.set(callback)
    try:
        yield
    finally:
        _CREATED.reset(token)


@dataclass
class InboxUndo:
    """Reuse the reading and exact proposed removals only within this Inbox preview."""

    program: Program | None = None
    plan: Document | None = None
    stays: frozenset[str] = frozenset()  # Songs that nobody changed, and that stay all the same.


_INBOX_UNDO: ContextVar[InboxUndo | None] = ContextVar("inbox_undo", default=None)


@contextmanager
def inbox_undo(stays: Iterable[str] = ()) -> Iterator[InboxUndo]:
    reading = InboxUndo(stays=frozenset(stays))
    token = _INBOX_UNDO.set(reading)
    try:
        yield reading
    finally:
        _INBOX_UNDO.reset(token)


class RecordedRemoval:
    """A program that needs the original journal entries before it can remove anything."""

    def authorize_removal(self, key: str, entries: Entries) -> None:
        raise NotImplementedError


class Blocked(Exception):
    def __init__(self, status: str, message: str = "") -> None:
        self.answer = dict(status=status, message=message) if message else dict(status=status)


class Interrupted(Exception):
    """The program answered, and somebody else changes the playlist too. Send nothing more, and look
    which songs arrived."""


def changed() -> Blocked:
    return Blocked("changed", words.ADD_CHANGED())


def added_paths(plan: Document) -> list[str]:
    """The songs that an addition sends, one for each of its ``items``."""

    stay = {*plan["already"], *plan["unknown"]}
    return [path for path in dict.fromkeys(plan["request"]["paths"]) if path not in stay]


def arrived(items: list[str], after: Entries) -> Entries:
    """The entries of an addition: what follows the old end of the playlist, as long as it is one of
    the songs sent, in their order. A program can leave out a song that it no longer has."""

    places = {item: n for n, item in enumerate(items)}
    own: Entries = []
    last = -1
    for entry, item in after:
        place = places.get(item, -1)
        if place <= last:
            break
        own.append((entry, item))
        last = place
    return own


def _ends(order: list[int]) -> list[int]:
    """For each place, how long the longest rising part is that ends there."""

    best: list[int] = []
    ends = []
    for value in order:
        at = bisect_left(best, value)
        best[at : at + 1] = [value]
        ends.append(at + 1)
    return ends


def moved(saved: list[str], now: list[str]) -> set[str]:
    """The entries that somebody may have moved in the playlist. Entries that went away and new
    ones between the others move nothing. When two changed places, nobody can say which of them was
    moved: then it is both."""

    places = {entry: n for n, entry in enumerate(saved)}
    kept = [entry for entry in now if entry in places]
    order = [places[entry] for entry in kept]
    before = _ends(order)
    after = _ends([-place for place in reversed(order)])[::-1]
    whole = max(before, default=0)
    # The parts that stand in some longest row, and those that no other could stand for.
    row = [a for a, b in zip(before, after, strict=True) if a + b == whole + 1]
    alone = {place for place, count in Counter(row).items() if count == 1}
    return {
        entry
        for entry, a, b in zip(kept, before, after, strict=True)
        if a + b != whole + 1 or a not in alone
    }


def read(program: Program, key: str) -> Entries:
    rows = program.read(key)
    if len({entry for entry, _ in rows}) != len(rows) or any(
        not entry or not item for entry, item in rows
    ):
        raise changed()
    return rows


def _target(program: Program, key: str, *, foreign: str = "blocked") -> Target:
    """``foreign``: the answer for a playlist that is no longer BeatNeat's to change."""

    found = [p for p in program.playlists() if p.key == key]
    if len(found) != 1:
        raise changed()
    target = found[0]
    if target.smart or not target.ours or target.busy:
        raise Blocked("blocked" if target.busy else foreign, target.row()["reason"])
    return target


def _pairs(plan: Document) -> Entries:
    return [(e, i) for e, i in plan["before"]]


def _snapshot(entries: Entries) -> list[list[str]]:
    return [[entry, item] for entry, item in entries]


class PlaylistAdditions:
    def __init__(
        self,
        factory: SessionFactory,
        connect: Callable[[Document], Program],
        controls: PlaylistControls,
    ) -> None:
        self.history = Additions(factory)
        self.connect = connect
        self.controls = controls
        self.factory = factory

    def _saved(self, undo: bool) -> SavedArrangements:
        return SavedArrangements(self.factory, "undo_add_songs" if undo else "add_songs")

    def _plan(self, program: Program, request: Document) -> Document:
        key = request.get("playlist_id", "")
        if key:
            target = _target(program, key)
            if target.kept:
                raise Blocked("blocked", target.row()["reason"])
            name = target.name
            before = read(program, key)
            identity = target.identity
            if request["program"] == "jriver":
                # A stopped Undo of JRiver leaves the playlist short. A song added now would keep
                # its old songs from ever coming back.
                for addition in self.history.cut_off(key):
                    whole = _pairs(self.history.load(addition))
                    if len(before) < len(whole) and before == whole[: len(before)]:
                        raise Blocked("blocked", words.ADD_UNDO_SHORT())
        else:
            name = request["name"]
            if request["program"] == "jriver" or any(
                row.name.casefold() == name.casefold() for row in program.playlists()
            ):
                raise Blocked("blocked", words.ADD_CHOOSE())
            identity, before = "", []
        self._unanswered(program, request, key, name)
        paths = list(dict.fromkeys(request["paths"]))
        # A file name with a line break, for example, is in no playlist. It stops no other song.
        mapped = program.resolve([p for p in paths if absolute_media_server_path(p) is not None])
        seen = {item for _, item in before}
        items: list[str] = []
        unknown: list[str] = []
        already: list[str] = []
        for path in paths:
            item = mapped.get(path)
            if not item:
                unknown.append(path)
            elif item in seen:
                already.append(path)
            else:
                items.append(item)
                seen.add(item)
        plan = dict(
            request=request,
            key=key,
            name=name,
            scope=program.scope,
            identity=identity,
            before=_snapshot(before),
            items=items,
            already=already,
            unknown=unknown,
        )
        if items and isinstance(program, FileWriter):
            program.prepare(plan)
        return plan

    def _unanswered(self, program: Program, request: Document, key: str, name: str) -> list[str]:
        """Changes of this playlist without a result. The program can still carry out a recent one,
        and a song sent again would then be there twice, so a new addition waits."""
        if isinstance(program, FileWriter):
            return []  # A file changes at once or not at all, and its writer looks itself.
        old = []
        for operation, began in self.history.unanswered(request["program"]):
            plan = self.history.load(operation)
            own = (self.history.target(operation) or (plan["key"], ""))[0]
            same = own == key if own or key else plan["name"].casefold() == name.casefold()
            if not same or plan["scope"] != program.scope:
                continue
            if abs(time() - began) < LATE:
                raise Blocked("blocked", words.ADD_WAIT())
            old.append(operation)
        return old

    def _kept_songs(self, addition: str, original: Document) -> set[str]:
        """A shared addition must not take the playlist line of a song left behind."""
        from beatneat.application.metadata_mutation import capture_source_identity

        paths = added_paths(original)
        with self.factory() as session:
            receipts = InboxRepository(session).playlist_receipts(addition, paths)
        reading = _INBOX_UNDO.get()
        stays = reading.stays if reading else frozenset[str]()
        kept = set()
        for path in paths:
            expected = "" if path in stays else receipts.get(path)
            if not expected:
                kept.add(path)
                continue
            try:
                if expected != capture_source_identity(Path(path)).sha256_hex:
                    kept.add(path)
            except (OSError, ValueError, RuntimeError):
                kept.add(path)
        return kept

    def _undo(self, addition: str, settle: bool = False) -> tuple[Program, Document, bool]:
        """The plan of an Undo, and whether an earlier one stopped before its end. ``settle``: write
        down what became of that one. Only who holds writing can: it can run in another program."""
        added = self.history.added(addition)
        if not added:
            raise changed()
        undos = self.history.undos(addition)
        if any(outcome == "undone" for _operation, _began, outcome in undos):
            raise Blocked("undone", words.ADD_UNDONE())
        key, entries = added
        original = self.history.load(addition)
        request = original["request"]
        program = self.connect(request)
        if isinstance(program, FileWriter):
            program.inbox_undo = _INBOX_UNDO.get() is not None
        if isinstance(program, FileWriter) and program.taken_back(addition):
            raise Blocked("undone", words.ADD_UNDONE())
        if program.scope != original["scope"] or not any(
            row.key == key and row.name == original["name"] for row in program.playlists()
        ):
            raise Blocked("changed", words.ADD_UNDO_GONE())
        target = _target(program, key, foreign="changed" if _INBOX_UNDO.get() else "blocked")
        if (
            not isinstance(program, FileWriter)
            and self.history.target(addition) != (key, target.identity)
        ) or arrived(original["items"], entries) != entries:
            raise changed()
        stopped = [(operation, began) for operation, began, outcome in undos if outcome is None]
        for operation, began in stopped:
            # JRiver clears the playlist and fills it again. What it did not answer it can still do.
            late = request["program"] == "jriver" and self.history.target(operation) is not None
            if late and abs(time() - began) < LATE:
                raise Blocked("pending", words.ADD_UNDO_LATE())
            if settle:
                end = self.settle(operation, self.history.load(operation), program, key)
                if end["status"] == "undone":
                    raise Blocked("undone", words.ADD_UNDONE())
        before = read(program, key)
        now = dict(before)
        kept = self._kept_songs(addition, original) if _INBOX_UNDO.get() else set()
        if _INBOX_UNDO.get() and (
            kept or not isinstance(program, FileWriter) or not program.original(addition)
        ):
            if isinstance(program, RecordedRemoval):
                program.authorize_removal(key, entries)
            if target.kept:
                raise changed()
            paths = dict(zip(original["items"], added_paths(original), strict=True))
            positional = isinstance(program, FileWriter) or request["program"] == "jriver"
            counts = Counter(item for _, item in before)
            places = {item: entry for entry, item in before}
            remove: list[str] = []
            uncertain = []
            gone = []
            for entry, item in entries:
                if paths[item] in kept:
                    uncertain.append(paths[item])
                elif positional and counts[item] == 1:
                    remove.append(places[item])
                elif not positional and now.get(entry) == item:
                    remove.append(entry)
                elif counts[item]:
                    uncertain.append(paths[item])
                else:
                    gone.append(paths[item])
            plan = dict(
                request=request,
                key=key,
                name=target.name,
                scope=program.scope,
                identity=target.identity,
                before=_snapshot(before),
                remove=remove,
                restore=[],
                undo_of=addition,
                taken=len(remove),
                moved=uncertain,
                gone=gone,
                inbox=True,
            )
            if (reading := _INBOX_UNDO.get()) and reading.stays:
                plan["stays"] = sorted(reading.stays)
            if isinstance(program, FileWriter) and remove:
                program.prepare(plan)
            return program, plan, False
        if any(e in now and now[e] != i for e, i in entries):
            raise changed()
        previous = _pairs(original)
        restore: list[str] = []
        if request["program"] == "jriver" and before != previous + entries:
            if (
                before != previous[: len(before)]
                or len(before) >= len(previous)
                or not (stopped or self.history.short_undo(addition, len(before)))
            ):
                raise Blocked("changed", words.ADD_UNDO_CHANGED())
            # A separate confirmation can complete a cut-off rebuild. Only append the
            # missing suffix, never clear again or interpret an arbitrary edit as a stop.
            restore = [v for _, v in previous[len(before) :]]
        elif isinstance(program, FileWriter) and before != previous + entries:
            raise Blocked("changed", words.ADD_UNDO_CHANGED())
        if isinstance(program, RecordedRemoval):
            program.authorize_removal(key, entries)
        # What somebody moved in the playlist or took out of it stays as it is.
        elsewhere = moved([e for e, _ in previous + entries], [e for e, _ in before])
        # A cut-off rebuild took the songs out itself.
        paths = dict(zip(original["items"], added_paths(original), strict=False))
        songs = [] if restore else [(paths[item], entry) for entry, item in entries]
        # And an Undo that stopped before its end took some of them out.
        out = {e for undo, *_ in undos for e in self.history.load(undo)["remove"] if e not in now}
        remove = [e for e, _ in entries if e in now and e not in elsewhere]
        plan = dict(
            request=request,
            key=key,
            name=target.name,
            scope=program.scope,
            identity=target.identity,
            before=_snapshot(before),
            remove=remove,
            restore=restore,
            undo_of=addition,
            taken=len(entries) if restore else len(out) + len(remove),
            moved=[path for path, e in songs if e in now and e in elsewhere],
            gone=[path for path, e in songs if e not in now and e not in out],
        )
        if _INBOX_UNDO.get():
            # Even when restoring a whole playlist, recheck every song at confirmation.
            plan["inbox_check"] = True
        if isinstance(program, FileWriter):
            program.prepare(plan)
        return program, plan, bool(stopped)

    def preview(self, request: Document) -> Document:
        undo = "addition_id" in request
        if undo:
            program, plan, stopped = self._undo(request["addition_id"])
            if reading := _INBOX_UNDO.get():
                reading.program = program
                reading.plan = plan
            result = dict(
                remove=len(plan["remove"]),
                restore=len(plan["restore"]),
                addition_id=plan["undo_of"],
                moved_paths=plan["moved"],
                gone_paths=plan["gone"],
            )
            # With an Undo that stopped, this one brings it to its end.
            if not (plan["remove"] or plan["restore"] or stopped):
                return dict(
                    result,
                    status="unchanged",
                    playlist_id=plan["key"],
                    name=plan["name"],
                    message=words.ADD_NONE_LEFT(),
                )
        else:
            program = self.connect(request)
            if not request.get("playlist_id") and not request.get("name"):
                return dict(status="listed", playlists=[p.row() for p in program.playlists()])
            plan = self._plan(program, request)
            result = dict(
                new=len(plan["items"]),
                already=len(plan["already"]),
                unknown=len(plan["unknown"]),
                unknown_paths=plan["unknown"],
            )
            if not plan["items"]:
                return dict(result, status="unchanged")
        key = digest(dict(scope=program.scope, target=plan["key"] or plan["name"], undo=undo))
        confirmation = self._saved(undo).issue(key, lambda operation: dict(plan=plan))
        return dict(
            result,
            status="ready",
            playlist_id=plan["key"],
            name=plan["name"],
            addition_id=plan.get("undo_of", confirmation[:32]),
            confirmation_id=confirmation,
        )

    def execute(self, confirmation: str, undo: bool, check: Callable[[], None]) -> Document:
        saved = self._saved(undo)
        expected = saved.get(confirmation)["plan"]
        operation = confirmation[:32]
        try:
            if undo:
                check()
                check_songs = expected.get("inbox") or expected.get("inbox_check")
                with inbox_undo(expected.get("stays", ())) if check_songs else nullcontext():
                    program, plan, _stopped = self._undo(expected["undo_of"], settle=True)
            else:
                program = self.connect(expected["request"])
                check()
                for old in self._unanswered(
                    program, expected["request"], expected["key"], expected["name"]
                ):
                    # As the next start would, before another change makes the result unreadable.
                    with suppress(Exception):
                        self.settle(old, self.history.load(old), program, expected["key"])
                plan = self._plan(program, expected["request"])
        except Blocked as error:
            if error.answer["status"] == "blocked":
                raise changed() from None
            raise
        if plan != expected:
            raise changed()
        if self.controls.is_cancelled() or not self.controls.begin_write(words.ADD_WRITE()):
            return dict(status="stopped")
        check()
        self.history.begin(operation, plan, saved.claim(confirmation))
        key = plan["key"]
        try:
            check()
            if isinstance(program, FileWriter):
                key = program.publish(plan, operation)
            else:
                if not key:
                    key = program.create(plan["name"])
                    if key and (created := _CREATED.get()):
                        created(operation, key)
                target = _target(program, key)
                if (
                    not key
                    or target.name != plan["name"]
                    or (plan["key"] and target.identity != plan["identity"])
                    or read(program, key) != _pairs(plan)
                ):
                    self.history.finish(operation, key, "changed", [])
                    raise changed()
                self.history.bind(operation, key, target.identity)
                ours = set(plan["remove"]) if undo else set()
                work: Entries = [pair for pair in _pairs(plan) if pair[0] in ours]
                new = plan["restore"] if undo else plan["items"]
                # Renew the writer before each outgoing page, including single Plex removals.
                name = plan["request"]["program"]
                step = (
                    10000
                    if name == "jriver"
                    else 20
                    if name in {"emby", "jellyfin"}
                    else 1
                    if undo
                    else 250
                )
                total = len(work or new)
                for start in range(0, total, step):
                    check()
                    self.controls.position(start, total, words.ADD_WRITE())
                    if work:
                        program.remove(key, work[start : start + step])
                        continue
                    try:
                        program.append(key, new[start : start + step])
                    except Interrupted:
                        break
            check()
            return self.settle(operation, plan, program, key)
        except Blocked:
            raise
        except Exception:
            return dict(
                status="pending",
                message=words.ADD_WAIT()
                if not undo
                else words.ADD_UNDO_LATE()
                if plan["request"]["program"] == "jriver" and self.history.target(operation)
                else words.ADD_UNDO_OPEN(),
                addition_id=plan.get("undo_of", operation),
                playlist_id=key,
            )

    def settle(self, operation: str, plan: Document, program: Program, key: str) -> Document:
        if program.scope != plan["scope"]:
            raise changed()
        undo = "undo_of" in plan
        before = _pairs(plan)
        entries: Entries = []
        current: Entries = []
        if isinstance(program, FileWriter):
            key, outcome = program.outcome(plan, operation)
            if outcome == "added":
                entries = [(str(len(before) + n), v) for n, v in enumerate(plan["items"])]
        else:
            bound = self.history.target(operation)
            if not bound:
                # A stop before binding cannot have sent any songs. Never adopt a namesake.
                self.history.finish(operation, key, "unchanged", [])
                return dict(status="unchanged", addition_id=operation, playlist_id=key)
            key, identity = bound
            target = _target(program, key)
            if target.identity != identity or target.name != plan["name"]:
                raise changed()
            current = read(program, key)
            if undo and plan["request"]["program"] == "jriver":
                if plan.get("inbox"):
                    drop = set(plan["remove"])
                    left = [
                        (str(n), item)
                        for n, item in enumerate(item for e, item in before if e not in drop)
                    ]
                else:
                    left = _pairs(self.history.load(plan["undo_of"]))
                if current == left:
                    outcome = "undone"
                elif len(current) < len(left) and current == left[: len(current)]:
                    outcome = "short"
                else:
                    outcome = "changed"
            elif current == before:
                outcome = "unchanged"
            elif undo:
                remove = set(plan["remove"])
                left = [pair for pair in before if pair[0] not in remove]
                outcome = "undone" if current == left else "changed"
            else:
                # Someone else can have added what follows our songs. Undo leaves that alone.
                if current[: len(before)] == before:
                    entries = arrived(plan["items"], current[len(before) :])
                outcome = "added" if entries else "changed"
        self.history.finish(
            operation, key, outcome, entries, short=len(current) if outcome == "short" else None
        )
        result: Document = dict(
            status=outcome,
            addition_id=plan.get("undo_of", operation),
            playlist_id=key,
            added=len(entries),
        )
        if undo:
            taken = plan["taken"] if outcome == "undone" else 0
            result.update(taken_back=taken, moved_paths=plan["moved"], gone_paths=plan["gone"])
        if outcome == "short":
            result.update(status="partial", message=words.ADD_UNDO_SHORT())
        if outcome == "changed":
            result["message"] = words.ADD_CHANGED()
        elif outcome == "added" and len(entries) != len(plan["items"]):
            missing = len(plan["items"]) - len(entries)
            result.update(status="partial", message=words.ADDED_SHORT(n=missing))
        return result

    def recover(self) -> int:
        pending = self.history.pending()
        left = 0
        # No change can be saved until this is done, and a server that is off can take long to
        # say nothing. So each one is asked once.
        silent: set[str] = set()
        for operation in pending:
            name = ""
            try:
                plan = self.history.load(operation)
                name = plan["request"]["program"]
                if name in silent:
                    left += 1
                    continue
                program = self.connect(plan["request"])
                self.settle(operation, plan, program, plan["key"])
            except Exception as error:
                # A missing server or file is no proof of the outcome. Keep the intent.
                left += 1
                # A list that makes no sense (ValueError) is an answer, only about one playlist.
                if name in _SERVERS and not isinstance(error, (Blocked, ValueError)):
                    silent.add(name)
        return len(pending) - left


class FileWriter:
    """One publication through the existing file writer and its Undo."""

    inbox_undo: bool = False

    def original(self, addition: str) -> bool:
        return False

    def prepare(self, plan: Document) -> None:
        raise NotImplementedError

    def publish(self, plan: Document, operation: str) -> str:
        raise NotImplementedError

    def taken_back(self, addition: str) -> bool:
        raise NotImplementedError

    def outcome(self, plan: Document, operation: str) -> tuple[str, str]:
        raise NotImplementedError
