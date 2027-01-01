"""0.9.11: no change waits for good because another program saved its playlist.

A player can save a playlist while BeatNeat renames its songs, or after BeatNeat ended in the middle
of that. Its version stays. The songs and the other playlists end on one side, Activity names the
playlist and the copy of the old version, and nothing needs a person. What 0.9.9 and 0.9.10 left
open for this reason ends at the next start. Synthetic songs and playlists only.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, suppress
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import NamedLibrary, named_library
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.automation.test_v098_whole_rename_playlists import _albums, _moves
from tests.unit.automation.test_v099_artist_names_playlists import Library as ArtistNames
from tests.unit.automation.test_whole_rename import EXECUTE, _preview

import beatneat.automation.artist_name_operations as operations
from beatneat.application import filename_playlist_recovery as rename_playlists
from beatneat.application import kept_playlists
from beatneat.application import playlist_file_transactions as transactions
from beatneat.application.activity_feed import read_activity
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.pending_file_recovery import waiting_changes
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.format_conversion_repository import FormatConversionPlaylistStore
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.plex_repair_journal import RepairJournal
from beatneat.ui.activity_labels import entry_words

SAVED = b"#EXTM3U\r\n# saved by a player\r\nElsewhere.mp3\r\n"


class Crash(BaseException):
    """The program ends."""


def ends_after(
    scoped: pytest.MonkeyPatch, module: Any, name: str, *, call: int = 1, before: bool = False
) -> None:
    """The program ends after (or right ``before``) the ``call``-th call of a step."""

    whole = getattr(module, name)
    calls = {"count": 0}

    def step(*args: Any, **kwargs: Any) -> Any:
        calls["count"] += 1
        if calls["count"] == call and before:
            raise Crash
        result = whole(*args, **kwargs)
        if calls["count"] == call:
            raise Crash
        return result

    scoped.setattr(module, name, step)


def earlier_version(scoped: pytest.MonkeyPatch) -> None:
    """What 0.9.9 did (0.9.10 too, except in an Undo): such a playlist was one more that isn't
    proven."""

    for module in (kept_playlists, transactions):
        scoped.setattr(module, "playlist_changed_elsewhere", lambda _swap: False)
    scoped.setattr(rename_playlists, "current_playlist", lambda _path: None)


def start(service: AutomationService) -> None:
    recover_media_transactions(service.session_factory, collect_failures=True)


def told(service: AutomationService, playlist: Path, *, undone: bool = False) -> Path | None:
    """The copy of the old version that Activity names for a playlist. An Undo that is finished
    (``undone``) may name the playlist in its own row, without the copy: once in all."""

    entries = service.invoke("history.activity", {"limit": 50})["entries"]
    tracks = [
        track
        for entry in entries
        for track in service.invoke("history.activity.detail", {"key": entry["key"]})["tracks"]
        if track["path"] == str(playlist) and entry["source"] != "playlist_file"
    ]
    rows = [
        row
        for row in read_activity(service.session_factory).entries
        if row.title == f"Playlists · {playlist.name}"
    ]
    if undone and not rows:
        [track] = tracks
        assert "Another program changed the playlist. BeatNeat left it as it is." in track["detail"]
        return None
    assert not tracks
    [row] = rows
    [kept] = [kept for kept in row.description.kept if kept.path == playlist]
    assert row.outcome == "done" and row.undo_operation is None
    assert "another program" in row.detail
    assert kept.backup is None or str(kept.backup) in row.detail
    assert entry_words(row) == (row.title, row.detail)  # the window says the same
    return kept.backup


RENAME_CUTS: dict[str, tuple[Any, str, dict[str, Any]]] = {
    "intent": (rename_playlists, "prepare_playlist_swaps", {"before": True}),
    "copied": (rename_playlists, "prepare_playlist_swaps", {}),
    "recorded": (FilenameRenameEventStore, "append_playlist_checkpoint", {}),
    "one_song": (FilenameRenameEventStore, "append", {"call": 2}),
    "all_songs": (FilenameRenameEventStore, "append_playlist_checkpoint", {"call": 2}),
    "taken_away": (transactions, "_publish_and_verify", {"before": True}),
    "published": (rename_playlists, "publish_playlist_swap", {}),
}


class RenamedAlbum:
    """Two songs of an album and two playlists that name them."""

    def __init__(self, library: NamedLibrary) -> None:
        self.library, self.service = library, library.service
        self.old = library.album("Rip/A", 2)
        lists = library.root / "Lists"
        lists.mkdir()
        self.saved, self.other = lists / "A Road Trip.m3u8", lists / "B Quiet.m3u8"
        lines = "".join(f"../{library.below(song)}\r\n" for song in self.old)
        for playlist in (self.saved, self.other):
            playlist.write_bytes(f"#EXTM3U\r\n{lines}".encode())
        self.before = self.saved.read_bytes()
        self.plan = _preview(self.service)
        [rows] = _albums(self.service, self.plan["preview_id"])
        moves = _moves(rows)
        self.new = [moves[song.resolve()] for song in self.old]
        self.after = self.before
        for old, new in zip(self.old, self.new, strict=True):
            self.after = self.after.replace(
                library.below(old).encode(), library.below(new).encode()
            )

    def rename(self) -> None:
        self.service.invoke(EXECUTE, {"confirmation_id": self.plan["confirmation_id"]})

    def undo(self) -> None:
        [rows] = _albums(self.service, self.plan["preview_id"])
        self.service.undo_filename_rename(str(rows[0]["operation_id"]))

    def whole(self) -> bool:
        """Whether the songs have their new names. All have the same, and the other playlist
        names them there."""

        renamed = {new.is_file() for new in self.new}
        assert len(renamed) == 1
        assert {old.is_file() for old in self.old} == {not renamed.copy().pop()}
        assert self.other.read_bytes() == (self.after if renamed == {True} else self.before)
        return renamed == {True}


@pytest.mark.parametrize("since", ["now", "left_open"])
@pytest.mark.parametrize("mode", ["apply", "undo"])
@pytest.mark.parametrize("cut", RENAME_CUTS)
def test_a_rename_ends_when_a_player_saved_the_playlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str, mode: str, since: str
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        album = RenamedAlbum(library)
        change: Callable[[], None] = album.rename
        if mode == "undo":
            album.rename()
            change = album.undo
        module, name, how = RENAME_CUTS[cut]
        if (cut, mode) == ("published", "undo"):
            module = transactions  # an Undo publishes its playlists there
        with monkeypatch.context() as scoped:
            ends_after(scoped, module, name, **how)
            with pytest.raises(Crash):
                change()
        album.saved.write_bytes(SAVED)
        if since == "left_open":
            with monkeypatch.context() as scoped:
                earlier_version(scoped)
                start(album.service)
            # An Undo that had written nothing yet ended there and then.
            unwritten = mode == "undo" and cut in {"intent", "copied"}
            assert unwritten or album.service.recovery_attention()["items"]
        start(album.service)
        assert album.service.recovery_attention()["items"] == []
        renamed = album.whole()
        assert album.saved.read_bytes() == SAVED
        undone = mode == "undo" and not renamed
        backup = told(album.service, album.saved, undone=undone)
        assert undone or (backup is None) == (mode == "apply" and cut == "intent")
        assert backup is None or backup.read_bytes() == album.before
        assert sorted(album.saved.parent.iterdir()) == [album.saved, album.other]
        start(album.service)  # nothing is left to do
        assert album.whole() is renamed and album.saved.read_bytes() == SAVED


ARTIST_CUTS = ["staged", "prepared", "taken_away", "published", "song_gone"]


def _song_ends(scoped: pytest.MonkeyPatch, cut: str, *, song: int = 1) -> None:
    """The program ends in the middle of a change, in the step of the ``song``-th song that
    ``cut`` names. In a group one song carries the playlists: the last of an Apply, the first of
    an Undo."""

    if cut in {"prepared", "song_gone"}:
        whole = FileTransactionEventStore.append
        seen = {"count": 0}
        event = "PREPARED" if cut == "prepared" else "FILESYSTEM_COMMITTED"

        def append(store: Any, *args: Any, **kwargs: Any) -> Any:
            seen["count"] += kwargs["event_type"] == event
            if kwargs["event_type"] != event or seen["count"] < song:
                return whole(store, *args, **kwargs)
            if cut == "prepared":
                whole(store, *args, **kwargs)
            raise Crash

        scoped.setattr(FileTransactionEventStore, "append", append)
        return
    name = {
        "staged": "prepare_review_playlist_swaps",
        "taken_away": "_publish_and_verify",
        "published": "publish_playlist_swap",
    }[cut]
    ends_after(scoped, transactions, name, before=cut == "taken_away")


@pytest.mark.parametrize("since", ["now", "left_open"])
@pytest.mark.parametrize("change", ["apply", "undo", "group_apply", "group_undo"])
@pytest.mark.parametrize("cut", ARTIST_CUTS)
def test_artist_names_end_when_a_player_saved_the_playlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str, change: str, since: str
) -> None:
    group = change.startswith("group")
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))
    invalidate_artist_name_model_cache()
    library = ArtistNames(tmp_path, 3 if group else 1)
    service = library.service
    try:
        saved = library.playlist("A Road Trip.m3u8", library.old)
        other = library.playlist("B Quiet.m3u8", library.old)
        before = saved.read_bytes()
        library.check()
        plan = library.preview()
        run: Callable[[], object] = partial(library.write, plan)
        if change.endswith("undo"):
            run = partial(library.undo, library.write(plan))
        with monkeypatch.context() as scoped:
            _song_ends(scoped, cut, song=3 if change == "group_apply" else 1)
            with pytest.raises(Crash):
                run()
        saved.write_bytes(SAVED)
        if since == "left_open":
            with monkeypatch.context() as scoped:
                earlier_version(scoped)
                start(service)
        start(service)
        assert service.recovery_attention()["items"] == []
        assert waiting_changes(service.session_factory) == []
        assert saved.read_bytes() == SAVED
        assert library.right(other)
        for old, new in zip(library.old, library.new, strict=True):
            assert old.is_file() is not new.is_file()
        if cut not in {"staged", "prepared"}:
            undone = change.endswith("undo")
            backup = told(service, saved, undone=undone)
            assert undone if backup is None else backup.is_file()
            assert group or backup is None or backup.read_bytes() == before
        assert sorted(saved.parent.iterdir()) == [saved, other]
    finally:
        service.close()


@pytest.mark.parametrize("since", ["now", "left_open"])
@pytest.mark.parametrize("change", ["undo", "group_undo"])
@pytest.mark.parametrize("cut", ARTIST_CUTS)
def test_the_undo_of_a_part_of_a_run_ends_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str, change: str, since: str
) -> None:
    """The parts of a long run share a playlist, and each Undo puts back only its own lines."""

    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))
    invalidate_artist_name_model_cache()
    library = ArtistNames(tmp_path, 3)
    service = library.service
    try:
        saved = library.playlist("A Road Trip.m3u8", library.old)
        other = library.playlist("B Quiet.m3u8", library.old)
        library.check()
        result = library.write(library.preview(), is_cancelled=lambda: False)
        pair = result["chunks"][0]
        undo = partial(service.undo_review_apply, result["file_operation_ids"][2])
        if change == "group_undo":
            undo = partial(service.undo_bulk_review_apply, str(pair["bulk_operation_id"]))
        with monkeypatch.context() as scoped:
            _song_ends(scoped, cut)
            with pytest.raises(Crash):
                undo()
        saved.write_bytes(SAVED)
        if since == "left_open":
            with monkeypatch.context() as scoped:
                earlier_version(scoped)
                start(service)
        start(service)
        assert service.recovery_attention()["items"] == []
        assert waiting_changes(service.session_factory) == []
        assert saved.read_bytes() == SAVED and library.right(other)
        if cut not in {"staged", "prepared"} or change == "group_undo":
            told(service, saved, undone=True)
        assert sorted(saved.parent.iterdir()) == [saved, other]
    finally:
        service.close()


class Steps:
    """The program ends right before its ``last``-th step."""

    def __init__(self, scoped: pytest.MonkeyPatch, steps: list[tuple[Any, str]], last: int) -> None:
        self.count, self.last = 0, last
        for module, name in steps:
            scoped.setattr(module, name, self._counted(getattr(module, name)))

    def _counted(self, whole: Callable[..., Any]) -> Callable[..., Any]:
        def step(*args: Any, **kwargs: Any) -> Any:
            self.count += 1
            if self.count == self.last:
                raise Crash
            return whole(*args, **kwargs)

        return step


CONVERSIONS: dict[str, list[tuple[Any, str]]] = {
    "formats": [
        (RepairJournal, "append"),
        (FormatConversionPlaylistStore, "append"),
        (transactions, "_publish_and_verify"),
    ],
    "lossless": [
        (LosslessConversionEventStore, "append"),
        (transactions, "_publish_and_verify"),
    ],
}


class Converted:
    """A song that is converted, and two playlists that name it."""

    def __init__(self, base: Path, tool: str) -> None:
        self.tool = tool
        self.seeded = seed_synthetic_uat(base)
        self.source = self.seeded.media_directory / "Track.wav"
        self.target = self.source.with_suffix(".flac")
        write_wav(self.source)
        self.saved = self.source.with_name("A Road Trip.m3u8")
        self.other = self.source.with_name("B Quiet.m3u8")
        for playlist in (self.saved, self.other):
            playlist.write_bytes(b"#EXTM3U\r\nTrack.wav\r\n")
        self.service = AutomationService.open(self.seeded.app_paths)

    def convert(self) -> str:
        if self.tool == "formats":
            preview = self.service.invoke(
                "library.convert_formats.preview",
                {"request": {"scope": {"paths": [str(self.source)]}, "location": "replace"}},
            )
            run = self.service.invoke(
                "library.convert_formats.execute",
                {"confirmation_id": preview["confirmation_id"]},
            )
            return str(run["result"]["items"][0]["id"])
        plan = self.service.preview_lossless_conversion([self.source])
        done = self.service.execute_lossless_conversion(
            [self.source], confirmation_id=plan["confirmation_id"]
        )
        return str(done["items"][0]["operation_id"])

    def undo(self, operation_id: str) -> None:
        if self.tool == "formats":
            self.service.invoke("library.convert_formats.undo", {"operation_id": operation_id})
        else:
            self.service.undo_lossless_conversion(operation_id)


@pytest.mark.parametrize("since", ["now", "left_open"])
@pytest.mark.parametrize("mode", ["apply", "undo"])
@pytest.mark.parametrize("tool", CONVERSIONS)
def test_a_conversion_ends_when_a_player_saved_the_playlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, mode: str, since: str
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    named = 0
    for last in range(1, 40):
        song = Converted(tmp_path / f"mp3-cleaner-uat-{last}", tool)
        service = song.service
        try:
            change: Callable[[], object] = song.convert
            if mode == "undo":
                change = partial(song.undo, song.convert())
            before, before_all = song.saved.read_bytes(), b"#EXTM3U\r\nTrack.wav\r\n"
            with monkeypatch.context() as scoped:
                steps = Steps(scoped, CONVERSIONS[tool], last)
                with suppress(Crash):
                    change()
            if steps.count < last:
                break
            written = not song.saved.exists() or song.saved.read_bytes() != before
            song.saved.write_bytes(SAVED)
            if since == "left_open":
                with monkeypatch.context() as scoped:
                    earlier_version(scoped)
                    start(service)
            start(service)
            assert service.recovery_attention()["items"] == [], last
            assert waiting_changes(service.session_factory) == [], last
            assert song.saved.read_bytes() == SAVED, last
            if tool == "lossless" and song.source.is_file() and song.target.is_file():
                # Both files are kept when it ended between them. Its Undo takes the new one away.
                [entry] = service.lossless_conversion_history()["items"]
                song.undo(entry["operation_id"])
                assert song.source.is_file(), last
            assert song.source.is_file() is not song.target.is_file(), last
            name = song.source if song.source.is_file() else song.target
            assert song.other.read_text("utf-8").splitlines()[1] == name.name, last
            if written:
                assert not list(song.saved.parent.glob(".*")), last
                undone = song.source.is_file()
                backup = told(service, song.saved, undone=undone)
                assert undone if backup is None else backup.read_bytes() == before_all
                named += 1
        finally:
            service.close()
    assert last > 3 and named


def _saves_and_fails(scoped: pytest.MonkeyPatch, saved: Path) -> None:
    """While BeatNeat runs, a player saves the first playlist, and the second one can't be
    written."""

    whole = transactions._publish_and_verify

    def publish(staged: Any, target: Path) -> None:
        if target != saved and saved.read_bytes() != SAVED:
            saved.write_bytes(SAVED)
            raise CompanionFileError("The drive refused the playlist.")
        whole(staged, target)

    scoped.setattr(transactions, "_publish_and_verify", publish)


@pytest.mark.parametrize("mode", ["apply", "undo"])
def test_a_rename_that_fails_while_a_player_saves_goes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        album = RenamedAlbum(library)
        if mode == "undo":
            album.rename()
        with monkeypatch.context() as scoped:
            _saves_and_fails(scoped, album.saved)
            if mode == "undo":
                said = "Nothing was undone. The drive refused the playlist."
                with pytest.raises(FilenameRenameError, match=said):
                    album.undo()
            else:
                album.rename()  # it names the album that failed
        assert album.service.recovery_attention()["items"] == []
        assert album.whole() is (mode == "undo")
        assert album.saved.read_bytes() == SAVED
        assert told(album.service, album.saved) is not None


@pytest.mark.parametrize("mode", ["apply", "undo"])
def test_a_tag_change_that_fails_while_a_player_saves_goes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))
    invalidate_artist_name_model_cache()
    library = ArtistNames(tmp_path, 1)
    service = library.service
    try:
        saved = library.playlist("A Road Trip.m3u8", library.old)
        other = library.playlist("B Quiet.m3u8", library.old)
        library.check()
        plan = library.preview()
        done = library.write(plan) if mode == "undo" else {}
        with monkeypatch.context() as scoped:
            _saves_and_fails(scoped, saved)
            with suppress(MetadataMutationError):  # a run names the songs that failed
                library.undo(done) if mode == "undo" else library.write(plan)
        assert service.recovery_attention()["items"] == []
        assert library.new[0].is_file() is (mode == "undo")
        assert library.right(other) and saved.read_bytes() == SAVED
        assert told(service, saved) is not None
    finally:
        service.close()


@pytest.mark.parametrize("damage", ["backup", "song"])
@pytest.mark.parametrize("kind", ["rename", "tags"])
def test_a_change_that_is_open_for_another_reason_stays_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, damage: str
) -> None:
    """A changed backup or song isn't proven, whatever happened to the playlist."""

    with ExitStack() as stack:
        change: Callable[[], object]
        if kind == "rename":
            library = named_library(tmp_path, playlist_files_follow_changes=True)
            album = RenamedAlbum(stack.enter_context(library))
            service, saved, songs = album.service, album.saved, [*album.old, *album.new]
            change = album.rename
        else:
            invalidate_artist_name_model_cache()
            names = ArtistNames(tmp_path, 1)
            service, songs = names.service, [*names.old, *names.new]
            stack.callback(service.close)
            saved = names.playlist("A Road Trip.m3u8", names.old)
            names.check()
            change = partial(names.write, names.preview())
        with monkeypatch.context() as scoped:
            ends_after(scoped, transactions, "_publish_and_verify", before=True)
            with pytest.raises(Crash):
                change()
        saved.write_bytes(SAVED)
        damaged = next(song for song in songs if song.is_file())
        if damage == "backup":
            damaged = next(
                path
                for path in (tmp_path / "backups").rglob("*")
                if path.is_file() and path.read_bytes().startswith(b"#EXTM3U")
            )
        damaged.write_bytes(damaged.read_bytes() + b"\n")
        held = {path: path.read_bytes() for path in saved.parent.iterdir()}
        for _ in range(2):
            start(service)
            assert len(service.recovery_attention()["items"]) == 1
        assert {path: path.read_bytes() for path in saved.parent.iterdir()} == held
        rows = read_activity(service.session_factory).entries
        assert not [row for row in rows if row.source == "playlist_file"]
