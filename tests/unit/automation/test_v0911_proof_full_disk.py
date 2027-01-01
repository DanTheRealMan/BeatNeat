"""0.9.11 proof: a drive that is full in the middle of a write.

The error comes where a real drive gives it, in the write itself, after BeatNeat looked for free
space and found enough. The original stays as it was, nothing half written lies about, and the next
try works. The answer says where the space ran out and how much the copy needs."""

from __future__ import annotations

import _io
import builtins
import errno
import io
import json
import os
import re
import shutil
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2
from tests.sound_workshop import open_workshop
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.automation.test_conversion_playlist_files import _preview as preview_conversion
from tests.unit.automation.test_sound_writes import LIMIT, LOUD
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _png

from beatneat.application import database_maintenance
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import CompletedRun, FfmpegCodec
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.automation.sound_operations import SoundWorkshop
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY, TAG_BATCH_PREVIEW
from beatneat.config import AppPaths
from beatneat.db import sqlite_library
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.filesystem import file_identity

FULL = "No space left on device"
# "Check the folder permissions and free space" leaves the person to find out which.
SAYS_FULL = re.compile(
    r"(disk|drive)( [a-z]:| for the \w+ folder)? is full|no space left"
    r"|(not enough|too little) space",
    re.IGNORECASE,
)


# ---- the drive ---------------------------------------------------------------------------------
class FullDisk:
    """The drive under a folder. It takes ``room`` more bytes, then every write there fails."""

    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.folder: Path | None = None
        self.room = self.refused = 0
        self._names: dict[int, Path] = {}
        self._open, self._os_open, self._run = io.open, os.open, FfmpegCodec._run
        for module in (io, builtins, _io):
            patch.setattr(module, "open", self.open)
        patch.setattr(os, "open", self.os_open)
        disk = self
        patch.setattr(
            FfmpegCodec, "_run", lambda codec, command, **more: disk.encode(codec, command, **more)
        )

    def fills(self, folder: Path, room: int = 0) -> None:
        self.folder, self.room, self.refused = folder, room, 0

    def has_room_again(self) -> None:
        self.folder = None

    def holds(self, name: Any) -> bool:
        if self.folder is None:
            return False
        path = self._names.get(name) if isinstance(name, int) else Path(os.fsdecode(name))
        return path is not None and path.is_relative_to(self.folder)

    def take(self, size: int) -> None:
        if size > self.room:
            self.room, self.refused = 0, self.refused + 1
            raise OSError(errno.ENOSPC, FULL)
        self.room -= size

    def os_open(self, path: Any, flags: int, *more: Any, **named: Any) -> int:
        found = self._os_open(path, flags, *more, **named)
        with suppress(TypeError):
            self._names[found] = Path(os.fsdecode(path))
        return found

    def open(
        self,
        file: Any,
        mode: str = "r",
        buffering: int = -1,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
        closefd: bool = True,
        opener: Any = None,
    ) -> Any:
        if not set("wxa+") & set(mode) or not self.holds(file):
            return self._open(file, mode, buffering, encoding, errors, newline, closefd, opener)
        raw = _Raw(self, file, mode.replace("b", "").replace("t", ""), closefd, opener)
        if buffering == 0:
            return raw
        stream = io.BufferedRandom(raw) if "+" in mode else io.BufferedWriter(raw)
        return stream if "b" in mode else io.TextIOWrapper(stream, encoding, errors, newline)

    def encode(self, codec: FfmpegCodec, command: list[str], **more: Any) -> CompletedRun:
        """ffmpeg is a program of its own: it leaves half a file and says so."""

        made = Path(command[-1])
        before = made.stat() if made.is_file() else None
        done = self._run(codec, command, **more)
        if command[-1] == "-" or not self.holds(made) or not made.is_file():
            return done
        if before is not None and before.st_mtime_ns == made.stat().st_mtime_ns:
            return done  # it was only read
        try:
            self.take(made.stat().st_size)
        except OSError:
            os.truncate(made, made.stat().st_size // 2)
            return CompletedRun(228, f"Error writing trailer: {FULL}\nConversion failed!")
        return done


class _Raw(io.FileIO):
    def __init__(self, disk: FullDisk, file: Any, mode: str, closefd: bool, opener: Any) -> None:
        super().__init__(file, mode, closefd, opener)
        self._disk = disk

    def write(self, data: Any) -> int:
        self._disk.take(memoryview(data).nbytes)
        return super().write(data)


# ---- the writers -------------------------------------------------------------------------------
@dataclass
class Case:
    """One kind of write. ``write`` previews, confirms and writes; it returns what BeatNeat
    answers. ``drives``: the folders it writes to."""

    drives: dict[str, Path]
    write: Callable[[], Any]
    keeps: Callable[[], dict[str, bytes]]
    done: Callable[[], bool]
    recover: Callable[[], Any] = lambda: None
    answers: list[Any] = field(default_factory=list)

    def tries(self) -> str:
        try:
            answer = self.write()
        except (OSError, ValueError, RuntimeError) as exc:
            answer = str(exc)
        return json.dumps(answer, default=str, ensure_ascii=False)


def _files(*folders: Path) -> dict[str, bytes]:
    return {
        str(path): path.read_bytes()
        for folder in folders
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _run(service: AutomationService, operation: str, arguments: Mapping[str, Any]) -> Any:
    run = service.invoke(operation, dict(arguments))
    if run.get("run_id") and run.get("status") not in {"completed", "failed"}:
        run = service.get_operation_run(run["run_id"], wait_seconds=60)
    return run


def _tags(base: Path, _patch: pytest.MonkeyPatch) -> Iterator[Case]:
    music, recovery = base / "music", base / "recovery"
    music.mkdir()
    recovery.mkdir()
    song = music / "song.mp3"
    song.write_bytes(mpeg_frames(layer=3) * 40)
    tag = ID3()
    tag.add(TIT2(encoding=3, text=["Quiet Harbour"]))
    tag.save(song)
    with closing(AutomationService.open(AppPaths.from_base(base / "app"))) as service:
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings({"backup_directory": str(recovery), "tag_editor_enabled": True})
        track = {"inventory_id": service.get_inventory(song)["id"], "path": str(song)}
        actions = [{"action": "case", "field": "title", "mode": "upper"}]

        def write() -> Any:
            shown = _run(service, TAG_BATCH_PREVIEW, {"tracks": [track], "actions": actions})
            confirmation = shown["result"]["confirmation_id"]
            return _run(service, TAG_BATCH_APPLY, {"confirmation_id": confirmation})

        yield Case(
            {"music": music, "recovery": recovery},
            write,
            lambda: _files(music),
            lambda: str(ID3(song)["TIT2"].text[0]) == "QUIET HARBOUR",
            lambda: recover_media_transactions(service.session_factory),
        )


def _cover(base: Path, _patch: pytest.MonkeyPatch) -> Iterator[Case]:
    seed = seed_synthetic_uat(base / "mp3-cleaner-uat-cover")
    image = base / "front.png"
    image.write_bytes(_png("navy", size=500))
    recovery = base / "recovery"
    recovery.mkdir()
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"backup_directory": str(recovery)})
        song = seed.source_path

        def write() -> Any:
            shown = service.preview_cover_only(song, image_path=str(image))
            return service.execute_cover_only(
                song, confirmation_id=shown["confirmation_id"], synchronize_plex=False
            )

        def done() -> bool:
            cover = read_media_embedded_front_cover(song)
            return cover is not None and cover.data == image.read_bytes()

        yield Case(
            {"music": seed.media_directory, "recovery": recovery},
            write,
            lambda: _files(seed.media_directory),
            done,
            lambda: recover_media_transactions(service.session_factory),
        )


def _conversion(base: Path, _patch: pytest.MonkeyPatch) -> Iterator[Case]:
    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    seed = seed_synthetic_uat(base / "mp3-cleaner-uat-conversion")
    song, recovery = seed.media_directory / "Track.wav", base / "recovery"
    write_wav(song)
    recovery.mkdir()
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"backup_directory": str(recovery)})

        def write() -> Any:
            shown = preview_conversion(service, song)
            asked = {"confirmation_id": shown["confirmation_id"]}
            return _run(service, "library.convert_formats.execute", asked)

        yield Case(
            {"music": seed.media_directory, "recovery": recovery},
            write,
            lambda: _files(seed.media_directory),
            lambda: song.with_suffix(".flac").is_file() and not song.exists(),
            lambda: recover_media_transactions(service.session_factory),
        )


def _sound(base: Path, patch: pytest.MonkeyPatch) -> Iterator[Case]:
    patch.setattr(SoundWorkshop, "_whole_album", lambda _self, _settings: lambda *_: None)
    with open_workshop(base, patch) as workshop:
        recovery = base / "recovery"
        recovery.mkdir()
        workshop.service.update_settings({"backup_directory": str(recovery)})
        (song,) = workshop.album(-30)
        old = song.read_bytes()

        def write() -> Any:
            check = workshop.check(LOUD, LIMIT, place="replace")
            shown = workshop.preview(check["run_id"])
            asked = {"confirmation_id": shown["confirmation_id"]}
            return _run(workshop.service, "library.sound.execute", asked)

        yield Case(
            {"music": workshop.folder, "recovery": recovery},
            write,
            lambda: _files(workshop.folder),
            lambda: song.read_bytes() != old,
            lambda: recover_media_transactions(workshop.service.session_factory),
        )


def _playlist(base: Path, _patch: pytest.MonkeyPatch) -> Iterator[Case]:
    forget_playlist_indexes()
    music, out, recovery = base / "Music", base / "Out", base / "Recovery"
    for folder in (music, out, recovery):
        folder.mkdir()
    names = [f"Song {number:03}.mp3" for number in range(200)]
    for name in names:
        (music / name).write_bytes(b"song")
    source, target = music / "Drive.m3u8", out / "Car.m3u8"
    source.write_text("#EXTM3U\n" + "\n".join(names) + "\n", encoding="utf-8")
    target.write_bytes(b"#EXTM3U\r\nthe list of last year.mp3\r\n")
    with closing(AutomationService.open(AppPaths.from_base(base / "app"))) as service:
        service.update_settings({"backup_directory": str(recovery)})
        with service.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(music), available=True)

        def write() -> Any:
            asked: dict[str, Any] = {
                "playlist": f"file:{source}",
                "format": "m3u8",
                "path": str(target),
            }
            shown = service.invoke("library.playlists.export.preview", asked)
            assert shown["status"] == "ready", shown
            return service.invoke(
                "library.playlists.export.execute",
                {"confirmation_id": shown["confirmation_id"], "replace": True},
            )

        yield Case(
            {"out": out, "recovery": recovery},
            write,
            lambda: _files(out, music),
            lambda: names[-1] in target.read_text(encoding="utf-8-sig"),
            lambda: recover_media_transactions(service.session_factory),
        )


def _backup(base: Path, patch: pytest.MonkeyPatch) -> Iterator[Case]:
    """SQLite writes the copy itself. A limit of its pages gives its own error for a full disk."""

    out = base / "Out"
    out.mkdir()
    with closing(AutomationService.open(AppPaths.from_base(base / "app"))) as service:
        first = out / "last week.sqlite3"
        service.backup_database(first)
        copy, disk = out / "today.sqlite3", _disk[-1]
        backup = database_maintenance._sqlite_backup
        connect = sqlite_library.connect

        def limited(source: Path, destination: Path, **more: Any) -> None:
            def opened(database: Any, *rest: Any, **named: Any) -> Any:
                found = connect(database, *rest, **named)
                if disk.holds(destination) and str(database) == str(destination):
                    disk.refused += 1
                    found.execute(f"PRAGMA max_page_count = {max(1, disk.room // 4096)}")
                return found

            with pytest.MonkeyPatch.context() as during:
                during.setattr(sqlite_library, "connect", opened)
                backup(source, destination, **more)

        patch.setattr(database_maintenance, "_sqlite_backup", limited)
        yield Case(
            {"out": out},
            lambda: service.backup_database(copy),
            lambda: _files(out),
            copy.is_file,
        )


_disk: list[FullDisk] = []
WRITERS = {
    "tags": (_tags, ("music", "recovery")),
    "cover": (_cover, ("music", "recovery")),
    "conversion": (_conversion, ("music", "recovery")),
    "sound": (_sound, ("music", "recovery")),
    "playlist": (_playlist, ("out", "recovery")),
    "backup": (_backup, ("out",)),
}
PLACES = [(name, drive) for name, (_make, drives) in WRITERS.items() for drive in drives]
# Where the write puts nothing big: tags are kept in the database's own history by default.
SPARED: set[tuple[str, str]] = set()


@pytest.fixture
def disk(monkeypatch: pytest.MonkeyPatch) -> Iterator[FullDisk]:
    made = FullDisk(monkeypatch)
    _disk.append(made)
    yield made
    _disk.clear()


@pytest.fixture
def case(
    disk: FullDisk, name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Case]:
    assert disk.folder is None
    yield from WRITERS[name][0](tmp_path, monkeypatch)


@pytest.mark.parametrize("room", (0, 2_000), ids=("at once", "in the middle"))
@pytest.mark.parametrize(("name", "drive"), PLACES)
def test_the_original_stays_and_the_next_try_works(
    disk: FullDisk, case: Case, name: str, drive: str, room: int
) -> None:
    before = case.keeps()
    disk.fills(case.drives[drive], room)
    said = case.tries()
    if not disk.refused:
        # It needs no more than there was room for.
        assert case.done() and (room or (name, drive) in SPARED), said
        return
    assert not case.done(), said
    assert case.keeps() == before, said
    disk.has_room_again()
    case.recover()
    assert case.keeps() == before
    said = case.tries()
    assert case.done(), said


@pytest.mark.parametrize(("name", "drive"), PLACES)
def test_the_answer_names_the_full_disk(
    disk: FullDisk, case: Case, name: str, drive: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    usage = shutil.disk_usage

    def remaining(folder: Path) -> Any:
        actual = usage(folder)
        if disk.refused and disk.holds(folder):
            return SimpleNamespace(total=actual.total, used=actual.total - 1234, free=1234)
        return actual

    monkeypatch.setattr(shutil, "disk_usage", remaining)
    disk.fills(case.drives[drive])
    said = case.tries()
    assert disk.refused
    assert SAYS_FULL.search(said), said
    assert "damaged tag" not in said
    assert "1.23 KB free" in said
    assert "Nothing changed." in said
    if letter := case.drives[drive].drive:
        assert f"Drive {letter} is full." in said
    if (name, drive) not in {("conversion", "music"), ("sound", "music")}:
        assert re.search(r"needs at least [1-9][0-9.,]* (bytes|[KMG]B)\.", said), said


@pytest.mark.parametrize(("name", "drive"), [("playlist", "out"), ("playlist", "recovery")])
def test_a_playlist_file_that_nothing_proves_stays_and_is_named(
    disk: FullDisk, case: Case, name: str, drive: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A drive like FAT, a share or a Windows folder in a container: the empty file stays."""

    monkeypatch.setattr(file_identity, "supported", lambda _volume: False)
    before = case.keeps()
    disk.fills(case.drives[drive])
    said = case.tries()
    assert disk.refused and not case.done(), said
    text = said.replace('\\"', '"').replace("\\\\", "\\")  # as the answer had it before JSON
    found = re.search(r'An unfinished file may be left at "(.+?)"\. Check it before', text)
    assert found, said
    left = Path(found[1])
    assert left.is_relative_to(case.drives[drive]) and left.read_bytes() == b""
    disk.has_room_again()
    case.recover()
    assert left.exists()
    said = case.tries()
    assert case.done(), said
    assert left.exists() and before.items() - case.keeps().items() <= {
        item for item in before.items() if item[0].endswith("Car.m3u8")
    }
