"""0.9.10: every way a song can be lost or damaged takes the all-clear away and is named.

The page asks one question: did I lose any music? Here the real comparison runs on synthetic
files, once by size and once by contents, with one way to lose a song at a time.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TRCK
from PySide6.QtWidgets import QLabel
from sqlalchemy import text
from tests.ui.tool_pages import idle, open_page
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint
from tests.unit.automation.test_v0798a_duplicate_user_data import _mp3
from tests.unit.automation.test_v08xy_unreadable_operations import _state
from tests.unit.automation.test_v0861_repair_on_apply import TRUNCATED, _store_audit

from beatneat.application import backup_comparison as comparison
from beatneat.application.tool_states import read_tool_states
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.ui_state_repository import ToolAuditRepository
from beatneat.ui.backup_compare_answer import MISSING, BackupAnswer
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.tool_left_open import LeftOpen
from beatneat.ui.tool_steps import PAGE_REVIEW
from beatneat.ui.tools_checkup import _ToolRow
from beatneat.ui.tools_list import row_facts

LONG_AGO = (1_600_000_000, 1_600_000_000)
TOOL = shutil.which("ffmpeg")
# What must not stand beside an all-clear.
OPEN = ("unexpected", "not_compared", "before_first_scan")
# Audio that BeatNeat does not read, but a player does.
OTHER_KINDS = ("oga", "spx", "mpga", "m4r", "asf", "m4b")


class Library:
    """Twelve scanned songs in three albums, with a whole backup copy."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.patch = monkeypatch
        self.service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
        self.music = tmp_path / "Shelf" / "Music"
        self.backup = tmp_path / "Backup" / "Music"
        self.music.mkdir(parents=True)
        self.songs = [
            self.song(f"Marla Voss/{album}/{track:02} {album} {track}.mp3")
            for album in ("Glass Harbor", "Salt Road", "...And Songs")
            for track in range(1, 5)
        ]
        self.main = self.song("Main/Otto Brandt/High Hopes.mp3")
        self.twin = self.song("Copies/Otto Brandt/High Hopes.mp3")
        self.service.update_settings(
            {
                "backup_directory": str(tmp_path / "recovery"),
                "plex_enabled": False,
                "duplicate_copies_location_priority": [str(self.main.parents[1]), "*"],
            }
        )
        self.service.add_root(self.music)
        self.service.scan(roots=[self.music])
        shutil.copytree(self.music, self.backup)
        self.mirror(self.backup)

    def song(self, relative: str) -> Path:
        path = self.music / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        made = _mp3(path)
        os.utime(made, LONG_AGO)
        return made

    def mirror(self, folder: Path) -> None:
        self.service.update_settings({"backup_compare_mirror_roots": [f"{self.music}={folder}"]})

    def take(self, relative: str, title: str, longer: int) -> Path:
        """One more song, with its title and a length of its own."""

        path = self.song(relative)
        sound = path.read_bytes()
        path.write_bytes(sound + sound[-417:] * longer)
        tags = ID3(path)
        tags.setall("TIT2", [TIT2(encoding=3, text=[title])])
        tags.setall("TRCK", [TRCK(encoding=3, text=["7"])])
        tags.save(path)
        os.utime(path, LONG_AGO)
        return path

    def scan(self) -> None:
        self.service.scan(roots=[self.music])

    def retitle(self, song: Path, title: str) -> None:
        """Another program corrects a title, and a scan reads it."""

        tags = ID3(song)
        tags.setall("TIT2", [TIT2(encoding=3, text=[title])])
        tags.save(song)
        self.scan()

    def remove_twin(self, *twins: Path) -> tuple[Path, Path]:
        """BeatNeat removes one of the two copies of a song: the kept one, and the removed one."""

        twins = twins or (self.main, self.twin)
        for place in ("application.duplicate_recycle", "automation.service"):
            self.patch.setattr(f"beatneat.{place}.is_network_path", lambda _path: True)
        options: dict[str, Any] = {"paths": list(twins), "synchronize_plex": False}
        plan = self.service.preview_duplicate_copies_removal(**options)
        self.service.execute_duplicate_copies_removal(
            **options, confirmation_id=str(plan["confirmation_id"])
        )
        (kept,) = [path for path in twins if path.exists()]
        (removed,) = [path for path in twins if path != kept]
        return kept, removed

    def delete(self, *songs: Path) -> None:
        """The person deletes songs in Library."""

        plan = self.service.preview_library_delete(list(songs))
        self.service.execute_library_delete(
            list(songs), confirmation_id=str(plan["confirmation_id"])
        )
        assert not any(song.exists() for song in songs)

    def put_back(self, *songs: Path) -> None:
        """The person copies songs from the backup, and a scan reads them."""

        for song in songs:
            shutil.copy(self.backup / song.relative_to(self.music), song)
        self.scan()

    def convert(self, song: Path, target: str) -> Path:
        """BeatNeat converts a song and replaces it; where the result is."""

        request = {"scope": {"paths": [str(song)]}, "target": target, "location": "replace"}
        plan = self.service.invoke("library.convert_formats.preview", {"request": request})
        run = self.service.invoke(
            "library.convert_formats.execute", {"confirmation_id": plan["confirmation_id"]}
        )
        done = self.service.get_operation_run(run["run_id"], wait_seconds=60)
        assert done["result"]["items"][0]["state"] == "COMMITTED", done["result"]["items"][0]
        (made,) = [path for path in song.parent.iterdir() if path.stem == song.stem]
        return made

    def back_up(self) -> None:
        """Scan everything and make the backup copy anew."""

        self.scan()
        shutil.rmtree(self.backup)
        shutil.copytree(self.music, self.backup)

    def rename(self, song: Path) -> Path:
        """BeatNeat renames a song by its tags; where it is now."""

        before = set(self.music.rglob("*.mp3"))
        preview = self.service.preview_filename_rename([song])
        self.service.execute_filename_rename([song], confirmation_id=str(preview["preview_id"]))
        (now,) = set(self.music.rglob("*.mp3")) - before
        return now

    def album(self, name: str) -> list[Path]:
        return [song for song in self.songs if song.parent.name == name]


def _damage(path: Path, data: bytes) -> None:
    """Other bytes under the old date, as a failing disk leaves them."""

    path.write_bytes(data)
    os.utime(path, LONG_AGO)


def _deleted_album(library: Library) -> list[str]:
    shutil.rmtree(library.album("Salt Road")[0].parent)
    return ["Salt Road"]


def _deleted_single(library: Library) -> list[str]:
    library.songs[0].unlink()
    return [library.songs[0].name]


def _cut_short(library: Library) -> list[str]:
    song = library.songs[1]
    _damage(song, song.read_bytes()[:500])
    return [song.name]


def _zeroed(library: Library) -> list[str]:
    _damage(library.songs[2], b"")
    return [library.songs[2].name]


def _replaced(library: Library) -> list[str]:
    song = library.songs[3]
    _damage(song, song.read_bytes()[::-1] + b"another song")
    return [song.name]


def _moved_then_damaged(library: Library) -> list[str]:
    song = library.songs[0]
    preview = library.service.preview_filename_rename([song])
    library.service.execute_filename_rename([song], confirmation_id=str(preview["preview_id"]))
    known = {*library.songs, library.main, library.twin}
    (moved,) = [path for path in library.music.rglob("*.mp3") if path not in known]
    assert not song.exists()
    _damage(moved, moved.read_bytes()[:500])
    return [song.name]


def _kept_duplicate_damaged(library: Library) -> list[str]:
    kept, removed = library.remove_twin()
    _damage(kept, kept.read_bytes()[:500])
    # Its own backup copy is gone, so only the removed one tells of it.
    (library.backup / kept.relative_to(library.music)).unlink()
    return [removed.name, "Copies" if removed == library.twin else "Main"]


def _unreadable(library: Library, *places: Path) -> None:
    real = os.scandir

    class Entries:
        def __init__(self, folder: Any) -> None:
            self._real = real(folder)

        def __enter__(self) -> Iterator[Any]:
            return (Entry(entry) if Path(entry.path) in places else entry for entry in self._real)

        def __exit__(self, *_error: object) -> None:
            self._real.close()

    class Entry:
        def __init__(self, entry: Any) -> None:
            self.name, self.path, self.folder = entry.name, entry.path, entry.is_dir()

        def is_dir(self, **_options: Any) -> bool:
            return bool(self.folder)

        def is_symlink(self) -> bool:
            return False

        def stat(self, **_options: Any) -> Any:
            raise PermissionError(13, "Access is denied")

    def scandir(folder: Any) -> Any:
        if Path(folder) in places:
            raise PermissionError(13, "Access is denied")
        return Entries(folder)

    # Keep the simulated failure local: pytest cleanup needs the real scandir iterator.
    local_os = SimpleNamespace(**vars(os))
    local_os.scandir = scandir
    library.patch.setattr(comparison, "os", local_os)
    assert os.scandir is real


def _unreadable_folder(library: Library) -> list[str]:
    folder = library.backup / "Marla Voss" / "Salt Road"
    # The songs of the folder are gone too: only the folder can tell.
    shutil.rmtree(library.music / "Marla Voss" / "Salt Road")
    _unreadable(library, folder)
    return [str(folder)]


def _unreadable_file(library: Library) -> list[str]:
    song = library.backup / library.songs[4].relative_to(library.music)
    _unreadable(library, song)
    return [str(song)]


def _file_that_does_not_open(library: Library) -> list[str]:
    """Both copies have their size; neither opens. Only the comparison by contents sees it."""

    song = library.songs[5]
    names = {song, library.backup / song.relative_to(library.music)}
    real = comparison.sha256_of
    library.patch.setattr(
        comparison, "sha256_of", lambda path: None if Path(path) in names else real(path)
    )
    library.service.update_settings({"backup_compare_depth": "hashes"})
    return [str(song)]


def _name_with_a_dot(library: Library) -> list[str]:
    shutil.rmtree(library.album("...And Songs")[0].parent)
    return ["...And Songs"]


def _one_folder_too_high(library: Library) -> list[str]:
    library.mirror(library.backup.parent)
    return ["Is this the right backup folder?", str(library.backup.parent)]


def _renamed_onto_a_lost_one(library: Library) -> list[str]:
    """BeatNeat renames a song, it is lost there, and another song gets the same name."""

    lost = library.take("Nora Pike/Live/first take.mp3", "High Tide", 3)
    other = library.take("Nora Pike/Live/second take.mp3", "High Tide", 5)
    library.back_up()
    now = library.rename(lost)
    now.unlink()
    library.scan()
    assert library.rename(other) == now
    return [lost.name, "another song has its name"]


def _old_and_new_name_taken(library: Library) -> list[str]:
    """Both the old and the new name of the lost song belong to other songs now."""

    lost = library.take("Nora Pike/Live/High Tide.mp3", "High Tide", 3)
    library.back_up()
    now = library.rename(lost)
    now.unlink()
    second = library.take("Nora Pike/Live/High Tide.mp3", "Undertow", 40)
    library.scan()
    library.rename(second)
    third = library.take("Nora Pike/Live/new take.mp3", "High Tide", 9)
    library.scan()
    assert library.rename(third) == now
    return [lost.name, "another song has its name"]


def _place_taken(library: Library) -> list[str]:
    """A song was renamed and lost. Another one has the name it had in the backup copy."""

    probe = library.take("Nora Pike/Live/probe.mp3", "High Tide", 1)
    library.scan()
    name = library.rename(probe)
    name.unlink()
    lost = library.take(str(name.relative_to(library.music)), "Low Tide", 3)
    other = library.take("Nora Pike/Live/second take.mp3", "High Tide", 5)
    library.back_up()
    library.rename(lost).unlink()
    library.scan()
    assert library.rename(other) == lost
    return [lost.name]


def _another_file_where_it_was_lost(library: Library) -> list[str]:
    """A renamed song is lost, and some other program puts a file there."""

    lost = library.take("Nora Pike/Live/first take.mp3", "High Tide", 3)
    library.back_up()
    now = library.rename(lost)
    now.unlink()
    library.scan()
    library.take(str(now.relative_to(library.music)), "High Tide", 5)
    library.scan()
    return [lost.name]


def _a_little_cut_then_renamed(library: Library) -> list[str]:
    """The last 8 % are lost, a scan reads the rest, and BeatNeat renames the song."""

    song = library.take("Nora Pike/Live/first take.mp3", "High Tide", 60)
    library.back_up()
    whole = song.read_bytes()
    _damage(song, whole[: int(len(whole) * 0.92)])
    library.scan()
    library.rename(song)
    return [song.name]


def _other_kinds_of_audio(library: Library) -> list[str]:
    names = [f"0{at} Speech.{kind}" for at, kind in enumerate(OTHER_KINDS, start=1)]
    for name in names:
        path = library.music / "Nora Pike" / "Speech" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(library.main.read_bytes())
    library.back_up()
    shutil.rmtree(library.music / "Nora Pike")
    return names


def _album_named_recycler(library: Library) -> list[str]:
    library.take("Recycler/01 Concrete.mp3", "Concrete", 3)
    library.back_up()
    shutil.rmtree(library.music / "Recycler")
    return ["01 Concrete.mp3"]


def _folder_without_a_backup(library: Library) -> list[str]:
    """A second Library folder that no backup copy belongs to: nobody knows what it lost."""

    other = library.music.parent / "Second Shelf"
    other.mkdir()
    song = _mp3(other / "01 Alone.mp3")
    library.service.add_root(other)
    library.service.scan(roots=[other])
    song.unlink()
    return [str(other), "1 Library folder has no backup copy"]


def _almost_the_same_name(library: Library) -> list[str]:
    """Windows keeps "ss" and a sharp s apart. The two songs have the same size."""

    lost = library.take("Nora Pike/Live/Strasse.mp3", "One", 3)
    other = library.take("Nora Pike/Live/Stra\N{LATIN SMALL LETTER SHARP S}e.mp3", "Two", 3)
    assert lost.stat().st_size == other.stat().st_size
    library.back_up()
    lost.unlink()
    return [lost.name]


def _stopped(library: Library) -> list[str]:
    """The person stops it after three files. The rest was not looked at."""

    real = library.service.backup_compare_audit
    asked: list[int] = []

    def stopped(*, progress: Any, **options: Any) -> dict[str, Any]:
        comparing: list[str] = []

        def told(done: int, total: int, text: str) -> None:
            if text.startswith("Comparing"):
                comparing.append(text)
            progress(done, total, text)

        def cancelled() -> bool:
            asked.extend(comparing[:1])
            return len(asked) > 3

        return real(**{**options, "progress": told, "is_cancelled": cancelled})

    library.patch.setattr(library.service, "backup_compare_audit", stopped)
    return ["Nothing found so far", "of 14"]


WAYS: tuple[Callable[[Library], list[str]], ...] = (
    _deleted_album,
    _deleted_single,
    _cut_short,
    _zeroed,
    _replaced,
    _moved_then_damaged,
    _kept_duplicate_damaged,
    _unreadable_folder,
    _unreadable_file,
    _file_that_does_not_open,
    _name_with_a_dot,
    _one_folder_too_high,
    _renamed_onto_a_lost_one,
    _old_and_new_name_taken,
    _place_taken,
    _another_file_where_it_was_lost,
    _a_little_cut_then_renamed,
    _other_kinds_of_audio,
    _album_named_recycler,
    _folder_without_a_backup,
    _almost_the_same_name,
    _stopped,
)


def _kept_name_taken(library: Library, lost: bool) -> list[str]:
    """The kept twin is renamed, and another song has its old name now. Its own backup copy is
    gone, so only the removed twin's copy asks for it. One of the two songs is lost."""

    kept, removed = library.remove_twin()
    (library.backup / kept.relative_to(library.music)).unlink()
    library.retitle(kept, "Higher Hopes")
    now = library.rename(kept)
    other = library.take(str(kept.relative_to(library.music)), "Undertow", 33)
    library.scan()
    (now if lost else other).unlink()
    library.scan()
    return [str(removed)]


def _place_of_a_twin_taken(library: Library, lost: bool) -> list[str]:
    """Another song is put where the removed twin was. Or the kept one is lost, and another song
    is put there: a scan gives it the record of the lost one."""

    kept, removed = library.remove_twin()
    (library.backup / kept.relative_to(library.music)).unlink()
    if lost:
        kept.unlink()
        library.scan()
    library.take(str((kept if lost else removed).relative_to(library.music)), "Undertow", 33)
    library.scan()
    return [str(removed)]


def _names_passed_on(library: Library, lost: bool) -> list[str]:
    """One song goes from One to Two to Three. The next one follows it, and a third is One."""

    first = library.take("Nora Pike/Live/a take.mp3", "One", 3)
    second = library.take("Nora Pike/Live/b take.mp3", "One", 7)
    library.back_up()
    places = [library.rename(first)]
    for title in ("Two", "Three"):
        library.retitle(places[-1], title)
        places.append(library.rename(places[-1]))
    if lost:
        places[-1].unlink()
    else:
        library.retitle(places[-1], "Four")
        library.rename(places[-1])
    library.scan()
    assert library.rename(second) == places[0]
    library.retitle(places[0], "Two")
    assert library.rename(places[0]) == places[1]
    third = library.take("Nora Pike/Live/a take.mp3", "One", 11)
    library.scan()
    assert library.rename(third) == places[0]
    return [str(first)]


def _swapped_after_new_titles(library: Library, lost: bool) -> list[str]:
    """Another program corrects two titles, then BeatNeat swaps the names of the two songs."""

    library.take("Nora Pike/Live/a.mp3", "One", 3)
    library.take("Nora Pike/Live/b.mp3", "Two", 7)
    library.scan()
    first, second = (library.rename(library.music / f"Nora Pike/Live/{at}.mp3") for at in "ab")
    library.back_up()
    library.retitle(first, "Three")
    aside = library.rename(first)
    library.retitle(second, "One")
    assert library.rename(second) == first
    library.retitle(aside, "Two")
    assert library.rename(aside) == second
    if lost:
        second.unlink()
    return [str(first)]


def _repaired(share: float, library: Library, lost: bool) -> list[str]:
    """A song loses its end, and BeatNeat then repairs its last frame, which is cut in two. Without
    a loss, the backup copy ends in the same half frame."""

    song = library.take("Nora Pike/Live/first take.mp3", "High Tide", 30)
    if lost:
        library.back_up()
    data = song.read_bytes()
    _damage(song, data[: int(len(data) * share)])
    library.scan() if lost else library.back_up()
    _store_audit(library.service, song, TRUNCATED)
    plan = library.service.preview_truncated_frame_repair([song])
    done = library.service.execute_truncated_frame_repair([song], plan["preview_id"])
    assert done["repaired_count"] == 1
    return [str(song), "It was already smaller than the backup copy when BeatNeat changed it."]


def _long_song(library: Library) -> Path:
    """Twenty seconds: a conversion compares fingerprints, and these need a few. Its tones come back
    only after 8.5 seconds: half of the fingerprint has to differ, with every version of ffmpeg."""

    song = library.music / "Nora Pike" / "Live" / "first take.mp3"
    song.parent.mkdir(parents=True)
    made = "aevalsrc='0.3*sin(2*PI*(220+110*floor(mod(t*2,17)))*t)+0.05*random(0)':d=20:s=44100"
    encode = [str(TOOL), "-v", "error", "-f", "lavfi", "-i", made, "-b:a", "128k", str(song)]
    subprocess.run(encode, check=True, timeout=60)
    tags = ID3(song)
    for frame, value in ((TIT2, "Long Way"), (TPE1, "Nora Pike"), (TALB, "Live")):
        tags.add(frame(encoding=3, text=[value]))
    tags.save(song)
    os.utime(song, LONG_AGO)
    return song


def _converted(target: str, library: Library, lost: bool) -> list[str]:
    """A song loses its second half, and BeatNeat then converts what is left."""

    song = _long_song(library)
    library.back_up()
    if lost:
        whole = song.read_bytes()
        _damage(song, whole[: len(whole) // 2])
        library.scan()
    assert library.convert(song, target).suffix == f".{target}"
    return [str(song), "It was already smaller than the backup copy when BeatNeat changed it."]


def _kept_copy_converted(library: Library, lost: bool) -> list[str]:
    """The kept twin loses its last second, and BeatNeat then converts it. The seconds alone
    would not tell that from a little less silence."""

    song = _long_song(library)
    twin = library.music / "Nora Pike" / "Copies" / song.name
    twin.parent.mkdir()
    shutil.copy2(song, twin)
    library.back_up()
    kept, removed = library.remove_twin(song, twin)
    (library.backup / kept.relative_to(library.music)).unlink()
    if lost:
        _damage(kept, kept.read_bytes()[:-16_000])
        library.scan()
    library.convert(kept, "flac")
    return [str(removed)]


def _converted_and_name_taken(library: Library, lost: bool) -> list[str]:
    """A song is converted, and another one is put where its original was."""

    (song, _said) = _converted("flac", library, False)
    made = Path(song).with_suffix(".flac")
    library.take(str(Path(song).relative_to(library.music)), "Undertow", 33)
    library.scan()
    if lost:
        made.unlink()
    return [song]


def _deleted_and_put_back(library: Library, lost: bool) -> list[str]:
    """Deleted in Library and copied back by hand: the deletion no longer explains a loss."""

    songs = library.album("Glass Harbor")
    library.delete(*songs)
    library.put_back(*songs)
    if lost:
        songs[1].unlink()
        library.scan()
    return [str(songs[1])]


def _put_back_and_converted(library: Library, lost: bool) -> list[str]:
    song = _long_song(library)
    library.back_up()
    library.delete(song)
    library.put_back(song)
    made = library.convert(song, "flac")
    if lost:
        made.unlink()
        library.scan()
    return [str(song)]


def _twin_put_back(library: Library, lost: bool) -> list[str]:
    """A removed duplicate is put back by hand and goes away again. The kept one is still there, or
    it goes too."""

    kept, removed = library.remove_twin()
    (library.backup / kept.relative_to(library.music)).unlink()
    library.put_back(removed)
    removed.unlink()
    if lost:
        kept.unlink()
    library.scan()
    return [str(removed)]


def _kept_place_taken(library: Library, lost: bool) -> list[str]:
    """Another, longer song has the name of the kept copy now, and BeatNeat then renames it. Or the
    kept copy itself got new tags from another program."""

    kept, removed = library.remove_twin()
    (library.backup / kept.relative_to(library.music)).unlink()
    if lost:
        kept.unlink()
        library.take(str(kept.relative_to(library.music)), "Undertow", 60)
        os.utime(kept)
    else:
        tags = ID3(kept)
        tags.add(TRCK(encoding=3, text=["7"]))
        tags.save(kept)
    library.scan()
    library.rename(kept)
    return [str(removed)]


def _kept_half_is_silent(library: Library, lost: bool) -> list[str]:
    """The second half of the kept copy is zeros: its size is the same, only its date is new."""

    kept, removed = library.remove_twin()
    (library.backup / kept.relative_to(library.music)).unlink()
    data = kept.read_bytes()
    if lost:
        kept.write_bytes(data[: len(data) // 2] + bytes(len(data) - len(data) // 2))
    os.utime(kept)
    return [str(removed)]


def _kept_in_another_format(kind: str, library: Library, lost: bool) -> list[str]:
    """Two encodings of one recording. The header of the kept one still says its whole length when
    the end is gone. Whole, and with a new date, its sound says that the song is there."""

    kept = _long_song(library)
    poor = library.music / "Nora Pike" / "Copies" / kept.name
    poor.parent.mkdir()
    encode = [str(TOOL), "-v", "error", "-i", str(kept), "-map", "0:a"]
    subprocess.run([*encode, "-b:a", "64k", str(poor)], check=True, timeout=60)
    good = kept.with_suffix(f".{kind}")
    faster = ["-movflags", "+faststart"] if kind == "m4a" else []
    subprocess.run([*encode, "-b:a", "192k", *faster, str(good)], check=True, timeout=60)
    kept.unlink()
    library.back_up()
    (library.backup / good.relative_to(library.music)).unlink()
    library.service.update_settings(
        {
            "duplicate_copies_required_proof": "fingerprint",
            "duplicate_copies_keep_per_format_class": "single_best",
        }
    )
    _fingerprint(library.service, [good, poor], "a" * 64)
    assert library.remove_twin(good, poor) == (good, poor)
    data = good.read_bytes()
    good.write_bytes(data[: int(len(data) * 0.6)] if lost else data)
    library.scan()
    return [str(poor)]


def _one_sound_two_titles(library: Library, lost: bool) -> list[str]:
    """The same sound stands in the backup under two titles. One file is lost, and the other one
    gets its title and its name: one file is not two songs."""

    songs = [library.take(f"Nora Pike/Live/{at}.mp3", title, 9) for at, title in ("a1", "b2")]
    library.scan()
    first, second = (library.rename(song) for song in songs)
    library.back_up()
    if lost:
        first.unlink()
        library.scan()
        library.retitle(second, "1")
        assert library.rename(second) == first
    else:
        library.retitle(second, "3")
        library.rename(second)
    return [str(first)]


# What a lost song is called when it isn't known to be missing.
CLASSES = {
    "kept_in_m4a": "not_compared",
    "kept_in_wma": "not_compared",
}
# Each chain twice: every song is there, or one of them is lost (or lost a part) on the way.
CHAINS: dict[str, Callable[[Library, bool], list[str]]] = {
    "kept_name_taken": _kept_name_taken,
    "place_of_a_twin_taken": _place_of_a_twin_taken,
    "names_passed_on": _names_passed_on,
    "swapped_after_new_titles": _swapped_after_new_titles,
    "repaired_a_little_cut": partial(_repaired, 0.95),
    "repaired_half": partial(_repaired, 0.5),
    "converted_to_flac": partial(_converted, "flac"),
    "converted_to_opus": partial(_converted, "opus"),
    "converted_and_name_taken": _converted_and_name_taken,
    "kept_copy_converted": _kept_copy_converted,
    "deleted_and_put_back": _deleted_and_put_back,
    "put_back_and_converted": _put_back_and_converted,
    "twin_put_back": _twin_put_back,
    "kept_place_taken": _kept_place_taken,
    "kept_half_is_silent": _kept_half_is_silent,
    "kept_in_m4a": partial(_kept_in_another_format, "m4a"),
    "kept_in_wma": partial(_kept_in_another_format, "wma"),
    "one_sound_two_titles": _one_sound_two_titles,
}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    made = Library(tmp_path, monkeypatch)
    try:
        yield made
    finally:
        made.service.close()


def _checked(qtbot: Any, library: Library) -> tuple[Any, BackupAnswer, list[int]]:
    page, _specs = open_page(qtbot, library.service, BackupCompareTool())
    page.resize(1040, 900)
    told: list[int] = []
    # What Tools and Home get: either number keeps them from saying OK.
    page.audited.connect(
        lambda _key, found, _headline: told.append(
            found + page.left_open.unread + page.left_open.unsolved
        )
    )
    answer = page.findChild(BackupAnswer)
    assert answer is not None
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    qtbot.waitUntil(lambda: answer._top.isVisible() or answer.clear_label.isVisible() or not told)
    return page, answer, told


def _all_texts(page: Any, answer: BackupAnswer) -> str:
    """The answer, and every file below it with what is known of it."""

    shown = [page.headline_label.text(), page.note_label.text()]
    shown += [label.text() for label in answer.findChildren(QLabel) if label.isVisibleTo(answer)]
    shown += [f"{row.payload['library_path']} {row.cells} {row.why}" for row in page.rows]
    return "\n".join(shown)


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
def test_a_whole_library_is_the_only_all_clear(qtbot: Any, library: Library, depth: str) -> None:
    library.service.update_settings({"backup_compare_depth": depth})
    page, answer, told = _checked(qtbot, library)
    assert page.headline_label.text() == "Nothing is missing"
    qtbot.waitUntil(lambda: page._view.shell.summary.property("outcome") == "ok")
    assert answer.clear_label.isVisible() and told == [0]
    assert answer.depth_label.isVisible() == (depth == "sizes")


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
def test_songs_that_changed_their_names_are_no_loss(
    qtbot: Any, library: Library, depth: str
) -> None:
    """Every song is there under a new name, and one has the name that another one had."""

    library.service.update_settings({"backup_compare_depth": depth})
    probe = library.take("Nora Pike/Live/probe.mp3", "High Tide", 1)
    library.scan()
    name = library.rename(probe)
    name.unlink()
    first = library.take(str(name.relative_to(library.music)), "Low Tide", 3)
    second = library.take("Nora Pike/Live/second take.mp3", "High Tide", 5)
    library.back_up()
    library.rename(first)
    assert library.rename(second) == first
    # The backup copy also got the new names, and keeps the old ones.
    shutil.copytree(library.music, library.backup, dirs_exist_ok=True)
    page, answer, told = _checked(qtbot, library)
    assert page.headline_label.text() == "Nothing is missing"
    assert answer.clear_label.isVisible() and told == [0]


def test_a_recycle_bin_is_named_and_is_no_loss(
    qtbot: Any, library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleted music in the recycle bin of the backup drive is not missing, but it is named."""

    deleted = library.backup / "$RECYCLE.BIN" / "S-1-5" / "$R1.mp3"
    deleted.parent.mkdir(parents=True)
    _mp3(deleted)
    monkeypatch.setattr(comparison.os.path, "ismount", lambda path: Path(path) == library.backup)
    page, answer, _told = _checked(qtbot, library)
    assert page.headline_label.text() == "Nothing is missing"
    assert str(library.backup / "$RECYCLE.BIN") in answer.system_label.text()
    assert answer.system_label.isVisible()


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
@pytest.mark.parametrize("way", WAYS, ids=lambda way: way.__name__.strip("_"))
def test_no_loss_or_damage_leaves_the_answer_green(
    qtbot: Any, library: Library, way: Callable[[Library], list[str]], depth: str
) -> None:
    library.service.update_settings({"backup_compare_depth": depth})
    names = way(library)
    page, answer, told = _checked(qtbot, library)
    said = _all_texts(page, answer)
    for name in names:
        assert name in said
    assert page.headline_label.text() != "Nothing is missing"
    assert not answer.clear_label.isVisible() and not answer._tiles.isVisible()
    assert page._view.shell.summary.property("outcome") != "ok"
    assert all(open_items > 0 for open_items in told)  # the Tools page and Home don't say OK
    assert MISSING in page._view.chips["class"].buttons


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
@pytest.mark.parametrize("lost", [False, True], ids=["there", "lost"])
@pytest.mark.parametrize("name", CHAINS)
def test_a_chain_of_changes_tells_a_loss_from_none(
    qtbot: Any, library: Library, name: str, lost: bool, depth: str
) -> None:
    library.service.update_settings({"backup_compare_depth": depth})
    if ("converted" in name or "kept_in" in name) and TOOL is None:
        pytest.skip("ffmpeg is required for synthetic conversion")
    if ("converted" in name or "kept_in" in name) and shutil.which("fpcalc") is None:
        pytest.skip("fpcalc is required to convert and to compare two formats")
    song, *words = CHAINS[name](library, lost)
    page, answer, told = _checked(qtbot, library)
    if not lost:
        assert page.headline_label.text() == "Nothing is missing", _all_texts(page, answer)
        assert answer.clear_label.isVisible() and told == [0]
        return
    # Only the lost song is named, and what is left of it.
    klass = CLASSES.get(name, MISSING)
    assert [
        (row.payload["library_path"], row.payload["class"])
        for row in page.rows
        if row.payload["class"] in OPEN
    ] == [(song, klass)]
    said = _all_texts(page, answer)
    for word in words:
        assert word in said
    tone = "danger" if klass == MISSING else "neutral"
    assert told == [1] and page._view.shell.summary.property("outcome") == tone
    if words:  # and how much was lost
        (row,) = page.rows
        facts = dict(BackupCompareTool().why(row).facts)
        assert "less than the backup copy" in facts["Size before the change"]


def _deleted_song(library: Library) -> list[Path]:
    library.delete(library.songs[0])
    return library.songs[:1]


def _deleted_in_one_go(library: Library) -> list[Path]:
    """One of them was deleted twice: it was put back in between."""

    songs = library.album("Salt Road")
    library.delete(songs[0])
    library.put_back(songs[0])
    library.delete(*songs)
    return songs


def _deleted_kept_copy(library: Library) -> list[Path]:
    """Both copies of a song were removed: one as a duplicate, the kept one in Library."""

    kept, removed = library.remove_twin()
    library.delete(kept)
    return [kept, removed]


def _unreadable_and_its_copy_lost(library: Library) -> list[Path]:
    """BeatNeat removed an unreadable file because a good copy was there. Then that one was lost.
    The removal is all that is known of the song."""

    song = library.take("Nora Pike/Old/Nora Pike - Long Way.mp3", "Long Way", 9)
    good = library.take("Nora Pike/Live/Long Way.mp3", "Long Way", 12)
    library.back_up()
    (library.backup / good.relative_to(library.music)).unlink()
    for place in ("application.duplicate_recycle", "automation.service"):
        library.patch.setattr(f"beatneat.{place}.is_network_path", lambda _path: True)
    _damage(song, bytes(song.stat().st_size))
    library.scan()
    words = {"title": "Long Way", "artist": "Nora Pike", "album": "Live"}
    _state(library.service, good, fingerprint_state="ready", **words)
    _state(
        library.service,
        song,
        fingerprint_state="failed",
        fingerprint_engine_version=2,
        fingerprint_failure_kind="not_audio",
        **words,
    )
    request: dict[str, Any] = {"paths": [str(song)]}
    plan = library.service.invoke("library.unreadable.recycle.preview", request)
    assert plan["confirmation_id"], plan["items"]
    request["confirmation_id"] = plan["confirmation_id"]
    library.service.invoke("library.unreadable.recycle.execute", request)
    good.unlink()
    library.scan()
    return [song]


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
@pytest.mark.parametrize(
    "way",
    [_deleted_song, _deleted_in_one_go, _deleted_kept_copy, _unreadable_and_its_copy_lost],
    ids=lambda way: way.__name__.strip("_"),
)
def test_a_song_that_beatneat_removed_is_named_and_never_all_clear(
    qtbot: Any, library: Library, way: Callable[[Library], list[Path]], depth: str
) -> None:
    library.service.update_settings({"backup_compare_depth": depth})
    songs = way(library)
    page, answer, told = _checked(qtbot, library)
    number = len(songs)
    assert page.headline_label.text() == "Nothing else is missing"
    assert page._view.shell.summary.property("outcome") == "neutral" and told == [number]
    assert answer.explained_label.text() == (
        "1 song of the backup was removed in BeatNeat"
        if number == 1
        else f"{number} songs of the backup were removed in BeatNeat"
    )
    assert answer.clear_label.text() == "Every other song of 1 backup copy is in the Library."
    # Every one of them can be ticked to come back: none "can't be put right here".
    review = page._view.shell.steps.facts[PAGE_REVIEW]
    assert review.text() == f"{number} removed in BeatNeat"
    assert answer.explained_button.text() == f"Show the {number}"
    answer.explained_button.click()
    listed = [page._view.listed[at] for at in range(len(page._view.listed))]
    assert {row.payload["library_path"] for row in listed} == {str(song) for song in songs}
    words = "Unreadable, removed" if "unreadable" in way.__name__ else "Deleted in Library"
    assert all(words in row.cells[2] for row in listed)
    # The recovery folder still has them.
    assert all(row.cells[3] == "Yes, from the recovery folder" for row in listed)
    # The API and the check-up say the same.
    found = library.service.backup_compare_audit(limit=1)
    assert (found["removed_in_app"], found["clear"]) == (number, False)


def test_the_review_step_counts_only_what_cant_be_put_right(qtbot: Any, library: Library) -> None:
    """A removed song comes back when somebody ticks it. One without its recovery copy, and one
    that was gone before the first scan, can't."""

    library.delete(library.songs[0], library.songs[1])
    page, _answer, _told = _checked(qtbot, library)
    review = page._view.shell.steps.facts[PAGE_REVIEW]
    assert review.text() == "2 removed in BeatNeat"
    adapter = page.adapter
    first, second = adapter._now
    adapter._now[first] = {**adapter._now[first], "restore_operation_id": None}
    adapter._count_listed()
    assert (
        adapter.review_left(page.left_open) == "1 removed in BeatNeat · 1 can't be put right here"
    )
    adapter._now[second] = {**adapter._now[second], "restore_operation_id": None}
    adapter._count_listed()
    assert adapter.review_left(LeftOpen(3, 2)) == "2 can't be put right here · 3 not checked"
    adapter._held.update({"before_first_scan": 4})
    assert adapter.review_left(LeftOpen(0, 6)) == "6 can't be put right here"


def test_the_check_up_and_the_list_of_tools_count_a_removed_song(
    qtbot: Any, library: Library
) -> None:
    def check() -> dict[str, Any]:
        run = library.service.invoke(
            "library.checkup.run", {"checks": ["backup_compare"], "deep": True}
        )
        (item,) = run["items"]
        return {key: item[key] for key in ("found", "removed_in_app", "unread", "unsolved")}

    row = _ToolRow("backup_compare", lambda _key: None)
    qtbot.addWidget(row)

    def told() -> tuple[str, str, str]:
        now = datetime.now(UTC)
        with library.service.session_factory() as session:
            record = ToolAuditRepository(session).load_all()["backup_compare"]
        state = read_tool_states(library.service.session_factory, now=now)["backup_compare"]
        facts = row_facts("backup_compare", state, now)
        assert facts.badge is not None
        row.show_audit(record, now, stale=False, checks=True)
        return facts.badge.text, record.summary, f"{row.count.text()} {row.what.text()}"

    assert check() == {"found": 0, "removed_in_app": 0, "unread": 0, "unsolved": 0}
    assert not any("removed" in words for words in told()[:2])
    library.delete(library.songs[0])
    assert check() == {"found": 0, "removed_in_app": 1, "unread": 0, "unsolved": 1}
    badge, summary, finding = told()
    assert badge == "1 removed or gone"
    assert summary == "1 removed in BeatNeat"
    assert finding.startswith("1 song of a backup copy that was removed in BeatNeat")
    library.put_back(library.songs[0])
    assert check() == {"found": 0, "removed_in_app": 0, "unread": 0, "unsolved": 0}


@pytest.mark.parametrize(
    ("then", "code"),
    [
        ("nothing", None),
        ("renamed", "no_inventory_record"),
        ("lost", "path_held_by_another_record"),
        ("lost and scanned", None),
    ],
)
def test_the_preview_of_a_restore_knows_what_the_restore_would_refuse(
    library: Library, then: str, code: str | None
) -> None:
    """A song is deleted, and another one is put in its place: BeatNeat can rename that one, or it
    gets lost. The preview says then whether the first one can come back, and a run agrees."""

    song = library.songs[0]
    library.delete(song)
    library.scan()
    if then != "nothing":
        library.take(str(song.relative_to(library.music)), "Undertow", 60)
        library.scan()
    if then == "renamed":
        assert library.rename(song) != song
    elif then != "nothing":
        song.unlink()
        if then == "lost and scanned":
            library.scan()
    listed = library.service.backup_compare_audit(classes=["removed_by_app", "unexpected"])
    ids = [
        item["restore_operation_id"] for item in listed["rows"] if item["restore_operation_id"]
    ] or [_last_removal(library)]
    plan = library.service.preview_recovery_restore(operation_ids=ids, synchronize_plex=False)
    assert [item["code"] for item in plan["refused"]] == ([code] if code else [])
    assert plan["restorable_count"] == (0 if code else 1)
    if code is None:
        done = library.service.execute_recovery_restore(
            operation_ids=ids,
            confirmation_id=str(plan["confirmation_id"]),
            synchronize_plex=False,
        )
        assert (done["restored_count"], done["failed_count"]) == (1, 0) and song.exists()


def _last_removal(library: Library) -> str:
    with library.service.session_factory() as session:
        return str(
            session.execute(
                text(
                    "SELECT operation_id FROM duplicate_recovery_events "
                    "WHERE event_type = 'COMPLETED' ORDER BY sequence DESC"
                )
            ).scalar()
        )


def test_the_manifest_check_names_the_lost_song_of_a_chain(library: Library) -> None:
    """The files that are there under other names now are never named in its place."""

    library.take("Nora Pike/Live/a take.mp3", "One", 3)
    library.service.check_library_manifest()
    song = Path(_names_passed_on(library, lost=True)[0])
    found = library.service.check_library_manifest()["findings"]
    assert song.name in [Path(item["path"]).name for item in found if item["kind"] == "missing"]


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
def test_a_lost_song_is_named_once_with_a_manifest_check(
    qtbot: Any, library: Library, depth: str
) -> None:
    """The manifest check knows the song by its last name, the backup copy by an earlier one."""

    library.service.update_settings({"backup_compare_depth": depth})
    song = library.take("Nora Pike/Live/first take.mp3", "High Tide", 3)
    library.back_up()
    now = library.rename(song)
    library.service.check_library_manifest()
    now.unlink()
    library.service.check_library_manifest()
    page, _answer, told = _checked(qtbot, library)
    assert [row.payload["library_path"] for row in page.rows] == [str(song)] and told == [1]
