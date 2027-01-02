"""The calls of the Inbox part as the other parts use them."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, fields
from pathlib import Path

import pytest

from beatneat.application.inbox_rules import (
    InboxRules,
    PermissionRefusedError,
    holds,
    running,
)
from beatneat.application.standing_permission import running_grant
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.inbox import (
    FOLDER_CHOICES,
    InboxChoices,
    InboxGrant,
)


@pytest.fixture
def sessions(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    first, second = tmp_path / "Inbox", tmp_path / "Second"
    first.mkdir()
    second.mkdir()
    with factory.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(intake_folders=[str(first), str(second)], intake_check_time="04:30")
        )
    return factory


def test_without_a_click_every_folder_prepares_only(sessions: SessionFactory) -> None:
    rules = InboxRules(sessions)
    folders = rules.folders()
    assert [folder.path.name for folder in folders] == ["Inbox", "Second"]
    for folder in folders:
        assert folder.permission == "none"
        assert folder.choices.check_time == "04:30"
        assert folder.choices == rules.choices(folder.path)
        assert rules.grant(folder.path) is None
        assert rules.preview_permission(folder.path).problem  # there is no music folder yet
        with pytest.raises(PermissionRefusedError):
            rules.give_permission(folder.path, "made up")
        assert rules.withdraw_permission(folder.path).permission == "none"


def test_a_made_up_grant_does_not_hold(sessions: SessionFactory, tmp_path: Path) -> None:
    grant = InboxGrant(1, tmp_path / "Inbox", InboxChoices(mode="clean_and_file"))
    with sessions.begin() as session:
        assert holds(grant, session) is False


def test_running_marks_only_the_work_inside(tmp_path: Path) -> None:
    grant = InboxGrant(7, tmp_path, InboxChoices())
    assert running_grant() is None
    with pytest.raises(OSError, match="stopped"), running(grant):
        assert running_grant() is grant
        raise OSError("stopped")
    assert running_grant() is None


def test_the_records_cannot_be_changed_and_know_the_choices_of_a_folder(tmp_path: Path) -> None:
    grant = InboxGrant(7, tmp_path, InboxChoices())
    with pytest.raises(FrozenInstanceError):
        grant.id = 8  # type: ignore[misc]
    names = {item.name for item in fields(InboxChoices)}
    assert names > FOLDER_CHOICES
    assert names - FOLDER_CHOICES == {
        "settle_minutes",
        "source_retry_days",
        "remove_empty",
        "playlist_wait_hours",
        "run_songs",
        "pause_full_screen",
        "full_auto",
    }
