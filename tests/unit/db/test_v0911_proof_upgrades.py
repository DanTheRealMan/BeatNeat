"""0.9.11 proof: the three upgrades of the library after 0.9.10, killed at every single step.

A made-up library holds the history that 0.9.10 can write: edited tags, a playlist file that was
made and changed, and a playlist change that was cut off. What stands on the disk before each
statement of the upgrades is what a killed program leaves. BeatNeat starts from every one of these
and must find the complete history, and every old change can still be undone."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from mutagen.id3 import ID3, TIT2
from sqlalchemy import event
from sqlalchemy.engine import Engine
from tests.migration_head import HEAD_REVISION
from tests.unit.db.test_interrupted_upgrade import _other_process, _state
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.application.media_server_settings import NavidromeConnection, NavidromePathMapping
from beatneat.application.playlist_recipe_files import PlaylistFileTransactions
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY, TAG_BATCH_PREVIEW, TAG_UNDO
from beatneat.config import AppPaths
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database

# The real upgrades, never a copy of the finished tables.
pytestmark = pytest.mark.real_migrations
BEFORE = "0203_proven_flac_decodes"
STEPS = (
    "0204_playlist_versions_kept",
    "0205_long_playlist_files",
    "0206_plex_field_locks",
    "0209_moved_music_folders",
    "0210_inbox",
    "0212_playlist_additions",
    "0213_duplicate_entries",
)
# What a start writes for itself, not a person's history.
OWN = {"alembic_version", "sqlite_sequence", "sqlite_stat1", "sqlite_stat4"}


class Crash(BaseException):
    """The program ends here: nothing after it runs."""


@dataclass
class History:
    """The library of a person who comes from 0.9.10, and how to look at it."""

    base: Path
    songs: list[bytes] = field(default_factory=list)
    lists: dict[str, bytes] = field(default_factory=dict)
    tags: str = ""
    change: str = ""

    @property
    def paths(self) -> AppPaths:
        return AppPaths.from_base(self.base / "app")

    @property
    def database(self) -> Path:
        return self.paths.database_path

    @property
    def music(self) -> Path:
        return self.base / "music"

    def song(self, number: int) -> Path:
        return self.music / f"clip{number}.mp3"

    def write(self, patch: pytest.MonkeyPatch) -> None:
        self.music.mkdir(parents=True)
        for number in range(3):
            self.song(number).write_bytes(mpeg_frames(layer=3))
            tag = ID3()
            tag.add(TIT2(encoding=3, text=[f"Title {number}"]))
            tag.save(self.song(number))
        self.songs = [self.song(number).read_bytes() for number in range(3)]
        with closing(AutomationService.open(self.paths)) as service:
            service.add_root(self.music)
            service.scan(roots=[self.music])
            mapping = NavidromePathMapping(local_root=str(self.music), library_id=3)
            service.update_settings(
                {
                    "backup_directory": str(self.base / "recovery"),
                    "tag_editor_enabled": True,
                    "media_server_navidrome": NavidromeConnection(
                        enabled=True,
                        url="https://navidrome.example.test",
                        username="listener",
                        mappings=(mapping,),
                    ),
                }
            )
            ids = [service.get_inventory(self.song(number))["id"] for number in range(3)]
            recipes = PlexPlaylistRecipes(service)
            made = self._saved(recipes, "Evening", ids)
            assert recipes.execute(made, self._shown(recipes, made))["status"] == "applied"
            self.lists["Evening.m3u"] = (self.music / "Evening.m3u").read_bytes()
            self._saved(recipes, "Evening", ids[:1], made)
            self.change = recipes.execute(made, self._shown(recipes, made))["change_id"]
            assert (self.music / "Evening.m3u").read_bytes() != self.lists["Evening.m3u"]

            shown = service.invoke(
                TAG_BATCH_PREVIEW,
                {
                    "tracks": [
                        {"inventory_id": number, "path": str(self.song(place))}
                        for place, number in enumerate(ids)
                    ],
                    "actions": [{"action": "case", "field": "title", "mode": "upper"}],
                },
            )["result"]
            done = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": shown["confirmation_id"]})
            self.tags = done["result"]["operation_id"]

            cut = self._saved(recipes, "Morning", ids)
            confirmation = self._shown(recipes, cut)
            advance = PlaylistFileTransactions._advance

            def ends(this: Any, head: Any, phase: Any, *more: Any, **named: Any) -> Any:
                result = advance(this, head, phase, *more, **named)
                if phase == "PREPARED":
                    raise Crash
                return result

            with patch.context() as during, pytest.raises(Crash):
                during.setattr(PlaylistFileTransactions, "_advance", ends)
                recipes.execute(cut, confirmation)
        command.downgrade(_config(self.database), BEFORE)
        with closing(sqlite_library.connect(self.database)) as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def _saved(
        self, recipes: PlexPlaylistRecipes, name: str, ids: list[int], rule: str | None = None
    ) -> str:
        about = {"name": name, "track_ids": ids, "file_path": str(self.music / f"{name}.m3u")}
        return str(recipes.save(about, rule)["recipe_id"])

    @staticmethod
    def _shown(recipes: PlexPlaylistRecipes, rule: str) -> str:
        shown = recipes.preview(rule)
        assert shown["status"] == "ready", shown
        return str(shown["confirmation_id"])

    def kept(self, database: Path) -> dict[str, list[tuple[object, ...]]]:
        """Every row there is, by table. The whole library and its references are sound."""

        return {name: rows for name, rows in _state(database)[1].items() if name not in OWN}

    def is_undone(self) -> None:
        """The start after the upgrade ends the change that was cut off, and Undo of the others
        brings back the exact songs and playlist."""

        with closing(AutomationService.open(self.paths)) as service:
            recover_media_transactions(service.session_factory)
            assert not (self.music / "Morning.m3u").exists()
            titles = [str(ID3(self.song(number))["TIT2"].text[0]) for number in range(3)]
            assert titles == ["TITLE 0", "TITLE 1", "TITLE 2"]
            undone = service.invoke(TAG_UNDO, {"operation_id": self.tags})
            assert undone["status"] == "completed", undone
            assert PlexPlaylistRecipes(service).undo(self.change)["status"] == "undone"
        assert [self.song(number).read_bytes() for number in range(3)] == self.songs
        assert (self.music / "Evening.m3u").read_bytes() == self.lists["Evening.m3u"]
        with closing(sqlite_library.connect(self.database)) as db:
            open_changes = db.execute(
                "SELECT phase FROM playlist_file_events AS e WHERE event_index = (SELECT "
                "max(event_index) FROM playlist_file_events AS l WHERE l.operation_id = "
                "e.operation_id AND l.target_key = e.target_key)"
            ).fetchall()
        assert sorted(phase for (phase,) in open_changes) == ["ABORTED", "COMMITTED", "UNDONE"]


@pytest.fixture
def history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> History:
    made = History(tmp_path / "library")
    made.write(monkeypatch)
    return made


def _copy(source: Path, target: Path) -> None:
    """A library as it stands on the disk, with what its log holds."""

    target.parent.mkdir(parents=True, exist_ok=True)
    for ending in ("", "-wal", "-journal"):
        if (part := source.with_name(source.name + ending)).exists():
            shutil.copyfile(part, target.with_name(target.name + ending))


def _killed_at_each_step(source: Path, folder: Path) -> Iterator[tuple[str, Path]]:
    """Upgrade a copy; the statement that comes next, and what a kill just before it leaves."""

    path = folder / "upgraded" / source.name
    _copy(source, path)
    left: list[tuple[str, Path]] = []

    def look(_connection: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        image = folder / f"step{len(left):03}" / source.name
        _copy(path, image)
        left.append((" ".join(statement.split())[:90], image))

    event.listen(Engine, "before_cursor_execute", look)
    try:
        create_database(path).dispose()
    finally:
        event.remove(Engine, "before_cursor_execute", look)
    yield from left


def test_the_library_is_whole_after_a_kill_at_any_step(history: History, tmp_path: Path) -> None:
    """Both the first start after the kill, and one that is killed again on its way."""

    before = history.kept(history.database)
    assert before["file_transaction_events"] and before["playlist_file_events"]
    whole = tmp_path / "whole" / "library.sqlite"
    _copy(history.database, whole)
    create_database(whole).dispose()
    objects = _state(whole)[0]
    stamps = set()
    steps = list(_killed_at_each_step(history.database, tmp_path / "steps"))
    assert len(steps) > 40
    for number, (statement, image) in enumerate(steps):
        with closing(sqlite_library.connect(image)) as db:
            stamps.add(db.execute("SELECT version_num FROM alembic_version").fetchone()[0])
        if number % 9 == 0:
            again = list(_killed_at_each_step(image, tmp_path / f"again{number}"))
            image = again[len(again) // 2][1]
        create_database(image).dispose()
        now = history.kept(image)
        assert _state(image)[0] == objects, statement
        assert {name: now[name] for name in before} == before, statement
        assert not any(now[name] for name in set(now) - set(before)), statement
        shutil.rmtree(image.parent)
    assert stamps == {BEFORE, *STEPS}


@pytest.mark.parametrize(
    ("stop", "stands"),
    [
        ("CREATE TABLE playlist_versions_kept", BEFORE),
        ("DROP TABLE playlist_file_events", STEPS[0]),
        ("CREATE TABLE plex_field_lock_checks", STEPS[1]),
        ("CREATE TRIGGER plex_field_lock_checks_delete_guard", STEPS[1]),
    ],
)
def test_every_old_change_can_be_undone_after_a_killed_start(
    history: History, stop: str, stands: str
) -> None:
    """A real program this time, which ends itself in the middle of the upgrade."""

    assert _other_process(history.database, stop) == 31
    with closing(sqlite_library.connect(history.database)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == stands
    history.is_undone()
    with closing(sqlite_library.connect(history.database)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == HEAD_REVISION
