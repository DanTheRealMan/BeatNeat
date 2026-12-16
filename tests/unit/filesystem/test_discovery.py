"""Behavior tests for explicitly scoped filesystem discovery."""

from collections.abc import Iterator
from pathlib import Path

from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import discover_mp3_files


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def test_non_recursive_scope_excludes_child_directories(tmp_path: Path) -> None:
    """A current-directory-only scan never reaches a child directory."""
    top_level = _touch(tmp_path / "top.mp3")
    _touch(tmp_path / "child" / "nested.mp3")
    _touch(tmp_path / "notes.txt")
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))

    discovered = list(discover_mp3_files(scope))

    assert discovered == [top_level]


def test_recursive_scope_includes_nested_mp3_files(tmp_path: Path) -> None:
    """Recursion includes nested MP3s but still excludes unrelated files."""
    top_level = _touch(tmp_path / "top.mp3")
    nested = _touch(tmp_path / "child" / "nested.MP3")
    _touch(tmp_path / "child" / "notes.txt")
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=True),))

    discovered = set(discover_mp3_files(scope))

    assert discovered == {top_level, nested}


def test_discovery_includes_m4a_and_mp4_audio_containers(tmp_path: Path) -> None:
    mp3 = _touch(tmp_path / "track.mp3")
    m4a = _touch(tmp_path / "track.m4a")
    mp4 = _touch(tmp_path / "track.mp4")
    _touch(tmp_path / "cover.jpg")
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))

    discovered = set(discover_mp3_files(scope))

    assert discovered == {mp3, m4a, mp4}


def test_overlapping_roots_do_not_duplicate_files(tmp_path: Path) -> None:
    """Selecting a parent and its child still yields each file once."""
    nested = _touch(tmp_path / "child" / "nested.mp3")
    scope = OperationScope(
        roots=(
            ScanRoot(tmp_path, recursive=True),
            ScanRoot(tmp_path / "child", recursive=True),
        )
    )

    discovered = list(discover_mp3_files(scope))

    assert discovered == [nested]


def test_selected_files_are_included_and_deduped_against_roots(tmp_path: Path) -> None:
    """Explicit file selections are valid scope members and are not duplicated."""
    selected = _touch(tmp_path / "selected.mp3")
    root_only = _touch(tmp_path / "root-only.mp3")
    ignored = _touch(tmp_path / "ignored.shn")
    scope = OperationScope(
        roots=(ScanRoot(tmp_path, recursive=False),),
        selected_files=(selected, ignored),
    )

    discovered = set(discover_mp3_files(scope))

    assert discovered == {selected, root_only}


def test_duplicate_roots_merge_to_union_recursion(tmp_path: Path) -> None:
    """The same root selected twice is scanned once with the broader recursion option."""
    nested = _touch(tmp_path / "child" / "nested.mp3")
    scope = OperationScope(
        roots=(
            ScanRoot(tmp_path, recursive=False),
            ScanRoot(tmp_path, recursive=True),
        )
    )

    assert list(discover_mp3_files(scope)) == [nested]


def test_roots_on_different_windows_drives_are_not_treated_as_ancestors(
    monkeypatch: object,
) -> None:
    """Cross-drive common-path failures preserve both independently selected roots."""
    scanned: list[Path] = []

    class EmptyScandir:
        def __enter__(self) -> "EmptyScandir":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def __iter__(self) -> Iterator[object]:
            return iter(())

    def record_scandir(path: Path) -> EmptyScandir:
        scanned.append(path)
        return EmptyScandir()

    monkeypatch.setattr("beatneat.filesystem.discovery.os.scandir", record_scandir)
    scope = OperationScope(
        roots=(
            ScanRoot(Path("C:/Music"), recursive=True),
            ScanRoot(Path("D:/Archive"), recursive=True),
        )
    )

    assert list(discover_mp3_files(scope)) == []
    assert scanned == [Path("C:/Music"), Path("D:/Archive")]


def test_cancellation_is_checked_between_non_mp3_directory_entries(
    monkeypatch: object,
) -> None:
    """A huge no-MP3 directory stops without waiting for all entries to be examined."""
    examined: list[str] = []

    class Entry:
        path = "C:/Music/note.txt"
        name = "note.txt"

        def is_file(self, *, follow_symlinks: bool) -> bool:
            assert follow_symlinks is False
            examined.append(self.name)
            return True

        def is_dir(self, *, follow_symlinks: bool) -> bool:
            assert follow_symlinks is False
            return False

    class Entries:
        def __enter__(self) -> "Entries":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def __iter__(self) -> Iterator[Entry]:
            return iter(Entry() for _index in range(100))

    class CancelAfterFirstEntry:
        checks = 0

        def is_cancelled(self) -> bool:
            self.checks += 1
            return self.checks >= 4

    monkeypatch.setattr("beatneat.filesystem.discovery.os.scandir", lambda _path: Entries())
    token = CancelAfterFirstEntry()

    assert (
        list(
            discover_mp3_files(
                OperationScope(roots=(ScanRoot(Path("C:/Music"), recursive=True),)),
                cancellation_token=token,
            )
        )
        == []
    )
    assert len(examined) == 1
