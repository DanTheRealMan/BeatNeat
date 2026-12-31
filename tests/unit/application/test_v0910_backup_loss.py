"""0.9.10: a lost or damaged song never hides behind an old date, a second backup copy, an old
finding or a conversion. Synthetic files in temporary folders only.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application import backup_comparison as comparison
from beatneat.application.library_history import (
    KnownFile,
    LibraryHistory,
    Removal,
    Write,
    path_key,
)
from beatneat.application.library_manifest import ManifestEntry
from beatneat.application.manifest_check import diff, still_true
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.synthetic_media import write_mp2
from beatneat.automation.service import AutomationService
from beatneat.domain.genre_restore import MirrorRoot, parse_mirror_root


def _put(path: Path, size: int = 9_000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def _pair(tmp_path: Path, mirror: str = "mirror") -> MirrorRoot:
    (tmp_path / "Music").mkdir(exist_ok=True)
    return parse_mirror_root(f"{tmp_path / 'Music'}={tmp_path / mirror}")


def _history(sizes: Mapping[Path, int], *, outside: bool = False) -> LibraryHistory:
    """Songs that a scan of 1 December read with these sizes."""

    history = LibraryHistory()
    for number, (path, size) in enumerate(sizes.items(), start=1):
        key = path_key(str(path))
        history.seen.add(key)
        history.current[key] = number
        history.record_path[number] = str(path)
        history.discovered[number] = datetime(2026, 12, 1, tzinfo=UTC)
        history.known[key] = KnownFile(size, outside)
    return history


def _removal(path: Path, size: int, **values: Any) -> Removal:
    facts = {
        "operation_id": "b" * 32,
        "sequence": 1,
        "path": str(path),
        "kind": "library_delete",
        "reason": "deleted",
        "detail": None,
        "destination": "managed_recovery",
        "recovery_path": None,
        "size_bytes": size,
        "kept_path": None,
        "run_id": None,
        "occurred_at": "2026-12-03T12:00:00+00:00",
    }
    return Removal(**{**facts, **values})


def _write(before: int, after: int) -> Write:
    return Write("2026-12-02 12:00:00", "metadata", 1, before, None, after, None, None)


def _named(result: comparison.Comparison) -> list[tuple[str, str, str]]:
    return [(item.kind, item.klass, Path(item.library_path).name) for item in result.findings]


# A song that keeps its old date ------------------------------------------------------------------


@pytest.mark.parametrize("outside", [False, True])
def test_a_song_cut_short_with_its_old_date_is_named(tmp_path: Path, outside: bool) -> None:
    song = _put(tmp_path / "Music" / "01 Song.mp3", 500)
    os.utime(song, (1_600_000_000, 1_600_000_000))
    _put(tmp_path / "mirror" / "01 Song.mp3")
    # A later scan may have read the damaged file: then it saw the change.
    history = _history({song: 500 if outside else 9_000}, outside=outside)
    result = comparison.compare([_pair(tmp_path)], history)
    assert _named(result) == [("changed", "unexpected", "01 Song.mp3")]


def test_a_song_that_differed_when_beatneat_first_read_it_keeps_its_own_class(
    tmp_path: Path,
) -> None:
    song = _put(tmp_path / "Music" / "01 Song.mp3", 8_800)
    os.utime(song, (1_600_000_000, 1_600_000_000))
    _put(tmp_path / "mirror" / "01 Song.mp3")
    result = comparison.compare([_pair(tmp_path)], _history({song: 8_800}))
    assert _named(result) == [("changed", "before_first_scan", "01 Song.mp3")]


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
def test_empty_files_are_never_unchanged(tmp_path: Path, depth: Any) -> None:
    both = _put(tmp_path / "Music" / "01 Both.mp3", 0)
    _put(tmp_path / "mirror" / "01 Both.mp3", 0)
    whole = _put(tmp_path / "Music" / "02 Copy.mp3")
    _put(tmp_path / "mirror" / "02 Copy.mp3", 0)
    history = _history({both: 0, whole: 9_000})
    result = comparison.compare([_pair(tmp_path)], history, depth=depth)
    assert _named(result) == [
        ("zero_length", "unexpected", "01 Both.mp3"),
        ("unreadable", "not_compared", "02 Copy.mp3"),
    ]


# Is it the right folder? -------------------------------------------------------------------------


def test_a_backup_folder_says_how_many_of_its_files_have_a_place_in_the_library(
    tmp_path: Path,
) -> None:
    songs = [tmp_path / "Music" / "Artist" / f"{number:02}.mp3" for number in range(1, 13)]
    for song in songs:
        _put(song)
        _put(tmp_path / "mirror" / song.relative_to(tmp_path / "Music"))
    result = comparison.compare([_pair(tmp_path)], _history({song: 9_000 for song in songs}))
    assert result.mirrors[0]["matched"] == 12 and result.findings == []
    (tmp_path / "above").mkdir()
    (tmp_path / "mirror").rename(tmp_path / "above" / "Music")
    result = comparison.compare(
        [_pair(tmp_path, "above")], _history({song: 9_000 for song in songs})
    )
    assert result.mirrors[0] | {"matched": 0, "files": 12} == result.mirrors[0]
    # Songs that BeatNeat renamed or that were lost since have a place in its records.
    for song in songs:
        song.rename(song.with_name(f"New {song.name}"))
    result = comparison.compare(
        [_pair(tmp_path, "above/Music")], _history({song: 9_000 for song in songs})
    )
    assert result.mirrors[0]["matched"] == 12


# One song, one row -------------------------------------------------------------------------------


def test_a_song_lost_from_two_backup_copies_is_one_row(tmp_path: Path) -> None:
    song = tmp_path / "Music" / "01 Song.mp3"
    for mirror, size in (("mirror", 9_000), ("second", 8_000)):
        _put(tmp_path / mirror / "01 Song.mp3", size)
    pairs = [_pair(tmp_path), _pair(tmp_path, "second")]
    history = _history({song: 9_000})
    result = comparison.compare(pairs, history)
    assert len(result.findings) == 2
    rows = comparison.one_per_song(item.document() for item in result.findings)
    assert [row["library_path"] for row in rows] == [str(song)]
    assert [
        (Path(copy["mirror_path"]).parent.name, copy["mirror_size"]) for copy in rows[0]["copies"]
    ] == [
        ("mirror", 9_000),
        ("second", 8_000),
    ]
    # Back from the first copy: the other one is older and no loss any more.
    again = comparison.compare_again(rows, [str(tmp_path / "Music")], lambda: history)
    assert again == rows
    _put(song, 9_000)
    left = comparison.compare_again(rows, [str(tmp_path / "Music")], lambda: history)
    assert [(row["kind"], row["mirror_size"]) for row in left] == [("changed", 8_000)]


def test_the_worst_finding_stands_for_the_song() -> None:
    def item(index: int, klass: str, kind: str) -> dict[str, Any]:
        return {
            "index": index,
            "class": klass,
            "kind": kind,
            "library_path": "C:/Music/01 Song.mp3",
            "mirror_path": f"C:/Mirror {index}/01 Song.mp3",
            "mirror_size": 9_000,
        }

    rows = comparison.one_per_song(
        [item(0, "before_first_scan", "changed"), item(1, "unexpected", "changed")]
    )
    assert [(row["index"], row["class"], len(row["copies"])) for row in rows] == [
        (1, "unexpected", 2)
    ]


# A finding of the Library manifest check ---------------------------------------------------------


def _found(path: Path, kind: str, size: int | None, before: int) -> dict[str, Any]:
    return {"path": str(path), "kind": kind, "size": size, "previous_size": before, "note": "n"}


def test_an_old_finding_goes_when_the_song_is_back(tmp_path: Path) -> None:
    song = tmp_path / "Music" / "01 Song.mp3"
    history = _history({song: 9_000})
    missing = _found(song, "missing", None, 9_000)
    empty = _found(song, "zero_length", 0, 9_000)
    changed = _found(song, "changed", 500, 9_000)
    assert still_true(missing, history) is not None
    _put(song, 0)
    assert {still_true(item, history)["kind"] for item in (missing, empty, changed)} == {  # type: ignore[index]
        "zero_length"
    }
    _put(song, 500)
    assert still_true(changed, history) is not None
    assert still_true(missing, history)["kind"] == "changed"  # type: ignore[index]
    _put(song, 9_000)
    assert [still_true(item, history) for item in (missing, empty, changed)] == [None] * 3
    # The backup copy may be an older one.
    _put(song, 8_700)
    assert still_true(missing, history, copy_size=8_700) is None


# The scheduled check -----------------------------------------------------------------------------


def _entry(path: Path, size: int, sha: str = "a") -> ManifestEntry:
    return ManifestEntry(
        root=str(path.parent), relative=path.name, size=size, mtime_ns=1, sha256=sha * 64
    )


def _checked(
    before: list[ManifestEntry], now: list[ManifestEntry], history: LibraryHistory
) -> list[tuple[str, str]]:
    findings, _counts = diff(before, now, history)
    return [(item["kind"], Path(item["path"]).name) for item in findings]


def test_the_check_names_a_song_damaged_after_beatneat_wrote_it(tmp_path: Path) -> None:
    song = tmp_path / "01 Song.mp3"
    key = path_key(str(song))
    history = _history({song: 9_100})
    history.written.add(key)
    history.writes = lambda trail: [_write(9_000, 9_100)] if trail.last == key else []
    before = [_entry(song, 9_000)]
    assert _checked(before, [_entry(song, 9_100, "b")], history) == []
    assert _checked(before, [_entry(song, 500, "b")], history) == [("changed", "01 Song.mp3")]


def test_the_check_names_a_song_damaged_where_beatneat_moved_it(tmp_path: Path) -> None:
    old, new = tmp_path / "01 Old.mp3", tmp_path / "01 New.mp3"
    history = _history({new: 9_000})
    history.moves[path_key(str(old))] = path_key(str(new))
    before = [_entry(old, 9_000)]
    assert _checked(before, [_entry(new, 9_000)], history) == []
    assert _checked(before, [_entry(new, 500, "b")], history) == [("changed", "01 New.mp3")]
    assert _checked(before, [_entry(new, 0, "c")], history) == [("zero_length", "01 New.mp3")]


def test_the_check_names_a_duplicate_whose_kept_copy_is_damaged(tmp_path: Path) -> None:
    lost, kept = tmp_path / "01 Lost.mp3", tmp_path / "02 Kept.mp3"
    history = _history({kept: 9_000})
    history.removals[path_key(str(lost))] = [
        _removal(lost, 9_000, reason="duplicate", kept_path=str(kept))
    ]
    before = [_entry(lost, 9_000), _entry(kept, 9_000)]
    assert _checked(before, [_entry(kept, 9_000)], history) == []
    assert _checked(before, [], history) == [
        ("missing", "01 Lost.mp3"),
        ("missing", "02 Kept.mp3"),
    ]
    assert _checked(before, [_entry(kept, 500, "b")], history) == [
        ("missing", "01 Lost.mp3"),
        ("changed", "02 Kept.mp3"),
    ]


# What BeatNeat removed ---------------------------------------------------------------------------


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
def test_a_removal_explains_only_the_song_that_was_removed(tmp_path: Path, depth: Any) -> None:
    """A song was lost, another program put a second one at its name, and that one was deleted in
    BeatNeat. The recovery copy tells. Without it, the sizes that the writes left do."""

    song = tmp_path / "Music" / "01 Song.mp3"
    copy = tmp_path / "mirror" / "01 Song.mp3"
    copy.parent.mkdir(parents=True)
    write_mp2(copy, layer=3)
    size = copy.stat().st_size
    same, other = tmp_path / "recovery" / "same.mp3", tmp_path / "recovery" / "other.mp3"
    same.parent.mkdir()
    same.write_bytes(copy.read_bytes())
    ID3().save(same)
    other.write_bytes(copy.read_bytes()[: size // 2])
    gone = [("missing", "unexpected", "01 Song.mp3")]
    removed = [("missing", "removed_by_app", "01 Song.mp3")]
    unknown = [("unreadable", "not_compared", "01 Song.mp3")]
    away = tmp_path / "recovery" / "away.mp3"
    for aside, left, writes, named in (
        (same, same.stat().st_size, [], removed),
        (other, other.stat().st_size, [], gone),
        (away, size, [], removed),
        (away, size + 70, [], unknown),
        (away, size + 70, [_write(size, size + 70)], removed),
    ):
        history = _history({song: left})
        history.writes = lambda _trail, writes=writes: writes
        history.removals[path_key(str(song))] = [_removal(song, left, recovery_path=str(aside))]
        result = comparison.compare([_pair(tmp_path)], history, depth=depth)
        assert _named(result) == named, (aside.name, left, writes)
        if named == unknown:
            assert result.findings[0].problem == comparison.NO_ORIGINAL


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
def test_a_new_file_at_the_name_of_a_removed_duplicate_is_no_loss(
    tmp_path: Path, depth: Any
) -> None:
    """A scan gives the new file the record of the removed one. The kept copy still counts."""

    song, kept = (tmp_path / "Music" / name for name in ("01 Song.mp3", "02 Kept.mp3"))
    _put(tmp_path / "mirror" / "01 Song.mp3")
    _put(song, 7_000)
    _put(kept)
    history = _history({song: 7_000, kept: 9_000})
    history.removals[path_key(str(song))] = [
        _removal(
            song,
            9_000,
            reason="duplicate",
            kept_path=str(kept),
            sha256=hashlib.sha256(b"x" * 9_000).hexdigest(),
        )
    ]
    result = comparison.compare([_pair(tmp_path)], history, depth=depth)
    assert _named(result) == [("missing", "poorer_duplicate", "01 Song.mp3")]
    kept.unlink()
    result = comparison.compare([_pair(tmp_path)], history, depth=depth)
    assert [item.klass for item in result.findings] == ["unexpected"]


# Format conversion -------------------------------------------------------------------------------


def test_a_converted_song_counts_while_its_result_is_whole(tmp_path: Path) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for synthetic conversion")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-converted")
    song = seeded.media_directory / "Artist" / "01 Song.wav"
    song.parent.mkdir(parents=True)
    write_wav(song)
    copy = _put(tmp_path / "mirror" / "Artist" / "01 Song.wav")
    copy.write_bytes(song.read_bytes())
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(selected_files=[song])
        service.update_settings(
            {"backup_compare_mirror_roots": [f"{seeded.media_directory}={tmp_path / 'mirror'}"]}
        )
        request = {"scope": {"paths": [str(song)]}, "target": "flac", "location": "replace"}
        preview = service.invoke("library.convert_formats.preview", {"request": request})
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        done = service.get_operation_run(run["run_id"], wait_seconds=30)["result"]["items"][0]
        assert done["state"] == "COMMITTED", done["message"]
        result = song.with_suffix(".flac")
        assert result.is_file() and not song.exists()

        def audit() -> list[tuple[str, str]]:
            rows = service.backup_compare_audit(fresh=True)["rows"]
            return [(row["kind"], row["class"]) for row in rows]

        assert audit() == []
        whole = result.rename(tmp_path / "whole.bin")
        result.write_bytes(whole.read_bytes()[:-200])
        assert audit() == [("changed", "unexpected")]
        # A scan that reads the damaged file does not make it whole.
        service.scan(selected_files=[result])
        assert audit() == [("changed", "unexpected")]
        result.unlink()
        assert audit() == [("missing", "unexpected")]
        whole.rename(result)
        service.scan(selected_files=[result])
        restored = service.invoke("library.convert_formats.undo", {"operation_id": done["id"]})
        assert restored["state"] == "UNDONE" and song.is_file()
        assert audit() == []
        song.unlink()
        assert audit() == [("missing", "unexpected")]


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
def test_a_repaired_song_that_lost_its_end_before_a_rename_is_named(
    tmp_path: Path, depth: Any
) -> None:
    """The repair explains the size it left, and no other."""

    old, new = tmp_path / "Music" / "01 Old.mp3", tmp_path / "Music" / "01 New.mp3"
    was, left = (hashlib.sha256(b"x" * size).hexdigest() for size in (9_000, 8_500))
    repair = Write("2026-12-02 12:00:00", "repair", 1, 9_000, was, 8_500, left, None, True)
    _put(tmp_path / "mirror" / "01 Old.mp3")
    lost = [("changed", "unexpected", "01 Old.mp3")]
    for size, named in ((8_500, []), (8_100, lost), (500, lost)):
        _put(new, size)
        history = _history({new: size})
        history.moves[path_key(str(old))] = path_key(str(new))
        history.arrived[path_key(str(new))] = path_key(str(old))
        history.remade[path_key(str(old))] = [repair]
        assert _named(comparison.compare([_pair(tmp_path)], history, depth=depth)) == named


def test_the_check_names_a_song_with_other_bytes_before_beatneat_wrote_it(tmp_path: Path) -> None:
    """The same size, but the write began with other bytes than the last check read."""

    song = tmp_path / "01 Song.mp3"
    history = _history({song: 9_100})
    history.written.add(path_key(str(song)))
    before = [_entry(song, 9_000, "a")]
    for began, named in (("a", []), ("c", [("changed", "01 Song.mp3")])):
        write = Write("2026-12-02 12:00:00", "metadata", 1, 9_000, began * 64, 9_100, "b" * 64, 1)
        history.writes = lambda _trail, write=write: [write]
        assert _checked(before, [_entry(song, 9_100, "b")], history) == named


def test_long_lists_are_emptied_and_the_findings_stay(tmp_path: Path) -> None:
    entries: list[Any] = list(range(1_234))
    by_key, names = {n: str(n) for n in entries}, set(entries)
    comparison.let_go(entries, by_key, names)
    assert not entries and not by_key and not names
