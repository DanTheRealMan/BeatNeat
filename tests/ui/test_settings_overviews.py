"""Read-only routes through Settings, with no real library, providers or jobs."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QToolButton

from beatneat.application.home_status import ScheduledCheck
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_choice_verification_and_filing_are_separate() -> None:
    from beatneat.ui.settings_overviews.albums import rows

    settings = UserSettings()
    before = {r.field: r.text for r in rows(settings)}
    after = {
        r.field: r.text
        for r in rows(
            settings.model_copy(
                update={
                    "original_album_policy": "earliest_release",
                    "album_choice_va_original_later_album": "keep_va_original",
                    "full_auto_verify_va_originals": False,
                    "plex_check_va_originals_correct": False,
                }
            )
        )
    }
    assert "artist album" in before["original_album_policy"]
    assert "edition" in after["original_album_policy"]
    assert "Various Artists" in after["album_choice_va_original_later_album"]
    assert "exact" in after["full_auto_verify_va_originals"]
    assert "Review" in after["plex_check_va_originals_correct"]
    assert "Review" in before["full_auto_hold_compilation_albums"]
    assert (
        before["plex_various_artists_tag_authority"] == after["plex_various_artists_tag_authority"]
    )


def test_split_triggers_and_scan_gate() -> None:
    from beatneat.ui.settings_overviews.splits import rows

    s = UserSettings(
        plex_enabled=True,
        plex_merge_sync_album_splits=False,
        plex_merge_split_albums_after_writes="ask",
        plex_regroup_after_write="off",
        plex_post_scan_sweep="automatic",
        plex_sync_mode="manual",
    )
    view = {r.field: r.text for r in rows(s)}
    assert "report" in view["plex_merge_sync_album_splits"]
    assert "ask" in view["plex_merge_split_albums_after_writes"]
    assert "off" in view["plex_regroup_after_write"]
    assert "report" in view["plex_post_scan_sweep"]
    assert "folder" in view["plex_regroup_scope"]
    assert "edition" in " ".join(view.values())
    auto = {r.field: r.text for r in rows(s.model_copy(update={"plex_sync_mode": "automatic"}))}
    assert "repair" in auto["plex_post_scan_sweep"]
    assert "off" in auto["plex_regroup_after_write"]


def test_renames_and_removals_keep_separate_targets() -> None:
    from beatneat.ui.settings_overviews.listening import rows

    s = UserSettings(
        playlist_files_follow_changes=False,
        plex_enabled=True,
        plex_playlist_carry=True,
        plex_rename_user_data_carry="off",
        duplicate_copies_playlist_target="lossy",
        duplicate_copies_user_data_play_counts="highest",
    )
    view = {r.field: r.text for r in rows(s)}
    assert "unchanged" in view["playlist_files_follow_changes"]
    assert "transfer" in view["plex_playlist_carry"]
    assert "Plex" in view["plex_rename_user_data_carry"]
    assert "lossy" in view["duplicate_copies_playlist_target"]
    assert "higher" in view["duplicate_copies_user_data_play_counts"]
    disabled = {
        r.field: r.text
        for r in rows(s.model_copy(update={"duplicate_copies_carry_user_data": "off"}))
    }
    assert "off" in disabled["duplicate_copies_carry_user_data"]
    assert (
        disabled["duplicate_copies_user_data_play_counts"]
        != view["duplicate_copies_user_data_play_counts"]
    )


def test_privacy_has_no_free_text_or_credentials_and_respects_parent_permissions() -> None:
    from beatneat.ui.settings_overviews.privacy import rows

    s = UserSettings().model_copy(
        update={
            "automation_token_file": "never-display-this",
            "github_credential_ref": "never-display-this",
            "assistant_endpoint_url": "never-display-this",
            "assistant_model": "never-display-this",
            "assistant_provider": "openai_compatible",
            "assistant_send_full_folder_paths": True,
            "assistant_privacy": "tags",
            "browser_review_mode": "view_only",
            "browser_review_apply_enabled": True,
            "browser_review_job_controls": True,
            "commercial_recognition": "on",
            "online_lookup_enabled": False,
        }
    )
    view = {r.field: r.text for r in rows(s)}
    assert "never-display" not in str(view)
    assert "off" in view["commercial_recognition"]
    assert "off" in view["assistant_send_full_folder_paths"]
    assert "off" in view["browser_review_apply_enabled"]
    assert "off" in view["browser_review_job_controls"]
    on = {
        r.field: r.text
        for r in rows(
            s.model_copy(
                update={
                    "browser_review_mode": "decisions",
                    "assistant_privacy": "tags_and_paths",
                    "online_lookup_enabled": True,
                    "browser_review_apply_verification": "disabled",
                }
            )
        )
    }
    assert "off" in on["browser_review_apply_enabled"]
    assert "on" in on["browser_review_job_controls"]
    assert "approval" in on["commercial_recognition"]
    assert "on" in on["assistant_send_full_folder_paths"]
    assert "never-display" not in str(on)


def test_player_privacy_permissions_follow_enabled_connections_only() -> None:
    from beatneat.ui.settings_overviews.privacy import rows

    def view(enabled: bool, mode: str) -> dict[str, str]:
        device = {"enabled": enabled, "url": "http://127.0.0.1:43210"}
        settings = UserSettings(
            media_server_jriver={"enabled": enabled, "url": "http://127.0.0.1:52199"},
            media_server_kodi=[device],
            jriver_update_mode=mode,
            kodi_update_mode=mode,
        )
        return {r.field: r.text for r in rows(settings)}

    disabled = view(False, "with_apply")
    manual = view(True, "on_request")
    automatic = view(True, "with_apply")
    assert "43210" not in str(automatic)
    for player in ("jriver", "kodi"):
        connection = "media_server_" + player
        updates = player + "_update_mode"
        assert "paths" in automatic[connection] and "ratings" in automatic[connection]
        assert "off" in disabled[connection] and "on" in manual[connection]
        assert "off" in disabled[updates] and "off" in manual[updates]
        assert "on" in automatic[updates]


def test_interruption_paths_show_waits_and_manual_steps() -> None:
    from beatneat.ui.settings_overviews.pause import rows

    s = UserSettings(
        server_job_on_window_close="pause",
        source_outage_wait_seconds=0,
        operation_runs_resume_after_outage="manual",
        deep_research_outage_wait_seconds=91,
        deep_research_complete_deferred="off",
    )
    view = {r.field: r.text for r in rows(s)}
    assert "Continue" in view["server_job_on_window_close"]
    assert "0 s" in view["source_outage_wait_seconds"]
    assert "Continue" in view["operation_runs_resume_after_outage"]
    assert "automatically" in view["operation_runs_resume_after_restart"]
    assert "91 s" in view["deep_research_outage_wait_seconds"]
    assert "later" in view["deep_research_complete_deferred"]
    assert "600" not in view["deep_research_completion_wait_seconds"]
    assert "automatically" in view["tranche_plex_outage"]
    assert "file" in view["research_repeat_failure_backoff"]


@pytest.mark.parametrize("player", ["jriver", "kodi"])
def test_schedule_reads_player_clocks_and_handled_slots(tmp_path: Path, player: str) -> None:
    from beatneat.application.home_status import _scheduled
    from beatneat.application.manifest_schedule import ManifestCheckStateStore
    from beatneat.automation.jriver_operations import RETRY_STATE_FILE
    from beatneat.ui.settings_overviews.schedule import rows

    now = datetime(2030, 1, 7, 2, 20).astimezone()
    device = {"enabled": True, "url": "http://127.0.0.1:43210"}
    s = UserSettings(**{"media_server_" + player: [device] if player == "kodi" else device})

    def starts(settings: UserSettings) -> dict[str, ScheduledCheck]:
        return {c.destination: c for c in _scheduled(settings, tmp_path, now, None)}

    assert "player_retry" not in starts(UserSettings())
    assert starts(s)["player_retry"].at == now
    ManifestCheckStateStore(tmp_path / RETRY_STATE_FILE).record(last_handled=now.replace(minute=17))
    jobs = starts(s)
    assert jobs["player_retry"].at == now.replace(hour=3, minute=17)
    assert jobs["player_history"].at == now.replace(hour=3, minute=0)
    view = {r.field: r.text for r in rows(s, tuple(jobs.values()))}
    assert "Daily" in view["media_server_history_copy"]
    assert "Hourly" in view["jriver_update_mode"] and "server" in view["jriver_update_mode"]
    assert "Kodi" in view["kodi_update_mode"]
    weekly = s.model_copy(update={"media_server_history_copy": "weekly"})
    assert starts(weekly)["player_history"].at.weekday() == 6
    off = starts(s.model_copy(update={"media_server_history_copy": "off"}))
    assert "player_history" not in off and "player_retry" in off


def test_schedule_distinguishes_background_checks_from_clock_times() -> None:
    from beatneat.ui.settings_overviews.schedule import rows

    checks = rows(UserSettings(), ())
    view = {r.field: r.text for r in checks}
    assert "5 min" in view["plex_post_scan_sweep"]
    assert "2 min" in view["sound_new_songs"]
    assert "hour" in view["plex_plays_read_all_again"]
    assert "off" in view["plex_nightly_followup"]
    assert "Navidrome" in view["media_server_navidrome"]
    assert "idle" in view["library_checkup"]
    assert "30 seconds" in view["operation_runs_resume_after_outage"]
    assert "server" in view["update_check_schedule"]
    assert any("playlist tags" in r.text for r in checks)
    assert any("statistics" in r.text for r in checks)


def test_schedule_uses_home_times_and_distinguishes_possible_overlaps() -> None:
    from beatneat.ui.settings_overviews.schedule import rows

    start = datetime(2030, 1, 7, 23).astimezone()
    checks = (
        ScheduledCheck("unused", start, "overnight_measure", runs_on="writer"),
        ScheduledCheck("unused", start + timedelta(hours=2), "manifest"),
        ScheduledCheck("unused", start + timedelta(hours=4), "intake_settings"),
        ScheduledCheck("unused", start + timedelta(hours=6), "updates", runs_on="this_computer"),
        ScheduledCheck(
            "unused", start + timedelta(hours=6), "sqlite_update", runs_on="this_computer"
        ),
    )
    s = UserSettings(
        overnight_measure="nightly", overnight_measure_start="23:00", overnight_measure_end="03:00"
    )
    view = {r.field: r.text for r in rows(s, checks)}
    assert "overnight" in view["library_manifest_check_schedule"]
    assert "server" in view["library_manifest_check_schedule"]
    assert "overnight" not in view["intake_check_schedule"]
    assert "SQLite" in view["update_check_schedule"]
    assert "Same start as BeatNeat" in view["update_check_schedule"]
    assert "overnight_measure_end" in view
    assert "library_manifest_check_time" in view
    assert "intake_check_time" in view
    assert "accuracy_report_time" in view
    assert "desktop" in view["update_check_schedule"]
    assert "desktop or server" in view["overnight_measure"]
    assert "unused" not in str(view)
    assert "unavailable" in " ".join(r.text for r in rows(s, None))


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_six_translated_overviews_use_only_real_setting_links(language: str) -> None:
    from beatneat.messages import Message
    from beatneat.ui import messages_settings_overviews as msg
    from beatneat.ui.settings_overviews import OVERVIEWS

    with using_catalog(load_catalog(language)):
        assert len(OVERVIEWS) == 6
        for overview in OVERVIEWS:
            for row in overview.rows(UserSettings()):
                if row.field:
                    assert row.field in SETTINGS_BY_FIELD
        if language != "en":
            catalog = load_catalog(language)
            for message in vars(msg).values():
                if isinstance(message, Message):
                    assert (
                        catalog.translations.pgettext(message.context, message.text) != message.text
                    ), message.context


def test_offline_schedule_has_timing_links_even_without_a_successful_read() -> None:
    from beatneat.ui.settings_overviews.schedule import rows

    unavailable = {row.field: row.text for row in rows(UserSettings(), None)}
    assert "unavailable" in unavailable[""]
    assert "library_manifest_check_schedule" in unavailable
    assert "library_checkup_deep_schedule" in unavailable
    assert all("no next time" not in line for line in unavailable.values())


def test_schedule_opens_before_the_rest_of_automation_is_built(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "saved.sqlite3")),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    panel = next(p for p in workspace._overviews if p.toggle.objectName() == "overviewSchedule")
    workspace.search_box.setText(panel.spec.title())
    workspace.search_box.returnPressed.emit()
    group = workspace._groups[workspace.group_stack.currentIndex()]
    assert panel.toggle.isChecked() and panel.isVisible() and not group.attached
    # Finishing the editors must not reopen the panel or steal focus.
    panel.toggle.click()
    workspace.search_box.setFocus()
    qtbot.waitUntil(lambda: group.attached, timeout=15000)
    assert not panel.toggle.isChecked() and not workspace.pending_changes
    assert window.focusWidget() is workspace.search_box


def test_deferred_privacy_links_and_saved_settings(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "saved.sqlite3")),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace.search_box.setText("Privacy and access")
    workspace.search_box.returnPressed.emit()
    toggle = workspace.findChild(QToolButton, "overviewPrivacy")
    assert toggle is not None
    qtbot.waitUntil(toggle.isChecked, timeout=10000)
    link = workspace.findChild(QPushButton, "overviewOpen_browser_review_apply_enabled")
    assert link is not None and "off" in link.accessibleName()
    workspace.show_overview_settings(
        UserSettings(browser_review_mode="decisions", browser_review_apply_enabled=True)
    )
    assert any(
        "on" in item.accessibleName() and item.isVisible()
        for item in workspace.findChildren(QPushButton, link.objectName())
    )
    grants = next(
        item
        for item in workspace.findChildren(QPushButton, "overviewOpen_pluginsInstalledList")
        if item.isVisible()
    )
    grants.click()
    qtbot.waitUntil(lambda: workspace.current_group() == "plugins", timeout=5000)
    qtbot.waitUntil(
        lambda: (
            workspace.find_control("pluginsInstalledList", build=False) is not None
            and workspace.find_control("pluginsInstalledList", build=False).isVisible()
        ),
        timeout=10000,
    )


def test_search_opens_saved_summary_and_link_reveals_real_advanced_field(
    qtbot: Any, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "library.sqlite3")))
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace.search_box.setText("Various Artists decisions")
    workspace.search_box.returnPressed.emit()
    toggle = workspace.findChild(QToolButton, "overviewAlbums")
    assert toggle is not None and toggle.isChecked() and toggle.isVisible()
    link = workspace.findChild(QPushButton, "overviewOpen_plex_check_va_originals_correct")
    assert link is not None and link.isVisible() and link.accessibleName()
    assert min(link.width(), link.height()) >= 24
    link.click()
    target = workspace.find_control(SETTINGS_BY_FIELD["plex_check_va_originals_correct"].control)
    assert target is not None and target.isVisible() and workspace.current_group() == "plex"
    window.settings_change_tracker.refresh()
    assert not workspace.pending_changes
    workspace.open_group("automation")
    schedule = workspace.findChild(QToolButton, "overviewSchedule")
    assert schedule is not None
    schedule.click()
    qtbot.waitUntil(
        lambda: any(
            "desktop" in label.text()
            for label in workspace.findChildren(QLabel)
            if label.isVisible() and label.objectName() == "overviewLine"
        ),
        timeout=5000,
    )
    window.settings_change_tracker.refresh()
    assert not workspace.pending_changes
