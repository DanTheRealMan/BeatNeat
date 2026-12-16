"""Tests for explicit file-mutation library boundaries."""

from pathlib import Path

from beatneat.application.library_boundaries import (
    available_mutation_roots,
    containing_mutation_root,
)
from beatneat.config import UserSettings
from beatneat.db.repositories import RootRecord


def _root(path: Path, *, available: bool = True, root_id: int = 1) -> RootRecord:
    return RootRecord(
        id=root_id,
        path=path,
        recursive=True,
        available=available,
        last_error=None,
    )


def test_configured_available_plex_library_is_a_mutation_boundary(tmp_path: Path) -> None:
    library = tmp_path / "Music"
    source = library / "Main Library" / "Artist - Song.mp3"
    source.parent.mkdir(parents=True)
    source.touch()

    result = containing_mutation_root(
        source,
        (),
        UserSettings(plex_enabled=True, plex_windows_root=str(library)),
    )

    assert result == library.absolute()


def test_disabled_or_unavailable_plex_mapping_does_not_weaken_boundary(
    tmp_path: Path,
) -> None:
    source = tmp_path / "outside.mp3"

    assert (
        containing_mutation_root(
            source,
            (),
            UserSettings(plex_enabled=False, plex_windows_root=str(tmp_path)),
        )
        is None
    )
    assert (
        containing_mutation_root(
            source,
            (),
            UserSettings(
                plex_enabled=True,
                plex_windows_root=str(tmp_path / "missing-library"),
            ),
        )
        is None
    )


def test_available_scan_roots_remain_valid_without_plex(tmp_path: Path) -> None:
    library = tmp_path / "Saved Library"
    nested = library / "Album" / "song.mp3"

    assert (
        containing_mutation_root(
            nested,
            (_root(library), _root(tmp_path / "offline", available=False, root_id=2)),
            UserSettings(),
        )
        == library.absolute()
    )


def test_most_specific_root_wins_and_duplicate_boundaries_are_collapsed(
    tmp_path: Path,
) -> None:
    library = tmp_path / "Music"
    filed = library / "Main Library"
    filed.mkdir(parents=True)
    source = filed / "Artist" / "song.mp3"
    settings = UserSettings(plex_enabled=True, plex_windows_root=str(library))

    roots = available_mutation_roots(
        (_root(library), _root(filed, root_id=2), _root(library, root_id=3)),
        settings,
    )

    assert roots == (library.absolute(), filed.absolute())
    assert containing_mutation_root(source, (_root(filed),), settings) == filed


def test_empty_plex_mapping_is_ignored(tmp_path: Path) -> None:
    assert available_mutation_roots(
        (_root(tmp_path),),
        UserSettings(plex_enabled=True),
    ) == (tmp_path.absolute(),)


def test_plex_availability_probe_fails_closed_on_os_error(tmp_path: Path, monkeypatch) -> None:
    plex_root = tmp_path / "Music"

    def raise_os_error(_path: Path) -> bool:
        raise OSError("network mapping unavailable")

    monkeypatch.setattr(Path, "is_dir", raise_os_error)

    assert (
        available_mutation_roots(
            (),
            UserSettings(plex_enabled=True, plex_windows_root=str(plex_root)),
        )
        == ()
    )
