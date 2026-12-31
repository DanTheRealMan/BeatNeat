"""0.9.9: Compare with backup copies says "Nothing is missing" only for what it compared.

A folder, file or link it could not look into, a name that starts with a dot, a file BeatNeat
wrote or moved that was damaged later, and a kept copy that is empty now are named. Synthetic
files in temporary folders only.
"""

from __future__ import annotations

import os
import random
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import backup_comparison as comparison
from beatneat.application.library_history import (
    KnownFile,
    LibraryHistory,
    Removal,
    Write,
    path_key,
)
from beatneat.domain.chromaprint import SECONDS_PER_ITEM, compress_fingerprint
from beatneat.domain.genre_restore import MirrorRoot, parse_mirror_root


def _put(path: Path, data: bytes = b"x" * 9_000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _pair(tmp_path: Path) -> MirrorRoot:
    (tmp_path / "Music").mkdir(exist_ok=True)
    return parse_mirror_root(f"{tmp_path / 'Music'}={tmp_path / 'mirror'}")


def _both(tmp_path: Path, relative: str, data: bytes = b"x" * 9_000) -> tuple[Path, Path]:
    return _put(tmp_path / "Music" / relative, data), _put(tmp_path / "mirror" / relative, data)


def _history(*paths: Path, size: int | None = None, outside: bool = False) -> LibraryHistory:
    history = LibraryHistory()
    for number, path in enumerate(paths, start=1):
        key = path_key(str(path))
        history.seen.add(key)
        history.current[key] = number
        history.record_path[number] = str(path)
        history.discovered[number] = datetime(2026, 1, 1, tzinfo=UTC)
        found = path.stat().st_size if path.is_file() else 0
        history.known[key] = KnownFile(found if size is None else size, outside)
    return history


def _write(before: int, after: int, *, sha: str | None = None, was: str = "") -> Write:
    return Write("2026-10-01 12:00:00", "metadata", 1, before, was, after, sha, None)


def _journal(history: LibraryHistory, path: Path, *writes: Write) -> None:
    """``writes`` of ``path``, newest first."""

    history.written.add(path_key(str(path)))
    history.writes = lambda trail: list(writes) if trail.last == path_key(str(path)) else []


def _twin(history: LibraryHistory, gone: Path, kept: Path, size: int, detail: str | None) -> None:
    """BeatNeat removed ``gone`` as a duplicate of ``kept``."""

    known = history.removals.setdefault(path_key(str(gone)), [])
    number = len(history.removals)
    history.seen.add(path_key(str(gone)))
    known.append(
        Removal(
            operation_id=f"{number:032x}",
            sequence=number,
            kind="library_delete",
            path=str(gone),
            reason="duplicate",
            detail=detail,
            destination="managed_recovery",
            recovery_path=None,
            size_bytes=size,
            kept_path=str(kept),
            run_id=None,
            occurred_at="2026-11-01T00:00:00+00:00",
        )
    )


def _named(result: comparison.Comparison) -> list[tuple[str, str, str]]:
    return [(item.kind, item.klass, Path(item.library_path).name) for item in result.findings]


def _refuse(monkeypatch: pytest.MonkeyPatch, *folders: Path) -> None:
    real = os.scandir

    def scandir(folder: Any) -> Any:
        if Path(folder) in folders:
            raise PermissionError(13, "Access is denied")
        return real(folder)

    monkeypatch.setattr(comparison.os, "scandir", scandir)


# -- what could not be looked into -----------------------------------------------------------------


def test_a_backup_folder_that_does_not_open_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here, _copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    lost = _put(tmp_path / "mirror" / "Artist" / "Lost Album" / "01 Lost.mp3").parent
    _refuse(monkeypatch, lost)
    result = comparison.compare([_pair(tmp_path)], _history(here))
    (found,) = result.findings
    assert (found.kind, found.klass) == ("unreadable", "not_compared")
    assert found.mirror_path == found.unread_path == str(lost)
    assert found.library_path == str(tmp_path / "Music" / "Artist" / "Lost Album")
    assert "Access is denied" in str(found.problem)
    assert result.counts["not_compared"] == 1 and result.counts["unchanged"] == 1


def test_a_library_folder_that_does_not_open_never_makes_its_songs_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song, _copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    history = _history(song)
    _refuse(monkeypatch, song.parent)
    result = comparison.compare([_pair(tmp_path)], history)
    assert _named(result) == [("unreadable", "not_compared", "01 Here.mp3")]
    assert result.findings[0].unread_path == str(song.parent)


def test_a_file_whose_size_can_not_be_read_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here, _copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    bad = _put(tmp_path / "mirror" / "Artist" / "Album" / "02 Bad.mp3")
    real = os.scandir

    class Entry:
        def __init__(self, entry: os.DirEntry[str]) -> None:
            self._entry = entry

        def __getattr__(self, name: str) -> Any:
            return getattr(self._entry, name)

        def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
            raise OSError(1392, "The file or directory is corrupted and unreadable")

    class Listing:
        def __init__(self, folder: Any) -> None:
            with real(folder) as entries:
                self._entries = [
                    Entry(entry) if entry.name == bad.name else entry for entry in entries
                ]

        def __enter__(self) -> Any:
            return iter(self._entries)

        def __exit__(self, *_error: object) -> None:
            return None

    # comparison.os is the shared os module. Restore scandir before tmp_path
    # teardown, where os.walk needs the real iterator, not our test context manager.
    with monkeypatch.context() as patch:
        patch.setattr(comparison.os, "scandir", Listing)
        result = comparison.compare([_pair(tmp_path)], _history(here))
    assert _named(result) == [("unreadable", "not_compared", "02 Bad.mp3")]


def test_a_linked_folder_is_named_and_not_followed(tmp_path: Path) -> None:
    here, _copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    _put(tmp_path / "elsewhere" / "01 Lost.mp3")
    link = tmp_path / "mirror" / "Artist" / "Linked"
    try:
        os.symlink(tmp_path / "elsewhere", link, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create links")
    result = comparison.compare([_pair(tmp_path)], _history(here))
    assert _named(result) == [("unreadable", "not_compared", "Linked")]
    assert result.findings[0].problem == comparison.LINK


def test_the_systems_own_folders_at_the_top_of_a_drive_are_not_music(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here, _copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    system = tmp_path / "mirror" / "System Volume Information"
    system.mkdir()
    _put(tmp_path / "mirror" / "$RECYCLE.BIN" / "S-1-5" / "$R1.mp3")
    # Deeper down the same name is a folder like any other.
    _put(tmp_path / "mirror" / "Artist" / "lost+found" / "01 Lost.mp3")
    # So is an album with the name that recycle bins once had.
    _put(tmp_path / "mirror" / "Recycler" / "01 Album.mp3")
    _refuse(monkeypatch, system)
    drive = tmp_path / "mirror"
    monkeypatch.setattr(comparison.os.path, "ismount", lambda path: Path(path) == drive)
    result = comparison.compare([_pair(tmp_path)], _history(here))
    assert _named(result) == [
        ("missing", "before_first_scan", "01 Lost.mp3"),
        ("missing", "before_first_scan", "01 Album.mp3"),
    ]
    named = result.mirrors[0]["system_folders"]
    assert sorted(Path(path).name for path in named) == ["$RECYCLE.BIN", system.name]
    # In a folder of a drive they are folders like any other.
    monkeypatch.setattr(comparison.os.path, "ismount", lambda _path: False)
    result = comparison.compare([_pair(tmp_path)], _history(here))
    assert ("missing", "before_first_scan", "$R1.mp3") in _named(result)
    assert ("unreadable", "not_compared", system.name) in _named(result)


def test_two_files_that_do_not_open_are_not_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song, copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    real = Path.open

    def refuse(self: Path, *args: Any, **options: Any) -> Any:
        if self.suffix == ".mp3":
            raise OSError(23, "Data error (cyclic redundancy check)")
        return real(self, *args, **options)

    monkeypatch.setattr(Path, "open", refuse)
    result = comparison.compare([_pair(tmp_path)], _history(song), depth="hashes")
    assert _named(result) == [("unreadable", "not_compared", "01 Here.mp3")]
    assert result.findings[0].unread_path in (str(song), str(copy))
    assert not result.counts["unchanged"]


# -- names that start with a dot -------------------------------------------------------------------


@pytest.mark.parametrize(
    "relative",
    [
        "Band/...And Songs For Everyone/01 Lost.mp3",
        ".38 Example/Album/01 Lost.mp3",
        "Band/Album/...Later.mp3",
        "Band/Album/._not a sidecar.mp3",
    ],
)
def test_a_name_that_starts_with_a_dot_is_compared(tmp_path: Path, relative: str) -> None:
    here, _copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    lost = _put(tmp_path / "mirror" / relative)
    history = _history(here, tmp_path / "Music" / relative)
    result = comparison.compare([_pair(tmp_path)], history)
    assert _named(result) == [("missing", "unexpected", lost.name)]


@pytest.mark.parametrize(
    "relative",
    [
        f"Artist/Album/.01 Song.{'a' * 32}.stage.mp3",
        f"Artist/Album/.01 Song.{'a' * 32}.undo-stage.mp3",
        f"Artist/Album/.01 Song.{'a' * 32}.conversion-restore.mp3",
        f"Artist/Album/.{'b' * 32}.frame-repair.mp3",
        "Artist/Album/.4120-99887766.frame-restore.mp3",
        f"Artist/Album/.convert-{'c' * 32}/.audio.flac",
        f"Artist/Album/01 Song.{'d' * 32}.stage.mp3",
    ],
)
def test_beatneats_own_working_copies_are_never_music(tmp_path: Path, relative: str) -> None:
    here, _copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    _put(tmp_path / "mirror" / relative)
    result = comparison.compare([_pair(tmp_path)], _history(here))
    assert result.findings == [] and result.listed == 1


def test_the_note_file_a_mac_writes_beside_a_song_is_not_a_song(tmp_path: Path) -> None:
    here, _copy = _both(tmp_path, "Artist/Album/01 Here.mp3")
    _put(
        tmp_path / "mirror" / "Artist" / "Album" / "._01 Here.mp3", b"\x00\x05\x16\x07" + b"\0" * 90
    )
    result = comparison.compare([_pair(tmp_path)], _history(here))
    assert result.findings == [] and result.listed == 1


# -- a song BeatNeat wrote, moved or kept, damaged later -------------------------------------------


def _changed(tmp_path: Path, now: int) -> tuple[Path, Path]:
    song = _put(tmp_path / "Music" / "Artist" / "Album" / "01 Song.mp3", b"x" * now)
    return song, _put(tmp_path / "mirror" / "Artist" / "Album" / "01 Song.mp3", b"x" * 9_000)


def test_a_song_beatneat_wrote_and_left_so_is_only_counted(tmp_path: Path) -> None:
    song, _copy = _changed(tmp_path, 9_100)
    history = _history(song)
    _journal(history, song, _write(9_000, 9_100))
    result = comparison.compare([_pair(tmp_path)], history)
    assert result.findings == [] and result.counts["written_by_app"] == 1


def test_a_written_song_cut_short_later_is_named(tmp_path: Path) -> None:
    song, _copy = _changed(tmp_path, 500)
    history = _history(song, size=9_100)
    _journal(history, song, _write(9_000, 9_100))
    result = comparison.compare([_pair(tmp_path)], history)
    assert _named(result) == [("changed", "unexpected", "01 Song.mp3")]


def test_a_scan_after_the_damage_does_not_hide_it(tmp_path: Path) -> None:
    song, _copy = _changed(tmp_path, 500)
    history = _history(song, outside=True)
    _journal(history, song, _write(9_000, 9_100))
    result = comparison.compare([_pair(tmp_path)], history)
    assert _named(result) == [("changed", "unexpected", "01 Song.mp3")]


def test_a_write_after_the_damage_does_not_hide_it(tmp_path: Path) -> None:
    song, _copy = _changed(tmp_path, 600)
    history = _history(song)
    _journal(history, song, _write(500, 600), _write(9_000, 9_100))
    result = comparison.compare([_pair(tmp_path)], history)
    assert _named(result) == [("changed", "unexpected", "01 Song.mp3")]


def test_a_smaller_cover_beatneat_wrote_explains_a_smaller_song(tmp_path: Path) -> None:
    song, _copy = _changed(tmp_path, 4_000)
    history = _history(song)
    _journal(history, song, _write(9_050, 4_000), _write(9_000, 9_050))
    result = comparison.compare([_pair(tmp_path)], history)
    assert result.findings == [] and result.counts["written_by_app"] == 1


def test_a_write_the_library_has_not_read_back_yet_is_beatneats(tmp_path: Path) -> None:
    song, _copy = _changed(tmp_path, 9_100)
    history = _history(song, size=9_000, outside=True)
    _journal(history, song, _write(9_000, 9_100))
    result = comparison.compare([_pair(tmp_path)], history)
    assert result.findings == [] and result.counts["written_by_app"] == 1


def test_a_repair_the_next_scan_saw_is_beatneats(tmp_path: Path) -> None:
    song, _copy = _changed(tmp_path, 7_000)
    key = path_key(str(song))
    history = _history(song, outside=True)
    history.written.add(key)
    repair = Write("2026-10-01 12:00:00", "repair", 1, 9_000, None, 7_000, None, None, True)
    history.remade[key] = [repair]
    result = comparison.compare([_pair(tmp_path)], history)
    assert result.findings == [] and result.counts["written_by_app"] == 1
    song.write_bytes(b"x" * 500)
    result = comparison.compare([_pair(tmp_path)], history)
    assert _named(result) == [("changed", "unexpected", "01 Song.mp3")]


def test_by_hash_a_written_song_must_still_be_what_was_written(tmp_path: Path) -> None:
    song, copy = _changed(tmp_path, 9_100)
    sha, was = comparison.sha256_of(song), comparison.sha256_of(copy)
    history = _history(song)
    _journal(history, song, _write(9_000, 9_100, sha=sha, was=was or ""))
    result = comparison.compare([_pair(tmp_path)], history, depth="hashes")
    assert result.findings == [] and result.counts["written_by_app"] == 1
    song.write_bytes(b"\0" * 9_100)
    result = comparison.compare([_pair(tmp_path)], history, depth="hashes")
    assert _named(result) == [("changed", "unexpected", "01 Song.mp3")]


@pytest.mark.parametrize(("now", "kind"), [(b"", "zero_length"), (b"x" * 500, "changed")])
def test_a_moved_song_damaged_later_is_named(tmp_path: Path, now: bytes, kind: str) -> None:
    old = tmp_path / "Music" / "Artist" / "Album" / "1 song.mp3"
    new = _put(tmp_path / "Music" / "Artist" / "Album" / "01 Song.mp3", now)
    _put(tmp_path / "mirror" / "Artist" / "Album" / "1 song.mp3")
    history = _history(new, size=9_000)
    history.seen.add(path_key(str(old)))
    history.moves[path_key(str(old))] = path_key(str(new))
    _journal(history, new, _write(9_000, 9_000))
    result = comparison.compare([_pair(tmp_path)], history)
    (found,) = result.findings
    assert (found.kind, found.klass, found.current_path) == (kind, "unexpected", str(new))
    new.write_bytes(b"x" * 9_000)
    whole = comparison.compare([_pair(tmp_path)], history)
    assert whole.findings == [] and whole.counts["moved_by_app"] == 1


def test_a_converted_song_that_was_renamed_later_is_whole(tmp_path: Path) -> None:
    wav = tmp_path / "Music" / "Artist" / "01.wav"
    flac = wav.with_suffix(".flac")
    song = _put(wav.with_name("01 Song.flac"), b"x" * 5_000)
    _put(tmp_path / "mirror" / "Artist" / "01.wav", b"x" * 9_000)
    history = _history(song)
    keys = [path_key(str(path)) for path in (wav, flac, song)]
    history.moves = {keys[0]: keys[1], keys[1]: keys[2]}
    made = Write("2026-09-01 12:00:00", "conversion", 1, 9_000, None, 5_000, None, None, True)
    history.remade = {keys[0]: [made], keys[1]: [made]}
    _journal(history, song, _write(5_000, 5_000))
    result = comparison.compare([_pair(tmp_path)], history)
    assert result.findings == [] and result.counts["moved_by_app"] == 1
    song.write_bytes(b"x" * 500)
    result = comparison.compare([_pair(tmp_path)], history)
    assert _named(result) == [("changed", "unexpected", "01.wav")]


@pytest.mark.parametrize("now", [b"", b"x" * 500, bytes(20_000)], ids=["empty", "cut", "zeros"])
def test_a_duplicate_whose_kept_copy_was_damaged_is_not_explained(
    tmp_path: Path, now: bytes
) -> None:
    kept = _put(tmp_path / "Music" / "Artist" / "Album" / "01 Song.flac", b"x" * 20_000)
    recorded = kept.stat().st_mtime_ns
    gone = tmp_path / "Music" / "Artist" / "Copies" / "01 Song.mp3"
    _put(tmp_path / "mirror" / "Artist" / "Copies" / "01 Song.mp3")
    history = _history(kept, size=20_000)
    history.known[path_key(str(kept))] = KnownFile(
        20_000, modified_time_ns=recorded, read="2026-10-01 00:00:00.000000"
    )
    _twin(history, gone, kept, 9_000, None)
    # Its size and its date are the recorded ones.
    whole = comparison.compare([_pair(tmp_path)], history)
    assert [item.klass for item in whole.findings] == ["poorer_duplicate"]
    kept.write_bytes(now)
    os.utime(kept, ns=(recorded + 10**9, recorded + 10**9))
    (found,) = comparison.compare([_pair(tmp_path)], history).findings
    assert found.current_path == str(kept)
    # Nothing could compare the sound: that is no loss that is known, and no all-clear.
    note = comparison.KEPT_UNPROVEN_NOTE if now else comparison.EMPTY_NOTE
    assert (found.klass, found.note) == ("not_compared" if now else "unexpected", note)


def _tune(seconds: float, *, seed: int = 1, silent: float = 0) -> str:
    """The fingerprint of a made-up song; its last ``silent`` seconds have no sound."""

    draw = random.Random(seed)
    items = [draw.getrandbits(32) for _ in range(round(seconds / SECONDS_PER_ITEM))]
    quiet = round(silent / SECONDS_PER_ITEM)
    return compress_fingerprint([*items[: len(items) - quiet], *([627_964_279] * quiet)])


@pytest.mark.parametrize(
    ("heard", "klass"),
    [
        (_tune(180), "poorer_duplicate"),
        (_tune(180.3), "poorer_duplicate"),
        (_tune(178), "not_compared"),
        (_tune(180, silent=20), "not_compared"),
        (_tune(108), "unexpected"),
        (_tune(180, seed=2), "unexpected"),
        (_tune(240, seed=3), "unexpected"),
        (None, "not_compared"),
    ],
    ids=["whole", "longer", "2 s less", "zeros", "cut", "another", "a longer one", "unreadable"],
)
def test_a_kept_copy_without_a_record_is_there_only_by_its_sound(
    tmp_path: Path, heard: str | None, klass: str
) -> None:
    kept = _put(tmp_path / "Music" / "Artist" / "Album" / "01 Song.flac", b"x" * 20_000)
    gone = tmp_path / "Music" / "Artist" / "Copies" / "01 Song.mp3"
    copy = _put(tmp_path / "mirror" / "Artist" / "Copies" / "01 Song.mp3")
    history = _history(kept)
    _twin(history, gone, kept, copy.stat().st_size, "same_fingerprint")
    said: list[str] = []
    whole = _tune(180)
    result = comparison.compare(
        [_pair(tmp_path)],
        history,
        fingerprint=lambda path: heard if Path(path) == kept else whole,
        progress=lambda _done, _total, text: said.append(text),
    )
    assert [item.klass for item in result.findings] == [klass]
    assert "Comparing the sound of kept copies: 1" in said


def test_a_stop_while_sounds_are_compared_goes_on_with_the_first_that_was_not(
    tmp_path: Path,
) -> None:
    kept = _put(tmp_path / "Music" / "Artist" / "Album" / "01 Song.flac", b"x" * 20_000)
    history = _history(kept)
    for number in range(40):
        gone = tmp_path / "Music" / "Artist" / "Copies" / f"{number:02}.mp3"
        copy = _put(tmp_path / "mirror" / "Artist" / "Copies" / gone.name)
        _twin(history, gone, kept, copy.stat().st_size, "same_fingerprint")
    heard: list[str] = []

    def fingerprint(path: str) -> str:
        heard.append(path)
        return _tune(60)

    options: dict[str, Any] = {"fingerprint": fingerprint}
    first = comparison.compare(
        [_pair(tmp_path)], history, **options, is_cancelled=lambda: len(heard) > 10
    )
    assert first.stopped and 0 < first.next_offset < 40
    assert first.counts["poorer_duplicate"] == first.next_offset
    rest = comparison.compare(
        [_pair(tmp_path)],
        history,
        **options,
        start=first.next_offset,
        previous_listing_revision=first.listing_revision,
    )
    assert not rest.stopped
    assert first.counts["poorer_duplicate"] + rest.counts["poorer_duplicate"] == 40
