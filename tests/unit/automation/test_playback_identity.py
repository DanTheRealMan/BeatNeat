"""Play only the song the caller named, even when old names are used again."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker

from beatneat.audio.playback import PlaybackError
from beatneat.automation.playback_operations import PlaybackHost, PlaybackOperations, play_arguments
from beatneat.db import sqlite_library
from beatneat.db.inventory_path_history import inventory_path_history, record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path


class Library:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir()
        self.old = root / "Before" / "Old.mp3"
        self.current = root / "Now.mp3"
        self.db = create_engine("sqlite://", module=sqlite_library.dbapi())
        InventoryRecordModel.__table__.create(self.db)
        inventory_path_history.create(self.db)
        self.sessions = sessionmaker(self.db)
        self.engine = Mock()
        self.engine.play.return_value = {"state": "playing", "player": "builtin"}
        self.engine.needs_decoder.return_value = False
        self.engine.status.return_value = {"state": "playing"}
        self.opened: list[str] = []
        self.ops = PlaybackOperations(
            PlaybackHost(
                self.sessions,
                Mock(side_effect=AssertionError),
                Mock(side_effect=AssertionError),
                lambda: self.engine,
                library_roots=(root,),
                opener=self.opened.append,
            )
        )

    def track(self, number: int, path: Path, *, status: str = "ok") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic track")
        info = path.stat()
        with self.sessions.begin() as session:
            session.add(
                InventoryRecordModel(
                    id=number,
                    path=str(path),
                    normalized_path=normalize_path(path),
                    filename=path.name,
                    size_bytes=info.st_size,
                    modified_time_ns=info.st_mtime_ns,
                    status=status,
                    title=f"Song {number}",
                    discovered_at=datetime.now(UTC),
                )
            )

    def left(self, number: int, path: Path | None = None) -> None:
        with self.sessions.begin() as session:
            record_path_left(
                session,
                inventory_record_id=number,
                path=str(path or self.old),
                reason="filename_rename",
            )

    def silent(self) -> None:
        self.engine.play.assert_not_called()
        self.engine.stop.assert_not_called()
        assert not self.opened


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Library]:
    lib = Library(tmp_path / "Music")
    try:
        yield lib
    finally:
        lib.db.dispose()


def test_missing_path_only_suggests_the_verified_current_file(library: Library) -> None:
    library.track(22, library.current)
    library.left(22)
    with pytest.raises(PlaybackError) as exc:
        library.ops.play(path=library.old)
    assert str(library.current) in str(exc.value)
    assert "22" in str(exc.value)
    library.silent()


@pytest.mark.parametrize("player", ["builtin", "default_app"])
def test_multiple_moves_of_one_song_follow_to_same_track(library: Library, player: str) -> None:
    library.track(22, library.current)
    library.left(22)
    library.left(22, library.root / "Middle.mp3")
    library.left(22)
    result = library.ops.play(path=library.old, follow_renames=True, player=player)
    assert result["played_path"] == str(library.current)
    assert result["renamed"] is True and result["track_id"] == 22
    if player == "builtin":
        request = library.engine.play.call_args.args[0]
        assert request.path == library.current and request.title == "Song 22"
    else:
        assert library.opened == [str(library.current)]


@pytest.mark.parametrize("follow", [False, True])
def test_two_former_ids_do_not_turn_into_a_most_recent_match(
    library: Library, follow: bool
) -> None:
    library.track(11, library.root / "First.mp3")
    library.track(22, library.current)
    library.left(11)
    for _ in range(65):
        library.left(22)
    with pytest.raises(PlaybackError, match="track_id") as exc:
        library.ops.play(path=library.old, follow_renames=follow)
    assert str(library.current) not in str(exc.value)
    library.silent()
    result = library.ops.play(track_id=22)
    assert result["played_path"] == str(library.current)
    assert result["track_id"] == 22 and result["renamed"] is False


@pytest.mark.parametrize("scanned", [False, True])
def test_reused_path_plays_as_named_but_never_follows(library: Library, scanned: bool) -> None:
    library.track(22, library.current)
    library.left(22)
    if scanned:
        library.track(33, library.old)
    else:
        library.old.parent.mkdir()
        library.old.write_bytes(b"another song")
    with pytest.raises(PlaybackError, match="track_id"):
        library.ops.play(path=library.old, player="default_app", follow_renames=True)
    library.silent()
    library.ops.play(path=library.old)
    assert library.engine.play.call_args.args[0].path == library.old


def test_undo_to_the_same_name_is_not_a_conflict(library: Library) -> None:
    library.track(22, library.old)
    library.left(22)
    result = library.ops.play(path=library.old, follow_renames=True)
    assert result["played_path"] == str(library.old)
    assert not result["renamed"]


@pytest.mark.parametrize(
    "problem",
    ["missing", "size", "time", "outside", "outside_change", "unavailable", "extension", "key"],
)
def test_never_suggest_or_open_an_unverified_target(library: Library, problem: str) -> None:
    path = library.current
    if problem == "outside":
        path = library.root.parent / "Elsewhere.mp3"
    if problem == "extension":
        path = library.root / "file.txt"
    library.track(22, path, status="unavailable" if problem == "unavailable" else "ok")
    library.left(22)
    if problem == "missing":
        path.unlink()
    elif problem == "size":
        path.write_bytes(b"replaced")
    elif problem == "time":
        os.utime(path, (1000000, 1000000))
    elif problem in {"key", "outside_change"}:
        with library.sessions.begin() as session:
            values = (
                {"normalized_path": "wrong"}
                if problem == "key"
                else {"outside_change_observed_at_ns": 1}
            )
            session.execute(update(InventoryRecordModel).values(**values))
    for selector in (
        {"path": library.old},
        {"path": library.old, "follow_renames": True},
        {"track_id": 22},
    ):
        with pytest.raises(PlaybackError) as exc:
            library.ops.play(player="default_app", **selector)
        assert str(path) not in str(exc.value)
    library.silent()


def test_old_name_must_be_inside_the_same_allowed_roots(library: Library) -> None:
    library.track(22, library.current)
    old = library.root.parent / "Outside.mp3"
    library.left(22, old)
    with pytest.raises(PlaybackError, match="outside") as exc:
        library.ops.play(path=old, follow_renames=True)
    assert str(library.current) not in str(exc.value)
    library.silent()


@pytest.mark.parametrize("change", ["reused", "different_owner", "target_changed"])
def test_a_change_during_startup_never_reaches_the_player(library: Library, change: str) -> None:
    library.track(22, library.current)
    library.left(22)

    def change_before_handoff() -> dict[str, str]:
        if change == "reused":
            library.old.parent.mkdir()
            library.old.write_bytes(b"new song")
        elif change == "different_owner":
            library.left(33)
        else:
            library.current.write_bytes(b"new song")
        return {"state": "playing"}

    library.engine.status.side_effect = change_before_handoff
    with pytest.raises(PlaybackError):
        library.ops.play(path=library.old, player="default_app", follow_renames=True)
    library.silent()


def test_renamed_song_below_a_linked_folder_is_never_disclosed_or_played(library: Library) -> None:
    outside = library.root.parent / "Files"
    outside.mkdir()
    linked = library.root / "Link"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(linked))
    else:
        linked.symlink_to(outside, target_is_directory=True)
    target = linked / "Other.mp3"
    library.track(22, target)
    library.left(22)
    with pytest.raises(PlaybackError, match="linked folder"):
        library.ops.play(track_id=22)
    with pytest.raises(PlaybackError, match="linked folder") as exc:
        library.ops.play(path=library.old)
    assert str(target) not in str(exc.value)
    library.silent()


@pytest.mark.parametrize(
    "field, value",
    [
        ("track_id", True),
        ("track_id", "22"),
        ("track_id", 2.0),
        ("track_id", 0),
        ("track_id", 2**63),
        ("track_id", -1),
        ("follow_renames", 1),
        ("follow_renames", "true"),
        ("follow_renames", None),
    ],
)
def test_generic_arguments_are_strict(field: str, value: object) -> None:
    with pytest.raises(ValueError, match=f"^{field} must"):
        play_arguments({field: value})


def test_generic_arguments_reach_the_operation(library: Library) -> None:
    library.track(22, library.current)
    library.left(22)
    for args in ({"track_id": 22}, {"path": str(library.old), "follow_renames": True}):
        assert library.ops.play(**play_arguments(args))["played_path"] == str(library.current)


def test_exactly_one_selector_and_follow_only_for_paths(library: Library) -> None:
    for args in ({"path": library.old}, {"rating_key": "2"}):
        with pytest.raises(PlaybackError, match="exactly one"):
            library.ops.play(track_id=22, **args)
    for selector in ({"track_id": 22}, {"rating_key": "2"}):
        with pytest.raises(PlaybackError, match="follow_renames"):
            library.ops.play(follow_renames=True, **selector)
    with pytest.raises(PlaybackError, match="track_id"):
        library.ops.play(track_id=True)
    with pytest.raises(PlaybackError):
        library.ops.play(track_id=99)
    library.silent()
