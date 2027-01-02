from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from beatneat.application import settings_profile
from beatneat.application.intake_inbox import (
    decide_intake,
    discover_intake_files,
    intake_schedule,
    is_manual_lane,
)
from beatneat.application.manifest_schedule import decide
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings
from beatneat.filesystem import path_identity


def test_manual_lane_uses_complete_path_components(tmp_path: Path) -> None:
    root = tmp_path / "Incoming"
    assert is_manual_lane(root, [root])
    assert is_manual_lane(root / "New", [root])
    assert not is_manual_lane(tmp_path / "Incoming Archive", [root])
    assert not is_manual_lane(tmp_path / "Other" / root.name, [root])
    assert not is_manual_lane(root / ".." / "Outside", [root])
    # The saved folders alone decide: another folder name is not held back, whatever it is.
    other = tmp_path / "Music" / "Hand Sorted"
    assert not is_manual_lane(other, [root])
    assert is_manual_lane(other / "Album", [other])
    # Windows paths ignore case; elsewhere a folder spelled with other capitals is another one.
    differently_cased = tmp_path / "Music" / "HAND SORTED" / "Album"
    assert is_manual_lane(differently_cased, [other]) == (os.name == "nt")


def test_an_empty_intake_list_holds_no_folder_back(tmp_path: Path) -> None:
    """0.8.59: with no Intake folders saved, no folder is managed by hand, whatever
    its name (no folder name is a rule)."""

    for folder in (
        tmp_path / "Incoming",
        tmp_path / "Music" / "Hand Sorted" / "Album",
        tmp_path / "Music" / "Inbox",
        Path(tmp_path.anchor),
    ):
        assert not is_manual_lane(folder, [])
        assert not is_manual_lane(folder, ())


@pytest.mark.skipif(os.name != "nt", reason="Tests Windows drive and UNC spellings")
def test_manual_lane_matches_a_mapped_share_without_network_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        path_identity, "mapped_drive_roots", lambda: (("\\\\example.test\\test-share\\", "M:\\"),)
    )
    local = "M:\\Music\\Incoming"
    remote = "\\\\example.test\\test-share\\music\\INCOMING"
    assert is_manual_lane(local, [remote])
    assert is_manual_lane(remote + "\\New", [local])
    assert not is_manual_lane(remote + " extra", [local])
    assert is_manual_lane(local, [r"\\example.test\test-share"])
    assert is_manual_lane("//example.test/test-share/music/incoming", [local])
    assert is_manual_lane(r"\\?\M:\Music\Incoming\New", [local])
    assert is_manual_lane(local, [r"\\?\UNC\example.test\test-share\Music\Incoming"])


def test_default_intake_is_inactive_until_folders_are_chosen(tmp_path: Path) -> None:
    defaults = UserSettings()
    assert defaults.intake_folders == []
    assert defaults.intake_full_auto is False
    assert intake_schedule(defaults).schedule == "off"
    configured = UserSettings(intake_folders=[str(tmp_path)])
    assert (intake_schedule(configured).schedule, configured.intake_check_time) == (
        "every_15_minutes",
        "03:00",
    )


def test_intake_folders_must_be_absolute() -> None:
    with pytest.raises(ValidationError, match="absolute folder"):
        UserSettings(intake_folders=["Music/Incoming"])


def test_intake_daily_waits_for_next_clock_after_restart(tmp_path: Path) -> None:
    schedule = intake_schedule(
        UserSettings(
            intake_folders=[str(tmp_path)], intake_check_schedule="daily", intake_check_time="04:30"
        )
    )
    previous = datetime(2026, 10, 5, 4, 30)
    restart = datetime(2026, 10, 7, 10)
    due = datetime(2026, 10, 8, 4, 30)
    waiting = decide(schedule, previous, restart, started_at=restart)
    assert (waiting.due, waiting.next_at) == (False, due)
    assert decide(schedule, previous, due, started_at=restart).due


def test_startup_intake_runs_once_per_server_start(tmp_path: Path) -> None:
    schedule = intake_schedule(
        UserSettings(intake_folders=[str(tmp_path)], intake_check_schedule="at_start")
    )
    start = datetime(2026, 10, 7, 10)
    now = datetime(2026, 10, 7, 10, 1)
    assert decide_intake(schedule, None, now, started_at=start).scheduled_for == start
    assert not decide_intake(schedule, start, now, started_at=start).due
    assert decide_intake(schedule, start, now, started_at=now).due


def test_intake_discovers_only_settled_supported_files(tmp_path: Path) -> None:
    root = tmp_path / "Incoming"
    root.mkdir()
    hidden = root / ".hidden"
    hidden.mkdir()
    settled = root / "Ready.mp3"
    recent = root / "Copying.mp3"
    hidden_audio = hidden / "Hidden.flac"
    ignored = root / "Notes.txt"
    paths = [settled, recent, hidden_audio, ignored]
    for path in paths:
        path.write_bytes(b"synthetic")
    old_ns = settled.stat().st_mtime_ns
    now_ns = old_ns + 600_000_000_000
    for path in (settled, hidden_audio, ignored):
        os.utime(path, ns=(old_ns, old_ns))
    recent_ns = now_ns - 60_000_000_000
    os.utime(recent, ns=(recent_ns, recent_ns))
    settings = UserSettings(intake_folders=[str(root)])
    assert [item.path for item in discover_intake_files(settings, now_ns=now_ns)] == [settled]
    settings = UserSettings(intake_folders=[str(root)], scan_hidden_folders=True)
    assert {item.path for item in discover_intake_files(settings, now_ns=now_ns)} == {
        settled,
        hidden_audio,
    }


def test_intake_profile_transfers_schedule_and_preserves_folders(tmp_path: Path) -> None:
    profiles = SettingsProfileService()
    target = tmp_path / "settings.json"
    profiles.export(
        UserSettings(
            intake_folders=[str(tmp_path / "Source")],
            intake_check_schedule="hourly",
            intake_check_time="00:30",
        ),
        target,
    )
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert exported["schema"] == "mp3-cleaner-settings-profile-v119"
    assert "intake_folders" not in exported["settings"]
    assert exported["settings"]["intake_check_schedule"] == "hourly"
    current = UserSettings(intake_folders=[str(tmp_path / "Destination")])
    imported = profiles.preview_import(target, current).settings
    assert imported.intake_folders == current.intake_folders
    assert imported.intake_check_time == "00:30"

    exported["schema"] = "mp3-cleaner-settings-profile-v83"
    for field in (
        settings_profile.V0839_PROFILE_FIELDS
        | settings_profile.V0840_PROFILE_FIELDS
        | settings_profile.V0841CXQ_PROFILE_FIELDS
        | settings_profile.V0842CXY_PROFILE_FIELDS
        | settings_profile.V0843_PROFILE_FIELDS
        | settings_profile.V0844_PROFILE_FIELDS
        | settings_profile.V0845LV_PROFILE_FIELDS
        | settings_profile.V0846TP_PROFILE_FIELDS
        | settings_profile.V0846DW_PROFILE_FIELDS
        | settings_profile.V0847GT_PROFILE_FIELDS
        | settings_profile.V0849TK_PROFILE_FIELDS
        | settings_profile.V0850PN_PROFILE_FIELDS
        | settings_profile.V0851SS_PROFILE_FIELDS
        | settings_profile.V0852_HOME_PROFILE_FIELDS
        | settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | settings_profile.V0853_PROFILE_FIELDS
        | settings_profile.V0854_PROFILE_FIELDS
        | settings_profile.V0856_PROFILE_FIELDS
        | settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        exported["settings"].pop(field)
    exported["preserved_on_import"] = sorted(
        set(exported["preserved_on_import"])
        - settings_profile.V0839_MACHINE_LOCAL_FIELDS
        - settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
        - settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
        - settings_profile.MOOD_MACHINE_LOCAL_FIELDS
        - settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
        - settings_profile.V0854_MACHINE_LOCAL_FIELDS
    )
    target.write_text(json.dumps(exported), encoding="utf-8")
    legacy = profiles.preview_import(target, current).settings
    assert legacy.intake_folders == current.intake_folders
    assert legacy.intake_check_time == "03:00"


def test_profiles_before_shared_inbox_limits_keep_current_limits(tmp_path: Path) -> None:
    profiles = SettingsProfileService()
    target = tmp_path / "choices.json"
    profiles.export(UserSettings(intake_run_songs=100), target)
    doc = json.loads(target.read_text(encoding="utf-8"))
    assert doc["schema"] == "mp3-cleaner-settings-profile-v119"
    assert doc["settings"]["intake_run_songs"] == 100
    doc["schema"] = "mp3-cleaner-settings-profile-v118"
    for name in settings_profile.V0913_PROFILE_FIELDS:
        del doc["settings"][name]
    target.write_text(json.dumps(doc), encoding="utf-8")
    current = UserSettings(intake_run_songs=25)
    assert profiles.preview_import(target, current).settings.intake_run_songs == 25
