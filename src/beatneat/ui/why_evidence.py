"""Draft labels for recorded Why sources and the full evidence drawer."""

from __future__ import annotations

from dataclasses import replace

from beatneat.application.why_builder import display_date, versions_text
from beatneat.domain.plugin_provider import is_plugin_evidence
from beatneat.domain.why import WhyDocument, WhySource
from beatneat.messages import Message, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.why_dates import release_date

_SOURCE_MESSAGES = {
    "reviewer": (words.WHY_ORIGIN_REVIEWER_NAME, words.WHY_ORIGIN_REVIEWER_DETAIL),
    "reviewer_note": (words.WHY_ORIGIN_REVIEWER_NOTE_NAME, words.WHY_ORIGIN_REVIEWER_NOTE_DETAIL),
    "written_twin": (words.WHY_ORIGIN_WRITTEN_TWIN_NAME, words.WHY_ORIGIN_WRITTEN_TWIN_DETAIL),
    "fingerprint": (words.WHY_ORIGIN_FINGERPRINT_NAME, words.WHY_ORIGIN_FINGERPRINT_DETAIL),
    "tags": (words.WHY_ORIGIN_TAGS_NAME, words.WHY_ORIGIN_TAGS_DETAIL),
    "file_name": (words.WHY_ORIGIN_FILE_NAME_NAME, words.WHY_ORIGIN_FILE_NAME_DETAIL),
    "folder": (words.WHY_ORIGIN_FOLDER_NAME, words.WHY_ORIGIN_FOLDER_DETAIL),
    "tagger_names": (words.WHY_ORIGIN_TAGGER_NAMES_NAME, words.WHY_ORIGIN_TAGGER_NAMES_DETAIL),
    "musicbrainz": (words.WHY_ORIGIN_MUSICBRAINZ_NAME, words.WHY_ORIGIN_MUSICBRAINZ_DETAIL),
    "exact_source_edition": (
        words.WHY_ORIGIN_EXACT_SOURCE_EDITION_NAME,
        words.WHY_ORIGIN_EXACT_SOURCE_EDITION_DETAIL,
    ),
    "discogs_source_edition": (
        words.WHY_ORIGIN_DISCOGS_SOURCE_EDITION_NAME,
        words.WHY_ORIGIN_DISCOGS_SOURCE_EDITION_DETAIL,
    ),
    "discogs": (words.WHY_ORIGIN_DISCOGS_NAME, words.WHY_ORIGIN_DISCOGS_DETAIL),
    "apple": (words.WHY_ORIGIN_APPLE_NAME, words.WHY_ORIGIN_APPLE_DETAIL),
    "wikidata": (words.WHY_ORIGIN_WIKIDATA_NAME, words.WHY_ORIGIN_WIKIDATA_DETAIL),
    "catalog": (words.WHY_ORIGIN_CATALOG_NAME, words.WHY_ORIGIN_CATALOG_DETAIL),
    "approved_copy": (words.WHY_ORIGIN_APPROVED_COPY_NAME, words.WHY_ORIGIN_APPROVED_COPY_DETAIL),
    "length": (words.WHY_ORIGIN_LENGTH_NAME, words.WHY_ORIGIN_LENGTH_DETAIL),
    "audio": (words.WHY_ORIGIN_AUDIO_NAME, words.WHY_ORIGIN_AUDIO_DETAIL),
    "rules": (words.WHY_ORIGIN_RULES_NAME, words.WHY_ORIGIN_RULES_DETAIL),
    "genre": (words.WHY_ORIGIN_GENRE_NAME, words.WHY_ORIGIN_GENRE_DETAIL),
    "web": (words.WHY_ORIGIN_WEB_NAME, words.WHY_ORIGIN_WEB_DETAIL),
    "plex": (words.WHY_ORIGIN_PLEX_NAME, words.WHY_ORIGIN_PLEX_DETAIL),
}

# Each kind has a short label for the drawer and complete descriptions for the panel.
_KINDS: dict[str, tuple[Message, tuple[Message, ...]]] = {
    "exact_source_edition": (
        words.WHY_EVIDENCE_KIND_EXACT_SOURCE_EDITION,
        (words.WHY_ORIGIN_EXACT_SOURCE_EDITION_DETAIL,),
    ),
    "deep_research_cue": (
        words.WHY_EVIDENCE_KIND_DEEP_RESEARCH_CUE,
        (words.WHY_EVIDENCE_DETAIL_DEEP_RESEARCH_CUE,),
    ),
    "recording_search": (
        words.WHY_EVIDENCE_KIND_RECORDING_SEARCH,
        (words.WHY_ORIGIN_MUSICBRAINZ_DETAIL,),
    ),
    "recording": (words.WHY_EVIDENCE_KIND_RECORDING, (words.WHY_EVIDENCE_DETAIL_RECORDING,)),
    "release_chronology": (
        words.WHY_EVIDENCE_KIND_RELEASE_CHRONOLOGY,
        (words.WHY_ORIGIN_MUSICBRAINZ_DETAIL,),
    ),
    "release_context": (
        words.WHY_EVIDENCE_KIND_RELEASE_CONTEXT,
        (words.WHY_EVIDENCE_DETAIL_RELEASE_CONTEXT,),
    ),
    "performer_credit": (
        words.WHY_EVIDENCE_KIND_PERFORMER_CREDIT,
        (words.WHY_EVIDENCE_DETAIL_PERFORMER_CREDIT,),
    ),
    "duration_integrity": (
        words.WHY_EVIDENCE_KIND_DURATION_INTEGRITY,
        (
            words.WHY_EVIDENCE_DETAIL_DURATION_INTEGRITY,
            words.WHY_EVIDENCE_DETAIL_DURATION_INTEGRITY_NO,
        ),
    ),
    "duration_reference_unavailable": (
        words.WHY_EVIDENCE_KIND_DURATION_REFERENCE_UNAVAILABLE,
        (words.WHY_EVIDENCE_DETAIL_DURATION_REFERENCE_UNAVAILABLE_NO,),
    ),
    "original_album_version_duration": (
        words.WHY_EVIDENCE_KIND_ORIGINAL_ALBUM_VERSION_DURATION,
        (
            words.WHY_EVIDENCE_DETAIL_ORIGINAL_ALBUM_VERSION_DURATION,
            words.WHY_EVIDENCE_DETAIL_ORIGINAL_ALBUM_VERSION_DURATION_NO,
        ),
    ),
    "genre_catalog_context": (
        words.WHY_EVIDENCE_KIND_GENRE_CATALOG_CONTEXT,
        (words.WHY_ORIGIN_GENRE_DETAIL,),
    ),
    "original_album_web_search": (
        words.WHY_EVIDENCE_KIND_ORIGINAL_ALBUM_WEB_SEARCH,
        (words.WHY_EVIDENCE_DETAIL_ORIGINAL_ALBUM_WEB_SEARCH,),
    ),
    "independent_studio_album": (
        words.WHY_EVIDENCE_KIND_INDEPENDENT_STUDIO_ALBUM,
        (words.WHY_EVIDENCE_DETAIL_INDEPENDENT_STUDIO_ALBUM,),
    ),
    "exact_fingerprint_original_release": (
        words.WHY_EVIDENCE_KIND_EXACT_FINGERPRINT_ORIGINAL_RELEASE,
        (words.WHY_EVIDENCE_DETAIL_EXACT_FINGERPRINT_ORIGINAL_RELEASE,),
    ),
    "fingerprint_cohort_original_release": (
        words.WHY_EVIDENCE_KIND_FINGERPRINT_COHORT_ORIGINAL_RELEASE,
        (words.WHY_EVIDENCE_DETAIL_FINGERPRINT_COHORT_ORIGINAL_RELEASE,),
    ),
    "fingerprint": (words.WHY_EVIDENCE_KIND_FINGERPRINT, (words.WHY_EVIDENCE_DETAIL_FINGERPRINT,)),
    "identity_conflict_fingerprint": (
        words.WHY_EVIDENCE_KIND_IDENTITY_CONFLICT_FINGERPRINT,
        (words.WHY_EVIDENCE_DETAIL_IDENTITY_CONFLICT_FINGERPRINT_NO,),
    ),
    "identity_risk_fingerprint": (
        words.WHY_EVIDENCE_KIND_IDENTITY_RISK_FINGERPRINT,
        (words.WHY_EVIDENCE_DETAIL_IDENTITY_RISK_FINGERPRINT_NO,),
    ),
    "metadata_similarity": (
        words.WHY_EVIDENCE_KIND_METADATA_SIMILARITY,
        (
            words.WHY_EVIDENCE_DETAIL_METADATA_SIMILARITY,
            words.WHY_EVIDENCE_DETAIL_METADATA_SIMILARITY_NO,
        ),
    ),
    "filename_identity": (
        words.WHY_EVIDENCE_KIND_FILENAME_IDENTITY,
        (
            words.WHY_EVIDENCE_DETAIL_FILENAME_IDENTITY,
            words.WHY_EVIDENCE_DETAIL_FILENAME_IDENTITY_NO,
        ),
    ),
    "filename_only_identity": (
        words.WHY_EVIDENCE_KIND_FILENAME_ONLY_IDENTITY,
        (words.WHY_EVIDENCE_DETAIL_FILENAME_ONLY_IDENTITY,),
    ),
    "artist_identity_conflict": (
        words.WHY_EVIDENCE_KIND_ARTIST_IDENTITY_CONFLICT,
        (words.WHY_EVIDENCE_DETAIL_ARTIST_IDENTITY_CONFLICT_NO,),
    ),
    "embedded_identity_conflict": (
        words.WHY_EVIDENCE_KIND_EMBEDDED_IDENTITY_CONFLICT,
        (words.WHY_EVIDENCE_DETAIL_EMBEDDED_IDENTITY_CONFLICT_NO,),
    ),
    "earliest_qualifying_release": (
        words.WHY_EVIDENCE_KIND_EARLIEST_QUALIFYING_RELEASE,
        (words.WHY_EVIDENCE_DETAIL_EARLIEST_QUALIFYING_RELEASE,),
    ),
    "discogs_release_corroboration": (
        words.WHY_EVIDENCE_KIND_DISCOGS_RELEASE_CORROBORATION,
        (words.WHY_EVIDENCE_DETAIL_DISCOGS_RELEASE_CORROBORATION,),
    ),
    "discogs_master_tracklist": (
        words.WHY_EVIDENCE_KIND_DISCOGS_MASTER_TRACKLIST,
        (words.WHY_EVIDENCE_DETAIL_DISCOGS_MASTER_TRACKLIST,),
    ),
    "discogs_release_proof": (
        words.WHY_EVIDENCE_KIND_DISCOGS_RELEASE_PROOF,
        (words.WHY_EVIDENCE_DETAIL_DISCOGS_RELEASE_PROOF,),
    ),
    "discogs_style_genre": (
        words.WHY_EVIDENCE_KIND_DISCOGS_STYLE_GENRE,
        (words.WHY_EVIDENCE_DETAIL_DISCOGS_STYLE_GENRE,),
    ),
    "library_fingerprint_match": (
        words.WHY_EVIDENCE_KIND_LIBRARY_FINGERPRINT_MATCH,
        (words.WHY_EVIDENCE_DETAIL_LIBRARY_FINGERPRINT_MATCH,),
    ),
    "approved_twin_decision": (
        words.WHY_EVIDENCE_KIND_APPROVED_TWIN_DECISION,
        (words.WHY_ORIGIN_APPROVED_COPY_DETAIL,),
    ),
    "fingerprint_edit_parent_album": (
        words.WHY_EVIDENCE_KIND_FINGERPRINT_EDIT_PARENT_ALBUM,
        (words.WHY_EVIDENCE_DETAIL_FINGERPRINT_EDIT_PARENT_ALBUM,),
    ),
    "va_library_copy_reopen": (
        words.WHY_EVIDENCE_KIND_VA_LIBRARY_COPY_REOPEN,
        (words.WHY_EVIDENCE_DETAIL_VA_LIBRARY_COPY_REOPEN_NO,),
    ),
    "compilation_only_fallback": (
        words.WHY_EVIDENCE_KIND_COMPILATION_ONLY_FALLBACK,
        (words.WHY_EVIDENCE_DETAIL_COMPILATION_ONLY_FALLBACK_NO,),
    ),
    "earlier_album_recording_chronology": (
        words.WHY_EVIDENCE_KIND_EARLIER_ALBUM_RECORDING_CHRONOLOGY,
        (words.WHY_EVIDENCE_DETAIL_EARLIER_ALBUM_RECORDING_CHRONOLOGY_NO,),
    ),
    "earlier_album_classification_pending": (
        words.WHY_EVIDENCE_KIND_EARLIER_ALBUM_CLASSIFICATION_PENDING,
        (words.WHY_EVIDENCE_DETAIL_EARLIER_ALBUM_CLASSIFICATION_PENDING_NO,),
    ),
    "stereo_rerecording": (
        words.WHY_EVIDENCE_KIND_STEREO_RERECORDING,
        (words.WHY_EVIDENCE_DETAIL_STEREO_RERECORDING_NO,),
    ),
    "rule_conflict": (words.WHY_EVIDENCE_KIND_RULE_CONFLICT, (words.WHY_ORIGIN_RULES_DETAIL,)),
    "manual_values_note": (
        words.WHY_EVIDENCE_KIND_MANUAL_VALUES_NOTE,
        (words.WHY_ORIGIN_REVIEWER_NOTE_DETAIL,),
    ),
    "byte_identical_twin_write": (
        words.WHY_EVIDENCE_KIND_BYTE_IDENTICAL_TWIN_WRITE,
        (words.WHY_EVIDENCE_DETAIL_BYTE_IDENTICAL_TWIN_WRITE,),
    ),
    "byte_identical_twin_cover": (
        words.WHY_EVIDENCE_KIND_BYTE_IDENTICAL_TWIN_COVER,
        (words.WHY_EVIDENCE_DETAIL_BYTE_IDENTICAL_TWIN_WRITE,),
    ),
    "musicbrainz_recheck": (
        words.WHY_EVIDENCE_KIND_MUSICBRAINZ_RECHECK,
        (words.WHY_EVIDENCE_DETAIL_MUSICBRAINZ_RECHECK,),
    ),
}

_OPENINGS: dict[str, tuple[Message, ...]] = {
    "fingerprint": (
        words.WHY_EVIDENCE_OPENING_RECORDING_LEAD,
        words.WHY_EVIDENCE_DETAIL_FINGERPRINT,
    ),
    "file_name": (
        words.WHY_EVIDENCE_OPENING_FILE_LEAD,
        words.WHY_EVIDENCE_DETAIL_FILENAME_ONLY_IDENTITY,
    ),
    "tags": (words.WHY_EVIDENCE_OPENING_TAGS_LEAD,),
    "musicbrainz": (
        words.WHY_EVIDENCE_OPENING_HISTORY,
        words.WHY_EVIDENCE_OPENING_RELEASE_DATA,
    ),
    "length": (words.WHY_EVIDENCE_OPENING_REFERENCE,),
}

_CATALOG_DETAILS = {
    "original_album_web_search": words.WHY_EVIDENCE_OPENING_CATALOG_ORIGINAL,
    "independent_studio_album": words.WHY_EVIDENCE_OPENING_CATALOG_STUDIO,
}


def _description(source: WhySource, default: Message) -> str:
    kind, value, original = source.detail_kind, source.detail_value, source.detail
    if kind is None:
        return original  # A provider, reviewer or file supplied this text.
    if value:
        if source.id == "written_twin":
            message = words.WHY_EVIDENCE_OPENING_WRITTEN
            if original == message.text.format(date=display_date(value)):
                date = release_date(value)
                translated = message(date=date)
                return original if translated == message.text.format(date=date) else translated
        elif source.id == "approved_copy":
            message = words.WHY_EVIDENCE_OPENING_TWIN
            if original == message.text.format(folder=value):
                return message(folder=value)
        elif source.id == "catalog" and kind in _CATALOG_DETAILS:
            message = _CATALOG_DETAILS[kind]
            if original == message.text.format(name=value):
                return message(name=value)
        return original
    if kind:
        entry = _KINDS.get(kind)
        choices = entry[1] if entry else ()
    else:
        if original == default.text:
            return default()
        if source.id in {"apple", "musicbrainz", "wikidata", "discogs", "catalog"}:
            message = words.WHY_EVIDENCE_OPENING_NAMES_ALBUM
            if original == message.text:
                return message()
        choices = _OPENINGS.get(source.id, ())
    return next((detail() for detail in choices if original == detail.text), original)


def display_source(source: WhySource) -> WhySource:
    """Render a built-in source for a recorded explanation. Keep custom words intact."""
    pair = _SOURCE_MESSAGES.get(source.id)
    if not viewing_draft() or pair is None or source.name != pair[0].text:
        return source
    label, default = pair
    return replace(source, name=label(), detail=_description(source, default))


# Match both the source and the kind. A third party can supply the same words.
_DRAWER_SOURCES: dict[str, tuple[Message, ...]] = {
    "metadata_similarity": (words.WHY_EVIDENCE_SOURCE_TAGS,),
    "filename_identity": (words.WHY_EVIDENCE_SOURCE_FILENAME,),
    "embedded_identity_conflict": (words.WHY_EVIDENCE_SOURCE_NAMES,),
    "library_fingerprint_match": (words.WHY_EVIDENCE_SOURCE_APPROVED,),
    "approved_twin_decision": (words.WHY_EVIDENCE_SOURCE_APPROVED,),
    "va_library_copy_reopen": (words.WHY_EVIDENCE_SOURCE_APPROVED,),
    "filename_only_identity": (words.WHY_EVIDENCE_SOURCE_FILENAME_LOCAL,),
    "duration_reference_unavailable": (words.WHY_EVIDENCE_SOURCE_DEEP,),
    "duration_integrity": (words.WHY_EVIDENCE_SOURCE_INDEXED,),
    "deep_research_cue": (words.WHY_EVIDENCE_SOURCE_LOCAL,),
    "artist_identity_conflict": (words.WHY_EVIDENCE_SOURCE_LOCAL,),
    "exact_source_edition": (
        words.WHY_EVIDENCE_SOURCE_MUSICBRAINZ,
        words.WHY_EVIDENCE_SOURCE_DISCOGS,
    ),
    "discogs_style_genre": (words.WHY_EVIDENCE_SOURCE_STYLES,),
    "stereo_rerecording": (words.WHY_EVIDENCE_SOURCE_AUDIO,),
    "rule_conflict": (words.WHY_EVIDENCE_SOURCE_RULES,),
    "byte_identical_twin_write": (words.WHY_EVIDENCE_SOURCE_TRANSACTIONS,),
    "byte_identical_twin_cover": (words.WHY_EVIDENCE_SOURCE_TRANSACTIONS,),
    "manual_values_note": (words.WHY_EVIDENCE_SOURCE_REVIEWER,),
}


def evidence_labels(source: str, kind: str) -> tuple[str, str]:
    """Drawer captions only. Neither the stored evidence nor its summary is rewritten."""
    if not viewing_draft() or kind not in _KINDS or is_plugin_evidence(kind, source):
        return source, kind.replace("_", " ")
    choices = _DRAWER_SOURCES.get(kind, ())
    label = next((msg() for msg in choices if msg.text == source), source)
    return label, _KINDS[kind][0]()


_STATUSES = {
    msg.text: msg
    for msg in (
        words.WHY_EVIDENCE_EDITION_OFFICIAL,
        words.WHY_EVIDENCE_EDITION_PROMO,
        words.WHY_EVIDENCE_EDITION_BOOTLEG,
        words.WHY_EVIDENCE_EDITION_WITHDRAWN,
        words.WHY_EVIDENCE_EDITION_CANCELLED,
        words.WHY_EVIDENCE_EDITION_PSEUDO,
    )
}


def display_edition(edition: str) -> str:
    """Accept only the expected status alone or a two-letter territory and status."""
    if not viewing_draft():
        return edition
    country, separator, status = edition.rpartition(" · ")
    if separator and not (
        len(country) == 2 and country.isascii() and country.isalpha() and country.isupper()
    ):
        return edition
    message = _STATUSES.get(status)
    return country + separator + message() if message else edition


_VERSIONS = {
    "Original-album verification": words.WHY_EVIDENCE_VERSION_VERIFICATION,
    "Written-twin check": words.WHY_EVIDENCE_VERSION_WRITTEN,
    "Rule set": words.WHY_EVIDENCE_VERSION_RULES,
}


def drawer_versions(document: WhyDocument) -> str:
    """Keep older version lines together if any entry is unfamiliar."""
    if not document.versions:
        return ""
    if (
        document.origin == "recorded"
        and viewing_draft()
        and all(item.name in _VERSIONS for item in document.versions)
    ):
        items = " · ".join(_VERSIONS[item.name](version=item.version) for item in document.versions)
        return words.WHY_EVIDENCE_VERSION_CAPTION(items=items)
    return f"Versions: {versions_text(document)}"
