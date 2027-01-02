"""Every Settings control, built once and owned here.

``SettingsControls`` builds the eight tabs the Settings workspace lays out
(``SettingsTabFactories``: Library, Fingerprinting, Providers, Naming, Artwork, Integrations,
Safety, Appearance and diagnostics) and keeps each control as its attribute
(``window.settings_controls.plex_library_setting``); ``SettingsWorkspace`` regroups the rows into
its task groups. It also owns the folder choosers, the fingerprint tool's availability and
the settings groups whose rows sit on several forms. Deferred groups place metadata in one
source form and construct the editors only when their Settings category is opened.

Loading the controls from the settings, reading them back and saving live in
``settings_form.py``; the backup, maintenance, cache and Plex controllers update their status
labels here. No setting is read or written by this module except through the controls' initial
values.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.mka_names import settings_note as matroska_settings_note
from beatneat.application.sound_recipes import SoundRecipes
from beatneat.config import UserSettings
from beatneat.db.engine import database_path_of
from beatneat.domain.credential_test import CredentialProvider, CredentialTestRequest
from beatneat.optional_addons import addon_available
from beatneat.providers.acoustid import (
    ACOUSTID_APPLICATION_KEY_LABEL,
    ACOUSTID_APPLICATION_KEY_LINK,
    ACOUSTID_APPLICATION_KEY_URL,
    ACOUSTID_USER_KEY_DESCRIPTION,
    ACOUSTID_USER_KEY_LABEL,
)
from beatneat.providers.acoustid_keys import packaged_application_key_state
from beatneat.providers.credentials import keyring_target
from beatneat.providers.lastfm_top_tags import (
    LASTFM_API_TERMS_URL,
    LASTFM_ARTWORK_WARNING,
    LASTFM_PERSONAL_USE,
)
from beatneat.ui import messages_acoustid_link as link
from beatneat.ui import messages_full_auto as auto
from beatneat.ui import messages_settings as batches
from beatneat.ui import messages_write_safety as safety
from beatneat.ui import review_messages as words
from beatneat.ui.accuracy_engine_settings import ROWS as ACCURACY_ENGINE_ROWS
from beatneat.ui.accuracy_engine_settings import AccuracyEngineSettingsGroup
from beatneat.ui.accuracy_evidence_settings import ROWS as ACCURACY_EVIDENCE_ROWS
from beatneat.ui.accuracy_evidence_settings import AccuracyEvidenceSettingsGroup
from beatneat.ui.addon_setup import open_addon_setup
from beatneat.ui.ai_app_settings import AiAppSettings
from beatneat.ui.ai_evidence_settings import AiEvidenceSettingsGroup
from beatneat.ui.album_choice_settings import (
    AlbumChoiceSettingsGroup,
    AlbumSelectionSettingsGroup,
)
from beatneat.ui.albums_settings import AlbumsSettingsGroup
from beatneat.ui.appearance import THEME_SWITCH_CHOICES
from beatneat.ui.application_appearance_settings import (
    ApplicationAppearanceSettingsGroup,
    BatchPreviewSettingsGroup,
)
from beatneat.ui.artist_naming_settings import ArtistNamingSettingsGroup
from beatneat.ui.artwork_source_settings import ArtworkSourceSettingsGroup
from beatneat.ui.artwork_write_settings import ArtworkWriteSettingsGroup
from beatneat.ui.assistant_settings import AssistantSettingsGroup
from beatneat.ui.audio_trim_settings import AudioTrimSettingsGroup
from beatneat.ui.automation_access_settings import (
    AutomationAccessSettingsGroup,
    TagHistorySettingsGroup,
)
from beatneat.ui.browser_review_settings import BrowserReviewSettingsGroup
from beatneat.ui.cache_space_settings import CacheRetentionSettingsGroup, CacheSpaceSettingsGroup
from beatneat.ui.candidate_artwork_settings import CandidateArtworkSettingsGroup
from beatneat.ui.claude_extension_settings import ClaudeExtensionRow
from beatneat.ui.content_preferences import ContentPreferences
from beatneat.ui.cover_facts_settings import CoverFactsSettingsGroup
from beatneat.ui.cover_followup_settings import (
    ArtworkSinglesSettingsGroup,
    FullAutoCoverSettingsGroup,
    PlexPosterRecheckSettingsGroup,
)
from beatneat.ui.curation_rule_0790_settings import CurationRule0790SettingsGroup
from beatneat.ui.curation_rule_0791_settings import CurationRule0791SettingsGroup
from beatneat.ui.curation_rule_0794_settings import CurationRule0794SettingsGroup
from beatneat.ui.curation_rule_settings import CurationRuleSettingsGroup
from beatneat.ui.database_size import (
    DatabaseCompressionSettingsGroup,
    DatabaseSizeSettingsGroup,
    open_copies_dialog,
    open_make_smaller_dialog,
)
from beatneat.ui.decode_verify_settings import DecodeVerifySettingsGroup
from beatneat.ui.design_system import EnvironmentCard
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SETTINGS_REFERENCE
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.duplicate_copies_settings import DuplicateCopiesSettingsGroup
from beatneat.ui.duplicate_quality_settings import DuplicateQualitySettingsGroup
from beatneat.ui.field_policy_settings import FieldPolicySettingsGroup
from beatneat.ui.fingerprint_identity_settings import FingerprintIdentitySettingsGroup
from beatneat.ui.fingerprint_run_settings import (
    FingerprintPreferencesSettingsGroup,
    FingerprintRunSettingsGroup,
)
from beatneat.ui.full_auto_quality_settings import (
    ArtworkEditionSettingsGroup,
    FullAutoExecutionSettingsGroup,
    FullAutoQualitySettingsGroup,
    HeldCoverSettingsGroup,
)
from beatneat.ui.genre_settings import GenreSettingsGroup, lastfm_settings_row
from beatneat.ui.hard_track_settings import HardTrackSettingsGroup
from beatneat.ui.home_settings import HomeSettingsGroup
from beatneat.ui.identification_fix_settings import IdentificationFixSettingsGroup
from beatneat.ui.integrity_settings import IntegritySettingsGroup
from beatneat.ui.library_coverage_settings import (
    LibraryCoverageDisplay,
    LibraryCoverageSettingsGroup,
)
from beatneat.ui.library_scan_defaults_settings import LibraryScanDefaultsSettingsGroup
from beatneat.ui.library_statistics_settings import LibraryStatisticsSettingsGroup
from beatneat.ui.logic_settings import (
    DiscogsSingleSearchSettingsGroup,
    FullAutoSettleSettingsGroup,
    PlexSplitMergeSettingsGroup,
    StoreGraphicSettingsGroup,
)
from beatneat.ui.lossless_conversion_settings import LosslessConversionSettingsGroup
from beatneat.ui.loudness_settings import LoudnessSettingsGroup
from beatneat.ui.media_server_settings import MediaServerSettingsGroup
from beatneat.ui.missing_albums_settings import MissingAlbumsSettingsGroup
from beatneat.ui.mood_settings import MoodSettingsGroup
from beatneat.ui.notices import show_notice
from beatneat.ui.notification_settings import NotificationSettingsGroup
from beatneat.ui.operation_run_settings import OperationRunSettingsGroup
from beatneat.ui.overnight_measure_settings import OvernightMeasureSettingsGroup
from beatneat.ui.parallel_work_settings import ParallelWorkSettingsGroup
from beatneat.ui.path_limit_settings import PathLimitSettingsGroup
from beatneat.ui.path_naming_settings import DISPLAYS as PATH_NAMING_DISPLAYS
from beatneat.ui.path_naming_settings import PathNamingSettingsGroup
from beatneat.ui.planned_batch_settings import PlannedBatchSettingsGroup
from beatneat.ui.plex_artist_repair_settings import PlexArtistRepairSettingsGroup
from beatneat.ui.plex_batch_sync_settings import PlexBatchSyncSettingsGroup
from beatneat.ui.plex_check_settings import PlexCheckSettingsGroup
from beatneat.ui.plex_policy_settings import PlexPolicySettingsGroup
from beatneat.ui.plex_read_retry_settings import PlexReadRetrySettingsGroup
from beatneat.ui.plugin_manager import (
    READ_ONLY as PLUGINS_READ_ONLY,
)
from beatneat.ui.plugin_manager import (
    InstalledPluginsPanel,
    PluginSandboxRow,
    desktop_plugin_service,
)
from beatneat.ui.plugin_settings import PluginSettingsGroup
from beatneat.ui.plugin_settings import installed_note as plugin_installed_note
from beatneat.ui.plugin_settings import isolation_note as plugin_isolation_note
from beatneat.ui.plugin_signing_dialog import ReviewerSigningRow
from beatneat.ui.provider_rate_settings import ProviderRateSettingsGroup
from beatneat.ui.recovery_limit_settings import RecoveryLimitSettingsGroup
from beatneat.ui.recovery_usage_settings import RecoveryUsageSettingsGroup
from beatneat.ui.release_rule_settings import ReleaseRuleSettingsGroup
from beatneat.ui.representative_cover_settings import RepresentativeCoverSettingsGroup
from beatneat.ui.rereview_settings import RereviewSettingsGroup
from beatneat.ui.research_completion_settings import ResearchCompletionSettingsGroup
from beatneat.ui.responsiveness_settings import ResponsivenessSettingsGroup
from beatneat.ui.review_evidence_settings import ReviewEvidenceSettingsGroup
from beatneat.ui.review_reread_settings import ReviewRereadSettingsGroup
from beatneat.ui.reviewer_decision_settings import ReviewerDecisionSettingsGroup
from beatneat.ui.settings_capacity import RecoverySpace
from beatneat.ui.settings_credentials import (
    CHANGE_CREDENTIAL,
    CredentialStatusLabel,
    CredentialTestButton,
    add_credential_status,
    mark_key_control,
)
from beatneat.ui.settings_deferred import (
    DeferredDisplayRow,
    DeferredEditorForm,
    DeferredSettingsGroup,
    DeferredSettingsRows,
    SettingsEditorRow,
    SettingsGroupForm,
)
from beatneat.ui.settings_maintenance import BackupFailure, CategoryLink, task_row
from beatneat.ui.settings_row_label import ROW_DESCRIPTION_PROPERTY
from beatneat.ui.settings_workspace import set_search_terms, settings_form
from beatneat.ui.sound_settings import SoundSettingsGroup
from beatneat.ui.throughput_settings import ThroughputSettingsGroup
from beatneat.ui.tranche_settings import TrancheSettingsGroup
from beatneat.ui.update_checks import (
    DiagnosticsPreferencesSettingsGroup,
    UpdateCheckSettingsGroup,
    schedule_text,
)
from beatneat.ui.v0795_settings import (
    CurationRule0795SettingsGroup,
    RuleConflictSettingsGroup,
    SqliteSettingsGroup,
    _ComboRows,
)
from beatneat.ui.v0796a_settings import (
    ContradictionAudit0796aSettingsGroup,
    CurationRule0796aSettingsGroup,
)
from beatneat.ui.v0796b_settings import (
    NonMusicContentSettingsGroup,
    PlexRegroupSettingsGroup,
    RepresentativeCoverKeywordSettingsGroup,
    ShortClipFingerprintSettingsGroup,
)
from beatneat.ui.v0796c_settings import GroupProcessingSettingsGroup
from beatneat.ui.v0797a_settings import WritePath0797aSettingsGroup
from beatneat.ui.v0797b_settings import PartB0797SettingsGroup
from beatneat.ui.v0798a_settings import PartA0798SettingsGroup
from beatneat.ui.v0798b_settings import PartB0798SettingsGroup
from beatneat.ui.v0799_settings import V0799SettingsGroup
from beatneat.ui.v08xc_settings import V08XCSettingsGroup
from beatneat.ui.v08xy_settings import V08XYSettingsGroup
from beatneat.ui.v0800_settings import V0800SettingsGroup
from beatneat.ui.v0801_settings import V0801SettingsGroup
from beatneat.ui.v0837la_settings import V0837LASettingsGroup
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_widgets import ShowWatcher
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.write_safety_panel import WriteSafetyPanel
from beatneat.ui.write_safety_settings import (
    FileWritePolicySettingsGroup,
    ReviewerValuesSettingsGroup,
    TagEditorSettingsGroup,
    WriteSafetySettingsGroup,
)
from beatneat.ui.writer_handover_settings import WriterHandoverRow

if TYPE_CHECKING:
    from beatneat.installer.desktop_program import ProgramName
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.maintenance_controller import CacheSpaceDisplay
    from beatneat.ui.program_download import ProgramRow


_CACHE_SPACE_DISPLAYS = (
    DeferredDisplayRow("cacheSpaceStatusLabel", "Cache space", "Provider cache size."),
    DeferredDisplayRow(
        "diskFreePercentIndicator",
        "Disk free",
        "Free space on the volume that stores the application cache.",
    ),
)


class _LastfmArtworkCheckBox(WrappingCheckBox):
    """Ask before a person enables covers, never when loading or saving their choice."""

    def nextCheckState(self) -> None:
        if not self.isChecked():
            message = show_notice("box", self.window())
            message.setIcon(QMessageBox.Icon.Warning)
            message.setWindowTitle("Get covers from Last.fm?")
            message.setTextFormat(Qt.TextFormat.RichText)
            message.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            message.ensurePolished()
            accent = theme_tokens(message)["accent2"]
            message.setText(
                f"<p>{LASTFM_ARTWORK_WARNING}</p><p>{LASTFM_PERSONAL_USE}</p>"
                f'<p><a href="{LASTFM_API_TERMS_URL}" style="color: {accent}">'
                "Last.fm API terms</a></p>"
                "<p>Switch on Last.fm covers?</p>"
            )
            yes, cancel = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.Cancel
            message.setStandardButtons(yes | cancel)
            message.setDefaultButton(cancel)
            message.setEscapeButton(cancel)
            answer = message.exec()
            message.deleteLater()
            if answer != yes:
                return
        super().nextCheckState()


class SettingsControls(WindowController):
    """Builds and owns the Settings tabs' controls (one instance per window)."""

    acoustid_credential_status: CredentialStatusLabel
    acoustid_user_key_status: CredentialStatusLabel
    acoustid_user_key_policy: QLabel
    connect_acoustid_account_button: QPushButton
    connect_acoustid_account_action: QAction
    enter_acoustid_key_button: QPushButton
    change_acoustid_key_button: QPushButton
    acoustid_account_link_blocked: QLabel
    plex_credential_status: CredentialStatusLabel

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.content_preferences: ContentPreferences | None = None
        self._program_rows: list[ProgramRow] = []
        self._credential_statuses: dict[str, tuple[QLineEdit, CredentialStatusLabel]] = {}
        self._credential_tests: list[CredentialTestButton] = []
        self._audd_status: CredentialStatusLabel | None = None
        self._audd_available = False
        self._coverage_editors: LibraryCoverageSettingsGroup | None = None
        self._provider_rate_editors: ProviderRateSettingsGroup | None = None
        self._deezer_silent_since: datetime | None = None
        self._held_cover_editors: HeldCoverSettingsGroup | None = None
        self._appearance_editors: ApplicationAppearanceSettingsGroup | None = None
        self._rule_conflict_editors: RuleConflictSettingsGroup | None = None
        self._latest_rule_conflict_settings: UserSettings | None = None

    def _add_credential_test(
        self,
        layout: QBoxLayout,
        status: CredentialStatusLabel,
        label: str,
        provider: CredentialProvider | Callable[[], CredentialProvider],
        *,
        reference: tuple[str, QLineEdit] | None = None,
        overrides: Callable[[], dict[str, object]] | None = None,
        saved_address: tuple[str, QLineEdit] | None = None,
        switch: tuple[str, QCheckBox] | None = None,
        check_connection_when: Callable[[], bool] | None = None,
    ) -> CredentialTestButton:
        def snapshot() -> tuple[UserSettings, CredentialProvider]:
            from beatneat.application.credential_test import SAFE_MODE_OFF, network_block

            current = self._window._user_settings
            selected = provider() if callable(provider) else provider
            if self._window._safe_mode:
                raise ValueError(SAFE_MODE_OFF)
            # A test follows the network rule of the feature that uses the key
            # (application/credential_test.network_block): the saved switch decides, and one
            # turned off in the unsaved draft blocks the test as well.
            changes = overrides() if overrides is not None else {}
            changes["online_lookup_enabled"] = (
                current.online_lookup_enabled and self.online_lookup_setting.isChecked()
            )
            if switch is not None:
                field, box = switch
                changes[field] = bool(getattr(current, field)) and box.isChecked()
            if network_block(current.model_copy(update=changes), selected) is not None:
                return current.model_copy(update=changes), selected
            if saved_address is not None and selected in {"plex", "openai_compatible"}:
                field, address_edit = saved_address
                if address_edit.text().strip().rstrip("/") != getattr(current, field):
                    raise ValueError("Save the server address in Settings before testing the key.")
            if reference is not None:
                field, edit = reference
                changes[field] = edit.text().strip() or None
            return current.model_copy(update=changes), selected

        def ready() -> bool:
            return (check_connection_when is None or check_connection_when()) and (
                reference is None or keyring_target(reference[1].text().strip()) is not None
            )

        button = CredentialTestButton(
            status, label, snapshot, ready=ready, check_connection=check_connection_when is not None
        )
        layout.addWidget(button)
        self._credential_tests.append(button)
        self.online_lookup_setting.toggled.connect(button.reset)
        if reference is not None:

            def clear_previous_reference(_text: str) -> None:
                status.set_available(False)
                button.reset()

            reference[1].textChanged.connect(clear_previous_reference)
        if saved_address is not None:
            saved_address[1].textChanged.connect(button.reset)
        if switch is not None:
            switch[1].toggled.connect(button.reset)
        return button

    def shutdown(self) -> None:
        for button in self._credential_tests:
            button.reset()
        self.ai_app_settings.close()

    def _build_hard_track_settings(self, settings: UserSettings) -> HardTrackSettingsGroup:
        group = HardTrackSettingsGroup(settings)
        controls = group.recognition
        self._audd_status = controls.status
        controls.status.set_available(self._audd_available)
        self._add_credential_test(controls.key_actions, controls.status, "AudD", "audd")
        return group

    def _build_assistant_settings(self, settings: UserSettings) -> AssistantSettingsGroup:
        group = AssistantSettingsGroup(
            settings, on_key_changed=self._window.assistant_hooks.assistant_key_changed
        )
        self._add_credential_test(
            group.key_layout,
            group.key_status,
            "Assistant",
            lambda: (
                CredentialTestRequest.model_validate({"provider": group.chosen_provider}).provider
            ),
            saved_address=("assistant_endpoint_url", group.endpoint),
            switch=("assistant_enabled", group.enabled),
        )
        return group

    def _open_duplicate_exclusions(self) -> None:
        from beatneat.ui.duplicate_exclusions_dialog import DuplicateExclusionsDialog

        def changed() -> None:
            controller = getattr(self._window, "duplicates_controller", None)
            if controller is not None:
                controller.refresh_after_scan()

        DuplicateExclusionsDialog(self._window, changed=changed).open()

    def _settings_form(self, object_name: str) -> tuple[QWidget, QFormLayout]:
        return settings_form(object_name)

    def _plugin_service(self) -> Any:
        """0.8.62: the desktop's plugin service over this window's database (off the GUI
        thread only: ui/plugin_manager.py calls it on its worker)."""

        return desktop_plugin_service(self._window._session_factory)

    def _open_plugin_run(self, plugin: Mapping[str, Any]) -> object:
        """Settings > Plugins > Installed plugins > Run… (0.8.62, phase 5 part 2): the main
        window's Run a plugin (ui/plugin_run_dialog), whose run outlives Settings."""

        wiring = getattr(self._window, "tools_wiring", None)
        runs = getattr(wiring, "plugin_runs", None)
        return None if runs is None else runs.open(plugin)

    def _plugin_writes_blocked(self) -> str:
        """Why this window may not change plugins now (empty while it writes the database)."""

        state = getattr(self._window, "database_writer_state", "ready")
        return "" if state == "ready" else PLUGINS_READ_ONLY

    def _saved_recipes(self) -> list[tuple[str, str]]:
        """0.9.11: the recipes of the Sound workshop, by their id and name."""

        with self._window._session_factory() as session:
            return [(one.recipe_id, one.name) for one in SoundRecipes(session).list()]

    def _add_settings_group[Editor: SettingsGroupForm](
        self,
        form: QFormLayout,
        factory: Callable[[UserSettings], Editor],
        *keys: str,
        search_terms: Mapping[str, tuple[str, ...]] | None = None,
        displays: tuple[DeferredDisplayRow, ...] = (),
    ) -> Editor | DeferredSettingsGroup:
        settings = self._window._user_settings
        group: Editor | DeferredSettingsGroup
        if self._window._defer_startup_work:
            prefixes = tuple(key for key in keys if key.endswith("_"))
            fields = tuple(
                reference.field
                for reference in SETTINGS_REFERENCE
                if reference.field in keys or reference.field.startswith(prefixes)
            )
            group = DeferredSettingsGroup(
                settings, (DeferredEditorForm(fields, factory, search_terms, displays=displays),)
            )
        else:
            group = factory(settings)
        group.add_rows(form)
        return group

    def _add_combo_settings_group[Editor: _ComboRows](
        self,
        form: QFormLayout,
        factory: type[Editor],
        *,
        legacy_rows: Callable[[Editor, QFormLayout], None] | None = None,
    ) -> Editor | DeferredSettingsGroup:
        return self._add_partitioned_settings_group(
            form, factory, factory.rows, factory.search_prefix, legacy_rows=legacy_rows
        )

    def _add_partitioned_settings_group[Editor: SettingsGroupForm](
        self,
        form: QFormLayout,
        factory: Callable[[UserSettings, tuple[str, ...] | None], Editor],
        rows: Iterable[SettingsEditorRow],
        search_prefix: tuple[str, ...],
        *,
        legacy_rows: Callable[[Editor, QFormLayout], None] | None = None,
    ) -> Editor | DeferredSettingsGroup:
        settings = self._window._user_settings
        if not self._window._defer_startup_work:
            editors = factory(settings, None)
            if legacy_rows is None:
                editors.add_rows(form)
            else:
                legacy_rows(editors, form)
            return editors

        by_category: dict[str, list[str]] = {}
        search_terms: dict[str, tuple[str, ...]] = {}
        for row in rows:
            category = SETTINGS_BY_FIELD[row.field].group
            by_category.setdefault(category, []).append(row.field)
            if row.terms:
                search_terms[row.field] = (*search_prefix, *row.terms)
        partitions: list[DeferredEditorForm] = []
        for names in by_category.values():
            fields = tuple(names)

            def build(settings: UserSettings, selected: tuple[str, ...] = fields) -> Editor:
                return factory(settings, selected)

            partitions.append(
                DeferredEditorForm(
                    fields,
                    build,
                    {field: search_terms[field] for field in fields if field in search_terms},
                )
            )
        deferred = DeferredSettingsGroup(settings, tuple(partitions))
        deferred.add_rows(form)
        return deferred

    def refresh_acoustid_key_choices(self) -> None:
        """One path to change a stored key, both entry choices when it is missing."""
        stored = self.acoustid_user_key_status.test_available
        settings = self._window._user_settings
        self.acoustid_user_key_policy.setVisible(
            not stored and settings.online_lookup_enabled and settings.acoustid_enabled
        )
        self.connect_acoustid_account_button.setVisible(not stored)
        self.enter_acoustid_key_button.setVisible(not stored)
        self.change_acoustid_key_button.setVisible(stored)

    def show_credential_rejections(self, rejected: Mapping[str, object]) -> tuple[str, ...]:
        """Reflect the existing provider-health snapshot in the rows and category rail."""

        personal = rejected.get("acoustid") == 6
        states = (
            (self.acoustid_credential_status, "acoustid" in rejected and not personal),
            (self.acoustid_user_key_status, personal),
            (self.discogs_research_credential_status, "discogs" in rejected),
            (self.plex_credential_status, "plex" in rejected),
        )
        for label, refused in states:
            label.set_rejected(refused)
        groups = []
        if {"acoustid", "discogs"} & rejected.keys():
            groups.append("identification")
        if "plex" in rejected:
            groups.append("plex")
        return tuple(groups)

    def show_credential_availability(self, availability: Mapping[str, object]) -> None:
        for name, (reference, status) in self._credential_statuses.items():
            item = availability.get(name)
            if isinstance(item, tuple) and len(item) == 2 and item[0] == reference.text().strip():
                status.set_available(bool(item[1]))
        self.media_server_settings.show_credential_availability(availability)
        audd = availability.get("audd")
        if isinstance(audd, tuple) and len(audd) == 2:
            self._audd_available = bool(audd[1])
            if self._audd_status is not None:
                self._audd_status.set_available(self._audd_available)

    def build_library_tab(self) -> QWidget:
        tab, form = self._settings_form("librarySettingsTab")
        self.environment_card = EnvironmentCard()
        self.environment_card.setup_requested.connect(
            self._window.navigation_controller.show_setup_checklist
        )
        self.environment_card.setToolTip(
            "Detected prerequisites, with the guided setup (Open setup guide)."
        )
        form.addRow("Environment and setup", self.environment_card)
        self.default_library_location_setting: QLineEdit = QLineEdit(
            self._window._user_settings.default_library_location or ""
        )
        self.default_library_location_setting.setObjectName("defaultLibraryLocationEdit")
        self.default_library_location_setting.setPlaceholderText(
            "Local folder or UNC share, for example \\\\server\\music"
        )
        self.default_library_location_setting.setClearButtonEnabled(True)
        location_row = QWidget()
        location_layout = QHBoxLayout(location_row)
        location_layout.setContentsMargins(0, 0, 0, 0)
        location_layout.setSpacing(8)
        location_layout.addWidget(self.default_library_location_setting, 1)
        default_location_browse = QPushButton("Browse…")
        default_location_browse.setObjectName("browseDefaultLibraryLocationButton")
        default_location_browse.clicked.connect(self._choose_default_library_location)
        location_layout.addWidget(default_location_browse)
        form.addRow("Default location", location_row)
        self.library_scan_defaults: LibraryScanDefaultsSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                LibraryScanDefaultsSettingsGroup,
                *(row.field for row in LibraryScanDefaultsSettingsGroup.rows),
            )
        )
        # 0.7.88 (part A): the library coverage (ui/library_coverage_settings.py).
        coverage_terms = LibraryCoverageSettingsGroup.search_terms
        self.library_coverage_settings: LibraryCoverageSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                self._build_library_coverage_editors,
                *coverage_terms,
                search_terms=coverage_terms,
                displays=LibraryCoverageSettingsGroup.displays,
            )
        )
        # 0.8.4 part C: the library statistics history (ui/library_statistics_settings.py).
        self.library_statistics_settings: LibraryStatisticsSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                LibraryStatisticsSettingsGroup,
                "library_statistics_retention",
            )
        )
        # 0.8.14: the cover facts (ui/cover_facts_settings.py).
        self.cover_facts_settings: CoverFactsSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                CoverFactsSettingsGroup,
                CoverFactsSettingsGroup.rows,
                CoverFactsSettingsGroup.search_prefix,
            )
        )
        # 0.8.35 (part QD): worker processes and the share's read lanes
        # (ui/parallel_work_settings.py).
        self.parallel_work_settings: ParallelWorkSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                lambda settings: ParallelWorkSettingsGroup(
                    settings, compare=lambda: self._window.settings_form.compare_workloads()
                ),
                "nas_read_lanes",
                "worker_processes",
                displays=(
                    DeferredDisplayRow(
                        "workloadPreview",
                        words.WORKLOAD.text,
                        "Quiet Balanced Fast presets",
                        caption=words.WORKLOAD,
                    ),
                ),
            )
        )
        # 0.8.37 (part RP): the Full decode check (ui/decode_verify_settings.py).
        self.decode_verify_settings: DecodeVerifySettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(form, DecodeVerifySettingsGroup, "decode_verify_")
        )
        self.loudness_settings: LoudnessSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form, LoudnessSettingsGroup, "loudness_tags_", "audio_leveling_"
            )
        )
        # 0.9.11: the Sound workshop (ui/sound_settings.py).
        self.sound_settings: SoundSettingsGroup | DeferredSettingsGroup = self._add_settings_group(
            form, lambda settings: SoundSettingsGroup(settings, self._saved_recipes), "sound_"
        )
        # 0.9.1: Trim song starts and ends (ui/audio_trim_settings.py).
        self.audio_trim_settings: AudioTrimSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(form, AudioTrimSettingsGroup, "audio_trim_")
        )
        self.full_auto_execution_settings: (
            FullAutoExecutionSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            self._auto_editors,
            *(row.field for row in FullAutoExecutionSettingsGroup.rows),
        )
        # 0.8.x (unreleased; part C): a kept album's proposal after an identity-only write.
        self.v08xc_settings: V08XCSettingsGroup | DeferredSettingsGroup = (
            self._add_combo_settings_group(
                form, V08XCSettingsGroup, legacy_rows=V08XCSettingsGroup.add_full_auto_rows
            )
        )
        # 0.7.65: a held track's reviewed cover, cover only.
        self.held_cover_settings: HeldCoverSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form, self._build_held_cover_editors, "full_auto_reviewed_cover_on_held_tracks"
            )
        )
        # 0.7.69: reviewed covers, VA originals, compilation albums, singles
        # (ui/full_auto_quality_settings.py).
        self.full_auto_quality_settings: FullAutoQualitySettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                FullAutoQualitySettingsGroup,
                FullAutoQualitySettingsGroup.rows,
                FullAutoQualitySettingsGroup.search_prefix,
            )
        )
        # 0.7.83: reviewed-cover size and the held-row re-review's holds
        # (ui/rereview_settings.py).
        self.rereview_settings: RereviewSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                RereviewSettingsGroup,
                RereviewSettingsGroup.rows,
                RereviewSettingsGroup.search_prefix,
            )
        )
        # 0.7.94 (part A): large Cover Art Archive originals and the cover-retry check
        # (ui/throughput_settings.py).
        self.throughput_settings: ThroughputSettingsGroup | DeferredSettingsGroup
        if self._window._defer_startup_work:
            self.throughput_settings = self._add_combo_settings_group(form, ThroughputSettingsGroup)
        else:
            self.throughput_settings = ThroughputSettingsGroup(self._window._user_settings)
            self.throughput_settings.add_cover_rows(form)
        # 0.7.96 part C (P3-1): pinned covers from the stored copy.
        self.group_processing_settings: GroupProcessingSettingsGroup | DeferredSettingsGroup
        if self._window._defer_startup_work:
            self.group_processing_settings = self._add_partitioned_settings_group(
                form, GroupProcessingSettingsGroup, GroupProcessingSettingsGroup.rows, ()
            )
        else:
            self.group_processing_settings = GroupProcessingSettingsGroup(
                self._window._user_settings
            )
            self.group_processing_settings.add_cover_rows(form)
        # 0.7.94 part B (A8, A9): the fingerprint identity check and the alignment
        # window (ui/fingerprint_identity_settings.py).
        self.fingerprint_identity_settings: (
            FingerprintIdentitySettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            FingerprintIdentitySettingsGroup,
            "fingerprint_alignment_max_seconds",
            "identity_fingerprint_conflict",
        )
        # 0.7.70: the durable reviewer decisions (ui/reviewer_decision_settings.py).
        self.reviewer_decision_settings: ReviewerDecisionSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                ReviewerDecisionSettingsGroup,
                "reviewer_decision_",
                "reviewer_decisions_",
            )
        )
        # 0.7.70: covers without a candidate, compilation sleeves as folder art
        # (ui/cover_followup_settings.py).
        self.full_auto_cover_settings: FullAutoCoverSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                FullAutoCoverSettingsGroup,
                "full_auto_cover_only_without_candidate",
                "full_auto_quarantine_compilation_folder_art",
            )
        )
        # 0.7.71: live and remix sources, the album-folder size of Verified correct as is
        # (ui/logic_settings.py).
        self.full_auto_settle_settings: FullAutoSettleSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                FullAutoSettleSettingsGroup,
                "full_auto_album_folder_min_tracks",
                "full_auto_keep_live_remix_sources",
            )
        )
        self.album_selection_settings: AlbumSelectionSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                AlbumSelectionSettingsGroup,
                *(row.field for row in AlbumSelectionSettingsGroup.rows),
            )
        )
        # 0.7.55: reviewer values for never-identified tracks (ui/write_safety_settings.py).
        self.reviewer_values_settings: ReviewerValuesSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                ReviewerValuesSettingsGroup,
                "approve_values_without_research",
                "review_garbled_letters",
                "tag_import_blank_cells",
            )
        )
        # 0.7.42: WAV/SHN -> FLAC conversion (ui/lossless_conversion_settings.py).
        self.lossless_conversion_settings: (
            LosslessConversionSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            lambda settings: LosslessConversionSettingsGroup(
                settings, program_row=partial(self._program_row, "ffmpeg")
            ),
            "conversion_",
            "ffmpeg_executable",
            "flac_compression_level",
            "lossless_",
            "wav_",
            # 0.8.62: matroska_ffmpeg_names and matroska_rename_to_mka.
            "matroska_",
        )
        self.mood_settings: MoodSettingsGroup | DeferredSettingsGroup = self._add_settings_group(
            form, MoodSettingsGroup, "mood_"
        )
        # 0.8.64: measure mood, tempo and key overnight (ui/overnight_measure_settings.py).
        self.overnight_measure_settings: OvernightMeasureSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form, OvernightMeasureSettingsGroup, "overnight_measure", "overnight_measure_"
            )
        )
        # 0.7.97 part B (ruling dj): MPEG Layer II under an .mp3 name.
        self.part_b_0797_settings: PartB0797SettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                PartB0797SettingsGroup,
                PartB0797SettingsGroup.rows,
                PartB0797SettingsGroup.search_prefix,
                legacy_rows=PartB0797SettingsGroup.add_library_rows,
            )
        )
        # 0.8.x (unreleased; part C): files whose content is another format than their name.
        if isinstance(self.v08xc_settings, V08XCSettingsGroup):
            self.v08xc_settings.add_library_rows(form)
        # 0.7.98 part B: lost and unsupported audio, the manifest, duplicates.
        self.part_b_0798_settings: PartB0798SettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                PartB0798SettingsGroup,
                PartB0798SettingsGroup.rows,
                PartB0798SettingsGroup.search_prefix,
                legacy_rows=PartB0798SettingsGroup.add_library_rows,
            )
        )
        # 0.8.37 part QX: the scheduled manifest check and the comparison with backup copies
        # (ui/integrity_settings.py).
        from beatneat.ui.tool_defaults import ToolDefaults

        self.tool_defaults = self._add_partitioned_settings_group(
            form, ToolDefaults, ToolDefaults.rows, ()
        )
        self.integrity_settings: IntegritySettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form, IntegritySettingsGroup, IntegritySettingsGroup.rows, ()
            )
        )
        # 0.8.1: the RIFF-wrapped MP3 repair offer.
        self.v0801_settings: V0801SettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                V0801SettingsGroup,
                V0801SettingsGroup.rows,
                V0801SettingsGroup.search_prefix,
                legacy_rows=V0801SettingsGroup.add_library_rows,
            )
        )
        # 0.7.61: Library > Duplicates (ui/duplicate_copies_settings.py).
        self.duplicate_copies_settings: DuplicateCopiesSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                lambda settings: DuplicateCopiesSettingsGroup(
                    settings, open_exclusions=self._open_duplicate_exclusions
                ),
                "duplicate_copies_acoustic_match",
                "duplicate_copies_album_scope",
                "duplicate_copies_carry_metadata",
                "duplicate_copies_carry_skip_compilations",
                "duplicate_copies_collect_steps",
                "duplicate_copies_compact_threshold",
                "duplicate_copies_compare_after_scan",
                "duplicate_copies_duration_tolerance_seconds",
                "duplicate_copies_keep_",
                "duplicate_copies_location_priority",
                "duplicate_copies_max_hashed_gb",
                "duplicate_copies_offer_album_override",
                "duplicate_copies_other_mix",
                "duplicate_copies_pattern_pilot_groups",
                "duplicate_copies_playlist_target",
                "duplicate_copies_prefer_fitting_folders",
                "duplicate_copies_quality_order",
                "duplicate_copies_rank_sync_backups_last",
                "duplicate_copies_recording_proof",
                "duplicate_copies_remember_exclusions",
                "duplicate_copies_required_proof",
                "duplicate_copies_sound_workshop",
                "duplicate_copies_video_tracks",
                "duplicate_copies_whole_album_min_tracks",
                "duplicate_reaudit_",
                displays=(
                    DeferredDisplayRow(
                        "duplicateExclusionsOpen",
                        "Saved pairs",
                        "Review pairs marked Not duplicates.",
                    ),
                ),
            )
        )
        # 0.7.98 part A: a removed duplicate's user data (ui/v0798a_settings.py).
        self.part_a_0798_settings: PartA0798SettingsGroup | DeferredSettingsGroup = (
            self._add_combo_settings_group(form, PartA0798SettingsGroup)
        )
        # 0.7.99: the user-data audit's and restore's performance.
        self.v0799_settings: V0799SettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                V0799SettingsGroup,
                V0799SettingsGroup.rows,
                V0799SettingsGroup.search_prefix,
                legacy_rows=V0799SettingsGroup.add_library_rows,
            )
        )
        # 0.8.0: the duplicates audit's album scope, standing and outage
        # refusals, the receipts and the stale-report headline.
        self.v0800_settings: V0800SettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                V0800SettingsGroup,
                V0800SettingsGroup.rows,
                V0800SettingsGroup.search_prefix,
                legacy_rows=V0800SettingsGroup.add_library_rows,
            )
        )
        # 0.7.88 part B: the detailed duplicate-quality model and the audio-quality analysis
        # (ui/duplicate_quality_settings.py).
        self.duplicate_quality_settings: DuplicateQualitySettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                DuplicateQualitySettingsGroup,
                "duplicate_copies_analysis_",
                "duplicate_copies_quality_bitrate_band_percent",
                "duplicate_copies_quality_clipping_per_minute",
                "duplicate_copies_quality_codec_equivalence",
                "duplicate_copies_quality_dr_margin_db",
                "duplicate_copies_quality_factors",
                "duplicate_copies_quality_model",
                "duplicate_copies_quality_quiet_margin_lu",
                "duplicate_copies_quality_remaster",
                "duplicate_copies_quality_vbr_",
                "duplicate_copies_repair_",
                "duplicate_copies_repairable_defects",
                "duplicate_copies_transcode_sensitivity",
                "lossy_origin_duplicate_ranking",
            )
        )
        # 0.7.82 part B: tool-planned batches (ui/planned_batch_settings.py).
        self.planned_batch_settings: PlannedBatchSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                PlannedBatchSettingsGroup,
                PlannedBatchSettingsGroup.rows,
                PlannedBatchSettingsGroup.search_prefix,
            )
        )
        # 0.7.94 (part A): the overlapped Plex tail and the preview's identity reuse.
        if isinstance(self.throughput_settings, ThroughputSettingsGroup):
            self.throughput_settings.add_full_auto_rows(form)
        library_write_policy = QLabel(
            "Review-approved tags, paths, and artwork: verified backup, atomic promotion, and undo."
        )
        library_write_policy.setObjectName("libraryWritePolicyNote")
        library_write_policy.setWordWrap(True)
        form.addRow("Write policy", library_write_policy)
        return tab

    @Slot()
    def _build_held_cover_editors(self, settings: UserSettings) -> HeldCoverSettingsGroup:
        editors = HeldCoverSettingsGroup(settings)
        enabled = self.full_auto_execution_settings.values()["full_auto_processing_enabled"]
        editors.set_full_auto_enabled(bool(enabled))
        self._held_cover_editors = editors
        return editors

    def _auto_editors(self, settings: UserSettings) -> FullAutoExecutionSettingsGroup:
        from beatneat.ui.full_auto_setup import ask

        editors = FullAutoExecutionSettingsGroup(settings, self._update_held_cover)
        switch = cast(QCheckBox, editors.field_widgets()["full_auto_processing_enabled"])

        def setup(checked: bool) -> None:
            if checked and not ask(self._window):
                switch.setChecked(False)

        switch.clicked.connect(setup)
        return editors

    def _update_held_cover(self, enabled: bool) -> None:
        if self._held_cover_editors is not None:
            self._held_cover_editors.set_full_auto_enabled(enabled)

    def set_full_auto_settings(self, settings: UserSettings) -> None:
        self.full_auto_execution_settings.set_values(settings)
        self.held_cover_settings.set_values(settings)
        self._update_held_cover(settings.full_auto_processing_enabled)

    @staticmethod
    def _built_editor[Editor: QWidget](
        widgets: Mapping[str, QWidget], field: str, kind: type[Editor]
    ) -> Editor:
        control = widgets.get(field)
        if not isinstance(control, kind):
            raise AttributeError(f"The {field} editor is constructed when its category opens.")
        return control

    @property
    def full_auto_processing_setting(self) -> QCheckBox:
        return self._built_editor(
            self.full_auto_execution_settings.field_widgets(),
            "full_auto_processing_enabled",
            QCheckBox,
        )

    @property
    def confirm_full_auto_processing_setting(self) -> QCheckBox:
        return self._built_editor(
            self.full_auto_execution_settings.field_widgets(),
            "confirm_full_auto_processing",
            QCheckBox,
        )

    @property
    def full_auto_moderate_evidence_setting(self) -> QComboBox:
        return self._built_editor(
            self.full_auto_execution_settings.field_widgets(),
            "full_auto_moderate_evidence",
            QComboBox,
        )

    @property
    def full_auto_reviewed_cover_on_hold_setting(self) -> QCheckBox:
        return self._built_editor(
            self.held_cover_settings.field_widgets(),
            "full_auto_reviewed_cover_on_held_tracks",
            QCheckBox,
        )

    def _build_library_coverage_editors(
        self, settings: UserSettings
    ) -> LibraryCoverageSettingsGroup:
        scan = self._window.scan_controller
        editors = LibraryCoverageSettingsGroup(settings, scan.library_coverage_display)
        editors.setParent(self._window)
        editors.check_requested.connect(scan.toggle_library_coverage_audit)
        editors.moved_requested.connect(scan.open_moved_folder)
        self._coverage_editors = editors
        return editors

    def _build_provider_rate_editors(self, settings: UserSettings) -> ProviderRateSettingsGroup:
        editors = ProviderRateSettingsGroup(settings, self._deezer_silent_since)
        self._provider_rate_editors = editors
        return editors

    def show_deezer_silence(self, since: datetime | None) -> None:
        """Since when Deezer has refused everything (read with the providers' keys)."""

        self._deezer_silent_since = since
        if self._provider_rate_editors is not None:
            self._provider_rate_editors.show_deezer_silence(since)

    def render_library_coverage(self, display: LibraryCoverageDisplay) -> None:
        if self._coverage_editors is not None:
            self._coverage_editors.show_audit(display)

    def _choose_default_library_location(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self._window,
            "Choose default library location",
            self.default_library_location_setting.text().strip(),
        )
        if selected:
            self.default_library_location_setting.setText(selected)

    def _program_row(
        self, name: ProgramName, edit: QLineEdit, status: Callable[[], None]
    ) -> QWidget:
        from beatneat.ui.program_download import ProgramRow

        row = ProgramRow(self._window, name, edit, status, self._window._data_dir)
        self._program_rows.append(row)
        return row

    def refresh_program_controls(self) -> None:
        for row in self._program_rows:
            row.refresh()

    def build_fingerprint_tab(self) -> QWidget:
        tab, form = self._settings_form("fingerprintingSettingsTab")
        self.fingerprint_executable_setting: QLineEdit = QLineEdit(
            self._window._user_settings.fingerprint_executable
        )
        self.fingerprint_executable_setting.setObjectName("fingerprintExecutableEdit")
        self.fingerprint_executable_setting.setPlaceholderText(
            "fpcalc or an absolute executable path"
        )
        form.addRow(
            "fpcalc executable",
            self._program_row(
                "fpcalc", self.fingerprint_executable_setting, self.refresh_fingerprint_availability
            ),
        )
        self.fingerprint_preferences_settings: (
            FingerprintPreferencesSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            FingerprintPreferencesSettingsGroup,
            *(row.field for row in FingerprintPreferencesSettingsGroup.rows),
        )
        # 0.7.87: library.fingerprint.missing (ui/fingerprint_run_settings.py).
        self.fingerprint_run_settings: FingerprintRunSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                FingerprintRunSettingsGroup,
                "fingerprint_run_",
                "fingerprint_skip_folders",
            )
        )
        # 0.7.96 part B: clips under 30 s and under 3 s (ui/v0796b_settings.py).
        self.short_clip_fingerprint_settings: (
            ShortClipFingerprintSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            ShortClipFingerprintSettingsGroup,
            "fingerprint_short_clip_containment",
            "fingerprint_too_short",
        )
        # 0.7.97 part A: the decode fallback and the windowed comparison.
        self.write_path_0797a_settings: WritePath0797aSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                WritePath0797aSettingsGroup,
                WritePath0797aSettingsGroup.rows,
                WritePath0797aSettingsGroup.search_prefix,
                legacy_rows=WritePath0797aSettingsGroup.add_fingerprint_rows,
            )
        )
        # 0.8.x (unreleased; part Y): an older engine's fingerprint failures.
        self.v08xy_settings: V08XYSettingsGroup | DeferredSettingsGroup = (
            self._add_combo_settings_group(
                form, V08XYSettingsGroup, legacy_rows=V08XYSettingsGroup.add_fingerprint_rows
            )
        )
        self.chromaprint_status_label = QLabel()
        self.chromaprint_status_label.setObjectName("chromaprintStatusLabel")
        self.chromaprint_status_label.setWordWrap(True)
        form.addRow("Current status", self.chromaprint_status_label)
        self.refresh_fingerprint_availability()
        return tab

    def refresh_fingerprint_availability(self) -> None:
        """Render current local fpcalc availability without claiming work ran."""
        executable = self.fingerprint_executable_setting.text().strip() or "fpcalc"
        try:
            availability = self._window._fingerprint_adapter_factory(executable).availability()
        except Exception:
            self.chromaprint_status_label.setText(
                "Blocked — fpcalc availability could not be determined safely."
            )
            return
        if availability.available:
            resolved = (
                str(availability.executable) if availability.executable is not None else executable
            )
            self.chromaprint_status_label.setText(f"Available — {resolved}")
            return
        reason = availability.reason or "fpcalc is unavailable or unconfigured on this machine."
        self.chromaprint_status_label.setText(f"Blocked — {reason}")

    def build_provider_tab(self) -> QWidget:
        tab, form = self._settings_form("providersSettingsTab")
        self.online_lookup_setting = WrappingCheckBox("Allow online identification requests")
        self.online_lookup_setting.setObjectName("onlineLookupCheckBox")
        self.online_lookup_setting.setChecked(self._window._user_settings.online_lookup_enabled)
        form.addRow(words.SETTINGS_FIELD_ONLINE_LOOKUP_ENABLED(), self.online_lookup_setting)
        self.acoustid_enabled_setting: QCheckBox = WrappingCheckBox(
            "Use AcoustID fingerprint lookup"
        )
        self.acoustid_enabled_setting.setObjectName("acoustidEnabledCheckBox")
        self.acoustid_enabled_setting.setChecked(self._window._user_settings.acoustid_enabled)
        form.addRow("AcoustID", self.acoustid_enabled_setting)
        self.acoustid_credential_setting: QLineEdit = QLineEdit(
            self._window._user_settings.acoustid_credential_ref or ""
        )
        self.acoustid_credential_setting.setObjectName("acoustidCredentialRefEdit")
        self.acoustid_credential_setting.setPlaceholderText("keyring:service/account")
        credential_row = QWidget()
        credential_layout = QHBoxLayout(credential_row)
        credential_layout.setContentsMargins(0, 0, 0, 0)
        credential_layout.setSpacing(8)
        self.acoustid_credential_status = add_credential_status(
            credential_row,
            credential_layout,
            self.acoustid_credential_setting,
            label=ACOUSTID_APPLICATION_KEY_LABEL,
            object_name="acoustidCredentialStatusLabel",
            change_button="storeAcoustidCredentialButton",
        )
        self._credential_statuses["acoustid"] = (
            self.acoustid_credential_setting,
            self.acoustid_credential_status,
        )
        store_credential = QPushButton(CHANGE_CREDENTIAL)
        store_credential.setObjectName("storeAcoustidCredentialButton")
        mark_key_control(store_credential)
        store_credential.setAccessibleName(f"Change the {ACOUSTID_APPLICATION_KEY_LABEL}")
        store_credential.setToolTip(
            "Store the API key of the application you registered at acoustid.org in the "
            "system credential store."
        )
        store_credential.clicked.connect(
            self._window.maintenance_controller._store_acoustid_credential
        )
        credential_layout.addWidget(store_credential)
        self._add_credential_test(
            credential_layout,
            self.acoustid_credential_status,
            "AcoustID application",
            "acoustid",
            reference=("acoustid_credential_ref", self.acoustid_credential_setting),
        )
        # 0.8.61: the page where that key comes from (AcoustID's own name for it).
        register = QPushButton(ACOUSTID_APPLICATION_KEY_LINK, credential_row)
        register.setObjectName("registerAcoustidApplicationButton")
        register.setAccessibleName(f"{ACOUSTID_APPLICATION_KEY_LINK} at acoustid.org")
        register.setToolTip(f"Open {ACOUSTID_APPLICATION_KEY_URL} in your browser.")
        register.setMinimumHeight(24)
        register.clicked.connect(self._window.maintenance_controller.open_acoustid_application_page)
        credential_layout.addWidget(register)

        def show_application_source(reference: str) -> None:
            built_in = not reference.strip() and packaged_application_key_state() == "built_in"
            self.acoustid_credential_status.set_built_in(built_in)
            store_credential.setText("Use my own key…" if built_in else CHANGE_CREDENTIAL)
            store_credential.setAccessibleName(
                "Use my own AcoustID application API key"
                if built_in
                else f"Change the {ACOUSTID_APPLICATION_KEY_LABEL}"
            )
            register.setVisible(not built_in)

        self.acoustid_credential_setting.textChanged.connect(show_application_source)
        show_application_source(self.acoustid_credential_setting.text())
        form.addRow(ACOUSTID_APPLICATION_KEY_LABEL, credential_row)
        self.acoustid_credential_setting.editingFinished.connect(
            self._window.maintenance_controller.refresh_acoustid_credential_status
        )
        user_key_row = QWidget()
        user_key_row.setObjectName("acoustidUserKeyRow")
        user_key_layout = QVBoxLayout(user_key_row)
        user_key_layout.setContentsMargins(0, 0, 0, 0)
        self.acoustid_user_key_status = CredentialStatusLabel(
            "acoustidUserKeyStatusLabel", ACOUSTID_USER_KEY_LABEL
        )
        self.acoustid_user_key_status.setWordWrap(False)
        user_key_layout.addWidget(self.acoustid_user_key_status)
        self.acoustid_user_key_policy = self._window.settings_form._read_only_status(
            words.HOME_CONNECT_NOTE(), "acoustidUserKeyPolicyLabel"
        )
        user_key_layout.addWidget(self.acoustid_user_key_policy)
        user_key_actions = QHBoxLayout()
        connect = self.connect_acoustid_account_button = QPushButton(
            link.ACOUSTID_LINK_CONNECT(), user_key_row
        )
        connect.setObjectName("connectAcoustidAccountButton")
        connect.setAccessibleName(link.ACOUSTID_LINK_TITLE())
        connect.setMinimumHeight(24)
        connect.setToolTip(link.ACOUSTID_LINK_APPROVAL_TIP())
        connect.clicked.connect(self._window.maintenance_controller.connect_acoustid_account)
        user_key_actions.addWidget(connect)
        self.acoustid_account_link_blocked = QLabel(user_key_row)
        self.acoustid_account_link_blocked.setObjectName("acoustidAccountLinkBlocked")
        self.acoustid_account_link_blocked.setTextFormat(Qt.TextFormat.PlainText)
        self.acoustid_account_link_blocked.setWordWrap(True)
        user_key_layout.addWidget(self.acoustid_account_link_blocked)
        store_user_key = self.enter_acoustid_key_button = QPushButton(
            link.ACOUSTID_LINK_ENTER(), user_key_row
        )
        store_user_key.setObjectName("storeAcoustidUserKeyButton")
        mark_key_control(store_user_key)
        store_user_key.setAccessibleName(f"Enter the {ACOUSTID_USER_KEY_LABEL}")
        store_user_key.setFlat(True)
        store_user_key.setToolTip(
            "Store your user API key, used for AcoustID lookups and contributions, in the "
            "system credential store."
        )
        store_user_key.setMinimumHeight(24)
        store_user_key.clicked.connect(self._window.maintenance_controller.store_acoustid_user_key)
        user_key_actions.addWidget(store_user_key)
        change = self.change_acoustid_key_button = QPushButton(CHANGE_CREDENTIAL, user_key_row)
        change.setObjectName("changeAcoustidUserKeyButton")
        change.setAccessibleName(f"Change the {ACOUSTID_USER_KEY_LABEL}")
        change.setMinimumHeight(24)
        mark_key_control(change)
        methods = QMenu(change)
        methods.setToolTipsVisible(True)
        self.connect_acoustid_account_action = methods.addAction(link.ACOUSTID_LINK_CONNECT())
        self.connect_acoustid_account_action.triggered.connect(connect.click)
        methods.addAction(link.ACOUSTID_LINK_ENTER()).triggered.connect(store_user_key.click)
        change.setMenu(methods)
        user_key_actions.addWidget(change)
        self.acoustid_user_key_status.test_availability_changed.connect(
            self.refresh_acoustid_key_choices
        )
        self.refresh_acoustid_key_choices()
        personal_test = self._add_credential_test(
            user_key_actions,
            self.acoustid_user_key_status,
            "AcoustID user",
            "acoustid_user",
            overrides=lambda: {
                "acoustid_credential_ref": self.acoustid_credential_setting.text().strip() or None
            },
        )
        self.acoustid_credential_status.credential_changed.connect(personal_test.reset)
        self.acoustid_credential_setting.textChanged.connect(personal_test.reset)
        self.acoustid_credential_setting.textChanged.connect(
            self._window.maintenance_controller.refresh_acoustid_link_control
        )
        user_key_actions.addStretch(1)
        user_key_layout.addLayout(user_key_actions)
        form.addRow(ACOUSTID_USER_KEY_LABEL, user_key_row)
        # 0.8.61: the row has no setting (its keyring entry is fixed), so its description, where
        # the key comes from, is the title's caption (settings_row_label.ROW_DESCRIPTION_PROPERTY).
        user_key_title = form.labelForField(user_key_row)
        if user_key_title is not None:
            user_key_title.setProperty(ROW_DESCRIPTION_PROPERTY, ACOUSTID_USER_KEY_DESCRIPTION)
        self.musicbrainz_enabled_setting: QCheckBox = WrappingCheckBox(
            "Use MusicBrainz metadata evidence"
        )
        self.musicbrainz_enabled_setting.setObjectName("musicbrainzEnabledCheckBox")
        self.musicbrainz_enabled_setting.setChecked(self._window._user_settings.musicbrainz_enabled)
        form.addRow("MusicBrainz", self.musicbrainz_enabled_setting)
        self.wikidata_release_corroboration_setting: QCheckBox = WrappingCheckBox(
            "Show Wikidata release evidence in Review"
        )
        self.wikidata_release_corroboration_setting.setObjectName(
            "wikidataReleaseCorroborationCheckBox"
        )
        self.wikidata_release_corroboration_setting.setChecked(
            self._window._user_settings.wikidata_release_corroboration_enabled
        )
        form.addRow(
            words.SETTINGS_FIELD_WIKIDATA_EVIDENCE(),
            self.wikidata_release_corroboration_setting,
        )
        self.discogs_research_enabled_setting: QCheckBox
        self.discogs_research_credential_setting: QLineEdit
        self.discogs_research_credential_status: CredentialStatusLabel
        form.addRow(
            "Discogs catalog",
            self._artwork_provider_settings_row(
                "discogs",
                "Discogs",
                enabled=self._window._user_settings.discogs_search_enabled,
                reference=self._window._user_settings.discogs_credential_ref,
                tooltip=(
                    "Deep Research also asks Discogs for the artist's original album when "
                    "MusicBrainz finds none; requires a Discogs personal access token."
                ),
                purpose="research",
            ),
        )
        # 0.7.69: per-provider rates and the MusicBrainz id-lookup retention
        # (ui/provider_rate_settings.py).
        self.provider_rate_settings: ProviderRateSettingsGroup | DeferredSettingsGroup
        if self._window._defer_startup_work:
            search_terms = ProviderRateSettingsGroup.search_terms
            self.provider_rate_settings = self._add_settings_group(
                form, self._build_provider_rate_editors, *search_terms, search_terms=search_terms
            )
        else:
            self.provider_rate_settings = self._build_provider_rate_editors(
                self._window._user_settings
            )
            self.provider_rate_settings.add_rate_rows(form)
        # 0.7.99: the MusicBrainz mirror's fallback and health.
        if isinstance(self.v0799_settings, V0799SettingsGroup):
            self.v0799_settings.add_provider_rows(form)
        # 0.8.x (unreleased): the mirror's busy retries and the browse time limit.
        self.identification_fix_settings: IdentificationFixSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                IdentificationFixSettingsGroup,
                IdentificationFixSettingsGroup.rows,
                IdentificationFixSettingsGroup.search_prefix,
                legacy_rows=IdentificationFixSettingsGroup.add_provider_rows,
            )
        )
        # 0.7.94 part B (A1): the research completion pass, the MusicBrainz 503
        # slow-down and the circuit breaker (ui/research_completion_settings.py).
        self.research_completion_settings: (
            ResearchCompletionSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            ResearchCompletionSettingsGroup,
            "breaker_",
            "deep_",
            "musicbrainz_503_backoff",
        )
        # 0.8.37 part AC: evidence for hard tracks (ui/hard_track_settings.py).
        self.hard_track_settings: HardTrackSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                self._build_hard_track_settings,
                "accuracy_report_",
                "confidence_refit_min_examples",
                "commercial_recognition",
                "commercial_recognition_",
                "local_lyrics_enabled",
                "lyrics_",
                "musicbrainz_recheck_",
                "research_album_sequence_evidence",
                "research_backup_tags",
                "research_catalog_",
                "research_confidence_",
                "research_exact_edition",
                "research_fingerprint_",
                "research_hard_track_threshold",
                "research_live_music_archive",
                "research_lyrics_evidence",
                "research_repeat_failure_backoff",
                "research_tag_match_rerun",
            )
        )
        # 0.8.61: the Missing albums report (ui/missing_albums_settings.py).
        self.missing_albums_settings: MissingAlbumsSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(form, MissingAlbumsSettingsGroup, "missing_albums_")
        )
        # 0.8.5: Review's evidence drawer (ui/review_evidence_settings.py).
        self.review_evidence_settings: ReviewEvidenceSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                ReviewEvidenceSettingsGroup,
                "review_album_mode",
                "review_album_agreement",
                "review_evidence_drawer",
                "review_row_hover",
                "review_why_pane_start",
                "review_k_key",
                "review_start_state",
            )
        )
        # 0.8.37 (part LE): when Review reads its whole queue again after changes.
        self.review_reread_settings: ReviewRereadSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                ReviewRereadSettingsGroup,
                "review_queue_reread_seconds",
            )
        )
        # 0.7.96 part C: known holds, discovery cooldowns, Deep Research lanes.
        if isinstance(self.group_processing_settings, GroupProcessingSettingsGroup):
            self.group_processing_settings.add_research_rows(form)
        self.cache_retention_settings: CacheRetentionSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(form, CacheRetentionSettingsGroup, "cache_ttl_days")
        )
        if isinstance(self.provider_rate_settings, ProviderRateSettingsGroup):
            self.provider_rate_settings.add_cache_rows(form)
        if self._window._defer_startup_work:
            form.addRow(
                DeferredSettingsRows((), self._add_cache_space_rows, displays=_CACHE_SPACE_DISPLAYS)
            )
        else:
            self._add_cache_space_rows(form)
        # 0.8.17: when the cache-space banner shows (ui/cache_space_settings.py).
        self.cache_space_settings: CacheSpaceSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(form, CacheSpaceSettingsGroup, "cache_space_")
        )
        # The Assistant side panel's settings and keys (ui/assistant_settings.py).
        self.assistant_settings: AssistantSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                self._build_assistant_settings,
                "assistant_",
            )
        )
        # 0.8.67: the AI apps that may use BeatNeat (ui/ai_app_settings.py).
        self.ai_app_settings: AiAppSettings = AiAppSettings(self._window)
        self.ai_app_settings.add_rows(form)
        # 0.8.37 part AI: the AI research report and cover image reading
        # (ui/ai_evidence_settings.py).
        self.ai_evidence_settings: AiEvidenceSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                lambda settings: AiEvidenceSettingsGroup(
                    settings, compare=lambda: self._window.settings_form.compare_paid_services()
                ),
                "ai_research_report_",
                "ai_cover_reading_",
                "ai_evidence_",
                displays=(
                    DeferredDisplayRow(
                        "paidServiceBudgets",
                        words.PAID_COMPARE.text,
                        "AudD cost spend ceiling budgets",
                        caption=words.PAID_COMPARE,
                    ),
                ),
            )
        )
        privacy = QLabel(
            "No music-provider request is sent unless online lookup is enabled; the update check "
            "(GitHub only) follows Updates and diagnostics > Updates > Update checks; the "
            "Assistant sends nothing until you choose its provider and confirm what it may send. "
            "Secrets are never stored here."
        )
        privacy.setWordWrap(True)
        privacy.setObjectName("providerPrivacyNote")
        form.addRow("Privacy", privacy)
        form.addRow(
            "Documentation",
            DocumentationLinkButton(
                "providers", self._window.navigation_controller.show_documentation
            ),
        )
        self._window.maintenance_controller.refresh_acoustid_credential_status()
        self._window.maintenance_controller.refresh_acoustid_link_control()
        self._window.maintenance_controller.refresh_cache_status(show_alert=False)
        return tab

    @property
    def cache_ttl_setting(self) -> QComboBox:
        control = self.cache_retention_settings.field_widgets().get("cache_ttl_days")
        if not isinstance(control, QComboBox):
            raise AttributeError("The cache retention editor is constructed when Library opens.")
        return control

    def _add_cache_space_rows(self, form: QFormLayout) -> None:
        space, disk = _CACHE_SPACE_DISPLAYS
        display = self._window.maintenance_controller.cache_space_display
        self.cache_space_status: QLabel = self._window.settings_form._read_only_status(
            display.summary, space.control
        )
        form.addRow(space.topic, self.cache_space_status)
        self.disk_free_indicator: QProgressBar = QProgressBar()
        self.disk_free_indicator.setObjectName(disk.control)
        self.disk_free_indicator.setRange(0, 100)
        self.disk_free_indicator.setAccessibleName("Disk free percent")
        self.disk_free_indicator.setToolTip(disk.description)
        form.addRow(disk.topic, self.disk_free_indicator)
        self.render_cache_space(display)

    def render_cache_space(self, display: CacheSpaceDisplay) -> None:
        if not hasattr(self, "cache_space_status"):
            return
        self.cache_space_status.setText(display.summary)
        if display.progress_value is not None:
            self.disk_free_indicator.setValue(display.progress_value)
        self.disk_free_indicator.setFormat(display.progress_format)

    def _build_rule_conflict_editors(self, settings: UserSettings) -> RuleConflictSettingsGroup:
        editors = RuleConflictSettingsGroup(settings, self._latest_rule_conflict_settings)
        self._rule_conflict_editors = editors
        return editors

    def show_rule_conflicts(self, settings: UserSettings) -> None:
        self._latest_rule_conflict_settings = settings
        if self._rule_conflict_editors is not None:
            self._rule_conflict_editors.show_conflicts(settings)

    def build_naming_tab(self) -> QWidget:
        tab, form = self._settings_form("namingSettingsTab")
        self.path_naming_settings: PathNamingSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                lambda settings: PathNamingSettingsGroup(
                    settings,
                    parent=self,
                    rename=lambda: self._window.library_page.open_whole_rename(),
                ),
                "path_update_mode",
                "naming_template",
                "copy_shared_album_images",
                "move_folder_rest",
                "playlist_files_follow_changes",
                "playlist_index_enabled",
                "playlist_index_full_listing_days",
                "playlist_index_check_mode",
                "include_disc_when_single",
                displays=PATH_NAMING_DISPLAYS,
            )
        )
        # 0.7.60: the renderer's file-name limits and the full-path limit
        # (ui/path_limit_settings.py).
        self.path_limit_settings: PathLimitSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                PathLimitSettingsGroup,
                "filename_",
                "over_long_paths",
                "path_length_limit",
            )
        )
        # 0.8.37 (part LA): punctuation research adds and hidden folders.
        self.v0837la_settings: V0837LASettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                V0837LASettingsGroup,
                V0837LASettingsGroup.rows,
                V0837LASettingsGroup.search_prefix,
                legacy_rows=V0837LASettingsGroup.add_naming_rows,
            )
        )
        artist_terms = {row.field: row.terms for row in ArtistNamingSettingsGroup.rows}
        self.artist_naming_settings: ArtistNamingSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form, ArtistNamingSettingsGroup, *artist_terms, search_terms=artist_terms
            )
        )
        # 0.7.73: the album-choice rules (ui/album_choice_settings.py).
        self.album_choice_settings: AlbumChoiceSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                AlbumChoiceSettingsGroup,
                "album_choice_archival_",
                "album_choice_artist_soundtrack",
                "album_choice_b_side_before_soundtrack",
                "album_choice_bonus_track_album",
                "album_choice_composer_soundtrack_artist",
                "album_choice_duet_album",
                "album_choice_edit_album",
                "album_choice_hits_collection_",
                "album_choice_late_edition_years",
                "album_choice_lead_single_before_soundtrack",
                "album_choice_mixed_credit_soundtrack",
                "album_choice_much_later_album_years",
                "album_choice_several_name_soundtrack_artist",
                "album_choice_single_later_album",
                "album_choice_va_original_later_album",
                "full_auto_single_only_automatic_last_year",
            )
        )
        # 0.8.x (unreleased): a fingerprint-confirmed edit's parent album.
        if isinstance(self.identification_fix_settings, IdentificationFixSettingsGroup):
            self.identification_fix_settings.add_album_choice_rows(form)
        # 0.7.77: the release rules (ui/release_rule_settings.py).
        self.release_rule_settings: ReleaseRuleSettingsGroup | DeferredSettingsGroup = (
            self._add_combo_settings_group(form, ReleaseRuleSettingsGroup)
        )
        # 0.7.79 (part A): the accuracy engine (ui/accuracy_engine_settings.py).
        self.accuracy_engine_settings: AccuracyEngineSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                AccuracyEngineSettingsGroup,
                ACCURACY_ENGINE_ROWS,
                AccuracyEngineSettingsGroup.search_prefix,
            )
        )
        # 0.7.79 part B: the Discogs release proof and the credit model
        # (ui/accuracy_evidence_settings.py).
        self.accuracy_evidence_settings: AccuracyEvidenceSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                AccuracyEvidenceSettingsGroup,
                ACCURACY_EVIDENCE_ROWS,
                AccuracyEvidenceSettingsGroup.search_prefix,
            )
        )
        # 0.7.84: rules (p)-(z).
        self.curation_rule_settings: CurationRuleSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                CurationRuleSettingsGroup,
                "album_choice_band_credit",
                "album_choice_collection_remix",
                "album_choice_duet_without_primary_album",
                "album_choice_edition_only_release",
                "album_choice_longer_take",
                "album_choice_promo_release",
                "album_choice_repackage_release",
                "album_choice_same_day_single_soundtrack",
                "album_choice_single_much_later_album",
                "album_choice_split_soundtrack",
            )
        )
        # 0.7.90 (part A): rules (aa)-(an).
        self.curation_rule_0790_settings: CurationRule0790SettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                CurationRule0790SettingsGroup,
                CurationRule0790SettingsGroup.rows,
                CurationRule0790SettingsGroup.search_prefix,
            )
        )
        # 0.7.91: rules (ay)-(bn) and the fixes that came with them.
        self.curation_rule_0791_settings: CurationRule0791SettingsGroup | DeferredSettingsGroup = (
            self._add_combo_settings_group(form, CurationRule0791SettingsGroup)
        )
        # 0.7.94 part B: rules (bz)-(cf), approved twins' decisions, the release's album
        # credit, the contradictions audit's authority.
        self.curation_rule_0794_settings: CurationRule0794SettingsGroup | DeferredSettingsGroup = (
            self._add_combo_settings_group(form, CurationRule0794SettingsGroup)
        )
        # 0.7.95: rules (ch) and (cg), then
        # the rule-conflict detector's rows and status (ui/v0795_settings.py).
        self.curation_rule_0795_settings: CurationRule0795SettingsGroup | DeferredSettingsGroup = (
            self._add_combo_settings_group(form, CurationRule0795SettingsGroup)
        )
        # 0.7.99: a dateless album write's compilation frames.
        if isinstance(self.v0799_settings, V0799SettingsGroup):
            self.v0799_settings.add_naming_rows(form)
        conflict_terms = RuleConflictSettingsGroup.search_terms
        self.rule_conflict_settings: RuleConflictSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                self._build_rule_conflict_editors,
                *conflict_terms,
                search_terms=conflict_terms,
                displays=RuleConflictSettingsGroup.displays,
            )
        )
        # 0.7.96 part A: rules (cv)-(dg),
        # then the approved-contradictions audit's rows (ui/v0796a_settings.py).
        self.curation_rule_0796a_settings: (
            CurationRule0796aSettingsGroup | DeferredSettingsGroup
        ) = self._add_combo_settings_group(form, CurationRule0796aSettingsGroup)
        self.contradiction_audit_0796a_settings: (
            ContradictionAudit0796aSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            ContradictionAudit0796aSettingsGroup,
            "approved_contradictions_evidence",
            "approved_contradictions_identity",
            "approved_copy_album_rips",
            "approved_longer_copy_no_fingerprint",
            "approved_regional_twins",
        )
        # 0.7.96 part B: rules (cn)-(cu) (non-music
        # content), speech recognition and clearing fields in values rows
        # (ui/v0796b_settings.py).
        speech_available = addon_available("speech")
        self.non_music_content_settings: NonMusicContentSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                partial(NonMusicContentSettingsGroup, speech_addon_available=speech_available),
                NonMusicContentSettingsGroup.editor_rows,
                NonMusicContentSettingsGroup.search_prefix,
            )
        )
        # 0.8.x (unreleased; part Y): when a name's personal words count.
        if isinstance(self.v08xy_settings, V08XYSettingsGroup):
            self.v08xy_settings.add_content_rows(form)
        # 0.7.97 part B: the speech add-on's machine-local rows (below Speech
        # recognition model).
        if isinstance(self.part_b_0797_settings, PartB0797SettingsGroup):
            self.part_b_0797_settings.add_speech_rows(form)
        # 0.7.97 part A: reviewer values, album-artist convergence, ruling (dh),
        # display-only spellings, premiere dates and stereo re-recordings
        # (ui/v0797a_settings.py).
        if isinstance(self.write_path_0797a_settings, WritePath0797aSettingsGroup):
            self.write_path_0797a_settings.add_naming_rows(form)
        # 0.7.46: which source names an artist's canonical spelling (Library > Artist Names).
        # 0.7.90 (part A, ruling af): the band's preferred spellings.
        if isinstance(self.curation_rule_0790_settings, CurationRule0790SettingsGroup):
            self.curation_rule_0790_settings.add_spelling_rows(form)
        # 0.8.21: junk genres, spellings, merges and the genre repair
        # (ui/genre_settings.py).
        self.genre_settings: GenreSettingsGroup | DeferredSettingsGroup = self._add_settings_group(
            form,
            GenreSettingsGroup,
            "genre_",
            "junk_genres",
        )
        # 0.8.37 (part RP): the field write policies (ui/field_policy_settings.py).
        self.field_policy_settings: FieldPolicySettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                FieldPolicySettingsGroup,
                "field_",
            )
        )
        return tab

    @property
    def album_change_track_numbers_setting(self) -> QComboBox:
        return self._built_editor(
            self.album_selection_settings.field_widgets(), "album_change_track_numbers", QComboBox
        )

    @property
    def automatic_fingerprinting_setting(self) -> QCheckBox:
        return self._built_editor(
            self.fingerprint_preferences_settings.field_widgets(),
            "automatic_fingerprinting",
            QCheckBox,
        )

    @property
    def diagnostics_enabled_setting(self) -> QCheckBox:
        return self._built_editor(
            self.diagnostics_preferences_settings.field_widgets(), "diagnostics_enabled", QCheckBox
        )

    @property
    def featured_artist_policy_setting(self) -> QComboBox:
        return self._built_editor(
            self.artist_naming_settings.field_widgets(), "featured_artist_policy", QComboBox
        )

    @property
    def artist_name_source_setting(self) -> QComboBox:
        return self._built_editor(
            self.artist_naming_settings.field_widgets(), "artist_name_canonical_source", QComboBox
        )

    @property
    def naming_preset_setting(self) -> QComboBox:
        return self._built_editor(
            self.path_naming_settings.field_widgets(), "path_update_mode", QComboBox
        )

    @property
    def naming_template_setting(self) -> QLineEdit:
        return self._built_editor(
            self.path_naming_settings.field_widgets(), "naming_template", QLineEdit
        )

    @property
    def include_disc_when_single_setting(self) -> QCheckBox:
        return self._built_editor(
            self.path_naming_settings.field_widgets(), "include_disc_when_single", QCheckBox
        )

    @property
    def artwork_linked_discogs_setting(self) -> WrappingCheckBox:
        control = self.artwork_source_settings.field_widgets().get("artwork_include_linked_discogs")
        if not isinstance(control, WrappingCheckBox):
            raise AttributeError("The linked Discogs editor is constructed when Covers opens.")
        return control

    def build_artwork_tab(self) -> QWidget:
        tab, form = self._settings_form("artworkSettingsTab")
        self.fanarttv_artwork_enabled_setting: QCheckBox
        self.fanarttv_artwork_credential_setting: QLineEdit
        self.theaudiodb_artwork_enabled_setting: QCheckBox
        self.theaudiodb_artwork_credential_setting: QLineEdit
        self.lastfm_artwork_enabled_setting: QCheckBox
        self.lastfm_artwork_credential_setting: QLineEdit
        self.brave_artwork_enabled_setting: QCheckBox
        self.brave_artwork_credential_setting: QLineEdit
        self.artwork_source_settings: ArtworkSourceSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                ArtworkSourceSettingsGroup,
                *(row.field for row in ArtworkSourceSettingsGroup.rows),
            )
        )
        # 0.7.70: Discogs for singles, EPs and releases before 1970
        # (ui/cover_followup_settings.py).
        self.artwork_singles_settings: ArtworkSinglesSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                ArtworkSinglesSettingsGroup,
                "artwork_discogs_single_search",
                "artwork_linked_discogs_for_singles",
            )
        )
        # 0.7.87: a candidate's discovery asks the Discogs sources; the A-side search
        # (ui/candidate_artwork_settings.py).
        self.candidate_artwork_settings: CandidateArtworkSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                CandidateArtworkSettingsGroup,
                "artwork_a_side_album_search",
                "artwork_candidate_discogs_sources",
                "artwork_discogs_various_artists_master",
            )
        )
        # 0.7.71: the Discogs single search's choices and a pre-1970 single's store graphic
        # (ui/logic_settings.py).
        self.discogs_single_search_settings: (
            DiscogsSingleSearchSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            DiscogsSingleSearchSettingsGroup,
            "artwork_discogs_single_countries",
            "artwork_discogs_single_eps",
            "artwork_discogs_single_offer_",
            "artwork_discogs_single_requests",
            "artwork_discogs_single_year_window",
        )
        self.store_graphic_settings: StoreGraphicSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                StoreGraphicSettingsGroup,
                "full_auto_store_",
            )
        )
        # 0.7.69: the edition-aware cover ranking (ui/full_auto_quality_settings.py).
        self.artwork_edition_settings: ArtworkEditionSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                ArtworkEditionSettingsGroup,
                "artwork_edition_ranking",
                "artwork_original_country_front",
                "reviewed_cover_replace_on",
            )
        )
        # 0.7.86: representative covers (ui/representative_cover_settings.py).
        self.representative_cover_settings: (
            RepresentativeCoverSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            RepresentativeCoverSettingsGroup,
            "artwork_show_posters_enabled",
            "full_auto_representative_covers",
            "representative_cover_generated",
            "representative_cover_kinds",
            "representative_cover_license",
            "representative_cover_tie_in",
            "representative_generated_cover_text",
        )
        # 0.7.96 part B: keyword overrides and same-name acts.
        self.representative_cover_keyword_settings: (
            RepresentativeCoverKeywordSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            RepresentativeCoverKeywordSettingsGroup,
            "representative_cover_keyword_overrides",
            "representative_cover_same_name_acts",
        )
        # The Albums view: Small cover and live shows (ui/albums_settings.py).
        self.albums_settings: AlbumsSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                AlbumsSettingsGroup,
                "albums_",
                "mixed_",
            )
        )
        provider_specs = (
            (
                "fanarttv",
                "Fanart.tv",
                self._window._user_settings.fanarttv_enabled,
                self._window._user_settings.fanarttv_credential_ref,
                "Exact MusicBrainz album-group covers; requires a Fanart.tv API key.",
            ),
            (
                "theaudiodb",
                "TheAudioDB",
                self._window._user_settings.theaudiodb_enabled,
                self._window._user_settings.theaudiodb_credential_ref,
                "Exact artist and album lookup; requires a TheAudioDB API key.",
            ),
            (
                "lastfm",
                "Last.fm",
                self._window._user_settings.lastfm_enabled,
                self._window._user_settings.lastfm_credential_ref,
                LASTFM_PERSONAL_USE,
            ),
            (
                "brave",
                "Brave Image Search",
                self._window._user_settings.brave_image_search_enabled,
                self._window._user_settings.brave_search_credential_ref,
                "Strict SafeSearch fallback. Results remain manual-review candidates by default.",
            ),
        )
        for key, label, enabled, reference, tooltip in provider_specs:
            form.addRow(
                label,
                self._artwork_provider_settings_row(
                    key,
                    label,
                    enabled=enabled,
                    reference=reference,
                    tooltip=tooltip,
                ),
            )
        self.artwork_write_settings: ArtworkWriteSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                lambda settings: ArtworkWriteSettingsGroup(
                    settings, self._window.navigation_controller.show_documentation
                ),
                *(row.field for row in ArtworkWriteSettingsGroup.rows),
                displays=ArtworkWriteSettingsGroup.displays,
            )
        )
        return tab

    def _artwork_provider_settings_row(
        self,
        key: str,
        label: str,
        *,
        enabled: bool,
        reference: str | None,
        tooltip: str,
        purpose: str = "artwork",
    ) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        toggle = (
            _LastfmArtworkCheckBox("Enabled") if key == "lastfm" else WrappingCheckBox("Enabled")
        )
        toggle.setObjectName(f"{key}{purpose.title()}EnabledCheckBox")
        toggle.setChecked(enabled)
        toggle.setToolTip(tooltip)
        reference_edit = QLineEdit(reference or "")
        reference_edit.setObjectName(f"{key}{purpose.title()}CredentialRefEdit")
        reference_edit.setPlaceholderText(f"keyring:beatneat/{key}")
        reference_edit.setToolTip(
            f"Opaque Windows credential reference for {label}; the secret is never saved here."
        )
        layout.addWidget(toggle)
        status = add_credential_status(
            row,
            layout,
            reference_edit,
            label=label,
            object_name=f"{key}{purpose.title()}CredentialStatusLabel",
            change_button=f"store{key.title()}{purpose.title()}CredentialButton",
        )
        status.set_available(bool(reference), verified=False)
        self._credential_statuses[key] = (reference_edit, status)
        store_button = QPushButton(CHANGE_CREDENTIAL)
        store_button.setObjectName(f"store{key.title()}{purpose.title()}CredentialButton")
        mark_key_control(store_button)
        store_button.setAccessibleName(f"Change the {label} key")
        store_button.setToolTip(f"Store the {label} API key in Windows credential storage.")
        store_button.clicked.connect(
            lambda _checked=False, provider=key, name=label, edit=reference_edit: (
                self._window.maintenance_controller._store_artwork_provider_credential(
                    provider, name, edit, status
                )
            )
        )
        layout.addWidget(store_button)
        provider = CredentialTestRequest.model_validate({"provider": key}).provider
        field = "brave_search_credential_ref" if key == "brave" else f"{key}_credential_ref"
        self._add_credential_test(
            layout, status, label, provider, reference=(field, reference_edit)
        )
        setattr(self, f"{key}_{purpose}_enabled_setting", toggle)
        setattr(self, f"{key}_{purpose}_credential_setting", reference_edit)
        setattr(self, f"{key}_{purpose}_credential_status", status)
        return lastfm_settings_row(row, artwork=True) if key == "lastfm" else row

    @property
    def plex_rename_user_data_carry_setting(self) -> QComboBox:
        return self._built_editor(
            self.plex_policy_settings.field_widgets(), "plex_rename_user_data_carry", QComboBox
        )

    def build_integrations_tab(self) -> QWidget:
        tab, form = self._settings_form("integrationsSettingsTab")
        self.media_server_settings: MediaServerSettingsGroup = MediaServerSettingsGroup(
            self._window._user_settings,
            can_store_credentials=lambda: not self._window._safe_mode,
            mark_changed=lambda: (
                self._window.settings_change_tracker.schedule()
                if hasattr(self._window, "settings_change_tracker")
                else None
            ),
            saved_lidarr=lambda: self._window._user_settings.media_server_lidarr,
            check_lidarr=lambda: (
                self._window._create_ui_automation_service().check_lidarr_tag_settings
            ),
            # 0.8.63: JRiver's Test, Check, history copy and waiting changes.
            ui_service=lambda: self._window._create_ui_automation_service(),
            saved_jriver=lambda: self._window._user_settings.media_server_jriver,
            saved_kodi=lambda: self._window._user_settings.media_server_kodi,
        )
        self.media_server_settings.add_rows(form)
        for row in self.media_server_settings.credential_test_rows():
            provider = row.server
            if provider == "jriver" or provider == "kodi":
                continue  # The connection Test handles certificate approval.
            test = self._add_credential_test(
                row.credential_actions,
                row.status,
                row.name,
                provider,
                overrides=partial(row.credential_test_overrides, self._window),
                check_connection_when=row.enabled.isChecked if provider == "navidrome" else None,
            )
            row.enabled.toggled.connect(test.reset)
            if row.username is not None:
                row.username.textChanged.connect(test.reset)
            if provider == "navidrome":
                row.url.textChanged.connect(test.reset)
                test.tested.connect(self.media_server_settings.navidrome_tested)
        self.plex_enabled_setting: WrappingCheckBox = WrappingCheckBox(
            "Enable selective Plex synchronization"
        )
        self.plex_enabled_setting.setObjectName("plexEnabledCheckBox")
        self.plex_enabled_setting.setChecked(self._window._user_settings.plex_enabled)
        self.plex_enabled_setting.setToolTip(
            "Keeps the MP3 files authoritative and refreshes only explicitly selected Plex items."
        )
        form.addRow("Plex integration", self.plex_enabled_setting)
        self.plex_server_url_setting: QLineEdit = QLineEdit(
            self._window._user_settings.plex_server_url
        )
        self.plex_server_url_setting.setObjectName("plexServerUrlEdit")
        self.plex_server_url_setting.setPlaceholderText("http://plex.local:32400")
        form.addRow("Server URL", self.plex_server_url_setting)

        self.plex_credential_setting: QLineEdit = QLineEdit(
            self._window._user_settings.plex_credential_ref or ""
        )
        self.plex_credential_setting.setObjectName("plexCredentialRefEdit")
        self.plex_credential_setting.setPlaceholderText("keyring:beatneat/plex")
        credential_row = QWidget()
        credential_layout = QHBoxLayout(credential_row)
        credential_layout.setContentsMargins(0, 0, 0, 0)
        credential_layout.setSpacing(8)
        self.plex_credential_status = add_credential_status(
            credential_row,
            credential_layout,
            self.plex_credential_setting,
            label="Plex",
            object_name="plexCredentialStatusLabel",
            change_button="storePlexCredentialButton",
        )
        self.plex_credential_status.set_available(
            bool(self._window._user_settings.plex_credential_ref), verified=False
        )
        self._credential_statuses["plex"] = (
            self.plex_credential_setting,
            self.plex_credential_status,
        )
        store_button = QPushButton(CHANGE_CREDENTIAL)
        store_button.setObjectName("storePlexCredentialButton")
        mark_key_control(store_button)
        store_button.setAccessibleName("Change the Plex token")
        store_button.setToolTip("Store the Plex token in Windows credential storage.")
        store_button.clicked.connect(self._window.maintenance_controller._store_plex_credential)
        credential_layout.addWidget(store_button)
        self._add_credential_test(
            credential_layout,
            self.plex_credential_status,
            "Plex",
            "plex",
            reference=("plex_credential_ref", self.plex_credential_setting),
            saved_address=("plex_server_url", self.plex_server_url_setting),
        )
        form.addRow("Plex token", credential_row)

        discovery_row = QWidget()
        discovery_layout = QHBoxLayout(discovery_row)
        discovery_layout.setContentsMargins(0, 0, 0, 0)
        discovery_layout.setSpacing(8)
        self.plex_library_setting: QComboBox = QComboBox()
        self.plex_library_setting.setObjectName("plexLibraryComboBox")
        if self._window._user_settings.plex_library_key:
            self.plex_library_setting.addItem(
                f"Saved music library ({self._window._user_settings.plex_library_key})",
                self._window._user_settings.plex_library_key,
            )
        else:
            self.plex_library_setting.addItem("Test connection to discover", None)
        discovery_layout.addWidget(self.plex_library_setting, 1)
        self.plex_test_button: QPushButton = QPushButton(words.PLEX_SYNC_TEST().replace("&", "&&"))
        self.plex_test_button.setObjectName("testPlexConnectionButton")
        self.plex_test_button.clicked.connect(
            self._window.plex_sync_controller._test_plex_connection
        )
        discovery_layout.addWidget(self.plex_test_button)
        # 0.8.62: Plex skips .webm and audio-only .mkv files in a music library; while Plex is
        # enabled, the row points to the setting that proposes their .mka names.
        library_row = QWidget()
        library_layout = QVBoxLayout(library_row)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_layout.setSpacing(4)
        library_layout.addWidget(discovery_row)
        self.plex_matroska_note = QLabel(matroska_settings_note("Plex"))
        self.plex_matroska_note.setObjectName("plexMatroskaNamesNote")
        self.plex_matroska_note.setAccessibleName("Plex and .webm or .mkv files")
        self.plex_matroska_note.setTextFormat(Qt.TextFormat.PlainText)
        self.plex_matroska_note.setWordWrap(True)
        self.plex_matroska_note.setProperty("typeStyle", "caption")
        self.plex_matroska_note.setVisible(self._window._user_settings.plex_enabled)
        self.plex_enabled_setting.toggled.connect(self.plex_matroska_note.setVisible)
        library_layout.addWidget(self.plex_matroska_note)
        form.addRow("Music library", library_row)
        # 0.9.10: right below the button; it was under both folders, out of sight.
        self.plex_connection_status: QLabel = self._window.settings_form._read_only_status(
            (
                words.PLEX_SYNC_TESTED()
                if self._window._plex_verified_configuration is not None
                else words.PLEX_SYNC_UNTESTED()
            ),
            "plexConnectionStatus",
            tone="ok" if self._window._plex_verified_configuration is not None else "idle",
        )
        form.addRow("Connection", self.plex_connection_status)

        self.plex_windows_root_setting: QLineEdit = QLineEdit(
            self._window._user_settings.plex_windows_root or ""
        )
        self.plex_windows_root_setting.setObjectName("plexWindowsRootEdit")
        self.plex_windows_root_setting.setPlaceholderText(r"D:\Music")
        windows_root_row = QWidget()
        windows_root_layout = QHBoxLayout(windows_root_row)
        windows_root_layout.setContentsMargins(0, 0, 0, 0)
        windows_root_layout.setSpacing(8)
        windows_root_layout.addWidget(self.plex_windows_root_setting, 1)
        choose_root = QPushButton("Choose…")
        choose_root.setObjectName("choosePlexWindowsRootButton")
        choose_root.clicked.connect(self._choose_plex_windows_root)
        windows_root_layout.addWidget(choose_root)
        form.addRow("Windows music root", windows_root_row)

        self.plex_server_root_setting: QLineEdit = QLineEdit(
            self._window._user_settings.plex_server_root or ""
        )
        self.plex_server_root_setting.setObjectName("plexServerRootEdit")
        self.plex_server_root_setting.setPlaceholderText("/share/Music")
        form.addRow("Plex server root", self.plex_server_root_setting)

        self.plex_policy_settings: PlexPolicySettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                PlexPolicySettingsGroup,
                *(row.field for row in PlexPolicySettingsGroup.rows),
            )
        )
        # 0.8.37 (part LA): the folders moved files left are scanned too.
        if isinstance(self.v0837la_settings, V0837LASettingsGroup):
            self.v0837la_settings.add_plex_rows(form)
        # 0.7.58: retry Plex reads while Plex is busy (ui/plex_read_retry_settings.py).
        self.plex_read_retry_settings: PlexReadRetrySettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                PlexReadRetrySettingsGroup,
                "plex_read_",
            )
        )
        # 0.7.59: a batch writer's own Plex sync (ui/plex_batch_sync_settings.py).
        self.plex_batch_sync_settings: PlexBatchSyncSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                PlexBatchSyncSettingsGroup,
                "artist_unify_plex_sync_all_fields",
                "plex_scan_",
                "plex_nightly_followup",
            )
        )
        # 0.7.70: a second delayed poster check (ui/cover_followup_settings.py).
        self.plex_poster_recheck_settings: (
            PlexPosterRecheckSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            PlexPosterRecheckSettingsGroup,
            "plex_second_poster_recheck",
        )
        # 0.7.71: whether a sync merges the album containers it split (ui/logic_settings.py).
        self.plex_split_merge_settings: PlexSplitMergeSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                PlexSplitMergeSettingsGroup,
                "plex_merge_sync_album_splits",
            )
        )
        # 0.7.82 part B: the built-in Plex check (ui/plex_check_settings.py).
        self.plex_check_settings: PlexCheckSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                PlexCheckSettingsGroup,
                "plex_check_album_siblings",
                "plex_check_artwork",
                "plex_check_follow_renames",
                "plex_check_leading_album_article",
                "plex_check_misfile_similarity",
                "plex_check_resync_",
                "plex_check_va_originals_correct",
                "plex_various_artists_convention_albums",
                "plex_various_artists_split_repair_scope",
                "plex_various_artists_tag_authority",
            )
        )
        # 0.7.96 part B: Plex regrouping after tag writes.
        self.plex_regroup_settings: PlexRegroupSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                PlexRegroupSettingsGroup,
                "plex_post_scan_sweep",
                "plex_regroup_after_write",
                "plex_regroup_ignored_tags",
                "plex_regroup_missing_album",
                "plex_regroup_scope",
                "stale_frames_rewrite_consolidate",
            )
        )
        # 0.7.97 part B: the regroup settle, mixed groups, agent matches.
        if isinstance(self.part_b_0797_settings, PartB0797SettingsGroup):
            self.part_b_0797_settings.add_plex_rows(form)
        # 0.8.x (unreleased; part Y9): albums Plex split after a batched write.
        if isinstance(self.v08xy_settings, V08XYSettingsGroup):
            self.v08xy_settings.add_plex_rows(form)
        # 0.7.98 part B: the agent-match override and Plex health.
        if isinstance(self.part_b_0798_settings, PartB0798SettingsGroup):
            self.part_b_0798_settings.add_plex_rows(form)
        # 0.7.99: same-name acts and joint credits' ids.
        if isinstance(self.v0799_settings, V0799SettingsGroup):
            self.v0799_settings.add_plex_rows(form)
        # 0.8.0: credited names and the same-name split offer.
        if isinstance(self.v0800_settings, V0800SettingsGroup):
            self.v0800_settings.add_plex_rows(form)
        # 0.8.1: unfetchable and smaller posters, the upload copy, the poster
        # audit and repair, shared containers, backups from Plex's logs, joint credits.
        if isinstance(self.v0801_settings, V0801SettingsGroup):
            self.v0801_settings.add_plex_rows(form)
        # 0.7.62: Plex artist items (ui/plex_artist_repair_settings.py).
        self.plex_artist_repair_settings: PlexArtistRepairSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                PlexArtistRepairSettingsGroup,
                "plex_artist_merge_",
                "plex_artist_repair_",
                "plex_various_artists_after_sync",
            )
        )
        # 0.7.54: automation access (ui/automation_access_settings.py).
        self.automation_access_settings: AutomationAccessSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                AutomationAccessSettingsGroup,
                "automation_",
                "desktop_",
                "restart_drained_server_on_close",
                "server_job_on_window_close",
            )
        )
        # 0.9.2: save BeatNeat for the Claude app (ui/claude_extension_settings.py).
        self.claude_extension_row = ClaudeExtensionRow()
        self.claude_extension_row.add_rows(form)
        # 0.8.59: who writes, Hand writing to the server... and Take over writing... beside the
        # take-over's times (ui/writer_handover_settings.py); the writer controller keeps it
        # current.
        self.writer_handover_row = WriterHandoverRow(
            lambda: self._window.hand_writing_to_server(),
            lambda: self._window.take_over_writing(),
            lambda: self._window.writer_lease_controller.check_writer_server(),
            # 0.9.7: Give writing back, after Take over writing.
            give_back=lambda: self._window.writer_lease_controller.give_writing_back(),
        )
        self.writer_handover_row.add_rows(form)
        # 0.8.62 (T0913): Review in a browser (ui/browser_review_settings.py).
        self.browser_review_settings: BrowserReviewSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                lambda settings: BrowserReviewSettingsGroup(
                    settings,
                    open_review=self._window.open_review_in_browser,
                    sign_out_all=self._window.sign_out_browser_review,
                ),
                "browser_review_",
            )
        )
        writer_controller = getattr(self._window, "writer_lease_controller", None)
        if writer_controller is not None:
            writer_controller.refresh_handover_row(self.writer_handover_row)
        # 0.8.62 (plugins that propose): Settings > Plugins (ui/plugin_settings.py).
        self.plugin_settings: PluginSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(form, PluginSettingsGroup, "plugins_", "plugin_")
        )
        self.plugins_isolation_note = plugin_isolation_note()
        form.addRow("Plugin sandbox", self.plugins_isolation_note)
        self.plugins_installed_note = plugin_installed_note()
        form.addRow("Installed plugins", self.plugins_installed_note)
        # 0.8.62 (phase 5): install, update, grant, enable, disable and remove, each off the GUI
        # thread with its preview and confirmation, and Remove plugin sandbox
        # (ui/plugin_manager.py).
        self.plugins_installed_panel = InstalledPluginsPanel(
            self._plugin_service, self._plugin_writes_blocked, self._open_plugin_run
        )
        self.plugins_installed_panel.add_rows(form)
        self.plugin_sandbox_row = PluginSandboxRow(
            self._plugin_service, self._plugin_writes_blocked
        )
        self.plugin_sandbox_row.add_rows(form)
        # 0.8.62 (phase 4): the reviewer's signing step (ui/plugin_signing_dialog.py).
        self.plugin_reviewer_signing = ReviewerSigningRow()
        self.plugin_reviewer_signing.add_rows(form)
        # 0.7.78: the research lane and the operation runs (ui/operation_run_settings.py).
        self.operation_run_settings: OperationRunSettingsGroup | DeferredSettingsGroup = (
            self._add_partitioned_settings_group(
                form,
                OperationRunSettingsGroup,
                OperationRunSettingsGroup.rows,
                OperationRunSettingsGroup.search_prefix,
            )
        )
        # 0.7.82 part A: the tranche jobs (ui/tranche_settings.py).
        self.tranche_settings: TrancheSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                TrancheSettingsGroup,
                "tranche_gate_max_failures",
                "tranche_pilot_size",
            )
        )
        # 0.7.94 (part A): the tranche's gate, Plex outages, audits and retry round.
        if isinstance(self.throughput_settings, ThroughputSettingsGroup):
            self.throughput_settings.add_tranche_rows(form)
        # 0.7.96 part C: the Plex tail of a batch and research beside writes.
        if isinstance(self.group_processing_settings, GroupProcessingSettingsGroup):
            self.group_processing_settings.add_integration_rows(form)
        # 0.7.97 part A: the tranche's source checks, damaged sources, taken names
        # and approvals seconds apart (ui/v0797a_settings.py).
        if isinstance(self.write_path_0797a_settings, WritePath0797aSettingsGroup):
            self.write_path_0797a_settings.add_integration_rows(form)

        policy = self._window.settings_form._read_only_status(
            "Plex library policy · unchanged. BeatNeat directly updates and locks only exact "
            "selected track fields, scans each selected root at most once, and refreshes exact "
            "items for artwork. This works independently of Prefer local metadata.",
            "plexMetadataPolicyStatus",
            tone="idle",
        )
        form.addRow("Metadata policy", policy)
        form.addRow(
            "Documentation",
            DocumentationLinkButton("plex", self._window.navigation_controller.show_documentation),
        )
        return tab

    @Slot()
    def _choose_plex_windows_root(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self._window,
            "Choose Windows music root",
            # 0.7.71 (part D): the configured folders, never a hard-coded local folder.
            self.plex_windows_root_setting.text().strip()
            or self.default_library_location_setting.text().strip(),
        )
        if selected:
            self.plex_windows_root_setting.setText(selected)

    def _choose_secondary_recovery_directory(self) -> None:
        field = self.secondary_recovery_directory_setting
        selected = QFileDialog.getExistingDirectory(
            self._window, safety.SECOND_FOLDER(), field.text()
        )
        if selected:
            field.setText(selected)

    def build_safety_tab(self) -> QWidget:
        tab, form = self._settings_form("safetySettingsTab")
        self.file_write_policy_settings: FileWritePolicySettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                FileWritePolicySettingsGroup,
                *(row.field for row in FileWritePolicySettingsGroup.rows),
            )
        )
        self.local_removal_destination_setting: QComboBox = QComboBox()
        self.local_removal_destination_setting.setObjectName("localRemovalDestinationComboBox")
        self.local_removal_destination_setting.addItem("Recovery folder", "managed_recovery")
        self.local_removal_destination_setting.addItem("Windows Recycle Bin", "windows_recycle_bin")
        self.local_removal_destination_setting.setCurrentIndex(
            self.local_removal_destination_setting.findData(
                self._window._user_settings.local_removal_destination
            )
        )
        form.addRow("Where removed local files go", self.local_removal_destination_setting)
        # 0.7.97 part A: frames-only writes keep their backup for Undo.
        if isinstance(self.write_path_0797a_settings, WritePath0797aSettingsGroup):
            self.write_path_0797a_settings.add_safety_rows(form)
        # 0.7.54: each Apply's source tags in its journal (ui/automation_access_settings.py).
        self.tag_history_settings: TagHistorySettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                TagHistorySettingsGroup,
                "journal_tag_before_state",
            )
        )
        self.tag_editor_settings = self._add_settings_group(
            form, TagEditorSettingsGroup, "tag_editor_"
        )
        self.batch_preview_settings = self._add_settings_group(
            form,
            lambda settings: BatchPreviewSettingsGroup(
                settings, preview=lambda: self._window.settings_form.preview_batches()
            ),
            "tools_write_pilot_first",
            displays=(
                DeferredDisplayRow(
                    "batchPreview", batches.BATCH_TITLE.text, caption=batches.BATCH_TITLE
                ),
            ),
        )
        # 0.7.55: the tag-write rehearsal and failure-class isolation (ui/write_safety_settings.py).
        self.write_safety_settings: WriteSafetySettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                WriteSafetySettingsGroup,
                "tag_names_allow_overwrite",
                "comment_frames_restore_trailer",
                "credits_",
                "isolate_failure_class",
                "rehearse_tag_writes",
            )
        )
        self.backup_directory_setting: QLineEdit = QLineEdit(
            self._window._user_settings.backup_directory or ""
        )
        self.backup_directory_setting.setObjectName("backupDirectoryEdit")
        self.backup_directory_setting.setAccessibleName("Recovery folder")
        set_search_terms(self.backup_directory_setting, "backup directory", "backup folder")
        self.backup_directory_setting.setToolTip(
            "A unique operation directory stores the exact original and "
            "durable transaction journal."
        )
        self.backup_directory_setting.editingFinished.connect(
            self._window.backup_controls.refresh_backup_usage
        )
        backup_row = QWidget()
        backup_layout = QHBoxLayout(backup_row)
        backup_layout.setContentsMargins(0, 0, 0, 0)
        backup_layout.setSpacing(8)
        backup_layout.addWidget(self.backup_directory_setting, 1)
        backup_browse = QPushButton("Browse…")
        backup_browse.setObjectName("browseBackupDirectoryButton")
        backup_browse.clicked.connect(self._window.backup_controls._choose_backup_directory)
        backup_layout.addWidget(backup_browse)
        form.addRow("Recovery folder", backup_row)
        self.recovery_limit_mode_setting: QComboBox = QComboBox()
        self.recovery_limit_mode_setting.setObjectName("recoveryLimitModeComboBox")
        self.recovery_limit_mode_setting.addItem(
            words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_DISABLED(), "disabled"
        )
        self.recovery_limit_mode_setting.addItem(
            words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_FILE_COUNT(), "file_count"
        )
        self.recovery_limit_mode_setting.addItem(
            words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_DISK_SPACE(), "disk_space"
        )
        self.recovery_limit_mode_setting.addItem(
            words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_BOTH(), "both"
        )
        self.recovery_limit_mode_setting.setCurrentIndex(
            self.recovery_limit_mode_setting.findData(
                self._window._user_settings.recovery_limit_mode
            )
        )
        self.recovery_limit_mode_setting.setToolTip(auto.LIMIT())
        self.recovery_limit_mode_setting.currentIndexChanged.connect(
            self._window.backup_controls._update_recovery_limit_controls
        )
        form.addRow(words.SETTINGS_FIELD_RECOVERY_LIMIT_MODE(), self.recovery_limit_mode_setting)
        self.full_auto_recovery_response_setting = response = QComboBox()
        response.setObjectName("fullAutoRecoveryResponseComboBox")
        response.setAccessibleName(safety.RESPONSE())
        response.setToolTip(safety.SPACE_HELP())
        for key, message in safety.RECOVERY_RESPONSES.items():
            response.addItem(message(), key)
        response.setCurrentIndex(
            response.findData(self._window._user_settings.full_auto_recovery_response)
        )
        form.addRow(safety.RESPONSE(), response)
        self.secondary_recovery_directory_setting = second = QLineEdit(
            self._window._user_settings.secondary_recovery_directory or ""
        )
        second.setObjectName("secondaryRecoveryDirectoryEdit")
        second.setAccessibleName(safety.SECOND_FOLDER())
        second.setToolTip(safety.FOLDER_HELP())
        second_row = QWidget()
        second_layout = QHBoxLayout(second_row)
        second_layout.setContentsMargins(0, 0, 0, 0)
        second_layout.addWidget(second, 1)
        browse_second = QPushButton(words.RECIPE_EDITOR_BROWSE())
        browse_second.setObjectName("browseSecondRecoveryFolderButton")
        browse_second.setAccessibleName(safety.SECOND_FOLDER())
        browse_second.clicked.connect(self._choose_secondary_recovery_directory)
        second_layout.addWidget(browse_second)
        form.addRow(safety.SECOND_FOLDER(), second_row)
        self.recovery_max_file_count_setting: QSpinBox = QSpinBox()
        self.recovery_max_file_count_setting.setObjectName("recoveryMaxFileCountSpinBox")
        self.recovery_max_file_count_setting.setRange(1, 1_000_000)
        self.recovery_max_file_count_setting.setSingleStep(100)
        self.recovery_max_file_count_setting.setValue(
            self._window._user_settings.recovery_max_file_count
        )
        self.recovery_max_file_count_setting.valueChanged.connect(
            self._window.backup_controls.refresh_backup_usage
        )
        self.recovery_max_file_count_setting.setToolTip(auto.MAX_FILES())
        form.addRow(
            words.SETTINGS_FIELD_RECOVERY_MAX_FILE_COUNT(), self.recovery_max_file_count_setting
        )
        self.recovery_max_gib_setting: QSpinBox = QSpinBox()
        self.recovery_max_gib_setting.setObjectName("recoveryMaxGiBSpinBox")
        self.recovery_max_gib_setting.setRange(1, 1_048_576)
        self.recovery_max_gib_setting.setSuffix(" GiB")
        self.recovery_max_gib_setting.setValue(
            max(1, round(self._window._user_settings.recovery_max_bytes / 1024**3))
        )
        self.recovery_max_gib_setting.valueChanged.connect(
            self._window.backup_controls.refresh_backup_usage
        )
        self.recovery_max_gib_setting.setToolTip(auto.MAX_SIZE())
        form.addRow(words.SETTINGS_FIELD_RECOVERY_MAX_BYTES(), self.recovery_max_gib_setting)
        self.recovery_min_free_percent_setting: QSpinBox = QSpinBox()
        self.recovery_min_free_percent_setting.setObjectName("recoveryMinFreePercentSpinBox")
        self.recovery_min_free_percent_setting.setRange(0, 50)
        self.recovery_min_free_percent_setting.setSuffix("% free")
        self.recovery_min_free_percent_setting.setValue(
            self._window._user_settings.recovery_min_free_percent
        )
        self.recovery_min_free_percent_setting.valueChanged.connect(
            self._window.backup_controls.refresh_backup_usage
        )
        self.recovery_min_free_percent_setting.setToolTip(
            "Warn before an operation when projected free space on the backup disk would fall "
            "below this percentage. Set 0 to disable the warning."
        )
        form.addRow(
            words.SETTINGS_FIELD_RECOVERY_MIN_FREE_PERCENT(), self.recovery_min_free_percent_setting
        )
        # 0.7.88 (part A): the limit proposed from the recovery volume, from the background
        # measurement of Current backup usage (ui/recovery_limit_settings.py).
        self.recovery_limit_settings: RecoveryLimitSettingsGroup = RecoveryLimitSettingsGroup(
            self._window._user_settings,
            mode=self.recovery_limit_mode_setting,
            max_files=self.recovery_max_file_count_setting,
            max_gib=self.recovery_max_gib_setting,
            min_free=self.recovery_min_free_percent_setting,
        )
        self.recovery_limit_settings.setParent(self._window)
        self.recovery_limit_settings.add_rows(form)
        self.recovery_limit_settings.changed.connect(
            self._window.backup_controls._update_recovery_limit_controls
        )
        # 0.7.93 (F1): how each write's capacity check measures the recovery folder.
        self.recovery_usage_settings: RecoveryUsageSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                RecoveryUsageSettingsGroup,
                "recovery_usage_",
            )
        )
        self.recovery_limit_status: QLabel = QLabel(
            "Disabled by default · safety checks remain active"
        )
        self.recovery_limit_status.setObjectName("recoveryLimitStatus")
        self.recovery_limit_status.setWordWrap(True)
        form.addRow("Capacity behavior", self.recovery_limit_status)
        self._window.backup_controls._update_recovery_limit_controls()
        self.backup_retention_setting: QSpinBox = QSpinBox()
        self.backup_retention_setting.setObjectName("backupRetentionSpinBox")
        self.backup_retention_setting.setRange(1, 3650)
        self.backup_retention_setting.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.PlusMinus)
        self.backup_retention_setting.setValue(self._window._user_settings.backup_retention_days)
        self.backup_retention_setting.setToolTip(
            "Backups are never deleted automatically. Use the dry run below to review old, "
            "non-recoverable, non-Undo-eligible transaction backups."
        )
        form.addRow(words.SETTINGS_FIELD_BACKUP_RETENTION_DAYS(), self.backup_retention_setting)
        retention_actions = QWidget()
        retention_actions_layout = QHBoxLayout(retention_actions)
        retention_actions_layout.setContentsMargins(0, 0, 0, 0)
        retention_actions_layout.setSpacing(8)
        review_retention = QPushButton(words.SETTINGS_ACTION_REVIEW_RETENTION())
        review_retention.setObjectName("reviewBackupRetentionButton")
        # 0.8.36 (V-05): words only (its words picked the back arrow).
        review_retention.setProperty("actionIcon", "none")
        review_retention.setToolTip(
            "Run a read-only dry run. Nothing is deleted until a separate detailed confirmation."
        )
        review_retention.clicked.connect(self._window.backup_controls._review_backup_retention)
        retention_actions_layout.addWidget(review_retention)
        self.review_backup_retention_button: QPushButton = review_retention
        retention_actions_layout.addWidget(
            DocumentationLinkButton(
                "settings", self._window.navigation_controller.show_documentation
            )
        )
        retention_actions_layout.addStretch(1)
        retention_actions.setObjectName("backupCleanupActions")
        form.addRow(words.SETTINGS_ACTION_CLEANUP(), retention_actions)
        self.backup_retention_status: QLabel = QLabel(
            "Manual only · dry run and explicit confirmation required"
        )
        self.backup_retention_status.setObjectName("backupRetentionStatus")
        self.backup_retention_status.setWordWrap(True)
        self.backup_retention_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        form.addRow("Cleanup status", self.backup_retention_status)
        self.backup_cleanup_blocked: QLabel = QLabel()
        self.backup_cleanup_blocked.setWordWrap(True)
        self.backup_cleanup_blocked.hide()
        form.addRow("", self.backup_cleanup_blocked)
        # The summary has no cleanup authority. This button still opens the preview.
        self.free_recovery_space_button: QPushButton = QPushButton(words.SETTINGS_ACTION_RELEASE())
        self.free_recovery_space_button.setObjectName("freeRecoverySpaceButton")
        self.free_recovery_space_button.setToolTip(
            "Preview and remove the backups of older changes. Only backups Undo no longer needs "
            "unless you choose otherwise; nothing is removed until you confirm."
        )
        self.free_recovery_space_button.setProperty("actionIcon", "delete")
        self.free_recovery_space_button.clicked.connect(
            self._window.backup_controls.free_recovery_space
        )
        self.recovery_database_link = CategoryLink(batches.DATABASE_LINK())
        self.recovery_database_link.setObjectName("recoveryDatabaseLink")
        self.recovery_database_link.clicked.connect(
            lambda: self._window.settings_workspace.open_setting("updates", "databaseBackupButton")
        )
        self.recovery_space = RecoverySpace(
            self.free_recovery_space_button, self.recovery_database_link
        )
        self.backup_usage_status = self.recovery_space.status
        self.backup_usage_status.setText(auto.USAGE())
        set_search_terms(
            self.recovery_space, words.SETTINGS_ACTION_USAGE(), words.SETTINGS_ACTION_FREE()
        )
        form.addRow(self.recovery_space)
        self.backup_directory_setting.textChanged.connect(
            self._window.backup_controls.folder_edited
        )
        self.backup_retention_setting.valueChanged.connect(
            self._window.backup_controls.refresh_eligibility
        )
        # 0.8.37 (part LA): the incomplete copies startup recovery set aside, with a preview and
        # a confirmation (ui/interrupted_stage_dialog.py).
        self.clear_interrupted_stage_button: QPushButton = QPushButton(
            words.SETTINGS_ACTION_INTERRUPTED()
        )
        self.clear_interrupted_stage_button.setObjectName("clearInterruptedStageButton")
        self.clear_interrupted_stage_button.setToolTip(words.SETTINGS_INTERRUPTED_COPIES())
        self.clear_interrupted_stage_button.setProperty("actionIcon", "delete")
        self.clear_interrupted_stage_button.clicked.connect(
            self._window.backup_controls.clear_interrupted_stage
        )
        interrupted_actions = QWidget()
        interrupted_actions.setObjectName("clearInterruptedStageActions")
        interrupted_layout = QHBoxLayout(interrupted_actions)
        interrupted_layout.setContentsMargins(0, 0, 0, 0)
        interrupted_layout.setSpacing(8)
        interrupted_layout.addWidget(self.clear_interrupted_stage_button)
        interrupted_layout.addStretch(1)
        form.addRow(words.SETTINGS_ACTION_COPIES(), interrupted_actions)
        clear_actions = QWidget()
        clear_actions_layout = QHBoxLayout(clear_actions)
        clear_actions_layout.setContentsMargins(0, 0, 0, 0)
        clear_actions_layout.setSpacing(8)
        self.backup_clear_destination_setting: QComboBox = QComboBox()
        self.backup_clear_destination_setting.setObjectName("backupClearDestinationComboBox")
        self.backup_clear_destination_setting.addItem(
            words.SETTINGS_CHOICE_DESTINATION_RECYCLE_BIN(), "recycle_bin"
        )
        self.backup_clear_destination_setting.addItem(
            words.SETTINGS_CHOICE_DESTINATION_PERMANENT(), "permanent"
        )
        clear_actions_layout.addWidget(self.backup_clear_destination_setting, 1)
        self.clear_all_backups_button: QPushButton = QPushButton(words.SETTINGS_ACTION_CLEAR())
        self.clear_all_backups_button.setObjectName("clearAllBackupsButton")
        # 0.8.36 (V-01): it removes backup files (after a preview): a removal.
        self.clear_all_backups_button.setProperty("kind", "remove")
        self.clear_all_backups_button.setProperty("actionIcon", "delete")
        self.clear_all_backups_button.setToolTip(
            "Preview and clear all terminal transaction backups. Active or recovery-required "
            "transactions are always protected."
        )
        self.clear_all_backups_button.clicked.connect(
            self._window.backup_controls._clear_all_backups
        )
        clear_actions_layout.addWidget(self.clear_all_backups_button)
        clear_actions.setObjectName("backupClearActions")
        form.addRow(words.SETTINGS_ACTION_CLEAR_LABEL(), clear_actions)
        self.backup_clear_progress: QProgressBar = QProgressBar()
        self.backup_clear_progress.setObjectName("backupClearProgressBar")
        self.backup_clear_progress.setAccessibleName("Backup cleanup progress")
        self.backup_clear_progress.setRange(0, 100)
        self.backup_clear_progress.setValue(0)
        self.backup_clear_progress.setFormat("Backup cleanup · %p%")
        self.backup_clear_progress.setVisible(False)
        form.addRow("Cleanup progress", self.backup_clear_progress)
        self._window.backup_controls.refresh_backup_usage()
        # 0.7.74: each visit shows a current figure (measured again only when a write may have
        # changed the folder since; see _refresh_backup_usage).
        ShowWatcher(self.recovery_space, self._window.backup_controls.refresh_backup_usage)
        self.content_preferences = ContentPreferences(self._window)
        self.write_safety_panel = WriteSafetyPanel(self._window, self.content_preferences)
        form.addRow(self.write_safety_panel)
        return tab

    def _build_appearance_editors(
        self, settings: UserSettings
    ) -> ApplicationAppearanceSettingsGroup:
        editors = ApplicationAppearanceSettingsGroup(
            settings, self._window._user_settings.reduced_motion
        )
        self._appearance_editors = editors
        return editors

    def show_motion_status(self, reduced: bool) -> None:
        if self._appearance_editors is not None:
            self._appearance_editors.show_motion_status(reduced)

    @property
    def row_height_setting(self) -> QComboBox:
        return self._appearance_combo("table_row_height_mode")

    @property
    def font_size_setting(self) -> QComboBox:
        return self._appearance_combo("font_size")

    @property
    def documentation_width_setting(self) -> QComboBox:
        return self._appearance_combo("documentation_width")

    def _appearance_combo(self, field: str) -> QComboBox:
        control = self.application_appearance_settings.field_widgets().get(field)
        if not isinstance(control, QComboBox):
            raise AttributeError(f"The {field} editor is constructed when Appearance opens.")
        return control

    def build_appearance_tab(self) -> QWidget:
        tab, form = self._settings_form("appearanceDiagnosticsSettingsTab")
        self.theme_setting = QComboBox()
        self.theme_setting.setObjectName("themeComboBox")
        for label, value in THEME_SWITCH_CHOICES:
            self.theme_setting.addItem(label, value)
        self.theme_setting.setCurrentIndex(
            self.theme_setting.findData(self._window._user_settings.theme)
        )
        form.addRow("Theme", self.theme_setting)
        self.application_appearance_settings: (
            ApplicationAppearanceSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            self._build_appearance_editors,
            *(row.field for row in ApplicationAppearanceSettingsGroup.rows),
            displays=ApplicationAppearanceSettingsGroup.displays,
        )
        self.diagnostics_preferences_settings: (
            DiagnosticsPreferencesSettingsGroup | DeferredSettingsGroup
        ) = self._add_settings_group(
            form,
            lambda settings: DiagnosticsPreferencesSettingsGroup(
                settings, path=self._window._diagnostics_log_path
            ),
            "diagnostics_enabled",
            "diagnostics_file_kib",
            displays=(
                DeferredDisplayRow(
                    "diagnosticsPreview",
                    words.LOG_PREVIEW.text,
                    words.LOG_SAFE.text,
                    caption=words.LOG_PREVIEW,
                ),
            ),
        )
        # 0.8.33: the responsiveness monitor (ui/responsiveness_settings.py).
        self.responsiveness_settings: ResponsivenessSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                ResponsivenessSettingsGroup,
                "responsiveness_",
            )
        )
        # 0.8.4 (part B): Windows notifications for long jobs (ui/notification_settings.py).
        self.notification_settings: NotificationSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form,
                NotificationSettingsGroup,
                "windows_notifications",
                "notification_sounds",
                search_terms=NotificationSettingsGroup.search_terms,
            )
        )
        self.home_settings: HomeSettingsGroup | DeferredSettingsGroup = self._add_settings_group(
            form,
            HomeSettingsGroup,
            "home_",
            "review_pace_",
        )
        # 0.7.72 (part A): when and for which releases updates are checked.
        self.update_check_settings: UpdateCheckSettingsGroup = UpdateCheckSettingsGroup(
            self._window._user_settings,
            credential_changed=self._window.banners.refresh_provider_credentials,
            credential_rejection_changed=lambda rejected: (
                self._window.settings_workspace.set_credential_attention("updates", rejected)
                if hasattr(self._window, "settings_workspace")
                else None
            ),
            # 0.8.58: a read-only window saves the token's changed reference through the server.
            settle_reference=lambda *args, **kwargs: self._window.credential_references.settle(
                *args, **kwargs
            ),
        )
        self.update_check_settings.add_rows(form)
        github = self.update_check_settings
        self._add_credential_test(
            github.github_row_layout,
            github.github_token_status,
            "GitHub",
            "github",
            reference=("github_credential_ref", github.github_reference),
        )
        self._credential_statuses["github"] = (
            self.update_check_settings.github_reference,
            self.update_check_settings.github_token_status,
        )
        # 0.7.95: the SQLite library and its updates (ui/v0795_settings.py).
        self.sqlite_settings: SqliteSettingsGroup | DeferredSettingsGroup = (
            self._add_settings_group(
                form, SqliteSettingsGroup, "sqlite_library", "sqlite_auto_update"
            )
        )
        # 0.8.x (unreleased; part Z): the database's size, Make the database smaller… and the
        # compression setting (ui/database_size.py); Settings places them under Safety &
        # recovery > Database size.
        self.database_size_settings: DatabaseSizeSettingsGroup = DatabaseSizeSettingsGroup(
            lambda: open_make_smaller_dialog(self._window),
            lambda: open_copies_dialog(self._window),
        )
        self.database_size_settings.add_rows(form)
        self.database_compression_settings: (
            DatabaseCompressionSettingsGroup | DeferredSettingsGroup
        ) = self._add_combo_settings_group(form, DatabaseCompressionSettingsGroup)
        factory = getattr(self._window, "_session_factory", None)
        self.database_size_settings.refresh(None if factory is None else database_path_of(factory))
        maintenance = QWidget()
        maintenance.setObjectName("recoveryMaintenanceGroup")
        maintenance_layout = QVBoxLayout(maintenance)
        maintenance_layout.setContentsMargins(0, 0, 0, 0)
        maintenance_layout.setSpacing(0)
        maintenance.setAccessibleName("Recovery, maintenance, and updates")
        set_search_terms(
            maintenance,
            "Create Database Backup",
            "Schedule Restore",
            "Export Portable Profile",
            "Check for Verified Updates",
            "Check SQLite Now",
            "Open Release Page",
            "Clear Local Report",
        )

        self.safe_mode_status = self._window.settings_form._read_only_status(
            batches.NORMAL_MODE(),
            "safeModeStatus",
            tone="neutral",
        )
        maintenance_layout.addWidget(self.safe_mode_status)

        profile_actions = QHBoxLayout()
        self.export_settings_profile_button = QPushButton(batches.EXPORT_FILE())
        self.export_settings_profile_button.setObjectName("exportSettingsProfileButton")
        self.export_settings_profile_button.setAccessibleName("Export portable settings profile")
        self.export_settings_profile_button.setToolTip(
            "Export validated preferences without credentials, library paths, backup paths, "
            "or a machine-specific fpcalc location."
        )
        self.export_settings_profile_button.clicked.connect(
            self._window.settings_form._export_settings_profile
        )
        self.import_settings_profile_button = QPushButton(batches.IMPORT_FILE())
        self.import_settings_profile_button.setProperty("actionIcon", "none")
        self.import_settings_profile_button.setObjectName("importSettingsProfileButton")
        self.import_settings_profile_button.setAccessibleName("Preview and import settings profile")
        self.import_settings_profile_button.setToolTip(
            "Validate and preview portable preference changes before saving; credentials and "
            "machine-specific paths remain unchanged."
        )
        self.import_settings_profile_button.clicked.connect(
            self._window.settings_form._import_settings_profile
        )
        profile_actions.addWidget(self.export_settings_profile_button)
        profile_actions.addWidget(self.import_settings_profile_button)
        profile_actions.addWidget(
            DocumentationLinkButton(
                "settings-profiles", self._window.navigation_controller.show_documentation
            )
        )
        self.settings_profile_status: QLabel = QLabel(batches.PORTABLE_NOTE())
        self.settings_profile_status.setObjectName("settingsProfileStatus")
        self.settings_profile_status.setAccessibleName("Settings profile status")
        self.settings_profile_status.setWordWrap(True)
        task_row(
            maintenance_layout,
            batches.SETTINGS_FILE(),
            self.settings_profile_status,
            profile_actions,
            first=True,
        )

        database_actions = QHBoxLayout()
        self.database_backup_button: QPushButton = QPushButton(batches.BACK_UP_DATABASE())
        self.database_backup_button.setObjectName("databaseBackupButton")
        self.database_backup_button.setToolTip(
            "Create a verified SQLite snapshot containing application state, not MP3 files."
        )
        self.database_backup_button.clicked.connect(
            self._window.maintenance_controller._create_database_backup
        )
        self.database_restore_button: QPushButton = QPushButton(batches.RESTORE_COPY())
        self.database_restore_button.setObjectName("databaseRestoreButton")
        self.database_restore_button.setToolTip(
            "Validate and stage a database backup. Replacement occurs only before the next launch."
        )
        self.database_restore_button.clicked.connect(
            self._window.maintenance_controller._schedule_database_restore
        )
        database_actions.addWidget(self.database_backup_button)
        database_actions.addWidget(self.database_restore_button)
        review_copy = self._window.install_offers.incomplete_button()
        if review_copy is not None:
            maintenance_layout.addWidget(review_copy, alignment=Qt.AlignmentFlag.AlignLeft)
        self.database_maintenance_blocked: QLabel = QLabel()
        self.database_maintenance_blocked.setWordWrap(True)
        self.database_maintenance_blocked.hide()
        maintenance_layout.addWidget(self.database_maintenance_blocked)
        self.database_maintenance_status: QLabel = QLabel(batches.NO_RESTORE())
        self.database_maintenance_status.setObjectName("databaseMaintenanceStatus")
        self.database_maintenance_status.setWordWrap(True)
        self.database_backup_button.setAccessibleName(words.SETTINGS_ACTION_DATABASE_BACKUP())
        self.database_restore_button.setAccessibleName(
            batches.DATABASE_COPY() + " · " + batches.RESTORE_COPY()
        )
        task_row(
            maintenance_layout,
            batches.DATABASE_COPY(),
            self.database_maintenance_status,
            database_actions,
        )
        self.backup_failure = BackupFailure(self.database_backup_button)
        maintenance_layout.addWidget(self.backup_failure)
        self.backup_verified = QLabel()
        self.backup_verified.setObjectName("lastVerifiedDatabaseBackup")
        self.backup_verified.setTextFormat(Qt.TextFormat.PlainText)
        self.backup_verified.setWordWrap(True)
        self.backup_verified.hide()
        maintenance_layout.addWidget(self.backup_verified)
        self.unused_restore_copies_status: QLabel = QLabel()
        self.unused_restore_copies_status.setWordWrap(True)
        self.unused_restore_copies_status.hide()
        maintenance_layout.addWidget(self.unused_restore_copies_status)
        self.unused_restore_copies_button: QPushButton = QPushButton(
            "Review unused restore copies…"
        )
        self.unused_restore_copies_button.setObjectName("reviewUnusedRestoreCopiesButton")
        self.unused_restore_copies_button.clicked.connect(
            self._window.maintenance_controller._confirm_unused_restore_copies
        )
        self.unused_restore_copies_button.hide()
        maintenance_layout.addWidget(self.unused_restore_copies_button)

        crash_actions = QHBoxLayout()
        self.export_crash_report_button: QPushButton = QPushButton(batches.EXPORT_FILE())
        self.export_crash_report_button.setProperty("actionIcon", "none")
        self.export_crash_report_button.setObjectName("exportCrashReportButton")
        self.export_crash_report_button.clicked.connect(
            self._window.maintenance_controller._export_crash_report
        )
        self.clear_crash_report_button: QPushButton = QPushButton(batches.CLEAR_REPORT())
        self.clear_crash_report_button.setObjectName("clearCrashReportButton")
        self.clear_crash_report_button.clicked.connect(
            self._window.maintenance_controller._clear_crash_report
        )
        crash_actions.addWidget(self.export_crash_report_button)
        crash_actions.addWidget(self.clear_crash_report_button)
        self.crash_report_blocked: QLabel = QLabel()
        self.crash_report_blocked.setWordWrap(True)
        self.crash_report_blocked.hide()
        maintenance_layout.addWidget(self.crash_report_blocked)
        self.crash_report_status: QLabel = QLabel()
        self.crash_report_status.setObjectName("crashReportStatus")
        self.crash_report_status.setWordWrap(True)
        self.export_crash_report_button.setAccessibleName(
            batches.CRASH() + " · " + batches.EXPORT_FILE()
        )
        self.clear_crash_report_button.setAccessibleName(
            batches.CRASH() + " · " + batches.CLEAR_REPORT()
        )
        task_row(maintenance_layout, batches.CRASH(), self.crash_report_status, crash_actions)

        update_actions = QHBoxLayout()
        self.check_updates_button: QPushButton = QPushButton(batches.CHECK_UPDATE())
        self.check_updates_button.setObjectName("checkUpdatesButton")
        self.check_updates_button.setToolTip(
            "Check GitHub now (the releases Releases to check names). Contacts only the public "
            "GitHub API; no library data is sent and nothing is installed."
        )
        self.check_updates_button.clicked.connect(
            self._window.maintenance_controller._check_for_updates
        )
        self.open_update_page_button: QPushButton = QPushButton(batches.RELEASE_PAGE())
        self.open_update_page_button.setObjectName("openUpdatePageButton")
        self.open_update_page_button.setEnabled(False)
        self.open_update_page_button.clicked.connect(
            self._window.maintenance_controller._open_verified_update_page
        )
        update_actions.addWidget(self.check_updates_button)
        update_actions.addWidget(self.open_update_page_button)
        update_actions.addWidget(
            DocumentationLinkButton(
                "maintenance", self._window.navigation_controller.show_documentation
            )
        )
        self.manual_update_blocked: QLabel = QLabel()
        self.manual_update_blocked.setWordWrap(True)
        self.manual_update_blocked.hide()
        maintenance_layout.addWidget(self.manual_update_blocked)
        self.update_check_status: QLabel = QLabel(
            schedule_text(self._window._user_settings.update_check_schedule)
        )
        self.update_check_status.setObjectName("updateCheckStatus")
        self.update_check_status.setAccessibleName("Update check status")
        self.update_check_status.setWordWrap(True)
        self.check_updates_button.setAccessibleName(
            batches.APP_UPDATES() + " · " + batches.CHECK_UPDATE()
        )
        task_row(
            maintenance_layout, batches.APP_UPDATES(), self.update_check_status, update_actions
        )
        addon_action = QPushButton(batches.CHANGE_ADDONS())
        addon_action.setObjectName("manageOptionalAddonsButton")
        addon_action.setAccessibleName(words.INSTALLER_MODIFY())
        addon_action.setMinimumHeight(24)
        addon_action.setProperty("actionIcon", "none")
        addon_action.clicked.connect(open_addon_setup)
        addons = QHBoxLayout()
        addons.addWidget(addon_action)
        task_row(maintenance_layout, batches.ADDONS(), QLabel(batches.EXTRAS()), addons)
        sign_in_action = self._window.install_offers.sign_in_button()
        if sign_in_action is not None:
            maintenance_layout.addWidget(sign_in_action, alignment=Qt.AlignmentFlag.AlignLeft)
        if not self._window._safe_mode and self._window._user_settings.musicbrainz_mirror_url:
            mirror = QPushButton("MusicBrainz in BeatNeat status…")
            mirror.setMinimumHeight(28)
            mirror.setAccessibleName("MusicBrainz in BeatNeat status")

            def configure_mirror() -> None:
                from beatneat.ui.local_mirror import configure

                configure(
                    self._window, url=self._window._user_settings.musicbrainz_mirror_url or ""
                )

            mirror.clicked.connect(configure_mirror)
            maintenance_layout.addWidget(mirror, alignment=Qt.AlignmentFlag.AlignLeft)
        rename_action = self._window.install_offers.settings_button()
        if rename_action is not None:
            maintenance_layout.addWidget(rename_action, alignment=Qt.AlignmentFlag.AlignLeft)
        move_action = self._window.install_offers.move_button()
        if move_action is not None:
            maintenance_layout.addWidget(move_action, alignment=Qt.AlignmentFlag.AlignLeft)
        if getattr(sys, "frozen", False):
            addon_note = QLabel(
                "Optional add-ons need the guided uv installer. It can use your current "
                "settings and database. Close this copy and stop its background server before "
                "switching."
            )
            addon_note.setWordWrap(True)
            maintenance_layout.addWidget(addon_note)
        # 0.7.95: the SQLite this window runs on, the latest known and an update
        # staged for the next start; Check SQLite Now checks (and, automatic, installs) at once.
        sqlite_actions = QHBoxLayout()
        self.check_sqlite_button: QPushButton = QPushButton(batches.CHECK_UPDATE())
        self.check_sqlite_button.setObjectName("checkSqliteButton")
        self.check_sqlite_button.setToolTip(
            "Check sqlite.org and PyPI's pysqlite3 now; with SQLite updates = Check and update "
            "automatically, a newer bundled SQLite is verified, self-tested and installed for "
            "the next start. No library data is sent."
        )
        self.check_sqlite_button.clicked.connect(
            self._window.maintenance_controller._check_sqlite_now
        )
        sqlite_actions.addWidget(self.check_sqlite_button)
        self.sqlite_check_blocked: QLabel = QLabel()
        self.sqlite_check_blocked.setWordWrap(True)
        self.sqlite_check_blocked.hide()
        maintenance_layout.addWidget(self.sqlite_check_blocked)
        self.sqlite_status_label: QLabel = QLabel("")
        self.sqlite_status_label.setObjectName("sqliteStatusLabel")
        self.sqlite_status_label.setAccessibleName("SQLite version and updates")
        self.sqlite_status_label.setWordWrap(True)
        self.check_sqlite_button.setAccessibleName(
            batches.SQLITE_NAME() + " · " + batches.CHECK_UPDATE()
        )
        task_row(
            maintenance_layout, batches.SQLITE_NAME(), self.sqlite_status_label, sqlite_actions
        )
        self.maintenance_recovery_link = CategoryLink(batches.MUSIC_LINK())
        self.maintenance_recovery_link.clicked.connect(
            lambda: self._window.settings_workspace.open_setting("safety", "backupUsageStatus")
        )
        maintenance_layout.addWidget(
            self.maintenance_recovery_link, alignment=Qt.AlignmentFlag.AlignLeft
        )
        form.addRow(maintenance)
        self._window._verified_update_url = None
        self._window.maintenance_controller._refresh_maintenance_status()
        return tab

    def v08xy_group(self) -> V08XYSettingsGroup | DeferredSettingsGroup:
        return self.v08xy_settings
