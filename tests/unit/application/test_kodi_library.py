"""Kodi's Test, read-only Check, history copy, Clean on request and cover refresh (0.8.63)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Any

import pytest
from sqlalchemy import text
from tests.fake_kodi import FakeKodi, FakeLibrary, wrap_music

from beatneat.application.kodi_follow_up import KodiFollowUp, ScanTiming
from beatneat.application.kodi_library import KodiLibrary
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import normalize_path

pytestmark = pytest.mark.allow_loopback
SERVER_ROOT = "smb://nas/Music"
FAST = ScanTiming(idle=3.0, start=0.2, finish=3.0, appear=0.5, poll=0.02)


class Password:
    def resolve(self, _reference: str) -> str:
        return "test-password"


@dataclass
class Setup:
    library: KodiLibrary
    follow_up: KodiFollowUp
    engine: Any
    local: Path
    values: dict[str, Any]
    files: set[str] = field(default_factory=set)
    folders: set[str] = field(default_factory=set)

    def local_path(self, *parts: str) -> str:
        return str(self.local.joinpath(*parts))

    def server_path(self, *parts: str) -> str:
        return "/".join((SERVER_ROOT, *parts))

    def inventory(self, *parts_list: tuple[str, ...]) -> None:
        with self.engine.begin() as connection:
            for parts in parts_list:
                path = self.local.joinpath(*parts)
                self.files.add(str(path))
                connection.execute(
                    text(
                        "INSERT INTO inventory_records (path, normalized_path, filename, "
                        "size_bytes, modified_time_ns, status, discovered_at, artwork_count) "
                        "VALUES (:path, :key, :file, 10, 1, 'ok', :at, 0)"
                    ),
                    {
                        "path": str(path),
                        "key": normalize_path(path),
                        "file": path.name,
                        "at": datetime.now(UTC),
                    },
                )


def _setup(tmp_path: Path, fakes: list[FakeKodi], **settings: Any) -> Setup:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    local = tmp_path / "Music"
    names = ["Living room", "Bedroom"] if len(fakes) > 1 else [""]
    values: dict[str, Any] = {
        "media_server_kodi": [
            {
                "enabled": True,
                "name": names[index],
                "url": fake.url,
                "username": "kodi",
                "mappings": [{"local_root": str(local), "server_root": SERVER_ROOT}],
            }
            for index, fake in enumerate(fakes)
        ],
        **settings,
    }
    files: set[str] = set()
    folders: set[str] = {str(local)}

    def read() -> UserSettings:
        return UserSettings.model_validate(values)

    def names(folder: str) -> set[str] | None:
        """One look into a folder: the files in it, or None when it isn't there."""

        found = {Path(path).name for path in files if str(Path(path).parent) == folder}
        return found if found or folder in folders else None

    follow_up = KodiFollowUp(
        factory,
        read,
        credentials=Password(),
        pace=lambda _per_second: None,
        folder_exists=lambda path: path in folders,
        file_exists=lambda path: path in files,
        folder_names=names,
        timing=FAST,
    )
    library = KodiLibrary(follow_up, factory, read)
    return Setup(library, follow_up, engine, local, values, files, folders)


@pytest.fixture
def fake() -> Iterator[FakeKodi]:
    server = FakeKodi().start()
    server.library.sources = [SERVER_ROOT + "/"]
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def setup(tmp_path: Path, fake: FakeKodi) -> Iterator[Setup]:
    built = _setup(tmp_path, [fake])
    try:
        yield built
    finally:
        built.engine.dispose()


def test_the_test_reads_the_version_and_suggests_a_mapping(setup: Setup, fake: FakeKodi) -> None:
    setup.inventory(("Artist", "Album", "01 - One.mp3"), ("Artist", "Album", "02 - Two.mp3"))
    with setup.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
                "VALUES (:path, :key, 1, 1)"
            ),
            {"path": str(setup.local), "key": normalize_path(setup.local)},
        )
    fake.library.add(setup.server_path("Artist", "Album", "01 - One.mp3"))
    fake.library.add(setup.server_path("Artist", "Album", "02 - Two.mp3"))
    result = setup.library.test_connection()
    assert result["status"] == "ok", result
    assert result["version"]["state"] == "tested" and result["version"]["interface"] == "13.5.0"
    assert result["suggested_mapping"] == {
        "local_root": str(setup.local),
        "server_root": SERVER_ROOT,
        "samples": 2,
        "saved": False,
    }
    assert result["notes"] == []  # 127.0.0.1 is this computer
    assert fake.violations == []


def test_a_refused_password_and_a_closed_kodi_are_told_apart(setup: Setup, fake: FakeKodi) -> None:
    fake.users = {"kodi": "another"}
    assert setup.library.test_connection()["status"] == "credential_rejected"
    fake.close()
    assert setup.library.test_connection()["status"] == "not_answering"


def test_the_check_reports_settings_counts_and_samples_read_only(
    setup: Setup, fake: FakeKodi
) -> None:
    setup.inventory(("A", "01.mp3"), ("A", "02.mp3"), ("A", "03.mp3"))
    fake.library.add(setup.server_path("A", "01.mp3"))
    fake.library.add(setup.server_path("A", "02.mp3"))
    fake.library.add(setup.server_path("A", "gone.mp3"))
    fake.library.add("nfs://other/Music/x.mp3")
    fake.settings["musiclibrary.updateonstartup"] = True
    fake.settings["services.esallinterfaces"] = True
    fake.library.sources = [SERVER_ROOT + "/", "nfs://other/Music/"]
    fake.library.offline = {"nfs://other/"}
    report = setup.library.check()
    assert report["status"] == "warning"
    assert report["counts"] == {
        "songs": 4,
        "songs_read": 4,
        "matched": 2,
        "files_gone": 1,
        "files_not_read": 0,
        "not_in_library": 0,
        "outside_mapped_folders": 1,
        "missing_in_kodi": 1,
    }
    assert report["samples"]["files_gone"] == [setup.local_path("A", "gone.mp3")]
    assert report["samples"]["missing_in_kodi"] == [setup.local_path("A", "03.mp3")]
    assert report["settings"] == {
        "update_library_on_startup": True,
        "remote_control_from_other_systems": True,
    }
    # 0.8.64 (finding 1): Kodi's refusal to list a folder says only that BeatNeat can't tell;
    # the unmapped source isn't missing, just not checked from here.
    sources = report["sources"]
    assert (sources["count"], sources["kodi_lists_folders"], sources["missing"]) == (2, False, [])
    assert [
        (row["path"], row["kodi"], row["library"], row["here"]) for row in sources["details"]
    ] == [
        (SERVER_ROOT + "/", "listed", "listed", "reachable"),
        ("nfs://other/Music/", "cant_tell", "listed", "unmapped"),
    ]
    assert "didn't let BeatNeat look into 1 of its music source folders" in " ".join(
        report["notes"]
    )
    words = " ".join(report["warnings"])
    assert '"Update library on startup" is on' in words
    assert "port 9090" in words and "whose files are gone" in words
    assert "can't reach" not in words and "unreachable" not in words
    assert not any(name in words for name in ("musiclibrary", "esallinterfaces", "kodi_"))
    changes = {"AudioLibrary.SetSongDetails", "AudioLibrary.Scan", "AudioLibrary.Clean"}
    assert not any(method in changes for method, _params in fake.requests)
    assert fake.violations == []


def _kodi_22(fake: FakeKodi) -> None:
    """Kodi 22.0 RC2 as the real install answered (2026-11-29): interface 13.2000.0, and -32602
    for every file-system path Files.GetDirectory is asked about."""

    fake.interface, fake.version = (13, 2000, 0), (22, 0)
    fake.refuse_file_paths = True


def _one_song_on_disk(setup: Setup, fake: FakeKodi) -> None:
    """A song of the source that is on disk here: a source none of whose songs is on disk looks
    missing, and refuses the Clean (0.8.64, finding 1)."""

    setup.inventory(("A", "01.mp3"))
    fake.library.add(setup.server_path("A", "01.mp3"))


def test_kodi_22_s_check_says_plainly_it_doesn_t_let_mp3_cleaner_look_into_folders(
    setup: Setup, fake: FakeKodi
) -> None:
    _kodi_22(fake)
    setup.inventory(("A", "01.mp3"))
    fake.library.add(setup.server_path("A", "01.mp3"))
    report = setup.library.check()
    assert report["status"] == "clear", report["warnings"]
    assert report["sources"]["kodi_lists_folders"] is False
    assert report["sources"]["missing"] == []
    [row] = report["sources"]["details"]
    assert (row["kodi"], row["library"], row["here"], row["songs"]) == (
        "cant_tell",
        "listed",
        "reachable",
        1,
    )
    assert (
        "Kodi doesn't let BeatNeat look into its folders, so BeatNeat checks its music "
        "sources from this computer instead: each one's folder here, and its songs on disk."
    ) in report["notes"]
    assert not any("reach" in warning for warning in report["warnings"])
    assert any(
        params.get("directory") == "musicdb://sources/1/"
        for params in fake.calls("Files.GetDirectory")
    )


def test_a_named_device_is_called_by_its_own_name_in_every_check_message(
    setup: Setup, fake: FakeKodi
) -> None:
    """0.8.64: "Test Kodi doesn't let ...", never "Kodi (Test Kodi) doesn't let ..."."""

    import json

    _kodi_22(fake)
    setup.values["media_server_kodi"][0]["name"] = "Test Kodi"
    _one_song_on_disk(setup, fake)
    report = setup.library.check("Test Kodi")
    assert report["status"] == "clear", report["warnings"]
    assert report["message"] == "Test Kodi matches BeatNeat's library."
    assert report["notes"][0].startswith("Test Kodi doesn't let BeatNeat look into its folders")
    assert (
        "Test Kodi: Playlist folder is blank, so its playlist files are only reported."
        in (report["notes"])
    )
    assert "Kodi (Test Kodi)" not in json.dumps(report)
    assert "Kodi: Kodi" not in json.dumps(report)
    fake.settings["musiclibrary.updateonstartup"] = True
    warned = setup.library.check("Test Kodi")
    assert warned["warnings"][0].startswith('Test Kodi\'s "Update library on startup" is on.')


def test_a_source_kodi_s_own_library_no_longer_knows_refuses_the_clean(
    setup: Setup, fake: FakeKodi
) -> None:
    """Bus 0124: musicdb://sources/<id>/ must answer for a source that has songs (it does on
    the real Kodi 22.0 RC2)."""

    _kodi_22(fake)
    _one_song_on_disk(setup, fake)
    fake.library.add(setup.server_path("B", "gone.mp3"))
    del fake.library.disk[setup.server_path("B", "gone.mp3")]
    fake.unknown_sources = {1}
    reason = f"Kodi's own library no longer knows its music source {SERVER_ROOT}/."
    report = setup.library.check()
    assert report["sources"]["unknown_to_library"] == [SERVER_ROOT + "/"]
    assert f"{reason} Clean stays refused until it does." in report["warnings"]
    refused = setup.library.preview_clean()
    assert refused["status"] == "refused" and refused["reasons"] == [reason]
    fake.unknown_sources = set()
    assert setup.library.preview_clean()["status"] == "ready"
    assert fake.cleans == 0


def test_a_source_missing_from_this_computer_is_a_warning_and_refuses_the_clean(
    setup: Setup, fake: FakeKodi
) -> None:
    _kodi_22(fake)
    live = SERVER_ROOT + "/Live/"
    lost = SERVER_ROOT + "/Lost/"
    fake.library.sources = [SERVER_ROOT + "/A/", live, lost]
    setup.inventory(("A", "01.mp3"))
    setup.folders.update({setup.local_path("A"), setup.local_path("Lost")})
    fake.library.add(setup.server_path("A", "01.mp3"))
    fake.library.add(setup.server_path("Live", "01.mp3"))  # its folder isn't reachable here
    fake.library.add(setup.server_path("Lost", "01.mp3"))  # none of its songs is on disk
    fake.library.add(setup.server_path("Lost", "02.mp3"))
    report = setup.library.check()
    assert report["sources"]["missing"] == [live, lost]
    assert (
        f"Kodi's music source {live} looks missing: its folder {setup.local_path('Live')} is "
        "not reachable here. Clean stays refused until it is back."
    ) in report["warnings"]
    assert (
        f"Kodi's music source {lost} looks missing: none of its 2 songs are on disk here. "
        "Clean stays refused until it is back."
    ) in report["warnings"]
    refused = setup.library.preview_clean()
    assert refused["status"] == "refused"
    assert refused["reasons"] == [
        f"Kodi's music source {live} looks missing: its folder {setup.local_path('Live')} is "
        "not reachable here.",
        f"Kodi's music source {lost} looks missing: none of its 2 songs are on disk here.",
    ]
    assert fake.cleans == 0


def test_the_check_reads_190000_songs_in_pages_with_its_progress(
    setup: Setup, fake: FakeKodi
) -> None:
    fake.library.add_many(
        [setup.server_path(f"{n // 200:04d}", f"{n:06d}.flac") for n in range(190_000)]
    )
    seen: list[tuple[int, int, str]] = []
    report = setup.library.check(
        progress=lambda done, total, label: seen.append((done, total, label))
    )
    assert report["counts"]["songs"] == 190_000 and report["counts"]["files_gone"] == 190_000
    assert seen[-1] == (190_000, 190_000, "Checking Kodi")
    assert all(total == 190_000 for _done, total, _label in seen)


def test_the_check_says_whether_the_playlist_folder_is_set_reachable_and_has_playlists(
    setup: Setup, fake: FakeKodi, tmp_path: Path
) -> None:
    """0.8.64: the playlist folder is listed once; no playlist is read or changed."""

    report = setup.library.check()
    assert report["playlist_folder"]["state"] == "not_set"
    assert "Kodi: Playlist folder is blank" in " ".join(report["notes"])
    folder = tmp_path / "Kodi" / "playlists" / "music"
    folder.mkdir(parents=True)
    (folder / "Evening.m3u").write_bytes(b"#EXTCPlayListM3U::M3U\n")
    setup.values["media_server_kodi"][0]["playlist_folder"] = str(folder)
    report = setup.library.check()
    assert report["playlist_folder"] == {
        "state": "reachable",
        "folder": str(folder),
        "playlists": 1,
        "smart_playlists": 0,
        "message": "Kodi's playlist folder is reachable and has 1 playlist.",
    }
    assert "Kodi's playlist folder is reachable and has 1 playlist." in report["notes"]
    setup.values["media_server_kodi"][0]["playlist_folder"] = str(tmp_path / "gone")
    report = setup.library.check()
    assert report["playlist_folder"]["state"] == "unreachable"
    assert "Kodi's playlist folder can't be reached from this computer." in report["warnings"]
    assert report["status"] == "warning"
    # A Kodi that does not answer still has its playlist folder reported.
    fake.close()
    closed = setup.library.check()
    assert closed["status"] == "not_answering"
    assert closed["playlist_folder"]["state"] == "unreachable"


def test_the_history_copy_keeps_each_library_once(tmp_path: Path) -> None:
    shared = FakeLibrary()
    first, second = FakeKodi(library=shared).start(), FakeKodi(library=shared).start()
    setup = _setup(tmp_path, [first, second])
    try:
        shared.add(
            setup.server_path("A", "01.mp3"),
            userrating=8,
            playcount=37,
            lastplayed="2026-10-01 20:15:00",
        )
        shared.add(setup.server_path("A", "02.mp3"))  # no history: not kept
        result = setup.library.copy_history()
        assert result["status"] == "completed"
        assert [item["device"] for item in result["devices"]] == ["Living room"]
        view = setup.follow_up.devices()[0]
        row = setup.follow_up.history.lookup(view.scope, setup.local_path("A", "01.mp3"))
        assert row is not None and (row.rating, row.plays) == (8.0, 37)
        assert row.last_played is not None
        assert setup.follow_up.history.lookup(view.scope, setup.local_path("A", "02.mp3")) is None
        assert second.calls("AudioLibrary.GetSongs") == [] or all(
            "filter" not in call for call in second.calls("AudioLibrary.GetSongs")
        )
    finally:
        first.close()
        second.close()
        setup.engine.dispose()


def test_a_paused_history_copy_continues_from_its_checkpoint(setup: Setup, fake: FakeKodi) -> None:
    fake.library.add_many([setup.server_path("A", f"{n:05d}.mp3") for n in range(6_000)])
    for song in fake.library.songs.values():
        song.playcount = 1
    saved: list[dict[str, Any]] = []
    asked = iter([False, True])
    paused = setup.library.copy_history(
        is_cancelled=lambda: next(asked, True),
        save_checkpoint=lambda value: saved.append(dict(value)),
    )
    assert paused["status"] == "stopped"
    finished = setup.library.copy_history(checkpoint=saved[-1])
    assert finished["status"] == "completed" and finished["entry_count"] == 6_000


def test_clean_is_refused_while_a_share_is_offline_here(setup: Setup, fake: FakeKodi) -> None:
    """0.8.64 (finding 1): Kodi's refusal to list a folder is never "unreachable"; what this
    computer sees decides."""

    setup.inventory(("A", "01.mp3"))
    fake.library.add(setup.server_path("A", "01.mp3"))
    fake.library.add(setup.server_path("B", "gone.mp3"))
    setup.folders.clear()  # the folder is not reachable on this computer
    refused = setup.library.preview_clean()
    assert refused["status"] == "refused"
    assert refused["reasons"] == [f"The folder {setup.local} is not reachable here."]
    assert fake.calls("AudioLibrary.Clean") == [] and fake.cleans == 0


def test_kodi_22_s_clean_is_decided_by_what_this_computer_sees(
    tmp_path: Path, fake: FakeKodi
) -> None:
    """Kodi 22 refuses to list every folder (its own sources too): the Clean is not refused for
    that, and the device's name reads "Test Kodi's"."""

    _kodi_22(fake)
    setup = _setup(tmp_path, [fake])
    try:
        setup.values["media_server_kodi"][0]["name"] = "Test Kodi"
        setup.inventory(("A", "01.mp3"))
        fake.library.add(setup.server_path("A", "01.mp3"))
        gone = fake.library.add(setup.server_path("B", "gone.mp3"), playcount=3)
        del fake.library.disk[setup.server_path("B", "gone.mp3")]
        preview = setup.library.preview_clean()
        assert preview["status"] == "ready", preview.get("reasons")
        assert [line["songid"] for line in preview["lines"]] == [gone]
        assert "1 small folder with 1 song" in preview["message"]
        assert "no music source looks missing" not in preview["message"]
        done = setup.library.clean(preview["confirmation_id"])
        assert done["status"] == "completed" and done["beyond_preview"] == 0
        assert done["message"].startswith("Test Kodi's Clean removed 1 song.")
        assert fake.cleans == 1 and gone not in fake.library.songs
    finally:
        setup.engine.dispose()


def test_songs_kodi_s_clean_removed_beyond_the_preview_are_reported(
    setup: Setup, fake: FakeKodi
) -> None:
    """A share Kodi itself can't reach, while this computer can: Kodi 22 can't say so before
    the Clean, so the songs it still lists are counted afterwards."""

    _kodi_22(fake)
    setup.inventory(("A", "01.mp3"), ("C", "01.mp3"))
    fake.library.add(setup.server_path("A", "01.mp3"))
    fake.library.add(setup.server_path("C", "01.mp3"))
    fake.library.add(setup.server_path("B", "gone.mp3"))
    del fake.library.disk[setup.server_path("B", "gone.mp3")]
    preview = setup.library.preview_clean()
    assert preview["status"] == "ready" and preview["count"] == 1
    fake.library.offline = {SERVER_ROOT + "/C/"}  # Kodi alone can't reach it
    done = setup.library.clean(preview["confirmation_id"])
    assert done["status"] == "partial"
    assert (done["removed"], done["kept"], done["beyond_preview"]) == (1, 0, 1)
    assert "also removed 1 song the preview didn't list" in done["message"]
    events = setup.follow_up.journal.events(done["follow_up_id"])
    assert [event.event_type for event in events][-2:] == ["ENTRY_FAILED", "COMPLETED"]


def test_clean_is_refused_for_songs_outside_the_mapped_folders(
    setup: Setup, fake: FakeKodi
) -> None:
    fake.library.add("nfs://other/Music/x.mp3")
    refused = setup.library.preview_clean()
    assert refused["status"] == "refused"
    assert "outside your mapped folders" in refused["message"]


def test_clean_never_runs_when_set_to_never(tmp_path: Path, fake: FakeKodi) -> None:
    setup = _setup(tmp_path, [fake], kodi_clean="never")
    try:
        refused = setup.library.preview_clean()
        assert refused["status"] == "refused" and "Never" in refused["message"]
    finally:
        setup.engine.dispose()


@pytest.mark.parametrize("received", [True, False])
def test_an_interrupted_clean_never_sends_the_request_twice(
    setup: Setup, fake: FakeKodi, monkeypatch: pytest.MonkeyPatch, received: bool
) -> None:
    from beatneat.application.activity_feed import read_activity
    from beatneat.providers.media_server_kodi import KodiClient

    class Interrupted(BaseException):
        pass

    setup.inventory(("A", "01.mp3"))
    fake.library.add(setup.server_path("A", "01.mp3"))
    gone = setup.server_path("B", "gone.mp3")
    fake.library.add(gone)
    del fake.library.disk[gone]
    confirmed = setup.library.preview_clean()["confirmation_id"]
    clean = KodiClient.clean

    def stop(client: KodiClient, support: Any) -> None:
        if received:
            clean(client, support)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(KodiClient, "clean", stop)
        with pytest.raises(Interrupted):
            setup.library.clean(confirmed)
    rows = read_activity(setup.library._factory).entries
    assert any("Kodi may have received" in row.detail for row in rows)
    checked = setup.library.clean(confirmed)
    assert checked["removed"] == int(received)
    assert checked["kept"] == int(not received)
    assert fake.cleans == int(received)


def test_clean_previews_the_exact_songs_and_removes_only_them(setup: Setup, fake: FakeKodi) -> None:
    setup.inventory(("A", "01.mp3"))
    fake.library.add(setup.server_path("A", "01.mp3"), playcount=4)
    gone = fake.library.add(setup.server_path("B", "gone.mp3"), userrating=6, playcount=9)
    del fake.library.disk[setup.server_path("B", "gone.mp3")]
    preview = setup.library.preview_clean()
    assert preview["status"] == "ready" and preview["count"] == 1
    assert preview["lines"] == [
        {
            "action": "remove",
            "songid": gone,
            "file": setup.local_path("B", "gone.mp3"),
            "history": {"rating": 6, "plays": 9, "last_played": ""},
        }
    ]
    assert fake.cleans == 0  # the preview changed nothing
    done = setup.library.clean(preview["confirmation_id"])
    assert done["status"] == "completed" and (done["removed"], done["kept"]) == (1, 0)
    assert fake.cleans == 1 and gone not in fake.library.songs
    events = [event.event_type for event in setup.follow_up.journal.events(done["follow_up_id"])]
    assert events == [
        "STARTED",
        "PREVIEWED",
        "ENTRY_BACKUP",
        "ENTRY_BACKUP",  # request recorded before the call, separate from the answer
        "ENTRY_APPLIED",
        "ENTRY_APPLIED",
        "COMPLETED",
    ]
    backup = setup.follow_up.journal.events(done["follow_up_id"])[2]
    assert backup.details["songs"][0]["history"]["plays"] == 9
    # The Clean is not a waiting change, and it has no Undo.
    assert setup.follow_up.waiting()["items"] == []
    with pytest.raises(ValueError, match="no Undo"):
        setup.follow_up.undo(done["follow_up_id"])
    assert fake.violations == []


def test_the_window_s_clean_preview_names_every_song(setup: Setup, fake: FakeKodi) -> None:
    """Clean has no Undo, so its question names each song; other callers keep the first 100."""

    _one_song_on_disk(setup, fake)
    # A Clean of most of a folder is refused (0.9.9): more songs stay than go.
    kept = [f"{n:03}.mp3" for n in range(130)]
    fake.library.add_many([setup.server_path("C", name) for name in kept])
    setup.files.update(setup.local_path("C", name) for name in kept)
    for n in range(120):
        fake.library.add(setup.server_path("B", f"{n:03}.mp3"))
        del fake.library.disk[setup.server_path("B", f"{n:03}.mp3")]
    short = setup.library.preview_clean()
    assert (short["count"], len(short["lines"]), short["more"]) == (120, 100, 20)
    looked: list[tuple[int, int]] = []
    every = setup.library.preview_clean(
        every_song=True, progress=lambda done, total, _text: looked.append((done, total))
    )
    assert (every["count"], len(every["lines"]), every["more"]) == (120, 120, 0)
    assert len({line["songid"] for line in every["lines"]}) == 120
    # Each folder is listed once: one step for up to 50 of them, counted in songs.
    assert looked == [(0, 251)]
    # The saved preview stays small, and the Clean still keeps every song's history first.
    events = setup.follow_up.journal.events(every["follow_up_id"])
    (kept,) = [event.details["lines"] for event in events if event.event_type == "PREVIEWED"]
    assert len(kept) == 100
    # All of this folder's songs are gone, so the Clean needs its name.
    gone = [item["folder"] for item in every["gone_folders"]]
    assert gone == [str(PurePath(setup.local_path("B", "000.mp3")).parent)]
    done = setup.library.clean(every["confirmation_id"], deleted_folders=gone)
    assert (done["status"], done["removed"]) == ("completed", 120)
    events = setup.follow_up.journal.events(done["follow_up_id"])
    saved = [song for e in events if e.event_type == "ENTRY_BACKUP" for song in e.details["songs"]]
    assert len(saved) == 120


def test_a_stopped_clean_preview_keeps_nothing(setup: Setup, fake: FakeKodi) -> None:
    _one_song_on_disk(setup, fake)
    fake.library.add(setup.server_path("B", "gone.mp3"))
    del fake.library.disk[setup.server_path("B", "gone.mp3")]
    ready = setup.library.preview_clean()
    stopped = setup.library.preview_clean(is_cancelled=lambda: True)
    assert stopped["status"] == "stopped" and "confirmation_id" not in stopped
    # The list before it is as good as it was.
    assert setup.library.clean(ready["confirmation_id"])["removed"] == 1


def test_clean_is_refused_when_the_library_changed_since_the_preview(
    setup: Setup, fake: FakeKodi
) -> None:
    _one_song_on_disk(setup, fake)
    fake.library.add(setup.server_path("B", "gone.mp3"))
    del fake.library.disk[setup.server_path("B", "gone.mp3")]
    preview = setup.library.preview_clean()
    fake.library.add(setup.server_path("B", "also-gone.mp3"))
    del fake.library.disk[setup.server_path("B", "also-gone.mp3")]
    refused = setup.library.clean(preview["confirmation_id"])
    assert refused["status"] == "refused" and "changed since the preview" in refused["message"]
    assert fake.cleans == 0


def test_clean_waits_while_kodi_scans(setup: Setup, fake: FakeKodi) -> None:
    import time

    _one_song_on_disk(setup, fake)
    fake.library.add(setup.server_path("B", "gone.mp3"))
    del fake.library.disk[setup.server_path("B", "gone.mp3")]
    preview = setup.library.preview_clean()
    fake.scanning_until = time.monotonic() + 0.3
    assert setup.library.clean(preview["confirmation_id"])["status"] == "completed"
    assert fake.violations == []  # never sent while Kodi scanned (Kodi would ignore it)


def test_a_shared_device_cleans_through_the_first(tmp_path: Path) -> None:
    shared = FakeLibrary()
    first, second = FakeKodi(library=shared).start(), FakeKodi(library=shared).start()
    setup = _setup(tmp_path, [first, second])
    try:
        refused = setup.library.preview_clean("Bedroom")
        assert refused["status"] == "refused"
        assert "Clean it through Living room." in refused["message"]
    finally:
        first.close()
        second.close()
        setup.engine.dispose()


def test_refreshing_one_cached_picture_uses_the_singular(setup: Setup, fake: FakeKodi) -> None:
    _one_song_on_disk(setup, fake)
    fake.cache(wrap_music(setup.server_path("A", "01.mp3")))
    preview = setup.library.preview_covers(setup.local_path("A"))
    done = setup.library.refresh_covers(preview["confirmation_id"])
    assert done["removed"] == 1
    assert done["message"].startswith("Dropped 1 cached picture.")
    events = setup.follow_up.journal.events(preview["follow_up_ids"][0])
    assert events[0].message.endswith("refresh 1 cached cover.")


def test_a_folder_cover_refresh_previews_what_is_removed(setup: Setup, fake: FakeKodi) -> None:
    setup.inventory(("A", "01.mp3"), ("A", "02.mp3"))
    for name in ("01.mp3", "02.mp3"):
        fake.library.add(setup.server_path("A", name))
    first = fake.cache(wrap_music(setup.server_path("A", "01.mp3")), "1/one.jpg")
    second = fake.cache(wrap_music(setup.server_path("A", "02.mp3")), "2/two.jpg")
    untouched = fake.cache(wrap_music(setup.server_path("B", "09.mp3")))
    preview = setup.library.preview_covers(setup.local_path("A"))
    assert preview["status"] == "ready" and preview["count"] == 2
    assert [line["textures"] for line in preview["lines"]] == [
        [{"textureid": first, "cachedurl": "1/one.jpg"}],
        [{"textureid": second, "cachedurl": "2/two.jpg"}],
    ]
    assert fake.calls("Textures.RemoveTexture") == []
    done = setup.library.refresh_covers(preview["confirmation_id"])
    assert done["status"] == "completed" and done["removed"] == 2
    assert done["message"].startswith("Dropped 2 cached pictures.")
    assert set(fake.textures) == {untouched}
