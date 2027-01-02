"""New songs that the library has already, through the whole Inbox run (0.9.13).

The real comparison, the real move and the real journals. Every name here is invented."""

from __future__ import annotations

import errno
import hashlib
import os
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, POPM
from sqlalchemy import select
from tests.inbox_fixtures import PLAIN
from tests.naming_fixtures import NamedLibrary
from tests.unit.automation import test_inbox_run_real as real
from tests.unit.automation.test_inbox_run_real import World, take_back
from tests.unit.automation.test_v0930_release_folders import researched

from beatneat.application import filename_rename
from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.inbox_copies import INBOX_COPY, InboxCopies
from beatneat.application.inbox_move import InboxMove
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import inbox_run as run
from beatneat.db.duplicate_exclusion_repository import DuplicateExclusionStore, ExcludedCopy
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.audit_currency import AUDIT_VERSION

world = real.world
FLAC_TAGS = {
    "TITLE": "Harbor",
    "ARTIST": "The Alders",
    "ALBUMARTIST": "The Alders",
    "ALBUM": "Coastlines",
    "TRACKNUMBER": "1",
}
NEW = "The Alders/Coastlines"
SONGS = ("Lantern", "Meadow", "Quarry", "Ferry", "Orchard")


class Shelf:
    """A library and an Inbox folder that files its songs there and decides about copies."""

    def __init__(self, world: World) -> None:
        self.world, self.service = world, world.service
        self.library = NamedLibrary(world.service, world.music)
        self.alike: dict[str, tuple[Path, ...]] = {}
        self.rate: dict[Path, int] = {}
        self.attention: set[Path] = set()
        self.service.update_settings(
            {
                "path_update_mode": "standardized",
                "naming_template": PLAIN,
                "embed_artwork": False,
                "local_removal_destination": "managed_recovery",
            }
        )
        self.choose(move=True, destination=str(world.music), copies="new", album_wait_minutes=0)
        world.give()

    def choose(self, **choices: Any) -> None:
        self.world.rules.change(self.world.inbox, choices, in_window=True)

    def allow(self, **choices: Any) -> None:
        """The person chooses this, and says yes where BeatNeat asks."""

        self.choose(**choices)
        self.world.give()

    def have(self, place: str, title: str, track: int = 1, **tags: Any) -> Path:
        """A song that is in the library already."""

        path = self.library.song(place, title=title, track=track, **tags)
        self.passed(path)
        return path

    def album(self, folder: str, album: str) -> list[Path]:
        return [
            self.have(f"{folder}/{n:02d} - {title}.mp3", title, n, album=album)
            for n, title in enumerate(SONGS, 1)
        ]

    def arrives(self, place: str, title: str, track: int = 1, **tags: Any) -> Path:
        path = self.world.new.song(place, title=title, track=track, scan=False, **tags)
        self.rate.setdefault(path, 320_000)
        return path

    def same(self, *paths: Path) -> None:
        """These sound the same as soon as all of them are read."""

        self.alike["abcdef0123456789"[len(self.alike)]] = paths

    def passed(self, *paths: Path) -> None:
        with self.service.session_factory.begin() as session:
            for row in session.scalars(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path.in_(map(normalize_path, paths))
                )
            ):
                row.audio_integrity_state = (
                    "attention" if Path(row.path) in self.attention else "pass"
                )
                row.audio_integrity_version = AUDIT_VERSION
                row.audio_integrity_findings = None
                row.bitrate = self.rate.get(Path(row.path), 128_000)

    def read(self, paths: Sequence[Path], **options: Any) -> dict[str, Any]:
        for path in paths:
            if path.suffix == ".flac":
                researched(
                    self.world.new, path, approve=False, secondary=(), duration=1.0, year="1969"
                )
        found = self.world.look_up(list(paths), **options)
        self.passed(*paths)
        self.sounds()
        return found

    def sounds(self) -> None:
        """Give the songs that are alike, and there, one fingerprint."""

        with self.service.session_factory.begin() as session:
            for mark, alike in self.alike.items():
                digest = mark * 64
                sound = session.scalar(
                    select(FingerprintModel).filter_by(fingerprint_digest=digest)
                )
                if sound is None:
                    sound = FingerprintModel(
                        algorithm="chromaprint",
                        algorithm_version="2",
                        duration_ms=10_000,
                        fingerprint_payload=f"synthetic {mark}",
                        fingerprint_digest=digest,
                        generated_at=datetime.now(UTC),
                    )
                    session.add(sound)
                    session.flush()
                rows = select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path.in_(map(normalize_path, alike))
                )
                for row in session.scalars(rows):
                    row.current_fingerprint_id, row.fingerprint_state = sound.id, "ready"

    def check(self, minutes: float = 20, **options: Any) -> dict[str, Any]:
        return self.world.check(minutes, **options)

    def below(self) -> dict[str, bytes]:
        """Every song of the library."""

        root = self.world.music
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*.mp3")}

    def titles(self, folder: str) -> list[str]:
        return [
            str(ID3(path)["TIT2"]) for path in sorted((self.world.music / folder).glob("*.mp3"))
        ]

    def said(self) -> Mapping[str, tuple[str, str]]:
        return {row.path.name: (row.state, row.reason) for row in self.world.rows()}


@pytest.fixture
def shelf(world: World, monkeypatch: pytest.MonkeyPatch) -> Iterator[Shelf]:
    monkeypatch.setattr(run, "_compare", real._actual_compare)
    made = Shelf(world)
    monkeypatch.setattr(world.service, "process_library", made.read)
    yield made


def test_a_new_song_takes_the_place_and_undo_gives_both_back(shelf: Shelf) -> None:
    old = shelf.have("Old Folder/harbor.mp3", "Harbor")
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    before, arrived = shelf.below(), song.read_bytes()

    shelf.check()

    assert shelf.said() == {song.name: ("filed", "")}
    assert set(shelf.below()) == {f"{NEW}/01 - Harbor.mp3"}
    assert not song.exists()
    done = take_back(shelf.world, song)
    assert (done["status"], done["count"]) == ("undone", 1)
    assert shelf.below() == before and song.read_bytes() == arrived


def test_two_silent_tracks_of_one_album_are_no_copies(shelf: Shelf) -> None:
    shelf.allow(copies="better")
    shelf.rate[shelf.world.inbox / "Coastlines/05 - Pause.mp3"] = 128_000
    old = shelf.have(f"{NEW}/02 - Pause.mp3", "Pause", 2)
    song = shelf.arrives("Coastlines/05 - Pause.mp3", "Pause", 5)
    shelf.same(old, song)
    arrived = song.read_bytes()

    shelf.check()

    assert shelf.said() == {song.name: ("waits", "copy")}
    assert song.read_bytes() == arrived


@pytest.mark.parametrize("copies", ["better", "new"])
def test_a_new_album_with_a_song_of_a_compilation_stays_whole(shelf: Shelf, copies: str) -> None:
    shelf.allow(copies=copies)
    mix = shelf.album("Various/Mix", "Mix")
    titles = ["Ember", "Willow", "Meadow", "Granite", "Pebble"]
    songs = [
        shelf.arrives(f"Coastlines/{n:02d} - {title}.mp3", title, n)
        for n, title in enumerate(titles, 1)
    ]
    shelf.same(mix[1], songs[2])
    before = shelf.below()

    shelf.check()

    assert set(shelf.said().values()) == {("filed", "")}
    assert shelf.titles(NEW) == titles
    assert before.items() <= shelf.below().items()


@pytest.mark.parametrize("tags", ["old", "new"])
def test_a_loose_song_of_another_album_breaks_no_whole_album(shelf: Shelf, tags: str) -> None:
    shelf.allow(copy_tags=tags)
    whole = shelf.album("The Alders/Mix", "Mix")
    song = shelf.arrives("Singles/01 - Meadow.mp3", "Meadow", album="Coastlines")
    shelf.same(whole[1], song)
    before = shelf.below()

    shelf.check()

    assert shelf.below() == before
    assert shelf.said() == {song.name: ("waits", "copy")}


def test_a_whole_album_is_not_split_over_two_folders(shelf: Shelf) -> None:
    whole = shelf.album("Old Folder", "Coastlines")
    song = shelf.arrives("Coastlines/02 - Meadow.mp3", "Meadow", 2)
    shelf.same(whole[1], song)
    before = shelf.below()

    shelf.check()

    assert shelf.below() == before
    assert shelf.said() == {song.name: ("waits", "copy")}


@pytest.mark.parametrize("place", ["Old Folder/harbor.mp3", f"{NEW}/01 - Harbor.mp3"])
@pytest.mark.parametrize("now", ["better", "ask", "both"])
def test_a_choice_for_copies_changed_after_a_stop_counts(
    shelf: Shelf, now: str, place: str
) -> None:
    """The tags are written already. What happens to the copy is decided again."""

    shelf.rate[shelf.world.inbox / "Coastlines/01 - Harbor.mp3"] = 128_000
    old = shelf.have(place, "Harbor")
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    before = shelf.below()
    shelf.world.stop_after("write")
    assert shelf.below() == before

    shelf.allow(copies=now)
    shelf.check()

    assert before.items() <= shelf.below().items()


def pair(shelf: Shelf) -> tuple[Path, Path]:
    """A song of the library in a playlist, and the same recording in the Inbox folder."""

    old = shelf.have("Old Folder/harbor.mp3", "Harbor")
    evening = shelf.world.music / "Lists" / "Evening.m3u8"
    evening.parent.mkdir()
    evening.write_text("#EXTM3U\n../Old Folder/harbor.mp3\n", "utf-8")
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    return old, song


def lines(shelf: Shelf) -> list[str]:
    text = (shelf.world.music / "Lists" / "Evening.m3u8").read_text("utf-8")
    return [Path(line).name for line in text.splitlines() if line and not line.startswith("#")]


def restart(shelf: Shelf) -> None:
    """What the next start of the program does before the first check."""

    recover_media_transactions(shelf.service.session_factory)
    shelf.service._inbox_recovered = False


class Ends(BaseException):
    """The program stops here."""


def ends_once(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, *, after: bool) -> None:
    act = getattr(owner, name)

    def ends(*args: Any, **options: Any) -> Any:
        monkeypatch.setattr(owner, name, act)
        if after:
            act(*args, **options)
        raise Ends

    monkeypatch.setattr(owner, name, ends)


def test_undo_gives_both_songs_back_though_their_playlist_changed(shelf: Shelf) -> None:
    _old, song = pair(shelf)
    before, arrived = shelf.below(), song.read_bytes()
    shelf.check()
    assert lines(shelf) == ["01 - Harbor.mp3"]
    evening = shelf.world.music / "Lists" / "Evening.m3u8"
    evening.write_text(evening.read_text("utf-8") + "Other.mp3\n", "utf-8")

    done = take_back(shelf.world, song)

    assert shelf.below() == before
    assert song.read_bytes() == arrived
    assert (done["status"], done["count"], done["left"]) == ("undone", 1, [])
    assert shelf.said() == {song.name: ("undone", "")}
    assert "Other.mp3" in lines(shelf)


@pytest.mark.parametrize("where", ["the file", "the library copy"])
@pytest.mark.parametrize("started", [False, True])
def test_an_undo_that_was_cut_off_goes_on(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, where: str, started: bool
) -> None:
    old, song = pair(shelf)
    before, arrived = shelf.below(), song.read_bytes()
    shelf.check()
    assert not old.exists()
    if where == "the file":
        ends_once(monkeypatch, run, "_undo_file", after=True)
    else:
        ends_once(monkeypatch, InboxCopies, "_restore", after=False)
    with pytest.raises(Ends):
        take_back(shelf.world, song)
    if started:
        restart(shelf)
        shelf.check()

    done = take_back(shelf.world, song)

    assert (done["status"], done["count"]) == ("undone", 1)
    assert shelf.below() == before and song.read_bytes() == arrived
    assert lines(shelf) == ["harbor.mp3"]


@pytest.mark.parametrize("now", ["better", "ask", "no permission"])
def test_a_replacement_is_not_finished_under_less_permission(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, now: str
) -> None:
    """The song is in the library and its copy is about to go. Then the program stops, and the
    person allows something else."""

    shelf.rate[shelf.world.inbox / "Coastlines/01 - Harbor.mp3"] = 128_000
    old, _song = pair(shelf)
    before = shelf.below()
    ends_once(monkeypatch, InboxCopies, "_by_duplicates", after=False)
    with pytest.raises(Ends):
        shelf.check()
    assert old.exists()
    if now == "no permission":
        shelf.world.rules.withdraw_permission(shelf.world.inbox)
    else:
        shelf.allow(copies=now)

    restart(shelf)
    shelf.check()

    assert shelf.below() == before
    assert lines(shelf) == ["harbor.mp3"]


def test_one_record_that_nobody_can_read_stops_no_folder(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    pair(shelf)
    ends_once(monkeypatch, InboxCopies, "_by_duplicates", after=False)
    with pytest.raises(Ends):
        shelf.check()

    def broken(self: InboxMove, operation_id: str) -> Any:
        raise FilenameRenameError("This record is incomplete.")

    monkeypatch.setattr(InboxMove, "receipt", broken)
    restart(shelf)
    other = shelf.arrives("Next/03 - Low Tide.mp3", "Low Tide", 3)
    shelf.check()

    assert shelf.said()[other.name] == ("filed", "")


@pytest.mark.parametrize("copies", ["better", "new"])
def test_a_song_that_is_the_library_copy_itself_is_never_lost(shelf: Shelf, copies: str) -> None:
    shelf.allow(copies=copies)
    old = shelf.have("Old Folder/harbor.mp3", "Harbor")
    song = shelf.world.inbox / "Coastlines" / "harbor.mp3"
    song.parent.mkdir()
    os.link(old, song)
    shelf.rate[song] = 128_000
    shelf.same(old, song)
    data = old.read_bytes()

    shelf.check()

    # "better" takes only the name in the Inbox folder away. "new" files the song once.
    assert len(shelf.below()) == 1
    if copies == "better":
        assert shelf.said() == {song.name: ("removed_as_copy", "")}
        assert shelf.below() == {"Old Folder/harbor.mp3": data}


@pytest.mark.parametrize("when", ["before", "after the tags", "after the move"])
def test_a_copy_that_the_person_keeps_stays(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    old, song = pair(shelf)
    other = shelf.have("Another/harbor.mp3", "Harbor", album="Another")
    before = shelf.below()

    def keep() -> None:
        def copy(path: Path) -> ExcludedCopy:
            data = path.read_bytes()
            record = shelf.service.get_inventory(path)["id"]
            return ExcludedCopy(str(path), len(data), hashlib.sha256(data).hexdigest(), record)

        DuplicateExclusionStore(shelf.service.session_factory).remember(copy(old), copy(other))

    if when == "before":
        keep()
    elif when == "after the tags":
        shelf.world.stop_after("write")
        keep()
    else:
        by_duplicates = InboxCopies._by_duplicates

        def kept_meanwhile(self: InboxCopies, *args: Any) -> str:
            keep()
            return by_duplicates(self, *args)

        monkeypatch.setattr(InboxCopies, "_by_duplicates", kept_meanwhile)
    shelf.check()

    assert shelf.below() == before
    assert lines(shelf) == ["harbor.mp3"]
    assert song.exists()
    assert shelf.said() == {song.name: ("waits", "copy")}


def test_a_later_song_replaces_the_same_one_again(shelf: Shelf) -> None:
    shelf.allow(copy_tags="new")
    _old, first = pair(shelf)
    before, arrived = shelf.below(), first.read_bytes()
    shelf.check()
    filed = shelf.world.music / NEW / "01 - Harbor.mp3"
    second = shelf.arrives("Later/01 - Harbour.mp3", "Harbour")
    shelf.same(filed, second)
    between, later = shelf.below(), second.read_bytes()
    shelf.check()
    assert shelf.said()[second.name] == ("filed", "")
    assert set(shelf.below()) == {f"{NEW}/01 - Harbour.mp3"}
    # The first song can't go back before the second one.
    now = shelf.below()
    shown = run.undo_preview(shelf.service, run_id=shelf.world.row(first).run_id)
    assert shown["status"] == "changed" and shelf.below() == now
    assert take_back(shelf.world, second)["status"] == "undone"
    assert second.read_bytes() == later and shelf.below() == between
    assert take_back(shelf.world, first)["status"] == "undone"
    assert first.read_bytes() == arrived and shelf.below() == before
    assert lines(shelf) == ["harbor.mp3"]


def test_two_songs_of_one_delivery_for_one_library_copy(shelf: Shelf) -> None:
    """One takes the place of the copy. The other one waits, and nothing of it is lost."""

    old, first = pair(shelf)
    before = shelf.below()
    second = shelf.arrives("Later/01 - Harbour.mp3", "Harbour")
    shelf.alike["a"] = (old, first, second)
    data = second.read_bytes()
    for _ in range(3):
        shelf.check()
        assert len(shelf.below()) == 1
    states = sorted(state for state, _reason in shelf.said().values())
    assert states == ["filed", "waits"]
    assert second.read_bytes() == data or not second.exists()
    assert take_back(shelf.world, first)["status"] in {"undone", "partial"}
    assert shelf.below() == before


@pytest.mark.parametrize("alone", [True, False])
def test_a_song_that_goes_for_its_library_copy_comes_back_with_undo(
    shelf: Shelf, alone: bool
) -> None:
    """Its album folder went with it, and the Inbox folder is no music folder."""

    shelf.allow(copies="better")
    shelf.rate[shelf.world.inbox / "Coastlines/01 - Harbor.mp3"] = 128_000
    _old, song = pair(shelf)
    if not alone:
        song.with_suffix(".lrc").write_text("[00:01]new", "utf-8")
        (song.parent / "cover.jpg").write_bytes(b"new cover")
    before, inbox = shelf.below(), everything(shelf)
    shelf.check()
    assert shelf.said() == {song.name: ("removed_as_copy", "")}
    assert not song.exists() and shelf.below() == before

    done = take_back(shelf.world, song)

    assert (done["status"], done["count"]) == ("undone", 1)
    assert everything(shelf) == inbox


def everything(shelf: Shelf) -> dict[str, bytes]:
    return {
        path.relative_to(shelf.world.base).as_posix(): path.read_bytes()
        for place in (shelf.world.music, shelf.world.inbox)
        for path in place.rglob("*")
        if path.is_file()
    }


def test_the_drive_of_the_library_copy_is_away(shelf: Shelf) -> None:
    """Nothing is decided without the copy, and the next check looks again by itself."""

    place = shelf.world.base / "Second drive"
    place.mkdir()
    shelf.service.add_root(place)
    old = NamedLibrary(shelf.service, place).song("harbor.mp3", title="Harbor", track=1)
    shelf.passed(old)
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    shelf.world.stop_after("name")
    shelf.sounds()
    arrived = song.read_bytes()
    away = place.rename(shelf.world.base / "Away")

    shelf.check()

    assert shelf.said() == {song.name: ("waits", "away")}
    assert song.read_bytes() == arrived
    away.rename(place)
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")}
    assert not old.exists()


def test_lyrics_and_cover_of_the_library_copy_stay_in_order(shelf: Shelf) -> None:
    old, song = pair(shelf)
    old.with_suffix(".lrc").write_text("[00:01]old", "utf-8")
    (old.parent / "cover.jpg").write_bytes(b"old cover")
    song.with_suffix(".lrc").write_text("[00:01]new", "utf-8")
    (song.parent / "cover.jpg").write_bytes(b"new cover")

    before = everything(shelf)
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")}
    assert not old.exists()
    done = take_back(shelf.world, song)
    assert done["status"] == "undone"
    assert everything(shelf) == before


@pytest.mark.parametrize("lyrics", ["both", "the old one", "the new one"])
def test_a_flac_takes_the_place_of_an_mp3_with_the_same_name(shelf: Shelf, lyrics: str) -> None:
    """The lyrics of both would have one name in the library."""

    from beatneat.audio.synthetic_media import write_flac

    old = shelf.have(f"{NEW}/01 - Harbor.mp3", "Harbor")
    song = shelf.world.inbox / "Coastlines" / "01 - Harbor.flac"
    song.parent.mkdir()
    write_flac(song, comments=FLAC_TAGS, channels=2)
    shelf.rate[song] = 900_000
    shelf.same(old, song)
    if lyrics != "the new one":
        old.with_suffix(".lrc").write_text("[00:01]old", "utf-8")
    if lyrics != "the old one":
        song.with_suffix(".lrc").write_text("[00:01]new", "utf-8")
    (old.parent / "cover.jpg").write_bytes(b"old cover")
    (song.parent / "cover.jpg").write_bytes(b"new cover")
    before = everything(shelf)
    shelf.check()
    if lyrics == "the old one":
        assert shelf.said() == {song.name: ("filed", "")}
        assert not old.exists() and old.with_suffix(".flac").exists()
        assert old.with_suffix(".lrc").read_text("utf-8") == "[00:01]old"
    else:  # only its tags are written
        assert shelf.said() == {song.name: ("waits", "copy")}
        assert shelf.below() == {f"{NEW}/01 - Harbor.mp3": before[f"Music/{NEW}/01 - Harbor.mp3"]}
    assert take_back(shelf.world, song)["status"] == "undone"
    assert everything(shelf) == before


def test_an_inbox_folder_inside_the_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, world: World
) -> None:
    """Its songs are no copies of the library, and the library is none of its songs."""

    inside = world.music / "Inbox"
    inside.mkdir()
    monkeypatch.setattr(run, "_compare", real._actual_compare)
    world.service.update_settings({"intake_folders": [str(inside)]})
    world.inbox = inside
    world.new = NamedLibrary(world.service, inside)
    shelf = Shelf(world)
    monkeypatch.setattr(world.service, "process_library", shelf.read)
    _old, song = pair(shelf)
    before = shelf.below()
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")}
    assert take_back(world, song)["status"] == "undone"
    assert shelf.below() == before


def test_an_undo_names_a_playlist_that_it_has_to_leave(shelf: Shelf) -> None:
    """Another program put the song into the playlist twice, so nobody knows which place was the
    library copy's. Both songs come back all the same."""

    _old, song = pair(shelf)
    before, arrived = shelf.below(), song.read_bytes()
    shelf.check()
    evening = shelf.world.music / "Lists" / "Evening.m3u8"
    line = evening.read_text("utf-8").splitlines()[1]
    evening.write_text(f"#EXTM3U\nOther.mp3\n{line}\n{line}\n", "utf-8")

    done = take_back(shelf.world, song)

    assert (done["status"], done["count"], done["left"]) == ("undone", 1, [])
    assert shelf.below() == before and song.read_bytes() == arrived
    assert evening.read_text("utf-8") == f"#EXTM3U\nOther.mp3\n{line}\n{line}\n"
    assert [item["path"] for item in done["playlists_left"]] == [str(evening)]
    assert done["playlists_left"][0]["message"] and done["message"]


def test_a_song_edited_since_stays_and_a_second_undo_finds_nothing(shelf: Shelf) -> None:
    _old, song = pair(shelf)
    shelf.check()
    filed = shelf.world.music / NEW / "01 - Harbor.mp3"
    data = filed.read_bytes()
    filed.write_bytes(data + b"mine")
    shown = run.undo_preview(shelf.service, run_id=shelf.world.row(song).run_id)
    assert shown["status"] == "changed"
    assert filed.read_bytes() == data + b"mine" and not song.exists()
    filed.write_bytes(data)
    assert take_back(shelf.world, song)["status"] == "undone"
    assert run.undo_preview(shelf.service, run_id=shelf.world.row(song).run_id)["status"] == "empty"


def test_a_song_that_the_person_moved_since_stays_there(shelf: Shelf) -> None:
    _old, song = pair(shelf)
    shelf.check()
    filed = shelf.world.music / NEW / "01 - Harbor.mp3"
    mine = filed.rename(shelf.world.music / "My own name.mp3")
    now = everything(shelf)
    shown = run.undo_preview(shelf.service, run_id=shelf.world.row(song).run_id)
    assert shown["status"] == "changed"
    shelf.check()
    assert mine.exists() and everything(shelf) == now


def kept_letters(shelf: Shelf, old: Path, song: Path) -> str:
    """A drive that tells capitals apart has two names here, and the new song brings its own."""

    return old.name if (shelf.world.music / NEW.upper()).exists() else song.name


def test_a_copy_with_the_same_name_in_other_letters(shelf: Shelf) -> None:
    old = shelf.have(f"{NEW}/01 - harbor.mp3", "Harbor")
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    before, kept = shelf.below(), kept_letters(shelf, old, song)
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")}
    # A server that tells the letters apart would lose the stars and the playlist places.
    assert set(shelf.below()) == {f"{NEW}/{kept}"}
    assert take_back(shelf.world, song)["status"] == "undone"
    assert shelf.below() == before and song.exists()


def same_name(shelf: Shelf, extension: str = "mp3", *, better: bool = True) -> tuple[Path, Path]:
    from beatneat.audio.synthetic_media import mpeg_frames, write_flac

    if extension == "flac":
        shelf.service.update_settings({"duplicate_copies_quality_model": "basic"})
    shelf.allow(copies="better")
    if extension == "mp3":
        old = shelf.have(f"{NEW}/01 - Harbor.mp3", "Harbor", genre="Folk")
        song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
        # A fresh read after the tag write must find the same rate as the first scan.
        song.write_bytes(
            song.read_bytes()[: ID3(song).size]
            + mpeg_frames(layer=3, frames=25, kbps=320 if better else 96)
        )
    else:
        old = shelf.world.music / NEW / "01 - Harbor.flac"
        song = shelf.world.inbox / "Coastlines" / old.name
        for path in (old, song):
            path.parent.mkdir(parents=True)
        write_flac(old, comments={**FLAC_TAGS, "GENRE": "Folk"}, channels=2)
        write_flac(song, comments=FLAC_TAGS, channels=2)
        # As in Duplicates, compressed bit rate does not rank two lossless files.
        shelf.attention.add(old if better else song)
        shelf.service.scan(selected_files=[old])
        shelf.passed(old)
    shelf.rate[song] = 320_000 if better else 96_000
    shelf.same(old, song)
    return old, song


@pytest.mark.parametrize("extension", ["mp3", "flac"])
@pytest.mark.parametrize("better", [True, False])
def test_same_name_follows_quality_and_gives_every_byte_back(
    shelf: Shelf, extension: str, better: bool
) -> None:
    old, song = same_name(shelf, extension, better=better)
    playlist = shelf.world.music / "Evening.m3u8"
    playlist.write_text(f"#EXTM3U\n{NEW}/{old.name}\n", "utf-8")
    old.with_suffix(".lrc").write_text("[00:01]Dawn", "utf-8")
    (old.parent / "cover.jpg").write_bytes(b"cover")
    before, previous = everything(shelf), old.read_bytes()
    shelf.check()
    assert shelf.said() == {song.name: ("filed" if better else "removed_as_copy", "")}
    assert not song.exists() and (old.read_bytes() != previous) == better
    assert shelf.service.get_inventory(old)["size_bytes"] == old.stat().st_size
    assert playlist.read_text("utf-8") == f"#EXTM3U\n{NEW}/{old.name}\n"
    assert old.with_suffix(".lrc").exists() and (old.parent / "cover.jpg").exists()
    preview = run.undo_preview(
        shelf.service, run_id=shelf.world.row(song).run_id, song=song if better else None
    )
    done = run.undo_execute(shelf.service, confirmation_id=preview["confirmation_id"])
    assert done["status"] == "undone" and everything(shelf) == before


@pytest.mark.parametrize(
    ("owner", "method", "after"),
    [
        (InboxCopies, "_same_name", False),
        (InboxCopies, "_take_name", False),
        (InboxMove, "execute", True),
        (InboxCopies, "replace", True),
    ],
)
def test_run_finds_the_exact_same_name_pair_after_a_stop(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, owner: Any, method: str, after: bool
) -> None:
    old, song = same_name(shelf)
    before = everything(shelf)
    ends_once(monkeypatch, owner, method, after=after)
    with pytest.raises(Ends):
        shelf.check()
    assert old.exists() or song.exists()
    restart(shelf)
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")}
    assert take_back(shelf.world, song)["status"] == "undone"
    assert everything(shelf) == before


@pytest.mark.parametrize("change", ["ask", "both", "withdraw", "other bytes", "better"])
def test_a_free_name_is_not_permission_to_finish_an_old_choice(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    old, song = same_name(shelf)
    if change == "better":
        shelf.allow(copies="new")
    previous = old.read_bytes()
    ends_once(monkeypatch, InboxCopies, "_take_name", after=False)
    with pytest.raises(Ends):
        shelf.check()
    assert not old.exists() and song.exists()
    if change == "withdraw":
        shelf.world.rules.withdraw_permission(shelf.world.inbox)
    elif change == "other bytes":
        info, data = song.stat(), song.read_bytes()
        song.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        os.utime(song, ns=(info.st_atime_ns, info.st_mtime_ns))
    else:
        shelf.allow(copies=change)
    arrived = song.read_bytes()
    restart(shelf)
    run._copies(shelf.service).recover()
    assert old.read_bytes() == previous and song.read_bytes() == arrived


@pytest.mark.parametrize("what", ["unrelated", "other track", "whole album", "compilation"])
def test_the_name_never_decides_that_two_songs_are_copies(shelf: Shelf, what: str) -> None:
    shelf.allow(copies="better", copy_tags="new")
    if what in {"whole album", "compilation"}:
        old = shelf.album(NEW, "Mix")[1]
    else:
        old = shelf.have(f"{NEW}/02 - Meadow.mp3", "Meadow", 3 if what == "other track" else 2)
    song = shelf.arrives("Coastlines/02 - Meadow.mp3", "Meadow", 2)
    if what == "compilation":
        for n, title in enumerate(SONGS, 1):
            if n != 2:
                shelf.arrives(f"Coastlines/{n:02d} - {title}.mp3", title, n)
    if what != "unrelated":
        shelf.same(old, song)
    else:
        shelf.same(song)
    before = shelf.below()
    shelf.check()
    assert song.exists() and before.items() <= shelf.below().items()
    assert shelf.said()[song.name][0] == "waits"


def test_undo_of_a_filed_album_restores_both_pairs(shelf: Shelf) -> None:
    songs = []
    for n, title in enumerate(SONGS[:2], 1):
        name = f"{n:02d} - {title}.mp3"
        old = shelf.have(f"{NEW}/{name}", title, n, genre="Folk")
        song = shelf.arrives(f"Coastlines/{name}", title, n)
        songs.append(song)
        shelf.same(old, song)
    before = everything(shelf)
    shelf.check()
    assert all(not path.exists() for path in songs)
    assert set(shelf.said().values()) == {("filed", "")}
    done = take_back(shelf.world, songs[0])
    assert (done["status"], done["count"]) == ("undone", 2)
    assert everything(shelf) == before


def test_two_arrivals_for_the_same_library_name_take_one_place(shelf: Shelf) -> None:
    old, first = same_name(shelf)
    second = shelf.arrives("Later/02 - Harbor.mp3", "Harbor")
    shelf.alike["a"] = (old, first, second)
    before = everything(shelf)
    shelf.check()
    rows = shelf.world.rows()
    assert sorted(row.state for row in rows) == ["filed", "waits"]
    assert old.exists() and first.exists() != second.exists()
    assert take_back(shelf.world, first)["status"] == "undone"
    assert everything(shelf) == before


@pytest.mark.parametrize("same", [True, False])
def test_a_blocked_return_names_both_places_immediately(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, same: bool
) -> None:
    from beatneat.application import duplicate_recycle

    old, song = same_name(shelf) if same else pair(shelf)
    previous = old.read_bytes()
    target = shelf.world.music / NEW / "01 - Harbor.mp3"
    if same:
        take = InboxCopies._take_name

        def taken(self: InboxCopies, *args: Any) -> Any:
            assert not old.exists()
            old.write_bytes(b"another song")
            return take(self, *args)

        monkeypatch.setattr(InboxCopies, "_take_name", taken)
    else:

        def locked(*args: Any, **kwargs: Any) -> None:
            song.parent.mkdir(exist_ok=True)
            song.write_bytes(b"another song")
            raise PermissionError

        monkeypatch.setattr(duplicate_recycle, "_remove_beside_copy", locked)
    shelf.check()
    assert (old if same else song).read_bytes() == b"another song"
    if same:
        assert song.exists()
    else:
        assert old.read_bytes() == previous and target.exists()
    (item,) = run.arrivals_list(shelf.service)["items"]
    assert item["state"] == "waits" and item["reason"] == "copy_recovery"
    assert str(old) in item["message"]
    assert str(song if same else target) in item["message"]


def test_a_library_song_with_stars_of_a_player_waits_for_an_answer(shelf: Shelf) -> None:
    """The new song would take the name, and the stars would be gone without a word."""

    old, song = same_name(shelf)
    tags = ID3(old)
    tags.add(POPM(email="Windows Media Player 9 Series", rating=255, count=7))
    tags.save(old)
    shelf.service.scan(selected_files=[old])
    shelf.passed(old)
    shelf.same(old, song)
    previous = old.read_bytes()
    shelf.check()
    shelf.check()
    assert shelf.said() == {song.name: ("waits", "copy")}
    assert old.read_bytes() == previous and song.exists()


def cut_in_two(shelf: Shelf, monkeypatch: pytest.MonkeyPatch, between: Any) -> tuple[Path, Path]:
    """The library copy has gone, and then ``between`` keeps the song from getting its name."""

    old, song = same_name(shelf)
    take = InboxCopies._take_name

    def interrupted(self: InboxCopies, *args: Any) -> Any:
        between(old)
        return take(self, *args)

    with monkeypatch.context() as patch:
        patch.setattr(InboxCopies, "_take_name", interrupted)
        shelf.check()
    assert shelf.said() == {song.name: ("waits", "copy_recovery")} and song.exists()
    return old, song


@pytest.mark.parametrize("allowed", [True, False])
def test_a_drive_that_is_back_needs_no_new_start(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, allowed: bool
) -> None:
    """A name without a song in the library is not left so until BeatNeat starts again."""

    away = shelf.world.base / "Away"
    old, song = cut_in_two(shelf, monkeypatch, lambda _old: shelf.world.music.rename(away))
    arrived = song.read_bytes()
    shelf.check()
    assert shelf.said()[song.name][0] == "waits" and song.exists()
    away.rename(shelf.world.music)
    if not allowed:
        shelf.world.rules.withdraw_permission(shelf.world.inbox)
    shelf.check()
    assert old.exists()
    if allowed:
        assert shelf.said() == {song.name: ("filed", "")}
        assert take_back(shelf.world, song)["status"] == "undone"
    else:
        assert shelf.said()[song.name][0] == "waits" and song.read_bytes() == arrived


def test_a_move_cut_off_by_the_drive_needs_no_new_start(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library copy had gone, and the song's own move had begun with its hidden copy."""

    old, song = same_name(shelf)
    away, copy = shelf.world.base / "Away", filename_rename._verified_copy

    def cut(*paths: Any, **options: Any) -> None:
        copy(*paths, **options)
        if options.get("for_move"):
            shelf.world.music.rename(away)

    with monkeypatch.context() as patch:
        patch.setattr(filename_rename, "_verified_copy", cut)
        shelf.check()
    shelf.check()
    assert shelf.said()[song.name][0] == "waits" and song.exists()
    away.rename(shelf.world.music)
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")} and old.exists()
    assert not [path for path in shelf.world.music.rglob("*") if "rename-stage" in path.name]
    assert take_back(shelf.world, song)["status"] == "undone"


def test_a_name_that_is_free_again_needs_no_new_start(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, song = cut_in_two(shelf, monkeypatch, lambda old: old.write_bytes(b"another song"))
    for _ in range(2):  # as long as the other file is there, it stays
        shelf.check()
        assert shelf.said() == {song.name: ("waits", "copy_recovery")}
        assert old.read_bytes() == b"another song" and song.exists()
    old.unlink()
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")} and old.exists()
    assert take_back(shelf.world, song)["status"] == "undone"


def test_a_name_taken_after_a_stop_says_where_both_songs_are(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, song = same_name(shelf)
    ends_once(monkeypatch, InboxCopies, "_take_name", after=False)
    with pytest.raises(Ends):
        shelf.check()
    old.write_bytes(b"another song")
    restart(shelf)
    shelf.check()
    (item,) = run.arrivals_list(shelf.service)["items"]
    assert (item["state"], item["reason"]) == ("waits", "copy_recovery")
    assert str(old) in item["message"] and str(song) in item["message"]
    assert old.read_bytes() == b"another song" and song.exists()


@pytest.mark.parametrize("damage", ["no song", "no record", "a list", "other song"])
def test_a_record_that_makes_no_sense_stops_no_other_song(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    _old, song = same_name(shelf)
    write = InboxCopies._to_recovery

    def damaged(self: InboxCopies, path: Path, *, details: dict[str, Any], **options: Any) -> str:
        record = dict(details[INBOX_COPY])
        if damage == "no song":
            del record["song"]
        elif damage == "other song":
            record["song"] = str(song.with_name("02 - Other.mp3"))
        saved = {"no record": "yes", "a list": [record]}.get(damage, record)
        return write(self, path, details={**details, INBOX_COPY: saved}, **options)

    monkeypatch.setattr(InboxCopies, "_to_recovery", damaged)
    ends_once(monkeypatch, InboxCopies, "_take_name", after=False)
    with pytest.raises(Ends):
        shelf.check()
    arrived = song.read_bytes()
    other = shelf.arrives("Later/01 - Lantern.mp3", "Lantern", album="Later")
    restart(shelf)
    for _ in range(3):
        shelf.check()
    assert song.read_bytes() == arrived
    assert shelf.said()[song.name][0] == "waits"
    assert shelf.said()[other.name] == ("filed", "")


@pytest.mark.parametrize("copies", ["new", "better"])
def test_a_recovery_folder_without_room_leaves_both_songs(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, copies: str
) -> None:
    """ "new" wants the library copy to go, and "better" the song, which is the worse one."""

    shelf.allow(copies=copies)
    shelf.rate[shelf.world.inbox / "Coastlines/01 - Harbor.mp3"] = 128_000
    old, song = pair(shelf)
    before = shelf.below()

    def full(*_args: Any, **_options: Any) -> Any:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("beatneat.application.duplicate_recycle._copy_verified", full)
    shelf.check()
    assert shelf.below() == before and old.exists() and song.exists()
    assert lines(shelf) == ["harbor.mp3"]
    assert shelf.said()[song.name][0] in {"waits", "failed"}


@pytest.mark.parametrize("one", [None, 0, 1, 2])
def test_a_playlist_that_came_with_the_album_names_its_songs(shelf: Shelf, one: int | None) -> None:
    """Each song moves by itself, and the playlist goes with the last one."""

    shelf.allow(copies="better")
    songs = [
        shelf.arrives(f"Coastlines/{n} old.mp3", title, n) for n, title in enumerate(SONGS[:3], 1)
    ]
    (songs[0].parent / "list.m3u8").write_bytes(b"1 old.mp3\n3 old.mp3\n")
    before = everything(shelf)
    shelf.check()
    assert {shelf.said()[song.name] for song in songs} == {("filed", "")}
    filed = [path for path in everything(shelf) if path.endswith("m3u8")]
    assert filed == [f"Music/{NEW}/list.m3u8"]
    place = shelf.world.base / filed[0]
    named = [(place.parent / line).resolve() for line in place.read_text("utf-8").splitlines()]
    assert named == [
        (shelf.world.music / NEW / f"{n:02d} - {SONGS[n - 1]}.mp3").resolve() for n in (1, 3)
    ]
    if one is None:
        assert take_back(shelf.world, songs[0])["status"] == "undone"
        assert everything(shelf) == before
    else:  # one song of the run
        line = shelf.world.row(songs[one])
        shown = run.undo_preview(shelf.service, run_id=line.run_id, song=line.path)
        done = run.undo_execute(shelf.service, confirmation_id=shown["confirmation_id"])
        assert done["status"] == "undone"
        assert songs[one].read_bytes() == before[f"Inbox/Coastlines/{songs[one].name}"]
        # Its playlist went to the library with the last song, and keeps the line of this one.
        assert len(done.get("playlists_left", ())) == (1 if one == 0 else 0)


@pytest.mark.parametrize(
    ("name", "lines"),
    [
        ("list.m3u8", b"1 old.mp3\n\xff\xfe\x80\x81.mp3\n"),
        ("list.m3u", b"1 old.mp3\n\x81\x8d\x8f.mp3\n"),
        ("list.m3u8", b"1 old.mp3\n\x00\x00\x00\n"),
    ],
)
def test_a_damaged_playlist_beside_the_songs_holds_none_of_them_up(
    shelf: Shelf, name: str, lines: bytes
) -> None:
    """It stays in the Inbox folder as it is, and Undo finds it there."""

    shelf.allow(copies="better")
    songs = [
        shelf.arrives(f"Coastlines/{n} old.mp3", title, n) for n, title in enumerate(SONGS[:3], 1)
    ]
    (songs[0].parent / name).write_bytes(lines)
    before = everything(shelf)
    shelf.check()
    assert {shelf.said()[song.name] for song in songs} == {("filed", "")}
    assert everything(shelf)[f"Inbox/Coastlines/{name}"] == lines
    assert take_back(shelf.world, songs[0])["status"] == "undone"
    assert everything(shelf) == before


def test_a_copy_and_its_lyrics_come_back_in_the_row_of_their_removal(shelf: Shelf) -> None:
    """Undo of an Inbox run restores them one after the other. Each joins its own removal."""
    from beatneat.application.activity_feed import find_entry, read_activity

    factory = shelf.service.session_factory
    old, song = pair(shelf)
    old.with_suffix(".lrc").write_text("[00:01]Harbor", "utf-8")
    before = everything(shelf)
    shelf.allow()
    shelf.check()
    assert shelf.said() == {song.name: ("filed", "")}

    def removals() -> list[Any]:
        found = read_activity(factory, activity_filter="everything").entries
        rows = [entry for entry in found if entry.journal == "recovery"]
        assert all(find_entry(factory, entry.key) == entry for entry in rows)
        return rows

    (gone,) = removals()
    assert gone.count == 2
    assert take_back(shelf.world, song)["status"] == "undone"
    assert everything(shelf) == before
    (back,) = removals()
    assert (back.key, back.count) == (gone.key, 2)
    assert back.change is not None and back.change.is_undo
