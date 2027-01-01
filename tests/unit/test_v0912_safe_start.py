"""A saved preference this version can't use never stops the start, and nobody loses it."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from beatneat.application.genre_history.cube import read_rules
from beatneat.application.lookup_consent import saved_consent
from beatneat.application.settings_presets import PRESETS_BY_KEY
from beatneat.automation import playback_server
from beatneat.config import HOME_SECTION_LABELS, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import library_filter
from beatneat.db.models import AppSettingModel, ScanRootModel
from beatneat.db.settings_repository import (
    USER_SETTINGS_KEY,
    UserSettingsRepository,
    committed_screen_choices,
)
from beatneat.db.unread_settings import SAFE_VALUES, readable_settings
from beatneat.ui.unread_settings_notice import new_notice

KODI = {"enabled": True, "url": "http://kodi.test:8080", "name": "Kitchen"}


@pytest.fixture
def factory(tmp_path: Path):
    return create_session_factory(create_database(tmp_path / "library.sqlite3"))


def write(factory, text: str) -> None:
    with factory.begin() as session:
        session.merge(
            AppSettingModel(key=USER_SETTINGS_KEY, value=text, updated_at=datetime.now(UTC))
        )


def stored(factory) -> str:
    with factory() as session:
        return session.get(AppSettingModel, USER_SETTINGS_KEY).value


def load(factory) -> UserSettings:
    with factory() as session:
        return UserSettingsRepository(session).load()


def change(factory, **values) -> None:
    with factory.begin() as session:
        repository = UserSettingsRepository(session)
        base = repository.read()
        repository.save_changes(base, base.model_copy(update=values))


@pytest.mark.parametrize(
    ("field", "value", "used"),
    [
        ("theme", "aurora", "system"),  # a choice a newer version added
        ("font_size", 12, "medium"),  # another type
        ("scan_batch_size", -4, 500),  # out of range
        ("naming_template", None, UserSettings().naming_template),
        ("online_lookup_enabled", "yes", False),
        ("theme", "\ud800", "system"),  # half a letter: the strict reader refuses the whole text
        ("scan_batch_size", float("inf"), 500),
    ],
)
def test_a_value_this_version_cannot_read_uses_the_default_and_stays_saved(
    factory, field, value, used
):
    document = UserSettings(notification_sounds="never").model_dump(mode="json")
    write(factory, json.dumps({**document, field: value}))
    settings = load(factory)
    assert getattr(settings, field) == used
    assert settings.notification_sounds == "never"
    raw = json.loads(stored(factory))[field]
    # Another setting is saved: what this version can't read stays as it is.
    change(factory, table_row_height_mode="spacious")
    after = json.loads(stored(factory))
    assert after[field] == ("Infinity" if raw == float("inf") else raw)
    assert after["table_row_height_mode"] == "spacious"
    assert load(factory).table_row_height_mode == "spacious"


def test_a_choice_made_here_replaces_the_value_this_version_cannot_read(factory):
    write(factory, json.dumps({"theme": "aurora", "later": [1]}))
    change(factory, theme="light")
    after = json.loads(stored(factory))
    assert (after["theme"], after["later"]) == ("light", [1])
    change(factory, theme="system")
    assert json.loads(stored(factory))["theme"] == "system"


def test_core_protections_fall_back_to_the_careful_value(factory):
    write(factory, json.dumps({name: {"later": True} for name in SAFE_VALUES}))
    settings = load(factory)
    assert {name: getattr(settings, name) for name in SAFE_VALUES} == dict(SAFE_VALUES)
    # The questions, proofs, backups and limits a person can turn down, by hand:
    assert settings.write_confirmation_policy == "always"
    assert settings.confirm_artwork_replacement is True
    assert settings.duplicate_copies_required_proof == "identical_audio"
    assert settings.backup_retention_days == 3650
    assert settings.lossless_conversion_replace_originals is False
    assert settings.path_update_mode == "keep_current"
    assert settings.plugin_automation_installs is False
    assert settings.ai_evidence_monthly_ceiling_usd == 0
    for field in UserSettings.model_fields:
        if field.startswith("field_policy_") and field != "field_policy_reviewer_values":
            assert getattr(settings, field) == "never_change", field


def test_protections_without_a_row_in_the_table_are_careful_by_default():
    defaults = UserSettings()
    expected = {
        "backup_strategy": "full_file",
        "apply_changes_immediately": False,
        "confirm_full_auto_processing": True,
        "batch_failure_policy": "stop",
        "rehearse_tag_writes": True,
        "journal_tag_before_state": True,
        "recovery_limit_mode": "both",
        "local_removal_destination": "managed_recovery",
        "external_edit_response": "skip",
        "full_auto_processing_enabled": False,
        "full_auto_reviewed_metadata": "protect",
        "intake_full_auto": False,
        "plex_sync_mode": "manual",
        "online_lookup_enabled": False,
        "acoustid_contributions_enabled": False,
        "commercial_recognition": "off",
        "browser_review_mode": "off",
        "browser_review_apply_verification": "hello",
        "plugins_allowed": "off",
        "sound_new_songs": "no",
        "tools_write_pilot_first": True,
        "tranche_pilot_auto_continue": "never",
        "duplicate_copies_carry_user_data": "carry_or_refuse",
        "duplicate_copies_sound_workshop": "leave_alone",
        # What a person decided or arranged counts while these are on.
        "reviewer_decisions_in_full_auto": True,
        "reviewer_decision_covers_in_full_auto": True,
        "duplicate_copies_carry_metadata": True,
        "plex_playlist_carry": True,
        "playlist_files_follow_changes": True,
        "artist_unify_plex_sync_all_fields": True,
    }
    assert {name: getattr(defaults, name) for name in expected} == expected
    assert not expected.keys() & SAFE_VALUES.keys()
    # The Careful profile is the bar: nothing here is less careful than it.
    careful = dict(PRESETS_BY_KEY["careful"].values)
    assert SAFE_VALUES["backup_retention_days"] >= careful.pop("backup_retention_days")
    assert {name: SAFE_VALUES[name] for name in careful} == careful


def test_recovery_home_objects_do_not_stop_start(factory):
    raw = json.dumps({"home_sections": [{"name": "figures"}, "jobs", []]})
    write(factory, raw)
    assert load(factory).home_sections == ["jobs"]
    with factory() as session:
        assert committed_screen_choices(session).theme == "system"
    change(factory, theme="light")
    assert json.loads(stored(factory))["home_sections"] == json.loads(raw)["home_sections"]


@pytest.mark.parametrize("field", ["intake_folders", "trusted_tag_folders"])
def test_recovery_adding_to_list_keeps_unread_entry(factory, tmp_path, field):
    original = [str(tmp_path / "First"), {"future": 7}]
    write(factory, json.dumps({field: original}))
    added = str(tmp_path / "Second")
    change(factory, **{field: [*getattr(load(factory), field), added]})
    change(factory, theme="dark")
    assert added in getattr(load(factory), field)
    with factory() as session:
        assert field in UserSettingsRepository(session).unread().names
        saved = session.query(AppSettingModel).filter(
            AppSettingModel.key.startswith("user-settings-unreadable")
        )
        assert any(json.loads(row.value)[field] == original for row in saved)
    if field == "trusted_tag_folders":
        assert getattr(load(factory), field) == [added]


def test_recovery_choices_stay_marked_until_changed(factory):
    from types import SimpleNamespace

    from beatneat.automation.service import AutomationService

    write(factory, "{")
    change(factory, theme="light")
    service = SimpleNamespace(session_factory=factory)
    view = AutomationService.get_settings(service)
    assert "update_check_schedule" in view["_unread_settings"]["careful"]
    assert "theme" not in view["_unread_settings"]["careful"]
    change(factory, update_check_schedule="daily")
    view = AutomationService.get_settings(service)
    assert "update_check_schedule" not in view["_unread_settings"]["careful"]
    assert "sqlite_auto_update" in view["_unread_settings"]["careful"]


@pytest.mark.parametrize("raw", ["{", '{"update_check_schedule": [], "sqlite_auto_update": 7}'])
def test_recovery_terminal_uses_same_choices(factory, tmp_path, raw):
    from beatneat.application.sqlite_updates import saved_sqlite_settings
    from beatneat.application.update_schedule import saved_update_settings

    write(factory, raw)
    database = tmp_path / "library.sqlite3"
    assert saved_update_settings(database)[0] == load(factory).update_check_schedule
    assert saved_sqlite_settings(database) == ("on_request", "notify")


def test_recovery_no_automatic_choice_after_damage(factory):
    careful = {
        "operation_runs_resume_after_restart": "manual",
        "operation_runs_resume_after_outage": "manual",
        "ai_evidence_in_research": "off",
        "lossless_conversion_enabled": False,
        "wav_processing": "tag_in_place",
        "content_mismatch_files": "leave",
        "reviewer_values_clear": "refuse",
        "album_change_track_numbers": "keep",
        "over_long_paths": "skip",
        "plex_agent_mismatch_fix": "report",
        "musicbrainz_mirror_fallback": "wait",
        "tranche_plex_outage": "fail",
        "duplicates_plex_outage": "refuse",
        "musicbrainz_mirror_requests_per_second": 1.0,
        "approved_copy_contradictions": "report_only",
        "approved_longer_copy_no_fingerprint": "hold",
        "approved_damage_handling": "skip",
        "duration_header_handling": "skip",
        "truncated_frame_handling": "skip",
        "deep_research_complete_deferred": "off",
        "fingerprint_retry_outdated_failures": "off",
        "plex_regroup_ignored_tags": "report",
        "plex_regroup_shared_containers": "refuse",
        "full_auto_representative_covers": "never",
        "operation_run_retention_days": 3650,
        "full_auto_reviewed_cover_on_held_tracks": False,
        "full_auto_reviewed_cover_store": False,
        "full_auto_reviewed_cover_retry": False,
        "reviewer_decisions_in_full_auto": True,
        "reviewer_decision_covers_in_full_auto": True,
        "full_auto_cover_only_without_candidate": False,
        "full_auto_quarantine_compilation_folder_art": False,
        "approve_values_without_research": False,
        "copy_shared_album_images": False,
        "move_folder_rest": False,
        "playlist_files_follow_changes": True,
        "duplicate_copies_carry_metadata": True,
        "credits_restore_genres": False,
        "credits_restore_id3v1_comment": False,
        "comment_frames_restore_trailer": False,
        "plugin_evidence_in_deep_research": False,
        "kodi_scan_old_folders": False,
        "kodi_refresh_covers": False,
        "plex_nightly_followup": False,
        "plex_refresh_metadata": False,
        "plex_playlist_carry": True,
        "plex_rescan_former_folders": False,
        "plex_check_resync_not_in_plex": False,
        "recovery_restore_plex_sync": False,
        "plex_merge_sync_album_splits": False,
        "plex_artist_repair_lock_titles": False,
        "plex_artist_repair_unmatch_contradicting": False,
        "plex_artist_repair_refile_tracks": False,
        "plex_artist_merge_agent_match_canonical": False,
        "plex_various_artists_after_sync": False,
        "artist_unify_plex_sync_all_fields": True,
    }
    write(factory, json.dumps({key: {} for key in careful}))
    settings = load(factory)
    assert {key: getattr(settings, key) for key in careful} == careful
    write(factory, '{"musicbrainz_enabled": true, "musicbrainz_mirror_url": {}}')
    assert not load(factory).musicbrainz_enabled
    change(factory, theme="light")
    assert not load(factory).musicbrainz_enabled
    assert json.loads(stored(factory))["musicbrainz_enabled"] is True


def _update(factory, **changes):
    from types import SimpleNamespace

    from beatneat.automation.service import AutomationService

    service = SimpleNamespace(session_factory=factory, _follow_saved_settings=lambda *_: None)
    return AutomationService.update_settings(service, changes)


def _archives(factory):
    with factory() as session:
        return [
            row.value
            for row in session.query(AppSettingModel)
            if row.key.startswith("user-settings-unreadable")
        ]


@pytest.mark.parametrize("empty", ["", None])
def test_only_an_explicit_empty_mirror_allows_public_lookups(factory, empty):
    damage = {"musicbrainz_mirror_url": {"bad": 1}}
    write(factory, json.dumps({"musicbrainz_enabled": True, **damage}))
    answer = _update(factory, musicbrainz_enabled=True)
    assert not answer["musicbrainz_enabled"] and not load(factory).musicbrainz_enabled
    assert "mirror" in " ".join(answer["warnings"]).lower()
    assert json.loads(stored(factory))["musicbrainz_mirror_url"] == damage["musicbrainz_mirror_url"]
    answer = _update(factory, musicbrainz_enabled=True, musicbrainz_mirror_url=empty)
    assert answer["musicbrainz_enabled"] and load(factory).musicbrainz_enabled
    assert load(factory).musicbrainz_mirror_url is None
    assert "_unread_settings" not in answer
    assert [json.loads(raw) for raw in _archives(factory)] == [damage]


@pytest.mark.parametrize(
    "damaged", ["{", '{"online_lookup_enabled":true,"musicbrainz_mirror_url":7}']
)
@pytest.mark.parametrize("saved_before", [False, True])
@pytest.mark.parametrize("source", ["file", "saved profile"])
def test_a_profile_never_turns_public_lookups_on(factory, tmp_path, damaged, saved_before, source):
    """No profile holds the private address. So the one that is lost must not go unnoticed."""
    from types import SimpleNamespace

    from beatneat.application.named_settings_profiles import NamedSettingsProfiles
    from beatneat.application.settings_profile import SettingsProfileService
    from beatneat.automation.service import AutomationService

    mine = UserSettings(online_lookup_enabled=True, backup_retention_days=55)
    write(factory, damaged)
    if saved_before:
        change(factory, theme="light")
    service = SimpleNamespace(
        session_factory=factory,
        _follow_saved_settings=lambda *_: None,
        _settings=lambda: load(factory),
        _recovery_limit_warnings=lambda *_: ([], None),
    )
    if source == "file":
        profile = tmp_path / "Mine.json"
        SettingsProfileService().export(mine, profile)
        preview = AutomationService.preview_settings_import(service, profile)
        changes = preview["preview"]["changes"]
        answer = AutomationService.apply_settings_import(
            service, profile, confirmation_id=preview["confirmation_id"]
        )
    else:
        NamedSettingsProfiles(factory).save("Mine", mine)
        preview = AutomationService.preview_named_settings_profile(service, "Mine")
        changes = preview["changes"]
        answer = AutomationService.load_named_settings_profile(
            service, "Mine", confirmation_id=preview["confirmation_id"]
        )
    assert "musicbrainz_enabled" not in {row["field"] for row in changes}
    for said in (preview, answer):
        assert "mirror" in " ".join(said["warnings"]).lower()
    now = load(factory)
    assert now.online_lookup_enabled and not now.musicbrainz_enabled
    assert not _update(factory, musicbrainz_enabled=True)["musicbrainz_enabled"]


def test_clearing_a_broken_mirror_alone_never_revives_the_saved_switch(factory):
    write(factory, '{"musicbrainz_enabled":true,"musicbrainz_mirror_url":7}')
    _update(factory, musicbrainz_mirror_url="")
    assert not load(factory).musicbrainz_enabled
    assert not _update(factory, musicbrainz_enabled=True)["musicbrainz_enabled"]
    assert json.loads(stored(factory))["musicbrainz_mirror_url"] == 7


def test_a_window_that_showed_a_private_mirror_cannot_turn_on_public_lookups(factory):
    write(factory, '{"musicbrainz_enabled":false,"musicbrainz_mirror_url":"http://localhost:5000"}')
    base = load(factory)
    assert base.musicbrainz_mirror_url
    write(factory, '{"musicbrainz_enabled":false,"musicbrainz_mirror_url":7}')
    with factory.begin() as session:
        repo = UserSettingsRepository(session)
        merge = repo.save_changes(base, base.model_copy(update={"musicbrainz_enabled": True}))
        assert not merge.settings.musicbrainz_enabled
    assert not load(factory).musicbrainz_enabled


@pytest.mark.parametrize("damaged", [7, []])
def test_confirming_the_careful_value_clears_only_that_warning(factory, damaged):
    write(factory, json.dumps({"write_confirmation_policy": damaged, "backup_retention_days": {}}))
    answer = _update(factory, write_confirmation_policy="always")
    assert json.loads(stored(factory))["write_confirmation_policy"] == "always"
    assert answer["_unread_settings"]["careful"] == ["backup_retention_days"]
    assert not answer["_unread_settings"]["kept_lists"]
    assert json.loads(stored(factory))["backup_retention_days"] == {}


def test_a_later_list_choice_clears_the_note_but_keeps_the_original(factory, tmp_path):
    write(factory, '{"trusted_tag_folders":[7]}')
    first = [str(tmp_path / "First")]
    change(factory, trusted_tag_folders=first)
    answer = _update(factory, trusted_tag_folders=first)
    assert "_unread_settings" not in answer
    assert [json.loads(raw) for raw in _archives(factory)] == [{"trusted_tag_folders": [7]}]


def test_one_notice_for_a_damaged_document_even_after_a_save(factory, tmp_path):
    write(factory, "{")
    with factory() as session:
        assert new_notice(UserSettingsRepository(session).unread(), tmp_path)
    change(factory, theme="light")
    with factory() as session:
        assert new_notice(UserSettingsRepository(session).unread(), tmp_path) is None
    answer = _update(factory, write_confirmation_policy="always")
    assert "write_confirmation_policy" not in answer["_unread_settings"]["careful"]
    assert "backup_retention_days" in answer["_unread_settings"]["careful"]
    assert _archives(factory) == ["{"]


def test_a_list_keeps_the_entries_this_version_knows(factory):
    write(
        factory,
        json.dumps(
            {
                "home_sections": ["jobs", "weather", "figures"],
                "intake_folders": [str(Path.cwd() / "In"), 7],
                "trusted_tag_folders": [str(Path.cwd()), 7],
            }
        ),
    )
    settings = load(factory)
    assert settings.home_sections == ["jobs", "figures"]
    assert settings.intake_folders == [str(Path.cwd() / "In")]
    # Trust in a folder's tags lets them win: all of it goes, not only the unread entry.
    assert settings.trusted_tag_folders == []
    with factory.begin() as session:
        music = str(Path.cwd() / "Music")
        session.add(ScanRootModel(path=music, normalized_path=music, recursive=True))
    with factory() as session:
        roots = library_filter(session, intake=True).scope_roots
        assert Path.cwd() / "In" in [root.path for root in roots]


def test_a_part_a_newer_version_added_to_a_connection_leaves_the_connection_on(factory):
    raw = {"media_server_kodi": [{**KODI, "wake": "auto"}], "media_server_navidrome": {"later": 1}}
    write(factory, json.dumps(raw))
    settings = load(factory)
    assert settings.media_server_kodi[0].url == KODI["url"]
    assert settings.media_server_kodi[0].enabled
    change(factory, theme="light")
    after = json.loads(stored(factory))
    assert {name: after[name] for name in raw} == raw


@pytest.mark.parametrize("text", ["", "{", "[1]", "null", '{"theme": '])
def test_an_unreadable_document_is_kept_aside_at_the_first_save(factory, text):
    write(factory, text)
    settings = load(factory)
    assert settings.write_confirmation_policy == "always"
    assert settings.theme == "system"
    assert stored(factory) == text  # reading changes nothing
    change(factory, theme="light")
    assert json.loads(stored(factory))["theme"] == "light"
    with factory() as session:
        kept = session.query(AppSettingModel).filter(
            AppSettingModel.key.startswith("user-settings-unreadable")
        )
        assert [row.value for row in kept] == [text]


def test_every_other_reader_of_the_document_goes_on_too(factory):
    write(
        factory,
        json.dumps({"theme": "aurora", "junk_genres": {"a": 1}, "intake_folders": "D:\\In"}),
    )
    with factory() as session:
        assert playback_server.load_settings(session).theme == "system"
        assert committed_screen_choices(session).theme == "system"
        assert read_rules(session).junk == tuple(UserSettings().junk_genres)
        assert library_filter(session, intake=True).scope_roots == ()
    consent = saved_consent(factory, UserSettings())
    assert consent().online_lookup_enabled is False


def test_the_start_says_once_which_setting_it_was(factory, tmp_path):
    write(factory, json.dumps({"theme": "aurora", "future_option": 1, "home_sections": ["x"]}))
    with factory() as session:
        unread = committed_screen_choices(session).unread
    assert unread is not None
    text = new_notice(unread, tmp_path)
    assert text is not None
    assert "Theme" in text and "Future option" in text and "Home sections" in text
    assert "aurora" not in text and "future_option" not in text
    assert new_notice(unread, tmp_path) is None
    # Another setting later: only the new one is named.
    write(factory, json.dumps({"theme": "aurora", "font_size": "huge"}))
    with factory() as session:
        unread = committed_screen_choices(session).unread
    text = new_notice(unread, tmp_path)
    assert text is not None and "Text size" in text and "Theme" not in text


def test_a_server_names_the_setting_in_its_log(factory, capsys):
    from beatneat import cli

    write(factory, json.dumps({"theme": "aurora", "future_option": 1}))
    service = SimpleNamespace(session_factory=factory, paths=None, operation_runs=None)
    report = cli._run_startup_recovery(service, "test")
    assert report["settings_unread"] == ["future_option", "theme"]
    assert "future_option, theme" in capsys.readouterr().err


def test_a_document_that_fits_says_nothing(factory, tmp_path):
    write(factory, UserSettings().model_dump_json())
    with factory() as session:
        assert committed_screen_choices(session).unread is None
    assert readable_settings(None).problem is None
    # The names are remembered beside the cache. A cache that can't be written tells it again.
    blocked = tmp_path / "file"
    blocked.write_text("x")
    write(factory, "{")
    with factory() as session:
        unread = committed_screen_choices(session).unread
    assert new_notice(unread, blocked) is not None
    assert new_notice(unread, blocked) is not None


def test_nested_or_huge_damage_never_raises():
    deep = '{"theme": ' + "[" * 100_000 + "]" * 100_000 + "}"
    number = '{"scan_batch_size": ' + "9" * 6_000 + "}"
    for text in (deep, number, '{"theme": NaN}', "\x00", '{"": 1, "theme": "light"}'):
        assert isinstance(readable_settings(text).settings(), UserSettings)
    assert list(UserSettings().home_sections) == list(HOME_SECTION_LABELS)


def test_the_window_shows_the_notice_of_a_start(monkeypatch, tmp_path):
    from beatneat.ui import app

    unread = readable_settings('{"theme": "aurora"}').problem
    show = Mock()
    app._say_unread_settings(unread, tmp_path, show)
    (_title, message), options = show.call_args
    assert "Theme" in message and options == {"warning": True}
    app._say_unread_settings(unread, tmp_path, show)
    app._say_unread_settings(None, tmp_path, show)
    assert show.call_count == 1
