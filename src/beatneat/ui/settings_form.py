"""The Settings form: the controls loaded from the settings, read back, checked and saved.

``SettingsForm`` fills every control of ``SettingsControls`` from a ``UserSettings``
(``_set_settings_controls``), reads them back into one (``settings_from_controls``, also what the
save bar's change tracker compares), and saves: validation with the refused field revealed,
the confirmations a save needs, then ``persist_and_activate_settings``, which stores the
settings and applies them to the open window (display scale, theme, services, the Review queue
when a row setting changed). It also runs the profile card (change, reset, export and import a
settings profile), Discard and Always show advanced.

A save is refused in Safe Mode and while the window is read-only; nothing here writes a media
file.

0.8.64: every save applies only the settings this window changed since it last read or saved
them (``window._settings_base``), onto the document committed now, read in the save's own write
transaction (``UserSettingsRepository.save_changes``). A setting saved elsewhere meanwhile (the
automation server, the browser, an agent) is kept and shown; when the user changed it too, the
user's value wins and the Save bar says so. After this window takes over writing,
``refresh_from_database`` shows the settings committed while it was read-only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QTableView,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application import rule_conflicts
from beatneat.application.intake_inbox import intake_scope_warning
from beatneat.application.settings_conversions import conversion_line, setting_label
from beatneat.application.settings_presets import apply_preset, write_safety_changes
from beatneat.application.settings_profile import (
    LASTFM_DESKTOP_CONFIRMATION,
    NewerSettingsProfileError,
    SettingsProfileError,
    SettingsProfileService,
    turns_public_lookups_on,
)
from beatneat.config import UserSettings, browser_apply_requires_risk_confirmation
from beatneat.db import sqlite_library
from beatneat.db.recognition_repository import RecognitionRepository
from beatneat.db.repositories import RootRepository
from beatneat.db.settings_repository import (
    PlexVerificationRepository,
    SettingsMerge,
    UserSettingsRepository,
    apply_changed_process_settings,
    merge_settings,
    plex_configuration_digest,
)
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.naming import NamingError, validate_naming_template
from beatneat.logging import configure_logging, diagnostic_event
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import waits_for
from beatneat.ui.appearance import apply_window_appearance
from beatneat.ui.charts import TABLE_ROW_HEIGHT_PROPERTY
from beatneat.ui.curation_rule_0790_settings import PREFERRED_SPELLINGS_FIELD
from beatneat.ui.messages_pages import PROFILE_EXPORT_SIZE, PROFILE_MIRROR
from beatneat.ui.messages_settings import NEWER_PROFILE, SAVED_NOW
from beatneat.ui.motion import apply_reduced_motion
from beatneat.ui.naming_errors import naming_error_text
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.notices import show_notice
from beatneat.ui.recognition_settings import (
    confirm_recognition_settings,
    recognition_consent_values,
)
from beatneat.ui.review_items import (
    REVIEW_QUEUE_SETTINGS,
    REVIEW_ROW_SETTINGS,
)
from beatneat.ui.settings_tracking import SettingsInputError, problem_text, setting_topic
from beatneat.ui.settings_workspace import clear_invalid, mark_invalid, read_only_status
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.theme import table_row_height
from beatneat.ui.update_checks import schedule_text
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_text import safe_status_error

if TYPE_CHECKING:
    pass


def _refused_fields(refusal: SettingsInputError) -> set[str]:
    """The settings a refusal names: its field, or each field the model refused."""

    if refusal.field:
        return {refusal.field}
    if isinstance(refusal.error, ValidationError):
        return {
            location[0]
            for error in refusal.error.errors(include_input=False, include_url=False)
            if (location := error.get("loc") or ()) and isinstance(location[0], str)
        }
    return set()


def _differing(first: UserSettings, second: UserSettings) -> set[str]:
    return {
        field
        for field in UserSettings.model_fields
        if getattr(first, field) != getattr(second, field)
    }


def _settings_problems(exc: ValueError, *, field: str | None) -> list[tuple[str | None, str]]:
    """Each refused setting and why, never the refused value (0.7.74)."""

    if isinstance(exc, ValidationError):
        problems: list[tuple[str | None, str]] = []
        for error in exc.errors(include_input=False, include_url=False):
            location = error.get("loc") or ()
            name = location[0] if location and isinstance(location[0], str) else None
            message = str(error.get("msg", "")).removeprefix("Value error, ").strip()
            problems.append((name, message or "The value is invalid."))
        return problems
    if field == "naming_template" and isinstance(exc, NamingError):
        return [(field, naming_error_text(str(exc)))]
    return [(field, str(exc))]


def set_row_height(table: QTableView, row_height: int) -> None:
    """Give every shown row of ``table`` the height ``row_height`` (0.8.36, part RB).

    Each row was resized from Python (``resizeSection`` per row), after the minimum section size
    had been raised first; Qt then resized every row under the new minimum one at a time, each
    resize placing every row after it again: 20.6 s for a larger Text size and 15.5 s for a
    larger Row height at 300,000 tracks (200,172 Review rows), growing with the square of the
    rows. The default section size resizes every row still at the old default in one pass, so
    it goes first when the height grows (no row is then under the new minimum) and after the
    minimum when it shrinks (the default never goes under the minimum). A row sized on its own
    (a table that fits its rows to their text) keeps its size under the default, so a table
    whose rows do not add up to the height afterwards has each row resized as before."""

    header = table.verticalHeader()
    if row_height < header.minimumSectionSize():
        header.setMinimumSectionSize(row_height)
        header.setDefaultSectionSize(row_height)
    else:
        header.setDefaultSectionSize(row_height)
        header.setMinimumSectionSize(row_height)
    shown = header.count() - header.hiddenSectionCount()
    if header.length() == shown * row_height:
        return
    for row in range(header.count()):
        if not header.isSectionHidden(row):
            header.resizeSection(row, row_height)


class SettingsForm(WindowController):
    """Loads, reads back, validates and saves the Settings controls."""

    @Slot()
    def _export_settings_profile(self) -> None:
        controls = self._window.settings_controls
        selected, _filter = QFileDialog.getSaveFileName(
            self._window,
            "Export portable settings profile",
            "beatneat-settings-profile.json",
            "JSON settings profile (*.json)",
        )
        if not selected:
            return
        target = Path(selected)
        try:
            receipt = SettingsProfileService().export(
                self._window._user_settings,
                target,
                replace_existing=target.exists(),
            )
        except (OSError, SettingsProfileError):
            controls.settings_profile_status.setText(
                "Profile export failed safely · choose a writable direct .json destination"
            )
            return
        controls.settings_profile_status.setText(
            PROFILE_EXPORT_SIZE(count=receipt.setting_count, size=storage_size(receipt.byte_count))
        )

    @Slot()
    def _import_settings_profile(self) -> None:
        controls = self._window.settings_controls
        if self._window._safe_mode:
            controls.settings_profile_status.setText("Profile imports are disabled in Safe Mode.")
            return
        if self._window._has_active_job(ignore_identification=True):
            job = self._window._blocking_job_key(ignore_identification=True)
            controls.settings_profile_status.setText(waits_for(job or "the active job"))
            return
        selected, _filter = QFileDialog.getOpenFileName(
            self._window,
            "Select portable settings profile",
            "",
            "JSON settings profile (*.json)",
        )
        if not selected:
            return
        draft = self._settings_for_profile_change()
        if draft is None:
            return
        try:
            preview = SettingsProfileService().preview_import(
                Path(selected),
                draft,
                mirror_unread=self._window.settings_workspace.mirror_unread,
            )
        except NewerSettingsProfileError:
            controls.settings_profile_status.setText(NEWER_PROFILE())
            return
        except (OSError, SettingsProfileError):
            controls.settings_profile_status.setText(
                "Profile import refused · the file is invalid, indirect, or incompatible"
            )
            return
        # 0.8.59: a choice the profile holds that this version no longer offers is imported as
        # its nearest choice, and said so.
        converted = " ".join(
            f"{setting_label(value.field)}: {conversion_line(value)}"
            for value in preview.conversions
        )
        warning = " ".join(preview.warnings)
        if not preview.changes:
            summary = (
                f"Profile checked · {warning} Other portable preferences already match."
                if warning
                else "Profile checked · portable preferences already match current settings"
            )
            controls.settings_profile_status.setText(
                summary + (f" · {converted}" if converted else "")
            )
            return
        # 0.7.95: a profile that leaves rules without a winner is not imported
        # (rule_conflict_updates = refuse_unresolvable), as Save refuses it.
        conflict_check = rule_conflicts.check_update(self._window._user_settings, preview.settings)
        if conflict_check.refused:
            reasons = " ".join(conflict.resolution for conflict in conflict_check.refused)
            controls.settings_profile_status.setText(
                "Profile not imported · rules without a winner: " + reasons
            )
            return
        self._set_settings_controls(preview.settings)
        self._window.settings_change_tracker.refresh()
        controls.settings_profile_status.setText(warning)
        self.set_settings_save_status(
            "Profile ready to review",
            tone="neutral",
            detail="Select Save to apply the listed changes."
            + (f" {warning}" if warning else "")
            + (f" {converted}" if converted else ""),
        )

    def _set_settings_controls(self, settings: UserSettings) -> None:
        """Reflect one validated settings object across the complete Settings workspace."""

        controls = self._window.settings_controls
        controls.default_library_location_setting.setText(settings.default_library_location or "")
        controls.library_scan_defaults.set_values(settings)
        controls.library_coverage_settings.set_values(settings)
        controls.library_statistics_settings.set_values(settings)
        controls.cover_facts_settings.set_values(settings)
        controls.parallel_work_settings.set_values(settings)
        controls.decode_verify_settings.set_values(settings)
        controls.loudness_settings.set_values(settings)
        controls.sound_settings.set_values(settings)
        controls.audio_trim_settings.set_values(settings)
        controls.fingerprint_executable_setting.setText(settings.fingerprint_executable)
        controls.lossless_conversion_settings.set_values(settings)
        controls.mood_settings.set_values(settings)
        controls.overnight_measure_settings.set_values(settings)
        controls.duplicate_copies_settings.set_values(settings)
        controls.duplicate_quality_settings.set_values(settings)
        # 0.7.82 part B: tool-planned batches and the Plex check.
        controls.planned_batch_settings.set_values(settings)
        controls.plex_check_settings.set_values(settings)
        controls.automation_access_settings.set_values(settings)
        controls.browser_review_settings.set_values(settings)
        # 0.8.62: Settings > Plugins.
        controls.plugin_settings.set_values(settings)
        # 0.7.78: the research lane and the operation runs.
        controls.operation_run_settings.set_values(settings)
        controls.tranche_settings.set_values(settings)
        controls.throughput_settings.set_values(settings)
        controls.group_processing_settings.set_values(settings)
        controls.part_b_0797_settings.set_values(settings)
        controls.part_b_0798_settings.set_values(settings)
        # 0.8.37 (part LA).
        controls.v0837la_settings.set_values(settings)
        # 0.8.37 (part QX).
        controls.integrity_settings.set_values(settings)
        controls.tool_defaults.set_values(settings)
        controls.v0799_settings.set_values(settings)
        controls.identification_fix_settings.set_values(settings)
        controls.v0800_settings.set_values(settings)
        controls.v0801_settings.set_values(settings)
        controls.v08xc_settings.set_values(settings)
        controls.v08xy_settings.set_values(settings)
        controls.plex_read_retry_settings.set_values(settings)
        controls.plex_batch_sync_settings.set_values(settings)
        controls.plex_poster_recheck_settings.set_values(settings)
        controls.plex_split_merge_settings.set_values(settings)
        controls.plex_artist_repair_settings.set_values(settings)
        controls.tag_history_settings.set_values(settings)
        controls.tag_editor_settings.set_values(settings)
        controls.batch_preview_settings.set_values(settings)
        controls.write_safety_settings.set_values(settings)
        controls.reviewer_values_settings.set_values(settings)
        controls.path_limit_settings.set_values(settings)
        controls.album_choice_settings.set_values(settings)
        # 0.7.77: the release rules.
        controls.release_rule_settings.set_values(settings)
        # 0.7.79 (part A): the accuracy engine.
        controls.accuracy_engine_settings.set_values(settings)
        # 0.7.79 part B: the Discogs release proof and the credit model.
        controls.accuracy_evidence_settings.set_values(settings)
        controls.curation_rule_settings.set_values(settings)
        controls.curation_rule_0790_settings.set_values(settings)
        controls.curation_rule_0791_settings.set_values(settings)
        controls.curation_rule_0794_settings.set_values(settings)
        # 0.7.95.
        controls.curation_rule_0795_settings.set_values(settings)
        controls.rule_conflict_settings.set_values(settings)
        controls.show_rule_conflicts(settings)
        # 0.7.96 part A.
        controls.curation_rule_0796a_settings.set_values(settings)
        controls.contradiction_audit_0796a_settings.set_values(settings)
        controls.sqlite_settings.set_values(settings)
        # 0.7.97 part A.
        controls.write_path_0797a_settings.set_values(settings)
        controls.part_a_0798_settings.set_values(settings)
        # 0.7.96 part B.
        controls.non_music_content_settings.set_values(settings)
        controls.short_clip_fingerprint_settings.set_values(settings)
        controls.representative_cover_keyword_settings.set_values(settings)
        controls.plex_regroup_settings.set_values(settings)
        controls.full_auto_quality_settings.set_values(settings)
        controls.rereview_settings.set_values(settings)
        controls.fingerprint_identity_settings.set_values(settings)
        controls.reviewer_decision_settings.set_values(settings)
        controls.full_auto_cover_settings.set_values(settings)
        controls.artwork_singles_settings.set_values(settings)
        controls.candidate_artwork_settings.set_values(settings)
        controls.fingerprint_run_settings.set_values(settings)
        controls.discogs_single_search_settings.set_values(settings)
        controls.store_graphic_settings.set_values(settings)
        controls.full_auto_settle_settings.set_values(settings)
        controls.artwork_edition_settings.set_values(settings)
        controls.representative_cover_settings.set_values(settings)
        controls.albums_settings.set_values(settings)
        controls.missing_albums_settings.set_values(settings)
        controls.genre_settings.set_values(settings)
        controls.field_policy_settings.set_values(settings)
        controls.update_check_settings.set_values(settings)
        controls.notification_settings.set_values(settings)
        controls.home_settings.set_values(settings)
        controls.responsiveness_settings.set_values(settings)
        controls.review_evidence_settings.set_values(settings)
        controls.review_reread_settings.set_values(settings)
        controls.database_compression_settings.set_values(settings)
        controls.assistant_settings.set_values(settings)
        controls.ai_evidence_settings.set_values(settings)
        controls.fingerprint_preferences_settings.set_values(settings)
        controls.set_full_auto_settings(settings)
        controls.album_selection_settings.set_values(settings)
        controls.media_server_settings.set_values(settings)
        controls.plex_enabled_setting.setChecked(settings.plex_enabled)
        controls.plex_policy_settings.set_values(settings)
        controls.plex_server_url_setting.setText(settings.plex_server_url)
        controls.plex_credential_setting.setText(settings.plex_credential_ref or "")
        controls.plex_library_setting.clear()
        if settings.plex_library_key:
            controls.plex_library_setting.addItem(
                f"Saved music library ({settings.plex_library_key})",
                settings.plex_library_key,
            )
        else:
            controls.plex_library_setting.addItem("Test connection to discover", None)
        controls.plex_windows_root_setting.setText(settings.plex_windows_root or "")
        controls.plex_server_root_setting.setText(settings.plex_server_root or "")
        controls.online_lookup_setting.setChecked(settings.online_lookup_enabled)
        controls.acoustid_enabled_setting.setChecked(settings.acoustid_enabled)
        controls.acoustid_credential_setting.setText(settings.acoustid_credential_ref or "")
        controls.musicbrainz_enabled_setting.setChecked(settings.musicbrainz_enabled)
        controls.wikidata_release_corroboration_setting.setChecked(
            settings.wikidata_release_corroboration_enabled
        )
        controls.discogs_research_enabled_setting.setChecked(settings.discogs_search_enabled)
        controls.discogs_research_credential_setting.setText(settings.discogs_credential_ref or "")
        controls.provider_rate_settings.set_values(settings)
        controls.research_completion_settings.set_values(settings)
        controls.hard_track_settings.set_values(settings)
        controls.cache_retention_settings.set_values(settings)
        controls.cache_space_settings.set_values(settings)
        controls.artist_naming_settings.set_values(settings)
        controls.path_naming_settings.set_values(settings)
        controls.artwork_write_settings.set_values(settings)
        controls.artwork_source_settings.set_values(settings)
        for key, enabled, reference in (
            ("fanarttv", settings.fanarttv_enabled, settings.fanarttv_credential_ref),
            ("theaudiodb", settings.theaudiodb_enabled, settings.theaudiodb_credential_ref),
            ("lastfm", settings.lastfm_enabled, settings.lastfm_credential_ref),
            ("brave", settings.brave_image_search_enabled, settings.brave_search_credential_ref),
        ):
            getattr(self._window.settings_controls, f"{key}_artwork_enabled_setting").setChecked(
                enabled
            )
            getattr(self._window.settings_controls, f"{key}_artwork_credential_setting").setText(
                reference or ""
            )
        controls.file_write_policy_settings.set_values(settings)
        controls.local_removal_destination_setting.setCurrentIndex(
            controls.local_removal_destination_setting.findData(settings.local_removal_destination)
        )
        controls.backup_directory_setting.setText(settings.backup_directory or "")
        response = controls.full_auto_recovery_response_setting
        response.setCurrentIndex(response.findData(settings.full_auto_recovery_response))
        controls.secondary_recovery_directory_setting.setText(
            settings.secondary_recovery_directory or ""
        )
        controls.backup_retention_setting.setValue(settings.backup_retention_days)
        controls.recovery_limit_mode_setting.setCurrentIndex(
            controls.recovery_limit_mode_setting.findData(settings.recovery_limit_mode)
        )
        controls.recovery_max_file_count_setting.setValue(settings.recovery_max_file_count)
        controls.recovery_min_free_percent_setting.setValue(settings.recovery_min_free_percent)
        controls.recovery_limit_settings.set_values(settings)
        controls.recovery_usage_settings.set_values(settings)
        self._window.backup_controls._update_recovery_limit_controls()
        controls.theme_setting.setCurrentIndex(controls.theme_setting.findData(settings.theme))
        controls.application_appearance_settings.set_values(settings)
        controls.diagnostics_preferences_settings.set_values(settings)
        # 0.8.11: the profile card and Always show advanced.
        self._window.settings_workspace.set_profile(settings.settings_starting_profile)
        self._window.settings_workspace.set_show_advanced(settings.settings_show_advanced)
        self._window.settings_change_tracker.schedule()

    def discard_settings_changes(self) -> None:
        """The save bar's Discard: every control shows the saved settings again."""

        self._clear_invalid_settings()
        self._window.named_profiles.discard()
        panel = self._window.settings_workspace.inbox_panel
        if panel is not None:
            panel.discard()
        self._window.settings_workspace.confirmed_choices.clear()
        self._set_settings_controls(self._window._user_settings)
        if panel is not None:
            panel.reload()
        self._window.settings_change_tracker.refresh()
        self.set_settings_save_status(
            "Changes discarded", tone="neutral", detail="Every setting shows its saved value."
        )

    def _settings_for_profile_change(self) -> UserSettings | None:
        """The settings the controls show, or ``None`` (and why, in the save bar's status)."""

        try:
            return self.settings_from_controls()
        except SettingsInputError as refusal:
            self._refuse_settings_save(refusal.error, field=refusal.field)
            self.set_settings_save_status(
                "Fix the highlighted value first", tone="danger", detail=problem_text(refusal)
            )
            self._window.settings_workspace.set_profile(
                self._window._user_settings.settings_starting_profile
            )
            return None

    def compare_paid_services(self) -> None:
        from beatneat.ui.paid_budgets import compare_budgets

        current = self._settings_for_profile_change()
        if current is None:
            return
        compare_budgets(
            self._window,
            self._window._session_factory,
            current,
            lambda: self._window._open_documented_setting(
                "providers", "commercialRecognitionSpendingLimit"
            ),
        )

    def preview_batches(self) -> None:
        from beatneat.ui.batch_preview import preview_batches

        current = self._settings_for_profile_change()
        if current is not None:
            window = self._window
            decode = window.shell._decode_page
            preview_batches(
                window,
                window._session_factory,
                current,
                window.library_actions_controller.inventory_selection_count(),
                decode.last_batch if decode is not None else None,
            )

    def compare_workloads(self) -> None:
        from beatneat.ui.parallel_work_settings import compare_workloads

        current = self._settings_for_profile_change()
        if current is None:
            return

        def stage(limits: dict[str, int]) -> None:
            if self._settings_for_profile_change() != current:
                return
            updated = current.model_copy(update=limits)
            controls = self._window.settings_controls
            controls.parallel_work_settings.set_values(updated)
            controls.decode_verify_settings.set_values(updated)
            controls.lossless_conversion_settings.set_values(updated)
            controls.duplicate_quality_settings.set_values(updated)
            self._window.settings_change_tracker.refresh()

        compare_workloads(self._window, current, stage)

    def change_settings_profile(self, key: str) -> None:
        """Change profile: its values become unsaved changes (the save bar lists them)."""

        current = self._settings_for_profile_change()
        if current is None:
            return
        self._window.named_profiles.use_starting_profile()
        updated, held = self._keep_lookups_private(current, apply_preset(current, key))
        self._set_settings_controls(updated)
        self._window.settings_change_tracker.refresh()
        if held:
            self.set_settings_save_status(PROFILE_MIRROR(), tone="neutral")

    def _keep_lookups_private(
        self, current: UserSettings, updated: UserSettings
    ) -> tuple[UserSettings, bool]:
        """0.9.12: while the saved mirror address can't be read, neither a profile nor Reset
        turns MusicBrainz on. Only the switch itself chooses the public service."""

        if not (
            self._window.settings_workspace.mirror_unread
            and turns_public_lookups_on(current, updated)
        ):
            return updated, False
        return updated.model_copy(update={"musicbrainz_enabled": False}), True

    def stage_write_safety(self, draft: UserSettings, key: str) -> None:
        """Edit only the groups in the preview, keeping deferred editors deferred."""

        if self._window._safe_mode or not self._window.settings_workspace.save_button.isEnabled():
            return
        changes = write_safety_changes(draft, key)
        updated = UserSettings.model_validate({**draft.model_dump(), **changes})
        controls = self._window.settings_controls
        if "backup_retention_days" in changes:
            controls.backup_retention_setting.setValue(updated.backup_retention_days)
        if "backup_strategy" in changes or "apply_changes_immediately" in changes:
            controls.file_write_policy_settings.set_values(updated)
        if "confirm_full_auto_processing" in changes:
            controls.full_auto_execution_settings.set_values(updated)
        if "confirm_artwork_replacement" in changes:
            controls.artwork_write_settings.set_values(updated)
        if "batch_failure_policy" in changes or "batch_failure_limit" in changes:
            controls.planned_batch_settings.set_values(updated)
        if "rehearse_tag_writes" in changes:
            controls.write_safety_settings.set_values(updated)
        if "path_update_mode" in changes:
            controls.path_naming_settings.set_values(updated)
        self._window.settings_change_tracker.refresh()

    def reset_settings_to_profile(self, fields: tuple[str, ...]) -> None:
        """Reset: the profile's values for ``fields`` become unsaved changes."""

        current = self._settings_for_profile_change()
        if current is None:
            return
        named = self._window.named_profiles.chosen
        if named is None:
            updated = apply_preset(current, current.settings_starting_profile, fields)
        else:
            baseline = named[1]
            updated = UserSettings.model_validate(
                {**current.model_dump(), **{field: getattr(baseline, field) for field in fields}}
            )
        # Reset reads the saved baseline directly, without the profile import preview.
        skipped_covers = updated.lastfm_enabled and not current.lastfm_enabled
        if skipped_covers:
            updated = updated.model_copy(update={"lastfm_enabled": False})
        updated, held = self._keep_lookups_private(current, updated)
        self._set_settings_controls(updated)
        self._window.settings_change_tracker.refresh()
        if skipped_covers:
            self.set_settings_save_status(
                "Last.fm covers stayed off. Use desktop Settings.",
                tone="neutral",
                detail=" ".join(
                    [LASTFM_DESKTOP_CONFIRMATION, *([PROFILE_MIRROR()] if held else [])]
                ),
            )
        elif held:
            self.set_settings_save_status(PROFILE_MIRROR(), tone="neutral")

    def save_show_advanced(self, shown: bool) -> None:
        """Always show advanced saves the moment it is switched (Safe Mode: this session)."""

        if self._window._safe_mode or self._window._user_settings.settings_show_advanced == shown:
            return
        try:
            self.save_setting_changes({"settings_show_advanced": shown})
        except WriterLeaseUnavailableError:
            # A read-only window: the switch still applies for this session.
            return

    # ---- 0.8.64: saves that keep settings saved elsewhere ------------------------------------
    def save_setting_changes(self, changes: Mapping[str, object]) -> SettingsMerge | None:
        """Save ``changes`` at once (the theme switch, Always show advanced, the evidence drawer).

        Only these settings (and any others this window changed since it last read or saved)
        are applied, onto the document committed now. Settings saved elsewhere meanwhile are
        kept, and the window shows them. Raises ``WriterLeaseUnavailableError`` when the window
        is read-only, ``ValueError`` when the change leaves rules without a winner (nothing
        saved or applied).

        Safe Mode saves nothing (T1019: the window's copy holds Safe Mode's session-only values,
        such as online lookups turned off): the change applies for this session, and ``None``
        is returned.
        """

        window = self._window
        previous = window._user_settings
        if window._close_committed:
            return None
        edited = previous.model_copy(update=dict(changes))
        if window._safe_mode:
            window._user_settings = edited
            diagnostic_event("settings_not_saved_safe_mode", fields=sorted(changes))
            return None
        # T1019b: a control's edit made against an older value is not this save's change, and
        # stays measured from that value.
        behind = {
            field: value for field, value in self._controls_behind().items() if field not in changes
        }
        with window._session_factory() as session:
            repository = UserSettingsRepository(session)
            repository.lock_for_update()
            committed = repository.read()
            merge = repository.save_changes(
                window._settings_base,
                edited.model_copy(update=behind) if behind else edited,
                chosen=frozenset(changes),
            )
            # 0.9.10: checked on what this save really leaves, as every other save is.
            check = rule_conflicts.check_update(committed, merge.settings)
            if check.refused:
                raise ValueError(check.refusal_message())
            unread = repository.unread()
            session.commit()
        if hasattr(window, "settings_workspace"):
            window.settings_workspace.show_unread_choices(unread.choices() if unread else {})
        window._user_settings = merge.settings
        if (
            "artwork_selection" in changes
            and previous.artwork_selection != merge.settings.artwork_selection
        ):
            window.artwork_lookup_controller.cover_selection_changed()
        if merge.replaced:
            # Names only: a value (a path, a credential reference) is never logged.
            diagnostic_event("settings_save_replaced", fields=list(merge.replaced))
        elsewhere = [
            field
            for field in UserSettings.model_fields
            if field not in changes and getattr(previous, field) != getattr(merge.settings, field)
        ]
        pending: set[str] = set()
        if elsewhere:
            edits, unreadable = self._show_settings_saved_elsewhere(
                previous, merge.settings, sorted(elsewhere)
            )
            pending = (edits | unreadable).intersection(elsewhere)
        keep = {field: getattr(previous, field) for field in pending} | behind
        window._settings_base = merge.settings.model_copy(update=keep) if keep else merge.settings
        return merge

    def enable_tag_editor(self) -> bool:
        """Save only this choice from Library, keeping unsaved edits in Settings."""

        return (
            self.save_choice("tag_editor_enabled", True) is None
            and self._window._user_settings.tag_editor_enabled
        )

    def save_choice(self, field: str, value: object) -> str | None:
        """Save one setting chosen outside Settings (Library, a tool's page), keeping unsaved
        edits in Settings. None once it is saved, else why it is not (0.9.9)."""

        return self.save_choices({field: value})

    def save_choices(self, changes: Mapping[str, object]) -> str | None:
        """Save one dialog's edits together, preserving any draft in Settings."""
        window = self._window
        previous = window._user_settings
        if window._safe_mode:
            return msg.MATCHES_SAFE_MODE()
        try:
            merge = self.save_setting_changes(changes)
        except (WriterLeaseUnavailableError, SQLAlchemyError, ValueError) as error:
            return safe_status_error(str(error))
        if merge is None:
            return msg.MATCHES_SAFE_MODE()
        self._show_in_controls(previous, merge.settings)
        if hasattr(window, "settings_change_tracker"):
            window.settings_change_tracker.refresh()
        return None

    def show_saved_choice(self, field: str, value: object) -> None:
        """The background server saved one setting this window asked for: the window's copy and
        Settings show it (0.9.9). Edits not saved yet stay."""

        window, change = self._window, {field: value}
        previous = window._user_settings
        window._user_settings = previous.model_copy(update=change)
        if window._settings_base is not None:
            window._settings_base = window._settings_base.model_copy(update=change)
        self._show_in_controls(previous, window._user_settings)
        if hasattr(window, "settings_change_tracker"):
            window.settings_change_tracker.refresh()

    def refresh_from_database(self) -> list[str]:
        """After this window took over writing: use the settings committed meanwhile.

        While the window was read-only, the automation server (the browser, an agent) may have
        saved settings. The window takes them as its own copy, the controls show them (an edit
        not saved yet stays an edit) and what depends on a changed setting follows it; a
        database setting of this process is applied again only when it changed. Returns the
        settings that changed (nothing in Safe Mode, whose settings stay this session's).
        """

        window = self._window
        base = window._settings_base
        if window._safe_mode or base is None:
            return []
        try:
            with window._session_factory() as session:
                repository = UserSettingsRepository(session)
                committed = repository.read()
                unread = repository.unread()
            if hasattr(window, "settings_workspace"):
                window.settings_workspace.show_unread_choices(unread.choices() if unread else {})
        except (SQLAlchemyError, ValueError) as exc:
            diagnostic_event("settings_refresh_failed", error=type(exc).__name__)
            return []
        if committed == base:
            return []
        previous = window._user_settings
        behind = self._controls_behind()
        # A value this window changed without saving it (none outside Safe Mode) stays.
        own_base = base.model_copy(update={field: getattr(previous, field) for field in behind})
        own = merge_settings(own_base, previous, committed).settings
        changed = sorted(
            field
            for field in UserSettings.model_fields
            if getattr(previous, field) != getattr(own, field)
        )
        if not changed:
            window._settings_base = committed.model_copy(update=behind) if behind else committed
            return []
        window._user_settings = own
        edits, unreadable = self._show_settings_saved_elsewhere(previous, own, changed)
        # T1019b: a control holding an edit not saved yet (or a value that cannot be read yet)
        # keeps the value the edit was made against, so the Save that follows still merges it
        # three ways: an edit undone keeps the value saved elsewhere, and a new value wins and
        # the Save bar names what it replaced.
        keep = {field: getattr(base, field) for field in edits | unreadable}
        window._settings_base = committed.model_copy(update=keep) if keep else committed
        diagnostic_event("settings_refreshed", changed=changed)
        return changed

    def _controls_behind(self) -> dict[str, object]:
        """The settings whose control holds an edit made against an older value than the
        window's copy (T1019b), with that older value (the window's base copy keeps it)."""

        base = self._window._settings_base
        if base is None:
            return {}
        current = self._window._user_settings
        return {
            field: getattr(base, field)
            for field in UserSettings.model_fields
            if getattr(base, field) != getattr(current, field)
        }

    def _show_settings_saved_elsewhere(
        self, previous: UserSettings, current: UserSettings, changed: list[str]
    ) -> tuple[set[str], set[str]]:
        """``current`` became the window's settings, with ``changed`` saved elsewhere: apply them
        to this process and the window, and show them in the controls. Returns what
        ``_show_in_controls`` returns."""

        apply_changed_process_settings(previous, current)
        shown = self._show_in_controls(previous, current)
        # A cache retention shortened elsewhere does not prune the cache here (as before 0.8.64:
        # only this window's own Save prunes it).
        self._apply_changed_settings(current, changed, previous_cache_ttl=current.cache_ttl_days)
        if hasattr(self._window, "settings_change_tracker"):
            self._window.settings_change_tracker.refresh()
        return shown

    def show_saved_setup(self, previous: UserSettings, fields: Iterable[str]) -> None:
        """The setup window saved ``fields`` (0.9.10): Settings shows them, in editors that open
        later too. Its other edits, not saved yet, stay."""

        self._show_in_controls(previous, self._window._user_settings, decided=fields)
        self._window.settings_change_tracker.schedule()

    def _show_in_controls(
        self, previous: UserSettings, current: UserSettings, *, decided: Iterable[str] = ()
    ) -> tuple[set[str], set[str]]:
        """The controls show ``current``; each edit not saved yet (a control that differs from
        ``previous``) stays as it is, except in the ``decided`` settings.

        Returns the settings whose control kept an edit, and those whose control could not be
        read or was left as it was (T1019b: the window's base copy keeps their older value).
        """

        if not hasattr(self._window, "settings_workspace"):
            return set(), set()  # the controls are built from the window's settings later
        # The Writes links show saved values even during an edit in another section.
        preferences = self._window.settings_controls.content_preferences
        if preferences is not None:
            preferences.refresh(current)
        # T1019: a value that cannot be read yet (a naming template being typed) is read as
        # its saved value, and only its own control is left as it is: every other control shows
        # ``current``, so a later Save cannot put an older value back over one saved elsewhere.
        unreadable: dict[str, object] = {}
        shown: UserSettings | None = None
        while shown is None:
            try:
                shown = self.settings_from_controls(fallback=unreadable)
            except SettingsInputError as refusal:
                fields = _refused_fields(refusal).difference(unreadable)
                if not fields or not fields.issubset(UserSettings.model_fields):
                    # Names only: a value is never logged.
                    diagnostic_event("settings_controls_kept", field=refusal.field)
                    return set(), _differing(previous, current)
                unreadable.update({field: getattr(previous, field) for field in fields})
        restore = self._control_restorers(tuple(unreadable))
        if restore is None:
            diagnostic_event("settings_controls_kept", fields=sorted(unreadable))
            return set(), _differing(previous, current)
        replaced = {*unreadable, *decided}
        edits = {
            field: getattr(shown, field)
            for field in UserSettings.model_fields
            if field not in replaced and getattr(shown, field) != getattr(previous, field)
        }
        target = current.model_copy(update=edits) if edits else current
        if target != shown:
            self._set_settings_controls(target)
            for put_back in restore:
                put_back()
        return set(edits), set(unreadable)

    def _control_restorers(self, fields: tuple[str, ...]) -> list[Callable[[], None]] | None:
        """How to put each of ``fields``' controls back as it shows now (``None``: one of them
        is not a control this can put back)."""

        if not fields:
            return []
        widgets = self._settings_field_widgets()
        tracker = getattr(self._window, "settings_change_tracker", None)
        restorers: list[Callable[[], None]] = []
        for field in fields:
            widget = widgets.get(field) or (tracker.control(field) if tracker else None)
            if isinstance(widget, QLineEdit):
                restorers.append(partial(widget.setText, widget.text()))
            elif isinstance(widget, QPlainTextEdit):
                restorers.append(partial(widget.setPlainText, widget.toPlainText()))
            elif isinstance(widget, QComboBox) and widget.isEditable():
                restorers.append(partial(widget.setEditText, widget.currentText()))
            elif isinstance(widget, QComboBox):
                restorers.append(partial(widget.setCurrentIndex, widget.currentIndex()))
            elif isinstance(widget, QSpinBox):
                restorers.append(partial(widget.setValue, int(widget.value())))
            elif isinstance(widget, QDoubleSpinBox):
                restorers.append(partial(widget.setValue, float(widget.value())))
            elif isinstance(widget, QAbstractButton) and widget.isCheckable():
                restorers.append(partial(widget.setChecked, widget.isChecked()))
            else:
                return None
        return restorers

    def has_unsaved_settings(self) -> bool:
        """Settings changed in the controls and not saved (read now)."""

        tracker = self._window.settings_change_tracker
        tracker.refresh()
        # A value that cannot be saved yet is a change too.
        return bool(tracker.pending or tracker.problem)

    @staticmethod
    def _read_only_status(text: str, object_name: str, *, tone: str = "idle") -> QLabel:
        return read_only_status(text, object_name, tone=tone)

    @Slot()
    def explain_songs(self) -> None:
        from beatneat.automation.album_overview import MAX_SONGS
        from beatneat.ui import messages_settings_overviews as overview
        from beatneat.ui.settings_overviews.song_dialog import SongDialog

        actions = self._window.library_actions_controller
        count = actions.inventory_selection_count()
        if not 1 <= count <= MAX_SONGS:
            self.set_settings_save_status(overview.SONG_SELECTION(), tone="idle")
            return
        dialog = SongDialog(
            self._window,
            self._window._session_factory,
            actions.tag_editor_track_source(limit=count),
            count,
            self._window._user_settings,
        )
        dialog.open()

    @Slot()
    def try_rules(self) -> None:
        """Snapshot only the explicit selection and the draft. Never enter Save."""
        from beatneat.application.rule_trial import MAX_TRACKS
        from beatneat.ui.rule_trial_dialog import RuleTrialDialog

        actions = self._window.library_actions_controller
        count = actions.inventory_selection_count()
        if not 1 <= count <= MAX_TRACKS:
            self.set_settings_save_status(msg.TRY_SELECTION(), tone="idle")
            return
        try:
            draft = self.settings_from_controls()
        except SettingsInputError as refusal:
            self._refuse_settings_save(refusal.error, field=refusal.field)
            return
        saved = self._window._user_settings
        changes = {key: getattr(draft, key) for key in _differing(saved, draft)}
        dialog = RuleTrialDialog(
            self._window,
            self._window._session_factory,
            actions.tag_editor_track_source(limit=count),
            count,
            changes,
        )
        dialog.open()

    @Slot()
    def save_settings(self) -> None:
        """Validate and persist all operational settings without secret values."""
        if self._window._safe_mode:
            self.set_settings_save_status(
                "Not saved · Safe Mode",
                tone="neutral",
                detail="Settings are read-only in Safe Mode.",
            )
            return
        panel = self._window.settings_workspace.inbox_panel
        if panel is not None and not panel.ready():
            self._window.settings_change_tracker.refresh()
            self.set_settings_save_status(panel.problem, tone="danger")
            return
        previous_cache_ttl = self._window._user_settings.cache_ttl_days
        try:
            settings = self.settings_from_controls()
        except SettingsInputError as refusal:
            self._refuse_settings_save(refusal.error, field=refusal.field)
            return
        self._clear_invalid_settings()
        self._save_validated_settings(settings, previous_cache_ttl=previous_cache_ttl)

    def settings_from_controls(
        self, *, fallback: Mapping[str, object] | None = None
    ) -> UserSettings:
        """The settings every Settings control shows now, validated (nothing is saved).

        0.8.11: Save and the save bar's list of unsaved changes both read
        this. Raises ``SettingsInputError`` with the setting a refusal concerns.

        0.8.64: ``fallback`` holds values read in place of what their controls show (a value
        that cannot be read yet, when the window takes over writing).
        """

        controls = self._window.settings_controls
        substitute = dict(fallback or {})
        # 0.7.74: the setting a refusal concerns, for the ones checked before the model.
        refused_field: str | None = "naming_template"
        try:
            naming = dict(controls.path_naming_settings.values())
            if "naming_template" in substitute:
                naming["naming_template"] = substitute["naming_template"]
            validate_naming_template(naming["naming_template"])
            refused_field = "cache_ttl_days"
            cache_ttl = (
                substitute["cache_ttl_days"]
                if "cache_ttl_days" in substitute
                else controls.cache_retention_settings.values()["cache_ttl_days"]
            )
            if cache_ttl is not None and (
                isinstance(cache_ttl, bool) or not isinstance(cache_ttl, int)
            ):
                raise ValueError("Cache retention selection is invalid.")
            album_selection = dict(controls.album_selection_settings.values())
            if album_selection["original_album_policy"] == "prefer_user_edition":
                album_selection["original_album_policy"] = "earliest_album"
            refused_field = None
            values: dict[str, Any] = dict(
                **controls.library_scan_defaults.values(),
                default_library_location=(
                    controls.default_library_location_setting.text().strip() or None
                ),
                # 0.7.88 (part A): the rescan after a scan-rule change, the coverage check.
                **controls.library_coverage_settings.values(),
                **controls.library_statistics_settings.values(),
                **controls.cover_facts_settings.values(),
                **controls.parallel_work_settings.values(),
                **controls.decode_verify_settings.values(),
                **controls.loudness_settings.values(),
                **controls.sound_settings.values(),
                **controls.audio_trim_settings.values(),
                fingerprint_executable=controls.fingerprint_executable_setting.text().strip()
                or "fpcalc",
                **controls.fingerprint_preferences_settings.values(),
                **controls.full_auto_execution_settings.values(),
                **controls.held_cover_settings.values(),
                **album_selection,
                **controls.media_server_settings.values(),
                plex_enabled=controls.plex_enabled_setting.isChecked(),
                **controls.plex_policy_settings.values(),
                plex_server_url=controls.plex_server_url_setting.text().strip(),
                plex_credential_ref=controls.plex_credential_setting.text().strip() or None,
                plex_library_key=controls.plex_library_setting.currentData(),
                plex_windows_root=controls.plex_windows_root_setting.text().strip() or None,
                plex_server_root=controls.plex_server_root_setting.text().strip() or None,
                acoustid_enabled=controls.acoustid_enabled_setting.isChecked(),
                acoustid_credential_ref=controls.acoustid_credential_setting.text().strip() or None,
                musicbrainz_enabled=controls.musicbrainz_enabled_setting.isChecked(),
                wikidata_release_corroboration_enabled=(
                    controls.wikidata_release_corroboration_setting.isChecked()
                ),
                discogs_search_enabled=controls.discogs_research_enabled_setting.isChecked(),
                discogs_credential_ref=(
                    controls.discogs_research_credential_setting.text().strip() or None
                ),
                online_lookup_enabled=controls.online_lookup_setting.isChecked(),
                cache_ttl_days=cache_ttl,
                # 0.8.17: the cache-space banner's thresholds (machine-local).
                **controls.cache_space_settings.values(),
                **controls.artist_naming_settings.values(),
                **naming,
                **controls.artwork_write_settings.values(),
                **controls.artwork_source_settings.values(),
                fanarttv_enabled=controls.fanarttv_artwork_enabled_setting.isChecked(),
                fanarttv_credential_ref=(
                    controls.fanarttv_artwork_credential_setting.text().strip() or None
                ),
                theaudiodb_enabled=controls.theaudiodb_artwork_enabled_setting.isChecked(),
                theaudiodb_credential_ref=(
                    controls.theaudiodb_artwork_credential_setting.text().strip() or None
                ),
                lastfm_enabled=controls.lastfm_artwork_enabled_setting.isChecked(),
                lastfm_credential_ref=(
                    controls.lastfm_artwork_credential_setting.text().strip() or None
                ),
                brave_image_search_enabled=controls.brave_artwork_enabled_setting.isChecked(),
                brave_search_credential_ref=(
                    controls.brave_artwork_credential_setting.text().strip() or None
                ),
                **controls.file_write_policy_settings.values(),
                local_removal_destination=controls.local_removal_destination_setting.currentData(),
                backup_directory=controls.backup_directory_setting.text().strip() or None,
                full_auto_recovery_response=controls.full_auto_recovery_response_setting.currentData(),
                secondary_recovery_directory=controls.secondary_recovery_directory_setting.text().strip()
                or None,
                backup_retention_days=controls.backup_retention_setting.value(),
                recovery_limit_mode=controls.recovery_limit_mode_setting.currentData(),
                recovery_max_file_count=controls.recovery_max_file_count_setting.value(),
                recovery_max_bytes=self._window.backup_controls._recovery_max_bytes_value(),
                recovery_min_free_percent=controls.recovery_min_free_percent_setting.value(),
                # 0.7.88 (part A): the proposal's share and the limit sizing.
                **controls.recovery_limit_settings.values(),
                # 0.7.93 (F1): the recovery usage checks.
                **controls.recovery_usage_settings.values(),
                theme=controls.theme_setting.currentData(),
                **controls.application_appearance_settings.values(),
                **controls.diagnostics_preferences_settings.values(),
                **controls.lossless_conversion_settings.values(),
                **controls.mood_settings.values(),
                # 0.8.64: measure mood, tempo and key overnight.
                **controls.overnight_measure_settings.values(),
                **controls.duplicate_copies_settings.values(),
                **controls.duplicate_quality_settings.values(),
                # 0.7.82 part B: tool-planned batches and the Plex check.
                **controls.planned_batch_settings.values(),
                **controls.plex_check_settings.values(),
                **controls.automation_access_settings.values(),
                **controls.browser_review_settings.values(),
                # 0.8.62: Settings > Plugins.
                **controls.plugin_settings.values(),
                # 0.7.78: the research lane and the operation runs.
                **controls.operation_run_settings.values(),
                **controls.tranche_settings.values(),
                # 0.7.94 (part A).
                **controls.throughput_settings.values(),
                # 0.7.96 part C.
                **controls.group_processing_settings.values(),
                # 0.7.97 part B.
                **controls.part_b_0797_settings.values(),
                # 0.7.98 part B.
                **controls.part_b_0798_settings.values(),
                # 0.8.37 (part LA).
                **controls.v0837la_settings.values(),
                # 0.8.37 part QX.
                **controls.integrity_settings.values(),
                **controls.tool_defaults.values(),
                # 0.7.99.
                **controls.v0799_settings.values(),
                # 0.8.x (unreleased): the identification fixes.
                **controls.identification_fix_settings.values(),
                # 0.8.0.
                **controls.v0800_settings.values(),
                # 0.8.1.
                **controls.v0801_settings.values(),
                # 0.8.x (unreleased; part C).
                **controls.v08xc_settings.values(),
                # 0.8.x (unreleased; part Y).
                **controls.v08xy_settings.values(),
                **controls.plex_read_retry_settings.values(),
                **controls.plex_batch_sync_settings.values(),
                **controls.plex_poster_recheck_settings.values(),
                **controls.plex_split_merge_settings.values(),
                **controls.provider_rate_settings.values(),
                # 0.7.94 part B (A1): research completion and provider outages.
                **controls.research_completion_settings.values(),
                # 0.8.37 part AC.
                **controls.hard_track_settings.values(),
                **controls.plex_artist_repair_settings.values(),
                **controls.tag_history_settings.values(),
                **controls.tag_editor_settings.values(),
                **controls.batch_preview_settings.values(),
                **controls.write_safety_settings.values(),
                **controls.reviewer_values_settings.values(),
                **controls.path_limit_settings.values(),
                **controls.album_choice_settings.values(),
                # 0.7.77: the release rules.
                **controls.release_rule_settings.values(),
                # 0.7.79 (part A): the accuracy engine.
                **controls.accuracy_engine_settings.values(),
                # 0.7.79 part B: the Discogs release proof and the credit model.
                **controls.accuracy_evidence_settings.values(),
                # 0.7.84: rules (p)-(z).
                **controls.curation_rule_settings.values(),
                # 0.7.90 (part A): rules (aa)-(an).
                **controls.curation_rule_0790_settings.values(),
                # 0.7.91: rules (ay)-(bn) and the fixes that came with them.
                **controls.curation_rule_0791_settings.values(),
                # 0.7.94 part B: the rulings (bz)-(cf), A2, A7, the audit.
                **controls.curation_rule_0794_settings.values(),
                # 0.7.95: rulings (ch) and (cg), rule conflicts, the SQLite rows.
                **controls.curation_rule_0795_settings.values(),
                **controls.rule_conflict_settings.values(),
                # 0.7.96 part A: rulings (cv)-(dg), the contradictions audit.
                **controls.curation_rule_0796a_settings.values(),
                **controls.contradiction_audit_0796a_settings.values(),
                **controls.sqlite_settings.values(),
                # 0.7.96 part B: non-music content, short clips, cover keywords,
                # Plex regrouping.
                **controls.non_music_content_settings.values(),
                # 0.7.97 part A: the write path and accuracy.
                **controls.write_path_0797a_settings.values(),
                # 0.7.98 part A.
                **controls.part_a_0798_settings.values(),
                **controls.short_clip_fingerprint_settings.values(),
                **controls.representative_cover_keyword_settings.values(),
                **controls.plex_regroup_settings.values(),
                **controls.full_auto_quality_settings.values(),
                **controls.rereview_settings.values(),
                # 0.7.94 part B (A8, A9).
                **controls.fingerprint_identity_settings.values(),
                **controls.reviewer_decision_settings.values(),
                **controls.artwork_edition_settings.values(),
                # 0.7.86: representative covers.
                **controls.representative_cover_settings.values(),
                # The Albums view.
                **controls.albums_settings.values(),
                # 0.8.61: the Missing albums report.
                **controls.missing_albums_settings.values(),
                # 0.8.21: the genre rules and the genre repair.
                **controls.genre_settings.values(),
                **controls.field_policy_settings.values(),
                **controls.full_auto_cover_settings.values(),
                **controls.artwork_singles_settings.values(),
                # 0.7.87: the candidate's Discogs sources and the missing fingerprints run.
                **controls.candidate_artwork_settings.values(),
                **controls.fingerprint_run_settings.values(),
                **controls.discogs_single_search_settings.values(),
                **controls.store_graphic_settings.values(),
                **controls.full_auto_settle_settings.values(),
                **controls.update_check_settings.values(),
                # 0.8.4 (part B).
                **controls.notification_settings.values(),
                **controls.home_settings.values(),
                # 0.8.33: the responsiveness monitor.
                **controls.responsiveness_settings.values(),
                **controls.review_evidence_settings.values(),
                **controls.review_reread_settings.values(),
                # 0.8.x (unreleased; part Z).
                **controls.database_compression_settings.values(),
                # The Assistant side panel.
                **controls.assistant_settings.values(),
                # 0.8.37 part AI.
                **controls.ai_evidence_settings.values(),
                # 0.8.11: the profile card and Always show advanced.
                settings_starting_profile=self._window.settings_workspace.profile_combo.currentData(),
                settings_show_advanced=self._window.settings_workspace.show_advanced,
            )
            # 0.9.9: a setting that no control reports keeps its saved value.
            saved = self._window._user_settings
            for field in UserSettings.model_fields:
                if field not in values:
                    values[field] = getattr(saved, field)
            values.update(substitute)
            return UserSettings(**values)
        except ValueError as exc:
            raise SettingsInputError(exc, refused_field) from exc

    def _save_validated_settings(
        self, settings: UserSettings, *, previous_cache_ttl: int | None
    ) -> None:
        """Save settings the controls gave, after the checks that can still refuse them."""

        controls = self._window.settings_controls
        # 0.7.95: a change that leaves rules without a winner is not saved under
        # rule_conflict_updates = refuse_unresolvable (application/rule_conflicts.py).
        controls.show_rule_conflicts(settings)
        conflict_check = rule_conflicts.check_update(self._window._user_settings, settings)
        if conflict_check.refused:
            self._refuse_rules_without_winner(conflict_check)
            return
        # 0.7.88 (part A): a recovery limit above the proposal is saved only when confirmed.
        decision = controls.recovery_limit_settings.confirm_limits(
            self._window, settings, self._window._user_settings
        )
        if decision == "use_proposed":
            controls.recovery_limit_settings.use_proposed()
            self.save_settings()
            return
        if decision == "cancel":
            self.set_settings_save_status(
                "Not saved · the recovery limit is above the proposal",
                tone="neutral",
                detail=" ".join(
                    warning.message
                    for warning in controls.recovery_limit_settings.warnings_for(settings)
                ),
            )
            self._window.settings_workspace.reveal(controls.recovery_max_gib_setting)
            return
        if self.persist_and_activate_settings(
            settings,
            previous_cache_ttl=previous_cache_ttl,
            status=SAVED_NOW(),
            from_controls=True,
        ):
            from beatneat.application.inbox_rules import InboxRules
            from beatneat.ui.inbox_permission import PermissionDialog
            from beatneat.ui.messages_inbox import INBOX_NO_SAVE

            window = self._window
            panel = window.settings_workspace.inbox_panel
            if panel is not None:
                if not panel.saved():
                    self.set_settings_save_status(INBOX_NO_SAVE(), tone="warning")
                window.settings_change_tracker.refresh()
            elif settings.intake_folders and window.database_writer_state == "ready":
                rules = InboxRules(window._session_factory)
                for folder in rules.folders():
                    if folder.asks:
                        preview = rules.preview_permission(folder.path)
                        if preview.new == folder.asks:
                            PermissionDialog(
                                rules,
                                folder.path,
                                preview,
                                window,
                                settings=True,
                                writable=lambda: (
                                    not window._safe_mode
                                    and window.database_writer_state == "ready"
                                ),
                            ).exec()
            self._window.scan_controller.refresh_library_coverage()

    def _refuse_rules_without_winner(self, check: rule_conflicts.UpdateCheck) -> None:
        reasons = " ".join(conflict.resolution for conflict in check.refused)
        preferred = self._window.settings_workspace.open_field(PREFERRED_SPELLINGS_FIELD)
        if isinstance(preferred, QPlainTextEdit):
            mark_invalid(preferred, reasons)
        self.set_settings_save_status(
            "Not saved · rules without a winner", tone="danger", detail=reasons
        )

    def _settings_field_widgets(self) -> dict[str, QWidget]:
        """The editor of each setting a refused save can name (0.7.74)."""

        controls = self._window.settings_controls
        widgets: dict[str, QWidget] = {
            "default_library_location": controls.default_library_location_setting,
            "fingerprint_executable": controls.fingerprint_executable_setting,
            "plex_server_url": controls.plex_server_url_setting,
            "plex_credential_ref": controls.plex_credential_setting,
            "plex_windows_root": controls.plex_windows_root_setting,
            "plex_server_root": controls.plex_server_root_setting,
            "acoustid_credential_ref": controls.acoustid_credential_setting,
            "discogs_credential_ref": controls.discogs_research_credential_setting,
            "fanarttv_credential_ref": controls.fanarttv_artwork_credential_setting,
            "theaudiodb_credential_ref": controls.theaudiodb_artwork_credential_setting,
            "lastfm_credential_ref": controls.lastfm_artwork_credential_setting,
            "brave_search_credential_ref": controls.brave_artwork_credential_setting,
            "backup_directory": controls.backup_directory_setting,
            "backup_retention_days": controls.backup_retention_setting,
        }
        widgets.update(controls.path_naming_settings.field_widgets())
        widgets.update(controls.artwork_write_settings.field_widgets())
        widgets.update(controls.duplicate_quality_settings.field_widgets())
        widgets.update(controls.media_server_settings.field_widgets())
        widgets.update(controls.update_check_settings.field_widgets())
        widgets.update(controls.notification_settings.field_widgets())
        widgets.update(controls.home_settings.field_widgets())
        widgets.update(controls.responsiveness_settings.field_widgets())
        widgets.update(controls.review_evidence_settings.field_widgets())
        widgets.update(controls.review_reread_settings.field_widgets())
        widgets.update(controls.database_compression_settings.field_widgets())
        widgets.update(controls.assistant_settings.field_widgets())
        widgets.update(controls.ai_evidence_settings.field_widgets())
        # 0.8.62: the plugin folder a save can refuse.
        widgets.update(controls.plugin_settings.field_widgets())
        # 0.7.95: a rule-conflict refusal names the preferred spellings.
        widgets.update(controls.curation_rule_0790_settings.field_widgets())
        widgets.update(controls.sqlite_settings.field_widgets())
        # 0.7.96 part B: the rows a save can refuse.
        widgets.update(controls.non_music_content_settings.field_widgets())
        widgets.update(controls.representative_cover_keyword_settings.field_widgets())
        # 0.7.97 part A.
        widgets.update(self._window.settings_controls.write_path_0797a_settings.field_widgets())
        # 0.7.97 part B.
        widgets.update(self._window.settings_controls.part_b_0797_settings.field_widgets())
        # 0.7.98 part A.
        widgets.update(self._window.settings_controls.part_a_0798_settings.field_widgets())
        # 0.7.98 part B.
        widgets.update(self._window.settings_controls.part_b_0798_settings.field_widgets())
        # 0.8.37 (part LA).
        widgets.update(self._window.settings_controls.v0837la_settings.field_widgets())
        # 0.8.37 part QX.
        widgets.update(self._window.settings_controls.integrity_settings.field_widgets())
        widgets.update(self._window.settings_controls.tool_defaults.field_widgets())
        # 0.7.99.
        widgets.update(self._window.settings_controls.v0799_settings.field_widgets())
        # 0.8.x (unreleased): the identification fixes.
        widgets.update(self._window.settings_controls.identification_fix_settings.field_widgets())
        # 0.8.0.
        widgets.update(self._window.settings_controls.v0800_settings.field_widgets())
        # 0.8.1.
        widgets.update(self._window.settings_controls.v0801_settings.field_widgets())
        # 0.8.x (unreleased; part C).
        widgets.update(self._window.settings_controls.v08xc_settings.field_widgets())
        # 0.8.x (unreleased; part Y).
        widgets.update(self._window.settings_controls.v08xy_settings.field_widgets())
        # 0.8.37 part AC.
        widgets.update(self._window.settings_controls.hard_track_settings.field_widgets())
        # 0.8.4 part C.
        widgets.update(controls.library_statistics_settings.field_widgets())
        # The Albums view.
        widgets.update(controls.albums_settings.field_widgets())
        widgets.update(controls.missing_albums_settings.field_widgets())
        widgets.update(controls.genre_settings.field_widgets())
        # 0.8.14.
        widgets.update(controls.cover_facts_settings.field_widgets())
        widgets.update(controls.diagnostics_preferences_settings.field_widgets())
        # 0.8.35 (part QD).
        widgets.update(controls.parallel_work_settings.field_widgets())
        # 0.8.37 (part RP).
        widgets.update(controls.decode_verify_settings.field_widgets())
        widgets.update(controls.loudness_settings.field_widgets())
        widgets.update(controls.sound_settings.field_widgets())
        widgets.update(controls.audio_trim_settings.field_widgets())
        widgets.update(controls.field_policy_settings.field_widgets())
        widgets.update(controls.mood_settings.field_widgets())
        widgets.update(controls.overnight_measure_settings.field_widgets())
        # 0.8.17.
        widgets.update(controls.cache_space_settings.field_widgets())
        widgets.update(controls.cache_retention_settings.field_widgets())
        widgets.update(controls.library_scan_defaults.field_widgets())
        return widgets

    def _refuse_settings_save(self, exc: ValueError, *, field: str | None) -> None:
        """Highlight every setting the refusal names, open the first, and say why (0.7.74).

        A refusal used to say "check highlighted values" while nothing was highlighted.
        Values never appear in the reasons (the settings model hides its inputs).
        """

        self._clear_invalid_settings()
        problems = _settings_problems(exc, field=field)
        widgets = self._settings_field_widgets()
        marked: list[tuple[QWidget, str]] = []
        for name, message in problems:
            widget = widgets.get(name) if name is not None else None
            if widget is None:
                continue
            mark_invalid(widget, message)
            label = widget.accessibleName() or name or "Setting"
            marked.append((widget, f"{label}: {message}"))
        if marked:
            self._window.settings_workspace.reveal(marked[0][0])
            self.set_settings_save_status(
                "Not saved · check highlighted values",
                tone="danger",
                detail=" ".join(reason for _widget, reason in marked),
            )
            return
        reasons = " ".join(message for _name, message in problems) or "The settings are invalid."
        self.set_settings_save_status(f"Not saved · {reasons}", tone="danger", detail=reasons)

    def _clear_invalid_settings(self) -> None:
        for widget in self._settings_field_widgets().values():
            clear_invalid(widget)

    def set_settings_save_status(self, text: str, *, tone: str, detail: str = "") -> None:
        """Show an adjacent, color-independent and screen-reader-readable save result."""

        self._window.settings_save_status.setText(text)
        self._window.settings_save_status.setVisible(bool(text))
        self._window.settings_save_status.setProperty("tone", tone)
        self._window.settings_save_status.setToolTip(detail)
        self._window.settings_save_status.setAccessibleDescription(detail or text)
        style = self._window.settings_save_status.style()
        if style is not None:
            style.unpolish(self._window.settings_save_status)
            style.polish(self._window.settings_save_status)

    def persist_and_activate_settings(
        self,
        settings: UserSettings,
        *,
        previous_cache_ttl: int | None,
        status: str,
        from_controls: bool = False,
    ) -> bool:
        """Persist validated preferences and apply their session-visible effects.

        0.7.80: ``False``, with nothing saved or applied, when the database writer lease refused
        the save (another process writes, so this window is read-only); the status says why.

        0.8.64: only what ``settings`` changed from the window's copy is saved, onto the document
        committed now; the window then uses what was saved (with settings saved elsewhere).
        Safe Mode saves nothing (T1019: the recovery-location choice calls this too).
        """

        if self._window._safe_mode:
            self.set_settings_save_status(
                "Not saved · Safe Mode",
                tone="neutral",
                detail="Settings are read-only in Safe Mode.",
            )
            return False
        if self._window._close_committed:
            return False
        saved_recognition = recognition_consent_values(self._window._user_settings)
        if recognition_consent_values(settings) != saved_recognition:
            with self._window._session_factory() as session:
                held = RecognitionRepository(session).held_spending_microunits()
            if not confirm_recognition_settings(self._window, settings, held_microunits=held):
                self.set_settings_save_status(
                    "Not saved · AudD settings were declined", tone="neutral"
                )
                return False
        browser_risk_confirmed = browser_apply_requires_risk_confirmation(
            self._window._user_settings, settings
        )
        if browser_risk_confirmed:
            yes = QMessageBox.StandardButton.Yes
            no = QMessageBox.StandardButton.No
            answer = show_notice(
                "warning",
                self._window,
                "Use browser Apply with no check?",
                "Anything running as you on this computer, including a browser extension, "
                "could apply approved changes. The browser still shows the exact preview and "
                "asks you to confirm. Use No check on this computer?",
                yes | no,
                no,
            )
            if answer != yes:
                self.set_settings_save_status(
                    "No check was declined. Settings were kept.", tone="neutral"
                )
                return False
        window = self._window
        if window._close_committed:
            return False
        previous = window._user_settings
        # T1019b: a value this save takes from the window's copy is not its own change where a
        # control's edit is still measured from an older value (the base keeps that value).
        behind = {
            field: value
            for field, value in self._controls_behind().items()
            if getattr(settings, field) == getattr(previous, field)
        }
        intake_warning = None
        try:
            with window._session_factory() as session:
                repository = UserSettingsRepository(session)
                # 0.8.64: the document committed now, read in this save's write transaction;
                # only what this window changed since it last read or saved is applied to it,
                # so a setting saved elsewhere meanwhile is kept.
                repository.lock_for_update()
                committed = repository.read()
                base = window._settings_base
                merge = merge_settings(
                    committed if base is None else base,
                    settings.model_copy(update=behind) if behind else settings,
                    committed,
                )
                saved = merge.settings
                # 0.9.10: the window's own check knew its copy only. A setting saved elsewhere
                # meanwhile can leave rules without a winner, or be the choice that refuses them.
                conflict_check = rule_conflicts.check_update(committed, saved)
                if conflict_check.refused:
                    session.rollback()
                    self.refresh_from_database()
                    controls = window.settings_controls
                    controls.show_rule_conflicts(saved)
                    self._refuse_rules_without_winner(conflict_check)
                    return False
                if saved.intake_folders and saved.intake_folders != previous.intake_folders:
                    intake_warning = intake_scope_warning(
                        saved, (root.path for root in RootRepository(session).list_roots())
                    )
                if recognition_consent_values(committed) != saved_recognition:
                    self.set_settings_save_status(
                        "Not saved · AudD settings changed",
                        tone="neutral",
                        detail="Reload the saved AudD settings and review your choices.",
                    )
                    return False
                if not browser_risk_confirmed and browser_apply_requires_risk_confirmation(
                    committed, saved
                ):
                    self.set_settings_save_status(
                        "Browser Apply settings changed. Reload Settings and review your choices.",
                        tone="neutral",
                    )
                    return False
                chosen: set[str] = set()
                if from_controls:
                    chosen.update(window.settings_workspace.confirmed_choices)
                if (
                    "musicbrainz_enabled" in merge.changed
                    and settings.musicbrainz_enabled
                    and settings.musicbrainz_mirror_url is None
                ):
                    # The switch here, or the one in the setup guide.
                    chosen.add("musicbrainz_mirror_url")
                repository.save(saved, chosen=frozenset(chosen.difference(merge.kept)))
                unread = repository.unread()
                window.named_profiles.persist_selection(session)
                verified_signature = window._plex_configuration_signature(saved)
                verification_matches = window._plex_verified_configuration == verified_signature
                verification_repository = PlexVerificationRepository(session)
                if verification_matches:
                    verification_repository.save_digest(
                        plex_configuration_digest(verified_signature)
                    )
                else:
                    verification_repository.clear()
                session.commit()
        except WriterLeaseUnavailableError as exc:
            window.writer_lease_controller.show_database_writer_state()
            self.set_settings_save_status(
                "Not saved · " + window.writer_lease_controller.database_refusal_label(),
                tone="danger",
                detail=str(exc),
            )
            return False
        window.named_profiles.saved_selection()
        if from_controls:
            window.settings_workspace.confirmed_choices.clear()
        window.settings_workspace.show_unread_choices(unread.choices() if unread else {})
        if not verification_matches:
            window._plex_verified_configuration = None
        changed = sorted(
            field
            for field in UserSettings.model_fields
            if getattr(previous, field) != getattr(saved, field)
        )
        window._user_settings = saved
        pending: set[str] = set()
        if merge.kept:
            # Settings saved elsewhere meanwhile: the controls show them too.
            edits, unreadable = self._show_in_controls(previous, saved)
            pending = (edits | unreadable).intersection(merge.kept)
        keep = {field: getattr(previous, field) for field in pending} | behind
        window._settings_base = saved.model_copy(update=keep) if keep else saved
        self._apply_changed_settings(saved, changed, previous_cache_ttl=previous_cache_ttl)
        # Names only: a value (a path, a credential reference) is never logged.
        diagnostic_event("settings_saved", changed=changed)
        detail = "Settings saved successfully."
        if merge.replaced:
            diagnostic_event("settings_save_replaced", fields=list(merge.replaced))
            # The user's value wins over one saved elsewhere since this window read it.
            detail = (
                f"{detail} Your values replaced changes saved elsewhere meanwhile: "
                + ", ".join(setting_topic(field) for field in merge.replaced)
                + "."
            )
        if intake_warning:
            self.set_settings_save_status(
                f"{status} · whole drive, share or library root protected",
                tone="warning",
                detail=intake_warning if not merge.replaced else f"{intake_warning} {detail}",
            )
        else:
            self.set_settings_save_status(status, tone="ok", detail=detail)
        if hasattr(window, "settings_change_tracker"):
            window.settings_change_tracker.refresh()
        return True

    def _apply_changed_settings(
        self, settings: UserSettings, changed: list[str], *, previous_cache_ttl: int | None
    ) -> None:
        """Apply the window's new ``settings`` to what depends on them, ``changed`` naming the
        settings that changed (a save, or settings saved elsewhere shown after a takeover)."""

        controls = self._window.settings_controls
        if controls.content_preferences is not None:
            controls.content_preferences.refresh(settings)
        if self._window.lazy_pages.is_built(Workspace.TOOLS):
            self._window.tools_wiring.tool_defaults_changed(settings, changed)
            self._window.tools_workspace.repair_defaults_changed(settings, changed)
        if "artwork_selection" in changed:
            self._window.artwork_lookup_controller.cover_selection_changed()
        if {"online_lookup_enabled", "acoustid_enabled"}.intersection(changed) or any(
            field.startswith(("home_", "review_pace_")) for field in changed
        ):
            self._window.shell.apply_home_settings(settings)
            controls.refresh_acoustid_key_choices()
        self._window.inventory_model.set_duration_display(settings.duration_display)
        self._window.inventory_model.set_trusted_tag_folders(settings.trusted_tag_folders)
        self._window.maintenance_controller._prune_cache_after_retention_reduction(
            previous_cache_ttl, settings.cache_ttl_days
        )
        self._window.library_page.recursive_checkbox.setChecked(settings.default_recursive)
        self._window.library_page.apply_track_view_settings(changed)
        # 0.7.74: the application style sheet and the row heights only when they change:
        # re-applying the same style sheet re-polished every widget (10-13 s on production).
        if {"theme", "font_size"}.intersection(changed):
            # 0.8.35 (part QA): the window's theme keys, restyled a turn at a time (the shown part
            # first); the whole application sheet only for a window without the keyed sheet.
            apply_window_appearance(self._window, settings.theme, settings.font_size)
            self._window._theme_follower.note_applied(settings.theme)
        if {"font_size", "table_row_height_mode"}.intersection(changed):
            self.apply_display_scale(settings.font_size, settings.table_row_height_mode)
        if "documentation_width" in changed:
            self._window.documentation_workspace.set_width_mode(settings.documentation_width)
        analytics = getattr(self._window, "analytics_workspace", None)
        if "junk_genres" in changed and analytics is not None:
            # Analytics counts the junk genres as no genre: its figures are out of date (a page
            # not opened yet reads them when it opens, 0.8.x).
            analytics.mark_stale()
        if {
            "matroska_rename_to_mka",
            "plex_enabled",
            "media_server_jellyfin",
            "media_server_emby",
            "media_server_navidrome",
        }.intersection(changed):
            # 0.8.62: the Library's note on .webm and .mkv files a media server skips.
            self._window.library_page.refresh_summary()
        if "analytics_chart_click" in changed and analytics is not None:
            # 0.8.61: what a plain click in a chart does (open the mark, or select it).
            analytics.set_plain_click_selects(settings.analytics_chart_click == "select")
        apply_reduced_motion(settings.reduced_motion)
        controls.show_motion_status(settings.reduced_motion)
        configure_logging(
            log_path=self._window._diagnostics_log_path if settings.diagnostics_enabled else None,
            max_bytes=settings.diagnostics_file_kib * 1024,
        )
        # 0.8.33: the responsiveness monitor starts, stops or takes its new threshold.
        if {
            "responsiveness_monitor_enabled",
            "responsiveness_monitor_threshold_ms",
        }.intersection(changed):
            self._window.apply_responsiveness_monitor()
        # 0.7.72: a changed schedule, channel or GitHub token reference (part C) applies at
        # once; a token added or removed makes a scheduled check due.
        if {"update_check_schedule", "update_check_releases", "github_credential_ref"}.intersection(
            changed
        ):
            if self._window._verified_update_url is None:
                controls.update_check_status.setText(schedule_text(settings.update_check_schedule))
            controls.update_check_settings.show_github_token_state(
                saved=settings.github_credential_ref
            )
            self._window._update_scheduler.reschedule()
        # 0.7.95: the SQLite library is chosen before the database opens, so the
        # choice is also written beside the database (applies at the next start).
        if "sqlite_library" in changed and self._window._sqlite_folder is not None:
            with suppress(OSError):
                sqlite_library.save_library_choice(
                    self._window._sqlite_folder, settings.sqlite_library
                )
        if {"sqlite_library", "sqlite_auto_update", "update_check_schedule"}.intersection(changed):
            self._window._sqlite_monitor.reschedule()
            self._window.maintenance_controller.refresh_sqlite_status()
        controls.show_rule_conflicts(settings)
        # The Albums view: its Small cover threshold, live shows and the Text size.
        if hasattr(self._window, "albums_controller"):
            self._window.albums_controller.settings_changed(settings)
        if {"backup_directory", "local_removal_destination"}.intersection(
            changed
        ) and self._window.lazy_pages.is_built(Workspace.DUPLICATES):
            self._window.duplicates_controller.recovery_settings_changed()
        # 0.8.5: Review's evidence drawer follows a saved "Always show evidence".
        if "review_evidence_drawer" in changed:
            self._window.review_workspace.set_always_show_evidence(
                settings.review_evidence_drawer == "always"
            )
        # The Assistant: a new provider, model, endpoint or privacy level starts a new chat.
        if any(field.startswith("assistant_") for field in changed):
            self._window.assistant.settings_changed()
        # 0.8.59: Help's values now follow the saved settings.
        if hasattr(self._window, "guidance"):
            self._window.guidance.settings_saved()
            self._window.documentation_workspace.set_settings(settings)
        # 0.7.80: the next Take over writing… uses the saved waits.
        if {
            "desktop_takeover_wait_minutes",
            "desktop_takeover_idle_seconds",
            "restart_drained_server_on_close",
        }.intersection(changed):
            self._window.writer_takeover_access = self._window.writer_takeover_access.with_settings(
                settings
            )
        controls.refresh_fingerprint_availability()
        self._window.maintenance_controller.refresh_acoustid_credential_status()
        self._window.library_actions_controller.update_library_actions()
        self._window.artwork_lookup_controller.update_artwork_write_actions()
        # 0.7.74: Review is read again only when a setting its rows are made from changed
        # (every save re-read the whole queue: 139 s on production, "Not responding"); a
        # setting that changes only how its rows are drawn redraws the loaded rows.
        if REVIEW_QUEUE_SETTINGS.intersection(changed):
            if self._window._defer_startup_work:
                self._window.review_queue_controller.reload_review_queue_in_background()
            else:
                self._window.review_queue_controller.reload_review_queue()
        elif REVIEW_ROW_SETTINGS.intersection(changed):
            # 0.8.36 (part RA): drawn again off the GUI thread, only what the settings change
            # (the whole queue rebuilt here: 98 s at 200,000 rows, about 40 s on production).
            self._window.review_queue_controller.redraw_for_settings()
        if "review_garbled_letters" in changed or (
            settings.review_garbled_letters
            and (
                "research_punctuation" in changed
                or any(key.startswith("field_policy_") for key in changed)
            )
        ):
            self._window.review_queue_controller.refresh_letter_filter()
        if self._window.navigation.currentRow() == Workspace.DUPLICATES:
            self._window.look_alikes_controller.library_changed()
        if "duplicate_copies_compact_threshold" in changed and self._window.lazy_pages.is_built(
            Workspace.DUPLICATES
        ):
            self._window.duplicates_workspace.comparison.set_compact_threshold(
                settings.duplicate_copies_compact_threshold
            )
        if "main_menu_form" in changed:
            self._window.main_menu.set_choice(settings.main_menu_form)
        if "duplicates_menu_visibility" in changed:
            self._window.tools_wiring.refresh_duplicates_menu()
        self._window.navigation_controller.refresh_environment_card()
        self._window.top_bar.theme_switch.blockSignals(True)
        self._window.top_bar.theme_switch.setCurrentIndex(
            self._window.top_bar.theme_switch.findData(settings.theme)
        )
        self._window.top_bar.theme_switch.blockSignals(False)

    def apply_display_scale(
        self, font_size: str, row_height_mode: str = "standard", *, root: QWidget | None = None
    ) -> None:
        """Apply the Row height at the Text size to every table in the workbench (below
        ``root``: a page built later, 0.8.x)."""

        row_height = table_row_height(font_size, row_height_mode)
        # 0.8.35 (part QA): a table built later (a chart card's, on first show) takes it too.
        self._window.setProperty(TABLE_ROW_HEIGHT_PROPERTY, row_height)
        for table in (self._window if root is None else root).findChildren(QTableView):
            set_row_height(table, row_height)
