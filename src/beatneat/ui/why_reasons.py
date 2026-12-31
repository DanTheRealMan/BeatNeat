"""Present a complete recorded Review reason in the reader's language."""

from __future__ import annotations

from dataclasses import replace

from beatneat.application.why_rules import RULES_BY_ID
from beatneat.domain.why import WhyReviewReason
from beatneat.messages import viewing_draft
from beatneat.ui import messages_review
from beatneat.ui import review_messages as words

_REASONS = {
    "identity.fingerprint_over_file_name": words.WHY_REASON_IDENTITY_FINGERPRINT_OVER_FILE_NAME,
    "identity.machine_renamed_file_name": words.WHY_REASON_IDENTITY_MACHINE_RENAMED_FILE_NAME,
    "identity.fingerprint_conflict": words.WHY_REASON_IDENTITY_FINGERPRINT_CONFLICT,
    "identity.fingerprint_risk": words.WHY_REASON_IDENTITY_FINGERPRINT_RISK,
    "identity.unfingerprintable": words.WHY_REASON_IDENTITY_UNFINGERPRINTABLE,
    "identity.fingerprint_disagrees": words.WHY_REASON_IDENTITY_FINGERPRINT_DISAGREES,
    "identity.other_version": words.WHY_REASON_IDENTITY_OTHER_VERSION,
    "identity.other_act_recording": words.WHY_REASON_IDENTITY_OTHER_ACT_RECORDING,
    "identity.other_song_recording": messages_review.OTHER_SONG_REASON,
    "identity.later_remake": words.WHY_REASON_IDENTITY_LATER_REMAKE,
    "identity.live_source": words.WHY_REASON_IDENTITY_LIVE_SOURCE,
    "identity.remix_source": words.WHY_REASON_IDENTITY_REMIX_SOURCE,
    "identity.name_tag_acts": words.WHY_REASON_IDENTITY_NAME_TAG_ACTS,
    "identity.instrumental_file_name": words.WHY_REASON_IDENTITY_INSTRUMENTAL_FILE_NAME,
    "identity.duration_mismatch": words.WHY_REASON_IDENTITY_DURATION_MISMATCH,
    "identity.stereo_rerecording": words.WHY_REASON_IDENTITY_STEREO_RERECORDING,
    "identity.tagger_names_conflict": words.WHY_REASON_IDENTITY_TAGGER_NAMES_CONFLICT,
    "identity.near_match_mix_review": words.WHY_REASON_IDENTITY_NEAR_MATCH_MIX_REVIEW,
    "identity.soundtrack_rerecording_undecided": words.WHY_REASON_IDENTITY_SOUNDTRACK_VERSIONS,
    "identity.classical_va_copy": words.WHY_REASON_IDENTITY_CLASSICAL_VA_COPY,
    "album.approved_twins_offered": words.WHY_REASON_ALBUM_APPROVED_TWINS_OFFERED,
    "album.approved_twins_conflict": words.WHY_REASON_ALBUM_APPROVED_TWINS_CONFLICT,
    "album.approved_copies_disagree": words.WHY_REASON_ALBUM_APPROVED_COPIES_DISAGREE,
    "album.approved_copy_uncorroborated": words.WHY_REASON_ALBUM_APPROVED_COPY_UNCORROBORATED,
    "album.va_copy_not_evidence": words.WHY_REASON_ALBUM_VA_COPY_NOT_EVIDENCE,
    "album.single_much_later_album": words.WHY_REASON_ALBUM_SINGLE_MUCH_LATER_ALBUM,
    "album.album_before_single_review": words.WHY_REASON_ALBUM_ALBUM_BEFORE_SINGLE_REVIEW,
    "album.album_predates_single": words.WHY_REASON_ALBUM_ALBUM_PREDATES_SINGLE,
    "album.single_soundtrack_unordered": words.WHY_REASON_ALBUM_SINGLE_SOUNDTRACK_UNORDERED,
    "album.unordered_single_hits_review": words.WHY_REASON_ALBUM_UNORDERED_SINGLE_HITS_REVIEW,
    "album.unordered_single_compilation_review": words.WHY_REASON_ALBUM_SINGLE_COMPILATION_DATES,
    "album.hits_collection": words.WHY_REASON_ALBUM_HITS_COLLECTION,
    "album.hits_collection_debut": words.WHY_REASON_ALBUM_HITS_COLLECTION_DEBUT,
    "album.collection_new_recording": words.WHY_REASON_ALBUM_COLLECTION_NEW_RECORDING,
    "album.hits_compilation_lead": words.WHY_REASON_ALBUM_HITS_COMPILATION_LEAD,
    "album.materially_later": words.WHY_REASON_ALBUM_MATERIALLY_LATER,
    "album.later_bonus_track": words.WHY_REASON_ALBUM_LATER_BONUS_TRACK,
    "album.earlier_album_same_song": words.WHY_REASON_ALBUM_EARLIER_ALBUM_SAME_SONG,
    "album.tracklist_title_mismatch": words.WHY_REASON_ALBUM_TRACKLIST_TITLE_MISMATCH,
    "album.part_of_same_year_album": words.WHY_REASON_ALBUM_PART_OF_SAME_YEAR_ALBUM,
    "album.bonus_edition_track": words.WHY_REASON_ALBUM_BONUS_EDITION_TRACK,
    "album.undated_edition": words.WHY_REASON_ALBUM_UNDATED_EDITION,
    "album.reissue_series": words.WHY_REASON_ALBUM_REISSUE_SERIES,
    "album.earlier_compilation_debut": words.WHY_REASON_ALBUM_EARLIER_COMPILATION_DEBUT,
    "album.source_compilation_debut": words.WHY_REASON_ALBUM_SOURCE_COMPILATION_DEBUT,
    "album.postdates_source": words.WHY_REASON_ALBUM_POSTDATES_SOURCE,
    "album.catalog_predates_recording": words.WHY_REASON_ALBUM_CATALOG_PREDATES_RECORDING,
    "album.edit_era_unproven": words.WHY_REASON_ALBUM_EDIT_ERA_UNPROVEN,
    "album.only_later_albums": words.WHY_REASON_ALBUM_ONLY_LATER_ALBUMS,
    "album.flagged_release_alternative": words.WHY_REASON_ALBUM_FLAGGED_RELEASE_ALTERNATIVE,
    "album.flagged_routed_below_clean": words.WHY_REASON_ALBUM_FLAGGED_ROUTED_BELOW_CLEAN,
    "album.edition_only_release": words.WHY_REASON_ALBUM_EDITION_ONLY_RELEASE,
    "album.mixed_credit_soundtrack": words.WHY_REASON_ALBUM_MIXED_CREDIT_SOUNDTRACK,
    "album.va_soundtrack_lead_act": words.WHY_REASON_ALBUM_VA_SOUNDTRACK_LEAD_ACT,
    "album.duet_partner_album": words.WHY_REASON_ALBUM_DUET_PARTNER_ALBUM,
    "album.duet_second_artist_review": words.WHY_REASON_ALBUM_DUET_SECOND_ARTIST_REVIEW,
    "album.same_day_duet_review": words.WHY_REASON_ALBUM_SAME_DAY_DUET_REVIEW,
    "album.debut_best_of": words.WHY_REASON_ALBUM_DEBUT_BEST_OF,
    "album.debut_singles_collection": words.WHY_REASON_ALBUM_DEBUT_SINGLES_COLLECTION,
    "album.country_editions_review": words.WHY_REASON_ALBUM_COUNTRY_EDITIONS_REVIEW,
    "album.edit_b_side_parent": words.WHY_REASON_ALBUM_EDIT_B_SIDE_PARENT,
    "album.long_version_first_release": words.WHY_REASON_ALBUM_LONG_VERSION_FIRST_RELEASE,
    "album.hits_bonus_disc_review": words.WHY_REASON_ALBUM_HITS_BONUS_DISC_REVIEW,
    "album.remix_album_unconfirmed": words.WHY_REASON_ALBUM_REMIX_ALBUM_UNCONFIRMED,
    "album.built_from_chronology": words.WHY_REASON_ALBUM_BUILT_FROM_CHRONOLOGY,
    "album.band_release": words.WHY_REASON_ALBUM_BAND_RELEASE,
    "album.discogs_only": words.WHY_REASON_ALBUM_DISCOGS_ONLY,
    "album.discogs_same_year_singles": words.WHY_REASON_ALBUM_DISCOGS_SAME_YEAR_SINGLES,
    "album.discogs_later_album": words.WHY_REASON_ALBUM_DISCOGS_LATER_ALBUM,
    "album.tracklist_membership_unverified": words.WHY_REASON_ALBUM_TRACKLIST_MEMBERSHIP_UNVERIFIED,
    "album.earlier_classified_album": words.WHY_REASON_ALBUM_EARLIER_CLASSIFIED_ALBUM,
    "album.earlier_album_pending": words.WHY_REASON_ALBUM_EARLIER_ALBUM_PENDING,
    "album.version_length_differs": words.WHY_REASON_ALBUM_VERSION_LENGTH_DIFFERS,
    "album.compilation_fallback": words.WHY_REASON_ALBUM_COMPILATION_FALLBACK,
    "date.catalog_conflict": words.WHY_REASON_DATE_CATALOG_CONFLICT,
    "date.precision_uncorroborated": words.WHY_REASON_DATE_PRECISION_UNCORROBORATED,
    "names.soundtrack_credit_unverified": words.WHY_REASON_NAMES_SOUNDTRACK_CREDIT_UNVERIFIED,
    "names.soundtrack_stage_unverified": words.WHY_REASON_NAMES_SOUNDTRACK_STAGE_UNVERIFIED,
    "names.soloist_credit": words.WHY_REASON_NAMES_SOLOIST_CREDIT,
    "names.composer_credit": words.WHY_REASON_NAMES_COMPOSER_CREDIT,
    "names.composer_as_performer": words.WHY_REASON_NAMES_COMPOSER_AS_PERFORMER,
    "album.reopened_kept_compilation": words.WHY_REASON_ALBUM_REOPENED_KEPT_COMPILATION,
    "album.reopened_kept_album": words.WHY_REASON_ALBUM_REOPENED_KEPT_ALBUM,
    "sources.musicbrainz_changed_since_match": words.WHY_REASON_SOURCES_MUSICBRAINZ_CHANGE,
}


def display_reason(reason: WhyReviewReason) -> WhyReviewReason:
    """Use the rule ID and its original inputs. Older and custom text stays intact."""
    rule = reason.rule
    if rule is None or not viewing_draft():
        return reason
    spec = RULES_BY_ID.get(rule.id)
    message = _REASONS.get(rule.id)
    if spec is None or rule != spec.ref or message is None:
        return reason
    values: dict[str, str] = {}
    if message is words.WHY_REASON_IDENTITY_FINGERPRINT_OVER_FILE_NAME:
        if reason.file_name is None:
            message = words.WHY_REASON_IDENTITY_FINGERPRINT_OVER_FILE_NAME_UNNAMED
        else:
            values["file_name"] = reason.file_name
    if message.text.format(**values) != reason.text:
        return reason
    return replace(reason, text=message(**values))
