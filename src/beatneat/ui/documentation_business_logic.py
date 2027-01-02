"""In-app technical documentation: how BeatNeat decides, and which settings govern it.

The companion Markdown document is ``docs/business-logic.md`` with its pages in
``docs/business-logic/``. Keep both in step: this module is
the reader-facing summary with deep links into Settings, while the Markdown adds source
references and the complete tuning table.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from beatneat.messages import viewing_draft
from beatneat.providers.acoustid_keys import (
    ACOUSTID_APPLICATION_KEY_DESCRIPTION,
    ACOUSTID_APPLICATION_KEY_LABEL,
)
from beatneat.ui import messages_folder_trust as trust
from beatneat.ui import messages_full_auto as auto
from beatneat.ui import messages_inbox as inbox
from beatneat.ui import messages_pages as pages
from beatneat.ui import messages_settings as settings_words
from beatneat.ui import messages_write_safety as safety
from beatneat.ui.documentation_model import (
    DocCallout,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocSettingsLinks,
    DocTable,
    DocText,
    DocumentationSection,
    SettingsLink,
    bullets,
    register_control_groups,
    setting,
    setting_anchor,
)
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.setting_details import SETTING_DETAILS, SettingDetails
from beatneat.ui.setting_details.render import details_html
from beatneat.ui.setting_details.render import topic as _topic
from beatneat.ui.settings_layout import (
    GROUPS_BY_KEY,
    SETTINGS_GROUPS,
    WORKSPACE_FIELDS,
    SettingPlacement,
    reference_placement,
)


@dataclass(frozen=True, slots=True)
class SettingReference:
    """What one persisted ``UserSettings`` field governs and the control, if it has one."""

    field: str
    tab: str
    control: str
    label: str
    default: str
    governs: str

    @property
    def display_default(self) -> str:
        """An admitted desktop can name its own folder. Offline documentation stays portable."""
        if self.field in {"automation_token_file", "automation_playback_token_file"}:
            from beatneat.automation.access import (
                PLAYBACK_TOKEN_FILE_NAME,
                TOKEN_FILE_NAME,
                default_token_directory,
            )
            from beatneat.platform_paths import has_admitted_paths

            if has_admitted_paths():
                name = (
                    TOKEN_FILE_NAME
                    if self.field == "automation_token_file"
                    else PLAYBACK_TOKEN_FILE_NAME
                )
                return str(default_token_directory() / name)
        return self.default

    @property
    def link(self) -> SettingsLink:
        return SettingsLink(self.tab, self.control, self.label)

    @property
    def details(self) -> SettingDetails | None:
        """The setting's detailed explanation (``ui/setting_details``); ``governs`` stays the
        one-line summary."""

        if self.field.startswith("tool_"):
            from beatneat.ui.setting_details.tool_defaults import ROWS
            from beatneat.ui.setting_details.tool_defaults import details as tool_details

            return tool_details(next(row for row in ROWS if row.field == self.field))
        if self.field == "main_menu_form" and viewing_draft():
            from beatneat.ui.setting_details.appearance import menu_details

            return menu_details(display=True)
        if self.field == "notification_sounds":
            from beatneat.ui.setting_details.notifications import sounds_details

            return sounds_details()
        if self.field == "trusted_tag_folders":
            from beatneat.ui.setting_details.integrity import folder_trust_details

            return folder_trust_details()
        if self.field == "write_confirmation_policy" and viewing_draft():
            from beatneat.ui.setting_details.safety import question_details

            return question_details(display=True)
        details = SETTING_DETAILS.get(self.field)
        if (
            details is None
            or not viewing_draft()
            or self.field not in settings_words.DETAIL_MESSAGES
        ):
            return details
        messages = settings_words.DETAIL_MESSAGES[self.field]
        if self.field == "accuracy_report_schedule":
            messages = (*messages, pages.ANALYTICS_ACCURACY_PATH)
        translated = {message.text: message() for message in messages}

        def read(text: str) -> str:
            return translated.get(text, text)

        return replace(
            details,
            decides=read(details.decides),
            interactions=read(details.interactions),
            example=read(details.example),
            default=read(details.default),
            when_to_change=read(details.when_to_change),
            safety=read(details.safety),
            options=tuple(
                replace(option, effect=read(option.effect)) for option in details.options
            ),
        )

    @property
    def topic(self) -> str:
        """The setting's name: its own title when it shares a row, else the row's label."""

        return _topic(self, self.details)

    @property
    def placement(self) -> SettingPlacement:
        """Where the Settings workspace shows the setting (``ui/settings_layout.py``)."""

        return reference_placement(self.field, self.tab)

    @property
    def group(self) -> str:
        """The key of the Settings group that shows the setting."""

        return self.placement.group


def _ref(
    field: str, tab: str, control: str, label: str, default: str, governs: str
) -> SettingReference:
    return SettingReference(field, tab, control, label, default, governs)


# Settings with controls, in the order of the forms that build their rows.
def _tool_references() -> tuple[SettingReference, ...]:
    from beatneat.config import UserSettings
    from beatneat.ui.setting_details.tool_defaults import ROWS

    refs = []
    for row in ROWS:
        default = UserSettings.model_fields[row.field].default
        caption = next(
            (
                label if isinstance(label, str) else label.text
                for key, label in row.choices
                if key == default
            ),
            "On" if default else "Off",
        )
        refs.append(
            _ref(
                row.field,
                "library",
                row.control,
                row.label.text,
                caption,
                row.note.text.split(". ")[0] + ".",
            )
        )
    return tuple(refs)


SETTINGS_REFERENCE: tuple[SettingReference, ...] = (
    *_tool_references(),
    # Library
    _ref(
        "default_library_location",
        "library",
        "defaultLibraryLocationEdit",
        "Default location",
        "None",
        "Set the starting folder for desktop file and folder pickers.",
    ),
    _ref(
        "scan_hidden_folders",
        "library",
        "scanHiddenFoldersCheckBox",
        "Scan hidden folders",
        "Off",
        "Include folders with a leading dot in recursive scans and coverage checks.",
    ),
    _ref(
        "default_recursive",
        "library",
        "defaultRecursiveCheckBox",
        "Default recursion",
        "On",
        "Start with Include subfolders checked when adding library folders.",
    ),
    _ref(
        "scan_batch_size",
        "library",
        "scanBatchSizeSpinBox",
        "Database batch size",
        "500",
        "Choose how many files a scan records per database batch.",
    ),
    _ref(
        "library_rescan_after_rule_change",
        "library",
        "libraryRescanAfterRuleChangeComboBox",
        "Rescan after a rule change",
        "Propose",
        "Suggest a rescan or start one when idle after changes to what scans find.",
    ),
    _ref(
        "library_coverage_check_days",
        "library",
        "libraryCoverageCheckDaysSpinBox",
        "Coverage check",
        "Off",
        "Suggest a coverage check when a library root goes this long without a full scan.",
    ),
    _ref(
        "library_recent_changes_days",
        "library",
        "libraryRecentChangesDaysSpinBox",
        "Recently changed window",
        "30 days",
        "Choose how far back Recently changed looks for file changes.",
    ),
    _ref(
        "library_recent_changes_include_outside",
        "library",
        "libraryRecentChangesIncludeOutsideCheckBox",
        "Changes made outside BeatNeat",
        "Off",
        "Include changes found by comparing later scans with earlier file snapshots.",
    ),
    _ref(
        "library_track_details_open",
        "library",
        "libraryTrackDetailsOpenCheckBox",
        "Track details pane",
        "On",
        "Start the Library with the Track details pane open.",
    ),
    _ref(
        "library_track_cover_thumbnails",
        "library",
        "libraryTrackCoverThumbnailsCheckBox",
        "Track cover thumbnails",
        "On",
        "Show the Cover column when Library opens.",
    ),
    # 0.8.61: what a plain click on an Analytics chart's mark does.
    _ref(
        "analytics_chart_click",
        "library",
        "analyticsChartClickComboBox",
        "Clicking a chart",
        "Opens its tracks in Library",
        "Choose whether a click on a chart opens that mark's tracks or selects it.",
    ),
    # Genres over time (unreleased): how its charts count.
    _ref(
        "genres_over_time_year",
        "library",
        "genreHistoryYearComboBox",
        "Genre charts' year",
        "Original release year",
        "Choose which year the genre charts start with.",
    ),
    _ref(
        "genres_over_time_counting",
        "library",
        "genreHistoryCountingComboBox",
        "Tracks with several genres",
        "A share of each genre",
        "Choose how a track with several genres counts in the genre charts.",
    ),
    _ref(
        "genres_over_time_other",
        "library",
        "genreHistoryOtherComboBox",
        "Genres outside the families",
        "Only when the track has no other genre",
        "Choose when a genre outside the families counts as Other.",
    ),
    _ref(
        "genres_over_time_artist_names",
        "library",
        "genreHistoryArtistNamesComboBox",
        "Artist names in genre charts",
        "Spellings that differ only slightly together",
        "Choose how an artist's tracks are found when you pick a band.",
    ),
    _ref(
        "genres_over_time_plays",
        "library",
        "genreHistoryPlaysComboBox",
        "Plays from several programs",
        "Add them up",
        "Choose how plays from Plex, JRiver and Kodi combine in the genre charts.",
    ),
    _ref(
        "genres_over_time_plays_account",
        "library",
        "genreHistoryPlaysAccountLineEdit",
        "Whose Plex plays",
        "Everyone in your Plex Home",
        "Choose whose Plex plays the genre charts count at first.",
    ),
    _ref(
        "plex_plays_read_all_again",
        "library",
        "plexPlaysReadAllAgainComboBox",
        "Read all Plex plays again",
        "Every month",
        "Choose how often Plex's whole play history is read again, so deleted plays stop counting.",
    ),
    # The library statistics history (ui/library_statistics_settings.py).
    _ref(
        "library_statistics_retention",
        "library",
        "libraryStatisticsRetentionComboBox",
        "Statistics history",
        "Standard",
        "Choose how much past detail to keep in the Library statistics charts.",
    ),
    # The cover facts (ui/cover_facts_settings.py).
    _ref(
        "cover_facts_at_scan",
        "library",
        "coverFactsAtScanComboBox",
        "Cover facts during scans",
        "Record during scans",
        "Record cover details during scans so Albums can flag small or mixed covers.",
    ),
    _ref(
        "cover_facts_read_workers",
        "library",
        "coverFactsReadWorkersSpinBox",
        "Cover facts: files read at once",
        "2",
        "Choose how many files Read cover facts checks at once.",
    ),
    # 0.8.35 (part QD): worker processes and the share's read lanes
    # (ui/parallel_work_settings.py).
    _ref(
        "worker_processes",
        "library",
        "workerProcessesSpinBox",
        "Worker processes",
        "Automatic",
        "Choose how many processes share work such as classifying tracks or reading tags.",
    ),
    _ref(
        "nas_read_lanes",
        "library",
        "nasReadLanesSpinBox",
        "Network share: files read at once",
        "8",
        "Limit how many files workers read from a share at once during scans and classification.",
    ),
    # 0.8.37 (part RP): the Full decode check (ui/decode_verify_settings.py).
    _ref(
        "decode_verify_sensitivity",
        "library",
        "decodeVerifySensitivityComboBox",
        "Full decode check: sensitivity",
        "Standard",
        "How strictly the full decode check judges errors, silence and length differences.",
    ),
    _ref(
        "decode_verify_damaged_files",
        "library",
        "decodeVerifyDamagedFilesComboBox",
        "Full decode check: damaged files",
        "Hold for manual review",
        "Choose whether files the Full decode check finds damaged are held for Review.",
    ),
    _ref(
        "decode_verify_workers",
        "library",
        "decodeVerifyWorkersSpinBox",
        "Full decode check: files decoded at once",
        "8",
        "Set how many files the Full decode check decodes at once.",
    ),
    _ref(
        "decode_verify_share_pause_ms",
        "library",
        "decodeVerifySharePauseSpinBox",
        "Full decode check: pause on a network share",
        "0 ms",
        "Set how long the Full decode check pauses between reads on a network share.",
    ),
    _ref(
        "loudness_tags_enabled",
        "library",
        "loudnessTagsEnabledCheckBox",
        "Allow loudness tag writes",
        "Off",
        "Offers separately confirmed ReplayGain writes. The read-only audit is always available.",
    ),
    _ref(
        "loudness_tags_reference_lufs",
        "library",
        "loudnessTagsReferenceSpinBox",
        "Reference loudness",
        "-18 LUFS",
        "The target playback loudness used to calculate ReplayGain gain. Range -30 to -10 LUFS.",
    ),
    _ref(
        "loudness_tags_album",
        "library",
        "loudnessTagsAlbumCheckBox",
        "Album gain and peak",
        "On",
        "Preview a shared gain and peak for a complete, selected album.",
    ),
    _ref(
        "loudness_tags_true_peak",
        "library",
        "loudnessTagsTruePeakCheckBox",
        "True peak",
        "On",
        "Measure between-sample peaks as well as peaks at samples.",
    ),
    _ref(
        "loudness_tags_write_mode",
        "library",
        "loudnessTagsWriteModeComboBox",
        "Existing loudness tags",
        "Only where missing",
        "Keep already stored values or recalculate the selected tracks and whole albums.",
    ),
    _ref(
        "audio_leveling_method",
        "library",
        "audioLevelingMethodComboBox",
        "Leveling method",
        "Tags only",
        "Start Audio leveling with playback tags, lossless MP3 and AAC gain, or re-encoding.",
    ),
    _ref(
        "audio_leveling_mode",
        "library",
        "audioLevelingModeComboBox",
        "Leveling mode",
        "Track",
        "Choose gains for individual tracks, a whole album, or both.",
    ),
    _ref(
        "audio_leveling_target_lufs",
        "library",
        "audioLevelingTargetComboBox",
        "Leveling target loudness",
        "-18 LUFS (ReplayGain 2.0)",
        "Choose the initial target for Audio leveling. Peak protection can limit the gain.",
    ),
    _ref(
        "audio_leveling_missing_only",
        "library",
        "audioLevelingMissingOnlyCheckBox",
        "Skip tracks with loudness tags",
        "On",
        "Open Audio leveling with its scope limited to tracks without loudness tags.",
    ),
    _ref(
        "audio_leveling_allow_lossy_reencode",
        "library",
        "audioLevelingAllowLossyReencodeCheckBox",
        "Allow lossy re-encoding",
        "Off",
        "Decide whether the re-encoding method can include lossy sources, which may lose quality.",
    ),
    _ref(
        "audio_leveling_physical_both",
        "library",
        "audioLevelingPhysicalBothComboBox",
        "Leveling Both with audio gain",
        "Album gain and playback tags",
        "Let Both apply album gain and measure playback tags, or offer Both for tags only.",
    ),
    _ref(
        "audio_leveling_aac_gain",
        "library",
        "audioLevelingAacGainComboBox",
        "AAC files with lossless gain",
        "Lossless gain",
        "Give AAC-LC files lossless frame gain with the lossless method, or playback tags only.",
    ),
    _ref(
        "sound_lossy_source_bits",
        "library",
        "soundLossySourceBitsComboBox",
        "FLAC from lossy songs",
        "16 bit",
        "How many bits a lossless file has that is made from an MP3 or another lossy song.",
    ),
    _ref(
        "sound_new_songs",
        "library",
        "soundNewSongsComboBox",
        "Recipe on new songs",
        "No",
        "Whether a saved Sound workshop recipe runs on songs that are new in your Library.",
    ),
    _ref(
        "sound_new_songs_recipe",
        "library",
        "soundNewSongsRecipeComboBox",
        "Recipe for new songs",
        "None",
        "Which of your saved recipes runs on new songs.",
    ),
    _ref(
        "sound_new_songs_folder",
        "library",
        "soundNewSongsFolderEdit",
        "Folder for copies of new songs",
        "None",
        "Where the copies go when the recipe only makes copies in another folder.",
    ),
    _ref(
        "audio_trim_silence_seconds",
        "library",
        "audioTrimSilenceSecondsSpinBox",
        "Shortest silence to report",
        "3 s",
        "List songs with at least this much silence at an end. Range 1 to 60 seconds.",
    ),
    _ref(
        "audio_trim_keep_seconds",
        "library",
        "audioTrimKeepSecondsSpinBox",
        "Silence kept at a cut",
        "0.5 s",
        "How long a trimmed song stays quiet at each end. Range 0 to 5 seconds.",
    ),
    _ref(
        "audio_trim_silence_level_db",
        "library",
        "audioTrimSilenceLevelSpinBox",
        "Loudest background noise",
        "-60 dB",
        "The noise a quiet stretch may have and still count. Range -80 to -40 dB.",
    ),
    _ref(
        "cover_facts_at_write",
        "library",
        "coverFactsAtWriteComboBox",
        "Cover facts after writes",
        "Read again after each write",
        "Choose whether to refresh embedded cover details after files change.",
    ),
    _ref(
        "duration_display",
        "library",
        "durationDisplayComboBox",
        "Duration display",
        "Seconds",
        "Show track lengths in seconds or minutes and seconds.",
    ),
    _ref(
        "full_auto_processing_enabled",
        "library",
        "fullAutoProcessingCheckBox",
        "Full Auto Process",
        "Off",
        "Master switch for automatic approval, artwork embedding and file changes.",
    ),
    _ref(
        "confirm_full_auto_processing",
        "library",
        "confirmFullAutoProcessingCheckBox",
        "Full Auto confirmation",
        "On",
        auto.CONTINUE_SUMMARY.text,
    ),
    _ref(
        "full_auto_media_server_history",
        "library",
        "fullAutoMediaServerHistoryComboBox",
        "When a change would lose history in Jellyfin or Emby",
        "Ask me in Review",
        "Keep affected songs in Review unless you accept the risk to their server history.",
    ),
    _ref(
        "full_auto_cue_sheets",
        "library",
        "fullAutoCueSheetsComboBox",
        "When moving a song could break a cue sheet",
        "Hold for Review",
        "Keep the current path if a cue sheet names this song or cannot be checked.",
    ),
    _ref(
        "full_auto_album_move_undo",
        "library",
        "fullAutoAlbumMoveUndoCheckBox",
        "Full Auto album move Undo",
        "Off",
        "Offer one verified Undo for the completed tracks and companions of a confirmed "
        "album move.",
    ),
    _ref(
        "full_auto_reviewed_metadata",
        "library",
        "fullAutoReviewedMetadataComboBox",
        auto.REVIEWED_METADATA.text,
        auto.REVIEW_PROTECT.text,
        auto.REVIEW_SUMMARY.text,
    ),
    _ref(
        "full_auto_moderate_evidence",
        "library",
        "fullAutoModerateEvidenceComboBox",
        "Moderate evidence",
        "Write confident fields",
        auto.MODERATE_OPTIONS(),
    ),
    # 0.8.x (unreleased; part C): a kept album's proposal (ui/v08xc_settings.py).
    _ref(
        "kept_release_follow_up",
        "library",
        "keptReleaseFollowUpComboBox",
        "Kept album after an identity-only write",
        "Send its proposal back to Review",
        "Send a better proposed album back to Review after Full Auto keeps the current album.",
    ),
    _ref(
        "full_auto_reviewed_cover_on_held_tracks",
        "library",
        "fullAutoReviewedCoverOnHoldCheckBox",
        "Held tracks' covers",
        "On",
        "Let Full Auto write a reviewed cover for a held track while leaving its tags alone.",
    ),
    _ref(
        "full_auto_reviewed_cover_store",
        "library",
        "fullAutoReviewedCoverStoreCheckBox",
        "Reviewed covers: keep the bytes",
        "On",
        "Keep checked copies of reviewed covers so a write can reuse the approved image.",
    ),
    _ref(
        "full_auto_reviewed_cover_retry",
        "library",
        "fullAutoReviewedCoverRetryCheckBox",
        "Reviewed covers: retry alone",
        "On",
        "Save approved tags now and retry the reviewed cover if it cannot be fetched or matched.",
    ),
    _ref(
        "full_auto_verify_va_originals",
        "library",
        "fullAutoVerifyVaOriginalsCheckBox",
        "Various Artists originals",
        "On",
        "Let Full Auto settle a correctly tagged Various Artists original without writing.",
    ),
    _ref(
        "full_auto_hold_compilation_albums",
        "library",
        "fullAutoHoldCompilationAlbumsCheckBox",
        "Compilation albums",
        "On",
        "Keep unproven compilations and changes that retain a generic sleeve in Review.",
    ),
    _ref(
        "full_auto_single_album_proof",
        "library",
        "fullAutoSingleAlbumProofCheckBox",
        "Singles as albums",
        "On",
        "Require proof that no album carries the song before Full Auto files it as a single.",
    ),
    # Reviewed-cover size and sources, and Full Auto's identity holds (ui/rereview_settings.py).
    _ref(
        "reviewed_cover_min_pixels",
        "library",
        "reviewedCoverMinPixelsSpinBox",
        "Reviewed covers: preferred minimum size",
        "300 px",
        "Set the preferred minimum for the shorter side of a reviewed cover.",
    ),
    _ref(
        "reviewed_cover_below_minimum",
        "library",
        "reviewedCoverBelowMinimumComboBox",
        "Reviewed covers: below the preferred size",
        "Allow it when nothing larger exists",
        "Choose when to accept a reviewed cover smaller than the preferred size.",
    ),
    _ref(
        "reviewed_cover_discogs_full_size",
        "library",
        "reviewedCoverDiscogsFullSizeCheckBox",
        "Reviewed covers: Discogs full size",
        "On",
        "Use the full-size version of a reviewed Discogs cover when it is available.",
    ),
    _ref(
        "reviewed_cover_discogs_same_url",
        "library",
        "reviewedCoverDiscogsSameUrlCheckBox",
        "Reviewed covers: Discogs reviewer download",
        "On",
        "Accept a Discogs cover when its signed link proves it is the reviewed image.",
    ),
    # Re-encoded and unavailable reviewed covers.
    _ref(
        "reviewed_cover_reencoded_pin",
        "library",
        "reviewedCoverReencodedPinComboBox",
        "Reviewed covers: re-encoded image",
        "Accept the same picture",
        "Choose whether to accept the same reviewed picture when a provider re-encodes it.",
    ),
    _ref(
        "reviewed_cover_caa_rendition_fallback",
        "library",
        "reviewedCoverCaaRenditionFallbackComboBox",
        "Reviewed covers: Cover Art Archive rendition",
        "Try the image's other renditions",
        "Try other sizes of the same image if a reviewed Cover Art Archive link fails.",
    ),
    # Large Cover Art Archive originals and the cover-retry check.
    _ref(
        "reviewed_cover_caa_large_original",
        "library",
        "reviewedCoverCaaLargeOriginalComboBox",
        "Reviewed covers: large Cover Art Archive originals",
        "Use the pinned rendition",
        "Choose the fallback when a Cover Art Archive original cannot be decoded safely.",
    ),
    _ref(
        "cover_retry_verification",
        "library",
        "coverRetryVerificationComboBox",
        "Reviewed covers: verify each retry",
        "Check each retried cover",
        "Check that each cover-only retry ended with the approved front cover.",
    ),
    # Reviewed-cover resolution (ui/v0796c_settings.py).
    _ref(
        "full_auto_reviewed_cover_resolution",
        "library",
        "fullAutoReviewedCoverResolutionComboBox",
        "Reviewed covers: resolution",
        "From the stored copy",
        "Choose whether Full Auto reuses the checked cover or searches the providers again.",
    ),
    _ref(
        "full_auto_fingerprint_disagrees_release",
        "library",
        "fullAutoFingerprintDisagreesReleaseComboBox",
        "Catalog album the fingerprint disputes",
        "Leave the album for Review",
        "Hold album and date for Review when a proposal conflicts with the fingerprint.",
    ),
    _ref(
        "full_auto_unreliable_header_duration",
        "library",
        "fullAutoUnreliableHeaderDurationComboBox",
        "Unreliable file header",
        "Leave the album for Review",
        "Choose how Full Auto handles an audio length that disagrees with the file header.",
    ),
    _ref(
        "full_auto_placeholder_title",
        "library",
        "fullAutoPlaceholderTitleComboBox",
        "Placeholder titles",
        "Leave it for Review",
        "Choose whether to hold a proposal based on an unconfirmed placeholder title.",
    ),
    _ref(
        "duration_mismatch_hold",
        "library",
        "durationMismatchHoldComboBox",
        "Damaged or joined file (length mismatch)",
        "Hold it for a listen",
        "Choose whether to hold a file whose decoded audio is much longer than its header says.",
    ),
    # Fingerprint identity and alignment (ui/fingerprint_identity_settings.py).
    _ref(
        "identity_fingerprint_conflict",
        "library",
        "identityFingerprintConflictComboBox",
        "Fingerprint names another act",
        "Hold it for a listen",
        "Choose what to do when a strong fingerprint match disagrees with the artist and title.",
    ),
    _ref(
        "fingerprint_alignment_max_seconds",
        "library",
        "fingerprintAlignmentMaxSecondsSpinBox",
        "Fingerprint alignment window",
        "60 s",
        "Set how far apart matching audio fingerprints can be shifted when compared.",
    ),
    _ref(
        "reviewer_decisions_in_full_auto",
        "library",
        "reviewerDecisionsInFullAutoCheckBox",
        "Reviewer decisions",
        "On",
        "Apply recorded reviewer decisions when Full Auto decides what to do with a track.",
    ),
    _ref(
        "reviewer_decision_stale_route",
        "library",
        "reviewerDecisionStaleRouteComboBox",
        "Stale decisions",
        "Take the ordinary route",
        "Choose what Full Auto does when a recorded review decision no longer fits.",
    ),
    _ref(
        "reviewer_decision_pending_attention",
        "library",
        "reviewerDecisionPendingAttentionCheckBox",
        "Pending decisions",
        "Off",
        "Flag Full Auto tracks whose chosen release has yet to appear in research.",
    ),
    _ref(
        "reviewer_decision_covers_in_full_auto",
        "library",
        "reviewerDecisionCoversInFullAutoCheckBox",
        "Cover decisions",
        "On",
        "Use the reviewed cover in Full Auto when the batch supplies no cover choice.",
    ),
    _ref(
        "reviewer_decisions_close_research",
        "library",
        "reviewerDecisionsCloseResearchCheckBox",
        "Research after a decision",
        "On",
        "Keep reviewed tracks out of the research queue while their decisions still fit.",
    ),
    _ref(
        "full_auto_cover_only_without_candidate",
        "library",
        "fullAutoCoverOnlyWithoutCandidateCheckBox",
        "Covers without a candidate",
        "On",
        "Allow an approved cover to be written when the track has no current Review proposal.",
    ),
    _ref(
        "full_auto_quarantine_compilation_folder_art",
        "library",
        "fullAutoQuarantineSleeveFolderArtCheckBox",
        "Compilation sleeves as folder art",
        "On",
        "Move obsolete compilation images into recovery after a batch moves the tracks.",
    ),
    _ref(
        "full_auto_keep_live_remix_sources",
        "library",
        "fullAutoKeepLiveRemixSourcesCheckBox",
        "Live and remix sources",
        "On",
        "Keep a live or remix source when a held proposal names a different recording.",
    ),
    _ref(
        "full_auto_album_folder_min_tracks",
        "library",
        "fullAutoAlbumFolderMinTracksSpinBox",
        "Album folder size",
        "3 tracks",
        "Set how many matching tracks let Full Auto trust a consistent album folder.",
    ),
    _ref(
        "album_change_track_numbers",
        "library",
        "albumChangeTrackNumbersComboBox",
        "Track numbers on album change",
        "New release's numbers, else clear",
        "Track/disc numbers when an approval moves a track to another album.",
    ),
    _ref(
        "approve_values_without_research",
        "library",
        "approveValuesWithoutResearchCheckBox",
        "Approve values without research",
        "On",
        "Allow approval of your own tag values before a track has been identified.",
    ),
    _ref(
        "review_garbled_letters",
        "library",
        "reviewGarbledLettersCheckBox",
        "Garbled letters",
        "Off",
        "Find and fix garbled letters in Review.",
    ),
    _ref(
        "tag_import_blank_cells",
        "library",
        "tagImportBlankCellsComboBox",
        "Blank cells",
        "Keep current tags",
        "Choose what blank cells do to mapped tags in CSV imports.",
    ),
    _ref(
        "lossless_conversion_enabled",
        "library",
        "losslessConversionEnabledCheckBox",
        "Lossless conversion",
        "On",
        "Allow verified lossless conversion from WAV and SHN to FLAC.",
    ),
    _ref(
        "lossless_conversion_replace_originals",
        "library",
        "losslessReplaceOriginalsCheckBox",
        "Converted originals",
        "On (move to the recovery folder)",
        "Move verified conversion originals to the recovery folder or keep them beside the FLAC.",
    ),
    _ref(
        "flac_compression_level",
        "library",
        "flacCompressionLevelSpinBox",
        "FLAC compression level",
        "8",
        "0 (fastest) to 8 (smallest); every level is lossless.",
    ),
    _ref(
        "conversion_workers",
        "library",
        "conversionWorkersSpinBox",
        "Conversion workers",
        "8",
        "Maximum simultaneous conversion stages on this computer.",
    ),
    _ref(
        "conversion_location",
        "library",
        "conversionLocationCombo",
        "Default conversion location",
        "Beside the original",
        "Where a new conversion starts. The tool can change it before preview.",
    ),
    _ref(
        "conversion_export_by_album",
        "library",
        "conversionExportByAlbumCheckBox",
        "Export folders",
        "Off",
        "Group exported files by artist and album in the chosen folder.",
    ),
    _ref(
        "conversion_cover_max_dimension",
        "library",
        "conversionCoverMaxDimensionSpinBox",
        "Maximum converted cover size",
        "0 (keep size)",
        "Cap the larger dimension of the embedded cover in pixels.",
    ),
    _ref(
        "wav_processing",
        "library",
        "wavProcessingCombo",
        "WAV files in Full Auto and processing",
        "Convert to FLAC first",
        "Convert WAV files to FLAC first, or research and tag them in place.",
    ),
    _ref(
        "wav_riff_info_tags",
        "library",
        "wavRiffInfoTagsCheckBox",
        "WAV: also write RIFF INFO",
        "On",
        "Also give a WAV's RIFF INFO list the written title, artist, album, date, genre, track.",
    ),
    _ref(
        "matroska_ffmpeg_names",
        "library",
        "matroskaFfmpegNamesCheckBox",
        "Matroska: also write FFmpeg names",
        "On",
        "Also write ALBUM, ALBUM_ARTIST, DATE and DISC, which FFmpeg-based players read.",
    ),
    # 0.8.62: the .mka names media servers add (application/mka_names.py).
    _ref(
        "matroska_rename_to_mka",
        "library",
        "matroskaRenameToMkaCheckBox",
        "Matroska: rename audio-only WebM and MKV to .mka",
        "Off",
        "Propose the .mka name, which media servers add, for audio-only .webm and .mkv files.",
    ),
    _ref(
        "wav_riff_info_text",
        "library",
        "wavRiffInfoTextCombo",
        "RIFF INFO text",
        "Windows-compatible",
        "Store RIFF INFO texts as Windows reads them, or always as UTF-8.",
    ),
    # MPEG Layer II under .mp3 (ui/v0797b_settings.py).
    _ref(
        "mp2_in_mp3_container",
        "library",
        "mp2InMp3ContainerComboBox",
        "MPEG Layer II under .mp3",
        "Convert to a real MP3",
        "Choose whether to convert, rename or report MP2 files named as MP3.",
    ),
    _ref(
        "mp2_conversion_bitrate",
        "library",
        "mp2ConversionBitrateComboBox",
        "MP2 conversion bitrate",
        "CBR 320 kbps",
        "Choose the MP3 bit rate when converting MPEG Layer II audio.",
    ),
    # 0.8.x (unreleased; part C): another format under a file's name (ui/v08xc_settings.py).
    _ref(
        "content_mismatch_files",
        "library",
        "contentMismatchFilesComboBox",
        "Files named as another format",
        "Rename to its content's extension",
        "Choose whether to correct file extensions that disagree with the audio format.",
    ),
    # Unsupported and damaged audio, the Library manifest and duplicates (ui/v0798b_settings.py).
    _ref(
        "scan_unsupported_audio",
        "library",
        "scanUnsupportedAudioComboBox",
        "Unsupported audio files",
        "List them",
        "Choose whether scans list unsupported audio, including empty files.",
    ),
    _ref(
        "zero_length_audio_report",
        "library",
        "zeroLengthAudioReportComboBox",
        "Zero-length audio",
        "When a scan sees it",
        "Report empty audio files when scanning or wait until the audio integrity check.",
    ),
    _ref(
        "damaged_source_container",
        "library",
        "damagedSourceContainerComboBox",
        "Damaged sources: real container",
        "Read the container",
        "Check whether a damaged file's real audio format matches its file extension.",
    ),
    _ref(
        "library_manifest_decoded_md5",
        "library",
        "libraryManifestDecodedMd5ComboBox",
        "Library manifest: decoded audio",
        "Lossless files",
        "Include a checksum of decoded lossless audio in the library manifest.",
    ),
    _ref(
        "library_manifest_scope",
        "library",
        "libraryManifestScopeComboBox",
        "Library manifest: files",
        "Every file",
        "Choose which files the Library manifest records.",
    ),
    # 0.8.37 part QX: the scheduled Library manifest check and the comparison with backup
    # copies (ui/integrity_settings.py).
    _ref(
        "trusted_tag_folders",
        "library",
        "trustedTagFoldersEdit",
        trust.FOLDER_TRUST_LABEL.text,
        trust.FOLDER_TRUST_EMPTY.text,
        trust.FOLDER_TRUST_SUMMARY.text,
    ),
    _ref(
        "intake_pause_full_screen",
        "library",
        "intakePauseFullScreenComboBox",
        inbox.INBOX_PAUSE_FULL_SCREEN.text,
        "On",
        inbox.INBOX_SCREEN_DEFAULT.text,
    ),
    _ref(
        "intake_remove_empty",
        "library",
        "intakeRemoveEmptyComboBox",
        inbox.INBOX_REMOVE_EMPTY.text,
        "On",
        inbox.INBOX_EMPTY_DEFAULT.text,
    ),
    _ref(
        "intake_playlist",
        "library",
        "intakePlaylistEdit",
        inbox.INBOX_PLAYLIST.text,
        "Empty",
        inbox.INBOX_PLAYLIST_EFFECT.text,
    ),
    _ref(
        "intake_playlist_programs",
        "library",
        "intakePlaylistProgramsEdit",
        inbox.INBOX_PLAYLIST_PROGRAMS.text,
        "Empty",
        inbox.INBOX_PROGRAM_EFFECT.text,
    ),
    _ref(
        "intake_playlist_folder",
        "library",
        "intakePlaylistFolderEdit",
        inbox.INBOX_PLAYLIST_FOLDER.text,
        "Empty",
        inbox.INBOX_PLACE_EFFECT.text,
    ),
    _ref(
        "intake_playlist_wait_hours",
        "library",
        "intakePlaylistWaitHoursComboBox",
        inbox.INBOX_PLAYLIST_WAIT_HOURS.text,
        "24",
        inbox.INBOX_WAIT_DEFAULT.text,
    ),
    _ref(
        "intake_source_retry_days",
        "library",
        "intakeSourceRetryDaysComboBox",
        inbox.INBOX_SOURCE_RETRY_DAYS.text,
        "3",
        inbox.INBOX_RETRY_DEFAULT.text,
    ),
    _ref(
        "intake_settle_minutes",
        "library",
        "intakeSettleMinutesComboBox",
        inbox.INBOX_SETTLE_MINUTES.text,
        "5",
        inbox.INBOX_SETTLE_DEFAULT.text,
    ),
    _ref(
        "intake_daily_limit",
        "library",
        "intakeDailyLimitComboBox",
        inbox.INBOX_DAILY_LIMIT.text,
        "1000",
        inbox.INBOX_DAY_DEFAULT.text,
    ),
    _ref(
        "intake_run_songs",
        "library",
        "intakeRunSongsComboBox",
        inbox.INBOX_RUN_SONGS.text,
        "250",
        inbox.INBOX_RUN_DEFAULT.text,
    ),
    _ref(
        "intake_folders",
        "library",
        "intakeFoldersEdit",
        "Intake folders",
        "Empty",
        "Choose the folders the server checks for audio to prepare for Review.",
    ),
    _ref(
        "intake_check_schedule",
        "library",
        "intakeCheckScheduleComboBox",
        "Intake check schedule",
        inbox.INBOX_MINUTES.text.format(n="15"),
        inbox.INBOX_SCHEDULE_DEFAULT.text,
    ),
    _ref(
        "intake_check_time",
        "library",
        "intakeCheckTimeEdit",
        "Intake check time",
        "03:00",
        inbox.INBOX_TIME_DAILY.text,
    ),
    _ref(
        "intake_full_auto",
        "library",
        "intakeFullAutoComboBox",
        "Full Auto for intake files",
        "Off",
        "Allow intake files in a separately previewed and confirmed Full Auto run.",
    ),
    _ref(
        "library_manifest_check_schedule",
        "library",
        "libraryManifestCheckScheduleComboBox",
        "Library manifest check: schedule",
        "Weekly",
        "Choose how often the server checks the Library against its previous manifest.",
    ),
    _ref(
        "library_manifest_check_day",
        "library",
        "libraryManifestCheckDayComboBox",
        "Library manifest check: day",
        "Sunday",
        "The day of a weekly Library manifest check.",
    ),
    _ref(
        "library_manifest_check_time",
        "library",
        "libraryManifestCheckTimeEdit",
        "Library manifest check: time",
        "03:00",
        "The local time a scheduled Library manifest check starts (24-hour, HH:MM).",
    ),
    _ref(
        "library_manifest_check_missed",
        "library",
        "libraryManifestCheckMissedComboBox",
        "Library manifest check: missed checks",
        "First scheduled time of day after startup",
        "A missed check catches up at the first configured local time after startup.",
    ),
    _ref(
        "library_manifest_check_depth",
        "library",
        "libraryManifestCheckDepthComboBox",
        "Library manifest check: what it reads",
        "Hashes of new and changed files",
        "Choose whether the manifest check hashes changed files or compares file details.",
    ),
    _ref(
        "backup_compare_depth",
        "library",
        "backupCompareDepthComboBox",
        "Compare with backup copies: matching",
        "By size",
        "A Library file matches its mirror copy by size, or by size and SHA-256 (both copies "
        "read).",
    ),
    _ref(
        "backup_compare_mirror_roots",
        "library",
        "backupCompareMirrorRootsEdit",
        "Compare with backup copies: mirror folders",
        "Empty (the genre repair's mirror folders)",
        "Choose the mirror folders the backup comparison reads.",
    ),
    _ref(
        "duplicates_plex_outage",
        "library",
        "duplicatesPlexOutageComboBox",
        "Duplicates while Plex is unavailable",
        "Say so and pause",
        "Choose whether duplicate removal waits when Plex cannot be reached or stops the groups.",
    ),
    _ref(
        "duplicate_copies_numbered_titles",
        "library",
        "duplicateCopiesNumberedTitlesComboBox",
        "Duplicates: numbered titles",
        "Distinct performances",
        "Choose whether numbered song titles count as separate titles or copy markers.",
    ),
    _ref(
        "replacement_copy_search",
        "library",
        "replacementCopySearchComboBox",
        "Replacement copies: where to look",
        "Library, recovery and recycle bins",
        "Choose where the app looks for a readable replacement for damaged audio.",
    ),
    # The RIFF-wrapped MP3 repair offer (ui/v0801_settings.py).
    _ref(
        "riff_wrapped_mp3_repair",
        "library",
        "riffWrappedMp3RepairComboBox",
        "Damaged sources: RIFF-wrapped MP3s",
        "Offer the lossless remux",
        "Offer an undoable repair for MP3 audio stored in a WAVE container.",
    ),
    _ref(
        "ffmpeg_executable",
        "library",
        "ffmpegExecutableEdit",
        "ffmpeg executable",
        "ffmpeg",
        "Select the FFmpeg program for audio conversion and playback of APE files.",
    ),
    _ref(
        "mood_review_low_confidence",
        "library",
        "moodReviewLowConfidence",
        "Mood Review",
        "Off",
        "List tracks with an unsure Energy or Feel under To confirm in the Mood tool.",
    ),
    _ref(
        "mood_playlist_include_low_confidence",
        "library",
        "moodPlaylistIncludeLowConfidence",
        "Use low-confidence Mood scores in playlists",
        "On",
        "Allow uncertain scores in playlist ranges and key-and-energy ordering.",
    ),
    _ref(
        "mood_model_directory",
        "library",
        "moodModelDirectory",
        "CLAP model folder override",
        "Empty",
        "Use a different local copy of the pinned CLAP checkpoint.",
    ),
    # 0.8.64: measure mood, tempo and key overnight (ui/overnight_measure_settings.py).
    _ref(
        "overnight_measure",
        "library",
        "overnightMeasureComboBox",
        "Measure mood, tempo and key overnight",
        "Off",
        "Read every track a few hours each night until the whole Library is done.",
    ),
    _ref(
        "overnight_measure_start",
        "library",
        "overnightMeasureStartComboBox",
        "Overnight: starts at",
        "02:00",
        "The local time each night's measurement begins.",
    ),
    _ref(
        "overnight_measure_end",
        "library",
        "overnightMeasureEndComboBox",
        "Overnight: ends at",
        "06:30",
        "When the nightly window ends: the running measurement pauses and waits for the next.",
    ),
    _ref(
        "overnight_measure_tempo_key",
        "library",
        "overnightMeasureTempoKeyCheckBox",
        "Overnight: tempo and key",
        "On",
        "Include BPM and key in the nightly measurement.",
    ),
    _ref(
        "overnight_measure_mood",
        "library",
        "overnightMeasureMoodCheckBox",
        "Overnight: mood",
        "On",
        "Whether the overnight window measures mood, with the optional mood add-on.",
    ),
    # Library > Duplicates (ui/duplicate_copies_settings.py).
    _ref(
        "duplicate_copies_compare_after_scan",
        "library",
        "duplicateCopiesCompareAfterScanCheckBox",
        "Automatic comparison",
        "On",
        "Compare copies in the background after a scan and save the full result.",
    ),
    _ref(
        "duplicate_copies_collect_steps",
        "library",
        "duplicateCopiesCollectStepsCheckBox",
        "Step through decisions",
        "On",
        "Review a page of duplicate decisions and preview the selected groups together.",
    ),
    _ref(
        "duplicate_copies_remember_exclusions",
        "library",
        "duplicateCopiesRememberExclusionsCheckBox",
        "Keep pairs apart",
        "On",
        "Keep pairs marked Not duplicates apart in future comparisons.",
    ),
    _ref(
        "duplicate_copies_offer_album_override",
        "library",
        "duplicateCopiesOfferAlbumOverrideCheckBox",
        "Copies on other albums",
        "On",
        "Offer a distinct preview for one group on different albums.",
    ),
    _ref(
        "duplicate_copies_pattern_pilot_groups",
        "library",
        "duplicateCopiesPatternPilotGroupsSpinBox",
        "Groups in a removal pilot",
        "50",
        "Preview a small number of groups in the chosen duplicate pattern first.",
    ),
    _ref(
        "duplicate_copies_compact_threshold",
        "library",
        "duplicateCopiesCompactThresholdSpinBox",
        "Show compact comparison from",
        "6",
        "Show one copy at a time from this many copies. Smaller groups can show two side by side.",
    ),
    _ref(
        "duplicate_copies_location_priority",
        "library",
        "duplicateCopiesLocationPriorityEdit",
        "Duplicate copies: keep first under",
        "*",
        "Order the folders to prefer when duplicate audio quality ties.",
    ),
    _ref(
        "duplicate_copies_prefer_fitting_folders",
        "library",
        "duplicateCopiesFittingFoldersCheckBox",
        "Duplicate copies: folders",
        "On",
        "Prefer the copy filed in the folder that fits its album or artist.",
    ),
    _ref(
        "duplicate_copies_rank_sync_backups_last",
        "library",
        "duplicateCopiesSyncBackupsLastCheckBox",
        "Duplicate copies: sync backups",
        "On",
        "Rank copies in sync backups, recycle folders and snapshots last for folder fit.",
    ),
    _ref(
        "duplicate_copies_keep_whole_albums",
        "library",
        "duplicateCopiesKeepWholeAlbumsCheckBox",
        "Duplicate copies: retain full albums",
        "On",
        "Keep complete albums together when removing duplicate tracks.",
    ),
    _ref(
        "duplicate_copies_keep_per_format_class",
        "library",
        "duplicateCopiesFormatClassComboBox",
        "Duplicate copies: formats",
        "Keep the best lossless and the best lossy copy",
        "Keep the best lossless and lossy copies, or keep one copy overall.",
    ),
    _ref(
        "duplicate_copies_playlist_target",
        "library",
        "duplicateCopiesPlaylistTargetComboBox",
        "Duplicate copies: playlist target",
        "The best lossless copy",
        "Choose which kept copy receives the removed copy's Plex playlist entries.",
    ),
    # A removed duplicate's user data (ui/v0798a_settings.py).
    _ref(
        "duplicate_copies_carry_user_data",
        "library",
        "duplicateCopiesCarryUserDataComboBox",
        "Duplicate copies: user data",
        "Carry it, or refuse the group",
        "Choose how removal handles Plex activity and file ratings or plays from removed copies.",
    ),
    _ref(
        "duplicate_copies_user_data_target",
        "library",
        "duplicateCopiesUserDataTargetComboBox",
        "Duplicate copies: user data target",
        "The copy the playlist entries go to",
        "Choose which kept copy receives ratings, play counts and other data.",
    ),
    _ref(
        "duplicate_copies_user_data_rating",
        "library",
        "duplicateCopiesUserDataRatingComboBox",
        "Duplicate copies: ratings",
        "Keep the kept copy's rating",
        "Choose whether the kept copy uses its own rating, the higher rating or the other one.",
    ),
    _ref(
        "duplicate_copies_user_data_play_counts",
        "library",
        "duplicateCopiesUserDataPlayCountsComboBox",
        "Duplicate copies: play counts",
        "Add the plays of both copies",
        "Choose how plays from a removed duplicate are carried to the kept copy.",
    ),
    _ref(
        "duplicate_copies_user_data_tags",
        "library",
        "duplicateCopiesUserDataTagsComboBox",
        "Duplicate copies: Plex tags",
        "Collections, labels and user-edited moods and genres",
        "Choose which Plex collections, labels, moods and genres move to the kept copy.",
    ),
    _ref(
        "duplicate_copies_user_data_file_frames",
        "library",
        "duplicateCopiesUserDataFileFramesComboBox",
        "Duplicate copies: rating frames",
        "Same format by player; others as FMPS",
        "Choose how file ratings and play counts carry across audio tag formats.",
    ),
    # The user-data audit's and restore's performance (ui/v0799_settings.py).
    _ref(
        "duplicate_user_data_backup_cache",
        "library",
        "duplicateUserDataBackupCacheComboBox",
        "User-data restore: backup reads",
        "Keep each backup's read",
        "Reuse a Plex database backup read while the backup is unchanged.",
    ),
    _ref(
        "duplicate_user_data_restore_plan",
        "library",
        "duplicateUserDataRestorePlanComboBox",
        "User-data restore: execute",
        "Reuse the preview's plan",
        "Choose whether restore reuses its checked preview plan or builds it again.",
    ),
    _ref(
        "duplicate_user_data_live_lookup",
        "library",
        "duplicateUserDataLiveLookupComboBox",
        "User-data restore: Plex lookup",
        "By the backup's rating keys",
        "Choose whether to read Plex data by checked rating keys in batches or by path.",
    ),
    _ref(
        "duplicate_user_data_read_workers",
        "library",
        "duplicateUserDataReadWorkersSpinBox",
        "User-data restore: parallel reads",
        "8",
        "How many files on the share the user-data audit and restore check or read at once.",
    ),
    # Duplicates audit and batch reports (ui/v0800_settings.py).
    _ref(
        "duplicates_audit_album_scope",
        "library",
        "duplicatesAuditAlbumScopeComboBox",
        "Duplicates audit: copies on different albums",
        "As kept by the album scope",
        "Show copies on other albums as kept by your album rules or as duplicates.",
    ),
    _ref(
        "duplicates_standing_refusal_members",
        "library",
        "duplicatesStandingRefusalMembersComboBox",
        "Duplicates batches: standing refusals",
        "Every member",
        "Check all group members before skipping a duplicate removal that was refused before.",
    ),
    _ref(
        "duplicates_transient_refusals",
        "library",
        "duplicatesTransientRefusalsComboBox",
        "Duplicates batches: outage refusals",
        "Expire them when read",
        "Choose when to retry duplicate removals held up by unreadable Plex data.",
    ),
    _ref(
        "duplicates_receipt_user_data",
        "library",
        "duplicatesReceiptUserDataComboBox",
        "Duplicates removal: receipts",
        "Per group",
        "List what Plex data each removal carried to its kept copy.",
    ),
    _ref(
        "duplicates_report_stale_percent",
        "library",
        "duplicatesReportStalePercentSpinBox",
        "Duplicates batches: stale report",
        "50",
        "Warn when too many paths in a removal preview are no longer in the Library.",
    ),
    _ref(
        "duplicate_copies_whole_album_min_tracks",
        "library",
        "duplicateCopiesWholeAlbumMinTracksSpinBox",
        "Duplicate copies: whole album size",
        "4",
        "The fewest tracks a folder's album must have to count as a whole album (2-99).",
    ),
    _ref(
        "duplicate_copies_quality_order",
        "library",
        "duplicateCopiesQualityOrderComboBox",
        "Duplicate copies: audio quality",
        "Lossless, then bit rate, then integrity",
        "After lossless audio, choose whether bit rate or integrity ranks first.",
    ),
    _ref(
        "duplicate_copies_duration_tolerance_seconds",
        "library",
        "duplicateCopiesToleranceSpinBox",
        "Duplicate copies: duration tolerance",
        "2 s",
        "Set how closely durations must agree for duplicate recording evidence.",
    ),
    _ref(
        "duplicate_copies_required_proof",
        "library",
        "duplicateCopiesRequiredProofComboBox",
        "Duplicate copies: required proof",
        "Any proof",
        "Choose the weakest evidence you will accept before removing a copy.",
    ),
    _ref(
        "duplicate_copies_acoustic_match",
        "library",
        "duplicateCopiesAcousticMatchComboBox",
        "Duplicate copies: matching fingerprints",
        "Compare fingerprints, measuring missing ones in memory",
        "Compare fingerprints to confirm whether two similar files are copies of one recording.",
    ),
    # The detailed duplicate-quality model and the audio-quality analysis.
    _ref(
        "duplicate_copies_quality_model",
        "library",
        "duplicateQualityModelComboBox",
        "Duplicate quality: model",
        "Detailed: the quality profiles",
        "Choose the basic quality order or a comparison using decoded audio measurements.",
    ),
    _ref(
        "duplicate_copies_quality_factors",
        "library",
        "duplicateQualityFactorsEdit",
        "Duplicate quality: factors",
        "integrity, completeness, authenticity, resolution, bitrate, encoding, level, fingerprint",
        "Choose which measured factors count and which take priority.",
    ),
    _ref(
        "duplicate_copies_quality_bitrate_band_percent",
        "library",
        "duplicateQualityBitrateBandSpinBox",
        "Duplicate quality: bit rate tie band",
        "10 %",
        "Effective (MP3-equivalent) bit rates within this share of the best tie.",
    ),
    _ref(
        "duplicate_copies_quality_vbr_preference",
        "library",
        "duplicateQualityVbrPreferenceComboBox",
        "Duplicate quality: VBR preference",
        "Comparable bit rates",
        "VBR over CBR at a comparable bit rate (with the VBR credit), only on a tie, or not at "
        "all.",
    ),
    _ref(
        "duplicate_copies_quality_vbr_credit_percent",
        "library",
        "duplicateQualityVbrCreditSpinBox",
        "Duplicate quality: VBR credit",
        "25 %",
        "Set the bit-rate credit for compatible variable or average bit-rate copies.",
    ),
    _ref(
        "duplicate_copies_quality_codec_equivalence",
        "library",
        "duplicateQualityCodecEquivalenceEdit",
        "Duplicate quality: codec equivalence",
        "mp3 100, mp2 70, aac 130, vorbis 130, opus 160, wma 100",
        "A lossy codec's bit rate counts as this percentage of an MP3's.",
    ),
    _ref(
        "duplicate_copies_transcode_sensitivity",
        "library",
        "duplicateTranscodeSensitivityComboBox",
        "Duplicate quality: transcode sensitivity",
        "Balanced (2 kHz)",
        "Set how far below the expected range a measured cutoff must lie before it counts.",
    ),
    _ref(
        "lossy_origin_duplicate_ranking",
        "library",
        "duplicateQualityOriginAuditCheckBox",
        "Duplicate quality from audio origin",
        "Off",
        "Let the detailed quality model use current measurements from the Audio origin audit.",
    ),
    _ref(
        "duplicate_copies_quality_clipping_per_minute",
        "library",
        "duplicateQualityClippingSpinBox",
        "Duplicate quality: clipping",
        "50 runs a minute",
        "Set how many clipped runs per minute make a copy lose on clipping.",
    ),
    _ref(
        "duplicate_copies_quality_quiet_margin_lu",
        "library",
        "duplicateQualityQuietMarginSpinBox",
        "Duplicate quality: quiet rip margin",
        "10 LU",
        "Set how far below the group's median loudness a copy counts as unusually quiet.",
    ),
    _ref(
        "duplicate_copies_quality_dr_margin_db",
        "library",
        "duplicateQualityDrMarginSpinBox",
        "Duplicate quality: dynamic range margin",
        "3 dB",
        "Dynamic ranges (DR meter) within this many dB tie; beyond it the more dynamic master "
        "wins.",
    ),
    _ref(
        "duplicate_copies_quality_remaster",
        "library",
        "duplicateQualityRemasterComboBox",
        "Duplicate quality: remasters",
        "A remaster wins a measured tie",
        "Choose how a remaster label affects the ranking when measured quality ties.",
    ),
    # 0.8.36 part DQ: a repairable finding never keeps a clearly worse copy.
    _ref(
        "duplicate_copies_repairable_defects",
        "library",
        "duplicateQualityRepairableComboBox",
        "Duplicate quality: repairable findings",
        "Repair the better copy",
        "Choose when an easily repaired copy can outrank a clean copy.",
    ),
    _ref(
        "duplicate_copies_repair_bitrate_steps",
        "library",
        "duplicateQualityRepairStepsSpinBox",
        "Duplicate quality: repair bit-rate gap",
        "1 step",
        "Set how many bit-rate steps a repairable copy must lead before it can win.",
    ),
    _ref(
        "duplicate_copies_repair_over_transcode",
        "library",
        "duplicateQualityRepairTranscodeCheckBox",
        "Duplicate quality: repair over transcodes",
        "On",
        "Prefer a repairable copy without transcode signs to clean copies with those signs.",
    ),
    _ref(
        "duplicate_copies_repair_kept_copies",
        "library",
        "duplicateQualityRepairKeptComboBox",
        "Duplicate quality: repair kept copies",
        "Repair it with the removal",
        "Choose when to repair a defect on the copy a removal or swap keeps.",
    ),
    _ref(
        "duplicate_copies_analysis_enabled",
        "library",
        "audioAnalysisEnabledCheckBox",
        "Audio analysis: decode",
        "On",
        "Decode duplicate copies to measure audio quality instead of reading headers alone.",
    ),
    _ref(
        "duplicate_copies_analysis_seconds",
        "library",
        "audioAnalysisSecondsSpinBox",
        "Audio analysis: seconds analysed",
        "0 (the whole file)",
        "Seconds decoded per file in three windows; 0 decodes the whole file.",
    ),
    _ref(
        "duplicate_copies_analysis_workers",
        "library",
        "audioAnalysisWorkersSpinBox",
        "Audio analysis: files at once",
        "3",
        "From 1 to 32 files analysed at once on this computer.",
    ),
    _ref(
        "duplicate_copies_analysis_on_preview",
        "library",
        "audioAnalysisOnPreviewComboBox",
        "Audio analysis: in previews",
        "Read headers",
        "Choose how an audit or preview examines copies without stored measurements.",
    ),
    _ref(
        "duplicate_copies_analysis_preview_max_files",
        "library",
        "audioAnalysisPreviewMaxFilesSpinBox",
        "Audio analysis: decodes per preview",
        "32 files",
        "Limit how many copies one audit or preview can decode in memory.",
    ),
    _ref(
        "duplicate_copies_analysis_skip_folders",
        "library",
        "audioAnalysisSkipFoldersEdit",
        "Audio analysis: skip folders",
        "Empty",
        "Skip these folders when looking for copies that still need audio analysis.",
    ),
    _ref(
        "duplicate_copies_carry_metadata",
        "library",
        "duplicateCopiesCarryMetadataCheckBox",
        "Duplicate copies: reviewed tags",
        "On",
        "Carry reviewed tags to a kept copy whose tags have yet to be reviewed.",
    ),
    _ref(
        "duplicate_copies_carry_skip_compilations",
        "library",
        "duplicateCopiesCarrySkipCompilationsCheckBox",
        "Duplicate copies: compilation albums",
        "On",
        "Keep the retained copy's tags if the removed copy only offers a compilation album.",
    ),
    _ref(
        "duplicate_copies_max_hashed_gb",
        "library",
        "duplicateCopiesMaxHashedSpinBox",
        "Duplicate copies: audio read per audit",
        "1,000 GiB",
        "Limit how much audio an audit reads in full to prove copies match.",
    ),
    _ref(
        "duplicate_copies_album_scope",
        "library",
        "duplicateCopiesAlbumScopeComboBox",
        "Duplicate copies: albums",
        "Copies of one album only",
        "Choose whether a removal can include copies from other albums.",
    ),
    # 0.8.36 part DQ: a duplicate is removed only when its fingerprints agree.
    _ref(
        "duplicate_copies_recording_proof",
        "library",
        "duplicateCopiesRecordingProofComboBox",
        "Duplicate copies: recording proof",
        "The fingerprints must agree too",
        "Choose whether a shared MusicBrainz recording also needs fingerprint proof.",
    ),
    _ref(
        "duplicate_copies_other_mix",
        "library",
        "duplicateCopiesOtherMixComboBox",
        "Duplicate copies: same take, another mix",
        "Another recording",
        "Choose whether the same performance in a different mix can count as a duplicate.",
    ),
    _ref(
        "duplicate_copies_video_tracks",
        "library",
        "duplicateCopiesVideoTracksComboBox",
        "Files with a video track in Duplicates",
        "Leave out",
        "Choose whether music videos and other files with a video track take part in Duplicates.",
    ),
    _ref(
        "duplicate_copies_sound_workshop",
        "library",
        "duplicateCopiesSoundWorkshopComboBox",
        "Copies made by the Sound workshop",
        "Leave them alone, but show them",
        "Choose whether copies you made in the Sound workshop count as duplicates.",
    ),
    # The re-audit of past removals leaves churn swaps alone.
    _ref(
        "duplicate_reaudit_skip_tie_break_swaps",
        "library",
        "duplicateReauditSkipTieBreakCheckBox",
        "Duplicate re-audit: tie-break swaps",
        "On",
        "Keep past removals as they are when the removed copy wins only on a tie-break.",
    ),
    _ref(
        "duplicate_reaudit_skip_truncated_frame_only",
        "library",
        "duplicateReauditSkipTruncatedCheckBox",
        "Duplicate re-audit: truncated final frames",
        "On",
        "Keep past removals as they are when a repairable final frame decides the ranking.",
    ),
    # 0.8.36 part DQ: the re-audit's swaps go to a reviewed list.
    _ref(
        "duplicate_reaudit_confirm_review",
        "library",
        "duplicateReauditConfirmReviewCheckBox",
        "Reviewing past removals",
        "On",
        "Preview selected swap proposals and confirm their exact changes in one step.",
    ),
    _ref(
        "duplicate_reaudit_execute",
        "library",
        "duplicateReauditExecuteComboBox",
        "Duplicate re-audit: swaps",
        "Review each swap first",
        "Choose whether ranked swaps need approval or run as a confirmed group.",
    ),
    # 0.8.59: a proven backup copy stands in for a removed copy gone from the recovery folder.
    _ref(
        "duplicate_reaudit_use_backup_copies",
        "library",
        "duplicateReauditBackupCopiesComboBox",
        "Duplicate re-audit: backup copies",
        "Exact copies, and originals to judge (proposals need approval)",
        "Choose what the re-audit uses of your backup copies when recovery lacks a removed copy.",
    ),
    # Tool-planned batches.
    _ref(
        "full_auto_batch_size",
        "library",
        "fullAutoBatchSizeSpinBox",
        "Full Auto batch",
        "128 tracks",
        "Choose the number of tracks in a Full Auto batch while keeping albums together.",
    ),
    # The overlapped Plex tail and the preview's identity reuse.
    _ref(
        "full_auto_plex_tail",
        "library",
        "fullAutoPlexTailComboBox",
        "Full Auto Plex tail",
        "Write the next batch meanwhile",
        "Let Full Auto write the next independent batch while Plex checks the prior batch.",
    ),
    _ref(
        "full_auto_preview_identity_reuse",
        "library",
        "fullAutoPreviewIdentityReuseComboBox",
        "Full Auto preview reads",
        "Reuse the plan's hashes",
        "Reuse file hashes and test writes from an earlier preview when the file looks unchanged.",
    ),
    _ref(
        "duplicates_batch_max_groups",
        "library",
        "duplicatesBatchMaxGroupsSpinBox",
        "Duplicates batch groups",
        "256 groups",
        "Choose the number of duplicate groups per batch. Whole albums stay together.",
    ),
    _ref(
        "duplicates_batch_max_files",
        "library",
        "duplicatesBatchMaxFilesSpinBox",
        "Duplicates batch files",
        "1,024 files",
        "Files per batch of a planned removal, the albums' other tracks included.",
    ),
    # A component larger than one batch.
    _ref(
        "duplicates_batch_oversized",
        "library",
        "duplicatesBatchOversizedComboBox",
        "Duplicates: larger than a batch",
        "Split it along whole albums",
        "Choose how to divide a duplicate removal that exceeds a batch limit.",
    ),
    _ref(
        "duplicates_batch_split_groups",
        "library",
        "duplicatesBatchSplitGroupsComboBox",
        "Duplicates: groups across batches",
        "Refuse it and hold its files",
        "Choose what happens to duplicate groups spread across removal batches.",
    ),
    _ref(
        "recovery_restore_batch_size",
        "library",
        "recoveryRestoreBatchSizeSpinBox",
        "Restore batch",
        "256 files",
        "Set how many files to restore per batch. Files from one folder stay together.",
    ),
    _ref(
        "recovery_restore_whole_albums",
        "library",
        "recoveryRestoreWholeAlbumsCheckBox",
        "Restore whole albums",
        "On",
        "Include an album's other eligible tracks from the same removal run in a restore.",
    ),
    _ref(
        "recovery_restore_plex_sync",
        "library",
        "recoveryRestorePlexSyncCheckBox",
        "Restore: Plex re-sync",
        "On",
        "Choose whether bulk restores refresh the restored tracks in Plex by default.",
    ),
    _ref(
        "batch_skip_standing_refusals",
        "library",
        "batchSkipStandingRefusalsCheckBox",
        "Skip standing refusals",
        "On",
        "Skip unchanged files that a previous batch could not safely write.",
    ),
    _ref(
        "batch_refusal_memory_days",
        "library",
        "batchRefusalMemoryDaysSpinBox",
        "Refusal memory",
        "30 days",
        "How long a planned run's refusal is remembered after it was last seen.",
    ),
    _ref(
        "batch_failure_policy",
        "library",
        "batchFailurePolicyComboBox",
        "Failed batch",
        "Pause the run",
        safety.FILE_RULE.text,
    ),
    _ref(
        "batch_failure_limit",
        "library",
        "batchFailureLimitSpinBox",
        safety.FILE_LIMIT.text,
        "3",
        safety.FILE_RULE.text,
    ),
    # Fingerprinting
    _ref(
        "fingerprint_executable",
        "fingerprinting",
        "fingerprintExecutableEdit",
        "fpcalc executable",
        "fpcalc",
        "Chromaprint executable used for local fingerprints.",
    ),
    _ref(
        "automatic_fingerprinting",
        "fingerprinting",
        "automaticFingerprintingCheckBox",
        "Automatic fingerprinting",
        "Off",
        "Fingerprint newly inspected files after each scan in cancellable 500-file batches.",
    ),
    # library.fingerprint.missing.
    _ref(
        "fingerprint_skip_folders",
        "fingerprinting",
        "fingerprintSkipFoldersEdit",
        "Missing fingerprints: skip folders",
        "Empty",
        "Skip these folders when finding files that still need fingerprints.",
    ),
    _ref(
        "fingerprint_run_chunk_size",
        "fingerprinting",
        "fingerprintRunChunkSizeSpinBox",
        "Missing fingerprints: files per chunk",
        "256 files",
        "Choose how many files each part of a fingerprinting run handles.",
    ),
    _ref(
        "fingerprint_run_workers",
        "fingerprinting",
        "fingerprintRunWorkersSpinBox",
        "Missing fingerprints: fpcalc processes",
        "8",
        "Choose how many files to fingerprint at the same time.",
    ),
    # Short clips' fingerprints.
    _ref(
        "fingerprint_short_clip_containment",
        "fingerprinting",
        "fingerprintShortClipContainmentComboBox",
        "Clips under 30 s",
        "Containment",
        "Choose whether a short clip can match part of a longer version of the recording.",
    ),
    _ref(
        "fingerprint_too_short",
        "fingerprinting",
        "fingerprintTooShortComboBox",
        "Clips under 3 s",
        "Too short to fingerprint",
        "Choose how to report clips that are too short to fingerprint.",
    ),
    # Fingerprint decode fallback and windowed comparison (ui/v0797a_settings.py).
    _ref(
        "fingerprint_decode_fallback",
        "fingerprinting",
        "fingerprintDecodeFallbackComboBox",
        "Fingerprint decode fallback",
        "Decode and fingerprint again",
        "Use a recovery decode when the first fingerprint pass reads only part of a file.",
    ),
    # 0.8.x (unreleased; part Y): an older engine's fingerprint failures (ui/v08xy_settings.py).
    _ref(
        "fingerprint_retry_outdated_failures",
        "fingerprinting",
        "fingerprintRetryOutdatedComboBox",
        "Fingerprint failures from an older version",
        "Retry automatically",
        "Retry a failed fingerprint when the fingerprinting engine has changed.",
    ),
    _ref(
        "fingerprint_window_compare",
        "fingerprinting",
        "fingerprintWindowCompareComboBox",
        "Windowed fingerprint comparison",
        "On",
        "Compare short fingerprint sections to distinguish a mix, another recording or an edit.",
    ),
    # Providers
    _ref(
        "online_lookup_enabled",
        "providers",
        "onlineLookupCheckBox",
        "Network privacy",
        "Off",
        "Allow requests to online music providers.",
    ),
    _ref(
        "acoustid_enabled",
        "providers",
        "acoustidEnabledCheckBox",
        "AcoustID",
        "Off",
        "Fingerprint lookup for identification, with the application and user API keys.",
    ),
    _ref(
        "acoustid_contributions_enabled",
        "providers",
        "acoustidContributionsEnabledCheckBox",
        "AcoustID contributions",
        "Off",
        "Offer one separately confirmed fingerprint contribution for a manually approved match.",
    ),
    _ref(
        "acoustid_credential_ref",
        "providers",
        "acoustidCredentialRefEdit",
        ACOUSTID_APPLICATION_KEY_LABEL,
        "None",
        ACOUSTID_APPLICATION_KEY_DESCRIPTION,
    ),
    _ref(
        "musicbrainz_enabled",
        "providers",
        "musicbrainzEnabledCheckBox",
        "MusicBrainz",
        "On",
        "Use MusicBrainz to look up recordings, releases, dates and tracklists.",
    ),
    _ref(
        "wikidata_release_corroboration_enabled",
        "providers",
        "wikidataReleaseCorroborationCheckBox",
        "Wikidata release evidence",
        "On",
        "Offer a linked Wikidata release check for the selected proposal in Review.",
    ),
    _ref(
        "discogs_search_enabled",
        "providers",
        "discogsResearchEnabledCheckBox",
        "Discogs catalog",
        "Off",
        "Allow Discogs to supply album, tracklist and cover evidence.",
    ),
    _ref(
        "discogs_credential_ref",
        "providers",
        "discogsResearchCredentialRefEdit",
        "Discogs catalog",
        "None",
        "Choose the stored Discogs credential used for catalog and artwork requests.",
    ),
    _ref(
        "provider_requests_per_second",
        "providers",
        "providerRateSpinBox",
        "Requests per second",
        "1.0",
        "Set the request rate for music providers that share the general limit.",
    ),
    _ref(
        "musicbrainz_requests_per_second",
        "providers",
        "musicbrainzRateSpinBox",
        "MusicBrainz requests per second",
        "1.0",
        "Set the Public MusicBrainz request rate shared across research work.",
    ),
    _ref(
        "musicbrainz_mirror_url",
        "providers",
        "musicbrainzMirrorUrlEdit",
        "MusicBrainz mirror",
        "Empty (musicbrainz.org)",
        "Send MusicBrainz lookups to your own mirror.",
    ),
    # The Assistant side panel (ui/assistant_settings.py).
    _ref(
        "assistant_enabled",
        "providers",
        "assistantEnabledCheckBox",
        "Assistant",
        "On",
        "Show the Assistant for Library questions and research proposals.",
    ),
    _ref(
        "assistant_provider",
        "providers",
        "assistantProviderComboBox",
        "Assistant provider",
        "Not chosen",
        "Choose which provider answers questions in the Assistant.",
    ),
    _ref(
        "assistant_claude_model",
        "providers",
        "assistantClaudeModelComboBox",
        "Claude model",
        "Claude Sonnet 5.5",
        "Choose the Claude model that answers in the Assistant.",
    ),
    _ref(
        "assistant_model",
        "providers",
        "assistantModelEdit",
        "Assistant model",
        "Empty",
        "Enter the model name your Ollama or OpenAI-compatible server uses.",
    ),
    _ref(
        "assistant_endpoint_url",
        "providers",
        "assistantEndpointEdit",
        "Assistant endpoint",
        "Empty (Ollama on this computer)",
        "Enter the server address for an OpenAI-compatible provider or Ollama.",
    ),
    _ref(
        "assistant_privacy",
        "providers",
        "assistantPrivacyComboBox",
        "Assistant privacy",
        "Titles, artists and albums; folder paths hidden",
        "Choose tag values alone or include file and folder names.",
    ),
    _ref(
        "assistant_send_full_folder_paths",
        "providers",
        "assistantFullFolderPathsCheckBox",
        "Assistant full folder paths",
        "Off",
        "After separate consent, also share drive or share names and full folder paths.",
    ),
    # 0.8.37 part AI: the AI research report and cover image reading (ui/ai_evidence_settings.py).
    _ref(
        "ai_evidence_monthly_ceiling_usd",
        "providers",
        "paidMonthlyCeiling",
        "Combined monthly limit",
        "No shared limit",
        "Limit total spending on research reports, cover reading and AudD each month.",
    ),
    _ref(
        "ai_research_report_provider",
        "providers",
        "aiResearchReportProviderComboBox",
        "AI report provider",
        "Off",
        "Choose a provider for cited AI research, a one-time Gemini view or local hints.",
    ),
    _ref(
        "ai_research_report_claude_model",
        "providers",
        "aiResearchReportClaudeModelComboBox",
        "AI report Claude model",
        "Claude Sonnet 5.5",
        "The Claude model of the research report: Sonnet 5.5, Opus 5.5 or Haiku 5.5.",
    ),
    _ref(
        "ai_research_report_ollama_model",
        "providers",
        "aiResearchReportOllamaModelEdit",
        "AI report Ollama model",
        "Empty",
        "The Ollama model of the research report, such as qwen3:30b-a3b (machine-local).",
    ),
    _ref(
        "ai_research_report_model",
        "providers",
        "aiResearchReportModelEdit",
        "AI report model",
        "Provider default",
        "Choose the research model for OpenAI, Grok, Gemini or LM Studio.",
    ),
    _ref(
        "ai_research_report_sends",
        "providers",
        "aiResearchReportSendsComboBox",
        "AI report sends",
        "Tags, length and research's findings",
        "Choose whether AI research sends file and folder names with tags and findings.",
    ),
    _ref(
        "ai_research_report_searches_per_track",
        "providers",
        "aiResearchReportSearchesSpinBox",
        "AI report searches per track",
        "5",
        "The web search call limit requested from Claude, OpenAI or Grok for one track.",
    ),
    _ref(
        "ai_research_report_track_budget_usd",
        "providers",
        "aiResearchReportTrackBudgetSpinBox",
        "AI report cap per track",
        "$0.50",
        "Set how much budget must be available before each paid track report.",
    ),
    _ref(
        "ai_research_report_run_budget_usd",
        "providers",
        "aiResearchReportRunBudgetSpinBox",
        "AI report budget per run",
        "$5.00",
        "The most one research report run (a start or a Continue) may spend.",
    ),
    _ref(
        "ai_research_report_monthly_budget_usd",
        "providers",
        "aiResearchReportMonthlyBudgetSpinBox",
        "AI report budget per month",
        "$20.00",
        "The most the research report may spend in a calendar month, across runs.",
    ),
    _ref(
        "ai_cover_reading_provider",
        "providers",
        "aiCoverReadingProviderComboBox",
        "Cover reading provider",
        "Off",
        "Which vision provider reads embedded covers. It receives the picture and instructions.",
    ),
    _ref(
        "ai_cover_reading_claude_model",
        "providers",
        "aiCoverReadingClaudeModelComboBox",
        "Cover reading Claude model",
        "Claude Sonnet 5.5",
        "The Claude model that reads covers: Sonnet 5.5, Opus 5.5 or Haiku 5.5.",
    ),
    _ref(
        "ai_cover_reading_ollama_model",
        "providers",
        "aiCoverReadingOllamaModelEdit",
        "Cover reading Ollama model",
        "Empty",
        "The Ollama vision model that reads covers, such as gemma4:26b (machine-local).",
    ),
    _ref(
        "ai_cover_reading_model",
        "providers",
        "aiCoverReadingModelEdit",
        "Cover reading model",
        "Provider default",
        "The OpenAI, Grok, Gemini or LM Studio vision model. Its selection stays on this computer.",
    ),
    _ref(
        "ai_cover_reading_image_budget_usd",
        "providers",
        "aiCoverReadingImageBudgetSpinBox",
        "Cover reading cap per picture",
        "$0.05",
        "Set how much budget must be available before each paid cover reading.",
    ),
    _ref(
        "ai_cover_reading_run_budget_usd",
        "providers",
        "aiCoverReadingRunBudgetSpinBox",
        "Cover reading budget per run",
        "$2.00",
        "The most one cover reading run (a start or a Continue) may spend.",
    ),
    _ref(
        "ai_cover_reading_monthly_budget_usd",
        "providers",
        "aiCoverReadingMonthlyBudgetSpinBox",
        "Cover reading budget per month",
        "$5.00",
        "The most the cover reading may spend in a calendar month, across runs.",
    ),
    _ref(
        "ai_evidence_ollama_url",
        "providers",
        "aiEvidenceOllamaUrlEdit",
        "Ollama address",
        "Empty (Ollama on this computer)",
        "Set the Ollama server address for AI research and cover reading.",
    ),
    _ref(
        "ai_evidence_lm_studio_url",
        "providers",
        "aiEvidenceLmStudioUrlEdit",
        "LM Studio address",
        "http://localhost:1234/v1",
        "The local developer server for AI reports and cover reading.",
    ),
    _ref(
        "ai_evidence_custom_input_price_usd",
        "providers",
        "aiEvidenceCustomInputPriceEdit",
        "Custom endpoint: input price",
        "Not set",
        "Input price in US dollars per million tokens for AI evidence runs.",
    ),
    _ref(
        "ai_evidence_custom_output_price_usd",
        "providers",
        "aiEvidenceCustomOutputPriceEdit",
        "Custom endpoint: output price",
        "Not set",
        "Output price in US dollars per million tokens for AI evidence runs.",
    ),
    _ref(
        "ai_evidence_custom_free",
        "providers",
        "aiEvidenceCustomFreeCheckBox",
        "Custom endpoint: free on this computer",
        "Off",
        "Treat a custom endpoint on this computer as free for AI evidence runs.",
    ),
    _ref(
        "ai_evidence_in_research",
        "providers",
        "aiEvidenceInResearchComboBox",
        "AI answers in research",
        "On",
        "Choose whether stored AI answers can support Deep Research proposals.",
    ),
    _ref(
        "ai_evidence_tracks",
        "providers",
        "aiEvidenceTracksComboBox",
        "AI evidence asks about",
        "Hard tracks waiting in Review",
        "Choose the default track scope when an AI run starts without a selection.",
    ),
    # The mirror's fallback and health (ui/v0799_settings.py).
    _ref(
        "musicbrainz_mirror_fallback",
        "providers",
        "musicbrainzMirrorFallbackComboBox",
        "MusicBrainz mirror: when it is down",
        "Ask musicbrainz.org at 1 request/s",
        "Choose what research does when the MusicBrainz mirror cannot answer.",
    ),
    _ref(
        "musicbrainz_mirror_wait_seconds",
        "providers",
        "musicbrainzMirrorWaitSecondsSpinBox",
        "MusicBrainz mirror: longest wait",
        "300",
        "How long a lookup waits for the mirror under 'Wait for the mirror'.",
    ),
    _ref(
        "musicbrainz_mirror_health_check_minutes",
        "providers",
        "musicbrainzMirrorHealthCheckMinutesSpinBox",
        "MusicBrainz mirror: health check",
        "5",
        "Set how often to check whether the MusicBrainz mirror is responding.",
    ),
    _ref(
        "musicbrainz_mirror_alert_minutes",
        "providers",
        "musicbrainzMirrorAlertMinutesSpinBox",
        "MusicBrainz mirror: outage alert",
        "10",
        "Set how long the mirror can be unreachable before the app reports an outage.",
    ),
    # The mirror's busy retries and the browse time limit (ui/identification_fix_settings.py).
    _ref(
        "musicbrainz_mirror_busy_retries",
        "providers",
        "musicbrainzMirrorBusyRetriesSpinBox",
        "MusicBrainz mirror: busy retries",
        "3",
        "Set how many times research retries a MusicBrainz mirror that reports it is busy.",
    ),
    _ref(
        "musicbrainz_browse_time_limit_seconds",
        "providers",
        "musicbrainzBrowseTimeLimitSecondsSpinBox",
        "MusicBrainz browse: time limit",
        "60",
        "Limit how long one full MusicBrainz browse can take.",
    ),
    _ref(
        "musicbrainz_mirror_requests_per_second",
        "providers",
        "musicbrainzMirrorRateSpinBox",
        "MusicBrainz mirror requests per second",
        "10.0",
        "Set the shared request rate for your MusicBrainz mirror.",
    ),
    _ref(
        "deezer_enabled",
        "providers",
        "askDeezerCheckBox",
        "Ask Deezer",
        "On",
        "Look for covers, artist pictures and original albums on Deezer.",
    ),
    _ref(
        "deezer_requests_per_second",
        "providers",
        "deezerRateSpinBox",
        "Deezer requests per second",
        "2.0",
        "Deezer catalog and cover search starts per second (0.1-2.0).",
    ),
    _ref(
        "itunes_requests_per_second",
        "providers",
        "itunesRateSpinBox",
        "Apple iTunes requests per second",
        "0.3",
        "Set the Apple iTunes request rate shared by release and cover searches.",
    ),
    _ref(
        "acoustid_requests_per_second",
        "providers",
        "acoustidRateSpinBox",
        "AcoustID requests per second",
        "3.0",
        "AcoustID fingerprint lookups per second (0.1-3.0).",
    ),
    _ref(
        "provider_rate_research_share",
        "providers",
        "providerRateResearchShareSpinBox",
        "Research share of provider rates",
        "50 %",
        "Set the share of provider requests available to batch research.",
    ),
    # Deferred research, outages and the provider breakers (ui/research_completion_settings.py).
    _ref(
        "deep_research_complete_deferred",
        "providers",
        "deepResearchCompleteDeferredComboBox",
        "Complete deferred research",
        "Research them once more",
        "Choose whether to retry temporarily deferred tracks before Deep Research finishes.",
    ),
    _ref(
        "deep_research_completion_wait_seconds",
        "providers",
        "deepResearchCompletionWaitSecondsSpinBox",
        "Deferred research wait",
        "600 s",
        "Set how long a retry waits for an unavailable provider to recover.",
    ),
    _ref(
        "commercial_recognition",
        "providers",
        "commercialRecognitionComboBox",
        "AudD prepaid recognition",
        "Off",
        "Offer one individually approved paid AudD lookup in the Library menu.",
    ),
    _ref(
        "commercial_recognition_invoice_microunits",
        "providers",
        "commercialRecognitionInvoicePrice",
        "AudD invoice price per lookup",
        "Published quote",
        "Use the per-lookup amount from your own prepaid invoice.",
    ),
    _ref(
        "commercial_recognition_spending_limit_microunits",
        "providers",
        "commercialRecognitionSpendingLimit",
        "Spending limit for paid recognition",
        "US$0.00",
        "Set the total dollar limit for paid and uncertain attempts. It does not reset.",
    ),
    # 0.8.37 part AC: evidence for hard tracks (ui/hard_track_settings.py).
    _ref(
        "research_hard_track_threshold",
        "providers",
        "researchHardTrackThresholdComboBox",
        "Hard tracks",
        "Below 85 %",
        "Set the confidence below which Deep Research gathers additional evidence.",
    ),
    _ref(
        "research_confidence_routing",
        "providers",
        "researchConfidenceRoutingComboBox",
        "Confidence shown and acted on",
        "The score",
        "Choose whether review and write decisions use research scores or evidence confidence.",
    ),
    _ref(
        "research_confidence_threshold_percent",
        "providers",
        "researchConfidenceThresholdSpinBox",
        "Confidence threshold",
        "95 %",
        "The calibrated percentage threshold used in Review evidence and by Full Auto.",
    ),
    _ref(
        "accuracy_report_schedule",
        "providers",
        "accuracyReportScheduleComboBox",
        "Accuracy report",
        "Monthly",
        "Whether the background server measures the confident proposals every month.",
    ),
    _ref(
        "accuracy_report_day",
        "providers",
        "accuracyReportDaySpinBox",
        "Accuracy report day",
        "1",
        "The day of each month the background server makes the accuracy report.",
    ),
    _ref(
        "accuracy_report_time",
        "providers",
        "accuracyReportTimeEdit",
        "Accuracy report time",
        "04:00",
        "The local time the monthly accuracy report runs (24-hour, HH:MM).",
    ),
    _ref(
        "accuracy_report_window_days",
        "providers",
        "accuracyReportWindowSpinBox",
        "Accuracy report window",
        "30 days",
        "How many days of decisions each accuracy report measures.",
    ),
    _ref(
        "accuracy_report_min_decisions",
        "providers",
        "accuracyReportMinimumDecisionsSpinBox",
        "Accuracy report minimum decisions",
        "30",
        "How many decisions an accuracy band needs before it can draw a conclusion.",
    ),
    _ref(
        "confidence_refit_min_examples",
        "providers",
        "confidenceRefitMinimumExamplesSpinBox",
        "Confidence refit minimum examples",
        "500",
        "How many proposals with known answers a refit preview needs.",
    ),
    _ref(
        "accuracy_report_refit_rule",
        "providers",
        "accuracyReportRefitRuleComboBox",
        "Refit suggestion",
        "When the whole interval is below the target",
        "When the accuracy report suggests refitting the confidence model.",
    ),
    _ref(
        "research_catalog_identity_evidence",
        "providers",
        "researchCatalogIdentityEvidenceComboBox",
        "Store songs as evidence",
        "Off",
        "Let Apple's song search identify matching versions and first albums for hard tracks.",
    ),
    _ref(
        "research_catalog_first_edition_date",
        "providers",
        "researchCatalogFirstEditionDateComboBox",
        "First-edition year from stores",
        "Off",
        "Let catalog evidence suggest a first year for an undated album proposal.",
    ),
    _ref(
        "research_album_sequence_evidence",
        "providers",
        "researchAlbumSequenceEvidenceComboBox",
        "Album track lengths",
        "Off",
        "Use the order and length of tracks in a folder to help verify a release.",
    ),
    _ref(
        "research_exact_edition",
        "providers",
        "researchExactEditionComboBox",
        "Exact source edition",
        "Off",
        "Use edition tags, cue sheets and rip logs to help prove an exact edition.",
    ),
    _ref(
        "research_live_music_archive",
        "providers",
        "researchLiveMusicArchiveComboBox",
        "Live Music Archive",
        "Off",
        "Look up a dated live performance in the Live Music Archive.",
    ),
    _ref(
        "research_backup_tags",
        "providers",
        "researchBackupTagsComboBox",
        "Backup copy tags",
        "Off",
        "Use tags from copies in the backup folders as read-only research evidence.",
    ),
    _ref(
        "research_fingerprint_release_evidence",
        "providers",
        "researchFingerprintReleaseEvidenceComboBox",
        "Fingerprint releases",
        "Off",
        "Use earlier official albums found across a hard track's fingerprint matches.",
    ),
    _ref(
        "research_lyrics_evidence",
        "providers",
        "researchLyricsEvidenceComboBox",
        "Sung words as evidence",
        "Off",
        "Compare a local speech transcript with the candidate songs' lyrics.",
    ),
    _ref(
        "lyrics_lookup",
        "providers",
        "lyricsLookupComboBox",
        "Lyrics lookup",
        "Off",
        "Look up missing lyrics in LRCLIB and confirm the exact tag write in Review.",
    ),
    _ref(
        "local_lyrics_enabled",
        "providers",
        "localLyricsEnabledCheckBox",
        "Local lyrics",
        "Off",
        "Copy lyrics between a song and a file beside it, offline.",
    ),
    _ref(
        "lyrics_write_lrc",
        "providers",
        "lyricsWriteLrcCheckBox",
        "Synced lyrics file",
        "Off",
        "Also create a reviewed .lrc file beside the track when synced lyrics are available.",
    ),
    # 0.8.37 part AC2: accuracy round 2 (ui/hard_track_settings.py).
    _ref(
        "research_fingerprint_leads",
        "providers",
        "researchFingerprintLeadsComboBox",
        "Fingerprint matches opened",
        "Every match",
        "Choose how many matching recordings Deep Research opens from a fingerprint.",
    ),
    _ref(
        "research_tag_match_rerun",
        "providers",
        "researchTagMatchRerunComboBox",
        "Matches that confirm the tags",
        "Again when the album rules change",
        "Recheck a fingerprint match when the rules for choosing its album change.",
    ),
    # 0.8.61: Check matched tracks against MusicBrainz (ui/hard_track_settings.py).
    _ref(
        "musicbrainz_recheck_age",
        "providers",
        "musicbrainzRecheckAgeComboBox",
        "Check matched tracks after",
        "90 days",
        "How old a MusicBrainz match must be before the on-request check compares it again.",
    ),
    _ref(
        "research_repeat_failure_backoff",
        "providers",
        "researchRepeatFailureBackoffComboBox",
        "Research that keeps failing",
        "Waits for a change",
        "Choose whether a repeatedly failed lookup waits for the file or app to change.",
    ),
    # 0.8.61: the Missing albums report (ui/missing_albums_settings.py).
    _ref(
        "missing_albums_types",
        "providers",
        "missingAlbumsTypesComboBox",
        "Missing albums: release types",
        "Albums and EPs",
        "Choose which release types the Missing albums report lists by default.",
    ),
    _ref(
        "missing_albums_official_only",
        "providers",
        "missingAlbumsOfficialOnlyCheckBox",
        "Missing albums: official releases only",
        "On",
        "Leave bootlegs, promotions and pseudo-releases out of the Missing albums report.",
    ),
    _ref(
        "missing_albums_title_match",
        "providers",
        "missingAlbumsTitleMatchCheckBox",
        "Missing albums: count a title match",
        "On",
        "Count an unmatched album as the release group of the same normalized title.",
    ),
    _ref(
        "deep_research_outage_wait_seconds",
        "providers",
        "deepResearchOutageWaitSecondsSpinBox",
        "Research outage wait",
        "180 s",
        "Set how long research on one track can wait for providers to recover.",
    ),
    _ref(
        "musicbrainz_503_backoff",
        "providers",
        "musicbrainz503BackoffComboBox",
        "MusicBrainz HTTP 503",
        "Slow down, then recover",
        "Slow MusicBrainz requests temporarily when the public service reports it is busy.",
    ),
    _ref(
        "breaker_failure_threshold",
        "providers",
        "breakerFailureThresholdSpinBox",
        "Provider breaker threshold",
        "2",
        "How many consecutive retryable failures of a provider open its shared circuit breaker.",
    ),
    _ref(
        "breaker_max_cooldown_seconds",
        "providers",
        "breakerMaxCooldownSecondsSpinBox",
        "Provider breaker cooldown limit",
        "300 s",
        "Set the longest pause after repeated provider failures.",
    ),
    # Known holds, artwork discovery in a cooldown, Deep Research lanes (ui/v0796c_settings.py).
    _ref(
        "research_skip_known_holds",
        "providers",
        "researchSkipKnownHoldsComboBox",
        "Known holds",
        "Skip unless something changed",
        "Skip another copy when an active Review hold already covers its recording.",
    ),
    _ref(
        "artwork_discover_cooldown",
        "providers",
        "artworkDiscoverCooldownComboBox",
        "Artwork discovery during a cooldown",
        "Report it",
        "Choose whether a cover search waits and retries when a source is cooling down.",
    ),
    _ref(
        "processing_lanes_deep_research",
        "providers",
        "processingLanesDeepResearchSpinBox",
        "Deep Research lanes",
        "6 tracks",
        "Choose how many tracks Deep Research can work on at the same time.",
    ),
    _ref(
        "cache_ttl_days",
        "providers",
        "cacheTtlDaysComboBox",
        "Cache retention",
        "30 days",
        "Choose how long to reuse saved answers from online providers.",
    ),
    _ref(
        "cache_space_warning_percent",
        "providers",
        "cacheSpaceWarningPercentSpinBox",
        "Cache volume: warn below",
        "15 %",
        "Show a warning when free space on the cache drive falls below this percentage.",
    ),
    _ref(
        "cache_space_danger_percent",
        "providers",
        "cacheSpaceDangerPercentSpinBox",
        "Cache volume: danger below",
        "5 %",
        "Show the stronger cache warning when the drive falls below this much free space.",
    ),
    _ref(
        "musicbrainz_fixed_id_cache_days",
        "providers",
        "musicbrainzFixedIdCacheDaysSpinBox",
        "MusicBrainz id lookups kept",
        "180 days",
        "Set how long recording and release-group lookups by ID are reused.",
    ),
    # Naming
    _ref(
        "path_update_mode",
        "naming",
        "namingPresetComboBox",
        "Advanced mode",
        "Standardized",
        "Standardized renames from the template; Keep current path writes tags only.",
    ),
    _ref(
        "copy_shared_album_images",
        "naming",
        "copySharedAlbumImagesCheckBox",
        "Copy shared album images",
        "On",
        "Copy recognized album images when some tracks move to one folder for the same album.",
    ),
    _ref(
        "move_folder_rest",
        "naming",
        "moveFolderRestCheckBox",
        "Move an album's other files",
        "On",
        "Move scans, logs and playlists along when a whole album gets a new folder.",
    ),
    _ref(
        "playlist_files_follow_changes",
        "naming",
        "playlistFilesFollowChangesCheckBox",
        "Update playlist files when BeatNeat moves or removes files",
        "On",
        "Include matching local playlist entries in the reviewed path change and Undo.",
    ),
    _ref(
        "playlist_index_enabled",
        "naming",
        "playlistIndexEnabledCheckBox",
        "Use the playlist index",
        "On",
        "Find the playlists that name a moving file by checking only the folders that changed.",
    ),
    _ref(
        "playlist_index_full_listing_days",
        "naming",
        "playlistIndexFullListingDaysSpinBox",
        "List every folder again after",
        "7 days",
        "List every library folder and read every playlist again after this many days.",
    ),
    _ref(
        "playlist_index_check_mode",
        "naming",
        "playlistIndexCheckModeComboBox",
        "Check for new playlists",
        "In the background",
        "When every library folder is checked for new playlists; Apply checks its songs' folders.",
    ),
    _ref(
        "naming_template",
        "naming",
        "namingTemplateEdit",
        "Path template",
        "Album Artist/Album/Disc-Track - Title",
        "Choose the pattern for file names and, optionally, their folders.",
    ),
    _ref(
        "include_disc_when_single",
        "naming",
        "includeDiscWhenSingleCheckBox",
        "Single-disc numbering",
        "On",
        "Render 01-03 instead of 03 on single-disc releases.",
    ),
    _ref(
        "filename_max_characters",
        "naming",
        "filenameMaxCharactersSpinBox",
        "Longest file name",
        "180 characters",
        "Set the longest generated file name in characters, including its extension.",
    ),
    _ref(
        "filename_max_utf8_bytes",
        "naming",
        "filenameMaxUtf8BytesSpinBox",
        "Longest file name (bytes)",
        "255 bytes",
        "Set a byte limit for generated file names on shares and local drives.",
    ),
    _ref(
        "path_length_limit",
        "naming",
        "pathLengthLimitComboBox",
        "Full path limit",
        "Automatic",
        "Choose the full-path limit that naming and write checks use.",
    ),
    _ref(
        "over_long_paths",
        "naming",
        "overLongPathsComboBox",
        "Paths too long to write",
        "Shorten the name to fit",
        "Choose whether a write shortens a path that is too long to keep or skips that file.",
    ),
    # 0.8.37 (part LA; ui/v0837la_settings.py).
    _ref(
        "hidden_folders",
        "naming",
        "hiddenFoldersComboBox",
        "Hidden folders",
        "Keep them",
        "Choose whether writes move tracks from hidden folders to a visible spelling.",
    ),
    _ref(
        "original_album_policy",
        "naming",
        "originalAlbumPolicyComboBox",
        "Original-album policy",
        "Original artist album",
        "Rank the original artist album first or favor the earliest dated album edition.",
    ),
    _ref(
        "featured_artist_policy",
        "naming",
        "featuredArtistPolicyComboBox",
        "Featured-artist credit",
        "Primary artist only",
        "Choose whether proposals include featured guests in the track artist.",
    ),
    _ref(
        "featured_artist_join_style",
        "naming",
        "featuredArtistJoinStyleComboBox",
        "Featured-artist format",
        "feat.",
        "Choose the words that join the main and featured artists.",
    ),
    # 0.8.37 (part LA; ui/v0837la_settings.py).
    _ref(
        "research_punctuation",
        "naming",
        "researchPunctuationComboBox",
        "Punctuation research adds",
        "Plain marks",
        "Keep the punctuation research found, or use plain marks for titles and albums.",
    ),
    # The album-choice rules (ui/album_choice_settings.py).
    _ref(
        "album_choice_single_later_album",
        "naming",
        "albumChoiceSingleLaterAlbumComboBox",
        "Single later on an album",
        "The artist's later album",
        "Choose whether a single keeps its release or takes a much later artist album.",
    ),
    _ref(
        "album_choice_much_later_album_years",
        "naming",
        "albumChoiceMuchLaterAlbumYearsSpinBox",
        "Much later album",
        "5 years",
        "Set how old a later album can be before Full Auto requires its tracklist.",
    ),
    _ref(
        "album_choice_va_original_later_album",
        "naming",
        "albumChoiceVaOriginalLaterAlbumComboBox",
        "Soundtrack or compilation original",
        "The first artist album",
        "Choose whether a soundtrack or compilation debut takes a later artist album.",
    ),
    _ref(
        "album_choice_bonus_track_album",
        "naming",
        "albumChoiceBonusTrackAlbumComboBox",
        "Bonus-track album",
        "Does not count",
        "Choose whether editions with the song only as a bonus track count as its album.",
    ),
    _ref(
        "album_choice_late_edition_years",
        "naming",
        "albumChoiceLateEditionYearsSpinBox",
        "Later edition",
        "1 year",
        "Set how late an edition may add a recording before the album stops qualifying.",
    ),
    _ref(
        "album_choice_duet_album",
        "naming",
        "albumChoiceDuetAlbumComboBox",
        "Duet",
        "The primary artist's album",
        "Choose the lead artist's first album or the earliest album by either duet singer.",
    ),
    _ref(
        "album_choice_hits_collection_debut",
        "naming",
        "albumChoiceHitsCollectionDebutComboBox",
        "New song on a hits collection",
        "The hits collection",
        "Choose the hits collection or the lead single for a song that debuted on the set.",
    ),
    _ref(
        "album_choice_hits_collection_album",
        "naming",
        "albumChoiceHitsCollectionAlbumComboBox",
        "Album that collects hits",
        "Not the song's album",
        "Choose whether a collection of earlier recordings can count as the song's album.",
    ),
    _ref(
        "album_choice_b_side_before_soundtrack",
        "naming",
        "albumChoiceBSideBeforeSoundtrackComboBox",
        "B-side before a soundtrack",
        "The artist's single",
        "Choose the original B-side single or the later soundtrack when no album qualifies.",
    ),
    _ref(
        "album_choice_lead_single_before_soundtrack",
        "naming",
        "albumChoiceLeadSingleBeforeSoundtrackComboBox",
        "Lead single before its soundtrack",
        "The artist's single",
        "Choose a lead single or the soundtrack it preceded when no artist album qualifies.",
    ),
    _ref(
        "album_choice_artist_soundtrack",
        "naming",
        "albumChoiceArtistSoundtrackComboBox",
        "Soundtrack credited to the artist",
        "The artist's album",
        "Choose whether a soundtrack credited to its performer counts as an artist album.",
    ),
    _ref(
        "album_choice_composer_soundtrack_artist",
        "naming",
        "albumChoiceComposerSoundtrackArtistComboBox",
        "Soundtrack credited to composers",
        "Various Artists",
        "Choose the album artist for a cast or film musical credited to other composers.",
    ),
    _ref(
        "album_choice_archival_score",
        "naming",
        "albumChoiceArchivalScoreComboBox",
        "Archival score album",
        "Keep the original soundtrack",
        "Choose whether a late archival score album replaces the original soundtrack.",
    ),
    _ref(
        "album_choice_archival_score_years",
        "naming",
        "albumChoiceArchivalScoreYearsSpinBox",
        "Archival score after",
        "10 years",
        "Set the age gap that makes a later score album count as archival.",
    ),
    _ref(
        "album_choice_several_name_soundtrack_artist",
        "naming",
        "albumChoiceSeveralNameSoundtrackArtistComboBox",
        "Soundtrack credited to several names",
        "Various Artists",
        "Choose a soundtrack's joint credit or Various Artists for its album artist.",
    ),
    _ref(
        "album_choice_mixed_credit_soundtrack",
        "naming",
        "albumChoiceMixedCreditSoundtrackComboBox",
        "Soundtrack credited to an artist and Various Artists",
        "The lead artist's album",
        "Choose the performer or Various Artists for a soundtrack issued under both credits.",
    ),
    _ref(
        "album_choice_edit_album",
        "naming",
        "albumChoiceEditAlbumComboBox",
        "Edit's album",
        "The song's original album",
        "Choose whether a radio edit needs its own album entry or can use the song's album.",
    ),
    # A fingerprint-confirmed edit's parent album (ui/identification_fix_settings.py).
    _ref(
        "album_choice_fingerprint_edit",
        "naming",
        "albumChoiceFingerprintEditComboBox",
        "Fingerprint-confirmed edit",
        "Accept it on the parent album",
        "Choose whether a fingerprinted edit can take its parent album with catalog proof.",
    ),
    _ref(
        "full_auto_single_only_automatic_last_year",
        "naming",
        "fullAutoSingleOnlyAutomaticLastYearSpinBox",
        "Single-only song, automatic until",
        "1966",
        "Set the last release year Full Auto may file as a single when no album carries it.",
    ),
    # The release rules (ui/release_rule_settings.py; docs/album-choice-rules.md).
    _ref(
        "album_choice_single_before_hits_collection",
        "naming",
        "albumChoiceSingleBeforeHitsCollectionComboBox",
        "Single before a hits collection",
        "The single",
        "Prefer a new single over the hits collection that soon followed it.",
    ),
    _ref(
        "album_choice_collection_new_recording",
        "naming",
        "albumChoiceCollectionNewRecordingComboBox",
        "New recording on a collection",
        "That collection",
        "Choose the collection debut or a later artist album for a new recording.",
    ),
    _ref(
        "album_choice_film_composer_soundtrack_artist",
        "naming",
        "albumChoiceFilmComposerSoundtrackArtistComboBox",
        "Film soundtrack by one composer",
        "The composer",
        "Choose the sole film composer credit or Various Artists as the album artist.",
    ),
    _ref(
        "album_choice_artist_credited_compilation",
        "naming",
        "albumChoiceArtistCreditedCompilationComboBox",
        "Compilation credited to an artist",
        "The artist",
        "Choose whether a label set credited to one act counts as that act's album.",
    ),
    _ref(
        "album_choice_single_title_clash",
        "naming",
        "albumChoiceSingleTitleClashComboBox",
        "Single named like an album",
        '"<title> (single)"',
        "Choose whether to add (single) when a single and album share a title.",
    ),
    _ref(
        "album_choice_ep_later_album",
        "naming",
        "albumChoiceEpLaterAlbumComboBox",
        "EP after a single",
        "Counts as the album",
        "The act's EP after a single counts as the single's later album, or only full albums do.",
    ),
    _ref(
        "album_choice_flagged_release_rank",
        "naming",
        "albumChoiceFlaggedReleaseRankComboBox",
        "Flagged releases",
        "Below an original research found",
        "Choose whether a proven original goes ahead of a reissue or other flagged release.",
    ),
    _ref(
        "album_choice_other_act_recording",
        "naming",
        "albumChoiceOtherActRecordingComboBox",
        "Another act's recording",
        "For Review only",
        "Choose where to rank a recording by another act when the file names its own act.",
    ),
    _ref(
        "full_auto_proposal_without_release",
        "naming",
        "fullAutoProposalWithoutReleaseComboBox",
        "Proposal without a release",
        "Leave it for Review",
        "Choose whether Full Auto can write title and artist without a dated album.",
    ),
    _ref(
        "written_twin_checks",
        "naming",
        "writtenTwinChecksComboBox",
        "Byte-identical twin's values",
        "Only those today's rules accept",
        "Choose whether a matching file's previous write must still pass album checks.",
    ),
    _ref(
        "album_artist_featured_credit",
        "naming",
        "albumArtistFeaturedCreditComboBox",
        "Featured artist as album artist",
        "The primary artist only",
        "Choose how approvals credit featured guests in the album artist.",
    ),
    _ref(
        "full_auto_album_artist_variant",
        "naming",
        "fullAutoAlbumArtistVariantComboBox",
        "Album artist of a related act",
        "Leave it for Review",
        "Choose whether Full Auto leaves a related album artist name for Review.",
    ),
    _ref(
        "full_auto_identity_mismatch",
        "naming",
        "fullAutoIdentityMismatchComboBox",
        "Another act or version",
        "Leave it for Review",
        "Hold Full Auto proposals whose song, artist or version evidence conflicts.",
    ),
    # The accuracy engine.
    _ref(
        "album_choice_earliest_release",
        "naming",
        "albumChoiceEarliestReleaseComboBox",
        "Earliest qualifying release",
        "The earliest qualifying release",
        "Choose whether the earliest qualifying release can lead across matching recordings.",
    ),
    _ref(
        "album_choice_earliest_release_lookups",
        "naming",
        "albumChoiceEarliestReleaseLookupsSpinBox",
        "Recordings the resolver may read",
        "4",
        "Limit the extra MusicBrainz recording lookups used to check for an earlier release.",
    ),
    _ref(
        "album_choice_earliest_release_lead",
        "naming",
        "albumChoiceEarliestReleaseLeadComboBox",
        "Release the resolver moved up",
        "Waits for Review",
        "Choose whether a release moved to first place must wait for Review.",
    ),
    _ref(
        "album_choice_negative_marker_routing",
        "naming",
        "albumChoiceNegativeMarkerRoutingComboBox",
        "Flagged proposals",
        "Never lead while a clean release is known",
        "Choose when a release with a warning can lead the Review proposal.",
    ),
    _ref(
        "album_choice_version_identity",
        "naming",
        "albumChoiceVersionIdentityComboBox",
        "Version identity",
        "The file's own recording",
        "Use fingerprint and length to rank the matching version before other versions.",
    ),
    _ref(
        "album_choice_version_tolerance_seconds",
        "naming",
        "albumChoiceVersionToleranceSecondsSpinBox",
        "Same performance within",
        "12 s",
        "Set the length difference allowed when comparing versions of a recording.",
    ),
    _ref(
        "album_choice_fingerprint_identity",
        "naming",
        "albumChoiceFingerprintIdentityComboBox",
        "Fingerprint against the file name",
        "The fingerprint and tags, for Review",
        "Choose which evidence leads when the file name conflicts with matching audio and tags.",
    ),
    _ref(
        "research_embedded_identity_conflict",
        "naming",
        "researchEmbeddedIdentityConflictComboBox",
        "Tagger's identity against the file name",
        "Hold them for Review",
        "Handle cases where automatically written identity tags conflict with the file name.",
    ),
    # The Discogs release proof and the credit model.
    _ref(
        "discogs_release_proof",
        "naming",
        "discogsReleaseProofComboBox",
        "Discogs release proof",
        "Propose the release for Review",
        "Choose whether Discogs can supply a missing release or only support existing results.",
    ),
    _ref(
        "discogs_release_proof_last_year",
        "naming",
        "discogsReleaseProofLastYearSpinBox",
        "Discogs proof until",
        "1964",
        "Set the latest release year eligible for Discogs original-release proof.",
    ),
    _ref(
        "discogs_release_proof_78s_any_year",
        "naming",
        "discogsReleaseProof78sCheckBox",
        "Discogs 78s",
        "On",
        "Choose whether Discogs 78 rpm releases can qualify beyond the proof year.",
    ),
    _ref(
        "discogs_release_proof_full_auto",
        "naming",
        "discogsReleaseProofFullAutoComboBox",
        "Discogs-only proposals",
        "Leave them for Review",
        "Choose whether a single proven by Discogs alone can qualify for Full Auto.",
    ),
    _ref(
        "discogs_release_proof_requests",
        "naming",
        "discogsReleaseProofRequestsSpinBox",
        "Discogs lookups per track",
        "2",
        "Limit Discogs release and master lookups for each track.",
    ),
    _ref(
        "discogs_release_proof_length_tolerance_seconds",
        "naming",
        "discogsReleaseProofLengthToleranceSpinBox",
        "Discogs length tolerance",
        "3 s",
        "Set how many seconds a Discogs track length may differ and still count as proof.",
    ),
    _ref(
        "discogs_release_proof_albums",
        "naming",
        "discogsReleaseProofAlbumsComboBox",
        "Discogs LPs",
        "After the act's proven single",
        "Choose when a matching Discogs LP can count as the track's album.",
    ),
    _ref(
        "discogs_release_proof_alternatives",
        "naming",
        "discogsReleaseProofAlternativesSpinBox",
        "Discogs alternatives",
        "3",
        "Limit how many eligible Discogs release alternatives Review shows for each track.",
    ),
    _ref(
        "discogs_release_proof_cover",
        "naming",
        "discogsReleaseProofCoverComboBox",
        "Discogs proposal cover",
        "Its Discogs release's images",
        "Choose whether a Discogs release can supply its own artwork.",
    ),
    _ref(
        "credit_model_composer_artist",
        "naming",
        "creditModelComposerArtistComboBox",
        "Composer as the artist",
        "Propose the performer the fingerprint names",
        "Choose what research proposes when the artist tag names the composer.",
    ),
    _ref(
        "credit_model_classical_artist",
        "naming",
        "creditModelClassicalArtistComboBox",
        "Classical artist",
        "The performer",
        "Choose how classical recordings credit the composer and the performer.",
    ),
    _ref(
        "credit_model_composer_field",
        "naming",
        "creditModelComposerFieldComboBox",
        "Composer field",
        "The tagged composer joins it",
        "Choose whether a corrected performer credit adds the tagged name to Composer.",
    ),
    _ref(
        "credit_model_full_auto",
        "naming",
        "creditModelFullAutoComboBox",
        "Performer proposals",
        "Leave them for Review",
        "Choose whether Full Auto may write performer and composer corrections.",
    ),
    _ref(
        "credit_model_work_lookups",
        "naming",
        "creditModelWorkLookupsComboBox",
        "Work relationships",
        "When cached",
        "Choose when research uses MusicBrainz's work credits to identify the composer.",
    ),
    _ref(
        "fill_missing_disc_titles",
        "naming",
        "fillMissingDiscTitlesCheckBox",
        "Disc titles",
        "Off",
        "Fill missing disc titles from the approved release in Apply and Full Auto.",
    ),
    _ref(
        "classical_work_tags",
        "naming",
        "classicalWorkTagsCheckBox",
        "Classical work tags",
        "Off",
        "Allow manual Apply to write a verified classical work, movement and number.",
    ),
    _ref(
        "fill_missing_conductor",
        "naming",
        "fillMissingConductorCheckBox",
        "Fill missing conductor",
        "Off",
        "Fill an empty conductor field from the approved recording in manual Apply and Fill.",
    ),
    _ref(
        "fill_missing_orchestra",
        "naming",
        "fillMissingOrchestraCheckBox",
        "Fill missing orchestra",
        "Off",
        "Fill an empty orchestra field from the approved recording in manual Apply and Fill.",
    ),
    _ref(
        "fill_missing_soloists",
        "naming",
        "fillMissingSoloistsCheckBox",
        "Fill missing soloists",
        "Off",
        "Fill empty musician credits of a classical recording in manual Apply and Fill.",
    ),
    _ref(
        "credit_model_length_tolerance_seconds",
        "naming",
        "creditModelLengthToleranceSpinBox",
        "Performer length tolerance",
        "3 s",
        "How many seconds the performer's recording may be from the file's length (1-15).",
    ),
    _ref(
        "credit_model_composer_names",
        "naming",
        "creditModelComposerNamesEdit",
        "More composers",
        "Empty",
        "Add composer names the credit check should recognize.",
    ),
    # Curation rules for editions, singles, duets and takes (ui/curation_rule_settings.py).
    _ref(
        "album_choice_edition_only_release",
        "naming",
        "albumChoiceEditionOnlyReleaseComboBox",
        "Song only on an edition",
        "That edition, with its own date",
        "Choose how to handle a song first issued on a bonus, deluxe or later edition.",
    ),
    _ref(
        "album_choice_same_day_single_soundtrack",
        "naming",
        "albumChoiceSameDaySingleSoundtrackComboBox",
        "Single and soundtrack the same day",
        "The artist's single",
        "Choose the single, the soundtrack or both for Review after a same-day release.",
    ),
    _ref(
        "album_choice_single_much_later_album",
        "naming",
        "albumChoiceSingleMuchLaterAlbumComboBox",
        "Album years after the single",
        "Keep the single",
        "Choose whether a much later album carrying the same recording can replace a single.",
    ),
    _ref(
        "album_choice_band_credit",
        "naming",
        "albumChoiceBandCreditComboBox",
        "Band's release, singer in the file",
        "Credit the band, its album",
        "Choose how a singer's track is credited when their band released it.",
    ),
    _ref(
        "album_choice_duet_without_primary_album",
        "naming",
        "albumChoiceDuetWithoutPrimaryAlbumComboBox",
        "Duet without the primary artist's album",
        "The second artist's album",
        "Choose a duet's single, the other singer's album or Review when the lead has no album.",
    ),
    _ref(
        "album_choice_longer_take",
        "naming",
        "albumChoiceLongerTakeComboBox",
        "Longer take",
        "Its own first release",
        "Choose the longer take's first release or the album of the shorter recording.",
    ),
    _ref(
        "album_choice_collection_remix",
        "naming",
        "albumChoiceCollectionRemixComboBox",
        "Remix on a hits collection",
        "That collection",
        "Choose whether a remix first released on a hits collection takes that album.",
    ),
    _ref(
        "album_choice_promo_release",
        "naming",
        "albumChoicePromoReleaseComboBox",
        "Promotional releases",
        "Never the first release",
        "Choose whether a Discogs promo pressing can count as a first release.",
    ),
    _ref(
        "album_choice_split_soundtrack",
        "naming",
        "albumChoiceSplitSoundtrackComboBox",
        "Soundtrack of a singer and a composer",
        "Each track's own act",
        "Choose whether a singer and composer share a soundtrack credit or use their own.",
    ),
    _ref(
        "album_choice_repackage_release",
        "naming",
        "albumChoiceRepackageReleaseComboBox",
        "EP or budget LP of earlier releases",
        "A compilation, not the album",
        "Choose whether an EP or budget LP of earlier recordings qualifies as an album.",
    ),
    # Curation rules for titles, credits and soundtracks (ui/curation_rule_0790_settings.py).
    _ref(
        "album_choice_debut_best_of_album",
        "naming",
        "albumChoiceDebutBestOfAlbumComboBox",
        "Debut LP titled as a best-of",
        "The act's album",
        "Choose whether a first LP with a best-of title counts as an artist album.",
    ),
    _ref(
        "album_choice_name_tag_artist_conflict",
        "naming",
        "albumChoiceNameTagArtistConflictComboBox",
        "File name and tags name two acts",
        "Decide from the evidence",
        "Choose how to resolve different artists in the name and tags without a fingerprint.",
    ),
    _ref(
        "album_choice_duet_credit_order",
        "naming",
        "albumChoiceDuetCreditOrderComboBox",
        "Duet credit order",
        "The release's order",
        "Choose whether a joint credit follows the release or the existing tags.",
    ),
    _ref(
        "album_choice_regional_title",
        "naming",
        "albumChoiceRegionalTitleComboBox",
        "Another region's title",
        "Keep the written title",
        "Choose whether writes keep the album name used in another region.",
    ),
    _ref(
        "album_choice_retitled_reissue",
        "naming",
        "albumChoiceRetitledReissueComboBox",
        "Retitled reissue",
        "The title it is issued under",
        "Choose the album title to use when a reissue appeared under another name.",
    ),
    _ref(
        "album_choice_charity_ensemble",
        "naming",
        "albumChoiceCharityEnsembleComboBox",
        "Charity ensembles",
        "Various Artists",
        "Choose the charity ensemble or Various Artists as the album artist.",
    ),
    _ref(
        "album_choice_charity_ensemble_names",
        "naming",
        "albumChoiceCharityEnsembleNamesEdit",
        "Charity ensembles, more names",
        "Empty",
        "List additional artist names to treat as charity ensembles.",
    ),
    _ref(
        "album_choice_va_soundtrack_lead_act",
        "naming",
        "albumChoiceVaSoundtrackLeadActComboBox",
        "Various Artists soundtrack's lead act",
        "The lead act's album",
        "Choose whether a soundtrack counts as the lead act's album for its own songs.",
    ),
    _ref(
        "album_choice_duet_credited_artist_album",
        "naming",
        "albumChoiceDuetCreditedArtistAlbumComboBox",
        "Credited artists' albums",
        "Any credited artist, in credit order",
        "Choose whose album to use when the primary artist has no matching release.",
    ),
    _ref(
        "album_choice_va_original_album_edition",
        "naming",
        "albumChoiceVaOriginalAlbumEditionComboBox",
        "Album edition after a soundtrack",
        "The album edition",
        "Choose whether a later edition can be the first artist album to carry the song.",
    ),
    _ref(
        "album_choice_unordered_single_soundtrack",
        "naming",
        "albumChoiceUnorderedSingleSoundtrackComboBox",
        "Single and soundtrack the day cannot order",
        "The soundtrack",
        "Choose what to review when a single and soundtrack share a month with no clear order.",
    ),
    _ref(
        "album_choice_concept_album",
        "naming",
        "albumChoiceConceptAlbumComboBox",
        "Concept albums",
        "Various Artists, like a cast album",
        "Choose whether a concept album or rock opera counts and how it is credited.",
    ),
    # Curation rules for duets, dates and library twins (ui/curation_rule_0790_settings.py).
    _ref(
        "album_choice_same_day_duet_albums",
        "naming",
        "albumChoiceSameDayDuetAlbumsComboBox",
        "Duet on both albums the same day",
        "The single's first credited artist",
        "Choose which artist's duet album leads when both came out on the same day.",
    ),
    _ref(
        "album_choice_solo_single_band_tag",
        "naming",
        "albumChoiceSoloSingleBandTagComboBox",
        "Solo single tagged as the band",
        "The soloist",
        "Choose the artist credit for a solo single tagged with the band name.",
    ),
    _ref(
        "album_choice_uncontradicted_precise_date",
        "naming",
        "albumChoiceUncontradictedPreciseDateComboBox",
        "Fuller date no source contradicts",
        "Keep the more precise date",
        "Use a fuller date when it fits the MusicBrainz year and the other evidence.",
    ),
    _ref(
        "album_choice_library_fingerprint_identity",
        "naming",
        "albumChoiceLibraryFingerprintIdentityComboBox",
        "Library copy's fingerprint as identity",
        "Accept it as evidence",
        "Let a fingerprint match with an approved Library copy resolve an artist conflict.",
    ),
    _ref(
        "album_choice_regional_twin_title",
        "naming",
        "albumChoiceRegionalTwinTitleComboBox",
        "Library twin's album title",
        "Only when confirmed as the same song",
        "Choose when a matching Library copy can supply a regional album title.",
    ),
    _ref(
        "album_choice_date_source_order",
        "naming",
        "albumChoiceDateSourceOrderEdit",
        "Release date sources",
        "musicbrainz, catalog_consensus",
        "Set the order of sources used to resolve conflicting release dates.",
    ),
    # Curation rules for unorderable releases, credits and editions, and the approved-copy
    # audits (ui/curation_rule_0791_settings.py).
    _ref(
        "album_choice_unordered_single_hits_collection",
        "naming",
        "albumChoiceUnorderedSingleHitsCollectionComboBox",
        "Single and hits collection, unorderable",
        "The single",
        "Choose between a single and hits collection whose dates cannot order a song's debut.",
    ),
    _ref(
        "album_choice_later_main_edition_date",
        "naming",
        "albumChoiceLaterMainEditionDateComboBox",
        "Song added on a later main edition",
        "The original album's date",
        "Choose the original album's date or the later main edition that added the song.",
    ),
    _ref(
        "album_choice_machine_renamed_file_name",
        "naming",
        "albumChoiceMachineRenamedFileNameComboBox",
        "Machine-renamed file name",
        "The tags and the folder",
        "Choose which cues to follow when a machine-written name points to another song.",
    ),
    _ref(
        "album_choice_instrumental_file_name",
        "naming",
        "albumChoiceInstrumentalFileNameComboBox",
        "Instrumental in the file name",
        "Hold for a listen",
        "Choose whether to hold a vocal tag for Review when the name says instrumental.",
    ),
    _ref(
        "album_choice_credited_name",
        "naming",
        "albumChoiceCreditedNameComboBox",
        "Credited name or performer",
        "The credited name",
        "Choose the release's credited name or the performer's own name.",
    ),
    _ref(
        "album_choice_showcase_group_album",
        "naming",
        "albumChoiceShowcaseGroupAlbumComboBox",
        "Label showcase album",
        "The group's album",
        "Choose whether a label showcase counts as a group album or a compilation.",
    ),
    _ref(
        "album_choice_debut_edition_country",
        "naming",
        "albumChoiceDebutEditionCountryComboBox",
        "Albums of two countries",
        "The act's original country",
        "Choose which country's edition leads when a debut album has two in a year.",
    ),
    _ref(
        "album_choice_new_mix_rerelease",
        "naming",
        "albumChoiceNewMixRereleaseComboBox",
        "Re-release with a new mix",
        "Its own date",
        "Choose the date of a later single that first carried the new mix or the original.",
    ),
    _ref(
        "album_choice_va_library_copy_evidence",
        "naming",
        "albumChoiceVaLibraryCopyEvidenceComboBox",
        "Approved copy on a VA compilation",
        "Research the artist's original",
        "Choose whether an approved compilation copy can supply the proposed album.",
    ),
    _ref(
        "album_choice_unordered_single_compilation",
        "naming",
        "albumChoiceUnorderedSingleCompilationComboBox",
        "Single and VA compilation, unorderable",
        "The single",
        "Choose between a single and compilation when release dates give no clear order.",
    ),
    _ref(
        "album_choice_debut_singles_collection",
        "naming",
        "albumChoiceDebutSinglesCollectionComboBox",
        "Debut LP of collected singles",
        "The act's album",
        "Choose whether a debut LP of earlier singles counts as the artist's album.",
    ),
    _ref(
        "album_choice_album_before_single",
        "naming",
        "albumChoiceAlbumBeforeSingleComboBox",
        "Album before the single",
        "The album",
        "Choose the earlier artist album, its later single or both for Review.",
    ),
    _ref(
        "album_choice_reissue_only_catalog_date",
        "naming",
        "albumChoiceReissueOnlyCatalogDateComboBox",
        "Only a later CD catalogued",
        "The original LP's year",
        "Choose the original LP year or later CD date when MusicBrainz lists only the CD.",
    ),
    _ref(
        "album_artist_accompaniment_credit",
        "naming",
        "albumArtistAccompanimentCreditComboBox",
        "Orchestra in the album artist",
        "The plain Plex name",
        "Choose whether the album artist includes the orchestra or accompaniment.",
    ),
    _ref(
        "approved_copy_contradictions",
        "naming",
        "approvedCopyContradictionsComboBox",
        "Approved copies a later decision contradicts",
        "Rewrite them in a follow-up",
        "Choose whether a reviewed correction can align earlier approvals for the same audio.",
    ),
    _ref(
        "album_choice_library_fingerprint_holds",
        "naming",
        "albumChoiceLibraryFingerprintHoldsComboBox",
        "Unresolved rows against library copies",
        "Settle what the copies prove",
        "Choose whether matching approved copies can help resolve an uncertain identity.",
    ),
    _ref(
        "album_choice_track_position_edition",
        "naming",
        "albumChoiceTrackPositionEditionComboBox",
        "Track position of an original",
        "The original edition",
        "Choose track numbers from the original edition or the proposed reissue.",
    ),
    _ref(
        "approved_album_spelling",
        "naming",
        "approvedAlbumSpellingComboBox",
        "Approved album spelling",
        "The Library's majority",
        "Choose whether approval uses the album spelling already used in the Library.",
    ),
    _ref(
        "album_title_source",
        "naming",
        "albumTitleSourceComboBox",
        "Album title source",
        "The release's own title",
        "Choose the name printed on the edition or the broader MusicBrainz album title.",
    ),
    _ref(
        "album_choice_tag_year_original",
        "naming",
        "albumChoiceTagYearOriginalComboBox",
        "Re-recordings against the tag year",
        "The original first",
        "Choose whether a matching tag or folder year can lift an original recording.",
    ),
    _ref(
        "album_choice_title_song_soundtrack",
        "naming",
        "albumChoiceTitleSongSoundtrackComboBox",
        "Title song on a composer's soundtrack",
        "Various Artists",
        "Choose the album artist for a pop act's title song on a composer's soundtrack.",
    ),
    _ref(
        "album_choice_soundtrack_edit_single",
        "naming",
        "albumChoiceSoundtrackEditSingleComboBox",
        "Single before a soundtrack of edits",
        "The single",
        "Choose the full version's single or a soundtrack that carries only an edit.",
    ),
    _ref(
        "album_choice_studio_cast_album",
        "naming",
        "albumChoiceStudioCastAlbumComboBox",
        "Studio-cast album",
        "Various Artists",
        "Choose the album artist when a studio cast recording is listed as an album.",
    ),
    _ref(
        "album_choice_edit_b_side_parent",
        "naming",
        "albumChoiceEditBSideParentComboBox",
        "Soundtrack edit of a B-side",
        "The B-side single",
        "Choose a soundtrack edit's release or the single that first had the full take.",
    ),
    _ref(
        "album_choice_long_version",
        "naming",
        "albumChoiceLongVersionComboBox",
        "Long version",
        "Its first release",
        "Choose which release leads for a long version that first appeared elsewhere.",
    ),
    _ref(
        "album_choice_classical_va_copy",
        "naming",
        "albumChoiceClassicalVaCopyComboBox",
        "Classical excerpt on a VA copy",
        "Hold until the original is matched",
        "Choose whether a compilation copy can settle a classical recording's album.",
    ),
    # Curation rules for mixes, themes, split singles, bonus discs and re-recordings
    # (ui/curation_rule_0791_settings.py).
    _ref(
        "album_choice_near_match_mix",
        "naming",
        "albumChoiceNearMatchMixComboBox",
        "Soundtrack mix close to the album version",
        "The album it is closest to",
        "Choose where to file a soundtrack mix that nearly matches the album version.",
    ),
    _ref(
        "album_choice_themes_collection",
        "naming",
        "albumChoiceThemesCollectionComboBox",
        "Album of the act's earlier themes",
        "The act's album",
        "Choose whether an act's collection of its own themes counts as its album.",
    ),
    _ref(
        "album_artist_split_single",
        "naming",
        "albumArtistSplitSingleComboBox",
        "Single split between two acts",
        "Each track's own act",
        "Choose the album artist for a single with different acts on its two sides.",
    ),
    _ref(
        "album_choice_hits_bonus_disc",
        "naming",
        "albumChoiceHitsBonusDiscComboBox",
        "Hits collection's bonus disc",
        "That edition and disc",
        "Choose how to treat a recording released only on a hits collection's bonus disc.",
    ),
    _ref(
        "album_choice_soundtrack_rerecording",
        "naming",
        "albumChoiceSoundtrackRerecordingComboBox",
        "Soundtrack original and its re-recording",
        "Each recording its own album",
        "Choose where to file an original soundtrack recording and a later re-recording.",
    ),
    # Curation rules for demos, scores, remixes, editions, twins and joint credits, and the
    # contradiction audits (ui/curation_rule_0794_settings.py).
    _ref(
        "album_choice_demo_album",
        "naming",
        "albumChoiceDemoAlbumComboBox",
        "Act's own demo album",
        "Its album unless a later album replaces it",
        "Choose when a demo album counts, including when a later album has the same songs.",
    ),
    _ref(
        "album_choice_score_cue_soundtrack",
        "naming",
        "albumChoiceScoreCueSoundtrackComboBox",
        "Score cue on a song soundtrack",
        "The Various Artists soundtrack",
        "Choose the first soundtrack or the composer's later score album for a cue.",
    ),
    _ref(
        "album_choice_bbc_session_soundtrack",
        "naming",
        "albumChoiceBbcSessionSoundtrackComboBox",
        "BBC recording first on a soundtrack",
        "The BBC album within a year, else the soundtrack",
        "Choose the first soundtrack or later BBC Sessions album for an archival recording.",
    ),
    _ref(
        "album_choice_remix_album",
        "naming",
        "albumChoiceRemixAlbumComboBox",
        "Remix album after a remix single",
        "The remix album",
        "Choose a remix's original single or the artist's later remix album.",
    ),
    _ref(
        "album_choice_radio_edit_collection",
        "naming",
        "albumChoiceRadioEditCollectionComboBox",
        "Radio edit of a collection's later track",
        "The collection",
        "Choose a radio edit's single or a later edition of the act's collection.",
    ),
    _ref(
        "album_choice_foreign_edition_album",
        "naming",
        "albumChoiceForeignEditionAlbumComboBox",
        "Song only on a foreign edition",
        "That foreign edition",
        "Choose the original soundtrack or compilation, or an artist album's foreign edition.",
    ),
    _ref(
        "album_choice_bonus_disc_b_side",
        "naming",
        "albumChoiceBonusDiscBSideComboBox",
        "B-side first on a bonus disc",
        "The special edition",
        "Choose the bonus disc or the later B-sides collection for an early B-side.",
    ),
    _ref(
        "album_choice_twin_decision_lead",
        "naming",
        "albumChoiceTwinDecisionLeadComboBox",
        "Approved twins' decision",
        "Lead when it agrees with research",
        "Choose when an approved copy with the same fingerprint may lead a proposal.",
    ),
    _ref(
        "album_choice_twin_precise_date",
        "naming",
        "albumChoiceTwinPreciseDateComboBox",
        "Twin's precise date",
        "Fill a year-only date",
        "Use the precise date from a fingerprint match on the same release.",
    ),
    _ref(
        "album_artist_joint_track_credit",
        "naming",
        "albumArtistJointTrackCreditComboBox",
        "Album artist of a joint track credit",
        "The release's credit",
        "Choose the album artist when one track on an artist's album has a joint credit.",
    ),
    _ref(
        "album_choice_track_position_ambiguous",
        "naming",
        "albumChoiceTrackPositionAmbiguousComboBox",
        "Editions that number the song differently",
        "No track number",
        "Choose what to write when original editions disagree on a track number.",
    ),
    _ref(
        "approved_contradictions_spelling",
        "naming",
        "approvedContradictionsSpellingComboBox",
        "Contradiction audit spellings",
        "The name authority and the release's title",
        "Choose which artist and release spellings the approved-proposals audit uses.",
    ),
    _ref(
        "approved_contradictions_va_authority",
        "naming",
        "approvedContradictionsVaAuthorityComboBox",
        "Contradiction audit Various Artists copies",
        "Only a proven original",
        "Choose when a Various Artists copy can set the album for other approved copies.",
    ),
    _ref(
        "spelling_splits_authority",
        "naming",
        "spellingSplitsAuthorityComboBox",
        "Spelling split proposals",
        "The release's title first",
        "Choose which source the spelling audit trusts for artists and album titles.",
    ),
    # Curation rules for recordings, billing, joint albums and compilation frames, then the
    # rule-conflict detector (ui/v0795_settings.py).
    _ref(
        "album_choice_edition_recording",
        "naming",
        "albumChoiceEditionRecordingComboBox",
        "Ruled edition with another recording",
        "The recording's own first release",
        "Choose when the file's actual recording takes priority over a proposed edition.",
    ),
    _ref(
        "artist_name_release_billing",
        "naming",
        "artistNameReleaseBillingComboBox",
        "Act billed shorter than Plex",
        "The release's own billing",
        "Choose whether to keep artist billing printed on the release or use Plex's name.",
    ),
    _ref(
        "album_choice_radio_edit_recording",
        "naming",
        "albumChoiceRadioEditRecordingComboBox",
        "Radio edit on a collection",
        "The edit's own first release",
        "Choose whether a collection needs the same radio edit to win over its first release.",
    ),
    _ref(
        "album_artist_joint_album",
        "naming",
        "albumArtistJointAlbumComboBox",
        "Joint album's album artist",
        "The whole joint credit",
        "Choose the album artist for an album that two or more acts made together.",
    ),
    _ref(
        "album_write_original_frames",
        "naming",
        "albumWriteOriginalFramesComboBox",
        "Compilation frames on an album write",
        "Align with the album",
        "Choose whether album writes align original dates and update compilation tags.",
    ),
    # A dateless album write's compilation frames (ui/v0799_settings.py).
    _ref(
        "album_frames_without_date",
        "naming",
        "albumFramesWithoutDateComboBox",
        "Compilation frames without a date",
        "Clear the compilation frames",
        "Choose whether album writes clear compilation tags when the file has no date.",
    ),
    _ref(
        "rule_conflict_updates",
        "naming",
        "ruleConflictUpdatesComboBox",
        "Rules without a winner",
        "Refuse rules without a winner",
        "Choose whether Settings refuses changes that leave two rules without a clear winner.",
    ),
    _ref(
        "rule_conflict_evidence",
        "naming",
        "ruleConflictEvidenceComboBox",
        "Rule conflict evidence",
        "Record the conflict",
        "Show which rule won in Review when two rules disagree on the same track.",
    ),
    # Curation rules for identity, long versions, debuts, dates and titles, then the
    # contradictions audit's rows (ui/v0796a_settings.py).
    _ref(
        "album_choice_length_fingerprint_identity",
        "naming",
        "albumChoiceLengthFingerprintIdentityComboBox",
        "Length and fingerprint over tags",
        "The length and fingerprint",
        "Choose whether a matching duration and fingerprint outweigh the file's names and tags.",
    ),
    _ref(
        "album_choice_long_version_lp",
        "naming",
        "albumChoiceLongVersionLpComboBox",
        "Long version on an LP and a 12-inch",
        "The LP",
        "Choose the artist's LP or its same-year 12-inch single for a long version.",
    ),
    _ref(
        "album_choice_near_match_remix_title",
        "naming",
        "albumChoiceNearMatchRemixTitleComboBox",
        "Closest album version titled a remix",
        "The closest album version",
        "Allow the closest album version even when the album calls it a remix.",
    ),
    _ref(
        "album_choice_independent_debut",
        "naming",
        "albumChoiceIndependentDebutComboBox",
        "Independent debut replaced later",
        "The independent debut",
        "Choose an independent debut or the later label album with the same recordings.",
    ),
    _ref(
        "album_choice_reissue_soundtrack_song",
        "naming",
        "albumChoiceReissueSoundtrackSongComboBox",
        "Soundtrack song added on a reissue",
        "The soundtrack",
        "Choose between a soundtrack and a later album reissue that added the song.",
    ),
    _ref(
        "album_choice_remaster_outtake_date",
        "naming",
        "albumChoiceRemasterOuttakeDateComboBox",
        "Outtake on a remaster",
        "The original album's date",
        "Choose the original album date or the remaster date for a newly released outtake.",
    ),
    _ref(
        "album_title_original_edition",
        "naming",
        "albumTitleOriginalEditionComboBox",
        "Album title from the original edition",
        "The printed original edition",
        "Choose whether to use the title printed on the proven original album edition.",
    ),
    _ref(
        "album_choice_implausible_musicbrainz_date",
        "naming",
        "albumChoiceImplausibleMusicbrainzDateComboBox",
        "MusicBrainz date that looks wrong",
        "The best reasonable date",
        "Choose whether catalog evidence can override an implausible MusicBrainz date.",
    ),
    _ref(
        "album_choice_same_month_composer_soundtrack",
        "naming",
        "albumChoiceSameMonthComposerSoundtrackComboBox",
        "Single in a composer soundtrack's month",
        "The single",
        "Choose between a single and a composer-credited soundtrack from the same month.",
    ),
    _ref(
        "album_artist_various_on_artist_album",
        "naming",
        "albumArtistVariousOnArtistAlbumComboBox",
        "Artist album left as Various Artists",
        "The release's credit",
        "Choose whether approval replaces Various Artists with the matched album's credit.",
    ),
    _ref(
        "approved_contradictions_evidence",
        "naming",
        "approvedContradictionsEvidenceComboBox",
        "Contradiction audit evidence",
        "MusicBrainz release facts",
        "Choose stored MusicBrainz release facts or file tags to audit conflicting approvals.",
    ),
    _ref(
        "approved_contradictions_identity",
        "naming",
        "approvedContradictionsIdentityComboBox",
        "Contradiction audit recordings",
        "A direct fingerprint match",
        "Choose which recording and fingerprint matches count when auditing approvals.",
    ),
    _ref(
        "approved_copy_album_rips",
        "naming",
        "approvedCopyAlbumRipsComboBox",
        "Approved copies in album rips",
        "Leave them intact",
        "Choose whether to keep complete album rips intact when correcting approved copies.",
    ),
    _ref(
        "approved_longer_copy_no_fingerprint",
        "naming",
        "approvedLongerCopyNoFingerprintComboBox",
        "Longer tape rips",
        "Writeable",
        "Choose whether a longer approved copy can proceed after closer audio comparison.",
    ),
    _ref(
        "approved_regional_twins",
        "naming",
        "approvedRegionalTwinsComboBox",
        "Approved regional twins",
        "Keep differing editions",
        "Choose when approved copies keep regional album titles or share one title.",
    ),
    # Non-music content and clearing fields in values rows (ui/v0796b_settings.py).
    _ref(
        "content_class_detection",
        "naming",
        "contentClassDetectionComboBox",
        "Non-music content",
        "Names and the audio",
        "Choose how to detect speech, commercials, sound effects and other non-music audio.",
    ),
    _ref(
        "content_grouping_shape",
        "naming",
        "contentGroupingShapeComboBox",
        "Non-music grouping shape",
        "By the source's clip count",
        "Choose how clips are filed into source albums and shared categories.",
    ),
    _ref(
        "content_grouping_min_clips",
        "naming",
        "contentGroupingMinClipsSpinBox",
        "Clips for a source's own album",
        "3",
        "Set how many distinct clips give one source its own album.",
    ),
    _ref(
        "content_grouping_date",
        "naming",
        "contentGroupingDateComboBox",
        "Non-music grouping date",
        "The source's first year",
        "Choose whether a group of clips takes the year of its source.",
    ),
    _ref(
        "content_comedy_genre",
        "naming",
        "contentComedyGenreComboBox",
        "Comedy genre",
        "Comedy",
        "The genre of comedy clips, sound bites and radio bits: 'Comedy' or 'Comedy Performance'.",
    ),
    _ref(
        "content_unidentified_artist",
        "naming",
        "contentUnidentifiedArtistComboBox",
        "Unidentified sound bites",
        "[unknown]",
        "Choose the artist credit for a clip whose source is unknown.",
    ),
    _ref(
        "content_no_artist_credit",
        "naming",
        "contentNoArtistCreditComboBox",
        "[no artist] sound-effects releases",
        "The series or label",
        "Choose the artist credit for sound effects listed as having no artist.",
    ),
    _ref(
        "content_personal_recordings",
        "naming",
        "contentPersonalRecordingsComboBox",
        "Personal recordings",
        "Private grouping",
        "Choose how to file home recordings and messages apart from music research.",
    ),
    # 0.8.x (unreleased; part Y): when a name's personal words count (ui/v08xy_settings.py).
    _ref(
        "content_personal_name_words",
        "naming",
        "contentPersonalNameWordsComboBox",
        "Personal words in names",
        "Only for files without tags",
        "List name and title words that suggest an uncredited home recording.",
    ),
    _ref(
        "content_clip_credit",
        "naming",
        "contentClipCreditComboBox",
        "Film and TV clip credit",
        "The show or film",
        "Choose whether a film or TV clip credits its source or the named performer.",
    ),
    _ref(
        "content_speech_recognition",
        "naming",
        "contentSpeechRecognitionComboBox",
        "Speech recognition of untitled clips",
        "Off",
        "Use a local speech model to transcribe untitled clips during the content audit.",
    ),
    _ref(
        "content_speech_model",
        "naming",
        "contentSpeechModelEdit",
        "Speech recognition model",
        "large-v3",
        "The cached faster-whisper model name or a local model folder; machine-local.",
    ),
    # The speech add-on's machine-local settings (ui/v0797b_settings.py).
    _ref(
        "content_speech_device",
        "naming",
        "contentSpeechDeviceComboBox",
        "Speech recognition device",
        "CPU",
        "Choose the processor used for local speech recognition.",
    ),
    _ref(
        "content_speech_compute_type",
        "naming",
        "contentSpeechComputeTypeComboBox",
        "Speech recognition precision",
        "8-bit integers",
        "Choose the number precision used by the local speech model.",
    ),
    _ref(
        "content_speech_cpu_threads",
        "naming",
        "contentSpeechCpuThreadsSpinBox",
        "Speech recognition CPU threads",
        "0 (the library's default)",
        "How many processor threads the speech model uses on the CPU; machine-local.",
    ),
    _ref(
        "content_speech_model_download",
        "naming",
        "contentSpeechModelDownloadComboBox",
        "Speech model download",
        "Never download",
        "Choose whether local speech recognition may download a missing model.",
    ),
    _ref(
        "reviewer_values_clear",
        "naming",
        "reviewerValuesClearComboBox",
        "Clearing fields in values rows",
        "Allow clearing",
        "Allow your Review decisions to clear dates, genres and track or disc numbers.",
    ),
    # 0.8.21: junk genres, spellings, merges and the genre repair
    # (ui/genre_settings.py).
    _ref(
        "junk_genres",
        "naming",
        "junkGenresEdit",
        "Junk genres",
        "BadMusic, Other, genre, General Unclassifiable, default, Miscellaneous, misc, Unknown, "
        "None, Various, rp, (garbled text)",
        "List genre labels to treat as missing values.",
    ),
    _ref(
        "genre_spelling",
        "naming",
        "genreSpellingComboBox",
        "Genre spelling",
        "The most common spelling",
        "Choose whether to use the Library's most common spelling for each genre.",
    ),
    _ref(
        "genre_values",
        "naming",
        "genreValuesComboBox",
        "Genres per track",
        "Several genres when they fit",
        "Choose whether a track may carry several genres or just the best match.",
    ),
    _ref(
        "genre_multi_value_format",
        "naming",
        "genreMultiValueFormatComboBox",
        "Several genres in a file",
        "As Plex reads them",
        "Choose how several genres are stored in each audio format.",
    ),
    _ref(
        "genre_hierarchy",
        "naming",
        "genreHierarchyComboBox",
        "Genre order",
        "Keep the current order",
        "Whether the Genres tool audits the order of the genres a track already carries.",
    ),
    _ref(
        "genre_discogs_styles",
        "naming",
        "genreDiscogsStylesCheckBox",
        "Offer genres from Discogs styles",
        "On",
        "Whether Review offers a Discogs styles lookup for a track with a verified release.",
    ),
    _ref(
        "genre_discogs_style_proposals",
        "naming",
        "genreDiscogsStyleProposalsCheckBox",
        "Offer matching Discogs styles as genre proposals",
        "Off",
        "Whether research adds a verified release's matching styles to its proposals as genres.",
    ),
    _ref(
        "genre_lastfm_tags",
        "naming",
        "genreLastfmTagsCheckBox",
        "Last.fm genre evidence",
        "Off",
        "Off until written approval. Requires your own API key and an active Last.fm Pro account.",
    ),
    _ref(
        "genre_descriptors",
        "naming",
        "genreDescriptorsComboBox",
        "Genre descriptors",
        "Keep the descriptor and add the style",
        "Choose whether a style replaces a descriptor such as Live Performance or joins it.",
    ),
    _ref(
        "genre_descriptor_values",
        "naming",
        "genreDescriptorValuesEdit",
        "Genre descriptors: values",
        "Live Performance, Ballad, Vocal, International, Oldies",
        "The genre values that are descriptors.",
    ),
    _ref(
        "genre_content_labels",
        "naming",
        "genreContentLabelsEdit",
        "Genre content labels",
        "Sound Effects, Audio Test, Radio Promos, Science Fiction, Religious/Nature, Anime",
        "List genre labels to keep exactly as written, such as Sound Effects.",
    ),
    _ref(
        "genre_merges",
        "naming",
        "genreMergesEdit",
        "Genre merges",
        "The General and Music patterns and the default synonyms",
        "List which genre names should be combined under one spelling.",
    ),
    _ref(
        "genre_restore_sources",
        "naming",
        "genreRestoreSourcesComboBox",
        "Genre repair: sources",
        "MusicBrainz, then the earliest backup, then a mirror copy",
        "Where the genre repair takes a junk or missing genre's real genre from, in order.",
    ),
    _ref(
        "genre_repair_scope",
        "naming",
        "genreRepairScopeComboBox",
        "Genre repair: files",
        "Junk and missing genres",
        "Whether the genre repair also fills files without a genre.",
    ),
    _ref(
        "genre_restore_mirror_roots",
        "naming",
        "genreRestoreMirrorRootsEdit",
        "Genre repair: mirror folders",
        "Empty",
        "Choose which folders Genre repair reads for backed-up genre tags.",
    ),
    # 0.8.37 (part RP): the field write policies (ui/field_policy_settings.py).
    _ref(
        "field_policy_title",
        "naming",
        "fieldPolicyTitleComboBox",
        "Field policy: Title",
        "Propose changes",
        "Choose when a proposal may write the track title.",
    ),
    _ref(
        "field_policy_artist",
        "naming",
        "fieldPolicyArtistComboBox",
        "Field policy: Artist",
        "Propose changes",
        "Choose when a proposal may write the artist.",
    ),
    _ref(
        "field_policy_album",
        "naming",
        "fieldPolicyAlbumComboBox",
        "Field policy: Album",
        "Propose changes",
        "Choose when a proposal may write the album title.",
    ),
    _ref(
        "field_policy_date",
        "naming",
        "fieldPolicyDateComboBox",
        "Field policy: Date",
        "Propose changes",
        "Choose when a proposal may write the release date.",
    ),
    _ref(
        "field_policy_genre",
        "naming",
        "fieldPolicyGenreComboBox",
        "Field policy: Genre",
        "Propose changes",
        "Choose when a proposal may write the genre.",
    ),
    _ref(
        "field_policy_composer",
        "naming",
        "fieldPolicyComposerComboBox",
        "Field policy: Composer",
        "Propose changes",
        "Choose when a proposal may write the composer.",
    ),
    _ref(
        "field_policy_producer",
        "naming",
        "fieldPolicyProducerComboBox",
        "Field policy: Producer",
        "Propose changes",
        "Choose when a proposal may write the producer.",
    ),
    _ref(
        "field_policy_publisher",
        "naming",
        "fieldPolicyPublisherComboBox",
        "Field policy: Publisher",
        "Propose changes",
        "Choose when a proposal may write the publisher.",
    ),
    _ref(
        "field_policy_cover",
        "naming",
        "fieldPolicyCoverComboBox",
        "Field policy: Cover",
        "Propose changes",
        "Which front covers an artwork write may replace.",
    ),
    _ref(
        "field_policy_bpm",
        "naming",
        "fieldPolicyBPMComboBox",
        "Field policy: BPM",
        "Fill only if empty",
        "Which measured tempo values may be written after an audio-analysis preview.",
    ),
    _ref(
        "field_policy_initial_key",
        "naming",
        "fieldPolicyInitialKeyComboBox",
        "Field policy: Initial key",
        "Fill only if empty",
        "Which measured initial key values may be written after an audio-analysis preview.",
    ),
    _ref(
        "field_policy_reviewer_values",
        "naming",
        "fieldPolicyReviewerValuesComboBox",
        "Field policies: values you type",
        "Write the values I type",
        "Choose whether field limits also apply to values you enter in Review.",
    ),
    _ref(
        "genre_loss_restore",
        "naming",
        "genreLossRestoreComboBox",
        "Genre repair: genres an older write lost",
        "When the write kept the first genre",
        "Choose when Genre repair offers to restore genres an older write dropped.",
    ),
    # Reviewer values, convergence, repeated titles and stereo checks (ui/v0797a_settings.py).
    _ref(
        "manual_value_convergence",
        "naming",
        "manualValueConvergenceComboBox",
        "Reviewer values",
        "Write them as given",
        "Keep the album artist chosen by the reviewer or apply the usual matching rules.",
    ),
    _ref(
        "album_artist_convergence_scope",
        "naming",
        "albumArtistConvergenceScopeComboBox",
        "Album artist convergence: scope",
        "Only the same act",
        "Choose which related albums can supply a shared album artist spelling.",
    ),
    _ref(
        "album_artist_convergence_spelling",
        "naming",
        "albumArtistConvergenceSpellingComboBox",
        "Album artist convergence: spelling",
        "The preferred-spelling order",
        "Choose which source supplies the spelling of an album artist.",
    ),
    _ref(
        "title_repeat_suffix",
        "naming",
        "titleRepeatSuffixComboBox",
        "Repeated titles",
        "Number the later copies",
        "Choose whether generated names number repeated titles on the same album or show.",
    ),
    _ref(
        "write_display_only_spelling",
        "naming",
        "writeDisplayOnlySpellingComboBox",
        "Display-only spellings",
        "Write them when decided",
        "Choose whether to write reviewed changes to case, apostrophes or ellipses.",
    ),
    _ref(
        "album_date_film_premiere",
        "naming",
        "albumDateFilmPremiereComboBox",
        "Film premiere dates",
        "Ignore a premiere",
        "Choose whether a film or TV premiere can supply a soundtrack album's date.",
    ),
    _ref(
        "stereo_rerecording_signal",
        "naming",
        "stereoRerecordingSignalComboBox",
        "Stereo re-recordings",
        "Hold for Review",
        "Choose how to handle stereo copies of songs first released before stereo.",
    ),
    _ref(
        "stereo_era_first_year",
        "naming",
        "stereoEraFirstYearSpinBox",
        "First stereo year",
        "1958",
        "The first year a release can be in stereo, for the stereo re-recording check.",
    ),
    _ref(
        "artist_name_canonical_source",
        "naming",
        "artistNameSourceComboBox",
        "Artist name spelling",
        "Plex, then MusicBrainz",
        "Choose whether Plex or MusicBrainz has first say in the artist's spelling.",
    ),
    _ref(
        "artist_name_preferred_spellings",
        "naming",
        "artistNamePreferredSpellingsEdit",
        "Band's preferred spellings",
        "98 Degrees = 98°",
        "List artist spellings to use when the Library contains another version.",
    ),
    _ref(
        "approved_credit_spelling",
        "naming",
        "approvedCreditSpellingComboBox",
        "Approved credit spelling",
        "The Library's spelling",
        "Choose whether approved credits use the Library's spelling or the researched spelling.",
    ),
    _ref(
        "fill_missing_sort_names",
        "naming",
        "fillMissingSortNamesCheckBox",
        "Fill missing sort names",
        "Off",
        "Fill empty artist and album artist sort names from the approved release.",
    ),
    _ref(
        "fill_missing_song_artists",
        "naming",
        "fillMissingSongArtistsCheckBox",
        "Save each song artist separately",
        "Off",
        "Save the names on a collaboration as a list alongside the usual Artist tag.",
    ),
    _ref(
        "song_artists_id3v24",
        "naming",
        "songArtistsId3v24CheckBox",
        "Change older MP3 tags for the list",
        "Off",
        "Move an ID3v2.3 tag to ID3v2.4 when it gets the list of separate artists.",
    ),
    _ref(
        "artist_names_alphabet",
        "naming",
        "artistNamesAlphabetCheckBox",
        "Artist names in your alphabet",
        "Off",
        "Write names from other alphabets in yours, using MusicBrainz's name for your language.",
    ),
    _ref(
        "artist_names_alphabet_languages",
        "naming",
        "artistNamesAlphabetLanguagesLineEdit",
        "Language of the names",
        "en",
        "List language codes such as en or de, your first choice first.",
    ),
    _ref(
        "artist_names_alphabet_scripts",
        "naming",
        "artistNamesAlphabetScriptsLineEdit",
        "Alphabets you read",
        "Latin",
        "Names written only in these alphabets never change.",
    ),
    # Artwork
    _ref(
        "cover_write_skip_identical",
        "artwork",
        "coverWriteSkipIdenticalCheckBox",
        "Identical covers",
        "On",
        "Leave a track alone when it already holds the exact cover the preview would embed.",
    ),
    _ref(
        "cover_write_keep_larger_existing",
        "artwork",
        "coverWriteKeepLargerExistingCheckBox",
        "Larger covers",
        "On",
        "Keep a larger existing front cover unless the preview explicitly replaces it.",
    ),
    _ref(
        "artwork_preserve_capped_originals",
        "artwork",
        "artworkPreserveCappedOriginalsCheckBox",
        "Full-size original",
        "Off",
        "Keep a verified full-size Folder image when a manual cover write embeds a smaller copy.",
    ),
    _ref(
        "artwork_folder_image_format",
        "artwork",
        "artworkFolderImageFormatComboBox",
        "Folder image format",
        "Keep the cover's format",
        "Choose the original JPEG or PNG format or a high-quality full-size JPEG.",
    ),
    _ref(
        "folder_art_find_album_folders_outside_audit",
        "artwork",
        "folderArtFindAlbumFoldersOutsideAuditCheckBox",
        "Folder artwork scope",
        "Off",
        "Also find the same album's folders outside the audit.",
    ),
    _ref(
        "artwork_save_back_cover",
        "artwork",
        "artworkSaveBackCoverCheckBox",
        "Back cover file",
        "Off",
        "Preview and save the approved release's back image as back.jpg or back.png.",
    ),
    _ref(
        "artwork_save_disc_images",
        "artwork",
        "artworkSaveDiscImagesCheckBox",
        "Disc image files",
        "Off",
        "Preview disc.jpg or numbered disc image files when the release proves their identity.",
    ),
    _ref(
        "artwork_storefront_country",
        "artwork",
        "artworkStorefrontCountryEdit",
        "Apple cover storefront",
        "Automatic",
        "A two-letter country for the Apple store used by cover searches.",
    ),
    _ref(
        "artwork_allow_artist_images_without_licence",
        "artwork",
        "artworkAllowUnstatedArtistImageLicenceCheckBox",
        "Allow artist images without a stated licence",
        "On",
        "Saves images without a stated licence like others; off keeps them discovery-only.",
    ),
    _ref(
        "artwork_release_group_enabled",
        "artwork",
        "artworkReleaseGroupCheckBox",
        "Exact album source",
        "On",
        "Cover Art Archive album-group covers in the first wave.",
    ),
    _ref(
        "artwork_local_sources_enabled",
        "artwork",
        "artworkLocalSourcesCheckBox",
        "Local source",
        "On",
        "Folder images and exact-album sibling tracks; never the file's own cover.",
    ),
    _ref(
        "artwork_plex_source_enabled",
        "artwork",
        "artworkPlexSourceCheckBox",
        "Plex source",
        "Off",
        "Offer the Plex poster when the mapped track belongs to the candidate's album.",
    ),
    _ref(
        "artwork_include_linked_discogs",
        "artwork",
        "artworkLinkedDiscogsCheckBox",
        "Linked Discogs releases",
        "Off",
        "Include linked Discogs releases in every cover search.",
    ),
    _ref(
        "artwork_linked_discogs_for_singles",
        "artwork",
        "artworkLinkedDiscogsSinglesCheckBox",
        "Linked Discogs for singles",
        "On",
        "Always search linked Discogs releases for singles, EPs and releases before 1970.",
    ),
    _ref(
        "artwork_discogs_single_search",
        "artwork",
        "artworkDiscogsSingleSearchCheckBox",
        "Discogs single releases",
        "On",
        "Search Discogs for the original single or EP sleeves and labels.",
    ),
    # The Discogs sources of a candidate's discovery.
    _ref(
        "artwork_candidate_discogs_sources",
        "artwork",
        "artworkCandidateDiscogsSourcesComboBox",
        "Candidate covers: Discogs sources",
        "A reviewer's discovery",
        "Choose when to search related Discogs releases for a researched candidate's cover.",
    ),
    _ref(
        "artwork_a_side_album_search",
        "artwork",
        "artworkASideAlbumSearchCheckBox",
        "Discogs: search the A-side",
        "On",
        "Also search Discogs for the A-side title on a two-sided release.",
    ),
    # Discogs Various Artists masters (ui/candidate_artwork_settings.py).
    _ref(
        "artwork_discogs_various_artists_master",
        "artwork",
        "artworkDiscogsVariousArtistsMasterComboBox",
        "Discogs: Various Artists masters",
        "The album's own when of the album's year",
        "Allow a Various Artists Discogs master when its title and first release year match.",
    ),
    _ref(
        "artwork_discogs_single_requests",
        "artwork",
        "artworkDiscogsSingleRequestsSpinBox",
        "Discogs searches per single",
        "3",
        "Limit how many Discogs cover searches can run for one single or EP.",
    ),
    _ref(
        "artwork_discogs_single_eps",
        "artwork",
        "artworkDiscogsSingleEpsComboBox",
        "EPs in the single search",
        "After the singles and 78s",
        "Choose where EPs rank among the artwork results for a single.",
    ),
    _ref(
        "artwork_discogs_single_offer_reissues",
        "artwork",
        "artworkDiscogsSingleReissuesCheckBox",
        "Reissues in the single search",
        "Off",
        "Choose whether reissues are offered for a single with a known original year.",
    ),
    _ref(
        "artwork_discogs_single_offer_undated",
        "artwork",
        "artworkDiscogsSingleUndatedCheckBox",
        "Undated releases in the single search",
        "On",
        "An undated release is offered only when no dated one is found, ranked last; off: never.",
    ),
    _ref(
        "artwork_discogs_single_year_window",
        "artwork",
        "artworkDiscogsSingleYearWindowSpinBox",
        "Years after the original year",
        "2 years",
        "Set how long after the original year a pressing qualifies for a cover search.",
    ),
    _ref(
        "artwork_discogs_single_countries",
        "artwork",
        "artworkDiscogsSingleCountriesEdit",
        "Preferred pressing countries",
        "US, UK",
        "Order pressing countries after the release's own country.",
    ),
    _ref(
        "full_auto_store_graphic_cover",
        "artwork",
        "fullAutoStoreGraphicCoverComboBox",
        "Store graphics of pre-1970 singles",
        "Keep the current cover",
        "Choose how Full Auto uses a store graphic for a single, EP or pre-1970 release.",
    ),
    _ref(
        "full_auto_store_graphic_album_change",
        "artwork",
        "fullAutoStoreGraphicAlbumChangeComboBox",
        "Old cover after an album change",
        "Flag it as the previous album's cover",
        "Choose whether a track is flagged when an album change keeps its previous cover.",
    ),
    _ref(
        "artwork_edition_ranking",
        "artwork",
        "artworkEditionRankingCheckBox",
        "Cover editions",
        "On",
        "Rank artwork from the chosen edition before other editions of the same release.",
    ),
    _ref(
        "artwork_original_country_front",
        "artwork",
        "artworkOriginalCountryFrontComboBox",
        "Cover country",
        "The original country's front",
        "Choose whether to prefer front covers from the album's original country.",
    ),
    _ref(
        "reviewed_cover_replace_on",
        "artwork",
        "reviewedCoverReplaceOnComboBox",
        "Replace a kept row's cover",
        "Only when wrong or missing",
        "Choose when a reviewed image can replace the cover on a kept track.",
    ),
    # Representative covers (ui/representative_cover_settings.py).
    _ref(
        "representative_cover_kinds",
        "artwork",
        "representativeCoverKindsList",
        "Representative covers: kinds",
        "The act's album, a photo of the act, an image of the words",
        "Choose which kinds of substitute cover images to look for and in what order.",
    ),
    _ref(
        "artwork_show_posters_enabled",
        "artwork",
        "artworkShowPostersCheckBox",
        "Look for show posters",
        "Off",
        "Offer a licensed poster from Wikimedia Commons for the exact act, date and venue.",
    ),
    _ref(
        "representative_cover_generated",
        "artwork",
        "representativeCoverGeneratedCheckBox",
        "Representative covers: generated text cover",
        "On",
        "Offer a locally generated text cover at the end of the search results.",
    ),
    _ref(
        "representative_generated_cover_text",
        "artwork",
        "representativeGeneratedCoverTextComboBox",
        "Representative covers: generated cover text",
        "The album and the artist",
        "Choose which album, title and artist text appears on a generated cover.",
    ),
    _ref(
        "representative_cover_license",
        "artwork",
        "representativeCoverLicenseComboBox",
        "Representative covers: Wikimedia licences",
        "Every free licence",
        "Choose the Wikimedia Commons licences a representative image may use.",
    ),
    _ref(
        "full_auto_representative_covers",
        "artwork",
        "fullAutoRepresentativeCoversComboBox",
        "Representative covers in Full Auto",
        "Only a reviewer's pin",
        "Choose when Full Auto may embed a representative image.",
    ),
    _ref(
        "representative_cover_tie_in",
        "artwork",
        "representativeCoverTieInComboBox",
        "Representative covers: film or TV tie-ins",
        "After the act's other images",
        "Choose where film and TV artwork ranks when looking for a representative cover.",
    ),
    # Representative-cover keywords and same-name acts.
    _ref(
        "representative_cover_keyword_overrides",
        "artwork",
        "representativeCoverKeywordOverridesEdit",
        "Representative covers: keywords",
        "None",
        "Give the image search your own keywords for specific sources.",
    ),
    _ref(
        "representative_cover_same_name_acts",
        "artwork",
        "representativeCoverSameNameActsComboBox",
        "Representative covers: same-name acts",
        "Disambiguate",
        "Choose how an image search distinguishes different acts with the same name.",
    ),
    # The Albums view (Library's Tracks | Albums switch; ui/albums_settings.py).
    _ref(
        "albums_small_cover_min_pixels",
        "artwork",
        "albumsSmallCoverMinPixelsSpinBox",
        "Albums view: small cover",
        "300 px",
        "Set the minimum short-side size for an album cover to pass the Small cover check.",
    ),
    _ref(
        "albums_live_show_detection",
        "artwork",
        "albumsLiveShowDetectionComboBox",
        "Albums view: live shows",
        "Genre Live Performance",
        "Choose how Albums recognizes live shows when checking poster shape.",
    ),
    _ref(
        "mixed_covers_main_cover",
        "artwork",
        "mixedCoversMainCoverComboBox",
        "Mixed covers: main cover",
        "The picture most tracks carry",
        "Choose which existing image counts as the main cover on a mixed-cover album.",
    ),
    _ref(
        "mixed_covers_compilations",
        "artwork",
        "mixedCoversCompilationsComboBox",
        "Mixed covers: compilation albums",
        "Leave them alone",
        "Choose whether Mixed covers includes compilation albums.",
    ),
    _ref(
        "mixed_covers_ties",
        "artwork",
        "mixedCoversTiesComboBox",
        "Mixed covers: ties",
        "Let me pick in the pre-review",
        "When two covers tie, choose whether to show both for review or skip the album.",
    ),
    _ref(
        "artwork_max_parallel_sources",
        "artwork",
        "artworkParallelSourcesSpinBox",
        "Parallel source limit",
        "6",
        "Independent artwork sources searched at once (1-8).",
    ),
    _ref(
        "fanarttv_enabled",
        "artwork",
        "fanarttvArtworkEnabledCheckBox",
        "Fanart.tv",
        "Off",
        "Exact MusicBrainz album-group covers (needs an API key).",
    ),
    _ref(
        "fanarttv_credential_ref",
        "artwork",
        "fanarttvArtworkCredentialRefEdit",
        "Fanart.tv",
        "None",
        "Keyring reference for the Fanart.tv API key.",
    ),
    _ref(
        "theaudiodb_enabled",
        "artwork",
        "theaudiodbArtworkEnabledCheckBox",
        "TheAudioDB",
        "Off",
        "Exact artist and album lookup (needs an API key).",
    ),
    _ref(
        "theaudiodb_credential_ref",
        "artwork",
        "theaudiodbArtworkCredentialRefEdit",
        "TheAudioDB",
        "None",
        "Keyring reference for the TheAudioDB API key.",
    ),
    _ref(
        "lastfm_enabled",
        "artwork",
        "lastfmArtworkEnabledCheckBox",
        "Last.fm",
        "Off",
        "Off by default. Requires your own API key and an active Last.fm Pro account.",
    ),
    _ref(
        "lastfm_credential_ref",
        "artwork",
        "lastfmArtworkCredentialRefEdit",
        "Last.fm",
        "None",
        "Your own API key and an active Last.fm Pro account, for personal use only.",
    ),
    _ref(
        "brave_image_search_enabled",
        "artwork",
        "braveArtworkEnabledCheckBox",
        "Brave Image Search",
        "Off",
        "Strict SafeSearch fallback, only when every other source is empty; manual Review.",
    ),
    _ref(
        "brave_search_credential_ref",
        "artwork",
        "braveArtworkCredentialRefEdit",
        "Brave Image Search",
        "None",
        "Keyring reference for the Brave Search API key.",
    ),
    _ref(
        "allow_web_artwork_in_full_auto",
        "artwork",
        "allowWebArtworkInFullAutoCheckBox",
        "Web fallback policy",
        "Off",
        "Allow Full Auto to use a web-search cover you reviewed and chose.",
    ),
    _ref(
        "artwork_max_dimension",
        "artwork",
        "artworkMaxDimensionSpinBox",
        "Maximum dimension (px)",
        "3,000",
        "Larger covers are scaled proportionally before embedding (300-10,000).",
    ),
    _ref(
        "embed_artwork",
        "artwork",
        "embedArtworkCheckBox",
        "Embedding",
        "Off",
        "Allow approved artwork to be embedded in audio files.",
    ),
    _ref(
        "artwork_selection",
        "artwork",
        "artworkSelectionComboBox",
        pages.COVER_SELECTION.text,
        pages.COVER_RANKED.text,
        pages.COVER_SELECTION_HELP(),
    ),
    _ref(
        "artwork_replacement",
        "artwork",
        "artworkReplacementComboBox",
        pages.COVER_REPLACEMENT.text,
        pages.COVER_MATCH.text,
        pages.COVER_REPLACEMENT_HELP(),
    ),
    _ref(
        "artwork_scope",
        "artwork",
        "artworkScopeComboBox",
        pages.COVER_SCOPE.text,
        pages.COVER_ASK.text,
        pages.COVER_SUMMARY(),
    ),
    _ref(
        "confirm_artwork_replacement",
        "artwork",
        "confirmArtworkReplacementCheckBox",
        "Replacement prompt",
        "Off",
        "Extra desktop confirmation before replacing a cover.",
    ),
    # Integrations
    _ref(
        "media_server_jellyfin",
        "integrations",
        "jellyfinMediaServerSettings",
        "Jellyfin",
        "Off",
        "Updates Jellyfin from the mapped paths after a committed file change.",
    ),
    _ref(
        "media_server_emby",
        "integrations",
        "embyMediaServerSettings",
        "Emby",
        "Off",
        "Updates Emby from the mapped paths after a committed file change.",
    ),
    _ref(
        "media_server_navidrome",
        "integrations",
        "navidromeMediaServerSettings",
        "Navidrome",
        "Off",
        "Requests a scoped incremental Navidrome scan after a committed file change.",
    ),
    _ref(
        "media_server_lidarr",
        "integrations",
        "lidarrMediaServerSettings",
        "Lidarr",
        "Off",
        "Checks whether Lidarr can retag music in mapped folders.",
    ),
    # 0.8.63: JRiver Media Center (phase 1, "Keep up with moves").
    _ref(
        "media_server_jriver",
        "integrations",
        "jriverMediaServerSettings",
        "JRiver Media Center",
        "Off",
        "Keeps JRiver's entries, ratings and plays with files BeatNeat moves or rewrites.",
    ),
    _ref(
        "jriver_update_mode",
        "integrations",
        "jriverUpdateModeComboBox",
        "JRiver: Update mode",
        "On request",
        "Whether JRiver's changes go with each Apply or wait until you send them.",
    ),
    _ref(
        "jriver_moved_files",
        "integrations",
        "jriverMovedFilesComboBox",
        "JRiver: Moved and renamed files",
        "Point the entry at the new file",
        "What JRiver's entry of a moved or renamed file gets.",
    ),
    # 0.8.64: JRiver phase 2 (removed duplicate copies, your own fields).
    _ref(
        "jriver_history_to_carry",
        "integrations",
        "jriverHistoryToCarryComboBox",
        "JRiver: History to carry",
        "Rating, plays and last played",
        "Also carries the JRiver fields you made, besides ratings and plays.",
    ),
    _ref(
        "jriver_own_fields",
        "integrations",
        "jriverOwnFieldsLineEdit",
        "JRiver: My own fields",
        "None",
        "The fields you made in JRiver that a carry may give, checked against JRiver's list.",
    ),
    _ref(
        "jriver_old_entries",
        "integrations",
        "jriverOldEntriesComboBox",
        "JRiver: Old entries of removed copies",
        "Keep it",
        "Tidies JRiver's library after duplicate removals; no file is touched.",
    ),
    _ref(
        "media_server_history_copy",
        "integrations",
        "mediaServerHistoryCopyComboBox",
        "Keep a copy of ratings and plays",
        "Daily at 03:00",
        "A read-only copy of JRiver's and Kodi's ratings and plays for your mapped folders.",
    ),
    _ref(
        "media_server_request_pace",
        "integrations",
        "mediaServerRequestPaceComboBox",
        "Request pace",
        "20 per second",
        "How fast BeatNeat sends requests to JRiver and Kodi.",
    ),
    _ref(
        "media_server_trusted_certificates",
        "integrations",
        "mediaServerTrustedCertificates",
        "Trusted certificate",
        "None",
        "The one self-signed certificate you trusted for a media server's HTTPS address.",
    ),
    # 0.8.63: Kodi (phase 1, "Keep up with moves").
    _ref(
        "media_server_kodi",
        "integrations",
        "kodiMediaServerDevices",
        "Kodi",
        "No device",
        "Keeps Kodi's ratings, plays and playlists with files BeatNeat moves or rewrites.",
    ),
    _ref(
        "kodi_update_mode",
        "integrations",
        "kodiUpdateModeComboBox",
        "Kodi: Update mode",
        "On request",
        "Whether Kodi's changes go with each Apply or wait until you send them.",
    ),
    _ref(
        "kodi_scan_old_folders",
        "integrations",
        "kodiScanOldFoldersComboBox",
        "Kodi: Scan the folders moved files left",
        "On",
        "Kodi also scans a moved file's old folder, so the old song goes at once.",
    ),
    _ref(
        "kodi_carry_history",
        "integrations",
        "kodiCarryHistoryComboBox",
        "Kodi: Ratings and plays after a rename",
        "Carry them to the new song",
        "Gives a moved file's new Kodi song its rating, plays and last played back.",
    ),
    _ref(
        "kodi_rating_field",
        "integrations",
        "kodiRatingFieldComboBox",
        "Kodi: Write ratings to",
        "User rating",
        "Which of Kodi's two ratings BeatNeat reads and writes.",
    ),
    _ref(
        "kodi_clean",
        "integrations",
        "kodiCleanComboBox",
        "Kodi: Clean the library",
        "On request",
        "Whether Kodi's Clean may run from Tools, after a preview of the songs it removes.",
    ),
    _ref(
        "kodi_refresh_covers",
        "integrations",
        "kodiRefreshCoversComboBox",
        "Kodi: Refresh cached covers",
        "On",
        "Refresh cached covers for replacements. Kodi needs a folder scan for a new picture.",
    ),
    _ref(
        "plex_enabled",
        "integrations",
        "plexEnabledCheckBox",
        "Plex integration",
        "Off",
        "Enables comparison and selective synchronization with Plex.",
    ),
    _ref(
        "plex_music_nfo_enabled",
        "integrations",
        "plexMusicNfoEnabledCheckBox",
        "Plex music sidecars",
        "Off",
        "Offers a reviewed write of local artist and album NFO files.",
    ),
    _ref(
        "plex_server_url",
        "integrations",
        "plexServerUrlEdit",
        "Server URL",
        "http://localhost:32400",
        "Plex Media Server address (HTTP only for private hosts).",
    ),
    _ref(
        "plex_credential_ref",
        "integrations",
        "plexCredentialRefEdit",
        "Plex token",
        "None",
        "Keyring reference for the Plex token (keyring:beatneat/plex).",
    ),
    _ref(
        "plex_library_key",
        "integrations",
        "plexLibraryComboBox",
        "Music library",
        "None",
        "Music library discovered by Test & Discover.",
    ),
    _ref(
        "plex_windows_root",
        "integrations",
        "plexWindowsRootEdit",
        "Windows music root",
        "None",
        "Choose the Windows folder that maps to the library folder Plex sees.",
    ),
    _ref(
        "plex_server_root",
        "integrations",
        "plexServerRootEdit",
        "Plex server root",
        "None",
        "Plex-host side of the path mapping.",
    ),
    _ref(
        "plex_sync_mode",
        "integrations",
        "plexSyncModeComboBox",
        "Update mode",
        "Manual",
        "Manual preview and confirm, or automatic after every committed Apply.",
    ),
    _ref(
        "plex_refresh_metadata",
        "integrations",
        "plexRefreshMetadataCheckBox",
        "Reconciliation",
        "On",
        "Choose whether sync edits Plex fields and artwork directly or uses a folder scan.",
    ),
    _ref(
        "plex_empty_field_policy",
        "integrations",
        "plexEmptyFieldPolicyComboBox",
        "When media is blank",
        "Preserve Plex value",
        "Preserve, flag for review, or clear only Album/Date when the file field is blank.",
    ),
    _ref(
        "plex_playlist_carry",
        "integrations",
        "plexPlaylistCarryCheckBox",
        "Playlists",
        "On",
        "A renamed, replaced or removed file's static playlist entries go to its successor.",
    ),
    _ref(
        "plex_playlist_refresh_existing",
        "integrations",
        "plexPlaylistRefreshExistingCheckBox",
        "Let a recipe refresh a playlist you made in Plex",
        "Off",
        "Allows a confirmed recipe to refresh a playlist made in Plex.",
    ),
    _ref(
        "plex_playlist_repeat_write_enabled",
        "integrations",
        "plexPlaylistRepeatWriteEnabledCheckBox",
        "Allow removing repeats from Plex playlists",
        "Off",
        "Allows a supervised scratch check and confirmed removal of repeated playlist entries.",
    ),
    _ref(
        "plex_playlist_repeat_keep",
        "integrations",
        "plexPlaylistRepeatKeepComboBox",
        "Which occurrence to keep",
        "First",
        "Keep the first or last occurrence of each repeated track in a Plex playlist.",
    ),
    _ref(
        "plex_rename_user_data_carry",
        "integrations",
        "plexRenameUserDataCarryComboBox",
        "Ratings and plays",
        "Carry them to the renamed file",
        "A renamed file's Plex stars, plays, collections and labels go to its new Plex item.",
    ),
    # 0.8.37 (part LA; ui/v0837la_settings.py).
    _ref(
        "plex_rescan_former_folders",
        "integrations",
        "plexRescanFormerFoldersCheckBox",
        "Scan the folders moved files left",
        "On",
        "After files move, ask Plex to scan the folders they left as well.",
    ),
    _ref(
        "plex_read_retry_attempts",
        "integrations",
        "plexReadRetryAttemptsSpinBox",
        "Busy-server attempts",
        "4",
        "Set how many attempts an unanswered Plex read can make.",
    ),
    _ref(
        "plex_read_retry_seconds",
        "integrations",
        "plexReadRetrySecondsSpinBox",
        "Busy-server retry window",
        "120 s",
        "Set how long one operation may retry unanswered Plex reads.",
    ),
    _ref(
        "artist_unify_plex_sync_all_fields",
        "integrations",
        "artistUnifyPlexAllFieldsCheckBox",
        "Artist-name unification",
        "On",
        "Sync all supported Plex fields after unifying artist names, or just artist fields.",
    ),
    _ref(
        "plex_nightly_followup",
        "integrations",
        "plexNightlyFollowupCheckBox",
        "Overnight Plex check",
        "On",
        "Check what Plex added and retry unfinished automatic updates overnight.",
    ),
    _ref(
        "plex_scan_progress_wait_seconds",
        "integrations",
        "plexScanProgressWaitSpinBox",
        "Wait while Plex indexes",
        "120 s",
        "Set how recently Plex must index a batch file to extend the wait.",
    ),
    _ref(
        "plex_scan_wait_max_seconds",
        "integrations",
        "plexScanWaitMaxSpinBox",
        "Longest indexing wait",
        "1800 s",
        "Set the maximum total wait while Plex keeps indexing a batch.",
    ),
    _ref(
        "plex_scan_end_on_activity",
        "integrations",
        "plexScanEndOnActivityCheckBox",
        "End the wait when Plex has scanned",
        "On",
        "End the wait when Plex shows that the library scan has stopped.",
    ),
    _ref(
        "plex_scan_parent_min_siblings",
        "integrations",
        "plexScanParentMinSiblingsSpinBox",
        "Scan a shared parent folder",
        "3 sibling folders",
        "Set how many changed sibling folders can trigger one parent-folder scan.",
    ),
    _ref(
        "plex_scan_parent_max_subfolders",
        "integrations",
        "plexScanParentMaxSubfoldersSpinBox",
        "Parent folder scan: subfolders",
        "40 subfolders at most",
        "Only a parent with at most this many subfolders is scanned instead of its changed "
        "folders.",
    ),
    _ref(
        "plex_second_poster_recheck",
        "integrations",
        "plexSecondPosterRecheckCheckBox",
        "Check posters twice",
        "On",
        "Check changed Plex posters a second time after the first delayed check.",
    ),
    _ref(
        "plex_merge_sync_album_splits",
        "integrations",
        "plexMergeSyncAlbumSplitsCheckBox",
        "Album containers a sync split",
        "On",
        "Merge the parts of an album that a Plex sync, or Plex itself, split.",
    ),
    # The built-in Plex check.
    _ref(
        "plex_check_leading_album_article",
        "integrations",
        "plexCheckLeadingAlbumArticleCheckBox",
        "Plex check: leading album article",
        "On",
        "Accept a leading article as the only title difference for an agent-matched album.",
    ),
    _ref(
        "plex_check_artwork",
        "integrations",
        "plexCheckArtworkCheckBox",
        "Plex check: covers",
        "On",
        "Choose whether the Plex check compares embedded covers with Plex posters.",
    ),
    _ref(
        "plex_check_follow_renames",
        "integrations",
        "plexCheckFollowRenamesCheckBox",
        "Plex check: renamed files",
        "On",
        "Follow the Library's rename history when a Plex check receives an old file path.",
    ),
    _ref(
        "plex_check_va_originals_correct",
        "integrations",
        "plexCheckVaOriginalsCheckBox",
        "Plex check: Various Artists originals",
        "On",
        "Accept Plex filing a proven Various Artists original under Various Artists.",
    ),
    _ref(
        "plex_check_misfile_similarity",
        "integrations",
        "plexCheckMisfileSimilaritySpinBox",
        "Plex check: same act",
        "60 %",
        "Set how closely a Plex artist name must match the name in the file tags.",
    ),
    _ref(
        "plex_check_album_siblings",
        "integrations",
        "plexCheckAlbumSiblingsCheckBox",
        "Plex check: album splits",
        "Off",
        "Check other Plex tracks in the same folder for album splits.",
    ),
    # Plex regrouping after tag writes.
    _ref(
        "plex_regroup_after_write",
        "integrations",
        "plexRegroupAfterWriteComboBox",
        "Plex regroup after writes",
        "Regroup",
        "Choose how to handle Plex album containers that still disagree after a write.",
    ),
    _ref(
        "plex_regroup_missing_album",
        "integrations",
        "plexRegroupMissingAlbumComboBox",
        "Plex regroup: absent album",
        "Targeted scan and refresh",
        "Choose whether to refresh a folder when Plex has yet to create the tagged album.",
    ),
    _ref(
        "stale_frames_rewrite_consolidate",
        "integrations",
        "staleFramesRewriteConsolidateComboBox",
        "Stale-frames rewrite: remaining splits",
        "Consolidate after the check",
        "Choose whether to reunite same-folder Plex albums after rewriting stale tags.",
    ),
    _ref(
        "plex_regroup_scope",
        "integrations",
        "plexRegroupScopeComboBox",
        "Plex regroup scope",
        "Same folder only",
        "Choose whether Plex album containers can merge across different folders.",
    ),
    _ref(
        "plex_regroup_ignored_tags",
        "integrations",
        "plexRegroupIgnoredTagsComboBox",
        "Plex regroup: tags Plex ignored",
        "Move each track to its tags' album",
        "Choose how to handle tracks Plex filed under an album that disagrees with their tags.",
    ),
    _ref(
        "plex_post_scan_sweep",
        "integrations",
        "plexPostScanSweepComboBox",
        "Plex post-scan sweep",
        "Check and repair automatically",
        "After Plex scans, choose whether to report or repair tracks filed in the wrong place.",
    ),
    # Regroup verification, cross-folder consolidation and agent matches (ui/v0797b_settings.py).
    _ref(
        "plex_regroup_verify_attempts",
        "integrations",
        "plexRegroupVerifyAttemptsSpinBox",
        "Plex regroup: verification checks",
        "4",
        "Set how many times the app checks that Plex has regrouped the album.",
    ),
    _ref(
        "plex_regroup_verify_delay_seconds",
        "integrations",
        "plexRegroupVerifyDelaySecondsSpinBox",
        "Plex regroup: wait between checks",
        "30 s",
        "The wait between a regroup's verification checks, after Plex's library activity ended.",
    ),
    _ref(
        "plex_album_consolidation_mixed_groups",
        "integrations",
        "plexAlbumConsolidationMixedGroupsComboBox",
        "Duplicate albums across folders",
        "Merge each folder's containers",
        "Choose how to combine split Plex album containers when their files span folders.",
    ),
    # 0.8.x (unreleased; part Y9): albums Plex split after a batched write (ui/v08xy_settings.py).
    _ref(
        "plex_merge_split_albums_after_writes",
        "integrations",
        "plexMergeSplitAlbumsComboBox",
        "Albums Plex split after writes",
        "Merge them automatically",
        "Merge a same-folder album that Plex split after a batched write.",
    ),
    _ref(
        "plex_agent_mismatch_detection",
        "integrations",
        "plexAgentMismatchDetectionComboBox",
        "Plex agent matches of same-named acts",
        "Compare MusicBrainz ids",
        "Compare a Plex artist match with the MusicBrainz artist IDs in its files.",
    ),
    _ref(
        "plex_agent_mismatch_fix",
        "integrations",
        "plexAgentMismatchFixComboBox",
        "Plex agent mismatch: fix",
        "Match the right entry, else unmatch",
        "Choose how to repair a confirmed mismatch between Plex and the files' artist ID.",
    ),
    _ref(
        "plex_agent_mismatch_min_files",
        "integrations",
        "plexAgentMismatchMinFilesSpinBox",
        "Plex agent mismatch: files that agree",
        "2",
        "Set how many files must agree on a different artist ID before reporting a mismatch.",
    ),
    # Agent-match choices, Plex database backups and Plex health (ui/v0798b_settings.py).
    _ref(
        "plex_agent_match_reviewer_override",
        "integrations",
        "plexAgentMatchReviewerOverrideComboBox",
        "Plex agent match: reviewer's choice",
        "Override with the confirmation",
        "Choose whether to offer a reviewer's Plex match choice without a detected mismatch.",
    ),
    _ref(
        "plex_agent_match_identity_check",
        "integrations",
        "plexAgentMatchIdentityCheckComboBox",
        "Plex agent match: identity check",
        "Weigh names, descriptions and years",
        "Use the files' artist evidence to check a Plex match before accepting it.",
    ),
    _ref(
        "plex_agent_match_file_ids",
        "integrations",
        "plexAgentMatchFileIdsComboBox",
        "Plex agent match: files' MusicBrainz ids",
        "List and offer the rewrite",
        "Choose whether to list or offer to repair file IDs that conflict with a Plex match.",
    ),
    _ref(
        "plex_database_folder",
        "integrations",
        "plexDatabaseFolderLineEdit",
        "Plex database folder",
        "Not set",
        "Choose the Plex database folder to check for scheduled backups.",
    ),
    _ref(
        "plex_database_backup_check",
        "integrations",
        "plexDatabaseBackupCheckComboBox",
        "Plex database backups",
        "When the folder is reachable",
        "Report failed, stale or missing Plex database backups.",
    ),
    _ref(
        "plex_database_backup_max_age_days",
        "integrations",
        "plexDatabaseBackupMaxAgeDaysSpinBox",
        "Plex database backups: maximum age",
        "7",
        "How old Plex's newest good database backup may be before it is reported stale.",
    ),
    _ref(
        "plex_outage_alert_minutes",
        "integrations",
        "plexOutageAlertMinutesSpinBox",
        "Plex outage alert",
        "30",
        "Choose how long Plex can be unreachable before the app reports an outage.",
    ),
    _ref(
        "plex_health_check_minutes",
        "integrations",
        "plexHealthCheckMinutesSpinBox",
        "Plex health check",
        "5",
        "Choose how often to check whether Plex and its database folder are reachable.",
    ),
    # Same-name acts and joint credits' ids (ui/v0799_settings.py).
    _ref(
        "plex_agent_match_same_name_acts",
        "integrations",
        "plexAgentMatchSameNameActsComboBox",
        "Plex agent match: same-name acts",
        "Keep same-name acts apart",
        "Keep files with evidence of a different, same-named artist out of Plex ID repairs.",
    ),
    _ref(
        "plex_agent_match_catalog_titles",
        "integrations",
        "plexAgentMatchCatalogTitlesComboBox",
        "Plex agent match: catalog titles",
        "Compare catalog titles",
        "Use recording and album titles to help tell same-named Plex artists apart.",
    ),
    _ref(
        "plex_check_joint_credit_ids",
        "integrations",
        "plexCheckJointCreditIdsComboBox",
        "Plex check: joint credits' ids",
        "Diagnose and offer the id rewrite",
        "Find joint credits whose MusicBrainz IDs name only one of the artists.",
    ),
    _ref(
        "joint_credit_ids_lookups",
        "integrations",
        "jointCreditIdsLookupsComboBox",
        "Joint credits: members' ids",
        "Cached, then a lookup",
        "Choose how a shared credit finds the individual artists' MusicBrainz IDs.",
    ),
    # Credited names and the same-name split (ui/v0800_settings.py).
    _ref(
        "plex_check_credited_names",
        "integrations",
        "plexCheckCreditedNamesComboBox",
        "Plex check: credited names",
        "Accept the credited name",
        "Accept a credited album artist name that looks like a joint credit.",
    ),
    _ref(
        "plex_agent_match_split_offer",
        "integrations",
        "plexAgentMatchSplitOfferComboBox",
        "Plex agent match: same-name split",
        "Offer the split",
        "Offer missing MusicBrainz IDs for files that belong to the main artist in a split.",
    ),
    # Plex posters, the regroup's shared containers, backups from Plex's logs, joint credits
    # (ui/v0801_settings.py).
    _ref(
        "plex_check_unfetchable_poster",
        "integrations",
        "plexCheckUnfetchablePosterComboBox",
        "Plex check: unfetchable posters",
        "Missing poster",
        "Choose whether an unavailable Plex poster should be replaced by the embedded cover.",
    ),
    _ref(
        "plex_check_poster_size",
        "integrations",
        "plexCheckPosterSizeComboBox",
        "Plex check: poster size",
        "Smaller is different",
        "Choose whether a much smaller Plex poster should be refreshed from the embedded cover.",
    ),
    _ref(
        "plex_poster_upload_max_pixels",
        "integrations",
        "plexPosterUploadMaxPixelsSpinBox",
        "Plex poster copy: longest side",
        "3000",
        "Limit the dimensions of the smaller cover copy uploaded to Plex.",
    ),
    _ref(
        "plex_poster_upload_jpeg_quality",
        "integrations",
        "plexPosterUploadJpegQualitySpinBox",
        "Plex poster copy: JPEG quality",
        "90",
        "Set the JPEG quality when a cover needs a smaller copy for Plex.",
    ),
    _ref(
        "plex_poster_audit_workers",
        "integrations",
        "plexPosterAuditWorkersSpinBox",
        "Plex poster audit: fetches at once",
        "4",
        "Choose how many album posters to fetch at once during a Plex audit.",
    ),
    _ref(
        "plex_poster_misidentified_check",
        "integrations",
        "plexPosterMisidentifiedCheckComboBox",
        "Plex poster audit: misidentified albums",
        "Folder and placeholder tags",
        "Flag albums without art for research when the artist tags look wrong or incomplete.",
    ),
    _ref(
        "library_container_folders",
        "integrations",
        "libraryContainerFoldersLineEdit",
        "Library container folders",
        "Music, My Music, Unsorted, Downloads, Backups",
        "Folder names that hold part of a library and never name an artist or an album.",
    ),
    _ref(
        "plex_poster_repair_cover_choice",
        "integrations",
        "plexPosterRepairCoverChoiceComboBox",
        "Plex poster repair: cover choice",
        "Strict majority",
        "Choose whether Plex poster repair uses a majority cover or the most common cover.",
    ),
    _ref(
        "plex_regroup_shared_containers",
        "integrations",
        "plexRegroupSharedContainersComboBox",
        "Plex regroup: shared containers",
        "Move the album's tracks",
        "Choose whether Plex regrouping can move an album out of a shared container.",
    ),
    _ref(
        "plex_database_backup_fallback",
        "integrations",
        "plexDatabaseBackupFallbackComboBox",
        "Plex database backups: from Plex's logs",
        "From Plex's logs",
        "Use redacted Plex task logs when the database backup folder cannot be checked.",
    ),
    _ref(
        "plex_database_backup_log_hours",
        "integrations",
        "plexDatabaseBackupLogHoursSpinBox",
        "Plex database backups: log reads",
        "12",
        "How many hours the backup answer read from Plex's log download is reused.",
    ),
    _ref(
        "joint_credit_non_act_tails",
        "integrations",
        "jointCreditNonActTailsComboBox",
        "Joint credits: non-act tails",
        "Not acts",
        "Choose whether a credit such as “and His Orchestra” counts as another artist.",
    ),
    _ref(
        "joint_credit_single_artist_check",
        "integrations",
        "jointCreditSingleArtistCheckComboBox",
        "Joint credits: single-artist check",
        "Search MusicBrainz artists",
        "Check MusicBrainz for a single artist before treating a name as a joint credit.",
    ),
    _ref(
        "plex_check_resync_batch_size",
        "integrations",
        "plexCheckResyncBatchSizeSpinBox",
        "Plex re-sync batch",
        "256 files",
        "Files per batch of the Plex check's re-sync (whole folders; plex.sync per batch).",
    ),
    _ref(
        "plex_check_resync_pause_seconds",
        "integrations",
        "plexCheckResyncPauseSecondsSpinBox",
        "Plex re-sync pause",
        "30 s",
        "The pause between two re-sync batches.",
    ),
    _ref(
        "plex_check_resync_max_paths",
        "integrations",
        "plexCheckResyncMaxPathsSpinBox",
        "Plex re-sync at most",
        "5,000 files",
        "The most files one re-sync preview selects.",
    ),
    _ref(
        "plex_check_resync_not_in_plex",
        "integrations",
        "plexCheckResyncNotInPlexCheckBox",
        "Plex re-sync: missing files",
        "On",
        "A re-sync takes files Plex does not list by default (their folders are scanned first).",
    ),
    _ref(
        "plex_check_resync_verify",
        "integrations",
        "plexCheckResyncVerifyCheckBox",
        "Plex re-sync: check again",
        "On",
        "After the re-sync the files are checked again and the ones still not synchronized listed.",
    ),
    _ref(
        "plex_various_artists_tag_authority",
        "integrations",
        "plexVariousArtistsTagAuthorityComboBox",
        "Plex check: Various Artists albums",
        "Keep them under Various Artists",
        "Choose whether Plex files compilations under Various Artists or each track artist.",
    ),
    _ref(
        "plex_various_artists_split_repair_scope",
        "integrations",
        "plexVariousArtistsSplitRepairScopeComboBox",
        "Plex check: Various Artists tags filed",
        "Decided Various Artists tags only",
        "Choose which tagged tracks can be grouped under Various Artists in Plex.",
    ),
    _ref(
        "plex_various_artists_convention_albums",
        "integrations",
        "plexVariousArtistsConventionAlbumsEdit",
        "Plex check: convention albums",
        "Comedy, Test Tones",
        "Album titles filed under Various Artists by convention, decided whoever wrote their tags.",
    ),
    _ref(
        "plex_artist_repair_lock_titles",
        "integrations",
        "plexArtistRepairLockTitlesCheckBox",
        "Plex artist repair",
        "On",
        "Lock repaired artist titles and sort titles against later Plex refreshes.",
    ),
    _ref(
        "plex_artist_repair_unmatch_contradicting",
        "integrations",
        "plexArtistRepairUnmatchCheckBox",
        "Wrong agent matches",
        "On",
        "Remove a conflicting agent match when a Plex item is renamed for another act.",
    ),
    _ref(
        "plex_artist_repair_refile_tracks",
        "integrations",
        "plexArtistRepairRefileCheckBox",
        "Other acts' tracks",
        "On",
        "Choose whether to refile misfiled Plex tracks using their album tags.",
    ),
    _ref(
        "plex_artist_repair_joint_credits",
        "integrations",
        "plexArtistRepairJointCreditsCombo",
        "Joint credits",
        "Leave",
        "Choose whether a joint credit can stay under an artist it names.",
    ),
    _ref(
        "plex_artist_merge_require_canonical_tags",
        "integrations",
        "plexArtistMergeCanonicalTagsCheckBox",
        "Plex artist merge",
        "On",
        "Require canonical album-artist tags before merging duplicate Plex artist items.",
    ),
    _ref(
        "plex_artist_merge_agent_match_canonical",
        "integrations",
        "plexArtistMergeAgentMatchCanonicalCheckBox",
        "Merge spelling",
        "On",
        "Prefer the spelling from the only agent-matched page when merging artists in Plex.",
    ),
    _ref(
        "plex_artist_merge_multi_match_spelling",
        "integrations",
        "plexArtistMergeMultiMatchSpellingCombo",
        "Merge spelling, several matches",
        "MusicBrainz spelling (default)",
        "Choose which spelling to use when merging artist pages with different Plex matches.",
    ),
    _ref(
        "plex_various_artists_after_sync",
        "integrations",
        "plexVariousArtistsAfterSyncCheckBox",
        "Various Artists items",
        "On",
        "Bring new Various Artists entries together after a Plex sync.",
    ),
    _ref(
        "automation_token_file_enabled",
        "integrations",
        "automationTokenFileEnabledCheckBox",
        "API token file",
        "On",
        "Publish the API access token in a file readable only by your account.",
    ),
    _ref(
        "automation_token_file",
        "integrations",
        "automationTokenFileEdit",
        "Token file location",
        "automation-api-token.txt in the selected application folder",
        "Where the API token is published. A machine path: not in settings profiles.",
    ),
    _ref(
        "automation_playback_token_enabled",
        "integrations",
        "automationPlaybackTokenCheckBox",
        "Playback token",
        "On",
        "Offer a separate API token limited to playback, Plex track links and status.",
    ),
    _ref(
        "automation_playback_token_file",
        "integrations",
        "automationPlaybackTokenFileEdit",
        "Playback token location",
        "automation-api-playback-token.txt in the selected application folder",
        "Where the playback token is published. A machine path: not in settings profiles.",
    ),
    _ref(
        "automation_client_retry_seconds",
        "integrations",
        "automationClientRetrySecondsSpinBox",
        "Bridge retry window",
        "45 s",
        "Set how long the playback bridge retries while the background server is unreachable.",
    ),
    _ref(
        "browser_review_mode",
        "integrations",
        "browserReviewModeComboBox",
        "Review in a browser",
        "Off",
        "Let a browser on this computer read Review, or also make Review decisions.",
    ),
    _ref(
        "browser_review_port",
        "integrations",
        "browserReviewPortSpinBox",
        "Review in a browser port",
        "8767",
        "The local port Review in a browser listens on.",
    ),
    _ref(
        "browser_review_session_hours",
        "integrations",
        "browserReviewSessionHoursSpinBox",
        "Browser session length",
        "12 h",
        "How long a browser stays signed in to Review.",
    ),
    _ref(
        "browser_review_idle_minutes",
        "integrations",
        "browserReviewIdleMinutesSpinBox",
        "Browser idle limit",
        "120 min",
        "How long a browser left without use stays signed in.",
    ),
    _ref(
        "browser_review_job_controls",
        "integrations",
        "browserReviewJobControlsCheckBox",
        "Control jobs from browser Review",
        "Off",
        "Let browser Review pause, continue and cancel the jobs that offer them.",
    ),
    _ref(
        "browser_review_single_key_shortcuts",
        "integrations",
        "browserReviewShortcutsCheckBox",
        "Single-key shortcuts in browser Review",
        "On",
        "Use A, K, S, P, J and U while browser Review has the focus.",
    ),
    _ref(
        "browser_review_cover_thumbnails",
        "integrations",
        "browserReviewCoverThumbnailsCheckBox",
        "Show cover thumbnails",
        "On",
        "Show small covers in browser Review, read from the files on this computer.",
    ),
    _ref(
        "browser_review_full_paths",
        "integrations",
        "browserReviewFullPathsCheckBox",
        "Show full paths",
        "Off",
        "Show whole paths in browser Review instead of names below the Library folder.",
    ),
    _ref(
        "browser_review_apply_enabled",
        "integrations",
        "browserReviewApplyEnabledCheckBox",
        "Apply files from browser Review",
        "Off",
        "Preview and confirm selected approved file changes in browser Review.",
    ),
    _ref(
        "browser_review_apply_verification",
        "integrations",
        "browserReviewApplyVerificationComboBox",
        "Browser Apply verification",
        "Windows Hello",
        "Choose how BeatNeat verifies the user for each browser Apply.",
    ),
    _ref(
        "browser_review_apply_preview_minutes",
        "integrations",
        "browserReviewApplyPreviewMinutesSpinBox",
        "Browser Apply preview length",
        "30 min",
        "Set how long the exact Apply preview stays open.",
    ),
    _ref(
        "browser_review_apply_verified_minutes",
        "integrations",
        "browserReviewApplyVerifiedMinutesSpinBox",
        "Browser Apply verification length",
        "15 min",
        "Set how long verification remains valid.",
    ),
    _ref(
        "desktop_takeover_idle_seconds",
        "integrations",
        "desktopTakeoverIdleSecondsSpinBox",
        "Take-over idle time",
        "120 s",
        "Set how long the server must be idle before the desktop asks to take over writing.",
    ),
    _ref(
        "desktop_takeover_wait_minutes",
        "integrations",
        "desktopTakeoverWaitMinutesSpinBox",
        "Take-over exit wait",
        "60 min",
        "Set how long the desktop waits for the server to exit during a writer takeover.",
    ),
    _ref(
        "restart_drained_server_on_close",
        "integrations",
        "restartDrainedServerOnCloseComboBox",
        "After a take-over, on close",
        "Start the server again",
        "Restart the background server when the desktop that took over writing closes.",
    ),
    _ref(
        "server_job_on_window_close",
        "integrations",
        "serverJobOnWindowCloseComboBox",
        "When you close the window during a server job",
        "Keep it running on the server",
        "Keep a server job this window started running, or pause it, when the window closes.",
    ),
    # 0.8.62: Settings > Plugins (ui/plugin_settings.py; plugins that propose).
    _ref(
        "plugins_allowed",
        "integrations",
        "pluginsAllowedComboBox",
        "Plugins allowed",
        "Off",
        "Decide whether reviewed plugins may run on this computer.",
    ),
    _ref(
        "plugin_automation_installs",
        "integrations",
        "pluginAutomationInstallsCheckBox",
        "Automation may install plugins",
        "On",
        "Let the API, MCP and command line install plugins and grant permissions, with a preview.",
    ),
    _ref(
        "plugin_evidence_in_deep_research",
        "integrations",
        "pluginEvidenceInDeepResearchCheckBox",
        "Plugin evidence in Deep Research",
        "On",
        "Let plugin sources add evidence to Deep Research, labelled with the plugin's name.",
    ),
    _ref(
        "plugins_developer_mode",
        "integrations",
        "pluginsDeveloperModeCheckBox",
        "Developer mode",
        "Off",
        "Allow unsigned plugins in development from the plugin folder's development folder.",
    ),
    _ref(
        "plugin_folder",
        "integrations",
        "pluginFolderEdit",
        "Plugin folder",
        "The data folder's plugins folder",
        "Choose where plugins are unpacked, outside the library and recovery folders.",
    ),
    _ref(
        "plugin_proposals_per_run",
        "integrations",
        "pluginProposalsPerRunSpinBox",
        "Proposals per run",
        "500",
        "Limit how many proposals one plugin may send into Review in one run.",
    ),
    _ref(
        "plugin_proposals_per_day",
        "integrations",
        "pluginProposalsPerDaySpinBox",
        "Proposals per day",
        "2,000",
        "Limit how many proposals one plugin may send into Review in 24 hours.",
    ),
    _ref(
        "plugin_batch_time_limit_seconds",
        "integrations",
        "pluginBatchTimeLimitSpinBox",
        "Time per batch",
        "60 s",
        "Stop a plugin's batch that runs longer than this.",
    ),
    _ref(
        "plugin_memory_limit_mb",
        "integrations",
        "pluginMemoryLimitSpinBox",
        "Memory per plugin",
        "512 MB",
        "Stop a plugin that uses more memory than this.",
    ),
    _ref(
        "plugin_cpu_limit_percent",
        "integrations",
        "pluginCpuLimitSpinBox",
        "Processor share per plugin",
        "50 %",
        "Cap the share of this computer's processors one plugin may use.",
    ),
    _ref(
        "plugin_removal_proposals",
        "integrations",
        "pluginRemovalProposalsComboBox",
        "When a plugin is removed",
        "Withdraw its waiting proposals",
        "Withdraw or keep a removed plugin's proposals that still wait in Review.",
    ),
    # The research lane beside writes and the operation runs' retention.
    _ref(
        "research_lane_concurrent",
        "integrations",
        "researchLaneConcurrentCheckBox",
        "Research beside writes",
        "On",
        "Let research run alongside writes when the two jobs use different files.",
    ),
    _ref(
        "operation_run_retention_days",
        "integrations",
        "operationRunRetentionDaysSpinBox",
        "Run retention",
        "30 days",
        "Choose how long to keep the results and receipts of completed runs.",
    ),
    # The restarted API server resumes the runs a drain paused.
    _ref(
        "operation_runs_resume_after_restart",
        "integrations",
        "operationRunsResumeAfterRestartComboBox",
        "Runs a drain paused",
        "Continue them when the server is back",
        "Continue eligible paused runs automatically after the server restarts.",
    ),
    # Storage outages.
    _ref(
        "source_outage_wait_seconds",
        "integrations",
        "sourceOutageWaitSecondsSpinBox",
        "Unreachable storage wait",
        "120 s",
        "Choose how long to wait for storage to return before pausing a run.",
    ),
    _ref(
        "operation_runs_resume_after_outage",
        "integrations",
        "operationRunsResumeAfterOutageComboBox",
        "Runs paused by an outage",
        "Continue them when the storage answers",
        "Continue paused runs automatically when their storage becomes reachable again.",
    ),
    # The tranche jobs (library.tranche.execute).
    _ref(
        "tranche_pilot_size",
        "integrations",
        "tranchePilotSizeSpinBox",
        "Tranche pilot",
        "40 tracks",
        "Set how many tracks a planned write checks first when the plan specifies no pilot.",
    ),
    _ref(
        "tranche_gate_max_failures",
        "integrations",
        "trancheGateMaxFailuresSpinBox",
        "Tranche gate failures",
        "0 (any failure stops)",
        "Set how many pilot tracks can fail verification before the run stops for review.",
    ),
    # The tranche's gate classes, Plex outages, audits and retry round.
    _ref(
        "tranche_gate_counts",
        "integrations",
        "trancheGateCountsComboBox",
        "Tranche gate counts",
        "Only write failures",
        "Choose which problems during the pilot count toward the limit for continuing.",
    ),
    _ref(
        "tranche_pilot_auto_continue",
        "integrations",
        "tranchePilotAutoContinueComboBox",
        "Tranche pilot after the gate",
        "Always pause for the visual check",
        "Continue automatically when a pilot passes and has no items that need attention.",
    ),
    _ref(
        "tranche_plex_outage",
        "integrations",
        "tranchePlexOutageComboBox",
        "Tranche Plex outage",
        "Pause and resume when Plex answers",
        "Choose whether a batch pauses or fails its Plex step when Plex is unreachable.",
    ),
    _ref(
        "tranche_post_write_audits",
        "integrations",
        "tranchePostWriteAuditsComboBox",
        "Tranche post-write audits",
        "Report them in the receipt",
        "Report problems found after Plex updates the tracks written by a planned job.",
    ),
    _ref(
        "tranche_retry_round",
        "integrations",
        "trancheRetryRoundComboBox",
        "Tranche retry round",
        "Retry them once",
        "Retry eligible temporary failures once at the end of a planned write.",
    ),
    # Plex re-checks, waits and uploads, and research beside held files (ui/v0796c_settings.py).
    _ref(
        "tranche_plex_rechecks",
        "integrations",
        "tranchePlexRechecksComboBox",
        "Tranche Plex re-checks",
        "In the job's Plex step",
        "Choose when Plex rechecks run for the batches in a planned write.",
    ),
    _ref(
        "plex_recheck_delay_seconds",
        "integrations",
        "plexRecheckDelaySecondsSpinBox",
        "Plex re-check delay",
        "45 s",
        "Set how long Plex has to settle before the delayed verification.",
    ),
    _ref(
        "plex_artist_wait",
        "integrations",
        "plexArtistWaitComboBox",
        "Plex Artist wait",
        "Until Plex's activity ends",
        "Choose when to end the wait after refreshing artist entries in Plex.",
    ),
    _ref(
        "plex_retry_kept_differences",
        "integrations",
        "plexRetryKeptDifferencesComboBox",
        "Plex differences kept after a repair",
        "Once per batch",
        "Choose whether batch verification retries differences that Plex kept unchanged.",
    ),
    _ref(
        "plex_poster_upload",
        "integrations",
        "plexPosterUploadComboBox",
        "Plex poster uploads",
        "Once per album",
        "A sync's first pass uploads each album's canonical cover once, or once per track.",
    ),
    _ref(
        "research_lane_conflict",
        "integrations",
        "researchLaneConflictComboBox",
        "Research beside writes: held files",
        "Research the others",
        "Choose whether research skips files in use or refuses the whole request.",
    ),
    # Tranche source checks, damaged sources and taken names (ui/v0797a_settings.py).
    _ref(
        "tranche_source_checks",
        "integrations",
        "trancheSourceChecksComboBox",
        "Tranche source checks",
        "Check them during the freeze",
        "Choose when a planned write checks file integrity and fingerprints.",
    ),
    _ref(
        "tranche_damaged_source_report",
        "integrations",
        "trancheDamagedSourceReportComboBox",
        "Damaged sources in the receipt",
        "With replacement copies",
        "Include ranked replacement copies for damaged files in the batch report.",
    ),
    _ref(
        "tranche_filename_collisions",
        "integrations",
        "trancheFilenameCollisionsComboBox",
        "Taken file names",
        safety.NAMES_LEGACY.text,
        safety.NAMES_DECIDES.text,
    ),
    _ref(
        "approval_conflict_seconds",
        "integrations",
        "approvalConflictSecondsSpinBox",
        "Two approvals seconds apart",
        "5 s",
        "Set how soon a different approval for the same file triggers a conflict flag.",
    ),
    # Safety
    _ref(
        "backup_strategy",
        "safety",
        "backupStrategyComboBox",
        "Backup strategy",
        "Full file backup",
        "Keep verified file backups for Undo or release them after a successful write.",
    ),
    # Frames-only write backups (ui/v0797a_settings.py).
    _ref(
        "frames_only_backup",
        "safety",
        "framesOnlyBackupComboBox",
        "Frames-only write backups",
        "Keep the backup for Undo",
        "Keep backups for writes that only align original dates, compilation flags or artist sort.",
    ),
    _ref(
        "journal_tag_before_state",
        "safety",
        "journalTagBeforeStateCheckBox",
        "Tag history",
        "On",
        "Record earlier tag values that audits can use later.",
    ),
    _ref(
        "tag_editor_enabled",
        "safety",
        "tagEditorEnabledCheckBox",
        "Tag editor",
        "Off",
        auto.HAND_EDIT.text,
    ),
    _ref(
        "tag_editor_batch_size",
        "safety",
        "tagEditorBatchSizeComboBox",
        "Maximum tracks per tag edit",
        "50",
        "Limit the tracks in one reviewed tag edit, up to Unlimited; large edits run in chunks.",
    ),
    _ref(
        "tag_editor_custom_fields",
        "safety",
        "tagEditorCustomFieldsEdit",
        "Custom fields BeatNeat can write",
        "Empty list",
        "Choose the custom text fields that explicit tag edits and CSV imports can write.",
    ),
    _ref(
        "tag_names_allow_overwrite",
        "safety",
        "tagNamesOverwriteCheckBox",
        "Tags from names",
        "Off",
        "Allow reviewed name patterns to replace filled tags when field policies allow.",
    ),
    _ref(
        "rehearse_tag_writes",
        "safety",
        "rehearseTagWritesCheckBox",
        "Rehearse tag writes",
        "On",
        "Test eligible MP3 and MP2 tag changes in memory to catch write refusals early.",
    ),
    _ref(
        "isolate_failure_class",
        "safety",
        "isolateFailureClassCheckBox",
        "Isolate a refused class",
        "On",
        "Skip other files in a credits repair when they plan to write the same refused field.",
    ),
    _ref(
        "credits_restore_genres",
        "safety",
        "creditsRestoreGenresCheckBox",
        "Restore joined genres",
        "On",
        "Restore genres an older write joined when evidence proves their original values.",
    ),
    _ref(
        "credits_restore_id3v1_comment",
        "safety",
        "creditsRestoreId3v1CommentCheckBox",
        "Restore ID3v1 comments",
        "On",
        "In Credits repairs, restore proven ID3v1 comments erased by an older write.",
    ),
    _ref(
        "comment_frames_restore_trailer",
        "safety",
        "commentFramesRestoreTrailerCheckBox",
        "Restore the comment with a copied frame",
        "On",
        "Restore a proven comment to the ID3v1 tag before removing its copied frame.",
    ),
    # 0.8.x (unreleased; part Z): how the database stores its large documents
    # (ui/database_size.py; db/compressed_text.py).
    _ref(
        "database_compression",
        "safety",
        "databaseCompressionComboBox",
        "Database compression",
        "On",
        "Store large new database records in less space while preserving their contents.",
    ),
    _ref(
        "truncated_frame_handling",
        "safety",
        "truncatedFrameHandlingComboBox",
        "Truncated final MP3 frame",
        "Repair, then write",
        "Choose how Full Auto handles an MP3 with a cut-short final audio frame.",
    ),
    _ref(
        "duration_header_handling",
        "safety",
        "durationHeaderHandlingComboBox",
        "Wrong duration header",
        "Repair, then write",
        "Choose how Full Auto handles an MP3 whose header shows the wrong playing time.",
    ),
    _ref(
        "external_edit_response",
        "safety",
        "externalEditResponseComboBox",
        safety.EDIT_LABEL.text,
        safety.EDIT_SKIP.text,
        safety.EDIT_SUMMARY.text,
    ),
    _ref(
        "approved_damage_handling",
        "safety",
        "approvedDamageHandlingComboBox",
        "When an approved file is damaged",
        "Repair it first, then apply",
        "Choose whether Apply repairs an approved damaged file first or skips it.",
    ),
    _ref(
        "approved_layer_ii_handling",
        "safety",
        "approvedLayerIiHandlingComboBox",
        "When an approved file is MPEG Layer II under .mp3",
        "Leave it out and name the conversion",
        "Choose whether Apply leaves an approved MPEG Layer II file out or converts it first.",
    ),
    _ref(
        "backup_directory",
        "safety",
        "backupDirectoryEdit",
        "Recovery folder",
        "None",
        "Choose a folder outside the library for verified backups and recovery copies.",
    ),
    _ref(
        "local_removal_destination",
        "safety",
        "localRemovalDestinationComboBox",
        "Where removed local files go",
        "Recovery folder",
        "Send removed local files to the recovery folder or the Windows Recycle Bin.",
    ),
    _ref(
        "recovery_limit_mode",
        "safety",
        "recoveryLimitModeComboBox",
        "Recovery capacity limit",
        "Files and disk space",
        "Choose which recovery limits can block a write.",
    ),
    _ref(
        "full_auto_recovery_response",
        "safety",
        "fullAutoRecoveryResponseComboBox",
        safety.RESPONSE.text,
        safety.WRITES_CURRENT.text,
        safety.RESPONSE_INFO.text,
    ),
    _ref(
        "secondary_recovery_directory",
        "safety",
        "secondaryRecoveryDirectoryEdit",
        safety.SECOND_FOLDER.text,
        "Empty",
        safety.FOLDER_INFO.text,
    ),
    _ref(
        "recovery_max_file_count",
        "safety",
        "recoveryMaxFileCountSpinBox",
        "Maximum recovery files",
        "3,000",
        "Set the file-count limit for the recovery folder.",
    ),
    _ref(
        "recovery_max_bytes",
        "safety",
        "recoveryMaxGiBSpinBox",
        "Maximum recovery space",
        "5 GiB",
        "Set the disk-space limit for files in the recovery folder.",
    ),
    _ref(
        "recovery_min_free_percent",
        "safety",
        "recoveryMinFreePercentSpinBox",
        "Low disk warning",
        "5 %",
        "Warn when a write would leave less than this percentage free on the backup drive.",
    ),
    # How each write's capacity check measures the recovery folder.
    _ref(
        "recovery_usage_check",
        "safety",
        "recoveryUsageCheckComboBox",
        "Recovery usage check",
        "Refresh in the background",
        "Choose when write checks recalculate the recovery folder's size and file count.",
    ),
    _ref(
        "recovery_usage_refresh_minutes",
        "safety",
        "recoveryUsageRefreshMinutesSpinBox",
        "Recovery usage refresh",
        "15 min",
        "Set how often to refresh recovery folder totals in the background.",
    ),
    _ref(
        "recovery_usage_headroom_percent",
        "safety",
        "recoveryUsageHeadroomPercentSpinBox",
        "Recovery usage headroom",
        "10 %",
        "Set how far below the recovery limits a write must stay to use older totals.",
    ),
    _ref(
        "recovery_limit_proposal_share_percent",
        "safety",
        "recoveryLimitProposalShareSpinBox",
        "Proposal share of free space",
        "50 %",
        "Choose the share of free disk space beyond the reserve to propose for recovery.",
    ),
    _ref(
        "recovery_limit_sizing",
        "safety",
        "recoveryLimitSizingComboBox",
        "Recovery limit sizing",
        "Manual",
        "Use your saved recovery limits or let them follow the latest proposal.",
    ),
    _ref(
        "backup_retention_days",
        "safety",
        "backupRetentionSpinBox",
        "Retention (days)",
        "30",
        "Set how old eligible backups must be to show up in the manual cleanup preview.",
    ),
    _ref(
        "write_confirmation_policy",
        "safety",
        "writeConfirmationPolicyComboBox",
        safety.QUESTIONS.text,
        safety.INDIVIDUAL.text,
        safety.QUESTIONS_HELP.text,
    ),
    _ref(
        "apply_changes_immediately",
        "safety",
        "applyChangesImmediatelyCheckBox",
        "Apply confirmation",
        "Off",
        "Use desktop Apply and eligible Rename clicks as the write confirmation.",
    ),
    _ref(
        "apply_checks_stall_minutes",
        "safety",
        "applyChecksStallMinutesSpinBox",
        "Cancel stalled Apply checks after",
        "5 minutes",
        "Cancel the checks before an Apply when one step makes no progress for this long.",
    ),
    # Appearance & diagnostics
    _ref(
        "theme",
        "appearance_diagnostics",
        "themeComboBox",
        "Theme",
        "Follow Windows",
        "Choose Midnight, Daylight or the Windows theme.",
    ),
    _ref(
        "font_size",
        "appearance_diagnostics",
        "fontSizeComboBox",
        "Text size",
        "Medium",
        "Five text sizes; every type style and every table row scales with it.",
    ),
    _ref(
        "startup_screen",
        "appearance_diagnostics",
        "startupScreenComboBox",
        "Startup screen",
        "Only when startup is slow",
        "When the desktop shows its startup checklist.",
    ),
    _ref(
        "library_checkup",
        "appearance_diagnostics",
        "libraryCheckupComboBox",
        "Library check-up",
        "When idle, after library changes",
        "Whether Tools refreshes its saved findings automatically.",
    ),
    _ref(
        "library_checkup_deep_schedule",
        "appearance_diagnostics",
        "libraryCheckupDeepScheduleComboBox",
        "Scheduled deep check-up",
        "Off",
        "When the background server runs deeper read-only audits every week.",
    ),
    _ref(
        "main_menu_form",
        "appearance_diagnostics",
        "mainMenuFormComboBox",
        "Main menu",
        "Fit the window",
        "Whether the menu at the left is wide, narrow, or fits the window.",
    ),
    _ref(
        "duplicates_menu_visibility",
        "appearance_diagnostics",
        "duplicatesMenuVisibilityComboBox",
        "Show Duplicates in the menu",
        "Only when there's something to decide",
        "Whether Duplicates shows in the menu when there is nothing to review.",
    ),
    _ref(
        "tools_write_pilot_first",
        "appearance_diagnostics",
        "toolsWritePilotFirstCheckBox",
        "Preview the first 50",
        "On",
        "Preview the first 50 eligible tracks in BPM and key batches over 1,000 tracks.",
    ),
    _ref(
        "navigation_history_scope",
        "appearance_diagnostics",
        "navigationHistoryScopeComboBox",
        "Back and Forward go through",
        "Every place you open",
        "What the top bar's Back and Forward step through.",
    ),
    _ref(
        "documentation_width",
        "appearance_diagnostics",
        "documentationWidthComboBox",
        "Documentation width",
        "Automatic",
        "Choose the reading width of the full guide.",
    ),
    _ref(
        "table_row_height_mode",
        "appearance_diagnostics",
        "rowHeightComboBox",
        "Row height",
        "Standard",
        "Choose how much space table and list rows take.",
    ),
    _ref(
        "reduced_motion",
        "appearance_diagnostics",
        "reducedMotionCheckBox",
        "Accessibility",
        "Off",
        "Open menus and tooltips without movement and keep busy indicators still.",
    ),
    _ref(
        "diagnostics_enabled",
        "appearance_diagnostics",
        "diagnosticsEnabledCheckBox",
        "Diagnostics",
        "On",
        "Keep a redacted diagnostic log on this computer.",
    ),
    _ref(
        "diagnostics_file_kib",
        "appearance_diagnostics",
        "diagnosticsFileKiB",
        "Size per log file",
        "1024 KiB",
        "Keep the current file and three older files, each with this size limit.",
    ),
    # 0.8.33: the responsiveness monitor (ui/responsiveness_settings.py).
    _ref(
        "responsiveness_monitor_enabled",
        "appearance_diagnostics",
        "responsivenessMonitorCheckBox",
        "Responsiveness monitor",
        "Off",
        "Record when the desktop window stops responding.",
    ),
    _ref(
        "responsiveness_monitor_threshold_ms",
        "appearance_diagnostics",
        "responsivenessMonitorThresholdSpinBox",
        "Responsiveness monitor: log stalls over",
        "200 ms",
        "Set how long a pause must last before the monitor records it.",
    ),
    _ref(
        "home_sections",
        "appearance_diagnostics",
        "homeSectionsSettings",
        "Home sections",
        "All sections in dashboard order",
        "Which Home sections to show, in the order you choose.",
    ),
    _ref(
        "home_show_approval_pace",
        "appearance_diagnostics",
        "homeShowApprovalPaceCheckBox",
        "Approval pace",
        "On",
        "Show the usual pace of single and bulk decisions on Home when enough history exists.",
    ),
    _ref(
        "review_pace_min_decisions",
        "appearance_diagnostics",
        "reviewPaceMinimumDecisionsSpinBox",
        "Minimum individual decisions",
        "50",
        "How many decisions made one at a time must qualify to show their pace.",
    ),
    _ref(
        "review_pace_min_bulk_actions",
        "appearance_diagnostics",
        "reviewPaceMinimumBulkActionsSpinBox",
        "Minimum bulk actions",
        "10",
        "How many bulk actions must qualify to show the pace of bulk decisions.",
    ),
    _ref(
        "review_pace_break_seconds",
        "appearance_diagnostics",
        "reviewPaceBreakSecondsSpinBox",
        "Approval pace break",
        "120 seconds",
        "The longest gap counted as part of the same Review sitting.",
    ),
    _ref(
        "review_pace_window_days",
        "appearance_diagnostics",
        "reviewPaceWindowDaysSpinBox",
        "Approval pace history",
        "30 days",
        "How far back the pace estimate looks for manual Review decisions.",
    ),
    _ref(
        "home_system_refresh_seconds",
        "appearance_diagnostics",
        "homeSystemRefreshSpinBox",
        "System refresh",
        "30 seconds",
        "How often visible Home reads the writer and server runs.",
    ),
    _ref(
        "home_provider_refresh_minutes",
        "appearance_diagnostics",
        "homeProviderRefreshSpinBox",
        "Provider refresh",
        "5 minutes",
        "How often visible Home rereads the saved MusicBrainz and Plex health.",
    ),
    _ref(
        "home_recovery_warning_percent",
        "appearance_diagnostics",
        "homeRecoveryWarningSpinBox",
        "Recovery folder warning",
        "85%",
        "When Home warns that the recovery folder is near a configured limit.",
    ),
    _ref(
        "home_backup_warning_days",
        "appearance_diagnostics",
        "homeBackupWarningSpinBox",
        "Database backup reminder",
        "7 days",
        "How old a verified database backup can get before Home warns you.",
    ),
    _ref(
        "home_interrupted_run_days",
        "appearance_diagnostics",
        "homeInterruptedRunDaysSpinBox",
        "Interrupted runs on Home",
        "14 days",
        "How long Running and next keeps listing a run that stopped when its program closed.",
    ),
    _ref(
        "home_acoustid_warning_days",
        "appearance_diagnostics",
        "homeAcoustidWarningSpinBox",
        "AcoustID deadline reminder",
        "60 days",
        "When Home reminds you to add your AcoustID user API key before 1 January 2027.",
    ),
    _ref(
        "home_fpcalc_minimum_version",
        "appearance_diagnostics",
        "homeFpcalcMinimumVersionEdit",
        "Minimum fpcalc version on Home",
        "1.6.2",
        "Which installed fpcalc versions Home marks as older than the version you expect.",
    ),
    # Windows notifications for long jobs (ui/notification_settings.py).
    _ref(
        "windows_notifications",
        "appearance_diagnostics",
        "windowsNotificationsComboBox",
        "Windows notifications",
        "When a long job finishes in the background",
        "Notify in Windows when a longer job finishes while the app is inactive.",
    ),
    _ref(
        "notification_sounds",
        "appearance_diagnostics",
        "notificationSoundsComboBox",
        pages.SOUNDS_FIELD.text,
        pages.SOUNDS_ATTENTION.text,
        pages.SOUNDS_DESCRIPTION.text,
    ),
    # 0.8.5: Review's evidence drawer (ui/review_evidence_settings.py).
    _ref(
        "review_evidence_drawer",
        "providers",
        "reviewEvidenceDrawerComboBox",
        "Review evidence",
        "When I open it",
        "Choose whether Review opens the evidence drawer for you.",
    ),
    _ref(
        "review_why_pane_start",
        "providers",
        "reviewWhyPaneStartComboBox",
        "Why this proposal at start",
        "Collapsed",
        "Start the Why pane collapsed, expanded, or as you last left it.",
    ),
    _ref(
        "review_album_agreement",
        "providers",
        "reviewAlbumAgreementComboBox",
        "Album agreement in Review",
        "More than half",
        "How much agreement on an album the quick approval for a selection requires.",
    ),
    _ref(
        "review_album_mode",
        "providers",
        "reviewAlbumModeComboBox",
        "Album mode in Review",
        "Off",
        "Review and apply one folder's album proposals with one Undo.",
    ),
    # 0.8.x (unreleased): what hovering a Review row shows (ui/review_hover_card.py).
    _ref(
        "review_row_hover",
        "providers",
        "reviewRowHoverComboBox",
        "Hovering a Review row",
        "Show a card",
        "Choose what appears when the pointer rests on a Review row.",
    ),
    # 0.8.58 (Review option D): what K does in Review.
    _ref(
        "review_k_key",
        "providers",
        "reviewKKeyComboBox",
        "The K key in Review",
        "Keep as is",
        "K keeps the selected file as it is, or moves to the previous proposal as before.",
    ),
    _ref(
        "review_start_state",
        "providers",
        "reviewStartStateComboBox",
        "Review opens on",
        "To decide",
        "Open Review on the proposals that wait for a decision, or on every state.",
    ),
    # 0.8.37 (part LE): when Review reads its whole queue again (ui/review_reread_settings.py).
    _ref(
        "review_queue_reread_seconds",
        "providers",
        "reviewQueueRereadSpinBox",
        "Reread Review's whole queue after",
        "30 s",
        "Choose how long Review waits before rereading the whole queue.",
    ),
    _ref(
        "update_check_schedule",
        "appearance_diagnostics",
        "updateCheckScheduleComboBox",
        "Update checks",
        "Daily",
        "Choose when BeatNeat checks for new releases.",
    ),
    _ref(
        "update_check_releases",
        "appearance_diagnostics",
        "updateCheckReleasesComboBox",
        "Releases to check",
        "Pre-releases too",
        "Choose whether update checks include pre-releases.",
    ),
    _ref(
        "installer_download_retention_days",
        "appearance_diagnostics",
        "installerDownloadRetentionSpinBox",
        "Days to keep saved installer downloads",
        "30 days",
        "Choose how long guided setup keeps saved Mood model download bytes on this computer.",
    ),
    _ref(
        "github_credential_ref",
        "appearance_diagnostics",
        "githubCredentialRefEdit",
        "GitHub token",
        "None",
        "Use a saved GitHub credential to see private releases.",
    ),
    # The bundled SQLite (ui/v0795_settings.py).
    _ref(
        "sqlite_library",
        "appearance_diagnostics",
        "sqliteLibraryComboBox",
        "SQLite library",
        "Bundled current SQLite",
        "Choose the SQLite library to use after the next restart.",
    ),
    _ref(
        "sqlite_auto_update",
        "appearance_diagnostics",
        "sqliteAutoUpdateComboBox",
        "SQLite updates",
        "Check and update automatically",
        "Choose whether to announce or install newer bundled SQLite.",
    ),
    # The Settings workspace itself: its profile card and its header (ui/settings_workspace.py).
    _ref(
        "settings_starting_profile",
        "appearance_diagnostics",
        "settingsStartingProfileComboBox",
        "Starting profile",
        "Recommended",
        "Start from Recommended, Careful, Hands-off or Tags only.",
    ),
    _ref(
        "settings_show_advanced",
        "appearance_diagnostics",
        "settingsShowAdvancedCheckBox",
        "Always show advanced",
        "Off",
        "Keep the Advanced settings open in each section.",
    ),
)

# Compatibility fields still have documentation but have no Settings control to open.
_LEGACY_SETTINGS_REFERENCE = (
    _ref(
        "mood_analysis_enabled",
        "library",
        "",
        "Former Mood switch",
        "Off",
        "Keep the older saved value for compatibility. The Mood add-on controls availability.",
    ),
    _ref(
        "sound_enhanced_may_replace",
        "library",
        "",
        "Enhanced songs may replace the original",
        "Off",
        "Whether a song with added sound may take its original's place. Asked each time.",
    ),
)
SETTINGS_BY_FIELD: dict[str, SettingReference] = {
    item.field: item for item in (*SETTINGS_REFERENCE, *_LEGACY_SETTINGS_REFERENCE)
}
# A link to a setting names the Settings group that shows it.
register_control_groups({item.control: item.group for item in SETTINGS_REFERENCE})


def _link(field: str, label: str | None = None) -> str:
    item = SETTINGS_BY_FIELD[field]
    return setting(item.tab, item.control, label or item.label)


def _links(*fields: str) -> DocSettingsLinks:
    return DocSettingsLinks(tuple(SETTINGS_BY_FIELD[field].link for field in fields))


# The category rail and the documentation use the same bundled line icons.
_GROUP_ICONS: dict[str, str] = {group.key: group.icon for group in SETTINGS_GROUPS}


def group_references(group: str) -> tuple[SettingReference, ...]:
    """One group's reference in workspace order, with compatibility entries at the end."""

    sections = [section.key for section in GROUPS_BY_KEY[group].sections]
    return tuple(
        sorted(
            (item for item in SETTINGS_BY_FIELD.values() if item.group == group),
            key=lambda item: (
                not item.control,
                item.field in WORKSPACE_FIELDS,
                not item.placement.essential,
                sections.index(item.placement.section),
                item.placement.position,
            ),
        )
    )


def _settings_tables() -> tuple[DocText | DocTable, ...]:
    blocks: list[DocText | DocTable] = []
    for group in SETTINGS_GROUPS:
        rows = tuple(
            (
                setting(item.tab, item.control, item.label, show_tab=False)
                if item.control
                else _escape(item.label),
                item.display_default,
                item.governs,
            )
            for item in group_references(group.key)
        )
        blocks.append(DocText(f"{{icon:{_GROUP_ICONS[group.key]}}} <b>{_escape(group.label)}</b>"))
        blocks.append(DocTable(("Setting", "Default", "Governs"), rows, stretch=(3, 2, 6)))
    return tuple(blocks)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _setting_paragraph(item: SettingReference) -> DocText:
    details = item.details
    title = _escape(item.topic)
    default = _escape(item.display_default)
    if item.field == "main_menu_form" and viewing_draft():
        title = _escape(settings_words.MENU_LABEL())
        default = _escape(settings_words.MENU_FIT())
    if item.control:
        title = setting(item.tab, item.control, title, show_tab=False)
    heading = f"<p><b>{title}</b> · default <i>{default}</i></p>"
    body = (
        details_html(item, details, footer=False)
        if details is not None
        else f"<p>{_escape(item.governs)}</p>"
    )
    return DocText(heading + body, setting_anchor(item.group, item.field))


def reader_settings(section: DocumentationSection) -> DocumentationSection:
    """Refresh only the draft paragraphs. The anchors still point to the same controls."""
    changes = {
        setting_anchor(item.group, key): _setting_paragraph(item)
        for key in (*settings_words.DETAIL_MESSAGES, "main_menu_form")
        for item in (SETTINGS_BY_FIELD[key],)
    }
    blocks = []
    for block in section.blocks:
        if isinstance(block, DocCollapsible):
            block = replace(
                block,
                blocks=tuple(
                    changes.get(piece.anchor, piece)
                    if isinstance(piece, DocText) and piece.anchor
                    else piece
                    for piece in block.blocks
                ),
            )
        blocks.append(block)
    return replace(section, blocks=tuple(blocks))


def _settings_details_blocks() -> tuple[DocHeading | DocCollapsible, ...]:
    """Every setting's full explanation: one heading and one Show/Hide group per Settings group.

    The groups are built when first shown (``DocCollapsible``), so the long texts cost nothing
    until read. A setting without details yet (a new field before its ``SettingDetails`` is
    written) shows its ``governs`` summary; ``tests/unit/test_setting_details.py`` names it.
    """

    blocks: list[DocHeading | DocCollapsible] = []
    for group in SETTINGS_GROUPS:
        label = group.label
        blocks.append(DocHeading(label, _GROUP_ICONS[group.key], f"settings-details/{group.key}"))
        paragraphs: list[DocText] = []
        for item in group_references(group.key):
            paragraphs.append(_setting_paragraph(item))
        count = len(paragraphs)
        blocks.append(
            DocCollapsible(
                f"the {count} {label} setting{'' if count == 1 else 's'}", tuple(paragraphs)
            )
        )
    return tuple(blocks)


# Fixed limits that are good candidates for future settings; a row that says so is a setting
# already. The complete table with source locations and risk notes is in docs/business-logic.md
# (limits and tuning).
TUNING_OPPORTUNITIES: tuple[tuple[str, str, str, str], ...] = (
    (
        "Pipeline lanes",
        "Fingerprint 3 · Identify 3 · Deep Research 6 (already a setting: Deep Research lanes) "
        "· Artwork 6",
        "processing_lanes 1-8 per stage",
        "Throughput on fast disks and generous provider quotas (Deep Research above 6 only with "
        "a MusicBrainz mirror).",
    ),
    (
        "Full Auto evidence wave",
        "12-48 tracks",
        "full_auto_wave_size 12-96",
        "Larger waves overlap more research; smaller ones start writing sooner.",
    ),
    (
        "Deep Research budget",
        "180 s per track · 45 s watchdog",
        "deep_research_budget_seconds 60-600",
        "Slow providers or huge chronologies can time out; a shorter budget frees lanes.",
    ),
    (
        "Artwork deadline",
        "55 s shared · 90 s desktop stop",
        "artwork_search_seconds 15-85",
        "Trade completeness of the cover gallery against wait time.",
    ),
    (
        "Recording confidence floor",
        "0.80 (Full Auto identity guard)",
        "full_auto_min_recording_confidence 0.80-0.95",
        "Stricter automation for sensitive libraries; lower values are not recommended.",
    ),
    (
        "Duration tolerance",
        "max(12 s, 8 %)",
        "duration_tolerance_seconds / percent",
        "Libraries of extended or radio edits need different tolerance; risk of wrong versions.",
    ),
    (
        "Remake and re-recording gaps",
        "10 years · 5 years",
        "remake_years, rerecording_years",
        "Genre-dependent: re-recordings are common in some catalogs.",
    ),
    (
        "Catalog date consensus",
        "2 catalogs within 2 years",
        "date_consensus_years 0-5",
        "How far independent catalogs may override a MusicBrainz year.",
    ),
    (
        "Single-only automatic cut-off",
        "Singles through 1966",
        "single_only_last_year",
        "Era when the single was the original release format.",
    ),
    (
        "Provider retry backoff",
        "30 s doubling, 6 h cap",
        "retry_base_seconds, retry_cap_hours",
        "Shorter caps recover sooner after long outages; longer caps are politer.",
    ),
    (
        # Both are settings (Settings > Providers > Provider breaker threshold and cooldown limit).
        "Circuit breaker (already settings)",
        "2 failures · 45 s → 300 s",
        "Failures before cooldown: 1-10. Maximum cooldown: 60-1,800 seconds.",
        "Tolerate flaky networks versus back off faster; MusicBrainz 503 answers first slow "
        "the rate down.",
    ),
    (
        "Plex write ceiling",
        "8 adaptive writes · 64-path waves",
        "plex_parallel_requests 1-8",
        "Low-power NAS servers may need fewer concurrent requests.",
    ),
    (
        "Artwork candidate count",
        "12 candidates · 3 MB previews",
        "artwork_candidate_limit 6-24",
        "More choice versus bandwidth and memory.",
    ),
    (
        "Discogs rate",
        "1 / s with or without a token",
        "discogs_requests_per_minute",
        "Discogs allows 25 / min without a token; an unauthenticated limit avoids 429s.",
    ),
)


BUSINESS_LOGIC_SECTION = DocumentationSection(
    "business-logic",
    "How it works: business logic and settings",
    "business-logic",
    (
        "The rules BeatNeat uses to identify, research, decide, write and synchronize — "
        "with the setting that governs each rule, one click away."
    ),
    (),
    Workspace.SETTINGS,
    "Open Settings",
    blocks=(
        DocText(
            "Every stage below is deterministic and bounded. A rule is either governed by a "
            "setting (the linked chip opens that exact control) or is a fixed safety or "
            "performance limit. Fixed limits that could become settings are listed under "
            '<a href="doc:business-logic/tuning">Tuning opportunities</a>. Each part opens with '
            "a short summary; its <b>Show</b> buttons open the details."
        ),
        DocCallout(
            "safety",
            "Three guarantees hold everywhere",
            "Evidence stages never modify media. Every write needs explicit authority, a "
            "verified backup and a durable journal. Automation never overrides a manual "
            "decision.",
        ),
        # Pipeline -------------------------------------------------------------------------
        DocHeading("Pipeline at a glance", "library", "business-logic/pipeline"),
        DocDiagram(
            "pipeline",
            "Processing pipeline",
            "Stages 1-6 build evidence and never change media. Stage 7 decides, stage 8 writes "
            "through the verified transaction, stage 9 synchronizes Plex, and stage 10 records "
            "Activity and Undo. Double-click any diagram to enlarge it.",
        ),
        DocTable(
            ("Stage", "What decides", "Governing settings"),
            (
                (
                    "Scan",
                    "Size and modified time decide what is re-inspected; changed files "
                    "reset later evidence. Hidden files (a name starting with “.”) and "
                    "BeatNeat's staging copies are skipped, and a rescan retires their rows. "
                    "Each completed scan records the scan rules it walked each root by; when an "
                    "update changes those rules (a new format, for example), the roots need a "
                    "rescan, and a read-only coverage audit lists the files missing from the "
                    "Library.",
                    _link("scan_batch_size")
                    + "<br>"
                    + _link("default_recursive")
                    + "<br>"
                    + _link("library_rescan_after_rule_change")
                    + "<br>"
                    + _link("library_coverage_check_days"),
                ),
                (
                    "Integrity check",
                    "Pass, Attention or Fail from bounded structural checks; "
                    "reused only for the same size and time. A Fail with damage a tag write "
                    "cannot fix is a damaged source, retained in Review > Damaged sources and "
                    "never written automatically; one whose only failure is a truncated final "
                    "frame is repairable.",
                    _link("truncated_frame_handling"),
                ),
                (
                    "Fingerprint",
                    "Local fpcalc; acoustic evidence only. An undecodable MP3 is fingerprinted "
                    "from a temporary copy of its complete frames; failing that, Deep Research "
                    "uses tags, filename and duration.",
                    _link("fingerprint_executable")
                    + "<br>"
                    + _link("automatic_fingerprinting")
                    + "<br>"
                    + _link("fingerprint_skip_folders"),
                ),
                (
                    "Identify",
                    "Scored AcoustID/MusicBrainz candidates behind filename and duration guards.",
                    _link("online_lookup_enabled", "Network privacy")
                    + "<br>"
                    + _link("acoustid_enabled")
                    + "<br>"
                    + _link("musicbrainz_enabled"),
                ),
                (
                    "Deep Research",
                    "Runs only when a result is weak or incomplete.",
                    _link("original_album_policy") + "<br>" + _link("discogs_search_enabled"),
                ),
                (
                    "Artwork",
                    "Parallel sources, consensus ranking, validated previews.",
                    _link("artwork_max_parallel_sources")
                    + "<br>"
                    + _link("artwork_release_group_enabled"),
                ),
                (
                    "Decide",
                    "Human approval, or Full Auto gates.",
                    _link("full_auto_processing_enabled")
                    + "<br>"
                    + _link("full_auto_moderate_evidence"),
                ),
                (
                    "Apply",
                    "Verified transaction; naming from the saved template.",
                    _link("backup_strategy") + "<br>" + _link("naming_template"),
                ),
                (
                    "Plex",
                    "Exact-path comparison and selective update.",
                    _link("plex_sync_mode") + "<br>" + _link("plex_empty_field_policy"),
                ),
            ),
            stretch=(2, 5, 4),
        ),
        # Identification -------------------------------------------------------------------
        DocHeading("Identification and Deep Research", "research", "business-logic/research"),
        bullets(
            (
                "<b>Recording score</b> (ordinary identification) combines AcoustID, title, "
                "artist and duration similarity:",
                (
                    "0.65 AcoustID + 0.15 title + 0.10 artist + 0.10 duration, capped at 0.99;",
                    "with an explicit <code>Artist - Title</code> filename that agrees: 0.60 "
                    "AcoustID + 0.15 filename title + 0.15 filename artist + 0.10 duration;",
                    "a filename that disagrees scores 0; candidates below 0.55 are dropped.",
                ),
            ),
            (
                "<b>Filename identity guard</b>: title and artist must each reach 0.72 "
                "similarity to an explicit filename. Leading track numbers, a trailing year, "
                "variant brackets and a duplicate-copy marker (<code>-Copy(1)</code>) are "
                "ignored; a leading “The”, collapsed initials and accented or plain spellings "
                "match.",
                (),
            ),
            (
                "<b>Filename against tags</b>: when an explicit filename agrees with the "
                "proposal but the file's tags name another song or another act, Full Auto writes "
                "nothing unless the file's fingerprint confirms the proposal.",
                (),
            ),
            (
                "<b>Duration guard</b>: a difference over max(12 s, 8 %) is a conflict unless "
                "the filename declares a version (radio edit, remix, live …).",
                (),
            ),
            (
                "<b>Deep Research</b> runs only for weak or incomplete results, three to six "
                "tracks at a time, within a 180 s budget per track and a 45 s no-progress "
                "watchdog; outages wait for the MusicBrainz cooldown instead of failing, and "
                "one failing track never stops the others.",
                (),
            ),
            (
                "<b>Non-music content</b> (comedy clips, sound bites, commercials, TV themes, "
                "test tones, sound effects, personal recordings) is recognised and grouped apart "
                "from music; personal recordings never go to research.",
                (),
            ),
        ),
        DocCollapsible(
            "the filename, tag, length and fingerprint checks",
            (
                DocText(
                    "<b>Filename against tags.</b> When an explicit <code>Artist - Title</code> "
                    "filename agrees with the proposal but the file's tags name another song, "
                    "Full Auto writes nothing unless the file's fingerprint confirms the "
                    "proposal. Another song is also a title that replaces a word (“We Are The "
                    "World” for “Heal the World”) or, on a file whose length fits the proposal "
                    "badly, a title that is not plainly the same song. Tags that name another act "
                    "hold the track too (“Dan Hill - Lose Control.mp3” tagged Missy Elliott). "
                    "Blank or “Various Artists” tags, credit styles (feat., “&amp;”, “The”, "
                    "accents, look-alike punctuation) and a MusicBrainz alias of the act are not "
                    "another act. A tag title that credits the proposed act in brackets is a "
                    "cover's sign when the artist tag names a real act (“Forever In Love (Kenny "
                    "G)” by Todd Nystrom &amp; Spectrum): the fingerprint decides. An artist tag "
                    "that is an upload or download label (“DJ Upload”, a web address) names no "
                    "act. A tag title that differs from the proposal's by words holds the track "
                    "whatever the filename says (“Blue Eyes Blue” is not “Pretty Blue Eyes”), "
                    "unless the fingerprint confirms the proposal; case, punctuation, respellings "
                    "(“Till Ya” / “'Til You”), a featured credit, a version or remaster label, a "
                    "part number and numbers are no difference."
                ),
                DocText(
                    "<b>A tagger's identity against the file's names.</b> When a file carries an "
                    "automatic tagger's AcoustID or MusicBrainz ids while its file name and "
                    "folders name another song and act, research's proposals that only repeat its "
                    "tags get at most 0.70 recording confidence and wait for Review ("
                    + _link("research_embedded_identity_conflict")
                    + "). Example: a media player's tagger gives a band's song the ids of a "
                    "French language lesson; repeating those ids alone would propose the lesson "
                    "at 0.95. The accuracy engine never moves a hits, budget, reissue or series "
                    "compilation over research's artist album or single."
                ),
                DocText(
                    "<b>Identity rules.</b> A file whose length and fingerprint both match a song "
                    "takes that song over its tags, folder and file name ("
                    + _link("album_choice_length_fingerprint_identity")
                    + "). A file whose name and tags name two acts, with no fingerprint to "
                    "decide, is decided by its length ("
                    + _link("album_choice_name_tag_artist_conflict")
                    + "); an approved library copy's matching fingerprint settles such a "
                    "conflict ("
                    + _link("album_choice_library_fingerprint_identity")
                    + "), and unresolved rows are checked against library copies ("
                    + _link("album_choice_library_fingerprint_holds")
                    + "). A machine-renamed file name gives way to the tags and folder ("
                    + _link("album_choice_machine_renamed_file_name")
                    + "). An instrumental file name with vocal tags and the same length waits "
                    "for a listen (" + _link("album_choice_instrumental_file_name") + ")."
                ),
                DocText(
                    "<b>Decoded length beats a bad header.</b> An MP3 whose first frame carries a "
                    "wrong, low bitrate reports several times its real length from the header. "
                    "When the length fpcalc decoded differs from the header's by more than 15 % "
                    "and 10 s, every duration check compares the decoded length and the evidence "
                    "says so. Review names each material anomaly: extended, medley, shorter edit, "
                    "possibly truncated or unreliable file header."
                ),
                DocText(
                    "<b>Fingerprints.</b> A file fpcalc cannot read to its end (a corrupt frame, "
                    "a short fingerprint) is fingerprinted again from ffmpeg's error-tolerant "
                    "decode ("
                    + _link("fingerprint_decode_fallback")
                    + "). Undecided fingerprint pairs are compared in 15-second windows to tell "
                    "another mix of the same take, another recording or an edit ("
                    + _link("fingerprint_window_compare")
                    + "). Clips under 3 s are too short to fingerprint ("
                    + _link("fingerprint_too_short")
                    + "), and clips under 30 s match the longer copy that contains them ("
                    + _link("fingerprint_short_clip_containment")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "how research handles failures, providers and holds",
            (
                DocText(
                    "<b>One failing track.</b> When a track's research stops on an unexpected "
                    "error, its run is closed, the track shows identification “failed” with the "
                    "reason, and processing goes on with the other tracks; the next pass "
                    "researches it again. Example: “Humanity” from The Prince of Egypt credits "
                    "29 performers, and its two catalog searches share one lookup; its failure "
                    "stays with that track instead of ending the batch. A provider lookup is "
                    "named by the whole request, and a catalog that cannot take a 465-character "
                    "artist credit has no answer rather than an invalid one."
                ),
                DocText(
                    "<b>Interrupted research.</b> Research that stopped because the application "
                    "closed is not a provider failure. The next processing pass researches the "
                    "track at once instead of waiting out a provider retry delay, so the track is "
                    "not reported blocked after a restart; a real provider failure still waits."
                ),
                DocText(
                    "<b>Discogs only when it can add proof.</b> Wikidata, Apple and Deezer answer "
                    "first. Discogs is skipped when MusicBrainz places the song on the artist's "
                    "album and Apple lists it there in the album's year at the file's length, "
                    "with no date, debut, single or version question left; otherwise it is "
                    "asked. A catalog-only album whose Discogs album master lists the song "
                    "within 3 s of the file says so in its edition; it stays review-only."
                ),
                DocText(
                    "<b>One MusicBrainz request per recording.</b> A recording lookup lists up "
                    "to 25 of its releases, each with its own artist credit and album group. "
                    "Fewer than 25 is the complete list, so the separate release browse is "
                    "skipped; a recording on 25 or more releases is still browsed page by page. "
                    "The saved dossier and every decision are the same as with a full browse, "
                    "with about a quarter fewer MusicBrainz requests per researched track."
                ),
                DocText(
                    "<b>Research beside holds and writes.</b> Forced research skips a copy of a "
                    "recording that another copy's reviewer hold holds, unless something changed ("
                    + _link("research_skip_known_holds")
                    + "). Research runs beside a write on the files the write does not hold ("
                    + _link("research_lane_conflict")
                    + "). The number of tracks Deep Research works on at once is a setting ("
                    + _link("processing_lanes_deep_research")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "how non-music content is recognised and grouped",
            (
                DocText(
                    "<b>Classes.</b> Comedy clips, sound bites, commercials, station carts, TV "
                    "themes, test tones, sound-effects CDs and personal recordings are recognised "
                    "by their names, lengths and audio (" + _link("content_class_detection") + ")."
                ),
                DocText(
                    "<b>Albums, dates and credits.</b> A show or film with three or more clips "
                    "gets its own album &ldquo;The Simpsons \u2013 Clips&rdquo;, smaller sources "
                    "share Comedy, Sound Bites or TV Themes ("
                    + _link("content_grouping_shape")
                    + "), dated by the source's first year ("
                    + _link("content_grouping_date")
                    + "). Comedy is &ldquo;Comedy&rdquo; ("
                    + _link("content_comedy_genre")
                    + "), an unidentified bite &ldquo;[unknown]&rdquo; ("
                    + _link("content_unidentified_artist")
                    + "), a &ldquo;[no artist]&rdquo; sound-effects release its series or label ("
                    + _link("content_no_artist_credit")
                    + "), a film clip the film ("
                    + _link("content_clip_credit")
                    + "). Personal recordings go to a private grouping and never to research ("
                    + _link("content_personal_recordings")
                    + ")."
                ),
                DocText(
                    "<b>Speech recognition.</b> Speech recognition of untitled clips is an "
                    "optional add-on (the pyproject extra speech: "
                    "<code>uv sync --frozen --extra speech</code>), enabled per computer ("
                    + _link("content_speech_recognition")
                    + ") and run offline on the CPU with 8-bit weights by default ("
                    + _link("content_speech_device")
                    + ", "
                    + _link("content_speech_compute_type")
                    + ", "
                    + _link("content_speech_cpu_threads")
                    + ", "
                    + _link("content_speech_model_download")
                    + ")."
                ),
            ),
        ),
        DocDiagram(
            "deep-research",
            "Deep Research candidate ranking",
            "Deep Research reuses identical audio, searches with relaxed queries, opens the "
            "best eight recordings, consults structured catalogs, then scores, ranks and marks "
            "each candidate.",
        ),
        _links(
            "online_lookup_enabled",
            "musicbrainz_enabled",
            "acoustid_enabled",
            "discogs_search_enabled",
            "featured_artist_policy",
        ),
        # Release policy -------------------------------------------------------------------
        DocHeading("Original release policy", "review", "business-logic/release"),
        DocDiagram(
            "release-policy",
            "Choosing the original release",
            "The proposed album is the earliest artist album; otherwise a soundtrack or "
            "multi-artist compilation that provably came first; otherwise the original single; "
            "otherwise a catalog-only album; otherwise unresolved.",
        ),
        bullets(
            (
                "<b>Edits take the parent album.</b> A single or radio edit is scored on its own "
                "shorter recording while the parent album is proposed. A file from a remix "
                "album that is more than 10 % longer is an extended mix and never gets the "
                "album automatically. A file more than 1.5 times as long as the proposed "
                "recording is another performance, an extended mix or a medley: Full Auto keeps "
                "its album and date unless the fingerprint names the recording (Lou Rawls "
                "“World of Trouble”, 441.6 s, is not the 191.5 s take on “Black and Blue”).",
                (),
            ),
            (
                "<b>Singles.</b> A song never released on an album uses its original single. A "
                "single later released on an album uses that album (no year cap).",
                (),
            ),
            (
                "<b>Various Artists originals.</b> A song first released on a soundtrack or "
                "multi-artist compilation uses that release with Album Artist “Various Artists” — "
                "unless the act later released it on an artist album; then the first artist "
                "album is proposed and the soundtrack debut is marked. Both are review-only. "
                "The debut is also found on a recording research did not open (from its search "
                "result) and in the file's own soundtrack tags; a tie at the precision both "
                "dates share goes to the soundtrack.",
                (),
            ),
            (
                "<b>Album-choice rules.</b> Every curation rule is the default of a setting, most "
                "of them in Settings, and each setting's explanation gives a real "
                "example. Evidence that cannot settle a rule sends the track to Review with its "
                "reason; a reviewer's approval is written as it stands. The rules are grouped by "
                "topic below.",
                (),
            ),
            (
                "<b>Dates.</b> MusicBrainz chronology first; catalogs corroborate precision; two "
                "catalogs within two years override a conflicting MusicBrainz year. A date is "
                "never invented.",
                (),
            ),
            (
                "<b>Credits.</b> "
                + _link("featured_artist_policy")
                + " removes or standardizes a featured guest; style-only credit changes "
                "(“&amp;” vs “and”, a leading “The”) keep the library's spelling, and a "
                "researched spelling that only loses diacritics, punctuation or capitals keeps "
                "the file's.",
                (),
            ),
            (
                "<b>Track numbers.</b> An album change writes the new release's positions; "
                "when unknown, " + _link("album_change_track_numbers") + " clears (default) "
                "or keeps the old numbers.",
                (),
            ),
            (
                "<b>When research cannot offer the release</b>, a reviewer approves their own "
                "values: Review &gt; Approve &gt; <b>Approve with my values…</b> (or approve "
                "values through automation).",
                (),
            ),
            (
                "<b>Rename.</b> The saved " + _link("naming_template") + " decides the filename "
                "on every write. The flat preset <code>Artist - Title</code> renames in "
                "place. Every format keeps its own extension (.mp3, .m4a, .flac, .ogg, "
                ".opus, .ape, .mp2, .wma), and a case-only rename is applied "
                "after an in-place write. A name that starts with “.” is hidden on a NAS and "
                "from Plex, so each leading dot of a rendered, locked or Keep Current name is "
                "written as a one-dot leader, U+2024 (“.38 Special” becomes “\N{ONE DOT LEADER}38 "
                "Special - Hold On Loosely.mp3”); "
                "Library &gt; Rename repairs a file whose name a leading dot hides.",
                (),
            ),
        ),
        DocCollapsible(
            "the soundtrack and Various Artists rules",
            (
                DocText(
                    "<b>Whose album a soundtrack is.</b> An artist's own soundtrack album is that "
                    "artist's album ("
                    + _link("album_choice_artist_soundtrack")
                    + "), and so is a soundtrack credited to the artist and Various Artists (The "
                    "Bodyguard for Whitney Houston's songs: "
                    + _link("album_choice_mixed_credit_soundtrack")
                    + "), unless it is a score issued decades later ("
                    + _link("album_choice_archival_score")
                    + "). A soundtrack credited to composers or several names is Various Artists ("
                    + _link("album_choice_composer_soundtrack_artist")
                    + ", "
                    + _link("album_choice_several_name_soundtrack_artist")
                    + "), and so is a pop title song on a composer's soundtrack ("
                    + _link("album_choice_title_song_soundtrack")
                    + "). A Various Artists soundtrack is its lead act's album ("
                    + _link("album_choice_va_soundtrack_lead_act")
                    + "). A studio-cast album is Various Artists ("
                    + _link("album_choice_studio_cast_album")
                    + "), concept albums stay Various Artists like cast albums ("
                    + _link("album_choice_concept_album")
                    + "), and charity ensembles stay Various Artists ("
                    + _link("album_choice_charity_ensemble")
                    + ")."
                ),
                DocText(
                    "<b>A single and its soundtrack.</b> A lead or B-side single before a "
                    "soundtrack takes the single ("
                    + _link("album_choice_lead_single_before_soundtrack")
                    + ", "
                    + _link("album_choice_b_side_before_soundtrack")
                    + "). A month-tied single and soundtrack that the day cannot order give the "
                    "soundtrack ("
                    + _link("album_choice_unordered_single_soundtrack")
                    + "), but a single released in its composer soundtrack's month takes the "
                    "single ("
                    + _link("album_choice_same_month_composer_soundtrack")
                    + "), and an unorderable single and Various Artists compilation give the "
                    "single ("
                    + _link("album_choice_unordered_single_compilation")
                    + "). A single before a soundtrack of edits takes the full version ("
                    + _link("album_choice_soundtrack_edit_single")
                    + "), and a soundtrack edit takes its B-side single, its parent ("
                    + _link("album_choice_edit_b_side_parent")
                    + ")."
                ),
                DocText(
                    "<b>A soundtrack song on the act's own albums.</b> The act's album edition "
                    "after a soundtrack debut is proposed ("
                    + _link("album_choice_va_original_album_edition")
                    + "), but a soundtrack song an album added only on a reissue keeps the "
                    "soundtrack ("
                    + _link("album_choice_reissue_soundtrack_song")
                    + "). A soundtrack original and its acoustic or live re-recording take their "
                    "own albums ("
                    + _link("album_choice_soundtrack_rerecording")
                    + "). A soundtrack mix close to the album version takes the album it is "
                    "closest to ("
                    + _link("album_choice_near_match_mix")
                    + "), and the closest album version counts when the album titles it a remix ("
                    + _link("album_choice_near_match_remix_title")
                    + "). A score cue keeps its Various Artists song soundtrack over the "
                    "composer's later score album ("
                    + _link("album_choice_score_cue_soundtrack")
                    + "), and a BBC recording first on a soundtrack takes the act's BBC album "
                    "within a year, else the soundtrack ("
                    + _link("album_choice_bbc_session_soundtrack")
                    + ")."
                ),
                DocText(
                    "<b>Various Artists copies as evidence.</b> An approved copy on a Various "
                    "Artists compilation is no evidence of the original ("
                    + _link("album_choice_va_library_copy_evidence")
                    + "), and a classical excerpt kept only by such a copy waits until its "
                    "original recording is matched ("
                    + _link("album_choice_classical_va_copy")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "the single, edition and collection rules",
            (
                DocText(
                    "<b>Singles and their later albums.</b> An unorderable single and hits "
                    "collection give the single ("
                    + _link("album_choice_unordered_single_hits_collection")
                    + "). An album released before its single is the album ("
                    + _link("album_choice_album_before_single")
                    + "). A remix album is a remix single's later album ("
                    + _link("album_choice_remix_album")
                    + "). A long version takes its first release ("
                    + _link("album_choice_long_version")
                    + "); on the act's same-year LP and a 12-inch single, it takes the LP ("
                    + _link("album_choice_long_version_lp")
                    + "). A re-release single that introduced a new mix keeps its date ("
                    + _link("album_choice_new_mix_rerelease")
                    + ")."
                ),
                DocText(
                    "<b>Hits collections.</b> A brand-new song on the act's hits collection "
                    "takes it ("
                    + _link("album_choice_hits_collection_debut")
                    + "), and a take only on a hits collection's bonus disc takes that edition "
                    "and disc ("
                    + _link("album_choice_hits_bonus_disc")
                    + "). A radio edit takes the collection that added the track later ("
                    + _link("album_choice_radio_edit_collection")
                    + "), only when the collection carries the same edit: a radio edit is a "
                    "recording of its own ("
                    + _link("album_choice_radio_edit_recording")
                    + "). An album of the act's earlier themes is the act's album ("
                    + _link("album_choice_themes_collection")
                    + ")."
                ),
                DocText(
                    "<b>Editions.</b> A bonus-track album does not count ("
                    + _link("album_choice_bonus_track_album")
                    + "). A song only on a foreign edition takes it ("
                    + _link("album_choice_foreign_edition_album")
                    + "), and a B-side first on a bonus disc takes that special edition ("
                    + _link("album_choice_bonus_disc_b_side")
                    + "). Of a debut's editions in two countries, the act's own country's edition "
                    "counts ("
                    + _link("album_choice_debut_edition_country")
                    + "). An edition another rule names that carries another recording than the "
                    "file yields to the file recording's own first release ("
                    + _link("album_choice_edition_recording")
                    + "). An outtake first on a remaster takes the album with its original date ("
                    + _link("album_choice_remaster_outtake_date")
                    + ")."
                ),
                DocText(
                    "<b>Debuts, demos and showcases.</b> An act's debut LP titled as a best-of is "
                    "its album ("
                    + _link("album_choice_debut_best_of_album")
                    + "), and so is a debut LP of collected singles ("
                    + _link("album_choice_debut_singles_collection")
                    + "). An independent debut that a major-label album with the same recordings "
                    "replaced is the original album ("
                    + _link("album_choice_independent_debut")
                    + "). An act's demo album counts unless a later album replaces it ("
                    + _link("album_choice_demo_album")
                    + "). A label showcase credited to a group name is the group's album ("
                    + _link("album_choice_showcase_group_album")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "the date and track-number rules",
            (
                DocText(
                    "<b>Dates in detail.</b> An album change never keeps the replaced album's "
                    "date: with a disputed date it writes the year a catalog corroborates, or "
                    "waits for Review. Album dates compare at the precision both share: a "
                    "year-only “2003” is not earlier than “2003-04-15”, so a precise date of the "
                    "same year comes first (Kelly Clarkson “Miss Independent” is on “Thankful”, "
                    "2003-04-15, not “Breakaway”, which one mis-dated edition dates “2003”). An "
                    "album's original date is its earliest official release: a promotional "
                    "sampler, bootleg or pseudo-release counts only when no official release is "
                    "dated (Ne-Yo's “In My Own Words” is 2006-02-27, not its promotional "
                    "sampler's “2005”)."
                ),
                DocText(
                    "<b>Date rules.</b> MusicBrainz comes first when dates disagree ("
                    + _link("album_choice_date_source_order")
                    + "), but only when its date looks plausible ("
                    + _link("album_choice_implausible_musicbrainz_date")
                    + "). An uncontradicted fuller date is kept ("
                    + _link("album_choice_uncontradicted_precise_date")
                    + "). A song added on a later main edition takes the original album's date ("
                    + _link("album_choice_later_main_edition_date")
                    + "), and the original LP's year stays when the catalog lists only a later "
                    "CD ("
                    + _link("album_choice_reissue_only_catalog_date")
                    + "). Approved fingerprint twins lend their decision ("
                    + _link("album_choice_twin_decision_lead")
                    + ") and precise date ("
                    + _link("album_choice_twin_precise_date")
                    + ")."
                ),
                DocText(
                    "<b>Originals and re-recordings.</b> The original the tag year dates leads "
                    "over a re-recording ("
                    + _link("album_choice_tag_year_original")
                    + "). A stereo copy of a song first released before stereo is held as a "
                    "re-recording ("
                    + _link("stereo_rerecording_signal")
                    + ", "
                    + _link("stereo_era_first_year")
                    + "), and a film's premiere dates no soundtrack ("
                    + _link("album_date_film_premiere")
                    + ")."
                ),
                DocText(
                    "<b>Track numbers.</b> An original's track number comes from its original "
                    "edition ("
                    + _link("album_choice_track_position_edition")
                    + "); when the original editions number the song differently, no track number "
                    "is written (" + _link("album_choice_track_position_ambiguous") + ")."
                ),
            ),
        ),
        DocCollapsible(
            "the credit, spelling and title rules",
            (
                DocText(
                    "<b>Duets and solo singles.</b> A duet takes the credited primary artist's "
                    "album ("
                    + _link("album_choice_duet_album")
                    + ") and keeps the release's credit order ("
                    + _link("album_choice_duet_credit_order")
                    + "); otherwise the next credited artist's album counts, in credit order ("
                    + _link("album_choice_duet_credited_artist_album")
                    + "). A same-day duet takes the album of the artist its single credits first ("
                    + _link("album_choice_same_day_duet_albums")
                    + "). A member's solo single tagged as the band takes the soloist ("
                    + _link("album_choice_solo_single_band_tag")
                    + ")."
                ),
                DocText(
                    "<b>Artist names.</b> The credited name stays, not the actual performer ("
                    + _link("album_choice_credited_name")
                    + "). The band's preferred spelling wins ("
                    + _link("artist_name_preferred_spellings")
                    + "), and an act billed shorter than its Plex artist keeps the release's "
                    "billing ("
                    + _link("artist_name_release_billing")
                    + "). An approved credit is written in the Library's spelling of the act ("
                    + _link("approved_credit_spelling")
                    + "): Tony! Toni! Toné!, not a second Plex artist Tony Toni Tone."
                ),
                DocText(
                    "<b>Album artists.</b> An artist album's album artist is the release's own "
                    "credit ("
                    + _link("album_artist_joint_track_credit")
                    + "), and a joint album's is the whole joint credit ("
                    + _link("album_artist_joint_album")
                    + "). A single split between two acts keeps each track's act ("
                    + _link("album_artist_split_single")
                    + "). The album artist is the plain name, without an accompaniment credit ("
                    + _link("album_artist_accompaniment_credit")
                    + "). An artist album left as Various Artists takes the release's credit ("
                    + _link("album_artist_various_on_artist_album")
                    + "). A reviewer's own album artist is written as given ("
                    + _link("manual_value_convergence")
                    + "); otherwise an album artist converges only within one act ("
                    + _link("album_artist_convergence_scope")
                    + ") and in the preferred-spelling order ("
                    + _link("album_artist_convergence_spelling")
                    + ")."
                ),
                DocText(
                    "<b>Spelling a credit.</b> With “primary only”, Full Auto treats a dropped "
                    "“feat.” guest as the setting's choice, not a re-credit. Filename-safe "
                    "look-alike punctuation (a one-dot leader for “.”, a ratio sign for “:”) is "
                    "written with the real character whenever a file is written. A researched "
                    "title, artist, album or album artist that only drops the file's diacritics "
                    "(“Yael Naim” for “Yael Naïm”, “Motorhead” for “Motörhead”) keeps the file's "
                    "spelling on every route and in the Review suggestion; adding missing "
                    "diacritics (“Céline” for “Celine”) is written. The file's spelling also "
                    "stays for an artist credit that only drops the file's leading or trailing "
                    "punctuation (“.38 Special” researched as “38 Special”; the one-dot leader is "
                    "repaired, not dropped), and for a title that only loses information: "
                    "all-lowercase, or without some of its spaces or punctuation (“exhale(shoop "
                    "shoop)” for “Exhale (Shoop Shoop)”); title case, typographic apostrophes and "
                    "added punctuation are written. When Full Auto keeps the file's release, a "
                    "researched credit that names the same act otherwise (“The Supremes” as "
                    "“Diana Ross and The Supremes”, “P!Nk” as “Pink”, “Matchbox 20” as “Matchbox "
                    "Twenty”) is written only when that release carries it: the album artist tag, "
                    "or a proposal of the file's own album. A reviewer's spelling that differs "
                    "only by case, an apostrophe or an ellipsis is written once decided ("
                    + _link("write_display_only_spelling")
                    + ")."
                ),
                DocText(
                    "<b>Titles.</b> A proposal's album title is its release's own ("
                    + _link("album_title_source")
                    + "), as printed on the original edition ("
                    + _link("album_title_original_edition")
                    + "), and album spellings follow the Library's majority ("
                    + _link("approved_album_spelling")
                    + "). Another region's written title and a reissue's best-known title are "
                    "kept ("
                    + _link("album_choice_regional_title")
                    + ", "
                    + _link("album_choice_retitled_reissue")
                    + "); a regional title follows its library twin only when confirmed ("
                    + _link("album_choice_regional_twin_title")
                    + "). A title repeated inside one album or show is numbered on its later "
                    "copies, “(2)”, “(3)” (" + _link("title_repeat_suffix") + ")."
                ),
            ),
        ),
        DocCollapsible(
            "approved copies and the contradictions audit",
            (
                DocText(
                    "Approved copies a later decision contradicts are rewritten in a follow-up "
                    "after confirmation ("
                    + _link("approved_copy_contradictions")
                    + "). The approved-contradictions audit reads MusicBrainz's stored release "
                    "facts, never the Library's majority ("
                    + _link("approved_contradictions_evidence")
                    + "), and pairs two approved copies as one recording only by a direct "
                    "aligned fingerprint match ("
                    + _link("approved_contradictions_identity")
                    + "). It leaves an approved copy inside a complete album rip intact ("
                    + _link("approved_copy_album_rips")
                    + "), writes an approved copy 4-6 s longer than its twin with no fingerprint "
                    "match as a radio or tape rip ("
                    + _link("approved_longer_copy_no_fingerprint")
                    + "), and keeps both of two approved regional twins whose editions differ, "
                    "while one edition under two titles follows the original edition ("
                    + _link("approved_regional_twins")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "rule conflicts and their precedence",
            (
                DocText(
                    "Each decision has one precedence (the recording before an edition, the "
                    "preferred spelling before the release billing before the Plex name, ...). "
                    "Settings &gt; Albums and releases &gt; Rule conflicts lists every pair "
                    "of rules the "
                    "settings let disagree and the winner, and Save refuses rules without a "
                    "winner ("
                    + _link("rule_conflict_updates")
                    + "). Decisions record both rules ("
                    + _link("rule_conflict_evidence")
                    + "); Settings and Review name each rule by its "
                    "Settings label. The automation interfaces (the rule conflicts list, the "
                    "evidence records) name each rule the same way, with its setting key."
                ),
                DocText("Preview the effect of a rule change to find decisions it affects."),
            ),
        ),
        DocCollapsible(
            "the conductor of a recording",
            (
                DocText(
                    "Two performances of a work can have different conductors. Turn on "
                    + _link("fill_missing_conductor")
                    + " to add one name to an empty field. In Apply, check the name on the "
                    "recording you approved. The preview shows any different spelling in "
                    "the credit. If another field already names a conductor, the preview "
                    "identifies the field and BeatNeat keeps its value."
                ),
                DocText(
                    "Check the recording in Review for two conductors, a guest or assistant "
                    "conductor, a partial performance or a medley. Two linked works also need "
                    "Review, even when MusicBrainz does not mark the recording as a medley. "
                    "For two spellings of the same conductor, choose one in Artist name spellings."
                ),
                DocText(
                    "Full Auto leaves this field alone. For finished songs, use Fill in "
                    "Library. For a Full Auto choice, the fingerprint or the position on the "
                    "approved release must identify the exact recording. Tick <b>Only songs I "
                    "approved myself</b> to skip those conductors. Check songs without a "
                    "linked work too. Some may be songs with an orchestra."
                ),
                DocText(
                    "Apply and Fill use saved research. An older list of performers may lack "
                    "their roles. Check "
                    + _link("credit_model_work_lookups")
                    + " before Deep Research. Choose full backups for Undo."
                ),
            ),
        ),
        DocCollapsible(
            "the orchestra and soloists of a recording",
            (
                DocText(
                    "Turn on "
                    + _link("fill_missing_orchestra")
                    + " and "
                    + _link("fill_missing_soloists")
                    + " to add them the same way as the conductor: from the approved "
                    "recording's saved MusicBrainz credits, only to empty fields, with the same "
                    "recording proof for Full Auto approvals and the same Only songs I "
                    "approved myself."
                ),
                DocText(
                    "A soloist is written with the instrument or voice, such as Ana Vale "
                    "(violin). Only a classical recording gets soloists: one with a conductor "
                    "or an orchestra, or a work by a classical composer. Choirs, bands and "
                    "other groups are left out. MP3 files with "
                    "ID3v2.3 tags get no soloists, because that version has no field for "
                    "musician credits. Two orchestras, a partial performance or a medley "
                    "need Review."
                ),
            ),
        ),
        DocCollapsible(
            "reviewer values in detail",
            (
                DocText(
                    "<b>Approve Values.</b> A song whose first album appearance is a hits album, "
                    "a 78 rpm single or a soundtrack single can be approved with the reviewer's "
                    "own values: Review &gt; Approve &gt; <b>Approve with my values…</b> (or "
                    "approving values through automation) records the edited fields with a "
                    "required evidence note as a manual approval. Untouched fields keep the "
                    "file's values; Apply and Full Auto write it, and no album recheck replaces "
                    "it. <b>Keep the release context of the selected candidate</b> "
                    "keeps that candidate's MusicBrainz "
                    "release so the album's Cover Art Archive covers can still be offered; your "
                    "values are still the ones written."
                ),
                DocText(
                    "<b>Without research.</b> A track that was never identified needs no "
                    "research pass first: "
                    + _link("approve_values_without_research")
                    + " (default on) records a minimal manual identification run (no research, "
                    "no provider request) and Library processing leaves the approved track alone "
                    "until it is written. Full Auto writes such an approval even when fpcalc "
                    "cannot fingerprint the audio (a 0.5-second test tone), as long as the file "
                    "is readable (an untagged file with a current audit of pass or attention "
                    "counts)."
                ),
                DocText(
                    "<b>Clearing fields and second approvals.</b> A reviewer's values may clear "
                    "a stale date, genre, track or disc ("
                    + _link("reviewer_values_clear")
                    + "). A second approval of one file with other values a few seconds after "
                    "the first is flagged (" + _link("approval_conflict_seconds") + ")."
                ),
            ),
        ),
        DocTable(
            ("Policy marker", "Effect"),
            (
                ("Later remake (10+ years after another recording)", "Marked; -0.35 rank"),
                ("Re-recording (5+ years after the act's first release)", "Marked; review-only"),
                (
                    "Live or remix source album (also a live album only an album search shows, "
                    "unless the fingerprint names the proposed recording; or a recording the "
                    "fingerprint names on it, which the proposed recording must then match in "
                    "fingerprint score)",
                    "Never gets a studio album automatically",
                ),
                (
                    "Bonus track (the album's standard edition lacks it)",
                    "Marked; never automatic",
                ),
                (
                    "Soundtrack debut before the artist album",
                    "Album proposed; marked; Full Auto keeps the file's soundtrack",
                ),
                (
                    "Catalog date conflict / uncorroborated precision",
                    "Moderate evidence: the same album keeps its date; an album change writes "
                    "the corroborated year or waits for Review",
                ),
                (
                    "Research title adds, drops or replaces words",
                    "The file's title is kept unless the filename spells the research title; "
                    "a dropped year or album-version label and a small spelling fix are written",
                ),
                (
                    "Research title drops a medley's second song",
                    "On a file materially longer than the proposal, the file's title is kept "
                    "even when the filename spells only the shorter title",
                ),
                ("Catalog album predates the recording by 3+ years", "Stays in Review"),
                (
                    "Album dated 4+ years before the act's own single of the song, on one "
                    "uncorroborated release",
                    "Marked; ranks below the song's other albums; never automatic",
                ),
                (
                    "The act's hits or career collection typed Album: its tracks mostly released "
                    "2+ years earlier, or spanning many years",
                    "Marked; ranks below an earlier release of the song; never automatic",
                ),
                (
                    "A part of the act's same-year album issued apart: its title plus a "
                    "subtitle or disc number (“Wheels of Fire: In the Studio”)",
                    "Marked; ranks below that album, whose recording research opens; never "
                    "automatic",
                ),
                (
                    "Another recording of the song by the act, same title, within 2 s, on an "
                    "earlier album",
                    "Research opens it; the later album is marked and ranks below the earlier "
                    "one; never automatic",
                ),
                (
                    "A recording the file's fingerprint names, by the act (also as “The Jimi "
                    "Hendrix Experience” for “Jimi Hendrix”), with the file's length, on an "
                    "earlier album",
                    "The later album is marked and ranks below it; never automatic. Research "
                    "proposes that album when the recording's credit agrees with the file",
                ),
            ),
            stretch=(3, 2),
        ),
        _links(
            "original_album_policy",
            "featured_artist_policy",
            "featured_artist_join_style",
            "research_punctuation",
            "artist_name_canonical_source",
            "approved_credit_spelling",
            "fill_missing_sort_names",
            "fill_missing_song_artists",
            "song_artists_id3v24",
            "artist_names_alphabet",
            "fill_missing_conductor",
            "fill_missing_orchestra",
            "fill_missing_soloists",
            "album_change_track_numbers",
            "approve_values_without_research",
            "review_garbled_letters",
            "naming_template",
            "filename_max_characters",
            "filename_max_utf8_bytes",
        ),
        # Full Auto -------------------------------------------------------------------------
        DocHeading("Full Auto decisions", "automation", "business-logic/full-auto"),
        DocCallout(
            "warning",
            "What Full Auto needs",
            _link("full_auto_processing_enabled")
            + ", "
            + _link("online_lookup_enabled", "Network privacy (online lookup)")
            + ", "
            + _link("embed_artwork")
            + " and a "
            + _link("backup_directory")
            + ". The Full Auto page lists any missing settings. The desktop also needs "
            "full file backups for Undo.",
        ),
        DocDiagram(
            "full-auto-gates",
            "Full Auto decision gates",
            "Settings gate, source health, evidence preparation, safeguards and the identity "
            "guard come first; the evidence tier then decides between writing, confident "
            "fields, Review and unresolved.",
        ),
        DocDiagram(
            "full-auto-fields",
            "Fields written by each Full Auto route",
            "Strong evidence writes every field. Moderate evidence writes only the proven "
            "fields when Moderate evidence is set to write confident fields.",
        ),
        DocTable(
            ("Outcome", "Meaning"),
            (
                ("Applied", "The verified transaction committed."),
                ("No Changes", "Tags and filename already match; Plex may still be reconciled."),
                (
                    "Provider Retry Queued",
                    "A provider outage; the retry is scheduled (while research runs or a retry "
                    "of the current research is pending).",
                ),
                (
                    "Manual Release Review",
                    "Evidence exists but release authority is unproven, or Full Auto declined "
                    "the track; the item's reason says why.",
                ),
                ("Unresolved After Complete Research", "No candidate survived every path."),
                ("Source Recovery Required", "The source failed health checks; restore it."),
                ("Filename Review Required", "The naming preflight found a conflict."),
                ("Verified correct as is", "A consistent album folder was left unchanged."),
                (
                    "Kept as reviewed / Held by a reviewer",
                    "A reviewer's keep or hold decision governs the track; nothing is written.",
                ),
                (
                    "Reviewer decision written / pending / stale",
                    "The decision is already in the file; the release it names is not offered "
                    "yet; or it no longer fits and waits for you.",
                ),
                (
                    "Cover Held (store graphic)",
                    "The best cover of a single from before 1970 is a store graphic and the "
                    "store-graphic setting holds the whole track: nothing is approved or "
                    "written until you choose a cover.",
                ),
            ),
            stretch=(2, 5),
        ),
        bullets(
            "Decisions and writes run one track at a time in selection order; evidence is "
            "prepared ahead in waves of 12-48 tracks.",
            "A preview binds each source's path, size, time and SHA-256 plus the naming, "
            "policy, artwork-size, backup and truncated-frame settings; execute must present "
            "the same confirmation ID.",
            "A reviewer decision recorded for a track comes first: a keep or a hold writes "
            "nothing, a decision for a release or for your own values is written as it stands, "
            "and a decision that no longer fits is never written again.",
            "No automatic write keeps a chart or promo compilation as the album, and a Various "
            "Artists original whose tags already name its release is Verified correct as is.",
            "A byte-identical copy of a file whose reviewed metadata was written follows that "
            "twin, when the twin's values are real and describe the copy's own version.",
            "Artwork is embedded only from allowlisted catalog sources, only when the file has "
            "no cover or its album changes, and never on a kept album, unless a reviewer chose "
            "the cover.",
            "A readable track that fpcalc cannot fingerprint is written only when a reviewer "
            "approved it manually and nothing else about the file is unhealthy; an automatic "
            "approval leaves it Source Recovery Required.",
            "A file that changed since it was inventoried is scanned again before the health "
            "check and before research instead of being called unreadable; a file that cannot "
            "be read is still set aside, and one whose write still needs recovery is left for "
            "Activity.",
            "Full Auto leaves for Review a file whose header length disagrees with its audio ("
            + _link("full_auto_unreliable_header_duration")
            + "), a proposal matched only on a placeholder title such as Track01 ("
            + _link("full_auto_placeholder_title")
            + "), a file name of several parts that names neither the act nor the song, and "
            "does not take its catalog route for a proposal the file's fingerprint does not "
            "name (" + _link("full_auto_fingerprint_disagrees_release") + ").",
        ),
        DocCollapsible(
            "reviewer decisions and selectable logic",
            (
                DocText(
                    "<b>Reviewer decisions.</b> A reviewer decision recorded for a track comes "
                    "first ("
                    + _link("reviewer_decisions_in_full_auto")
                    + "): a keep (the current tags are right) is Kept as reviewed and a hold is "
                    "left alone, nothing written; a decision for a MusicBrainz release (by its "
                    "release id, not a candidate id, so new research does not lose it) or for "
                    "your own values becomes the track's manual approval on its current research "
                    "and is written as it stands; a decision already written that the file still "
                    "carries is not written again; a release you rejected is never proposed or "
                    "approved automatically."
                ),
                DocText(
                    "<b>Stale decisions.</b> A decision that no longer fits (the audio changed, "
                    "the kept tags changed, research no longer offers the release, the written "
                    "values are gone, as after an Undo) is stale and never written again. By "
                    "default the track takes Full Auto's ordinary route and the decision is "
                    "reported stale; the setting can also flag the track or hold it ("
                    + _link("reviewer_decision_stale_route")
                    + "). Decisions belong to the track, follow the file through renames, and a "
                    "former path still names it."
                ),
                DocText(
                    "<b>Selectable logic.</b> Whether a live or remix source keeps its tags ("
                    + _link("full_auto_keep_live_remix_sources")
                    + "), how many tracks of one album make a folder that settles a held track "
                    "as Verified correct as is ("
                    + _link("full_auto_album_folder_min_tracks")
                    + "), whether a pending reviewer decision is an attention item ("
                    + _link("reviewer_decision_pending_attention")
                    + "), and what Full Auto does with a pre-1970 single's store graphic ("
                    + _link("full_auto_store_graphic_cover")
                    + ") are settings."
                ),
            ),
        ),
        DocCollapsible(
            "compilations and Various Artists originals",
            (
                DocText(
                    "<b>No automatic compilation albums.</b> No automatic write keeps a chart or "
                    "promo compilation ("
                    + _link("full_auto_hold_compilation_albums")
                    + ", on by default): the automatic, confident and identity routes never "
                    "write or keep a chart, promo or DJ series (Promo Only, Now That's What I "
                    "Call..., Billboard, Hits of..., Totally Hits, Kidz Bop, Ministry of Sound, "
                    "Top of the Pops, Jukebox Hits, Dance Mix USA, DJ mixes) or a Various Artists "
                    "compilation research did not prove original as the album, nor change the "
                    "album while the series' generic sleeve stays embedded; the track is held "
                    "for Review and never closed as verified. An automatic single-as-album write "
                    "needs research's proof that no album carries the song ("
                    + _link("full_auto_single_album_proof")
                    + "). Your own approvals are written as they stand."
                ),
                DocText(
                    "<b>Various Artists originals verified as is.</b> A Various Artists original "
                    "whose tags already name its Review or rank-1 candidate's release is "
                    "Verified correct as is ("
                    + _link("full_auto_verify_va_originals")
                    + "): look-alike punctuation (U+2236 for ':'), quotes, case and Vol./Volume "
                    "are folded and the date may be one day from the candidate's original date, "
                    "or the same year when either has only a year."
                ),
            ),
        ),
        DocCollapsible(
            "copies that follow their written twin",
            (
                DocText(
                    "<b>The written twin.</b> A byte-identical copy of a file whose reviewed "
                    "metadata was written follows that twin: research proposes exactly the "
                    "values written to it (provider <code>written-twin</code>, no provider "
                    "request), and Full Auto writes them with the twin's cover when the twin's "
                    "cover was replaced by a catalog image. A twin's write that was undone or "
                    "rewritten since, a copy's own manual decision or keep, and a twin Full Auto "
                    "approved under other album or credit settings leave the copy for Review."
                ),
                DocText(
                    "<b>Real values only.</b> A twin Full Auto approved itself is followed only "
                    "when its written title, artist, album and album artist look like real "
                    "values: a barcode or catalog number, a placeholder, a path or the file's own "
                    "name leaves the copy for Review, naming the field and why. A reviewer's twin "
                    "is followed as it stands."
                ),
                DocText(
                    "<b>The copy's own version.</b> Such a twin is also followed only when its "
                    "written title and album keep the copy's own version: a copy whose album, "
                    "title or file name names a live, remix, edit, acoustic or similar version, "
                    "or whose album research found to be a live or remix release, is left for "
                    "Review when the twin's values describe another version; and a date the "
                    "twin's write kept from the file that is later than the album's first release "
                    "is a doubtful value."
                ),
            ),
        ),
        DocCollapsible(
            "the covers Full Auto embeds",
            (
                DocText(
                    "<b>Reviewed covers.</b> A cover a reviewer chose replaces "
                    "a kept album's cover too. A reviewed cover that is not embedded (the release "
                    "was kept, the image is gone or changed, the provider is not allowed, the "
                    "download failed, the track was held) needs attention and says why."
                ),
                DocText(
                    "<b>Pre-reviewed covers.</b> A cover chosen in an artwork pre-review is "
                    "embedded when that pre-review, or the pre-review of a same-album track of "
                    "the batch, offered it, even after its previews are no longer held; a cover "
                    "nothing offers is left out and the warning names every search that was "
                    "checked."
                ),
                DocText(
                    "<b>Size.</b> Reviewed covers have a preferred minimum size ("
                    + _link("reviewed_cover_min_pixels")
                    + ", 300 pixels on the short side): the writer takes the largest rendition "
                    "of the same image first. A smaller cover is embedded when nothing larger "
                    "was offered, because smaller art is better than none ("
                    + _link("reviewed_cover_below_minimum")
                    + "); it is reported and marked for a later upgrade, and refused when a "
                    "larger front was offered. A Discogs thumbnail is replaced by the full image "
                    "of the same picture when a discovery offered it ("
                    + _link("reviewed_cover_discogs_full_size")
                    + "), and a Discogs pin whose bytes the image proxy serves differently to the "
                    "tool is checked as the reviewer downloaded it ("
                    + _link("reviewed_cover_discogs_same_url")
                    + ")."
                ),
            ),
        ),
        _links(
            "full_auto_processing_enabled",
            "confirm_full_auto_processing",
            "full_auto_album_move_undo",
            "full_auto_media_server_history",
            "full_auto_cue_sheets",
            "full_auto_moderate_evidence",
            "full_auto_reviewed_metadata",
            "full_auto_reviewed_cover_on_held_tracks",
            "full_auto_reviewed_cover_store",
            "full_auto_reviewed_cover_retry",
            "full_auto_verify_va_originals",
            "full_auto_hold_compilation_albums",
            "full_auto_single_album_proof",
            "reviewed_cover_min_pixels",
            "reviewed_cover_below_minimum",
            "reviewed_cover_discogs_full_size",
            "reviewed_cover_discogs_same_url",
            "reviewed_cover_reencoded_pin",
            "reviewed_cover_caa_rendition_fallback",
            "reviewed_cover_caa_large_original",
            "cover_retry_verification",
            "full_auto_fingerprint_disagrees_release",
            "full_auto_unreliable_header_duration",
            "full_auto_placeholder_title",
            "duration_mismatch_hold",
            "reviewer_decisions_in_full_auto",
            "reviewer_decision_stale_route",
            "reviewer_decision_pending_attention",
            "reviewer_decision_covers_in_full_auto",
            "reviewer_decisions_close_research",
            "full_auto_cover_only_without_candidate",
            "full_auto_quarantine_compilation_folder_art",
            "full_auto_keep_live_remix_sources",
            "full_auto_album_folder_min_tracks",
            "full_auto_store_graphic_cover",
            "full_auto_store_graphic_album_change",
            "embed_artwork",
            "backup_directory",
            "truncated_frame_handling",
            "duration_header_handling",
        ),
        # Write transaction ----------------------------------------------------------------
        DocHeading("Write transaction, backups and Undo", "backup", "business-logic/write"),
        DocDiagram(
            "write-transaction",
            "Verified write transaction",
            "Authorize, revalidate, check capacity, back up, stage, guard the audio payload, "
            "promote without replacement, verify, commit, then keep or release the backup.",
        ),
        DocTable(
            ("", "Full file backup (default)", "Database history only"),
            (
                ("Verified backup during the write", "Yes", "Yes (temporary)"),
                ("Backup kept after commit", "Yes, until manual cleanup", "When needed for Undo"),
                ("File Undo", "Yes, restart-safe", "Yes, from saved tags and covers or a copy"),
                ("Truncated-frame repair Undo", "Yes", "Yes, the whole original stays"),
                ("Disk use", "Grows with every write", "Depends on the changes"),
            ),
            caption="Settings > Backups and recovery > Backups and Undo > Backup strategy.",
            stretch=(3, 3, 3),
        ),
        DocDiagram(
            "truncated-frame",
            "Truncated final MP3 frame",
            "A cut-short final frame fails the integrity check. The Safety setting chooses "
            "repair (trim only that frame), write tags as-is, or skip.",
        ),
        bullets(
            "Capacity: " + _link("recovery_limit_mode") + " blocks a write whose projected "
            "backups exceed "
            + _link("recovery_max_file_count")
            + " or "
            + _link("recovery_max_bytes")
            + "; "
            + _link("recovery_min_free_percent")
            + " only warns.",
            "Proposed limit: the recovery folder's usage plus "
            + _link("recovery_limit_proposal_share_percent")
            + " of the volume's free space beyond the low-disk reserve, rounded down; never all "
            "the free space, and the current usage when there is no headroom. A saved limit "
            "above it is allowed with a warning (a stronger one beyond what the volume could "
            "hold); "
            + _link("recovery_limit_sizing")
            + " can make each check enforce the proposal instead. A refusal names the need, the "
            "limit and the proposal; the planned batches' previews forecast which batches the "
            "limit would refuse.",
            "Backups are never deleted automatically. "
            + _link("backup_retention_days")
            + " sets the age used by the manual cleanup "
            "preview; Clear all backups needs its own confirmation.",
            "Bulk Apply writes up to 256 songs at once. A stop can keep completed changes. "
            "Undo of a whole batch needs all the backups and restores files in reverse order.",
            "Full Auto can write approved tags, filename and cover together. When it keeps the "
            "backup, Undo restores all three.",
            "A standardized name another file already holds is never taken: the file keeps its "
            "name, and Apply, Bulk Apply and Full Auto name the other file and whether it is a "
            "byte-identical copy, the same audio with other tags or other audio. Neither file is "
            "changed.",
            "<b>A write never changes what it does not manage</b>: every tag value it does not "
            "manage must be exactly as before, or nothing is written and the field is named.",
            "A damaged source (a failed integrity check with damage other than a truncated final "
            "frame) is never written automatically, and Review &gt; Damaged sources lists it.",
            _link("apply_changes_immediately") + " can skip the usual desktop Apply or Rename "
            "question. An explicit field removal still asks and keeps a backup. File Undo "
            "depends on the retained backups.",
        ),
        DocCollapsible(
            "what a write keeps, sets and records",
            (
                DocText(
                    "<b>Values a write does not manage.</b> Before the new file replaces the old "
                    "one, every tag value the write does not manage (comments, lyrics, ISRCs, "
                    "labels, ratings, ReplayGain, pictures, application data, in every format) "
                    "must be exactly as before; otherwise nothing is written and the field is "
                    "named. A cover write replaces only the front cover and keeps back covers, "
                    "booklets and artist photos; several values of a tag stay several values. A "
                    "write keeps every genre of a file with several when its first genre stays "
                    "the genre, and it never copies the ID3v1 comment into the ID3v2 tag."
                ),
                DocText(
                    "<b>Credits.</b> A write keeps the credits it does not change: a composer, "
                    "producer or label it sets to the file's own value stays exactly as the file "
                    "has it, and a new producer replaces only the producer entries, so engineer, "
                    "mix and other credits stay (checked on the staged copy before it replaces "
                    "the file)."
                ),
                DocText(
                    "<b>MusicBrainz release ids.</b> A write that sets the album keeps the file's "
                    "MusicBrainz release ids true: the MusicBrainz release research chose is "
                    "written (the former release's barcode, catalog number and release track "
                    "removed); an album change without one removes the former release's ids and "
                    "keeps the recording; an unchanged album keeps them. The ids are part of the "
                    "verified write and of Undo. Library &gt; Release IDs repairs files whose "
                    "release ids an earlier write left stale."
                ),
                DocText(
                    "<b>Compilation frames.</b> An album write aligns the original date and "
                    "clears the compilation flag and a Various Artists sort a compilation rip "
                    "left ("
                    + _link("album_write_original_frames")
                    + "), and a dateless album write clears the compilation frames too ("
                    + _link("album_frames_without_date")
                    + "). library.stale_frames.rewrite rewrites the stale compilation frames that "
                    "earlier writes left; after its Plex refresh, the same-folder album splits "
                    "the check confirms are consolidated ("
                    + _link("stale_frames_rewrite_consolidate")
                    + "). A tranche frames_only row is written only when its Apply preview "
                    "changes nothing but the compilation and original-date frames (else it is "
                    "skipped with the value Apply would write), and the write keeps its backup "
                    "so Undo can restore it (" + _link("frames_only_backup") + ")."
                ),
                DocText(
                    "<b>Recorded tags and the credits audit.</b> "
                    + _link("journal_tag_before_state")
                    + " can record earlier tag values in Activity's journal. Very long values "
                    "have only a fingerprint and entries that do not fit are left out. Undo "
                    "needs the file backup. The credits audit "
                    "(Library &gt; Credits) finds credits earlier writes "
                    "dropped, from the recorded tags, a kept backup or a byte-identical copy, and "
                    "its confirmed repair writes them back exactly. It plans only what the writer "
                    "can store and read back exactly (an iTunes comment whose last value is empty "
                    "is written as UTF-16 in an ID3v2.3 tag; anything no encoding stores stays "
                    "joined and is named not repaired, with what it means and what to do). It "
                    "also restores genres an old save joined with “/”, joined values up to "
                    "32,768 characters and an emptied ID3v1 comment ("
                    + _link("credits_restore_genres")
                    + ", "
                    + _link("credits_restore_id3v1_comment")
                    + ")."
                ),
                DocText(
                    "<b>Copied comments.</b> Tools &gt; Copied comments (library.comment_frames) "
                    "removes the 'COMM:ID3v1 Comment:eng' frames that earlier writes copied from "
                    "the ID3v1 trailer, only where evidence of the file before the tool's writes "
                    "has no such frame and only while the trailer still holds the comment ("
                    + _link("comment_frames_restore_trailer")
                    + " writes an emptied comment back first)."
                ),
            ),
        ),
        DocCollapsible(
            "previews, rehearsals and path checks",
            (
                DocText(
                    "<b>Rehearsed writes.</b> "
                    + _link("rehearse_tag_writes")
                    + " makes repair and unification previews rehearse each MP3/MP2 tag write "
                    "in memory: a file whose staged copy would fail is refused in the preview "
                    "(not writable staging, predicted) instead of at execute. A single Apply "
                    "(before its confirmation) and Full Auto (each track before its first write) "
                    "are rehearsed too. "
                    + _link("isolate_failure_class")
                    + " leaves out, with the first file refused for an exact value, every other "
                    "file whose plan writes that value, so one pattern cannot use up the "
                    "isolation rounds."
                ),
                DocText(
                    "<b>Path checks.</b> Every path a write creates is checked before the write "
                    "starts: its new name, new folders, staged copy, backup and the rollback and "
                    "Undo copies, against the file systems' name limits (255 UTF-8 bytes on a "
                    "Linux NAS, 255 UTF-16 characters on NTFS) and, per "
                    + _link("path_length_limit")
                    + ", the 259-character Windows path limit. A file that fails is refused in "
                    "the preview (not writable path), never in the middle of a batch. Every copy "
                    "a write creates beside a file bounds its own name (the file's stem is "
                    "shortened, never the operation id), and a rendered name is limited by "
                    + _link("filename_max_characters")
                    + " and "
                    + _link("filename_max_utf8_bytes")
                    + ". A frame no reader can parse (an empty TOPE, for example) is written back "
                    "byte for byte instead of dropped."
                ),
            ),
        ),
        DocCollapsible(
            "recovery after an interrupted or held write",
            (
                DocText(
                    "<b>A file a scanner holds open.</b> A write whose new file a scanner such as "
                    "Plex holds open is retried, and committed when the file already holds "
                    "exactly the approved bytes and the backup the original; restart and Activity "
                    "&gt; All journal entries &gt; Reconcile inventory do the same for an older "
                    "write left recovery-required. Anything else is never guessed."
                ),
                DocText(
                    "<b>Cover writes.</b> Cover writes are verified by their bytes, so a share "
                    "that gives the new file another file ID or time does not stop them; restart "
                    "and Activity &gt; All journal entries &gt; Reconcile inventory commit an "
                    "older cover write left recovery-required when its file holds exactly the "
                    "new cover and its backup "
                    "the original."
                ),
                DocText(
                    "<b>A stopped Apply.</b> An Apply stopped before its staged copy was complete "
                    "never changed the file. Restart and Activity &gt; All journal entries &gt; "
                    "Reconcile inventory record "
                    "it as not promoted when the file still holds exactly its original bytes (its "
                    "own unfinished copy moves to the backup folder's interrupted-stage folder; "
                    "nothing is deleted), so the approval can be applied again, or close it as "
                    "superseded once a later write of the same file is committed."
                ),
                DocText(
                    "<b>Startup recovery.</b> Startup recovery and Activity &gt; All journal "
                    "entries &gt; Reconcile inventory close an Apply, a cover Apply or an Undo "
                    "interrupted at its intent "
                    "when its files prove nothing was published: its own incomplete staged copy, "
                    "partial backup or partial Undo safety copy is moved into the recovery "
                    "folder's interrupted-stage folder (never deleted), or, when a later "
                    "committed write started from its recorded bytes, it is closed as superseded. "
                    "This includes a cover Undo whose staged copy is a prefix of the cover's "
                    "backup."
                ),
                DocText(
                    "<b>Past the intent.</b> An Apply stopped after it prepared its copy, as it "
                    "was about to put the copy in place, or (a cover write) while it was putting "
                    "the original back, is closed as superseded when a later committed write of "
                    "the same file started from exactly its original bytes after the next start "
                    "saw it. A renamed file's new name must not exist (or hold the file the later "
                    "write moved there). A mapped drive's path and its network path name one file."
                ),
                DocText(
                    "<b>Check and resolve.</b> What nothing proves, you resolve: Check and resolve "
                    "shows each affected file as it is now (whether it exists, its size, the "
                    "integrity check, whether it matches the library's record, later writes), and "
                    "Mark as resolved records your decision in the journal only. It changes no "
                    "file, is refused when the facts changed since the check, and has Undo."
                ),
            ),
        ),
        DocCollapsible(
            "damaged sources, file formats and manifests",
            (
                DocText(
                    "<b>Damaged sources.</b> A damaged source (a failed integrity check with "
                    "damage other than a truncated final frame: a truncated MP4, no MPEG audio "
                    "header, an unreadable bit rate or length) is never written automatically: "
                    "Full Auto refuses it, and Approve All and multi-row approvals skip it. "
                    "Review &gt; Damaged sources lists it with the damage in plain language; "
                    "replace it from a known-good source."
                ),
                DocText(
                    "<b>Lost and unsupported audio.</b> Empty audio of any extension is lost audio "
                    "in the damaged sources, and unsupported formats are listed ("
                    + _link("zero_length_audio_report")
                    + ", "
                    + _link("scan_unsupported_audio")
                    + ", "
                    + _link("damaged_source_container")
                    + "). Example: a failed copy leaves empty .shn and .wav files that no scan "
                    "inventories; the unsupported-audio list names them as lost audio."
                ),
                DocText(
                    "<b>Mislabelled containers.</b> MPEG Layer II audio under an .mp3 name is "
                    "converted to a real MP3 or renamed to .mp2 ("
                    + _link("mp2_in_mp3_container")
                    + ", "
                    + _link("mp2_conversion_bitrate")
                    + "). MPEG audio in a RIFF/WAVE container under an .mp3 name is offered a "
                    "lossless remux (" + _link("riff_wrapped_mp3_repair") + "). Another "
                    "format under a file's name (MP4/AAC under .mp3) is renamed to its "
                    "content's extension (" + _link("content_mismatch_files") + "). An "
                    "audio-only .webm or .mkv file can be proposed the .mka name Plex, Jellyfin, "
                    "Emby and Navidrome add (" + _link("matroska_rename_to_mka") + ", off by "
                    "default)."
                ),
                DocText(
                    "<b>Library manifest.</b> A Library manifest proves backups ("
                    + _link("library_manifest_decoded_md5")
                    + ", "
                    + _link("library_manifest_scope")
                    + ")."
                ),
                # 0.8.37 part QX.
                DocText(
                    "<b>Scheduled manifest check.</b> The background server checks the Library "
                    "against its previous manifest on a schedule, weekly on Sunday at 03:00 by "
                    "default ("
                    + _link("library_manifest_check_schedule")
                    + ", "
                    + _link("library_manifest_check_day")
                    + ", "
                    + _link("library_manifest_check_time")
                    + ", "
                    + _link("library_manifest_check_missed")
                    + ", "
                    + _link("library_manifest_check_depth")
                    + "). Example: a copy that empties a file is caught before the next backup "
                    "copies the empty file."
                ),
                DocText(
                    "<b>Compare with backup copies.</b> Every audio file of a mirror folder is "
                    "looked for in the Library and each missing, changed or emptied one is "
                    "classified ("
                    + _link("backup_compare_mirror_roots")
                    + ", "
                    + _link("backup_compare_depth")
                    + "). The page answers first: nothing is missing, or what is missing by "
                    "album. Nothing is missing needs every file compared and accounted for. A "
                    "restore goes through the recovery's own restore and has an Undo."
                ),
            ),
        ),
        _links(
            "backup_strategy",
            "journal_tag_before_state",
            "rehearse_tag_writes",
            "path_length_limit",
            "isolate_failure_class",
            "credits_restore_genres",
            "credits_restore_id3v1_comment",
            "comment_frames_restore_trailer",
            "backup_directory",
            "truncated_frame_handling",
            "duration_header_handling",
            "external_edit_response",
            "approved_damage_handling",
            "approved_layer_ii_handling",
            "recovery_limit_mode",
            "backup_retention_days",
            "apply_changes_immediately",
            "apply_checks_stall_minutes",
        ),
        # Artwork --------------------------------------------------------------------------
        DocHeading("Artwork discovery and embedding", "artwork", "business-logic/artwork"),
        DocDiagram(
            "artwork-search",
            "Artwork discovery",
            "Wave one searches every enabled source in parallel; sparse results widen through "
            "editions and exact links; candidates are ranked by cross-provider agreement and "
            "validated before preview.",
        ),
        bullets(
            "<b>Only a front cover is recommended.</b> A Cover Art Archive disc, back, booklet "
            "or obi scan never is; when no front cover is found nothing is recommended and Full "
            "Auto leaves the cover alone.",
            "<b>The act's own album.</b> A store album of the same title credited to another act "
            "is never recommended, and for a researched track it is not offered at all.",
            "<b>The album's own edition first.</b> A store album titled as a single, EP, "
            "deluxe, anniversary, limited, expanded or promo edition, a remaster, or another "
            "title; an archive front with an obi strip or promo sticker; and another edition's "
            "different design rank below a clean cover of the album itself, however many "
            "providers agree on them. An entry marked Single that shares the album's name "
            "exposes the single's artwork. An album's front comes from its original country's "
            "edition (" + _link("artwork_original_country_front") + ").",
            "<b>Reviewed covers are kept.</b> A cover chosen in an artwork review is still "
            "embedded when a later search no longer returns it, and a chosen cover that is not "
            "embedded is never dropped silently.",
            "<b>An album change never hides an old cover.</b> When the album changes but no new "
            "cover can be embedded, the track keeps its previous cover (it is never removed "
            "automatically), is marked as needing attention and is listed for an artwork retry; "
            "the Full Auto summary counts these tracks.",
            "<b>Store graphics.</b> When Full Auto's best cover for a pre-1970 single is a store "
            "graphic, not the single's sleeve, it keeps the file's current cover by default.",
            "<b>Representative and your own covers.</b> A release with no original cover "
            "anywhere can take a representative image, marked as such, or an image file or URL "
            "you choose.",
        ),
        DocCollapsible(
            "how covers are searched and ranked",
            (
                DocText(
                    "<b>The act's own album.</b> Without a MusicBrainz release (explicit values, "
                    "a catalog-only album) a store album of the same title credited to another "
                    "act is listed as another act's album, ranked last and never recommended; the "
                    "search then looks for the act's own MusicBrainz album of that title. For a "
                    "researched track (with a MusicBrainz release) such an Apple or Deezer album "
                    "is not offered at all (Toni Basil's “Word of Mouth” is never offered Cowboy "
                    "Mouth's)."
                ),
                DocText(
                    "<b>The reviewer's album.</b> For values a reviewer approved without a "
                    "release, the album itself is searched by its album artist, title and year: "
                    "the MusicBrainz album and the fronts of its earliest official editions first "
                    "(The Kings' 1980 LP, not the later “and More” CD), Apple and Deezer without a "
                    "song-title search, then the album's representative cover and a Discogs album "
                    "master. A title with a subtitle or a soundtrack suffix still matches, another "
                    "act's album of the title is not offered, and a cover of another design ranks "
                    "after the original edition's."
                ),
                DocText(
                    "<b>Cover editions.</b> With "
                    + _link("artwork_edition_ranking")
                    + " (on by default), a store's explicit or clean edition that is not the "
                    "candidate's ranks below the one that is (named by the candidate or the file, "
                    "else shown by its release's own archive front; with no signal nothing "
                    "moves); within one design an entry titled Remastered, Expanded, Deluxe, "
                    "Bonus Track Version or Anniversary ranks below the original edition's copy; "
                    "an archive scan whose comment names a sticker, obi or hype sticker ranks "
                    "down; and a pre-1970 single's store graphic (its release titled as the song) "
                    "ranks below the release's own archive or Discogs image. Apple previews are "
                    "600 px with their true size."
                ),
                DocText(
                    "<b>Presenters, shorter credits and Various Artists masters.</b> A "
                    "presenter's prefix is no part of an album's title: MusicBrainz's “P. Diddy & "
                    "Bad Boy Records Present… We Invented the Remix” is Deezer's “We Invented The "
                    "Remix”, and a catalog that finds nothing for the full title is asked for the "
                    "presented title. A reviewer's album search keeps an album whose credit is "
                    "the act by the researched candidate's comparison (Deezer's “Diddy” for P. "
                    "Diddy). A Discogs album master credited to Various Artists of the album's "
                    "own year is the album's cover ("
                    + _link("artwork_discogs_various_artists_master")
                    + "): Baz Luhrmann's “Something for Everybody” is master 278046."
                ),
                DocText(
                    "<b>A candidate's Discogs sources.</b> A reviewer's discovery of a researched "
                    "candidate also asks the linked Discogs releases whatever the number of "
                    "covers found, the Discogs album masters of its album (another act's left "
                    "out) and the single search for a release before 1970 ("
                    + _link("artwork_candidate_discogs_sources")
                    + "); a release titled A-Side / B-Side is searched by its A-side too ("
                    + _link("artwork_a_side_album_search")
                    + "): Decca 18699 is Till the End of Time on Discogs."
                ),
                DocText(
                    "<b>Sources a search could not ask.</b> A cover search says which sources it "
                    "could not search (" + _link("artwork_discover_cooldown") + ")."
                ),
            ),
        ),
        DocCollapsible(
            "Discogs and the single searches",
            (
                DocText(
                    "<b>A single's label scan.</b> "
                    + _link("artwork_include_linked_discogs")
                    + " (off by default) always asks the Discogs release MusicBrainz links for "
                    "its images, not only when few covers were found, so a pre-LP single without "
                    "a picture sleeve offers its label scan for review."
                ),
                DocText(
                    "<b>Discogs for singles.</b> A single, an EP or a release before 1970 asks its "
                    "linked Discogs releases whatever the number of covers found ("
                    + _link("artwork_linked_discogs_for_singles")
                    + "), and a single's or an EP's own 7-inch, 10-inch, 45 and 78 rpm releases "
                    "are searched on Discogs by artist and song title ("
                    + _link("artwork_discogs_single_search")
                    + "; with the Discogs catalog and its token), another act's single left out. "
                    "A store's image of such a release whose design no image of the release "
                    "itself shows is marked as a store graphic, not the sleeve; it "
                    "is still offered."
                ),
                DocText(
                    "<b>The single search.</b> A popular song's first page of Discogs results "
                    "can hold no 78 (Bill Haley's “Rock Around the Clock” has 672 releases), so "
                    "the search asks 78s and singles of the original year first, within "
                    + _link("artwork_discogs_single_requests")
                    + "; title spellings such as “(We're Gonna) Rock Around the Clock” and “The "
                    "Tennessee Waltz” match; unofficial releases are never offered and reissues ("
                    + _link("artwork_discogs_single_offer_reissues")
                    + ") and undated releases ("
                    + _link("artwork_discogs_single_offer_undated")
                    + ") only as chosen; a single or a 78 ranks above an EP ("
                    + _link("artwork_discogs_single_eps")
                    + "), the original year ("
                    + _link("artwork_discogs_single_year_window")
                    + ") and the release's own country, then "
                    + _link("artwork_discogs_single_countries")
                    + ", first."
                ),
            ),
        ),
        DocCollapsible(
            "reviewed covers in detail",
            (
                DocText(
                    "<b>Kept through later searches.</b> A cover chosen in an artwork review is "
                    "still embedded when a later search no longer returns it or the track got a "
                    "new approved candidate, and a failing full-size Cover Art Archive original "
                    "is replaced by its 1200 px rendition: an original that answers a server "
                    "error, is gone or is no image."
                ),
                DocText(
                    "<b>A reviewed cover replaces a wrong one.</b> A cover chosen for a track in "
                    "Full Auto's artwork choices is embedded even when the track keeps its album "
                    "and already has a cover, such as a compilation's sleeve on a file whose "
                    "album is already right; without a choice the cover of a kept album is never "
                    "replaced. On a kept row, a reviewed cover replaces the file's cover only "
                    "when that cover is wrong or missing ("
                    + _link("reviewed_cover_replace_on")
                    + "). A chosen cover that is not embedded is never dropped silently: the "
                    "track needs attention, its warning says why, and the Full Auto summary "
                    "counts it."
                ),
                DocText(
                    "<b>No second write.</b> A chosen cover that is already the file's cover byte "
                    "for byte is not written again. A chosen cover whose download does not match "
                    "its reviewed SHA-256 is downloaded once more past the image cache (a server "
                    "can serve another rendition at the same address later); only a match is "
                    "embedded. A failing Cover Art Archive original of a chosen cover tries its "
                    "thumbnails, the reviewed one first. A chosen cover is embedded also for an "
                    "album Deep Research proved through one Apple collection, whose own discovery "
                    "offers only that collection's cover."
                ),
                DocText(
                    "<b>Kept and found again.</b> A Cover Art Archive pin (any of its 250, 500 or "
                    "1200 px thumbnails, or the original) tries its sibling renditions when it "
                    "fails; the SHA-256 binding stays (exact for the pinned rendition, else the "
                    "same pixels within a small tolerance). A choice that names the viewed "
                    "image's perceptual_hash also accepts a fresh download of that picture within "
                    "the tolerance. Full Auto's preview fetches and checks each reviewed cover and "
                    "keeps the accepted bytes in the reviewed-cover store (by SHA-256, in the "
                    "data folder), so a later download failure or byte variant uses them ("
                    + _link("full_auto_reviewed_cover_store")
                    + "). Each embed reports reviewed_cover_match. A pinned reviewed cover is "
                    "written from the copy the plan stored ("
                    + _link("full_auto_reviewed_cover_resolution")
                    + "), and a cover reference is read from the store's index without decoding "
                    "the image again."
                ),
                DocText(
                    "<b>An album change waits for its cover.</b> When the cover chosen for a new "
                    "album cannot be downloaded, by default the approved album and tags are "
                    "written and only the cover waits ("
                    + _link("full_auto_reviewed_cover_retry")
                    + ", on by default): the track is listed for a cover retry, and "
                    "the cover retry preview and confirmation "
                    "embed it on its own once it can be obtained. With that setting off, the "
                    "album is not written (the confident title and artist are; your own approval "
                    "waits whole) and is tried again on a later pass; the track needs attention, "
                    "lists the approved values that were not written, the Full Auto summary "
                    "counts it, and your approval is never closed as verified."
                ),
                DocText(
                    "<b>New lyrics or picture paths.</b> If a companion needs a destination "
                    "you did not see, Full Auto shows the paths and leaves that song for you. "
                    "Run Full Auto for it again to review and confirm those paths. A cue sheet "
                    "can keep a song in place even when the tags can change ("
                    + _link("full_auto_cue_sheets")
                    + ")."
                ),
                DocText(
                    "<b>Cover choices on held tracks.</b> When Full Auto holds a track "
                    "(your decision stands, it is closed as verified correct as is, a provider is "
                    "retried) and a cover was chosen for it, that cover is embedded on its own, "
                    "like Embed with scope exact: the tags, name and album stay and the track "
                    "stays held. Never for a damaged or changed file, a file the writer would "
                    "refuse, a full recovery location or a release Full Auto kept whole ("
                    + _link("full_auto_reviewed_cover_on_held_tracks")
                    + ", on by default)."
                ),
                DocText(
                    "<b>Covers for values and cover-only rows.</b> Cover discovery takes the "
                    "reviewer's album (album, album artist and date) instead of a "
                    "Review candidate and searches it as for approved values; its covers are "
                    "remembered for the file, so Full Auto's artwork choices and a cover-only "
                    "write find them. A cover-only write writes a reviewed cover (a file, a URL, "
                    "a reviewed-cover store pin or a discovered image) to a track that has no "
                    "Review candidate, with every artwork check, a backup and Undo, and never "
                    "changes its tags; Full Auto does the same for a held track without a "
                    "candidate (" + _link("full_auto_cover_only_without_candidate") + ")."
                ),
            ),
        ),
        DocCollapsible(
            "store graphics of pre-1970 singles",
            (
                DocText(
                    "<b>A store graphic is not the single's cover.</b> When Full Auto's best "
                    "cover for a pre-1970 single is a store graphic, it keeps the file's current "
                    "cover by default ("
                    + _link("full_auto_store_graphic_cover")
                    + "); a file without a cover gets the graphic. A reviewed cover is always "
                    "embedded as chosen."
                ),
                DocText(
                    "<b>A hold holds the whole track.</b> With the choice “Hold the whole track "
                    "for review”, a track whose best cover is a store graphic is held with "
                    "nothing written: no tags, no name, no cover, no Plex step, so the track is "
                    "decided once, with its cover. Full Auto decides it before its own approval, "
                    "so the track stays in Review unapproved; it needs attention, is listed for "
                    "an artwork retry and names the values it would have written. A reviewer's "
                    "approval stands. Choose a cover for it (the Review gallery, a cover decision "
                    "or Write a cover) and the next pass writes the track. The choice “Write "
                    "the tags, hold the cover for review” writes the tags and holds only the "
                    "cover."
                ),
                DocText(
                    "<b>An old compilation cover is flagged.</b> When an album change is written "
                    "but the file keeps its previous album's cover because of the store-graphic "
                    "setting, the track needs attention and is listed for an artwork retry, as "
                    "every other album change that keeps an old cover, because the old cover no "
                    "longer belongs to the album ("
                    + _link("full_auto_store_graphic_album_change")
                    + "; “Report it in the warning only” names it in the warning alone). A cover "
                    "a reviewer wrote is never flagged."
                ),
            ),
        ),
        DocCollapsible(
            "representative, generated and your own covers",
            (
                DocText(
                    "<b>Representative covers.</b> For a track whose release has no original "
                    "cover anywhere (a private church-retreat CD, a kids' budget album, a DJ "
                    "mixtape), Find a Representative Image "
                    "offers images that stand in for the front, nearest first: the act's own "
                    "album closest in time, a picture of the act, a free-licensed Wikimedia "
                    "Commons image of what the title, album or artist names (Wedding March: a "
                    "wedding or a pipe organ; Easter Party Music: Easter eggs; a place-named "
                    "song: that place), then a generated text cover. A film or TV tie-in cover "
                    "of the act ranks after the act's other images ("
                    + _link("representative_cover_tie_in")
                    + "). Each is marked representative, never the original; it is embedded "
                    "only through a reviewed pin (Write a cover, Full Auto's reviewed covers) "
                    "unless "
                    + _link("full_auto_representative_covers")
                    + " allows Full Auto to pick one; the journal marks it, and the cover-upgrade "
                    "check looks for an original later."
                ),
                DocText(
                    "<b>Generated text covers.</b> Letters Pillow's bundled font lacks (accents, "
                    "Cyrillic, Greek, Asian scripts) are drawn with an installed font instead of "
                    "empty boxes; the texts the reviewer passes win over the file's tags; "
                    + _link("representative_generated_cover_text")
                    + " shows the album and artist, the artist alone (one cover an act's loose "
                    "tracks share: never one track's title) or the album alone."
                ),
                DocText(
                    "<b>Your own cover.</b> When no provider describes the album (a live bootleg "
                    "show, a test-tone or comedy collection), Choose Image File… takes a JPEG or "
                    "PNG file (a photo in the show folder, an image you prepared; local or on a "
                    "share) and Use Image URL… an image on Cover Art Archive, Apple, Deezer or "
                    "Discogs. Each is checked like a provider image (at most 25 MB, a complete "
                    "decode, at most 16,384 pixels a side and 40 megapixels) and embedded through "
                    "the same confirmation, backup, Activity journal and Undo; an image file "
                    "edited after it was chosen is refused."
                ),
            ),
        ),
        _links(
            "artwork_max_parallel_sources",
            "artwork_release_group_enabled",
            "artwork_local_sources_enabled",
            "artwork_plex_source_enabled",
            "artwork_include_linked_discogs",
            "artwork_linked_discogs_for_singles",
            "artwork_discogs_single_search",
            "artwork_discogs_single_requests",
            "artwork_discogs_single_eps",
            "artwork_discogs_single_offer_reissues",
            "artwork_discogs_single_offer_undated",
            "artwork_discogs_single_year_window",
            "artwork_discogs_single_countries",
            "full_auto_store_graphic_cover",
            "full_auto_store_graphic_album_change",
            "artwork_edition_ranking",
            "artwork_show_posters_enabled",
            "representative_cover_kinds",
            "representative_cover_generated",
            "representative_generated_cover_text",
            "representative_cover_license",
            "full_auto_representative_covers",
            "representative_cover_tie_in",
            "artwork_max_dimension",
            "embed_artwork",
            "artwork_selection",
            "artwork_replacement",
            "artwork_scope",
            "confirm_artwork_replacement",
        ),
        # Duplicates -----------------------------------------------------------------------
        DocHeading("Duplicate copies", "duplicates", "business-logic/duplicates"),
        bullets(
            "Duplicates groups copies of each "
            "recording: copies "
            "are grouped only with proof (identical audio, the same stored fingerprint, matching "
            "Chromaprint fingerprints of two rips ("
            + _link("duplicate_copies_acoustic_match")
            + "), or the same reviewed MusicBrainz recording with durations within "
            + _link("duplicate_copies_duration_tolerance_seconds")
            + "); the copy with the best audio is kept (lossless, bit rate, integrity; "
            + _link("duplicate_copies_quality_order")
            + "), then the copy under "
            + _link("duplicate_copies_location_priority")
            + ", then the copy whose folder fits its own tags ("
            + _link("duplicate_copies_prefer_fitting_folders")
            + "), then reviewed tags, then the standard name, then the shorter path.",
            "The best lossless and the best lossy copy of a song are both kept ("
            + _link("duplicate_copies_keep_per_format_class")
            + "), and whole albums are kept together ("
            + _link("duplicate_copies_keep_whole_albums", "Retain full albums")
            + ", on by default).",
            "A removal never deletes a copy: it moves the other copies to the Recycle Bin or "
            "the recovery folder through Library Delete, and their reviewed tags, playlist "
            "entries and Plex user data go to the kept copy. The removal's restore undoes it.",
        ),
        DocCollapsible(
            "how a removal works",
            (
                DocText(
                    "<b>Proof and scope.</b> A removal accepts groups proven at least as "
                    + _link("duplicate_copies_required_proof")
                    + " requires, of one album unless "
                    + _link("duplicate_copies_album_scope")
                    + " says otherwise. One audit reads at most "
                    + _link("duplicate_copies_max_hashed_gb")
                    + " of audio to compare copies. Numbered titles of one album or show (from "
                    "the repeated-titles rule, "
                    + _link("title_repeat_suffix")
                    + ") stay apart unless their audio is identical ("
                    + _link("duplicate_copies_numbered_titles")
                    + ")."
                ),
                DocText(
                    "<b>Carried tags and playlists.</b> A removal first writes the removed copy's "
                    "reviewed tags to an unreviewed kept copy ("
                    + _link("duplicate_copies_carry_metadata")
                    + "); a compilation album, by its Various Artists album artist, a compilation "
                    "release type or a DJ, promo or compilation series such as Promo Only, is "
                    "held back and the kept copy keeps its own tags ("
                    + _link("duplicate_copies_carry_skip_compilations")
                    + "). It then moves the other copies to the Recycle Bin or the recovery "
                    "folder through Library Delete, never deleting them. A removed copy's "
                    "playlist entries go to the retained copy "
                    + _link("duplicate_copies_playlist_target")
                    + " chooses, the best lossless copy by default, and "
                    "Repair playlists fixes the entries past removals left."
                ),
                DocText(
                    "<b>Replacement copies.</b> The duplicates pass looks for replacement copies "
                    "in recovery and recycle bins (" + _link("replacement_copy_search") + ")."
                ),
            ),
        ),
        DocCollapsible(
            "whole albums and format classes",
            (
                DocText(
                    "<b>Whole albums.</b> With "
                    + _link("duplicate_copies_keep_whole_albums", "Retain full albums")
                    + " (on by default), a folder holding "
                    "every track 1..N of an album (at least "
                    + _link("duplicate_copies_whole_album_min_tracks")
                    + ") is a whole album; its copy is never removed for a loose copy (a better "
                    "loose copy is kept too), and of whole copies of one album the best (lossless "
                    "share, mean bit rate, integrity, location, folder fit) is kept whole while "
                    "another is removed whole, all or nothing, only when every one of its tracks "
                    "has a proven copy in the kept album; albums that partly overlap are both "
                    "kept."
                ),
                DocText(
                    "<b>Format classes.</b> The best lossless and the best lossy copy of a song "
                    "are both kept ("
                    + _link("duplicate_copies_keep_per_format_class")
                    + "); of whole albums, the best album of each class is kept whole and an "
                    "album is removed only for a kept album of its own class. "
                    + _link("duplicate_copies_rank_sync_backups_last")
                    + " ranks a copy in a sync tool's version or backup folder last in the folder "
                    "fit."
                ),
                DocText(
                    "<b>The album audit.</b> Show broken albums lists the whole "
                    "albums earlier removals broke (broken, whole again) and the albums a removal "
                    "run removed whole for a kept whole album (intentionally removed whole, never "
                    "counted as broken). Each track is judged by its latest removal: an earlier "
                    "removal of a file that was restored and then removed again (a per-track "
                    "removal followed by an album removal) is listed as superseded and never "
                    "counted."
                ),
            ),
        ),
        DocCollapsible(
            "the audio-quality model",
            (
                DocText(
                    "<b>The audio quality decides.</b> "
                    + _link("duplicate_copies_quality_model")
                    + " (detailed) ranks the copies of each format class by their audio-quality "
                    "profiles: a DRM-protected copy never wins, then the factors of "
                    + _link("duplicate_copies_quality_factors")
                    + " in order: file errors (the integrity check, decoder errors counted in "
                    "classes, a FLAC MD5 mismatch), a complete track (no missing audio, cut-off "
                    "end, dropouts or gaps), no transcode signs (a lossless file that ends "
                    "early, "
                    + _link("duplicate_copies_transcode_sensitivity")
                    + ", loses to a lossless copy that reaches higher, never to a lossy one: it "
                    "can be an old recording or a converted MP3), the real resolution (padded "
                    "bit depth, upsampled hi-res, mono content), "
                    "the bit rate as an MP3's ("
                    + _link("duplicate_copies_quality_codec_equivalence")
                    + "; a VBR copy counts "
                    + _link("duplicate_copies_quality_vbr_credit_percent")
                    + " more under "
                    + _link("duplicate_copies_quality_vbr_preference")
                    + "; within "
                    + _link("duplicate_copies_quality_bitrate_band_percent")
                    + " it ties; a lossy copy with an early cutoff counts as the bit rate that "
                    "implies), the encoding (VBR, the encoder tier, upconversion, a FLAC's MD5), "
                    "the level (a quiet rip, "
                    + _link("duplicate_copies_quality_quiet_margin_lu")
                    + "; clipping, "
                    + _link("duplicate_copies_quality_clipping_per_minute")
                    + "; dynamic range, "
                    + _link("duplicate_copies_quality_dr_margin_db")
                    + ") and the fingerprint's agreement; then the location and the tie-breaks. "
                    "A remaster wins a measured tie ("
                    + _link("duplicate_copies_quality_remaster")
                    + "). A copy that nobody analysed is neither better nor worse at a measured "
                    "step, and an analysed whole copy never goes for it by itself. "
                    "Each removed copy names the factor and both values."
                ),
                DocText(
                    "<b>Repairable findings.</b> A finding BeatNeat repairs losslessly (a "
                    "cut-short last frame, a wrong length header) never keeps a clearly worse "
                    "copy ("
                    + _link("duplicate_copies_repairable_defects")
                    + "): a copy with only such a finding counts as repaired when it is at least "
                    + _link("duplicate_copies_repair_bitrate_steps")
                    + " steps of the MP3 bit-rate ladder above every copy of its format class "
                    "without one, or when those all show transcode signs and it does not ("
                    + _link("duplicate_copies_repair_over_transcode")
                    + "). Lossless always comes before lossy. The kept copy is repaired with the "
                    "removal ("
                    + _link("duplicate_copies_repair_kept_copies")
                    + "); when every factor ties, the copy that needs no repair wins."
                ),
                DocText(
                    "<b>Proof.</b> A copy is removed only when the fingerprints agree: files of "
                    "the same reviewed recording are compared by their fingerprints too ("
                    + _link("duplicate_copies_recording_proof")
                    + "; a match, or the segmented comparison), and the same take in another mix "
                    "is another recording (" + _link("duplicate_copies_other_mix") + ")."
                ),
                DocText(
                    "<b>Measuring.</b> The profiles are measured once with ffmpeg and cached by "
                    "path, size and modification time (Analyse the audio; "
                    + _link("duplicate_copies_analysis_enabled")
                    + ", "
                    + _link("duplicate_copies_analysis_seconds")
                    + ", "
                    + _link("duplicate_copies_analysis_workers")
                    + ", "
                    + _link("duplicate_copies_analysis_skip_folders")
                    + "); an audit or preview reads the cache and, for a copy without one, "
                    "follows "
                    + _link("duplicate_copies_analysis_on_preview")
                    + " (at most "
                    + _link("duplicate_copies_analysis_preview_max_files")
                    + " decodes), storing nothing."
                ),
                DocText(
                    "<b>Re-auditing past removals.</b> Find swaps ranks past "
                    "removals again: a removed copy that now wins is restored from the recovery "
                    "folder and the copy kept then is removed through the duplicates removal "
                    "(restorable). It leaves a removal that only a tie-break or a truncated final "
                    "frame would swap ("
                    + _link("duplicate_reaudit_skip_tie_break_swaps")
                    + ", "
                    + _link("duplicate_reaudit_skip_truncated_frame_only")
                    + ") and lists the restored copies whose reviewed tags were not carried as "
                    "needing research. The removals made for one kept copy are judged together; "
                    "each removal's fingerprints are compared again, and a removed copy of "
                    "another recording is restored with both kept. Each swap is a proposal for "
                    "review. The Past removals list lets you approve or "
                    "rejects them, and only approved swaps are carried out ("
                    + _link("duplicate_reaudit_execute")
                    + "), with the kept and recycled copies and their quality shown and a "
                    "restored copy's repairable finding repaired."
                ),
            ),
        ),
        DocCollapsible(
            "a removed copy's Plex and file user data",
            (
                DocText(
                    "<b>Carried user data.</b> Before a duplicates removal takes a copy away, its "
                    "Plex rating, plays, skips, collections, labels and user-edited moods and "
                    "genres and its file rating and play-count frames are recorded in the removal "
                    "journal and carried to a retained copy ("
                    + _link("duplicate_copies_carry_user_data")
                    + ", "
                    + _link("duplicate_copies_user_data_target")
                    + "): the kept copy's own rating stays unless set otherwise ("
                    + _link("duplicate_copies_user_data_rating")
                    + "), plays are added as scrobbles ("
                    + _link("duplicate_copies_user_data_play_counts")
                    + "), a listener's tags are added ("
                    + _link("duplicate_copies_user_data_tags")
                    + ") and the file frames are written by player or as FMPS frames ("
                    + _link("duplicate_copies_user_data_file_frames")
                    + "). The removal's restore undoes the carries, and the removal receipts say "
                    "what each group carried (" + _link("duplicates_receipt_user_data") + ")."
                ),
                DocText(
                    "<b>Restoring lost user data.</b> The user data past removals lost is read "
                    "from a Plex database backup (a bare file name is read from "
                    + _link("plex_database_folder")
                    + ") and restored with Restore ratings and plays. The user-data "
                    "audit and restore read each backup once, read Plex by the backup's keys, "
                    "read the share in parallel and reuse the preview's plan ("
                    + _link("duplicate_user_data_backup_cache")
                    + ", "
                    + _link("duplicate_user_data_live_lookup")
                    + ", "
                    + _link("duplicate_user_data_read_workers")
                    + ", "
                    + _link("duplicate_user_data_restore_plan")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "duplicates batches, audits and Plex outages",
            (
                DocText(
                    "<b>Plex outages.</b> A group Plex could not answer for is never a standing "
                    "refusal: the duplicates pass and a batch preview pause until Plex answers ("
                    + _link("duplicates_plex_outage")
                    + ")."
                ),
                DocText(
                    "<b>Audits and batch previews.</b> The duplicates audit applies the removal's "
                    "album scope, so its removable groups are what a pass removes ("
                    + _link("duplicates_audit_album_scope")
                    + "). A batches preview skips standing refusals checked with every member ("
                    + _link("duplicates_standing_refusal_members")
                    + "), expires standing refusals that were only outages (playlists_unreadable, "
                    "user_data_unreadable) when it reads them ("
                    + _link("duplicates_transient_refusals")
                    + ") and says when its report is stale ("
                    + _link("duplicates_report_stale_percent")
                    + ")."
                ),
                DocText(
                    "<b>Larger than one batch.</b> A duplicates plan's component of more than "
                    "1,024 files or 256 groups (mixed folders and chart collections link many "
                    "albums) is split along its whole albums into batches of its own ("
                    + _link("duplicates_batch_oversized")
                    + "): no album is split, one album's copies stay together; a group whose "
                    "albums land in different batches is refused with its files held, or each "
                    "batch decides its part ("
                    + _link("duplicates_batch_split_groups")
                    + "). The preview's summary and the run's result show the counts."
                ),
            ),
        ),
        _links(
            "duplicate_copies_quality_order",
            "duplicate_copies_location_priority",
            "duplicate_copies_prefer_fitting_folders",
            "duplicate_copies_keep_whole_albums",
            "duplicate_copies_keep_per_format_class",
            "duplicate_copies_carry_metadata",
            "duplicate_copies_carry_skip_compilations",
            "duplicate_copies_carry_user_data",
            "duplicate_copies_quality_model",
        ),
        # Plex -----------------------------------------------------------------------------
        DocHeading("Plex synchronization", "sync", "business-logic/plex"),
        DocDiagram(
            "plex-sync",
            "Plex synchronization",
            "Exact-path comparison, preview, update and lock, cover upload, verification and a "
            "scan of only the affected folders.",
        ),
        bullets(
            "<b>One file, one Plex item:</b> a path that differs only by letter case or "
            "punctuation (an apostrophe or hyphen style) never takes the Plex item of another "
            "file that still exists in the folder, so a renamed copy cannot overwrite its "
            "original's Plex metadata. It waits for a folder scan instead.",
            "A track that kept its compilation album is never fully synchronized: only its "
            "Title and Artist are published (plus an Album or Date that Plex left blank), and a "
            "different Plex album is reported for review.",
            "A cover is never uploaded to the album a track was wrongly filed into; it goes to "
            "the track's album after the move.",
            "<b>Repair before research:</b> safe Plex repairs start before provider research, "
            "in write-ordered chunks of whole albums, at most three at a time. Each track waits "
            "only for its own chunk, so it is never written while its repair runs and tracks "
            "outside the repair never wait.",
            "<b>Full Auto with automatic Plex mode:</b> tracks whose path did not change are "
            "synchronized in background waves of at least 12 finished tracks while later tracks "
            "are still being written. Renamed tracks wait for the last write, so each folder is "
            "scanned once with its final contents.",
            "<b>Various Artists albums stay together:</b> a track of a decided Various Artists "
            "album is filed under Various Artists by every sync, and Plex's one-track album "
            "containers are merged into the album the tags name after a write.",
            "<b>Playlist entries follow moved files:</b> the static playlist entries of a "
            "renamed, moved or replaced file go to its successor.",
            "<b>The Plex check:</b> it compares written files with Plex, and its re-sync "
            "repairs the differences in paced batches.",
        ),
        DocCollapsible(
            "how a sync reads, scans and waits",
            (
                DocText(
                    "<b>A busy Plex is asked again.</b> Right after a batch write Plex rescans "
                    "the changed files and can leave a read unanswered for longer than the 10 s "
                    "timeout. Such a read (a timeout, a refused or reset connection, HTTP "
                    "429/502/503/504) is sent again after 2, 4, 8 and at most 15 s, up to "
                    + _link("plex_read_retry_attempts")
                    + ", within one "
                    + _link("plex_read_retry_seconds")
                    + " per operation; after the window every unanswered read of that operation "
                    "fails at once. A change to Plex is never sent twice. The error names what "
                    "happened ('no response within 10 s', 'connection refused')."
                ),
                DocText(
                    "<b>One query per album folder.</b> Plex's file filter matches part of a "
                    "path, so one track lookup costs Plex a pass over every track whatever it "
                    "asks for (about 4 s while it scans). Files that share a folder are looked up "
                    "with one query for the folder; a file it does not find keeps its own query."
                ),
                DocText(
                    "<b>Renamed files are found in one listing.</b> A batch writer's renamed file "
                    "is a new Plex item. The artist-name unification notes the library's highest "
                    "track number before it writes; its sync does not look the renamed files up "
                    "before Plex scans their folders, waits by reading the items Plex created "
                    "since (one request every 6 s, not one query per file) and binds each file to "
                    "the one new item with exactly its path. Any other file keeps its own lookup."
                ),
                DocText(
                    "<b>The wait goes on while Plex indexes.</b> Plex runs a batch's folder scans "
                    "one after another, a few seconds each, so 100 renamed folders take it longer "
                    "than the five-minute bound. A wait that watches the new items goes on for as "
                    "long as Plex indexed one of the batch's files within "
                    + _link("plex_scan_progress_wait_seconds")
                    + ", up to "
                    + _link("plex_scan_wait_max_seconds")
                    + ", instead of giving up and asking for a full-library scan."
                ),
                DocText(
                    "<b>Scan waits.</b> After a batch writes, the wait for Plex to index its files "
                    "also ends once Plex's activity list shows no scan of the library for a few "
                    "seconds ("
                    + _link("plex_scan_end_on_activity")
                    + "), instead of waiting for the library's busy flag, which a large library "
                    "keeps set for minutes. Several changed sibling folders are scanned through "
                    "their parent once ("
                    + _link("plex_scan_parent_min_siblings")
                    + ", "
                    + _link("plex_scan_parent_max_subfolders")
                    + "), never a library root or the Plex root."
                ),
                DocText(
                    "<b>The unification repairs what Plex dropped.</b> With "
                    + _link("artist_unify_plex_sync_all_fields")
                    + " on, its sync also sets each written file's title, date and artwork in "
                    "Plex, so the albums Plex re-created keep their date and cover without a "
                    "second sync. Its result reports the seconds of each phase."
                ),
                DocText(
                    "<b>Renamed tracks are checked again.</b> In folders with mixed files, Plex "
                    "can file a renamed track into another album of the folder. Once Plex's scan "
                    "settles, Full Auto compares every renamed track, and the unchanged tracks in "
                    "the same folders, with its tags, moves any misfiled track back with the same "
                    "repair as Plex Sync, and counts it. It checks again after the 45 s poster "
                    "re-check delay (at most twice)."
                ),
                DocText(
                    "<b>A batch's Plex step that still fails</b> (the release-id repair's "
                    "duplicate-album check, the artist-name unification's sync) reports "
                    "unavailable or failed, names exactly the batch's files and the operation "
                    "that covers them: the whole-library duplicate-album audit, or plex.sync with "
                    "exactly the batch's arguments (which also carries its waiting playlist "
                    "entries). The written files are never affected."
                ),
            ),
        ),
        DocCollapsible(
            "artist items, merges and agent matches",
            (
                DocText(
                    "<b>Plex artist items.</b> Tools &gt; Plex artist items compares every artist "
                    "item with its tracks' tags and repairs, after confirmation, a title that is "
                    "another spelling of its artist (set and locked), an item holding another "
                    "act's tracks (the wrong agent match removed, or the tracks re-filed into the "
                    "act's item) and the other acts' tracks of a shared item (re-filed by their "
                    "tags). Each item is journaled and verified; Undo puts titles and matches "
                    "back."
                ),
                DocText(
                    "<b>A merge's spelling.</b> When no spelling of an artist has been decided "
                    "and exactly one of its duplicate Plex items is matched by the online agent "
                    "(the Plex name: 'The 5th Dimension' beside a local '5th Dimension'), Preview "
                    "Merge keeps that item's title, provided the other items hold only that "
                    "artist's tracks; two agent matches, other artists' tracks and artists "
                    "MusicBrainz keeps apart are still refused. The details say which spelling "
                    "was taken and why."
                ),
                DocText(
                    "<b>Two or more agent matches.</b> When Plex matched two or more of an "
                    "artist's items under different spellings ('5th Dimension' and 'The 5th "
                    "Dimension'), "
                    + _link("plex_artist_merge_multi_match_spelling")
                    + " decides: MusicBrainz spelling (default) keeps the item whose title is the "
                    "artist's MusicBrainz name as the tool stores it, Spelling of the item with "
                    "more tracks keeps the item holding the most of the artist's tracks, Leave "
                    "for review merges none. No agreeing title, tracks of several MusicBrainz "
                    "artists or a tie leave the artist for review; the other agent-matched items "
                    "then merge into the kept one, previewed, journaled and verified."
                ),
                DocText(
                    "<b>Plex's agent renamed the artist.</b> After a sync the artist each track "
                    "sits under is checked too. When Plex's online agent matched a new artist to "
                    "an unrelated one, the match is removed and the tracks are checked again, but "
                    "only when every track of that artist carries the same Album Artist tag; "
                    "otherwise it is reported for review."
                ),
                DocText(
                    "<b>Another act of the same name.</b> A Plex artist matched to another act of "
                    "the same name is found from its files' MusicBrainz artist ids and matched to "
                    "the right entry or unmatched ("
                    + _link("plex_agent_mismatch_detection")
                    + ", "
                    + _link("plex_agent_mismatch_fix")
                    + ", "
                    + _link("plex_agent_mismatch_min_files")
                    + "). A reviewer's choice of a Plex agent entry overrides a confirmed verdict "
                    "when the files carry the wrong act's MusicBrainz id ("
                    + _link("plex_agent_match_reviewer_override")
                    + "), the candidates are weighed against the files' names, folders and "
                    "years ("
                    + _link("plex_agent_match_identity_check")
                    + ") and the files' wrong ids are offered a journaled rewrite ("
                    + _link("plex_agent_match_file_ids")
                    + "). Example: two bands share a name, and files of one carry the other's "
                    "MusicBrainz id."
                ),
                DocText(
                    "<b>Which files get the id rewrite.</b> A file under a Plex artist whose own "
                    "MusicBrainz id names another act of the same name keeps it: only files the "
                    "chosen agent match fits better are offered the id rewrite ("
                    + _link("plex_agent_match_same_name_acts")
                    + ", "
                    + _link("plex_agent_match_catalog_titles")
                    + "). With a minority act under one Plex artist, a reviewer is offered the "
                    "majority act's id for its files without one ("
                    + _link("plex_agent_match_split_offer")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "albums, Various Artists and regrouping",
            (
                DocText(
                    "<b>An artist's albums are every album Plex lists under it.</b> The "
                    "duplicate-album checks, the album split check after a sync and the artist "
                    "merges of a unification read them from the library. Plex's own artist "
                    "listing shows only its Albums shelf and leaves out compilations and live "
                    "albums, so it would miss a split compilation and show an artist whose albums "
                    "are all compilations as empty. An artist whose tracks point at an album the "
                    "library does not list under it is not merged until it reads consistently."
                ),
                DocText(
                    "<b>Album containers a sync split.</b> A sync merges the albums Plex split "
                    "when it edited Album Artist or Album only while "
                    + _link("plex_merge_sync_album_splits")
                    + " is on (default); off, the splits are reported and nothing is merged. An "
                    "album that Plex had split before is merged too: Sync to Plex lists it and "
                    "asks first. A sync that does not ask (the automatic update, Full Auto, Bulk "
                    "Apply, a schedule) merges it only when all its parts are in one folder. It "
                    "holds an album whose files are in different folders, and names it in "
                    "Activity: merge it in Tools > Plex > Duplicate albums."
                ),
                DocText(
                    "<b>Various Artists albums stay together.</b> A file whose album artist is "
                    "Various Artists (in any language), or empty with the compilation flag set, "
                    "belongs to a Various Artists album, so every Plex sync files it under "
                    "Various Artists ("
                    + _link("plex_various_artists_tag_authority")
                    + "); filed under its track artist, Plex would show the album once per "
                    "artist ('The Best Of Jukebox Rock' by Jodie Sands, by Guy Mitchell ...). The "
                    "check reports such a track as a Various Artists split; the Various Artists "
                    "splits audit reads every Plex track once and lists the "
                    "splits by folder album, and its repair re-synchronizes them in paced batches "
                    "(a pilot first), merges the folder's album containers and the empty ones the "
                    "tracks left, journaled per track. A real album artist (a composer's "
                    "soundtrack) keeps its own album."
                ),
                DocText(
                    "<b>Only decided Various Artists tags.</b> Only a decided Various Artists "
                    "album artist is filed there: one BeatNeat wrote, research decided (a "
                    "soundtrack or compilation original), a reviewer verified, or a convention "
                    "album's ("
                    + _link("plex_various_artists_split_repair_scope")
                    + ", "
                    + _link("plex_various_artists_convention_albums")
                    + "); raw compilation tags, often of a hits collection, stay where Plex has "
                    "them and are reported as needing research."
                ),
                DocText(
                    "<b>Verified tracks under Various Artists.</b> The misfiled-tracks list shows "
                    "tracks whose tags research confirmed and whose Album Artist names a real "
                    "artist (no compilation flag) that Plex still files under Various Artists. "
                    "Sync those tracks to Plex. Tracks tagged Various Artists stay there."
                ),
                DocText(
                    "<b>Regrouping after writes.</b> After a tag write Plex's one-track "
                    "containers are merged into the album the tags name ("
                    + _link("plex_regroup_after_write")
                    + "). A regroup checks Plex again until the merge has settled before it calls "
                    "it unverified ("
                    + _link("plex_regroup_verify_attempts")
                    + ", "
                    + _link("plex_regroup_verify_delay_seconds")
                    + "), and it moves an album's tracks out of a container shared with other "
                    "tracks ("
                    + _link("plex_regroup_shared_containers")
                    + "). A duplicate album split inside one folder is merged even when another "
                    "folder holds a copy, which waits for the duplicates pass ("
                    + _link("plex_album_consolidation_mixed_groups")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "how posters are checked and repaired",
            (
                DocText(
                    "<b>Posters checked twice.</b> Plex re-analyses changed files in the "
                    "background and can put an old poster back after Full Auto's delayed check; "
                    "the posters are checked a second time one delay later and synchronized "
                    "again ("
                    + _link("plex_second_poster_recheck")
                    + "). A compilation's sleeve left as folder art in a folder a batch moved off "
                    "the compilation is moved to the recovery folder first ("
                    + _link("full_auto_quarantine_compilation_folder_art")
                    + "; Library &gt; Folder Artwork restores it)."
                ),
                DocText(
                    "<b>Missing and wrong posters.</b> A Plex poster that cannot be fetched (HTTP "
                    "404) or is absent while the file embeds a cover is a difference, so a sync "
                    "uploads the file's cover ("
                    + _link("plex_check_unfetchable_poster")
                    + "), and a poster much smaller than the cover is a different image ("
                    + _link("plex_check_poster_size")
                    + "). A cover over Plex's 10 MB limit goes up as a re-encoded JPEG copy ("
                    + _link("plex_poster_upload_max_pixels")
                    + ", "
                    + _link("plex_poster_upload_jpeg_quality")
                    + "). A sync uploads one poster per album ("
                    + _link("plex_poster_upload")
                    + ")."
                ),
                DocText(
                    "<b>Poster audit and repair.</b> the poster check finds the albums whose "
                    "posters Plex lost ("
                    + _link("plex_poster_audit_workers")
                    + "); plex.posters.repair uploads the cover the album's tracks agree on, "
                    "listed for review first ("
                    + _link("plex_poster_repair_cover_choice")
                    + "); an album with no cover and wrong or placeholder tags goes to research ("
                    + _link("plex_poster_misidentified_check")
                    + "; the folder artist stops at "
                    + _link("library_container_folders")
                    + ")."
                ),
            ),
        ),
        DocCollapsible(
            "the Plex check, playlists and Plex health",
            (
                DocText(
                    "<b>The Plex check.</b> it finds written files in Plex by their exact "
                    "path (a renamed file's new Plex item too, reported re-keyed; a former path "
                    "of a selection followed to the file now: "
                    + _link("plex_check_follow_renames")
                    + "), reads a multi-part item part by part, and compares the tags, the album "
                    "container and the poster ("
                    + _link("plex_check_artwork")
                    + "). Each file is synchronized, different, not in Plex, misfiled under an "
                    "artist its tags do not name ("
                    + _link("plex_check_misfile_similarity")
                    + "; a Various Artists original by decision is correct under Various "
                    "Artists: "
                    + _link("plex_check_va_originals_correct")
                    + ") or an album split ("
                    + _link("plex_check_album_siblings")
                    + "). The re-sync runs Plex Sync over the differing files in paced batches of "
                    "whole folders ("
                    + _link("plex_check_resync_batch_size")
                    + ", "
                    + _link("plex_check_resync_pause_seconds")
                    + "), then checks them again; the misfiled-tracks check covers any artist and "
                    "the Plex folder check diagnoses a folder Plex never adds back."
                ),
                DocText(
                    "<b>Joint credits.</b> A joint credit whose MusicBrainz ids name one member "
                    "is diagnosed by Plex check and offered an id rewrite to the full credit's "
                    "ids ("
                    + _link("plex_check_joint_credit_ids")
                    + ", "
                    + _link("joint_credit_ids_lookups")
                    + "). One artist MusicBrainz credits under a joint-looking name (War, "
                    "credited as 'Eric Burdon & War') is a credited name, not a joint credit: "
                    "Plex check accepts the difference and never resyncs it ("
                    + _link("plex_check_credited_names")
                    + "). 'Percy Faith and His Orchestra' and 'Neil Young & Crazy Horse' each "
                    "name one act, not a joint credit ("
                    + _link("joint_credit_non_act_tails")
                    + ", "
                    + _link("joint_credit_single_artist_check")
                    + ")."
                ),
                DocText(
                    "<b>Playlist entries follow moved files.</b> A renamed, moved or replaced "
                    "file is a new Plex item, and Plex's scan deletes the old item with its "
                    "playlist entries. With "
                    + _link("plex_playlist_carry")
                    + " on, the static playlist entries of every file about to move are recorded "
                    "first; once the successor (the renamed file, the FLAC, the kept copy of a "
                    "duplicate) is in Plex, it takes each entry's place, after the nearest entry "
                    "that is still there. A playlist that already holds the successor, or whose "
                    "entry Plex relinked to a copy with the same agent match, is left alone."
                ),
                DocText(
                    "<b>Ratings and plays follow renamed files.</b> Plex keeps a renamed file's "
                    "stars and plays only when it matches the new item to the same track, and "
                    "never its collections and labels. With "
                    + _link("plex_rename_user_data_carry")
                    + " set to carry, they are recorded before the file moves and the Plex sync "
                    "that indexes the new name gives them to the new item: the rating when it has "
                    "none, the plays unless Plex already shows them, and the collections and "
                    "labels it lacks."
                ),
                DocText(
                    "<b>Plex health.</b> Long Plex outages and failed Plex database backups are "
                    "reported ("
                    + _link("plex_outage_alert_minutes")
                    + ", "
                    + _link("plex_database_folder")
                    + ", "
                    + _link("plex_database_backup_check")
                    + ", "
                    + _link("plex_database_backup_max_age_days")
                    + ", "
                    + _link("plex_health_check_minutes")
                    + "). Without a reachable Databases folder, Plex's backups are read from its "
                    "own log download ("
                    + _link("plex_database_backup_fallback")
                    + ", "
                    + _link("plex_database_backup_log_hours")
                    + ")."
                ),
            ),
        ),
        _links(
            "plex_enabled",
            "plex_music_nfo_enabled",
            "plex_sync_mode",
            "plex_refresh_metadata",
            "plex_empty_field_policy",
            "plex_playlist_carry",
            "plex_rename_user_data_carry",
            "plex_rescan_former_folders",
            "plex_read_retry_attempts",
            "plex_read_retry_seconds",
            "artist_unify_plex_sync_all_fields",
            "plex_scan_progress_wait_seconds",
            "plex_scan_wait_max_seconds",
            "plex_scan_end_on_activity",
            "plex_scan_parent_min_siblings",
            "plex_scan_parent_max_subfolders",
            "plex_second_poster_recheck",
            "plex_merge_sync_album_splits",
            "plex_artist_repair_lock_titles",
            "plex_artist_repair_unmatch_contradicting",
            "plex_artist_repair_refile_tracks",
            "plex_artist_repair_joint_credits",
            "plex_artist_merge_require_canonical_tags",
            "plex_artist_merge_agent_match_canonical",
            "plex_artist_merge_multi_match_spelling",
            "plex_various_artists_after_sync",
            "plex_windows_root",
            "plex_server_root",
        ),
        # Providers ------------------------------------------------------------------------
        DocHeading(
            "Providers, rate limits and resilience", "providers", "business-logic/providers"
        ),
        DocDiagram(
            "provider-resilience",
            "Provider request path and resilience",
            "Cache, coalescing, rate limiting and a shared circuit breaker protect every "
            "provider; failed tracks enter a persisted retry queue.",
        ),
        DocDiagram(
            "rate-limits",
            "Provider request ceilings",
            "The Requests per second setting applies to every metadata provider up to its "
            "ceiling. Image previews have their own fixed limiter.",
        ),
        DocTable(
            ("Provider", "Used for", "Needs", "Ceiling"),
            (
                ("MusicBrainz", "Recordings, releases, chronology", "Online lookup", "1 / s"),
                ("AcoustID", "Fingerprint lookup", "Client key", "3 / s"),
                ("Wikidata", "Performer-owned original albums", "Online lookup", "1 / s"),
                ("Apple iTunes", "Catalog tracks, artwork", "Online lookup", "2 / s"),
                ("Deezer", "Catalog tracks, artwork", "Online lookup", "2 / s"),
                (
                    "Discogs",
                    "Master tracklists; linked artwork",
                    "Token for search; optional for artwork",
                    "1 / s",
                ),
                ("Cover Art Archive", "Release and album-group covers", "Online lookup", "1 / s"),
                ("Fanart.tv · TheAudioDB", "Optional covers", "API key", "1 / s"),
                ("Last.fm", "Optional covers", "Your API key and active Last.fm Pro", "1 / s"),
                ("Brave Image Search", "Last-resort covers", "API key", "2 / s"),
            ),
            stretch=(3, 4, 3, 2),
        ),
        bullets(
            "Raise "
            + _link("provider_requests_per_second")
            + " only within provider terms; most providers cap at 1 request per second anyway. "
            "MusicBrainz ("
            + _link("musicbrainz_requests_per_second")
            + ", at most 1/s), Deezer, Apple iTunes (2/s) and AcoustID (3/s) have rates of their "
            "own; the global rate does not slow them.",
            "<b>Fair turns at the provider limits.</b> A search you wait for goes first; a "
            "research run and the other callers (artwork discovery, cover searches) take turns "
            "at each provider's rate by "
            + _link("provider_rate_research_share")
            + " (50 %: alternately), and Activity shows each one's waits at the provider "
            "limits.",
            "<b>A MusicBrainz mirror.</b> A self-hosted "
            + _link("musicbrainz_mirror_url")
            + " lifts MusicBrainz's one request per second ("
            + _link("musicbrainz_mirror_requests_per_second")
            + ", 10 by default) and keeps research going through musicbrainz.org's outages. It "
            "is a server you run (musicbrainz-docker with indexed search: about 350 GB of disk "
            "and 16 GB of RAM); the Cover Art Archive, AcoustID and the other catalogs keep "
            "their own limits. <code>docs/providers.md</code> (Hosting MusicBrainz locally) "
            "describes setting it up.",
            "<b>When the mirror is down.</b> While the MusicBrainz mirror does not answer, "
            "lookups ask musicbrainz.org at its own rate by default, and System status reports "
            "the mirror's health ("
            + _link("musicbrainz_mirror_fallback")
            + ", "
            + _link("musicbrainz_mirror_wait_seconds")
            + ", "
            + _link("musicbrainz_mirror_health_check_minutes")
            + ", "
            + _link("musicbrainz_mirror_alert_minutes")
            + ").",
        ),
        DocDiagram(
            "retry-backoff",
            "Provider retry schedule",
            "Queued tracks are retried after 30 seconds, doubling each attempt up to six hours. "
            "Full Auto and the provider retry job research a track whose retry is due "
            "before deciding, and a retry that is still due is reported as due now.",
        ),
        DocDiagram(
            "time-budgets",
            "Time budgets and timeouts",
            "Fixed time limits that keep one slow source from stalling a batch.",
        ),
        _links(
            "online_lookup_enabled",
            "provider_requests_per_second",
            "musicbrainz_requests_per_second",
            "musicbrainz_mirror_url",
            "musicbrainz_mirror_requests_per_second",
            "deezer_enabled",
            "deezer_requests_per_second",
            "itunes_requests_per_second",
            "acoustid_requests_per_second",
            "provider_rate_research_share",
            "cache_ttl_days",
            "musicbrainz_fixed_id_cache_days",
            "acoustid_credential_ref",
            "discogs_credential_ref",
        ),
        # Performance ----------------------------------------------------------------------
        DocHeading("Batches, performance and concurrency", "tuning", "business-logic/performance"),
        DocDiagram(
            "parallelism",
            "Parallelism by stage",
            "Evidence stages run in parallel lanes; Full Auto decisions and per-track writes "
            "stay serialized.",
        ),
        bullets(
            "<b>Planned batches:</b> Full Auto, the duplicates removal and the managed-recovery "
            "restore take any number of files and plan their own batches: an album, and one "
            "recording's copies, are never split ("
            + _link("full_auto_batch_size")
            + ", "
            + _link("duplicates_batch_max_files")
            + "); each batch keeps its preview, and one that changed since is skipped; an item "
            "refused for the same reason last time is skipped while unchanged ("
            + _link("batch_skip_standing_refusals")
            + "). "
            + _link("batch_failure_policy")
            + " · "
            + _link("batch_failure_limit")
            + ". "
            + safety.FILE_RULE.text,
            "The audio-quality analysis runs beside every write, a tranche job's included: it "
            "only reads files and keeps no profile of a file that changed while it was read.",
            _link("musicbrainz_fixed_id_cache_days")
            + " keeps MusicBrainz lookups by a fixed id (recordings, release groups) longer than "
            "searches: most repeat research reads them again.",
            "Longer " + _link("cache_ttl_days") + " avoids repeat lookups on rescans; shorter "
            "retention frees disk space.",
            _link("artwork_max_parallel_sources") + " trades artwork speed for bandwidth.",
            "A larger " + _link("scan_batch_size") + " commits less often during big scans.",
            "Plex " + _link("plex_sync_mode", "Automatic update mode") + " adds a verification "
            "pass after each write; Manual keeps writes fastest.",
        ),
        DocCollapsible(
            "batches and tranche jobs in detail",
            (
                DocText(
                    "<b>Overlapping batches.</b> A batch's Plex tail runs beside the next "
                    "batch's writes ("
                    + _link("full_auto_plex_tail")
                    + ") and a preview reuses the plan's hashes ("
                    + _link("full_auto_preview_identity_reuse")
                    + "). A whole removal run is restored by its run id and re-synchronized with "
                    "Plex (" + _link("recovery_restore_plex_sync") + ")."
                ),
                DocText(
                    "<b>The Plex tail of a tranche.</b> A tranche's batches leave their delayed "
                    "Plex re-checks to the job's plex step, which compares every written file "
                    "once, at least one settle delay after the batches' verdict ("
                    + _link("tranche_plex_rechecks")
                    + ", "
                    + _link("plex_recheck_delay_seconds")
                    + "); the wait after Artist refreshes follows Plex's activity ("
                    + _link("plex_artist_wait")
                    + "); a difference Plex kept after a sync is not sent again by the same "
                    "batch ("
                    + _link("plex_retry_kept_differences")
                    + "); renamed tracks' edits run in parallel. A tranche's freeze refreshes old "
                    "recovery figures in the background."
                ),
                DocText(
                    "<b>Tranche checks.</b> The tranche preview warns of other unfinished jobs "
                    "naming the same files, and the freeze names the write that changed a frozen "
                    "file. The tranche accuracy check compares a tranche with a Full Auto plan "
                    "made before its review. It checks unaudited files during the freeze ("
                    + _link("tranche_source_checks")
                    + "). "
                    + safety.NAMES_DECIDES.text
                    + " ("
                    + _link("tranche_filename_collisions")
                    + "). Damaged sources come with replacement copies ("
                    + _link("tranche_damaged_source_report")
                    + ")."
                ),
            ),
        ),
        # Settings reference ---------------------------------------------------------------
        DocHeading("Settings reference", "settings", "business-logic/settings-reference"),
        DocText(
            "Every persisted setting, its default and the rule it governs. Select a name to "
            "open that control. Credential fields hold keyring references only — never secrets."
        ),
        DocText(
            "Each setting's full explanation (what it decides, every choice and its effect, "
            "the default and why, the settings it works with, when to change it and what never "
            'changes) is in <a href="doc:settings-details">Settings in detail</a>, and in '
            "Settings behind the round <b>i</b> button beside each setting's name."
        ),
        *_settings_tables(),
        # Tuning ---------------------------------------------------------------------------
        DocHeading("Tuning opportunities", "tuning", "business-logic/tuning"),
        DocText(
            "These limits are fixed today, except where a row says it is already a setting. "
            "They are candidates for future settings; <code>docs/business-logic.md</code> lists "
            "every constant with its source location, suggested range and risk."
        ),
        DocTable(
            ("Rule", "Today", "Suggested setting", "Why"),
            TUNING_OPPORTUNITIES,
            stretch=(3, 3, 3, 4),
        ),
        DocCallout(
            "tip",
            "Settings that behave differently than their label suggests",
            "<b>Web fallback policy</b> only admits web-search covers that were chosen in an "
            "artwork review; Full Auto never embeds an unreviewed web result. <b>Earliest "
            "official release</b> is honoured by Review ranking, while the stored legacy value "
            "<code>prefer_user_edition</code> is treated as Original artist album.",
        ),
    ),
    settings_links=(),
)


# The full explanation of every setting, generated from the references and ui/setting_details
# (the same text as the Settings info buttons and docs/business-logic.md).
SETTINGS_DETAILS_SECTION = DocumentationSection(
    "settings-details",
    "Settings in detail",
    "settings",
    (
        "Every setting in full: what it decides and which operations read it, each choice and "
        "its concrete effect, the default and why, the settings it works with, when to change "
        "it, and what never changes whatever the value."
    ),
    (
        "Each Settings group's settings open with its Show button (or from the contents list). "
        "In Settings, F1 on a setting opens the same text in the Help panel, and Shift+F1 shows "
        "it as What's This help. The round i button beside a setting's name opens it beside the "
        "setting (keyboard: Tab to the button, then Space) wherever it adds more than the row "
        "shows; a setting whose text adds only its default shows that default on its row "
        "instead, with no button. The Settings search also finds a setting by words of its "
        "details.",
    ),
    workspace_row=Workspace.SETTINGS,
    action_label="Open Settings",
    blocks=_settings_details_blocks(),
    action_settings_tab="library",
)
