"""The detailed explanation of every setting; see ``model.py``.

Each module holds the details of one group of Settings rows, keyed by the ``UserSettings`` field.
A new setting gets its ``SettingDetails`` in the module of its Settings tab (or group);
``tests/unit/test_setting_details.py`` names every field without one. Module names that carry a
version number name the release that added the group; the text describes current behavior.
"""

from __future__ import annotations

from collections.abc import Mapping

from beatneat.ui.setting_details import (
    accuracy_engine,
    accuracy_evidence,
    ai_evidence,
    album_choice,
    albums_view,
    appearance,
    artwork,
    assistant,
    audio_trim,
    browser_review,
    commercial_recognition,
    cover_facts,
    curation_rules,
    curation_rules_0790,
    curation_rules_0791,
    curation_rules_0792,
    curation_rules_0794,
    database_storage,
    decode_verify,
    duplicate_quality,
    field_policies,
    fingerprint_failures,
    genres,
    hard_tracks,
    inbox,
    integrations_artists,
    integrations_plex,
    integrity,
    library_decisions,
    library_duplicates,
    library_general,
    library_statistics,
    loudness,
    media_servers,
    missing_albums,
    mood,
    musicbrainz_recheck,
    naming,
    notifications,
    operation_runs,
    overnight_measure,
    parallel_work,
    planned_batches,
    plex_check,
    plugins,
    production_fixes,
    production_fixes_0792,
    production_fixes_0793,
    providers,
    release_rules,
    representative_covers,
    rereview,
    research_0794b,
    review_evidence,
    safety,
    settings_workspace,
    sound,
    throughput_0794a,
    tool_defaults,
    tranche_jobs,
    v0795,
    v0796a,
    v0796b,
    v0796c,
    v0797a,
    v0797b,
    v0798a,
    v0798b,
    v0799,
    v0800,
    v0801,
    v0837la,
    values_approval,
)
from beatneat.ui.setting_details.model import SettingDetails, SettingOption


def _merge(*groups: Mapping[str, SettingDetails]) -> dict[str, SettingDetails]:
    merged: dict[str, SettingDetails] = {}
    for group in groups:
        for field, details in group.items():
            if field in merged:
                raise ValueError(f"The details of {field} are defined twice.")
            merged[field] = details
    return merged


SETTING_DETAILS: dict[str, SettingDetails] = _merge(
    # Settings > Library: locations, Full Auto, reviewer decisions, re-review, duplicates.
    tool_defaults.DETAILS,
    library_general.DETAILS,
    mood.DETAILS,
    # 0.8.4 part C: the library statistics history.
    library_statistics.DETAILS,
    # 0.8.14: the cover facts.
    cover_facts.DETAILS,
    # 0.8.35 (part QD): worker processes and the share's read lanes.
    parallel_work.DETAILS,
    library_decisions.DETAILS,
    rereview.DETAILS,
    library_duplicates.DETAILS,
    duplicate_quality.DETAILS,
    planned_batches.DETAILS,
    # Settings > Providers and Naming: providers, naming, the album-choice and curation rules.
    providers.DETAILS,
    commercial_recognition.DETAILS,
    # The Assistant side panel (Settings > Providers > Assistant).
    assistant.DETAILS,
    # 0.8.37 part AI: the AI research report and cover image reading.
    ai_evidence.DETAILS,
    naming.DETAILS,
    album_choice.DETAILS,
    release_rules.DETAILS,
    accuracy_engine.DETAILS,
    accuracy_evidence.DETAILS,
    curation_rules.DETAILS,
    curation_rules_0790.DETAILS,
    curation_rules_0791.DETAILS,
    curation_rules_0792.DETAILS,
    curation_rules_0794.DETAILS,
    research_0794b.DETAILS,
    # 0.8.61: the Missing albums report (Settings > Identification and research > Research).
    missing_albums.DETAILS,
    # 0.8.37 part AC: evidence for hard tracks.
    hard_tracks.DETAILS,
    # 0.8.61: Check matched tracks against MusicBrainz.
    musicbrainz_recheck.DETAILS,
    # 0.8.64: measure mood, tempo and key overnight.
    overnight_measure.DETAILS,
    # Groups of rows added together across several Settings tabs.
    v0795.DETAILS,
    v0796a.DETAILS,
    v0796b.DETAILS,
    v0796c.DETAILS,
    v0797a.DETAILS,
    v0797b.DETAILS,
    v0798a.DETAILS,
    v0798b.DETAILS,
    # 0.8.37 part QX: the scheduled manifest check and the comparison with backup copies.
    inbox.DETAILS,
    integrity.DETAILS,
    v0799.DETAILS,
    v0800.DETAILS,
    v0801.DETAILS,
    # 0.8.37 (part LA): punctuation research adds, hidden folders, former folders.
    v0837la.DETAILS,
    # 0.8.x (unreleased; part C): values that match their approval.
    values_approval.DETAILS,
    # 0.8.x (unreleased; part Y): personal words in names, older fingerprint failures.
    fingerprint_failures.DETAILS,
    # Settings > Artwork and Integrations.
    artwork.DETAILS,
    representative_covers.DETAILS,
    # Settings > Covers and art > Albums view: the Albums view's Small cover and live shows.
    albums_view.DETAILS,
    # Settings > Tags and names > Genres.
    genres.DETAILS,
    # 0.8.37 (part RP): the field write policies and the Full decode check.
    field_policies.DETAILS,
    decode_verify.DETAILS,
    loudness.DETAILS,
    sound.DETAILS,
    audio_trim.DETAILS,
    integrations_plex.DETAILS,
    media_servers.DETAILS,
    plex_check.DETAILS,
    integrations_artists.DETAILS,
    # 0.8.62 (T0913): Review in a browser.
    browser_review.DETAILS,
    operation_runs.DETAILS,
    tranche_jobs.DETAILS,
    production_fixes.DETAILS,
    production_fixes_0792.DETAILS,
    production_fixes_0793.DETAILS,
    throughput_0794a.DETAILS,
    # Settings > Safety and Appearance & diagnostics.
    safety.DETAILS,
    # 0.8.x (unreleased; part Z): how the database stores its large documents.
    database_storage.DETAILS,
    appearance.DETAILS,
    # 0.8.4 (part B): Windows notifications for long jobs.
    notifications.DETAILS,
    # 0.8.5: Review's evidence drawer.
    review_evidence.DETAILS,
    # The Settings workspace's starting profile and Always show advanced.
    settings_workspace.DETAILS,
    # 0.8.62: Settings > Plugins (plugins that propose).
    plugins.DETAILS,
)

__all__ = ["SETTING_DETAILS", "SettingDetails", "SettingOption"]
