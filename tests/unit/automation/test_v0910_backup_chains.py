"""0.9.10: 500 random chains of changes against a simple model that knows what became of each song.

Every chain has a folder of its own with three songs that have a backup copy: the second one is
another copy of the first, in half of the chains in another encoding. Up to six steps follow.
BeatNeat renames, swaps names, writes tags, repairs, converts, removes a duplicate and deletes a
song. Another program writes tags, puts a new song at an old name or a song of the backup back at
its place, deletes a song, cuts it or fills its second half with zeros.

The model only knows which songs are there, which BeatNeat removed, and which are gone or damaged.
The comparison only knows the files and BeatNeat's records. Every song of the backup must get the
class that is true of it.

``Records`` writes the files and the records as BeatNeat leaves them, for 500 chains in one go.
``BeatNeat`` lets the real operations do the same, for a few chains: they take a while.
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import shutil
import subprocess
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from typing import Any, ClassVar, Final
from uuid import uuid4

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import COMM, ID3, TALB, TCOM, TIT2, TPE1, TPE2, TRCK
from sqlalchemy import text
from sqlalchemy.orm import Session
from tests.unit.automation.test_v0861_repair_on_apply import TRUNCATED, _store_audit

from beatneat.application.library_history import load_history
from beatneat.automation.integrity_operations import IntegrityOperations
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.chromaprint import compress_fingerprint

TOOL = shutil.which("ffmpeg")
CHAINS: Final = 500
STEPS: Final = 6
SEED: Final = 910
ONLY: Final[tuple[int, ...]] = ()  # some chains by number, to look at one that failed
FRAME: Final = 384  # 128 kbps at 48 kHz
# How many of the songs may be called missing although they are there, or were removed in BeatNeat:
# with this seed 9 and 58 of 1,500.
ALARMS: Final = {"sizes": 0.01, "hashes": 0.05}
MISSING: Final = ("unexpected", "not_compared")
OPEN: Final = (*MISSING, "before_first_scan")
REMOVED: Final = "removed_by_app"
# A fingerprint of these made-up sounds has so many items for each frame, about as many as a real
# one for as many seconds. Silence has one of its own.
ITEMS: Final = 12
SILENCE: Final = 627_964_279
TITLES: Final = ("One", "Two", "Three")
# Each step, and how often it is drawn. Those in ``OUTSIDE`` are another program's.
KINDS: Final = {
    "rename": 6,
    "swap": 3,
    "duplicate": 3,
    "repair": 3,
    "convert": 1,
    "edit": 2,
    "delete": 2,
    "edit elsewhere": 2,
    "new song": 4,
    "put back": 4,
    "lose": 4,
    "cut": 3,
    "zeros": 2,
}
OUTSIDE: Final = ("edit elsewhere", "new song", "put back", "lose", "cut", "zeros")


@dataclass(eq=False)
class Song:
    """One file, and what the model knows of it."""

    mark: str  # its composer, which no step changes
    place: Path
    title: str
    had: list[Path]  # its places, from the one where it was put
    sound: int  # the song that it is a copy of has the same number
    backup: Path | None = None
    frames: int = 0
    half_frame: bool = False
    cut: bool = False
    zeros: bool = False  # damaged without a new size
    gone: bool = False
    deleted: bool = False  # by BeatNeat, so it is gone as well
    kept: Song | None = None  # the copy that stands for it since a duplicate removal
    data: bytes = b""
    elsewhere: bool = False  # another program wrote it, or wrote tags into it
    first: bytes = b""  # what the backup copy holds

    @property
    def there(self) -> bool:
        return not self.gone and self.kept is None

    @property
    def now(self) -> Song:
        """The file that stands for it now."""

        return self if self.kept is None else self.kept.now

    def places(self) -> set[Path]:
        """Where BeatNeat had it, or the copy that it kept instead."""

        return {*self.had, *(() if self.kept is None else self.kept.places())}


@dataclass(eq=False)
class Chain:
    folder: Path
    songs: list[Song]
    plan: list[str]
    random: random.Random
    pair: tuple[Song, ...] = ()  # the last two that BeatNeat was asked to compare
    old: list[Path] = field(default_factory=list)  # the names that its songs had before
    story: list[str] = field(default_factory=list)  # for the message of a failure

    def files(self, song: Song) -> list[Song]:
        """The files that a song became: its own, and each new copy of the same sound that was put
        where it was."""

        places = song.places()
        copies = [item for item in self.songs if item.sound == song.sound and item.had[0] in places]
        return list(dict.fromkeys(item.now for item in (song, *copies)))

    def whole(self, song: Song) -> list[Song]:
        """Those that have it from end to end."""

        return [item for item in self.files(song) if item.there and not item.cut]

    def fate(self, song: Song) -> tuple[str, ...]:
        """The classes that are true of a song."""

        if self.whole(song):
            return ("there",)
        files = self.files(song)
        if not any(item.deleted for item in files):
            return MISSING
        # BeatNeat deleted what was left of it. A damaged song was lost before that.
        whole = all(item.deleted and not item.cut for item in files)
        return (REMOVED,) if whole else (REMOVED, *MISSING)

    def unseen(self, song: Song) -> bool:
        """Whether only the contents tell that a song is damaged: its own file has its size. For a
        copy that BeatNeat kept, the date tells it too."""

        places = set(song.had)
        return any(
            item.zeros
            and item.there
            and (item is song or (item.sound == song.sound and item.had[0] in places))
            for item in self.songs
        )

    def tell(self, what: str, song: Song, place: Path | None = None) -> None:
        now = f" -> {place.relative_to(self.folder)}" if place else ""
        self.story.append(f"{what}: {song.mark} {song.place.relative_to(self.folder)}{now}")

    @property
    def there(self) -> list[Song]:
        return [song for song in self.songs if song.there]


class Chains:
    """The chains, the files of their songs and what was done to them."""

    frames: ClassVar[int]  # the length of the shortest song
    voices: ClassVar[bool] = False  # some copies have another encoding

    def __init__(self, service: AutomationService, base: Path, sound: bytes, count: int) -> None:
        self.service, self.sound = service, sound
        self.heard: dict[bytes, int] = {}
        for at in range(len(sound) // FRAME):
            for voice in (0, 1):
                self.heard[_spoken(sound[at * FRAME : (at + 1) * FRAME], voice)] = at
        self.converted: dict[bytes, tuple[bytes, list[int]]] = {}
        self.asked = 0  # how many files the comparison listened to
        self.recovery = base / "recovery"
        self.music, self.backup = base / "Shelf", base / "Backup"
        # No scan reads what the last step did on the second shelf.
        self.shelves = [self.music / "Read", self.music / "Unread"]
        self.count = 0
        self.chains = [self._chain(at) for at in ONLY or range(count)]
        with ThreadPoolExecutor(8) as workers:
            list(workers.map(self._put, [song for chain in self.chains for song in chain.songs]))
        for shelf in self.shelves:
            service.add_root(shelf)
        self.scan()

    def _put(self, song: Song) -> None:
        for place in (song.place, self.backup / song.place.relative_to(self.music)):
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(song.data)

    # The files ---------------------------------------------------------------------------------

    def fingerprint(self, path: str) -> str | None:
        """What a made-up song sounds like, in either encoding."""

        data = Path(path).read_bytes()
        self.asked += 1
        if path.endswith(".flac"):
            sound = _flac_sound(data)
            known = self.converted.get(sound[:64])
            if known is None:
                return None
            whole, items = known
            # The bytes are the same up to where it was cut or filled with zeros.
            pairs = enumerate(zip(sound, whole, strict=False))
            same = next((at for at, (one, other) in pairs if one != other), len(sound))
            left = len(items) * same // len(whole)
            silent = [SILENCE] * (len(items) - left if len(sound) == len(whole) else 0)
            return compress_fingerprint([*items[:left], *silent])
        return compress_fingerprint(self.items(data[_sound_at(data) :]))

    def items(self, sound: bytes) -> list[int]:
        """The fingerprint of an MP3's sound: a part of it for each whole frame."""

        found: list[int] = []
        for start in range(0, len(sound) - FRAME + 1, FRAME):
            at = self.heard.get(sound[start : start + FRAME])
            draw = random.Random(at)
            found += [SILENCE if at is None else draw.getrandbits(32) for _item in range(ITEMS)]
        return found

    def _song(
        self,
        place: Path,
        title: str,
        frames: int,
        *,
        half: bool = False,
        like: Song | None = None,
        voice: int = 0,
    ) -> Song:
        self.count += 1
        # Every sound has its own bytes and, in its chain, its own length.
        number = self.count if like is None else like.sound
        start = number * 11 % (len(self.sound) // FRAME - self.frames - 60) * FRAME
        frames += self.frames
        song = Song(
            f"Mark {self.count:05}", place, title, [place], number, frames=frames, half_frame=half
        )
        tags = ID3()
        for frame, value in (
            (TIT2, title),
            (TPE1, "Nora Pike"),
            (TPE2, place.relative_to(self.music).parts[1]),
            (TALB, "Live"),
            (TCOM, song.mark),
            (TRCK, "7"),
        ):
            tags.add(frame(encoding=3, text=[value]))
        written = io.BytesIO()
        tags.save(written)
        sound = b"".join(
            _spoken(self.sound[at : at + FRAME], voice)
            for at in range(start, start + frames * FRAME, FRAME)
        )
        song.data = song.first = written.getvalue() + (sound[:-150] if half else sound)
        return song

    def _chain(self, at: int) -> Chain:
        folder = self.shelves[at % 2] / f"Band {at:03}"
        own = random.Random(f"{SEED} {at}")
        titles = own.sample(TITLES, 2)
        first = self._song(folder / "Live" / "first take.mp3", titles[0], 0, half=at % 5 == 0)
        songs = [
            first,
            self._song(
                folder / "Copies" / "first take.mp3",
                titles[0],
                0,
                half=at % 5 == 0,
                like=first,
                voice=at // 2 % 2 if self.voices else 0,
            ),
            self._song(folder / "Live" / "second take.mp3", titles[1], 4, half=at % 5 == 1),
        ]
        for song in songs:
            song.backup = song.place
        kinds, weights = list(KINDS), list(KINDS.values())
        plan = own.choices(kinds, weights, k=own.randint(2, STEPS))
        return Chain(folder, songs, plan, own)

    def _find(self, chains: Iterable[Chain]) -> None:
        """Where BeatNeat put the songs of these chains, and which it removed."""

        for chain in chains:
            files = [path for path in chain.folder.glob("*/*") if path.suffix in (".mp3", ".flac")]
            found = {_composer(path, data := path.read_bytes()): (path, data) for path in files}
            for song in chain.there:
                place, data = found.get(song.mark, (None, b""))
                if place is not None and data != song.data:
                    song.data, song.half_frame = data, _half_frame(place, data)
                    chain.tell("BeatNeat wrote", song)
                if place is not None and place != song.place:
                    chain.old.append(song.place)
                    chain.tell("BeatNeat", song, place)
                    song.place = place
                    song.had.append(place)
                elif place is None:
                    chain.old.append(song.place)
                    chain.tell("removed as a duplicate", song)
                    (song.kept,) = (item for item in chain.pair if item is not song)

    def scan(self, shelves: Sequence[Path] | None = None) -> None:
        self.service.scan(roots=list(shelves or self.shelves))

    # Another program ---------------------------------------------------------------------------

    def _titles(self, titles: Sequence[tuple[Song, str]]) -> None:
        with ThreadPoolExecutor(8) as workers:
            list(workers.map(lambda item: self._tags(*item), titles))

    def _tags(self, song: Song, title: str | None) -> None:
        self.count += title is None
        heard = f"heard {self.count}"
        if song.place.suffix == ".flac":
            tags: Any = FLAC(song.place)
            tags["comment" if title is None else "title"] = [title or heard]
            tags.save()
        else:
            file = io.BytesIO(song.place.read_bytes())
            tags = ID3(file)
            comment = COMM(encoding=3, lang="eng", desc="", text=[heard])
            tags.add(comment if title is None else TIT2(encoding=3, text=[title]))
            file.seek(0)
            tags.save(file)
            song.place.write_bytes(file.getvalue())
        song.title = title or song.title
        song.data, song.elsewhere = song.place.read_bytes(), True

    def outside(self, chain: Chain, kind: str) -> None:
        song = chain.random.choice(chain.there) if chain.there else None
        if kind == "new song":
            free = [place for place in chain.old if not place.exists() and place.suffix == ".mp3"]
            place = chain.random.choice(free or [chain.folder / "Live" / "new take.mp3"])
            if not place.exists():
                # Sometimes it is one more copy of a song that is there and whole.
                copies = [song for song in chain.there if not song.cut and not song.half_frame]
                like = chain.random.choice([*copies, None, None])
                frames = 4 + 4 * len(chain.songs) if like is None else like.frames - self.frames
                song = self._song(place, chain.random.choice(TITLES), frames, like=like)
                song.elsewhere = True
                place.write_bytes(song.data)
                chain.songs.append(song)
                chain.tell(kind, song)
        elif kind == "put back":
            # The backup copy of a song that is not there, where it was at first or at last.
            places = [
                (item, place)
                for item in chain.songs
                if item.backup and not item.there
                for place in dict.fromkeys((item.backup, item.place))
                if not place.exists() and place.suffix == ".mp3"
            ]
            if places:
                old, place = chain.random.choice(places)
                title = str(ID3(io.BytesIO(old.first))["TIT2"])
                song = Song(
                    old.mark, place, title, [place], old.sound, frames=old.frames, data=old.first
                )
                song.half_frame, song.elsewhere = _half_frame(place, song.data), True
                place.write_bytes(song.data)
                chain.songs.append(song)
                chain.tell(kind, song)
        elif song is not None and kind == "zeros":
            data = song.place.read_bytes()
            start = len(data) - (len(data) - _sound_at(data)) // 2
            song.data = data[:start] + bytes(len(data) - start)
            song.place.write_bytes(song.data)
            song.cut = song.zeros = song.elsewhere = True
            chain.tell(kind, song)
        elif song is not None and kind == "lose":
            song.place.unlink()
            song.gone = True
            chain.old.append(song.place)
            chain.tell(kind, song)
        elif song is not None and kind == "cut":
            # From one frame to half of what is left. The last frame can be cut in two.
            data = song.place.read_bytes()
            lost = chain.random.randint(1, (len(data) - _sound_at(data)) // FRAME // 2)
            song.data = data[: -lost * FRAME - chain.random.choice((0, 150))]
            song.place.write_bytes(song.data)
            song.half_frame = _half_frame(song.place, song.data)
            song.cut, song.zeros, song.elsewhere = True, False, True
            chain.tell(kind, song)
        elif song is not None:
            self._tags(song, chain.random.choice((None, *TITLES)))
            chain.tell(kind, song)

    # BeatNeat ----------------------------------------------------------------------------------

    def edit(self, titles: Sequence[tuple[Song, str]]) -> None:
        """BeatNeat's tag editor writes a title."""

        raise NotImplementedError

    def rename(self, songs: Sequence[Song]) -> None:
        """Rename files, by their tags."""

        raise NotImplementedError

    def remove_duplicates(self, pairs: Sequence[tuple[Song, ...]]) -> None:
        raise NotImplementedError

    def delete(self, songs: Sequence[Song]) -> None:
        """Delete songs in Library."""

        raise NotImplementedError

    def repair(self, songs: Sequence[Song]) -> None:
        """Repair a last frame that is cut in two."""

        raise NotImplementedError

    def convert(self, songs: Sequence[Song]) -> None:
        """Convert a song to FLAC and replace it."""

        raise NotImplementedError

    def beatneat(self, steps: Sequence[tuple[Chain, str]]) -> None:
        """One step of BeatNeat for each of these chains, those of one kind together."""

        chosen: dict[str, list[Song]] = {kind: [] for kind in KINDS}
        swaps: list[tuple[Song, Song]] = []
        duplicates: list[tuple[Song, ...]] = []
        # Half of the new names come from titles that another program wrote.
        elsewhere: list[tuple[Song, str]] = []
        own: list[tuple[Song, str]] = []
        for chain, kind in steps:
            songs = chain.there
            if kind == "duplicate":
                pairs = [pair for pair in combinations(songs, 2) if pair[0].sound == pair[1].sound]
                chain.pair = chain.random.choice(pairs) if pairs else ()
                duplicates += [chain.pair] if pairs else []
                continue
            if kind == "repair":
                songs = [song for song in songs if song.half_frame and song.place.suffix == ".mp3"]
            if kind == "convert":
                songs = [
                    song for song in songs if not song.half_frame and song.place.suffix == ".mp3"
                ]
            if kind == "swap" and len(songs) > 1:
                one, other = chain.random.sample(songs, 2)
                swaps.append((one, other))
                (elsewhere if chain.random.random() < 0.5 else own).append((one, "Aside"))
            elif kind == "rename" and songs:
                song = chain.random.choice(songs)
                title = chain.random.choice([title for title in TITLES if title != song.title])
                (elsewhere if chain.random.random() < 0.5 else own).append((song, title))
            elif kind != "swap" and songs:
                chosen[kind].append(chain.random.choice(songs))
        self.convert(chosen["convert"])
        self.edit([(song, f"{song.title} again") for song in chosen["edit"]])
        titles = [(one, other.title) for one, other in swaps]
        back = [(other, one.title) for one, other in swaps]
        self._titles(elsewhere)
        if elsewhere or chosen["convert"]:
            self.scan()
        self.edit(own)
        self.rename([song for song, _title in (*elsewhere, *own)])
        self._find([chain for chain, kind in steps if kind in ("rename", "swap")])
        for turn in (back, titles):
            self.edit(turn)
            self.rename([song for song, _title in turn])
            self._find([chain for chain, kind in steps if kind == "swap"])
        self.delete(chosen["delete"])
        for chain, kind in steps:
            for song in chain.there if kind == "delete" else ():
                if song in chosen[kind]:
                    assert not song.place.exists()
                    song.gone = song.deleted = True
                    chain.old.append(song.place)
                    chain.tell(kind, song)
        self.remove_duplicates(duplicates)
        self.repair(chosen["repair"])
        self._find([chain for chain, kind in steps if kind not in ("rename", "swap")])

    def run(self) -> None:
        for at in range(STEPS):
            # Every chain ends with the last round.
            now = [
                (chain, chain.plan[at - STEPS + len(chain.plan)])
                for chain in self.chains
                if at >= STEPS - len(chain.plan)
            ]
            other = [(chain, kind) for chain, kind in now if kind in OUTSIDE]
            for chain, kind in other:
                self.outside(chain, kind)
            unread = at == STEPS - 1
            self.scan(self.shelves[:1] if unread else None)
            self.beatneat([(chain, kind) for chain, kind in now if kind not in OUTSIDE])


class BeatNeat(Chains):
    """BeatNeat itself does its steps. That takes a while, so these are a few chains."""

    frames = 400  # a conversion compares fingerprints, and these need a few seconds

    def edit(self, titles: Sequence[tuple[Song, str]]) -> None:
        editor, tracks = TagEditorOperations(self.service), []
        with self.service.session_factory() as session:
            for song, title in titles:
                record = InventoryRepository(session).get_by_path(song.place)
                assert record is not None
                action = {"action": "set", "field": "title", "value": title}
                tracks.append(
                    TagEditTrack.model_validate(
                        {"inventory_id": record.id, "path": str(song.place), "actions": [action]}
                    )
                )
        if tracks:
            plan = editor.preview_tracks(tuple(tracks), source="editor")
            if "confirmation_id" in plan:
                editor.execute(plan["confirmation_id"], source="editor")
        for song, title in titles:
            song.title = title

    def rename(self, songs: Sequence[Song]) -> None:
        places = [song.place for song in songs]
        if places and (plan := self.service.preview_filename_rename(places))["renamed_count"]:
            self.service.execute_filename_rename(places, confirmation_id=str(plan["preview_id"]))

    def remove_duplicates(self, pairs: Sequence[tuple[Song, ...]]) -> None:
        paths = [song.place for pair in pairs for song in pair]
        options: dict[str, Any] = {"paths": paths, "synchronize_plex": False}
        if paths and (plan := self.service.preview_duplicate_copies_removal(**options)).get(
            "confirmation_id"
        ):
            self.service.execute_duplicate_copies_removal(
                **options, confirmation_id=str(plan["confirmation_id"])
            )

    def delete(self, songs: Sequence[Song]) -> None:
        if places := [song.place for song in songs]:
            plan = self.service.preview_library_delete(places)
            self.service.execute_library_delete(
                places, confirmation_id=str(plan["confirmation_id"])
            )

    def repair(self, songs: Sequence[Song]) -> None:
        for start in range(0, len(songs), 50):
            paths = [song.place for song in songs[start : start + 50]]
            for path in paths:
                _store_audit(self.service, path, TRUNCATED)
            plan = self.service.preview_truncated_frame_repair(paths)
            if plan["repairable_count"]:
                self.service.execute_truncated_frame_repair(paths, plan["preview_id"])

    def convert(self, songs: Sequence[Song]) -> None:
        if not songs:
            return
        scope = {"paths": [str(song.place) for song in songs]}
        request = {"scope": scope, "target": "flac", "location": "replace"}
        plan = self.service.invoke("library.convert_formats.preview", {"request": request})
        if plan.get("confirmation_id"):
            run = self.service.invoke(
                "library.convert_formats.execute", {"confirmation_id": plan["confirmation_id"]}
            )
            self.service.get_operation_run(run["run_id"], wait_seconds=60)


class Records(Chains):
    """The files and the records as BeatNeat leaves them, many chains at once. The scans are its
    own, and so are the functions that keep its records."""

    frames = 40
    voices = True

    def __init__(self, service: AutomationService, *values: Any) -> None:
        super().__init__(service, *values)
        with service.session_factory.begin() as session:
            guards = "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = :table"
            for table in ("file_transaction_events", "format_conversion_events"):
                for name in session.scalars(text(guards), {"table": table}).all():
                    session.execute(text(f'DROP TRIGGER "{name}"'))

    @contextmanager
    def _records(self) -> Iterator[Session]:
        """The database, without the checks of a whole proof: only its sizes are written here."""

        with self.service.session_factory.begin() as session:
            session.execute(text("PRAGMA ignore_check_constraints = ON"))
            yield session
            session.flush()
            session.execute(text("PRAGMA ignore_check_constraints = OFF"))

    def _is_at(self, session: Session, song: Song, place: Path) -> dict[str, Any]:
        """The record of ``song`` has the file that is at ``place`` now."""

        now, inventory = place.stat(), InventoryRepository(session)
        facts: dict[str, Any] = {"size_bytes": now.st_size, "modified_time_ns": now.st_mtime_ns}
        if place != song.place:
            inventory.relocate_filename_only(source_path=song.place, target_path=place, **facts)
        else:
            inventory.project_committed_file(
                source_path=place, target_path=place, status="ok", **facts
            )
        return facts

    def _aside(self, song: Song) -> Path:
        """The recovery folder has a copy of a song from now on."""

        copy = self.recovery / uuid4().hex / song.place.name
        copy.parent.mkdir(parents=True)
        shutil.copy2(song.place, copy)
        return copy

    def edit(self, titles: Sequence[tuple[Song, str]]) -> None:
        found = [song.place.read_bytes() for song, _title in titles]
        self._titles(titles)
        with self._records() as session:
            for (song, _title), before in zip(titles, found, strict=True):
                payload = {
                    "source": str(song.place),
                    "target": str(song.place),
                    "before": {"size_bytes": len(before), "sha256_hex": _sha256(before)},
                    "after": {
                        **self._is_at(session, song, song.place),
                        "sha256_hex": _sha256(song.data),
                    },
                }
                values = {
                    "operation_id": uuid4().hex,
                    "event_index": 1,
                    "transaction_kind": "file_apply",
                    "event_type": "COMMITTED",
                    "payload_document": json.dumps(payload),
                    "occurred_at": _now(),
                }
                _insert(session, "file_transaction_events", values)
                song.data = b""  # ``_find`` sees that BeatNeat wrote it

    def rename(self, songs: Sequence[Song]) -> None:
        with self._records() as session:
            for song in songs:
                live = song.place.parents[1] / "Live"
                place = live / f"07 - {song.title}{song.place.suffix}"
                if not place.exists():
                    song.place.rename(place)
                    self._is_at(session, song, place)

    def _remove(self, song: Song, more: dict[str, object]) -> None:
        details: dict[str, object] = {
            "path": str(song.place),
            "destination": "managed_recovery",
            "size_bytes": len(song.data),
            "recovery_sha256": _sha256(song.data),
            "recovery_path": str(self._aside(song)),
            **more,
        }
        song.place.unlink()
        operation = uuid4().hex
        for event in ("STARTED", "COMPLETED"):
            DuplicateRecoveryEventStore(self.service.session_factory).append(
                operation_id=operation,
                transaction_kind="library_delete",
                event_type=event,
                source_path=song.place,
                message="Removed",
                details=details,
            )
        with self.service.session_factory.begin() as session:
            InventoryRepository(session).mark_source_unavailable(path=song.place, reason="Removed")

    def delete(self, songs: Sequence[Song]) -> None:
        for song in songs:
            self._remove(song, {"library_delete_run_id": uuid4().hex})

    def remove_duplicates(self, pairs: Sequence[tuple[Song, ...]]) -> None:
        for pair in pairs:
            kept, removed = sorted(pair, key=lambda song: song.place.parent.name, reverse=True)
            one, other = (song.data[_sound_at(song.data) :] for song in (kept, removed))
            if kept.place.suffix != removed.place.suffix or len(one) != len(other):
                continue
            proof = "identical_audio"
            if one != other:
                proof = "same_fingerprint"
                if kept.place.suffix == ".flac" or self.items(one) != self.items(other):
                    continue
            self._remove(
                removed,
                {"duplicate_kept_path": str(kept.place), "duplicate_proof_kind": proof},
            )

    def repair(self, songs: Sequence[Song]) -> None:
        with self._records() as session:
            for song in songs:
                data = song.place.read_bytes()
                if not (half := (len(data) - _sound_at(data)) % FRAME):
                    continue
                copy = self._aside(song)
                song.place.write_bytes(data[:-half])
                self._is_at(session, song, song.place)
                record = InventoryRepository(session).get_by_path(song.place)
                assert record is not None
                values = {
                    "operation_id": uuid4().hex,
                    "inventory_record_id": record.id,
                    "path": str(song.place),
                    "repair_kind": "truncated_final_frame",
                    "removed_bytes": half,
                    "before_size": len(data),
                    "before_sha256": _sha256(data),
                    "after_size": len(data) - half,
                    "after_sha256": _sha256(data[:-half]),
                    "backup_path": str(copy),
                    "created_at": _now(),
                    "removed_offset": len(data) - half,
                    "removed_data": data[-half:],
                    "state": "done",
                    "projection_pending": 0,
                }
                _insert(session, "audio_repair_receipts", values)

    def convert(self, songs: Sequence[Song]) -> None:
        songs = [song for song in songs if not song.place.with_suffix(".flac").exists()]
        copies = [self._aside(song) for song in songs]
        with ThreadPoolExecutor(8) as workers:
            list(workers.map(_to_flac, copies, [song.place.with_suffix(".flac") for song in songs]))
        for song, copy in zip(songs, copies, strict=True):
            data, made = song.place.read_bytes(), song.place.with_suffix(".flac")
            sound = _flac_sound(made.read_bytes())
            self.converted[sound[:64]] = sound, self.items(data[_sound_at(data) :])
            song.place.unlink()
            conversion, now = uuid4().hex, made.stat()
            started = {
                "target": str(made),
                "backup": str(copy),
                "retire_source": True,
                "source_bytes": {"size": len(data), "sha256": _sha256(data)},
            }
            done = {
                "size": now.st_size,
                "sha256": _sha256(made.read_bytes()),
                "modified_time_ns": now.st_mtime_ns,
            }
            with self._records() as session:
                for index, (event, details) in enumerate(
                    (("STARTED", started), ("COMMITTED", done))
                ):
                    values = {
                        "conversion_id": conversion,
                        "run_id": conversion,
                        "event_index": index + 1,
                        "event_type": event,
                        "source_path": str(song.place),
                        "payload_document": json.dumps({"message": event, "details": details}),
                        "occurred_at": _now(),
                    }
                    _insert(session, "format_conversion_events", values)
                InventoryRepository(session).mark_source_unavailable(
                    path=song.place, reason="Converted"
                )


def _to_flac(song: Path, made: Path) -> None:
    encode = [str(TOOL), "-v", "quiet", "-i", str(song), "-map", "0:a", str(made)]
    subprocess.run(encode, check=True)


def _spoken(frame: bytes, voice: int) -> bytes:
    """A frame of sound in one of two encodings: only its head is the same."""

    return frame if not voice else frame[:36] + bytes(byte ^ 0x5A for byte in frame[36:])


def _flac_sound(data: bytes) -> bytes:
    """What stands behind the tags of a FLAC file."""

    at, last = 4, False
    while not last:
        last = bool(data[at] & 0x80)
        at += 4 + int.from_bytes(data[at + 1 : at + 4], "big")
    return data[at:]


def _insert(session: Session, table: str, values: dict[str, Any]) -> None:
    names = ", ".join(values)
    marks = ", ".join(f":{name}" for name in values)
    session.execute(text(f"INSERT INTO {table} ({names}) VALUES ({marks})"), values)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sound_at(data: bytes) -> int:
    """Where the sound begins, after the tags of an MP3."""

    return ID3(io.BytesIO(data)).size if data[:3] == b"ID3" else 0


def _half_frame(path: Path, data: bytes) -> bool:
    return path.suffix == ".mp3" and (len(data) - _sound_at(data)) % FRAME != 0


def _composer(path: Path, data: bytes) -> str:
    if path.suffix == ".flac":
        return str(FLAC(io.BytesIO(data)).get("composer", [""])[0])
    return str(ID3(io.BytesIO(data)).get("TCOM", ""))


@pytest.fixture(params=[(Records, CHAINS), (BeatNeat, 20)], ids=["records", "beatneat"])
def model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[Chains]:
    if TOOL is None:
        pytest.skip("ffmpeg is required for synthetic sound")
    if request.param[0] is BeatNeat and shutil.which("fpcalc") is None:
        pytest.skip("fpcalc is required to convert")
    for place in ("application.duplicate_recycle", "automation.service"):
        monkeypatch.setattr(f"beatneat.{place}.is_network_path", lambda _path: True)
    made = tmp_path / "sound.mp3"
    source = "aevalsrc='0.3*sin(2*PI*(220+110*floor(mod(t*2,7)))*t)+0.05*random(0)':d=30:s=48000"
    encode = ["-f", "lavfi", "-i", source, "-b:a", "128k", "-reservoir", "0", "-write_xing", "0"]
    subprocess.run([TOOL, "-v", "error", *encode, "-id3v2_version", "0", str(made)], check=True)
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        service.update_settings(
            {
                "backup_directory": str(tmp_path / "recovery"),
                "plex_enabled": False,
                "tag_editor_enabled": True,
                "tag_editor_batch_size": 256,
            }
        )
        kind, count = request.param
        chains = kind(service, tmp_path, made.read_bytes(), count)
        if kind is Records:
            monkeypatch.setattr(
                IntegrityOperations, "_fingerprints", lambda _self: chains.fingerprint
            )
        yield chains


def _answers(model: Chains, depth: str) -> dict[str, dict[str, Any]]:
    """What the comparison says of the songs that are not simply there, by the place that each has
    in the backup copy."""

    model.service.update_settings({"backup_compare_depth": depth})
    found: list[dict[str, Any]] = []
    report: dict[str, Any] = {}
    while not report or len(found) < report["rows_total"]:
        report = model.service.backup_compare_audit(
            mirror_roots=[f"{model.music}={model.backup}"],
            classes=[*OPEN, REMOVED],
            limit=1_000,
            offset=len(found),
            report_id=report.get("report_id"),
        )
        found += report["rows"]
    assert report["removed_in_app"] == sum(item["class"] == REMOVED for item in found)
    assert report["clear"] is False
    return {item["library_path"].casefold(): item for item in found}


def test_every_song_of_a_chain_gets_the_class_that_is_true_of_it(model: Chains) -> None:
    """A song that is there is sometimes named as well, but only after another program had its
    hands on it. It wrote tags into the song, or into the copy that BeatNeat kept of it. Or the
    song is gone, and that program put a new copy where it was."""

    model.run()
    songs = [(song, chain) for chain in model.chains for song in chain.songs if song.backup]
    fates = Counter(chain.fate(song) for song, chain in songs)
    assert 5 * (len(songs) - fates["there",]) > len(songs) and fates[REMOVED,]
    done = load_history(model.service.session_factory).stats
    assert done["removals"] and done["truncated_frame_repairs"] and done["format_conversions"]
    for depth, share in ALARMS.items():
        answers = _answers(model, depth)
        alarms: Counter[str] = Counter()
        classes: Counter[tuple[tuple[str, ...], str]] = Counter()
        for song, chain in songs:
            answer, true = answers.get(str(song.backup).casefold()), chain.fate(song)
            klass, note = (answer["class"], answer["note"]) if answer else ("there", "")
            about = f"{depth}: {song.mark} at {song.backup}\n" + "\n".join(chain.story)
            classes[true, klass] += 1
            if klass in true or (depth == "sizes" and klass == "there" and chain.unseen(song)):
                continue
            about = f"{klass}, not {true}: {note}. By {about}"
            # More may be asked of the person than is needed, never less.
            deleted = klass == REMOVED and any(item.deleted for item in chain.files(song))
            assert (klass in MISSING or deleted) and true in (("there",), (REMOVED,)), about
            if true == ("there",):
                assert all(item.elsewhere for item in chain.whole(song)), about
            alarms[f"{true[0]}: {note}"] += 1
        assert alarms.total() <= max(8, share * len(songs)), (depth, alarms, classes)
    # Some kept copies were proven by their sound alone.
    assert model.asked or not model.voices
