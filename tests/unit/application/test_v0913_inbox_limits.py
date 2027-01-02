"""What must not bring a permission back, stretch it, or carry it to other songs."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0913_inbox_permission import Library
from tests.unit.application.test_v0913_inbox_permission import library as library  # the fixture

from beatneat.application import inbox_rules
from beatneat.application.inbox_rules import InboxRules, PermissionRefusedError
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.repositories import RootRepository
from beatneat.db.saved_settings import USER_SETTINGS_KEY
from beatneat.domain.inbox import FOLDER_CHOICES
from beatneat.domain.scope import ScanRoot

# Each choice that can allow less: what the person allowed, and the smaller choice they click later.
PLAYLIST = {"playlist": "New Music", "playlist_programs": ["plex", "kodi"]}
SMALLER: tuple[tuple[str, Any, Any, dict[str, Any]], ...] = (
    ("mode", "clean_and_file", "prepare_only", {}),
    ("repair", True, False, {}),
    ("tempo_key", True, False, {}),
    ("mood", True, False, {}),
    ("tags", True, False, {}),
    ("move", True, False, {}),
    ("loudness", "playback_tags", "off", {}),
    ("unsure_album", "sure_songs", "whole_album", {}),
    ("copies", "new", "ask", {}),
    ("copies", "better", "ask", {}),
    ("copies", "both", "ask", {}),
    ("copy_tags", "new", "old", {"copies": "new"}),
    ("playlist", "New Music", "", PLAYLIST),
    ("playlist_programs", ["plex", "kodi"], ["plex"], PLAYLIST),
    ("daily_limit", 1_000, 250, {}),
)
NEVER_ASKED = {"check_schedule", "check_time", "album_wait_minutes"}


def test_every_choice_of_a_folder_is_in_the_table() -> None:
    # Another place or another playlist is neither more nor less.
    other = {"destination", "playlist_folder", "playlist_ids"}
    assert {row[0] for row in SMALLER} | NEVER_ASKED | other == FOLDER_CHOICES


def _add_music(library: Library, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with library.sessions.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(folder), available=True)


@pytest.mark.parametrize(("name", "wide", "small", "also"), SMALLER)
def test_only_a_click_undoes_a_click_that_allows_less(
    library: Library, name: str, wide: Any, small: Any, also: dict[str, Any]
) -> None:
    """The person allowed it once and took it back. No program may switch it on again."""

    rules = library.rules
    rules.change(library.inbox, {**also, name: wide}, in_window=True)
    first = library.give()
    change = rules.change(library.inbox, {name: small}, in_window=True)
    assert (change.saved, change.asks, change.folder.permission) == ({name}, (), "given")
    assert not library.holds(first)
    now = rules.grant(library.inbox)
    assert (now is None) == (name == "mode")
    # Anybody else goes back: the folder prepares only.
    back = rules.change(library.inbox, {name: wide})
    assert back.folder.permission == "asks"
    assert name in {row.name for row in back.asks}
    assert rules.grant(library.inbox) is None
    # The person goes back: the smaller choice counts until they answered.
    rules.change(library.inbox, {name: small}, in_window=True)
    waits = rules.change(library.inbox, {name: wide}, in_window=True)
    if name == "playlist":  # from none to one: the programs are new as well
        assert {row.name for row in waits.asks} == {"playlist", "playlist_programs"}
    assert (waits.saved, waits.folder.permission) == (frozenset(), "given")
    assert waits.asks
    assert library.holds(library.give())


def test_a_smaller_choice_and_a_wider_one_in_one_click(library: Library) -> None:
    library.rules.change(library.inbox, {"copies": "new"}, in_window=True)
    library.give()
    change = library.rules.change(
        library.inbox, {"copies": "ask", "mode": "prepare_only", "mood": True}, in_window=True
    )
    assert change.folder.permission == "given"
    # What was chosen while the folder prepares only was never allowed.
    back = library.rules.change(library.inbox, {"mode": "clean_and_file", "copies": "new"})
    assert {row.name for row in back.asks} == {"mode", "mood", "copies"}


def test_an_old_backup_does_not_undo_a_click_that_allows_less(library: Library) -> None:
    library.rules.change(library.inbox, {"copies": "new"}, in_window=True)
    library.give()
    copy = library.base / "backup.sqlite3"
    with library.engine.connect() as connection:
        connection.exec_driver_sql("VACUUM INTO ?", (str(copy),))
    library.rules.change(library.inbox, {"copies": "ask"}, in_window=True)
    library.engine.dispose()
    for side in ("-wal", "-shm"):
        library.database.with_name(library.database.name + side).unlink(missing_ok=True)
    shutil.copyfile(copy, library.database)
    folder = library.folder()
    assert (folder.choices.copies, folder.permission) == ("new", "ended")
    assert library.rules.grant(library.inbox) is None


def _note(library: Library) -> Path:
    (place,) = library.base.glob("*-permissions.json")
    return place


def test_a_copied_data_folder_brings_no_permission_along(library: Library) -> None:
    grant = library.give()
    second = library.base / "Copy"
    second.mkdir()
    with library.engine.connect() as connection:
        connection.exec_driver_sql("VACUUM INTO ?", (str(second / library.database.name),))
    shutil.copy2(_note(library), second / _note(library).name)
    engine = create_database(second / library.database.name)
    try:
        other = InboxRules(create_session_factory(engine))
        assert other.grant(library.inbox) is None
        assert {folder.permission for folder in other.folders()} == {"ended", "none"}
    finally:
        engine.dispose()
    assert library.holds(grant)


def test_a_note_put_back_from_a_backup_names_nothing(library: Library) -> None:
    grant = library.give()
    note, kept = _note(library), library.base / "note.bak"
    note.rename(kept)
    shutil.copy2(kept, note)
    assert not library.holds(grant)
    # The note itself may get another name and come back, as when the data folder is renamed.
    note.unlink()
    kept.rename(note)
    assert library.holds(grant)


def test_two_databases_in_one_folder_have_their_own_notes(library: Library) -> None:
    library.give()
    twin = library.database.with_suffix(".db")
    with library.engine.connect() as connection:
        connection.exec_driver_sql("VACUUM INTO ?", (str(twin),))
    engine = create_database(twin)
    try:
        assert InboxRules(create_session_factory(engine)).grant(library.inbox) is None
    finally:
        engine.dispose()


def test_a_permission_can_be_taken_back_while_the_note_cannot_be_saved(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    grant, second = library.give(), library.give(library.second)
    with monkeypatch.context() as patch:
        patch.setattr("beatneat.db.standing_permission_repository.os.replace", full)
        assert library.rules.withdraw_permission(library.inbox).permission == "withdrawn"
        # So can a folder be taken off the list.
        library.settings(intake_folders=[str(library.inbox)])
    assert not library.holds(grant)
    assert library.rules.grant(library.inbox) is None
    library.settings(intake_folders=[str(library.inbox), str(library.second)])
    assert library.folder(library.second).permission == "ended"
    assert not library.holds(second)
    # The note still names both. The next time it can be saved it doesn't.
    library.rules.withdraw_permission(library.inbox)
    library.rules.withdraw_permission(library.second)
    assert '"given":{}' in _note(library).read_text(encoding="utf-8")


@pytest.mark.parametrize("damaged", (None, "C:/Inbox", [7]))
def test_a_damaged_list_of_folders_ends_every_permission(library: Library, damaged: Any) -> None:
    """It can't tell which folders the person kept, so none keeps its permission."""

    grant = library.give()
    with library.sessions.begin() as session:
        saved = session.get(AppSettingModel, USER_SETTINGS_KEY)
        assert saved is not None
        document = json.loads(saved.value)
        document["intake_folders"] = damaged
        saved.value = json.dumps(document)
    library.settings(intake_folders=[str(library.inbox)])
    assert library.folder().permission == "ended"
    assert not library.holds(grant)


def test_a_folder_that_comes_back_after_the_settings_were_lost_has_no_permission(
    library: Library,
) -> None:
    grant = library.give()
    with library.sessions.begin() as session:
        session.delete(session.get(AppSettingModel, USER_SETTINGS_KEY))
    library.settings(batch_failure_limit=5)
    assert library.rules.folders() == ()
    library.settings(intake_folders=[str(library.inbox)])
    assert library.folder().permission == "ended"
    assert not library.holds(grant)


def test_an_id_does_not_work_when_the_dialog_would_say_something_else(library: Library) -> None:
    shown = library.rules.preview_permission(library.inbox)
    library.settings(batch_failure_limit=500)
    again = library.rules.preview_permission(library.inbox)
    assert shown.asks != again.asks
    with pytest.raises(PermissionRefusedError, match="changed"):
        library.rules.give_permission(library.inbox, shown.confirmation_id)
    library.rules.give_permission(library.inbox, again.confirmation_id)


@pytest.mark.parametrize("where", ("inside", "the same", "plex"))
def test_an_inbox_around_a_music_folder_prepares_only(library: Library, where: str) -> None:
    """Every song of that music folder would count as new."""

    if where == "plex":
        library.settings(plex_enabled=True, plex_windows_root=str(library.inbox / "Songs"))
    else:
        _add_music(library, library.inbox / "Songs" if where == "inside" else library.inbox)
    folder = library.folder()
    assert (folder.choices.mode, folder.permission) == ("prepare_only", "none")
    assert folder.problem is not None and "music folder" in folder.problem
    library.rules.change(library.inbox, {"move": False}, in_window=True)
    shown = library.rules.preview_permission(library.inbox)
    assert (shown.confirmation_id, shown.problem) == ("", folder.problem)
    with pytest.raises(PermissionRefusedError):
        library.rules.give_permission(library.inbox, "a" * 64)


def test_a_music_folder_added_inside_an_inbox_stops_it(library: Library) -> None:
    grant = library.give()
    _add_music(library, library.inbox / "Songs")
    assert not library.holds(grant)
    assert library.rules.grant(library.inbox) is None


@pytest.mark.parametrize("where", ("around", "inside", "second"))
def test_an_inbox_and_the_recovery_folder_must_lie_apart(library: Library, where: str) -> None:
    """Else the originals that Undo needs would be new songs."""

    grant = library.give()
    place = library.base if where == "around" else library.inbox / "Recovery"
    key = "secondary_recovery_directory" if where == "second" else "backup_directory"
    library.settings(**{key: str(place)})
    assert not library.holds(grant)
    problem = library.folder().problem
    assert problem is not None and "recovery folder" in problem


def test_another_folder_in_the_same_place_is_asked_again(library: Library) -> None:
    grant = library.give()
    away = library.base / "Away"
    # Not there for a while (a drive or a share): nothing to do, and the permission stays.
    library.inbox.rename(away)
    assert library.rules.grant(library.inbox) is None
    assert library.folder().permission == "given"
    away.rename(library.inbox)
    assert library.rules.grant(library.inbox) == grant
    # Another folder with the same name, as when another drive gets the letter.
    library.inbox.rename(away)
    library.inbox.mkdir()
    assert library.rules.grant(library.inbox) is None
    folder = library.folder()
    assert (folder.permission, folder.problem) == ("ended", inbox_rules.ANOTHER_FOLDER)
    assert not library.holds(grant)
    # No choice waits for an answer about it, and a playlist click doesn't allow it.
    library.rules.change(
        library.inbox, {"playlist": "New Music", "playlist_programs": ["plex"]}, in_window=True
    )
    assert library.rules.grant(library.inbox) is None
    library.rules.change(library.inbox, {"playlist": "", "playlist_programs": []}, in_window=True)
    # The very folder the person allowed is back.
    library.inbox.rmdir()
    away.rename(library.inbox)
    assert library.holds(grant)
    # Once the person allowed the other one, only that one counts.
    library.inbox.rename(away)
    library.inbox.mkdir()
    newer = library.give()
    assert library.holds(newer)
    library.inbox.rmdir()
    away.rename(library.inbox)
    assert not library.holds(newer) and not library.holds(grant)


def test_a_folder_that_changes_places_between_the_dialog_and_the_click(library: Library) -> None:
    shown = library.rules.preview_permission(library.inbox)
    library.inbox.rename(library.base / "Away")
    library.inbox.mkdir()
    with pytest.raises(PermissionRefusedError, match="changed"):
        library.rules.give_permission(library.inbox, shown.confirmation_id)


def test_a_folder_that_is_not_there_cannot_be_allowed(library: Library) -> None:
    library.inbox.rmdir()
    shown = library.rules.preview_permission(library.inbox)
    assert (shown.confirmation_id, shown.problem) == ("", inbox_rules.NOT_REACHED)


def test_a_click_while_the_folder_is_away_keeps_the_folder_it_was_given_for(
    library: Library,
) -> None:
    library.rules.change(library.inbox, {"copies": "new"}, in_window=True)
    library.give()
    away = library.base / "Away"
    library.inbox.rename(away)
    change = library.rules.change(library.inbox, {"copies": "ask"}, in_window=True)
    assert change.folder.permission == "given"
    library.inbox.mkdir()
    assert library.rules.grant(library.inbox) is None
    library.inbox.rmdir()
    away.rename(library.inbox)
    grant = library.rules.grant(library.inbox)
    assert grant is not None and grant.choices.copies == "ask"


def test_less_can_be_chosen_while_the_note_cannot_be_saved(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    grant = library.give()
    monkeypatch.setattr("beatneat.db.standing_permission_repository.os.replace", full)
    change = library.rules.change(library.inbox, {"mode": "prepare_only"}, in_window=True)
    assert change.folder.choices.mode == "prepare_only"
    assert not library.holds(grant)
    # The smaller permission couldn't be noted, so none counts.
    library.rules.change(library.inbox, {"mode": "clean_and_file"})
    assert library.rules.grant(library.inbox) is None


def test_a_setting_that_becomes_more_careful_counts_for_the_next_write(library: Library) -> None:
    library.settings(full_auto_reviewed_metadata="automatic")
    grant = library.give()
    library.settings(full_auto_reviewed_metadata="protect")
    assert library.folder().permission == "given"
    assert not library.holds(grant)
    newer = library.rules.grant(library.inbox)
    assert newer is not None and newer.id == grant.id
    assert newer.followed["full_auto_reviewed_metadata"] == "protect"
    assert library.holds(newer)


@pytest.mark.parametrize(
    ("key", "careful", "free"),
    (
        ("backup_strategy", "full_file", "database_history"),
        ("journal_tag_before_state", True, False),
        ("discogs_release_proof_full_auto", "review_only", "automatic"),
        ("credit_model_full_auto", "review_only", "automatic"),
        ("reviewer_decisions_in_full_auto", True, False),
        ("full_auto_keep_live_remix_sources", False, True),
        ("full_auto_album_folder_min_tracks", 3, 2),
        ("fill_missing_song_artists", False, True),
    ),
)
def test_a_profile_or_program_that_lifts_a_protection_stops_the_folder(
    library: Library, key: str, careful: Any, free: Any
) -> None:
    assert getattr(UserSettings(**{key: careful}), key) == careful
    library.settings(**{key: careful})
    grant = library.give()
    library.settings(**{key: free})
    assert [row.name for row in library.folder().asks] == [key]
    assert not library.holds(grant)
