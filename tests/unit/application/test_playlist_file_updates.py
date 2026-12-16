from __future__ import annotations

import locale
import os
from contextlib import contextmanager
from pathlib import Path
from time import sleep, time_ns
from unittest.mock import patch

import pytest

from beatneat.domain.scope import ScanRoot


def _settled_directory_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.application import playlist_file_updates

    monkeypatch.setattr(playlist_file_updates, "time_ns", lambda: time_ns() + 10_000_000_000)


def test_plan_covers_registered_folders_and_exact_matching_lines(tmp_path: Path) -> None:
    from beatneat.application.playlist_file_updates import plan_playlist_updates

    library = tmp_path / "Library"
    lists = library / "Lists"
    lists.mkdir(parents=True)
    shallow = tmp_path / "Shallow"
    (shallow / "Nested").mkdir(parents=True)
    source = library / "Old.mp3"
    target = library / "New.mp3"
    selected = lists / "Mix.m3u8"
    selected.write_bytes(b"#EXTM3U\r\n../Old.mp3\r\n../Other.mp3\r\n")
    absolute = f"{source}\r\n".encode()
    shallow_playlist = shallow / "Set.m3u8"
    shallow_playlist.write_bytes(absolute)
    (shallow / "Nested" / "Ignore.m3u8").write_bytes(absolute)
    external = tmp_path / "External.m3u8"
    external.write_bytes(absolute)

    result = plan_playlist_updates(
        (ScanRoot(library), ScanRoot(lists), ScanRoot(shallow, recursive=False)),
        {source: target},
    )

    assert [edit.path for edit in result] == [selected, shallow_playlist]
    assert [edit.entries[0].before for edit in result] == ["../Old.mp3", str(source)]
    assert [edit.entries[0].after for edit in result] == ["../New.mp3", str(target)]
    assert [edit.library_root for edit in result] == [lists, shallow]
    assert selected.read_bytes() == b"#EXTM3U\r\n../Old.mp3\r\n../Other.mp3\r\n"
    assert external.read_bytes() == absolute


def test_discovery_does_not_enter_a_library_link_to_an_external_folder(tmp_path: Path) -> None:
    from beatneat.application import playlist_file_updates as updates

    library = tmp_path / "Library"
    library.mkdir()
    external = tmp_path / "External"
    external.mkdir()
    linked = library / "Linked"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(external), str(linked))
    else:
        linked.symlink_to(external, target_is_directory=True)
    source = library / "Old.mp3"
    (external / "Set.m3u8").write_bytes(f"{source}\n".encode())

    roots = (ScanRoot(library), ScanRoot(linked))
    assert updates.plan_playlist_updates(roots, {source: None}) == ()
    review = updates.plan_playlist_review(roots, {source: None})
    assert not review.edits
    (problem,) = review.problems
    assert problem.path == linked
    assert "link" in problem.reason


def test_playlist_review_names_a_blocked_edit_and_keeps_a_valid_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.playlist_file_updates import plan_playlist_review

    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    blocked = tmp_path / "Legacy.m3u"
    blocked.write_bytes(b"# A legacy caf\xe9\r\nOld.mp3\r\n")
    ready = tmp_path / "Ready.m3u8"
    ready.write_bytes(b"Old.mp3\n")
    review = plan_playlist_review(
        (ScanRoot(tmp_path),), {tmp_path / "Old.mp3": tmp_path / "\u97f3\u697d.mp3"}
    )

    assert [edit.path for edit in review.edits] == [ready]
    (problem,) = review.problems
    assert problem.path == blocked
    assert "encoding" in problem.reason
    assert blocked.read_bytes() == b"# A legacy caf\xe9\r\nOld.mp3\r\n"


def test_playlist_review_names_an_unreadable_folder_and_keeps_other_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.playlist_file_updates import plan_playlist_review

    unavailable = tmp_path / "Unavailable"
    unavailable.mkdir()
    (unavailable / "Hidden.m3u8").write_bytes(b"../Old.mp3\n")
    ready = tmp_path / "Ready.m3u8"
    ready.write_bytes(b"Old.mp3\n")
    scandir = os.scandir

    def reject_one_folder(path: str):
        if Path(path) == unavailable:
            raise PermissionError("Synthetic unreadable folder")
        return scandir(path)

    with monkeypatch.context() as scoped:
        scoped.setattr(os, "scandir", reject_one_folder)
        review = plan_playlist_review((ScanRoot(tmp_path),), {tmp_path / "Old.mp3": None})

    assert [edit.path for edit in review.edits] == [ready]
    (problem,) = review.problems
    assert problem.path == unavailable
    assert "list playlists" in problem.reason


def test_playlist_directory_budget_counts_entries_read_before_a_listing_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import playlist_file_updates as updates

    first = tmp_path / "A"
    second = tmp_path / "B"
    first.mkdir()
    second.mkdir()
    for index in range(2):
        (first / f"Track {index}.mp3").touch()
    (second / "Ready.m3u8").write_bytes(b"../Old.mp3\n")
    scandir = os.scandir

    def interrupted(iterator):
        yield next(iterator)
        yield next(iterator)
        raise PermissionError("Synthetic interruption after two directory entries")

    @contextmanager
    def list_folder(path: str):
        with scandir(path) as entries:
            yield interrupted(entries) if Path(path) == first else entries

    with monkeypatch.context() as scoped:
        scoped.setattr(os, "scandir", list_folder)
        scoped.setattr(updates, "_MAX_ENTRIES", 4)
        review = updates.plan_playlist_review((ScanRoot(tmp_path),), {tmp_path / "Old.mp3": None})

    assert not review.edits
    assert [problem.path for problem in review.problems] == [first, second]
    # 0.8.64: said plainly: the search stopped early, and what it didn't reach wasn't checked.
    assert review.problems[1].reason == updates.ENTRY_LIMIT_REASON
    assert "stopped" in review.problems[1].reason
    assert "weren't checked" in review.problems[1].reason


def test_playlist_review_reports_the_file_read_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import playlist_file_updates as updates

    playlist = tmp_path / "Oversized.m3u8"
    playlist.write_bytes(b"#" + b" " * 80 + b"\nOld.mp3\n")
    monkeypatch.setattr(updates, "MAX_PLAYLIST_BYTES", 32)

    review = updates.plan_playlist_review((ScanRoot(tmp_path),), {tmp_path / "Old.mp3": None})

    assert not review.edits
    (problem,) = review.problems
    assert problem.path == playlist
    assert "read limit" in problem.reason


@pytest.mark.parametrize("limit", ["_MAX_TOTAL_BYTES", "MAX_PLAYLIST_EDITS", "_MAX_ENTRIES"])
def test_playlist_review_explains_the_work_it_could_not_check_within_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    from beatneat.application import playlist_file_updates as updates

    first = tmp_path / "A.m3u8"
    second = tmp_path / "B.m3u8"
    for path in (first, second):
        path.write_bytes(b"Old.mp3\n")
    monkeypatch.setattr(updates, limit, 8 if limit == "_MAX_TOTAL_BYTES" else 1)

    review = updates.plan_playlist_review((ScanRoot(tmp_path),), {tmp_path / "Old.mp3": None})

    (problem,) = review.problems
    if limit == "_MAX_ENTRIES":
        assert not review.edits
        assert problem.path == tmp_path
        # 0.8.64: said plainly, and never a choice.
        assert "stopped" in problem.reason and "folder entries" in problem.reason
        assert not problem.needs_choice
    else:
        assert [edit.path for edit in review.edits] == [first]
        assert problem.path == second
        assert "limit" in problem.reason


@pytest.mark.parametrize(
    ("format_name", "reason"),
    [
        ("utf8", "UTF-8"),
        ("utf16", "byte-order mark"),
        ("hls", "HLS"),
        ("file_uri", "file URI"),
        pytest.param(
            "unc", "UNC", marks=pytest.mark.skipif(os.name != "nt", reason="Windows path syntax")
        ),
    ],
)
def test_playlist_review_explains_unsupported_local_entries(
    tmp_path: Path, format_name: str, reason: str
) -> None:
    from beatneat.application.playlist_file_updates import plan_playlist_review

    source = tmp_path / "Old track.mp3"
    playlist = tmp_path / "Set.m3u8"
    bodies = {
        "utf8": b"# Broken comment \xff\r\nOld track.mp3\r\n",
        "utf16": "Old track.mp3\n".encode("utf-16-le"),
        "hls": b"#EXTM3U\n#EXT-X-VERSION:3\nOld track.mp3\n",
        "file_uri": f"{source.as_uri()}\n".encode(),
        "unc": b"\\\\example.invalid\\FakeShare\\Old track.mp3\n",
    }
    playlist.write_bytes(bodies[format_name])
    (tmp_path / "Unrelated HLS.m3u8").write_bytes(
        b"#EXTM3U\n#EXT-X-VERSION:3\nhttps://example.invalid/audio.mp3\n"
    )
    (tmp_path / "Unrelated URI.m3u8").write_bytes(
        f"{source.with_name('Unrelated.mp3').as_uri()}\n".encode()
    )

    review = plan_playlist_review((ScanRoot(tmp_path),), {source: None})

    assert not review.edits
    (problem,) = review.problems
    assert problem.path == playlist and reason in problem.reason
    assert playlist.read_bytes() == bodies[format_name]


def test_warm_playlist_discovery_relists_only_changed_folders_and_reads_current_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.playlist_file_updates import plan_playlist_updates

    _settled_directory_clock(monkeypatch)
    library = tmp_path / "Library"
    first = library / "First"
    second = library / "Second"
    first.mkdir(parents=True)
    second.mkdir()
    playlist = first / "First.m3u8"
    playlist.write_bytes(b"../Track.mp3\n")
    source = library / "Track.mp3"
    changes = {source: None}
    roots = (ScanRoot(library),)
    (original,) = plan_playlist_updates(roots, changes)

    visits: list[Path] = []
    scandir = os.scandir

    def record_visit(path: str):
        visits.append(Path(path))
        return scandir(path)

    with monkeypatch.context() as scoped:
        scoped.setattr(os, "scandir", record_visit)
        assert plan_playlist_updates(roots, changes) == (original,)
        assert not visits

        # Updating an existing playlist does not require relisting its folder.
        playlist.write_bytes(b"../Unrelated.mp3\n")
        assert plan_playlist_updates(roots, changes) == ()
        assert not visits

        # A playlist outside the moving track's folder must become visible before execute.
        newly_added = second / "Added.m3u8"
        before = second.stat()
        newly_added.write_bytes(b"../Track.mp3\n")
        os.utime(second, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
        (discovered,) = plan_playlist_updates(roots, changes)
        assert discovered.path == newly_added
        assert visits == [second]

        visits.clear()
        before = second.stat()
        newly_added.unlink()
        os.utime(second, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
        assert plan_playlist_updates(roots, changes) == ()
        assert visits == [second]


@pytest.mark.skipif(os.name != "nt", reason="Windows directory change stamp")
@pytest.mark.parametrize("mtime_restored", [False, True], ids=["immediate-add", "restored-mtime"])
def test_windows_playlist_cache_detects_added_playlist_when_python_mtime_stays_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mtime_restored: bool
) -> None:
    from beatneat.application import playlist_file_updates as updates

    library = tmp_path / "Library"
    library.mkdir()
    if mtime_restored:
        # Let NTFS and the cache agree that this directory is past the recent-change window.
        sleep(2.1)
    roots = (ScanRoot(library),)
    source = library / "Old.mp3"
    changes = {source: None}
    assert not updates.plan_playlist_updates(roots, changes)
    if mtime_restored:
        with patch.object(os, "scandir", wraps=os.scandir) as scandir:
            assert not updates.plan_playlist_updates(roots, changes)
        scandir.assert_not_called()

    before = library.lstat()
    native = updates.windows_directory_stamp(os.fspath(library))
    assert native is not None
    playlist = library / "Just added.m3u8"
    playlist.write_bytes(b"Old.mp3\n")
    lookup = os.lstat

    def previous_metadata_for_library(path, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and Path(path) == library:
            return before
        return lookup(path, *args, **kwargs)

    with monkeypatch.context() as scoped:
        if mtime_restored:
            os.utime(library, ns=(before.st_atime_ns, before.st_mtime_ns))
            assert library.lstat().st_mtime_ns == before.st_mtime_ns
        else:
            scoped.setattr(os, "lstat", previous_metadata_for_library)
            scoped.setattr(updates, "windows_directory_stamp", lambda _path: native)
        (edit,) = updates.plan_playlist_updates(roots, changes)

    assert edit.path == playlist


@pytest.mark.skipif(os.name != "nt", reason="Windows directory change stamp")
def test_missing_native_directory_stamp_falls_back_to_fresh_listings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import playlist_file_updates as updates

    _settled_directory_clock(monkeypatch)
    playlist = tmp_path / "Ready.m3u8"
    playlist.write_bytes(b"Old.mp3\n")
    scandir = os.scandir
    listings = []

    def record_visit(path: str):
        listings.append(Path(path))
        return scandir(path)

    with monkeypatch.context() as scoped:
        scoped.setattr(updates, "windows_directory_stamp", lambda _path: None)
        scoped.setattr(os, "scandir", record_visit)
        roots = (ScanRoot(tmp_path),)
        changes = {tmp_path / "Old.mp3": None}
        assert updates.plan_playlist_updates(roots, changes)
        assert updates.plan_playlist_updates(roots, changes)

    assert listings == [tmp_path, tmp_path]


@pytest.mark.skipif(os.name != "nt", reason="Windows directory change stamp")
def test_windows_directory_stamp_without_ctypes_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ctypes

    from beatneat.application import filesystem_safety

    monkeypatch.setattr(
        filesystem_safety,
        "_windows_directory_stamp_functions",
        filesystem_safety._windows_directory_stamp_functions.__wrapped__,
    )
    monkeypatch.delitem(vars(ctypes), "WinDLL")

    assert filesystem_safety.windows_directory_stamp(os.fspath(tmp_path)) is None


def test_cached_folder_replaced_with_a_link_is_not_traversed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.playlist_file_updates import plan_playlist_updates

    _settled_directory_clock(monkeypatch)
    library = tmp_path / "Library"
    folder = library / "Nested"
    folder.mkdir(parents=True)
    external = tmp_path / "External"
    external.mkdir()
    source = library / "Track.mp3"
    roots = (ScanRoot(library),)
    changes = {source: None}
    (folder / "Set.m3u8").write_bytes(b"../Track.mp3\n")
    (external / "Set.m3u8").write_bytes(f"{source}\n".encode())
    assert len(plan_playlist_updates(roots, changes)) == 1

    before = library.stat()
    folder.rename(tmp_path / "Previous")
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(external), str(folder))
    else:
        folder.symlink_to(external, target_is_directory=True)
    os.utime(library, ns=(before.st_atime_ns, before.st_mtime_ns))

    visited: list[Path] = []
    scandir = os.scandir

    def record_visit(path: str):
        visited.append(Path(path))
        return scandir(path)

    with monkeypatch.context() as scoped:
        scoped.setattr(os, "scandir", record_visit)
        assert plan_playlist_updates(roots, changes) == ()
    assert folder not in visited

    # The checked result itself is reusable even if directory ctime required a new listing.
    with monkeypatch.context() as scoped:
        visited.clear()
        scoped.setattr(os, "scandir", record_visit)
        assert plan_playlist_updates(roots, changes) == ()
    assert not visited


def test_exact_plan_refuses_a_replaced_playlist_even_with_identical_bytes(tmp_path: Path) -> None:
    from beatneat.application.companion_files import CompanionFileError
    from beatneat.application.playlist_file_updates import (
        plan_playlist_updates,
        require_playlist_original,
    )

    playlist = tmp_path / "Plan.m3u8"
    original = b"Old.mp3\r\n"
    playlist.write_bytes(original)
    (plan,) = plan_playlist_updates(
        (ScanRoot(tmp_path),), {tmp_path / "Old.mp3": tmp_path / "New.mp3"}
    )
    substitute = tmp_path / "Substitute.m3u8"
    substitute.write_bytes(original)
    mtime = playlist.stat()
    os.utime(substitute, ns=(mtime.st_atime_ns, mtime.st_mtime_ns))
    substitute.replace(playlist)

    with pytest.raises(CompanionFileError, match="changed after preview"):
        require_playlist_original(plan)


def test_sidecar_staging_can_apply_then_restore_after_restart(tmp_path: Path) -> None:
    from beatneat.application.playlist_file_transactions import (
        PlaylistSwap,
        align_playlist_swap,
        prepare_playlist_swap,
        require_playlist_backup,
    )
    from beatneat.application.playlist_file_updates import plan_playlist_updates

    library = tmp_path / "Library"
    library.mkdir()
    path = library / "Set.m3u8"
    original = b"\xef\xbb\xbf#EXTM3U\r\n./Old.mp3\r\n"
    revised = original.replace(b"Old.mp3", b"New.mp3")
    path.write_bytes(original)
    (edit,) = plan_playlist_updates(
        (ScanRoot(library),), {library / "Old.mp3": library / "New.mp3"}
    )
    operation_id = "3" * 32
    backup = tmp_path / "Recovery" / "original.m3u8"
    prepared = prepare_playlist_swap(edit, operation_id, data=revised, backup=backup)

    assert path.read_bytes() == original
    assert require_playlist_backup(edit, backup) == original
    stored = PlaylistSwap.from_document(edit, operation_id, prepared.document(), undo=False)
    align_playlist_swap(stored, operation_id, commit=True)
    assert path.read_bytes() == revised

    align_playlist_swap(stored, operation_id, commit=False)
    assert path.read_bytes() == original
    align_playlist_swap(stored, operation_id, commit=False)
    assert path.read_bytes() == original


def test_sidecar_publication_preserves_a_concurrent_replacement(tmp_path: Path) -> None:
    from beatneat.application.companion_files import CompanionFileError
    from beatneat.application.playlist_file_transactions import (
        align_playlist_swap,
        prepare_playlist_swap,
    )
    from beatneat.application.playlist_file_updates import plan_playlist_updates

    library = tmp_path / "Library"
    library.mkdir()
    path = library / "Set.m3u8"
    original = b"Old.mp3\n"
    path.write_bytes(original)
    (edit,) = plan_playlist_updates(
        (ScanRoot(library),), {library / "Old.mp3": library / "New.mp3"}
    )
    operation_id = "4" * 32
    backup = tmp_path / "Recovery" / "original.m3u8"
    prepared = prepare_playlist_swap(edit, operation_id, data=b"New.mp3\n", backup=backup)
    replacement = library / "External.m3u8"
    replacement.write_bytes(b"Other.mp3\n")
    replacement.replace(path)

    for commit in (True, False):
        with pytest.raises(CompanionFileError, match="changed during playlist update"):
            align_playlist_swap(prepared, operation_id, commit=commit)
    assert path.read_bytes() == b"Other.mp3\n"
    assert backup.read_bytes() == original
