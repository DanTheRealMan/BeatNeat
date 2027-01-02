"""The permission of an Inbox folder: who can give it, when it counts, and what ends it."""

from __future__ import annotations

import json
import multiprocessing
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DatabaseError

from beatneat.application import inbox_rules
from beatneat.application.inbox_rules import (
    CHANGED,
    NO_DESTINATION,
    NO_PLACE,
    PREPARES_ONLY,
    InboxRules,
    PermissionRefusedError,
    holds,
    may_work_on,
    running,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.inbox import InboxFolder, InboxGrant
from beatneat.domain.scope import ScanRoot


class Library:
    """Two Inbox folders and a music folder, in a database of its own."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.inbox, self.second = base / "Inbox", base / "Second"
        self.music = base / "Music"
        for folder in (self.inbox, self.second, self.music):
            folder.mkdir()
        self.database = base / "library.sqlite3"
        self.engine: Engine = create_database(self.database)
        self.sessions: SessionFactory = create_session_factory(self.engine)
        with self.sessions.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(self.music), available=True)
            UserSettingsRepository(session).save(
                UserSettings(intake_folders=[str(self.inbox), str(self.second)])
            )
        self.rules = InboxRules(self.sessions)

    def give(self, folder: Path | None = None) -> InboxGrant:
        folder = folder or self.inbox
        shown = self.rules.preview_permission(folder)
        assert shown.problem is None
        assert self.rules.give_permission(folder, shown.confirmation_id).permission == "given"
        grant = self.rules.grant(folder)
        assert grant is not None
        return grant

    def folder(self, path: Path | None = None) -> InboxFolder:
        return next(item for item in self.rules.folders() if item.path == (path or self.inbox))

    def settings(self, **values: Any) -> None:
        with self.sessions.begin() as session:
            saved = UserSettingsRepository(session)
            saved.save(saved.read().model_copy(update=values))

    def holds(self, grant: InboxGrant) -> bool:
        with self.sessions.begin() as session:
            return holds(grant, session)

    def rows(self) -> int:
        with self.sessions() as session:
            return int(
                session.scalar(
                    text("SELECT count(*) FROM standing_permissions WHERE action='given'")
                )
                or 0
            )


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Library]:
    made = Library(tmp_path)
    yield made
    made.engine.dispose()


def test_a_new_folder_prepares_only_until_the_click(library: Library) -> None:
    before = library.folder()
    assert (before.permission, before.choices.mode) == ("none", "clean_and_file")
    assert before.choices.destination == library.music
    assert library.rules.grant(library.inbox) is None
    grant = library.give()
    after = library.folder()
    assert (after.permission, after.asks) == ("given", ())
    assert after.given_at is not None
    assert grant.folder == library.inbox
    assert grant.choices == after.choices
    assert library.holds(grant)
    # Only this folder.
    assert library.folder(library.second).permission == "none"
    assert library.rules.grant(library.second) is None


def test_an_id_works_once_and_only_for_what_was_shown(library: Library) -> None:
    rules = library.rules
    shown = rules.preview_permission(library.inbox)
    assert shown == rules.preview_permission(library.inbox)
    other = rules.preview_permission(library.second)
    for wrong in ("", "made up", "é", "0" * 64, None, 7):
        with pytest.raises(PermissionRefusedError, match="changed"):
            rules.give_permission(library.inbox, wrong)  # type: ignore[arg-type]
    with pytest.raises(PermissionRefusedError, match="changed"):
        rules.give_permission(library.second, shown.confirmation_id)
    assert (shown.may, shown.asks) == (other.may, other.asks)
    assert library.rows() == 0
    rules.give_permission(library.inbox, shown.confirmation_id)
    with pytest.raises(PermissionRefusedError) as again:
        rules.give_permission(library.inbox, shown.confirmation_id)
    assert str(again.value) == CHANGED
    assert library.rows() == 1
    # Not after taking it back either.
    rules.withdraw_permission(library.inbox)
    with pytest.raises(PermissionRefusedError):
        rules.give_permission(library.inbox, shown.confirmation_id)
    assert library.folder().permission == "withdrawn"


@pytest.mark.parametrize("where", ("folder", "setting", "destination"))
def test_an_id_does_not_work_after_a_change(library: Library, where: str) -> None:
    shown = library.rules.preview_permission(library.inbox)
    if where == "folder":
        library.rules.change(library.inbox, {"copies": "new"}, in_window=True)
    elif where == "setting":
        library.settings(naming_template="{artist}/{title}.mp3")
    else:
        library.settings(intake_folders=[str(library.inbox), str(library.music)])
    with pytest.raises(PermissionRefusedError):
        library.rules.give_permission(library.inbox, shown.confirmation_id)
    assert library.rows() == 0


def test_two_windows_can_give_one_permission_only(library: Library) -> None:
    shown = library.rules.preview_permission(library.inbox)
    engine = create_database(library.database)
    try:
        other = InboxRules(create_session_factory(engine))
        assert other.preview_permission(library.inbox) == shown
        other.give_permission(library.inbox, shown.confirmation_id)
        with pytest.raises(PermissionRefusedError):
            library.rules.give_permission(library.inbox, shown.confirmation_id)
        # What one program takes back doesn't hold in the other one.
        grant = library.rules.grant(library.inbox)
        assert grant is not None and library.holds(grant)
        other.withdraw_permission(library.inbox)
        assert not library.holds(grant)
    finally:
        engine.dispose()
    assert library.rows() == 1


def _give_at_once(database: str, folder: str, shown: str, start: Any, said: Any) -> None:
    engine = create_database(Path(database))
    start.wait(60)
    try:
        InboxRules(create_session_factory(engine)).give_permission(Path(folder), shown)
        said.put("given")
    except PermissionRefusedError:
        said.put("refused")
    finally:
        engine.dispose()


def test_two_programs_at_the_same_moment(library: Library) -> None:
    shown = library.rules.preview_permission(library.inbox).confirmation_id
    spawn = multiprocessing.get_context("spawn")
    start, said = spawn.Event(), spawn.Queue()
    programs = [
        spawn.Process(
            target=_give_at_once,
            args=(str(library.database), str(library.inbox), shown, start, said),
        )
        for _ in range(3)
    ]
    for program in programs:
        program.start()
    start.set()
    answers = sorted(said.get(timeout=90) for _ in programs)
    for program in programs:
        program.join(30)
    assert answers == ["given", "refused", "refused"]
    assert library.rows() == 1
    assert library.folder().permission == "given"


def test_a_permission_taken_back_stops_the_next_write(library: Library) -> None:
    grant = library.give()
    with library.sessions.begin() as session:
        assert holds(grant, session)
        # In the same transaction, before anything is saved.
        rules = inbox_rules._Folder(session, inbox_rules._Now.read(session), library.inbox)
        rules.withdraw()
        assert not holds(grant, session)
    assert not library.holds(grant)
    assert library.rules.grant(library.inbox) is None
    assert library.rules.withdraw_permission(library.inbox).permission == "withdrawn"
    # Given again: a new permission. The old grant doesn't come back.
    assert library.give() != grant
    assert not library.holds(grant)


def test_a_grant_of_another_folder_or_a_made_up_one_does_not_hold(library: Library) -> None:
    grant = library.give()
    assert not library.holds(replace(grant, folder=library.second))
    assert not library.holds(replace(grant, folder=library.music))
    assert not library.holds(replace(grant, id=grant.id + 1))
    # A grant that claims more than the folder may do.
    assert not library.holds(replace(grant, choices=replace(grant.choices, copies="new")))


def test_a_wider_choice_in_the_window_waits_for_the_answer(library: Library) -> None:
    grant = library.give()
    change = library.rules.change(
        library.inbox, {"copies": "better", "check_schedule": "daily"}, in_window=True
    )
    # The folder goes on with the old choice. What allows nothing more counts at once.
    assert change.saved == {"check_schedule"}
    assert [row.name for row in change.asks] == ["copies"]
    folder = library.folder()
    assert (folder.permission, folder.choices.copies) == ("given", "ask")
    assert folder.choices.check_schedule == "daily"
    assert library.holds(grant)
    shown = library.rules.preview_permission(library.inbox)
    assert [row.name for row in shown.new] == ["copies"]
    assert "copies_better" in {line.key for line in shown.may}
    library.rules.give_permission(library.inbox, shown.confirmation_id)
    folder = library.folder()
    assert (folder.choices.copies, folder.asks) == ("better", ())
    assert "copies" in folder.own


def test_the_answer_no_takes_the_question_away(library: Library) -> None:
    library.give()
    library.rules.change(library.inbox, {"copies": "better"}, in_window=True)
    change = library.rules.change(library.inbox, {"copies": "ask"}, in_window=True)
    assert (change.asks, change.folder.permission) == ((), "given")
    assert library.rules.preview_permission(library.inbox).new == ()


def test_without_a_permission_no_choice_waits_for_an_answer(library: Library) -> None:
    rules = library.rules
    library.give()
    rules.change(library.inbox, {"copies": "better"}, in_window=True)
    rules.withdraw_permission(library.inbox)
    assert library.folder().choices.copies == "better"
    library.give()
    rules.change(library.inbox, {"copies": "new"}, in_window=True)
    assert library.folder().choices.copies == "better"
    # The note beside the database is gone, as after a restore: the folder has to ask anyway.
    library.database.with_name("library.sqlite3-permissions.json").unlink()
    folder = library.folder()
    assert (folder.permission, folder.choices.copies) == ("ended", "new")
    changed = rules.change(library.inbox, {"tags": False}, in_window=True)
    assert (changed.asks, changed.folder.choices.copies) == ((), "new")
    assert rules.preview_permission(library.inbox).problem is None


def test_a_wider_choice_from_elsewhere_stops_the_folder(library: Library) -> None:
    grant = library.give()
    change = library.rules.change(library.inbox, {"copies": "better"})
    assert change.saved == {"copies"}
    assert (change.folder.permission, change.folder.choices.copies) == ("asks", "better")
    assert not library.holds(grant)
    assert library.rules.grant(library.inbox) is None
    # Back again: nothing allows more, so the permission counts as before.
    assert library.rules.change(library.inbox, {"copies": None}).folder.permission == "given"
    assert library.holds(grant)


@pytest.mark.parametrize("in_window", (True, False))
def test_a_narrower_choice_keeps_the_permission_but_not_the_grant(
    library: Library, in_window: bool
) -> None:
    grant = library.give()
    change = library.rules.change(library.inbox, {"repair": False}, in_window=in_window)
    assert (change.saved, change.folder.permission) == ({"repair"}, "given")
    # The run read "repair" at its start. It has to look again before the next write.
    assert not library.holds(grant)
    newer = library.rules.grant(library.inbox)
    assert newer is not None and not newer.choices.repair
    assert library.holds(newer)
    # A click makes the permission itself smaller, so it is a new one. Nobody else can do that.
    assert (newer.id == grant.id) is not in_window


def test_a_followed_setting_that_allows_more_stops_every_folder(library: Library) -> None:
    grant = library.give()
    library.settings(full_auto_reviewed_metadata="automatic")
    folder = library.folder()
    assert folder.permission == "asks"
    assert [(row.name, row.allowed, row.now) for row in folder.asks] == [
        ("full_auto_reviewed_metadata", "protect", "automatic")
    ]
    assert not library.holds(grant)
    shown = library.rules.preview_permission(library.inbox)
    assert shown.new == folder.asks
    library.settings(full_auto_reviewed_metadata="protect")
    assert library.holds(grant)
    library.settings(full_auto_reviewed_metadata="automatic")
    assert library.holds(library.give())


def test_a_setting_that_cannot_be_read_stops_every_folder(library: Library) -> None:
    grant = library.give()
    with library.sessions.begin() as session:
        saved = json.loads(
            session.scalar(text("SELECT value FROM app_settings WHERE key='user-settings-v1'"))
        )
        saved["full_auto_cue_sheets"] = "a value of a later version"
        session.execute(
            text("UPDATE app_settings SET value=:value WHERE key='user-settings-v1'"),
            {"value": json.dumps(saved)},
        )
    assert library.folder().permission == "asks"
    assert not library.holds(grant)


def test_another_playlist_by_a_click_needs_no_question(library: Library) -> None:
    library.rules.change(
        library.inbox, {"playlist": "New Music", "playlist_programs": ["plex"]}, in_window=True
    )
    grant = library.give()
    change = library.rules.change(library.inbox, {"playlist": "Party"}, in_window=True)
    assert (change.saved, change.asks) == ({"playlist"}, ())
    assert change.folder.choices.playlist == "Party"
    now = library.rules.grant(library.inbox)
    assert now is not None and now.choices.playlist == "Party"
    assert (library.holds(now), library.holds(grant)) == (True, False)
    # From elsewhere the same change is asked, and so is another program in the window.
    assert library.rules.change(library.inbox, {"playlist": "Trip"}).folder.permission == "asks"
    library.rules.change(library.inbox, {"playlist": "Party"})
    more = library.rules.change(
        library.inbox, {"playlist_programs": ["plex", "kodi"]}, in_window=True
    )
    assert [row.name for row in more.asks] == ["playlist_programs"]
    none = library.rules.change(library.inbox, {"playlist": ""}, in_window=True)
    assert none.folder.choices.playlist is None


def test_the_id_of_a_playlist_never_outlives_its_name(library: Library) -> None:
    """The run uses the ID before the name, so an old one would fill the old playlist."""

    library.rules.change(
        library.inbox,
        {
            "playlist": "New Music",
            "playlist_programs": ["plex"],
            "playlist_ids": [["plex", "7"]],
        },
        in_window=True,
    )
    assert library.give().choices.playlist_ids == (("plex", "7"),)
    same = library.rules.change(library.inbox, {"playlist": "New Music"}, in_window=True)
    assert same.folder.choices.playlist_ids == (("plex", "7"),)
    other = library.rules.change(library.inbox, {"playlist": "Party"}, in_window=True)
    assert (other.asks, other.folder.choices.playlist_ids) == ((), ())
    chosen = library.rules.change(
        library.inbox, {"playlist": "Trip", "playlist_ids": [["plex", "9"]]}, in_window=True
    )
    assert (chosen.asks, chosen.folder.choices.playlist_ids) == ((), (("plex", "9"),))
    assert library.rules.grant(library.inbox) is not None
    # By anybody else another playlist is a question, also when only its ID is another one.
    asks = library.rules.change(library.inbox, {"playlist_ids": [["plex", "8"]]}).folder
    assert asks.permission == "asks" and [row.name for row in asks.asks] == ["playlist_ids"]


def test_a_playlist_file_only_in_the_folder_that_was_allowed(library: Library) -> None:
    lists, other = library.base / "Lists", library.base / "Other lists"
    choices = {"playlist": "New Music", "playlist_programs": ["playlist_file"]}
    library.rules.change(library.inbox, {**choices, "playlist_folder": str(lists)}, in_window=True)
    shown = library.rules.preview_permission(library.inbox)
    assert any(str(lists) in line.text for line in shown.may)
    library.give()
    change = library.rules.change(library.inbox, {"playlist_folder": str(other)}, in_window=True)
    assert [row.name for row in change.asks] == ["playlist_folder"]
    assert change.folder.choices.playlist_folder == lists


def test_a_playlist_click_never_settles_another_question(library: Library) -> None:
    library.rules.change(
        library.inbox, {"playlist": "New Music", "playlist_programs": ["plex"]}, in_window=True
    )
    library.give()
    library.settings(full_auto_reviewed_metadata="automatic")
    change = library.rules.change(library.inbox, {"playlist": "Party"}, in_window=True)
    assert [row.name for row in change.asks] == ["full_auto_reviewed_metadata"]
    assert library.rules.grant(library.inbox) is None


def test_nothing_can_be_allowed_without_a_place_or_when_it_prepares_only(library: Library) -> None:
    rules = library.rules
    rules.change(library.inbox, {"mode": "prepare_only"}, in_window=True)
    shown = rules.preview_permission(library.inbox)
    assert (shown.confirmation_id, shown.problem) == ("", PREPARES_ONLY)
    with pytest.raises(PermissionRefusedError, match="prepares only"):
        rules.give_permission(library.inbox, "")
    rules.change(library.inbox, {"mode": None}, in_window=True)
    # The only music folder becomes an Inbox folder, so finished songs have no place.
    library.settings(intake_folders=[str(library.inbox), str(library.base)])
    assert rules.choices(library.inbox).destination is None
    assert rules.preview_permission(library.inbox).problem == NO_DESTINATION
    rules.change(library.inbox, {"move": False}, in_window=True)
    assert rules.preview_permission(library.inbox).problem is None


def test_prepare_only_stops_and_going_back_needs_no_second_question(library: Library) -> None:
    grant = library.give()
    library.rules.change(library.inbox, {"mode": "prepare_only"})
    assert library.rules.grant(library.inbox) is None
    assert not library.holds(grant)
    library.rules.change(library.inbox, {"mode": "clean_and_file"})
    assert library.holds(grant)


def test_only_a_music_folder_outside_every_inbox_takes_songs(library: Library) -> None:
    rules = library.rules
    other, inner = library.base / "Other", library.second / "Music"
    other.mkdir()
    inner.mkdir()
    with library.sessions.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(inner), available=True)
    for wrong in (other, inner, library.inbox):
        with pytest.raises(ValueError, match="music folders"):
            rules.change(library.inbox, {"destination": str(wrong)}, in_window=True)
    with pytest.raises(ValueError, match="reach"):
        rules.change(library.inbox, {"destination": str(library.base / "Gone")})
    more = library.base / "More"
    more.mkdir()
    with library.sessions.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(more), available=True)
    rules.change(library.inbox, {"destination": str(more)}, in_window=True)
    assert rules.choices(library.inbox).destination == more
    # An Inbox folder around it later: the folder has no place any more and prepares only.
    grant = library.give()
    library.settings(intake_folders=[str(library.inbox), str(more)])
    assert rules.choices(library.inbox).destination is None
    assert not library.holds(grant)


def test_the_general_choices_are_the_settings_named_intake(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The keys come with the Settings page. A folder without its own value follows them."""

    grant = library.give()
    general: dict[str, object] = {"mood": True, "copies": "new", "daily_limit": 250}
    unread: set[str] = set()
    read = inbox_rules._Now.read.__func__  # type: ignore[attr-defined]

    def with_the_page(cls: type, session: Any) -> Any:
        now = read(cls, session)
        keys = {f"intake_{name}": value for name, value in general.items()}
        settings = SimpleNamespace(**{**now.settings.model_dump(), **keys})
        return replace(now, settings=settings, unread=now.unread | unread)

    monkeypatch.setattr(inbox_rules._Now, "read", classmethod(with_the_page))
    folder = library.folder()
    assert (folder.choices.mood, folder.choices.copies) == (True, "new")
    assert {row.name for row in folder.asks} == {"mood", "copies"}
    assert not library.holds(grant)
    library.rules.change(library.inbox, {"mood": False, "copies": "ask"})
    assert library.folder().permission == "given"
    assert library.folder(library.second).choices.copies == "new"
    # A setting of a later version is no reason to go on.
    unread.add("intake_copies")
    assert library.folder().choices.mode == "prepare_only"
    assert library.rules.grant(library.inbox) is None
    unread.clear()
    general["copies"] = "shred"
    with pytest.raises(ValueError, match="copies"):
        library.folder()


def test_a_new_first_music_folder_does_not_move_the_place(library: Library) -> None:
    library.give()
    first = library.base / "A first one"
    first.mkdir()
    with library.sessions.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(first), available=True)
    assert library.folder().choices.destination == library.music
    assert library.folder().permission == "given"


@pytest.mark.parametrize(
    "values",
    (
        {"settle_minutes": 2},
        {"permission": "given"},
        {"full_auto": True},
        {"mode": "everything"},
        {"copies": True},
        {"daily_limit": 10**9},
        {"destination": "Music"},
        {"playlist_programs": "plex"},
        {"playlist": 7},
        {"tags": 1},
    ),
)
def test_a_wrong_choice_changes_nothing(library: Library, values: dict[str, Any]) -> None:
    before = library.folder()
    with pytest.raises(ValueError, match="Inbox"):
        library.rules.change(library.inbox, {"copies": "new", **values}, in_window=True)
    assert library.folder() == before


def test_a_folder_that_is_none_is_refused(library: Library) -> None:
    for call in (
        library.rules.choices,
        library.rules.preview_permission,
        library.rules.withdraw_permission,
        library.rules.grant,
        lambda folder: library.rules.change(folder, {"copies": "new"}),
        lambda folder: library.rules.give_permission(folder, "x"),
    ):
        with pytest.raises(ValueError, match="Inbox folders"):
            call(library.music)


def test_a_removed_folder_loses_its_permission_for_good(library: Library) -> None:
    grant = library.give()
    library.settings(intake_folders=[str(library.second)])
    assert not library.holds(grant)
    library.settings(intake_folders=[str(library.second), str(library.inbox)])
    folder = library.folder()
    assert folder.permission == "ended"
    assert library.rules.grant(library.inbox) is None
    assert not library.holds(grant)


def test_a_restored_backup_brings_no_permission_back(library: Library) -> None:
    grant = library.give()
    copy = library.base / "backup.sqlite3"
    with library.engine.connect() as connection:
        connection.exec_driver_sql("VACUUM INTO ?", (str(copy),))
    library.rules.withdraw_permission(library.inbox)
    library.engine.dispose()
    for side in ("-wal", "-shm"):
        library.database.with_name(library.database.name + side).unlink(missing_ok=True)
    shutil.copyfile(copy, library.database)
    assert library.rows() == 1  # the row says "given" again
    assert library.folder().permission == "ended"
    assert not library.holds(grant)
    # In a second library made from the backup neither.
    engine = create_database(copy)
    try:
        other = InboxRules(create_session_factory(engine))
        assert other.grant(library.inbox) is None
    finally:
        engine.dispose()
    # And the person can give a new one.
    assert library.holds(library.give())


@pytest.mark.parametrize(
    "note",
    (b"", b"{", b"[]", b'{"given": []}', b'{"given": {"1": 5}}', b'{"given": {"1": "0"}}', None),
)
def test_without_a_whole_note_beside_the_database_nothing_counts(
    library: Library, note: bytes | None
) -> None:
    grant = library.give()
    place = library.database.with_name("library.sqlite3-permissions.json")
    assert place.is_file()
    if note is None:
        place.unlink()
    else:
        place.write_bytes(note)
    assert not library.holds(grant)
    assert library.folder().permission == "ended"
    assert library.holds(library.give())


def test_a_note_that_cannot_be_saved_gives_no_permission(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    shown = library.rules.preview_permission(library.inbox)
    monkeypatch.setattr("beatneat.db.standing_permission_repository.os.replace", full)
    with pytest.raises(PermissionRefusedError) as refused:
        library.rules.give_permission(library.inbox, shown.confirmation_id)
    assert str(refused.value) == NO_PLACE
    assert library.rows() == 0
    assert not list(library.base.glob(".library.sqlite3-permissions*"))
    monkeypatch.undo()
    library.rules.give_permission(library.inbox, shown.confirmation_id)


def test_a_stop_between_the_note_and_the_database_asks_again(library: Library) -> None:
    shown = library.rules.preview_permission(library.inbox)
    with pytest.raises(OSError, match="stopped"), library.sessions.begin() as session:
        one = inbox_rules._Folder(session, inbox_rules._Now.read(session), library.inbox)
        one.give(shown.confirmation_id)
        raise OSError("stopped")
    assert library.rows() == 0
    assert library.folder().permission == "none"
    # The next permission gets the same number. The note of the stopped one doesn't fit it.
    library.give()
    with pytest.raises(OSError, match="stopped"), library.sessions.begin() as session:
        one = inbox_rules._Folder(session, inbox_rules._Now.read(session), library.inbox)
        one.withdraw()
        raise OSError("stopped")
    # Taken back in the note only: it doesn't count.
    assert library.rules.grant(library.inbox) is None


def test_choices_that_are_damaged_let_the_folder_prepare_only(library: Library) -> None:
    grant = library.give()
    with library.sessions.begin() as session, pytest.raises(DatabaseError):
        session.execute(text("UPDATE inbox_folders SET own='x'"))
    with library.sessions.begin() as session:
        session.execute(text("""UPDATE inbox_folders SET own='{"copies":"shred"}'"""))
    folder = library.folder()
    assert (folder.choices.mode, folder.problem) == ("prepare_only", inbox_rules.CANT_READ)
    assert not library.holds(grant)
    assert library.rules.grant(library.inbox) is None
    library.rules.change(library.inbox, {"copies": "ask"}, in_window=True)
    assert library.folder().problem is None and library.holds(grant)


def test_a_step_this_version_does_not_know_lets_the_folder_prepare_only(library: Library) -> None:
    """A later version may save more steps. An older one can't tell what they would do."""

    grant = library.give()
    assert library.folder().problem is None
    with library.sessions.begin() as session:
        session.execute(text("UPDATE inbox_folders SET own=json_set(own,'$.scripts',json('true'))"))
    folder = library.folder()
    assert folder.choices.mode == "prepare_only"
    assert folder.problem == inbox_rules.UNKNOWN_CHOICE.format("scripts")
    assert not library.holds(grant)
    assert library.rules.grant(library.inbox) is None
    shown = library.rules.preview_permission(library.inbox)
    assert (shown.problem, shown.confirmation_id) == (folder.problem, "")
    with pytest.raises(PermissionRefusedError, match="doesn't know"):
        library.rules.give_permission(library.inbox, "a" * 64)
    # Another choice keeps it, so that the later version finds it again.
    library.rules.change(library.inbox, {"mode": "clean_and_file"}, in_window=True)
    assert library.folder().problem == folder.problem
    assert "scripts" in library.folder().own
    # The other folder has nothing to do with it.
    assert library.folder(library.second).problem is None


def test_the_dialog_says_what_it_does_and_what_never_happens(library: Library) -> None:
    library.rules.change(
        library.inbox,
        {"playlist": "New Music", "playlist_programs": ["kodi", "plex"]},
        in_window=True,
    )
    shown = library.rules.preview_permission(library.inbox)
    assert [line.text for line in shown.may] == [
        "write tags (covers are off)",
        "add tempo and key",
        "repair files when nothing gets lost",
        f"rename songs and move them to {library.music}",
        "remove an album folder of the Inbox after its last song",
        "add them to New Music in Plex and Kodi",
    ]
    assert [line.text for line in shown.asks] == [
        "when it is not sure (the sure songs of that album go ahead)",
        "when you already have a song",
        "after 3 file errors in a row",
        "when more than 1,000 songs arrive in one day",
    ]
    assert [line.text for line in shown.never] == [
        "deletes a song for good",
        "swaps a lossless copy for a smaller one",
        "changes or cuts the sound",
        "touches the songs you already have",
    ]
    library.settings(embed_artwork=True, local_removal_destination="windows_recycle_bin")
    library.rules.change(library.inbox, {"copies": "new", "mood": True}, in_window=True)
    keys = {line.key for line in library.rules.preview_permission(library.inbox).may}
    assert {"tags_and_cover", "mood", "copies_new", "copy_tags_old"} <= keys
    shown = library.rules.preview_permission(library.inbox)
    assert {"copy_would_lose", "recycle_bin"} <= {line.key for line in shown.asks}
    assert "other_songs" in {line.key for line in shown.never}


def test_work_under_a_permission_reaches_only_the_songs_of_that_folder(library: Library) -> None:
    grant = library.give()
    inner = library.inbox / "Inner"
    inner.mkdir()
    library.settings(intake_folders=[str(library.inbox), str(library.second), str(inner)])
    song, album = library.inbox / "a.flac", library.inbox / "Album" / "b.flac"

    def may(*paths: Path) -> bool:
        with library.sessions() as session:
            return may_work_on(paths, session)

    assert not may(song)  # nothing runs under a permission
    with running(grant):
        assert may(song, album)
        assert not may()
        assert not may(song, library.second / "c.flac")
        assert not may(library.music / "d.flac")
        assert not may(library.inbox)
        assert not may(inner / "e.flac")  # it belongs to the inner folder
        assert not may(library.inbox / ".." / "Music" / "d.flac")
        library.rules.withdraw_permission(library.inbox)
        assert not may(song)
    assert not may(song)
