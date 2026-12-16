"""0.8.64: Check for new playlists, the moving songs' folders, Skip, one check at a time, and
Playlists to catch up.

Apply checks only the moving songs' own folders and their ancestors.
A whole check of every library folder runs in the background (or when the setting
says); an Apply asks only each moving song's folder and the folders above it while the last
whole check is younger than 24 hours, and uses the index for the rest. A playlist added
elsewhere since that check is found by the next whole check and offered as a playlist to catch
up, with a preview and a click.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application import playlist_check
from beatneat.application import playlist_file_updates as updates
from beatneat.application import playlist_index as index_module
from beatneat.application.playlist_check import (
    BACKGROUND_INTERVAL_SECONDS,
    RETRY_SECONDS,
    START_UP_SETTLE_SECONDS,
    CheckSchedule,
    age_words,
    check_mode,
    checks_enabled,
    known_from_words,
    run_whole_check,
    skip_note,
)
from beatneat.application.playlist_index import (
    WHOLE_CHECK_FRESH_SECONDS,
    PlaylistCheckBusy,
    PlaylistIndex,
    PlaylistSearch,
    PlaylistSearchPaused,
    _Store,
    folder_key,
)
from beatneat.config import UserSettings
from beatneat.domain.playlist_files import PlaylistEntryKeys
from beatneat.domain.scope import ScanRoot
from beatneat.filesystem.folder_listing import ListedEntry, list_folder, stat_entry

_NS = 1_000_000_000
_DAY_NS = 86_400 * _NS


class _Clock:
    """A clock the test moves (every stamp counts as settled: a day ahead of the files)."""

    def __init__(self) -> None:
        self.now = time.time_ns() + _DAY_NS

    def __call__(self) -> int:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += int(seconds * _NS)


class _Counted:
    def __init__(self) -> None:
        self.listed: list[str] = []
        self.stats: list[str] = []
        self._lock = threading.Lock()

    def lister(self, path: str):  # type: ignore[no-untyped-def]
        with self._lock:
            self.listed.append(path)
        return list_folder(path)

    def stat(self, path: str):  # type: ignore[no-untyped-def]
        with self._lock:
            self.stats.append(path)
        return stat_entry(path)

    def clear(self) -> None:
        self.listed.clear()
        self.stats.clear()


def _index(
    tmp_path: Path,
    counted: _Counted,
    clock: _Clock,
    *,
    moves: dict[str, object] | None = None,
) -> PlaylistIndex:
    record = moves if moves is not None else {}

    def moves_since(sequence: int | None) -> tuple[int | None, dict[str, str]]:
        record.setdefault("asked", []).append(sequence)  # type: ignore[union-attr]
        latest = record.get("latest")
        moved = record.get("moved", {})
        return latest, ({} if sequence is None else dict(moved))  # type: ignore[arg-type]

    return PlaylistIndex(
        _Store(tmp_path / "inventory.playlist-index.sqlite3"),
        lister=counted.lister,
        stat=counted.stat,
        clock_ns=clock,
        moves_since=moves_since,
    )


def _library(tmp_path: Path) -> tuple[Path, Path]:
    library = tmp_path / "Library"
    for artist in range(4):
        for album in range(3):
            (library / f"Artist {artist}" / f"Album {album}").mkdir(parents=True)
    return library, library / "Artist 1" / "Album 2" / "Old Song.mp3"


def _names(review: updates.PlaylistReview) -> list[str]:
    return sorted(edit.path.name for edit in review.edits)


def _keys(paths: list[str]) -> set[str]:
    return {folder_key(path) for path in paths}


def test_an_apply_checks_only_the_moving_songs_folders_after_a_recent_whole_check(
    tmp_path: Path,
) -> None:
    library, source = _library(tmp_path)
    album = source.parent
    (album / "Album.m3u8").write_text("Old Song.mp3\n", encoding="utf-8")
    roots = (ScanRoot(library),)
    counted, clock = _Counted(), _Clock()
    index = _index(tmp_path, counted, clock)
    index.refresh(roots)
    index.refresh(roots)
    assert index.whole_check_ns() is not None
    # After the whole check: one playlist added in the moving song's own folder, one elsewhere.
    (album / "New.m3u").write_text("Old Song.mp3\n", encoding="utf-8")
    elsewhere = library / "Artist 3" / "Album 0" / "Elsewhere.m3u"
    elsewhere.write_text("../../Artist 1/Album 2/Old Song.mp3\n", encoding="utf-8")
    counted.clear()

    search = PlaylistSearch(index, check_mode="background")
    assert search.targeted
    review = updates.plan_playlist_review(
        roots, {source: source.with_name("New Song.mp3")}, search=search
    )

    # The own folder's new playlist is found; the one elsewhere waits for the next whole check.
    assert _names(review) == ["Album.m3u8", "New.m3u"]
    chain = _keys([str(library), str(library / "Artist 1"), str(album)])
    stamped_folders = {key for key in _keys(counted.stats) if not key.endswith((".m3u", ".m3u8"))}
    assert stamped_folders == chain
    assert _keys(counted.listed) <= chain
    facts = index.last_apply_search
    assert facts is not None and facts.targeted and not facts.skipped
    assert facts.whole_check_ns == index.whole_check_ns()


def test_before_each_apply_and_an_old_or_missing_whole_check_check_every_folder(
    tmp_path: Path,
) -> None:
    library, source = _library(tmp_path)
    roots = (ScanRoot(library),)
    changes: dict[Path, Path | None] = {source: source.with_name("New Song.mp3")}
    counted, clock = _Counted(), _Clock()
    index = _index(tmp_path, counted, clock)
    every = 1 + 4 + 12

    # Never checked: the Apply checks the whole library first, as before 0.8.64.
    updates.plan_playlist_review(roots, changes, search=PlaylistSearch(index, check_mode="manual"))
    assert index.whole_check_ns() is not None
    assert index.last_apply_search is not None and not index.last_apply_search.targeted

    # Before each Apply: the whole library, whatever the age.
    counted.clear()
    updates.plan_playlist_review(
        roots, changes, search=PlaylistSearch(index, check_mode="each_apply")
    )
    assert len(_keys(counted.stats)) >= every

    # Older than 24 hours: the whole check first.
    clock.advance(WHOLE_CHECK_FRESH_SECONDS + 60)
    counted.clear()
    before = index.whole_check_ns()
    updates.plan_playlist_review(
        roots, changes, search=PlaylistSearch(index, check_mode="background")
    )
    assert len(_keys(counted.stats)) >= every
    assert index.whole_check_ns() != before


def test_skip_ends_the_whole_check_and_uses_the_playlists_known_from_the_last_one(
    tmp_path: Path,
) -> None:
    library, source = _library(tmp_path)
    album = source.parent
    (album / "Album.m3u8").write_text("Old Song.mp3\n", encoding="utf-8")
    roots = (ScanRoot(library),)
    counted, clock = _Counted(), _Clock()
    index = _index(tmp_path, counted, clock)
    index.refresh(roots)
    previous = index.whole_check_ns()
    clock.advance(WHOLE_CHECK_FRESH_SECONDS + 60)
    heard: list[int | None] = []
    search = PlaylistSearch(
        index,
        check_mode="background",
        skip=lambda: True,
        on_whole_check=heard.append,
    )

    review = updates.plan_playlist_review(
        roots, {source: source.with_name("New Song.mp3")}, search=search
    )

    assert heard == [previous]
    assert _names(review) == ["Album.m3u8"]
    facts = index.last_apply_search
    assert facts is not None and facts.skipped and facts.targeted
    # The skipped check is not a whole check: the next Apply checks every folder again.
    assert index.whole_check_ns() == previous


def test_skip_is_not_offered_without_a_previous_whole_check(tmp_path: Path) -> None:
    library, source = _library(tmp_path)
    counted, clock = _Counted(), _Clock()
    index = _index(tmp_path, counted, clock)
    heard: list[int | None] = []
    asked: list[bool] = []

    def skip() -> bool:
        asked.append(True)
        return True

    search = PlaylistSearch(index, check_mode="background", skip=skip, on_whole_check=heard.append)
    updates.plan_playlist_review(
        (ScanRoot(library),), {source: source.with_name("New Song.mp3")}, search=search
    )

    assert heard == [None] and asked == []
    assert index.whole_check_ns() is not None


def test_one_whole_check_at_a_time_across_processes(tmp_path: Path) -> None:
    library, source = _library(tmp_path)
    roots = (ScanRoot(library),)
    clock = _Clock()
    desktop = _index(tmp_path, _Counted(), clock)
    desktop.refresh(roots)
    server = _index(tmp_path, _Counted(), clock)
    store = _Store(tmp_path / "inventory.playlist-index.sqlite3")
    # The desktop's check holds the claim.
    assert store.claim("desktop", clock(), 60) is None

    # A background check of the server does not run beside it.
    with pytest.raises(PlaylistCheckBusy):
        server.refresh(roots, background=True)
    # An Apply waits for it, and asks it to step aside; Skip ends the wait.
    clock.advance(WHOLE_CHECK_FRESH_SECONDS + 60)
    assert store.claim("desktop", clock(), 60) is None
    heard: list[int | None] = []
    search = PlaylistSearch(
        server, check_mode="background", skip=lambda: True, on_whole_check=heard.append
    )
    updates.plan_playlist_review(roots, {source: source.with_name("New.mp3")}, search=search)
    assert server.last_apply_search is not None and server.last_apply_search.skipped
    # Review's line offers Skip during the wait too ("use the playlists known from ...").
    assert heard == [desktop.whole_check_ns()]
    assert store.yield_requested_after(0)
    # A claim left by a process that ended runs out.
    clock.advance(120)
    server.refresh(roots, background=True)
    assert server.whole_check_ns() is not None
    store.close()


def test_a_background_check_steps_aside_for_an_apply_and_keeps_what_it_checked(
    tmp_path: Path,
) -> None:
    library, _source = _library(tmp_path)
    roots = (ScanRoot(library),)
    counted, clock = _Counted(), _Clock()
    index = _index(tmp_path, counted, clock)
    index._waiting = 1  # an Apply of this process waits for the index
    try:
        with pytest.raises(PlaylistSearchPaused):
            index.refresh(roots, background=True)
    finally:
        index._waiting = 0
    assert index.whole_check_ns() is None
    index.refresh(roots, background=True)
    assert index.whole_check_ns() is not None


def test_a_whole_check_records_playlists_that_still_name_a_moved_songs_old_place(
    tmp_path: Path,
) -> None:
    library, source = _library(tmp_path)
    roots = (ScanRoot(library),)
    lists = library / "Artist 3" / "Album 0"
    moves: dict[str, object] = {"latest": 5}
    counted, clock = _Counted(), _Clock()
    index = _index(tmp_path, counted, clock, moves=moves)
    # An older playlist that names the old place before the move is not new: it is left alone.
    (lists / "Kept.m3u").write_text("../../Artist 1/Album 2/Old Song.mp3\n", encoding="utf-8")
    index.refresh(roots)
    assert moves["asked"] == [None]  # a new index looks up the recent moves
    # The song moves (History row 6); a playlist naming its old place is added elsewhere.
    moved = source.with_name("New Song.mp3")
    moves.update(latest=6, moved={str(source): str(moved)})
    (lists / "Late.m3u").write_text("../../Artist 1/Album 2/Old Song.mp3\n", encoding="utf-8")
    clock.advance(10)

    index.refresh(roots)

    # 0.8.64 (T1014b): every page at the save (the second read finds no more).
    assert moves["asked"] == [None, 5, 6]
    listed = index.catch_up()
    assert [Path(record.path).name for _key, record in listed] == ["Late.m3u"]
    assert listed[0][1].old_paths == (str(source),)
    # The record was looked at: the next whole check asks only for later moves.
    moves.update(latest=6, moved={})
    index.refresh(roots)
    assert moves["asked"] == [None, 5, 6, 6]
    assert len(index.catch_up()) == 1
    # A new process reads the list from the cache file.
    again = _index(tmp_path, _Counted(), clock, moves=moves)
    assert [Path(record.path).name for _key, record in again.catch_up()] == ["Late.m3u"]
    index.forget_catch_up([listed[0][0]])
    assert index.catch_up() == ()


def test_the_schedule_follows_the_setting() -> None:
    now_ns = time.time_ns()
    schedule = CheckSchedule(started=0.0)
    settled = START_UP_SETTLE_SECONDS + 1
    # Never during start-up; never in the manual modes.
    assert schedule.due("background", now=1.0, whole_check_ns=None, now_ns=now_ns) is None
    for mode in ("each_apply", "manual"):
        assert schedule.due(mode, now=settled, whole_check_ns=None, now_ns=now_ns) is None
    assert schedule.due("background", now=settled, whole_check_ns=None, now_ns=now_ns) == (
        "start-up"
    )
    assert schedule.due("app_open", now=settled, whole_check_ns=None, now_ns=now_ns) == "start-up"
    # A check that could not finish is tried again later.
    schedule.finished("paused", now=settled)
    assert schedule.due("background", now=settled + 1, whole_check_ns=None, now_ns=now_ns) is None
    later = settled + RETRY_SECONDS + 1
    assert schedule.due("background", now=later, whole_check_ns=None, now_ns=now_ns) == "start-up"
    # Done: every 6 hours in the background, never again once opened.
    schedule.finished("done", now=later)
    fresh = now_ns - 60 * _NS
    old = now_ns - int(BACKGROUND_INTERVAL_SECONDS + 60) * _NS
    assert schedule.due("background", now=later, whole_check_ns=fresh, now_ns=now_ns) is None
    assert schedule.due("background", now=later, whole_check_ns=old, now_ns=now_ns) == (
        "every 6 hours"
    )
    assert schedule.due("app_open", now=later, whole_check_ns=old, now_ns=now_ns) is None
    # Cancel: the next background check waits a whole interval.
    schedule.finished("cancelled", now=later)
    assert (
        schedule.due("background", now=later + RETRY_SECONDS + 1, whole_check_ns=old, now_ns=now_ns)
        is None
    )
    after = later + BACKGROUND_INTERVAL_SECONDS + 1
    assert schedule.due("background", now=after, whole_check_ns=old, now_ns=now_ns) == (
        "every 6 hours"
    )
    # Another window's check counts as this one's start-up check.
    other = CheckSchedule(started=0.0)
    other.finished("busy", now=settled)
    assert other.ran_at_start


def test_the_words_people_read() -> None:
    now = time.time_ns()
    assert age_words(None) == "Playlists not checked yet"
    assert age_words(now - 20 * _NS, now) == "Playlists last checked just now"
    assert age_words(now - 5 * 60 * _NS, now) == "Playlists last checked 5 min ago"
    assert age_words(now - 2 * 3600 * _NS, now) == "Playlists last checked 2 h ago"
    assert age_words(now - 3 * 86_400 * _NS, now) == "Playlists last checked 3 days ago"
    assert known_from_words(now).startswith("use the playlists known from ")
    assert skip_note(now).startswith(
        "Playlists: skipped the check of every folder and used the playlists known from "
    )
    assert skip_note(None) == "Playlists: skipped the check of every folder."
    for text in (age_words(now), known_from_words(now), skip_note(now)):
        assert "_" not in text and "index" not in text


def test_the_setting_and_its_defaults() -> None:
    settings = UserSettings()
    assert settings.playlist_index_check_mode == "background"
    assert check_mode(settings) == "background"
    assert checks_enabled(settings) == (
        settings.playlist_files_follow_changes and settings.playlist_index_enabled
    )
    off = UserSettings(playlist_index_enabled=False)
    assert not checks_enabled(off)
    assert playlist_check.CHECK_MODE_LABELS["each_apply"] == "Before each Apply"
    with pytest.raises(ValueError):
        UserSettings(playlist_index_check_mode="sometimes")  # type: ignore[arg-type]


def test_a_whole_check_says_when_it_cannot_run(tmp_path: Path) -> None:
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    off = run_whole_check(factory, UserSettings(playlist_index_enabled=False))
    assert off.state == "off"
    on = UserSettings(playlist_files_follow_changes=True, playlist_index_enabled=True)
    assert run_whole_check(factory, on).state == "no_folders"


def test_scans_check_the_whole_library_in_the_background_modes(tmp_path: Path) -> None:
    from beatneat.application.scan_service import ScanService
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    def inspector(path: Path) -> object:
        raise AssertionError(path)

    def service(**values: object) -> ScanService:
        settings = UserSettings(
            playlist_files_follow_changes=True, playlist_index_enabled=True, **values
        )
        return ScanService.for_settings(factory, settings, inspector=inspector)

    assert service()._playlist_check_after_scan
    assert service(playlist_index_check_mode="manual")._playlist_check_after_scan
    assert not service(playlist_index_check_mode="each_apply")._playlist_check_after_scan


def test_the_saved_setting_chooses_the_search(tmp_path: Path) -> None:
    from beatneat.application.playlist_index import (
        forget_playlist_indexes,
        playlist_search_for,
    )
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    forget_playlist_indexes()
    try:
        search = playlist_search_for(factory, UserSettings(playlist_index_check_mode="app_open"))
        assert search.check_mode == "app_open" and search.targeted
        each = playlist_search_for(factory, UserSettings(playlist_index_check_mode="each_apply"))
        assert not each.targeted
        off = playlist_search_for(
            factory,
            UserSettings(playlist_index_enabled=False, playlist_index_check_mode="background"),
        )
        assert not off.targeted
        assert index_module.WHOLE_CHECK_FRESH_SECONDS == 24 * 3600
    finally:
        forget_playlist_indexes()


def test_the_moving_folders_stop_at_the_library_root(tmp_path: Path) -> None:
    library, source = _library(tmp_path)
    targets = index_module._moving_folders([ScanRoot(library)], {source: None})
    assert targets == _keys([str(library), str(library / "Artist 1"), str(source.parent)])
    outside = index_module._moving_folders([ScanRoot(library)], {tmp_path / "x.mp3": None})
    assert outside == frozenset()


def test_the_windows_status_reads_never_wait_or_load_every_folder(tmp_path: Path) -> None:
    library, _source = _library(tmp_path)
    roots = (ScanRoot(library),)
    clock = _Clock()
    checker = _index(tmp_path, _Counted(), clock)
    checker.refresh(roots)
    window = _index(tmp_path, _Counted(), clock)

    # Another window's check is read from the cache file's summary, not its folders.
    assert window.whole_check_ns() == checker.whole_check_ns() is not None
    assert window.catch_up() == ()
    assert window._state.folders == {}

    # While a search holds the index, the last value is returned at once.
    window._lock.acquire()
    try:
        started = time.monotonic()
        assert window.whole_check_ns() is None and window.catch_up() == ()
        assert time.monotonic() - started < 0.04
    finally:
        window._lock.release()


class _Tree:
    """An in-memory library below a real root folder: each folder's listing and each entry's own
    stamp, which can disagree (a parent's listing that lags behind a change)."""

    def __init__(self, root: Path) -> None:
        self.root = os.fspath(root.absolute())
        self.old = time.time_ns() - 30 * _DAY_NS
        self.listings: dict[str, list[ListedEntry]] = {self.root: []}
        self.own: dict[str, ListedEntry] = {
            self.root: ListedEntry(root.name, True, False, False, 0, self.old, self.old, 1)
        }
        self.listed: list[str] = []
        self.stats: list[str] = []
        self._ids = 1

    def _add(self, parent: str, name: str, *, folder: bool) -> str:
        self._ids += 1
        path = os.path.join(parent, name)
        entry = ListedEntry(
            name, folder, not folder, False, 0 if folder else 9, self.old, self.old, self._ids
        )
        self.own[path] = entry
        self.listings[parent].append(entry)
        if folder:
            self.listings[path] = []
        return path

    def folder(self, parent: str, name: str) -> str:
        return self._add(parent, name, folder=True)

    def playlist(self, parent: str, name: str) -> str:
        return self._add(parent, name, folder=False)

    def touch(self, path: str, *, listing_too: bool) -> None:
        """``path`` changed: its own stamp moves on, and its parent's listing unless it lags."""

        entry = self.own[path]
        moved = replace(
            entry, modified_ns=entry.modified_ns + _NS, changed_ns=entry.changed_ns + _NS
        )
        self.own[path] = moved
        if listing_too:
            parent = os.path.dirname(path)
            self.listings[parent] = [
                moved if item.name == entry.name else item for item in self.listings[parent]
            ]

    def lister(self, path: str) -> list[ListedEntry]:
        self.listed.append(path)
        return list(self.listings[path])

    def stat(self, path: str) -> ListedEntry:
        self.stats.append(path)
        return self.own[path]

    def clear(self) -> None:
        self.listed.clear()
        self.stats.clear()


def test_background_checks_take_stamps_from_listings_and_an_applys_checks_ask_each_folder(
    tmp_path: Path,
) -> None:
    library = tmp_path / "Library"
    library.mkdir()
    tree = _Tree(library)
    artist_a, artist_b = tree.folder(tree.root, "A"), tree.folder(tree.root, "B")
    album_a1, album_a2 = tree.folder(artist_a, "A1"), tree.folder(artist_a, "A2")
    album_b1 = tree.folder(artist_b, "B1")
    tree.playlist(album_a1, "list.m3u8")
    index = PlaylistIndex(
        _Store(tmp_path / "inventory.playlist-index.sqlite3"),
        lister=tree.lister,
        stat=tree.stat,
        reader=lambda _path: PlaylistEntryKeys(True),
    )
    roots = (ScanRoot(library),)
    index.refresh(roots)  # the first check lists every folder
    tree.clear()

    # A background check: the root and the playlist of a folder it did not list are asked; the
    # folders with subfolders are listed, and their listings give every other stamp.
    index.refresh(roots, background=True)
    assert sorted(tree.stats) == sorted([tree.root, os.path.join(album_a1, "list.m3u8")])
    assert sorted(tree.listed) == sorted([tree.root, artist_a, artist_b])

    # A change its parent's listing shows is found.
    tree.playlist(album_b1, "new.m3u8")
    tree.touch(album_b1, listing_too=True)
    index.refresh(roots, background=True)
    assert index.playlist_count == 2

    # One the listing does not show yet waits for the next check; a whole check an Apply waits
    # on asks every folder for its own stamp and finds it.
    tree.playlist(album_a2, "late.m3u8")
    tree.touch(album_a2, listing_too=False)
    index.refresh(roots, background=True)
    assert index.playlist_count == 2
    tree.clear()
    index.refresh(roots)
    assert index.playlist_count == 3
    folders = {tree.root, artist_a, artist_b, album_a1, album_a2, album_b1}
    assert folders <= set(tree.stats)
    index.close()
