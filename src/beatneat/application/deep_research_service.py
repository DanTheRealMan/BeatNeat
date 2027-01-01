"""Cue-driven, duration-aware research for fingerprinted tracks left unresolved."""

from __future__ import annotations

import logging
import os
import re
import stat
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from difflib import SequenceMatcher
from functools import lru_cache, partial
from pathlib import Path
from time import monotonic
from typing import Any, Final, Literal, Protocol, TypeVar, cast

from beatneat.application.credit_model import (
    COMPOSER_AS_PERFORMER_MARKER,
    COMPOSER_CREDIT_MARKER,
    DEFAULT_CREDIT_MODEL_POLICY,
    PERFORMER_LEAD_SOURCE,
    ComposerCue,
    CreditModelPolicy,
    RecordingCredit,
    artist_tag_composer_cue,
    credited_song_title,
    credits_composer,
    names_song,
    performer_from_recordings,
    tagged_artist_performs,
    with_composer_as_performer,
    with_performer_credit,
)
from beatneat.application.disc_titles import refresh_researched_disc_title
from beatneat.application.discogs_proof import (
    DEFAULT_DISCOGS_PROOF_POLICY,
    DISCOGS_PROOF_PROVIDER,
    DiscogsLookups,
    DiscogsProofPolicy,
    choose_discogs_proof,
    corroboration_evidence,
    discogs_proof_proposals,
    discogs_song_entries,
    earliest_release_year,
    later_artist_album,
    with_discogs_markers,
)
from beatneat.application.exact_edition import ExactEditionGateway, with_exact_edition_evidence
from beatneat.application.home_overview import plural
from beatneat.application.identification_service import (
    CurrentFingerprintRequired,
    IdentificationOutcome,
    _duration_materially_conflicts,
    _edition_label,
    _proposal_matches_current_metadata,
    _recording_payload,
    _release_evidence,
    _researched_sort_page,
    _save_sort_page,
    duration_integrity_summary,
    fingerprint_album_witness,
    not_looked_up,
    official_first_release_recording,
    release_failed_research_run,
)
from beatneat.application.library_copies import (
    SHORT_CLIP_SECONDS,
    ApprovedCopy,
    approved_copies,
    is_various_artists_compilation_copy,
    stored_fingerprint,
    window_class,
)
from beatneat.application.lookup_consent import LookupsOff, until_off
from beatneat.application.manual_research import is_manual_research
from beatneat.application.proposal_quality import (
    RESEARCH_FOUND_SAME_SONG,
    assess_filename_proposal,
    collapse_initials,
    credit_differs_only_in_style,
    credits_name_same_act,
    explicit_filename_identity,
    filename_declares_variant,
    filename_stem_without_copy_marker,
    names_tribute_of,
    repeats_researched_song,
    song_in_filename,
    title_qualifier_names_version,
    title_segments,
    without_bracketed_genre,
    without_featured_credit,
)
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_FIRST_MARKER,
    ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS,
    ALBUM_BEFORE_SINGLE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_REVIEW_MARKER,
    ALBUM_BEFORE_SINGLE_YEARS,
    ALBUM_CHOICE_POLICY_MARKER,
    ALBUM_PART_MARKER,
    ALBUM_PART_PARENT_LEAD_SOURCE,
    ALBUM_PREDATES_SINGLE_MARKER,
    ALBUM_VERSION_LEAD_SOURCE,
    ARCHIVAL_SCORE_MARKER,
    ARTIST_CREDITED_COMPILATION_MARKER,
    ARTIST_SOUNDTRACK_MARKER,
    B_SIDE_SINGLE_MARKER,
    BAND_RECORDING_LEAD_SOURCE,
    BAND_RELEASE_MARKER,
    BEST_KNOWN_TITLE_MARKER,
    BONUS_DISC_B_SIDE_EDITION_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    BONUS_ONLY_ARTIST_ALBUM_MARKER,
    CATALOG_ALBUM_PREDATES_RECORDING_MARKER,
    CATALOG_DATE_CONFLICT_MARKER,
    CATALOG_DATE_CONSENSUS_MARKER,
    CATALOG_ONLY_MARKER,
    CATALOG_ONLY_PROVIDER,
    CATALOG_YEAR_CORROBORATED_MARKER,
    CHARITY_ENSEMBLE_MARKER,
    CLASSICAL_VA_COPY_HOLD_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    COLLECTION_REMIX_MARKER,
    CONCEPT_ALBUM_MARKER,
    CORROBORATING_CATALOG_POLICY_MARKER,
    COUNTRY_EDITIONS_REVIEW_MARKER,
    CREDITED_NAME_MARKER,
    DATE_PRECISION_REDUCED_MARKER,
    DATE_PRECISION_REFINED_MARKER,
    DATE_SOURCE_ORDER_MARKER,
    DEBUT_BEST_OF_ALBUM_MARKER,
    DEBUT_SINGLES_COLLECTION_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    DISCOGS_TRACKLIST_CORROBORATION_MARKER,
    DUET_CREDITED_ARTIST_ALBUM_MARKER,
    DUET_PARTNER_ALBUM_MARKER,
    DUET_SECOND_ARTIST_ALBUM_MARKER,
    DUET_SECOND_ARTIST_REVIEW_MARKER,
    DURATION_MISMATCH_MARKER,
    EARLIER_ALBUM_GUARDS_POLICY_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    EARLIER_COMPILATION_DEBUT_MARKER,
    EDIT_B_SIDE_PARENT_MARKER,
    EDIT_ERA_UNPROVEN_MARKER,
    EDIT_IDENTITY_MARKER,
    EDITION_ONLY_RELEASE_MARKER,
    EP_LATER_ALBUM_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    EXACT_CATALOG_VERSION_MARKER,
    FILM_COMPOSER_SOUNDTRACK_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_LEAD_SOURCE,
    FINGERPRINT_REFRESH_NOTE,
    FLAGGED_RELEASE_ALTERNATIVE_MARKER,
    FOREIGN_EDITION_ALBUM_MARKER,
    HITS_BONUS_DISC_EDITION_MARKER,
    HITS_BONUS_DISC_REVIEW_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    HITS_COLLECTION_DISTINCT_YEARS,
    HITS_COLLECTION_EARLIER_YEARS,
    HITS_COLLECTION_MARKER,
    HITS_COLLECTION_MINIMUM_TRACKS,
    HITS_COLLECTION_POLICY_MARKER,
    HITS_COMPILATION_LEAD_MARKER,
    IDENTITY_CONFLICT_FINGERPRINT_MARKER,
    IDENTITY_RISK_FINGERPRINT_MARKER,
    IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER,
    INSTRUMENTAL_FILE_NAME_MARKER,
    LATE_EDITION_CATALOG_PROOF_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    LATER_ALBUM_GUARDS_POLICY_MARKER,
    LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER,
    LATER_REMAKE_MARKER,
    LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER,
    LENGTH_FINGERPRINT_IDENTITY_MARKER,
    LIBRARY_COPIES_DISAGREE_MARKER,
    LIBRARY_COPY_SETTLED_MARKER,
    LIBRARY_COPY_UNCORROBORATED_MARKER,
    LIBRARY_FINGERPRINT_IDENTITY_MARKER,
    LIVE_SOURCE_MARKER,
    LONG_VERSION_FIRST_RELEASE_MARKER,
    LONG_VERSION_LP_MARKER,
    LONGER_TAKE_MARKER,
    MACHINE_RENAMED_FILE_NAME_MARKER,
    MATERIALLY_EARLIER_ORIGINAL_YEARS,
    MATERIALLY_LATER_ALBUM_MARKER,
    MIXED_CREDIT_SOUNDTRACK_MARKER,
    MUCH_LATER_ALBUM_YEARS,
    NAME_TAG_ARTIST_REVIEW_MARKER,
    NAME_TAG_LENGTH_EVIDENCE_MARKER,
    NEAR_MATCH_MIX_MARKER,
    NEAR_MATCH_MIX_REVIEW_MARKER,
    NEAR_MATCH_REMIX_TITLE_MARKER,
    NEW_MIX_RERELEASE_DATE_MARKER,
    OFFICIAL_FIRST_RELEASE_MARKER,
    OFFICIAL_FIRST_RELEASE_POLICY_MARKER,
    ONLY_LATER_ALBUMS_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_COUNTRY_EDITION_MARKER,
    ORIGINAL_EDITION_POSITION_MARKER,
    ORIGINAL_LP_YEAR_KEPT_MARKER,
    ORIGINAL_SINGLE_MARKER,
    ORIGINAL_TITLE_MARKER,
    ORIGINAL_TRACKLIST_PROVEN_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    OTHER_SONG_RECORDING_MARKER,
    OTHER_VERSION_MARKER,
    PERFORMER_NAME_MARKER,
    PERFORMER_PRIORITY_POLICY_MARKER,
    POSTDATES_SOURCE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RADIO_EDIT_COLLECTION_MARKER,
    REAL_RELEASE_LEAD_MARKER,
    REGIONAL_TITLE_KEPT_MARKER,
    REGIONAL_TWIN_TITLE_MARKER,
    REISSUE_SERIES_EDITION_MARKER,
    REISSUE_SOUNDTRACK_SONG_MARKER,
    RELEASE_CREDIT_ORDER_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    REMIX_SOURCE_MARKER,
    REPACKAGE_COMPILATION_MARKER,
    RERECORDING_OWN_ALBUM_MARKER,
    RETAINED_ORIGINAL_DATE_MARKER,
    SAME_DAY_DUET_REVIEW_MARKER,
    SAME_DAY_DUET_SINGLE_CREDIT_MARKER,
    SAME_DAY_SINGLE_FIRST_MARKER,
    SAME_DAY_SOUNDTRACK_FIRST_MARKER,
    SAME_MONTH_COMPOSER_SOUNDTRACK_SINGLE_MARKER,
    SAME_YEAR_ALBUM_POLICY_MARKER,
    SHOWCASE_GROUP_ALBUM_MARKER,
    SIBLING_RECORDING_LEAD_SOURCE,
    SIBLING_RECORDING_MAXIMUM_MS,
    SINGLE_BEFORE_HITS_COLLECTION_MARKER,
    SINGLE_KEPT_OVER_LATER_ALBUM_MARKER,
    SINGLE_LATER_ALBUM_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    SINGLE_ONLY_RELEASE_CONFIDENCE,
    SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
    SINGLE_TITLE_CLASH_MARKER,
    SINGLE_TITLE_CLASH_SUFFIX,
    SINGLE_TRACKLIST_LEAD_SOURCE,
    SOLOIST_CREDIT_MARKER,
    SOUNDTRACK_BEFORE_SINGLE_MARKER,
    SOUNDTRACK_CREDIT_UNVERIFIED_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    SOUNDTRACK_EDIT_SINGLE_MARKER,
    SOUNDTRACK_ORIGINAL_KEPT_MARKER,
    SOUNDTRACK_RERECORDING_UNDECIDED_MARKER,
    SOUNDTRACK_STAGE_UNVERIFIED_MARKER,
    SOURCE_COMPILATION_DEBUT_MARKER,
    SPLIT_SINGLE_MARKER,
    SPLIT_SOUNDTRACK_MARKER,
    STAGE_CAST_ALBUM_MARKER,
    STANDARD_EDITION_BONUS_POLICY_MARKER,
    STEREO_RERECORDING_HOLD_MARKER,
    STEREO_RERECORDING_NOTE_MARKER,
    STUDIO_CAST_ALBUM_MARKER,
    TAG_CREDIT_ORDER_MARKER,
    TAG_YEAR_ORIGINAL_FIRST_MARKER,
    TAGGED_LIVE_ALBUM_POLICY_MARKER,
    THEMES_COLLECTION_ALBUM_MARKER,
    TITLE_SONG_SOUNDTRACK_MARKER,
    TRACK_POSITION_AMBIGUOUS_MARKER,
    TRACKLIST_TITLE_MISMATCH_MARKER,
    UNCORROBORATED_DATE_PRECISION_MARKER,
    UNDATED_EDITION_MARKER,
    UNFINGERPRINTABLE_MARKER,
    UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER,
    UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER,
    UNORDERED_SINGLE_HITS_COLLECTION_REVIEW_MARKER,
    UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER,
    UNORDERED_SOUNDTRACK_FIRST_MARKER,
    VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER,
    VA_ORIGINAL_ALBUM_EDITION_MARKER,
    VA_ORIGINAL_KEPT_MARKER,
    VA_ORIGINAL_MARKER,
    VA_SOUNDTRACK_LEAD_ACT_MARKER,
    VARIOUS_ARTISTS,
    AlbumChoicePolicy,
    OriginalAlbumPolicy,
    RankedReleaseContext,
    album_dates_in_evidence,
    album_part_parent_titles,
    album_title_source,
    credit_name_count,
    earlier_compilation_debut,
    earlier_current_soundtrack_context,
    earliest_original_single_year,
    fold_latin_diacritics,
    has_original_album_context,
    is_chronologically_plausible_original_album,
    is_compilation_context,
    is_concept_album,
    is_debut_best_of_candidate,
    is_debut_singles_collection_candidate,
    is_original_single_context,
    is_showcase_group_album,
    looks_like_compilation_title,
    looks_like_live_album_title,
    looks_like_remix_album_title,
    looks_like_soundtrack_title,
    looks_like_split_release_title,
    most_precise_album_date,
    non_original_release_status,
    original_album_display_title,
    original_album_rank_bonus,
    rank_release_contexts,
    recording_only_on_late_editions,
    release_belongs_to_recording_artist,
    release_date_order,
    soundtrack_date_comes_first,
    soundtrack_group_credit,
    soundtrack_release_credit,
    soundtrack_source_predates_album,
    soundtrack_stage_kind,
    various_artists_release_credit,
)
from beatneat.application.written_twin import WrittenTwinChecks, carry_written_twin
from beatneat.audio.cd_edition_toc import verified_disc_toc
from beatneat.audio.release_identity import embedded_tagger_ids, read_exact_edition_tag_keys
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import (
    IdentificationRunRecord,
    IdentificationWorkRepository,
    ProviderLookupJobRecord,
    provider_lookup_identity,
)
from beatneat.db.proposal_continuity import finish_recheck, pending_approval
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.artist_credit import (
    FeaturedArtistJoinStyle,
    FeaturedArtistPolicy,
    artist_credit_for_policy,
)
from beatneat.domain.artist_names import repair_lookalikes
from beatneat.domain.curation_rule_names import rule_name
from beatneat.domain.curation_rules import (
    DATE_SOURCE_PROVIDER_KEYS,
    DEFAULT_DATE_SOURCE_ORDER,
    date_source_order,
    is_charity_ensemble,
    name_list,
    reordered_credit,
)
from beatneat.domain.curation_rules_0791 import (
    JAMES_BOND_FILMS,
    is_classical_excerpt,
    is_extra_track,
    is_two_title_lp,
    names_extra_track_the_song_does_not,
    names_long_version,
    version_word,
    without_placeholder,
    year_only_placeholder,
)
from beatneat.domain.curation_rules_0792 import (
    is_hits_compilation_title,
    is_near_match,
    names_acoustic_or_live,
    similar_length,
    split_single_act_of,
    split_single_acts,
)
from beatneat.domain.curation_rules_0796 import (
    FINGERPRINT_MATCH_MINIMUM_SCORE,
    implausible_date_reason,
    length_agrees,
    names_remix_version,
)
from beatneat.domain.duration import (
    counted_duration_differs,
    duration_mismatch,
    effective_local_duration,
    file_much_longer_than_recording,
    header_duration_is_unreliable,
    header_duration_note,
)
from beatneat.domain.embedded_identity import (
    CONFLICT_RECORDING_CONFIDENCE,
    EMBEDDED_IDENTITY_CONFLICT_MARKER,
    identity_conflict,
    repeats_tags,
)
from beatneat.domain.folder_trust import research_version, trusted_folder
from beatneat.domain.genre import GenreSelection, select_preferred_genre
from beatneat.domain.identification import (
    CandidateProposal,
    CandidateRecord,
    EvidenceItem,
    ResearchSummaryKind,
)
from beatneat.domain.not_in_library import not_in_library
from beatneat.domain.outgoing_text import is_private, song_fact
from beatneat.domain.pipeline import FingerprintState
from beatneat.domain.review_dates import (
    RELEASE_DATE_EVIDENCE_KIND,
    RELEASE_DATE_EVIDENCE_PREFIX,
)
from beatneat.domain.upload_labels import without_upload_labels
from beatneat.providers.discogs_release import DiscogsReleaseGateway
from beatneat.providers.http import (
    ObservedCancellation,
    ProviderHttpError,
    ProviderResponseError,
    provider_http_error_summary,
)
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzReleaseGroupClassification,
    MusicBrainzSearchHit,
)
from beatneat.providers.musicbrainz_bands import BandMembership, MusicBrainzBandMembershipGateway
from beatneat.providers.musicbrainz_track_credits import MusicBrainzReleaseCreditsGateway
from beatneat.providers.musicbrainz_works import MusicBrainzWorkCreditsGateway
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch, catalog_album_disambiguator

_BRACKETED_VARIANT = re.compile(r"\s*[\[(]([^\])]+)[\])]\s*$")
_BRACKETED_YEAR = re.compile(r"\s*[\[(]((?:19|20)\d{2})[\])]\s*$")
_VARIANT_WORDS = (
    "radio edit",
    "radio version",
    "single version",
    "dj edit",
    "dj mix",
    "club mix",
    "extended",
    "remix",
    "instrumental",
    "clean",
    "explicit",
    "live",
    "remaster",
)
# Per-track safety limits (0.7.18). The budget and the stall watchdog charge only active research:
# time queued for a shared provider rate-limiter slot, for another lane's identical in-flight
# request, or in the tool's own outage wait is excluded from both. The wall-clock ceiling (three
# budgets, 540 s by default, queueing included) still ends every track.
_DEFAULT_DEEP_RESEARCH_BUDGET_SECONDS = 180.0
_DEFAULT_DEEP_RESEARCH_STALL_SECONDS = 45.0
_WALL_CLOCK_CEILING_BUDGETS = 3.0
_RUN_SUMMARY_MAXIMUM_CHARACTERS = 1000
# Provider-outage waits per track. With the shared breaker's cooldown known, each wait lasts
# exactly that long (at least 2 s); otherwise 50 s then 100 s. At most 3 waits and 180 s.
# 0.7.94 part B (A1): the 180 s are the default of deep_research_outage_wait_seconds
# (0-1,800; 0 defers at the first outage); one wait lasts at most 150 s, or a third of a longer
# total, so a longer setting can wait out a longer cooldown.
_MAXIMUM_OUTAGE_WAITS = 3
_OUTAGE_WAIT_SECONDS = 50.0
_OUTAGE_MINIMUM_WAIT_SECONDS = 2.0
_OUTAGE_WAIT_BUDGET_SECONDS = 180.0
_OUTAGE_SINGLE_WAIT_SECONDS = 150.0
_MAXIMUM_OUTAGE_WAIT_BUDGET_SECONDS = 1800.0
_T = TypeVar("_T")
# Identity of a Deep Research run (0.7.16: exported so library processing can tell that a
# completed run for the exact current source was produced under today's research policy).
# 20 (0.7.20): the decoded (fingerprint) length replaces a header length it refutes.
# 21 (0.7.22): later-album guards: a reused proposal follows the original-album policy, and a
# much later album carrying the song only on a later disc or as a bonus track is held.
# 22 (0.7.23): earlier-album guards: an album is not the song's original when the act's earlier
# album carries the same song, when it came MATERIALLY_EARLIER_ORIGINAL_YEARS or more after the
# song's single or first release, when its own tracklist gives the recording another song's title,
# or when it is a two-act split release; catalog album titles lose a Wikipedia disambiguator.
# 23 (0.7.24): a song is a bonus track (BONUS_EDITION_TRACK_MARKER) only when the album's standard
# edition lacks it: its earliest official release or most of its first-year editions with the
# album's tracklist, not a video, translated, partial or differently titled listing.
# 24 (0.7.25): an album release MusicBrainz dates 4 to 12 years (ALBUM_BEFORE_SINGLE_YEARS,
# ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS) before the act's own single of the same recording, when it is
# the recording's earliest release and the only one of its group that carries the recording, is
# not the song's original album (ALBUM_PREDATES_SINGLE_MARKER): it yields to the song's other
# albums and is no longer the song's first release or earlier album for the 0.7.22/0.7.23 guards.
# 25 (0.7.26): an album whose standard tracklist is mostly recordings the act released two or more
# years before it, or spans recordings of many different years (HITS_COLLECTION_MARKER), is a hits
# or career collection, not the song's original album: it ranks below an earlier release of the
# song and no route writes it. The tracklist's recordings carry their first release dates (the
# edition browse research already reads); a pre-LP-era album also reads the act's own singles.
# 26 (0.7.31): album dates compare at the precision both share (``release_date_order``): a
# year-only "2003" no longer comes before "2003-04-15" (Kelly Clarkson "Miss Independent" went to
# "Breakaway", 2004, through one edition MusicBrainz dates "2003", not to "Thankful",
# 2003-04-15). An album issued as a part of the act's same-year album under its title plus a
# subtitle ("Wheels of Fire: In the Studio") yields to that album when it carries the song
# (ALBUM_PART_MARKER); research opens the album's recording of the song when only the part
# was found.
# 27 (0.7.32): a release group's original date is its earliest official release's; a promotional,
# bootleg or pseudo-release date counts only when no official release is dated (Ne-Yo "In My Own
# Words" was "2005" from a promotional sampler; its official editions are 2006-02-27 and later).
# Research reads the official date only for a group the recording's own editions date later than
# MusicBrainz does (``official_date_unverified_groups``), so the album ranking and every date
# compared after it use the official date. Research also opens the act's other recordings of the
# song with the same title and a length within SIBLING_RECORDING_MAXIMUM_MS of the one it opened
# (Dwight Twilley Band "I'm on Fire": the opened recording is only on a 1993 outtakes album, a
# same-length one on "Sincerely", 1976), so the earlier-album guards see their albums.
# 28 (0.7.33): the file's own album may be a live release of its act that no opened recording
# carries (The Band "It Makes No Difference" tagged "The Last Waltz", proposed for the studio
# "Northern Lights - Southern Cross" without a fingerprint). Research asks one cached album search
# (``DeepResearchService._tagged_album_is_live``) and marks a proposal of another album
# LIVE_SOURCE_MARKER unless the file's fingerprint names its recording.
# 29 (0.7.73): the album-choice rules, each a setting (``AlbumChoicePolicy``,
# docs/album-choice-rules.md): an act's own soundtrack album is its album (e, i) unless it is a
# decades-later archival score (g); a soundtrack credited to composers or several names takes
# Various Artists (f, h); a lead single or a B-side single before a soundtrack, never on an
# album, is the album (d); a duet takes the credited primary artist's album (b); a
# brand-new song on the act's own hits collection takes it (c); an album carrying the song only as
# a bonus track does not count (a).
# 30 (0.7.77): rules (j)-(o) and review fixes, each a
# setting (docs/album-choice-rules.md): a new song's single before the act's hits collection is
# the album (j); a new recording first released on the act's collection takes it (k); a film
# soundtrack credited to one composer takes that composer as album artist, a stage cast album
# keeps Various Artists (l, f); a label compilation credited to one artist is his album for his
# songs (m); a single titled like the act's album is tagged "<title> (single)" (n); the act's
# later EP is a single's album (o); a flagged release (bonus or later edition, hits collection,
# remake, reissue, undated) no longer leads while an original is a candidate (b-d); another act's
# or song's recording is offered only for Review (e).
# 31 (0.7.79 part A): the accuracy engine (application/accuracy_engine.py, roadmap items 20-22),
# each choice a setting: the earliest release qualifying under the album-choice rules across every
# recording of the file's own version (its fingerprint's recordings and the search's matching
# recordings) leads; a proposal carrying a release flag never leads while a clean release of the
# song is known; another version (live, remix, re-recording, another length) ranks below the file's
# own recording; the fingerprint and tags agreeing overrule a file name naming another song or act.
# 32 (0.7.79 part B, roadmap 23 and 24): Discogs release data prove a pre-1965 single, LP or 78
# MusicBrainz lacks and propose it for Review (``discogs_proof``); a file whose artist tag names
# the song's composer takes the performer its fingerprint names (``credit_model``).
# 33 (0.7.84): rules (p)-(z), each a setting (docs/album-choice-rules.md): a song only on an
# edition takes that edition with its date
# (p); a single and a soundtrack of the same day: the single (q); the act's album carrying the
# single's recording much later does not take it (r); the singer's band's release is the album,
# credited to the band (s); a duet whose primary artist has no album takes the other singer's
# album (u); a longer take first released later takes its own first release (v); a remix is no
# brand-new song (w); promotional pressings are no proof (x); a soundtrack split between a singer
# and a composer takes the track's own act (y); an EP or budget LP that repackages earlier
# releases is a compilation (z).
# 34 (0.7.85): a file whose MP3 header gave only an estimated length (a variable bitrate without a
# Xing/VBRI frame count, a bogus leading frame) is judged by the stream's counted length
# (inventory ``header_duration_seconds``, ``audio/mpeg_duration``): research of such a file that
# compared the estimate is done again (``counted_duration_may_change``).
# 35 (0.7.90 part A): rules (aa)-(an), each a setting (docs/album-choice-rules.md): a debut LP
# titled "The Best of ..." is the act's
# album (aa); the file's length decides between the acts its name and tags give (ab); a duet's
# credit in the release's order (ac); another region's written title is kept (ad); a retitled
# reissue takes the title it is issued under (ae); a charity ensemble keeps album artist Various
# Artists (ag); a Various Artists soundtrack is its lead act's album (ah); the next credited
# artist's album (ai); the act's album edition after a soundtrack debut (aj); MusicBrainz wins a
# date disagreement (ak); a single and a soundtrack the day cannot order go to the soundtrack
# (al); a concept album stays Various Artists (am). Research of resolver 34 that they can change
# is done again (``curation_rules_0790_may_change``).
# 36 (0.7.91): rules (ay)-(bn), each a setting
# (docs/album-choice-rules.md): an unorderable single beats the act's
# hits collection (az); a later main edition keeps the album's date (ba); a machine-renamed file
# name yields to the tags and folder (bb); an "instrumental" file name waits for a listen (bc); the
# credited name (bd); a label showcase is the group's album (be); the act's original country's
# album (bg); a re-release that introduced a new mix keeps its own date (bh); an approved copy on
# a VA compilation proves no original (bi); an unorderable single beats a VA compilation (bj); a
# debut LP of collected singles is the album (bk); an album before the single is the album (bl);
# an LP's year over a later CD's (bm); and review fixes: the approved copies'
# fingerprints for unresolved rows, the original edition's track position, "making of" tracks
# never proposed, "YYYY-01-01" placeholders read as years. Research of resolver 35 that they can
# change is done again (``curation_rules_0791_may_change``).
# 37 (0.7.92): rules (bu)-(by), each a
# setting (docs/album-choice-rules.md): a soundtrack mix close to the
# album version takes that album (bu); a themed album of the act's earlier themes is the album
# (bv); a split single keeps each track's act (bw); a take only on a hits collection's bonus disc
# takes that edition and disc (bx); a soundtrack original and its acoustic or live re-recording
# take their own albums (by); and review fixes: damaged or concatenated audio
# (duration_mismatch), Various Artists kept for a VA-credited release, a later hits compilation
# never settled by an agreement. Research of resolver 36 that they can change is done again
# (``curation_rules_0792_may_change``).
# 38 (0.7.94, part B): rules (bz)-(cf), each a setting (docs/album-choice-rules.md): demo albums
# (bz), score cues (ca), BBC recordings (cb), remix albums (cc), radio edits of a collection's
# later track (cd), foreign editions (ce), B-sides first on a bonus disc (cf); approved twins'
# decisions and their precise dates (A2); the release's album credit and ambiguous positions (A7);
# the identity check (A8); the wider fingerprint alignment (A9). Research of resolver 37 that they
# can change is done again (``curation_rules_0794_may_change``).
# 39 (0.7.95): rule (ch): an edition a rule
# names (ce's foreign edition, cf's special edition, bx's bonus disc) that carries another recording
# than the file yields to the file recording's own first release; rule bx waits for Review when
# rule p or a asks for it; rule ce steps back while VA originals are kept; and two rules that
# disagree leave rule_conflict evidence. Research of resolver 38 whose lead is such an edition is
# done again (``curation_rules_0795_may_change``).
# 40 (0.7.96, part A): rules (cv)-(dg), each a
# setting (docs/album-choice-rules.md): the length and fingerprint win
# over the tags, folder and file name (cv); a long version's same-year LP (cw); a remix-titled
# closest album version (cx); an independent debut is the original album (da); a soundtrack song
# an album added only on a reissue keeps the soundtrack (db); an outtake on a remaster takes the
# original album's date (dc); the title printed on the original edition (de); MusicBrainz's date
# only when it looks right (df); a single in its composer soundtrack's month (dg). Research of
# resolver 39 that they can change is done again (``curation_rules_0796_may_change``). The 0.7.96
# merge folds part B's containment matching into it: a fingerprinted clip under 30 s may now match
# the longer copy it lies in (``fingerprint_short_clip_containment``), so its saved run is done
# again too.
# 41 (0.7.97, part A): recording-identity signals. Rule bu's near match must be
# another mix of the same take by the 15-second windows (``fingerprint_window_compare``), a stereo
# copy of a song first released before stereo is a re-recording (``stereo_rerecording_signal``),
# and a film's premiere is no soundtrack album's date (``album_date_film_premiere``). Research of
# resolver 40 they can change is done again (``recording_signals_0797_may_change``).
DEEP_RESEARCH_RESOLVER_VERSION = "42-identification-fixes"
# Resolver 42 (0.8.x unreleased, part F) changed only runs ``identification_fixes_may_change``:
# a file name with upload labels ("(Official Video)") and a lead held for its length that a
# fingerprint-confirmed edit can explain. A settled run of resolver 41 is still the answer for
# every other source.
_IDENTIFICATION_FIXES_EQUIVALENT_RESOLVER_VERSIONS = ("41-recording-signals-0797",)
# Resolver 41 changed only runs ``recording_signals_0797_may_change``. A settled run of resolver
# 40 is still the answer for every other source.
_RECORDING_SIGNALS_0797_EQUIVALENT_RESOLVER_VERSIONS = ("40-owner-rulings-0796",)
# Resolver 40 changed only runs ``curation_rules_0796_may_change``. A settled run of resolver 39 is
# still the answer for every other source.
_CURATION_RULES_0796_EQUIVALENT_RESOLVER_VERSIONS = ("39-owner-rulings-0795",)
# Resolver 39 changed only runs ``curation_rules_0795_may_change``. A settled run of resolver 38 is
# still the answer for every other source.
_CURATION_RULES_0795_EQUIVALENT_RESOLVER_VERSIONS = ("38-owner-rulings-0794",)
# Resolver 38 changed only runs ``curation_rules_0794_may_change``. A settled run of resolver 37 is
# still the answer for every other source.
_CURATION_RULES_0794_EQUIVALENT_RESOLVER_VERSIONS = ("37-owner-rulings-0792",)
# Resolver 37 changed only runs ``curation_rules_0792_may_change``. A settled run of resolver 36 is
# still the answer for every other source.
_CURATION_RULES_0792_EQUIVALENT_RESOLVER_VERSIONS = ("36-owner-rulings-1031",)
# Resolver 36 changed only runs ``curation_rules_0791_may_change``. A settled run of resolver 35 is
# still the answer for every other source.
_CURATION_RULES_0791_EQUIVALENT_RESOLVER_VERSIONS = ("35-owner-rulings-1030",)
# Resolver 35 changed only runs ``curation_rules_0790_may_change``. A settled run of resolver 34 is
# still the answer for every other source.
_CURATION_RULES_0790_EQUIVALENT_RESOLVER_VERSIONS = ("34-counted-duration",)
# Resolver 34 changed only runs ``counted_duration_may_change``. A settled run of resolver 33 is
# still the answer for every other source.
_COUNTED_DURATION_EQUIVALENT_RESOLVER_VERSIONS = ("33-owner-rulings",)
# Resolver 33 changed only runs ``curation_rules_may_change``. A settled run of resolver 32 is still
# the answer for every other source.
_CURATION_RULES_EQUIVALENT_RESOLVER_VERSIONS = ("32-discogs-credit-proof",)
# Resolver 32 changed only runs ``evidence_rules_may_change``. A settled run of resolver 31 is still
# the answer for every other source.
_EVIDENCE_EQUIVALENT_RESOLVER_VERSIONS = ("31-accuracy-engine",)
# Resolver 31 changed only runs ``accuracy_engine_may_change``. A settled run of resolver 30 is
# still the answer for every other source.
_ACCURACY_ENGINE_EQUIVALENT_RESOLVER_VERSIONS = ("30-release-rules",)
# Resolver 30 changed only runs ``release_rules_may_change``. A settled run of resolver 29 is still
# the answer for every other source.
_RELEASE_RULES_EQUIVALENT_RESOLVER_VERSIONS = ("29-album-choice-rules",)
# Resolver 29 changed only runs ``album_choice_rules_may_change``. A settled run of resolver 28 is
# still the answer for every other source.
_ALBUM_CHOICE_EQUIVALENT_RESOLVER_VERSIONS = ("28-tagged-live-album",)
# Resolver 28 changed only runs whose leading proposal ``tagged_live_album_may_change``. A settled
# run of resolver 27 is still the answer for every other source.
_TAGGED_LIVE_ALBUM_EQUIVALENT_RESOLVER_VERSIONS = ("27-official-first-release",)
# Resolver 27 changed only runs whose leading proposal ``official_first_release_may_change``. A
# settled run of resolver 26 is still the answer for every other source.
_OFFICIAL_FIRST_RELEASE_EQUIVALENT_RESOLVER_VERSIONS = ("26-same-year-albums",)
# Resolver 26 changed only runs ``same_year_albums_may_change``. A settled run of resolver 25 is
# still the answer for every other source.
_SAME_YEAR_ALBUM_EQUIVALENT_RESOLVER_VERSIONS = ("25-hits-collection",)
# Resolver 25 changed only runs with a proposal ``hits_collection_may_change``. A settled run of
# resolver 24 is still the answer for every other source.
_HITS_COLLECTION_EQUIVALENT_RESOLVER_VERSIONS = ("24-album-before-single",)
# Resolver 24 changed only runs with a proposal ``album_before_single_may_change``. A settled run
# of resolver 23 is still the answer for every other source.
_ALBUM_BEFORE_SINGLE_EQUIVALENT_RESOLVER_VERSIONS = ("23-standard-edition-bonus",)
# Resolver 23 changed only runs with a proposal ``standard_edition_bonus_may_change``. A settled
# run of resolver 22 is still the answer for every other source.
_STANDARD_EDITION_EQUIVALENT_RESOLVER_VERSIONS = ("22-earlier-album-same-song",)
# Resolver 22 changed only runs with a proposal ``earlier_album_guards_may_change``. A settled run
# of resolver 21 is still the answer for every other source.
_EARLIER_ALBUM_EQUIVALENT_RESOLVER_VERSIONS = ("21-later-album-guards",)
# Resolver 21 changed only runs with a reused proposal, or with a proposal on a later disc or a
# bonus track of its album (``later_album_guards_may_change``). A settled run of resolver 20 is
# still the answer for every other source.
_LATER_ALBUM_EQUIVALENT_RESOLVER_VERSIONS = ("20-decoded-duration",)
# Resolver 20 changed only which local length research compares, and only for a source whose
# header duration disagrees with its decoded duration. A settled run of resolver 19 is still
# the answer for every other source, so the version bump does not re-research the library.
_DECODED_DURATION_EQUIVALENT_RESOLVER_VERSIONS = ("19-duration-priority",)
# The query summary of a proposal reused from an earlier run (``_retained_fingerprint_proposals``).
RETAINED_PROPOSAL_PHRASE = "retained canonical primary album release context"
# 0.7.23: an album proposal dated this year or earlier may be an LP that collected 78 or 45 rpm
# singles eight or more years older (Kay Starr 1952 -> 1964, Stan Kenton 1944 -> 1952), which only
# the catalogs' singles show; such a saved proposal is researched once under resolver 22.
PRE_LP_ERA_LAST_ALBUM_YEAR = 1966
# Proposals that are not an act's album under the original-album policy.
_NOT_ACT_ALBUM_MARKERS = (
    ORIGINAL_SINGLE_MARKER,
    VA_ORIGINAL_MARKER,
    SOUNDTRACK_BEFORE_SINGLE_MARKER,
    # 0.7.73: the act's hits collection a brand-new song debuted on is its album by ruling c,
    # not by the original-album guards.
    HITS_COLLECTION_DEBUT_MARKER,
    # 0.7.77: likewise the act's collection a new recording debuted on (ruling k).
    COLLECTION_NEW_RECORDING_MARKER,
)


def later_album_guards_may_change(candidate: object) -> bool:
    """Whether resolver 21's later-album guards can change this saved proposal (0.7.22).

    Only a proposal saved before the guards (without their stamp) that was reused from an
    earlier run, or that sits on a later disc or is a bonus track of its album's edition.
    """

    summary = getattr(candidate, "query_summary", None) or ""
    if LATER_ALBUM_GUARDS_POLICY_MARKER in summary:
        return False
    folded = summary.casefold()
    disc = getattr(candidate, "release_disc_number", None)
    return bool(
        RETAINED_PROPOSAL_PHRASE in folded
        or BONUS_EDITION_TRACK_MARKER in folded
        or (isinstance(disc, int) and disc >= 2)
    )


def earlier_album_guards_may_change(candidate: object) -> bool:
    """Whether resolver 22's earlier-album guards can change this saved proposal (0.7.23).

    Only a proposal saved before the guards (without their stamp) whose album
    * collected the recording's single two or more years later (``SINGLE_LATER_ALBUM_MARKER``):
      an earlier album may carry the song as another recording, or the album's own tracklist may
      give the recording another title (Nick Gilder "Hot Child in the City" on Rock America);
    * is dated PRE_LP_ERA_LAST_ALBUM_YEAR or earlier: it may have collected singles eight or more
      years older (Kay Starr, Stan Kenton);
    * is titled for the act and another act (The 5th Dimension on "Fifth Dimension & The Mamas &
      The Papas"), or carries a Wikipedia disambiguator ("Car Wash (soundtrack)").
    A single, soundtrack or compilation original is not an act's album and is left alone, and
    so is a proposal of another provider: only Deep Research's own proposals carry the stamp, so
    only they can stop matching once researched again.
    """

    summary = getattr(candidate, "query_summary", None) or ""
    album = getattr(candidate, "album", None)
    if (
        getattr(candidate, "provider", None) != "musicbrainz-deep-research"
        or EARLIER_ALBUM_GUARDS_POLICY_MARKER in summary
        or not isinstance(album, str)
        or not album
    ):
        return False
    if catalog_album_disambiguator(album, artist=getattr(candidate, "artist", None)):
        return True
    folded = summary.casefold()
    if any(marker in folded for marker in _NOT_ACT_ALBUM_MARKERS):
        return False
    year = _year_prefix(
        getattr(candidate, "original_release_date", None)
        or getattr(candidate, "release_date", None)
    )
    return bool(
        SINGLE_LATER_ALBUM_MARKER in folded
        or looks_like_split_release_title(album, getattr(candidate, "artist", None))
        or (year is not None and year <= PRE_LP_ERA_LAST_ALBUM_YEAR)
    )


def standard_edition_bonus_may_change(candidate: object) -> bool:
    """Whether resolver 23's standard-edition bonus rule can change this saved proposal (0.7.24).

    Only a proposal marked as a bonus track (BONUS_EDITION_TRACK_MARKER) by research before the
    rule (without its stamp): "some first-year editions" lacking the song made standard album
    tracks bonus tracks (Harry Belafonte "Jamaica Farewell" on Calypso, Janet Jackson "Escapade"
    on Rhythm Nation 1814). Research decides the marker again, once.
    """

    summary = getattr(candidate, "query_summary", None) or ""
    return (
        BONUS_EDITION_TRACK_MARKER in summary.casefold()
        and STANDARD_EDITION_BONUS_POLICY_MARKER not in summary
    )


def album_before_single_may_change(candidate: object) -> bool:
    """Whether resolver 24's album-before-single guard can change this saved proposal (0.7.25).

    Only a Deep Research proposal of an act's album saved before the guard (without its stamp)
    that
    * is dated PRE_LP_ERA_LAST_ALBUM_YEAR or earlier: every album the guard marked in a real
      library was such an album
      (The Chordettes' "The Little Adventures of The Chordettes", 1950; Otis Redding's "Pain in
      My Heart", 1964; Frank Sinatra's "Songs for Swingin' Lovers!", 1956), because MusicBrainz
      dates digital collections of old recordings with old dates; or
    * is held by an earlier-album or materially-later marker, which such an album may have
      caused (The Chordettes' "Never on Sunday", 1959, "materially later" than the 1950 date).
    A single, soundtrack or compilation original is not an act's album and is left alone.
    """

    summary = getattr(candidate, "query_summary", None) or ""
    album = getattr(candidate, "album", None)
    if (
        getattr(candidate, "provider", None) != "musicbrainz-deep-research"
        or ALBUM_BEFORE_SINGLE_POLICY_MARKER in summary
        or not isinstance(album, str)
        or not album
    ):
        return False
    folded = summary.casefold()
    if any(marker in folded for marker in _NOT_ACT_ALBUM_MARKERS):
        return False
    year = _year_prefix(
        getattr(candidate, "original_release_date", None)
        or getattr(candidate, "release_date", None)
    )
    return bool(
        (year is not None and year <= PRE_LP_ERA_LAST_ALBUM_YEAR)
        or EARLIER_ALBUM_SAME_SONG_MARKER in folded
        or MATERIALLY_LATER_ALBUM_MARKER in folded
    )


def hits_collection_may_change(candidate: object) -> bool:
    """Whether resolver 25's hits-collection rule can change this saved proposal (0.7.26).

    Only an act's album proposed by Deep Research before the rule (without its stamp) that
    * is dated PRE_LP_ERA_LAST_ALBUM_YEAR or earlier: an LP of that era often collected the
      act's 78 and 45 rpm singles, and MusicBrainz often files the LP's tracks as recordings of
      their own, so only the act's singles show it (Fats Domino "Fats Domino Swings", 1959); or
    * collected the recording's single two or more years later (SINGLE_LATER_ALBUM_MARKER).
    A saved tracklist shorter than HITS_COLLECTION_MINIMUM_TRACKS is not judged, and a single,
    soundtrack or compilation original is not an act's album. Later collections whose tracks
    MusicBrainz links to their first releases (Tito Puente "Oye como va", 1994) are marked when
    research runs again for another reason, or for a new file.
    """

    summary = getattr(candidate, "query_summary", None) or ""
    album = getattr(candidate, "album", None)
    if (
        getattr(candidate, "provider", None) != "musicbrainz-deep-research"
        or HITS_COLLECTION_POLICY_MARKER in summary
        or not isinstance(album, str)
        or not album
    ):
        return False
    folded = summary.casefold()
    if any(marker in folded for marker in _NOT_ACT_ALBUM_MARKERS):
        return False
    track_total = getattr(candidate, "release_track_total", None)
    if isinstance(track_total, int) and track_total < HITS_COLLECTION_MINIMUM_TRACKS:
        return False
    year = _year_prefix(
        getattr(candidate, "original_release_date", None)
        or getattr(candidate, "release_date", None)
    )
    return bool(
        (year is not None and year <= PRE_LP_ERA_LAST_ALBUM_YEAR)
        or SINGLE_LATER_ALBUM_MARKER in folded
    )


def _act_album_saved_before_same_year_rules(candidate: object) -> bool:
    """A Deep Research proposal of an act's album saved before resolver 26 (0.7.31)."""

    summary = getattr(candidate, "query_summary", None) or ""
    album = getattr(candidate, "album", None)
    return bool(
        getattr(candidate, "provider", None) == "musicbrainz-deep-research"
        and SAME_YEAR_ALBUM_POLICY_MARKER not in summary
        and isinstance(album, str)
        and album
        and not any(marker in summary.casefold() for marker in _NOT_ACT_ALBUM_MARKERS)
    )


def album_part_may_change(candidate: object) -> bool:
    """Whether resolver 26's album-part rule can change this saved proposal (0.7.31).

    An act's album proposed by Deep Research before the rule (without its stamp) whose title is
    another title plus a subtitle or a disc number (``album_part_parent_titles``): it may be a
    part of the act's same-year album issued on its own (Cream "Politician" on "Wheels of Fire:
    In the Studio", 1968, a part of the double album "Wheels of Fire", 1968-06-14).
    """

    return _act_album_saved_before_same_year_rules(candidate) and bool(
        album_part_parent_titles(getattr(candidate, "album", None))
    )


def year_only_album_may_change(candidate: object) -> bool:
    """Whether resolver 26's date order may outrank this saved album by another (0.7.31).

    An act's album proposed by Deep Research before the rule (without its stamp) whose saved
    date is a year alone as MusicBrainz gave it, not a catalog's precision reduction
    (DATE_PRECISION_REDUCED_MARKER: the release group's own date was more precise). Only such a
    year-only date sorted before the precise dates of its year. Most of them stand (in a measured
    library the new order changed the album of well under 1 % of the leading proposals), so
    ``same_year_albums_may_change`` asks more of the run.
    """

    if not _act_album_saved_before_same_year_rules(candidate):
        return False
    summary = (getattr(candidate, "query_summary", None) or "").casefold()
    date = getattr(candidate, "original_release_date", None) or getattr(
        candidate, "release_date", None
    )
    return bool(
        isinstance(date, str)
        and re.fullmatch(r"\d{4}", date.strip())
        and DATE_PRECISION_REDUCED_MARKER not in summary
    )


# 0.7.31: research proposes at most this many editions of one album group per recording, so a
# saved run that shows this many editions of a year-only album may have hidden a precise album of
# the same year behind them (Kelly Clarkson "Miss Independent": three "Breakaway" editions).
_SHORTLIST_EDITIONS = 3


def same_year_albums_may_change(candidates: Iterable[object]) -> bool:
    """Whether resolver 26 can change this saved Deep Research run (0.7.31).

    ``candidates`` are the run's saved proposals; only its leading proposal (rank 1, or the
    first without a rank) is judged, the one Review shows and Full Auto writes. The run changes
    when that proposal
    * is a possible part of the act's same-year album (``album_part_may_change``); or
    * is a year-only album (``year_only_album_may_change``) and the run shows another album of
      the act from the same year, whose more precise date now comes first (The Troggs "Wild
      Thing": the US album "Wild Thing", 1966, above "From Nowhere", 1966-08), or shows
      _SHORTLIST_EDITIONS or more editions of that album, which may have hidden such an album
      (Kelly Clarkson: three "Breakaway" editions, "2003", hid "Thankful", 2003-04-15).
    """

    saved = tuple(candidates)
    leading = [candidate for candidate in saved if getattr(candidate, "rank", 1) == 1] or list(
        saved[:1]
    )
    albums = [
        candidate for candidate in saved if _act_album_saved_before_same_year_rules(candidate)
    ]
    for candidate in leading:
        if album_part_may_change(candidate):
            return True
        if not year_only_album_may_change(candidate):
            continue
        group = getattr(candidate, "release_group_id", None)
        year = _year_prefix(
            getattr(candidate, "original_release_date", None)
            or getattr(candidate, "release_date", None)
        )
        editions = sum(
            1 for other in albums if group and getattr(other, "release_group_id", None) == group
        )
        rival = any(
            getattr(other, "release_group_id", None) != group
            and _year_prefix(
                getattr(other, "original_release_date", None)
                or getattr(other, "release_date", None)
            )
            == year
            for other in albums
        )
        if rival or editions >= _SHORTLIST_EDITIONS:
            return True
    return False


def official_first_release_may_change(candidate: object) -> bool:
    """Whether resolver 27's official first-release date can change this saved proposal (0.7.32).

    A Deep Research proposal of an album saved before the rule (without its stamp) whose
    original date is clearly earlier, at the precision both share, than the date of its own
    edition: MusicBrainz may have dated the album's group by a promotional, bootleg or
    pseudo-release edition (Ne-Yo "In My Own Words" "2005", edition 2006-02-27). Most such
    dates stand (the recording sits only on a later reissue of the album), so research reads the
    group's official releases once and decides. Singles and soundtrack or compilation originals
    are dated the same way and count too; other providers' proposals carry no stamp.
    """

    summary = getattr(candidate, "query_summary", None) or ""
    album = getattr(candidate, "album", None)
    if (
        getattr(candidate, "provider", None) != "musicbrainz-deep-research"
        or OFFICIAL_FIRST_RELEASE_POLICY_MARKER in summary
        or not isinstance(album, str)
        or not album
    ):
        return False
    original = _date_parts(getattr(candidate, "original_release_date", None))
    edition = _date_parts(getattr(candidate, "release_date", None))
    if original is None or edition is None:
        return False
    shared = min(len(original), len(edition))
    return original[:shared] < edition[:shared]


def tagged_live_album_may_change(candidate: object, record: object) -> bool:
    """Whether resolver 28's live-album check can change this saved proposal (0.7.33).

    A Deep Research proposal of an album saved before the check (without its stamp), not marked
    as a live source's and not a recording the file's fingerprint names, for a file whose own
    album (``record``: its album, album artist and artist tags) is another album of the same act
    that may be a live release: not a compilation, soundtrack or various-artists album, and not
    one its title already calls live. Most such albums are studio albums, singles or the act's
    collections, so research asks MusicBrainz once and decides (The Band "It Makes No
    Difference" tagged "The Last Waltz" -> "Northern Lights - Southern Cross").
    """

    summary = getattr(candidate, "query_summary", None) or ""
    album = getattr(candidate, "album", None)
    folded = summary.casefold()
    if (
        getattr(candidate, "provider", None) != "musicbrainz-deep-research"
        or TAGGED_LIVE_ALBUM_POLICY_MARKER in summary
        or LIVE_SOURCE_MARKER in summary
        or not isinstance(album, str)
        or not album
        or looks_like_live_album_title(album)
        or (
            FINGERPRINT_LEAD_SOURCE.casefold() in folded
            and FINGERPRINT_DISAGREES_MARKER not in folded
        )
    ):
        return False
    source_album = " ".join(str(getattr(record, "album", None) or "").split())
    artist = _primary_artist(getattr(record, "artist", None))
    if (
        not source_album
        or not artist
        or looks_like_live_album_title(source_album)
        or looks_like_soundtrack_title(source_album)
        or looks_like_compilation_title(source_album)
        or _normalize(getattr(record, "album_artist", None))
        in {"various artists", "various artist", "various"}
    ):
        return False
    return bool(
        album_title_key(base_album_title(source_album)) != album_title_key(base_album_title(album))
        and _artist_similarity(getattr(candidate, "artist", None), artist) >= 0.90
    )


def _leading_proposals(candidates: Sequence[object]) -> list[object]:
    """The run's leading proposals: rank 1, or the first when none has a rank (0.7.31)."""

    return [candidate for candidate in candidates if getattr(candidate, "rank", 1) == 1] or list(
        candidates[:1]
    )


def album_choice_rules_may_change(
    candidates: Sequence[object], record: object | None = None
) -> bool:
    """Whether resolver 29's album-choice rules can change this saved Deep Research run (0.7.73).

    ``candidates`` are the run's saved proposals; its leading proposal (``_leading_proposals``)
    is judged. Only a Deep Research proposal saved before the rules (without their stamp) that

    * is a soundtrack or compilation original (VA_ORIGINAL_MARKER): its album artist (rulings
      e, f, h and i), the act's single before it (d) or an archival score (g) may decide anew;
    * follows a soundtrack debut (SOUNDTRACK_DEBUT_MARKER) or an earlier compilation debut: the
      soundtrack may be the act's own album (e, i), or the album a bonus-track one (a);
    * is a bonus track of some editions (BONUS_EDITION_TRACK_MARKER, ruling a) while the run
      proposes something else, which may now lead;
    * is the act's single titled for the song without the original-single mark, which a
      soundtrack counted as the song's album prevented (d);
    * is the act's original single while the file's album (``record``) looks like a hits
      collection (c);
    * is credited to two or more acts while the run proposes another album (a duet, b).

    A run without proposals changes only for a file whose album looks like a soundtrack or whose
    album artist is Various Artists (a B-side single before the soundtrack, rule d).
    Every other saved run stays settled, so the version bump does not research the library again.
    """

    saved = tuple(candidates)
    if not saved:
        if record is None:
            return False
        album = getattr(record, "album", None)
        return bool(
            looks_like_soundtrack_title(album)
            or _normalize(getattr(record, "album_artist", None))
            in {"various artists", "various artist", "various"}
        )
    for candidate in _leading_proposals(saved):
        summary = getattr(candidate, "query_summary", None) or ""
        album = getattr(candidate, "album", None)
        if (
            getattr(candidate, "provider", None) != "musicbrainz-deep-research"
            or ALBUM_CHOICE_POLICY_MARKER in summary
            or not isinstance(album, str)
            or not album
        ):
            continue
        folded = summary.casefold()
        if any(
            marker in folded
            for marker in (
                VA_ORIGINAL_MARKER,
                SOUNDTRACK_DEBUT_MARKER,
                EARLIER_COMPILATION_DEBUT_MARKER,
            )
        ):
            return True
        if BONUS_EDITION_TRACK_MARKER in folded and len(saved) > 1:
            # Another proposal of the run may now lead (ruling a).
            return True
        title = getattr(candidate, "title", None)
        single_like = bool(
            "canonical primary album release context" not in folded
            and isinstance(title, str)
            and _titles_name_same_song(_without_variant(album), _without_variant(title))
        )
        if single_like and ORIGINAL_SINGLE_MARKER not in folded:
            return True
        if (
            ORIGINAL_SINGLE_MARKER in folded
            and record is not None
            and looks_like_compilation_title(str(getattr(record, "album", None) or "") or "-")
        ):
            return True
        artist = getattr(candidate, "artist", None)
        groups = {
            getattr(other, "release_group_id", None)
            for other in saved
            if getattr(other, "album", None) and getattr(other, "release_group_id", None)
        }
        if isinstance(artist, str) and _CREDIT_SEPARATOR.search(artist) and len(groups) >= 2:
            return True
    return False


def release_rules_may_change(candidates: Sequence[object], record: object | None = None) -> bool:
    """Whether resolver 30's release rules can change this saved Deep Research run (0.7.77).

    ``candidates`` are the run's saved proposals; its leading proposal is judged. Only a Deep
    Research proposal saved before the rules (without RELEASE_RULES_POLICY_MARKER) that

    * is a soundtrack or compilation original, or the act's own soundtrack album: a stage cast
      album, a composer's film soundtrack or an artist-credited label compilation may decide its
      album artist anew (rulings f, l, m);
    * is a single (titled for the song, or the original single) or a hits-collection debut: the
      single before a hits collection (j), a later EP (o) or an album of the same title (n) may
      change it;
    * carries evidence that its release is not the song's original (a bonus or later edition, a
      hits collection, a remake, a reissue or undated edition ...) while the run proposes
      something else, or another edition of its album carries a flag that judges the whole album
      (fixes b-d);
    * names another act than the file's tags (``record``), which may now be offered only for
      Review (fix e).

    A run without proposals changes only for a file whose album looks like a soundtrack or whose
    album artist is Various Artists (rulings k and m may now propose something).
    """

    saved = tuple(candidates)
    if not saved:
        if record is None:
            return False
        album = getattr(record, "album", None)
        return bool(
            looks_like_soundtrack_title(album)
            or _normalize(getattr(record, "album_artist", None))
            in {"various artists", "various artist", "various"}
        )
    for candidate in _leading_proposals(saved):
        summary = getattr(candidate, "query_summary", None) or ""
        album = getattr(candidate, "album", None)
        if (
            getattr(candidate, "provider", None) != "musicbrainz-deep-research"
            or RELEASE_RULES_POLICY_MARKER in summary
            or not isinstance(album, str)
            or not album
        ):
            continue
        folded = summary.casefold()
        if any(
            marker in folded
            for marker in (
                VA_ORIGINAL_MARKER,
                ARTIST_SOUNDTRACK_MARKER,
                MIXED_CREDIT_SOUNDTRACK_MARKER,
                ORIGINAL_SINGLE_MARKER,
                HITS_COLLECTION_DEBUT_MARKER,
                B_SIDE_SINGLE_MARKER,
            )
        ):
            return True
        title = getattr(candidate, "title", None)
        if isinstance(title, str) and _titles_name_same_song(
            _without_variant(album), _without_variant(title)
        ):
            return True
        if len(saved) > 1 and any(
            marker.casefold() in folded for marker in (*_SEVERE_RELEASE_FLAGS, *_MILD_RELEASE_FLAGS)
        ):
            return True
        # Another edition of the same album carries a flag that judges the whole album (example:
        # the 1958 LP "Bo Diddley" marked a hits collection on its 1986 and 1993 editions).
        group = getattr(candidate, "release_group_id", None)
        if group and any(
            other is not candidate
            and getattr(other, "release_group_id", None) == group
            and any(
                marker.casefold() in (getattr(other, "query_summary", None) or "").casefold()
                for marker in _GROUP_RELEASE_FLAGS
            )
            for other in saved
        ):
            return True
        artist = getattr(candidate, "artist", None)
        own = getattr(record, "artist", None) if record is not None else None
        if (
            isinstance(artist, str)
            and isinstance(own, str)
            and _normalize(own) not in _GENERIC_ARTISTS
            and _artist_similarity(_primary_artist(own), _primary_artist(artist)) < 0.85
        ):
            return True
    return False


def accuracy_engine_may_change(candidates: Sequence[object], record: object | None = None) -> bool:
    """Whether resolver 31's accuracy engine can change this saved Deep Research run (0.7.79).

    ``candidates`` are the run's saved proposals; its leading proposal is judged. Only a Deep
    Research proposal saved before the engine (without ACCURACY_ENGINE_POLICY_MARKER) that carries
    a release flag or one of the engine's routing markers (``accuracy_engine.routing_severity`` 2
    or more: postdating, much later, catalog-only, bonus, hits collection, remake, a studio release
    of a live or remix file ...; a reduced date alone does not count), or that is not a recording
    the file's fingerprint names. A run without proposals changes only for a file with a
    fingerprint (the engine reads the fingerprint's recordings and may take the identity its tags
    agree with over the file name). Every other saved run stays settled.
    """

    from beatneat.application.accuracy_engine import routing_severity

    saved = tuple(candidates)
    if not saved:
        return bool(record is not None and getattr(record, "current_fingerprint_id", None))
    for candidate in _leading_proposals(saved):
        summary = getattr(candidate, "query_summary", None) or ""
        if (
            getattr(candidate, "provider", None) != "musicbrainz-deep-research"
            or ACCURACY_ENGINE_POLICY_MARKER in summary
            or not isinstance(candidate, CandidateProposal | CandidateRecord)
        ):
            continue
        if routing_severity(cast(CandidateProposal, candidate)) >= 2 or (
            FINGERPRINT_DISAGREES_MARKER in summary
        ):
            return True
    return False


def curation_rules_may_change(candidates: Sequence[object], record: object | None = None) -> bool:
    """Whether resolver 33's rules (p)-(z) can change this saved run (0.7.84).

    ``candidates`` are the run's saved proposals. The run changes when

    * its leading Deep Research proposal is still marked a bonus track of some editions and no
      other proposal names another album or single (ruling p may take the edition), or carries an
      unproven edit era or a differing original-album reference length (ruling v: a longer take),
      or is the act's later EP (ruling z), the act's hits-collection debut or collection (rulings
      s and w: the singer's band, a remix), or a soundtrack credited to several names (ruling y),
      or is credited to two or more acts without an album artist of its own (ruling u);
    * any of its proposals waits for a single and a soundtrack of the same date (ruling q), is an
      album that collected the single's recording much later (ruling r), or is a Discogs release
      proof (rulings x and z).

    A run without proposals changes only for a file whose album looks like a soundtrack or whose
    album artist is Various Artists (rulings p and v may now propose its edition or its own
    take's first release). Every other saved run stays settled; a soundtrack or compilation
    original is not researched again for ruling s alone (``library.deep_research`` applies it).
    """

    saved = tuple(candidates)
    if not saved:
        if record is None:
            return False
        album = getattr(record, "album", None)
        return bool(
            looks_like_soundtrack_title(album)
            or _normalize(getattr(record, "album_artist", None))
            in {"various artists", "various artist", "various"}
        )
    for item in saved:
        summary = (getattr(item, "query_summary", None) or "").casefold()
        if (
            SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER.casefold() in summary
            or SINGLE_MUCH_LATER_ALBUM_MARKER.casefold() in summary
            or getattr(item, "provider", None) == DISCOGS_PROOF_PROVIDER
        ):
            return True
    for candidate in _leading_proposals(saved):
        if getattr(candidate, "provider", None) != "musicbrainz-deep-research":
            continue
        summary = (getattr(candidate, "query_summary", None) or "").casefold()
        if BONUS_EDITION_TRACK_MARKER.casefold() in summary and not any(
            other is not candidate
            and getattr(other, "album", None)
            and getattr(other, "release_group_id", None)
            != getattr(candidate, "release_group_id", None)
            for other in saved
        ):
            # Ruling p: no release of another album or single beside the bonus-track lead.
            return True
        if any(
            marker.casefold() in summary
            for marker in (
                EDIT_ERA_UNPROVEN_MARKER,
                "original-album reference duration differs",
                EP_LATER_ALBUM_MARKER,
                HITS_COLLECTION_DEBUT_MARKER,
                COLLECTION_NEW_RECORDING_MARKER,
            )
        ):
            return True
        if VA_ORIGINAL_MARKER in summary and "credited to several names" in summary:
            return True
        artist = getattr(candidate, "artist", None)
        if (
            isinstance(artist, str)
            and _CREDIT_SEPARATOR.search(artist)
            and getattr(candidate, "album", None)
            and not getattr(candidate, "album_artist", None)
            and VA_ORIGINAL_MARKER not in summary
        ):
            return True
    return False


def evidence_rules_may_change(
    candidates: Sequence[object],
    record: object | None = None,
    discogs_answers: Callable[[], Iterable[tuple[str | None, str | None]]] | None = None,
) -> bool:
    """Whether resolver 32's Discogs release proof or credit model can change this saved run
    (0.7.79 part B).

    * The credit model: the file's artist tag reads as the song's composer
      (``artist_tag_composer_cue`` on its artist and composer tags) and no saved proposal was
      credited by the credit model.
    * The Discogs proof: no saved proposal is a release of the song dated by
      DEFAULT_DISCOGS_PROOF_POLICY.last_year (1964) or a Discogs proposal, and the run's stored
      Discogs catalog answers (``discogs_answers``: (date, credited artist) pairs, read only when
      needed) include a master of the file's act dated by then.
    """

    saved = tuple(candidates)
    credited = any(
        COMPOSER_CREDIT_MARKER in (getattr(item, "query_summary", None) or "")
        or COMPOSER_AS_PERFORMER_MARKER in (getattr(item, "query_summary", None) or "")
        for item in saved
    )
    if (
        record is not None
        and not credited
        and artist_tag_composer_cue(
            getattr(record, "artist", None),
            getattr(record, "composer", None),
            policy=DEFAULT_CREDIT_MODEL_POLICY,
        )
        is not None
    ):
        return True
    if discogs_answers is None or record is None:
        return False
    last_year = DEFAULT_DISCOGS_PROOF_POLICY.last_year
    for item in saved:
        if getattr(item, "provider", None) == DISCOGS_PROOF_PROVIDER:
            return False
        year = _year_prefix(
            getattr(item, "original_release_date", None) or getattr(item, "release_date", None)
        )
        if (
            getattr(item, "provider", None) in _DATED_RELEASE_PROVIDERS
            and year is not None
            and year <= last_year
        ):
            return False
    artist = _primary_artist(getattr(record, "artist", None))
    if not artist or _normalize(artist) in _GENERIC_ARTISTS:
        return False
    return any(
        (year := _year_prefix(date)) is not None
        and year <= last_year
        and _artist_similarity(_primary_artist(credited), artist) >= 0.85
        for date, credited in discogs_answers()
    )


_DATED_RELEASE_PROVIDERS = frozenset(
    {"musicbrainz-deep-research", "acoustid+musicbrainz", "independent-original-album"}
)


# 0.7.90 (part A): album titles of a best-of collection, the act's debut LP perhaps (ruling aa).
_BEST_OF_TITLE_HINT = re.compile(r"\bbest\s+of\b|\bgreatest\s+hits\b", re.IGNORECASE)


def curation_rules_0790_may_change(
    candidates: Sequence[object], record: object | None = None
) -> bool:
    """Whether resolver 35's rules (aa)-(an) can change this saved run (0.7.90 part A).

    ``candidates`` are the run's saved proposals. The run changes when

    * any proposal waits for a single and a soundtrack the day cannot order (ruling al), or
      carries a catalog date conflict or a date the catalogs' consensus wrote (ruling ak: the
      date-source order);
    * its leading Deep Research proposal is a soundtrack or compilation original with album
      artist Various Artists (rulings ah: a Various Artists soundtrack's lead act; aj: the act's
      album edition that followed it), the other singer's album of a duet or a credit of three
      or more acts (ruling ai), a charity ensemble's (ag), or an album titled as a best-of
      collection (aa);
    * the file's name and tags name different acts (ruling ab), judged on ``record``.

    Rules (ao)-(aw) add: any proposal of a duet partner's album (ruling ao: a duet on
    both singers' albums the same day takes the album of the artist its single credits first),
    and a leading Deep Research proposal dated only to the year or month that a catalog of the
    album corroborates (ruling at: a fuller date no source contradicts). A name/tags conflict
    (av) is ruling ab's; a band's tag (ap) and a library twin's title (aw) change a run only
    through ``library.deep_research`` on its path.

    A run without proposals changes only for a file whose name and tags name different acts.
    The other rulings change a run only through ``library.deep_research`` on its path, as the
    version alone would research too much again: a concept album (am) may replace a single or
    nothing, a credit's order (ac) any duet, a retitled or regional album title (ad, ae) nearly
    any album.
    """

    saved = tuple(candidates)
    if record is not None and _record_name_tag_conflict(record):
        return True
    if not saved:
        return False
    for item in saved:
        summary = (getattr(item, "query_summary", None) or "").casefold()
        if any(
            marker.casefold() in summary
            for marker in (
                SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
                CATALOG_DATE_CONFLICT_MARKER,
                CATALOG_DATE_CONSENSUS_MARKER,
                # 0.7.90 (ruling ao).
                DUET_PARTNER_ALBUM_MARKER,
            )
        ):
            return True
    for candidate in _leading_proposals(saved):
        if getattr(candidate, "provider", None) != "musicbrainz-deep-research":
            continue
        summary = getattr(candidate, "query_summary", None) or ""
        date = _date_parts(getattr(candidate, "original_release_date", None))
        if (
            date is not None
            and len(date) < 3
            and (
                EXACT_CATALOG_TRACK_MARKER in summary or CATALOG_YEAR_CORROBORATED_MARKER in summary
            )
        ):
            # 0.7.90 (ruling at): a catalog of the album may date it fully.
            return True
        artist = getattr(candidate, "artist", None)
        album = getattr(candidate, "album", None)
        album_artist = _normalize(getattr(candidate, "album_artist", None))
        if (
            (VA_ORIGINAL_MARKER in summary and album_artist == "various artists")
            or DUET_SECOND_ARTIST_ALBUM_MARKER in summary
            or (isinstance(artist, str) and len(_CREDIT_SEPARATOR.split(artist)) >= 3)
            or is_charity_ensemble(artist if isinstance(artist, str) else None)
            or (isinstance(album, str) and _BEST_OF_TITLE_HINT.search(album))
        ):
            return True
    return False


def curation_rules_0791_may_change(
    candidates: Sequence[object], record: object | None = None
) -> bool:
    """Whether resolver 36's rules (ay)-(bn) and its review fixes can change this saved run
    (0.7.91).

    ``candidates`` are the run's saved proposals. The run changes when

    * any proposal is titled as a "making of", interview, commentary or video track (never a
      proposal now);
    * its leading Deep Research proposal is the act's hits-collection debut (rulings az and bl:
      an unorderable single, an album before the single), an edition taken as the song's only
      release (ba: a later main edition's date), a soundtrack or compilation original that is a
      compilation (bj: an unorderable single), dated "YYYY-01-01" (a catalog placeholder), or
      proposed on an edition years after its original release (the original edition's track
      position);
    * the file's name says "instrumental" or "a cappella" while its tags do not (bc), judged on
      ``record``;
    * its leading proposal is a catalog-only album another proposal has as a
      MusicBrainz release, or a re-recording or a release later than the file's tag year or chart
      folder's year (``record``) while another proposal of the act is dated by it.

    The other rulings (bb, bd, be, bg, bh, bi, bk, bm, the library fingerprint check and the
    release's own album title) change a run only through ``library.deep_research`` on
    its path, as the version alone would research too much again.
    """

    saved = tuple(candidates)
    if record is not None and _record_version_word_conflict(record):
        return True
    if _saved_lead_may_follow_group_37(saved, record):
        return True
    if _saved_lead_may_follow_third_set(saved, record):
        return True
    for item in saved:
        if is_extra_track(getattr(item, "title", None)):
            return True
    for candidate in _leading_proposals(saved):
        if getattr(candidate, "provider", None) != "musicbrainz-deep-research":
            continue
        summary = getattr(candidate, "query_summary", None) or ""
        original = getattr(candidate, "original_release_date", None)
        release_year = _year_prefix(getattr(candidate, "release_date", None))
        original_year = _year_prefix(original)
        if (
            HITS_COLLECTION_DEBUT_MARKER in summary
            or EDITION_ONLY_RELEASE_MARKER in summary
            or (VA_ORIGINAL_MARKER in summary and 'release is the compilation "' in summary)
            or year_only_placeholder(original) is not None
            or (
                release_year is not None
                and original_year is not None
                and release_year > original_year + 1
                and getattr(candidate, "release_track_number", None) is not None
            )
        ):
            return True
    return False


def curation_rules_0792_may_change(
    candidates: Sequence[object], record: object | None = None
) -> bool:
    """Whether resolver 37's rules (bu)-(by) and its review fixes can change this saved run
    (0.7.92).

    ``candidates`` are the run's saved proposals. The run changes when

    * the file's decoded audio runs far longer than its header (``record``: duration_mismatch);
    * its leading Deep Research proposal is a bonus-edition track, an edition taken as the song's
      only release or a new recording on the act's own collection, under a collection title
      (bx: a hits collection's bonus disc); a soundtrack or compilation original beside an
      acoustic or live album of the act, or such an album beside a soundtrack (by); or a Various
      Artists hits, budget or reissue compilation (the agreement guard).

    Ruling bu (a library copy's near-match fingerprint), bv (a themed album: the hits-collection
    runs, whose fingerprint test the saved run cannot show) and bw (a split single's credit)
    change a run only through ``library.deep_research`` on its path, as the version alone would
    research too much again; a write keeps Various Artists for a VA-credited release without new
    research (``release_identity.candidate_is_various_artists_release``).
    """

    saved = tuple(candidates)
    if record is not None and duration_mismatch(
        getattr(record, "duration_seconds", None),
        getattr(record, "fingerprint_duration_seconds", None),
        header_estimate=getattr(record, "header_duration_seconds", None),
    ):
        return True
    ordered = sorted(saved, key=lambda item: getattr(item, "rank", None) or 0)
    if not ordered:
        return False
    lead = ordered[0]
    if getattr(lead, "provider", None) != "musicbrainz-deep-research":
        return False
    summary = getattr(lead, "query_summary", None) or ""
    album = getattr(lead, "album", None) or ""
    album_artist = (getattr(lead, "album_artist", None) or "").casefold()
    various = VARIOUS_ARTISTS.casefold()
    if (
        any(
            marker in summary
            for marker in (
                BONUS_EDITION_TRACK_MARKER,
                EDITION_ONLY_RELEASE_MARKER,
                COLLECTION_NEW_RECORDING_MARKER,
            )
        )
        and looks_like_compilation_title(album)
        and album_artist != various
    ):
        return True
    soundtrack_lead = VA_ORIGINAL_MARKER in summary or looks_like_soundtrack_title(album)
    if soundtrack_lead and any(
        names_acoustic_or_live(getattr(item, "album", None)) for item in ordered[1:]
    ):
        return True
    if names_acoustic_or_live(album) and any(
        VA_ORIGINAL_MARKER in (getattr(item, "query_summary", None) or "")
        or looks_like_soundtrack_title(getattr(item, "album", None))
        for item in ordered[1:]
    ):
        return True
    return bool(
        album_artist == various
        and not looks_like_soundtrack_title(album)
        and is_hits_compilation_title(album)
    )


# 0.7.96 (part A): the leads rules (cv)-(dg) can change (see curation_rules_0796_may_change).
_CURATION_RULES_0796_LEAD_MARKERS: Final = (
    MACHINE_RENAMED_FILE_NAME_MARKER,
    IDENTITY_CONFLICT_FINGERPRINT_MARKER,
    LONG_VERSION_FIRST_RELEASE_MARKER,
    NEAR_MATCH_MIX_MARKER,
    VA_ORIGINAL_ALBUM_EDITION_MARKER,
    DATE_SOURCE_ORDER_MARKER,
    UNORDERED_SOUNDTRACK_FIRST_MARKER,
    FILM_COMPOSER_SOUNDTRACK_MARKER,
)


def curation_rules_0796_may_change(
    candidates: Sequence[object], record: object | None = None
) -> bool:
    """Whether resolver 40 can change this saved run (0.7.96).

    Part B's containment matching (``fingerprint_short_clip_containment``): the source
    ``record`` is a fingerprinted clip under 30 s (``library_copies.SHORT_CLIP_SECONDS``), whose
    copy lookups, identity checks and twins now find the longer copy it lies in (Homer's 19.8 s
    beer song inside the 39.8 s album track), whatever the saved run proposed; without a record
    nothing is judged by length.

    Part A's rules (cv)-(dg): its leading Deep Research proposal

    * followed the tags over a machine-renamed file name (bb) or was held because the fingerprint
      named another act (A8): the length may confirm the fingerprint (cv);
    * took a long version's first release (bs): its same-year LP (cw); is a soundtrack mix's
      closest album (bu): a remix-titled version (cx);
    * is an album edition after a soundtrack debut (aj): a reissue keeps the soundtrack (db);
    * won a date disagreement for MusicBrainz (ak): its date may look wrong (df);
    * took a soundtrack over a single of the same month, or a composer's soundtrack (al, l): the
      single (dg);
    * is an edition-only release or a late-edition album for an outtake (p): the original
      album's date (dc);
    * carries a look-alike character or another script's stylization in its album (de).
    Ruling da (independent debuts) needs a fresh research of the file; ``library.deep_research``
    does it."""

    if short_clip_containment_may_change(record):
        return True
    saved = tuple(candidates)
    ordered = sorted(saved, key=lambda item: getattr(item, "rank", None) or 0)
    if not ordered or getattr(ordered[0], "provider", None) != "musicbrainz-deep-research":
        return False
    lead = ordered[0]
    summary = getattr(lead, "query_summary", None) or ""
    if any(marker in summary for marker in _CURATION_RULES_0796_LEAD_MARKERS):
        return True
    title = getattr(lead, "title", None) or ""
    if (
        EDITION_ONLY_RELEASE_MARKER in summary or LATE_EDITION_CATALOG_PROOF_MARKER in summary
    ) and re.search(r"out-?take|alternate\s+take|take\s+\d", title, re.IGNORECASE):
        return True
    album = getattr(lead, "album", None) or ""
    return bool(album) and (
        repair_lookalikes(album) != album
        or any(character.isalpha() and ord(character) > 0x024F for character in album)
    )


def recording_signals_0797_may_change(
    candidates: Sequence[object], record: object | None = None
) -> bool:
    """Whether resolver 41 can change this saved run (0.7.97, part A): its leading
    Deep Research proposal

    * took ruling bu's closest album version (the 15-second windows may show another recording
      or an edit: ``fingerprint_window_compare``);
    * was first released before 1958 while the source ``record`` has two channels (a stereo copy
      may be a re-recording: ``stereo_rerecording_signal``);
    * carries a fuller date from a source no other contradicts on a soundtrack (the date may be
      a film's premiere: ``album_date_film_premiere``)."""

    saved = tuple(candidates)
    ordered = sorted(saved, key=lambda item: getattr(item, "rank", None) or 0)
    if not ordered or getattr(ordered[0], "provider", None) != "musicbrainz-deep-research":
        return False
    lead = ordered[0]
    summary = getattr(lead, "query_summary", None) or ""
    if any(marker in summary for marker in (NEAR_MATCH_MIX_MARKER, NEAR_MATCH_MIX_REVIEW_MARKER)):
        return True
    year = _proposal_year(lead)
    if (
        year is not None
        and year < STEREO_ERA_FIRST_YEAR_DEFAULT
        and getattr(record, "channels", None) == 2
    ):
        return True
    return DATE_PRECISION_REFINED_MARKER in summary and looks_like_soundtrack_title(
        getattr(lead, "album", None)
    )


# 0.7.97 part A: the default first stereo year (``stereo_era_first_year``).
STEREO_ERA_FIRST_YEAR_DEFAULT: Final = 1958


def short_clip_containment_may_change(record: object | None) -> bool:
    """0.7.96 (part B, folded into resolver 40 by the merge): the source is a fingerprinted
    clip shorter than ``SHORT_CLIP_SECONDS``, which research before resolver 40 could not compare
    with a longer copy (a comparison needed 30 s of overlap)."""

    if record is None or not getattr(record, "fingerprint", None):
        return False
    duration = getattr(record, "duration_seconds", None)
    return (
        isinstance(duration, int | float)
        and not isinstance(duration, bool)
        and 0 < float(duration) < SHORT_CLIP_SECONDS
    )


def curation_rules_0795_may_change(candidates: Sequence[object]) -> bool:
    """Whether resolver 39's rules (ch) and (cm) can change this saved run
    (0.7.95): its leading Deep Research proposal is

    * an edition a ruling named (ce's foreign edition, cf's special edition, bx's bonus disc),
      which may carry another recording than the file (ruling ch);
    * an act's collection ruling cd took for a radio edit, which may carry another take (cm).

    Ruling cj's joint album artist needs no new research: a write reads it from the stored
    release entry (``release_album_credit.payload_joint_album_artist``). Evidence-only changes
    (rule_conflict) need no new research either."""

    saved = tuple(candidates)
    ordered = sorted(saved, key=lambda item: getattr(item, "rank", None) or 0)
    if not ordered or getattr(ordered[0], "provider", None) != "musicbrainz-deep-research":
        return False
    summary = getattr(ordered[0], "query_summary", None) or ""
    return any(
        marker in summary
        for marker in (
            FOREIGN_EDITION_ALBUM_MARKER,
            BONUS_DISC_B_SIDE_EDITION_MARKER,
            HITS_BONUS_DISC_EDITION_MARKER,
            RADIO_EDIT_COLLECTION_MARKER,
        )
    )


def curation_rules_0794_may_change(
    candidates: Sequence[object],
    record: object | None = None,
    twin_copies: Callable[[], bool] | None = None,
) -> bool:
    """Whether resolver 38's rules (bz)-(cf) and the part B features A2, A7 and A8 can change
    this saved run (0.7.94).

    ``candidates`` are the run's saved proposals. The run changes when its leading Deep Research
    proposal is

    * a demo album (bz), a B-sides or rarities collection (cf), a soundtrack credited to the act
      under a score title (ca), a VA original kept over a bonus-only artist album (ce), or a
      VA soundtrack beside the act's BBC album (cb);
    * the act's single while the file is a remix with a remix album among the proposals (cc), or
      a radio edit (cd);
    * positioned from the original edition's tracklist (A7's ambiguous positions);

    or when ``twin_copies`` reports approved copies the file's fingerprint matches (A2). A8's
    identity check and A9's wider alignment change a run only through ``library.deep_research``
    on its path, as the version alone would research too much again; A7's album credit needs no
    new research: a write reads the release credit research stored
    (``release_identity.candidate_release_album_credit``).
    """

    from beatneat.domain.curation_rules_0794 import (
        is_b_sides_title,
        is_bbc_title,
        is_demo_title,
        names_radio_edit,
        names_score,
    )

    saved = tuple(candidates)
    ordered = sorted(saved, key=lambda item: getattr(item, "rank", None) or 0)
    if ordered and getattr(ordered[0], "provider", None) == "musicbrainz-deep-research":
        lead = ordered[0]
        summary = getattr(lead, "query_summary", None) or ""
        album = getattr(lead, "album", None) or ""
        others = [getattr(item, "album", None) or "" for item in ordered[1:]]
        various = (
            getattr(lead, "album_artist", None) or ""
        ).casefold() == VARIOUS_ARTISTS.casefold()
        title = getattr(record, "title", None) if record is not None else None
        path = getattr(record, "path", None) if record is not None else None
        stem = path.stem if isinstance(path, Path) else None
        if (
            is_demo_title(album)
            or (is_b_sides_title(album) and not various)
            or (ARTIST_SOUNDTRACK_MARKER in summary and names_score(album))
            or BONUS_ONLY_ARTIST_ALBUM_MARKER in summary
            or ((various or VA_ORIGINAL_MARKER in summary) and any(map(is_bbc_title, others)))
            or ORIGINAL_EDITION_POSITION_MARKER in summary
        ):
            return True
        if ORIGINAL_SINGLE_MARKER in summary and (
            names_radio_edit(title)
            or names_radio_edit(stem)
            or any(looks_like_remix_album_title(other) for other in others)
        ):
            return True
    return bool(twin_copies is not None and twin_copies())


def _saved_lead_may_follow_group_37(saved: Sequence[object], record: object | None) -> bool:
    """0.7.91: the saved run's leading catalog-only album has a MusicBrainz release
    among its proposals, or its leading re-recording or later release has an original of the
    file's tag year (or chart folder's year) behind it."""

    ordered = sorted(saved, key=lambda item: getattr(item, "rank", None) or 0)
    if len(ordered) < 2:
        return False
    lead = ordered[0]
    summary = getattr(lead, "query_summary", None) or ""
    key = album_title_key(getattr(lead, "album", None))
    if (
        (getattr(lead, "provider", None) == CATALOG_ONLY_PROVIDER or CATALOG_ONLY_MARKER in summary)
        and key
        and any(
            getattr(item, "provider_release_id", None)
            and getattr(item, "provider", None) != CATALOG_ONLY_PROVIDER
            and album_title_key(getattr(item, "album", None)) == key
            for item in ordered[1:]
        )
    ):
        return True
    if record is None or getattr(lead, "provider", None) != "musicbrainz-deep-research":
        return False
    try:
        year = _tag_or_chart_year(cast(InventoryRecord, record))
    except (AttributeError, TypeError, ValueError):
        return False
    if year is None:
        return False
    return _tag_year_original_index(lead, ordered[1:], year) is not None


def _saved_lead_may_follow_third_set(saved: Sequence[object], record: object | None) -> bool:
    """Rules (bo)-(bt) (0.7.91): the saved run's leading
    proposal is a title song credited to a film soundtrack's composer (bo); the file names a long
    version its lead does not follow yet (bs); or a classical excerpt's lead is a Various Artists
    set an approved library copy carried (bt)."""

    ordered = sorted(saved, key=lambda item: getattr(item, "rank", None) or 0)
    if not ordered:
        return False
    lead = ordered[0]
    summary = getattr(lead, "query_summary", None) or ""
    album = getattr(lead, "album", None)
    if FILM_COMPOSER_SOUNDTRACK_MARKER in summary and album:
        films = {album_title_key(_FILM_TITLE_SPLIT.split(album, maxsplit=1)[0])}
        song = album_title_key(_without_variant(getattr(lead, "title", None) or ""))
        if films & _BOND_FILM_KEYS or (song and song in films):
            return True
    if record is None:
        return False
    title = getattr(record, "title", None)
    path = getattr(record, "path", None)
    stem = path.stem if isinstance(path, Path) else None
    if (
        names_long_version(title) or names_long_version(stem)
    ) and LONG_VERSION_FIRST_RELEASE_MARKER not in summary:
        return True
    return bool(
        is_classical_excerpt(title, getattr(record, "artist", None), getattr(record, "genre", None))
        and (getattr(lead, "album_artist", None) or "").casefold() == VARIOUS_ARTISTS.casefold()
        and (
            getattr(lead, "provider", None) == "library-copy"
            or LIBRARY_COPY_SETTLED_MARKER in summary
            or LIBRARY_FINGERPRINT_IDENTITY_MARKER in summary
        )
        and CLASSICAL_VA_COPY_HOLD_MARKER not in summary
    )


def _record_version_word_conflict(record: object) -> bool:
    """The saved file's name says instrumental or a cappella and its title does not (bc)."""

    path = getattr(record, "path", None)
    if not isinstance(path, Path):
        return False
    return (
        version_word(path.stem) is not None and version_word(getattr(record, "title", None)) is None
    )


def _record_name_tag_conflict(record: object) -> bool:
    """The saved file's name and tags name different acts (ruling ab)."""

    path = getattr(record, "path", None)
    if not isinstance(path, Path):
        return False
    try:
        return _name_tag_artist_conflict(cast(InventoryRecord, record)) is not None
    except (AttributeError, TypeError, ValueError):
        return False


def counted_duration_may_change(record: object | None) -> bool:
    """0.7.85: the source's length was counted from its frames (the header gave an estimate) and
    differs from that estimate by more than 2 seconds and 2 %: research of resolver 33 or older
    may have compared the estimate (or fpcalc's, the same estimate) with the recordings."""

    if record is None:
        return False
    return counted_duration_differs(
        getattr(record, "duration_seconds", None),
        getattr(record, "header_duration_seconds", None),
    )


def settled_deep_research_resolver_versions(
    header_seconds: float | None,
    decoded_seconds: float | None,
    candidates: Iterable[object] = (),
    record: object | None = None,
    discogs_answers: Callable[[], Iterable[tuple[str | None, str | None]]] | None = None,
    twin_copies: Callable[[], bool] | None = None,
) -> tuple[str, ...]:
    """Resolver versions whose completed run is still today's answer for this source.

    ``candidates`` are the current run's proposals. 0.7.20: a resolver-19 run counts unless the
    source's header duration is unreliable. 0.7.22: a resolver-20 run counts unless one of its
    proposals is one the later-album guards can change. 0.7.23: a resolver-21 run counts unless
    one of its proposals is one the earlier-album guards can change. 0.7.24: a resolver-22 run
    counts unless one of its proposals is marked as a bonus track. 0.7.25: a resolver-23 run
    counts unless one of its proposals is one the album-before-single guard can change. 0.7.26: a
    resolver-24 run counts unless one of its proposals is one the hits-collection rule can change.
    0.7.31: a resolver-25 run counts unless the run is one the same-year album rules can change.
    0.7.32: a resolver-26 run counts unless its leading proposal is one the official first-release
    date can change. 0.7.33: a resolver-27 run counts unless its leading proposal is one the
    live-album check can change for the source ``record`` (its album, album artist and artist
    tags; without a record nothing is judged). 0.7.73: a resolver-28 run counts unless the run is
    one the album-choice rules can change (``album_choice_rules_may_change``). 0.7.77: a
    resolver-29 run counts unless the run is one the release rules can change
    (``release_rules_may_change``). 0.7.79: a resolver-30 run counts unless the run is one the
    accuracy engine can change (``accuracy_engine_may_change``). 0.7.79 part B: a resolver-31 run
    counts unless the run is one the Discogs release proof or the credit model can change
    (``evidence_rules_may_change``; the run's Discogs catalog answers are read only when needed).
    0.7.84: a resolver-32 run counts unless the run is one rules (p)-(z) can change
    (``curation_rules_may_change``). 0.7.85: a resolver-33 run counts unless the source's length
    was counted from its frames and differs from the header's estimate research may have
    compared (``counted_duration_may_change``). 0.7.90 (part A): a resolver-34 run counts unless
    the run is one rules (aa)-(an) can change (``curation_rules_0790_may_change``).
    0.7.91: a resolver-35 run counts unless the run is one rules (ay)-(bn) or their review
    fixes can change (``curation_rules_0791_may_change``).
    0.7.92: a resolver-36 run counts unless the run is one rules (bu)-(by) or their review
    fixes can change (``curation_rules_0792_may_change``).
    0.7.94 (part B): a resolver-37 run counts unless the run is one rules (bz)-(cf) or A2, A7
    and A8 can change (``curation_rules_0794_may_change``; ``twin_copies``
    says, read only when needed, whether the file has approved copies its fingerprint matches).
    0.7.95: a resolver-38 run counts unless its lead is an edition a ruling named
    (``curation_rules_0795_may_change``, ruling ch). 0.7.96: a resolver-39 run counts
    unless rules (cv)-(dg) can change its lead or the source is a fingerprinted clip
    under 30 s that containment matching can now compare (``curation_rules_0796_may_change``).
    0.7.97 part A: a resolver-40 run counts unless the recording-identity signals
    can change its lead (``recording_signals_0797_may_change``).
    """

    saved = tuple(candidates)
    if identification_fixes_may_change(saved, record):
        return (DEEP_RESEARCH_RESOLVER_VERSION,)
    top: tuple[str, ...] = (
        DEEP_RESEARCH_RESOLVER_VERSION,
        *_IDENTIFICATION_FIXES_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if recording_signals_0797_may_change(saved, record):
        return top
    if curation_rules_0796_may_change(saved, record):
        return (
            *top,
            *_RECORDING_SIGNALS_0797_EQUIVALENT_RESOLVER_VERSIONS,
        )
    if curation_rules_0795_may_change(saved):
        return (
            *top,
            *_RECORDING_SIGNALS_0797_EQUIVALENT_RESOLVER_VERSIONS,
            *_CURATION_RULES_0796_EQUIVALENT_RESOLVER_VERSIONS,
        )
    head: tuple[str, ...] = (
        *top,
        *_RECORDING_SIGNALS_0797_EQUIVALENT_RESOLVER_VERSIONS,
        *_CURATION_RULES_0796_EQUIVALENT_RESOLVER_VERSIONS,
        *_CURATION_RULES_0795_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if curation_rules_0794_may_change(saved, record, twin_copies):
        return head
    current: tuple[str, ...] = (
        *head,
        *_CURATION_RULES_0794_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if curation_rules_0792_may_change(saved, record):
        return current
    latest: tuple[str, ...] = (
        *current,
        *_CURATION_RULES_0792_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if curation_rules_0791_may_change(saved, record):
        return latest
    newer: tuple[str, ...] = (
        *latest,
        *_CURATION_RULES_0791_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if curation_rules_0790_may_change(saved, record):
        return newer
    if counted_duration_may_change(record):
        return (*newer, *_CURATION_RULES_0790_EQUIVALENT_RESOLVER_VERSIONS)
    counted: tuple[str, ...] = (
        *newer,
        *_CURATION_RULES_0790_EQUIVALENT_RESOLVER_VERSIONS,
        *_COUNTED_DURATION_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if curation_rules_may_change(saved, record):
        return counted
    rulings: tuple[str, ...] = (
        *counted,
        *_CURATION_RULES_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if evidence_rules_may_change(saved, record, discogs_answers):
        return rulings
    newest: tuple[str, ...] = (
        *rulings,
        *_EVIDENCE_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if accuracy_engine_may_change(saved, record):
        return newest
    engine: tuple[str, ...] = (*newest, *_ACCURACY_ENGINE_EQUIVALENT_RESOLVER_VERSIONS)
    if release_rules_may_change(saved, record):
        return engine
    rules: tuple[str, ...] = (
        *engine,
        *_RELEASE_RULES_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if album_choice_rules_may_change(saved, record):
        return rules
    if record is not None and any(
        tagged_live_album_may_change(item, record) for item in _leading_proposals(saved)
    ):
        return (*rules, *_ALBUM_CHOICE_EQUIVALENT_RESOLVER_VERSIONS)
    versions: tuple[str, ...] = (
        *rules,
        *_ALBUM_CHOICE_EQUIVALENT_RESOLVER_VERSIONS,
        *_TAGGED_LIVE_ALBUM_EQUIVALENT_RESOLVER_VERSIONS,
    )
    if any(official_first_release_may_change(item) for item in _leading_proposals(saved)):
        return versions
    versions = (*versions, *_OFFICIAL_FIRST_RELEASE_EQUIVALENT_RESOLVER_VERSIONS)
    if same_year_albums_may_change(saved):
        return versions
    versions = (*versions, *_SAME_YEAR_ALBUM_EQUIVALENT_RESOLVER_VERSIONS)
    if any(hits_collection_may_change(candidate) for candidate in saved):
        return versions
    versions = (*versions, *_HITS_COLLECTION_EQUIVALENT_RESOLVER_VERSIONS)
    if any(album_before_single_may_change(candidate) for candidate in saved):
        return versions
    versions = (*versions, *_ALBUM_BEFORE_SINGLE_EQUIVALENT_RESOLVER_VERSIONS)
    if any(standard_edition_bonus_may_change(candidate) for candidate in saved):
        return versions
    versions = (*versions, *_STANDARD_EDITION_EQUIVALENT_RESOLVER_VERSIONS)
    if any(earlier_album_guards_may_change(candidate) for candidate in saved):
        return versions
    versions = (*versions, *_EARLIER_ALBUM_EQUIVALENT_RESOLVER_VERSIONS)
    if any(later_album_guards_may_change(candidate) for candidate in saved):
        return versions
    versions = (*versions, *_LATER_ALBUM_EQUIVALENT_RESOLVER_VERSIONS)
    if header_duration_is_unreliable(header_seconds, decoded_seconds):
        return versions
    return (*versions, *_DECODED_DURATION_EQUIVALENT_RESOLVER_VERSIONS)


def identification_fixes_may_change(saved: Sequence[object], record: object | None) -> bool:
    """Whether resolver 42 (0.8.x unreleased, part F) can change a settled resolver-41 run.

    Its file name carries upload labels that research now takes off before comparing ("Alex
    Warren - EMERALD EYES (Official Video)": in one intake 13 of 18 such files conflicted with
    their correct fingerprint matches), or one of its leading proposals is held for its length
    or era, which a fingerprint-confirmed edit can now explain (``fingerprint_edit_album``).
    """

    path = getattr(record, "path", None)
    if isinstance(path, Path) and without_upload_labels(path.stem) != path.stem:
        return True
    for item in _leading_proposals(tuple(saved)):
        summary = (getattr(item, "query_summary", None) or "").casefold()
        if (
            "original-album reference duration differs" in summary
            or EDIT_ERA_UNPROVEN_MARKER.casefold() in summary
        ):
            return True
    return False


def deep_research_scoring_policy_version(
    original_album_policy: str,
    featured_artist_policy: str,
    featured_artist_join_style: str,
    album_choice: AlbumChoicePolicy | None = None,
) -> str:
    """Return the scoring-policy stamp a Deep Research run records for these settings.

    0.7.73: album-choice settings that differ from their defaults add one segment after the
    version (``deep-v12-ac<digest>-...``, ``AlbumChoicePolicy.research_stamp``), so changing one
    makes unsettled research run again; with the defaults the stamp is unchanged. The segment
    comes before the album policy: ``written_twin.research_policy_matches`` reads the last three.
    """

    album_policy = (
        "earliest_album"
        if original_album_policy == "prefer_user_edition"
        else original_album_policy
    )
    choice = "" if album_choice is None else album_choice.research_stamp()
    return (
        f"deep-v12-{choice + '-' if choice else ''}{album_policy}-{featured_artist_policy}-"
        f"{featured_artist_join_style.replace('.', '')}"
    )


class DeepResearchProvider(Protocol):
    def search_recordings(
        self,
        *,
        title: str,
        artist: str | None = None,
        limit: int = 10,
        release_primary_type: Literal["album"] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[MusicBrainzSearchHit, ...]: ...

    def recording(
        self,
        recording_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> MusicBrainzRecording: ...


class OriginalAlbumWebProvider(Protocol):
    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]: ...


@dataclass(frozen=True, slots=True)
class TrackCue:
    title: str
    artist: str | None
    source: str


_WatchdogExpiry = Literal["active_budget", "stall", "wall_clock"]


@dataclass(slots=True)
class _ResearchWatchdog:
    """Per-track safety limits that charge only the track's own work (0.7.18).

    Six Deep Research lanes share one process-wide limiter per provider (MusicBrainz: one
    request per second), so a lane can spend most of a popular song's research queued for a
    slot. That queueing used to count against both limits: tracks with many paged release
    browses failed after 45 s "without provider progress" or after the 180 s budget while never
    stalled. Now time queued for a shared rate-limiter slot, for another lane's identical
    in-flight request, for the client's retry back-off, or in the tool's own MusicBrainz outage
    wait is excluded from the active-time budget and never counts as a stall; the end of each
    wait is progress. A wall-clock ceiling of three budgets still ends every track.
    """

    user_cancelled: Callable[[], bool]
    maximum_elapsed_seconds: float
    maximum_stall_seconds: float
    maximum_wall_clock_seconds: float
    clock: Callable[[], float]
    started_at: float
    last_progress_at: float
    limiter_wait_seconds: float = 0.0
    outage_wait_seconds: float = 0.0
    _waiting_since: float | None = None
    _waiters: int = 0
    _expired: _WatchdogExpiry | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def start(
        cls,
        *,
        user_cancelled: Callable[[], bool],
        maximum_elapsed_seconds: float,
        maximum_stall_seconds: float,
        clock: Callable[[], float],
    ) -> _ResearchWatchdog:
        now = clock()
        return cls(
            user_cancelled=user_cancelled,
            maximum_elapsed_seconds=maximum_elapsed_seconds,
            maximum_stall_seconds=maximum_stall_seconds,
            maximum_wall_clock_seconds=maximum_elapsed_seconds * _WALL_CLOCK_CEILING_BUDGETS,
            clock=clock,
            started_at=now,
            last_progress_at=now,
        )

    def heartbeat(self) -> None:
        with self._lock:
            self.last_progress_at = self.clock()

    def is_cancelled(self) -> bool:
        return self.user_cancelled() or self.timed_out

    def cancellation(self) -> ObservedCancellation:
        """The cancellation check handed to providers; it reports their queued waits here."""

        # 0.7.90 (part B): batch research for the shared rate limiters' turns.
        return ObservedCancellation(self.is_cancelled, self, caller="research")

    def provider_wait_started(self) -> None:
        self._begin_wait()

    def provider_wait_finished(self) -> None:
        self._end_wait(outage=False)

    @contextmanager
    def outage_wait(self) -> Iterator[None]:
        """Bracket the tool's own wait for a shared provider outage cooldown to pass."""

        self._begin_wait()
        try:
            yield
        finally:
            self._end_wait(outage=True)

    def _begin_wait(self) -> None:
        with self._lock:
            if self._waiters == 0:
                self._waiting_since = self.clock()
            self._waiters += 1

    def _end_wait(self, *, outage: bool) -> None:
        # Parallel catalog threads may wait at once; overlapping waits are charged once.
        with self._lock:
            self._waiters = max(0, self._waiters - 1)
            if self._waiters or self._waiting_since is None:
                return
            now = self.clock()
            waited = max(0.0, now - self._waiting_since)
            self._waiting_since = None
            if outage:
                self.outage_wait_seconds += waited
            else:
                self.limiter_wait_seconds += waited
            self.last_progress_at = now

    @property
    def excluded_seconds(self) -> float:
        return self.limiter_wait_seconds + self.outage_wait_seconds

    def elapsed_seconds(self) -> float:
        return max(0.0, self.clock() - self.started_at)

    def active_seconds(self) -> float:
        with self._lock:
            now = self.clock()
            current_wait = 0.0 if self._waiting_since is None else now - self._waiting_since
            return max(0.0, now - self.started_at - self.excluded_seconds - current_wait)

    def wall_clock_exceeded(self) -> bool:
        return self.clock() - self.started_at >= self.maximum_wall_clock_seconds

    @property
    def timed_out(self) -> bool:
        return self.expiry is not None

    @property
    def expiry(self) -> _WatchdogExpiry | None:
        """Which safety limit ended the track; once expired, it stays expired."""

        with self._lock:
            if self._expired is not None:
                return self._expired
            now = self.clock()
            waiting = self._waiting_since is not None
            current_wait = now - self._waiting_since if self._waiting_since is not None else 0.0
            active = now - self.started_at - self.excluded_seconds - current_wait
            if now - self.started_at >= self.maximum_wall_clock_seconds:
                self._expired = "wall_clock"
            elif active >= self.maximum_elapsed_seconds:
                self._expired = "active_budget"
            elif not waiting and now - self.last_progress_at >= self.maximum_stall_seconds:
                # A lane queued for a shared provider slot is waiting its turn, not stalled.
                self._expired = "stall"
            return self._expired


def _timeout_summary(expiry: _WatchdogExpiry, watchdog: _ResearchWatchdog) -> str:
    """Name the per-track safety limit that ended a track (0.7.18)."""

    if expiry == "stall":
        detail = (
            f"no provider progress for {watchdog.maximum_stall_seconds:.0f} s (time queued for "
            "shared provider rate limits is not a stall)"
        )
    elif expiry == "wall_clock":
        detail = (
            f"its {watchdog.maximum_wall_clock_seconds:.0f} s absolute ceiling, including time "
            "queued for shared provider rate limits"
        )
    else:
        detail = (
            f"{watchdog.maximum_elapsed_seconds:.0f} s of active research (time queued for "
            "shared provider rate limits is not charged)"
        )
    return (
        f"Deep Research exceeded its per-track safety budget: {detail}. Completed evidence "
        "remains saved; retry the track later."
    )


def _run_summary_with_timing(summary: str, watchdog: _ResearchWatchdog | None) -> str:
    """Append the track's timing to its saved run summary, within the stored length."""

    if watchdog is None:
        return summary
    timing = (
        f"Timing: {watchdog.elapsed_seconds():.1f} s elapsed, "
        f"{watchdog.active_seconds():.1f} s active research, "
        f"{watchdog.limiter_wait_seconds:.1f} s queued for shared provider rate limits"
    )
    if watchdog.outage_wait_seconds > 0:
        timing += f", {watchdog.outage_wait_seconds:.1f} s waiting out a provider outage"
    timing += "."
    base = " ".join(summary.split())
    room = _RUN_SUMMARY_MAXIMUM_CHARACTERS - len(timing) - 1
    if len(base) > room:
        base = base[: max(0, room - 1)].rstrip() + "\u2026"
    return f"{base} {timing}"


def _outcome_timing(watchdog: _ResearchWatchdog | None, *, timed_out: bool) -> dict[str, Any]:
    """Per-track timing fields of the outcome (0.7.18); none without a watchdog."""

    if watchdog is None:
        return {}
    return {
        "limiter_wait_seconds": round(watchdog.limiter_wait_seconds, 3),
        "timed_out": timed_out,
    }


class DeepResearchService:
    """Search progressively relaxed text cues and persist review-only dossiers."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        musicbrainz: DeepResearchProvider,
        original_album_web: OriginalAlbumWebProvider | None = None,
        discogs_catalog: OriginalAlbumWebProvider | None = None,
        now: Callable[[], datetime],
        minimum_candidate_score: float = 0.60,
        high_confidence_threshold: float = 0.82,
        maximum_candidates: int = 8,
        maximum_search_results: int = 25,
        maximum_elapsed_seconds: float = _DEFAULT_DEEP_RESEARCH_BUDGET_SECONDS,
        maximum_stall_seconds: float = _DEFAULT_DEEP_RESEARCH_STALL_SECONDS,
        monotonic_clock: Callable[[], float] = monotonic,
        sleep: Callable[[float], None] = time.sleep,
        provider_cooldown_remaining: Callable[[], float] | None = None,
        original_album_policy: OriginalAlbumPolicy = "earliest_album",
        featured_artist_policy: FeaturedArtistPolicy = "primary_only",
        featured_artist_join_style: FeaturedArtistJoinStyle = "feat.",
        album_choice_policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
        written_twin_checks: WrittenTwinChecks = "todays_rules",
        discogs_release: DiscogsReleaseGateway | None = None,
        discogs_proof_policy: DiscogsProofPolicy = DEFAULT_DISCOGS_PROOF_POLICY,
        credit_model_policy: CreditModelPolicy = DEFAULT_CREDIT_MODEL_POLICY,
        musicbrainz_works: MusicBrainzWorkCreditsGateway | None = None,
        musicbrainz_bands: MusicBrainzBandMembershipGateway | None = None,
        musicbrainz_release_credits: MusicBrainzReleaseCreditsGateway | None = None,
        embedded_identity_conflict: str = "review",
        trusted_tag_folders: Sequence[str] = (),
        plain_punctuation: bool = True,
        # 0.8.59: the user's library container and intake folders, which name no act or album.
        generic_folders: tuple[str, ...] = (),
        outage_wait_seconds: float = _OUTAGE_WAIT_BUDGET_SECONDS,
        hard_track_evidence: Callable[
            [InventoryRecord, tuple[CandidateProposal, ...]], tuple[CandidateProposal, ...]
        ]
        | None = None,
        fingerprint_leads: Literal["all", "first_three"] = "all",
        exact_edition_gateway: ExactEditionGateway | None = None,
        discogs_style_genres: Callable[
            [InventoryRecord, tuple[CandidateProposal, ...], Callable[[], bool] | None],
            tuple[CandidateProposal, ...],
        ]
        | None = None,
        plugin_evidence: Callable[
            [InventoryRecord, tuple[CandidateProposal, ...]], tuple[CandidateProposal, ...]
        ]
        | None = None,
        lookups_off: LookupsOff | None = None,
    ) -> None:
        if not 0 <= outage_wait_seconds <= _MAXIMUM_OUTAGE_WAIT_BUDGET_SECONDS:
            raise ValueError("Deep Research outage wait must be between 0 and 1800 seconds.")
        if not 0 <= minimum_candidate_score <= high_confidence_threshold <= 1:
            raise ValueError("Deep Research confidence thresholds are invalid.")
        if not 1 <= maximum_candidates <= maximum_search_results <= 25:
            raise ValueError("Deep Research result limits are invalid.")
        if not 30 <= maximum_elapsed_seconds <= 600:
            raise ValueError(
                "Deep Research elapsed-time budget must be between 30 and 600 seconds."
            )
        if not 10 <= maximum_stall_seconds <= maximum_elapsed_seconds:
            raise ValueError("Deep Research stall timeout is invalid.")
        if featured_artist_policy not in {"primary_only", "include_featured"}:
            raise ValueError("Unknown featured-artist policy.")
        if featured_artist_join_style not in {"feat.", "featuring", "ft."}:
            raise ValueError("Unknown featured-artist join style.")
        self._session_factory = session_factory
        self._plain_punctuation = plain_punctuation
        self._musicbrainz = musicbrainz
        # 0.8.37 part AC: evidence for hard tracks (application/hard_track_runtime); None when
        # every hard-track source is off.
        self._hard_track_evidence = hard_track_evidence
        self._exact_edition_gateway = exact_edition_gateway
        # 0.8.58 (genre_discogs_style_proposals; application/discogs_style_genres): the proven
        # Discogs release's matching styles as genres of its proposals; None when off.
        self._discogs_style_genres = discogs_style_genres
        # 0.8.62 (plugins that propose, phase 5 part 2: application/plugin_evidence): the
        # evidence plugin sources stored for the track, labelled with each plugin and never a
        # kind of evidence; None while Plugin evidence in Deep Research (or Plugins allowed) is
        # off.
        self._plugin_evidence = plugin_evidence
        # 0.8.37 part AC2 (research_fingerprint_leads): every recording the fingerprint names
        # that agrees with the file is opened (all), or the first three (first_three, before).
        if fingerprint_leads == "all":
            self._maximum_fingerprint_leads = _MAXIMUM_ALL_FINGERPRINT_LEADS
            self._maximum_fingerprint_lead_lookups = _MAXIMUM_ALL_FINGERPRINT_LEAD_LOOKUPS
        else:
            self._maximum_fingerprint_leads = _MAXIMUM_FINGERPRINT_LEADS
            self._maximum_fingerprint_lead_lookups = _MAXIMUM_FINGERPRINT_LEAD_LOOKUPS
        if original_album_web is None:
            # With no other catalog there is nothing to prove first: Discogs is simply asked.
            original_album_web, discogs_catalog = discogs_catalog, None
        self._original_album_web = original_album_web
        # Asked after the other catalogs, and only when it can still add proof (P7).
        self._discogs_catalog = discogs_catalog
        self._now = now
        self._lookups_off = lookups_off
        self._minimum_candidate_score = minimum_candidate_score
        self._high_confidence_threshold = high_confidence_threshold
        self._maximum_candidates = maximum_candidates
        self._maximum_search_results = maximum_search_results
        self._maximum_elapsed_seconds = maximum_elapsed_seconds
        self._maximum_stall_seconds = maximum_stall_seconds
        self._monotonic_clock = monotonic_clock
        self._sleep = sleep
        self._provider_cooldown_remaining = provider_cooldown_remaining
        # 0.7.94 (part B, A1): deep_research_outage_wait_seconds, one track's total outage wait.
        self._outage_wait_budget_seconds = float(outage_wait_seconds)
        self._outage_waits_left = _MAXIMUM_OUTAGE_WAITS
        self._outage_seconds_left = self._outage_wait_budget_seconds
        # The running track's watchdog, per thread: one service may research tracks in parallel
        # (the proposal recheck shares one across three threads), and each track's progress,
        # queued waits and timing belong to that track alone (0.7.18).
        self._track_state = threading.local()
        self._original_album_policy = (
            "earliest_album"
            if original_album_policy == "prefer_user_edition"
            else original_album_policy
        )
        self._featured_artist_policy = featured_artist_policy
        self._featured_artist_join_style = featured_artist_join_style
        # 0.7.73: the album-choice settings (docs/album-choice-rules.md).
        self._album_choice = album_choice_policy
        # 0.7.77: whether a byte-identical twin's values must pass today's rules to be carried.
        self._written_twin_checks: WrittenTwinChecks = written_twin_checks
        # 0.7.79 (roadmap 23, 24): Discogs release data as proof, and the credit model.
        self._discogs_release = discogs_release
        self._discogs_proof = discogs_proof_policy
        self._credit_model = credit_model_policy
        self._musicbrainz_works = musicbrainz_works
        # 0.7.84 (ruling s): the bands a singer is a member of.
        self._musicbrainz_bands = musicbrainz_bands
        # 0.7.90 (ruling ah): the tracks' credits of a soundtrack credited to Various Artists.
        self._musicbrainz_release_credits = musicbrainz_release_credits
        # 0.7.90 (part B): research_embedded_identity_conflict ("review" or "off").
        self._embedded_identity_conflict = embedded_identity_conflict
        self._trusted_tag_folders = tuple(trusted_tag_folders)
        self._generic_folders = generic_folders
        self._progress_callback: Callable[[str], None] | None = None
        # Original-era album tracklists by (release group, first year); bounded per service.
        self._original_tracklists: dict[tuple[str, int], tuple[str, ...]] = {}
        # 0.7.26: each act's own dated singles by MusicBrainz artist ID (the hits-collection rule).
        self._artist_singles: dict[str, tuple[tuple[str, str], ...]] = {}

    def set_progress_callback(self, callback: Callable[[str], None] | None) -> None:
        self._progress_callback = callback

    @property
    def _policy(self) -> AlbumChoicePolicy:
        """The album-choice settings (0.7.73); the defaults for a service built without them."""

        policy = getattr(self, "_album_choice", None)
        return policy if isinstance(policy, AlbumChoicePolicy) else DEFAULT_ALBUM_CHOICE_POLICY

    @property
    def _discogs_proof_policy(self) -> DiscogsProofPolicy:
        """The Discogs release-proof settings (0.7.79); the defaults for a bare service."""

        policy = getattr(self, "_discogs_proof", None)
        return policy if isinstance(policy, DiscogsProofPolicy) else DEFAULT_DISCOGS_PROOF_POLICY

    @property
    def _credit_policy(self) -> CreditModelPolicy:
        """The credit-model settings (0.7.79); the defaults for a bare service."""

        policy = getattr(self, "_credit_model", None)
        return policy if isinstance(policy, CreditModelPolicy) else DEFAULT_CREDIT_MODEL_POLICY

    @property
    def _active_watchdog(self) -> _ResearchWatchdog | None:
        return cast(_ResearchWatchdog | None, getattr(self._track_state, "watchdog", None))

    @_active_watchdog.setter
    def _active_watchdog(self, watchdog: _ResearchWatchdog | None) -> None:
        self._track_state.watchdog = watchdog

    @property
    def _unavailable_fingerprint_note(self) -> str | None:
        """Per-thread note for a track fpcalc could not decode (unavailable anchor, 0.7.18)."""

        return cast(str | None, getattr(self._track_state, "unavailable_fingerprint_note", None))

    @_unavailable_fingerprint_note.setter
    def _unavailable_fingerprint_note(self, note: str | None) -> None:
        self._track_state.unavailable_fingerprint_note = note

    def _musicbrainz_call(self, method: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
        """Call MusicBrainz, waiting out a shared outage cooldown instead of giving up.

        A 503 burst opens the shared circuit breaker; every later lookup then fails instantly
        and the run used to finish as "incomplete, no candidate" (a whole follow-up batch at
        once). Up to three bounded waits per track let the cooldown pass. The wait keeps
        the stall watchdog alive and is not charged to the active-time budget; the wall-clock
        ceiling still applies.
        """

        while True:
            try:
                return method(*args, **kwargs)
            except ProviderHttpError as error:
                if not self._wait_out_provider_outage(error):
                    raise

    def _wait_out_provider_outage(self, error: ProviderHttpError) -> bool:
        if (
            not error.retryable
            or self._outage_waits_left <= 0
            or getattr(self, "_outage_seconds_left", _OUTAGE_WAIT_BUDGET_SECONDS) <= 0
        ):
            return False
        if error.failure_kind != "circuit_breaker" and error.status not in {429, 502, 503, 504}:
            return False
        waits_used = _MAXIMUM_OUTAGE_WAITS - self._outage_waits_left
        self._outage_waits_left -= 1
        cooldown = getattr(self, "_provider_cooldown_remaining", None)
        if cooldown is not None:
            # Wait for the shared breaker's actual cooldown (plus a second of margin), not a
            # fixed guess: tranche 18 lost 150 s per affected track to fixed 50 s + 100 s waits
            # while most cooldowns had seconds left. A direct 503 with no open circuit yet
            # retries after a short pause.
            single_wait = max(
                _OUTAGE_SINGLE_WAIT_SECONDS,
                self._outage_wait_budget() / _MAXIMUM_OUTAGE_WAITS,
            )
            seconds = min(max(float(cooldown()) + 1.0, _OUTAGE_MINIMUM_WAIT_SECONDS), single_wait)
        else:
            seconds = _OUTAGE_WAIT_SECONDS * (2**waits_used)
        seconds = min(seconds, getattr(self, "_outage_seconds_left", seconds))
        self._outage_seconds_left = getattr(self, "_outage_seconds_left", seconds) - seconds
        watchdog = getattr(self, "_active_watchdog", None)
        self._report_progress(
            f"MusicBrainz is in a temporary cooldown; waiting {seconds:.0f} s before resuming"
        )
        with nullcontext() if watchdog is None else watchdog.outage_wait():
            waited = 0.0
            while waited < seconds:
                if watchdog is not None and (
                    watchdog.user_cancelled() or watchdog.wall_clock_exceeded()
                ):
                    return False
                step = min(1.0, seconds - waited)
                self._sleep(step)
                waited += step
        return True

    def _outage_wait_budget(self) -> float:
        """One track's total outage wait (0.7.94 part B: the setting; 180 s for a bare service)."""

        return float(getattr(self, "_outage_wait_budget_seconds", _OUTAGE_WAIT_BUDGET_SECONDS))

    def _report_progress(self, stage: str) -> None:
        watchdog = getattr(self, "_active_watchdog", None)
        if watchdog is not None:
            watchdog.heartbeat()
        if self._progress_callback is not None:
            self._progress_callback(stage)

    def _with_alias_credited_releases(
        self, recording: MusicBrainzRecording
    ) -> MusicBrainzRecording:
        """Resolve release credits that name the recording's own artist differently (0.7.18).

        A MusicBrainz release credit is the name printed on that release, not the artist's
        identity: Bobby "Blue" Bland's 1961 single is credited "Bobby Bland" and his 1962 album
        Here's the Man!!! "Dynamic Bobby Bland". Compared as text, both looked like another
        act's releases, so no album or single context was left and research ended without a
        candidate. A credit counts as the recording artist's only when it is a provider-backed
        name of that same MusicBrainz artist (the dossier's identity or the stored alias graph).
        """

        if not _alias_resolution_needed(recording):
            return recording
        identity = recording.artist_identities[0]
        names: list[str] = [
            identity.credited_name,
            identity.canonical_name or "",
            *identity.aliases,
        ]
        session_factory = getattr(self, "_session_factory", None)
        if session_factory is not None and identity.artist_id:
            try:
                with session_factory() as session:
                    names.extend(
                        IdentificationWorkRepository(session).provider_artist_aliases(
                            provider="musicbrainz",
                            provider_artist_ids=(identity.artist_id,),
                        )
                    )
            except ValueError:
                pass
        return _alias_credited_releases(recording, names)

    def identify(
        self,
        path: Path,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> IdentificationOutcome:
        """Run Deep Research through the existing worker-facing identification boundary.

        0.7.29: an unexpected error after the run began closes the run and releases the source
        (``release_failed_research_run``) before it propagates. Prince of Egypt "Humanity"
        raised "Provider lookup job is already terminal." mid-run, and its run, one catalog
        lookup and the source stayed "running"/"querying" until the application restarted.

        0.7.36: a file byte-identical to the original of another file whose reviewed metadata was
        written gets that twin's written values as its only proposal, before any provider request
        or audio-cohort reuse (``written_twin.carry_written_twin``).
        """

        carried = carry_written_twin(
            self._session_factory,
            path,
            now=_as_utc(self._now()),
            checks=getattr(self, "_written_twin_checks", "todays_rules"),
            classical_va_copy=self._policy.classical_va_copy,
        )
        if carried is not None:
            self._report_progress("Carried the values written to a byte-identical twin")
            return IdentificationOutcome(
                "review_required", 1, carried.run_id, carried.summary, summary_kind="answer"
            )
        if (switched_off := self._switched_off()) is not None:
            return not_looked_up(switched_off)
        self._track_state.run_id = None
        _CREDITED_PERFORMER.value = None
        _SOURCE_PATH.value = None
        try:
            # 0.7.91: every album title of this track's proposals follows
            # ``album_title_source`` (the release's own title by default).
            with album_title_source(self._policy.album_title_source):
                return self._research_track(path, is_cancelled=is_cancelled)
        except Exception as error:
            run_id = getattr(self._track_state, "run_id", None)
            if run_id is not None:
                release_failed_research_run(
                    self._session_factory,
                    run_id,
                    error,
                    stage="Deep Research",
                    now=_as_utc(self._now()),
                )
            raise
        finally:
            self._track_state.run_id = None
            self._track_state.pending_approval = None
            _CREDITED_PERFORMER.value = None
            _SOURCE_PATH.value = None

    def _switched_off(self) -> str | None:
        """Why the lookups must stop now (0.9.10), or None."""

        off = getattr(self, "_lookups_off", None)
        return None if off is None else off(fresh=True)

    def _research_track(
        self,
        path: Path,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> IdentificationOutcome:
        watchdog = _ResearchWatchdog.start(
            user_cancelled=until_off(is_cancelled, getattr(self, "_lookups_off", None))
            or (lambda: False),
            maximum_elapsed_seconds=self._maximum_elapsed_seconds,
            maximum_stall_seconds=self._maximum_stall_seconds,
            clock=self._monotonic_clock,
        )
        self._active_watchdog = watchdog
        self._outage_waits_left = _MAXIMUM_OUTAGE_WAITS
        self._outage_seconds_left = self._outage_wait_budget()
        # Providers receive this check; it also reports their queued waits to the watchdog.
        cancelled = watchdog.cancellation()
        timestamp = _as_utc(self._now())
        with self._session_factory() as session:
            inventory = InventoryRepository(session).get_by_path(path)
            if (
                inventory is not None
                and inventory.current_fingerprint_id is None
                and IdentificationWorkRepository(session).link_stored_fingerprint(inventory.id)
            ):
                inventory = InventoryRepository(session).get_by_path(path)
            if inventory is None:
                raise ValueError(not_in_library(path))
            if inventory.current_fingerprint_id is None:
                raise CurrentFingerprintRequired(
                    "Deep Research requires a current fingerprint for duration proof."
                )
            inventory = _with_shareable_facts(inventory)
            cues = research_cues(inventory, trusted_tag_folders=self._trusted_tag_folders)
            work = IdentificationWorkRepository(session)
            # 0.7.90 (ruling ab): the file name and the tags name different acts and no AcoustID
            # match of the fingerprint tells which one the audio is.
            name_tag_conflict = _name_tag_artist_conflict(inventory)
            if (
                name_tag_conflict is not None
                and inventory.current_fingerprint_id is not None
                and work.fingerprint_recording_leads(
                    inventory_record_id=inventory.id,
                    fingerprint_id=inventory.current_fingerprint_id,
                    limit=1,
                )
            ):
                name_tag_conflict = None
            # A track fpcalc cannot decode is researched through its unavailable anchor from
            # tags, filename and media duration (0.7.18); every result says so.
            unavailable_reason = work.unavailable_fingerprint_reason(
                inventory.current_fingerprint_id
            )
            self._unavailable_fingerprint_note = (
                None
                if unavailable_reason is None
                else (
                    "No audio fingerprint was available (fpcalc: "
                    f"{unavailable_reason.rstrip('.')}); researched from tags, filename and "
                    "duration only."
                )
            )
            self._track_state.pending_approval = pending_approval(session, inventory)
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version=DEEP_RESEARCH_RESOLVER_VERSION,
                scoring_policy_version=research_version(
                    deep_research_scoring_policy_version(
                        self._original_album_policy,
                        self._featured_artist_policy,
                        self._featured_artist_join_style,
                        self._policy,
                    ),
                    path,
                    self._trusted_tag_folders,
                ),
                now=timestamp,
            )
            work.mark_identification_running(run.id, now=timestamp)
            session.commit()
        self._track_state.run_id = run.id
        # 0.7.79 (roadmap 24): whether the artist tag names the song's composer.
        self._track_state.composer_cue = self._composer_cue(inventory)
        self._track_state.performer_choice = None
        # 0.7.84 (ruling s): the file's singer and the bands MusicBrainz names him a member of.
        self._track_state.singer_bands = None
        # 0.7.90 (ruling ah): the lead act of each soundtrack credited to Various Artists.
        self._track_state.soundtrack_lead_acts = {}
        self._track_state.performers_ambiguous = False
        # 0.7.79 (part A): set by the accuracy engine for the Discogs release proof.
        self._track_state.engine_own_year = None
        # 0.7.90 (ruling ab): which act the file is when its name and tags disagree; (av) an
        # approved library copy's matching fingerprint decides it; (ap) the soloist of a band
        # in the tags; (aw) the approved copies of the song, read once when a rule asks.
        self._track_state.name_tag = None
        self._track_state.name_tag_library = False
        self._track_state.soloist = None
        self._track_state.library_copies = None
        # 0.7.91 (ruling bb): a file name machine-renamed from an outside fingerprint match of
        # another song while the tags and the folder name the hit: research follows the tags.
        self._track_state.machine_renamed = None
        # 0.7.96 (ruling cv): the file name's song its fingerprint and length confirm over a
        # machine-renamed file name's tags and folder.
        self._track_state.length_fingerprint = None
        # 0.7.96 (ruling db): the album that added the soundtrack song only on a reissue.
        self._track_state.reissue_soundtrack_song = None
        # 0.7.92 (ruling bv): the recordings the file's fingerprint names, for the themed-album
        # test of ``_with_release_positions``; set by ``_ranked_proposals_pass``.
        self._track_state.fingerprint_leads = frozenset()
        # 0.7.92 (``duration_mismatch_hold=hold_for_listen``): the decoded audio
        # runs far longer than the file's own length (damaged or concatenated). Research compares
        # the header's length, the first recording's, and ``_finish`` marks every proposal.
        self._track_state.duration_mismatch = None
        if self._policy.duration_mismatch == "hold_for_listen" and duration_mismatch(
            inventory.duration_seconds,
            inventory.fingerprint_duration_seconds,
            header_estimate=getattr(inventory, "header_duration_seconds", None),
        ):
            self._track_state.duration_mismatch = (
                float(inventory.duration_seconds or 0.0),
                float(inventory.fingerprint_duration_seconds or 0.0),
            )
            if getattr(inventory, "header_duration_seconds", None) is None:
                inventory = replace(
                    inventory, fingerprint_duration_seconds=inventory.duration_seconds
                )
        renamed = self._machine_renamed_identity(inventory, cancelled)
        if renamed is not None:
            self._track_state.machine_renamed = renamed
            _SOURCE_PATH.value = (inventory.id, inventory.path)
            inventory = replace(
                inventory,
                path=inventory.path.with_name(
                    f"{renamed[0]} - {renamed[1]}{inventory.path.suffix}".replace("/", " ")
                ),
            )
            cues = research_cues(inventory, trusted_tag_folders=self._trusted_tag_folders)
            name_tag_conflict = None
        if name_tag_conflict is not None and trusted_folder(path, self._trusted_tag_folders):
            # The folder is a preference, never proof from length or a matching fingerprint.
            self._track_state.name_tag = ("review", *name_tag_conflict)
        elif name_tag_conflict is not None:
            library_act = self._library_fingerprint_act(inventory, name_tag_conflict)
            if library_act is not None:
                self._track_state.name_tag_library = True
            cues = self._resolve_name_tag_conflict(
                inventory, name_tag_conflict, cues, cancelled, decided=library_act
            )
        # 0.7.94 part B, A8 (``identity_fingerprint_conflict``): the AcoustID top
        # match against the tags before research; a conflict researches the fingerprint's
        # identity first, and ``_finish`` marks what the check found.
        self._track_state.identity_check = None
        identity_check = self._fingerprint_identity_check(inventory, cancelled)
        if identity_check is not None:
            self._track_state.identity_check = identity_check
            if identity_check.conflict is not None:
                conflict = identity_check.conflict
                cues = (
                    TrackCue(conflict.title, conflict.artist, "AcoustID top match"),
                    *cues,
                )

        with self._session_factory() as session:
            cohort_candidates = IdentificationReviewRepository(
                session
            ).list_fingerprint_cohort_candidates(_source_path(inventory), limit=64)
        retained_cohort = _retained_fingerprint_proposals(
            inventory,
            cohort_candidates,
            scope="audio_cohort",
        )
        if retained_cohort:
            # Reused proposals run today's guards (0.7.9): release positions and bonus or
            # later-edition tracks, and the live-source check.
            proposals = self._with_release_positions(
                tuple(
                    _with_live_source_marker(
                        inventory,
                        (),
                        _retier_retained_proposal((_score, _rank, proposal), inventory, ()),
                    )[2]
                    for _score, _rank, proposal in sorted(
                        retained_cohort,
                        key=lambda item: (-item[0], item[1], item[2].provider_recording_id or ""),
                    )[: self._maximum_candidates]
                )
            )
            self._report_progress(
                "Reused canonical release evidence from an identity-agreeing audio-fingerprint "
                "cohort; no duplicate provider lookup was needed"
            )
            return self._finish(
                inventory=inventory,
                run_id=run.id,
                proposals=proposals,
                provider_state="completed",
                summary=(
                    "Deep Research reused strong canonical release evidence from another file "
                    "with the same Chromaprint payload and duration; filename/tag identity also "
                    "agreed."
                ),
                timestamp=timestamp,
                watchdog=watchdog,
            )

        if not cues:
            return self._finish(
                inventory=inventory,
                run_id=run.id,
                proposals=(),
                provider_state="no_match",
                summary="Deep Research found no usable title, artist, or filename cues.",
                timestamp=timestamp,
                watchdog=watchdog,
            )

        hits: dict[str, tuple[MusicBrainzSearchHit, TrackCue, float]] = {}
        failures: list[Literal["failed_retryable", "failed_terminal"]] = []
        for cue_index, cue in enumerate(cues, start=1):
            if cancelled():
                return self._cancel(
                    inventory.id,
                    run.id,
                    timestamp,
                    watchdog=watchdog,
                )
            # 0.7.29: the whole request names the job (see provider_lookup_identity).
            identity = provider_lookup_identity(cue.artist or "", cue.title)
            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                job = work.enqueue_provider_lookup(
                    fingerprint_id=run.fingerprint_id,
                    identification_run_id=run.id,
                    provider="musicbrainz",
                    lookup_kind="recording_search",
                    lookup_identity=identity,
                    request_summary=f"MusicBrainz indexed recording search from {cue.source}",
                    now=timestamp,
                )
                work.mark_provider_lookup_running(
                    job.id,
                    attempt_id=job.attempt_id,
                    identification_run_id=run.id,
                    now=timestamp,
                )
                session.commit()
            try:
                self._report_progress(
                    f"Deep Research query {cue_index} of {len(cues)}: "
                    f"{cue.artist or 'unknown artist'} - {cue.title}"
                )
                results = self._musicbrainz_call(
                    self._musicbrainz.search_recordings,
                    title=cue.title,
                    artist=cue.artist,
                    limit=self._maximum_search_results,
                    is_cancelled=cancelled,
                )
            except ProviderHttpError as error:
                failures.append("failed_retryable" if error.retryable else "failed_terminal")
                self._finish_job(
                    job,
                    status=failures[-1],
                    timestamp=timestamp,
                    error=provider_http_error_summary("MusicBrainz", "recording search", error),
                    http_status=error.status,
                )
                if error.retryable:
                    self._report_progress(
                        "MusicBrainz is temporarily unavailable; skipped redundant relaxed "
                        "identity queries and retained the retryable lookup for recovery"
                    )
                    break
                continue
            except (ProviderResponseError, ValueError):
                failures.append("failed_terminal")
                self._finish_job(
                    job,
                    status="failed_terminal",
                    timestamp=timestamp,
                    error="MusicBrainz returned an invalid recording-search response.",
                )
                continue

            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                for hit in results:
                    preliminary = _deep_score(inventory, cue, hit)
                    previous = hits.get(hit.recording_id)
                    if previous is None or preliminary > previous[2]:
                        hits[hit.recording_id] = (hit, cue, preliminary)
                    work.store_provider_result(
                        identification_run_id=run.id,
                        provider_lookup_job_id=job.id,
                        provider="musicbrainz",
                        result_kind="recording_search_hit",
                        external_id=hit.recording_id,
                        payload={
                            "title": hit.title,
                            "artist_credit": hit.artist_credit,
                            "artist_identities": [
                                {
                                    "artist_id": identity.artist_id,
                                    "credited_name": identity.credited_name,
                                    "canonical_name": identity.canonical_name,
                                    "sort_name": identity.sort_name,
                                    "aliases": list(identity.aliases),
                                }
                                for identity in hit.artist_identities
                            ],
                            "duration_ms": hit.duration_ms,
                            "search_score": hit.score,
                            "original_album_hint": hit.original_album_hint,
                            "cue_title": cue.title,
                            "cue_artist": cue.artist,
                            "cue_source": cue.source,
                        },
                        from_cache=hit.from_cache,
                        retrieved_at=hit.retrieved_at,
                    )
                work.finish_provider_lookup(
                    job.id,
                    attempt_id=job.attempt_id,
                    status="succeeded" if results else "no_match",
                    now=timestamp,
                )
                session.commit()
            strongest_result = max(
                results,
                key=lambda value: _deep_score(inventory, cue, value),
                default=None,
            )
            if strongest_result is not None and _adaptive_identity_budget_satisfied(
                inventory,
                cue,
                strongest_result,
                threshold=self._high_confidence_threshold,
            ):
                self._report_progress(
                    "Exact artist, title, filename, and duration evidence reached high "
                    "confidence; skipping relaxed identity queries and resolving original-album "
                    "chronology"
                )
                break

        # The recordings the fingerprint step reads, for the album witnesses below (0.7.34).
        fingerprint_recordings: dict[str, MusicBrainzRecording] = {}
        fingerprint_leads = self._add_fingerprint_leads(
            inventory=inventory,
            fingerprint_id=run.fingerprint_id,
            hits=hits,
            cancelled=cancelled,
            looked_up=fingerprint_recordings,
        )
        ranked_hits = sorted(
            hits.values(),
            key=lambda item: (
                # The file's own fingerprint names these recordings; open them first.
                item[0].recording_id not in fingerprint_leads,
                _filename_hit_priority(inventory, item[0]),
                not _research_identity_agrees(
                    inventory, title=item[0].title, artist=item[0].artist_credit
                ),
                # A primary-Album search hint cannot make a different-length version
                # a useful first dossier. Unknown lengths remain unknown; this only
                # reorders the fixed budget and never replaces canonical validation.
                _duration_materially_conflicts(_local_duration(inventory), item[0].duration_ms),
                not item[0].original_album_hint,
                -item[2],
                item[0].recording_id,
            ),
        )
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]] = []
        schedule = list(ranked_hits[: self._maximum_candidates])
        if self._maximum_fingerprint_leads > _MAXIMUM_FINGERPRINT_LEADS:
            # 0.8.37 part AC2 (research_fingerprint_leads = all): every recording the
            # fingerprint names that agrees with the file is opened, so its releases reach the
            # album-choice rules; text-search hits fill the rest of the usual budget, at least
            # two of them.
            lead_hits = [item for item in ranked_hits if item[0].recording_id in fingerprint_leads]
            other_hits = [
                item for item in ranked_hits if item[0].recording_id not in fingerprint_leads
            ]
            if len(lead_hits) > self._maximum_candidates - _MINIMUM_TEXT_DOSSIERS:
                schedule = lead_hits + other_hits[:_MINIMUM_TEXT_DOSSIERS]
        # Popular songs have dozens of compilation copies of the named recording. When every
        # opened dossier of the named song lacks an album or single, open a few more of its
        # unopened hits instead of giving up (Cyndi Lauper: all 8 of 48 were compilations).
        reserve = [
            item
            for item in ranked_hits[self._maximum_candidates :]
            if _research_identity_agrees(
                inventory, title=item[0].title, artist=item[0].artist_credit
            )
        ][:_ADAPTIVE_EXTRA_DOSSIERS]
        position = 0
        while True:
            if position >= len(schedule):
                if reserve and not _named_recording_has_release_context(inventory, recordings):
                    self._report_progress(
                        "Every opened dossier of the named song lacked an album or single; "
                        "opening a few more of its search hits"
                    )
                    schedule.extend(reserve)
                    reserve = []
                    continue
                break
            hit, cue, preliminary = schedule[position]
            position += 1
            index = position
            if cancelled():
                return self._cancel(
                    inventory.id,
                    run.id,
                    timestamp,
                    watchdog=watchdog,
                )
            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                job = work.enqueue_provider_lookup(
                    fingerprint_id=run.fingerprint_id,
                    identification_run_id=run.id,
                    provider="musicbrainz",
                    lookup_kind="recording",
                    lookup_identity=hit.recording_id,
                    request_summary=(
                        f"Deep Research recording and release chronology {hit.recording_id}"
                    ),
                    now=timestamp,
                )
                work.mark_provider_lookup_running(
                    job.id,
                    attempt_id=job.attempt_id,
                    identification_run_id=run.id,
                    now=timestamp,
                )
                session.commit()
            try:
                self._report_progress(
                    f"Deep Research candidate {index} of "
                    f"{min(len(ranked_hits), self._maximum_candidates)} and "
                    "original-album chronology"
                )
                provider_recording = self._musicbrainz_call(
                    self._musicbrainz.recording, hit.recording_id, is_cancelled=cancelled
                )
            except ProviderHttpError as error:
                failures.append("failed_retryable" if error.retryable else "failed_terminal")
                self._finish_job(
                    job,
                    status=failures[-1],
                    timestamp=timestamp,
                    error=provider_http_error_summary("MusicBrainz", "recording enrichment", error),
                    http_status=error.status,
                )
                continue
            except (ProviderResponseError, ValueError):
                failures.append("failed_terminal")
                self._finish_job(
                    job,
                    status="failed_terminal",
                    timestamp=timestamp,
                    error="MusicBrainz returned an invalid recording dossier.",
                )
                continue
            # The stored dossier stays exactly what MusicBrainz returned; decisions use release
            # credits resolved through the recording artist's own provider names (0.7.18).
            recording = self._with_alias_credited_releases(provider_recording)
            recordings.append((recording, cue, hit, preliminary))
            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                work.store_provider_result(
                    identification_run_id=run.id,
                    provider_lookup_job_id=job.id,
                    provider="musicbrainz",
                    result_kind="recording",
                    external_id=provider_recording.recording_id,
                    payload=_recording_payload(provider_recording),
                    from_cache=provider_recording.from_cache,
                    retrieved_at=provider_recording.retrieved_at,
                )
                work.finish_provider_lookup(
                    job.id,
                    attempt_id=job.attempt_id,
                    status="succeeded",
                    now=timestamp,
                )
                session.commit()
            if (
                preliminary >= self._high_confidence_threshold
                and _research_identity_agrees(
                    inventory, title=recording.title, artist=recording.artist_credit
                )
                and not _duration_materially_conflicts(
                    _local_duration(inventory), recording.duration_ms
                )
                and has_original_album_context(
                    recording.releases,
                    recording_artist=recording.artist_credit,
                )
            ):
                break

        self._add_sibling_recording_leads(
            inventory=inventory, recordings=recordings, hits=hits, cancelled=cancelled
        )
        # 0.7.34: the fingerprint's other recordings of the song that carry the act's album.
        fingerprint_leads, fingerprint_witnesses = self._add_fingerprint_album_witnesses(
            inventory=inventory,
            fingerprint_id=run.fingerprint_id,
            recordings=recordings,
            hits=hits,
            fingerprint_leads=fingerprint_leads,
            looked_up=fingerprint_recordings,
            cancelled=cancelled,
        )
        self._add_single_tracklist_leads(
            inventory=inventory, recordings=recordings, cancelled=cancelled
        )
        self._add_album_version_leads(
            inventory=inventory, recordings=recordings, cancelled=cancelled
        )
        self._add_earlier_album_leads(
            inventory=inventory, recordings=recordings, hits=hits, cancelled=cancelled
        )
        self._add_album_part_parent_leads(
            inventory=inventory, recordings=recordings, cancelled=cancelled
        )
        # 0.7.84 (ruling s): the singer's band released the song.
        self._add_band_recording_leads(
            inventory=inventory, recordings=recordings, cancelled=cancelled
        )
        # 0.7.90 (ruling ap): a member's solo single tagged as the band.
        self._add_soloist_leads(inventory=inventory, recordings=recordings, cancelled=cancelled)
        # 0.7.90 (ruling ah): the lead act of a soundtrack credited only to Various Artists.
        self._learn_soundtrack_lead_acts(
            inventory=inventory, recordings=recordings, cancelled=cancelled
        )
        # 0.7.32: albums are dated by their earliest official release before anything compares
        # their dates (ranking, the earlier-album guards, the proposals' original dates).
        official_dates = self._with_official_first_release_dates(recordings, cancelled=cancelled)
        # 0.7.35: the fingerprint's own recording on the file's live album outranks a recording
        # it names less strongly.
        tagged_live_leads = self._tagged_live_fingerprint_leads(
            inventory=inventory,
            fingerprint_id=run.fingerprint_id,
            recordings=recordings,
            fingerprint_leads=fingerprint_leads,
            looked_up=fingerprint_recordings,
        )
        # 0.7.33: the file's own album may be a live release that no opened recording carries.
        tagged_live_album = tagged_live_leads is not None or self._tagged_album_is_live(
            inventory=inventory,
            recordings=recordings,
            fingerprint_leads=fingerprint_leads,
            cancelled=cancelled,
        )
        if cancelled():
            return self._cancel(
                inventory.id,
                run.id,
                timestamp,
                watchdog=watchdog,
            )

        album_cues: list[TrackCue] = []
        seen_album_cues: set[tuple[str, str]] = set()
        filename_cue = _filename_identity_cue(inventory)
        for recording, recording_cue, _hit, _score in recordings:
            resolved_cue = TrackCue(
                _without_variant(recording.title),
                recording.artist_credit,
                "resolved MusicBrainz recording identity",
            )
            key = (_normalize(resolved_cue.title), _normalize(resolved_cue.artist))
            if key not in seen_album_cues:
                seen_album_cues.add(key)
                album_cues.append(resolved_cue)
            if recording_cue.artist and _normalize(recording_cue.artist) != _normalize(
                recording.artist_credit
            ):
                alias_cue = TrackCue(
                    _without_variant(recording.title),
                    recording_cue.artist,
                    "local artist-credit alias for resolved recording",
                )
                alias_key = (_normalize(alias_cue.title), _normalize(alias_cue.artist))
                if alias_key not in seen_album_cues:
                    seen_album_cues.add(alias_key)
                    album_cues.append(alias_cue)
        # Only three catalog queries run. Resolved identities of the named performer go first;
        # covers by other artists (Bad Manners, Shinola ... for The Vapors) used to take all
        # three, so the catalogs were never asked about the file's own song.
        album_cues.sort(
            key=lambda item: (
                not _research_identity_agrees(inventory, title=item.title, artist=item.artist or "")
            )
        )
        tag_cue = _tag_album_cue(inventory)
        if tag_cue is not None:
            tag_key = (_normalize(tag_cue.title), _normalize(tag_cue.artist))
            if tag_key not in seen_album_cues:
                seen_album_cues.add(tag_key)
                album_cues.insert(0, tag_cue)
        if filename_cue is not None:
            filename_key = (_normalize(filename_cue.title), _normalize(filename_cue.artist))
            if filename_key not in seen_album_cues:
                seen_album_cues.add(filename_key)
                album_cues.insert(0, filename_cue)
        # Wikidata, Apple and Deezer answer first, in parallel. Discogs is asked afterwards and
        # only when the answer without it leaves room for Discogs proof (P7): see
        # _discogs_may_add_proof. Each album cue keeps one catalog lookup job for both.
        catalog_searches: list[_CatalogCueSearch] = []
        if self._original_album_web is not None:
            for album_cue in album_cues[:3]:
                search = self._search_original_album_catalogs(
                    run=run,
                    cue=album_cue,
                    timestamp=timestamp,
                    is_cancelled=cancelled,
                )
                catalog_searches.append(search)
                if search.error is None and _album_catalog_result_is_decisive(
                    _established_catalogs(search.matches), album_cue
                ):
                    self._report_progress(
                        "An independent catalog confirmed the original album; skipped "
                        "redundant relaxed album queries"
                    )
                    break
                if cancelled():
                    self._finish_catalog_searches(catalog_searches, None, timestamp=timestamp)
                    return self._cancel(
                        inventory.id,
                        run.id,
                        timestamp,
                        watchdog=watchdog,
                    )
        # Discogs is a search-only catalog: it never decides whether the exact-release fallback
        # runs, so the fallback is settled before Discogs is (or is not) asked.
        fallback_matches: list[WikidataOriginalAlbumMatch] = []
        fallback_failures: list[Literal["failed_retryable", "failed_terminal"]] = []
        if _album_matches_need_exact_release_fallback(
            _established_catalogs(
                _unique_album_matches(
                    match for search in catalog_searches for match in search.matches
                )
            ),
            recordings,
        ):
            for album_cue in album_cues[:3]:
                matches, release_group_failure = self._research_musicbrainz_release_group(
                    run=run,
                    cue=album_cue,
                    timestamp=timestamp,
                    is_cancelled=cancelled,
                )
                fallback_matches.extend(matches)
                if release_group_failure is not None:
                    fallback_failures.append(release_group_failure)
                if matches or cancelled():
                    break
            if cancelled():
                self._finish_catalog_searches(catalog_searches, None, timestamp=timestamp)
                return self._cancel(
                    inventory.id,
                    run.id,
                    timestamp,
                    watchdog=watchdog,
                )

        classifications: dict[tuple[str, str], _Classification] = {}

        def resolve(discogs: Sequence[_CatalogCueSearch | None] | None) -> _Resolution | None:
            """Proposals from the catalog answers, with or without Discogs; None if cancelled."""

            resolution_failures: list[Literal["failed_retryable", "failed_terminal"]] = list(
                failures
            )
            album_matches_list: list[WikidataOriginalAlbumMatch] = []
            web_failures = 0
            for index, search in enumerate(catalog_searches):
                matches, error = _merged_catalog_answer(
                    search, None if discogs is None else discogs[index]
                )
                if error is not None:
                    resolution_failures.append(_catalog_failure_kind(error))
                    web_failures += 1
                else:
                    album_matches_list.extend(matches)
            album_matches_list.extend(fallback_matches)
            resolution_failures.extend(fallback_failures)
            catalog_song_albums = _unique_album_matches(album_matches_list)
            album_matches, classification_failures = self._verify_unlinked_web_albums(
                run=run,
                matches=catalog_song_albums,
                recordings=recordings,
                timestamp=timestamp,
                is_cancelled=cancelled,
                classifications=classifications,
            )
            resolution_failures.extend(classification_failures)
            if cancelled():
                return None
            return self._resolve_proposals(
                inventory=inventory,
                recordings=recordings,
                hits=hits,
                album_matches=album_matches,
                catalog_song_albums=catalog_song_albums,
                catalogs_consulted=len(catalog_searches) > web_failures,
                web_failures=web_failures,
                failures=resolution_failures,
                fingerprint_leads=fingerprint_leads,
                filename_cue=filename_cue,
                timestamp=timestamp,
                official_dates=official_dates,
                tagged_live_album=tagged_live_album,
                fingerprint_witnesses=fingerprint_witnesses,
                tagged_live_leads=tagged_live_leads,
            )

        discogs_searches: list[_CatalogCueSearch | None] | None = None
        try:
            resolution = resolve(None)
            if (
                resolution is not None
                and self._discogs_catalog is not None
                and any(search.job is not None for search in catalog_searches)
            ):
                if _discogs_may_add_proof(resolution):
                    discogs_searches = []
                    for search in catalog_searches:
                        discogs_searches.append(
                            self._search_discogs_catalog(search, run=run, is_cancelled=cancelled)
                        )
                        if cancelled():
                            resolution = None
                            break
                    else:
                        resolution = resolve(discogs_searches)
                else:
                    self._report_progress(
                        "MusicBrainz and an independent catalog already prove the original "
                        "album and its length; Discogs was not asked"
                    )
        finally:
            # Every cue's catalog job records the combined answer, whatever happened since.
            self._finish_catalog_searches(catalog_searches, discogs_searches, timestamp=timestamp)
        if resolution is None:
            return self._cancel(
                inventory.id,
                run.id,
                timestamp,
                watchdog=watchdog,
            )
        for message in resolution.progress:
            self._report_progress(message)
        proposals = self._with_release_positions(
            resolution.proposals,
            song_first_releases=resolution.song_first_releases,
            act_ids=dict(resolution.act_ids),
            bonus_alternatives=resolution.bonus_alternatives,
            song_releases=resolution.song_releases,
        )
        # 0.7.79 (part A): the accuracy engine (roadmap items 20-22, application/accuracy_engine).
        # A file whose performer the credit model chose (part B: the artist tag names the song's
        # composer and the fingerprint names one other performer) is left to it, since its tags
        # name the composer rather than the recording's act. A singer-songwriter whose composer tag
        # repeats the artist keeps the engine, also when the fingerprint names several other acts
        # (the credit model then only holds proposals crediting the composer).
        engine_note: str | None = None
        if getattr(self._track_state, "performer_choice", None) is None:
            proposals, engine_note = self._with_accuracy_engine(
                inventory=inventory,
                proposals=proposals,
                recordings=recordings,
                hits=hits,
                fingerprint_id=run.fingerprint_id,
                looked_up=fingerprint_recordings,
                resolution=resolution,
                official_dates=official_dates,
                tagged_live_album=tagged_live_album,
                cancelled=cancelled,
            )
        summary = resolution.summary
        if engine_note and not resolution.proposals and proposals:
            summary = (
                f"Deep Research created {plural(len(proposals), 'duration-checked candidate')} for "
                f"review. {engine_note}"
            )
        elif engine_note:
            summary = f"{summary} {engine_note}"
        # 0.7.79 (part B, roadmap 24, 23): the performer of a composer-credited file, then Discogs
        # release data as proof of an original release MusicBrainz lacks. Both follow the engine,
        # so MusicBrainz's earliest release of the file's version counts as "as early".
        proposals = self._with_credit_model(inventory, proposals)
        proposals, discogs_proposed = self._with_discogs_release_proof(
            inventory, proposals, resolution.discogs_matches, cancelled=cancelled
        )
        # 0.7.91 (rules bp, bs and br): the single a
        # soundtrack's edits leave to the full version, a long version's first release, an edit's
        # B-side parent.
        proposals = self._with_third_set_rulings(inventory, proposals, recordings)
        # 0.7.92 (rule by): a soundtrack original and the
        # act's later acoustic or live re-recording, told apart by fingerprint and length.
        proposals = self._with_fourth_set_rulings(inventory, proposals, recordings)
        # 0.7.94 part B: rules (bz)-(cf):
        # demo albums, score cues, BBC recordings, remix albums, radio edits of a collection's
        # later track, foreign editions, B-sides first on a bonus disc.
        proposals, fifth_notes = self._with_fifth_set_rulings(inventory, proposals, recordings)
        for note in fifth_notes:
            summary = f"{summary} {note}"
        # 0.7.96 part A: rules (da), (dc) and (de): independent debuts, outtakes on remasters,
        # the printed original title.
        proposals, ninth_notes = self._with_ninth_set_rulings(inventory, proposals, recordings)
        for note in ninth_notes:
            summary = f"{summary} {note}"
        # 0.8.x (unreleased, album_choice_fingerprint_edit): an edit the fingerprint names takes
        # its parent album when two catalogs agree on it (application/fingerprint_edit_album).
        proposals, edit_note = self._with_fingerprint_edit_album(
            inventory, proposals, recordings, resolution, run.fingerprint_id
        )
        if edit_note:
            summary = f"{summary} {edit_note}"
        # 0.7.94 part B, A7: an artist album's album artist is the release's own
        # credit, a track's joint credit staying the track artist (album_artist_joint_track_credit).
        if proposals and self._policy.joint_track_credit == "release_credit":
            from beatneat.application.fifth_set_rulings import (
                with_release_credit_album_artists,
            )

            proposals = with_release_credit_album_artists(self, proposals, recordings)
        # 0.7.95, ruling cj: a joint album's album artist is the joint credit.
        if proposals and self._policy.joint_album == "joint_credit":
            from beatneat.application.fifth_set_rulings import with_joint_album_artists

            proposals = with_joint_album_artists(self, proposals, recordings)
        provider_state = resolution.provider_state
        if discogs_proposed:
            summary = (
                "Discogs release data propose the song's original release for Review; "
                "MusicBrainz has no release of it as early."
            )
            if engine_note:
                summary = f"{summary} {engine_note}"
            provider_state = "partial" if provider_state == "no_match" else provider_state
        return self._finish(
            inventory=inventory,
            run_id=run.id,
            proposals=proposals,
            provider_state=provider_state,
            summary=summary,
            provider_unavailable=resolution.provider_unavailable,
            timestamp=timestamp,
            watchdog=watchdog,
        )

    def _with_third_set_rulings(
        self,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        recordings: _Recordings,
    ) -> tuple[CandidateProposal, ...]:
        """0.7.91, rules (bp), (bs) and (br), after the
        accuracy engine: the single a soundtrack's edits leave to the full version leads (bp); a
        long version takes its first release (bs); an edit takes its full take's B-side single
        (br)."""

        policy = self._policy
        for index, proposal in enumerate(proposals[1:], start=1):
            if SOUNDTRACK_EDIT_SINGLE_MARKER in proposal.query_summary:
                proposals = _promoted_first(proposal, (*proposals[:index], *proposals[index + 1 :]))
                break
        if policy.long_version == "first_release":
            proposals = _with_long_version_first_release(
                inventory, proposals, recordings, lp=policy.long_version_lp == "lp"
            )
        if policy.edit_b_side_parent == "b_side_single":
            proposals = _with_edit_b_side_parent(inventory, proposals, recordings)
        return proposals

    def _with_fourth_set_rulings(
        self,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        recordings: _Recordings,
    ) -> tuple[CandidateProposal, ...]:
        """0.7.92, rule (by), after rules (bp)-(br): a song
        first released on a film or television soundtrack and later re-recorded by the act
        acoustic or live for its own album (Black Lab "Keep Myself Awake": the Buffy soundtrack;
        Unplugged, 2011). ``by_recording`` (default): the file's fingerprint (an AcoustID match of
        one recording and not the other) or, failing that, its length (within the tolerance of
        one and not the other) tells which recording it is; the original's soundtrack leads
        (SOUNDTRACK_ORIGINAL_KEPT_MARKER), or the re-recording's own album
        (RERECORDING_OWN_ALBUM_MARKER); when neither tells, every proposal of either recording is
        marked SOUNDTRACK_RERECORDING_UNDECIDED_MARKER (moderate: held). ``soundtrack``: the
        soundtrack leads for both. ``review``: both are marked for Review."""

        if not proposals:
            return proposals
        policy = self._policy
        pair = _soundtrack_rerecording_pair(inventory, recordings)
        if pair is None:
            return proposals
        originals, rerecordings, soundtrack, own_album = pair
        leads = getattr(self._track_state, "fingerprint_leads", None) or frozenset()
        original_ids = {item.recording_id for item in originals}
        rerecording_ids = {item.recording_id for item in rerecordings}
        if policy.soundtrack_rerecording == "review":
            which: str | None = None
        elif policy.soundtrack_rerecording == "soundtrack":
            which = "original"
        else:
            which = _which_take(inventory, originals, rerecordings, leads)
        if which is None:
            marked = tuple(
                replace(
                    proposal,
                    query_summary=_with_marker(
                        proposal.query_summary, SOUNDTRACK_RERECORDING_UNDECIDED_MARKER
                    ),
                )
                if proposal.provider_recording_id in original_ids | rerecording_ids
                or proposal.release_group_id
                in {soundtrack[0].release_group_id, own_album[0].release_group_id}
                else proposal
                for proposal in proposals
            )
            return marked
        if which == "original":
            release, owner = soundtrack
            return _with_release_lead(
                proposals,
                release,
                owner,
                SOUNDTRACK_ORIGINAL_KEPT_MARKER,
                "the soundtrack first released the original recording; the act's later "
                "re-recording takes its own album (Soundtrack original and its re-recording)",
            )
        release, owner = own_album
        return _with_release_lead(
            proposals,
            release,
            owner,
            RERECORDING_OWN_ALBUM_MARKER,
            "the file is the act's later acoustic or live re-recording, first released on this "
            "album (Soundtrack original and its re-recording)",
        )

    def _with_fifth_set_rulings(
        self,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        recordings: _Recordings,
    ) -> tuple[tuple[CandidateProposal, ...], tuple[str, ...]]:
        """0.7.94 part B, rules (bz)-(cf), after rule (by):
        ``application/fifth_set_rulings``. Returns the
        proposals and the run notes the rulings add."""

        if not proposals:
            return proposals, ()
        from beatneat.application.fifth_set_rulings import with_fifth_set_rulings

        return with_fifth_set_rulings(self, inventory, proposals, recordings)

    def _with_fingerprint_edit_album(
        self,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        recordings: _Recordings,
        resolution: _Resolution,
        fingerprint_id: int,
    ) -> tuple[tuple[CandidateProposal, ...], str | None]:
        """0.8.x (unreleased): ``application/fingerprint_edit_album`` under
        ``album_choice_fingerprint_edit``."""

        if not proposals or self._policy.fingerprint_edit != "parent_album":
            return proposals, None
        from beatneat.application.fingerprint_edit_album import (
            with_fingerprint_edit_parent_album,
        )

        with self._session_factory() as session:
            leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
                inventory_record_id=inventory.id, fingerprint_id=fingerprint_id, limit=12
            )
        return with_fingerprint_edit_parent_album(
            inventory=inventory,
            proposals=proposals,
            recordings=[item[0] for item in recordings],
            album_matches=(*resolution.album_matches, *resolution.catalog_song_albums),
            leads=leads,
        )

    def _with_ninth_set_rulings(
        self,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        recordings: _Recordings,
    ) -> tuple[tuple[CandidateProposal, ...], tuple[str, ...]]:
        """0.7.96 part A, rules (da), (dc) and (de), after rules (bz)-(cf):
        ``application/ninth_set_rulings``."""

        if not proposals:
            return proposals, ()
        from beatneat.application.ninth_set_rulings import with_ninth_set_rulings

        return with_ninth_set_rulings(self, inventory, proposals, recordings)

    def _with_twin_decisions(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[tuple[CandidateProposal, ...], str | None]:
        """0.7.94 part B, A2 (``album_choice_twin_decision_lead``,
        ``album_choice_twin_precise_date``): ``twin_decisions.with_twin_decisions``."""

        from beatneat.application.twin_decisions import with_twin_decisions

        return with_twin_decisions(self, inventory, proposals)

    def _fingerprint_identity_check(
        self, inventory: InventoryRecord, cancelled: Callable[[], bool]
    ) -> Any:
        """0.7.94 (A8): ``fingerprint_identity_check.check_fingerprint_identity``; None when off
        or nothing is found (a lookup or read failure checks nothing)."""

        from beatneat.application.fingerprint_identity_check import (
            check_fingerprint_identity,
        )

        try:
            return check_fingerprint_identity(self, inventory, cancelled)
        except (ProviderHttpError, ProviderResponseError, OSError, ValueError):
            return None

    def _with_identity_check(
        self, proposals: tuple[CandidateProposal, ...], *, unavailable: bool
    ) -> tuple[tuple[CandidateProposal, ...], str | None, bool]:
        """0.7.94 part B, A8 (``identity_fingerprint_conflict``): the proposals with
        the identity check's markers and evidence, a run note, and whether the identity is in
        doubt (never verified as it is).

        * conflict (the AcoustID top match names another act's recording): ``hold_for_listen``
          marks every proposal IDENTITY_CONFLICT_FINGERPRINT_MARKER (an identity hold);
          ``fingerprint_identity`` puts the fingerprint identity's proposal first, evidence only;
        * risk (no MusicBrainz recording for the AcoustID match, far from every library copy):
          IDENTITY_RISK_FINGERPRINT_MARKER under ``hold_for_listen``, evidence otherwise;
        * refresh (the stored fingerprint refuted by the match's library copies): the run note
          carries FINGERPRINT_REFRESH_NOTE for the research completion pass;
        * a file fpcalc could not read: UNFINGERPRINTABLE_MARKER under ``hold_for_listen``.
        ``tags`` changes nothing."""

        choice = self._policy.identity_fingerprint_conflict
        if choice == "tags":
            return proposals, None, False
        check = getattr(self._track_state, "identity_check", None)
        hold = choice == "hold_for_listen"
        now = _as_utc(self._now())
        notes: list[str] = []
        markers: list[str] = []
        evidence: list[EvidenceItem] = []
        flagged = False
        conflict = None if check is None else check.conflict
        # 0.7.96 part A, ruling cv: the match's recording runs as long as the file;
        # the length and fingerprint win over the tags (no hold; the fingerprint's song leads).
        length_wins = (
            conflict is not None
            and conflict.length_agrees
            and self._policy.length_fingerprint_identity == "length_and_fingerprint"
        )
        if conflict is not None:
            flagged = True
            text = (
                f"The file's AcoustID top match ({conflict.score:.2f}) is \"{conflict.artist} - "
                f"{conflict.title}\", another act's recording than the tags' \""
                f'{conflict.tag_artist} - {conflict.tag_title}"'
            )
            evidence.append(
                EvidenceItem(
                    source="AcoustID",
                    kind="identity_conflict_fingerprint",
                    supports=False,
                    weight=0.8,
                    summary=f"{text}."[:500],
                    source_url=f"https://musicbrainz.org/recording/{conflict.recording_id}",
                    retrieved_at=now,
                )
            )
            if hold and not length_wins:
                markers.append(IDENTITY_CONFLICT_FINGERPRINT_MARKER)
                notes.append(
                    f"{text}; research looked up the fingerprint's identity first and the "
                    "track waits for a listen under your Fingerprint names another act setting."
                )
            else:
                notes.append(
                    f"{text}; research looked up the fingerprint's identity first"
                    + (
                        ", and the match runs as long as the file: the length and fingerprint "
                        "win over the tags (Length and fingerprint over tags)."
                        if length_wins
                        else "."
                    )
                )
                if length_wins:
                    proposals = tuple(
                        replace(
                            proposal,
                            query_summary=_with_marker(
                                proposal.query_summary, LENGTH_FINGERPRINT_IDENTITY_MARKER
                            ),
                        )
                        if names_song(proposal.title, conflict.title)
                        else proposal
                        for proposal in proposals
                    )
                    if hold and self._policy.rule_conflict_evidence == "record":
                        from beatneat.application.rule_conflicts import (
                            rule_conflict_evidence,
                        )

                        evidence.append(
                            rule_conflict_evidence(
                                rules=("(cv)", "A8"),
                                winner="(cv)",
                                summary=(
                                    "the AcoustID match's length agrees with the file, so the "
                                    "fingerprint's identity leads instead of a listening hold"
                                ),
                                retrieved_at=now,
                            )
                        )
                for index, proposal in enumerate(proposals[1:], start=1):
                    if names_song(proposal.title, conflict.title) and (
                        _artist_similarity(
                            _primary_artist(proposal.artist), _primary_artist(conflict.artist)
                        )
                        >= 0.90
                    ):
                        proposals = _promoted_first(
                            proposal, (*proposals[:index], *proposals[index + 1 :])
                        )
                        break
        risk = None if check is None else check.risk
        if risk is not None:
            flagged = True
            evidence.append(
                EvidenceItem(
                    source="AcoustID",
                    kind="identity_risk_fingerprint",
                    supports=False,
                    weight=0.6,
                    summary=f"{risk}."[:500],
                    source_url=None,
                    retrieved_at=now,
                )
            )
            if hold:
                markers.append(IDENTITY_RISK_FINGERPRINT_MARKER)
            notes.append(risk + (". The track waits for a listen." if hold else "."))
        refresh = None if check is None else check.refresh
        if refresh is not None:
            notes.append(f"{refresh}: {FINGERPRINT_REFRESH_NOTE}.")
        if unavailable:
            flagged = True
            if hold:
                markers.append(UNFINGERPRINTABLE_MARKER)
                notes.append(
                    "fpcalc could not read the file (unfingerprintable): its proposals wait for "
                    "Review."
                )
        if not markers and not evidence:
            return proposals, (" ".join(notes) or None), flagged
        changed = []
        for proposal in proposals:
            summary = proposal.query_summary
            for marker in markers:
                summary = _with_marker(summary, marker)
            changed.append(
                replace(proposal, query_summary=summary, evidence=(*proposal.evidence, *evidence))
            )
        return tuple(changed), (" ".join(notes) or None), flagged

    def _same_take(self, fingerprint: str, copy: ApprovedCopy) -> bool:
        """0.7.97 part A: ruling bu's near match is another mix of the same
        take by the 15-second windows (``window_compare``: ``same_take_other_mix``, or no verdict
        without enough audio); ``other_recording`` and ``edit_or_overlay`` are not. Off: True."""

        session_factory = getattr(self, "_session_factory", None)
        if not self._policy.window_compare or session_factory is None:
            return True
        found = window_class(fingerprint, stored_fingerprint(session_factory, copy.path))
        return found not in {"other_recording", "edit_or_overlay"}

    def _with_stereo_rerecording(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[CandidateProposal, ...]:
        """0.7.97 part A (``stereo_rerecording_signal``): the file is in
        stereo (a side signal within 30 dB of the mid: ``audio/stereo_signal``) while research's
        leading proposal was first released before ``stereo_era_first_year`` (1958): a stereo copy
        of a mono-era hit is a re-recording (the Four Aces; Ned Miller 115065). ``hold`` marks the
        lead STEREO_RERECORDING_HOLD_MARKER (Full Auto holds it for Review, like the identity
        holds), ``report`` STEREO_RERECORDING_NOTE_MARKER (informational); a lead that is itself a
        re-recording, a file with one channel or a file named as a version is left alone."""

        policy = self._policy
        if policy.stereo_rerecording_signal == "off" or not proposals:
            return proposals
        lead = proposals[0]
        year = _proposal_year(lead)
        channels = getattr(inventory, "channels", None)
        if (
            year is None
            or year >= policy.stereo_era_first_year
            or channels != 2
            or _is_rerecording(lead)
            or version_word(inventory.title) is not None
        ):
            return proposals
        from beatneat.audio.stereo_signal import has_real_side_energy, side_to_mid_db

        difference = side_to_mid_db(
            _source_path(inventory), ffmpeg_executable=policy.ffmpeg_executable
        )
        if not has_real_side_energy(difference):
            return proposals
        marker = (
            STEREO_RERECORDING_HOLD_MARKER
            if policy.stereo_rerecording_signal == "hold"
            else STEREO_RERECORDING_NOTE_MARKER
        )
        evidence = EvidenceItem(
            source="BeatNeat audio",
            kind="stereo_rerecording",
            supports=False,
            weight=0.5,
            summary=(
                f"The file is in stereo (side {difference:+.1f} dB against the mid) while "
                f"{lead.album or 'the lead'} was first released in {year}, before stereo records "
                f"({policy.stereo_era_first_year}): a stereo copy of a mono-era hit is a "
                "re-recording under your Stereo re-recordings setting."
            )[:500],
            source_url=None,
            retrieved_at=_as_utc(self._now()),
        )
        marked = replace(
            lead,
            query_summary=_with_marker(lead.query_summary, marker),
            evidence=(*lead.evidence, evidence),
        )
        return (marked, *proposals[1:])

    def _with_near_match_mix(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[tuple[CandidateProposal, ...], str | None]:
        """0.7.92 (rule bu, ``album_choice_near_match_mix``): research's lead is a
        soundtrack or a Various Artists release, and the file's stored fingerprint is close to,
        but does not match, a Library copy of the same song by the same act on the act's own
        album: a Chromaprint bit error over 0.15 and at most 0.30 (``is_near_match``) at a
        similar length (within 8 %). The file is another mix of that album recording (Guns N'
        Roses "Knockin' on Heaven's Door" from Days of Thunder against the Use Your Illusion II
        copy).

        The closest such copy (lowest bit error; approved copies before the Library's other files)
        names the album. ``closest_album`` (default): research's own proposal of that album leads,
        marked NEAR_MATCH_MIX_MARKER; without one, an approved copy's album is proposed first as
        written, marked NEAR_MATCH_MIX_REVIEW_MARKER (moderate: only the copy names it). A copy
        that is not approved names an album only research proposes too. ``review``: the album and
        the soundtrack are both marked for Review. ``own_release`` compares nothing.

        0.7.96 part A, ruling cx (``album_choice_near_match_remix_title``): under
        ``closest_album`` (default) the album version counts even when the album titles it a
        remix (Fuel "Won't Back Down" from Daredevil goes to Natural Selection): the target is
        marked NEAR_MATCH_REMIX_TITLE_MARKER and loses the other-version mark that demoted it;
        ``not_remix`` passes over a remix-titled copy or album version."""

        policy = self._policy
        if policy.near_match_mix == "own_release" or not proposals:
            return proposals, None
        skip_remix = policy.near_match_remix_title == "not_remix"
        fingerprint = getattr(inventory, "fingerprint", None)
        lead = proposals[0]
        if not fingerprint or not _is_soundtrack_or_various_proposal(lead):
            return proposals, None
        local = _local_duration(inventory)
        file_identity = explicit_filename_identity(_source_path(inventory), preserve_variant=True)
        copies = approved_copies(
            self._session_factory,
            inventory_id=inventory.id,
            title=inventory.title,
            duration_seconds=local,
            fingerprint=fingerprint,
            titles=(lead.title, None if file_identity is None else file_identity[1]),
            include_library=True,
            alignment_seconds=self._policy.fingerprint_alignment_seconds,
            containment=self._policy.short_clip_containment,
        )
        near = [
            copy
            for copy in copies
            if not copy.fingerprint_matches
            and is_near_match(copy.bit_error_rate)
            # 0.7.97 part A (fingerprint_window_compare): the 15-second
            # windows must show another mix of the same take, not another recording or an edit
            # (a radio edit is a recording of its own: ruling cm).
            and self._same_take(fingerprint, copy)
            and similar_length(local, copy.duration_seconds)
            and copy.album
            and names_song(copy.title, lead.title)
            and _artist_similarity(_primary_artist(copy.artist), _primary_artist(lead.artist))
            >= 0.90
            and (copy.album_artist or "").casefold() not in {"various artists", "various artist"}
            and not looks_like_soundtrack_title(copy.album)
            and not looks_like_compilation_title(copy.album)
            and not (
                skip_remix
                and (names_remix_version(copy.title) or looks_like_remix_album_title(copy.album))
            )
        ]
        if not near:
            return proposals, None
        copy = min(
            near, key=lambda item: (item.bit_error_rate or 1.0, not item.approved, item.path)
        )
        copy_album = album_title_key(base_album_title(copy.album or ""))
        now = _as_utc(self._now())
        evidence = EvidenceItem(
            source="Approved library copy" if copy.approved else "Library copy",
            kind="library_fingerprint_near_match",
            supports=True,
            weight=0.6,
            summary=(
                f"The file's fingerprint is close to, not a match of, the "
                f'{"approved" if copy.approved else "Library"} copy "{copy.path}" ({copy.artist} '
                f"- {copy.title}, {copy.album}): {copy.fingerprint_note()}, another mix of that "
                "album recording (Soundtrack mix close to the album version)."
            )[:500],
            source_url=None,
            retrieved_at=now,
        )
        target_index = next(
            (
                index
                for index, proposal in enumerate(proposals[1:], start=1)
                if proposal.album
                and not _is_soundtrack_or_compilation_proposal(proposal)
                and (
                    (copy.release_group_id and proposal.release_group_id == copy.release_group_id)
                    or album_title_key(base_album_title(proposal.album)) == copy_album
                )
                and _artist_similarity(
                    _primary_artist(proposal.artist), _primary_artist(copy.artist)
                )
                >= 0.90
                and not (skip_remix and names_remix_version(proposal.title))
            ),
            None,
        )
        rest: tuple[CandidateProposal, ...]
        if target_index is not None:
            target = replace(
                proposals[target_index], evidence=(*proposals[target_index].evidence, evidence)
            )
            rest = (*proposals[:target_index], *proposals[target_index + 1 :])
            built = False
        elif copy.approved:
            target = _near_match_copy_proposal(copy, lead, now, evidence)
            rest = proposals
            built = True
        else:
            return proposals, None
        if policy.near_match_mix == "review":
            marked_target = replace(
                target,
                query_summary=_with_marker(target.query_summary, NEAR_MATCH_MIX_REVIEW_MARKER),
            )
            marked_rest = tuple(
                replace(
                    proposal,
                    query_summary=_with_marker(
                        proposal.query_summary, NEAR_MATCH_MIX_REVIEW_MARKER
                    ),
                )
                if index == 0
                else proposal
                for index, proposal in enumerate(rest)
            )
            ordered = (marked_rest[0], marked_target, *marked_rest[1:])
            return tuple(
                replace(proposal, rank=rank) for rank, proposal in enumerate(ordered, start=1)
            ), (
                f'The fingerprint is close to the copy "{copy.path}" on {copy.album}; the album '
                "and the soundtrack wait for Review under your Soundtrack mix close to the "
                "album version setting."
            )
        marker = NEAR_MATCH_MIX_REVIEW_MARKER if built else NEAR_MATCH_MIX_MARKER
        promoted = replace(target, query_summary=_with_marker(target.query_summary, marker))
        if names_remix_version(copy.title) or names_remix_version(target.title):
            # Ruling cx: the album titles its version a remix; the closest version still counts.
            promoted = replace(
                promoted,
                query_summary=_with_marker(
                    _without_marker(promoted.query_summary, OTHER_VERSION_MARKER),
                    NEAR_MATCH_REMIX_TITLE_MARKER,
                ),
            )
        return _promoted_first(promoted, rest), (
            f"The fingerprint is close to (bit error {copy.bit_error_rate or 0:.2f}) the copy "
            f'"{copy.path}" on {copy.album}: the soundtrack copy is another mix of that album '
            "recording and takes the album (Soundtrack mix close to the album version)."
        )

    def _with_hits_compilation_guard(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[tuple[CandidateProposal, ...], str | None]:
        """0.7.92 (the fourth guard of the agreement shortcut): research's lead is
        a Various Artists hits, budget or reissue compilation (no soundtrack, a hits or series
        title: ``is_hits_compilation_title``) dated after the song: after the file's tag year or
        chart folder's year, after the decade its own title names, or after another proposal of
        the same song by the act. The 2001 "Pure 80's" for a 1980s single. Such a lead is marked
        HITS_COMPILATION_LEAD_MARKER (moderate): no agreement settles it (the file's tags agreeing,
        an approved copy, a written twin, Full Auto's proof of a VA original), and an earlier
        proposal of the song by the act leads instead when research has one."""

        if not proposals:
            return proposals, None
        lead = proposals[0]
        if not _is_later_hits_compilation(lead, inventory, proposals[1:]):
            return proposals, None
        marked = replace(
            lead, query_summary=_with_marker(lead.query_summary, HITS_COMPILATION_LEAD_MARKER)
        )
        lead_year = _proposal_year(lead) or 9999
        earlier = next(
            (
                index
                for index, other in enumerate(proposals[1:], start=1)
                if other.album
                and not _is_soundtrack_or_compilation_proposal(other)
                and (_proposal_year(other) or 9999) < lead_year
                and _is_same_song_by(
                    other.title, other.artist, song=lead.title, song_artist=lead.artist
                )
            ),
            None,
        )
        note = (
            f'"{lead.album}" is a later Various Artists hits, budget or reissue compilation; no '
            "agreement of tags, copies or twins settles it as the album."
        )
        if earlier is None:
            return (marked, *proposals[1:]), note
        rest = (marked, *proposals[1:earlier], *proposals[earlier + 1 :])
        return _promoted_first(proposals[earlier], rest), note

    def _with_accuracy_engine(
        self,
        *,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        hits: Mapping[str, tuple[MusicBrainzSearchHit, TrackCue, float]],
        fingerprint_id: int,
        looked_up: Mapping[str, MusicBrainzRecording],
        resolution: _Resolution,
        official_dates: Mapping[str, tuple[str, str]] | None,
        tagged_live_album: bool,
        cancelled: Callable[[], bool],
    ) -> tuple[tuple[CandidateProposal, ...], str | None]:
        """The accuracy engine of 0.7.79 (part A; ``application/accuracy_engine.py``).

        Reads the song's recordings research did not open (the fingerprint's and the search's
        matching hits: cached ones always, at most ``album_choice_earliest_release_lookups``
        requested, and only while research's first proposal is missing, flagged or not the
        fingerprint's recording), keeps the file's own version and ranks its releases with the
        same album-choice rules. Returns the proposals, with the engine's choice leading when it
        should (``accuracy_engine.decide``), and a sentence for the run summary when it changed
        anything. Every Deep Research proposal carries ACCURACY_ENGINE_POLICY_MARKER.
        """

        from beatneat.application import accuracy_engine as engine

        policy = self._policy
        if (
            policy.earliest_release == "research_order"
            and policy.negative_marker_routing == "flagged_only"
            and policy.version_identity == "research_order"
        ) or cancelled():
            return engine.with_engine_stamp(proposals), None
        opened = {recording.recording_id: recording for recording, _c, _h, _s in recordings}
        with self._session_factory() as session:
            leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
                inventory_record_id=inventory.id, fingerprint_id=fingerprint_id, limit=12
            )
        scores = dict(leads)
        shown = engine.review_leader(proposals)
        lookups_left = (
            policy.earliest_release_lookups
            if shown is None
            or engine.routing_severity(shown) > 0
            or (bool(leads) and (shown.provider_recording_id or "") not in scores)
            else 0
        )
        cached_reader = getattr(self._musicbrainz, "cached_recording", None)

        def read(recording_id: str) -> MusicBrainzRecording | None:
            nonlocal lookups_left
            found = opened.get(recording_id) or looked_up.get(recording_id)
            if found is None and callable(cached_reader):
                try:
                    cached = cached_reader(recording_id)
                except (ProviderResponseError, ValueError):
                    cached = None
                if isinstance(cached, MusicBrainzRecording):
                    found = self._with_alias_credited_releases(cached)
            if found is None and lookups_left > 0 and not cancelled():
                lookups_left -= 1
                try:
                    found = self._with_alias_credited_releases(
                        self._musicbrainz_call(
                            self._musicbrainz.recording, recording_id, is_cancelled=cancelled
                        )
                    )
                except (ProviderHttpError, ProviderResponseError, ValueError):
                    found = None
            return found

        identity = engine.FileIdentity.of(inventory)
        local_seconds = _local_duration(inventory)
        candidates: list[tuple[MusicBrainzRecording, engine.MemberSource, float | None]] = [
            (recording, "opened", scores.get(recording.recording_id))
            for recording in opened.values()
        ]
        for recording_id, score in leads:
            recording = read(recording_id)
            if recording is not None:
                candidates.append((recording, "fingerprint", score))
        for hit, _cue, _score in sorted(hits.values(), key=lambda item: -item[2]):
            if (
                hit.recording_id in opened
                or hit.recording_id in scores
                or not identity.hit_may_agree(hit.title, hit.artist_credit)
                or _duration_materially_conflicts(local_seconds, hit.duration_ms)
            ):
                continue
            recording = read(hit.recording_id)
            if recording is not None:
                candidates.append((recording, "search", None))
        pool = engine.build_pool(inventory, candidates)
        group = engine.version_group(inventory, pool, policy)
        if group is None:
            return engine.with_engine_stamp(proposals), None
        # For part B's Discogs release proof: the year the file's own recording was first released.
        self._track_state.engine_own_year = engine.own_original_year(group)
        ranked_inventory = engine.resolved_inventory(inventory, group)
        by_id = {item[0].recording_id: item for item in recordings}
        group_recordings: list[
            tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]
        ] = []
        for member in group.members:
            existing = by_id.get(member.recording.recording_id)
            if existing is not None:
                group_recordings.append(existing)
                continue
            recording = member.recording
            song, act = identity.cue_for(member.identity)
            cue = TrackCue(song or recording.title, act, engine.EARLIEST_RELEASE_LEAD_SOURCE)
            hit = MusicBrainzSearchHit(
                recording_id=recording.recording_id,
                title=recording.title,
                artist_credit=recording.artist_credit,
                duration_ms=recording.duration_ms,
                score=min(1.0, max(0.0, member.fingerprint_score or 0.9)),
                retrieved_at=recording.retrieved_at,
                from_cache=recording.from_cache,
                artist_identities=recording.artist_identities,
                original_album_hint=has_original_album_context(
                    recording.releases, recording_artist=recording.artist_credit
                ),
            )
            group_recordings.append((recording, cue, hit, _deep_score(ranked_inventory, cue, hit)))
        # Catalog tracks of another length are another version (item 22).
        album_matches = engine.matches_of_version(
            resolution.album_matches, inventory, group, policy
        )
        catalog_song_albums = engine.matches_of_version(
            resolution.catalog_song_albums, inventory, group, policy
        )
        matches = (*album_matches, *catalog_song_albums)
        resolved = self._ranked_proposals(
            ranked_inventory,
            group_recordings,
            album_matches,
            catalogs_consulted=resolution.catalogs_consulted,
            catalog_song_albums=catalog_song_albums,
            fingerprint_leads=group.own_ids,
            search_hits=tuple(hits.values()),
            official_dates=official_dates,
            tagged_live_album=tagged_live_album,
            reuse_saved=False,
        )
        resolved = self._with_release_positions(
            resolved,
            song_first_releases=_song_first_releases(group_recordings),
            act_ids=_act_ids(group_recordings),
            bonus_alternatives=self._bonus_alternatives(
                ranked_inventory, group_recordings, resolved, matches
            ),
            song_releases=_song_release_index(group_recordings),
        )
        decision = engine.decide(
            inventory,
            proposals,
            resolved,
            group,
            policy,
            opened=opened,
            now=_as_utc(self._now()),
            maximum=self._maximum_candidates,
        )
        note = engine.decision_note(decision)
        if note:
            self._report_progress(note)
        return engine.with_engine_stamp(decision.proposals), note

    def _resolve_proposals(
        self,
        *,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        hits: dict[str, tuple[MusicBrainzSearchHit, TrackCue, float]],
        album_matches: tuple[WikidataOriginalAlbumMatch, ...],
        catalog_song_albums: tuple[WikidataOriginalAlbumMatch, ...],
        catalogs_consulted: bool,
        web_failures: int,
        failures: list[Literal["failed_retryable", "failed_terminal"]],
        fingerprint_leads: frozenset[str],
        filename_cue: TrackCue | None,
        timestamp: datetime,
        official_dates: Mapping[str, tuple[str, str]] | None = None,
        tagged_live_album: bool = False,
        fingerprint_witnesses: Sequence[MusicBrainzRecording] = (),
        tagged_live_leads: frozenset[str] | None = None,
    ) -> _Resolution:
        """Rank proposals and apply the review-only fallbacks, without release positions.

        ``official_dates`` are the groups research dated by their earliest official release:
        group -> (MusicBrainz's date, the official date) (0.7.32). ``tagged_live_album``: the
        file's own album is a live release of its act (``_tagged_album_is_live``, 0.7.33).
        ``fingerprint_witnesses``: recordings the file's fingerprint names that carry the song on
        an album of the act (``_add_fingerprint_album_witnesses``, 0.7.34).
        ``tagged_live_leads``: the fingerprint leads that still confirm a proposal against the
        tagged live album (``_tagged_live_fingerprint_leads``, 0.7.35); None: every lead.
        """

        progress: list[str] = []
        proposals = self._ranked_proposals(
            inventory,
            recordings,
            album_matches,
            catalogs_consulted=catalogs_consulted,
            catalog_song_albums=catalog_song_albums,
            fingerprint_leads=fingerprint_leads,
            search_hits=tuple(hits.values()),
            official_dates=official_dates,
            tagged_live_album=tagged_live_album,
            fingerprint_witnesses=fingerprint_witnesses,
            tagged_live_leads=tagged_live_leads,
        )
        # Conflicts are removed per recording/release before ranking. A later album's
        # soundtrack conflict must not suppress an earlier, unconflicted studio proposal.
        soundtrack_debut_guard = not proposals and _has_current_soundtrack_debut_conflict(
            inventory, recordings
        )
        filename_fallback = None
        filename_album_match = (
            None if filename_cue is None else _filename_album_match(filename_cue, album_matches)
        )
        provider_agrees_with_filename = bool(
            filename_cue is not None
            and any(
                assess_filename_proposal(
                    inventory.path,
                    title=proposal.title,
                    artist=proposal.artist,
                ).agrees
                for proposal in proposals
            )
        )
        if (
            filename_cue is not None
            and not soundtrack_debut_guard
            and "failed_retryable" not in failures
            and filename_album_match is not None
            and (not proposals or not provider_agrees_with_filename)
        ):
            filename_fallback = _filename_fallback_proposal(
                inventory=inventory,
                cue=filename_cue,
                hits=tuple(hits.values()),
                album_matches=album_matches,
                timestamp=timestamp,
                featured_artist_policy=self._featured_artist_policy,
                featured_artist_join_style=self._featured_artist_join_style,
            )
            proposals = (filename_fallback,)
            progress.append(
                "Provider identity did not agree with independently resolved filename evidence; "
                "the filename-backed candidate is ready for Review"
            )
        catalog_fallback = None
        if not proposals and not soundtrack_debut_guard and "failed_retryable" not in failures:
            catalog_fallback = _catalog_fallback_proposal(
                inventory=inventory,
                matches=catalog_song_albums,
                timestamp=timestamp,
                featured_artist_policy=self._featured_artist_policy,
                featured_artist_join_style=self._featured_artist_join_style,
            )
            if catalog_fallback is not None:
                proposals = (catalog_fallback,)
                progress.append(
                    "MusicBrainz knows no album for this recording; independent catalogs name "
                    "one, ready for Review"
                )
        provider_state = (
            "partial"
            if failures or filename_fallback is not None or catalog_fallback is not None
            else ("completed" if hits else "no_match")
        )
        provider_unavailable = False
        if catalog_fallback is not None:
            summary = (
                "Catalog-only original album proposed after MusicBrainz research found no "
                "matching recording; human Review is required."
            )
        elif filename_fallback is not None:
            duration_supported = filename_fallback.provider.startswith("Filename + duration")
            summary = (
                "Duration-supported filename identification created after provider recording "
                "alternatives failed to agree with the explicit artist-title cue; human Review "
                "is required."
                if duration_supported
                else (
                    "Filename-only identification created at low confidence after provider "
                    "recording alternatives failed to agree with the explicit artist-title cue; "
                    "human Review is required."
                )
            )
        elif soundtrack_debut_guard:
            summary = (
                "Exact-recording chronology proves a soundtrack album predates the "
                "available artist-album proposal. Release fields were preserved for human Review."
            )
        elif proposals:
            summary = (
                f"Deep Research created {plural(len(proposals), 'duration-checked candidate')}"
                " for review."
            )
        elif "failed_retryable" in failures:
            provider_unavailable = True
            summary = (
                "Deep Research is incomplete because a provider is temporarily unavailable; "
                f"retained {plural(len(album_matches), 'catalog result')}"
                ". Deferred provider jobs remain "
                "queued for recovery; this is not an exhausted negative match."
            )
        else:
            summary = (
                "Deep Research exhausted filename, tag, recording, and duration evidence "
                "without a sufficiently reliable match."
            )
        return _Resolution(
            proposals=proposals,
            provider_state=provider_state,
            summary=summary,
            provider_unavailable=provider_unavailable,
            progress=tuple(progress),
            web_failures=web_failures,
            fallback_used=bool(
                filename_fallback is not None
                or catalog_fallback is not None
                or soundtrack_debut_guard
            ),
            filename_disagrees=filename_cue is not None and not provider_agrees_with_filename,
            song_first_releases=_song_first_releases(recordings),
            act_ids=tuple(_act_ids(recordings).items()),
            bonus_alternatives=self._bonus_alternatives(
                inventory, recordings, proposals, (*album_matches, *catalog_song_albums)
            ),
            album_matches=album_matches,
            catalog_song_albums=catalog_song_albums,
            catalogs_consulted=catalogs_consulted,
            discogs_matches=tuple(
                match for match in catalog_song_albums if match.provider_key == "discogs"
            ),
            song_releases=_song_release_index(recordings),
        )

    def _bonus_alternatives(
        self,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        proposals: Sequence[CandidateProposal],
        album_matches: tuple[WikidataOriginalAlbumMatch, ...],
    ) -> tuple[CandidateProposal, ...]:
        """The song's VA originals, in case the leading album is only a bonus track (0.7.73).

        Only when ``album_choice_bonus_track_album=not_counted`` and a leading proposal followed a
        soundtrack or compilation debut; the release positions decide whether the album is a
        bonus track (``_without_bonus_only_album``).
        """

        policy = self._policy
        if policy.bonus_track_album != "not_counted" or not any(
            SOUNDTRACK_DEBUT_MARKER in item.query_summary
            or EARLIER_COMPILATION_DEBUT_MARKER in item.query_summary
            for item in proposals[:_MAXIMUM_POSITION_LOOKUPS]
        ):
            return ()
        return tuple(
            _ranked_proposal(proposal, 1, 0.0)
            for _score, _rank, proposal in _va_original_candidates(
                inventory,
                _with_artist_soundtracks(inventory, recordings, policy),
                album_matches=album_matches,
                featured_artist_policy=self._featured_artist_policy,
                featured_artist_join_style=self._featured_artist_join_style,
                policy=policy,
            )
        )

    def _search_original_album_catalogs(
        self,
        *,
        run: IdentificationRunRecord,
        cue: TrackCue,
        timestamp: datetime,
        is_cancelled: Callable[[], bool],
    ) -> _CatalogCueSearch:
        """Open this cue's catalog lookup job and ask the established catalogs.

        The job stays open until ``_finish_catalog_searches`` records the combined answer, so
        a later Discogs search for the same cue is part of the same job (as it was before
        Discogs became conditional).
        """

        provider = self._original_album_web
        if provider is None or cue.artist is None:
            return _CatalogCueSearch(cue=cue, job=None)
        # 0.7.29: the whole cue names the job. A cut to 128 characters made the "current tags"
        # and "resolved MusicBrainz recording identity" cues of Prince of Egypt "Humanity"
        # (29 performers) one job, which closing twice made the whole batch fail.
        identity = provider_lookup_identity(cue.artist, cue.title)
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            job = work.enqueue_provider_lookup(
                fingerprint_id=run.fingerprint_id,
                identification_run_id=run.id,
                provider="original-album-catalog",
                lookup_kind="original_album_search",
                lookup_identity=identity,
                request_summary=(f"Structured original-album catalog search from {cue.source}"),
                now=timestamp,
            )
            work.mark_provider_lookup_running(
                job.id,
                attempt_id=job.attempt_id,
                identification_run_id=run.id,
                now=timestamp,
            )
            session.commit()
        self._report_progress(f"Deep Research web album search: {cue.artist} - {cue.title}")
        search = _CatalogCueSearch(cue=cue, job=job)
        try:
            search.matches = provider.search_original_albums(
                title=cue.title,
                artist=cue.artist,
                limit=5,
                is_cancelled=is_cancelled,
            )
        except (ProviderHttpError, ProviderResponseError, ValueError) as error:
            search.error = error
            return search
        self._store_catalog_matches(run, job, search.matches)
        return search

    def _search_discogs_catalog(
        self,
        search: _CatalogCueSearch,
        *,
        run: IdentificationRunRecord,
        is_cancelled: Callable[[], bool],
    ) -> _CatalogCueSearch | None:
        """Ask Discogs for a cue the established catalogs were already asked about."""

        provider = self._discogs_catalog
        cue = search.cue
        artist = cue.artist
        if provider is None or search.job is None or artist is None:
            return None
        self._report_progress(f"Deep Research Discogs album search: {artist} - {cue.title}")
        result = _CatalogCueSearch(cue=cue, job=search.job)
        try:
            result.matches = _unique_catalog_results(
                provider.search_original_albums(
                    title=cue.title,
                    artist=artist,
                    limit=5,
                    is_cancelled=is_cancelled,
                )
            )
        except (ProviderHttpError, ProviderResponseError, ValueError) as error:
            result.error = error
            return result
        self._store_catalog_matches(run, search.job, result.matches)
        return result

    def _store_catalog_matches(
        self,
        run: IdentificationRunRecord,
        job: ProviderLookupJobRecord,
        matches: tuple[WikidataOriginalAlbumMatch, ...],
    ) -> None:
        if not matches:
            return
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            for match in matches:
                work.store_provider_result(
                    identification_run_id=run.id,
                    provider_lookup_job_id=job.id,
                    provider=match.provider_key,
                    result_kind="original_album_match",
                    external_id=f"{match.song_entity_id}:{match.album_entity_id}",
                    payload={
                        "song_entity_id": match.song_entity_id,
                        "title": match.title,
                        "artist": match.artist,
                        "album_entity_id": match.album_entity_id,
                        "album": match.album,
                        "musicbrainz_release_group_id": (match.musicbrainz_release_group_id),
                        "release_date": match.release_date,
                        "genre": match.genre,
                        "composer": match.composer,
                        "producer": match.producer,
                        "publisher": match.publisher,
                        "source_url": match.source_url,
                        "provider_name": match.provider_name,
                        "duration_ms": match.duration_ms,
                        "collection_verified": match.collection_verified,
                        "album_kind": match.album_kind,
                        "performer_album_verified": match.performer_album_verified,
                        "musicbrainz_classification_verified": (
                            match.musicbrainz_classification_verified
                        ),
                    },
                    from_cache=match.from_cache,
                    retrieved_at=match.retrieved_at,
                )
            session.commit()

    def _finish_catalog_searches(
        self,
        searches: Sequence[_CatalogCueSearch],
        discogs: Sequence[_CatalogCueSearch | None] | None,
        *,
        timestamp: datetime,
    ) -> None:
        """Close each cue's catalog job with the combined answer of every catalog asked."""

        for index, search in enumerate(searches):
            if search.job is None:
                continue
            extra = None if discogs is None or index >= len(discogs) else discogs[index]
            matches, error = _merged_catalog_answer(search, extra)
            if error is None:
                with self._session_factory() as session:
                    IdentificationWorkRepository(session).finish_provider_lookup(
                        search.job.id,
                        attempt_id=search.job.attempt_id,
                        status="succeeded" if matches else "no_match",
                        now=timestamp,
                    )
                    session.commit()
                continue
            if isinstance(error, ProviderHttpError):
                self._finish_job(
                    search.job,
                    status=_catalog_failure_kind(error),
                    timestamp=timestamp,
                    error=provider_http_error_summary(
                        "Structured album catalogs", "original-album search", error
                    ),
                    http_status=error.status,
                )
            else:
                self._finish_job(
                    search.job,
                    status="failed_terminal",
                    timestamp=timestamp,
                    error="A structured catalog returned an invalid original-album response.",
                )

    def _finish_job(
        self,
        job: ProviderLookupJobRecord,
        *,
        status: Literal["failed_retryable", "failed_terminal"],
        timestamp: datetime,
        error: str,
        http_status: int | None = None,
    ) -> None:
        del timestamp
        with self._session_factory() as session:
            IdentificationWorkRepository(session).finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status=status,
                error=error,
                http_status=http_status,
                now=_as_utc(self._now()),
            )
            session.commit()

    def _research_musicbrainz_release_group(
        self,
        *,
        run: IdentificationRunRecord,
        cue: TrackCue,
        timestamp: datetime,
        is_cancelled: Callable[[], bool],
    ) -> tuple[
        tuple[WikidataOriginalAlbumMatch, ...],
        Literal["failed_retryable", "failed_terminal"] | None,
    ]:
        """Find an exact song-titled Single/EP for later Album classification.

        The release-group search used here is intentionally only a chronology fallback. A
        song-titled Single or EP does not prove an originating Album and must pass through the
        primary-Album classifier before it can become release or artwork authority.
        """

        searcher = getattr(self._musicbrainz, "search_single_release_group_ids", None)
        search_argument = "title"
        if not callable(searcher):
            searcher = getattr(self._musicbrainz, "search_release_group_ids", None)
            search_argument = "album"
        if cue.artist is None or not callable(searcher):
            return (), None
        identity = provider_lookup_identity(cue.artist, cue.title)
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            job = work.enqueue_provider_lookup(
                fingerprint_id=run.fingerprint_id,
                identification_run_id=run.id,
                provider="musicbrainz",
                lookup_kind="single_release_group_search",
                lookup_identity=identity,
                request_summary="Exact artist/song Single/EP release-group fallback",
                now=timestamp,
            )
            work.mark_provider_lookup_running(
                job.id,
                attempt_id=job.attempt_id,
                identification_run_id=run.id,
                now=timestamp,
            )
            session.commit()
        try:
            self._report_progress(f"Deep Research exact release search: {cue.artist} - {cue.title}")
            raw_group_ids = self._musicbrainz_call(
                searcher,
                artist=cue.artist,
                limit=10,
                is_cancelled=is_cancelled,
                **{search_argument: cue.title},
            )
            group_ids = tuple(
                group_id
                for group_id in raw_group_ids
                if isinstance(group_id, str) and group_id.strip()
            )[:3]
        except ProviderHttpError as error:
            failure: Literal["failed_retryable", "failed_terminal"] = (
                "failed_retryable" if error.retryable else "failed_terminal"
            )
            self._finish_job(
                job,
                status=failure,
                timestamp=timestamp,
                error=provider_http_error_summary("MusicBrainz", "release-group search", error),
                http_status=error.status,
            )
            return (), failure
        except (ProviderResponseError, TypeError, ValueError):
            self._finish_job(
                job,
                status="failed_terminal",
                timestamp=timestamp,
                error="MusicBrainz returned invalid exact release-group evidence.",
            )
            return (), "failed_terminal"

        matches = tuple(
            WikidataOriginalAlbumMatch(
                song_entity_id=f"musicbrainz-title:{group_id}",
                title=cue.title,
                artist=cue.artist,
                album_entity_id=f"musicbrainz-release-group:{group_id}",
                album=cue.title,
                musicbrainz_release_group_id=group_id,
                retrieved_at=timestamp,
                from_cache=False,
                provider_key="musicbrainz-single",
                provider_name="MusicBrainz exact Single/EP search",
                provider_url=f"https://musicbrainz.org/release-group/{group_id}",
            )
            for group_id in group_ids
        )
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            for match in matches:
                work.store_provider_result(
                    identification_run_id=run.id,
                    provider_lookup_job_id=job.id,
                    provider="musicbrainz",
                    result_kind="single_release_group_match",
                    external_id=match.musicbrainz_release_group_id or match.album_entity_id,
                    payload={
                        "title": match.title,
                        "artist": match.artist,
                        "album": match.album,
                        "musicbrainz_release_group_id": match.musicbrainz_release_group_id,
                        "source_url": match.source_url,
                    },
                    from_cache=match.from_cache,
                    retrieved_at=match.retrieved_at,
                )
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="succeeded" if matches else "no_match",
                now=timestamp,
            )
            session.commit()
        return matches, None

    def _song_on_original_tracklist(
        self, recording: MusicBrainzRecording, release: MusicBrainzRelease
    ) -> bool:
        """Whether the album's original-era edition itself lists this song.

        Only consulted when the recording reaches the album solely through much later reissue
        editions, the case the late-edition rule rejects. Results are cached per album group.
        """

        first_year = _year_prefix(release.release_group_first_release_date)
        if (
            release.release_group_id is None
            or first_year is None
            or not (recording_only_on_late_editions(release, releases=recording.releases))
        ):
            return False
        titles = self._original_tracklist_titles(release.release_group_id, first_year)
        return any(_titles_name_same_song(title, recording.title) for title in titles)

    def _original_tracklist_lacks_song(
        self, recording: MusicBrainzRecording, release: MusicBrainzRelease
    ) -> bool:
        """The album's original-era tracklist is known and does not list the song (0.7.84,
        ruling p); False when the tracklist is unknown."""

        first_year = _year_prefix(release.release_group_first_release_date)
        if release.release_group_id is None or first_year is None:
            return False
        titles = self._original_tracklist_titles(release.release_group_id, first_year)
        return bool(titles) and not any(
            _titles_name_same_song(title, recording.title) for title in titles
        )

    def _original_tracklist_lacks_title(self, group_id: str, first_year: int, title: str) -> bool:
        """The album group's original-era tracklist is known and does not list the song (0.7.84,
        ruling p, a later edition's lift); False when the tracklist is unknown."""

        titles = self._original_tracklist_titles(group_id, first_year)
        return bool(titles) and not any(_titles_name_same_song(item, title) for item in titles)

    def _original_tracklist_titles(self, group_id: str, first_year: int) -> tuple[str, ...]:
        """Cached original-era track titles of an album group; empty when unknown."""

        fetch = getattr(self._musicbrainz, "original_edition_track_titles", None)
        if not callable(fetch):
            return ()
        cache = getattr(self, "_original_tracklists", None)
        if cache is None:
            cache = self._original_tracklists = {}
        key = (group_id, first_year)
        titles = cache.get(key)
        if titles is None:
            watchdog = getattr(self, "_active_watchdog", None)
            call = getattr(self, "_musicbrainz_call", None)
            try:
                titles = tuple(
                    (call or (lambda method, *args, **kwargs: method(*args, **kwargs)))(
                        fetch,
                        group_id,
                        first_release_year=first_year,
                        is_cancelled=None if watchdog is None else watchdog.cancellation(),
                    )
                )
            except (ProviderHttpError, ProviderResponseError, ValueError):
                titles = ()
            cache[key] = titles
        return titles

    def _catalog_album_tracklist_status(
        self,
        inventory: InventoryRecord,
        recording: MusicBrainzRecording | None,
        match: WikidataOriginalAlbumMatch,
    ) -> Literal["proven", "absent", "unknown"]:
        """Whether a catalog-named album's original-era tracklist carries this song.

        Stores file later collections under an original album's title and backdate them
        (Apple "There Goes My Everything", 1966-01-01, holding Jack Greene's 1969 "Statue of
        a Fool"). Once the named album resolves to a MusicBrainz group, that group's own
        original editions settle it. An empty or short tracklist proves nothing.
        """

        group_id = match.musicbrainz_release_group_id
        first_year = _year_prefix(match.musicbrainz_first_release_date or match.release_date)
        if group_id is None or first_year is None:
            return "unknown"
        titles = self._original_tracklist_titles(group_id, first_year)
        if len(titles) < _MINIMUM_TRACKLIST_FOR_ABSENCE:
            return "unknown"
        names = _song_title_variants(inventory, recording, match)
        if any(_titles_name_same_song(title, name) for title in titles for name in names):
            return "proven"
        return "absent"

    def _add_fingerprint_leads(
        self,
        *,
        inventory: InventoryRecord,
        fingerprint_id: int,
        hits: dict[str, tuple[MusicBrainzSearchHit, TrackCue, float]],
        cancelled: Callable[[], bool],
        looked_up: dict[str, MusicBrainzRecording] | None = None,
    ) -> frozenset[str]:
        """Add the recordings the file's AcoustID fingerprint names, when they agree with it.

        The fingerprint identifies an exact recording, which text search often cannot reach
        among dozens of same-title compilation copies and covers. A lead counts only when its
        MusicBrainz title and artist agree with the named local identity and its length does
        not conflict; AcoustID also returns mislinks (another song sharing the fingerprint),
        which are ignored. Leads still pass every identity, duration and release gate.
        ``looked_up`` collects every recording read here, agreeing or not (0.7.34).
        """

        with self._session_factory() as session:
            leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
                inventory_record_id=inventory.id,
                fingerprint_id=fingerprint_id,
                limit=max(12, self._maximum_fingerprint_lead_lookups),
            )
        if not leads:
            return frozenset()
        cue = TrackCue(
            inventory.title or "", _primary_artist(inventory.artist), FINGERPRINT_LEAD_SOURCE
        )
        accepted: list[str] = []
        lookups = 0
        # 0.7.79 (roadmap 24): the fingerprint's recordings credited to another act, for the
        # credit model when the artist tag names the song's composer.
        disagreeing: dict[str, tuple[RecordingCredit, MusicBrainzRecording | None]] = {}
        # ... and those the tags agree with (a singer-songwriter's own recording keeps his tag).
        agreeing: dict[str, RecordingCredit] = {}
        for recording_id, score in leads:
            if cancelled() or len(accepted) >= self._maximum_fingerprint_leads:
                break
            existing = hits.get(recording_id)
            if existing is not None:
                if _research_identity_agrees(
                    inventory, title=existing[0].title, artist=existing[0].artist_credit
                ):
                    accepted.append(recording_id)
                    agreeing[recording_id] = RecordingCredit(
                        recording_id,
                        existing[0].title,
                        existing[0].artist_credit,
                        existing[0].duration_ms,
                        score,
                    )
                else:
                    disagreeing[recording_id] = (
                        RecordingCredit(
                            recording_id,
                            existing[0].title,
                            existing[0].artist_credit,
                            existing[0].duration_ms,
                            score,
                        ),
                        None,
                    )
                continue
            if lookups >= self._maximum_fingerprint_lead_lookups:
                continue
            lookups += 1
            try:
                recording = self._with_alias_credited_releases(
                    self._musicbrainz_call(
                        self._musicbrainz.recording, recording_id, is_cancelled=cancelled
                    )
                )
            except (ProviderHttpError, ProviderResponseError, ValueError):
                continue
            if looked_up is not None:
                looked_up[recording.recording_id] = recording
            if not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            ) or _duration_materially_conflicts(_local_duration(inventory), recording.duration_ms):
                disagreeing[recording.recording_id] = (
                    RecordingCredit(
                        recording.recording_id,
                        recording.title,
                        recording.artist_credit,
                        recording.duration_ms,
                        score,
                    ),
                    recording,
                )
                continue
            hit = MusicBrainzSearchHit(
                recording_id=recording.recording_id,
                title=recording.title,
                artist_credit=recording.artist_credit,
                duration_ms=recording.duration_ms,
                score=min(1.0, max(0.0, score)),
                retrieved_at=recording.retrieved_at,
                from_cache=recording.from_cache,
                artist_identities=recording.artist_identities,
                original_album_hint=has_original_album_context(
                    recording.releases, recording_artist=recording.artist_credit
                ),
            )
            hits[recording.recording_id] = (hit, cue, _deep_score(inventory, cue, hit))
            accepted.append(recording.recording_id)
            agreeing[recording.recording_id] = RecordingCredit(
                recording.recording_id,
                recording.title,
                recording.artist_credit,
                recording.duration_ms,
                score,
            )
        accepted.extend(
            self._performer_leads(
                inventory,
                disagreeing,
                hits,
                agreeing=tuple(agreeing.values()),
                cancelled=cancelled,
            )
        )
        # 0.7.90 (ruling ap): the fingerprint names a member's solo recording of the band's tag.
        accepted.extend(self._soloist_fingerprint_leads(inventory, disagreeing, hits, cancelled))
        if accepted:
            self._report_progress(
                f"Opening {plural(len(accepted), 'recording')}"
                " named by the file's audio fingerprint first"
            )
        return frozenset(accepted)

    def _soloist_fingerprint_leads(
        self,
        inventory: InventoryRecord,
        disagreeing: Mapping[str, tuple[RecordingCredit, MusicBrainzRecording | None]],
        hits: dict[str, tuple[MusicBrainzSearchHit, TrackCue, float]],
        cancelled: Callable[[], bool],
    ) -> list[str]:
        """A recording the file's fingerprint names, credited to one member of the band the tags
        name, is the file's (0.7.90, ruling ap, ``album_choice_solo_single_band_tag=soloist``):
        Greg Lake's "I Believe in Father Christmas" tagged Emerson, Lake & Palmer. One cached
        MusicBrainz artist lookup per such act (at most ``_MAXIMUM_SOLOIST_LOOKUPS``) names its
        bands; the soloist becomes the file's act (``_CREDITED_PERFORMER``) and the recording a
        fingerprint lead. Returns the recording added."""

        gateway = getattr(self, "_musicbrainz_bands", None)
        band = " ".join((inventory.artist or "").split())
        title = inventory.title or ""
        if (
            self._policy.solo_single_band_tag != "soloist"
            or gateway is None
            or not band
            or not title
            or _normalize(band) in _GENERIC_ARTISTS
            or getattr(_CREDITED_PERFORMER, "value", None) is not None
            or getattr(self._track_state, "name_tag", None) is not None
        ):
            return []
        local = _local_duration(inventory)
        looked = 0
        for recording_id, (credit, recording) in disagreeing.items():
            if looked >= _MAXIMUM_SOLOIST_LOOKUPS or cancelled():
                break
            identities = (
                recording.artist_identities
                if recording is not None
                else hits[recording_id][0].artist_identities
                if recording_id in hits
                else ()
            )
            if (
                len(identities) != 1
                or not identities[0].artist_id
                or _artist_similarity(credit.artist_credit, band) >= 0.90
                or not names_song(credit.title, title)
                or _duration_materially_conflicts(local, credit.duration_ms)
            ):
                continue
            looked += 1
            try:
                found = self._musicbrainz_call(
                    gateway.bands, identities[0].artist_id, fetch=True, is_cancelled=cancelled
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                continue
            if found is None or not any(
                _artist_similarity(member_of.name, band) >= 0.90 for member_of in found.bands
            ):
                continue
            name = identities[0].credited_name
            _CREDITED_PERFORMER.value = (inventory.id, name)
            self._track_state.soloist = (name, band)
            if recording_id not in hits and recording is not None:
                cue = TrackCue(title, name, FINGERPRINT_LEAD_SOURCE)
                hit = MusicBrainzSearchHit(
                    recording_id=recording.recording_id,
                    title=recording.title,
                    artist_credit=recording.artist_credit,
                    duration_ms=recording.duration_ms,
                    score=min(1.0, max(0.0, credit.score)),
                    retrieved_at=recording.retrieved_at,
                    from_cache=recording.from_cache,
                    artist_identities=recording.artist_identities,
                    original_album_hint=has_original_album_context(
                        recording.releases, recording_artist=recording.artist_credit
                    ),
                )
                hits[recording.recording_id] = (hit, cue, _deep_score(inventory, cue, hit))
            self._report_progress(f"The fingerprint names {name}'s own recording, tagged {band}")
            return [recording_id]
        return []

    def _composer_cue(self, inventory: InventoryRecord) -> ComposerCue | None:
        """Why the file's artist tag reads as the song's composer (0.7.79), or None."""

        policy = self._credit_policy
        if policy.mode == "off":
            return None
        return artist_tag_composer_cue(
            inventory.artist, getattr(inventory, "composer", None), policy=policy
        )

    def _performer_leads(
        self,
        inventory: InventoryRecord,
        disagreeing: Mapping[str, tuple[RecordingCredit, MusicBrainzRecording | None]],
        hits: dict[str, tuple[MusicBrainzSearchHit, TrackCue, float]],
        *,
        agreeing: Sequence[RecordingCredit] = (),
        cancelled: Callable[[], bool],
    ) -> list[str]:
        """The performer's recordings the fingerprint names, for a composer-credited file
        (0.7.79, roadmap 24); they join the hits as fingerprint leads.

        Only when the artist tag reads as the song's composer (``_composer_cue``) and one
        performer stands out (``performer_from_recordings``); the chosen performer is kept for
        ``_with_credit_model``. ``agreeing`` are the fingerprint's recordings the tags agree with:
        one of them credited to the tagged artist at the file's length and on the file's own album
        makes him the performer (a singer-songwriter, ``_tagged_artist_performs_on_file_album``).
        """

        cue = getattr(self._track_state, "composer_cue", None)
        policy = self._credit_policy
        if not disagreeing or policy.mode == "off":
            return []
        if cue is None:
            # The tags say nothing: MusicBrainz's work relationships may name the artist as
            # the song's composer (cached, or requested with work_lookups=fetch).
            cue = self._work_credit_cue(inventory, disagreeing, cancelled=cancelled)
            if cue is None:
                return []
            self._track_state.composer_cue = cue
        if self._tagged_artist_performs_on_file_album(inventory, agreeing, cancelled=cancelled):
            # A singer-songwriter: the fingerprint names his own recording of the song, at the
            # file's length and on the file's own album, so the tag names the performer as well
            # as the composer; the fingerprint's other act is another take or a mislink
            # (example: Joey Deluxe's "Undercover"). The credit model changes nothing.
            return []
        choice = performer_from_recordings(
            [credit for credit, _recording in disagreeing.values()],
            artist=inventory.artist,
            title=inventory.title,
            local_seconds=_local_duration(inventory),
            cue=cue,
            policy=policy,
        )
        if choice is None or policy.mode != "propose_performer":
            # Report only, or several performers: proposals crediting the composer are held.
            self._track_state.performers_ambiguous = choice is not None or any(
                names_song(credit.title, inventory.title) for credit, _r in disagreeing.values()
            )
            return []
        self._track_state.performer_choice = choice
        _CREDITED_PERFORMER.value = (inventory.id, choice.performer)
        performer_cue = TrackCue(
            credited_song_title(inventory.title), choice.performer, PERFORMER_LEAD_SOURCE
        )
        accepted: list[str] = []
        for recording_id in choice.recording_ids:
            credit, recording = disagreeing[recording_id]
            if recording_id in hits:
                hit = hits[recording_id][0]
            else:
                if recording is None:
                    if cancelled():
                        break
                    try:
                        recording = self._with_alias_credited_releases(
                            self._musicbrainz_call(
                                self._musicbrainz.recording, recording_id, is_cancelled=cancelled
                            )
                        )
                    except (ProviderHttpError, ProviderResponseError, ValueError):
                        continue
                hit = MusicBrainzSearchHit(
                    recording_id=recording.recording_id,
                    title=recording.title,
                    artist_credit=recording.artist_credit,
                    duration_ms=recording.duration_ms,
                    score=min(1.0, max(0.0, credit.score)),
                    retrieved_at=recording.retrieved_at,
                    from_cache=recording.from_cache,
                    artist_identities=recording.artist_identities,
                    original_album_hint=has_original_album_context(
                        recording.releases, recording_artist=recording.artist_credit
                    ),
                )
            hits[recording_id] = (hit, performer_cue, _deep_score(inventory, performer_cue, hit))
            accepted.append(recording_id)
        if accepted:
            self._report_progress(
                "The artist tag names the song's composer; the fingerprint names "
                f'"{choice.performer}" as its performer'
            )
        return accepted

    def _work_credit_cue(
        self,
        inventory: InventoryRecord,
        disagreeing: Mapping[str, tuple[RecordingCredit, MusicBrainzRecording | None]],
        *,
        cancelled: Callable[[], bool],
    ) -> ComposerCue | None:
        """The composer cue MusicBrainz's work relationships give (0.7.79): the works of the
        fingerprint's recordings of the song credit the tagged artist as composer, lyricist or
        writer. Cached relationships are free; ``work_lookups=fetch`` requests at most
        _MAXIMUM_WORK_CREDIT_LOOKUPS more."""

        policy = self._credit_policy
        works = getattr(self, "_musicbrainz_works", None)
        if works is None or policy.work_lookups == "off":
            return None
        composers: list[str] = []
        fetched = 0
        for recording_id, (credit, _recording) in disagreeing.items():
            if not names_song(credit.title, inventory.title):
                continue
            try:
                found = works.work_credits(recording_id, fetch=False)
                if (
                    found is None
                    and policy.work_lookups == "fetch"
                    and fetched < _MAXIMUM_WORK_CREDIT_LOOKUPS
                    and not cancelled()
                ):
                    fetched += 1
                    found = works.work_credits(recording_id, fetch=True, is_cancelled=cancelled)
            except (ProviderHttpError, ProviderResponseError, ValueError):
                found = None
            if found is not None:
                composers.extend(found.composers)
        if not composers:
            return None
        return artist_tag_composer_cue(
            inventory.artist,
            getattr(inventory, "composer", None),
            policy=policy,
            work_composers=composers,
        )

    def _tagged_artist_performs_on_file_album(
        self,
        inventory: InventoryRecord,
        agreeing: Sequence[RecordingCredit],
        *,
        cancelled: Callable[[], bool],
    ) -> bool:
        """Whether the fingerprint names the tagged artist's own recording of the song, at the
        file's length (``credit_model_length_tolerance_seconds``) and released on the file's own
        album (0.7.79). The fingerprint also names a composer's or an act's other
        recordings of the song (a score album, a school cast, a later re-recording): only the
        file's own album makes the tagged artist the file's performer. Research opens these
        fingerprint leads anyway, so reading them here costs no further request."""

        album = inventory.album
        if not album:
            return False
        local = _local_duration(inventory)
        for credit in agreeing:
            if cancelled() or not tagged_artist_performs(
                (credit,),
                artist=inventory.artist,
                title=inventory.title,
                local_seconds=local,
                policy=self._credit_policy,
            ):
                continue
            try:
                recording = self._musicbrainz_call(
                    self._musicbrainz.recording, credit.recording_id, is_cancelled=cancelled
                )
            except (ProviderHttpError, ProviderResponseError, ValueError):
                continue
            if any(_same_album_title(release.title, album) for release in recording.releases):
                return True
        return False

    def _without_composer_recordings(
        self,
        candidates: list[tuple[float, int, CandidateProposal]],
        fingerprint_leads: frozenset[str],
    ) -> list[tuple[float, int, CandidateProposal]]:
        """The candidates without recordings credited to the song's composer that the file's
        fingerprint does not name, when the credit model chose the performer (0.7.79)."""

        choice = getattr(self._track_state, "performer_choice", None)
        if choice is None:
            return candidates
        return [
            item
            for item in candidates
            if (item[2].provider_recording_id or "") in fingerprint_leads
            or (item[2].provider_recording_id or "") in choice.recording_ids
            or not credits_composer(item[2], choice.cue)
        ]

    def _with_credit_model(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[CandidateProposal, ...]:
        """The credit model's proposals (0.7.79, roadmap 24).

        A proposal of the performer's recording the fingerprint names takes the performer as
        its artist and the tagged composer in its composer field (``with_performer_credit``);
        one that credits the tagged composer is held for Review when the fingerprint names
        other performers or, for a classical composer, when the convention writes performers.
        """

        cue: ComposerCue | None = getattr(self._track_state, "composer_cue", None)
        policy = self._credit_policy
        if cue is None or policy.mode == "off" or not proposals:
            return proposals
        choice = getattr(self._track_state, "performer_choice", None)
        ambiguous = bool(getattr(self._track_state, "performers_ambiguous", False))
        result: list[CandidateProposal] = []
        for proposal in proposals:
            if (
                choice is not None
                and policy.mode == "propose_performer"
                and (proposal.provider_recording_id or "") in choice.recording_ids
            ):
                result.append(
                    with_performer_credit(
                        proposal,
                        choice,
                        current_composer=getattr(inventory, "composer", None),
                        policy=policy,
                        featured_artist_policy=self._featured_artist_policy,
                        featured_artist_join_style=self._featured_artist_join_style,
                    )
                )
                continue
            if credits_composer(proposal, cue) and (
                choice is not None
                or ambiguous
                or (cue.classical and policy.classical_artist != "composer")
            ):
                reason = (
                    "the file's fingerprint names the song's performer"
                    if choice is not None
                    else "the file's fingerprint names other performers"
                    if ambiguous
                    else "the classical-artist convention writes the performer"
                )
                result.append(with_composer_as_performer(proposal, cue, reason))
                continue
            result.append(proposal)
        return tuple(result)

    def _with_discogs_release_proof(
        self,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        matches: Sequence[WikidataOriginalAlbumMatch],
        *,
        cancelled: Callable[[], bool],
    ) -> tuple[tuple[CandidateProposal, ...], bool]:
        """Discogs release data as proof of the song's original release (0.7.79, roadmap 23).

        Returns the proposals and whether Discogs proposals were added (they lead the Review
        queue). MusicBrainz's own release of the song as early only gains Discogs' evidence; so
        does the act's later album inside the singles window (it takes the song).
        """

        policy = self._discogs_proof_policy
        title = (inventory.title or "").strip()
        choice = getattr(self._track_state, "performer_choice", None)
        performer = (choice.performer if choice is not None else None) or _primary_artist(
            inventory.artist
        )
        if (
            policy.mode == "off"
            or not matches
            or not title
            or not performer
            or _normalize(performer) in _GENERIC_ARTISTS
        ):
            return proposals, False
        gateway = getattr(self, "_discogs_release", None)
        lookups = (
            None
            if gateway is None
            else DiscogsLookups(
                master=lambda master_id, fetch: gateway.master(
                    master_id, fetch=fetch, is_cancelled=cancelled
                ),
                release=lambda release_id, fetch: gateway.release(
                    release_id, fetch=fetch, is_cancelled=cancelled
                ),
                requests_left=policy.requests,
            )
        )
        local_seconds = _local_duration(inventory)
        entries = discogs_song_entries(
            matches,
            song=title,
            performer=performer,
            local_seconds=local_seconds,
            policy=policy,
            lookups=lookups,
        )
        album_policy = self._policy
        proof = choose_discogs_proof(
            entries,
            policy=policy,
            much_later_album_years=album_policy.much_later_album_years,
            single_later_album=album_policy.single_later_album,
        )
        if proof is None or proof.entry.year is None:
            return proposals, False
        own_year = getattr(self._track_state, "engine_own_year", None)
        if (
            own_year is not None
            and album_policy.version_identity == "own_recording"
            and proof.entry.year <= own_year - _RERECORDING_YEARS
        ):
            # 0.7.79 (parts A and B, item 22): the file's fingerprint names its own recording, first
            # released on an album or single of its own years after Discogs' release: that release
            # is another performance (a re-recording's original), no proof of this one.
            return proposals, False
        corroborated = tuple(
            with_discogs_markers(proposal, evidence)
            if (evidence := corroboration_evidence(proof.entry, proposal)) is not None
            else proposal
            for proposal in proposals
        )
        earliest = earliest_release_year(proposals)
        if policy.mode == "corroborate_only" or (
            earliest is not None and earliest <= proof.entry.year
        ):
            return corroborated, False
        if proof.kind == "single" and (
            later_artist_album(
                proposals,
                single_year=proof.entry.year,
                much_later_album_years=album_policy.much_later_album_years,
                flags=(*_SEVERE_RELEASE_FLAGS, *_MILD_RELEASE_FLAGS),
            )
            is not None
        ):
            return corroborated, False
        added = discogs_proof_proposals(
            proof,
            title=title,
            artist=performer if choice is not None else (inventory.artist or performer),
            local_seconds=local_seconds,
            policy=policy,
            featured_artist_policy=self._featured_artist_policy,
            featured_artist_join_style=self._featured_artist_join_style,
            act_album_titles=[
                entry.title for entry in entries if entry.kind in {"album", "album_search"}
            ],
            single_title_clash=album_policy.single_title_clash,
            timestamp=_as_utc(self._now()),
        )
        if not added:
            return corroborated, False
        lead = added[0]
        demoted = tuple(
            _demoted_below(proposal, lead, 0.0)
            if _review_queue_score(proposal) >= _review_queue_score(lead)
            else proposal
            for proposal in corroborated
        )
        ranked = (
            *added,
            *(replace(proposal, rank=proposal.rank + len(added)) for proposal in demoted),
        )
        self._report_progress(
            f"Discogs proves the song's original release: {lead.album} ({lead.release_date})"
        )
        return ranked, True

    def _add_fingerprint_album_witnesses(
        self,
        *,
        inventory: InventoryRecord,
        fingerprint_id: int,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        hits: dict[str, tuple[MusicBrainzSearchHit, TrackCue, float]],
        fingerprint_leads: frozenset[str],
        looked_up: Mapping[str, MusicBrainzRecording],
        cancelled: Callable[[], bool],
    ) -> tuple[frozenset[str], tuple[MusicBrainzRecording, ...]]:
        """The fingerprint's other recordings of the song that carry the act's album (0.7.34).

        Example: Jimi Hendrix "All Along the Watchtower" (from a 2007 compilation) went
        to "Hey Joe" (1975) on the catalog route. Research opens at most
        _MAXIMUM_FINGERPRINT_LEADS of the recordings the file's fingerprint names, the first in
        recording-ID order that agree with the file; here three compilation copies, while
        recording 44f896ea, credited to The Jimi Hendrix Experience and on "Electric Ladyland"
        (1968-10-25), stayed closed. In a measured library over a hundred current proposals had
        such a recording in the cache (Art Pepper "Imagination" on a 1998 collection instead of
        1957's "Art Pepper Meets the Rhythm Section", Blue Oyster Cult "Burnin' for You" on 1994's
        re-recorded "Cult Classic" instead of "Fire of Unknown Origin").

        The fingerprint's recordings (its stored AcoustID matches on this fingerprint, best score
        first, at most 12) that research has not opened are read: those the lead step read and
        those the MusicBrainz cache holds (``cached_recording``) cost nothing, and at most
        _MAXIMUM_FINGERPRINT_WITNESS_LOOKUPS are requested, until
        _MAXIMUM_FINGERPRINT_ALBUM_WITNESSES carry the song on an album of the act
        (``fingerprint_album_witness`` against the first opened recording that agrees with the
        file). A witness that agrees with the file's identity is opened as a fingerprint lead, so
        its album is proposed and the earlier-album guard (0.7.23) ranks it first; one credited
        to the act under another name cannot be proposed for the file's credit and only holds
        a later album (``_with_earlier_original_policy``). Returns the fingerprint leads with
        the opened witnesses added, and every witness.
        """

        lead = next(
            (
                recording
                for recording, _cue, _hit, _score in recordings
                if _research_identity_agrees(
                    inventory, title=recording.title, artist=recording.artist_credit
                )
            ),
            None,
        )
        if lead is None:
            return fingerprint_leads, ()
        with self._session_factory() as session:
            leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
                inventory_record_id=inventory.id,
                fingerprint_id=fingerprint_id,
                limit=12,
            )
        local_seconds = _local_duration(inventory)
        opened = {recording.recording_id for recording, _cue, _hit, _score in recordings}
        cached_reader = getattr(self._musicbrainz, "cached_recording", None)
        witnesses: list[tuple[MusicBrainzRecording, float]] = []
        lookups = 0
        for recording_id, score in leads:
            if cancelled() or len(witnesses) >= _MAXIMUM_FINGERPRINT_ALBUM_WITNESSES:
                break
            if recording_id in opened:
                continue
            recording = looked_up.get(recording_id)
            if recording is None and callable(cached_reader):
                try:
                    cached = cached_reader(recording_id)
                except (ProviderResponseError, ValueError):
                    cached = None
                if isinstance(cached, MusicBrainzRecording):
                    recording = self._with_alias_credited_releases(cached)
            if recording is None:
                if lookups >= _MAXIMUM_FINGERPRINT_WITNESS_LOOKUPS:
                    continue
                lookups += 1
                try:
                    recording = self._with_alias_credited_releases(
                        self._musicbrainz_call(
                            self._musicbrainz.recording, recording_id, is_cancelled=cancelled
                        )
                    )
                except (ProviderHttpError, ProviderResponseError, ValueError):
                    continue
            if (
                fingerprint_album_witness(
                    recording,
                    title=lead.title,
                    artist=lead.artist_credit,
                    local_seconds=local_seconds,
                )
                is not None
            ):
                witnesses.append((recording, score))
        if not witnesses:
            return fingerprint_leads, ()
        cue = TrackCue(
            inventory.title or "", _primary_artist(inventory.artist), FINGERPRINT_LEAD_SOURCE
        )
        added: set[str] = set()
        for recording, score in witnesses:
            if not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            ):
                continue
            hit = MusicBrainzSearchHit(
                recording_id=recording.recording_id,
                title=recording.title,
                artist_credit=recording.artist_credit,
                duration_ms=recording.duration_ms,
                score=min(1.0, max(0.0, score)),
                retrieved_at=recording.retrieved_at,
                from_cache=recording.from_cache,
                artist_identities=recording.artist_identities,
                original_album_hint=True,
            )
            preliminary = _deep_score(inventory, cue, hit)
            hits[recording.recording_id] = (hit, cue, preliminary)
            recordings.append((recording, cue, hit, preliminary))
            added.add(recording.recording_id)
        self._report_progress(
            f"Opened {plural(len(witnesses), 'more recording')}"
            " named by the file's audio fingerprint "
            "that carry the song on an album of the act"
        )
        return fingerprint_leads | added, tuple(recording for recording, _score in witnesses)

    def _add_album_version_leads(
        self,
        *,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        cancelled: Callable[[], bool],
    ) -> int:
        """Open the act's album recording of the song when only singles or copies were found.

        A single proposal is wrong when an album of the same era carries the song under another
        MusicBrainz recording that search did not open (After The Fire "Der Kommissar" on ATF,
        Blondie "The Tide Is High" on Autoamerican, Run-DMC "Walk This Way" on Raising Hell).
        One album-typed recording search per track; at most two recordings are opened (0.7.9).
        """

        agreeing = [
            recording
            for recording, _cue, _hit, _score in recordings
            if _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            )
        ]
        if not agreeing or any(
            has_original_album_context(recording.releases, recording_artist=recording.artist_credit)
            for recording in agreeing
        ):
            return 0
        lead = agreeing[0]
        opened = {recording.recording_id for recording, _cue, _hit, _score in recordings}
        try:
            hits = self._musicbrainz_call(
                self._musicbrainz.search_recordings,
                title=_without_variant(lead.title),
                artist=_primary_artist(lead.artist_credit),
                limit=10,
                release_primary_type="album",
                is_cancelled=cancelled,
            )
        except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
            return 0
        added = 0
        for hit in hits:
            if cancelled() or added >= 2:
                break
            if hit.recording_id in opened or not _research_identity_agrees(
                inventory, title=hit.title, artist=hit.artist_credit
            ):
                continue
            try:
                recording = self._with_alias_credited_releases(
                    self._musicbrainz_call(
                        self._musicbrainz.recording, hit.recording_id, is_cancelled=cancelled
                    )
                )
            except (ProviderHttpError, ProviderResponseError, ValueError):
                continue
            if not has_original_album_context(
                recording.releases, recording_artist=recording.artist_credit
            ):
                continue
            opened.add(recording.recording_id)
            recordings.append(
                (
                    recording,
                    TrackCue(lead.title, lead.artist_credit, ALBUM_VERSION_LEAD_SOURCE),
                    hit,
                    hit.score,
                )
            )
            added += 1
        if added:
            self._report_progress(
                f"Opened {plural(added, 'album recording')} of the song that search had not reached"
            )
        return added

    def _resolve_name_tag_conflict(
        self,
        inventory: InventoryRecord,
        conflict: tuple[str, str],
        cues: tuple[TrackCue, ...],
        cancelled: Callable[[], bool],
        *,
        decided: str | None = None,
    ) -> tuple[TrackCue, ...]:
        """Decide which act a file is whose name and tags name different acts, without a
        fingerprint match (0.7.90, ruling ab, ``album_choice_name_tag_artist_conflict``); the
        cues research searches.

        * ``evidence`` (default): the file's length is compared with each act's MusicBrainz
          recordings of the title (one search per act); the act with a recording within
          ``max(4 s, 3 %)`` of the file while the other's nearest is more than three times as
          far is the file's ("The Race Is On": George Jones's 2:05 single, not Jack Jones's 2:31
          one). Otherwise nothing decides and the proposals wait for Review;
        * ``review``: as before 0.7.90 (the file name decides research), and every proposal
          waits for Review;
        * ``tags``: the tags decide.

        When the tags decide, research takes the tags' act as the file's (``_CREDITED_PERFORMER``)
        and searches its cue first; the file name is never read or renamed.

        0.7.90 (ruling av): ``decided`` ("file_name" or "tags") is the act of an approved library
        copy whose fingerprint matches the file's (``_library_fingerprint_act``); it decides
        before any setting above."""

        policy = self._policy
        file_artist, tag_artist = conflict
        choice: str = "review"
        if decided is not None:
            choice = decided
        elif policy.name_tag_artist_conflict == "tags":
            choice = "tags"
        elif policy.name_tag_artist_conflict == "evidence":
            choice = self._name_tag_length_evidence(inventory, file_artist, tag_artist, cancelled)
        self._track_state.name_tag = (choice, file_artist, tag_artist)
        if choice != "tags":
            return cues
        _CREDITED_PERFORMER.value = (inventory.id, tag_artist)
        tag_cue = TrackCue(inventory.title or "", tag_artist, "tags")
        return (tag_cue, *(cue for cue in cues if cue != tag_cue))[:8]

    def _approved_copies(self, inventory: InventoryRecord) -> tuple[ApprovedCopy, ...]:
        """The approved library copies of the file's song, read once per track (0.7.90, rulings
        av and aw; ``application/library_copies``)."""

        cached = getattr(self._track_state, "library_copies", None)
        if cached is not None and cached[0] == inventory.id:
            return cast(tuple[ApprovedCopy, ...], cached[1])
        copies = approved_copies(
            self._session_factory,
            inventory_id=inventory.id,
            title=inventory.title,
            duration_seconds=_local_duration(inventory),
            fingerprint=getattr(inventory, "fingerprint", None),
            alignment_seconds=self._policy.fingerprint_alignment_seconds,
            containment=self._policy.short_clip_containment,
        )
        self._track_state.library_copies = (inventory.id, copies)
        return copies

    def _library_fingerprint_act(
        self, inventory: InventoryRecord, conflict: tuple[str, str]
    ) -> str | None:
        """ "file_name" or "tags" when an approved library copy whose acoustic fingerprint
        matches the file's names exactly one of the two acts its name and tags give (0.7.90,
        ruling av, ``album_choice_library_fingerprint_identity=accept``); None otherwise."""

        if self._policy.library_fingerprint_identity != "accept":
            return None
        file_artist, tag_artist = conflict
        matching = [copy for copy in self._approved_copies(inventory) if copy.fingerprint_matches]
        sides = {
            side
            for copy in matching
            for side, act in (("file_name", file_artist), ("tags", tag_artist))
            if _artist_similarity(_primary_artist(copy.artist), _primary_artist(act)) >= 0.85
        }
        if len(sides) != 1:
            return None
        side = next(iter(sides))
        self._report_progress(
            "An approved library copy with the same fingerprint names "
            f"{file_artist if side == 'file_name' else tag_artist}"
        )
        return side

    def _add_soloist_leads(
        self,
        *,
        inventory: InventoryRecord,
        recordings: _Recordings,
        cancelled: Callable[[], bool],
    ) -> int:
        """Credit a solo single tagged as the soloist's band to the soloist (0.7.90, ruling ap,
        ``album_choice_solo_single_band_tag=soloist``).

        The file's tags name a band (Emerson, Lake & Palmer) while an opened recording of the
        song is credited to one other act whose length agrees with the file and whose own single,
        EP or album of it came out before every release of the band's recordings of the song
        (Greg Lake's 1975 single "I Believe in Father Christmas"). One cached MusicBrainz artist
        lookup per such act (at most ``_MAXIMUM_SOLOIST_LOOKUPS``) names the bands it is a member
        of; when one is the band in the tags, the soloist is the file's act
        (``_CREDITED_PERFORMER``) and ``_with_soloist_choice`` credits the proposals to him,
        marked SOLOIST_CREDIT_MARKER (for Review). Another rule's identity (a name/tags conflict,
        a composer credit) is never overridden. Returns 1 when a soloist was found."""

        gateway = getattr(self, "_musicbrainz_bands", None)
        if (
            self._policy.solo_single_band_tag != "soloist"
            or gateway is None
            or getattr(_CREDITED_PERFORMER, "value", None) is not None
            or getattr(self._track_state, "name_tag", None) is not None
            or getattr(self._track_state, "soloist", None) is not None
        ):
            return 0
        band = " ".join((inventory.artist or "").split())
        title = inventory.title or ""
        if not band or not title or _normalize(band) in _GENERIC_ARTISTS:
            return 0
        band_first = min(
            (
                release_date_order(release.date)
                for recording, _cue, _hit, _score in recordings
                if _artist_similarity(recording.artist_credit, band) >= 0.90
                and names_song(recording.title, title)
                for release in recording.releases
                if not non_original_release_status(release.status)
            ),
            default=None,
        )
        local = _local_duration(inventory)
        soloists: dict[str, str] = {}
        for recording, _cue, _hit, _score in recordings:
            if len(recording.artist_identities) != 1:
                continue
            identity = recording.artist_identities[0]
            if (
                not identity.artist_id
                or _artist_similarity(recording.artist_credit, band) >= 0.90
                or not names_song(recording.title, title)
                or _duration_materially_conflicts(local, recording.duration_ms)
            ):
                continue
            solo = [
                release
                for release in recording.releases
                if not non_original_release_status(release.status)
                and (release.primary_type or "").casefold() in {"single", "ep", "album"}
                and not {kind.casefold() for kind in release.secondary_types}
                & {"compilation", "live"}
                and _artist_similarity(release.artist_credit, identity.credited_name) >= 0.90
            ]
            if not solo:
                continue
            first = min(release_date_order(release.date) for release in solo)
            if band_first is not None and first >= band_first:
                continue
            soloists.setdefault(identity.artist_id, identity.credited_name)
        for artist_id, name in list(soloists.items())[:_MAXIMUM_SOLOIST_LOOKUPS]:
            if cancelled():
                break
            try:
                found = self._musicbrainz_call(
                    gateway.bands, artist_id, fetch=True, is_cancelled=cancelled
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                continue
            if found is None or not any(
                _artist_similarity(member_of.name, band) >= 0.90 for member_of in found.bands
            ):
                continue
            _CREDITED_PERFORMER.value = (inventory.id, name)
            self._track_state.soloist = (name, band)
            self._report_progress(f"{name}'s own release of the song, tagged as {band}")
            return 1
        return 0

    def _regional_twins(self, inventory: InventoryRecord) -> tuple[ApprovedCopy, ...]:
        """The approved copies of the file's song by the file's act, written under another
        album title than the file's (0.7.90, ruling aw); empty under ``never``."""

        if self._policy.regional_twin_title == "never" or not inventory.album:
            return ()
        artist = inventory.artist or ""
        current = album_title_key(inventory.album)
        return tuple(
            copy
            for copy in self._approved_copies(inventory)
            if copy.album
            and album_title_key(copy.album) != current
            and _artist_similarity(_primary_artist(copy.artist), _primary_artist(artist)) >= 0.85
        )

    def _name_tag_length_evidence(
        self,
        inventory: InventoryRecord,
        file_artist: str,
        tag_artist: str,
        cancelled: Callable[[], bool],
    ) -> str:
        """ "file_name", "tags" or "undecided" by the file's length (ruling ab's evidence)."""

        local = _local_duration(inventory)
        title = inventory.title or ""
        if local is None or not title:
            return "undecided"
        nearest: dict[str, float | None] = {}
        for act in (file_artist, tag_artist):
            try:
                hits = self._musicbrainz_call(
                    self._musicbrainz.search_recordings,
                    title=title,
                    artist=act,
                    limit=self._maximum_search_results,
                    is_cancelled=cancelled,
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                return "undecided"
            distances = [
                abs(hit.duration_ms / 1000 - local)
                for hit in hits
                if hit.duration_ms
                and names_song(hit.title, title)
                and _artist_similarity(_primary_artist(hit.artist_credit), _primary_artist(act))
                >= 0.85
            ]
            nearest[act] = min(distances, default=None)
        return name_tag_length_verdict(local, nearest.get(file_artist), nearest.get(tag_artist))

    def _learn_soundtrack_lead_acts(
        self,
        *,
        inventory: InventoryRecord,
        recordings: _Recordings,
        cancelled: Callable[[], bool],
    ) -> int:
        """Learn who leads each soundtrack MusicBrainz credits only to Various Artists (0.7.90,
        ruling ah, ``album_choice_va_soundtrack_lead_act=lead_act_album``).

        For the opened recordings that agree with the file, each official soundtrack album group
        whose every release credits Various Artists (not a stage cast album) is read once: its
        earliest dated release's tracks and their credits (one cached MusicBrainz release lookup,
        at most ``_MAXIMUM_LEAD_ACT_LOOKUPS`` per track). The act credited on the most tracks
        (``musicbrainz_track_credits.lead_act``) is its lead act; ``_with_artist_soundtracks``
        makes the soundtrack that act's album for its songs (Buster: Phil Collins). Returns the
        number of lookups."""

        gateway = getattr(self, "_musicbrainz_release_credits", None)
        if self._policy.va_soundtrack_lead_act != "lead_act_album" or gateway is None:
            return 0
        found: dict[str, str] = {}
        looked = 0
        for recording, _cue, _hit, _score in recordings:
            if not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            ):
                continue
            for group_id, items in _various_artists_soundtrack_groups(recording).items():
                if group_id in found or group_id in getattr(
                    self._track_state, "soundtrack_lead_acts", {}
                ):
                    continue
                if looked >= _MAXIMUM_LEAD_ACT_LOOKUPS or cancelled():
                    break
                if _soundtrack_stage(items, inventory) == "stage":
                    continue
                earliest = min(
                    items,
                    key=lambda item: (release_date_order(item.date), item.release_id),
                )
                looked += 1
                try:
                    credits = self._musicbrainz_call(
                        gateway.track_credits,
                        earliest.release_id,
                        fetch=True,
                        is_cancelled=cancelled,
                    )
                except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                    continue
                lead = None if credits is None else credits.lead_act()
                if lead:
                    found[group_id] = lead
        self._track_state.soundtrack_lead_acts = {
            **getattr(self._track_state, "soundtrack_lead_acts", {}),
            **found,
        }
        return looked

    def _add_band_recording_leads(
        self,
        *,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        cancelled: Callable[[], bool],
    ) -> int:
        """Learn the singer's bands and open the band's recording of the song (0.7.84, ruling s).

        ``album_choice_band_credit`` other than ``off``, and only when the file's singer (the one
        credited artist of the opened recordings that agree with the file) either has a recording
        of the song on another single act's own album or single (Corey Taylor's "Bother" on Stone
        Sour's), or has no release of the song but compilations, live recordings and bootlegs
        (Van Morrison's "Baby Please Don't Go", only on his best-of): one cached MusicBrainz artist
        lookup names the bands he is a member of. In the second case the band's recording of the
        song is searched (at most two bands, one search each) and the best one whose length agrees
        with the file is opened. The ranking credits the band's releases to the singer
        (``_with_band_releases``) and the proposals of them to the band
        (``_with_band_credit``). Returns the number of recordings added.
        """

        policy = self._policy
        gateway = getattr(self, "_musicbrainz_bands", None)
        if policy.band_credit == "off" or gateway is None:
            return 0
        singer_recordings = [
            recording
            for recording, _cue, _hit, _score in recordings
            if len(recording.artist_identities) == 1
            and recording.artist_identities[0].artist_id
            and _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            )
        ]
        if not singer_recordings:
            return 0
        singer = singer_recordings[0].artist_identities[0]
        other_act = any(
            _single_act_release_of_another(release, singer.credited_name)
            for recording in singer_recordings
            for release in recording.releases
        )
        no_original = not any(
            (release.status or "official").casefold() == "official"
            and (release.primary_type or "").casefold() in {"album", "single", "ep"}
            and not {kind.casefold() for kind in release.secondary_types}
            & {"compilation", "live", "dj-mix", "mixtape/street"}
            for recording in singer_recordings
            for release in recording.releases
        )
        if not (other_act or no_original):
            return 0
        try:
            found = self._musicbrainz_call(
                gateway.bands, cast(str, singer.artist_id), fetch=True, is_cancelled=cancelled
            )
        except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
            return 0
        if found is None or not found.bands:
            return 0
        self._track_state.singer_bands = _SingerBands(
            singer=singer.credited_name, singer_id=singer.artist_id, bands=found.bands
        )
        if not no_original:
            return 0
        song = _without_variant(singer_recordings[0].title)
        local_seconds = _local_duration(inventory)
        opened = {recording.recording_id for recording, _cue, _hit, _score in recordings}
        added = 0
        for band in found.bands[:_MAXIMUM_BAND_SEARCHES]:
            if cancelled():
                break
            try:
                hits = self._musicbrainz_call(
                    self._musicbrainz.search_recordings,
                    title=song,
                    artist=band.name,
                    limit=5,
                    is_cancelled=cancelled,
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                continue
            hit = next(
                (
                    item
                    for item in hits
                    if item.recording_id not in opened
                    and _titles_name_same_song(_without_variant(item.title), song)
                    and _artist_similarity(item.artist_credit, band.name) >= 0.90
                    and not _duration_materially_conflicts(local_seconds, item.duration_ms)
                ),
                None,
            )
            if hit is None:
                continue
            try:
                recording = self._with_alias_credited_releases(
                    self._musicbrainz_call(
                        self._musicbrainz.recording, hit.recording_id, is_cancelled=cancelled
                    )
                )
            except (ProviderHttpError, ProviderResponseError, ValueError):
                continue
            opened.add(recording.recording_id)
            cue = TrackCue(song, singer.credited_name, BAND_RECORDING_LEAD_SOURCE)
            scored = replace(hit, artist_credit=singer.credited_name)
            recordings.append((recording, cue, hit, _deep_score(inventory, cue, scored)))
            added += 1
        if added:
            self._report_progress(
                f"Opened {plural(added, 'recording')} of the song by the singer's band"
            )
        return added

    def _add_sibling_recording_leads(
        self,
        *,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        hits: dict[str, tuple[MusicBrainzSearchHit, TrackCue, float]],
        cancelled: Callable[[], bool],
    ) -> int:
        """Open the act's same-length recordings of the song that search found (0.7.32).

        Research stops opening recordings once one has an album, and equal search results are
        opened in recording-ID order, so a duplicate MusicBrainz recording of the same take that
        carries the song's original album stayed unseen. Dwight Twilley Band "I'm on Fire"
        (197.9 s, from "Poptopia!", 1997) went strong for "The Great Lost Twilley Album" (1993),
        the only release of recording aff79ca0 (198.0 s); recording e669499e (197.96 s) sits on
        "Sincerely" (1976). Search results by the same act with exactly the same title
        (``_normalize``), a length within SIBLING_RECORDING_MAXIMUM_MS of the first opened
        recording that agrees with the file, and an album hint (an official album among the
        search result's releases) are opened, at most _MAXIMUM_SIBLING_RECORDING_LEADS (cached
        lookups); the earlier-album guards (``_with_earlier_original_policy``) then rank the
        song's earliest album first. Perry Como "The Christmas Song" keeps "Around the Christmas
        Tree" (1953): his other recordings of it are 2.3 s or more longer or shorter. Returns the
        number of recordings added.
        """

        lead = next(
            (
                recording
                for recording, _cue, _hit, _score in recordings
                if _research_identity_agrees(
                    inventory, title=recording.title, artist=recording.artist_credit
                )
            ),
            None,
        )
        if lead is None or lead.duration_ms is None:
            return 0
        lead_ms = lead.duration_ms
        opened = {recording.recording_id for recording, _cue, _hit, _score in recordings}
        siblings = sorted(
            (
                hit
                for hit, _cue, _score in hits.values()
                if hit.recording_id not in opened
                and hit.original_album_hint
                and hit.duration_ms is not None
                and abs(hit.duration_ms - lead_ms) <= SIBLING_RECORDING_MAXIMUM_MS
                and _normalize(hit.title) == _normalize(lead.title)
                and _artist_similarity(hit.artist_credit, lead.artist_credit) >= 0.90
            ),
            key=lambda hit: (abs((hit.duration_ms or 0) - lead_ms), -hit.score, hit.recording_id),
        )
        added = 0
        for hit in siblings[:_MAXIMUM_SIBLING_RECORDING_LEADS]:
            if cancelled():
                break
            try:
                recording = self._with_alias_credited_releases(
                    self._musicbrainz_call(
                        self._musicbrainz.recording, hit.recording_id, is_cancelled=cancelled
                    )
                )
            except (ProviderHttpError, ProviderResponseError, ValueError):
                continue
            opened.add(recording.recording_id)
            if not has_original_album_context(
                recording.releases, recording_artist=recording.artist_credit
            ):
                continue
            cue = TrackCue(lead.title, lead.artist_credit, SIBLING_RECORDING_LEAD_SOURCE)
            recordings.append((recording, cue, hit, _deep_score(inventory, cue, hit)))
            added += 1
        if added:
            self._report_progress(
                f"Opened {plural(added, 'other recording')}"
                " of the song by the same act with the same "
                "length"
            )
        return added

    def _with_official_first_release_dates(
        self,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        *,
        cancelled: Callable[[], bool],
    ) -> dict[str, tuple[str, str]]:
        """Date the opened recordings' albums by their earliest official release (0.7.32).

        MusicBrainz dates a release group by its earliest release of any status: Ne-Yo's "In My
        Own Words" is "2005" from a promotional "Album Sampler", and that year was written as the
        album's original date, although every official edition came out on 2006-02-27 or later.
        ``recordings`` are replaced in place by copies whose releases carry the official dates
        (``official_first_release_recording``, shared with AcoustID identification), so the
        album ranking, the chronology guards and the proposals' original dates all use them; the
        stored dossiers stay what MusicBrainz returned. Each group is read once per run.

        Returns group -> (MusicBrainz's first release date, the official date) for each group
        whose date changed.
        """

        reader = getattr(self._musicbrainz, "release_group_official_first_release_date", None)
        if not callable(reader):
            return {}

        def read(group_id: str) -> str | None:
            date = self._musicbrainz_call(reader, group_id, is_cancelled=cancelled)
            return cast(str | None, date)

        reads: dict[str, str | None] = {}
        corrections: dict[str, tuple[str, str]] = {}
        for index, (recording, cue, hit, score) in enumerate(recordings):
            dated = official_first_release_recording(
                recording, read, reads=reads, corrections=corrections, is_cancelled=cancelled
            )
            if dated is not recording:
                recordings[index] = (dated, cue, hit, score)
        if corrections:
            self._report_progress(
                f"Dated {plural(len(corrections), 'album')} by their earliest official release; "
                "MusicBrainz dated them by a promotional, bootleg or pseudo-release"
            )
        return corrections

    def _add_earlier_album_leads(
        self,
        *,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        hits: dict[str, tuple[MusicBrainzSearchHit, TrackCue, float]],
        cancelled: Callable[[], bool],
    ) -> int:
        """Open the act's other album recordings of a song released before its first album.

        Research stops opening recordings once one has an album, so an earlier album that
        carries the song as another MusicBrainz recording stayed unseen: Nick Gilder's "Hot
        Child in the City" single (1978) is linked to the 1980 "Rock America", while City
        Nights (1978) carries the song as the album version (0.7.23). Only when the act's
        song-titled single (on any opened recording) came out in an earlier year than the
        earliest album found: at most _MAXIMUM_EARLIER_ALBUM_LEADS unopened, album-hinted search
        hits of the same song by the same act are opened (cached lookups); with none, and only
        when search returned a full page (it may have cut the album recording off), one
        album-typed recording search supplies them. The earlier-album guard
        (``_with_earlier_original_policy``) then decides. A soundtrack or compilation debut does
        not trigger it: the soundtrack-debut policy decides those.
        """

        lead = next(
            (
                recording
                for recording, _cue, _hit, _score in recordings
                if _research_identity_agrees(
                    inventory, title=recording.title, artist=recording.artist_credit
                )
            ),
            None,
        )
        if lead is None:
            return 0
        originals = _song_originals_from_recordings(
            recordings, title=lead.title, artist=lead.artist_credit
        )
        album_years = [item.year for item in originals if item.kind == "album"]
        single_years = [item.year for item in originals if item.kind == "single"]
        if not album_years or not single_years or min(album_years) <= min(single_years):
            return 0
        opened = {recording.recording_id for recording, _cue, _hit, _score in recordings}
        local_seconds = _local_duration(inventory)
        leads = sorted(
            (
                hit
                for hit, _cue, _score in hits.values()
                if hit.recording_id not in opened
                and hit.original_album_hint
                and _is_same_song_by(
                    hit.title, hit.artist_credit, song=lead.title, song_artist=lead.artist_credit
                )
            ),
            key=lambda hit: (
                _duration_materially_conflicts(local_seconds, hit.duration_ms),
                -hit.score,
                hit.recording_id,
            ),
        )
        if not leads and len(hits) >= self._maximum_search_results:
            # Search may have cut the act's album recording off; below the limit it saw all.
            try:
                searched = self._musicbrainz_call(
                    self._musicbrainz.search_recordings,
                    title=_without_variant(lead.title),
                    artist=_primary_artist(lead.artist_credit),
                    limit=10,
                    release_primary_type="album",
                    is_cancelled=cancelled,
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                return 0
            leads = [
                hit
                for hit in searched
                if hit.recording_id not in opened
                and _is_same_song_by(
                    hit.title, hit.artist_credit, song=lead.title, song_artist=lead.artist_credit
                )
            ]
        added = 0
        for hit in leads[:_MAXIMUM_EARLIER_ALBUM_LEADS]:
            if cancelled():
                break
            try:
                recording = self._with_alias_credited_releases(
                    self._musicbrainz_call(
                        self._musicbrainz.recording, hit.recording_id, is_cancelled=cancelled
                    )
                )
            except (ProviderHttpError, ProviderResponseError, ValueError):
                continue
            opened.add(recording.recording_id)
            if not has_original_album_context(
                recording.releases, recording_artist=recording.artist_credit
            ):
                continue
            recordings.append(
                (
                    recording,
                    TrackCue(lead.title, lead.artist_credit, ALBUM_VERSION_LEAD_SOURCE),
                    hit,
                    hit.score,
                )
            )
            added += 1
        if added:
            self._report_progress(
                f"Opened {plural(added, 'other album recording')}"
                " of a song released before its first "
                "album found"
            )
        return added

    def _tagged_live_fingerprint_leads(
        self,
        *,
        inventory: InventoryRecord,
        fingerprint_id: int,
        recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        fingerprint_leads: frozenset[str],
        looked_up: Mapping[str, MusicBrainzRecording],
    ) -> frozenset[str] | None:
        """The fingerprint leads that outweigh its own recording on the file's live album (0.7.35).

        Example: The Moody Blues "The Voice" tagged "A Night at Red Rocks" (1993, track 8
        of 15, 328.1 s) went strong for the studio "Long Distance Voyager" (1981; 316.6 s, inside
        the tolerance). The file's AcoustID fingerprint names the concert recording c57eab89
        (328.4 s, only on "A Night at Red Rocks", typed Live) with score 1.0, and the studio
        recording a05c5058 only through a weaker match (0.974) that lists both. Both were
        fingerprint leads; research opened the studio one first (it has an album hint) and
        stopped there, so no opened release told that the tags' album is live, and the 0.7.33
        check spends its album search only when an opened recording of the act is not one the
        fingerprint names. The studio proposal counted as confirmed by the fingerprint.

        Reads the fingerprint's stored AcoustID matches (best score first) and, without a request,
        their recordings (opened, read by the fingerprint step, or cached). When one agrees with
        the file's title and act, does not conflict with its length and has a release or album
        group titled as the file's own album (``base_album_title``, ``album_title_key``) with
        MusicBrainz secondary type Live, the file's album is a live release of the act; returns
        the fingerprint leads the fingerprint names at least as strongly as that recording, the
        only leads that still exempt a studio proposal from LIVE_SOURCE_MARKER. None otherwise
        (a live-titled album or one an opened recording already shows live is 0.7.9's).
        """

        album = " ".join((inventory.album or "").split())
        if (
            not album
            or not fingerprint_leads
            or looks_like_live_album_title(album)
            or _source_is_live(inventory, recordings)
        ):
            return None
        with self._session_factory() as session:
            leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
                inventory_record_id=inventory.id,
                fingerprint_id=fingerprint_id,
                limit=12,
            )
        opened = {recording.recording_id: recording for recording, _cue, _hit, _score in recordings}
        cached_reader = getattr(self._musicbrainz, "cached_recording", None)

        def recording_for(recording_id: str) -> MusicBrainzRecording | None:
            recording = opened.get(recording_id) or looked_up.get(recording_id)
            if recording is None and callable(cached_reader):
                try:
                    cached = cached_reader(recording_id)
                except (ProviderResponseError, ValueError):
                    cached = None
                if isinstance(cached, MusicBrainzRecording):
                    recording = cached
            return recording

        live_score = fingerprint_live_album_score(inventory, leads, recording_for)
        if live_score is None:
            return None
        scores = dict(leads)
        self._report_progress(
            f'The fingerprint names a recording on "{album}", a live album; a studio proposal '
            "it names less strongly needs the audio to agree"
        )
        return frozenset(
            recording_id
            for recording_id in fingerprint_leads
            if scores.get(recording_id, 0.0) >= live_score
        )

    def _tagged_album_is_live(
        self,
        *,
        inventory: InventoryRecord,
        recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        fingerprint_leads: frozenset[str],
        cancelled: Callable[[], bool],
    ) -> bool:
        """The file's own album is a live release of its act, by one album search (0.7.33).

        Example: The Band "It Makes No Difference" tagged "The Last Waltz" (1978, the 1976
        concert) went strong for the studio "Northern Lights - Southern Cross" (1975): no
        fingerprint, 410.0 s against the studio take's 392.8 s, inside the duration tolerance.
        The live-source check (0.7.9) reads the album's type only from the opened recordings'
        releases, and the studio recording is not on the concert album; sibling Last Waltz files
        were marked only because their fingerprint opened the live recording. Jimi Hendrix
        "Straight Ahead" tagged "Stages" (a live box set) -> "The Cry of Love" alike.

        Searched only when the album is unknown to every opened recording (a release of one of
        them already tells its type), the title says nothing (``looks_like_live_album_title``),
        the album is the act's own (not a compilation, soundtrack or various-artists album) and
        an opened recording of the act is not one the file's fingerprint names: one cached album
        search by the album's title and the act (``search_album_release_groups``, the shared
        release-group answer the proposed-album classification also reads). Live when a group
        of exactly the album's title by the act has MusicBrainz secondary type Live.
        """

        album = " ".join((inventory.album or "").split())
        act = _primary_artist(inventory.artist) or ""
        if (
            not album
            or not act
            or looks_like_live_album_title(album)
            or looks_like_soundtrack_title(album)
            or _inventory_source_is_collection(inventory)
            or _source_is_live(inventory, recordings)
        ):
            return False
        key = album_title_key(base_album_title(album))
        if not key or any(
            album_title_key(base_album_title(name)) == key
            for recording, _cue, _hit, _score in recordings
            for release in recording.releases
            for name in (release.title, release.release_group_title)
            if name
        ):
            return False
        if not any(
            recording.recording_id not in fingerprint_leads
            and _artist_similarity(recording.artist_credit, act) >= 0.90
            for recording, _cue, _hit, _score in recordings
        ):
            return False
        search = getattr(self._musicbrainz, "search_album_release_groups", None)
        if not callable(search) or cancelled():
            return False
        try:
            groups = self._musicbrainz_call(
                search,
                album=album,
                artist=act,
                limit=_TAGGED_ALBUM_SEARCH_LIMIT,
                is_cancelled=cancelled,
            )
        except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
            return False
        live = any(
            album_title_key(base_album_title(getattr(group, "title", None) or "")) == key
            and _artist_similarity(getattr(group, "artist_credit", None), act) >= 0.90
            and "live"
            in {str(kind).casefold() for kind in getattr(group, "secondary_types", None) or ()}
            for group in groups
        )
        if live:
            self._report_progress(
                f'"{album}" is a live album of {act}; a studio proposal needs the fingerprint'
            )
        return live

    def _add_album_part_parent_leads(
        self,
        *,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        cancelled: Callable[[], bool],
    ) -> int:
        """Open the song's recording on the act's same-year album that a found part belongs to.

        Research stops opening recordings once one has an album. Cream's "Politician" from the
        file's AcoustID fingerprint sits only on "Wheels of Fire: In the Studio" (1968), one of
        the two LPs of the double album "Wheels of Fire" (1968-06-14) also issued apart;
        MusicBrainz files the double album's track as another recording (0.7.31). When the
        song's earliest album found is titled as a part of another album
        (``album_part_parent_titles``) and no opened recording reaches that album: one cached
        exact album search per title (at most _MAXIMUM_ALBUM_PART_SEARCHES) for the act's
        primary album of that title, its official editions (one cached browse per album of the
        same year) for a track of the song, and that track's recording, which must agree with
        the file's identity and length. The album-part rule (``_with_album_part_policy``) then
        ranks the album first. Returns the number of recordings added (0 or 1).
        """

        lead = next(
            (
                recording
                for recording, _cue, _hit, _score in recordings
                if _research_identity_agrees(
                    inventory, title=recording.title, artist=recording.artist_credit
                )
            ),
            None,
        )
        if lead is None:
            return 0
        albums = [
            item
            for item in _song_originals_from_recordings(
                recordings, title=lead.title, artist=lead.artist_credit
            )
            if item.kind == "album"
        ]
        if not albums:
            return 0
        first_year = min(item.year for item in albums)
        parents = [
            parent
            for item in albums
            if item.year == first_year
            for parent in album_part_parent_titles(item.title)
        ]
        if not parents or any(
            _same_album_title(item.title, parent)
            for item in albums
            if item.year == first_year
            for parent in parents
        ):
            return 0
        search = getattr(self._musicbrainz, "search_original_album_release_groups", None)
        editions_of = getattr(self._musicbrainz, "release_group_editions", None)
        if not callable(search) or not callable(editions_of):
            return 0
        opened = {recording.recording_id for recording, _cue, _hit, _score in recordings}
        local_seconds = _local_duration(inventory)
        act = _primary_artist(lead.artist_credit) or lead.artist_credit
        for parent in list(dict.fromkeys(parents))[:_MAXIMUM_ALBUM_PART_SEARCHES]:
            if cancelled():
                return 0
            try:
                groups = self._musicbrainz_call(
                    search, artist=act, album=parent, limit=3, is_cancelled=cancelled
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                continue
            for group in groups:
                if cancelled():
                    return 0
                if _year_prefix(getattr(group, "first_release_date", None)) != first_year:
                    continue
                try:
                    editions = self._musicbrainz_call(editions_of, group.release_group_id)
                except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                    continue
                track = next(
                    (
                        track
                        for edition in sorted(
                            editions, key=lambda item: release_date_order(item.date)
                        )
                        for track in edition.tracks
                        if _titles_name_same_song(track.title, lead.title)
                    ),
                    None,
                )
                if track is None:
                    continue
                if track.recording_id in opened:
                    return 0
                try:
                    recording = self._with_alias_credited_releases(
                        self._musicbrainz_call(
                            self._musicbrainz.recording, track.recording_id, is_cancelled=cancelled
                        )
                    )
                except (ProviderHttpError, ProviderResponseError, ValueError):
                    continue
                if not _research_identity_agrees(
                    inventory, title=recording.title, artist=recording.artist_credit
                ) or _duration_materially_conflicts(local_seconds, recording.duration_ms):
                    continue
                cue = TrackCue(lead.title, lead.artist_credit, ALBUM_PART_PARENT_LEAD_SOURCE)
                hit = MusicBrainzSearchHit(
                    recording_id=recording.recording_id,
                    title=recording.title,
                    artist_credit=recording.artist_credit,
                    duration_ms=recording.duration_ms,
                    score=1.0,
                    retrieved_at=recording.retrieved_at,
                    from_cache=recording.from_cache,
                    artist_identities=recording.artist_identities,
                    original_album_hint=has_original_album_context(
                        recording.releases, recording_artist=recording.artist_credit
                    ),
                )
                recordings.append((recording, cue, hit, _deep_score(inventory, cue, hit)))
                self._report_progress(
                    f'Opened the song\'s recording on "{group.title}", the album its part '
                    "was issued from"
                )
                return 1
        return 0

    def _add_single_tracklist_leads(
        self,
        *,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        cancelled: Callable[[], bool],
    ) -> int:
        """Open the recording the song's original single carries, when search only found copies.

        Heavily compiled hits (The Four Aces "Stranger in Paradise", The Animals "The House of
        the Rising Sun") return dozens of compilation-only copies of the recording; none of the
        opened dossiers reaches the single, so no album or single context exists. The artist's
        song-titled Single release group is found directly, and its earliest edition's own
        tracklist names the recording it carried. That recording then passes every usual
        identity, duration and release rule. Returns the number of recordings added.
        """

        if _named_recording_has_release_context(inventory, recordings):
            return 0
        search = getattr(self._musicbrainz, "search_single_release_group_ids", None)
        tracks_of = getattr(self._musicbrainz, "earliest_edition_tracks", None)
        if not callable(search) or not callable(tracks_of):
            return 0
        local_seconds = _local_duration(inventory)
        cues: list[TrackCue] = []
        seen: set[tuple[str, str]] = set()
        for recording, _cue, _hit, _score in recordings:
            if not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            ):
                continue
            for artist in (_primary_artist(recording.artist_credit), recording.artist_credit):
                cue = TrackCue(
                    _without_variant(recording.title), artist, SINGLE_TRACKLIST_LEAD_SOURCE
                )
                key = (_normalize(cue.title), _normalize(cue.artist))
                if cue.artist and key not in seen:
                    seen.add(key)
                    cues.append(cue)
        tag_cue = _tag_album_cue(inventory)
        if tag_cue is not None:
            key = (_normalize(tag_cue.title), _normalize(tag_cue.artist))
            if key not in seen:
                cues.append(TrackCue(tag_cue.title, tag_cue.artist, SINGLE_TRACKLIST_LEAD_SOURCE))
        opened = {recording.recording_id for recording, _cue, _hit, _score in recordings}
        added = 0
        groups_read = 0
        for cue in cues[:_MAXIMUM_SINGLE_LEAD_SEARCHES]:
            if cancelled() or added:
                break
            try:
                # Either side of a two-sided single, and a featuring credit, count here: the
                # single's own tracklist and the recording's length are checked below.
                group_ids = tuple(
                    self._musicbrainz_call(
                        search, artist=cue.artist, title=cue.title, limit=10, any_side=True
                    )
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                continue
            for group_id in group_ids[:2]:
                if cancelled() or groups_read >= _MAXIMUM_SINGLE_LEAD_GROUPS:
                    break
                groups_read += 1
                try:
                    _first_year, tracks = self._musicbrainz_call(
                        tracks_of, group_id, is_cancelled=cancelled
                    )
                except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                    continue
                # The A-side comes first on a single; a same-titled B-side or remix follows.
                lead = next(
                    (
                        (title, recording_id, length)
                        for title, recording_id, length in tracks
                        if _titles_name_same_song(title, cue.title)
                        and not _duration_materially_conflicts(local_seconds, length)
                    ),
                    None,
                )
                if lead is None or lead[1] in opened:
                    continue
                try:
                    recording = self._with_alias_credited_releases(
                        self._musicbrainz_call(
                            self._musicbrainz.recording, lead[1], is_cancelled=cancelled
                        )
                    )
                except (ProviderHttpError, ProviderResponseError, ValueError):
                    continue
                if not _research_identity_agrees(
                    inventory, title=recording.title, artist=recording.artist_credit
                ) or _duration_materially_conflicts(local_seconds, recording.duration_ms):
                    continue
                hit = MusicBrainzSearchHit(
                    recording_id=recording.recording_id,
                    title=recording.title,
                    artist_credit=recording.artist_credit,
                    duration_ms=recording.duration_ms,
                    score=1.0,
                    retrieved_at=recording.retrieved_at,
                    from_cache=recording.from_cache,
                    artist_identities=recording.artist_identities,
                    original_album_hint=has_original_album_context(
                        recording.releases, recording_artist=recording.artist_credit
                    ),
                )
                recordings.append((recording, cue, hit, _deep_score(inventory, cue, hit)))
                opened.add(recording.recording_id)
                added += 1
                break
        if added:
            self._report_progress(
                "Opened the recording carried by the song's original single; search had only "
                "reached compilation copies"
            )
        return added

    def _verify_unlinked_web_albums(
        self,
        *,
        run: IdentificationRunRecord,
        matches: tuple[WikidataOriginalAlbumMatch, ...],
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        timestamp: datetime,
        is_cancelled: Callable[[], bool],
        classifications: dict[tuple[str, str], _Classification] | None = None,
    ) -> tuple[
        tuple[WikidataOriginalAlbumMatch, ...],
        list[Literal["failed_retryable", "failed_terminal"]],
    ]:
        """Require online release classification for a catalog-only album proposal.

        Most candidates are already backed by the recording's complete MusicBrainz release
        chronology and cost no extra request. Only a proposed album absent from that chronology
        is searched by exact artist/title and retained when MusicBrainz classifies it as the
        artist's primary Album with no compilation, interview, soundtrack, live, or mix type.
        ``classifications`` remembers each answer within one track's research, so resolving
        again with Discogs' answers adds neither a request nor a duplicate lookup job.
        """

        verified: list[WikidataOriginalAlbumMatch] = []
        pending: dict[tuple[str, str], list[WikidataOriginalAlbumMatch]] = {}
        for match in matches:
            if match.provider_key == "wikidata" and not match.performer_album_verified:
                # Legacy/synthetic catalog records cannot bypass the performer-scoped
                # relationship gate merely by carrying a release-group identifier.
                continue
            if (
                match.provider_key == "musicbrainz"
                and match.musicbrainz_release_group_id is not None
            ) or _album_match_has_direct_original_release(
                match, recordings, getattr(self, "_song_on_original_tracklist", None)
            ):
                verified.append(match)
                continue
            key = (_normalize(match.artist), _normalize(match.album))
            pending.setdefault(key, []).append(match)

        failures: list[Literal["failed_retryable", "failed_terminal"]] = []
        # Each upstream catalog is bounded to five results. Classify at most five unique
        # catalog-only proposals; anything beyond that remains safely unresolved.
        ordered_groups = sorted(
            pending.values(),
            key=lambda group: (
                # Deezer/Discogs-only albums are classified after the established catalogs'.
                all(match.provider_key in _SEARCH_ONLY_CATALOGS for match in group),
                _album_edition_penalty(group[0].album),
                group[0].release_date or "9999-99-99",
                group[0].album.casefold(),
                group[0].album_entity_id,
            ),
        )[:5]
        for group in ordered_groups:
            if is_cancelled():
                break
            prove = getattr(self, "_catalog_group_proven_by_tracklist", None)
            linked = None if prove is None else prove(group, recordings)
            if linked is not None:
                # Wikidata already names the MusicBrainz album group, and that group's own
                # original editions list the song. A text search by the catalog's artist credit
                # can miss it ("The Rascals" vs the album's "The Young Rascals" credit).
                verified.extend(linked)
                continue
            remembered = (group[0].artist, group[0].album)
            if classifications is not None and remembered in classifications:
                classification, failure = classifications[remembered]
            else:
                classification, failure = self._research_musicbrainz_album_classification(
                    run=run,
                    match=group[0],
                    timestamp=timestamp,
                    is_cancelled=is_cancelled,
                )
                if classifications is not None:
                    classifications[remembered] = (classification, failure)
            if failure is not None:
                failures.append(failure)
            if classification is None:
                if failure == "failed_retryable" and _independent_album_group_is_sufficient(group):
                    # A MusicBrainz outage must not erase a direct, dated, exact-identity
                    # track-to-album relationship already returned by a separately governed
                    # structured catalog. Keep that proof with a partial provider state so the
                    # failed classification job remains auditable and retryable.
                    verified.extend(group)
                continue
            for match in group:
                classified = replace(
                    match,
                    musicbrainz_release_group_id=classification.release_group_id,
                    musicbrainz_classification_verified=True,
                    musicbrainz_first_release_date=classification.first_release_date,
                    release_date=match.release_date or classification.first_release_date,
                )
                if match.provider_key == "musicbrainz-single":
                    # The raw fallback ID described a Single/EP. Only this separately returned
                    # primary-Album classification may relabel it as Album evidence. Keep that
                    # transition explicit in provider history and in the candidate dossier.
                    classified = replace(
                        classified,
                        album_entity_id=(
                            f"musicbrainz-release-group:{classification.release_group_id}"
                        ),
                        provider_key="musicbrainz",
                        provider_name="MusicBrainz original Album classification",
                        provider_url=(
                            "https://musicbrainz.org/release-group/"
                            f"{classification.release_group_id}"
                        ),
                    )
                verified.append(classified)
        return tuple(verified), failures

    def _catalog_group_proven_by_tracklist(
        self,
        group: list[WikidataOriginalAlbumMatch],
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    ) -> list[WikidataOriginalAlbumMatch] | None:
        """Verify performer-scoped Wikidata album links by their own group's original tracklist."""

        first = group[0]
        year = _year_prefix(first.release_date)
        if (
            first.provider_key != "wikidata"
            or not first.performer_album_verified
            or first.musicbrainz_release_group_id is None
            or year is None
            or looks_like_compilation_title(first.album)
        ):
            return None
        titles = self._original_tracklist_titles(first.musicbrainz_release_group_id, year)
        names = [first.title, *(recording.title for recording, *_ in recordings)]
        if len(titles) < _MINIMUM_TRACKLIST_FOR_ABSENCE or not any(
            _titles_name_same_song(title, name) for title in titles for name in names if name
        ):
            return None
        return [
            replace(
                match,
                musicbrainz_classification_verified=True,
                musicbrainz_first_release_date=match.musicbrainz_first_release_date
                or match.release_date,
            )
            for match in group
        ]

    def _research_musicbrainz_album_classification(
        self,
        *,
        run: IdentificationRunRecord,
        match: WikidataOriginalAlbumMatch,
        timestamp: datetime,
        is_cancelled: Callable[[], bool],
    ) -> tuple[
        MusicBrainzReleaseGroupClassification | None,
        Literal["failed_retryable", "failed_terminal"] | None,
    ]:
        searcher = getattr(self._musicbrainz, "search_original_album_release_groups", None)
        if not callable(searcher):
            return None, None
        identity = provider_lookup_identity(match.artist, match.album)
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            job = work.enqueue_provider_lookup(
                fingerprint_id=run.fingerprint_id,
                identification_run_id=run.id,
                provider="musicbrainz",
                lookup_kind="proposed_album_classification",
                lookup_identity=identity,
                request_summary="Exact proposed artist-album release-group classification",
                now=timestamp,
            )
            work.mark_provider_lookup_running(
                job.id,
                attempt_id=job.attempt_id,
                identification_run_id=run.id,
                now=timestamp,
            )
            session.commit()
        try:
            self._report_progress(
                f"Classifying proposed album online: {match.artist} - {match.album}"
            )
            # Stores name expanded reissues ("Suddenly (Expanded Edition)"); MusicBrainz files
            # the album under its original title, so classify that title.
            classifications = self._musicbrainz_call(
                searcher,
                artist=match.artist,
                album=_album_display_title_without_edition(match.album) or match.album,
                limit=5,
                is_cancelled=is_cancelled,
            )
        except ProviderHttpError as error:
            failure: Literal["failed_retryable", "failed_terminal"] = (
                "failed_retryable" if error.retryable else "failed_terminal"
            )
            self._finish_job(
                job,
                status=failure,
                timestamp=timestamp,
                error=provider_http_error_summary(
                    "MusicBrainz", "proposed-album classification", error
                ),
                http_status=error.status,
            )
            return None, failure
        except (ProviderResponseError, TypeError, ValueError):
            self._finish_job(
                job,
                status="failed_terminal",
                timestamp=timestamp,
                error="MusicBrainz returned an invalid proposed-album classification.",
            )
            return None, "failed_terminal"

        classification = next(
            (
                item
                for item in classifications
                if isinstance(item, MusicBrainzReleaseGroupClassification)
            ),
            None,
        )
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            if classification is not None:
                work.store_provider_result(
                    identification_run_id=run.id,
                    provider_lookup_job_id=job.id,
                    provider="musicbrainz",
                    result_kind="proposed_album_classification",
                    external_id=classification.release_group_id,
                    payload={
                        "title": classification.title,
                        "artist_credit": classification.artist_credit,
                        "first_release_date": classification.first_release_date,
                        "primary_type": classification.primary_type,
                        "secondary_types": list(classification.secondary_types),
                    },
                    from_cache=classification.from_cache,
                    retrieved_at=classification.retrieved_at,
                )
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="succeeded" if classification is not None else "no_match",
                now=timestamp,
            )
            session.commit()
        return classification, None

    def _cancel(
        self,
        inventory_record_id: int,
        run_id: str,
        timestamp: datetime,
        *,
        watchdog: _ResearchWatchdog | None = None,
    ) -> IdentificationOutcome:
        del timestamp
        completed_at = _as_utc(self._now())
        expiry = None if watchdog is None else watchdog.expiry
        switched_off = self._switched_off()
        timed_out = expiry is not None and switched_off is None
        kind: ResearchSummaryKind = "budget_timeout" if timed_out else "answer"
        summary = switched_off or (
            _timeout_summary(expiry, watchdog)
            if expiry is not None and watchdog is not None
            else "Deep Research was cancelled; completed earlier-track results remain saved."
        )
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            work.finish_identification_run(
                run_id,
                status="failed" if timed_out else "blocked",
                final_disposition="failed_retryable" if timed_out else "cancelled",
                summary=_run_summary_with_timing(summary, watchdog),
                summary_kind=kind,
                now=completed_at,
            )
            if timed_out:
                work.mark_inventory_identification_failed(
                    inventory_record_id,
                    provider_state="failed_retryable",
                    reason=summary,
                    now=completed_at,
                )
            else:
                work.mark_inventory_identification_blocked(
                    inventory_record_id, reason=summary, now=completed_at
                )
            session.commit()
        return IdentificationOutcome(
            "failed_retryable" if timed_out else "cancelled",
            0,
            run_id,
            summary,
            summary_kind=kind,
            lookups_off=True if switched_off else None,
            **_outcome_timing(watchdog, timed_out=timed_out),
        )

    def _with_library_fingerprint_holds(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[tuple[CandidateProposal, ...], str | None]:
        """0.7.91 (rulings av and bi): compare a file whose identity or version is
        unresolved with the approved library copies' stored fingerprints.

        Reviewers did this by hand in every group (the tool's own Chromaprint comparison, a bit
        error rate under 0.15) and it settled several holds each time. Unresolved: research
        proposed nothing, its leading proposal carries an identity or version mark (the
        fingerprint names another recording, another act's or version's recording, a name/tags
        conflict, a machine-renamed or "instrumental" file name, a tagger's identity the names
        contradict), or no AcoustID match of the file names the leading recording.

        ``album_choice_library_fingerprint_holds``: ``settle`` (default; with
        ``album_choice_library_fingerprint_identity=accept``) settles what the copies prove,
        ``report`` only adds the evidence and a run note, ``off`` compares nothing. Settling:

        * copies naming different songs or albums: every proposal is marked
          LIBRARY_COPIES_DISAGREE_MARKER (Review; Shirley Bassey "Goldfinger" on two albums);
        * one song and album that research's leading proposal names (its release group or album
          title): the proposal is marked as the av fingerprint identity (Full Auto's fingerprint
          confirmation) and LIBRARY_COPY_SETTLED_MARKER. The copy's album never moves another
          proposal up (a copy can be wrong: "The Slim Shady LP"), and it settles neither a
          soundtrack whose album artist research gives otherwise (a track artist copied as a VA
          soundtrack's album artist) nor an LP titled after two songs as a single;
        * research proposes the song on other releases only: the identity is confirmed (av mark on
          the song's proposals), the copy's album is reported;
        * research found nothing: the copy's values are proposed for Review
          (LIBRARY_COPY_UNCORROBORATED_MARKER);
        * ruling bi (``album_choice_va_library_copy_evidence=research_artist_original``): a copy on
          a Various Artists compilation (no soundtrack) settles no album; research's artist
          original stands, the identity is confirmed, and the copy is flagged for reopening
          (VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER, evidence ``va_library_copy_reopen``).
        """

        policy = self._policy
        if policy.library_fingerprint_holds == "off":
            return proposals, None
        fingerprint = getattr(inventory, "fingerprint", None)
        if not fingerprint or not self._identity_unresolved(inventory, proposals):
            return proposals, None
        file_identity = explicit_filename_identity(_source_path(inventory), preserve_variant=True)
        copies = approved_copies(
            self._session_factory,
            inventory_id=inventory.id,
            title=inventory.title,
            duration_seconds=_local_duration(inventory),
            fingerprint=fingerprint,
            titles=(
                None if file_identity is None else file_identity[1],
                proposals[0].title if proposals else None,
            ),
            alignment_seconds=self._policy.fingerprint_alignment_seconds,
            containment=self._policy.short_clip_containment,
        )
        matching = [copy for copy in copies if copy.fingerprint_matches]
        if not matching:
            return proposals, None
        now = _as_utc(self._now())
        evidence = tuple(
            EvidenceItem(
                source="Approved library copy",
                kind="library_fingerprint_match",
                supports=True,
                weight=0.8,
                summary=(
                    f'Fingerprint matches the approved copy "{copy.path}": {copy.artist} - '
                    f"{copy.title}, {copy.album or 'no album'}"
                    f"{' (' + copy.date + ')' if copy.date else ''}"
                    f"{', album artist ' + copy.album_artist if copy.album_artist else ''}"
                    # 0.7.92: the aligned and the raw score.
                    f"{'; ' + copy.fingerprint_note() if copy.fingerprint_note() else ''}."
                )[:500],
                source_url=None,
                retrieved_at=now,
            )
            for copy in matching[:6]
        )
        identities = {
            (_normalize(_primary_artist(copy.artist) or copy.artist), _normalize(copy.title))
            for copy in matching
        }
        albums = {album_title_key(base_album_title(copy.album)) for copy in matching if copy.album}
        note_copies = ", ".join(f'"{copy.path}"' for copy in matching[:3])
        if policy.library_fingerprint_holds == "report" or (
            policy.library_fingerprint_identity != "accept"
        ):
            return (
                tuple(
                    replace(proposal, evidence=(*proposal.evidence, *evidence))
                    for proposal in proposals
                ),
                f"The file's fingerprint matches {len(matching)} approved library copy(ies) "
                f"({note_copies}). The match is reported only and waits for Review.",
            )
        if len(identities) > 1 or len(albums) > 1:
            marked = tuple(
                replace(
                    proposal,
                    query_summary=_with_marker(
                        proposal.query_summary, LIBRARY_COPIES_DISAGREE_MARKER
                    ),
                    evidence=(*proposal.evidence, *evidence),
                )
                for proposal in proposals
            )
            return marked, (
                f"Approved library copies with this file's fingerprint name different songs or "
                f"albums ({note_copies}); Review decides."
            )
        copy = matching[0]
        same_song = [
            index
            for index, proposal in enumerate(proposals)
            if proposal.title
            and proposal.artist
            and names_song(proposal.title, copy.title)
            and _artist_similarity(_primary_artist(proposal.artist), _primary_artist(copy.artist))
            >= 0.90
        ]
        va_copy = bool(
            policy.va_library_copy_evidence == "research_artist_original"
            and is_various_artists_compilation_copy(copy)
        )
        if not proposals:
            if va_copy:
                return proposals, (
                    f'The fingerprint matches the approved copy "{copy.path}" on a Various Artists '
                    "compilation, which proves no original release (Approved copy on a VA "
                    "compilation); that copy needs reopening."
                )
            return (_library_copy_proposal(copy, inventory, now, evidence),), (
                f'Research found nothing; the approved copy "{copy.path}" with this file\'s '
                "fingerprint is proposed as written, for Review."
            )
        copy_album = album_title_key(base_album_title(copy.album)) if copy.album else ""
        # Only research's own leading proposal is confirmed: a copy's album never moves another
        # proposal up (an approved copy can be wrong: "The Slim Shady LP").
        corroborating = next(
            (
                index
                for index in same_song[:1]
                if index == 0
                and not va_copy
                and copy_album
                and (
                    (
                        copy.release_group_id
                        and proposals[index].release_group_id == copy.release_group_id
                    )
                    or album_title_key(base_album_title(proposals[index].album or "")) == copy_album
                )
                and _library_copy_settles(proposals[index], copy)
            ),
            None,
        )
        reopen = (
            EvidenceItem(
                source="Approved library copy",
                kind="va_library_copy_reopen",
                supports=False,
                weight=0.5,
                summary=f"Reopen: {copy.path}"[:500],
                source_url=None,
                retrieved_at=now,
            )
            if va_copy
            else None
        )
        changed: list[CandidateProposal] = []
        for index, proposal in enumerate(proposals):
            summary = proposal.query_summary
            extra = list(evidence)
            if index in same_song:
                summary = _with_marker(summary, LIBRARY_FINGERPRINT_IDENTITY_MARKER)
            if index == corroborating:
                summary = _with_marker(summary, LIBRARY_COPY_SETTLED_MARKER)
            if reopen is not None:
                summary = _with_marker(summary, VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER)
                extra.append(reopen)
            changed.append(
                replace(proposal, query_summary=summary, evidence=(*proposal.evidence, *extra))
            )
        if va_copy:
            note = (
                f'The fingerprint matches the approved copy "{copy.path}" on a Various Artists '
                "compilation, which proves no original release (Approved copy on a VA "
                "compilation); research's answer stands and that copy needs reopening."
            )
        elif corroborating is not None:
            note = (
                f'The fingerprint matches the approved copy "{copy.path}" ({copy.album}), '
                "the album research proposes first: the hold is settled (Library copy's "
                "fingerprint as identity)."
            )
        else:
            album_text = copy.album or "no album"
            note = (
                f'The fingerprint matches the approved copy "{copy.path}" ({album_text}); '
                "research does not corroborate that album, so the identity is confirmed and the "
                "album waits for Review."
            )
        return tuple(changed), note

    def _with_classical_va_copy_hold(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[tuple[CandidateProposal, ...], str | None]:
        """0.7.91 (ruling bt, ``album_choice_classical_va_copy=hold_until_original``): a classical
        excerpt (``is_classical_excerpt``) whose leading proposal is a Various Artists set that
        stands on an approved library copy (the copy's own values, a copy that settled or
        confirmed it, or a VA copy ruling bi flagged) is held until its original recording is
        matched: CLASSICAL_VA_COPY_HOLD_MARKER (moderate, an identity hold). The Hallelujah Chorus
        kept on a VA classical sampler because its approved twin sat there."""

        if not proposals or self._policy.classical_va_copy != "hold_until_original":
            return proposals, None
        lead = proposals[0]
        if not is_classical_excerpt(
            inventory.title or lead.title, inventory.artist or lead.artist, inventory.genre
        ):
            return proposals, None
        summary = lead.query_summary or ""
        on_copy = (
            lead.provider == "library-copy"
            or LIBRARY_COPY_SETTLED_MARKER in summary
            or LIBRARY_FINGERPRINT_IDENTITY_MARKER in summary
            or VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER in summary
            or any(item.kind == "va_library_copy_reopen" for item in lead.evidence)
        )
        various = (lead.album_artist or "").casefold() == VARIOUS_ARTISTS.casefold() or (
            VA_ORIGINAL_MARKER in summary
        )
        if not (on_copy and various):
            return proposals, None
        held = replace(lead, query_summary=_with_marker(summary, CLASSICAL_VA_COPY_HOLD_MARKER))
        return (held, *proposals[1:]), (
            "A classical excerpt whose Various Artists album stands only on an approved library "
            "copy waits until its original recording is matched (Classical excerpt on a VA "
            "copy)."
        )

    def _identity_unresolved(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> bool:
        """Research's identity or version is unresolved (0.7.91): no proposal, an identity or
        version mark on the leading proposal, or no AcoustID match of the file names it."""

        if not proposals:
            return True
        leading = proposals[0]
        if LIBRARY_FINGERPRINT_IDENTITY_MARKER in leading.query_summary:
            return False
        if any(marker in leading.query_summary for marker in _UNRESOLVED_IDENTITY_MARKERS):
            return True
        if inventory.current_fingerprint_id is None or not leading.provider_recording_id:
            return True
        with self._session_factory() as session:
            leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
                inventory_record_id=inventory.id,
                fingerprint_id=inventory.current_fingerprint_id,
                limit=12,
            )
        return leading.provider_recording_id not in {recording for recording, _score in leads}

    def _with_instrumental_file_name(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[CandidateProposal, ...]:
        """0.7.91 (ruling bc, ``album_choice_instrumental_file_name=hold_for_listen``): the file
        name says "instrumental", "a cappella" or "acapella" while the tags' title does not;
        every proposal of the vocal song (its title names no such version) is marked
        INSTRUMENTAL_FILE_NAME_MARKER, which holds it for a listen (Ne-Yo "Because of You", the
        vocal album take and the single's instrumental share the length)."""

        if self._policy.instrumental_file_name != "hold_for_listen" or not proposals:
            return proposals
        word = version_word(_source_path(inventory).stem)
        if word is None or version_word(inventory.title) is not None:
            return proposals
        now = _as_utc(self._now())
        changed = []
        for proposal in proposals:
            if version_word(proposal.title) is not None:
                changed.append(proposal)
                continue
            changed.append(
                replace(
                    proposal,
                    query_summary=_with_marker(
                        proposal.query_summary, INSTRUMENTAL_FILE_NAME_MARKER
                    ),
                    evidence=(
                        *proposal.evidence,
                        EvidenceItem(
                            source="File name",
                            kind="version_word_in_file_name",
                            supports=False,
                            weight=0.6,
                            summary=(
                                f'The file name says "{word}" while the tags and this proposal '
                                "name the vocal song; only a listen tells which this is."
                            ),
                            source_url=None,
                            retrieved_at=now,
                        ),
                    ),
                )
            )
        return tuple(changed)

    def _machine_renamed_identity(
        self, inventory: InventoryRecord, cancelled: Callable[[], bool]
    ) -> tuple[str, str] | None:
        """0.7.91 (ruling bb): the tags' (artist, title) when the file name repeats an outside
        fingerprint match of another song while the tags and the folder name the hit, else None.

        * The file name names an explicit "Artist - Title" the tags contradict (another song, or
          another act: SOULHEAD's "GET UP!" for Ciara's "Get Up");
        * a folder names the tags' song, act or album, or is a chart folder ("Billboard ... 2006",
          "Top 100", "Hits") of the tags' year;
        * one of the file's AcoustID matches (at most two recordings read, cached) is the file
          name's song and not the tags' (the renaming tool took its name);
        * no approved library copy whose fingerprint matches the file has the file name's title
          (that copy would prove the file name: the approved-copy exception).
        Under ``album_choice_machine_renamed_file_name=file_name`` (before 0.7.91) nothing
        changes."""

        if self._policy.machine_renamed_file_name != "tags_and_folder":
            return None
        identity = explicit_filename_identity(inventory.path)
        tag_title = " ".join((inventory.title or "").split())
        tag_artist = " ".join((inventory.artist or "").split())
        if identity is None or not tag_title or not tag_artist:
            return None
        _file_artist, file_title = identity
        state = assess_filename_proposal(inventory.path, title=tag_title, artist=tag_artist).state
        if state == "agrees" or state == "no_explicit_filename":
            return None
        if _normalize(tag_artist) in _GENERIC_ARTISTS or not _folder_names_tags(inventory):
            return None
        if inventory.current_fingerprint_id is None:
            return None
        with self._session_factory() as session:
            leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
                inventory_record_id=inventory.id,
                fingerprint_id=inventory.current_fingerprint_id,
                limit=4,
            )
        repeats_match = False
        repeating: tuple[MusicBrainzRecording, float] | None = None
        for recording_id, score in leads[:2]:
            if cancelled():
                return None
            try:
                recording = self._musicbrainz_call(
                    self._musicbrainz.recording, recording_id, is_cancelled=cancelled
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                continue
            names_file = assess_filename_proposal(
                inventory.path, title=recording.title, artist=recording.artist_credit
            ).agrees
            is_tags_song = bool(
                names_song(recording.title, tag_title)
                and _artist_similarity(recording.artist_credit, tag_artist) >= 0.90
            )
            if names_file and not is_tags_song:
                repeats_match = True
                repeating = (recording, score)
                break
        if not repeats_match:
            return None
        if (
            repeating is not None
            and self._policy.length_fingerprint_identity == "length_and_fingerprint"
            and repeating[1] >= FINGERPRINT_MATCH_MINIMUM_SCORE
            and length_agrees(repeating[0].duration_ms, _local_duration(inventory))
        ):
            # 0.7.96 (ruling cv, refines bb): the fingerprint and the length both name the file
            # name's song; that stronger evidence wins over the tags and the folder.
            self._track_state.length_fingerprint = (
                repeating[0].artist_credit,
                repeating[0].title,
            )
            return None
        fingerprint = getattr(inventory, "fingerprint", None)
        copies = approved_copies(
            self._session_factory,
            inventory_id=inventory.id,
            title=file_title,
            duration_seconds=_local_duration(inventory),
            fingerprint=fingerprint,
            alignment_seconds=self._policy.fingerprint_alignment_seconds,
            containment=self._policy.short_clip_containment,
        )
        if any(copy.fingerprint_matches and names_song(copy.title, file_title) for copy in copies):
            return None
        return tag_artist, tag_title

    def _with_embedded_identity_conflict(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[tuple[CandidateProposal, ...], str | None]:
        """Proposals that only repeat a tagger's identity the file's name and folders
        contradict (0.7.90 part B, ``domain/embedded_identity``): their recording confidence
        is capped at CONFLICT_RECORDING_CONFIDENCE and they carry
        EMBEDDED_IDENTITY_CONFLICT_MARKER (a Review hold) and evidence naming the conflict.
        Example: a media player's AcoustID tagging named an electronic track a French language
        lesson, and research proposed the lesson at 0.95. Returns the proposals
        and a sentence for the run summary (``None``: no conflict, or the setting is off)."""

        if getattr(self, "_embedded_identity_conflict", "review") != "review" or not proposals:
            return proposals, None
        try:
            ids = embedded_tagger_ids(inventory.path)
        except Exception:  # an unreadable file carries no evidence
            return proposals, None
        folders = [part for part in reversed(inventory.path.parent.parts[-3:])]
        conflict = identity_conflict(
            tag_title=inventory.title,
            tag_artist=inventory.artist,
            tag_album=inventory.album,
            filename=inventory.filename or inventory.path.name,
            folders=folders,
            ids=ids,
            generic_folders=getattr(self, "_generic_folders", ()),
        )
        if conflict is None:
            return proposals, None
        sentence = conflict.sentence(title=inventory.title, artist=inventory.artist)
        now = _as_utc(self._now())
        changed: list[CandidateProposal] = []
        held = 0
        for proposal in proposals:
            if not repeats_tags(
                title=proposal.title,
                artist=proposal.artist,
                tag_title=inventory.title,
                tag_artist=inventory.artist,
            ):
                changed.append(proposal)
                continue
            held += 1
            cap = CONFLICT_RECORDING_CONFIDENCE
            recording = proposal.recording_confidence_score
            changed.append(
                replace(
                    proposal,
                    confidence_score=min(proposal.confidence_score, cap),
                    recording_confidence_score=None if recording is None else min(recording, cap),
                    query_summary=_with_marker(
                        proposal.query_summary, EMBEDDED_IDENTITY_CONFLICT_MARKER
                    ),
                    evidence=(
                        *proposal.evidence,
                        EvidenceItem(
                            source="File and folder names",
                            kind="embedded_identity_conflict",
                            supports=False,
                            weight=0.8,
                            summary=sentence[:500],
                            source_url=None,
                            retrieved_at=now,
                        ),
                    ),
                )
            )
        if not held:
            return proposals, None
        self._report_progress(sentence)
        return tuple(changed), (
            f"{plural(held, 'proposal repeats', 'proposals repeat')}"
            f" tags a tagger wrote ({', '.join(conflict.ids)}) that the "
            "file and folder names contradict: they wait for Review."
        )

    def _finish(
        self,
        *,
        inventory: InventoryRecord,
        run_id: str,
        proposals: tuple[CandidateProposal, ...],
        provider_state: str,
        summary: str,
        timestamp: datetime,
        provider_unavailable: bool = False,
        watchdog: _ResearchWatchdog | None = None,
    ) -> IdentificationOutcome:
        if self._switched_off() is not None:
            # 0.9.10: switched off on the way: what is missing is no answer.
            return self._cancel(inventory.id, run_id, timestamp, watchdog=watchdog)
        del timestamp
        completed_at = _as_utc(self._now())
        # 0.7.91: "making of", interview, commentary and video tracks are never the
        # song's proposals, and a "YYYY-01-01" placeholder date is the year alone.
        proposals = _without_extra_tracks(inventory, proposals)
        proposals = tuple(_without_placeholder_dates(proposal) for proposal in proposals)
        # 0.7.91: a catalog-only album gives way to a MusicBrainz release of it, and
        # the original the tag year or a chart folder dates leads over a re-recording.
        proposals = _with_real_release_lead(proposals)
        proposals = _with_tag_year_original_first(inventory, proposals, self._policy)
        # 0.7.97 part A: a stereo copy of a pre-stereo original.
        proposals = self._with_stereo_rerecording(inventory, proposals)
        # 0.7.92: a later VA hits, budget or reissue compilation
        # never leads on an agreement alone.
        proposals, compilation_note = self._with_hits_compilation_guard(inventory, proposals)
        if compilation_note is not None:
            summary = f"{summary} {compilation_note}"
        # 0.7.91 (ruling bb): researched from the tags over a machine-renamed file name.
        renamed = getattr(self._track_state, "machine_renamed", None)
        if renamed is not None and proposals:
            proposals = tuple(
                replace(
                    proposal,
                    query_summary=_with_marker(
                        proposal.query_summary, MACHINE_RENAMED_FILE_NAME_MARKER
                    ),
                )
                for proposal in proposals
            )
            summary = (
                f"{summary} The file name repeats an outside fingerprint match of another song; "
                f'the tags and the folder name "{renamed[0]} - {renamed[1]}", which research '
                "followed under your Machine-renamed file name setting."
            )
        # 0.7.96 (ruling db): the act's album added the soundtrack song only on a reissue; the
        # soundtrack research leads with stays.
        reissue = getattr(self._track_state, "reissue_soundtrack_song", None)
        if reissue is not None and proposals and VA_ORIGINAL_MARKER in proposals[0].query_summary:
            lead = proposals[0]
            proposals = (
                replace(
                    lead,
                    query_summary=_with_marker(lead.query_summary, REISSUE_SOUNDTRACK_SONG_MARKER),
                ),
                *proposals[1:],
            )
            summary = f"{summary} {reissue}."
        # 0.7.96 (ruling cv): the file's fingerprint and length name the file name's song.
        confirmed = getattr(self._track_state, "length_fingerprint", None)
        if confirmed is not None and proposals:
            proposals = tuple(
                replace(
                    proposal,
                    query_summary=_with_marker(
                        proposal.query_summary, LENGTH_FINGERPRINT_IDENTITY_MARKER
                    ),
                )
                if names_song(proposal.title, confirmed[1])
                else proposal
                for proposal in proposals
            )
            summary = (
                f"{summary} The file's fingerprint and length name \"{confirmed[0]} - "
                f'{confirmed[1]}" as its file name does; that stronger evidence wins over the '
                "tags and the folder under your Length and fingerprint over tags setting."
            )
        # 0.7.91 (ruling bc): the file name names an instrumental or a cappella version the
        # tags do not; someone listens before it is written.
        proposals = self._with_instrumental_file_name(inventory, proposals)
        # 0.7.91 (rulings av and bi): an unresolved identity or version is compared
        # with the approved library copies' fingerprints.
        proposals, library_note = self._with_library_fingerprint_holds(inventory, proposals)
        if library_note is not None:
            summary = f"{summary} {library_note}"
        # 0.7.94 part B, A2: the decision of approved copies with the file's
        # fingerprint (the contradictions audit's authority) leads, is offered, or fills the date.
        proposals, twin_note = self._with_twin_decisions(inventory, proposals)
        if twin_note is not None:
            summary = f"{summary} {twin_note}"
        # 0.7.91 (ruling bt): a classical excerpt kept only by an approved copy on a VA set waits
        # until its original recording is matched.
        proposals, classical_note = self._with_classical_va_copy_hold(inventory, proposals)
        if classical_note is not None:
            summary = f"{summary} {classical_note}"
        # 0.7.92 (ruling bu): a soundtrack mix close to a Library copy of the album version.
        proposals, near_note = self._with_near_match_mix(inventory, proposals)
        if near_note is not None:
            summary = f"{summary} {near_note}"
        # 0.7.92: damaged or concatenated audio waits for a listen.
        mismatch = getattr(self._track_state, "duration_mismatch", None)
        if mismatch is not None:
            proposals = tuple(
                replace(
                    proposal,
                    query_summary=_with_marker(proposal.query_summary, DURATION_MISMATCH_MARKER),
                )
                for proposal in proposals
            )
            summary = (
                f"{summary} The file header gives {mismatch[0]:.1f} s while the decoded audio "
                f"runs {mismatch[1]:.1f} s. The file is damaged or contains joined recordings. "
                "Research compared the header's length. The track waits "
                "for a listen under your Damaged or joined file (length mismatch) setting."
            )
        # 0.7.90 (part B): proposals that only repeat a tagger's identity the file and folder
        # names contradict wait for Review with less confidence.
        proposals, conflict_note = self._with_embedded_identity_conflict(inventory, proposals)
        if conflict_note is not None:
            summary = f"{summary} {conflict_note}"
        unavailable_note = self._unavailable_fingerprint_note
        if unavailable_note is not None:
            summary = f"{summary} {unavailable_note}"
        # 0.7.94 part B, A8: the identity check's conflict, risk and refresh, and a
        # file fpcalc could not read.
        # 0.7.96 part B: a clip too short to fingerprint is no unreadable file.
        too_short = getattr(inventory, "fingerprint_state", None) is FingerprintState.TOO_SHORT
        proposals, identity_note, identity_flagged = self._with_identity_check(
            proposals, unavailable=unavailable_note is not None and not too_short
        )
        if identity_note is not None:
            summary = f"{summary} {identity_note}"
        header_note = _header_duration_note(inventory)
        if header_note is not None:
            # 0.7.20: every duration check used the decoded length; the run says why.
            summary = f"{summary} {header_note}"
        # 0.8.37 part AC: a proposal under research_hard_track_threshold gathers evidence from
        # the enabled hard-track sources (all off by default); values, ranks and scores stay.
        proposals = self._with_hard_track_evidence(inventory, proposals)
        # 0.8.62: plugin sources feed Deep Research (labelled; values, ranks and scores stay).
        proposals = self._with_plugin_evidence(inventory, proposals)
        if mismatch is None and not identity_flagged:
            proposals = self._with_exact_edition_evidence(inventory, proposals, watchdog)
            proposals = self._with_discogs_style_genres(inventory, proposals, watchdog)
            if is_manual_research():
                refresh_researched_disc_title(
                    self._musicbrainz,
                    proposals,
                    is_cancelled=None if watchdog is None else watchdog.cancellation(),
                )
        sort_page = None
        if is_manual_research():
            sort_page = _researched_sort_page(
                self._musicbrainz,
                proposals,
                is_cancelled=None if watchdog is None else watchdog.cancellation(),
            )
        pending = getattr(self._track_state, "pending_approval", None)
        if getattr(self._track_state, "run_id", None) != run_id:
            pending = None
        current_metadata = bool(
            proposals
            and pending is None
            and conflict_note is None
            and inventory.artwork_count > 0
            # 0.7.92: damaged or concatenated audio, and a later hits compilation the tags
            # agree on, are never verified as they are.
            and mismatch is None
            # 0.7.94 (A8): a file whose fingerprint names another act, a likely sound-alike
            # and an unreadable file are never verified as they are.
            and not identity_flagged
            and HITS_COMPILATION_LEAD_MARKER not in proposals[0].query_summary
            and _proposal_matches_current_metadata(
                proposals[0], inventory, plain_punctuation=self._plain_punctuation
            )
        )
        disposition = (
            "current_metadata"
            if current_metadata
            else ("review_required" if proposals else "unresolved")
        )
        check = getattr(self._track_state, "identity_check", None)
        refresh = identity_note is not None and check is not None and check.refresh is not None
        kind: ResearchSummaryKind
        if provider_unavailable and not proposals:
            kind = "provider_unavailable_refresh" if refresh else "provider_unavailable"
        else:
            kind = "fingerprint_refresh" if refresh else "answer"
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            if not work.identification_run_is_current(
                run_id
            ) or not work.claim_current_identification_projection(run_id):
                stale_summary = (
                    "Source changed while Deep Research was running; results were not applied."
                )
                work.finish_identification_run(
                    run_id,
                    status="superseded",
                    final_disposition="stale_source",
                    summary=_run_summary_with_timing(stale_summary, watchdog),
                    summary_kind="answer",
                    now=completed_at,
                )
                session.commit()
                return IdentificationOutcome(
                    "stale_source",
                    0,
                    run_id,
                    stale_summary,
                    summary_kind="answer",
                    **_outcome_timing(watchdog, timed_out=False),
                )
            _save_sort_page(work, run_id, sort_page)
            review = IdentificationReviewRepository(session)
            if (
                provider_state == "completed"
                and proposals
                and not assess_filename_proposal(
                    _source_path(inventory),
                    title=proposals[0].title,
                    artist=proposals[0].artist,
                    album=proposals[0].album,
                    current_title=inventory.title,
                    current_artist=inventory.artist,
                    current_album=inventory.album,
                ).agrees
            ):
                previous = review.previous_research_lead(_source_path(inventory), run_id=run_id)
                if repeats_researched_song(proposals[0], previous):
                    earlier_summary = proposals[0].query_summary.removesuffix(
                        f" {RESEARCH_FOUND_SAME_SONG}"
                    )
                    proposals = (
                        replace(
                            proposals[0],
                            query_summary=(f"{earlier_summary} {RESEARCH_FOUND_SAME_SONG}"),
                        ),
                        *proposals[1:],
                    )
                    summary = f"{summary} {RESEARCH_FOUND_SAME_SONG}"
            review.replace_candidates(
                _source_path(inventory),
                proposals,
                identification_run_id=run_id,
                review_required=not current_metadata,
                identification_note=(
                    summary
                    if unavailable_note is not None
                    or not proposals
                    or proposals[0].provider.startswith("Filename")
                    else None
                ),
            )
            if pending is not None:
                finish_recheck(session, inventory.id, run_id, pending)
            work.finish_identification_run(
                run_id,
                status="completed",
                final_disposition=disposition,
                summary=_run_summary_with_timing(summary, watchdog),
                summary_kind=kind,
                now=completed_at,
            )
            work.set_inventory_provider_state(
                inventory.id,
                state=provider_state,  # type: ignore[arg-type]
                now=completed_at,
            )
            session.commit()
        return IdentificationOutcome(
            disposition,
            len(proposals),
            run_id,
            summary,
            summary_kind=kind,
            **_outcome_timing(watchdog, timed_out=False),
        )

    def _with_exact_edition_evidence(
        self,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        watchdog: _ResearchWatchdog | None,
    ) -> tuple[CandidateProposal, ...]:
        gateway = self._exact_edition_gateway
        fingerprint_id = inventory.current_fingerprint_id
        if (
            gateway is None
            or not proposals
            or fingerprint_id is None
            or inventory.fingerprint_state is not FingerprintState.READY
            or inventory.fingerprint_duration_seconds is None
        ):
            return proposals
        with self._session_factory() as session:
            leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
                inventory_record_id=inventory.id, fingerprint_id=fingerprint_id, limit=64
            )
        if not leads:
            return proposals
        path = _source_path(inventory)
        try:
            before = path.lstat()
            if (
                not stat.S_ISREG(before.st_mode)
                or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (before.st_size, before.st_mtime_ns)
                != (inventory.size_bytes, inventory.modified_time_ns)
            ):
                return proposals
            keys = read_exact_edition_tag_keys(path)
            if keys is None:
                return proposals
            cancelled = None if watchdog is None else watchdog.cancellation()
            disc_toc = verified_disc_toc(path, is_cancelled=cancelled)
            if not _exact_edition_source_is_current(path, before):
                return proposals
            updated = with_exact_edition_evidence(
                proposals,
                gateway=gateway,
                identifiers=keys.musicbrainz,
                fingerprint_recordings=dict(leads),
                decoded_duration_seconds=inventory.fingerprint_duration_seconds,
                now=_as_utc(self._now()),
                is_cancelled=cancelled,
                disc_toc=disc_toc,
                discogs_gateway=self._discogs_release,
                discogs_release_id=keys.discogs_release_id,
            )
            if _exact_edition_source_is_current(path, before) and (
                disc_toc is None or disc_toc.is_current()
            ):
                return updated
        except OSError:
            # The source may be offline or have changed during a read.
            pass
        return proposals

    def _with_discogs_style_genres(
        self,
        inventory: InventoryRecord,
        proposals: tuple[CandidateProposal, ...],
        watchdog: _ResearchWatchdog | None,
    ) -> tuple[CandidateProposal, ...]:
        """0.8.58 (``genre_discogs_style_proposals``, off by default): the proven Discogs
        release's matching styles as genres of its proposals. A failure adds nothing."""

        hook = getattr(self, "_discogs_style_genres", None)
        if hook is None or not proposals:
            return proposals
        try:
            return cast(
                tuple[CandidateProposal, ...],
                hook(inventory, proposals, None if watchdog is None else watchdog.cancellation()),
            )
        except Exception:  # an optional source never fails research
            return proposals

    def _with_hard_track_evidence(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[CandidateProposal, ...]:
        """0.8.37 part AC: the enabled hard-track sources' evidence on the proposals. A source
        that fails adds nothing; research's own result stands."""

        if self._hard_track_evidence is None or not proposals:
            return proposals
        try:
            return self._hard_track_evidence(inventory, proposals)
        except Exception as error:
            logging.getLogger(__name__).info(
                "Hard-track evidence skipped: %s.", type(error).__name__
            )
            return proposals

    def _with_plugin_evidence(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[CandidateProposal, ...]:
        """0.8.62: the evidence enabled plugins' sources stored for the track, on every proposal
        (application/plugin_evidence). A failing read adds nothing; research's result stands."""

        if self._plugin_evidence is None or not proposals:
            return proposals
        try:
            return self._plugin_evidence(inventory, proposals)
        except Exception as error:
            logging.getLogger(__name__).info("Plugin evidence skipped: %s.", type(error).__name__)
            return proposals

    def _proposals(
        self,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        album_matches: tuple[WikidataOriginalAlbumMatch, ...],
        *,
        catalogs_consulted: bool = False,
        catalog_song_albums: tuple[WikidataOriginalAlbumMatch, ...] = (),
        fingerprint_leads: frozenset[str] = frozenset(),
        search_hits: Sequence[tuple[MusicBrainzSearchHit, TrackCue, float]] = (),
    ) -> tuple[CandidateProposal, ...]:
        # 0.7.91: the album titles follow album_title_source (``identify`` sets it for
        # the whole track; this keeps a direct call to the ranking the same).
        with album_title_source(self._policy.album_title_source):
            return self._with_release_positions(
                self._ranked_proposals(
                    inventory,
                    recordings,
                    album_matches,
                    catalogs_consulted=catalogs_consulted,
                    catalog_song_albums=catalog_song_albums,
                    fingerprint_leads=fingerprint_leads,
                    search_hits=search_hits,
                ),
                song_first_releases=_song_first_releases(recordings),
                act_ids=_act_ids(recordings),
                song_releases=_song_release_index(recordings),
            )

    def _ranked_proposals(
        self,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        album_matches: tuple[WikidataOriginalAlbumMatch, ...],
        **options: Any,
    ) -> tuple[CandidateProposal, ...]:
        """Ranked proposals before release positions (``_ranked_proposals_pass``).

        0.7.84 (ruling p): the act's album that carries the fingerprint's recording only on an
        edition years after its first release is the song's album (that edition) only as a last
        resort: a second pass proposes it when the first proposed nothing at all, so it never
        displaces the act's collection or a compilation research would otherwise offer (for
        example: The Who "Let's See Action", "The Who Hits 50!" and not the 2023 "Who's
        Next | Life House").
        """

        seen: list[bool] = []
        proposals = self._ranked_proposals_pass(
            inventory, recordings, album_matches, late_edition_seen=seen, **options
        )
        if proposals or not seen:
            return proposals
        return self._ranked_proposals_pass(
            inventory, recordings, album_matches, late_editions=True, **options
        )

    def _ranked_proposals_pass(
        self,
        inventory: InventoryRecord,
        recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
        album_matches: tuple[WikidataOriginalAlbumMatch, ...],
        *,
        catalogs_consulted: bool = False,
        catalog_song_albums: tuple[WikidataOriginalAlbumMatch, ...] = (),
        fingerprint_leads: frozenset[str] = frozenset(),
        search_hits: Sequence[tuple[MusicBrainzSearchHit, TrackCue, float]] = (),
        official_dates: Mapping[str, tuple[str, str]] | None = None,
        tagged_live_album: bool = False,
        fingerprint_witnesses: Sequence[MusicBrainzRecording] = (),
        tagged_live_leads: frozenset[str] | None = None,
        reuse_saved: bool = True,
        late_editions: bool = False,
        late_edition_seen: list[bool] | None = None,
    ) -> tuple[CandidateProposal, ...]:
        """Ranked proposals before release positions (read once, for the final proposals).

        ``search_hits`` are every search result of the run, opened or not; they only add the
        soundtrack-debut marker (0.7.19). ``official_dates`` (0.7.32) are the release groups
        research dated by their earliest official release, group -> (MusicBrainz's first
        release date, the official date): ``recordings`` already carry the official date; a
        proposal of such a group is marked OFFICIAL_FIRST_RELEASE_MARKER, and a reused
        proposal of one takes the official date. ``tagged_live_leads`` (0.7.35) replace
        ``fingerprint_leads`` as the recordings the fingerprint confirms against the file's
        live album (``_tagged_live_fingerprint_leads``).
        """

        official = official_dates or {}
        # 0.7.73: the album-choice rules. An act's own soundtrack album is its album (rulings e,
        # i; not an archival score, g); a duet partner's albums rank below the primary artist's (b).
        policy = self._policy
        # 0.7.84 (ruling s): the singer's band's releases count as the singer's own for the
        # ranking; their proposals are credited to the band at the end (``_with_band_credit``).
        recordings, band_releases = _with_band_releases(
            recordings, getattr(self._track_state, "singer_bands", None), policy
        )
        recordings = _with_artist_soundtracks(
            inventory,
            recordings,
            policy,
            # 0.7.90 (ruling ah): soundtracks credited only to Various Artists and their lead act.
            lead_acts=getattr(self._track_state, "soundtrack_lead_acts", None) or {},
        )
        # 0.7.92 (ruling bw): a single split between two acts counts as each track's own act's.
        recordings = _with_split_singles(recordings)
        # 0.7.92 (ruling bv): the fingerprint's recordings, for the themed-album test.
        self._track_state.fingerprint_leads = fingerprint_leads
        # 0.7.90 (ruling aa): the act's debut LP titled as a best-of collection is its album.
        recordings = self._with_debut_best_of_albums(
            inventory, recordings, policy, fingerprint_leads=fingerprint_leads
        )
        song_release_index = _song_release_index(recordings)
        partner_releases = _duet_partner_release_ids(recordings, policy)
        # 0.7.90 (ruling ao): a duet on both singers' albums the same day, credits reversed.
        same_day_duet = _same_day_duet(recordings, policy)
        if same_day_duet is not None:
            if policy.same_day_duet_albums == "single_credit":
                partner_releases = (
                    partner_releases - same_day_duet.lead_albums
                ) | same_day_duet.other_albums
            else:
                partner_releases = (
                    partner_releases - same_day_duet.lead_albums - same_day_duet.other_albums
                )
        # 0.7.84 (ruling u): the other singer's albums when the primary artist has none.
        second_artist_releases = _duet_second_artist_release_ids(recordings, policy)
        # 0.7.90 (ruling ai): the earliest-credited artist with an album carrying the song.
        first_credited_position = min(second_artist_releases.values(), default=None)

        candidates: list[tuple[float, int, CandidateProposal]] = []
        genre_context_cache: dict[tuple[str, str | None], tuple[str, ...]] = {}
        source_year = _inventory_source_year(inventory)
        source_is_collection = _inventory_source_is_collection(inventory)
        tracklist_status = getattr(self, "_catalog_album_tracklist_status", None)

        # 0.7.79 (part A): the accuracy engine ranks only its own recordings (``reuse_saved``).
        exact_snapshot_candidates: list[CandidateRecord] = []
        if reuse_saved:
            with self._session_factory() as session:
                exact_snapshot_candidates = IdentificationReviewRepository(
                    session
                ).list_exact_source_snapshot_candidates(_source_path(inventory), limit=64)
        for score, rank, reused in _retained_fingerprint_proposals(
            inventory,
            exact_snapshot_candidates,
            scope="source_snapshot",
        ):
            # A reused proposal outranks fresh research, so it must meet the original-album
            # policy against today's MusicBrainz data first (0.7.22).
            checked = _reused_under_original_album_policy(
                reused,
                _song_originals_from_recordings(
                    recordings, title=reused.title, artist=reused.artist, policy=policy
                ),
                later_edition=_reused_release_is_later_edition(reused, recordings),
            )
            if checked is not None:
                checked = _with_official_first_release(checked, official)
                candidates.append(
                    _retier_retained_proposal((score, rank, checked), inventory, album_matches)
                )
        retained_count = len(candidates)

        def genre_context(artist: str, album: str | None) -> tuple[str, ...]:
            key = (_normalize(artist), None if album is None else _normalize(album))
            cached = genre_context_cache.get(key)
            if cached is not None:
                return cached
            with self._session_factory() as session:
                values = IdentificationReviewRepository(session).list_current_genres(
                    artist=artist,
                    album=album,
                )
            genre_context_cache[key] = values
            return values

        proposable = []
        # 0.7.73: the singles this ranking proposed, and each one's order against a soundtrack.
        single_option_keys: set[tuple[str | None, str | None]] = set()
        # 0.7.84 (ruling v): catalog albums that carry only a shorter take of the song than the
        # file's own longer take, first released later elsewhere, and the recordings of that take.
        shorter_take_albums, longer_take_recordings = (
            _shorter_take_catalog_albums(
                inventory,
                recordings,
                (*album_matches, *catalog_song_albums),
                fingerprint_leads,
                policy,
            )
            if policy.longer_take == "own_first_release"
            else (frozenset(), frozenset())
        )
        single_soundtrack_orders: list[str] = []
        for recording, cue, hit, preliminary in recordings:
            filename_assessment = assess_filename_proposal(
                inventory.path,
                title=recording.title,
                artist=recording.artist_credit,
            )
            if filename_assessment.state == "artist_conflict" and _credited_performer_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            ):
                # 0.7.79: the file name credits the song's composer, as its tags do.
                filename_assessment = replace(filename_assessment, state="no_explicit_filename")
            if filename_assessment.state in {
                "title_conflict",
                "title_and_artist_conflict",
            }:
                continue
            score, evidence = _deep_evidence(inventory, cue, hit, recording, preliminary)
            if _duration_materially_conflicts(
                _local_duration(inventory), recording.duration_ms
            ) and not filename_declares_variant(inventory.path):
                # Deep Research may retain a same-title/artist candidate as a possible known
                # edition, but a material length mismatch is a strong rank penalty and remains
                # explicit evidence for human review.
                score *= 0.78
            if score < self._minimum_candidate_score:
                continue
            proposable.append(
                (recording, cue, hit, preliminary, filename_assessment, score, evidence)
            )
        # A catalog relationship counts as release-backed only through a release this loop can
        # actually propose: a recording that passes the gates above, on a release that passes
        # the chronology rules below. Nulling the catalog bridge for a backing release that is
        # dropped anyway left no proposal at all (LL Cool J "Headsprung": only the album-length
        # recording, below the score floor for the radio edit, sits on The DEFinition).
        release_backed_album_matches = {
            (match.song_entity_id, match.album_entity_id)
            for match in album_matches
            for recording, _cue, _hit, _preliminary, _assessment, _score, _evidence in proposable
            for release in recording.releases
            if _matching_album_web_result(
                recording=recording,
                release=release,
                matches=(match,),
            )
            is not None
            and original_album_rank_bonus(release, recording_artist=recording.artist_credit) >= 0.10
            and is_chronologically_plausible_original_album(
                release,
                releases=recording.releases,
                recording_artist=recording.artist_credit,
                song_on_original_album_proven=(
                    _release_has_originating_album_proof(recording, release, album_matches)
                    or self._song_on_original_tracklist(recording, release)
                ),
                policy=policy,
            )
        }
        for recording, cue, _hit, preliminary, filename_assessment, score, evidence in proposable:
            ranked_contexts = rank_release_contexts(
                recording.releases,
                policy=self._original_album_policy,
                current_album=inventory.album,
                recording_artist=recording.artist_credit,
            )
            ranked_releases = tuple(
                item
                for item in ranked_contexts
                if original_album_rank_bonus(
                    item.release,
                    recording_artist=recording.artist_credit,
                )
                >= 0.10
                and is_chronologically_plausible_original_album(
                    item.release,
                    releases=recording.releases,
                    recording_artist=recording.artist_credit,
                    song_on_original_album_proven=(
                        _release_has_originating_album_proof(recording, item.release, album_matches)
                        or self._song_on_original_tracklist(recording, item.release)
                    ),
                    policy=policy,
                )
                # 0.7.84 (ruling u, ``album_choice_duet_without_primary_album=duet_single``): the
                # other singer's album yields to the duet's own single.
                and not (
                    policy.duet_without_primary_album == "duet_single"
                    and item.release.release_id in second_artist_releases
                    and _has_song_single(recording)
                )
                # 0.7.90 (ruling ai): a later credited artist's album yields to an earlier
                # credited artist's (the credit order decides, not the dates).
                and not (
                    first_credited_position is not None
                    and second_artist_releases.get(item.release.release_id, 0)
                    > first_credited_position
                )
            )[:3]
            single_fallback = False
            # 0.7.90 (ruling aj, the VA-originals rule): the act's album carries the song only on
            # an edition that came after the song's soundtrack or compilation debut (a reissue
            # that added the hit): that edition is the song's first artist album, with its own
            # title and date (Steve Holy "Good Morning Beautiful": the Angel Eyes soundtrack,
            # 2001, then the reissue of "Blue Moon").
            kept_soundtrack: list[str] = []
            va_album_edition = (
                _va_original_album_edition(
                    inventory,
                    recording,
                    ranked_contexts,
                    recordings,
                    policy,
                    kept_soundtrack=kept_soundtrack,
                )
                if not ranked_releases
                else None
            )
            if kept_soundtrack:
                # 0.7.96 (ruling db): ``_finish`` marks the soundtrack research then leads with.
                self._track_state.reissue_soundtrack_song = kept_soundtrack[0]
            if va_album_edition is not None:
                ranked_releases = (va_album_edition,)
            if not ranked_releases:
                # A recording can predate its first LP or never belong to one. Preserve the
                # earliest official artist single/EP as a reviewable release context instead of
                # filling Album from a later retrospective merely because it has more tracks.
                ranked_releases = tuple(
                    item
                    for item in ranked_contexts
                    if is_original_single_context(
                        item.release,
                        recording_artist=recording.artist_credit,
                    )
                    # "Its single" is the one titled for the song (A-side or double A-side).
                    # A B-side sits on another song's single (Billy Ocean "Caribbean Queen" on
                    # "When the Going Gets Tough"), and an EP titled otherwise names no song.
                    and _single_names_song(item.release, recording.title)
                    # A dated remix/remaster recording cannot be carried by an older single
                    # ("Life on Mars? (2003 Ken Scott mix)" on the 1973 single).
                    and not _recording_postdates_release(recording.title, item.release)
                )[:3]
                single_fallback = bool(ranked_releases)
            # 0.7.84 (ruling p): the act's album carries the recording only on editions years
            # after its first release (a deluxe or special edition), the album's original-era
            # tracklist is known and does not list the song, and the recording has no single:
            # that edition is the song's only release, proposed with its own title and date
            # (dropped below when another recording of the song is on an album, and by
            # ``_with_edition_only_release`` when any evidence refutes it). Without the original
            # tracklist nothing tells a bonus track from a remaster MusicBrainz links only to a
            # reissue, so nothing is proposed, as before; nor for a recording the fingerprint
            # does not name, nor when the act released the song before the edition (another
            # recording's release, the file's own compilation). Only the second pass of
            # ``_ranked_proposals`` proposes it, when the first proposed nothing.
            edition_only: RankedReleaseContext | None = None
            if (
                not ranked_releases
                and policy.edition_only_release == "edition"
                # Only the recording the fingerprint names: a remaster or another recording of
                # the song on a deluxe edition says nothing about the file's own release.
                and recording.recording_id in fingerprint_leads
            ):
                edition_only = _late_edition_only_album(recording, ranked_contexts, policy)
                if edition_only is not None and (
                    _song_released_no_later(
                        inventory, recording, edition_only.release, song_release_index
                    )
                    or not self._original_tracklist_lacks_song(recording, edition_only.release)
                ):
                    edition_only = None
                if edition_only is not None and late_edition_seen is not None:
                    late_edition_seen.append(True)
                if edition_only is not None and late_editions:
                    ranked_releases = (edition_only,)
            # 0.7.84 (ruling r): the single stays the album although the act's album carried its
            # recording much later (an album the 0.7.73 later-album rule would have taken).
            kept_over_later_album = bool(
                single_fallback
                and _single_kept_over_much_later_album(recording, ranked_contexts, policy)
            )
            # 0.7.77 (ruling o, ``album_choice_ep_later_album=ep_counts``): the act's EP titled for
            # another song, released with or after the single, is the single's later album (The
            # Honeydrippers "Sea of Love" -> "Volume One").
            later_ep = (
                _later_act_ep(recording, ranked_contexts, ranked_releases)
                if single_fallback and policy.ep_later_album == "ep_counts"
                else None
            )
            # 0.7.84 (ruling z): an EP whose every track the act had released before is a
            # compilation, not the single's later album (an EP with new recordings still counts).
            repackaged_ep = bool(
                later_ep is not None
                and policy.repackage_release == "compilation"
                and self._release_repackages_earlier(later_ep.release)
            )
            if repackaged_ep:
                later_ep = None
            single_year = earliest_original_single_year(
                recording.releases, recording_artist=recording.artist_credit
            )
            independent_album = _matching_album_web_result(
                recording=recording,
                release=None,
                matches=album_matches,
            )
            if filename_assessment.state == "artist_conflict":
                # A shared title and similar duration are not proof that an explicit filename
                # artist is wrong. Permit the narrow project/self-titled exception only when the
                # resolved performer identity contains the title, a structured original-album
                # relationship independently corroborates it, and both provider and duration
                # evidence are strong. This retains Green Bullfrog-style corrections without
                # turning unrelated same-title recordings into Charlie Daniels/Austin French or
                # Jackson Browne/Pat Benatar substitutions. Artist aliases classify as agrees.
                project_identity_bridge = bool(
                    independent_album is not None
                    and _is_independent_album_catalog(independent_album)
                    and preliminary >= self._high_confidence_threshold
                    and _duration_similarity(_local_duration(inventory), recording.duration_ms)
                    >= 0.85
                    and _project_artist_contains_title(
                        recording.artist_credit,
                        recording.title,
                    )
                )
                if not project_identity_bridge:
                    continue
            explicitly_artist_owned_release = any(
                ranked.release.artist_credit
                and release_belongs_to_recording_artist(
                    ranked.release,
                    recording.artist_credit,
                )
                for ranked in ranked_releases
            )
            if independent_album is not None and not explicitly_artist_owned_release:
                # An untyped/artistless MusicBrainz link may be a collection whose secondary
                # type is incomplete. Retain the older cross-catalog guard in that narrow case.
                ranked_releases = tuple(
                    ranked
                    for ranked in ranked_releases
                    if _matching_album_web_result(
                        recording=recording,
                        release=ranked.release,
                        matches=(independent_album,),
                    )
                    is not None
                )
            # A typed, explicitly artist-owned MusicBrainz album is direct original-release
            # authority. Apple can expose a track's original recording date while returning a
            # later collection, so a differently named catalog result must not discard it. The
            # catalog remains useful when it corroborates the same album, or as a review-only
            # fallback when MusicBrainz has no eligible artist album at all.
            # Library policy: a song no artist album carries takes its single as the
            # album. That needs the catalogs to have answered and to know no album for the song,
            # and no other opened recording of the song to sit on an artist album.
            # A catalog-only "album" decades after the single is usually a posthumous or label
            # collection that no catalog types as one (Dean Martin "Dino's Christmas", 2013,
            # for a 1953 single); it counts only with a structured studio-album statement.
            catalog_album_for_single = (
                independent_album
                if independent_album is not None
                and _album_counts_after_single(
                    independent_album,
                    single_year,
                    much_later_years=policy.much_later_album_years,
                )
                else None
            )
            # 0.7.73 (ruling d): whether the act's single or a soundtrack carrying the song came
            # first. A soundtrack after the single does not count as the song's album.
            soundtrack_order = (
                _single_soundtrack_order(
                    inventory,
                    tuple(item.release for item in ranked_releases),
                    recording,
                    recordings,
                    single_year,
                    much_later_years=policy.much_later_album_years,
                    concept_albums=policy.concept_album != "not_counted",
                )
                if single_fallback
                else None
            )
            # 0.7.91 (ruling bp): a month tie with a soundtrack that carried only edits of the
            # song (every soundtrack recording is shorter than the file): the single came first
            # for the full version (Melanie B "Word Up", two weeks before the soundtrack).
            edit_single_first = bool(
                soundtrack_order == "unordered"
                and policy.soundtrack_edit_single == "single"
                and _soundtracks_carry_only_edits(
                    inventory,
                    recording,
                    recordings,
                    single_year,
                    much_later_years=policy.much_later_album_years,
                    concept_albums=policy.concept_album != "not_counted",
                )
            )
            if edit_single_first:
                soundtrack_order = "single_first"
            # 0.7.96 part A, ruling dg: a month tie with a soundtrack credited to
            # its composer (Blondie "Call Me", February 1980, and Giorgio Moroder's American
            # Gigolo): the single by default, Review under ``review``, the soundtrack (ruling al)
            # under ``soundtrack``.
            composer_month_tie = bool(
                soundtrack_order == "unordered"
                and policy.same_month_composer_soundtrack != "soundtrack"
                and _month_tied_composer_soundtrack(
                    tuple(item.release for item in ranked_releases),
                    recording,
                    recordings,
                    single_year,
                    much_later_years=policy.much_later_album_years,
                )
            )
            composer_single_first = (
                composer_month_tie and policy.same_month_composer_soundtrack == "single"
            )
            if composer_single_first:
                soundtrack_order = "single_first"
            if soundtrack_order is not None:
                single_soundtrack_orders.append(soundtrack_order)
            lead_single_first = bool(
                soundtrack_order == "single_first"
                and policy.lead_single_before_soundtrack == "artist_single"
            )
            # 0.7.84 (ruling q): a single and a soundtrack of the same day: the single counts first.
            same_day_single_first = bool(
                soundtrack_order == "same_day"
                and policy.lead_single_before_soundtrack == "artist_single"
                and policy.same_day_single_soundtrack == "artist_single"
            )
            single_only = bool(
                single_fallback
                and later_ep is None
                and catalog_album_for_single is None
                and catalogs_consulted
                # The single must be the file's own song: a title-only search can reach an
                # unrelated single (Helmet "Gigantor" -> another act's "Party Drug").
                and _research_identity_agrees(
                    inventory, title=recording.title, artist=recording.artist_credit
                )
                and not _song_has_album_elsewhere(
                    recording,
                    recordings,
                    single_year,
                    much_later_years=policy.much_later_album_years,
                    count_soundtracks=not (lead_single_first or same_day_single_first),
                    # 0.7.90 (ruling am): a concept album carries the song like a soundtrack.
                    concept_albums=policy.concept_album != "not_counted",
                    # 0.7.77 (ruling a): an album that carries another recording of the song only
                    # on a much later reissue (a demo on a remaster) is no album of the song.
                    late_edition_years=(
                        policy.late_edition_years
                        if policy.bonus_track_album == "not_counted"
                        else None
                    ),
                )
                # Catalog album relationships count before MusicBrainz classification, which can
                # miss stylized titles (P!nk "Missundaztood"), and under an album's longer title
                # (Snoop "Who Am I? (What's My Name?)" on Doggystyle).
                and not _catalog_lists_song_on_album(recording, catalog_song_albums, single_year)
            )
            release_options: tuple[RankedReleaseContext | None, ...] = ranked_releases or (None,)
            if later_ep is not None:
                release_options = (later_ep, *release_options)
            if single_fallback and catalog_album_for_single is not None:
                # A single later collected on an artist album takes that album. This recording's
                # own MusicBrainz links stop at its single; the catalog supplies the album, which
                # outranks the single below.
                release_options = (None, *ranked_releases)
            for release_rank, ranked_release in enumerate(release_options):
                release = None if ranked_release is None else ranked_release.release
                release_confidence = None if ranked_release is None else ranked_release.confidence
                web_match = _matching_album_web_result(
                    recording=recording,
                    release=release,
                    matches=album_matches,
                )
                if (
                    release is None
                    and web_match is not None
                    and (
                        web_match.song_entity_id,
                        web_match.album_entity_id,
                    )
                    in release_backed_album_matches
                ):
                    # Prefer the recording whose release-group identity independently corroborates
                    # the catalog relationship. A web-only bridge is reserved for catalogs like
                    # Joe Jackson's, where no searched recording exposes the original album at all.
                    web_match = None
                if (
                    release is None
                    and web_match is not None
                    and _normalize(web_match.album) in shorter_take_albums
                ):
                    # 0.7.84 (ruling v): the file is a longer take first released later elsewhere;
                    # the catalog album carries a shorter one (the album edit), so it is not the
                    # take's album (Marvin Gaye "I Heard It Through the Grapevine", 5:02, first on
                    # "The Big Chill", 1983, not "In the Groove", 1968, with the 3:15 edit).
                    continue
                tracklist_proven = False
                if release is None and web_match is not None and tracklist_status is not None:
                    status = tracklist_status(inventory, recording, web_match)
                    if status == "absent":
                        # The named album's own original editions do not carry this song; the
                        # catalog relationship is a later collection filed under its title.
                        continue
                    tracklist_proven = status == "proven"
                catalog_predates_recording = bool(
                    release is None
                    and web_match is not None
                    and not tracklist_proven
                    and _catalog_album_predates_recording_albums(recording, web_match)
                )
                if release_confidence is None and web_match is not None:
                    release_confidence = 0.48
                album = (
                    _album_display_title_without_edition(web_match.album)
                    if release is None and web_match is not None
                    else (None if release is None else original_album_display_title(release))
                )
                is_edition_only = bool(edition_only is not None and ranked_release is edition_only)
                # 0.7.90 (ruling aj): the album edition after the soundtrack debut.
                is_va_album_edition = bool(
                    va_album_edition is not None and ranked_release is va_album_edition
                )
                title_marker = ""
                # 0.7.91 (ruling ba): a later main edition keeps the album's title and date.
                main_edition = bool(
                    is_edition_only
                    and release is not None
                    and policy.later_main_edition_date == "original_album_date"
                    and _is_main_edition(
                        release.title,
                        release.disambiguation,
                        release.release_group_title or release.title,
                    )
                    and _within_main_edition_years(
                        release.date, release.release_group_first_release_date
                    )
                )
                if (is_edition_only or is_va_album_edition) and release is not None:
                    # 0.7.84 (ruling p): the edition's own title (and date, below).
                    album = original_album_display_title(release) if main_edition else release.title
                elif release is not None and album:
                    # 0.7.90 (rulings ae and ad): a retitled reissue's best-known (or original)
                    # title; a file written under another region's title of the album keeps it.
                    album, title_marker = _album_title_by_rulings(
                        inventory,
                        release,
                        recording.releases,
                        album,
                        policy,
                        # 0.7.90 (ruling aw): the library twins written under another title.
                        twins=self._regional_twins(inventory),
                        recording_id=recording.recording_id,
                    )
                release_group_id = (
                    web_match.musicbrainz_release_group_id
                    if release is None and web_match is not None
                    else (None if release is None else release.release_group_id)
                )
                if release is None:
                    researched_release_date = None if web_match is None else web_match.release_date
                    researched_original_release_date = researched_release_date
                else:
                    researched_release_date = release.date
                    researched_original_release_date = (
                        release.release_group_first_release_date or release.date
                        if main_edition
                        else release.date
                        if is_edition_only or is_va_album_edition
                        else release.release_group_first_release_date
                        or (None if web_match is None else web_match.release_date)
                        or release.date
                    )
                web_evidence = _web_album_evidence(recording, release, web_match)
                version_evidence = (
                    _original_album_version_evidence(inventory, recording, web_match, album_matches)
                    if release is None and web_match is not None
                    else ()
                )
                proposed_artist = _current_article_form(
                    inventory.artist,
                    artist_credit_for_policy(
                        recording.artist_credit,
                        self._featured_artist_policy,
                        self._featured_artist_join_style,
                    ),
                )
                # 0.7.90 (ruling ac, ``album_choice_duet_credit_order=release_credit``): a
                # multi-artist credit in the release's order of the same artists.
                release_order_credit = (
                    artist_credit_for_policy(
                        release.artist_credit,
                        self._featured_artist_policy,
                        self._featured_artist_join_style,
                    )
                    if policy.duet_credit_order == "release_credit"
                    and release is not None
                    and release.artist_credit
                    and reordered_credit(release.artist_credit, proposed_artist)
                    else None
                )
                if release_order_credit:
                    proposed_artist = release_order_credit
                # 0.7.91 (ruling bh): a re-release of the single that introduced this mix is
                # dated by that re-release, not by the single's first release.
                new_mix_date = (
                    _new_mix_rerelease_date(inventory, recording, release)
                    if policy.new_mix_rerelease == "own_date" and release is not None
                    else None
                )
                if new_mix_date is not None:
                    researched_original_release_date = new_mix_date
                genre_selection = select_preferred_genre(
                    album_genres=(None if web_match is None else web_match.genre,),
                    recording_genres=recording.genres,
                    album_context=genre_context(proposed_artist, album) if album else (),
                    artist_context=genre_context(proposed_artist, None),
                )
                catalog_tier = _catalog_evidence_tier(
                    recording=recording,
                    album=album,
                    release_group_id=release_group_id,
                    original_release_date=researched_original_release_date,
                    local_seconds=_local_duration(inventory),
                    matches=album_matches,
                    undated_edition=_recording_edition_is_undated(recording, release),
                    musicbrainz_dated=bool(
                        release is not None
                        and researched_original_release_date
                        and researched_original_release_date
                        in (release.release_group_first_release_date, release.date)
                    ),
                    # 0.7.90 (ruling ak): the date sources' order.
                    date_sources=date_source_order(policy.date_source_order),
                    # 0.7.97 part A: a film's premiere is no date.
                    matches_without_premieres=policy.film_premiere_dates == "ignore",
                    # 0.7.90 (ruling at): a fuller date no source contradicts.
                    refine_precision=policy.uncontradicted_precise_date == "keep_precise",
                    # 0.7.96 (ruling df): MusicBrainz's date only when it looks right.
                    musicbrainz_implausible=(
                        _implausible_musicbrainz_date(
                            recording, release, researched_original_release_date
                        )
                        if policy.implausible_musicbrainz_date == "best_reasonable"
                        and release is not None
                        else None
                    ),
                )
                researched_original_release_date = catalog_tier.original_release_date
                # 0.7.91 (ruling bm): MusicBrainz lists only a later CD reissue of an LP; the
                # original LP's year the file or a catalog gives is kept.
                lp_year = (
                    _original_lp_year(
                        inventory, album, researched_original_release_date, album_matches
                    )
                    if policy.reissue_only_catalog_date == "original_lp_year"
                    and release is not None
                    else None
                )
                if lp_year is not None:
                    researched_original_release_date = lp_year
                is_ep_album = bool(later_ep is not None and ranked_release is later_ep)
                is_single_option = bool(
                    single_fallback
                    and release is not None
                    and not is_ep_album
                    and is_original_single_context(
                        release, recording_artist=recording.artist_credit
                    )
                )
                if is_single_option and single_only:
                    release_confidence = max(
                        release_confidence or 0.0, SINGLE_ONLY_RELEASE_CONFIDENCE
                    )
                if is_ep_album:
                    release_confidence = max(
                        release_confidence or 0.0, SINGLE_ONLY_RELEASE_CONFIDENCE
                    )
                policy_markers = _single_policy_markers(
                    is_single=is_single_option,
                    single_only=single_only,
                    album=album,
                    album_year=_year_prefix(researched_original_release_date),
                    single_year=single_year,
                    source_year=source_year,
                    much_later_years=policy.much_later_album_years,
                )
                if is_single_option and single_only and lead_single_first:
                    # 0.7.73 (ruling d): the single came before the soundtrack that carries it.
                    policy_markers += f"; {LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER}"
                    if edit_single_first:
                        policy_markers += f"; {SOUNDTRACK_EDIT_SINGLE_MARKER}"
                    if composer_single_first:
                        policy_markers += f"; {SAME_MONTH_COMPOSER_SOUNDTRACK_SINGLE_MARKER}"
                if is_single_option and single_only and same_day_single_first:
                    # 0.7.84 (ruling q): the single and the soundtrack came out the same day.
                    policy_markers += f"; {SAME_DAY_SINGLE_FIRST_MARKER}"
                if is_single_option and kept_over_later_album:
                    # 0.7.84 (ruling r): the act's album carried the recording much later.
                    policy_markers += f"; {SINGLE_KEPT_OVER_LATER_ALBUM_MARKER}"
                if is_single_option and repackaged_ep:
                    # 0.7.84 (ruling z): the act's later EP only repackaged earlier releases.
                    policy_markers += f"; {REPACKAGE_COMPILATION_MARKER}"
                if is_single_option and (
                    # 0.7.90 (ruling al): a tie of the month goes to the soundtrack by default;
                    # a tie of the year alone cannot be proposed either way and stays held.
                    (
                        soundtrack_order == "unordered"
                        and (
                            policy.unordered_single_soundtrack == "review"
                            # 0.7.96 (ruling dg, ``review``): a composer soundtrack's month tie.
                            or composer_month_tie
                        )
                    )
                    or soundtrack_order == "unordered_year"
                    or (soundtrack_order == "same_day" and _same_day_pair_held(policy))
                ):
                    policy_markers += f"; {SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER}"
                if is_ep_album:
                    policy_markers += f"; {EP_LATER_ALBUM_MARKER}"
                if release_order_credit:
                    policy_markers += f"; {RELEASE_CREDIT_ORDER_MARKER}"
                if release is not None and release.split_single:
                    # 0.7.92 (ruling bw): a single split between two acts.
                    policy_markers += f"; {SPLIT_SINGLE_MARKER}"
                if title_marker:
                    policy_markers += f"; {title_marker}"
                if release is not None and release.debut_collection:
                    # 0.7.90 (ruling aa): the act's debut LP under a best-of title. 0.7.91: (bk) the
                    # act's debut LP collecting its earlier singles; (be) a label showcase album
                    # credited to the act's group name.
                    policy_markers += "; " + (
                        DEBUT_SINGLES_COLLECTION_MARKER
                        if release.collection_rule == "singles"
                        else SHOWCASE_GROUP_ALBUM_MARKER
                        if release.collection_rule == "showcase"
                        # 0.7.91 (ruling bl): the act's album came out before its single.
                        else (
                            ALBUM_BEFORE_SINGLE_REVIEW_MARKER
                            if policy.album_before_single == "review"
                            else ALBUM_BEFORE_SINGLE_FIRST_MARKER
                        )
                        if release.collection_rule == "album_before_single"
                        # 0.7.92 (ruling bv): a themed album of the act's earlier themes.
                        else THEMES_COLLECTION_ALBUM_MARKER
                        if release.collection_rule == "themes"
                        else DEBUT_BEST_OF_ALBUM_MARKER
                    )
                if is_edition_only:
                    policy_markers += f"; {EDITION_ONLY_RELEASE_MARKER}"
                if new_mix_date is not None:
                    policy_markers += f"; {NEW_MIX_RERELEASE_DATE_MARKER}"
                if lp_year is not None:
                    policy_markers += f"; {ORIGINAL_LP_YEAR_KEPT_MARKER}"
                if main_edition:
                    policy_markers += f"; {LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER}"
                if is_va_album_edition:
                    policy_markers += (
                        f"; {SOUNDTRACK_DEBUT_MARKER}; {VA_ORIGINAL_ALBUM_EDITION_MARKER}"
                    )
                if release is not None and release.artist_soundtrack is not None:
                    # 0.7.73 (rulings e and i): the act's own soundtrack album. 0.7.90 (ruling
                    # ah): a Various Artists soundtrack the act leads.
                    policy_markers += (
                        f"; {ARTIST_SOUNDTRACK_MARKER}"
                        if release.artist_soundtrack == "artist"
                        else f"; {VA_SOUNDTRACK_LEAD_ACT_MARKER}"
                        if release.artist_soundtrack == "lead"
                        else f"; {MIXED_CREDIT_SOUNDTRACK_MARKER}"
                    )
                if release is not None and release.release_id in partner_releases:
                    # 0.7.73 (ruling b): the duet partner's album, not the primary artist's.
                    policy_markers += f"; {DUET_PARTNER_ALBUM_MARKER}"
                if release is not None and same_day_duet is not None:
                    # 0.7.90 (ruling ao): the album of the artist the single credits first, or
                    # both singers' albums for Review.
                    if policy.same_day_duet_albums == "review" and (
                        release.release_id in same_day_duet.lead_albums
                        or release.release_id in same_day_duet.other_albums
                    ):
                        policy_markers += f"; {SAME_DAY_DUET_REVIEW_MARKER}"
                    elif release.release_id in same_day_duet.lead_albums:
                        policy_markers += f"; {SAME_DAY_DUET_SINGLE_CREDIT_MARKER}"
                second_artist_album = bool(
                    release is not None
                    and release.release_id in second_artist_releases
                    and policy.duet_without_primary_album == "second_artist_album"
                )
                credited_position = (
                    None if release is None else second_artist_releases.get(release.release_id)
                )
                if second_artist_album and credited_position is not None and credited_position > 1:
                    # 0.7.90 (ruling ai): no earlier credited artist has an album carrying it.
                    policy_markers += f"; {DUET_CREDITED_ARTIST_ALBUM_MARKER}"
                elif second_artist_album:
                    # 0.7.84 (ruling u): the primary artist has no album carrying the duet.
                    policy_markers += f"; {DUET_SECOND_ARTIST_ALBUM_MARKER}"
                elif release is not None and release.release_id in second_artist_releases:
                    policy_markers += f"; {DUET_SECOND_ARTIST_REVIEW_MARKER}"
                if (
                    release is not None
                    and not is_single_option
                    and recording_only_on_late_editions(
                        release,
                        releases=recording.releases,
                        maximum_years=policy.late_edition_years,
                    )
                    and (
                        _release_has_originating_album_proof(recording, release, album_matches)
                        or self._song_on_original_tracklist(recording, release)
                    )
                ):
                    policy_markers += f"; {LATE_EDITION_CATALOG_PROOF_MARKER}"
                album_year = _year_prefix(researched_original_release_date)
                if (
                    album
                    and not is_single_option
                    and source_is_collection
                    and source_year is not None
                    and album_year is not None
                    and album_year > source_year
                    and (single_year is None or single_year > source_year)
                ):
                    policy_markers += f"; {SOURCE_COMPILATION_DEBUT_MARKER}"
                if fingerprint_leads and recording.recording_id not in fingerprint_leads:
                    policy_markers += f"; {FINGERPRINT_DISAGREES_MARKER}"
                if tracklist_proven:
                    policy_markers += f"; {ORIGINAL_TRACKLIST_PROVEN_MARKER}"
                if release is not None and _is_reissue_series_edition(release):
                    policy_markers += f"; {REISSUE_SERIES_EDITION_MARKER}"
                if release is not None and (release.release_group_id or "") in official:
                    # 0.7.32: MusicBrainz dated the group by a release that is not official.
                    policy_markers += f"; {OFFICIAL_FIRST_RELEASE_MARKER}"
                if catalog_predates_recording:
                    policy_markers += f"; {CATALOG_ALBUM_PREDATES_RECORDING_MARKER}"
                if (
                    EXACT_CATALOG_TRACK_MARKER in catalog_tier.markers
                    and EXACT_CATALOG_VERSION_MARKER not in catalog_tier.markers
                    and not _recording_released_in_album_era(recording, album_year)
                ):
                    policy_markers += f"; {EDIT_ERA_UNPROVEN_MARKER}"
                # 0.7.91 (ruling bq): a studio-cast (or stage-cast) recording MusicBrainz types
                # as the act's album is credited to Various Artists (South Pacific's studio cast:
                # "Bali Ha'i").
                cast_album = bool(
                    release is not None
                    and not is_single_option
                    and release.artist_soundtrack is None
                    and policy.studio_cast_album == "various_artists"
                    and _is_cast_recording(release, recording)
                )
                if cast_album:
                    policy_markers += f"; {STUDIO_CAST_ALBUM_MARKER}"
                compilation_debut = (
                    earlier_compilation_debut(
                        researched_original_release_date,
                        recording.releases,
                        recording_artist=recording.artist_credit,
                        candidate_release_group_id=release_group_id,
                    )
                    if album
                    else None
                )
                proposal = CandidateProposal(
                    provider="musicbrainz-deep-research",
                    provider_recording_id=recording.recording_id,
                    provider_release_id=None if release is None else release.release_id,
                    title=recording.title,
                    artist=proposed_artist,
                    album=album,
                    release_group_id=release_group_id,
                    release_date=researched_release_date,
                    original_release_date=researched_original_release_date,
                    edition=None if release is None else _edition_label(release),
                    source_url=f"https://musicbrainz.org/recording/{recording.recording_id}",
                    confidence_score=score,
                    recording_confidence_score=score,
                    release_confidence_score=release_confidence,
                    rank=1,
                    query_summary=(
                        f"Deep Research used {cue.source}, MusicBrainz indexed search, "
                        "canonical recording data, local-versus-reference duration, and "
                        f"original-release chronology ({ORIGINAL_ALBUM_VERIFICATION_MARKER})"
                        + (
                            f", canonical primary {release.primary_type} release context"
                            if release is not None
                            and (release.primary_type or "").casefold() == "album"
                            and original_album_rank_bonus(
                                release, recording_artist=recording.artist_credit
                            )
                            >= 0.14
                            else ""
                        )
                        + _web_album_summary(release, web_match)
                        + (
                            "; original-album reference duration differs: exact version unverified"
                            if version_evidence
                            else ""
                        )
                        + catalog_tier.markers
                        + policy_markers
                        + (
                            f"; {EARLIER_COMPILATION_DEBUT_MARKER}"
                            if compilation_debut is not None
                            else ""
                        )
                        + ". Human review remains required."
                    ),
                    retrieved_at=recording.retrieved_at,
                    evidence=evidence
                    + _release_evidence(
                        recording,
                        release,
                        policy_summary=None if ranked_release is None else ranked_release.summary,
                        reported_first_release_date=(
                            None
                            if release is None
                            else official.get(release.release_group_id or "", (None, None))[0]
                        ),
                    )
                    + web_evidence
                    + version_evidence
                    + catalog_tier.date_evidence
                    + _genre_evidence(recording, web_match, genre_selection),
                    genre=genre_selection.value,
                    composer=None if web_match is None else web_match.composer,
                    producer=None if web_match is None else web_match.producer,
                    publisher=None if web_match is None else web_match.publisher,
                    # 0.7.73 (rulings e and i): the act's own soundtrack album is credited to it.
                    # 0.7.84 (ruling u): the other singer's album is credited to that singer.
                    album_artist=(
                        VARIOUS_ARTISTS
                        if cast_album
                        # 0.7.92 (ruling bw): a split single's album artist.
                        else _split_single_album_artist(release, proposed_artist, policy)
                        if release is not None and release.split_single
                        else proposed_artist
                        if release is not None and release.artist_soundtrack is not None
                        else (release.artist_credit or None)
                        if release is not None and second_artist_album
                        # 0.7.92: a release credited to Various Artists keeps
                        # it, so no write falls back to the performer (Animal House).
                        else VARIOUS_ARTISTS
                        if release is not None
                        and various_artists_release_credit(release)
                        # A showcase or other collection a ruling made the act's album keeps
                        # the act (rulings aa, bk, be, bl, bv).
                        and not release.debut_collection
                        else None
                    ),
                )
                if is_single_option:
                    single_option_keys.add(
                        (proposal.provider_recording_id, proposal.provider_release_id)
                    )
                rank_score = (
                    score
                    + original_album_rank_bonus(
                        release,
                        recording_artist=recording.artist_credit,
                    )
                    + _web_album_rank_bonus(release, web_match)
                )
                candidates.append((rank_score, release_rank, proposal))
        candidates[:retained_count] = _with_fresh_release_markers(
            candidates[:retained_count], candidates[retained_count:]
        )
        original_album_candidates = [
            item for item in candidates if item[2].album and item[2].album.strip() not in {"-", "—"}
        ]
        # 0.7.84 (ruling p): a later edition is the song's album only when no other proposal of the
        # song is an album or single of the act.
        original_album_candidates = _without_edition_only_beside_albums(original_album_candidates)
        # Library policy: a song that debuted on a soundtrack takes the first artist
        # album that later carried it; a much later album needs catalog proof (0.7.8). Before,
        # such proposals were dropped and the track left without a candidate.
        # 0.7.73: a single that came before the soundtrack (ruling d) did not debut on it, and the
        # act's own soundtrack album keeps its soundtrack title (rulings e and i).
        marked = [
            item
            if LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER in item[2].query_summary
            # 0.7.84 (ruling q): nor did a single of the soundtrack's own day.
            or SAME_DAY_SINGLE_FIRST_MARKER in item[2].query_summary
            else _with_soundtrack_debut_markers(
                inventory,
                recordings,
                item,
                search_hits,
                much_later_years=policy.much_later_album_years,
            )
            for item in original_album_candidates
            if not looks_like_compilation_title(
                item[2].album or "",
                soundtrack_titles=not _is_artist_soundtrack_proposal(item[2]),
            )
            # 0.7.90 (ruling aa): the act's debut LP keeps its best-of title.
            or DEBUT_BEST_OF_ALBUM_MARKER in item[2].query_summary
        ]
        # An unconflicted earlier artist album still wins; a later album that followed a
        # soundtrack debut is proposed only when it is the first artist album left.
        candidates = [
            item for item in marked if SOUNDTRACK_DEBUT_MARKER not in item[2].query_summary
        ] or marked
        # 0.7.79 (roadmap 24): the fingerprint names the performer of a composer-credited file;
        # MusicBrainz's recordings credited to the composer (a cast recording, a songbook) the
        # fingerprint does not name are not the file's, so the performer's own releases decide
        # (its soundtrack or compilation when no album carries the song).
        candidates = self._without_composer_recordings(candidates, fingerprint_leads)
        va_options: dict[str, Any] = {
            # 0.7.84 (ruling v): only the longer take's own catalog entries (its length) date its
            # first release; the shorter take's albums and singles do not.
            "album_matches": _longer_take_matches(
                inventory, (*album_matches, *catalog_song_albums), longer_take_recordings, policy
            ),
            "featured_artist_policy": self._featured_artist_policy,
            "featured_artist_join_style": self._featured_artist_join_style,
            "policy": policy,
        }
        if (
            policy.va_original_later_album == "keep_va_original"
            and candidates
            and all(
                SOUNDTRACK_DEBUT_MARKER in item[2].query_summary
                or EARLIER_COMPILATION_DEBUT_MARKER in item[2].query_summary
                for item in candidates
            )
        ):
            # 0.7.73 (``album_choice_va_original_later_album=keep_va_original``): the original
            # soundtrack or compilation stays the album although an artist album carried the song
            # later.
            top = max(item[0] for item in candidates)
            candidates = [
                (
                    top + 0.01,
                    rank,
                    replace(
                        proposal,
                        query_summary=_with_marker(proposal.query_summary, VA_ORIGINAL_KEPT_MARKER),
                    ),
                )
                for _score, rank, proposal in _va_original_candidates(
                    inventory, recordings, **va_options
                )
            ] + candidates
        # A weak but corroborating MB recording must not erase sufficient independent
        # proof. Keep real Apple IDs and the unchanged two-catalog gate; never route
        # around contradictory original releases, soundtrack debuts or later editions.
        for independent in _independent_catalog_proposals(
            inventory,
            album_matches,
            featured_artist_policy=self._featured_artist_policy,
            featured_artist_join_style=self._featured_artist_join_style,
        ):
            if _normalize(independent[2].album) in shorter_take_albums:
                # 0.7.84 (ruling v): the album of a shorter take is not the longer take's.
                continue
            if not recordings or _independent_proof_corroborates_recordings(
                inventory, independent[2], recordings, candidates
            ):
                candidates.append(independent)
        only_singles = bool(candidates) and all(
            (item[2].provider_recording_id, item[2].provider_release_id) in single_option_keys
            for item in candidates
        )
        # 0.7.77 (ruling k): research proposes other releases, but the recording the fingerprint
        # names was first released on the act's own collection.
        new_recording_collections = (
            _collection_new_recording_candidates(
                inventory,
                recordings,
                fingerprint_leads,
                policy=policy,
                featured_artist_policy=self._featured_artist_policy,
                featured_artist_join_style=self._featured_artist_join_style,
            )
            if candidates
            else []
        )
        if not candidates:
            # No artist album carries the song: its original soundtrack or compilation is the
            # album, with that release's own album artist (library policy). 0.7.73: or
            # the act's single that came before it (ruling d), or the act's own hits
            # collection a brand-new song debuted on (ruling c). 0.7.84 (ruling v): a longer take's
            # own first release.
            candidates.extend(
                _va_original_candidates(
                    inventory, recordings, own_takes=longer_take_recordings, **va_options
                )
            )
            if not candidates:
                candidates.extend(
                    _hits_collection_debut_candidates(
                        inventory,
                        recordings,
                        (),
                        policy=policy,
                        featured_artist_policy=self._featured_artist_policy,
                        featured_artist_join_style=self._featured_artist_join_style,
                    )
                )
            if not candidates:
                # 0.7.77 (ruling k): the recording the fingerprint names was first released on
                # the act's own hits, re-recordings or box-set collection.
                candidates.extend(
                    _collection_new_recording_candidates(
                        inventory,
                        recordings,
                        fingerprint_leads,
                        policy=policy,
                        featured_artist_policy=self._featured_artist_policy,
                        featured_artist_join_style=self._featured_artist_join_style,
                    )
                )
        elif all(ORIGINAL_SINGLE_MARKER in item[2].query_summary for item in candidates) or (
            only_singles
            and (
                "soundtrack_first" in single_soundtrack_orders
                # 0.7.73: a soundtrack of the single's date at the shared precision is offered
                # too; both are held (SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER). 0.7.84 (ruling q):
                # of the same day (two full dates) only under
                # album_choice_same_day_single_soundtrack=review (both held) or soundtrack (the
                # soundtrack leads); under artist_single (the default) the single does.
                or "unordered" in single_soundtrack_orders
                or "unordered_year" in single_soundtrack_orders
                or (
                    "same_day" in single_soundtrack_orders
                    and (
                        policy.same_day_single_soundtrack != "artist_single"
                        or policy.lead_single_before_soundtrack == "soundtrack"
                    )
                )
                or (
                    "single_first" in single_soundtrack_orders
                    and policy.lead_single_before_soundtrack == "soundtrack"
                )
            )
        ):
            # A soundtrack or multi-artist compilation that released the song before its single
            # is the original release (library policy; Dirty Dancing, Platinum
            # Christmas, A Very Special Christmas 2). It ranks first, still review-only (0.7.9).
            # 0.7.73: also when MusicBrainz counted that soundtrack as the song's album, which
            # kept the single from being the original single; a soundtrack after the single
            # takes the song only under ``album_choice_lead_single_before_soundtrack=soundtrack``
            # (ruling d), and one of the same date is held (SINGLE_SOUNDTRACK_ORDER_UNPROVEN).
            soundtracks = _soundtrack_before_single_candidates(
                inventory, recordings, candidates, **va_options
            )
            candidates = [*_with_order_unproven_singles(candidates, soundtracks), *soundtracks]
            if all(ORIGINAL_SINGLE_MARKER in item[2].query_summary for item in candidates):
                single_order = (
                    _hits_collection_single_order(inventory, recordings)
                    if policy.single_before_hits_collection == "single"
                    else None
                )
                if single_order == "single_first" or (
                    single_order == "unordered"
                    and policy.unordered_single_hits_collection == "single"
                ):
                    # 0.7.77 (ruling j): the act's single came out shortly before its hits
                    # collection carried the new song: the single is the album. 0.7.91 (ruling
                    # az): also when the dates cannot order them (Kenny Rogers "Lady", 1980).
                    single_marker = (
                        SINGLE_BEFORE_HITS_COLLECTION_MARKER
                        if single_order == "single_first"
                        else UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER
                    )
                    candidates = [
                        (
                            score,
                            rank,
                            replace(
                                proposal,
                                query_summary=_with_marker(proposal.query_summary, single_marker),
                            ),
                        )
                        for score, rank, proposal in candidates
                    ]
                else:
                    collections = _hits_collection_debut_candidates(
                        inventory,
                        recordings,
                        candidates,
                        policy=policy,
                        featured_artist_policy=self._featured_artist_policy,
                        featured_artist_join_style=self._featured_artist_join_style,
                    )
                    if (
                        collections
                        and single_order == "unordered"
                        and policy.unordered_single_hits_collection == "review"
                    ):
                        # 0.7.91 (ruling az, ``review``): the single and the collection both
                        # wait for Review.
                        candidates, collections = (
                            [
                                (
                                    score,
                                    rank,
                                    replace(
                                        proposal,
                                        query_summary=_with_marker(
                                            proposal.query_summary,
                                            UNORDERED_SINGLE_HITS_COLLECTION_REVIEW_MARKER,
                                        ),
                                    ),
                                )
                                for score, rank, proposal in group
                            ]
                            for group in (candidates, collections)
                        )
                    candidates.extend(collections)
        candidates = _with_collection_new_recording(candidates, new_recording_collections, policy)
        candidates = _with_later_remake_markers(
            candidates, recordings=recordings, fingerprint_leads=fingerprint_leads
        )
        candidates = [
            _with_live_source_marker(
                inventory,
                recordings,
                item,
                tagged_live_album=tagged_live_album,
                fingerprint_leads=(
                    fingerprint_leads if tagged_live_leads is None else tagged_live_leads
                ),
            )
            for item in candidates
        ]
        candidates = [_with_remix_source_marker(inventory, recordings, item) for item in candidates]
        if longer_take_recordings:
            # 0.7.84 (ruling v): the longer take's own releases are its album's candidates.
            candidates = [
                (
                    score,
                    rank,
                    replace(
                        proposal,
                        query_summary=_with_marker(proposal.query_summary, LONGER_TAKE_MARKER),
                    ),
                )
                if proposal.provider_recording_id in longer_take_recordings
                and proposal.album
                and LONGER_TAKE_MARKER not in proposal.query_summary
                else (score, rank, proposal)
                for score, rank, proposal in candidates
            ]
        candidates = _with_edit_identity(inventory, candidates, proposable)

        # 0.7.77 (release rule e): another act's or song's recording that neither the file nor
        # its fingerprint names is offered only for Review, below the file's own act's.
        @lru_cache(maxsize=64)
        def artist_id(name: str) -> str | None:
            factory = getattr(self, "_session_factory", None)
            if factory is None:
                return None
            with factory() as session:
                return IdentificationWorkRepository(session).provider_artist_id_for_name(
                    provider="musicbrainz", alias=name
                )

        candidates = _with_other_act_recordings(
            inventory,
            candidates,
            fingerprint_leads,
            policy,
            recordings=recordings,
            artist_id=artist_id,
        )
        candidates.sort(
            key=lambda item: (
                -(item[0] - _postdates_source_rank_penalty(inventory, item[2])),
                item[1],
                # 0.7.31: at the precision both dates share ("1968" is not before "1968-06-14").
                release_date_order(item[2].original_release_date),
                item[2].provider_recording_id or "",
            )
        )
        # 0.7.23: an album is not the song's original when the act's earlier album carries the
        # song or its single came eight or more years before; fresh and reused proposals alike.
        candidates = _with_earlier_original_policy(
            inventory,
            candidates,
            recordings=recordings,
            catalog_song_albums=(*album_matches, *catalog_song_albums),
            fingerprint_witnesses=fingerprint_witnesses,
            policy=policy,
            excluded_release_ids=partner_releases,
        )
        # 0.7.31: a part of the act's same-year album yields to that album ("Wheels of Fire: In
        # the Studio" to "Wheels of Fire").
        candidates = _with_album_part_policy(candidates, recordings=recordings)
        # 0.7.73 (ruling b): a duet partner's album ranks below the primary artist's album.
        candidates = _with_duet_primary_policy(inventory, candidates)
        if same_day_duet is not None and policy.same_day_duet_albums == "single_credit":
            # 0.7.90 (ruling ao): the duet credited in the order of its single.
            candidates = [
                (score, rank, _with_same_day_duet_credit(proposal, same_day_duet))
                for score, rank, proposal in candidates
            ]
        # 0.7.91 (ruling bg): the act's albums of two countries in one year: the album of the
        # act's original country leads (Herman's Hermits: the UK LP, not the US one).
        candidates = self._with_original_country_album(candidates, recordings, policy)
        # 0.7.73: a proposal the album-choice rules ranked first is first in Review too.
        candidates = _chosen_first_in_review(inventory, candidates)
        # 0.7.77 (ruling n): a single written as the album that shares its title with one of the
        # act's albums is tagged "<title> (single)".
        candidates = _with_single_title_clash(
            candidates,
            recordings,
            (*album_matches, *catalog_song_albums),
            single_option_keys,
            policy,
        )
        if band_releases:
            # 0.7.84 (ruling s): a proposal of the band's release is credited to the band.
            candidates = [
                (score, rank, _with_band_credit(proposal, band_releases, policy))
                for score, rank, proposal in candidates
            ]
        name_tag = getattr(self._track_state, "name_tag", None)
        if name_tag is not None:
            # 0.7.90 (ruling ab): the act the length chose leads, marked; the other act's
            # recordings go when the tags won; an undecided conflict waits for Review. (av) the
            # act an approved library copy's fingerprint names, marked as such.
            candidates = _with_name_tag_choice(
                candidates,
                name_tag,
                library=bool(getattr(self._track_state, "name_tag_library", False)),
            )
        soloist = getattr(self._track_state, "soloist", None)
        if soloist is not None:
            # 0.7.90 (ruling ap): the soloist's proposals lead, credited to him.
            candidates = _with_soloist_choice(candidates, soloist)
        if policy.duet_credit_order == "tag_order":
            # 0.7.90 (ruling ac): the credit in the order the file's tags name its artists.
            candidates = [
                (score, rank, _with_tag_credit_order(inventory, proposal))
                for score, rank, proposal in candidates
            ]
        # 0.7.91 (ruling bd): a recording the release credits under another name than the
        # performer's own: the credited name (marked), or the performer's name.
        candidates = [
            (score, rank, _with_credited_name_choice(proposal, recordings, policy))
            for score, rank, proposal in candidates
        ]
        if policy.charity_ensemble == "various_artists":
            # 0.7.90 (ruling ag): a charity ensemble's recording keeps album artist Various
            # Artists (USA for Africa "We Are the World", Band Aid).
            candidates = [
                (score, rank, _with_charity_ensemble_artist(proposal, policy))
                for score, rank, proposal in candidates
            ]
        return tuple(
            _ranked_proposal(item, rank, _postdates_source_rank_penalty(inventory, item))
            for rank, (_, _, item) in enumerate(candidates[: self._maximum_candidates], start=1)
        )

    def _with_release_positions(
        self,
        proposals: tuple[CandidateProposal, ...],
        *,
        song_first_releases: Sequence[tuple[str, str, int]] = (),
        act_ids: Mapping[str, str] | None = None,
        bonus_alternatives: Sequence[CandidateProposal] = (),
        song_releases: Sequence[tuple[str, str, str, MusicBrainzRelease]] = (),
    ) -> tuple[CandidateProposal, ...]:
        """The proposals with their release positions (``_positioned_proposals``), then 0.7.92's
        ruling bx: a take released only on the bonus disc of the act's own hits collection takes
        that edition and disc (``_with_hits_bonus_disc``)."""

        positioned = self._positioned_proposals(
            proposals,
            song_first_releases=song_first_releases,
            act_ids=act_ids,
            bonus_alternatives=bonus_alternatives,
            song_releases=song_releases,
        )
        return self._with_hits_bonus_disc(positioned, song_releases)

    def _is_themes_album(self, proposal: CandidateProposal) -> bool:
        """0.7.92 (ruling bv, ``album_choice_themes_collection=album``): an album the hits test
        would class as a collection of the act's earlier recordings is a themed album of the
        act's earlier themes, the act's album: credited to the act (not Various Artists), under no
        collection title, and the file's fingerprint names its track (the act's own recording), or
        its title names themes (western, film or television themes). MusicBrainz types such an
        album Album; one typed Compilation is marked by ``_with_debut_best_of_albums``."""

        if self._policy.themes_collection != "album" or not proposal.album:
            return False
        if (proposal.album_artist or "").casefold() == VARIOUS_ARTISTS.casefold():
            return False
        if looks_like_compilation_title(proposal.album):
            return False
        leads = getattr(self._track_state, "fingerprint_leads", None) or frozenset()
        return bool(
            (proposal.provider_recording_id and proposal.provider_recording_id in leads)
            or _THEMES_TITLE.search(proposal.album)
        )

    def _with_hits_bonus_disc(
        self,
        proposals: tuple[CandidateProposal, ...],
        song_releases: Sequence[tuple[str, str, str, MusicBrainzRelease]],
    ) -> tuple[CandidateProposal, ...]:
        """0.7.92 (ruling bx, extending ruling p): the leading proposal is the act's own hits
        collection, the song's recording appears in the collection's editions only on a disc after
        the first (a bonus disc: Crowded House's live "Don't Dream It's Over" on the UK edition of
        Recurring Dream, disc 2), and research knows no other release of the song by the act. That
        edition is the song's album: its own title, date and position, disc number included,
        marked HITS_BONUS_DISC_EDITION_MARKER (``bonus_disc_edition``) or
        HITS_BONUS_DISC_REVIEW_MARKER (``review``: moderate); the bonus-track and hits-collection
        marks it replaces are dropped. ``research_order`` leaves the proposals as they are. One
        cached release-group browse."""

        policy = self._policy
        if policy.hits_bonus_disc == "research_order" or not proposals:
            return proposals
        lead = proposals[0]
        summary = lead.query_summary or ""
        if (
            lead.provider != "musicbrainz-deep-research"
            or not lead.release_group_id
            or not lead.album
            or not lead.title
            or HITS_BONUS_DISC_EDITION_MARKER in summary
            or HITS_BONUS_DISC_REVIEW_MARKER in summary
            or (lead.album_artist or "").casefold() == VARIOUS_ARTISTS.casefold()
            or not (
                looks_like_compilation_title(lead.album)
                or any(marker in summary for marker in _ACT_COLLECTION_MARKERS)
            )
        ):
            return proposals
        if any(
            other.album
            and other.release_group_id != lead.release_group_id
            and _release_flag_severity(other) < 2
            and _is_same_song_by(
                other.title, other.artist, song=lead.title, song_artist=lead.artist
            )
            for other in proposals[1:]
        ):
            return proposals
        reader = getattr(self._musicbrainz, "release_group_editions", None)
        if reader is None:
            return proposals
        try:
            editions = self._musicbrainz_call(reader, lead.release_group_id)
        except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
            return proposals
        song = _without_variant(lead.title)
        recordings = {
            recording_id
            for recording_id, title, _artist, release in song_releases
            if release.release_group_id == lead.release_group_id
            and _titles_name_same_song(_without_variant(title), song)
        }
        if lead.provider_recording_id:
            recordings.add(lead.provider_recording_id)
        carried = [
            (edition, track)
            for edition in editions
            for track in edition.tracks
            if track.recording_id in recordings
        ]
        if not carried or any(
            track.disc < 2 or edition.disc_count < 2 for edition, track in carried
        ):
            return proposals
        edition, track = min(
            carried,
            key=lambda item: (
                _padded_date_parts(_date_parts(item[0].date) or (9999,)),
                item[0].release_id,
            ),
        )
        release = next(
            (
                item
                for _id, _title, _artist, item in song_releases
                if item.release_id == edition.release_id
            ),
            None,
        )
        # 0.7.95, ruling ch: a bonus disc whose take the file's fingerprint does not
        # name (another recording of the song: a live or remixed take matched by its title) is
        # not taken; the lead records the conflict.
        leads = frozenset(getattr(self._track_state, "fingerprint_leads", frozenset()) or ())
        if (
            leads
            and track.recording_id not in leads
            and policy.edition_recording == "recording_first_release"
        ):
            return self._rule_conflict_lead(
                proposals,
                rules=("(bx)", "(v)", "(ch)"),
                winner="(ch)",
                summary=(
                    f"disc {track.disc} of this collection's edition ({edition.date or 'undated'})"
                    f" carries another recording ({track.recording_id}) than the one the file's "
                    "fingerprint names, so Hits collection's bonus disc does not take it"
                ),
            )
        # 0.7.95: ruling bx extends ruling p (and so needs ruling a); with either set
        # to review the bonus-disc edition waits for Review too (application/rule_conflicts).
        review_ruling = (
            "(p)"
            if policy.edition_only_release == "review"
            else "(a)"
            if policy.bonus_track_album == "review"
            else None
        )
        marker = (
            HITS_BONUS_DISC_EDITION_MARKER
            if policy.hits_bonus_disc == "bonus_disc_edition" and review_ruling is None
            else HITS_BONUS_DISC_REVIEW_MARKER
        )
        changed = _without_marker(
            _without_marker(
                _without_marker(summary, BONUS_EDITION_TRACK_MARKER), HITS_COLLECTION_MARKER
            ),
            LATER_ALBUM_BONUS_TRACK_MARKER,
        )
        date = edition.date or lead.original_release_date or lead.release_date
        taken = replace(
            lead,
            provider_recording_id=track.recording_id,
            provider_release_id=edition.release_id,
            album=lead.album if release is None else original_album_display_title(release),
            release_date=date,
            original_release_date=date,
            edition=lead.edition if release is None else _edition_label(release),
            release_track_number=track.position,
            release_track_total=track.disc_track_count,
            release_disc_number=track.disc,
            release_disc_total=edition.disc_count,
            query_summary=_with_marker(changed, marker),
            evidence=(
                *lead.evidence,
                EvidenceItem(
                    source="MusicBrainz",
                    kind="release_chronology",
                    supports=True,
                    weight=0.5,
                    summary=(
                        f"The song's take appears only on disc {track.disc} of "
                        f"{edition.disc_count} of this collection's edition "
                        f"({edition.country or 'no country'}, {edition.date or 'undated'}), its "
                        "bonus disc (Hits collection's bonus disc)."
                    ),
                    source_url=f"https://musicbrainz.org/release/{edition.release_id}",
                    retrieved_at=lead.retrieved_at,
                ),
            ),
        )
        if review_ruling is not None and policy.hits_bonus_disc == "bonus_disc_edition":
            return self._rule_conflict_lead(
                (taken, *proposals[1:]),
                rules=("(bx)", review_ruling),
                winner=review_ruling,
                summary=(
                    "Hits collection's bonus disc would take the bonus-disc edition; "
                    f"{rule_name(review_ruling)} is set to review, and Hits collection's bonus "
                    "disc extends it, so the edition waits for Review"
                ),
            )
        return (taken, *proposals[1:])

    def _rule_conflict_lead(
        self,
        proposals: tuple[CandidateProposal, ...],
        *,
        rules: tuple[str, ...],
        winner: str,
        summary: str,
    ) -> tuple[CandidateProposal, ...]:
        """0.7.95: the lead records that two rules disagreed and the precedence's
        winner (``rule_conflict`` evidence and the informational mark), under
        ``rule_conflict_evidence = record``."""

        if not proposals:
            return proposals
        return (
            _with_rule_conflict(
                proposals[0], self._policy, rules=rules, winner=winner, summary=summary
            ),
            *proposals[1:],
        )

    def _positioned_proposals(
        self,
        proposals: tuple[CandidateProposal, ...],
        *,
        song_first_releases: Sequence[tuple[str, str, int]] = (),
        act_ids: Mapping[str, str] | None = None,
        bonus_alternatives: Sequence[CandidateProposal] = (),
        song_releases: Sequence[tuple[str, str, str, MusicBrainzRelease]] = (),
    ) -> tuple[CandidateProposal, ...]:
        """Add each leading proposal's disc/track position and flag edition bonus tracks (0.7.8).

        One cached release-group browse per proposal (at most three). A failed read leaves the
        proposal as it was: no position (the apply setting decides) and no bonus verdict.

        0.7.22: an album MATERIALLY_EARLIER_ORIGINAL_YEARS or more after the song's first release
        (``song_first_releases``) that carries it only on a later disc or as a bonus track is
        marked and ranks below an earlier album of the song (``_demote_later_album_bonus_tracks``).

        0.7.23: a release whose own tracklist gives the recording another song's title is marked
        (TRACKLIST_TITLE_MISMATCH_MARKER) and ranks below any other album of the song. The same
        browse answers it; no request is added.

        0.7.24: the bonus-track verdict follows the album's standard edition
        (``_is_bonus_edition_track``) and is decided again for a reused proposal, whose saved
        marker is dropped when the standard edition carries the song (and, off a later disc, so
        is the much-later-album bonus marker it implied). Still one browse per proposal.

        0.7.26: an album whose standard tracklist is a hits or career collection
        (``_is_hits_collection``) is marked HITS_COLLECTION_MARKER and ranks below an earlier
        release of the song. The same browse carries each track recording's first release date;
        a pre-LP-era album also reads its act's singles (``act_ids``: recording -> MusicBrainz
        artist), one cached browse per act. 0.7.73: only under
        ``album_choice_hits_collection_album=not_artist_album`` (the default).

        0.7.73 (ruling a, ``album_choice_bonus_track_album=not_counted``): a leading album that
        carries the song only as a bonus track of some editions does not count. Another proposal
        of the song that is not one ranks above it; without one, the song's original soundtrack
        or compilation (``bonus_alternatives``, the run's VA originals) does, marked
        BONUS_ONLY_ARTIST_ALBUM_MARKER (Aaliyah "Try Again": Romeo Must Die, not the 2001 album's
        bonus track). Without either it keeps its place; the marker holds it for Review.

        0.7.84 (ruling p, ``album_choice_edition_only_release=edition``): a leading proposal still
        marked as a bonus track after those rules has no other release of the song: the edition
        that added it (``song_releases``: the opened recordings' releases) is its album, with that
        edition's own title and date when it came later than the album (The Lion King "The Morning
        Report": the 2003 Special Edition), marked EDITION_ONLY_RELEASE_MARKER instead.
        """

        reader = getattr(self._musicbrainz, "release_group_editions", None)
        if reader is None:
            return proposals

        def enrich(proposal: CandidateProposal) -> CandidateProposal:
            if not proposal.release_group_id or proposal.provider not in {
                "musicbrainz-deep-research",
                "acoustid+musicbrainz",
            }:
                return proposal
            try:
                editions = self._musicbrainz_call(reader, proposal.release_group_id)
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                return proposal
            position = _release_position(
                editions,
                proposal.provider_release_id,
                proposal.provider_recording_id,
                proposal.title,
            )
            summary = proposal.query_summary
            # 0.7.91 (``album_choice_track_position_edition=original_edition``):
            # a proposal dated as the original album but proposed on a later reissue takes its
            # position from the original edition's tracklist (Ladies' Night 1/6 of the 1979 LP,
            # not 10/12 of the 2013 reissue).
            original_position = (
                _original_edition_position(editions, proposal)
                if self._policy.track_position_edition == "original_edition"
                else None
            )
            if original_position is not None and original_position != position:
                position = original_position
                summary = _with_marker(summary, ORIGINAL_EDITION_POSITION_MARKER)
            # 0.7.94 part B, A7 (``album_choice_track_position_ambiguous=omit``):
            # the song's original editions number it differently (Glitter, In Search Of...): no
            # track number is proposed.
            if (
                position is not None
                and self._policy.track_position_edition == "original_edition"
                and self._policy.track_position_ambiguous == "omit"
                and _original_positions_disagree(editions, proposal)
            ):
                position = None
                summary = _with_marker(
                    _without_marker(summary, ORIGINAL_EDITION_POSITION_MARKER),
                    TRACK_POSITION_AMBIGUOUS_MARKER,
                )
            bonus = _is_bonus_edition_track(
                editions, proposal.provider_recording_id, proposal.title
            ) and (
                # 0.7.90 (ruling aj): the edition that added the song is the album, by design.
                VA_ORIGINAL_ALBUM_EDITION_MARKER not in summary
            )
            later_disc = position is not None and position[2] >= 2 and position[3] >= 2
            if bonus and BONUS_EDITION_TRACK_MARKER not in summary:
                summary = _with_marker(summary, BONUS_EDITION_TRACK_MARKER)
            elif not bonus and BONUS_EDITION_TRACK_MARKER in summary:
                # 0.7.24: a marker carried from research before the standard-edition rule.
                summary = _without_marker(summary, BONUS_EDITION_TRACK_MARKER)
                if not later_disc:
                    summary = _without_marker(summary, LATER_ALBUM_BONUS_TRACK_MARKER)
            if (
                (bonus or later_disc)
                and LATER_ALBUM_BONUS_TRACK_MARKER not in summary
                and _album_much_later_than_song(proposal, song_first_releases)
            ):
                summary = _with_marker(summary, LATER_ALBUM_BONUS_TRACK_MARKER)
            if TRACKLIST_TITLE_MISMATCH_MARKER not in summary and _tracklist_names_another_song(
                editions,
                proposal.provider_release_id,
                proposal.provider_recording_id,
                proposal.title,
            ):
                # 0.7.23: the album's own tracklist gives the recording another song's title.
                summary = _with_marker(summary, TRACKLIST_TITLE_MISMATCH_MARKER)
            if (
                HITS_COLLECTION_MARKER not in summary
                and self._policy.hits_collection_album == "not_artist_album"
                and self._is_hits_collection(
                    replace(proposal, query_summary=summary), editions, act_ids or {}
                )
            ):
                # 0.7.26: the album collects the act's earlier recordings (Fats Domino Swings).
                # 0.7.92 (ruling bv): unless it is a themed album of the act's earlier themes
                # whose track the file's fingerprint names (Hell Bent for Leather, "Rawhide").
                summary = _with_marker(
                    summary,
                    THEMES_COLLECTION_ALBUM_MARKER
                    if self._is_themes_album(proposal)
                    else HITS_COLLECTION_MARKER,
                )
            return replace(
                proposal,
                query_summary=summary,
                release_track_number=None if position is None else position[0],
                release_track_total=None if position is None else position[1],
                release_disc_number=None if position is None else position[2],
                release_disc_total=None if position is None else position[3],
            )

        enriched = [
            enrich(proposal) if index < _MAXIMUM_POSITION_LOOKUPS else proposal
            for index, proposal in enumerate(proposals)
        ]
        reordered = _demote_later_album_bonus_tracks(enriched)
        if reordered is None:
            positioned = tuple(enriched)
        else:
            # An earlier album that moved up into the leading proposals still gets its position.
            positioned = tuple(
                replace(
                    enrich(proposal)
                    if rank <= _MAXIMUM_POSITION_LOOKUPS
                    and original_index >= _MAXIMUM_POSITION_LOOKUPS
                    else proposal,
                    rank=rank,
                )
                for rank, (original_index, proposal) in enumerate(reordered, start=1)
            )
        if self._policy.bonus_track_album == "not_counted":
            uncounted = _without_bonus_only_album(positioned, bonus_alternatives)
            if uncounted is not None:
                positioned = tuple(
                    replace(
                        enrich(proposal) if proposal in bonus_alternatives else proposal,
                        rank=rank,
                    )
                    for rank, proposal in enumerate(
                        uncounted[: max(len(positioned), self._maximum_candidates)], start=1
                    )
                )
        # 0.7.77 (release rules b, c and d): a flagged release no longer leads while research
        # found an original of the song. A proposal that moves up from beyond the positioned ones
        # is read first, so its own flags count; if it is flagged at least as badly, nothing moves.
        ranked = _with_flagged_releases_ranked(positioned, self._policy)
        if ranked is None:
            # 0.7.84 (ruling p): a bonus-track lead nothing replaced is the song's only release.
            return _with_edition_only_release(
                positioned, song_releases, self._policy, self._original_tracklist_lacks_title
            )
        leader = ranked[0]
        checked = positioned[:_MAXIMUM_POSITION_LOOKUPS]
        if not any(
            item.provider_release_id == leader.provider_release_id
            and item.provider_recording_id == leader.provider_recording_id
            for item in checked
        ):
            refreshed = enrich(leader)
            if refreshed.query_summary != leader.query_summary and _release_flag_severity(
                refreshed
            ) > _release_flag_severity(leader):
                return positioned
            ranked = [refreshed, *ranked[1:]]
        return _with_edition_only_release(
            tuple(replace(proposal, rank=rank) for rank, proposal in enumerate(ranked, start=1)),
            song_releases,
            self._policy,
            self._original_tracklist_lacks_title,
        )

    def _with_original_country_album(
        self,
        candidates: list[tuple[float, int, CandidateProposal]],
        recordings: _Recordings,
        policy: AlbumChoicePolicy,
    ) -> list[tuple[float, int, CandidateProposal]]:
        """0.7.91 (ruling bg): research's proposals with the act's original country's album first
        when the act's albums of two countries came out in the same year (the UK "Herman's
        Hermits" and the US "Introducing Herman's Hermits", 1965).

        Only when the leading proposal is an album of the act and another album of the same song
        by the act, another release group, has the same first-release year; each group's country
        is its earliest edition's among the opened recordings, and they differ. The act's country
        comes from its MusicBrainz artist lookup (one cached read, the band-membership lookup's).
        ``original_country``: the album of that country leads, marked; none of that country, or
        the country unknown: research's order. ``review``: both marked for Review.
        ``earliest_date``: research's order (before 0.7.91)."""

        if policy.debut_edition_country == "earliest_date" or len(candidates) < 2:
            return candidates
        leading = candidates[0][2]
        if not _is_act_album_proposal(leading):
            return candidates
        year = _year_prefix(leading.original_release_date or leading.release_date)
        if year is None:
            return candidates
        countries = _release_group_countries(recordings)
        tied = [
            index
            for index, (_score, _rank, proposal) in enumerate(candidates)
            if _is_act_album_proposal(proposal)
            and proposal.release_group_id
            and _year_prefix(proposal.original_release_date or proposal.release_date) == year
            and _is_same_song_by(
                proposal.title, proposal.artist, song=leading.title, song_artist=leading.artist
            )
        ]
        groups = {candidates[index][2].release_group_id for index in tied}
        group_countries = {
            group: countries.get(group or "") for group in groups if countries.get(group or "")
        }
        if len(groups) < 2 or len(set(group_countries.values())) < 2:
            return candidates
        if policy.debut_edition_country == "review":
            return [
                (
                    score,
                    rank,
                    replace(
                        proposal,
                        query_summary=_with_marker(
                            proposal.query_summary, COUNTRY_EDITIONS_REVIEW_MARKER
                        ),
                    ),
                )
                if index in tied
                else (score, rank, proposal)
                for index, (score, rank, proposal) in enumerate(candidates)
            ]
        country = self._act_country(leading.provider_recording_id, recordings)
        if country is None:
            return candidates
        original = [
            index
            for index in tied
            if group_countries.get(candidates[index][2].release_group_id) == country
        ]
        if not original or original[0] == 0:
            if original:
                score, rank, proposal = candidates[0]
                return [
                    (
                        score,
                        rank,
                        replace(
                            proposal,
                            query_summary=_with_marker(
                                proposal.query_summary, ORIGINAL_COUNTRY_EDITION_MARKER
                            ),
                        ),
                    ),
                    *candidates[1:],
                ]
            return candidates
        top = candidates[0][0]
        chosen = candidates[original[0]]
        moved = (
            top + 0.01,
            chosen[1],
            replace(
                chosen[2],
                query_summary=_with_marker(
                    chosen[2].query_summary, ORIGINAL_COUNTRY_EDITION_MARKER
                ),
            ),
        )
        return [moved, *(item for index, item in enumerate(candidates) if index != original[0])]

    def _act_country(self, recording_id: str | None, recordings: _Recordings) -> str | None:
        """The ISO country of the act of one opened recording (0.7.91, ruling bg), or None."""

        gateway = getattr(self, "_musicbrainz_bands", None)
        reader = getattr(gateway, "country", None)
        if reader is None or recording_id is None:
            return None
        for recording, _cue, _hit, _score in recordings:
            if recording.recording_id != recording_id or not recording.artist_identities:
                continue
            artist_id = recording.artist_identities[0].artist_id
            if not artist_id:
                return None
            try:
                found = self._musicbrainz_call(reader, artist_id)
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                return None
            return found if isinstance(found, str) and found else None
        return None

    def _with_debut_best_of_albums(
        self,
        inventory: InventoryRecord,
        recordings: _Recordings,
        policy: AlbumChoicePolicy,
        *,
        fingerprint_leads: frozenset[str] = frozenset(),
    ) -> list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]]:
        """The recordings with the act's debut LP under a best-of title marked as its album
        (0.7.90, ruling aa, ``album_choice_debut_best_of_album=artist_album``).

        "The Best of the Sir Douglas Quintet" (1965) was the band's first LP; MusicBrainz types it
        Album + Compilation, so it never counted as the act's album. A release that may be one
        (``is_debut_best_of_candidate``: the act's official Album titled "The Best of ...", typed
        or titled as a compilation) is its debut LP when no other album of the act among the
        opened recordings is dated earlier and its tracks are new: MusicBrainz knows the first
        release of at least half its earliest edition's tracks, and none came out more than a
        year before the LP (its lead singles may precede it). One cached release-group browse per
        such group; a failed or unknown read leaves the release as it was."""

        best_of = policy.debut_best_of_album == "artist_album"
        singles = policy.debut_singles_collection == "artist_album"
        showcase = policy.showcase_group_album == "group_album"
        album_first = policy.album_before_single != "single"
        # 0.7.92 (ruling bv): a themed album collecting the act's earlier themes, typed
        # Compilation, whose track the file's fingerprint names.
        themes = policy.themes_collection == "album" and bool(fingerprint_leads)
        if not (best_of or singles or showcase or album_first or themes):
            return list(recordings)
        reader = getattr(self._musicbrainz, "release_group_editions", None)
        if reader is None:
            best_of = False
        judged: dict[str, bool] = {}
        # 0.7.91 (rulings bk and be): release group -> the rule that made it the act's album.
        ruled: dict[str, str] = {}

        def act_album_years(artist: str | None) -> list[int]:
            years: list[int] = []
            for other, _cue, _hit, _score in recordings:
                if _artist_similarity(other.artist_credit, artist) < 0.90:
                    continue
                for release in other.releases:
                    year = _year_prefix(release.release_group_first_release_date or release.date)
                    if (
                        year is not None
                        and (release.primary_type or "").casefold() == "album"
                        and not non_original_release_status(release.status)
                        and not is_compilation_context(release, recording_artist=artist)
                    ):
                        years.append(year)
            return years

        def act_any_album_years(artist: str | None) -> list[int]:
            """0.7.91 (ruling bk): every official Album of the act, collections included."""

            years: list[int] = []
            for other, _cue, _hit, _score in recordings:
                if _artist_similarity(other.artist_credit, artist) < 0.90:
                    continue
                for release in other.releases:
                    year = _year_prefix(release.release_group_first_release_date or release.date)
                    if (
                        year is not None
                        and (release.primary_type or "").casefold() == "album"
                        and not non_original_release_status(release.status)
                        and release_belongs_to_recording_artist(release, artist)
                    ):
                        years.append(year)
            return years

        result: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]] = []
        for recording, cue, hit, score in recordings:
            marked: set[str] = set()
            if _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            ):
                for release in recording.releases:
                    group = release.release_group_id
                    if not group:
                        continue
                    if group in ruled:
                        marked.add(group)
                        continue
                    if (
                        themes
                        and recording.recording_id in fingerprint_leads
                        and _is_themes_collection(release, recording)
                    ):
                        # 0.7.92 (ruling bv): Frankie Laine's Hell Bent for Leather (1961), his
                        # western themes, collected the 1958 "Rawhide".
                        ruled[group] = "themes"
                        marked.add(group)
                        continue
                    if showcase and is_showcase_group_album(release, recording.artist_credit):
                        # 0.7.91 (ruling be): "Nas & Ill Will Records Presents QB's Finest".
                        ruled[group] = "showcase"
                        marked.add(group)
                        continue
                    if album_first and _is_album_before_single(release, recording):
                        # 0.7.91 (ruling bl): James Brown's "Night Train" LP (1961), typed
                        # Compilation, came out a year before the single (1962).
                        ruled[group] = "album_before_single"
                        marked.add(group)
                        continue
                    if (
                        not best_of
                        or reader is None
                        or not is_debut_best_of_candidate(release, recording.artist_credit)
                    ):
                        if singles and _is_debut_singles_collection(
                            release,
                            recording,
                            act_any_album_years(recording.artist_credit),
                            policy.much_later_album_years,
                        ):
                            # 0.7.91 (ruling bk): Kitty Wells' Country Hit Parade (1956).
                            ruled[group] = "singles"
                            marked.add(group)
                        continue
                    if group not in judged:
                        judged[group] = self._is_debut_best_of(
                            release,
                            [
                                *act_album_years(recording.artist_credit),
                                # The song itself came out more than a year before the LP (a
                                # collected single): no debut, without a browse.
                                *(
                                    year + 1
                                    for other in recording.releases
                                    if other.release_group_id != group
                                    and not non_original_release_status(other.status)
                                    and (
                                        year := _year_prefix(
                                            other.release_group_first_release_date or other.date
                                        )
                                    )
                                    is not None
                                ),
                            ],
                            reader,
                        )
                    if judged[group]:
                        marked.add(group)
                    elif singles and _is_debut_singles_collection(
                        release,
                        recording,
                        act_any_album_years(recording.artist_credit),
                        policy.much_later_album_years,
                    ):
                        # 0.7.91 (ruling bk): a best-of debut whose tracks are earlier singles.
                        ruled[group] = "singles"
                        marked.add(group)
            if marked:
                recording = replace(
                    recording,
                    releases=tuple(
                        replace(
                            release,
                            debut_collection=True,
                            collection_rule=ruled.get(release.release_group_id or "", "best_of"),
                        )
                        if release.release_group_id in marked
                        else release
                        for release in recording.releases
                    ),
                )
            result.append((recording, cue, hit, score))
        return result

    def _is_debut_best_of(
        self,
        release: MusicBrainzRelease,
        album_years: Sequence[int],
        reader: Callable[..., Sequence[MusicBrainzEdition]],
    ) -> bool:
        """Ruling aa's debut test of one release group (see ``_with_debut_best_of_albums``)."""

        year = _year_prefix(release.release_group_first_release_date or release.date)
        if year is None or any(other < year for other in album_years):
            return False
        try:
            editions = self._musicbrainz_call(reader, release.release_group_id)
        except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
            return False
        return _tracklist_is_new_material(editions, year)

    def _release_repackages_earlier(self, release: MusicBrainzRelease) -> bool:
        """Whether the release's group only repackages recordings released before it (0.7.84,
        ruling z): its earliest dated edition lists at least two tracks, MusicBrainz knows when
        each track's recording was first released, and every one came out before the edition
        (at the precision both dates share). One cached release-group browse; False when it
        fails or a track's first release is unknown or not earlier (a new recording)."""

        reader = getattr(self._musicbrainz, "release_group_editions", None)
        if reader is None or not release.release_group_id:
            return False
        try:
            editions = self._musicbrainz_call(reader, release.release_group_id)
        except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
            return False
        return _tracklist_repackages_earlier(editions)

    def _is_hits_collection(
        self,
        proposal: CandidateProposal,
        editions: Sequence[MusicBrainzEdition],
        act_ids: Mapping[str, str],
    ) -> bool:
        """The proposal's album is a hits or career collection of its act (0.7.26).

        Its standard tracklist (``_standard_tracklist``) meets ``_tracklist_collects_earlier``
        by the tracks' own first release dates. For an album dated PRE_LP_ERA_LAST_ALBUM_YEAR or
        earlier, whose tracks MusicBrainz often files as recordings of their own, the act's own
        singles titled for the tracks count too (``_act_singles``: one cached browse per act).
        A single, soundtrack or compilation original is not an act's album.
        """

        year = _year_prefix(proposal.original_release_date or proposal.release_date)
        folded = proposal.query_summary.casefold()
        if (
            not proposal.album
            or year is None
            or any(marker in folded for marker in _NOT_ACT_ALBUM_MARKERS)
            # 0.7.91 (ruling bk): the act's debut LP of collected singles is its album, not a
            # hits collection the singles yield to.
            or DEBUT_SINGLES_COLLECTION_MARKER in proposal.query_summary
            # 0.7.92 (ruling bv): nor is a themed album of the act's earlier themes.
            or THEMES_COLLECTION_ALBUM_MARKER in proposal.query_summary
        ):
            return False
        tracklist = _standard_tracklist(editions, proposal.provider_release_id)
        if tracklist is None:
            return False
        if _tracklist_collects_earlier(tracklist, album_year=year):
            return True
        artist_id = act_ids.get(proposal.provider_recording_id or "")
        if artist_id is None or year > PRE_LP_ERA_LAST_ALBUM_YEAR:
            return False
        singles = self._act_singles(artist_id)
        return bool(singles) and _tracklist_collects_earlier(
            tracklist, album_year=year, singles=singles
        )

    def _act_singles(self, artist_id: str) -> tuple[tuple[str, str], ...]:
        """The act's own dated singles, read once per research service; empty when unknown."""

        fetch = getattr(self._musicbrainz, "artist_singles", None)
        if not callable(fetch):
            return ()
        cache: dict[str, tuple[tuple[str, str], ...]] | None = getattr(
            self, "_artist_singles", None
        )
        if cache is None:
            cache = self._artist_singles = {}
        singles = cache.get(artist_id)
        if singles is None:
            watchdog = getattr(self, "_active_watchdog", None)
            try:
                singles = tuple(
                    self._musicbrainz_call(
                        fetch,
                        artist_id,
                        is_cancelled=None if watchdog is None else watchdog.cancellation(),
                    )
                )
            except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
                singles = ()
            cache[artist_id] = singles
        return singles


_MAXIMUM_POSITION_LOOKUPS = 3
_MINIMUM_EDITION_TRACKS = 4
_LATER_REMAKE_YEARS = 10
_RERECORDING_YEARS = 5
_LATER_REMAKE_RANK_PENALTY = 0.35
# 0.7.22: a much later album's bonus or later-disc track loses this much overall confidence
# when an earlier album of the song is proposed, so the Review queue shows that album first.
_LATER_ALBUM_BONUS_TRACK_PENALTY = 0.35


def _act_ids(
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> dict[str, str]:
    """Each opened recording's act as a MusicBrainz artist ID, when one act is credited (0.7.26)."""

    acts: dict[str, str] = {}
    for recording, _cue, _hit, _score in recordings:
        artists = {
            identity.artist_id for identity in recording.artist_identities if identity.artist_id
        }
        if len(artists) == 1:
            acts[recording.recording_id] = next(iter(artists))
    return acts


def _standard_tracklist(
    editions: Sequence[MusicBrainzEdition], release_id: str | None
) -> MusicBrainzEdition | None:
    """The album's standard tracklist for the hits-collection rule (0.7.26).

    An edition of the album's first year with at least HITS_COLLECTION_MINIMUM_TRACKS tracks and
    the fewest tracks of those: the proposed release when it is one, otherwise an earliest-dated
    one. A later edition's bonus disc of B-sides and demos, or a first-year deluxe edition's disc
    of old hits (Earth, Wind & Fire "Now, Then & Forever", 2013), says nothing about the album.
    """

    dated = [
        edition
        for edition in editions
        if edition.year is not None and len(edition.tracks) >= HITS_COLLECTION_MINIMUM_TRACKS
    ]
    if not dated:
        return None
    first = min(cast(int, edition.year) for edition in dated)
    first_year = [edition for edition in dated if edition.year == first]
    fewest = min(len(edition.tracks) for edition in first_year)
    standard = [edition for edition in first_year if len(edition.tracks) == fewest]
    own = next((edition for edition in standard if edition.release_id == release_id), None)
    return own or _earliest_editions(standard)[0]


def _collection_title_keys(title: str) -> set[str]:
    """Compact forms a tracklist title and a single's side share when they name one song
    (0.7.26): the title, without a leading bracketed part, and without a trailing annotation
    ("My Blue Heaven (Remastered)"). A bracketed part alone ("(Part 1)") names no song."""

    forms = [title]
    leading = _LEADING_TITLE_PART.match(title)
    if leading is not None:
        forms.append(title[leading.end() :])
    for form in list(forms):
        trailing = _TRAILING_ALTERNATE_TITLE.search(form)
        if trailing is not None and len(form[: trailing.start()].strip()) >= 2:
            forms.append(form[: trailing.start()])
    return {key for form in forms if (key := _compact_title(form))}


def _single_years_by_title(singles: Sequence[tuple[str, str]]) -> dict[str, int]:
    """The earliest year of the act's single under each side's title keys (0.7.26)."""

    years: dict[str, int] = {}
    for title, date in singles:
        year = _year_prefix(date)
        if year is None:
            continue
        for side in {title, *re.split(r"\s*/\s*", title)}:
            if not side.strip():
                continue
            for key in _collection_title_keys(side):
                if key not in years or year < years[key]:
                    years[key] = year
    return years


def _tracklist_collects_earlier(
    edition: MusicBrainzEdition,
    *,
    album_year: int,
    singles: Sequence[tuple[str, str]] = (),
) -> bool:
    """The tracklist of an album of ``album_year`` is a hits or career collection (0.7.26).

    A track (one per recording) is earlier when its recording was first released, or the act
    released a single titled for it (``singles``), HITS_COLLECTION_EARLIER_YEARS or more before
    the album. With at least HITS_COLLECTION_MINIMUM_TRACKS tracks, the album collects the act's
    earlier recordings when
    * most tracks are earlier (Fats Domino Swings, 1959: ten of twelve are his 1950-1957
      singles), or
    * at least a third are, from HITS_COLLECTION_DISTINCT_YEARS or more different years, the
      oldest MATERIALLY_EARLIER_ORIGINAL_YEARS or more before the album (Tito Puente "Oye como
      va", 1994: eight of eighteen recordings first released in 1956, 1958, 1962 and 1992).
    An LP that gathers the act's singles of the year before is a normal album, and so is one
    that adds a few older sides from one or two years.
    """

    by_title = _single_years_by_title(singles) if singles else {}
    firsts: dict[str, int | None] = {}
    for track in edition.tracks:
        years = [
            year
            for year in (
                _year_prefix(track.first_release_date),
                *(by_title.get(key) for key in _collection_title_keys(track.title)),
            )
            if year is not None
        ]
        first = min(years) if years else None
        previous = firsts.get(track.recording_id)
        if track.recording_id not in firsts or (
            first is not None and (previous is None or first < previous)
        ):
            firsts[track.recording_id] = first
    if len(firsts) < HITS_COLLECTION_MINIMUM_TRACKS:
        return False
    earlier = [
        year
        for year in firsts.values()
        if year is not None and album_year - year >= HITS_COLLECTION_EARLIER_YEARS
    ]
    if 2 * len(earlier) > len(firsts):
        return True
    return bool(
        earlier
        and 3 * len(earlier) >= len(firsts)
        and len(set(earlier)) >= HITS_COLLECTION_DISTINCT_YEARS
        and album_year - min(earlier) >= MATERIALLY_EARLIER_ORIGINAL_YEARS
    )


def _album_much_later_than_song(
    proposal: CandidateProposal, song_first_releases: Sequence[tuple[str, str, int]]
) -> bool:
    """The proposal's album came MATERIALLY_EARLIER_ORIGINAL_YEARS or more after the song."""

    year = _year_prefix(proposal.original_release_date or proposal.release_date)
    first = _song_first_year(proposal, song_first_releases)
    return bool(
        proposal.album
        and year is not None
        and first is not None
        and year - first >= MATERIALLY_EARLIER_ORIGINAL_YEARS
    )


def _demote_later_album_bonus_tracks(
    proposals: Sequence[CandidateProposal],
) -> list[tuple[int, CandidateProposal]] | None:
    """Rank a much later album's bonus track below an earlier album of the song (0.7.22).

    Earth, Wind & Fire "Boogie Wonderland" sits on disc 2 of the 2013 deluxe "Now, Then &
    Forever"; its album is I Am (1979). A marked proposal with an unmarked, earlier album
    proposal of the same song loses overall confidence (its recording confidence is kept) and,
    if it ranked above that album, moves just below it. Without such an album it keeps its
    place; the marker holds it for Review. Returns (original index, proposal) in the new order,
    or ``None`` when nothing changes.

    0.7.23: a release whose tracklist gives the recording another song's title
    (TRACKLIST_TITLE_MISMATCH_MARKER) yields the same way to any other album of the song, earlier
    or not (Nick Gilder: Rock America, 1980, below City Nights, 1978).

    0.7.25: so does an album dated years before the song's own single on MusicBrainz's word alone
    (ALBUM_PREDATES_SINGLE_MARKER: The Chordettes' 1950 "Little Adventures" below "Never on
    Sunday", 1959).

    0.7.26: a hits or career collection (HITS_COLLECTION_MARKER) yields to an earlier release of
    the song: an earlier album, or the song's single, also when that is the original
    (ORIGINAL_SINGLE_MARKER). Fats Domino "Blueberry Hill", a 1956 single, ranks above "Fats
    Domino Swings" (1959).
    """

    alternatives: dict[int, int] = {}
    for index, proposal in enumerate(proposals):
        year = _year_prefix(proposal.original_release_date or proposal.release_date)
        mismatch = (
            TRACKLIST_TITLE_MISMATCH_MARKER in proposal.query_summary
            or ALBUM_PREDATES_SINGLE_MARKER in proposal.query_summary
        )
        collection = HITS_COLLECTION_MARKER in proposal.query_summary and year is not None
        if (
            not mismatch
            and not collection
            and (LATER_ALBUM_BONUS_TRACK_MARKER not in proposal.query_summary or year is None)
        ):
            continue
        alternative = next(
            (
                other_index
                for other_index, other in enumerate(proposals)
                if other_index != index
                and other.album
                and LATER_ALBUM_BONUS_TRACK_MARKER not in other.query_summary
                and TRACKLIST_TITLE_MISMATCH_MARKER not in other.query_summary
                and ALBUM_PREDATES_SINGLE_MARKER not in other.query_summary
                and HITS_COLLECTION_MARKER not in other.query_summary
                and ALBUM_PART_MARKER not in other.query_summary
                # A collection yields to the song's original single too (0.7.26).
                and (collection or ORIGINAL_SINGLE_MARKER not in other.query_summary)
                and _is_same_song_by(
                    other.title, other.artist, song=proposal.title, song_artist=proposal.artist
                )
                and (
                    mismatch
                    or (
                        (
                            other_year := _year_prefix(
                                other.original_release_date or other.release_date
                            )
                        )
                        is not None
                        and year is not None
                        and other_year < year
                    )
                )
            ),
            None,
        )
        if alternative is not None:
            alternatives[index] = alternative
    if not alternatives:
        return None
    demoted = {
        index: _demoted_below(
            proposals[index], proposals[alternative], _LATER_ALBUM_BONUS_TRACK_PENALTY
        )
        for index, alternative in alternatives.items()
    }
    moved = {index for index, alternative in alternatives.items() if alternative > index}
    order: list[tuple[int, CandidateProposal]] = []
    for index, proposal in enumerate(proposals):
        if index in moved:
            continue
        order.append((index, demoted.get(index, proposal)))
        order.extend(
            (other, demoted[other]) for other in sorted(moved) if alternatives[other] == index
        )
    return order


def _song_release_index(
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> tuple[tuple[str, str, str, MusicBrainzRelease], ...]:
    """(recording ID, its title, its credit, release) of every opened recording's releases
    (0.7.84, ruling p)."""

    return tuple(
        (recording.recording_id, recording.title, recording.artist_credit, release)
        for recording, _cue, _hit, _score in recordings
        for release in recording.releases
    )


def _with_edition_only_release(
    proposals: tuple[CandidateProposal, ...],
    song_releases: Sequence[tuple[str, str, str, MusicBrainzRelease]],
    policy: AlbumChoicePolicy,
    tracklist_lacks_song: Callable[[str, int, str], bool] | None = None,
) -> tuple[CandidateProposal, ...]:
    """The proposals with a bonus-track lead taken as the song's only release (0.7.84, ruling p).

    ``album_choice_edition_only_release=edition``: the leading proposal is still marked
    BONUS_EDITION_TRACK_MARKER after the bonus-track rule of ruling a and the flagged-release
    order, so research knows no other release of the song by the act (no album, no single, no
    soundtrack that came first). The edition of its album (or of the act's own collection) that
    added the song is its album: the earliest official, dated release of the same release group
    carrying a recording of the song (``song_releases``; a full date before a year alone), with
    that edition's title and date when it came in a later year than the album's first release
    (The Lion King "The Morning Report": "The Lion King (Special Edition Soundtrack)", 2003-09-30,
    not the 1994 soundtrack), and the album's own title when it came out with the album (Deftones
    "The Boy's Republic", a White Pony bonus track of 2000). The bonus-track marker gives way to
    EDITION_ONLY_RELEASE_MARKER, which Full Auto leaves for Review (MusicBrainz may lack the
    single or B-side that came first). ``review`` keeps it as before.

    Only the song's only release is taken (``_edition_only_refuted``): never a proposal the
    fingerprint does not name, nor one with any other release flag (a remake, a collection of
    earlier recordings, a reissue, an earlier compilation or soundtrack debut, the act's single),
    nor an edition when the opened recordings show the song by the act released elsewhere no
    later than it. An edition of a later year than the album is taken only when the album's
    original-era tracklist is known and does not list the song (``tracklist_lacks_song``: release
    group, first year, title; Poe "Angry Johnny" stays on the 1995 "Hello"). A remaster
    MusicBrainz links only to a deluxe edition is no bonus track of it
    (examples: The Who "Let's See Action" on the 2023 "Who's Next | Life
    House", Tina Turner "We Don't Need Another Hero" on a 2015 "Private Dancer"). An edition
    proposal of an earlier pass, or the late-edition proposal of ``_ranked_proposals``, that such
    evidence now refutes is dropped.
    """

    if (
        policy.edition_only_release != "edition"
        # Ruling a's alternative (``album_choice_bonus_track_album=review``) keeps every bonus
        # album first and held, whatever else research found.
        or policy.bonus_track_album != "not_counted"
        or not proposals
    ):
        return proposals
    kept = tuple(
        proposal
        for proposal in proposals
        if EDITION_ONLY_RELEASE_MARKER not in proposal.query_summary
        or not _edition_only_refuted(proposal, proposal.release_date, song_releases)
    )
    if len(kept) != len(proposals):
        proposals = tuple(replace(proposal, rank=rank) for rank, proposal in enumerate(kept, 1))
        if not proposals:
            return proposals
    leading = proposals[0]
    folded = leading.query_summary.casefold()
    if (
        not leading.album
        or not leading.release_group_id
        or not leading.title
        or leading.provider != "musicbrainz-deep-research"
        or BONUS_EDITION_TRACK_MARKER not in folded
        # Another release of the song by the act that is no later collection, remake or other
        # severely flagged release (another album, a single, a soundtrack) is no "only release".
        or any(
            other.album
            and other.release_group_id != leading.release_group_id
            and _release_flag_severity(other) < 2
            and _is_same_song_by(
                other.title, other.artist, song=leading.title, song_artist=leading.artist
            )
            for other in proposals[1:]
        )
    ):
        return proposals
    song = _without_variant(leading.title)
    editions = [
        (recording_id, release, parts)
        for recording_id, title, _artist, release in song_releases
        if release.release_group_id == leading.release_group_id
        and not non_original_release_status(release.status)
        and (parts := _date_parts(release.date)) is not None
        and _titles_name_same_song(_without_variant(title), song)
    ]
    if not editions:
        return proposals
    recording_id, edition, parts = min(
        editions,
        key=lambda item: (
            item[2][0],
            -len(item[2]),
            _padded_date_parts(item[2]),
            item[1].release_id,
        ),
    )
    if _edition_only_refuted(leading, edition.date, song_releases):
        return proposals
    album_year = _year_prefix(leading.original_release_date or leading.release_date)
    later = album_year is None or parts[0] > album_year
    if later and (
        album_year is None
        or tracklist_lacks_song is None
        or not tracklist_lacks_song(leading.release_group_id, album_year, leading.title)
    ):
        return proposals
    summary = _without_marker(leading.query_summary, BONUS_EDITION_TRACK_MARKER)
    if EDITION_ONLY_RELEASE_MARKER not in summary:
        summary = _with_marker(summary, EDITION_ONLY_RELEASE_MARKER)
    # 0.7.91 (ruling ba): a later main edition (the album's own title, no deluxe or bonus edition:
    # *NSYNC's 1998 US edition) keeps the album's original title and date.
    main_edition = bool(
        later
        and policy.later_main_edition_date == "original_album_date"
        and _is_main_edition(edition.title, edition.disambiguation, leading.album)
        and _within_main_edition_years(
            edition.date, leading.original_release_date or leading.release_date
        )
    )
    if main_edition:
        summary = _with_marker(summary, LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER)
    by_edition = later and not main_edition
    taken = replace(
        leading,
        provider_recording_id=recording_id,
        provider_release_id=edition.release_id,
        album=edition.title if by_edition else leading.album,
        release_date=edition.date,
        original_release_date=edition.date if by_edition else leading.original_release_date,
        edition=_edition_label(edition),
        source_url=f"https://musicbrainz.org/recording/{recording_id}",
        query_summary=summary,
        evidence=(
            *leading.evidence,
            EvidenceItem(
                source="MusicBrainz",
                kind="release_chronology",
                supports=True,
                weight=0.5,
                summary=(
                    f'The song\'s only original release is the edition "{edition.title}" '
                    f"({edition.date}) of this album, which added it (Song only on an edition)."
                ),
                source_url=f"https://musicbrainz.org/release/{edition.release_id}",
                retrieved_at=leading.retrieved_at,
            ),
        ),
    )
    return (taken, *proposals[1:])


# 0.7.91 (ruling ba): words of a parenthetical or a disambiguation that make an edition another
# album's edition (a deluxe, special or anniversary edition, a reissue): not a main edition.
_NOT_MAIN_EDITION_WORDS = re.compile(
    r"\b(deluxe|special|expanded|anniversary|bonus|remaster(?:ed)?|collector'?s?|legacy|"
    r"limited|super|reissue|re-?release|extended|platinum|tour|soundtrack|edition\s+\d)\b",
    re.IGNORECASE,
)
_EDITION_PARENTHETICAL = re.compile(r"\s*[(\[]([^)\]]*)[)\]]\s*")


# 0.7.91 (ruling ba): a main edition comes out with the album, in another market: at most this
# many years after the album's first release (*NSYNC's US edition, ten months later). A later
# issue is a reissue, which ruling (p) dates by its own release (a 2003 edition of the 1990
# "Shake Your Money Maker").
_MAIN_EDITION_MAXIMUM_YEARS = 2


def _within_main_edition_years(edition_date: str | None, album_date: str | None) -> bool:
    """0.7.91 (ruling ba): the edition came out within :data:`_MAIN_EDITION_MAXIMUM_YEARS` of the
    album's first release (both years known)."""

    edition_year = _year_prefix(edition_date)
    album_year = _year_prefix(album_date)
    if edition_year is None or album_year is None:
        return False
    return 0 <= edition_year - album_year <= _MAIN_EDITION_MAXIMUM_YEARS


def _is_main_edition(title: str | None, disambiguation: str | None, album: str | None) -> bool:
    """0.7.91 (ruling ba): an edition that is the album itself in another country or year: its
    title is the album's (a parenthetical naming a country or an "international" edition aside),
    and neither title nor disambiguation names a deluxe, special, anniversary, bonus or reissue
    edition (*NSYNC's 1998 US edition of "*NSYNC"; "Fore! (International Edition)")."""

    if not title or not album:
        return False
    if _NOT_MAIN_EDITION_WORDS.search(title) or (
        disambiguation and _NOT_MAIN_EDITION_WORDS.search(disambiguation)
    ):
        return False
    plain = _EDITION_PARENTHETICAL.sub(" ", title).strip()
    return bool(plain) and album_title_key(plain) == album_title_key(
        _EDITION_PARENTHETICAL.sub(" ", album).strip() or album
    )


# 0.7.84 (ruling p): evidence that a release is not the song's only one: the proposal is not the
# fingerprint's recording or the file's version, the song may have debuted on the file's
# compilation or a soundtrack, or the act released the recording as a single; a catalog places
# the song on the album's original tracklist (so MusicBrainz's editions only miss it: Rozalla
# "Everybody's Free"); or the album is the duet partner's, not the act's.
_EDITION_ONLY_REFUTING_MARKERS = (
    FINGERPRINT_DISAGREES_MARKER,
    OTHER_VERSION_MARKER,
    SOURCE_COMPILATION_DEBUT_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    SINGLE_LATER_ALBUM_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    LATE_EDITION_CATALOG_PROOF_MARKER,
    ORIGINAL_TRACKLIST_PROVEN_MARKER,
    DUET_PARTNER_ALBUM_MARKER,
)


def _edition_only_refuted(
    proposal: CandidateProposal,
    edition_date: str | None,
    song_releases: Sequence[tuple[str, str, str, MusicBrainzRelease]],
) -> bool:
    """Evidence that the edition (dated ``edition_date``) is not the song's only release (0.7.84,
    ruling p): a refuting marker, any release flag but the bonus-track one, or an official release
    of the song by the act in another release group (``song_releases``) dated no later than the
    edition at the precision both dates share (the same year counts when either is a year)."""

    summary = _without_marker(proposal.query_summary, BONUS_EDITION_TRACK_MARKER)
    if any(marker in summary for marker in _EDITION_ONLY_REFUTING_MARKERS):
        return True
    if _release_flag_severity(replace(proposal, query_summary=summary)) > 0:
        return True
    edition_parts = _date_parts(edition_date)
    if edition_parts is None or not proposal.title:
        return True
    for _recording_id, title, artist, release in song_releases:
        if (
            release.release_group_id == proposal.release_group_id
            or non_original_release_status(release.status)
            or not _is_same_song_by(title, artist, song=proposal.title, song_artist=proposal.artist)
        ):
            continue
        parts = _date_parts(release.date)
        if parts is None:
            continue
        shared = min(len(parts), len(edition_parts))
        if parts[:shared] <= edition_parts[:shared]:
            return True
    return False


def _without_bonus_only_album(
    proposals: Sequence[CandidateProposal],
    alternatives: Sequence[CandidateProposal],
) -> list[CandidateProposal] | None:
    """Proposals in which a leading bonus-track album no longer leads (0.7.73, ruling a).

    The leading proposal is an act's album marked BONUS_EDITION_TRACK_MARKER: the song is a
    bonus track of some of its editions, which does not make it the song's album. Another
    proposal of the same song that is not a bonus track (an album or the act's single) moves
    above it; without one, the song's original soundtrack or compilation (``alternatives``)
    does, marked BONUS_ONLY_ARTIST_ALBUM_MARKER. The album loses 0.35 overall confidence and
    ranks just below. Returns None when nothing changes.
    """

    if not proposals:
        return None
    leading = proposals[0]
    folded = leading.query_summary.casefold()
    if (
        not leading.album
        or BONUS_EDITION_TRACK_MARKER not in folded
        or any(marker in folded for marker in _NOT_ACT_ALBUM_MARKERS)
    ):
        return None
    alternative = next(
        (
            index
            for index, other in enumerate(proposals[1:], start=1)
            if other.album
            and not any(
                marker in other.query_summary.casefold()
                for marker in (
                    BONUS_EDITION_TRACK_MARKER,
                    LATER_ALBUM_BONUS_TRACK_MARKER,
                    TRACKLIST_TITLE_MISMATCH_MARKER,
                    ALBUM_PREDATES_SINGLE_MARKER,
                    HITS_COLLECTION_MARKER,
                    ALBUM_PART_MARKER,
                )
            )
            and _is_same_song_by(
                other.title, other.artist, song=leading.title, song_artist=leading.artist
            )
        ),
        None,
    )
    if alternative is not None:
        demoted = _demoted_below(leading, proposals[alternative], _LATER_ALBUM_BONUS_TRACK_PENALTY)
        return [
            *proposals[1 : alternative + 1],
            demoted,
            *proposals[alternative + 1 :],
        ]
    kept = [
        replace(
            item,
            query_summary=_with_marker(item.query_summary, BONUS_ONLY_ARTIST_ALBUM_MARKER),
        )
        for item in alternatives
        if VA_ORIGINAL_MARKER in item.query_summary
    ]
    if not kept:
        return None
    first = kept[0]
    demoted = _demoted_below(leading, kept[-1], _LATER_ALBUM_BONUS_TRACK_PENALTY)
    return [
        *kept,
        demoted,
        *(
            _demoted_below(other, first, 0.0)
            if _review_queue_score(other) >= _review_queue_score(first)
            else other
            for other in proposals[1:]
        ),
    ]


# 0.7.77 (release rules b-d): evidence that a release is not the song's original album. A
# severely flagged release is another recording, a later collection or not the song's album at
# all; a mildly flagged one may still be the album, from a later or partial edition.
_SEVERE_RELEASE_FLAGS = (
    LATER_REMAKE_MARKER,
    MATERIALLY_LATER_ALBUM_MARKER,
    HITS_COLLECTION_MARKER,
    ALBUM_PREDATES_SINGLE_MARKER,
    TRACKLIST_TITLE_MISMATCH_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    ALBUM_PART_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    OTHER_SONG_RECORDING_MARKER,
)
_MILD_RELEASE_FLAGS = (
    BONUS_EDITION_TRACK_MARKER,
    UNDATED_EDITION_MARKER,
    REISSUE_SERIES_EDITION_MARKER,
    EARLIER_COMPILATION_DEBUT_MARKER,
    CATALOG_ONLY_MARKER,
)
# Review shows only proposals of at least this release confidence (``IdentificationReview
# Repository``), unless their evidence is a governed album fallback.
_REVIEW_VISIBLE_RELEASE_CONFIDENCE = 0.44
# The act's own collection a ruling chose as the song's album: a brand-new song first released on
# it (c, 0.7.73) or a new recording first released on it (k, 0.7.77).
_RULING_CHOSEN_COLLECTION_MARKERS = (
    HITS_COLLECTION_DEBUT_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    # 0.7.90 (ruling aa): the act's debut LP under a best-of title.
    DEBUT_BEST_OF_ALBUM_MARKER,
    # 0.7.91: (bk) the act's debut LP of collected singles; (be) a label showcase album.
    DEBUT_SINGLES_COLLECTION_MARKER,
    SHOWCASE_GROUP_ALBUM_MARKER,
)


def _release_flag_severity(proposal: CandidateProposal) -> int:
    """2: not the song's original (a remake, a later collection, a materially later album ...);
    1: maybe its album, from a later or partial edition (a bonus track, an undated or reissue
    edition, a catalog-only album, an earlier compilation debut); 0: no such evidence (0.7.77).

    A soundtrack or compilation original that is a multi-artist hits or series compilation (its
    title says so: "100% Hits: The Best of '96") is a later compilation too.
    """

    summary = proposal.query_summary.casefold()
    if any(marker.casefold() in summary for marker in _SEVERE_RELEASE_FLAGS):
        return 2
    if (
        VA_ORIGINAL_MARKER in summary
        and proposal.album
        and not looks_like_soundtrack_title(proposal.album)
        and looks_like_compilation_title(proposal.album, soundtrack_titles=False)
    ):
        return 2
    if any(marker.casefold() in summary for marker in _MILD_RELEASE_FLAGS):
        return 1
    return 0


# Flags that judge the whole album (release group) or the recording: another edition of the same
# album, or another release of the same recording, shares them (0.7.77).
_GROUP_RELEASE_FLAGS = (
    BONUS_EDITION_TRACK_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    HITS_COLLECTION_MARKER,
    ALBUM_PART_MARKER,
    MATERIALLY_LATER_ALBUM_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
)
_RECORDING_RELEASE_FLAGS = (
    LATER_REMAKE_MARKER,
    EARLIER_COMPILATION_DEBUT_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    OTHER_SONG_RECORDING_MARKER,
)


def _has_group_flag(proposal: CandidateProposal) -> bool:
    folded = proposal.query_summary.casefold()
    return any(marker.casefold() in folded for marker in _GROUP_RELEASE_FLAGS)


def _shares_flag_scope(flagged: CandidateProposal, other: CandidateProposal) -> bool:
    """``other`` is another edition of the album, or another release of the recording, a flag
    of ``flagged`` judges: it is no alternative to it (0.7.77; an unread edition of a bonus-track
    album has the same standard edition)."""

    folded = flagged.query_summary.casefold()
    if (
        flagged.release_group_id
        and other.release_group_id == flagged.release_group_id
        and _has_group_flag(flagged)
    ):
        return True
    return bool(
        flagged.provider_recording_id
        and other.provider_recording_id == flagged.provider_recording_id
        and any(marker.casefold() in folded for marker in _RECORDING_RELEASE_FLAGS)
    )


def _single_like_proposal(proposal: CandidateProposal) -> bool:
    """A proposal of the act's single titled for the song (its album names the song)."""

    if not proposal.album or not proposal.title:
        return False
    song = _without_variant(proposal.title)
    # A double A-side single names the song in one of its segments ("Don't Forbid Me /
    # Anastasia").
    return any(
        _titles_name_same_song(_without_variant(segment), song)
        for segment in (proposal.album, *title_segments(proposal.album))
    )


def _later_edition_of(proposal: CandidateProposal, other: CandidateProposal) -> bool:
    """``proposal`` is a later or undated edition of the album ``other`` proposes, with the same
    recording (0.7.77, release rule d: a 1997 Japanese "40oz. to Freedom" against the 1992 US
    release; a 2023 reissue against the 1982 release)."""

    if (
        not proposal.release_group_id
        or proposal.release_group_id != other.release_group_id
        or proposal.provider_recording_id != other.provider_recording_id
        or proposal.provider_release_id == other.provider_release_id
    ):
        return False
    mine = _date_parts(proposal.release_date)
    theirs = _date_parts(other.release_date)
    if theirs is None:
        return False
    if mine is None:
        return True
    return mine[0] > theirs[0]


def _with_flagged_releases_ranked(
    proposals: Sequence[CandidateProposal], policy: AlbumChoicePolicy
) -> list[CandidateProposal] | None:
    """The proposals with a flagged release no longer leading Review (0.7.77, release rules b-d).

    ``album_choice_flagged_release_rank=below_original``: when the proposal Review would show
    (the highest Review score among visible proposals) carries evidence that it is not the
    song's original album (``_release_flag_severity``), or is a later or undated edition of an
    album another proposal names with its original edition, the best less flagged proposal of the
    same song by the same act leads instead and the flagged ones rank below it. A single of the
    song that Review would not show (its release confidence is below Review's) leads only against
    a severely flagged album dated after it: it becomes visible, marked ONLY_LATER_ALBUMS_MARKER
    (held for Review). Returns None when nothing changes.
    """

    if policy.flagged_release_rank != "below_original" or len(proposals) < 2:
        return None
    visible = [
        proposal
        for proposal in proposals
        if (proposal.release_confidence_score or 0.0) >= _REVIEW_VISIBLE_RELEASE_CONFIDENCE
    ]
    if not visible:
        return None
    shown = max(visible, key=_review_queue_score)
    if any(marker in shown.query_summary for marker in _RULING_CHOSEN_COLLECTION_MARKERS):
        # The act's collection a ruling chose as the album (c, k) is no flagged collection.
        return None
    severity = _release_flag_severity(shown)
    later_edition = (
        None
        if _has_group_flag(shown)
        else next(
            (
                other
                for other in proposals
                if other is not shown
                and _release_flag_severity(other) <= severity
                and _later_edition_of(shown, other)
            ),
            None,
        )
    )
    if severity == 0 and later_edition is None:
        return None
    alternatives = [
        other
        for other in proposals
        if other is not shown
        and other.album
        and _is_same_song_by(other.title, other.artist, song=shown.title, song_artist=shown.artist)
        and (
            (_release_flag_severity(other) < severity and not _shares_flag_scope(shown, other))
            or other is later_edition
        )
    ]
    if not alternatives:
        return None
    alternative = min(
        alternatives,
        key=lambda other: (
            _release_flag_severity(other),
            (other.release_confidence_score or 0.0) < _REVIEW_VISIBLE_RELEASE_CONFIDENCE,
            -_review_queue_score(other),
            proposals.index(other),
        ),
    )
    chosen = proposals.index(alternative)
    if (alternative.release_confidence_score or 0.0) < _REVIEW_VISIBLE_RELEASE_CONFIDENCE:
        shown_date = _date_parts(shown.original_release_date or shown.release_date)
        own_date = _date_parts(alternative.original_release_date or alternative.release_date)
        if (
            severity < 2
            or not _single_like_proposal(alternative)
            or shown_date is None
            or own_date is None
            or own_date[0] > shown_date[0]
        ):
            return None
        alternative = replace(
            alternative,
            release_confidence_score=SINGLE_ONLY_RELEASE_CONFIDENCE,
            query_summary=_with_marker(alternative.query_summary, ONLY_LATER_ALBUMS_MARKER),
        )
    floor = _release_flag_severity(alternative)
    # The proposal that moved up is held for Review: research ranked it below the flagged one.
    alternative = replace(
        alternative,
        query_summary=_with_marker(alternative.query_summary, FLAGGED_RELEASE_ALTERNATIVE_MARKER),
    )
    leading = [alternative]
    rest: list[CandidateProposal] = []
    for index, proposal in enumerate(proposals):
        if index == chosen:
            continue
        flagged = _release_flag_severity(proposal) > floor or proposal is shown
        if flagged and _review_queue_score(proposal) >= _review_queue_score(alternative):
            rest.append(_demoted_below(proposal, alternative, 0.0))
        else:
            rest.append(proposal)
    return [*leading, *rest]


def _names_file_act(
    inventory: InventoryRecord,
    artist: str,
    lead: MusicBrainzArtistIdentity | None,
    artist_id: Callable[[str], str | None] | None,
) -> bool | None:
    """Whether ``artist`` names the act the file's tags or name credit (0.7.77); None when the
    file names no act (a generic or missing artist and no artist in the file name)."""

    acts: list[str] = []
    identity = explicit_filename_identity(inventory.path)
    if identity is not None and identity[0] and _normalize(identity[0]) not in _GENERIC_ARTISTS:
        acts.append(identity[0])
    if _normalize(inventory.artist) not in _GENERIC_ARTISTS and inventory.artist:
        acts.append(inventory.artist)
    if not acts:
        return None
    # Compare the leads before using credit similarity. A guest alone used to
    # match the entire "A feat. B" credit through the token subset test.
    proposed = without_featured_credit(artist)
    names = (
        {
            _normalize(n)
            for n in (lead.credited_name, lead.canonical_name, lead.sort_name, *lead.aliases)
        }
        - {"", *_GENERIC_ARTISTS}
        if lead and lead.artist_id
        else set()
    )
    # Never borrow an identity from a different credit on this recording.
    linked = _normalize(proposed) in names or _normalize(_lead_credited_artist(proposed)) in names
    for act in acts:
        own = without_featured_credit(act)
        if names_tribute_of(own, proposed) or names_tribute_of(proposed, own):
            continue
        if linked and lead:
            # A unique provider ID beats a coincidental spelling match. A guest's
            # aliases or those from a different recording cannot establish this link.
            known = artist_id(own) if artist_id else None
            if known is not None:
                if known == lead.artist_id:
                    return True
                continue
            if _normalize(own) in names:
                return True
        if credits_name_same_act(own, proposed) or credits_name_same_act(
            _lead_credited_artist(own), _lead_credited_artist(proposed)
        ):
            return True
    return False


def _names_file_song(inventory: InventoryRecord, title: str | None) -> bool | None:
    """Whether ``title`` names the song the file's tags or name name (0.7.77); None when the file
    names no title."""

    titles: list[str] = [inventory.title] if inventory.title else []
    identity = explicit_filename_identity(inventory.path)
    if identity is not None and identity[1]:
        titles.append(identity[1])
    if not titles:
        return None
    if not title:
        return False
    return any(
        _titles_name_same_song(
            without_featured_credit(_without_variant(own)),
            without_featured_credit(_without_variant(title)),
        )
        for own in titles
    )


def _with_other_act_recordings(
    inventory: InventoryRecord,
    candidates: Sequence[tuple[float, int, CandidateProposal]],
    fingerprint_leads: frozenset[str],
    policy: AlbumChoicePolicy,
    *,
    recordings: _Recordings = (),
    artist_id: Callable[[str], str | None] | None = None,
) -> list[tuple[float, int, CandidateProposal]]:
    """Proposals of another act's or song's recording, offered only for Review (0.7.77, fix e).

    ``album_choice_other_act_recording=review_only``: a Deep Research proposal whose artist is
    not the act the file's tags or name credit, or whose title is not the song they name, and
    whose recording the file's fingerprint does not name, is a title-only, file-name or wrong-tag
    match (Seven Mary Three "Shelf Life" proposed as Northeast Party House's 2020 song). When the
    fingerprint names other recordings it is dropped; otherwise it is marked
    OTHER_ACT_RECORDING_MARKER (held for Review) and loses 0.35 overall confidence, below every
    proposal of the file's own act and song.
    """

    if policy.other_act_recording != "review_only" or not candidates:
        return list(candidates)
    leads = {
        recording.recording_id: recording.artist_identities[0]
        for recording, *_ in recordings
        if recording.artist_identities
    }
    result: list[tuple[float, int, CandidateProposal]] = []
    marked = False
    for score, rank, proposal in candidates:
        if (
            proposal.provider != "musicbrainz-deep-research"
            or (proposal.provider_recording_id or "") in fingerprint_leads
        ):
            result.append((score, rank, proposal))
            continue
        act = _names_file_act(
            inventory, proposal.artist, leads.get(proposal.provider_recording_id or ""), artist_id
        )
        song = _names_file_song(inventory, proposal.title)
        if act is not False and song is not False:
            result.append((score, rank, proposal))
            continue
        if fingerprint_leads:
            continue
        marked = True
        marker = OTHER_ACT_RECORDING_MARKER if act is False else OTHER_SONG_RECORDING_MARKER
        result.append(
            (
                score - _OTHER_ACT_RECORDING_PENALTY,
                rank,
                replace(
                    proposal,
                    confidence_score=max(
                        0.0, proposal.confidence_score - _OTHER_ACT_RECORDING_PENALTY
                    ),
                    recording_confidence_score=(
                        proposal.recording_confidence_score
                        if proposal.recording_confidence_score is not None
                        else proposal.confidence_score
                    ),
                    query_summary=_with_marker(proposal.query_summary, marker),
                ),
            )
        )
    if not marked:
        return result

    def held(proposal: CandidateProposal) -> bool:
        return any(
            m in proposal.query_summary
            for m in (OTHER_ACT_RECORDING_MARKER, OTHER_SONG_RECORDING_MARKER)
        )

    own = [item for item in result if not held(item[2])]
    if not own:
        return result
    best = max(own, key=lambda item: _review_queue_score(item[2]))[2]
    return [
        (score, rank, _demoted_below(proposal, best, 0.0))
        if held(proposal) and _review_queue_score(proposal) >= _review_queue_score(best)
        else (score, rank, proposal)
        for score, rank, proposal in result
    ]


_OTHER_ACT_RECORDING_PENALTY = 0.35
# 0.7.79: MusicBrainz work-relationship lookups one track may request (credit_model_work_lookups).
_MAXIMUM_WORK_CREDIT_LOOKUPS = 2


def _demoted_below(
    proposal: CandidateProposal, alternative: CandidateProposal, penalty: float
) -> CandidateProposal:
    """``proposal`` with ``penalty`` less overall confidence, and below ``alternative`` in the
    Review queue's order (0.7.23); its recording (identity) confidence is kept.

    A fixed penalty left Rock America (0.99 - 0.35) above City Nights (0.62, an edit's album
    version), so Review still showed the demoted album first.
    """

    bonus = _review_queue_score(proposal) - proposal.confidence_score
    ceiling = _review_queue_score(alternative) - bonus - 0.01
    return replace(
        proposal,
        confidence_score=max(0.0, min(proposal.confidence_score - penalty, ceiling)),
        recording_confidence_score=(
            proposal.recording_confidence_score
            if proposal.recording_confidence_score is not None
            else proposal.confidence_score
        ),
    )


def _with_official_first_release(
    proposal: CandidateProposal, official_dates: Mapping[str, tuple[str, str]]
) -> CandidateProposal:
    """A reused proposal of an album research dated by its earliest official release (0.7.32).

    A proposal reused from the source's earlier run keeps its saved date, which may be the date
    MusicBrainz took from a promotional, bootleg or pseudo-release edition. When this run read the
    group's earliest official release (``official_dates``: group -> (MusicBrainz's date, the
    official date)) and the saved date is clearly earlier, at the precision both share, the
    proposal takes the official date and is marked OFFICIAL_FIRST_RELEASE_MARKER.
    """

    found = official_dates.get(proposal.release_group_id or "")
    saved = _date_parts(proposal.original_release_date)
    first = None if found is None else _date_parts(found[1])
    if found is None or saved is None or first is None:
        return proposal
    shared = min(len(saved), len(first))
    if saved[:shared] >= first[:shared]:
        return proposal
    summary = proposal.query_summary
    if OFFICIAL_FIRST_RELEASE_MARKER not in summary:
        summary = _with_marker(summary, OFFICIAL_FIRST_RELEASE_MARKER)
    return replace(proposal, original_release_date=found[1], query_summary=summary)


def _with_marker(summary: str, marker: str) -> str:
    ending = ". Human review remains required."
    if ending in summary:
        return summary.replace(ending, f"; {marker}{ending}", 1)
    return f"{summary.rstrip('.')}; {marker}."


def _without_marker(summary: str, marker: str) -> str:
    """The summary without a review marker that ``_with_marker`` added or research carried."""

    return summary.replace(f"; {marker}", "")


def _edition_track_for(
    edition: MusicBrainzEdition, recording_id: str | None, title: str | None
) -> MusicBrainzEditionTrack | None:
    for track in edition.tracks:
        if recording_id and track.recording_id == recording_id:
            return track
    key = _compact_title(title) if title else ""
    if key:
        for track in edition.tracks:
            if _compact_title(track.title) == key:
                return track
    return None


def _release_position(
    editions: Sequence[MusicBrainzEdition],
    release_id: str | None,
    recording_id: str | None,
    title: str | None,
) -> tuple[int, int, int, int] | None:
    """(track, tracks on the disc, disc, discs) of the song on its proposed release.

    The proposed edition is used when it lists the song; otherwise the earliest-dated edition
    that does. ``None`` when no edition lists it.
    """

    ordered = [edition for edition in editions if edition.release_id == release_id] + sorted(
        (edition for edition in editions if edition.release_id != release_id),
        key=lambda edition: edition.date or "9999",
    )
    for edition in ordered:
        track = _edition_track_for(edition, recording_id, title)
        if track is not None:
            return track.position, track.disc_track_count, track.disc, edition.disc_count
    return None


def _original_edition_position(
    editions: Sequence[MusicBrainzEdition], proposal: CandidateProposal
) -> tuple[int, int, int, int] | None:
    """(track, tracks on the disc, disc, discs) of the song on the album's original edition when
    the proposal is dated as the original but proposed on a later edition, else None (0.7.91).

    The proposal's own edition is later than its original release (a later year): the earliest
    dated edition of the original year that lists the song gives the position, else the earliest
    dated edition that does (an edition that added the song, ruling p). Research proposed later
    reissues and expanded editions (Ladies' Night 2013 10/12 for 1/6, Sex Packets 2026 19/19 for
    1/14, Appetite for Destruction's Locked N' Loaded 36/39 for 9/12)."""

    original_year = _year_prefix(proposal.original_release_date)
    edition_year = _year_prefix(proposal.release_date)
    if original_year is None or edition_year is None or edition_year <= original_year:
        return None
    dated = sorted(
        (
            (parts, edition)
            for edition in editions
            if (parts := _date_parts(edition.date, placeholder_year=True)) is not None
        ),
        key=lambda item: (_padded_date_parts(item[0]), item[1].release_id),
    )
    carrying = [
        (parts, edition, track)
        for parts, edition in dated
        if (track := _edition_track_for(edition, proposal.provider_recording_id, proposal.title))
        is not None
    ]
    if not carrying:
        return None
    of_year = [item for item in carrying if item[0][0] == original_year]
    _parts, edition, track = (of_year or carrying)[0]
    return track.position, track.disc_track_count, track.disc, edition.disc_count


def _running_position(edition: MusicBrainzEdition, track: MusicBrainzEditionTrack) -> int:
    """The track's place in the edition's whole running order: the tracks of the discs before it
    plus its position (a double LP and a single CD of one programme give the same place)."""

    discs = {item.disc: item.disc_track_count for item in edition.tracks}
    return sum(count for disc, count in discs.items() if disc < track.disc) + track.position


def _original_positions_disagree(
    editions: Sequence[MusicBrainzEdition], proposal: CandidateProposal
) -> bool:
    """0.7.94 (A7): the proposal is dated as the original but proposed on a later edition (the
    case ``_original_edition_position`` answers), and the album's original editions of that year
    that carry the song give it different places in their running order (an edition inserting a
    track, another programme): no one track number is the song's (``track_position_ambiguous``).
    A double LP and a CD of one programme agree (``_running_position``)."""

    original_year = _year_prefix(proposal.original_release_date)
    edition_year = _year_prefix(proposal.release_date)
    if original_year is None or edition_year is None or edition_year <= original_year:
        return False
    places = {
        _running_position(edition, track)
        for edition in editions
        if (parts := _date_parts(edition.date, placeholder_year=True)) is not None
        and parts[0] == original_year
        and (track := _edition_track_for(edition, proposal.provider_recording_id, proposal.title))
        is not None
    }
    return len(places) > 1


def _is_bonus_edition_track(
    editions: Sequence[MusicBrainzEdition], recording_id: str | None, title: str | None
) -> bool:
    """The album's standard edition does not carry the song, while another edition does.

    Editions count from four tracks. 0.7.8 marked a song some but not all first-year editions
    carried; 0.7.9 added a song that joined the album only on a later edition (Aerosmith "I
    Don't Want to Miss a Thing" on a 1998 "Nine Lives" reissue), which is unchanged.

    0.7.24 (resolver 23): one first-year edition without the song made standard album tracks
    bonus tracks: a VHS (Janet Jackson "Escapade" on Rhythm Nation 1814), a partial or
    translated listing, a combined "Holiday / Boulevard of Broken Dreams" track, an alternate
    title ("Get It On" on the UK Electric Warrior) or an annotated one ("Jamaica Farewell (Based
    On Traditional Aire)"). Now:
    * an edition carries the song by recording, title, alternate title, a title without a
      remaster or annotation qualifier, or one part of a combined title (``_track_title_keys``);
      a version qualifier ("[radio version]") names another recording;
    * the earliest official release is the first-year editions of the earliest date, to the
      month or day when any first-year edition is dated that precisely;
    * the standard edition's editions are the first-year editions with the tracklist of an
      earliest one: one holds most tracks of the other (``_EditionTracklist.same_programme``),
      as an edition with added bonus tracks holds the standard one; a video, a translated
      listing or another programme under the same album (the US "Help!") is not;
    * the song is an album track only when more of those editions carry it than lack it, and
      more of the earliest ones do too. Otherwise it is a bonus track: XTC "Dear God" on
      Skylarking (most first-year editions lack it), Sean Paul "(When You Gonna) Give It Up to Me"
      on Just Like You (its earliest edition lacks it), The Police "Murder by Numbers" on
      Synchronicity (the LPs lack it).
    MusicBrainz is browsed for official editions only, so promos, bootlegs and pseudo-releases
    never count.
    """

    keys = _song_title_keys(title) if title else frozenset()
    dated = [
        edition
        for edition in editions
        if edition.year is not None and len(edition.tracks) >= _MINIMUM_EDITION_TRACKS
    ]
    if not dated or not (keys or recording_id):
        return False
    tracklists = {edition.release_id: _EditionTracklist.of(edition) for edition in dated}
    recordings = frozenset((recording_id,) if recording_id else ())

    def carries(edition: MusicBrainzEdition) -> bool:
        return tracklists[edition.release_id].carries(recordings, keys)

    first = min(cast(int, edition.year) for edition in dated)
    first_year = [edition for edition in dated if edition.year == first]
    if not any(carries(edition) for edition in first_year):
        # The song joined the album only on a later edition (0.7.9).
        return any(cast(int, edition.year) > first and carries(edition) for edition in dated)
    earliest = _earliest_editions(first_year)
    standard = [
        edition
        for edition in first_year
        if any(
            edition is release
            or tracklists[edition.release_id].same_programme(tracklists[release.release_id])
            for release in earliest
        )
    ]
    carrying = sum(1 for edition in standard if carries(edition))
    earliest_carrying = sum(1 for edition in earliest if carries(edition))
    return (
        len(standard) - carrying >= carrying
        or len(earliest) - earliest_carrying >= earliest_carrying
    )


# 0.7.24: two editions share one tracklist when one holds at least this share of the other's
# tracks (by recording or title).
_SAME_PROGRAMME_SHARE = 0.75
# 0.7.24: a tracklist title in two languages, "De Nuevo En Ruta = On the Road Again".
_DUAL_TITLE = re.compile(r"\s+/\s+|\s+=\s+")
# 0.7.24: a leading bracketed part of a title, "(They Long to Be) Close to You".
_LEADING_TITLE_PART = re.compile(r"^\s*[\(\[][^\(\)\[\]]{2,60}[\)\]]\s*(?=\S)")
# 0.7.24: a trailing credit or source note: "(feat. Jay-Z)", "(from Buster)", "(aka ...)".
_CREDIT_QUALIFIER = re.compile(
    r"^(?:(?:feat|featuring|ft|with|from|theme from|love theme from|aka|based on|"
    r"taken from)\b|a\.k\.a\.)",
    re.IGNORECASE,
)
# 0.7.24: a trailing qualifier that keeps the recording: "(remastered)", "(2011 Remaster)",
# "(mono)" on a digital reissue dated like the original (Duran Duran, 1981-06-15).
_SAME_RECORDING_QUALIFIER = re.compile(
    r"^(?:(?:19|20)\d\d\s+)?(?:digital(?:ly)?\s+)?re-?master(?:ed)?(?:\s+(?:19|20)\d\d)?"
    r"(?:\s+version)?$|^(?:mono|stereo)(?:\s+(?:mix|version))?$|^(?:19|20)\d\d$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _EditionTracklist:
    """One edition's tracks as (recording, title keys), for the bonus-track rule (0.7.24)."""

    tracks: tuple[tuple[str, frozenset[str]], ...]
    recordings: frozenset[str]
    keys: frozenset[str]

    @classmethod
    def of(cls, edition: MusicBrainzEdition) -> _EditionTracklist:
        tracks = tuple(
            (track.recording_id, _track_title_keys(track.title)) for track in edition.tracks
        )
        return cls(
            tracks=tracks,
            recordings=frozenset(recording for recording, _keys in tracks),
            keys=frozenset(key for _recording, keys in tracks for key in keys),
        )

    def carries(self, recordings: frozenset[str], keys: frozenset[str]) -> bool:
        return not (self.recordings.isdisjoint(recordings) and self.keys.isdisjoint(keys))

    def held_by(self, other: _EditionTracklist) -> float:
        """The share of this edition's tracks that ``other`` also lists."""

        held = sum(
            1
            for recording, keys in self.tracks
            if recording in other.recordings or not keys.isdisjoint(other.keys)
        )
        return held / len(self.tracks) if self.tracks else 0.0

    def same_programme(self, other: _EditionTracklist) -> bool:
        return max(self.held_by(other), other.held_by(self)) >= _SAME_PROGRAMME_SHARE


def _track_title_keys(title: str) -> frozenset[str]:
    """Comparison keys one tracklist title answers to (0.7.24).

    The whole title and each part of a combined or two-language title ("Holiday / Boulevard of
    Broken Dreams", "Two Hearts / [incidental music]", "De Nuevo En Ruta = On the Road Again"),
    in the forms ``_title_forms`` gives with every annotation dropped ("Jamaica Farewell (Based
    On Traditional Aire)" is "Jamaica Farewell"). A version qualifier stays part of the title:
    "(When You Gonna) Give It Up to Me [radio version]" is not the album track.
    """

    parts = _DUAL_TITLE.split(" / ".join(title_segments(title) or (title,)))
    return frozenset(key for part in (title, *parts) for key in _title_forms(part, listed=True))


def _song_title_keys(title: str) -> frozenset[str]:
    """Keys a tracklist title must share to carry the proposed song (0.7.24).

    ``_title_forms`` of the song's title. Only a remaster, mono or credit note ("feat.", "from",
    "aka") is dropped from it: "The Red Rooster (rehearsal)" and "Around the Way Girl (Marley
    Rub)" are not the album tracks of those names.
    """

    return frozenset(_title_forms(title, listed=False))


def _title_forms(title: str, *, listed: bool) -> set[str]:
    """Compact forms of one title for the bonus-track rule (0.7.24).

    The title; without a leading bracketed part ("(They Long to Be) Close to You" is "Close to
    You"); without a trailing remaster or mono note ("Planet Earth (remastered)"), a credit note,
    or, for a tracklist title (``listed``), any annotation that is not a version; and a trailing
    alternate title of two or more words ("Bang a Gong (Get It On)" is also "Get It On").
    """

    forms = [title]
    leading = _LEADING_TITLE_PART.match(title)
    if leading is not None:
        forms.append(title[leading.end() :])
    for form in list(forms):
        found = _TRAILING_ALTERNATE_TITLE.search(form)
        if found is None:
            continue
        qualifier = found.group(1).strip()
        base = form[: found.start()].strip()
        version = title_qualifier_names_version(qualifier)
        if len(base) >= 2 and (
            _SAME_RECORDING_QUALIFIER.match(qualifier)
            or _CREDIT_QUALIFIER.match(qualifier)
            or (listed and not version)
        ):
            forms.append(base)
        if not version and not _CREDIT_QUALIFIER.match(qualifier) and len(qualifier.split()) >= 2:
            forms.append(qualifier)
    return {key for form in forms if (key := _compact_title(form))}


def _earliest_editions(editions: Sequence[MusicBrainzEdition]) -> list[MusicBrainzEdition]:
    """The editions of the earliest release date (0.7.24).

    A year-only date says nothing about the order within its year, so when any edition is dated
    to the month or day, only those decide.
    """

    precise = [edition for edition in editions if edition.date and len(edition.date) >= 7]
    pool = precise or list(editions)
    earliest = min(edition.date or "9999" for edition in pool)
    return [edition for edition in pool if (edition.date or "9999") == earliest]


def _with_later_remake_markers(
    candidates: list[tuple[float, int, CandidateProposal]],
    *,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]] = (),
    fingerprint_leads: frozenset[str] = frozenset(),
) -> list[tuple[float, int, CandidateProposal]]:
    """Mark a proposal that is a much later, different recording of the song.

    Against the other proposals (0.7.8): ten or more years later, demoted. Against every
    same-title recording of the act found in search (0.7.9): five or more years after the act
    first released the song while the fingerprint names other recordings (Bill Justis 1969,
    Muddy Waters "Electric Mud", Brook Benton 1977, Sparks "Plagiarism"); marked, not demoted,
    because a single later collected on an album can look alike.
    """

    dated = [
        (year, proposal)
        for _score, _rank, proposal in candidates
        if (year := _year_prefix(proposal.original_release_date or proposal.release_date))
        is not None
    ]
    first_release: dict[tuple[str, str], int] = {}
    for recording, _cue, _hit, _score in recordings:
        years = [
            year
            for release in recording.releases
            if (year := _year_prefix(release.release_group_first_release_date or release.date))
            is not None
        ]
        if years:
            key = (_compact_title(recording.title), _without_article(recording.artist_credit))
            first_release[key] = min(first_release.get(key, 9999), min(years))
    result: list[tuple[float, int, CandidateProposal]] = []
    for score, rank, proposal in candidates:
        year = _year_prefix(proposal.original_release_date or proposal.release_date)
        remake = year is not None and any(
            other_year <= year - _LATER_REMAKE_YEARS
            and other.provider_recording_id != proposal.provider_recording_id
            and _compact_title(other.title) == _compact_title(proposal.title)
            and _without_article(other.artist) == _without_article(proposal.artist)
            for other_year, other in dated
        )
        earliest = first_release.get(
            (_compact_title(proposal.title), _without_article(proposal.artist))
        )
        rerecorded = bool(
            not remake
            and year is not None
            and earliest is not None
            and year - earliest >= _RERECORDING_YEARS
            and fingerprint_leads
            and proposal.provider_recording_id not in fingerprint_leads
        )
        if (remake or rerecorded) and LATER_REMAKE_MARKER not in proposal.query_summary:
            proposal = replace(
                proposal, query_summary=_with_marker(proposal.query_summary, LATER_REMAKE_MARKER)
            )
            if remake:
                score -= _LATER_REMAKE_RANK_PENALTY
        result.append((score, rank, proposal))
    return result


def _source_is_live(
    inventory: InventoryRecord,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> bool:
    """The file's own album is a concert recording: by title, or MusicBrainz types it Live."""

    album = inventory.album
    if looks_like_live_album_title(album):
        return True
    key = _normalize(album)
    return bool(
        key
        and any(
            _normalize(release.title) == key
            and "live" in {kind.casefold() for kind in release.secondary_types}
            for recording, _cue, _hit, _score in recordings
            for release in recording.releases
        )
    )


def _with_live_source_marker(
    inventory: InventoryRecord,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    item: tuple[float, int, CandidateProposal],
    *,
    tagged_live_album: bool = False,
    fingerprint_leads: frozenset[str] = frozenset(),
) -> tuple[float, int, CandidateProposal]:
    """Mark a studio proposal for a file from a live album (Woodstock 94, Dance Craze; 0.7.9).

    0.7.33: ``tagged_live_album`` (the file's own album is a live release of its act, by
    ``DeepResearchService._tagged_album_is_live``) marks a proposal of another album unless the
    file's fingerprint names the proposed recording (``fingerprint_leads``) or the album is
    itself a live release: The Band "It Makes No Difference" from "The Last Waltz" is not the
    studio take on "Northern Lights - Southern Cross" unless the audio says so.
    """

    score, rank, proposal = item
    if LIVE_SOURCE_MARKER in proposal.query_summary or looks_like_live_album_title(proposal.album):
        return item
    if not _source_is_live(inventory, recordings) and not (
        tagged_live_album
        and _studio_proposal_of_tagged_live_album(
            inventory, recordings, proposal, fingerprint_leads
        )
    ):
        return item
    return (
        score,
        rank,
        replace(proposal, query_summary=_with_marker(proposal.query_summary, LIVE_SOURCE_MARKER)),
    )


def _studio_proposal_of_tagged_live_album(
    inventory: InventoryRecord,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    proposal: CandidateProposal,
    fingerprint_leads: frozenset[str],
) -> bool:
    """Another album than the file's live one, of a recording its fingerprint does not name."""

    album = proposal.album or ""
    if (
        not album
        or proposal.provider_recording_id in fingerprint_leads
        or album_title_key(base_album_title(album))
        == album_title_key(base_album_title(inventory.album or ""))
    ):
        return False
    return not any(
        release.release_group_id is not None
        and release.release_group_id == proposal.release_group_id
        and "live" in {kind.casefold() for kind in release.secondary_types}
        for recording, _cue, _hit, _score in recordings
        for release in recording.releases
    )


def fingerprint_live_album_score(
    inventory: InventoryRecord,
    leads: Sequence[tuple[str, float]],
    recording_for: Callable[[str], MusicBrainzRecording | None],
) -> float | None:
    """The fingerprint's best score for its recording on the file's own live album (0.7.35).

    ``leads`` are the AcoustID matches on the file's fingerprint, (recording, best score), best
    first; ``recording_for`` reads a recording without a request (None when unknown). The first
    recording that agrees with the file's title and act (``_research_identity_agrees``), does not
    conflict with its length and has a release or album group of the file's album title
    (``base_album_title``, ``album_title_key``) typed Live by MusicBrainz gives the score. The
    Moody Blues "The Voice" tagged "A Night at Red Rocks": c57eab89, score 1.0.
    """

    key = album_title_key(base_album_title(inventory.album or ""))
    if not key:
        return None
    local_seconds = _local_duration(inventory)
    for recording_id, score in leads:
        recording = recording_for(recording_id)
        if (
            recording is None
            or not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            )
            or _duration_materially_conflicts(local_seconds, recording.duration_ms)
        ):
            continue
        if any(
            "live" in {kind.casefold() for kind in release.secondary_types}
            and any(
                album_title_key(base_album_title(name)) == key
                for name in (release.title, release.release_group_title)
                if name
            )
            for release in recording.releases
        ):
            return score
    return None


def _source_is_remix(
    inventory: InventoryRecord,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> bool:
    """The file's own album is a remix album: by title, or MusicBrainz types it Remix/DJ-mix."""

    album = inventory.album
    if looks_like_remix_album_title(album):
        return True
    key = _normalize(album)
    return bool(
        key
        and any(
            _normalize(release.title) == key
            and {"remix", "dj-mix"} & {kind.casefold() for kind in release.secondary_types}
            for recording, _cue, _hit, _score in recordings
            for release in recording.releases
        )
    )


def _with_remix_source_marker(
    inventory: InventoryRecord,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    item: tuple[float, int, CandidateProposal],
) -> tuple[float, int, CandidateProposal]:
    """Mark an album proposal for a longer file from a remix album (0.7.10).

    An extended or 12-inch mix from "Greatest Mixes" or "You Can Dance" is another version of
    the album track, which the parent-album policy for (shorter) edits does not cover.
    """

    score, rank, proposal = item
    if REMIX_SOURCE_MARKER in proposal.query_summary or looks_like_remix_album_title(
        proposal.album
    ):
        return item
    local_seconds = _local_duration(inventory)
    album_ms = next(
        (
            recording.duration_ms
            for recording, _cue, _hit, _score in recordings
            if recording.recording_id == proposal.provider_recording_id and recording.duration_ms
        ),
        None,
    )
    if (
        local_seconds is None
        or album_ms is None
        or local_seconds <= album_ms / 1000 * 1.10
        or not _source_is_remix(inventory, recordings)
    ):
        return item
    return (
        score,
        rank,
        replace(proposal, query_summary=_with_marker(proposal.query_summary, REMIX_SOURCE_MARKER)),
    )


def _with_edit_identity(
    inventory: InventoryRecord,
    candidates: list[tuple[float, int, CandidateProposal]],
    proposable: Sequence[tuple[Any, ...]],
) -> list[tuple[float, int, CandidateProposal]]:
    """Score an edit's identity on its own recording, keeping the parent album (0.7.9).

    A single or radio edit is shorter than the album recording the proposal names, so the
    album recording's length penalty used to fail Full Auto's identity check although the song
    is proven on that album. When search also found the act's same-title recording whose length
    matches the file, that recording's score is the identity confidence.

    0.7.34: a file more than MUCH_LONGER_FILE_RATIO times as long as the proposal's recording is
    no edit of it but another performance (Lou Rawls "World of Trouble", 441.6 s, matched the
    442 s recording on "The Legendary Lou Rawls" and lent its 0.99 to the 191.5 s recording on
    "Black and Blue", which went strong). That proposal keeps its own, length-penalised score.
    A shorter file (Journey "Journey From Eden", 44% shorter than the album take) and a file
    somewhat longer than a single edit (the album version, up to half again as long) still take
    the matching recording's score.
    """

    local_seconds = _local_duration(inventory)
    matching: dict[tuple[str, str], float] = {}
    lengths: dict[str, int] = {}
    for recording, _cue, _hit, _preliminary, _assessment, score, _evidence in proposable:
        if recording.duration_ms:
            lengths[recording.recording_id] = recording.duration_ms
        if recording.duration_ms and not _duration_materially_conflicts(
            local_seconds, recording.duration_ms
        ):
            key = (_compact_title(recording.title), _without_article(recording.artist_credit))
            matching[key] = max(matching.get(key, 0.0), score)
    result: list[tuple[float, int, CandidateProposal]] = []
    for score, rank, proposal in candidates:
        edit_score = matching.get(
            (_compact_title(proposal.title), _without_article(proposal.artist))
        )
        current = proposal.recording_confidence_score or proposal.confidence_score
        proposal_ms = lengths.get(proposal.provider_recording_id or "")
        if (
            edit_score is not None
            and edit_score > current
            and proposal.provider == "musicbrainz-deep-research"
            and EDIT_IDENTITY_MARKER not in proposal.query_summary
            and not file_much_longer_than_recording(
                local_seconds, None if proposal_ms is None else proposal_ms / 1000
            )
        ):
            proposal = replace(
                proposal,
                recording_confidence_score=edit_score,
                query_summary=_with_marker(proposal.query_summary, EDIT_IDENTITY_MARKER),
            )
        result.append((score, rank, proposal))
    return result


def _soundtrack_before_single_candidates(
    inventory: InventoryRecord,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    singles: list[tuple[float, int, CandidateProposal]],
    *,
    album_matches: tuple[WikidataOriginalAlbumMatch, ...],
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
) -> list[tuple[float, int, CandidateProposal]]:
    """The single proposals with the VA originals that precede them ranked above them (0.7.9).

    Both dates need a month; a same-year compilation without a month does not count, so a
    year's hits compilation never outranks the single that preceded it.

    0.7.73 (ruling d): the dates compare at the precision both share, the day included, and the
    single's date is MusicBrainz's own (research may have written only its year). A soundtrack
    days after the single does not take the song (Taylor Swift "Crazier"), except under
    ``album_choice_lead_single_before_soundtrack=soundtrack``, which takes a soundtrack within
    a year after its lead single; one with the single's date at the shared precision ranks first
    as before, and both are held (SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER; the caller marks the
    singles, ``_with_order_unproven_singles``). Returns the VA originals taken.
    """

    single_dates = [_single_proposal_date(recordings, item[2]) for item in singles]
    if not single_dates or any(parts is None or len(parts) < 2 for parts in single_dates):
        return []
    earliest_single = min(
        (parts for parts in single_dates if parts is not None), key=_padded_date_parts
    )
    top = max(item[0] for item in singles)
    result: list[tuple[float, int, CandidateProposal]] = []
    for _score, rank, proposal in _va_original_candidates(
        inventory,
        recordings,
        album_matches=album_matches,
        featured_artist_policy=featured_artist_policy,
        featured_artist_join_style=featured_artist_join_style,
        policy=policy,
    ):
        if VA_ORIGINAL_MARKER not in proposal.query_summary:
            continue
        parts = _date_parts(proposal.original_release_date or proposal.release_date)
        if parts is None or len(parts) < 2:
            continue
        shared = min(len(parts), len(earliest_single))
        markers: tuple[str, ...]
        if parts[:shared] < earliest_single[:shared]:
            markers = (SOUNDTRACK_BEFORE_SINGLE_MARKER,)
        elif parts[:shared] == earliest_single[:shared]:
            # 0.7.84 (ruling q): the same day (two full dates). Under artist_single (the default)
            # the single counts first and the soundtrack is not proposed; under soundtrack (or
            # ruling d's soundtrack) the soundtrack leads; under review both are held, as before.
            # A tie at a coarser precision (a month, a year) cannot be ordered: both are held.
            # 0.7.90 (ruling al, ``album_choice_unordered_single_soundtrack=soundtrack``): a tie
            # the day cannot settle goes to the soundtrack (Michael McDonald "Sweet Freedom":
            # the Running Scared soundtrack); under review both are held, as before.
            # 0.7.96 (ruling dg): a month tie with a soundtrack credited to its composer goes to
            # the single (Blondie "Call Me" and American Gigolo); under review both are held.
            composer_tie = bool(
                (len(parts) < 3 or len(earliest_single) < 3)
                and FILM_COMPOSER_SOUNDTRACK_MARKER in proposal.query_summary
                and policy.same_month_composer_soundtrack != "soundtrack"
            )
            if composer_tie and policy.same_month_composer_soundtrack == "single":
                continue
            if composer_tie:
                markers = (
                    SOUNDTRACK_BEFORE_SINGLE_MARKER,
                    SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
                )
            elif (len(parts) < 3 or len(earliest_single) < 3) and (
                policy.unordered_single_soundtrack == "soundtrack"
            ):
                markers = (UNORDERED_SOUNDTRACK_FIRST_MARKER,)
            elif len(parts) < 3 or len(earliest_single) < 3 or _same_day_pair_held(policy):
                markers = (
                    SOUNDTRACK_BEFORE_SINGLE_MARKER,
                    SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
                )
            elif (
                policy.same_day_single_soundtrack == "soundtrack"
                or policy.lead_single_before_soundtrack == "soundtrack"
            ):
                markers = (SAME_DAY_SOUNDTRACK_FIRST_MARKER,)
            else:
                continue
        elif (
            policy.lead_single_before_soundtrack == "soundtrack"
            and parts[0] - earliest_single[0] <= 1
        ):
            markers = (LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER,)
        else:
            continue
        summary = proposal.query_summary
        for marker in markers:
            summary = _with_marker(summary, marker)
        result.append((top + 0.01, rank, replace(proposal, query_summary=summary)))
    return result


def _longer_take_matches(
    inventory: InventoryRecord,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
    longer_take: frozenset[str],
    policy: AlbumChoicePolicy,
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    """The catalog answers that may date a longer take's first release (0.7.84, ruling v): with a
    longer take, only entries of its own length (within ``album_choice_version_tolerance_seconds``
    of the file); otherwise every answer."""

    local = _local_duration(inventory)
    if not longer_take or local is None:
        return matches
    return tuple(
        match
        for match in matches
        if match.duration_ms
        and abs(match.duration_ms / 1000 - local) <= policy.version_tolerance_seconds
    )


def _shorter_take_catalog_albums(
    inventory: InventoryRecord,
    recordings: _Recordings,
    matches: Sequence[WikidataOriginalAlbumMatch],
    fingerprint_leads: frozenset[str],
    policy: AlbumChoicePolicy,
) -> tuple[frozenset[str], frozenset[str]]:
    """The catalog albums (normalized titles) that carry only a shorter take of the song than
    the file's own longer take, and the recordings of that take (0.7.84, ruling v).

    The file's own take: the recordings its fingerprint names whose length agrees with the file
    (without a fingerprint, the opened recordings of the song by the act within
    ``album_choice_version_tolerance_seconds`` of it). An album counts when every catalog track
    of the song on it whose length is known is shorter than the file by more than that tolerance
    (none is the file's take; a longer one would make the file an edit, which takes its parent
    album), and the take was first released more than a year after the album. Unknown lengths
    and dates are never judged.
    """

    local = _local_duration(inventory)
    if local is None:
        return frozenset(), frozenset()
    own = [
        recording
        for recording, _cue, _hit, _score in recordings
        if recording.recording_id in fingerprint_leads
        and recording.duration_ms
        and not _duration_materially_conflicts(local, recording.duration_ms)
    ] or [
        recording
        for recording, _cue, _hit, _score in recordings
        if recording.duration_ms
        and abs(recording.duration_ms / 1000 - local) <= policy.version_tolerance_seconds
        and _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        )
    ]
    years = [year for recording in own if (year := _recording_first_year(recording)) is not None]
    if not own or not years:
        return frozenset(), frozenset()
    own_first = min(years)
    song = _without_variant(own[0].title)
    tracks: dict[str, list[tuple[float, int | None]]] = {}
    for match in matches:
        if (
            not match.duration_ms
            or not _titles_name_same_song(_without_variant(match.title), song)
            or not any(
                _artist_similarity(match.artist, recording.artist_credit) >= 0.85
                for recording in own
            )
        ):
            continue
        tracks.setdefault(_normalize(match.album), []).append(
            (match.duration_ms / 1000, _year_prefix(match.release_date))
        )
    albums = frozenset(
        album
        for album, found in tracks.items()
        if all(local - seconds > policy.version_tolerance_seconds for seconds, _year in found)
        and (album_year := min((year for _s, year in found if year is not None), default=None))
        is not None
        and own_first > album_year + 1
    )
    if not albums:
        return frozenset(), frozenset()
    return albums, frozenset(recording.recording_id for recording in own)


def _song_released_no_later(
    inventory: InventoryRecord,
    recording: MusicBrainzRecording,
    edition: MusicBrainzRelease,
    song_releases: Sequence[tuple[str, str, str, MusicBrainzRelease]],
) -> bool:
    """The act released the song before (or with) the late edition (0.7.84, ruling p): an
    official release of the song by the act in another release group, any opened recording's,
    no later than the edition at the precision both dates share, or the file's own album dated
    to an earlier year (a compilation that carried the song before the edition)."""

    edition_parts = _date_parts(edition.date)
    if edition_parts is None:
        return True
    tagged_year = _year_prefix(inventory.date)
    if tagged_year is not None and tagged_year < edition_parts[0]:
        return True
    for _recording_id, title, artist, release in song_releases:
        if (
            release.release_group_id == edition.release_group_id
            or non_original_release_status(release.status)
            or not _is_same_song_by(
                title, artist, song=recording.title, song_artist=recording.artist_credit
            )
        ):
            continue
        parts = _date_parts(release.date)
        if parts is None:
            continue
        shared = min(len(parts), len(edition_parts))
        if parts[:shared] <= edition_parts[:shared]:
            return True
    return False


def _va_original_album_edition(
    inventory: InventoryRecord,
    recording: MusicBrainzRecording,
    contexts: Sequence[RankedReleaseContext],
    recordings: _Recordings,
    policy: AlbumChoicePolicy,
    *,
    kept_soundtrack: list[str] | None = None,
) -> RankedReleaseContext | None:
    """The act's album edition that added the song after its soundtrack or compilation debut
    (0.7.90, ruling aj), or None.

    0.7.96 part A, ruling db (``album_choice_reissue_soundtrack_song=soundtrack``):
    such an edition is a reissue (more than ``album_choice_late_edition_years`` after the album's
    first release), and unless the act's own single of the song came out at least
    ``_ALBUM_PROMOTING_SINGLE_DAYS`` after the soundtrack (a single promoting the reissued album:
    Steve Holy "Good Morning Beautiful", the single six months after Angel Eyes, takes Blue Moon
    under ruling aj) the soundtrack stays (Boyz II Men "End of the Road": the Boomerang single,
    not the 1993 reissue of Cooleyhighharmony); the reason is appended to ``kept_soundtrack``.

    Under the VA-originals rule (``album_choice_va_original_later_album=first_artist_album``) and
    ``album_choice_va_original_album_edition=album_edition``: the act's album carries this
    recording only on editions more than ``album_choice_late_edition_years`` after its first
    release (``_late_edition_only_album``), the song's earliest release is a soundtrack or
    multi-artist compilation dated before that edition (no release of the song by the act
    precedes it, the editions dating a late-edition album), and the edition came at most
    ``album_choice_much_later_album_years`` after it.
    """

    if (
        policy.va_original_album_edition != "album_edition"
        or policy.va_original_later_album != "first_artist_album"
    ):
        return None
    edition = _late_edition_only_album(recording, contexts, policy)
    if edition is None:
        return None
    edition_date = _date_parts(edition.release.date)
    if edition_date is None:
        return None
    debuts = [
        found
        for other, _cue, _hit, _score in [(recording, None, None, 0.0), *recordings]
        if _research_identity_agrees(inventory, title=other.title, artist=other.artist_credit)
        and (
            found := _earliest_various_release(
                other.releases,
                other.artist_credit,
                concept_albums=policy.concept_album != "not_counted",
            )
        )
        is not None
    ]
    if not debuts:
        return None
    debut = min(debuts, key=_various_release_order)
    debut_date = _date_parts(debut.release_group_first_release_date or debut.date)
    if debut_date is None:
        return None
    shared = min(len(debut_date), len(edition_date))
    if not debut_date[:shared] < edition_date[:shared]:
        return None
    if edition_date[0] - debut_date[0] > policy.much_later_album_years:
        return None
    if _releases_before_various(
        inventory,
        [(recording, cast(TrackCue, None), cast(MusicBrainzSearchHit, None), 1.0), *recordings],
        debut,
        late_edition_years=policy.late_edition_years,
    ):
        return None
    if policy.reissue_soundtrack_song == "soundtrack" and not _album_promoting_single(
        inventory, recording, recordings, debut_date
    ):
        if kept_soundtrack is not None:
            kept_soundtrack.append(
                f'"{edition.release.title}" added the song only on a reissue '
                f'({edition.release.date}) after the soundtrack "{debut.title}"; the '
                "soundtrack stays (Soundtrack song added on a reissue)"
            )
        return None
    return edition


# Ruling db: a single of the song this many days after its soundtrack promotes the album edition
# that added it (ruling aj applies); an earlier single is the soundtrack's own.
_ALBUM_PROMOTING_SINGLE_DAYS: Final = 90


def _album_promoting_single(
    inventory: InventoryRecord,
    recording: MusicBrainzRecording,
    recordings: _Recordings,
    debut_date: tuple[int, ...],
) -> bool:
    """Whether the act's own single of the song came out at least
    ``_ALBUM_PROMOTING_SINGLE_DAYS`` after the soundtrack debut (ruling db against aj)."""

    debut = _as_calendar_date(debut_date)
    if debut is None:
        return False
    for other, _cue, _hit, _score in [(recording, None, None, 0.0), *recordings]:
        if not _research_identity_agrees(inventory, title=other.title, artist=other.artist_credit):
            continue
        for release in other.releases:
            if not is_original_single_context(release, recording_artist=other.artist_credit):
                continue
            if not _single_names_song(release, other.title):
                continue
            parts = _date_parts(release.date)
            day = None if parts is None else _as_calendar_date(parts)
            if day is not None and (day - debut).days >= _ALBUM_PROMOTING_SINGLE_DAYS:
                return True
    return False


def _as_calendar_date(parts: tuple[int, ...]) -> datetime | None:
    try:
        return datetime(
            parts[0], parts[1] if len(parts) > 1 else 1, parts[2] if len(parts) > 2 else 1
        )
    except (ValueError, IndexError):
        return None


def _is_album_before_single(release: MusicBrainzRelease, recording: MusicBrainzRecording) -> bool:
    """0.7.91 (ruling bl): the act's album, typed Compilation by MusicBrainz under a plain title,
    that came out before the act's single of the same recording: the album is the recording's
    first release (James Brown "Night Train": the King LP of 1961, twelve new instrumentals, then
    the 1962 single).

    An official Album credited to the act with no other disfavoured type (live, soundtrack,
    remix ...), dated, carrying the recording before every other official release of it (at the
    precision both dates share), and followed by the act's own single of the recording. A plain
    album dated before the single is already the act's album; this rule only sets aside the
    Compilation type (or a collection title) of an album that is the recording's first release.
    """

    if (release.primary_type or "").casefold() != "album" or non_original_release_status(
        release.status
    ):
        return False
    credit = " ".join((release.artist_credit or "").split())
    if (
        not credit
        or _normalize(credit) == "various artists"
        or not release_belongs_to_recording_artist(release, recording.artist_credit)
    ):
        return False
    secondary = {item.casefold() for item in release.secondary_types}
    titles = [title for title in (release.title, release.release_group_title) if title]
    if (secondary - {"compilation"}) & {
        "dj-mix",
        "interview",
        "live",
        "mixtape/street",
        "remix",
        "soundtrack",
    } or (
        # Only the Compilation type is set aside: a collection title ("Greatest Hits") is a hits
        # collection, whose brand-new song ruling c decides (Ronnie Milsap "Smoky Mountain Rain").
        "compilation" not in secondary
        or any(looks_like_compilation_title(title) for title in titles)
    ):
        return False
    first = _date_parts(
        release.release_group_first_release_date or release.date, placeholder_year=True
    )
    if first is None:
        return False
    group = release.release_group_id or release.release_id
    single_after = False
    for other in recording.releases:
        if (other.release_group_id or other.release_id) == group or non_original_release_status(
            other.status
        ):
            continue
        parts = _date_parts(
            other.release_group_first_release_date or other.date, placeholder_year=True
        )
        if parts is None:
            continue
        shared = min(len(parts), len(first))
        if parts[:shared] <= first[:shared]:
            return False
        if is_original_single_context(other, recording_artist=recording.artist_credit):
            single_after = True
    return single_after


def _credited_under_other_names(
    recording: MusicBrainzRecording,
) -> tuple[tuple[str, str], ...]:
    """(credited name, the artist's own name) of each artist the recording credits under another
    name than its own, not a spelling of it: no word of three or more letters in common ("Bill
    Parsons" for Bobby Bare). 0.7.91, ruling bd."""

    found: list[tuple[str, str]] = []
    for identity in recording.artist_identities:
        credited = " ".join((identity.credited_name or "").split())
        own = " ".join((identity.canonical_name or "").split())
        if not credited or not own or _normalize(credited) == _normalize(own):
            continue
        credited_words = {word for word in _normalize(credited).split() if len(word) >= 3}
        own_words = {word for word in _normalize(own).split() if len(word) >= 3}
        if credited_words & own_words:
            continue
        found.append((credited, own))
    return tuple(found)


def _with_credited_name_choice(
    proposal: CandidateProposal, recordings: _Recordings, policy: AlbumChoicePolicy
) -> CandidateProposal:
    """0.7.91 (ruling bd): a proposal whose recording MusicBrainz credits under another name than
    the performer's own ("All American Boy", credited to Bill Parsons, sung by Bobby Bare).
    ``credited_name``: the credit stays, marked CREDITED_NAME_MARKER (approvals then keep it from
    becoming the performer's name through a MusicBrainz alias). ``performer``: the performer's own
    name replaces the credited one in the artist (and an album artist that repeats it), marked
    PERFORMER_NAME_MARKER."""

    if not proposal.artist or not proposal.provider_recording_id:
        return proposal
    recording = next(
        (
            item
            for item, _cue, _hit, _score in recordings
            if item.recording_id == proposal.provider_recording_id
        ),
        None,
    )
    if recording is None:
        return proposal
    names = [
        (credited, own)
        for credited, own in _credited_under_other_names(recording)
        if credited.casefold() in proposal.artist.casefold()
    ]
    if not names:
        return proposal
    if policy.credited_name == "credited_name":
        if CREDITED_NAME_MARKER in proposal.query_summary:
            return proposal
        return replace(
            proposal, query_summary=_with_marker(proposal.query_summary, CREDITED_NAME_MARKER)
        )
    artist = proposal.artist
    album_artist = proposal.album_artist
    for credited, own in names:
        pattern = re.compile(re.escape(credited), re.IGNORECASE)
        artist = pattern.sub(own, artist)
        if album_artist:
            album_artist = pattern.sub(own, album_artist)
    return replace(
        proposal,
        artist=artist,
        album_artist=album_artist,
        query_summary=_with_marker(proposal.query_summary, PERFORMER_NAME_MARKER),
    )


# 0.7.91: marks of an unresolved identity or version, which send a track to the approved library
# copies' fingerprints (``_with_library_fingerprint_holds``).
_UNRESOLVED_IDENTITY_MARKERS = (
    FINGERPRINT_DISAGREES_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    OTHER_SONG_RECORDING_MARKER,
    OTHER_VERSION_MARKER,
    NAME_TAG_ARTIST_REVIEW_MARKER,
    MACHINE_RENAMED_FILE_NAME_MARKER,
    INSTRUMENTAL_FILE_NAME_MARKER,
    EMBEDDED_IDENTITY_CONFLICT_MARKER,
)


def _library_copy_settles(proposal: CandidateProposal, copy: ApprovedCopy) -> bool:
    """The guards of the AGREE shortcut (0.7.91): an approved copy's album settles
    a proposal only when (1) a Various Artists album artist of the copy is the proposal's album
    artist too (never a track artist on a VA soundtrack), and (2) the proposal is no LP titled
    after two songs taken as a single ("Tell Me / The Mountain's High")."""

    copy_va = (copy.album_artist or "").casefold().strip() in {"various artists", "various artist"}
    proposal_va = (proposal.album_artist or "").casefold().strip() in {
        "various artists",
        "various artist",
    }
    if copy_va and not proposal_va:
        return False
    return not (
        ORIGINAL_SINGLE_MARKER in proposal.query_summary
        and (
            is_two_title_lp(proposal.album, proposal.release_track_total)
            or is_two_title_lp(copy.album, copy.track_total)
        )
    )


def _library_copy_proposal(
    copy: ApprovedCopy,
    inventory: InventoryRecord,
    retrieved_at: datetime,
    evidence: tuple[EvidenceItem, ...],
) -> CandidateProposal:
    """The approved copy's written values as a Review-only proposal (0.7.91): research found
    nothing, and the copy's fingerprint matches the file's."""

    return CandidateProposal(
        provider="library-copy",
        provider_recording_id=copy.recording_id,
        provider_release_id=None,
        title=copy.title,
        artist=copy.artist,
        album=copy.album,
        release_group_id=copy.release_group_id,
        release_date=copy.date,
        original_release_date=copy.date,
        edition=None,
        source_url=None,
        confidence_score=0.80,
        rank=1,
        query_summary=(
            f'The file\'s fingerprint matches the approved library copy "{copy.path}"; its '
            "written values are proposed as they stand; "
            f"{LIBRARY_FINGERPRINT_IDENTITY_MARKER}; {LIBRARY_COPY_UNCORROBORATED_MARKER}. "
            "Human review remains required."
        ),
        retrieved_at=retrieved_at,
        recording_confidence_score=0.80,
        release_confidence_score=0.30,
        evidence=evidence,
        album_artist=copy.album_artist,
    )


def _without_extra_tracks(
    inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
) -> tuple[CandidateProposal, ...]:
    """0.7.91: proposals of a "making of", interview, commentary, documentary or
    video track are dropped, unless the file's own title names such a track too
    (``domain/curation_rules_0791.names_extra_track_the_song_does_not``); the rest keep their
    order and are ranked again."""

    song = inventory.title or explicit_filename_identity(inventory.path, preserve_variant=True)
    song_title = song[1] if isinstance(song, tuple) else song
    kept = tuple(
        proposal
        for proposal in proposals
        if not names_extra_track_the_song_does_not(proposal.title, None, song_title)
    )
    if len(kept) == len(proposals):
        return proposals
    return tuple(replace(proposal, rank=rank) for rank, proposal in enumerate(kept, start=1))


def _without_placeholder_dates(proposal: CandidateProposal) -> CandidateProposal:
    """0.7.91: a "YYYY-01-01" release or original date (a catalog import's
    placeholder: MusicBrainz "1960-01-01", "1983-01-01") is written as the year alone."""

    release_date = without_placeholder(proposal.release_date)
    original = without_placeholder(proposal.original_release_date)
    if release_date == proposal.release_date and original == proposal.original_release_date:
        return proposal
    return replace(proposal, release_date=release_date, original_release_date=original)


def _promoted_first(
    promoted: CandidateProposal, rest: Sequence[CandidateProposal]
) -> tuple[CandidateProposal, ...]:
    """``promoted`` ranked first, first in Review too (a later proposal the Review queue would
    show above it loses that much overall confidence, ``_demoted_below``), the rest in order."""

    ordered = (
        promoted,
        *(
            _demoted_below(proposal, promoted, 0.0)
            if _review_queue_score(proposal) >= _review_queue_score(promoted)
            else proposal
            for proposal in rest
        ),
    )
    return tuple(replace(proposal, rank=rank) for rank, proposal in enumerate(ordered, start=1))


def _is_catalog_only_proposal(proposal: CandidateProposal) -> bool:
    return proposal.provider == CATALOG_ONLY_PROVIDER or CATALOG_ONLY_MARKER in (
        proposal.query_summary or ""
    )


def _with_real_release_lead(
    proposals: tuple[CandidateProposal, ...],
) -> tuple[CandidateProposal, ...]:
    """0.7.91: a leading catalog-only album proposal (the catalog's date and
    spelling: a "YYYY-01-01" placeholder) gives way to a later proposal of a MusicBrainz
    release of the same album (its title key) by the same act, marked REAL_RELEASE_LEAD_MARKER."""

    if len(proposals) < 2 or not _is_catalog_only_proposal(proposals[0]):
        return proposals
    lead = proposals[0]
    key = album_title_key(lead.album)
    if not key:
        return proposals
    for index, proposal in enumerate(proposals[1:], start=1):
        if (
            proposal.provider_release_id
            and not _is_catalog_only_proposal(proposal)
            and album_title_key(proposal.album) == key
            and _normalize(proposal.artist) == _normalize(lead.artist)
        ):
            promoted = replace(
                proposal,
                query_summary=_with_marker(proposal.query_summary, REAL_RELEASE_LEAD_MARKER),
            )
            return _promoted_first(promoted, (*proposals[:index], *proposals[index + 1 :]))
    return proposals


# 0.7.91: the version kinds of a recording that is no copy of an original hit.
_LATER_VERSION_KINDS = frozenset({"rerecording", "acoustic", "live", "alternate", "instrumental"})
_FOLDER_YEAR = re.compile(r"\b(19[0-9]{2}|20[0-9]{2})\b")


def _chart_folder_year(path: Path) -> int | None:
    """The year a chart folder the file sits in names ("Billboard Hot 100 1969"), or None."""

    for folder in list(Path(path).parents)[:3]:
        name = folder.name
        if name and _CHART_FOLDER.search(name):
            # 0.9.2: the chart's year, also when a naming pattern added the album's.
            years = [int(year) for year in _FOLDER_YEAR.findall(name)]
            if years:
                return min(years)
    return None


def _tag_or_chart_year(inventory: InventoryRecord) -> int | None:
    """The earliest of the file's tag year and its chart folder's year (0.7.91)."""

    years = [
        year
        for year in (_year_prefix(inventory.date), _chart_folder_year(inventory.path))
        if year is not None
    ]
    return min(years) if years else None


def _is_rerecording(proposal: object) -> bool:
    """A re-recording of the song: an acoustic, a cappella, re-recorded, live, alternate or
    instrumental take by its title or album, or another version research marked (0.7.91, group
    37); a saved candidate too."""

    from beatneat.application.accuracy_engine import title_version_kind

    title = getattr(proposal, "title", None)
    return bool(
        title_version_kind(title) in _LATER_VERSION_KINDS
        or title_version_kind(getattr(proposal, "album", None)) in _LATER_VERSION_KINDS
        or version_word(title) is not None
        or OTHER_VERSION_MARKER in (getattr(proposal, "query_summary", None) or "")
    )


def _proposal_year(proposal: object) -> int | None:
    return _year_prefix(
        getattr(proposal, "original_release_date", None) or getattr(proposal, "release_date", None)
    )


def _tag_year_original_index(lead: object, others: Sequence[object], year: int) -> int | None:
    """The index in ``others`` of the original the tag ``year`` dates, which should lead over
    ``lead``, or None (0.7.91).

    ``lead`` must be later than the year (more than a year after it) and either a re-recording
    (``_is_rerecording``) or a reissue of an album another proposal has dated by the year (the
    same album title key). The original is the earliest proposal of the same act that is no
    re-recording, is dated at most a year after the year, and that the fingerprint does not
    refute (FINGERPRINT_DISAGREES_MARKER); for a reissue, of the same album. A later album of the
    act that is no re-recording (a duet's or a single's album, decided by the album-choice rules)
    is never displaced.
    """

    lead_year = _proposal_year(lead)
    if lead_year is None or lead_year <= year + 1:
        return None
    rerecording = _is_rerecording(lead)
    album_key = album_title_key(getattr(lead, "album", None))
    if not rerecording and not album_key:
        return None
    artist = _normalize(getattr(lead, "artist", None))
    found: list[tuple[tuple[int, int, int], int]] = []
    for index, other in enumerate(others):
        other_year = _proposal_year(other)
        if (
            other_year is None
            or other_year > year + 1
            or _is_rerecording(other)
            or _normalize(getattr(other, "artist", None)) != artist
            or FINGERPRINT_DISAGREES_MARKER in (getattr(other, "query_summary", None) or "")
        ):
            continue
        if not rerecording and album_title_key(getattr(other, "album", None)) != album_key:
            continue
        dated = getattr(other, "original_release_date", None) or getattr(
            other, "release_date", None
        )
        found.append((_padded_date_parts(_date_parts(dated) or (9999,)), index))
    return min(found)[1] if found else None


def _with_tag_year_original_first(
    inventory: InventoryRecord,
    proposals: tuple[CandidateProposal, ...],
    policy: AlbumChoicePolicy,
) -> tuple[CandidateProposal, ...]:
    """0.7.91 (``album_choice_tag_year_original``): when the file's tag year or its
    chart folder's year dates the original and research's leading proposal is a later
    re-recording or a later reissue of the same album, the original
    (``_tag_year_original_index``) leads, marked TAG_YEAR_ORIGINAL_FIRST_MARKER, and is first in
    Review too; the others keep their order behind it. A file whose own title or name names a
    version is left alone, as is a lead no research proposal."""

    if policy.tag_year_original != "original_first" or len(proposals) < 2:
        return proposals
    lead = proposals[0]
    if lead.provider not in {"musicbrainz-deep-research", CATALOG_ONLY_PROVIDER}:
        return proposals
    year = _tag_or_chart_year(inventory)
    if year is None:
        return proposals
    from beatneat.application.accuracy_engine import title_version_kind

    if (
        title_version_kind(inventory.title) != "studio"
        or version_word(inventory.title) is not None
        or version_word(Path(inventory.path).stem) is not None
    ):
        return proposals
    found = _tag_year_original_index(lead, proposals[1:], year)
    if found is None:
        return proposals
    index = found + 1
    original = proposals[index]
    promoted = replace(
        original,
        query_summary=_with_marker(original.query_summary, TAG_YEAR_ORIGINAL_FIRST_MARKER),
    )
    return _promoted_first(promoted, (*proposals[:index], *proposals[index + 1 :]))


def _is_act_album_proposal(proposal: CandidateProposal) -> bool:
    """A Deep Research proposal of an album of the act: no single, soundtrack or compilation
    original, no collection a ruling chose (0.7.91, ruling bg)."""

    summary = proposal.query_summary
    return bool(
        proposal.album
        and proposal.provider == "musicbrainz-deep-research"
        and not any(marker in summary for marker in _NOT_ACT_ALBUM_MARKERS)
        and B_SIDE_SINGLE_MARKER not in summary
        and EP_LATER_ALBUM_MARKER not in summary
    )


def _release_group_countries(recordings: _Recordings) -> dict[str, str]:
    """Each release group's country: its earliest dated official edition's among the opened
    recordings (0.7.91, ruling bg)."""

    earliest: dict[str, tuple[tuple[int, int, int], str]] = {}
    for recording, _cue, _hit, _score in recordings:
        for release in recording.releases:
            group = release.release_group_id
            parts = _date_parts(release.date, placeholder_year=True)
            if (
                not group
                or not release.country
                or parts is None
                or non_original_release_status(release.status)
            ):
                continue
            key = _padded_date_parts(parts)
            if group not in earliest or key < earliest[group][0]:
                earliest[group] = (key, release.country.upper())
    return {group: country for group, (_key, country) in earliest.items()}


def _is_debut_singles_collection(
    release: MusicBrainzRelease,
    recording: MusicBrainzRecording,
    act_album_years: Sequence[int],
    much_later_years: int,
) -> bool:
    """0.7.91 (ruling bk, extends aa): the act's debut LP that collects its earlier singles.

    An official Album credited to the act, typed Compilation by MusicBrainz or titled as one, with
    no other disfavoured type, dated in the pre-LP era (``PRE_LP_ERA_LAST_ALBUM_YEAR``: a debut LP
    of collected sides belongs to it; later "Greatest Hits" LPs of acts whose earlier albums the
    opened recordings miss do not), the earliest album of the act among the opened recordings
    (collections included), and the song's own earlier releases at most ``much_later_years``
    before it (the singles it collects, not a career retrospective): Kitty Wells' Country Hit
    Parade (1956) for the 1952 and 1955 Decca singles; Lavern Baker (1957)."""

    year = _year_prefix(release.release_group_first_release_date or release.date)
    if (
        year is None
        or year > PRE_LP_ERA_LAST_ALBUM_YEAR
        or not is_debut_singles_collection_candidate(release, recording.artist_credit)
        or any(other < year for other in act_album_years)
    ):
        return False
    group = release.release_group_id
    collected_single = False
    for other in recording.releases:
        if other.release_group_id == group or non_original_release_status(other.status):
            continue
        other_year = _year_prefix(other.release_group_first_release_date or other.date)
        if other_year is None:
            continue
        if other_year < year - much_later_years:
            return False
        if other_year <= year and is_original_single_context(
            other, recording_artist=recording.artist_credit
        ):
            collected_single = True
    # The LP collects the song's own single; a song first released on the LP is ruling aa's.
    return collected_single


def _late_edition_only_album(
    recording: MusicBrainzRecording,
    contexts: Sequence[RankedReleaseContext],
    policy: AlbumChoicePolicy,
) -> RankedReleaseContext | None:
    """The earliest edition of the act's album that carries this recording only on editions more
    than ``album_choice_late_edition_years`` after the album's first release (0.7.84, ruling p),
    or None: an official, dated edition of an album the act owns (``original_album_rank_bonus``),
    which the late-edition rule of ruling a alone keeps from counting."""

    later_editions = [
        item
        for item in contexts
        if item.release.date
        and not non_original_release_status(item.release.status)
        and original_album_rank_bonus(item.release, recording_artist=recording.artist_credit)
        >= 0.10
        and recording_only_on_late_editions(
            item.release, releases=recording.releases, maximum_years=policy.late_edition_years
        )
    ]
    if not later_editions:
        return None
    return min(
        later_editions,
        key=lambda item: (release_date_order(item.release.date), item.release.release_id),
    )


def _without_edition_only_beside_albums(
    candidates: list[tuple[float, int, CandidateProposal]],
) -> list[tuple[float, int, CandidateProposal]]:
    """Drop the later-edition proposals of ruling p (0.7.84) when another proposal of the same
    song by the same act is an album or single that is no later edition."""

    editions = [item for item in candidates if EDITION_ONLY_RELEASE_MARKER in item[2].query_summary]
    if not editions:
        return candidates
    others = [item for item in candidates if item not in editions]
    return [
        item
        for item in candidates
        if item not in editions
        or not any(
            _is_same_song_by(
                other[2].title, other[2].artist, song=item[2].title, song_artist=item[2].artist
            )
            for other in others
        )
    ]


def _single_kept_over_much_later_album(
    recording: MusicBrainzRecording,
    contexts: Sequence[RankedReleaseContext],
    policy: AlbumChoicePolicy,
) -> bool:
    """Whether ruling r (``album_choice_single_much_later_album=keep_single``, 0.7.84) kept this
    recording's single: an album of the act carrying the recording would be its album under the
    0.7.73 later-album rule, but came more than ``album_choice_much_later_album_years`` after the
    single (Bobby Helms "Jingle Bell Rock": the 1957 single, the 1970 album)."""

    if (
        policy.single_much_later_album != "keep_single"
        or policy.single_later_album != "later_album"
    ):
        return False
    earlier_rule = replace(policy, single_much_later_album="later_album")
    return any(
        original_album_rank_bonus(item.release, recording_artist=recording.artist_credit) >= 0.10
        and is_chronologically_plausible_original_album(
            item.release,
            releases=recording.releases,
            recording_artist=recording.artist_credit,
            policy=earlier_rule,
        )
        and not is_chronologically_plausible_original_album(
            item.release,
            releases=recording.releases,
            recording_artist=recording.artist_credit,
            policy=policy,
        )
        for item in contexts
    )


def _same_day_pair_held(policy: AlbumChoicePolicy) -> bool:
    """A single and a soundtrack of the same day both wait for Review (0.7.73; since 0.7.84 only
    under ``album_choice_same_day_single_soundtrack=review`` with ruling d's artist single)."""

    return bool(
        policy.same_day_single_soundtrack == "review"
        and policy.lead_single_before_soundtrack == "artist_single"
    )


def _with_order_unproven_singles(
    singles: Sequence[tuple[float, int, CandidateProposal]],
    soundtracks: Sequence[tuple[float, int, CandidateProposal]],
) -> list[tuple[float, int, CandidateProposal]]:
    """The singles, held too when a soundtrack has their date (0.7.73, ruling d)."""

    if not any(
        SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER in item[2].query_summary for item in soundtracks
    ):
        return list(singles)
    return [
        item
        if SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER in item[2].query_summary
        else (
            item[0],
            item[1],
            replace(
                item[2],
                query_summary=_with_marker(
                    item[2].query_summary, SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER
                ),
            ),
        )
        for item in singles
    ]


def _independent_proof_corroborates_recordings(
    inventory: InventoryRecord,
    independent: CandidateProposal,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    candidates: list[tuple[float, int, CandidateProposal]],
) -> bool:
    """Require surviving, same-album original-era recording authority, not just a hit."""

    original_year = _year_prefix(independent.original_release_date)
    matching = [
        candidate
        for _score, _rank, candidate in candidates
        if candidate.provider == "musicbrainz-deep-research"
        and _normalize(candidate.title) == _normalize(independent.title)
        and _normalize(candidate.artist) == _normalize(independent.artist)
    ]
    if (
        original_year is None
        or not matching
        or any(
            _normalize(candidate.album or "") != _normalize(independent.album or "")
            for candidate in matching
        )
    ):
        return False
    anchored = False
    for candidate in matching:
        for recording, _cue, _hit, _preliminary in recordings:
            if candidate.provider_recording_id != recording.recording_id:
                continue
            if _duration_materially_conflicts(_local_duration(inventory), recording.duration_ms):
                return False
            for release in recording.releases:
                if candidate.provider_release_id != release.release_id:
                    continue
                if (
                    earlier_current_soundtrack_context(
                        release, releases=recording.releases, current_album=None
                    )
                    is not None
                ):
                    return False
                edition_year = _year_prefix(release.date)
                group_year = _year_prefix(release.release_group_first_release_date or release.date)
                if (
                    edition_year is not None
                    and group_year == original_year
                    and abs(edition_year - original_year) <= 1
                    and original_album_rank_bonus(release, recording_artist=recording.artist_credit)
                    >= 0.10
                ):
                    anchored = True
    return anchored


def _original_album_version_evidence(
    inventory: InventoryRecord,
    recording: MusicBrainzRecording,
    origin: WikidataOriginalAlbumMatch,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
) -> tuple[EvidenceItem, ...]:
    """Retain exact catalog version conflicts without declaring the song's album wrong."""

    local_seconds = _local_duration(inventory)
    return tuple(
        EvidenceItem(
            source=match.provider_name,
            kind="original_album_version_duration",
            supports=False,
            weight=0.90,
            summary=(
                f"Exact album reference {match.song_entity_id} in {match.album_entity_id} "
                f"({match.album}) is {match.duration_ms} ms; local audio is {local_seconds} s. "
                "Exact version remains unverified; an edit or alternate cut can retain the "
                "same song-origin album. This is not a damaged-source verdict."
            ),
            source_url=match.source_url,
            retrieved_at=match.retrieved_at,
        )
        for match in matches
        if match.provider_key == "itunes"
        and match.collection_verified
        and match.song_entity_id.startswith("itunes-track-")
        and match.album_entity_id.startswith("itunes-collection-")
        and _normalize(match.title) == _normalize(recording.title)
        and _without_article(match.artist) == _without_article(recording.artist_credit)
        and _normalize(match.album) == _normalize(origin.album)
        and _duration_materially_conflicts(local_seconds, match.duration_ms)
    )


@dataclass(frozen=True, slots=True)
class _CatalogEvidenceTier:
    """The original-release date to write and the evidence-tier markers for one proposal."""

    original_release_date: str | None
    markers: str
    date_evidence: tuple[EvidenceItem, ...] = ()


def _catalog_evidence_tier_markers(**kwargs: Any) -> str:
    return _catalog_evidence_tier(**kwargs).markers


def _catalog_evidence_tier(
    *,
    recording: MusicBrainzRecording,
    album: str | None,
    release_group_id: str | None,
    original_release_date: str | None,
    local_seconds: float | None,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
    undated_edition: bool = False,
    musicbrainz_dated: bool = False,
    date_sources: tuple[str, ...] = DEFAULT_DATE_SOURCE_ORDER,
    refine_precision: bool = False,
    musicbrainz_implausible: tuple[str, str | None] | None = None,
    matches_without_premieres: bool = False,
) -> _CatalogEvidenceTier:
    """Reconcile the original date with catalogs and summarize the Full Auto evidence tier.

    0.7.97 part A (``album_date_film_premiere`` = ``ignore``,
    ``matches_without_premieres``): a Wikidata film or TV entity linked as the album dates
    nothing: its publication date is the premiere (Pretty in Pink premiered 1986-01-29, its
    soundtrack came out 1986-02-28).

    0.7.96 part A (ruling df, ``album_choice_implausible_musicbrainz_date``,
    ``musicbrainz_implausible``: why MusicBrainz's date looks wrong and the album's earliest
    plausible edition date): a promotional or placeholder date gives way to that edition's date
    at once; a lone outlier gives way when a catalog contradicts it, to the next source of the
    order (a year-only answer refined by the edition's date of that year), else to the edition's
    date; marked IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER.

    0.7.90 (ruling ak, ``album_choice_date_source_order``, ``date_sources``): when the dates
    disagree, the first source of the order that dates the album wins: ``musicbrainz`` (the
    written date when it is MusicBrainz's own, ``musicbrainz_dated``), ``catalog_consensus``
    (the 0.7.8 rule below), or one catalog's own date (``discogs``, ``wikidata``, ``apple``,
    ``deezer``), marked DATE_SOURCE_ORDER_MARKER; a disagreement no listed source settles is a
    date conflict for Review, as before. With MusicBrainz first, a same-year catalog that
    disagrees on the month or day no longer reduces MusicBrainz's date (a catalog that only
    lacks the month or day still does: the written date keeps the precision some source
    corroborates). The 0.7.8-0.7.89 rule is the order ("catalog_consensus",).

    0.7.90 (ruling at, ``album_choice_uncontradicted_precise_date=keep_precise``,
    ``refine_precision``): when MusicBrainz's date (``musicbrainz_dated``) gives only the year or
    the month and a catalog of the act gives a fuller date that begins with it, while no date of
    that year disagrees with it and nothing conflicts, the fuller date is written ("September":
    MusicBrainz 1978, Wikipedia's data 1978-11-18), marked DATE_PRECISION_REFINED_MARKER.

    Only matches naming this recording's title/artist and this album (or its exact release
    group) count; "YYYY-01-01" catalog dates are year-only placeholders.

    Dates: the proposal stays in Review (a date conflict) when a catalog dates the album in
    an earlier year, or less than a year later in a different year (a regional or promo date
    may have been taken for the original), or when the album's classified MusicBrainz release
    group starts in a different year than the written date. Otherwise the written date keeps
    only the precision that catalogs corroborate: disagreeing month/day values, or a day no
    catalog confirms, reduce the date to the agreed year-month or year instead of holding
    the track. A catalog date a year or more later is a reissue and is ignored.

    An undated MusicBrainz edition that no catalog dates cannot show the recording was on the
    album's first edition, so it is also moderate evidence.

    ``musicbrainz_dated`` says the written date is MusicBrainz's own (not a catalog's), so a
    catalog of the same year is independent corroboration of that year despite a conflict.

    Versions: an exact store album track on an original-year collection proves the song's
    album membership; if its length also matches the file, it proves this version too.
    """

    if not album:
        return _CatalogEvidenceTier(original_release_date, "")
    if matches_without_premieres:
        matches = tuple(
            replace(match, release_date=None) if match.album_kind == "film" else match
            for match in matches
        )
    implausible_markers: list[str] = []
    if (
        musicbrainz_implausible is not None
        and musicbrainz_dated
        and musicbrainz_implausible[0] in {"promotion", "placeholder"}
        and musicbrainz_implausible[1]
    ):
        # Ruling df: a promotional or placeholder date never dates the album; the earliest
        # plausible edition's does.
        original_release_date = musicbrainz_implausible[1]
        implausible_markers.append(IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER)
    candidate_date = _date_parts(original_release_date)
    # A leading "The" does not make a different act ("Bangles" / "The Bangles"): such a catalog
    # can still contradict the date (v0.7.4). Corroboration keeps the exact credit, so a
    # catalog whose own date became the proposal's cannot also confirm it.
    any_article = tuple(
        match
        for match in matches
        if _normalize(match.title) == _normalize(recording.title)
        and _without_article(match.artist) == _without_article(recording.artist_credit)
        and (
            _normalize(match.album) == _normalize(album)
            or (
                release_group_id is not None
                and match.musicbrainz_release_group_id == release_group_id
            )
        )
    )
    same_album = tuple(
        match
        for match in any_article
        if _normalize(match.artist) == _normalize(recording.artist_credit)
    )
    markers: list[str] = list(implausible_markers)
    written_date = original_release_date
    catalog_dates = [
        parts
        for match in same_album
        if (parts := _date_parts(match.release_date, placeholder_year=True)) is not None
    ]
    group_dates = [
        parts
        for match in same_album
        if (parts := _date_parts(match.musicbrainz_first_release_date, placeholder_year=True))
        is not None
    ]
    conflict_dates = [
        parts
        for match in any_article
        if (parts := _date_parts(match.release_date, placeholder_year=True)) is not None
    ]
    conflict_group_dates = [
        parts
        for match in any_article
        if (parts := _date_parts(match.musicbrainz_first_release_date, placeholder_year=True))
        is not None
    ]
    if undated_edition and not catalog_dates and not group_dates:
        markers.append(UNDATED_EDITION_MARKER)
    musicbrainz_first = bool(
        musicbrainz_dated and date_sources and date_sources[0] == "musicbrainz"
    )
    if candidate_date is not None:
        if any(_catalog_date_conflicts(candidate_date, parts) for parts in conflict_dates) or any(
            parts[0] != candidate_date[0] for parts in conflict_group_dates
        ):
            sources = date_sources
            outlier = (
                musicbrainz_implausible is not None
                and musicbrainz_implausible[0] == "lone_outlier"
                and musicbrainz_first
                and not implausible_markers
            )
            if outlier:
                # Ruling df: MusicBrainz's lone early edition is contradicted; the other sources
                # of the order decide, else the album's earliest plausible edition.
                sources = tuple(source for source in date_sources if source != "musicbrainz")
            settled = _date_by_source_order(
                sources,
                candidate_date=candidate_date,
                musicbrainz_dated=musicbrainz_dated,
                matches=any_article,
            )
            if outlier and musicbrainz_implausible is not None:
                edition = musicbrainz_implausible[1]
                answer = None if settled is None else settled[0]
                answer_parts = _date_parts(answer, placeholder_year=True) if answer else None
                edition_parts = _date_parts(edition, placeholder_year=True) if edition else None
                if (
                    answer_parts is not None
                    and edition_parts is not None
                    and len(answer_parts) < len(edition_parts)
                    and answer_parts == edition_parts[: len(answer_parts)]
                ) or answer is None:
                    answer = edition
                if answer is not None:
                    settled = (answer, IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER)
            if settled is not None:
                written, marker = settled
                if written is not None:
                    written_date = written
                else:
                    # MusicBrainz's date wins, with the precision the catalogs of its year
                    # corroborate (a disagreeing one caps nothing).
                    precision = _corroborated_date_precision(
                        candidate_date,
                        [parts for parts in catalog_dates if parts[0] == candidate_date[0]],
                        cap_on_disagreement=False,
                    )
                    if precision < len(candidate_date):
                        written_date = _format_date_parts(candidate_date[:precision])
                        markers.append(DATE_PRECISION_REDUCED_MARKER)
                markers.append(marker)
            else:
                markers.append(CATALOG_DATE_CONFLICT_MARKER)
                if (
                    musicbrainz_dated
                    and any(parts[0] == candidate_date[0] for parts in catalog_dates)
                    and not any(parts[0] < candidate_date[0] for parts in conflict_dates)
                    and not any(parts[0] != candidate_date[0] for parts in conflict_group_dates)
                ):
                    # The exact date stays disputed, but a catalog naming the same album confirms
                    # MusicBrainz's year and none dates the album earlier (ZZ Top *Tejas*: 1976
                    # from MusicBrainz and Apple, 1977 elsewhere). Full Auto may write that year
                    # with an album change (0.7.19).
                    markers.append(CATALOG_YEAR_CORROBORATED_MARKER)
        else:
            precision = _corroborated_date_precision(
                candidate_date,
                [parts for parts in catalog_dates if parts[0] == candidate_date[0]],
                # 0.7.90 (ruling ak): MusicBrainz first, a disagreeing catalog caps nothing.
                cap_on_disagreement=not musicbrainz_first,
            )
            if precision < len(candidate_date):
                written_date = _format_date_parts(candidate_date[:precision])
                markers.append(DATE_PRECISION_REDUCED_MARKER)
            elif refine_precision and musicbrainz_dated:
                # 0.7.90 (ruling at): a fuller date of MusicBrainz's year no source contradicts.
                fuller = _uncontradicted_fuller_date(
                    candidate_date,
                    [parts for parts in conflict_dates if parts[0] == candidate_date[0]],
                )
                if fuller is not None:
                    written_date = _format_date_parts(fuller)
                    markers.append(DATE_PRECISION_REFINED_MARKER)
    original_year_tracks = (
        ()
        if candidate_date is None or CATALOG_DATE_CONFLICT_MARKER in markers
        else tuple(
            match
            for match in same_album
            if match.collection_verified
            and (
                (
                    match.provider_key == "itunes"
                    and match.song_entity_id.startswith("itunes-track-")
                    and match.album_entity_id.startswith("itunes-collection-")
                )
                # A Discogs master's own (main-release) tracklist lists the song (0.7.11).
                or (
                    match.provider_key == "discogs"
                    and match.song_entity_id.startswith("discogs-master-track-")
                    and match.album_entity_id.startswith("discogs-master-")
                )
            )
            and (parts := _date_parts(match.release_date, placeholder_year=True)) is not None
            and parts[0] == candidate_date[0]
        )
    )
    if original_year_tracks:
        markers.append(EXACT_CATALOG_TRACK_MARKER)
    if local_seconds is not None and any(
        match.duration_ms and not _duration_materially_conflicts(local_seconds, match.duration_ms)
        for match in original_year_tracks
    ):
        markers.append(EXACT_CATALOG_VERSION_MARKER)
    # Keep precise source dates even if the proposed original date has been reduced.
    precise = tuple(
        EvidenceItem(
            source=match.provider_name,
            kind=RELEASE_DATE_EVIDENCE_KIND,
            supports=not _catalog_date_conflicts(candidate_date, parts) if candidate_date else True,
            weight=0.0,
            summary=f"{RELEASE_DATE_EVIDENCE_PREFIX}{_format_date_parts(parts)}.",
            source_url=match.source_url,
            retrieved_at=match.retrieved_at,
        )
        for match in any_article
        if (parts := _date_parts(match.release_date, placeholder_year=True)) is not None
        and len(parts) > 1
    )
    return _CatalogEvidenceTier(written_date, "".join(f"; {marker}" for marker in markers), precise)


def _implausible_musicbrainz_date(
    recording: MusicBrainzRecording, release: MusicBrainzRelease, written: str | None
) -> tuple[str, str | None] | None:
    """Why MusicBrainz's date ``written`` of ``release``'s group looks wrong, and the group's
    earliest plausible edition date (0.7.96, ruling df), or None.

    The editions of the group carrying the recording that give the date (it agrees with theirs)
    are judged by ``curation_rules_0796.implausible_date_reason``: a promotional, bootleg or
    pseudo-release; a "YYYY-01-01" of no country or worldwide while every other edition is
    later (This Is Me... Then); or the only edition of its date a season or more before every
    other (Kelly Clarkson's Breakaway "2003", A Boy Named Goo's 1994-03-15), which the caller
    sets aside only when a catalog contradicts it."""

    if not written or not release.release_group_id:
        return None
    group = [
        item
        for item in recording.releases
        if item.release_group_id == release.release_group_id and item.date
    ]
    target = _date_parts(written)
    if target is None:
        return None
    givers = [
        item
        for item in group
        if (parts := _date_parts(item.date)) is not None
        and parts[: min(len(parts), len(target))] == target[: min(len(parts), len(target))]
    ]
    for giver in sorted(givers, key=lambda item: release_date_order(item.date)):
        others = [
            item
            for item in group
            if item is not giver and (item.status or "official").casefold() == "official"
        ]
        reason = implausible_date_reason(
            giver.date,
            status=giver.status,
            country=giver.country,
            raw_value=giver.date,
            other_official_dates=[item.date for item in others],
        )
        if reason is None:
            continue
        plausible = [
            item.date
            for item in others
            if item.date
            and _date_parts(item.date) != target
            and implausible_date_reason(
                item.date,
                status=item.status,
                country=item.country,
                raw_value=item.date,
                other_official_dates=[
                    other.date for other in others if other is not item and other.date
                ],
                outlier_days=None,
            )
            is None
        ]
        best = min(plausible, key=release_date_order) if plausible else None
        return reason, best
    return None


def _recording_edition_is_undated(recording: MusicBrainzRecording, release: object | None) -> bool:
    """The chosen edition is undated and no dated edition of its group carries this recording."""

    if release is None or getattr(release, "date", None):
        return False
    group_id = getattr(release, "release_group_id", None)
    return not any(
        other.date and other.release_group_id == group_id for other in recording.releases
    )


# A proposed original album dated more than a year after the file's own tagged release date
# cannot be where that earlier release's track first appeared (Full Auto refuses it already);
# rank it below the alternatives so the real original album can surface first.
_POSTDATES_SOURCE_RANK_PENALTY = 0.35
# Fingerprint leads: at most this many agreeing recordings are opened first, from at most this
# many lookups (cached per recording). Extra dossiers when the named song's copies are all
# compilation-only.
_MAXIMUM_FINGERPRINT_LEADS = 3
_MAXIMUM_FINGERPRINT_LEAD_LOOKUPS = 6
# 0.8.37 part AC2 (research_fingerprint_leads = all): every recording the fingerprint names
# that agrees with the file, up to AcoustID's usual result count. Part AC measured on a
# production copy (2026-11-21): for 86 % of wrong proposals with stored fingerprint matches the
# right album was among those recordings' releases, while research opened three of them.
_MAXIMUM_ALL_FINGERPRINT_LEADS = 24
_MAXIMUM_ALL_FINGERPRINT_LEAD_LOOKUPS = 24
# ... while at least this many text-search dossiers are still opened beside them.
_MINIMUM_TEXT_DOSSIERS = 2
_ADAPTIVE_EXTRA_DOSSIERS = 4
# Original-single leads: at most three song-titled Single searches and three group tracklists.
_MAXIMUM_SINGLE_LEAD_SEARCHES = 3
_MAXIMUM_SINGLE_LEAD_GROUPS = 3


def _ranked_proposal(item: CandidateProposal, rank: int, penalty: float) -> CandidateProposal:
    """Final proposal with its research rank and policy stamps.

    The Review queue orders proposals by overall confidence, not by research rank, so a
    postdating proposal also loses overall confidence. Its recording (identity) confidence
    is kept, and a marker explains the demotion.
    """

    return CandidateProposal(
        provider=item.provider,
        provider_recording_id=item.provider_recording_id,
        provider_release_id=item.provider_release_id,
        title=item.title,
        artist=item.artist,
        album=item.album,
        release_group_id=item.release_group_id,
        release_date=item.release_date,
        original_release_date=item.original_release_date,
        edition=item.edition,
        source_url=item.source_url,
        confidence_score=(
            max(0.0, item.confidence_score - penalty) if penalty else item.confidence_score
        ),
        recording_confidence_score=(
            item.recording_confidence_score
            if not penalty or item.recording_confidence_score is not None
            else item.confidence_score
        ),
        release_confidence_score=item.release_confidence_score,
        rank=rank,
        query_summary=(
            f"{item.query_summary}"
            + (f" {POSTDATES_SOURCE_MARKER}." if penalty else "")
            + f" {CORROBORATING_CATALOG_POLICY_MARKER}. {PERFORMER_PRIORITY_POLICY_MARKER}."
            + f" {PRECISION_GUARDS_POLICY_MARKER}. {LATER_ALBUM_GUARDS_POLICY_MARKER}."
            + f" {EARLIER_ALBUM_GUARDS_POLICY_MARKER}. {STANDARD_EDITION_BONUS_POLICY_MARKER}."
            + f" {ALBUM_BEFORE_SINGLE_POLICY_MARKER}. {HITS_COLLECTION_POLICY_MARKER}."
            + f" {SAME_YEAR_ALBUM_POLICY_MARKER}. {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
            + f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}. {ALBUM_CHOICE_POLICY_MARKER}."
            + f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
        ),
        retrieved_at=item.retrieved_at,
        evidence=item.evidence,
        genre=item.genre,
        composer=item.composer,
        producer=item.producer,
        publisher=item.publisher,
        release_track_number=item.release_track_number,
        release_track_total=item.release_track_total,
        release_disc_number=item.release_disc_number,
        release_disc_total=item.release_disc_total,
        album_artist=item.album_artist,
    )


def _postdates_source_rank_penalty(
    inventory: InventoryRecord, proposal: CandidateProposal
) -> float:
    if SINGLE_LATER_ALBUM_MARKER in (getattr(proposal, "query_summary", None) or "").casefold():
        # The album collected a single that predates the file's release (user policy).
        return 0.0
    source_year = _inventory_source_year(inventory)
    candidate_year = _year_prefix(proposal.original_release_date or proposal.release_date)
    if source_year is None or candidate_year is None:
        return 0.0
    return _POSTDATES_SOURCE_RANK_PENALTY if candidate_year > source_year + 1 else 0.0


# Evidence-tier markers a reused (retained) proposal must keep from its original research.
_CARRIED_TIER_MARKERS = (
    CATALOG_DATE_CONFLICT_MARKER,
    CATALOG_YEAR_CORROBORATED_MARKER,
    CATALOG_DATE_CONSENSUS_MARKER,
    UNCORROBORATED_DATE_PRECISION_MARKER,
    DATE_PRECISION_REDUCED_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    EXACT_CATALOG_VERSION_MARKER,
    EARLIER_COMPILATION_DEBUT_MARKER,
    UNDATED_EDITION_MARKER,
    LATE_EDITION_CATALOG_PROOF_MARKER,
    SINGLE_LATER_ALBUM_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    SOURCE_COMPILATION_DEBUT_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    REISSUE_SERIES_EDITION_MARKER,
    CATALOG_ALBUM_PREDATES_RECORDING_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    LATER_REMAKE_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    VA_ORIGINAL_MARKER,
    ORIGINAL_TRACKLIST_PROVEN_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    RETAINED_ORIGINAL_DATE_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    MATERIALLY_LATER_ALBUM_MARKER,
    TRACKLIST_TITLE_MISMATCH_MARKER,
    ALBUM_PREDATES_SINGLE_MARKER,
    HITS_COLLECTION_MARKER,
    ALBUM_PART_MARKER,
    OFFICIAL_FIRST_RELEASE_MARKER,
    "original-album reference duration differs: exact version unverified",
)


def _carried_tier_markers(saved_summary: str) -> str:
    folded = saved_summary.casefold()
    return "".join(f"; {marker}" for marker in _CARRIED_TIER_MARKERS if marker in folded)


# Release-level review markers that fresh research can newly establish for a release group.
_FRESH_RELEASE_MARKERS = (REISSUE_SERIES_EDITION_MARKER,)


def _with_fresh_release_markers(
    retained: list[tuple[float, int, CandidateProposal]],
    fresh: list[tuple[float, int, CandidateProposal]],
) -> list[tuple[float, int, CandidateProposal]]:
    """Carry release-level review markers from fresh research onto reused proposals.

    A reused proposal outranks fresh research of the same release, so a marker introduced after
    it was saved (Otis Spann's reissue-series edition, v0.7.2) would otherwise never reach the
    queue's top candidate.
    """

    markers_by_group: dict[str, set[str]] = {}
    for _score, _rank, proposal in fresh:
        if proposal.release_group_id is None:
            continue
        summary = (proposal.query_summary or "").casefold()
        found = {marker for marker in _FRESH_RELEASE_MARKERS if marker.casefold() in summary}
        if found:
            markers_by_group.setdefault(proposal.release_group_id, set()).update(found)
    result = []
    for score, rank, proposal in retained:
        summary = proposal.query_summary or ""
        missing = [
            marker
            for marker in _FRESH_RELEASE_MARKERS
            if marker in markers_by_group.get(proposal.release_group_id or "", set())
            and marker.casefold() not in summary.casefold()
        ]
        if missing:
            ending = ". Human review remains required."
            body, marker, tail = summary.partition(ending)
            marked = f"{body.rstrip('.')}; {'; '.join(missing)}{marker or ending}{tail}"
            proposal = replace(proposal, query_summary=marked)
        result.append((score, rank, proposal))
    return result


def _retier_retained_proposal(
    item: tuple[float, int, CandidateProposal],
    inventory: InventoryRecord,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
) -> tuple[float, int, CandidateProposal]:
    """Apply today's catalog date rules to a proposal reused from an earlier run.

    Reused proposals outrank fresh research, so without this an uncorroborated day from an older
    run (INXS *Kick* "1987-10-02") would bypass the date-precision rule. The written date keeps
    only the precision current catalogs support, and new tier markers are appended.
    """

    score, rank, proposal = item
    if not proposal.album:
        return item
    pseudo = MusicBrainzRecording(
        proposal.provider_recording_id or "retained",
        proposal.title,
        proposal.artist,
        None,
        (),
        proposal.retrieved_at,
        True,
    )
    tier = _catalog_evidence_tier(
        recording=pseudo,
        album=proposal.album,
        release_group_id=proposal.release_group_id,
        original_release_date=proposal.original_release_date,
        local_seconds=_local_duration(inventory),
        matches=matches,
    )
    existing = proposal.query_summary.casefold()
    added = "".join(
        f"; {marker}"
        for marker in tier.markers.split("; ")
        if marker and marker.casefold() not in existing
    )
    known_dates = {(entry.source, entry.kind, entry.summary) for entry in proposal.evidence}
    dates = []
    for entry in tier.date_evidence:
        key = entry.source, entry.kind, entry.summary
        if key not in known_dates:
            dates.append(entry)
            known_dates.add(key)
    if tier.original_release_date == proposal.original_release_date and not added and not dates:
        return item
    ending = ". Human review remains required."
    summary = (
        proposal.query_summary.replace(ending, f"{added}{ending}", 1)
        if ending in proposal.query_summary
        else f"{proposal.query_summary}{added}"
    )
    return (
        score,
        rank,
        replace(
            proposal,
            original_release_date=tier.original_release_date,
            query_summary=summary,
            evidence=proposal.evidence + tuple(dates),
        ),
    )


def _recording_released_in_album_era(
    recording: MusicBrainzRecording, album_year: int | None
) -> bool:
    """Whether this exact recording was released within a year of the album (any release type).

    A radio edit is normally released as a single or on a hit compilation in the album's era; a
    recording first seen decades later may be another performance of the song.
    """

    if album_year is None:
        return False
    return any(
        (year := _year_prefix(release.date or release.release_group_first_release_date)) is not None
        and abs(year - album_year) <= 1
        for release in recording.releases
    )


def _inventory_source_is_collection(inventory: InventoryRecord) -> bool:
    """The file's current album is a various-artists compilation, soundtrack or tribute."""

    return bool(
        _normalize(inventory.album_artist) in {"various artists", "various artist", "various"}
        or (inventory.album and looks_like_compilation_title(inventory.album))
    )


def _new_mix_rerelease_date(
    inventory: InventoryRecord, recording: MusicBrainzRecording, release: MusicBrainzRelease
) -> str | None:
    """0.7.91 (ruling bh): the date of the re-release of a single that introduced this mix, or
    None.

    The release is a Single whose group MusicBrainz dates by an earlier release, the recording is
    a mix (``_is_remix_recording``: its title or disambiguation, or the file's title, names a
    mix), and every release of the group carrying this recording came later than the group's
    first release (at the precision both dates share): the mix first came out on the re-release
    (Mighty Dub Katz "Magic Carpet Ride", the Fatboy Slim mix: the 1997 re-release of the 1995
    single)."""

    if (release.primary_type or "").casefold() != "single" or not _is_remix_recording(
        inventory, recording
    ):
        return None
    group_first = _date_parts(release.release_group_first_release_date, placeholder_year=True)
    if group_first is None:
        return None
    group = release.release_group_id or release.release_id
    own = [
        (parts, item.date)
        for item in recording.releases
        if (item.release_group_id or item.release_id) == group
        and not non_original_release_status(item.status)
        and item.date
        and (parts := _date_parts(item.date, placeholder_year=True)) is not None
    ]
    if not own:
        return None
    parts, date = min(own, key=lambda entry: _padded_date_parts(entry[0]))
    shared = min(len(parts), len(group_first))
    return date if parts[:shared] > group_first[:shared] else None


# 0.7.91 (ruling bm): the compact disc's first year; an album MusicBrainz dates this late at the
# earliest may be a CD reissue of an LP.
_CD_ERA_FIRST_YEAR = 1983
# ... at least this many years after the LP year the file or a catalog gives.
_REISSUE_ONLY_MINIMUM_GAP_YEARS = 10


def _original_lp_year(
    inventory: InventoryRecord,
    album: str | None,
    date: str | None,
    album_matches: Sequence[WikidataOriginalAlbumMatch],
) -> str | None:
    """0.7.91 (ruling bm): the original LP's year when MusicBrainz lists only a later CD reissue
    of the album, or None.

    MusicBrainz dates the album in the CD era (1983 or later) at the earliest, while the file's
    own tags of the same album, or a catalog's statement of the same album, give an LP-era year
    (before 1983) at least ten years earlier: Christmas With Marty Robbins, a 1967 Columbia LP
    MusicBrainz lists only as a 2001 CD. The year alone is written (the LP's day is unproven).
    """

    year = _year_prefix(date)
    if album is None or year is None or year < _CD_ERA_FIRST_YEAR:
        return None
    key = album_title_key(base_album_title(album))
    candidates: list[int] = []
    source_year = _inventory_source_year(inventory)
    if (
        source_year is not None
        and inventory.album
        and album_title_key(base_album_title(inventory.album)) == key
    ):
        candidates.append(source_year)
    for match in album_matches:
        match_year = _year_prefix(match.release_date)
        if (
            match_year is not None
            and match.album
            and album_title_key(base_album_title(match.album)) == key
            and _research_identity_agrees(inventory, title=match.title, artist=match.artist)
        ):
            candidates.append(match_year)
    lp_years = [
        value
        for value in candidates
        if value < _CD_ERA_FIRST_YEAR and year - value >= _REISSUE_ONLY_MINIMUM_GAP_YEARS
    ]
    return None if not lp_years else str(min(lp_years))


def _inventory_source_year(inventory: InventoryRecord) -> int | None:
    """Year of the file's own tagged release (usually its compilation), if known."""

    return _year_prefix(inventory.date) or _year_prefix(
        None if inventory.year is None else str(inventory.year)
    )


def _single_policy_markers(
    *,
    is_single: bool,
    single_only: bool,
    album: str | None,
    album_year: int | None,
    single_year: int | None,
    source_year: int | None,
    much_later_years: int = MUCH_LATER_ALBUM_YEARS,
) -> str:
    """Summary markers for the single/later-album library policy.

    A single proposal is marked only when no album carries the song. An album proposal is
    marked when it collected this recording's single two or more years later, provided the
    single itself predates the file's own release; beyond five years it needs catalog proof.
    """

    if is_single:
        return f"; {ORIGINAL_SINGLE_MARKER}" if single_only else ""
    if not album or album_year is None or single_year is None:
        return ""
    gap = album_year - single_year
    if gap < 2 or (source_year is not None and single_year > source_year + 1):
        return ""
    markers = f"; {SINGLE_LATER_ALBUM_MARKER}"
    if gap > much_later_years:
        markers += f"; {SINGLE_MUCH_LATER_ALBUM_MARKER}"
    return markers


def _song_has_album_elsewhere(
    recording: MusicBrainzRecording,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    single_year: int | None = None,
    *,
    much_later_years: int = MUCH_LATER_ALBUM_YEARS,
    count_soundtracks: bool = True,
    late_edition_years: int | None = None,
    concept_albums: bool = False,
) -> bool:
    """Whether any opened recording of the same song by the same artist is on an album.

    0.7.90 (ruling am, ``concept_albums``): a concept album credited to its writers counts like a
    soundtrack.

    MusicBrainz often keeps the single and album versions as separate recordings, so the
    single's own links do not show that the song later reached an album. A soundtrack album
    counts here too: the song "appeared on an album" even though a soundtrack is not the
    artist's own album (Bing Crosby & Grace Kelly "True Love" on *High Society*). 0.7.73: not
    with ``count_soundtracks=False``, for a single that came before the soundtrack (ruling d).
    0.7.77 (ruling a): with ``late_edition_years``, an album that carries the other recording only
    on editions that many years or more after its first release does not count (Paul Simon's
    "Slip Slidin' Away" demo on the 2004 remaster of the 1975 "Still Crazy After All These
    Years"), nor does a declared live, demo or remix recording (a live bonus track of a 2011
    deluxe edition), nor an album MATERIALLY_EARLIER_ORIGINAL_YEARS or more after the single.
    """

    title = _without_variant(recording.title)

    def on_album(other: MusicBrainzRecording) -> bool:
        if late_edition_years is None:
            return has_original_album_context(other.releases, recording_artist=other.artist_credit)
        if _VERSION_RECORDING_TITLE.search(other.title) is not None:
            return False
        return any(
            original_album_rank_bonus(release, recording_artist=other.artist_credit) >= 0.10
            and not recording_only_on_late_editions(
                release, releases=other.releases, maximum_years=late_edition_years
            )
            and not (
                single_year is not None
                and (year := _year_prefix(release.release_group_first_release_date or release.date))
                is not None
                and year - single_year >= MATERIALLY_EARLIER_ORIGINAL_YEARS
            )
            for release in other.releases
        )

    return any(
        _titles_name_same_song(_without_variant(other.title), title)
        and _artist_similarity(other.artist_credit, recording.artist_credit) >= 0.90
        and (
            (other.recording_id != recording.recording_id and on_album(other))
            or (
                count_soundtracks
                and _has_soundtrack_album(
                    other.releases,
                    single_year,
                    much_later_years=much_later_years,
                    concept_artist=other.artist_credit if concept_albums else None,
                )
            )
        )
        for other, _cue, _hit, _score in [(recording, None, None, 0.0), *recordings]
    )


def _has_soundtrack_album(
    releases: tuple[object, ...],
    single_year: int | None = None,
    *,
    much_later_years: int = MUCH_LATER_ALBUM_YEARS,
    concept_artist: str | None = None,
) -> bool:
    """An official original soundtrack from the song's own era carries it.

    A film that reused an old recording decades later (or a soundtrack compilation) does not
    mean the song first appeared on an album. 0.7.90 (ruling am): with ``concept_artist`` (the
    recording's artist), a concept album credited to its writers counts too.
    """

    for release in releases:
        secondary = {str(item).casefold() for item in getattr(release, "secondary_types", ()) or ()}
        year = _year_prefix(
            getattr(release, "release_group_first_release_date", None)
            or getattr(release, "date", None)
        )
        if (
            (getattr(release, "primary_type", None) or "").casefold() == "album"
            and (
                ("soundtrack" in secondary and "compilation" not in secondary)
                or (
                    concept_artist is not None
                    and isinstance(release, MusicBrainzRelease)
                    and is_concept_album(release, concept_artist)
                )
            )
            and (getattr(release, "status", None) or "official").casefold() == "official"
            and (
                single_year is None or (year is not None and year <= single_year + much_later_years)
            )
        ):
            return True
    return False


def _titles_name_same_song(left: str | None, right: str | None) -> bool:
    """Same song, allowing a bracketed alternate title on either side.

    "What's My Name?" and "Who Am I? (What's My Name?)" name one song; so do "Orinoco Flow"
    and "Orinoco Flow (Sail Away)". Used only to decide that an album exists, never to pick one.
    """

    if not left or not right:
        return False
    if _similarity(left, right) >= 0.90:
        return True
    if _compact_title(left) == _compact_title(right):
        # Word spacing is not identity: "Head Sprung" and "Headsprung" (LL Cool J).
        return True
    if _similarity(_without_alternate_title(left), _without_alternate_title(right)) >= 0.90:
        return True
    return any(
        alternate is not None and _similarity(alternate, other) >= 0.90
        for alternate, other in (
            (_alternate_title(left), right),
            (_alternate_title(right), left),
        )
    )


def _single_names_song(release: object, title: str) -> bool:
    """Whether a single/EP is titled for this song (an A-side or one side of a double A)."""

    single_title = getattr(release, "release_group_title", None) or getattr(release, "title", None)
    if not single_title:
        return True
    song = _without_variant(title)
    sides = [single_title, *re.split(r"\s*/\s*", single_title)]
    return any(
        _titles_name_same_song(side, song) or _titles_name_same_song(side, title)
        for side in sides
        if side.strip()
    )


_VERSION_WORD = r"(?:mix|remix|re-?mix|remaster(?:ed)?|version|edit|re-?recording|re-?recorded)"
_DATED_VERSION_TITLE = re.compile(
    r"[\(\[](?:[^\)\]]*\b((?:19|20)\d{2})\b[^\)\]]*\b" + _VERSION_WORD + r"\b"
    r"|[^\)\]]*\b" + _VERSION_WORD + r"\b[^\)\]]*\b((?:19|20)\d{2})\b)",
    re.IGNORECASE,
)


def _recording_postdates_release(title: str | None, release: object) -> bool:
    """A recording titled with a later mix/remaster year cannot sit on an older release."""

    found = _DATED_VERSION_TITLE.search(title or "")
    if found is None:
        return False
    version_year = int(found.group(1) or found.group(2))
    release_year = _year_prefix(
        getattr(release, "release_group_first_release_date", None) or getattr(release, "date", None)
    )
    return release_year is not None and version_year > release_year + 1


def _is_reissue_series_edition(release: object) -> bool:
    """An edition titled as a numbered series volume inside a differently titled group.

    Storyville filed Otis Spann's 1960s material as "Blues Masters, Volume 10" (1990 CD) in
    a "Portraits in Blues" group whose only catalogued edition is that reissue.
    """

    edition = getattr(release, "title", None) or ""
    group = getattr(release, "release_group_title", None) or ""
    if not edition or not group or _normalize(edition) == _normalize(group):
        return False
    return bool(_REISSUE_SERIES_TITLE.search(edition)) and not _REISSUE_SERIES_TITLE.search(group)


def _catalog_album_predates_recording_albums(
    recording: MusicBrainzRecording, web_match: WikidataOriginalAlbumMatch
) -> bool:
    """A catalog-only album dated three or more years before the recording's first studio album.

    Marc Cohn "Turn On Your Radio": Apple files it under a "Walking in Memphis" collection dated
    1991, while every MusicBrainz release of the recording starts with the 1998 studio album
    Burning the Daze. A recording MusicBrainz knows only from compilations (Otis Spann's 1960s
    sides) has no studio album to contradict the catalog, so it is not flagged.
    """

    catalog_year = _year_prefix(web_match.release_date)
    group_id = web_match.musicbrainz_release_group_id
    if catalog_year is None or any(
        group_id is not None and release.release_group_id == group_id
        for release in recording.releases
    ):
        return False
    studio_years = [
        year
        for release in recording.releases
        if (release.primary_type or "").casefold() == "album"
        and not release.secondary_types
        and (release.status or "official").casefold() == "official"
        and (year := _year_prefix(release.release_group_first_release_date or release.date))
        is not None
    ]
    return bool(studio_years) and min(studio_years) - catalog_year >= 3


_REISSUE_SERIES_TITLE = re.compile(
    r"\b(?:vol(?:ume)?\.?\s*\d+|masters\b|collection\b|anthology\b|essential\b|classics\b|"
    r"best of\b|greatest\b|the very best\b|legends?\b)",
    re.IGNORECASE,
)


def _compact_title(title: str | None) -> str:
    """Comparison form without spaces or punctuation ("Head Sprung" == "Headsprung")."""

    return _fold_colloquial(_normalize(title)).replace(" ", "")


_MINIMUM_TRACKLIST_FOR_ABSENCE = 4


def _song_title_variants(
    inventory: InventoryRecord,
    recording: MusicBrainzRecording | None,
    match: WikidataOriginalAlbumMatch | None = None,
) -> tuple[str, ...]:
    """Every name this song goes by here, for a tracklist-absence decision.

    Absence rejects an album, so it must not hinge on one spelling: the tag, the resolved
    recording and the catalog's own song title all count, with and without variant or
    alternate-title qualifiers.
    """

    names: list[str] = []
    for value in (
        inventory.title,
        None if recording is None else recording.title,
        None if match is None else match.title,
    ):
        if not value:
            continue
        for candidate in (value, _without_variant(value), _without_alternate_title(value)):
            if candidate and candidate not in names:
                names.append(candidate)
    return tuple(names)


def _alternate_title(title: str) -> str | None:
    match = _TRAILING_ALTERNATE_TITLE.search(title)
    if match is None or len(match.group(1).split()) < 2:
        return None
    return match.group(1).strip()


def _catalog_lists_song_on_album(
    recording: MusicBrainzRecording,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
    single_year: int | None = None,
) -> bool:
    """Whether a structured catalog places this song on a non-compilation album.

    The recording artist's MusicBrainz aliases count ("P!nk" is "Pink" in Wikidata).
    """

    names = _recording_artist_names(recording)
    return any(
        match.provider_key in {"itunes", "wikidata", "musicbrainz"}
        and (match.provider_key != "wikidata" or match.performer_album_verified)
        and not looks_like_compilation_title(match.album)
        and not re.search(r"\s-\s(?:single|ep)\s*$", match.album, flags=re.IGNORECASE)
        and any(_artist_similarity(match.artist, name) >= 0.90 for name in names)
        and _titles_name_same_song(match.title, recording.title)
        and _album_counts_after_single(match, single_year)
        for match in matches
    )


def _recording_artist_names(recording: MusicBrainzRecording) -> tuple[str, ...]:
    names: list[str | None] = [recording.artist_credit]
    for identity in recording.artist_identities:
        names.extend((identity.credited_name, identity.canonical_name, *identity.aliases))
    return tuple(dict.fromkeys(name for name in names if name))


def _album_counts_after_single(
    match: WikidataOriginalAlbumMatch,
    single_year: int | None,
    *,
    much_later_years: int = MUCH_LATER_ALBUM_YEARS,
) -> bool:
    """A catalog album counts as the song's later album unless it came decades after the
    single without a structured studio-album statement (0.7.73: more than
    ``album_choice_much_later_album_years`` after it)."""

    album_year = _year_prefix(match.release_date)
    if single_year is None or album_year is None or album_year <= single_year + much_later_years:
        return True
    return _has_originating_studio_relationship(match)


# Tag writers use look-alike punctuation: "Feat" + U+2024 ONE DOT LEADER, and U+2044 FRACTION
# SLASH or U+2215 DIVISION SLASH between joint credits ("Lynn White <U+2044> J. Blackfoot").
_FEATURED_CREDIT = re.compile(
    r"\s+(?:feat[.\u2024]?|featuring|ft[.\u2024]?|introducing|presents)\s+.*$", re.IGNORECASE
)
_TRAILING_ALTERNATE_TITLE = re.compile(r"\s*[\(\[]([^\(\)\[\]]{2,60})[\)\]]\s*$")
_COLLOQUIAL_WORDS = (
    (re.compile(r"\bwanna\b", re.IGNORECASE), "want to"),
    (re.compile(r"\bgonna\b", re.IGNORECASE), "going to"),
    (re.compile(r"\bgotta\b", re.IGNORECASE), "got to"),
)


def _alias_resolution_needed(recording: MusicBrainzRecording) -> bool:
    """A one-artist recording with a release credited under a name that does not match it."""

    identities = recording.artist_identities
    return bool(
        len(identities) == 1
        and identities[0].artist_id
        and any(
            release.artist_credit
            and not release_belongs_to_recording_artist(release, recording.artist_credit)
            for release in recording.releases
        )
    )


def _alias_credited_releases(
    recording: MusicBrainzRecording, aliases: Iterable[str]
) -> MusicBrainzRecording:
    """Credit to the recording artist each release whose credit is one of that artist's names.

    Only a one-artist recording qualifies: a duet's releases credited to one partner keep the
    existing joint-credit rules. Aliases must be provider-backed names of the same artist
    identity; a generic "Various Artists" name never qualifies. Unchanged input is returned as
    the same object.
    """

    if len(recording.artist_identities) != 1:
        return recording
    keys = {_normalize(alias) for alias in aliases} - {"", *_GENERIC_ARTISTS}
    if not keys:
        return recording
    releases: list[MusicBrainzRelease] = []
    changed = False
    for release in recording.releases:
        if (
            release.artist_credit
            and _normalize(release.artist_credit) in keys
            and not release_belongs_to_recording_artist(release, recording.artist_credit)
        ):
            release = replace(release, artist_credit=recording.artist_credit)
            changed = True
        releases.append(release)
    return replace(recording, releases=tuple(releases)) if changed else recording


def _primary_artist(artist: str | None) -> str | None:
    """The credited main artist without a featured-artist suffix ("Santana feat. X")."""

    if not artist:
        return artist
    primary = _FEATURED_CREDIT.sub("", artist).strip()
    return primary or artist


_CREDIT_SEPARATOR = re.compile(
    r"\s*(?:,|;|[/\u2044\u2215]|\s&\s|\s\+\s|\sx\s|\sand\s|\swith\s|\svs[.\u2024]?\s)\s*",
    re.IGNORECASE,
)


def _lead_credited_artist(artist: str | None) -> str | None:
    """The first act of a joint credit ("Bing Crosby & Grace Kelly" -> "Bing Crosby").

    Only a search variant: the full credit is always tried first, so a duo that is one act
    ("Simon & Garfunkel") still resolves under its own name.
    """

    if not artist:
        return artist
    parts = _CREDIT_SEPARATOR.split(artist, maxsplit=1)
    lead = parts[0].strip()
    if len(parts) < 2 or len(lead) < 3 or lead.casefold() in {"the", "a"}:
        return artist
    return lead


def _without_alternate_title(title: str) -> str:
    """Drop a trailing bracketed alternate title such as "Orinoco Flow (Sail Away)".

    Variant qualifiers (live, remix, edit ...) are handled by ``_without_variant``; this is a
    search variant only, used alongside the full title.
    """

    match = _TRAILING_ALTERNATE_TITLE.search(title)
    if match is None:
        return title
    base = title[: match.start()].strip()
    return base if len(base) >= 2 else title


def _colloquial_title(title: str) -> str:
    """Standard spelling of colloquial words ("Girls Just Wanna Have Fun" -> "Want to")."""

    def spelled(found: re.Match[str], value: str) -> str:
        return value.capitalize() if found.group(0)[:1].isupper() else value

    result = title
    for pattern, replacement in _COLLOQUIAL_WORDS:
        result = pattern.sub(partial(spelled, value=replacement), result)
    return result


def _fold_colloquial(normalized: str) -> str:
    """Comparison form: colloquial words and "n" (rock 'n' roll) spelled out."""

    folded = _colloquial_title(normalized).casefold()
    return re.sub(r"\bn\b", "and", folded)


def _tag_album_cue(inventory: InventoryRecord) -> TrackCue | None:
    """The file's own tagged identity as an album-catalog cue (primary artist, base title)."""

    artist = _primary_artist(inventory.artist)
    if not artist or not inventory.title or _normalize(artist) in _GENERIC_ARTISTS:
        return None
    title = _without_alternate_title(_without_variant(inventory.title))
    return TrackCue(title, artist, "current tags")


def _named_recording_has_release_context(
    inventory: InventoryRecord,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> bool:
    """Whether an opened recording of the named song already has an album or single context."""

    return any(
        _research_identity_agrees(inventory, title=recording.title, artist=recording.artist_credit)
        and (
            has_original_album_context(recording.releases, recording_artist=recording.artist_credit)
            or any(
                is_original_single_context(release, recording_artist=recording.artist_credit)
                for release in recording.releases
            )
        )
        for recording, _cue, _hit, _score in recordings
    )


def _catalog_date_conflicts(candidate: tuple[int, ...], catalog: tuple[int, ...]) -> bool:
    """An earlier catalog year, or a later year less than twelve months on, is a conflict.

    Sex & Violins: MusicBrainz's one 1994-08-12 edition against the catalog's 1995-02-27
    release is a promo/regional date, not a reissue. When either date lacks a month, a
    one-year difference is treated the same way. Full dates compare by day: A Boy Named Goo's
    1994-03-15 edition against the catalog's 1995-03-14 is 364 days, not "twelve months".
    """

    if catalog[0] < candidate[0]:
        return True
    if catalog[0] == candidate[0]:
        return False
    if len(catalog) >= 3 and len(candidate) >= 3:
        try:
            days_later = (
                datetime(catalog[0], catalog[1], catalog[2])
                - datetime(candidate[0], candidate[1], candidate[2])
            ).days
        except ValueError:
            days_later = None
        if days_later is not None:
            return days_later < 365
    if len(catalog) >= 2 and len(candidate) >= 2:
        months_later = (catalog[0] - candidate[0]) * 12 + catalog[1] - candidate[1]
        return months_later < 12
    return catalog[0] - candidate[0] == 1


_CATALOG_CONSENSUS_MAXIMUM_YEARS = 2


def _catalog_year_consensus(matches: Sequence[WikidataOriginalAlbumMatch]) -> int | None:
    """The single year two or more independent catalogs give an album, or ``None``.

    Every dated catalog must agree (Wikidata and Apple both 1995 for A Boy Named Goo); one
    catalog, or catalogs that disagree with each other, settle nothing.
    """

    years_by_provider: dict[str, set[int]] = {}
    for match in matches:
        parts = _date_parts(match.release_date, placeholder_year=True)
        if parts is not None:
            years_by_provider.setdefault(match.provider_key, set()).add(parts[0])
    if len(years_by_provider) < 2:
        return None
    years = set().union(*years_by_provider.values())
    return next(iter(years)) if len(years) == 1 else None


def _date_by_source_order(
    order: Sequence[str],
    *,
    candidate_date: tuple[int, ...],
    musicbrainz_dated: bool,
    matches: Sequence[WikidataOriginalAlbumMatch],
) -> tuple[str | None, str] | None:
    """(the date to write or None to keep the written one, its marker) by the first source of
    ``order`` that dates the album (0.7.90, ruling ak); None when no listed source does."""

    for source in order:
        if source == "musicbrainz":
            if musicbrainz_dated:
                return None, DATE_SOURCE_ORDER_MARKER
        elif source == "catalog_consensus":
            consensus = _catalog_year_consensus(matches)
            if (
                consensus is not None
                and consensus != candidate_date[0]
                and abs(consensus - candidate_date[0]) <= _CATALOG_CONSENSUS_MAXIMUM_YEARS
            ):
                # Independent catalogs agree on one nearby year: write it rather than keep a
                # compilation's date (0.7.8). A larger gap is a reissue question, still review.
                return f"{consensus:04d}", CATALOG_DATE_CONSENSUS_MARKER
        else:
            provider = DATE_SOURCE_PROVIDER_KEYS.get(source)
            dates = [
                parts
                for match in matches
                if match.provider_key == provider
                and (parts := _date_parts(match.release_date, placeholder_year=True)) is not None
            ]
            if dates:
                return _format_date_parts(min(dates, key=_padded_date_parts)), (
                    DATE_SOURCE_ORDER_MARKER
                )
    return None


def _uncontradicted_fuller_date(
    candidate: tuple[int, ...], same_year: Sequence[tuple[int, ...]]
) -> tuple[int, ...] | None:
    """The fullest date of ``same_year`` (the catalogs' dates of the candidate's year) that is
    longer than the candidate and begins with it, when every one of those dates agrees with it
    on the parts they share (0.7.90, ruling at); None otherwise."""

    if len(candidate) >= 3 or not same_year:
        return None
    fullest = max(same_year, key=len)
    if len(fullest) <= len(candidate) or fullest[: len(candidate)] != candidate:
        return None
    for parts in same_year:
        shared = min(len(parts), len(fullest))
        if parts[:shared] != fullest[:shared]:
            return None
    return fullest


def _corroborated_date_precision(
    candidate: tuple[int, ...],
    same_year_catalog: list[tuple[int, ...]],
    *,
    cap_on_disagreement: bool = True,
) -> int:
    """Largest date precision (1 year, 2 month, 3 day) the same-year catalogs support.

    The year itself comes from the proposal's release chronology. A catalog corroborates the
    leading components it shares with the candidate; a catalog that disagrees at some
    component caps the written precision just above the disagreement.
    """

    corroborated = 1
    cap = len(candidate)
    for parts in same_year_catalog:
        shared = min(len(parts), len(candidate))
        agreed = next(
            (index for index in range(shared) if parts[index] != candidate[index]), shared
        )
        corroborated = max(corroborated, agreed)
        if agreed < shared and cap_on_disagreement:
            cap = min(cap, agreed)
    return max(1, min(corroborated, cap))


def _format_date_parts(parts: tuple[int, ...]) -> str:
    return "-".join(
        f"{value:04d}" if index == 0 else f"{value:02d}" for index, value in enumerate(parts)
    )


def _date_parts(value: str | None, *, placeholder_year: bool = False) -> tuple[int, ...] | None:
    text = (value or "").strip()
    match = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", text)
    if match is None:
        return None
    parts = tuple(int(part) for part in match.groups() if part is not None)
    if placeholder_year and len(parts) == 3 and parts[1:] == (1, 1):
        return parts[:1]
    return parts


def _independent_catalog_proposals(
    inventory: InventoryRecord,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
    *,
    featured_artist_policy: FeaturedArtistPolicy = "primary_only",
    featured_artist_join_style: FeaturedArtistJoinStyle = "feat.",
) -> tuple[tuple[float, int, CandidateProposal], ...]:
    """Narrow, two-catalog studio proof; unknown releases/versions remain deferred."""

    duration = _local_duration(inventory)
    if not duration or duration <= 0 or filename_declares_variant(inventory.path):
        return ()
    source_words = set(_normalize(f"{inventory.title or ''} {inventory.album or ''}").split())
    if source_words & {"live", "broadcast", "concert", "demo", "remix", "soundtrack", "karaoke"}:
        return ()
    exact = [
        match
        for match in matches
        if assess_filename_proposal(inventory.path, title=match.title, artist=match.artist).state
        == "agrees"
        and not looks_like_compilation_title(match.album)
        and not any(
            word in _normalize(f"{match.title} {match.album}").split()
            for word in ("live", "remix", "demo", "karaoke", "instrumental", "broadcast")
        )
    ]
    studios = [match for match in exact if _has_originating_studio_relationship(match)]
    # Contradictory original-album statements are not resolved by picking whichever is first.
    if len({_normalize(match.album) for match in exact if match.provider_key == "wikidata"}) != 1:
        return ()
    for studio in studios:
        for apple in exact:
            if not (
                apple.provider_key == "itunes"
                and apple.song_entity_id.startswith("itunes-track-")
                and apple.album_entity_id.startswith("itunes-collection-")
                and apple.collection_verified
                and apple.duration_ms
                and abs(duration - apple.duration_ms / 1000) <= min(2.0, duration * 0.015)
                and _normalize(apple.title) == _normalize(studio.title)
                and _normalize(apple.artist) == _normalize(studio.artist)
                and _normalize(apple.album) == _normalize(studio.album)
                and studio.release_date
                and apple.release_date
                and studio.release_date[:4] == apple.release_date[:4]
            ):
                continue
            proposal = CandidateProposal(
                provider="independent-original-album",
                provider_recording_id=apple.song_entity_id,
                provider_release_id=apple.album_entity_id,
                title=apple.title,
                artist=artist_credit_for_policy(
                    apple.artist, featured_artist_policy, featured_artist_join_style
                ),
                album=studio.album,
                release_group_id=None,
                release_date=studio.release_date,
                original_release_date=studio.release_date,
                edition=None,
                source_url=apple.source_url,
                confidence_score=0.98,
                recording_confidence_score=0.98,
                release_confidence_score=0.50,
                rank=1,
                query_summary=(
                    "Deep Research verified independent studio album proof v1 "
                    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}): exact filename artist/title and "
                    "duration, Wikidata originating studio album, Apple collection identity "
                    "and agreeing chronology. Human review remains required."
                ),
                retrieved_at=max(studio.retrieved_at, apple.retrieved_at),
                evidence=tuple(
                    EvidenceItem(
                        source=match.provider_name,
                        kind="independent_studio_album",
                        supports=True,
                        weight=0.98,
                        summary=(
                            f"{match.song_entity_id} -> {match.album_entity_id}; {match.album}; "
                            f"date {match.release_date}; duration {match.duration_ms}; "
                            f"verified collection {match.collection_verified}; "
                            f"verified performer-album ownership {match.performer_album_verified}; "
                            f"type {match.album_kind}."
                        ),
                        source_url=match.source_url,
                        retrieved_at=match.retrieved_at,
                    )
                    for match in (studio, apple)
                ),
            )
            return ((1.30, 0, proposal),)
    return ()


def _with_soundtrack_debut_markers(
    inventory: InventoryRecord,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    item: tuple[float, int, CandidateProposal],
    search_hits: Sequence[tuple[MusicBrainzSearchHit, TrackCue, float]] = (),
    *,
    much_later_years: int = MUCH_LATER_ALBUM_YEARS,
) -> tuple[float, int, CandidateProposal]:
    score, rank, proposal = item
    if SOUNDTRACK_DEBUT_MARKER in proposal.query_summary:
        return item
    soundtrack = _soundtrack_debut_release(inventory, recordings, proposal=proposal)
    soundtrack_date = (
        _unopened_soundtrack_debut_date(inventory, recordings, proposal, search_hits)
        if soundtrack is None
        else soundtrack.release_group_first_release_date or soundtrack.date
    )
    if soundtrack_date is None:
        return item
    summary = _with_marker(proposal.query_summary, SOUNDTRACK_DEBUT_MARKER)
    soundtrack_year = _year_prefix(soundtrack_date)
    album_year = _year_prefix(proposal.original_release_date or proposal.release_date)
    if (
        soundtrack_year is not None
        and album_year is not None
        and album_year - soundtrack_year > much_later_years
        and SINGLE_MUCH_LATER_ALBUM_MARKER not in summary
    ):
        summary = _with_marker(summary, SINGLE_MUCH_LATER_ALBUM_MARKER)
    return score, rank, replace(proposal, query_summary=summary)


def _unopened_soundtrack_debut_date(
    inventory: InventoryRecord,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    proposal: CandidateProposal,
    search_hits: Sequence[tuple[MusicBrainzSearchHit, TrackCue, float]],
) -> str | None:
    """A soundtrack debut that the proposal's own recording does not show (0.7.19).

    Research opens a recording's full release list only until one has an artist album, so a
    soundtrack filed under another MusicBrainz recording of the same song stayed unseen
    (examples: Mystikal "Jump", Johnny Lee "Lookin' for Love"). Two sources name
    it without another request:

    * the file's own tags, when its album is a soundtrack dated no later than the proposal
      (``soundtrack_source_predates_album``);
    * a search result of the same song (identity and length agree with the file) whose
      releases include an official soundtrack album dated no later than the proposal.

    The dates compare at the precision both share, with the proposal's MusicBrainz
    release-group date (or its catalog's album date of the same year) restoring the month and
    day that a precision reduction removed; a tie goes to the soundtrack. Returns the
    soundtrack's date.
    """

    album = proposal.album
    written = proposal.original_release_date or proposal.release_date
    if not album or not written or looks_like_compilation_title(album):
        return None
    group_date = _proposal_group_first_date(recordings, proposal)
    catalog_dates = album_dates_in_evidence(
        tuple(
            item.summary for item in proposal.evidence if item.kind == "original_album_web_search"
        )
    )
    album_date = most_precise_album_date((written, group_date, *catalog_dates))
    source_date = inventory.date or (None if inventory.year is None else str(inventory.year))
    if soundtrack_source_predates_album(
        source_album=inventory.album,
        source_date=source_date,
        album=album,
        album_dates=(album_date,),
    ):
        return source_date
    local_seconds = _local_duration(inventory)
    earliest: str | None = None
    for hit, _cue, _preliminary in search_hits:
        debut = hit.soundtrack_debut
        if (
            debut is None
            or local_seconds is None
            or hit.duration_ms is None
            or _duration_materially_conflicts(local_seconds, hit.duration_ms)
            or _similarity(debut[1], album) >= 0.80
            or not _research_identity_agrees(inventory, title=hit.title, artist=hit.artist_credit)
            or not soundtrack_date_comes_first(debut[0], album_date)
        ):
            continue
        if earliest is None or not soundtrack_date_comes_first(earliest, debut[0]):
            earliest = debut[0]
    return earliest


def _proposal_group_first_date(
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    proposal: CandidateProposal,
) -> str | None:
    """The MusicBrainz first-release date of the proposal's own release group, if known."""

    for recording, _cue, _hit, _preliminary in recordings:
        if recording.recording_id != proposal.provider_recording_id:
            continue
        for release in recording.releases:
            if (
                proposal.provider_release_id is not None
                and release.release_id == proposal.provider_release_id
            ) or (
                proposal.provider_release_id is None
                and proposal.release_group_id is not None
                and release.release_group_id == proposal.release_group_id
            ):
                return release.release_group_first_release_date or release.date
    return None


def _va_original_candidates(
    inventory: InventoryRecord,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    *,
    album_matches: tuple[WikidataOriginalAlbumMatch, ...] = (),
    featured_artist_policy: FeaturedArtistPolicy = "primary_only",
    featured_artist_join_style: FeaturedArtistJoinStyle = "feat.",
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    own_takes: frozenset[str] = frozenset(),
) -> list[tuple[float, int, CandidateProposal]]:
    """The song's original soundtrack or compilation when no artist album carries it.

    Only a recording whose identity and length agree with the file counts, and only its
    earliest official soundtrack or compilation album. Always moderate (Review).

    0.7.73: a soundtrack's album artist follows the credit rules (``_soundtrack_album_artist``,
    rulings e, f, h and i). When only the act's own singles or EPs came before it, a single
    titled for another song (a B-side) is proposed instead (ruling d,
    ``album_choice_b_side_before_soundtrack``), and after a single titled for the song the
    soundtrack is proposed only under ``album_choice_lead_single_before_soundtrack=soundtrack``
    (the single itself is the single path's proposal). A soundtrack an archival score of the act
    did not replace is marked (ARCHIVAL_SCORE_MARKER, ruling g).

    0.7.84 (ruling v): ``own_takes`` are the recordings of the file's longer take; only their own
    releases can precede its soundtrack or compilation debut (the shorter take's single and album
    came earlier, but they are another take).
    """

    local_seconds = _local_duration(inventory)
    proposals: list[tuple[float, int, CandidateProposal]] = []
    seen: set[str] = set()
    for recording, _cue, _hit, preliminary in recordings:
        if (
            preliminary < 0.90
            or _duration_materially_conflicts(local_seconds, recording.duration_ms)
            or not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            )
        ):
            continue
        debut = _earliest_various_release(
            recording.releases,
            recording.artist_credit,
            # 0.7.90 (ruling am): a concept album credited to its writers is the song's original.
            concept_albums=policy.concept_album != "not_counted",
        )
        if debut is None or (debut.release_group_id or debut.release_id) in seen:
            continue
        earlier = _releases_before_various(
            inventory,
            [item for item in recordings if item[0].recording_id in own_takes]
            if recording.recording_id in own_takes
            else recordings,
            debut,
            # 0.7.90 (ruling aj): an album that carries the song only on later editions is dated
            # by those editions (the reissue of "Blue Moon" came after the Angel Eyes soundtrack),
            # so it no longer hides the soundtrack debut.
            late_edition_years=policy.late_edition_years,
        )
        # 0.7.91 (ruling bj): the act's single (a B-side) and a multi-artist compilation (not a
        # soundtrack: ruling al) the dates cannot order. Under ``single`` the single counts first
        # ("Santa Baby": the Stickwitu single, not Sweet Tracks 2005); under ``review`` both are
        # offered for Review; under ``compilation`` the compilation stays the original.
        unordered_compilation: Literal["single", "review"] | None = None
        if (
            not earlier
            and policy.unordered_single_compilation != "compilation"
            and "soundtrack" not in {kind.casefold() for kind in debut.secondary_types}
            and not is_concept_album(debut, recording.artist_credit)
        ):
            tied = _releases_tied_with_various(
                inventory,
                [item for item in recordings if item[0].recording_id in own_takes]
                if recording.recording_id in own_takes
                else recordings,
                debut,
                late_edition_years=policy.late_edition_years,
            )
            if tied and all(
                is_original_single_context(release, recording_artist=owner.artist_credit)
                for release, owner in tied
            ):
                earlier = tied
                unordered_compilation = policy.unordered_single_compilation
        if earlier and policy.edit_b_side_parent == "soundtrack" and local_seconds is not None:
            # 0.7.91 (ruling br, ``soundtrack``): an edit takes the soundtrack its own recording
            # first appeared on; its longer full take's releases do not precede it.
            earlier = [
                (release, owner)
                for release, owner in earlier
                if not _is_shorter_edit((owner.duration_ms or 0) / 1000, int(local_seconds * 1000))
            ]
        if earlier:
            act_singles = [
                (release, owner)
                for release, owner in earlier
                if is_original_single_context(release, recording_artist=owner.artist_credit)
            ]
            if len(act_singles) != len(earlier):
                continue
            titled = any(_single_names_song(release, owner.title) for release, owner in act_singles)
            choice = (
                policy.lead_single_before_soundtrack if titled else policy.b_side_before_soundtrack
            )
            if choice != "soundtrack":
                if not titled:
                    single, owner = min(
                        act_singles,
                        key=lambda item: release_date_order(
                            item[0].release_group_first_release_date or item[0].date
                        ),
                    )
                    single_key = single.release_group_id or single.release_id
                    if single_key not in seen:
                        seen.add(single_key)
                        b_side = _b_side_single_proposal(
                            inventory,
                            owner,
                            single,
                            debut,
                            preliminary,
                            featured_artist_policy=featured_artist_policy,
                            featured_artist_join_style=featured_artist_join_style,
                        )
                        if local_seconds is not None and _is_shorter_edit(
                            (owner.duration_ms or 0) / 1000, int(local_seconds * 1000)
                        ):
                            # 0.7.91 (ruling br): the file is an edit of the single's full take.
                            b_side = (
                                b_side[0],
                                b_side[1],
                                replace(
                                    b_side[2],
                                    query_summary=_with_marker(
                                        b_side[2].query_summary, EDIT_B_SIDE_PARENT_MARKER
                                    ),
                                ),
                            )
                        if unordered_compilation is not None:
                            b_side = (
                                b_side[0],
                                b_side[1],
                                replace(
                                    b_side[2],
                                    query_summary=_with_marker(
                                        b_side[2].query_summary,
                                        UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER
                                        if unordered_compilation == "single"
                                        else UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER,
                                    ),
                                ),
                            )
                            if not (
                                unordered_compilation == "review"
                                and policy.unordered_single_soundtrack == "review"
                            ):
                                # 0.7.95: ruling al would keep a Various Artists
                                # release the day cannot order against the single; ruling bj,
                                # narrower, decides compilations (application/rule_conflicts).
                                b_side = (
                                    b_side[0],
                                    b_side[1],
                                    _with_rule_conflict(
                                        b_side[2],
                                        policy,
                                        rules=("(al)", "(bj)"),
                                        winner="(bj)",
                                        summary=(
                                            f'the single and the compilation "{debut.title}" '
                                            "cannot be ordered by day. The Single and VA "
                                            "compilation, unorderable setting governs "
                                            "compilations, so it decides this case"
                                        ),
                                    ),
                                )
                        proposals.append(b_side)
                if unordered_compilation != "review" or titled:
                    continue
        debut_year = _year_prefix(debut.release_group_first_release_date or debut.date)
        source_year = _inventory_source_year(inventory)
        if debut_year is not None and (
            (source_year is not None and source_year < debut_year - 1)
            or any(
                (year := _year_prefix(match.release_date)) is not None
                and year < debut_year
                and not looks_like_compilation_title(match.album)
                and _research_identity_agrees(inventory, title=match.title, artist=match.artist)
                for match in album_matches
            )
        ):
            # The file or a catalog dates the song earlier: MusicBrainz lacks its artist
            # album, and a later soundtrack that licensed it is not the original.
            continue
        seen.add(debut.release_group_id or debut.release_id)
        album = original_album_display_title(debut)
        kind = (
            "soundtrack"
            if "soundtrack" in {t.casefold() for t in debut.secondary_types}
            else "concept album"
            if is_concept_album(debut, recording.artist_credit)
            else ("compilation")
        )
        credit_note = ""
        credit_markers = ""
        if kind == "soundtrack":
            album_artist, credit_note, credit_markers = _soundtrack_album_artist(
                recording, debut, policy, inventory
            )
        elif kind == "concept album":
            # 0.7.90 (ruling am): kept Various Artists like a cast album (ruling f), or credited
            # as released under ``album_choice_concept_album=release_credit``.
            credit = " ".join((debut.artist_credit or "").split())
            album_artist = (
                credit if policy.concept_album == "release_credit" and credit else VARIOUS_ARTISTS
            )
            credit_note = f", a concept album credited to its writers ({credit})"
            credit_markers = f"; {CONCEPT_ALBUM_MARKER}"
        else:
            credit = (debut.artist_credit or "").strip()
            album_artist = (
                credit
                if credit and release_belongs_to_recording_artist(debut, recording.artist_credit)
                else VARIOUS_ARTISTS
            )
            compilation_owner = (
                _compilation_artist_owner(recording, debut)
                if policy.artist_credited_compilation == "artist_album"
                else None
            )
            if compilation_owner is not None:
                # 0.7.77 (ruling m): a label compilation MusicBrainz credits to one artist is
                # that artist's album for his own songs (Eminem Presents: The Re-Up).
                album_artist = compilation_owner
                credit_note = ", the label compilation MusicBrainz credits to the song's artist"
                credit_markers = f"; {ARTIST_CREDITED_COMPILATION_MARKER}"
        if _archival_score_after(inventory, recordings, debut, policy):
            credit_markers += f"; {ARCHIVAL_SCORE_MARKER}"
        if unordered_compilation == "review":
            # 0.7.91 (ruling bj, ``review``): beside the act's single, both held.
            credit_markers += f"; {UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER}"
        first = debut.release_group_first_release_date or debut.date
        summary = (
            f"Deep Research found no artist album carrying this recording; its earliest official "
            f'release is the {kind} "{album}" ({first or "undated"}), taken as the original '
            f'album with album artist "{album_artist}"{credit_note} (original-album verification '
            f"{ORIGINAL_ALBUM_VERIFICATION_MARKER.rsplit(' ', 1)[-1]}); "
            f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}; {VA_ORIGINAL_MARKER}{credit_markers}. "
            "Human review remains required."
        )
        proposal = CandidateProposal(
            provider="musicbrainz-deep-research",
            provider_recording_id=recording.recording_id,
            provider_release_id=debut.release_id,
            title=recording.title,
            artist=_current_article_form(
                inventory.artist,
                artist_credit_for_policy(
                    recording.artist_credit, featured_artist_policy, featured_artist_join_style
                ),
            ),
            album=album,
            release_group_id=debut.release_group_id,
            release_date=debut.date,
            original_release_date=first,
            edition=" · ".join(part for part in (debut.country, debut.status) if part) or None,
            source_url=f"https://musicbrainz.org/release/{debut.release_id}",
            confidence_score=min(0.95, preliminary * 0.95),
            rank=1,
            query_summary=summary,
            retrieved_at=recording.retrieved_at,
            recording_confidence_score=preliminary,
            release_confidence_score=0.45,
            evidence=(
                EvidenceItem(
                    source="MusicBrainz",
                    kind="release_chronology",
                    supports=True,
                    weight=0.5,
                    summary=(
                        f"Earliest official release of the recording is the {kind} "
                        f'"{album}" ({first or "undated"}); no artist album carries it.'
                    ),
                    source_url=f"https://musicbrainz.org/release/{debut.release_id}",
                    retrieved_at=recording.retrieved_at,
                ),
            ),
            album_artist=album_artist,
        )
        if TITLE_SONG_SOUNDTRACK_MARKER in credit_markers:
            # 0.7.95: ruling l would make the composer the album artist; ruling bo,
            # narrower, keeps Various Artists for the title song (application/rule_conflicts).
            proposal = _with_rule_conflict(
                proposal,
                policy,
                rules=("(bo)", "(l)"),
                winner="(bo)",
                summary=(
                    f'"{recording.title}" is the title song on "{album}", a soundtrack credited '
                    f"to its composer ({debut.artist_credit}); Film soundtrack by one composer "
                    "would make the composer the album artist, Title song on a composer's "
                    "soundtrack keeps Various Artists"
                ),
            )
        proposals.append((preliminary, 2, proposal))
    return proposals[:2]


def _earliest_various_release(
    releases: tuple[MusicBrainzRelease, ...],
    recording_artist: str | None = None,
    *,
    concept_albums: bool = False,
) -> MusicBrainzRelease | None:
    """The earliest official soundtrack or multi-artist compilation album of the recording.

    The act's own compilation (a greatest-hits album) is not an original release under the
    user's policy; a compilation counts only with a known credit that is not the act's.

    0.7.90 (ruling am, ``concept_albums``): so does a concept album or rock opera credited to its
    writers (``is_concept_album``: Chess, 1984; Jesus Christ Superstar, 1970).
    """

    def qualifies(release: MusicBrainzRelease) -> bool:
        kinds = {t.casefold() for t in release.secondary_types}
        if "soundtrack" in kinds:
            return True
        if concept_albums and is_concept_album(release, recording_artist):
            return True
        return bool(
            "compilation" in kinds
            and release.artist_credit
            and not release_belongs_to_recording_artist(release, recording_artist)
        )

    various = [
        release
        for release in releases
        if (release.primary_type or "").casefold() == "album"
        and qualifies(release)
        and (release.status or "official").casefold() == "official"
        and (release.release_group_first_release_date or release.date)
        # 0.7.73: the act's own soundtrack album is its album (rulings e and i), not a VA one.
        and getattr(release, "artist_soundtrack", None) is None
        # 0.7.91: nor is a collection a ruling made the act's album (rulings aa, bk, be, bl).
        and not getattr(release, "debut_collection", False)
    ]
    return min(various, key=_various_release_order, default=None)


def _various_release_order(release: MusicBrainzRelease) -> tuple[int, int, int, int]:
    """Earliest first (0.7.10): a year-only date sorts after the dated releases of its year,
    and a soundtrack before a compilation of the same date, so a year's hits compilation
    ("Chart Explosion", 1980) never outranks the film that introduced the song ("American
    Gigolo", February 1980)."""

    parts = _date_parts(
        release.release_group_first_release_date or release.date, placeholder_year=True
    ) or (9999,)
    soundtrack = "soundtrack" in {kind.casefold() for kind in release.secondary_types}
    return (
        parts[0],
        parts[1] if len(parts) > 1 else 13,
        parts[2] if len(parts) > 2 else 32,
        0 if soundtrack else 1,
    )


def _song_released_before_various(
    inventory: InventoryRecord,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    debut: MusicBrainzRelease,
) -> bool:
    """Another release of the act's song may precede the VA debut (``_releases_before_various``)."""

    return bool(_releases_before_various(inventory, recordings, debut))


def _releases_tied_with_various(
    inventory: InventoryRecord,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    debut: MusicBrainzRelease,
    *,
    late_edition_years: int | None = None,
) -> list[tuple[MusicBrainzRelease, MusicBrainzRecording]]:
    """The act's releases of the song the VA debut's date cannot order against (0.7.91, ruling
    bj): the same date at the precision both share (two years alone, the same month, the same
    day), each with its recording; ``_releases_before_various`` dates them the same way."""

    va = _date_parts(debut.release_group_first_release_date or debut.date, placeholder_year=True)
    if va is None:
        return []
    found: list[tuple[MusicBrainzRelease, MusicBrainzRecording]] = []
    va_group = debut.release_group_id or debut.release_id
    for recording, _cue, _hit, _score in recordings:
        if not _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        ):
            continue
        for release in recording.releases:
            if (release.release_group_id or release.release_id) == va_group or (
                release.status or "official"
            ).casefold() != "official":
                continue
            other = _date_parts(
                release.date
                if late_edition_years is not None
                and release.date
                and recording_only_on_late_editions(
                    release, releases=recording.releases, maximum_years=late_edition_years
                )
                else release.release_group_first_release_date or release.date,
                placeholder_year=True,
            )
            if other is None:
                continue
            shared = min(len(other), len(va))
            if other[:shared] == va[:shared]:
                found.append((release, recording))
    return found


def _releases_before_various(
    inventory: InventoryRecord,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    debut: MusicBrainzRelease,
    *,
    late_edition_years: int | None = None,
) -> list[tuple[MusicBrainzRelease, MusicBrainzRecording]]:
    """Another release of the act's song may precede the VA debut (0.7.10).

    MusicBrainz can keep a compilation-only recording of a song whose original release sits
    on another recording (Queen "We Will Rock You" on a 1996 Swiss compilation, T. Rex "Get It
    On" on a 1987 sampler). The soundtrack or compilation is the original only when it provably
    comes first among every searched recording of the song by the act: an earlier year or month
    elsewhere, or a year-only VA date while another release names a month of that year, means
    it may not. 0.7.73: the releases that may precede it, each with its recording.

    0.7.90 (ruling aj, ``late_edition_years``): a release of a group whose every edition carrying
    the recording came more than that many years after the group's first release is dated by its
    own edition, not by the group: the album existed before the soundtrack, the song joined it
    later (Steve Holy's "Blue Moon", 2000, reissued with "Good Morning Beautiful" after the 2001
    Angel Eyes soundtrack).
    """

    va = _date_parts(debut.release_group_first_release_date or debut.date, placeholder_year=True)
    if va is None:
        return []
    found: list[tuple[MusicBrainzRelease, MusicBrainzRecording]] = []
    va_group = debut.release_group_id or debut.release_id
    for recording, _cue, _hit, _score in recordings:
        if not _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        ):
            continue
        for release in recording.releases:
            if (release.release_group_id or release.release_id) == va_group or (
                release.status or "official"
            ).casefold() != "official":
                continue
            other = _date_parts(
                release.date
                if late_edition_years is not None
                and release.date
                and recording_only_on_late_editions(
                    release, releases=recording.releases, maximum_years=late_edition_years
                )
                else release.release_group_first_release_date or release.date,
                placeholder_year=True,
            )
            if other is None:
                continue
            if other[0] < va[0] or (
                other[0] == va[0] and len(other) > 1 and (len(va) == 1 or other[1] < va[1])
            ):
                found.append((release, recording))
    return found


# ---- the album-choice rules (0.7.73) -------------------------------------------------------------

_Recordings = Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]]


def _is_artist_soundtrack_proposal(proposal: CandidateProposal) -> bool:
    """A proposal of the act's own soundtrack album (rulings e and i)."""

    summary = proposal.query_summary
    return (
        ARTIST_SOUNDTRACK_MARKER in summary
        or MIXED_CREDIT_SOUNDTRACK_MARKER in summary
        # 0.7.90 (ruling ah): a Various Artists soundtrack the act leads.
        or VA_SOUNDTRACK_LEAD_ACT_MARKER in summary
    )


def _padded_date_parts(parts: tuple[int, ...]) -> tuple[int, int, int]:
    """Sort key of date parts: a missing month or day sorts after the known ones."""

    return (
        parts[0],
        parts[1] if len(parts) > 1 else 13,
        parts[2] if len(parts) > 2 else 32,
    )


def _precise_date_parts(*values: str | None) -> tuple[int, ...] | None:
    """The most precise of ``values`` in the first date's year (a year-only "2009" -> the
    single's own "2009-03-17"); a "YYYY-01-01" is a catalog's year-only placeholder."""

    parsed = [
        parts
        for value in values
        if (parts := _date_parts(value, placeholder_year=True)) is not None
    ]
    if not parsed:
        return None
    year = parsed[0][0]
    return max((parts for parts in parsed if parts[0] == year), key=len)


def _single_proposal_date(
    recordings: _Recordings, proposal: CandidateProposal
) -> tuple[int, ...] | None:
    """A single proposal's date at MusicBrainz's precision (0.7.73).

    Research may have written only the year of a date no catalog corroborates; the single's
    release group and edition keep the month and day.
    """

    return _precise_date_parts(
        proposal.original_release_date,
        _proposal_group_first_date(list(recordings), proposal),
        proposal.release_date,
    )


def _is_soundtrack_album_release(release: MusicBrainzRelease) -> bool:
    """An official soundtrack album (not a compilation of soundtracks)."""

    secondary = {kind.casefold() for kind in release.secondary_types}
    return bool(
        (release.primary_type or "").casefold() == "album"
        and "soundtrack" in secondary
        and "compilation" not in secondary
        and (release.status or "official").casefold() == "official"
    )


def _song_soundtrack_years(
    inventory: InventoryRecord, recordings: _Recordings
) -> list[tuple[str, int]]:
    """(release group, year) of every official soundtrack album of the file's song (0.7.73)."""

    found: list[tuple[str, int]] = []
    for recording, _cue, _hit, _score in recordings:
        if not _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        ):
            continue
        for release in recording.releases:
            year = _year_prefix(release.release_group_first_release_date or release.date)
            if _is_soundtrack_album_release(release) and year is not None:
                found.append((release.release_group_id or release.release_id, year))
    return found


def _is_archival_score(
    group_id: str,
    releases: Sequence[MusicBrainzRelease],
    song_soundtracks: Sequence[tuple[str, int]],
    years: int,
) -> bool:
    """A soundtrack group issued ``years`` or more after another soundtrack of the song (ruling
    g: Harold Faltermeyer's 2024 "Top Gun" score, 38 years after the 1986 soundtrack)."""

    group_years = [
        year
        for release in releases
        if (year := _year_prefix(release.release_group_first_release_date or release.date))
        is not None
    ]
    if not group_years:
        return False
    first = min(group_years)
    return any(
        other != group_id and other_year <= first - years for other, other_year in song_soundtracks
    )


def _artist_soundtrack_groups(
    recording: MusicBrainzRecording,
) -> dict[str, tuple[str, list[MusicBrainzRelease]]]:
    """Each soundtrack album group of the recording credited to its own artist: group ->
    ("performer" or "mixed", its releases) (0.7.73, rulings e and i).

    0.7.77: a recording credited to several MusicBrainz artists is never one performer's
    (``_performer_count``; "Alan Menken & David Zippel" on Hercules is several names, ruling h).
    """

    groups: dict[str, list[MusicBrainzRelease]] = {}
    for release in recording.releases:
        if _is_soundtrack_album_release(release) and release.release_group_id:
            groups.setdefault(release.release_group_id, []).append(release)
    names = _recording_artist_names(recording)
    found: dict[str, tuple[str, list[MusicBrainzRelease]]] = {}
    for group_id, items in groups.items():
        kind, _credited = soundtrack_group_credit(
            items,
            recording.artist_credit,
            performer_names=names,
            performer_count=_performer_count(recording),
        )
        if kind in {"performer", "mixed"}:
            found[group_id] = (kind, items)
    return found


def _various_artists_soundtrack_groups(
    recording: MusicBrainzRecording,
) -> dict[str, list[MusicBrainzRelease]]:
    """Each soundtrack album group of the recording whose releases MusicBrainz credits only to
    Various Artists (0.7.90, ruling ah): group -> its releases."""

    groups: dict[str, list[MusicBrainzRelease]] = {}
    for release in recording.releases:
        if _is_soundtrack_album_release(release) and release.release_group_id:
            groups.setdefault(release.release_group_id, []).append(release)
    names = _recording_artist_names(recording)
    return {
        group_id: items
        for group_id, items in groups.items()
        if soundtrack_group_credit(
            items,
            recording.artist_credit,
            performer_names=names,
            performer_count=_performer_count(recording),
        )[0]
        == "various_artists"
        and all(
            (release.artist_credit or "").strip().casefold() == VARIOUS_ARTISTS.casefold()
            for release in items
            if (release.status or "official").casefold() == "official"
        )
    }


def _leads_soundtrack(recording: MusicBrainzRecording, lead: str) -> bool:
    """The recording's own act is the soundtrack's lead act (one of its credited names)."""

    return any(
        _artist_similarity(name, lead) >= 0.90 for name in _recording_artist_names(recording)
    )


def _with_artist_soundtracks(
    inventory: InventoryRecord,
    recordings: _Recordings,
    policy: AlbumChoicePolicy,
    *,
    lead_acts: Mapping[str, str] | None = None,
) -> list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]]:
    """The recordings with the act's own soundtrack albums marked as its albums (0.7.73).

    Ruling e (``album_choice_artist_soundtrack``): a soundtrack album every official release of
    which is credited to the song's artist alone is that artist's album (Aimee Mann "Magnolia").
    Ruling i (``album_choice_mixed_credit_soundtrack``): so is one MusicBrainz credits to the
    artist on some releases and to Various Artists on the others, for that artist's songs (The
    Bodyguard for Whitney Houston); the other singers' songs keep Various Artists, because their
    recording's artist is not the credit. Ruling g (``album_choice_archival_score``): not one
    issued ``album_choice_archival_score_years`` or more after another soundtrack of the song.
    A marked release (``MusicBrainzRelease.artist_soundtrack``) ranks as an artist album.

    0.7.90 (ruling ah, ``album_choice_va_soundtrack_lead_act=lead_act_album``): so is a soundtrack
    MusicBrainz credits only to Various Artists whose lead act (``lead_acts``: group -> the act
    credited on the most tracks, ``_learn_soundtrack_lead_acts``) is the song's act, for that
    act's songs ("lead"; Buster, 1988: Phil Collins; La Bamba, 1987: Los Lobos).
    """

    leads = dict(lead_acts or {}) if policy.va_soundtrack_lead_act == "lead_act_album" else {}
    if (
        policy.artist_soundtrack != "artist_album"
        and policy.mixed_credit_soundtrack != "lead_artist_album"
        and not leads
    ):
        return list(recordings)
    song_soundtracks: list[tuple[str, int]] | None = None
    result: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]] = []
    for recording, cue, hit, score in recordings:
        tags: dict[str, str] = {}
        for group_id, (kind, items) in _artist_soundtrack_groups(recording).items():
            if (kind == "performer" and policy.artist_soundtrack != "artist_album") or (
                kind == "mixed" and policy.mixed_credit_soundtrack != "lead_artist_album"
            ):
                continue
            if _soundtrack_stage(items, inventory) == "stage":
                # 0.7.77 (rulings f and l): a stage cast album credited like the recording is
                # the composer's credit, not a performer's album (Les Miserables).
                continue
            if policy.archival_score == "keep_original_soundtrack":
                if song_soundtracks is None:
                    song_soundtracks = _song_soundtrack_years(inventory, recordings)
                if _is_archival_score(
                    group_id, items, song_soundtracks, policy.archival_score_years
                ):
                    continue
            tags[group_id] = "artist" if kind == "performer" else "mixed"
        lead_credits: dict[str, str] = {}
        for group_id in _various_artists_soundtrack_groups(recording) if leads else ():
            lead = leads.get(group_id)
            if lead and group_id not in tags and _leads_soundtrack(recording, lead):
                tags[group_id] = "lead"
                # Credited to the lead act for the ranking (every release says Various Artists).
                lead_credits[group_id] = recording.artist_credit or lead
        if tags:
            recording = replace(
                recording,
                releases=tuple(
                    replace(
                        release,
                        artist_soundtrack=tags[release.release_group_id],
                        artist_credit=lead_credits[release.release_group_id],
                        artist_credit_names=None,
                    )
                    if release.release_group_id in lead_credits
                    else replace(release, artist_soundtrack=tags[release.release_group_id])
                    if release.release_group_id in tags
                    else release
                    for release in recording.releases
                ),
            )
        result.append((recording, cue, hit, score))
    return result


def _archival_score_after(
    inventory: InventoryRecord,
    recordings: _Recordings,
    debut: MusicBrainzRelease,
    policy: AlbumChoicePolicy,
) -> bool:
    """A soundtrack album of the act issued ``album_choice_archival_score_years`` or more after
    the song's original soundtrack ``debut``, which it did not replace (ruling g)."""

    if policy.archival_score != "keep_original_soundtrack":
        return False
    debut_year = _year_prefix(debut.release_group_first_release_date or debut.date)
    if debut_year is None:
        return False
    for recording, _cue, _hit, _score in recordings:
        if not _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        ):
            continue
        for group_id, (_kind, items) in _artist_soundtrack_groups(recording).items():
            if group_id == debut.release_group_id:
                continue
            years = [
                year
                for item in items
                if (year := _year_prefix(item.release_group_first_release_date or item.date))
                is not None
            ]
            if years and min(years) - debut_year >= policy.archival_score_years:
                return True
    return False


def _soundtrack_album_artist(
    recording: MusicBrainzRecording,
    debut: MusicBrainzRelease,
    policy: AlbumChoicePolicy,
    inventory: InventoryRecord | None = None,
) -> tuple[str, str, str]:
    """The album artist of a soundtrack original, why, and its review marker (0.7.73).

    * Various Artists credit: Various Artists;
    * the song's artist alone (an archival score's original, or ruling e turned off): that
      credit, as before 0.7.73;
    * the artist on some releases, Various Artists on others (ruling i turned off): Various
      Artists;
    * several names, the song's artist among them (ruling h, The Last Emperor):
      ``album_choice_several_name_soundtrack_artist``;
    * others than the song's artist, such as a cast album's composers (ruling f, South
      Pacific): ``album_choice_composer_soundtrack_artist``;
    * a credit that may name the artist's own act or several names, while MusicBrainz's credit
      names are unknown: the credit, as before, marked SOUNDTRACK_CREDIT_UNVERIFIED_MARKER.

    0.7.77 (rulings f and l): a stage show's cast album (its titles or the
    file's album say so: "Broadway", "Original London Cast", "Highlights from") keeps Various
    Artists also when MusicBrainz credits it like the recording, to the composer (Les
    Miserables). A film's soundtrack credited to one composer or one music-director act takes
    that credit (``album_choice_film_composer_soundtrack_artist``: James and the Giant Peach ->
    Randy Newman, Kuch Kuch Hota Hai -> Jatin-Lalit); when nothing tells a film from a stage
    show it is marked SOUNDTRACK_STAGE_UNVERIFIED_MARKER for Review; a credit that may name one
    composer or several (an old cache's "Menken & Ashman") keeps Various Artists, marked
    SOUNDTRACK_CREDIT_UNVERIFIED_MARKER. Several names stay Various Artists (f, h).

    0.7.84 (ruling y, ``album_choice_split_soundtrack=singer_and_composer``): a soundtrack
    credited to exactly two names, the song's own act one of them, is split between a singer's
    songs and a composer's score (The Electric Horseman, 1979: Willie Nelson / Dave Grusin): the
    track's own act is its album artist (Willie Nelson for his songs, Dave Grusin for the score),
    marked SPLIT_SOUNDTRACK_MARKER. Three names or more stay ruling h's.
    """

    group = [
        release
        for release in recording.releases
        if (release.release_group_id or release.release_id)
        == (debut.release_group_id or debut.release_id)
    ] or [debut]
    kind, credited = soundtrack_group_credit(
        group,
        recording.artist_credit,
        performer_names=_recording_artist_names(recording),
        performer_count=_performer_count(recording),
    )
    credit = " ".join(((credited or debut).artist_credit or "").split())
    stage = _soundtrack_stage(group, inventory)
    if credit and _CAST_CREDIT.search(credit):
        # 0.7.77: a credit to a cast ("The High School Musical Cast", "Original Broadway Cast")
        # is the cast album's, kept Various Artists like a stage show's (rulings f, l).
        stage = "stage"
    if kind == "various_artists" and policy.film_composer_soundtrack_artist == "composer":
        # 0.7.77 (ruling l): every dated edition credits the same one composer, and only an
        # undated one says Various Artists (Aladdin, 1992-11-06: Alan Menken). A soundtrack whose
        # dated editions credit Various Artists too stays Various Artists (The Bodyguard's other
        # singers, ruling i).
        dated = [
            release
            for release in group
            if (release.status or "official").casefold() == "official"
            and _date_parts(release.date) is not None
        ]
        credits = {" ".join((release.artist_credit or "").split()) for release in dated}
        if (
            dated
            and len(credits) == 1
            and all(
                soundtrack_release_credit(
                    release,
                    recording.artist_credit,
                    performer_names=_recording_artist_names(recording),
                    performer_count=_performer_count(recording),
                )
                == "other"
                for release in dated
            )
        ):
            kind, credited = "other", _original_edition(dated)
            credit = " ".join(((credited or debut).artist_credit or "").split())
    if kind == "performer" and credit:
        if stage == "stage":
            return (
                VARIOUS_ARTISTS,
                f", a stage cast album credited to its composer ({credit})",
                f"; {STAGE_CAST_ALBUM_MARKER}",
            )
        return credit, ", its own credit", ""
    if kind == "mixed":
        return (
            VARIOUS_ARTISTS,
            ", credited to the artist on some releases and to Various Artists on others",
            "",
        )
    if kind == "joint" and credit:
        if (
            policy.split_soundtrack == "singer_and_composer"
            and credit_name_count(credited or debut) == 2
            and recording.artist_credit
        ):
            # 0.7.84 (ruling y): one singer's songs and one composer's score.
            return (
                " ".join(recording.artist_credit.split()),
                f", one of the two names of a soundtrack split between a singer's songs and a "
                f"composer's score ({credit})",
                f"; {SPLIT_SOUNDTRACK_MARKER}",
            )
        if policy.several_name_soundtrack_artist == "joint_credit":
            return credit, ", its joint credit", ""
        return VARIOUS_ARTISTS, f", credited to several names ({credit})", ""
    if kind == "other" and credit:
        if policy.composer_soundtrack_artist == "release_credit":
            return credit, ", its own credit", ""
        if stage == "stage":
            return (
                VARIOUS_ARTISTS,
                f", a stage cast album credited to others than the song's artist ({credit})",
                f"; {STAGE_CAST_ALBUM_MARKER}",
            )
        if (
            policy.film_composer_soundtrack_artist == "composer"
            and policy.title_song_soundtrack == "various_artists"
            and credit_name_count(credited or debut) == 1
            and _is_title_song(recording, debut)
        ):
            # 0.7.91 (ruling bo): a pop title song by another performer on a soundtrack credited to
            # the score's composer (Shirley Bassey's "Goldfinger", John Barry's soundtrack) is the
            # soundtrack's, album artist Various Artists, not ruling l's composer.
            return (
                VARIOUS_ARTISTS,
                f", the film's title song by another performer on a soundtrack credited to its "
                f"composer ({credit})",
                f"; {TITLE_SONG_SOUNDTRACK_MARKER}",
            )
        if policy.film_composer_soundtrack_artist == "composer":
            names = credit_name_count(credited or debut)
            if names == 1 and stage == "film":
                return (
                    credit,
                    ", a film soundtrack credited to one composer",
                    f"; {FILM_COMPOSER_SOUNDTRACK_MARKER}",
                )
            if names == 1:
                return (
                    credit,
                    ", a soundtrack credited to one composer (a film's or a stage show's)",
                    f"; {FILM_COMPOSER_SOUNDTRACK_MARKER}; {SOUNDTRACK_STAGE_UNVERIFIED_MARKER}",
                )
            if names is None:
                return (
                    VARIOUS_ARTISTS,
                    f", credited to others than the song's artist ({credit}), one name or several",
                    f"; {SOUNDTRACK_CREDIT_UNVERIFIED_MARKER}",
                )
        return VARIOUS_ARTISTS, f", credited to others than the song's artist ({credit})", ""
    if (
        kind == "unknown"
        and credit
        and release_belongs_to_recording_artist(
            replace(debut, artist_credit=credit), recording.artist_credit
        )
    ):
        return (
            credit,
            ", its own credit, which may name one act or several",
            f"; {SOUNDTRACK_CREDIT_UNVERIFIED_MARKER}",
        )
    return VARIOUS_ARTISTS, "", ""


def _tracklist_is_new_material(editions: Sequence[MusicBrainzEdition], album_year: int) -> bool:
    """The earliest dated edition's tracks are new (0.7.90, ruling aa): at least two tracks, the
    first release of at least half of them known, and none first released more than a year
    before ``album_year`` (a debut LP's lead singles may precede it by months)."""

    dated = [
        (parts, edition)
        for edition in editions
        if len(edition.tracks) >= 2 and (parts := _date_parts(edition.date)) is not None
    ]
    if not dated:
        return False
    _parts, earliest = min(dated, key=lambda item: _padded_date_parts(item[0]))
    years = [
        year
        for track in earliest.tracks
        if (year := _year_prefix(track.first_release_date)) is not None
    ]
    if len(years) * 2 < len(earliest.tracks):
        return False
    return all(year >= album_year - 1 for year in years)


def _tracklist_repackages_earlier(editions: Sequence[MusicBrainzEdition]) -> bool:
    """The earliest dated edition's every track (two or more) was first released before the
    edition, at the precision both dates share (0.7.84, ruling z): a repackage, no new
    recording on it. Unknown first-release dates are never judged."""

    dated = [
        (parts, edition)
        for edition in editions
        if len(edition.tracks) >= 2 and (parts := _date_parts(edition.date)) is not None
    ]
    if not dated:
        return False
    parts, edition = min(dated, key=lambda item: (_padded_date_parts(item[0]), item[1].release_id))
    for track in edition.tracks:
        first = _date_parts(track.first_release_date)
        if first is None:
            return False
        shared = min(len(first), len(parts))
        if not first[:shared] < parts[:shared]:
            return False
    return True


def _later_act_ep(
    recording: MusicBrainzRecording,
    ranked_contexts: Sequence[RankedReleaseContext],
    singles: Sequence[RankedReleaseContext],
) -> RankedReleaseContext | None:
    """The act's own EP titled for another song that carries the recording, released with or
    after its single, whose earliest edition is taken as the single's later album (0.7.77,
    ruling o); None without one. An EP titled for the song is the single itself, and an EP of
    the pre-LP era (to PRE_LP_ERA_LAST_ALBUM_YEAR) from a later year than the single repackages
    singles, as the hits collections of the time do."""

    single_dates = [
        parts
        for item in singles
        if (
            parts := _precise_date_parts(
                item.release.release_group_first_release_date, item.release.date
            )
        )
        is not None
    ]
    single = min(single_dates, key=_padded_date_parts) if single_dates else None
    found: list[tuple[tuple[int, ...], RankedReleaseContext]] = []
    for item in ranked_contexts:
        release = item.release
        if (
            (release.primary_type or "").casefold() != "ep"
            or (release.status or "official").casefold() != "official"
            or not is_original_single_context(release, recording_artist=recording.artist_credit)
            or _single_names_song(release, recording.title)
            or _recording_postdates_release(recording.title, release)
        ):
            continue
        parts = _precise_date_parts(release.release_group_first_release_date, release.date)
        if parts is None:
            continue
        if single is not None:
            shared = min(len(parts), len(single))
            if parts[:shared] < single[:shared]:
                # An EP before the single carried the song first: it is not the later album.
                continue
            if parts[0] <= PRE_LP_ERA_LAST_ALBUM_YEAR and parts[0] > single[0]:
                # A pre-LP-era EP of a later year repackages the act's singles, like the hits
                # collections of the time (Pat Boone's 1957 "A Date With Pat Boone" EP after the
                # 1956 single "Don't Forbid Me"): not the single's album.
                continue
        found.append((parts, item))
    if not found:
        return None
    return min(
        found,
        key=lambda entry: (
            _padded_date_parts(entry[0]),
            release_date_order(entry[1].release.date),
            entry[1].release.release_id,
        ),
    )[1]


def _act_album_title_keys(
    recordings: _Recordings,
    catalog_albums: Sequence[WikidataOriginalAlbumMatch],
    artist: str | None,
) -> frozenset[str]:
    """Title keys of the act's albums research saw (0.7.77, ruling n): the Album release groups
    of the opened recordings credited to the act, and the catalogs' albums of the act."""

    keys: set[str] = set()
    for recording, _cue, _hit, _score in recordings:
        if _artist_similarity(recording.artist_credit, artist) < 0.90:
            continue
        for release in recording.releases:
            credit = " ".join((release.artist_credit or "").split())
            if (
                (release.primary_type or "").casefold() == "album"
                and credit
                and _normalize(credit) != "various artists"
                and release_belongs_to_recording_artist(release, recording.artist_credit)
            ):
                for title in (release.release_group_title, release.title):
                    if title:
                        keys.add(album_title_key(base_album_title(title)))
    for match in catalog_albums:
        # The catalogs that name albums (as ``_catalog_lists_song_on_album``): a Discogs master or
        # a MusicBrainz single match may be the single itself.
        if (
            match.album
            and match.provider_key in {"itunes", "wikidata", "musicbrainz"}
            and (match.provider_key != "wikidata" or match.performer_album_verified)
            and _artist_similarity(match.artist, artist) >= 0.90
            and not re.search(r"\s-\s(?:single|ep)\s*$", match.album, flags=re.IGNORECASE)
        ):
            keys.add(album_title_key(base_album_title(match.album)))
    keys.discard("")
    return frozenset(keys)


def _with_single_title_clash(
    candidates: Sequence[tuple[float, int, CandidateProposal]],
    recordings: _Recordings,
    catalog_albums: Sequence[WikidataOriginalAlbumMatch],
    single_keys: set[tuple[str | None, str | None]],
    policy: AlbumChoicePolicy,
) -> list[tuple[float, int, CandidateProposal]]:
    """Singles written as the album, tagged "<title> (single)" when the act has an album of
    that title (0.7.77, ruling n, ``album_choice_single_title_clash=single_suffix``), so Plex
    keeps them apart: Green Day's "Warning" single and its B-side "Scumbag" ->
    "Warning (single)". Every single proposal counts: the song's own single, a B-side single
    and a lead single."""

    if policy.single_title_clash != "single_suffix":
        return list(candidates)
    result: list[tuple[float, int, CandidateProposal]] = []
    titles: dict[str, frozenset[str]] = {}
    for score, rank, proposal in candidates:
        summary = proposal.query_summary
        single = bool(
            (proposal.provider_recording_id, proposal.provider_release_id) in single_keys
            or ORIGINAL_SINGLE_MARKER in summary
            or B_SIDE_SINGLE_MARKER in summary
        )
        album = proposal.album or ""
        if (
            single
            and album
            and not album.casefold().endswith(SINGLE_TITLE_CLASH_SUFFIX.casefold())
            and EP_LATER_ALBUM_MARKER not in summary
        ):
            artist = proposal.artist or ""
            if artist not in titles:
                titles[artist] = _act_album_title_keys(recordings, catalog_albums, artist)
            if album_title_key(base_album_title(album)) in titles[artist]:
                proposal = replace(
                    proposal,
                    album=f"{album}{SINGLE_TITLE_CLASH_SUFFIX}",
                    query_summary=_with_marker(summary, SINGLE_TITLE_CLASH_MARKER),
                )
        result.append((score, rank, proposal))
    return result


# 0.7.77: a credit naming a cast is a cast album's.
_CAST_CREDIT = re.compile(r"\bcast\b", re.IGNORECASE)


_BOND_FILM_KEYS = frozenset(album_title_key(title) for title in JAMES_BOND_FILMS)
_FILM_TITLE_SPLIT = re.compile(r"\s*[\(\[]|\s+[-\u2013\u2014]\s+|:\s")


def _proposal_from_release(
    lead: CandidateProposal,
    owner: MusicBrainzRecording,
    release: MusicBrainzRelease,
    marker: str,
    note: str,
) -> CandidateProposal:
    """A proposal of ``release`` (carrying ``owner``) built on research's lead (its title, artist,
    genre and credits kept), marked ``marker`` (0.7.91, rulings br and bs)."""

    credit = " ".join((release.artist_credit or "").split())
    if credit.casefold() in {"various artists", "various artist"}:
        album_artist: str | None = VARIOUS_ARTISTS
    elif not credit or release_belongs_to_recording_artist(release, owner.artist_credit):
        album_artist = None
    else:
        album_artist = credit
    first = release.date or release.release_group_first_release_date
    return replace(
        lead,
        provider="musicbrainz-deep-research",
        provider_recording_id=owner.recording_id,
        provider_release_id=release.release_id,
        album=original_album_display_title(release),
        release_group_id=release.release_group_id,
        release_date=release.date or first,
        original_release_date=first,
        edition=_edition_label(release),
        source_url=f"https://musicbrainz.org/recording/{owner.recording_id}",
        query_summary=(
            "Deep Research used MusicBrainz release chronology "
            f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}); {marker}: {note}. Human review remains "
            "required."
        ),
        evidence=(
            EvidenceItem(
                source="MusicBrainz",
                kind="release_context",
                supports=True,
                weight=0.6,
                summary=f"{note} ({release.title}, {first or 'undated'})."[:500],
                source_url=f"https://musicbrainz.org/release/{release.release_id}",
                retrieved_at=owner.retrieved_at,
            ),
        ),
        album_artist=album_artist,
        release_track_number=None,
        release_track_total=None,
        release_disc_number=None,
        release_disc_total=None,
    )


def _with_release_lead(
    proposals: tuple[CandidateProposal, ...],
    release: MusicBrainzRelease,
    owner: MusicBrainzRecording,
    marker: str,
    note: str,
) -> tuple[CandidateProposal, ...]:
    """``release`` leads, marked ``marker``: research's own proposal of it (the release or its
    group), else one built on the lead (``_proposal_from_release``); first in Review too."""

    group = release.release_group_id
    for index, proposal in enumerate(proposals):
        if proposal.provider_release_id == release.release_id or (
            group and proposal.release_group_id == group
        ):
            marked = replace(proposal, query_summary=_with_marker(proposal.query_summary, marker))
            return _promoted_first(marked, (*proposals[:index], *proposals[index + 1 :]))
    built = _proposal_from_release(proposals[0], owner, release, marker, note)
    return _promoted_first(built, proposals)


def _with_rule_conflict(
    proposal: CandidateProposal,
    policy: AlbumChoicePolicy,
    *,
    rules: tuple[str, ...],
    winner: str,
    summary: str,
) -> CandidateProposal:
    """0.7.95: ``proposal`` records that two rules disagreed and the precedence's
    winner (``rule_conflict`` evidence, weight 0, and the informational mark) when
    ``rule_conflict_evidence`` is ``record``; unchanged otherwise."""

    if policy.rule_conflict_evidence != "record":
        return proposal
    from beatneat.application.rule_conflicts import (
        RULE_CONFLICT_MARKER,
        rule_conflict_evidence,
    )

    item = rule_conflict_evidence(
        rules=rules, winner=winner, summary=summary, retrieved_at=proposal.retrieved_at
    )
    return replace(
        proposal,
        query_summary=_with_marker(proposal.query_summary, RULE_CONFLICT_MARKER),
        evidence=(*proposal.evidence, item),
    )


def _release_order(release: MusicBrainzRelease) -> tuple[tuple[int, ...], str]:
    return (
        release_date_order(release.date or release.release_group_first_release_date),
        release.release_id,
    )


def _is_official_dated(release: MusicBrainzRelease) -> bool:
    return (release.status or "official").casefold() == "official" and (
        _date_parts(release.date or release.release_group_first_release_date) is not None
    )


def _with_long_version_first_release(
    inventory: InventoryRecord,
    proposals: tuple[CandidateProposal, ...],
    recordings: _Recordings,
    *,
    lp: bool = False,
) -> tuple[CandidateProposal, ...]:
    """0.7.91 (ruling bs, ``album_choice_long_version=first_release``): a file whose title or name
    names a long version (``names_long_version``) takes the single that carried the long version
    when it was released as a single, else the compilation it first appeared on (Der Kommissar's
    long version), marked LONG_VERSION_FIRST_RELEASE_MARKER (Review). The long version is the
    recordings of the song by the act of the file's length (those titled as a long version when
    any are); a first release on an album leaves research's order.

    0.7.96 part A, ruling cw (``lp``: ``album_choice_long_version_lp=lp``, the
    default): when the act's own LP carries the long version in the single's year
    or earlier, the 12-inch single is "from the LP" and the LP leads, marked
    LONG_VERSION_LP_MARKER; ``twelve_inch`` keeps the single."""

    if not proposals or not (
        names_long_version(inventory.title) or names_long_version(Path(inventory.path).stem)
    ):
        return proposals
    local = _local_duration(inventory)
    takes = [
        recording
        for recording, _cue, _hit, _score in recordings
        if _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        )
        and not _duration_materially_conflicts(local, recording.duration_ms)
    ]
    named = [recording for recording in takes if names_long_version(recording.title)]
    carried = [
        (release, recording)
        for recording in (named or takes)
        for release in recording.releases
        if _is_official_dated(release)
    ]
    singles = [
        item
        for item in carried
        if is_original_single_context(item[0], recording_artist=item[1].artist_credit)
    ]
    compilations = [
        item
        for item in carried
        if "compilation" in {kind.casefold() for kind in item[0].secondary_types}
    ]
    albums = [
        item
        for item in carried
        if (item[0].primary_type or "album").casefold() == "album"
        and not {kind.casefold() for kind in item[0].secondary_types} & _LONG_VERSION_NOT_LP
    ]
    if singles and albums and lp:
        single, _single_owner = min(singles, key=lambda item: _release_order(item[0]))
        album, album_owner = min(albums, key=lambda item: _release_order(item[0]))
        single_year = release_date_order(single.release_group_first_release_date or single.date)
        album_year = release_date_order(album.release_group_first_release_date or album.date)
        if album_year[0] <= single_year[0]:
            return _with_release_lead(
                proposals,
                album,
                album_owner,
                LONG_VERSION_LP_MARKER,
                "the long version is on the act's LP of the 12-inch single's year; the single "
                "is from the LP (Long version on an LP and a 12-inch)",
            )
    if singles:
        release, owner = min(singles, key=lambda item: _release_order(item[0]))
        note = "the long version was released as a single"
    elif compilations:
        release, owner = min(compilations, key=lambda item: _release_order(item[0]))
        note = "the long version first appeared on this compilation"
    else:
        return proposals
    return _with_release_lead(proposals, release, owner, LONG_VERSION_FIRST_RELEASE_MARKER, note)


def _with_edit_b_side_parent(
    inventory: InventoryRecord,
    proposals: tuple[CandidateProposal, ...],
    recordings: _Recordings,
) -> tuple[CandidateProposal, ...]:
    """0.7.91 (ruling br, ``album_choice_edit_b_side_parent=b_side_single``): research's leading
    proposal is a soundtrack or compilation original, the file is an edit (a studio recording of
    the song by the act at least ``_EDIT_MINIMUM_SECONDS`` longer exists: its full take), and that
    full take was first released as a B-side (the act's single titled for another song) before
    the soundtrack: the B-side single, the edit's parent, leads (Roxy Music "Lover"), marked
    EDIT_B_SIDE_PARENT_MARKER (Review)."""

    if not proposals:
        return proposals
    lead = proposals[0]
    summary = lead.query_summary or ""
    if not (
        VA_ORIGINAL_MARKER in summary
        or SOUNDTRACK_DEBUT_MARKER in summary
        or (lead.album_artist or "").casefold() == VARIOUS_ARTISTS.casefold()
    ):
        return proposals
    local = _local_duration(inventory)
    if local is None:
        return proposals
    from beatneat.application.accuracy_engine import title_version_kind

    lead_date = release_date_order(lead.original_release_date or lead.release_date)
    found: list[tuple[MusicBrainzRelease, MusicBrainzRecording]] = []
    for recording, _cue, _hit, _score in recordings:
        if (
            not recording.duration_ms
            # The file is an edit of this longer take.
            or not _is_shorter_edit(recording.duration_ms / 1000, int(local * 1000))
            or title_version_kind(recording.title) != "studio"
            or not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            )
        ):
            continue
        dated = [release for release in recording.releases if _is_official_dated(release)]
        if not dated:
            continue
        first = min(dated, key=_release_order)
        if (
            is_original_single_context(first, recording_artist=recording.artist_credit)
            and not _single_names_song(first, recording.title)
            and release_date_order(first.date or first.release_group_first_release_date) < lead_date
        ):
            found.append((first, recording))
    if not found:
        return proposals
    release, owner = min(found, key=lambda item: _release_order(item[0]))
    return _with_release_lead(
        proposals,
        release,
        owner,
        EDIT_B_SIDE_PARENT_MARKER,
        "the edit's full take was first released as this single's B-side",
    )


# ---- 0.7.92: rules (bu)-(by) and the hits-compilation guard ------------------------------------

# Ruling bv: a title or disambiguation naming themes (western, film or television themes).
_THEMES_TITLE: Final = re.compile(
    r"\b(?:themes?|westerns?|cowboys?|frontier|movies?|films?|screen|television|tv)\b",
    re.IGNORECASE,
)
# Ruling bx: markers of a proposal of the act's own collection.
# Ruling cw: the release kinds that are no LP of the act's own (a long version's LP).
_LONG_VERSION_NOT_LP: Final = frozenset(
    {"compilation", "soundtrack", "live", "remix", "dj-mix", "mixtape/street", "demo"}
)
_ACT_COLLECTION_MARKERS: Final = (
    HITS_COLLECTION_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
)
# Ruling by: a length within this share (or these seconds) of a recording is that recording's.
_TAKE_LENGTH_SHARE: Final = 0.03
_TAKE_LENGTH_SECONDS: Final = 4.0
# The hits-compilation guard: a decade a compilation title names ("Pure 80's", "The 60s",
# "2000s Hits").
_TITLE_DECADE: Final = re.compile(r"\b(19|20)?(\d)0['\u2019]?s\b", re.IGNORECASE)


def _with_split_singles(
    recordings: _Recordings,
) -> list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]]:
    """0.7.92 (ruling bw): a single split between two acts (``split_single_acts``: the credit
    "Victor Young and His Singing Strings / Bing Crosby") that carries the recording counts as the
    recording's own act's single: its credit becomes that act's and the release is marked
    ``split_single`` (the acts, A-side first), whose album artist ruling bw decides
    (``_split_single_album_artist``)."""

    result: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]] = []
    for recording, cue, hit, score in recordings:
        releases: list[MusicBrainzRelease] = []
        changed = False
        for release in recording.releases:
            acts = None if release.split_single else split_single_acts(release)
            own = None if acts is None else split_single_act_of(acts, recording.artist_credit)
            if acts is not None and own is not None:
                releases.append(
                    replace(
                        release,
                        artist_credit=own,
                        artist_credit_names=(own,),
                        split_single=acts,
                    )
                )
                changed = True
            else:
                releases.append(release)
        result.append(
            (
                replace(recording, releases=tuple(releases)) if changed else recording,
                cue,
                hit,
                score,
            )
        )
    return result


def _split_single_album_artist(
    release: MusicBrainzRelease, proposed_artist: str, policy: AlbumChoicePolicy
) -> str | None:
    """0.7.92 (ruling bw, ``album_artist_split_single``): the album artist of a split single:
    each track's own act (``track_act``: None, the written artist, Victor Young for his side of
    the 1957 Decca "Around the World"), the A-side's act (``a_side_act``), or Various Artists."""

    del proposed_artist
    if policy.split_single_album_artist == "various_artists":
        return VARIOUS_ARTISTS
    if policy.split_single_album_artist == "a_side_act" and release.split_single:
        return release.split_single[0]
    return None


def _is_themes_collection(release: MusicBrainzRelease, recording: MusicBrainzRecording) -> bool:
    """0.7.92 (ruling bv): a themed album of the act's earlier themes that MusicBrainz types
    Compilation: an official Album whose only secondary type is Compilation, credited to the act
    (not Various Artists), under no collection title, whose title or disambiguation names themes
    (``_THEMES_TITLE``), and which collected a release of the recording that came out before it.
    The caller requires the file's fingerprint to name the recording (the act's own recording)."""

    if (release.primary_type or "").casefold() != "album" or non_original_release_status(
        release.status
    ):
        return False
    if {kind.casefold() for kind in release.secondary_types} != {"compilation"}:
        return False
    if various_artists_release_credit(release) or not release_belongs_to_recording_artist(
        release, recording.artist_credit
    ):
        return False
    titles = [title for title in (release.title, release.release_group_title or "") if title]
    if any(looks_like_compilation_title(title) for title in titles):
        return False
    if not any(_THEMES_TITLE.search(text) for text in (*titles, release.disambiguation or "")):
        return False
    album_date = release_date_order(release.release_group_first_release_date or release.date)
    return any(
        other.release_group_id != release.release_group_id
        and _is_official_dated(other)
        and release_date_order(other.date or other.release_group_first_release_date) < album_date
        for other in recording.releases
    )


def _is_soundtrack_or_compilation_proposal(proposal: CandidateProposal) -> bool:
    """A proposal of a soundtrack or compilation release (0.7.92, rulings bu and by; the
    hits-compilation guard): a Various Artists album artist, research's VA-original mark, or a
    soundtrack or compilation title."""

    summary = proposal.query_summary or ""
    return bool(
        (proposal.album_artist or "").casefold() == VARIOUS_ARTISTS.casefold()
        or VA_ORIGINAL_MARKER in summary
        or looks_like_soundtrack_title(proposal.album)
        or (proposal.album and looks_like_compilation_title(proposal.album))
    )


def _is_soundtrack_or_various_proposal(proposal: CandidateProposal) -> bool:
    """A soundtrack or a Various Artists release (0.7.92, ruling bu's lead): a Various Artists
    album artist, research's VA-original mark, or a soundtrack title; never the act's own
    collection."""

    summary = proposal.query_summary or ""
    return bool(
        (proposal.album_artist or "").casefold() == VARIOUS_ARTISTS.casefold()
        or VA_ORIGINAL_MARKER in summary
        or looks_like_soundtrack_title(proposal.album)
    )


def _near_match_copy_proposal(
    copy: ApprovedCopy,
    lead: CandidateProposal,
    retrieved_at: datetime,
    evidence: EvidenceItem,
) -> CandidateProposal:
    """0.7.92 (ruling bu): the album of an approved copy the file's fingerprint is close to, as
    written (its album, album artist and date), with research's title and artist; Review only."""

    return replace(
        lead,
        provider="library-copy",
        provider_recording_id=copy.recording_id or lead.provider_recording_id,
        provider_release_id=None,
        album=copy.album,
        release_group_id=copy.release_group_id,
        release_date=copy.date,
        original_release_date=copy.date,
        edition=None,
        source_url=None,
        confidence_score=min(lead.confidence_score, 0.80),
        query_summary=(
            f'The file\'s fingerprint is close to the approved library copy "{copy.path}" of the '
            "act's album version; that copy's album is proposed as written. Human review "
            "remains required."
        ),
        retrieved_at=retrieved_at,
        release_confidence_score=0.30,
        evidence=(evidence,),
        album_artist=copy.album_artist,
        release_track_number=None,
        release_track_total=copy.track_total,
        release_disc_number=None,
        release_disc_total=None,
    )


def _is_acoustic_or_live_take(recording: MusicBrainzRecording) -> bool:
    """0.7.92 (ruling by): an acoustic, unplugged or live take: its title or disambiguation says
    so (``recording_version_kind``), or every official release of it is a Live album or an album
    titled acoustic, unplugged or live ("Unplugged")."""

    from beatneat.application.accuracy_engine import recording_version_kind

    if recording_version_kind(recording) in {"acoustic", "live", "rerecording"}:
        return True
    official = [release for release in recording.releases if _is_official_dated(release)]
    return bool(official) and all(
        "live" in {kind.casefold() for kind in release.secondary_types}
        or names_acoustic_or_live(release.title)
        or names_acoustic_or_live(release.release_group_title)
        for release in official
    )


def _soundtrack_rerecording_pair(
    inventory: InventoryRecord, recordings: _Recordings
) -> (
    tuple[
        list[MusicBrainzRecording],
        list[MusicBrainzRecording],
        tuple[MusicBrainzRelease, MusicBrainzRecording],
        tuple[MusicBrainzRelease, MusicBrainzRecording],
    ]
    | None
):
    """0.7.92 (ruling by): the song's soundtrack originals (recordings of the file's song and act
    whose earliest official release is a Soundtrack and that are no acoustic or live take) and
    its later acoustic or live re-recordings (first released later, on an album or EP of the act's
    own), with the earliest soundtrack and the earliest re-recording album; None without both."""

    takes = [
        recording
        for recording, _cue, _hit, _score in recordings
        if _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        )
    ]
    originals: list[tuple[MusicBrainzRelease, MusicBrainzRecording]] = []
    others: list[tuple[MusicBrainzRelease, MusicBrainzRecording]] = []
    seen: set[str] = set()
    for recording in takes:
        if recording.recording_id in seen:
            continue
        seen.add(recording.recording_id)
        dated = [release for release in recording.releases if _is_official_dated(release)]
        if not dated:
            continue
        first = min(dated, key=_release_order)
        if _is_acoustic_or_live_take(recording):
            others.append((first, recording))
        elif "soundtrack" in {kind.casefold() for kind in first.secondary_types}:
            originals.append((first, recording))
    if not originals or not others:
        return None
    soundtrack = min(originals, key=lambda item: _release_order(item[0]))
    soundtrack_year = _year_prefix(
        soundtrack[0].date or soundtrack[0].release_group_first_release_date
    )
    rerecordings = [
        (release, recording)
        for release, recording in others
        if (release.primary_type or "").casefold() in {"album", "ep"}
        and "soundtrack" not in {kind.casefold() for kind in release.secondary_types}
        and not various_artists_release_credit(release)
        and release_belongs_to_recording_artist(release, recording.artist_credit)
        and soundtrack_year is not None
        and (_year_prefix(release.date or release.release_group_first_release_date) or 0)
        > soundtrack_year
    ]
    if not rerecordings:
        return None
    own_album = min(rerecordings, key=lambda item: _release_order(item[0]))
    return (
        [recording for _release, recording in originals],
        [recording for _release, recording in rerecordings],
        soundtrack,
        own_album,
    )


def _which_take(
    inventory: InventoryRecord,
    originals: Sequence[MusicBrainzRecording],
    rerecordings: Sequence[MusicBrainzRecording],
    leads: frozenset[str],
) -> Literal["original", "rerecording"] | None:
    """0.7.92 (ruling by): which recording the file is: the one the file's fingerprint names
    (an AcoustID match of one and not the other), else the one whose length the file's fits
    (within 3 % or four seconds) while the other's does not; None when neither tells."""

    named_original = any(item.recording_id in leads for item in originals)
    named_rerecording = any(item.recording_id in leads for item in rerecordings)
    if named_original != named_rerecording:
        return "original" if named_original else "rerecording"
    local = _local_duration(inventory)
    if local is None:
        return None

    def fits(takes: Sequence[MusicBrainzRecording]) -> bool:
        return any(
            take.duration_ms
            and abs(local - take.duration_ms / 1000)
            <= max(_TAKE_LENGTH_SECONDS, take.duration_ms / 1000 * _TAKE_LENGTH_SHARE)
            for take in takes
        )

    original_fits = fits(originals)
    rerecording_fits = fits(rerecordings)
    if original_fits != rerecording_fits:
        return "original" if original_fits else "rerecording"
    return None


def _title_decade_end(title: str | None) -> int | None:
    """The last year of the decade a title names ("Pure 80's": 1989), or None."""

    match = _TITLE_DECADE.search(title or "")
    if match is None:
        return None
    century, decade = match.group(1), int(match.group(2))
    start = (
        int(century) * 100 + decade * 10
        if century
        else (1900 if decade >= 5 else 2000) + decade * 10
    )
    return start + 9


def _is_later_hits_compilation(
    lead: CandidateProposal, inventory: InventoryRecord, others: Sequence[CandidateProposal]
) -> bool:
    """0.7.92 (the hits-compilation guard): ``lead`` is a Various Artists hits, budget or reissue
    compilation (no soundtrack; a hits or series title) dated after the song: after the file's tag
    year or chart folder's year, after the decade its title names, or after another proposal of
    the song by the act."""

    album = lead.album
    summary = lead.query_summary or ""
    if not album or looks_like_soundtrack_title(album) or 'release is the soundtrack "' in summary:
        return False
    if (lead.album_artist or "").casefold() != VARIOUS_ARTISTS.casefold() and not (
        VA_ORIGINAL_MARKER in summary and 'release is the compilation "' in summary
    ):
        return False
    if not (
        is_hits_compilation_title(album)
        or looks_like_compilation_title(album, soundtrack_titles=False)
    ):
        return False
    year = _proposal_year(lead)
    if year is None:
        return False
    song_years: list[int] = []
    tag_year = _tag_or_chart_year(inventory)
    if tag_year is not None:
        song_years.append(tag_year)
    decade_end = _title_decade_end(album)
    if decade_end is not None:
        song_years.append(decade_end)
    song_years.extend(
        other_year
        for other in others
        if other.album
        and not _is_soundtrack_or_compilation_proposal(other)
        and _is_same_song_by(other.title, other.artist, song=lead.title, song_artist=lead.artist)
        and (other_year := _proposal_year(other)) is not None
    )
    return any(song_year < year for song_year in song_years)


def _is_cast_recording(release: MusicBrainzRelease, recording: MusicBrainzRecording) -> bool:
    """0.7.91 (ruling bq): the release is a cast recording by its own titles and disambiguation
    (its group's editions among the recording's releases): "studio cast", "original cast",
    "cast recording", "Broadway" (``release_policy.soundtrack_stage_kind``)."""

    group = release.release_group_id or release.release_id
    titles: list[str | None] = []
    for item in (release, *recording.releases):
        if item is release or (item.release_group_id or item.release_id) == group:
            titles.extend((item.title, item.release_group_title, item.disambiguation))
    return soundtrack_stage_kind(titles) == "stage"


def _soundtrack_film_keys(debut: MusicBrainzRelease) -> frozenset[str]:
    """The title keys of the film a soundtrack is named for ("Goldfinger (Original Motion
    Picture Soundtrack)": goldfinger)."""

    keys: set[str] = set()
    for title in (debut.release_group_title, debut.title):
        if not title:
            continue
        keys.add(album_title_key(_FILM_TITLE_SPLIT.split(title, maxsplit=1)[0]))
        keys.add(album_title_key(base_album_title(title)))
    keys.discard("")
    return frozenset(keys)


def _is_title_song(recording: MusicBrainzRecording, debut: MusicBrainzRelease) -> bool:
    """0.7.91 (ruling bo): the song is a pop act's title song of the film: its title names the film
    the soundtrack is named for ("Goldfinger", "Live and Let Die"), or the soundtrack is a James
    Bond film's, whose theme songs are its title songs ("Nobody Does It Better" on "The Spy Who
    Loved Me"); and the performer released the recording under its own name too (Shirley
    Bassey's single). A film musical's songs, sung only on the soundtrack (Kuch Kuch Hota Hai's
    playback singers), stay ruling l's."""

    films = _soundtrack_film_keys(debut)
    song = album_title_key(_without_variant(recording.title))
    named = bool(films & _BOND_FILM_KEYS) or bool(
        song
        and any(
            song == film or (min(len(song), len(film)) >= 6 and (song in film or film in song))
            for film in films
        )
    )
    if not named:
        return False
    group = debut.release_group_id or debut.release_id
    return any(
        (release.release_group_id or release.release_id) != group
        and (release.status or "official").casefold() == "official"
        and release_belongs_to_recording_artist(release, recording.artist_credit)
        for release in recording.releases
    )


def _original_edition(releases: Sequence[MusicBrainzRelease]) -> MusicBrainzRelease | None:
    """The earliest dated official release of one release group (0.7.77)."""

    dated = [
        release
        for release in releases
        if (release.status or "official").casefold() == "official"
        and _date_parts(release.date) is not None
    ]
    if not dated:
        return None
    return min(
        dated,
        key=lambda release: (
            _padded_date_parts(_date_parts(release.date) or (9999,)),
            release.release_id,
        ),
    )


def _performer_count(recording: MusicBrainzRecording) -> int:
    """How many MusicBrainz artists the recording's own credit names (0.7.77); 1 when unknown."""

    return max(1, len(recording.artist_identities))


def _soundtrack_stage(
    releases: Sequence[MusicBrainzRelease], inventory: InventoryRecord | None
) -> Literal["stage", "film", "unknown"]:
    """A soundtrack group's kind by its own titles and the file's album and folder (0.7.77)."""

    titles: list[str | None] = []
    for release in releases:
        titles.extend((release.title, release.release_group_title, release.disambiguation))
    source: tuple[str | None, ...] = ()
    if inventory is not None:
        source = (inventory.album, Path(str(inventory.path)).parent.name)
    return soundtrack_stage_kind(titles, source_titles=source)


def _compilation_artist_owner(
    recording: MusicBrainzRecording, debut: MusicBrainzRelease
) -> str | None:
    """The one artist a label compilation is credited to, when it is the song's primary artist
    (0.7.77, ruling m), or None.

    The compilation group's official releases name Various Artists and one artist, or that
    artist alone (Eminem Presents: The Re-Up: "Various Artists" on some releases, "Eminem" on the
    others); the artist must be the recording's own primary artist (its first credited artist:
    Eminem of "Eminem & 50 Cent"). The other acts' songs on it keep Various Artists.
    """

    group_id = debut.release_group_id or debut.release_id
    credits = {
        credit
        for release in recording.releases
        if (release.release_group_id or release.release_id) == group_id
        and (release.status or "official").casefold() == "official"
        and (credit := " ".join((release.artist_credit or "").split()))
        and _normalize(credit) != "various artists"
    }
    if len(credits) != 1:
        return None
    (credit,) = credits
    owner = next(
        (
            release
            for release in recording.releases
            if " ".join((release.artist_credit or "").split()) == credit
        ),
        debut,
    )
    if credit_name_count(replace(owner, artist_credit=credit)) != 1:
        return None
    primary = (
        recording.artist_identities[0].credited_name
        if recording.artist_identities
        else _primary_artist(recording.artist_credit)
    )
    if not primary or _artist_similarity(primary, credit) < 0.90:
        return None
    return credit


def _b_side_single_proposal(
    inventory: InventoryRecord,
    recording: MusicBrainzRecording,
    single: MusicBrainzRelease,
    debut: MusicBrainzRelease,
    preliminary: float,
    *,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
) -> tuple[float, int, CandidateProposal]:
    """The act's single or EP titled for another song, which carried the song before a
    soundtrack or compilation and is taken as its album (ruling d, Weezer "Susanne" on
    "Buddy Holly"). Review-only (B_SIDE_SINGLE_MARKER)."""

    album = original_album_display_title(single)
    first = single.release_group_first_release_date or single.date
    debut_album = original_album_display_title(debut)
    debut_first = debut.release_group_first_release_date or debut.date
    kind = "EP" if (single.primary_type or "").casefold() == "ep" else "single"
    debut_kind = (
        "soundtrack"
        if "soundtrack" in {item.casefold() for item in debut.secondary_types}
        else "compilation"
    )
    summary = (
        "Deep Research found no artist album carrying this recording; the act first released it "
        f'on its {kind} "{album}" ({first or "undated"}), titled for another song, before the '
        f'{debut_kind} "{debut_album}" ({debut_first or "undated"}), so that {kind} is taken as '
        f"the album ({ORIGINAL_ALBUM_VERIFICATION_MARKER}); {ORIGINAL_SINGLE_MARKER}; "
        f"{B_SIDE_SINGLE_MARKER}. Human review remains required."
    )
    proposal = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording.recording_id,
        provider_release_id=single.release_id,
        title=recording.title,
        artist=_current_article_form(
            inventory.artist,
            artist_credit_for_policy(
                recording.artist_credit, featured_artist_policy, featured_artist_join_style
            ),
        ),
        album=album,
        release_group_id=single.release_group_id,
        release_date=single.date,
        original_release_date=first,
        edition=_edition_label(single),
        source_url=f"https://musicbrainz.org/release/{single.release_id}",
        confidence_score=min(0.95, preliminary * 0.95),
        rank=1,
        query_summary=summary,
        retrieved_at=recording.retrieved_at,
        recording_confidence_score=preliminary,
        release_confidence_score=SINGLE_ONLY_RELEASE_CONFIDENCE,
        evidence=(
            EvidenceItem(
                source="MusicBrainz",
                kind="release_chronology",
                supports=True,
                weight=0.5,
                summary=(
                    f'The act\'s {kind} "{album}" ({first or "undated"}) carries the recording '
                    f'before the {debut_kind} "{debut_album}" ({debut_first or "undated"}); no '
                    "artist album carries it."
                ),
                source_url=f"https://musicbrainz.org/release/{single.release_id}",
                retrieved_at=recording.retrieved_at,
            ),
        ),
    )
    return preliminary, 2, proposal


def _single_soundtrack_order(
    inventory: InventoryRecord,
    singles: Sequence[MusicBrainzRelease],
    recording: MusicBrainzRecording,
    recordings: _Recordings,
    single_year: int | None,
    *,
    much_later_years: int = MUCH_LATER_ALBUM_YEARS,
    concept_albums: bool = False,
) -> Literal["single_first", "soundtrack_first", "same_day", "unordered", "unordered_year"] | None:
    """Whether the act's single titled for the song or a soundtrack carrying it came first
    (0.7.73, ruling d); None without such a soundtrack.

    0.7.90 (ruling al): "unordered" is a tie of the month (one or both dated to the month);
    "unordered_year" a tie of the year alone, which no rule can settle.

    The soundtracks are the ones ``_has_soundtrack_album`` counts as the song's album (official,
    from the song's era) on any opened recording of the same song by the act. The dates are
    MusicBrainz's own, compared at the precision both share, the day included: Taylor Swift's
    single "Crazier" (2009-03-17) came before "Hannah Montana: The Movie" (2009-03-24).
    """

    single_dates = [
        parts
        for release in singles
        if (parts := _precise_date_parts(release.release_group_first_release_date, release.date))
        is not None
    ]
    if not single_dates:
        return None
    single = min(single_dates, key=_padded_date_parts)
    title = _without_variant(recording.title)
    soundtrack_dates: list[tuple[int, ...]] = []
    for other, _cue, _hit, _score in [(recording, None, None, 0.0), *recordings]:
        if not (
            _titles_name_same_song(_without_variant(other.title), title)
            and _artist_similarity(other.artist_credit, recording.artist_credit) >= 0.90
        ):
            continue
        for release in other.releases:
            if release.artist_soundtrack is not None or not (
                _is_soundtrack_album_release(release)
                # 0.7.90 (ruling am): a concept album credited to its writers, like a soundtrack.
                or (concept_albums and is_concept_album(release, recording.artist_credit))
            ):
                continue
            parts = _precise_date_parts(release.release_group_first_release_date, release.date)
            if parts is None or (
                single_year is not None and parts[0] > single_year + much_later_years
            ):
                continue
            soundtrack_dates.append(parts)
    if not soundtrack_dates:
        return None
    soundtrack = min(soundtrack_dates, key=_padded_date_parts)
    shared = min(len(single), len(soundtrack))
    if single[:shared] < soundtrack[:shared]:
        return "single_first"
    if soundtrack[:shared] < single[:shared]:
        return "soundtrack_first"
    # 0.7.84 (ruling q): two full dates of one day are the same day; a tie at a coarser precision
    # (a month, a year) cannot order them.
    if len(single) == 3 and len(soundtrack) == 3:
        return "same_day"
    return "unordered" if shared >= 2 else "unordered_year"


def _month_tied_composer_soundtrack(
    singles: Sequence[MusicBrainzRelease],
    recording: MusicBrainzRecording,
    recordings: _Recordings,
    single_year: int | None,
    *,
    much_later_years: int = MUCH_LATER_ALBUM_YEARS,
) -> bool:
    """0.7.96 (ruling dg): every soundtrack the act's single ties with at the month (the dates
    ``_single_soundtrack_order`` compares) is credited to one other name than the performer: its
    composer (Giorgio Moroder's American Gigolo for Blondie's "Call Me")."""

    single_dates = [
        parts
        for release in singles
        if (parts := _precise_date_parts(release.release_group_first_release_date, release.date))
        is not None
    ]
    if not single_dates:
        return False
    single = min(single_dates, key=_padded_date_parts)
    title = _without_variant(recording.title)
    tied: list[MusicBrainzRelease] = []
    for other, _cue, _hit, _score in [(recording, None, None, 0.0), *recordings]:
        if not (
            _titles_name_same_song(_without_variant(other.title), title)
            and _artist_similarity(other.artist_credit, recording.artist_credit) >= 0.90
        ):
            continue
        for release in other.releases:
            if release.artist_soundtrack is not None or not _is_soundtrack_album_release(release):
                continue
            parts = _precise_date_parts(release.release_group_first_release_date, release.date)
            if parts is None or (
                single_year is not None and parts[0] > single_year + much_later_years
            ):
                continue
            shared = min(len(single), len(parts))
            if shared >= 2 and parts[:2] == single[:2]:
                tied.append(release)
    return bool(tied) and all(
        release.artist_credit
        and not various_artists_release_credit(release)
        and credit_name_count(release) == 1
        and _artist_similarity(release.artist_credit, recording.artist_credit) < 0.90
        for release in tied
    )


# 0.7.91 (ruling bp): an edit is this much shorter than the full version (seconds, and a share of
# its length).
_EDIT_MINIMUM_SECONDS = 10.0
_EDIT_MINIMUM_SHARE = 0.05


def _is_shorter_edit(local_seconds: float | None, duration_ms: int | None) -> bool:
    """A recording at least ``_EDIT_MINIMUM_SECONDS`` and ``_EDIT_MINIMUM_SHARE`` shorter than the
    file: an edit of the file's full version (0.7.91, rulings bp and br)."""

    if local_seconds is None or not duration_ms or local_seconds <= 0:
        return False
    shorter = local_seconds - duration_ms / 1000
    return shorter >= max(_EDIT_MINIMUM_SECONDS, _EDIT_MINIMUM_SHARE * local_seconds)


def _soundtracks_carry_only_edits(
    inventory: InventoryRecord,
    recording: MusicBrainzRecording,
    recordings: _Recordings,
    single_year: int | None,
    *,
    much_later_years: int = MUCH_LATER_ALBUM_YEARS,
    concept_albums: bool = False,
) -> bool:
    """0.7.91 (ruling bp): every recording of the song by the act that a soundtrack carries
    (``_single_soundtrack_order``'s soundtracks) is an edit, shorter than the file's full
    version; at least one does."""

    local = _local_duration(inventory)
    if local is None:
        return False
    title = _without_variant(recording.title)
    found = False
    for other, _cue, _hit, _score in [(recording, None, None, 0.0), *recordings]:
        if not (
            _titles_name_same_song(_without_variant(other.title), title)
            and _artist_similarity(other.artist_credit, recording.artist_credit) >= 0.90
        ):
            continue
        carries = False
        for release in other.releases:
            if release.artist_soundtrack is not None or not (
                _is_soundtrack_album_release(release)
                or (concept_albums and is_concept_album(release, recording.artist_credit))
            ):
                continue
            parts = _precise_date_parts(release.release_group_first_release_date, release.date)
            if parts is None or (
                single_year is not None and parts[0] > single_year + much_later_years
            ):
                continue
            carries = True
            break
        if not carries:
            continue
        found = True
        if not _is_shorter_edit(local, other.duration_ms):
            return False
    return found


def _duet_partner_release_ids(recordings: _Recordings, policy: AlbumChoicePolicy) -> frozenset[str]:
    """Album releases of a duet's other singer, when the credited primary artist's album carries
    the song too (0.7.73, ruling b, ``album_choice_duet_album=primary_artist``).

    A recording MusicBrainz credits to two or more artists (Peabo Bryson & Regina Belle) is a
    duet; its first credited artist is the primary. An album credited to the others only
    (Regina Belle's "Passion", 1993) is the partner's; one credited to the primary (Peabo
    Bryson's "Through the Fire", 1994) or to the duet is the primary's. Without a primary album
    nothing changes. A credit without its names (an old cache) is never judged.
    """

    if policy.duet_album != "primary_artist":
        return frozenset()
    primary: str | None = None
    partners: set[str] = set()
    primary_album = False
    for recording, _cue, _hit, _score in recordings:
        if len(recording.artist_identities) < 2:
            continue
        lead = recording.artist_identities[0].credited_name
        if primary is None:
            primary = lead
        elif _artist_similarity(lead, primary) < 0.90:
            continue
        for release in recording.releases:
            if (
                not release.artist_credit
                or (release.primary_type or "").casefold() != "album"
                or original_album_rank_bonus(release, recording_artist=recording.artist_credit)
                < 0.10
            ):
                continue
            if release_belongs_to_recording_artist(release, primary):
                primary_album = True
            else:
                partners.add(release.release_id)
    return frozenset(partners) if primary_album else frozenset()


@dataclass(frozen=True, slots=True)
class _SameDayDuet:
    """A duet released the same day on both singers' albums (0.7.90, ruling ao)."""

    # The artist the duet's single credits first, and the single's own credit.
    lead: str
    credit: str
    # The album releases of that artist, and of the other singer(s) of the same day.
    lead_albums: frozenset[str]
    other_albums: frozenset[str]


_SAME_DAY_DUET_OTHER_TYPES = frozenset({"live", "soundtrack", "dj-mix", "interview", "spokenword"})


def _same_day_duet(recordings: _Recordings, policy: AlbumChoicePolicy) -> _SameDayDuet | None:
    """The same-day duet of the opened recordings, or None (0.7.90, ruling ao,
    ``album_choice_same_day_duet_albums`` other than ``recording_credit``).

    A recording MusicBrainz credits to two or more artists is a duet; its recordings naming the
    same artists in any order count together. Each singer's albums are the official albums
    credited to that singer alone (a hits collection a new song debuted on counts, a live album
    or a soundtrack does not). When the earliest albums of two singers carry the same full date
    and nothing of a singer came out earlier, the duet's earliest dated single credited to two
    or more names decides: the artist it credits first is the primary ("When You Believe":
    the single credits Mariah Carey first, so "#1's", not Whitney Houston's "My Love Is Your
    Love", both 1998-11-17). Without such a single nothing changes.
    """

    if policy.duet_album != "primary_artist" or policy.same_day_duet_albums == "recording_credit":
        return None
    duets = [
        recording
        for recording, _cue, _hit, _score in recordings
        if len(recording.artist_identities) >= 2
    ]
    if not duets:
        return None
    names = tuple(identity.credited_name for identity in duets[0].artist_identities)
    keys = {_normalize(name) for name in names}
    albums: dict[int, list[MusicBrainzRelease]] = {}
    singles: list[MusicBrainzRelease] = []
    for recording in duets:
        if {_normalize(identity.credited_name) for identity in recording.artist_identities} != keys:
            continue
        for release in recording.releases:
            if non_original_release_status(release.status):
                continue
            kind = (release.primary_type or "").casefold()
            if kind == "single" and len(release.artist_credit_names or ()) >= 2:
                singles.append(release)
                continue
            if (
                kind != "album"
                or not release.artist_credit
                or {item.casefold() for item in release.secondary_types}
                & _SAME_DAY_DUET_OTHER_TYPES
            ):
                continue
            side = next(
                (
                    index
                    for index, name in enumerate(names)
                    if _artist_similarity(release.artist_credit, name) >= 0.90
                ),
                None,
            )
            if side is not None:
                albums.setdefault(side, []).append(release)
    if len(albums) < 2 or not singles:
        return None
    earliest = {
        side: min(items, key=lambda item: (release_date_order(item.date), item.release_id))
        for side, items in albums.items()
    }
    dates = {side: _date_parts(release.date) for side, release in earliest.items()}
    full = [date for date in dates.values() if date is not None and len(date) == 3]
    if len(full) < 2:
        return None
    first = min(full)
    same_day = [side for side, date in dates.items() if date == first]
    if len(same_day) < 2:
        return None
    single = min(singles, key=lambda item: (release_date_order(item.date), item.release_id))
    credited = (single.artist_credit_names or ())[0]
    lead = next(
        (side for side in same_day if _artist_similarity(credited, names[side]) >= 0.90), None
    )
    if lead is None:
        return None
    return _SameDayDuet(
        lead=names[lead],
        credit=" ".join((single.artist_credit or "").split()),
        lead_albums=frozenset(release.release_id for release in albums[lead]),
        other_albums=frozenset(
            release.release_id for side in same_day if side != lead for release in albums[side]
        ),
    )


def _with_same_day_duet_credit(
    proposal: CandidateProposal, duet: _SameDayDuet
) -> CandidateProposal:
    """A proposal of the same-day duet's lead album credited in the order of the duet's single
    ("Mariah Carey & Whitney Houston"), when its credit names the same artists in another order
    (0.7.90, ruling ao)."""

    if (
        SAME_DAY_DUET_SINGLE_CREDIT_MARKER not in proposal.query_summary
        or not duet.credit
        or not reordered_credit(duet.credit, proposal.artist)
    ):
        return proposal
    return replace(proposal, artist=duet.credit)


# 0.7.84 (ruling s): the bands of a singer searched for the band's recording of the song.
_MAXIMUM_BAND_SEARCHES = 2
# 0.7.90 (ruling ap): the acts whose bands one track's research asks (one cached lookup each).
_MAXIMUM_SOLOIST_LOOKUPS = 2
# 0.7.90 (ruling ah): soundtracks credited to Various Artists whose tracks' credits one track's
# research reads (one cached release lookup each).
_MAXIMUM_LEAD_ACT_LOOKUPS = 2


@dataclass(frozen=True, slots=True)
class _SingerBands:
    """The file's singer and the bands MusicBrainz names him a member of (0.7.84, ruling s)."""

    singer: str
    singer_id: str | None
    bands: tuple[BandMembership, ...]


def _single_act_release_of_another(release: MusicBrainzRelease, singer: str) -> bool:
    """An official album, single or EP credited to one act that is not the singer and not
    Various Artists (0.7.84, ruling s): the release a band of the singer may have issued."""

    credit = " ".join((release.artist_credit or "").split())
    names = release.artist_credit_names
    return bool(
        credit
        and (release.status or "official").casefold() == "official"
        and (release.primary_type or "").casefold() in {"album", "single", "ep"}
        and "compilation" not in {kind.casefold() for kind in release.secondary_types}
        and _normalize(credit) not in _GENERIC_ARTISTS
        and (names is None or len(names) == 1)
        and _artist_similarity(credit, singer) < 0.85
    )


def _band_named(credit: str | None, bands: Sequence[BandMembership]) -> str | None:
    """The band a release or recording credit names (0.7.84, ruling s), or None."""

    if not credit:
        return None
    return next(
        (band.name for band in bands if _artist_similarity(credit, band.name) >= 0.90), None
    )


def _with_band_releases(
    recordings: _Recordings,
    singer_bands: _SingerBands | None,
    policy: AlbumChoicePolicy,
) -> tuple[
    list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]], dict[str, str]
]:
    """The recordings with the singer's band's releases credited to the singer, and those
    releases' IDs with the band's name (0.7.84, ruling s).

    A recording credited to the singer keeps its credit; its albums, singles and EPs credited to
    one of his bands count as his own for the ranking (Corey Taylor's "Bother" on Stone Sour's
    album). A recording credited to the band (opened by ``_add_band_recording_leads``: Them's
    "Baby, Please Don't Go") is credited to the singer for the ranking, its band releases too.
    ``album_choice_band_credit=off`` and an unknown membership change nothing.
    """

    if policy.band_credit == "off" or singer_bands is None or not singer_bands.bands:
        return list(recordings), {}
    singer = singer_bands.singer
    result: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]] = []
    band_releases: dict[str, str] = {}
    for recording, cue, hit, score in recordings:
        by_band = _band_named(recording.artist_credit, singer_bands.bands)
        by_singer = bool(
            len(recording.artist_identities) <= 1
            and _artist_similarity(_primary_artist(recording.artist_credit), singer) >= 0.90
        )
        if by_band is None and not by_singer:
            result.append((recording, cue, hit, score))
            continue
        releases: list[MusicBrainzRelease] = []
        for release in recording.releases:
            band = _band_named(release.artist_credit, singer_bands.bands)
            if band is not None and (release.primary_type or "").casefold() in {
                "album",
                "single",
                "ep",
            }:
                band_releases[release.release_id] = band
                releases.append(
                    replace(release, artist_credit=singer, artist_credit_names=(singer,))
                )
            else:
                releases.append(release)
        if by_band is not None:
            recording = replace(
                recording,
                artist_credit=singer,
                artist_identities=(MusicBrainzArtistIdentity(singer_bands.singer_id, singer),),
                releases=tuple(releases),
            )
        else:
            recording = replace(recording, releases=tuple(releases))
        result.append((recording, cue, hit, score))
    return result, band_releases


# 0.7.90 (ruling ae): an edition title that names another version of the album.
_OTHER_VERSION_ALBUM_TITLE = re.compile(
    r"\b(?:clean|explicit|edited|acoustic|live|remix(?:es|ed)?|instrumentals?|karaoke|demos?|"
    r"mono|stereo|unplugged)\b",
    re.IGNORECASE,
)


def _album_title_by_rulings(
    inventory: InventoryRecord,
    release: MusicBrainzRelease,
    releases: Sequence[MusicBrainzRelease],
    album: str,
    policy: AlbumChoicePolicy,
    *,
    twins: Sequence[ApprovedCopy] = (),
    recording_id: str | None = None,
) -> tuple[str, str]:
    """The proposal's album title under rulings ae, ad and aw (0.7.90), and its marker.

    The editions are the recording's official releases of the proposal's release group, each
    title without a recognised edition suffix ("(Deluxe Edition)").

    * Ruling ae (``album_choice_retitled_reissue``): ``best_known_title`` (default) takes the
      title most of the editions are issued under when it differs from MusicBrainz's group
      title (a tie keeps the group title), BEST_KNOWN_TITLE_MARKER; ``original_title`` the
      earliest dated edition's title, ORIGINAL_TITLE_MARKER; ``group_title`` the group title as
      before 0.7.90.
    * Ruling ad (``album_choice_regional_title=keep_written``, default): a file whose album tag
      is another edition's title of the same album (another region's title) keeps it,
      REGIONAL_TITLE_KEPT_MARKER; ``rewrite_original`` writes the title above.
    * Ruling aw (``album_choice_regional_twin_title``): a library twin of the song
      by the same act (``twins``: an approved copy written under another album title) whose
      title is another edition's title of this album, or whose written proposal is of this
      release group, gives its title ("Breakin'" for a file titled "Breakdance"), marked
      REGIONAL_TWIN_TITLE_MARKER, ahead of ruling ad: under ``confirmed_only`` (default) only
      when other evidence confirms the same song (the twin's written recording is this one, or
      the two fingerprints match); under ``twin_title`` on the names alone (the title must then
      be an edition's of this album); never under ``never``.
    """

    group = release.release_group_id
    editions = [
        item
        for item in releases
        if group
        and item.release_group_id == group
        and not non_original_release_status(item.status)
        and item.title
        # A numbered reissue series' volume title ("Blues Masters, Volume 10") or another
        # version's title ("As Clean as They Wanna Be", "First Album (Acoustic)") is no title
        # of the album itself.
        and not _is_reissue_series_edition(item)
        and not _OTHER_VERSION_ALBUM_TITLE.search(item.title)
    ]
    titles = [_album_display_title_without_edition(item.title) for item in editions]
    chosen, marker = album, ""
    if policy.retitled_reissue == "best_known_title" and titles:
        counts: dict[str, tuple[int, str]] = {}
        for title in titles:
            key = album_title_key(title)
            count, spelling = counts.get(key, (0, title))
            counts[key] = (count + 1, spelling)
        ranked = sorted(counts.values(), key=lambda item: -item[0])
        top = ranked[0]
        group_count = counts.get(album_title_key(album), (0, album))[0]
        # Issued under another title by at least two editions and by more editions than the
        # group's own title (one edition is no evidence of how an album is known).
        if (
            album_title_key(top[1]) != album_title_key(album)
            and top[0] >= 2
            and top[0] > group_count
            and (len(ranked) == 1 or ranked[1][0] < top[0])
        ):
            chosen, marker = top[1], BEST_KNOWN_TITLE_MARKER
    elif policy.retitled_reissue == "original_title" and editions:
        dated = [item for item in editions if _date_parts(item.date) is not None]
        if dated:
            first = min(
                dated,
                key=lambda item: (
                    _padded_date_parts(_date_parts(item.date) or (9999,)),
                    item.release_id,
                ),
            )
            title = _album_display_title_without_edition(first.title)
            if album_title_key(title) != album_title_key(album):
                chosen, marker = title, ORIGINAL_TITLE_MARKER
    current = " ".join((inventory.album or "").split())
    title_keys = {album_title_key(title) for title in titles}
    for twin in twins if policy.regional_twin_title != "never" else ():
        if not twin.album:
            continue
        twin_title = _album_display_title_without_edition(twin.album)
        edition_title = album_title_key(twin_title) in title_keys
        same_group = bool(group) and twin.release_group_id == group
        confirmed = bool(
            twin.fingerprint_matches or (recording_id and twin.recording_id == recording_id)
        )
        if policy.regional_twin_title == "confirmed_only":
            adopt = confirmed and (edition_title or same_group)
        else:
            adopt = edition_title
        if adopt and album_title_key(twin_title) != album_title_key(current):
            return twin_title, REGIONAL_TWIN_TITLE_MARKER
    if (
        policy.regional_title == "keep_written"
        and current
        and album_title_key(current) != album_title_key(chosen)
    ):
        # Another region's title: the editions under the file's title come from countries none
        # of the editions under the chosen title come from (a UK title against the US one).
        written = {
            (item.country or "").casefold()
            for item, title in zip(editions, titles, strict=True)
            if album_title_key(title) == album_title_key(current)
        }
        others = {
            (item.country or "").casefold()
            for item, title in zip(editions, titles, strict=True)
            if album_title_key(title) == album_title_key(chosen)
        }
        if written and others and "" not in written and "" not in others and not written & others:
            return current, REGIONAL_TITLE_KEPT_MARKER
    return chosen, marker


def _name_tag_artist_conflict(inventory: InventoryRecord) -> tuple[str, str] | None:
    """(the file name's act, the tags' act) when an explicit "Artist - Title" file name names
    another act than the artist tag for the same song (0.7.90, ruling ab), else None."""

    identity = explicit_filename_identity(inventory.path)
    tag_artist = " ".join((inventory.artist or "").split())
    if identity is None or not tag_artist or _normalize(tag_artist) in _GENERIC_ARTISTS:
        return None
    if not inventory.title or not names_song(identity[1], inventory.title):
        return None
    state = assess_filename_proposal(inventory.path, title=inventory.title, artist=tag_artist).state
    if state != "artist_conflict":
        return None
    return identity[0], tag_artist


def name_tag_length_verdict(
    local_seconds: float, file_act: float | None, tag_act: float | None
) -> str:
    """Which act's nearest recording length agrees with the file (0.7.90, ruling ab): the one
    within ``max(4 s, 3 %)`` of the file while the other's is more than three times that far (or
    unknown); "undecided" otherwise."""

    tolerance = max(4.0, local_seconds * 0.03)

    def decides(own: float | None, other: float | None) -> bool:
        return own is not None and own <= tolerance and (other is None or other > 3 * tolerance)

    if decides(tag_act, file_act):
        return "tags"
    if decides(file_act, tag_act):
        return "file_name"
    return "undecided"


def _with_name_tag_choice(
    candidates: Sequence[tuple[float, int, CandidateProposal]],
    name_tag: tuple[str, str, str],
    *,
    library: bool = False,
) -> list[tuple[float, int, CandidateProposal]]:
    """The proposals after ruling ab's choice: the chosen act's marked with the length evidence
    (``library``: an approved library copy's matching fingerprint, ruling av) (and the other
    act's dropped when the tags won); every proposal marked for Review when nothing decided or
    under ``review``."""

    choice, file_artist, tag_artist = name_tag
    chosen = {"tags": tag_artist, "file_name": file_artist}.get(choice)
    other = {"tags": file_artist, "file_name": tag_artist}.get(choice)
    result: list[tuple[float, int, CandidateProposal]] = []
    for score, rank, proposal in candidates:
        act = _primary_artist(proposal.artist)
        if chosen is None:
            marker = NAME_TAG_ARTIST_REVIEW_MARKER
        elif _artist_similarity(act, _primary_artist(chosen)) >= 0.85:
            marker = (
                LIBRARY_FINGERPRINT_IDENTITY_MARKER if library else NAME_TAG_LENGTH_EVIDENCE_MARKER
            )
        elif (
            choice == "tags"
            and other is not None
            and _artist_similarity(act, _primary_artist(other)) >= 0.85
        ):
            continue
        else:
            marker = ""
        summary = _with_marker(proposal.query_summary, marker) if marker else proposal.query_summary
        result.append((score, rank, replace(proposal, query_summary=summary)))
    return result


def _with_soloist_choice(
    candidates: Sequence[tuple[float, int, CandidateProposal]],
    soloist: tuple[str, str],
) -> list[tuple[float, int, CandidateProposal]]:
    """The proposals after ruling ap (0.7.90): the soloist's, credited to him and marked
    SOLOIST_CREDIT_MARKER, ahead of the band's, which rank below the soloist's best."""

    name, band = soloist
    marked: list[tuple[float, int, CandidateProposal]] = []
    for score, rank, proposal in candidates:
        if _artist_similarity(_primary_artist(proposal.artist), _primary_artist(name)) >= 0.85:
            proposal = replace(
                proposal, query_summary=_with_marker(proposal.query_summary, SOLOIST_CREDIT_MARKER)
            )
        marked.append((score, rank, proposal))
    best = next((item for item in marked if SOLOIST_CREDIT_MARKER in item[2].query_summary), None)
    if best is None:
        return marked
    soloists = [item for item in marked if SOLOIST_CREDIT_MARKER in item[2].query_summary]
    others = [
        (
            score,
            rank,
            _demoted_below(proposal, best[2], _EARLIER_ALBUM_RANK_PENALTY)
            if _artist_similarity(_primary_artist(proposal.artist), _primary_artist(band)) >= 0.90
            else proposal,
        )
        for score, rank, proposal in marked
        if SOLOIST_CREDIT_MARKER not in proposal.query_summary
    ]
    return [*soloists, *others]


def _with_tag_credit_order(
    inventory: InventoryRecord, proposal: CandidateProposal
) -> CandidateProposal:
    """A multi-artist credit in the order the file's tags give (0.7.90, ruling ac,
    ``album_choice_duet_credit_order=tag_order``): the same artists in another order take the
    tags' order ("Elton John & George Michael" for "George Michael & Elton John")."""

    tagged = " ".join((inventory.artist or "").split())
    if not tagged or not reordered_credit(tagged, proposal.artist):
        return proposal
    return replace(
        proposal,
        artist=tagged,
        album_artist=(
            tagged
            if proposal.album_artist and reordered_credit(tagged, proposal.album_artist)
            else proposal.album_artist
        ),
        query_summary=_with_marker(proposal.query_summary, TAG_CREDIT_ORDER_MARKER),
    )


def _with_charity_ensemble_artist(
    proposal: CandidateProposal, policy: AlbumChoicePolicy
) -> CandidateProposal:
    """A charity ensemble's recording with album artist Various Artists (0.7.90, ruling ag):
    "We Are the World" by USA for Africa, "Do They Know It's Christmas?" by Band Aid. The
    ensembles are ``domain/curation_rules.CHARITY_ENSEMBLES`` and
    ``album_choice_charity_ensemble_names``."""

    if CHARITY_ENSEMBLE_MARKER in proposal.query_summary or not is_charity_ensemble(
        proposal.artist, name_list(policy.charity_ensemble_names, label="charity ensemble name")
    ):
        return proposal
    return replace(
        proposal,
        album_artist=VARIOUS_ARTISTS,
        query_summary=_with_marker(proposal.query_summary, CHARITY_ENSEMBLE_MARKER),
    )


def _with_band_credit(
    proposal: CandidateProposal, band_releases: Mapping[str, str], policy: AlbumChoicePolicy
) -> CandidateProposal:
    """A proposal of the singer's band's release, credited per ruling s (0.7.84): the band as
    artist and album artist (``band``), or the singer as artist with the band as album artist
    (``singer_name``), marked BAND_RELEASE_MARKER (Review confirms the credit)."""

    band = band_releases.get(proposal.provider_release_id or "")
    if band is None or BAND_RELEASE_MARKER in proposal.query_summary:
        return proposal
    return replace(
        proposal,
        artist=band if policy.band_credit == "band" else proposal.artist,
        album_artist=band,
        query_summary=_with_marker(proposal.query_summary, BAND_RELEASE_MARKER),
    )


def _duet_second_artist_release_ids(
    recordings: _Recordings, policy: AlbumChoicePolicy
) -> dict[str, int]:
    """Album releases of a duet's other singer when the credited primary artist has no album
    carrying the song (0.7.84, ruling u, beside ruling b's ``album_choice_duet_album=
    primary_artist``): George Michael & Elton John "Don't Let the Sun Go Down on Me" on Elton
    John's "Duets". The duet and its first credited artist are judged as in
    ``_duet_partner_release_ids``; a credit without its names is never judged.

    0.7.90 (ruling ai): each release with the position of the credited artist it belongs to (1 the
    second artist, 2 the third ...); an album of an act the credit does not name is left out.
    Under ``album_choice_duet_credited_artist_album=any_credited_artist`` every later credited
    artist counts ("Shake Ya Tailfeather", Nelly, P. Diddy & Murphy Lee: Murphy Lee's "Murphy's
    Law"); under ``second_artist_only`` only the second, as ruling u."""

    if policy.duet_album != "primary_artist":
        return {}
    primary: str | None = None
    partners: dict[str, int] = {}
    for recording, _cue, _hit, _score in recordings:
        if len(recording.artist_identities) < 2:
            continue
        lead = recording.artist_identities[0].credited_name
        if primary is None:
            primary = lead
        elif _artist_similarity(lead, primary) < 0.90:
            continue
        others = [identity.credited_name for identity in recording.artist_identities[1:]]
        for release in recording.releases:
            if (
                not release.artist_credit
                or (release.primary_type or "").casefold() != "album"
                or original_album_rank_bonus(release, recording_artist=recording.artist_credit)
                < 0.10
            ):
                continue
            if release_belongs_to_recording_artist(release, primary):
                return {}
            position = next(
                (
                    index
                    for index, name in enumerate(others, start=1)
                    if name
                    and (
                        _artist_similarity(release.artist_credit, name) >= 0.90
                        or release_belongs_to_recording_artist(release, name)
                    )
                ),
                None,
            )
            if position is None:
                continue
            if policy.duet_credited_artist_album == "second_artist_only" and position != 1:
                continue
            partners[release.release_id] = min(position, partners.get(release.release_id, position))
    return partners


def _has_song_single(recording: MusicBrainzRecording) -> bool:
    """The recording is on its act's single titled for the song (0.7.84, ruling u)."""

    return any(
        is_original_single_context(release, recording_artist=recording.artist_credit)
        and _single_names_song(release, recording.title)
        for release in recording.releases
    )


def _with_duet_primary_policy(
    inventory: InventoryRecord,
    candidates: Sequence[tuple[float, int, CandidateProposal]],
) -> list[tuple[float, int, CandidateProposal]]:
    """A duet partner's album (DUET_PARTNER_ALBUM_MARKER) moves just below the primary artist's
    best album proposal and loses 0.35 overall confidence (0.7.73, ruling b)."""

    items = list(candidates)
    partners = [
        index
        for index, (_score, _rank, proposal) in enumerate(items)
        if DUET_PARTNER_ALBUM_MARKER in proposal.query_summary
    ]
    if not partners:
        return items
    primary = next(
        (
            index
            for index, (_score, _rank, proposal) in enumerate(items)
            if index not in partners
            and proposal.album
            and proposal.provider == "musicbrainz-deep-research"
            and not any(
                marker in proposal.query_summary.casefold() for marker in _NOT_ACT_ALBUM_MARKERS
            )
        ),
        None,
    )
    if primary is None:
        return items
    target = items[primary][2]
    # Compare with the primary album as the Review queue will show it (after its own penalty).
    shown = replace(
        target,
        confidence_score=max(
            0.0, target.confidence_score - _postdates_source_rank_penalty(inventory, target)
        ),
    )
    demoted = {
        index: (
            items[index][0],
            items[index][1],
            _demoted_below(items[index][2], shown, _EARLIER_ALBUM_RANK_PENALTY),
        )
        for index in partners
    }
    order: list[tuple[float, int, CandidateProposal]] = []
    for index, item in enumerate(items):
        if index in demoted and index < primary:
            continue
        order.append(demoted.get(index, item))
        if index == primary:
            order.extend(demoted[other] for other in partners if other < primary)
    return order


def _chosen_first_in_review(
    inventory: InventoryRecord,
    candidates: Sequence[tuple[float, int, CandidateProposal]],
) -> list[tuple[float, int, CandidateProposal]]:
    """Keep a VA original or a hits-collection debut that research ranked first at the head of
    the Review queue too (0.7.73).

    Review (and so Full Auto) shows the proposal with the highest confidence plus its release
    bonus (``_review_queue_score``), not research's first. A soundtrack ranked above the act's
    single it preceded (0.7.9) has a lower confidence than that single, so Review showed the
    single; so would a hits collection ranked above its lead single (ruling c) and an original
    soundtrack kept over a later album. Every later proposal that would outrank it there loses
    that much overall confidence (its recording confidence is kept).
    """

    items = list(candidates)
    if len(items) < 2:
        return items
    leading = items[0][2]
    if (
        VA_ORIGINAL_MARKER not in leading.query_summary
        and HITS_COLLECTION_DEBUT_MARKER not in leading.query_summary
        # 0.7.77 (ruling k): the act's collection a new recording was first released on.
        and COLLECTION_NEW_RECORDING_MARKER not in leading.query_summary
    ):
        return items
    shown = replace(
        leading,
        confidence_score=max(
            0.0, leading.confidence_score - _postdates_source_rank_penalty(inventory, leading)
        ),
    )
    ceiling = _review_queue_score(shown)
    return [
        items[0],
        *(
            (score, rank, _demoted_below(proposal, shown, 0.0))
            if _review_queue_score(proposal) >= ceiling
            else (score, rank, proposal)
            for score, rank, proposal in items[1:]
        ),
    ]


def _hits_collection_debut_candidates(
    inventory: InventoryRecord,
    recordings: _Recordings,
    existing: Sequence[tuple[float, int, CandidateProposal]],
    *,
    policy: AlbumChoicePolicy,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
) -> list[tuple[float, int, CandidateProposal]]:
    """The act's own hits collection a brand-new song debuted on (0.7.73, ruling c).

    Only when no album of the act carries the song (``existing`` are its original singles, or
    nothing). A collection is the act's own official Album release group of type Compilation
    (not a soundtrack), credited to the act; the song is brand new on it when every earlier
    official release of the song is the act's own single or EP at most one year earlier (a lead
    single: Ronnie Milsap "Smoky Mountain Rain", September 1980, on "Greatest Hits", 1980). It
    ranks above those singles, review-only (HITS_COLLECTION_DEBUT_MARKER).
    ``album_choice_hits_collection_debut=single`` keeps the single.
    """

    if policy.hits_collection_debut != "hits_collection":
        return []
    single_order = (
        _hits_collection_single_order(inventory, recordings)
        if policy.single_before_hits_collection == "single"
        else None
    )
    if single_order == "single_first" or (
        single_order == "unordered" and policy.unordered_single_hits_collection == "single"
    ):
        # 0.7.77 (ruling j): a lead single came first; the collection is not the album. 0.7.91
        # (ruling az): nor when the single and the collection cannot be ordered by date.
        return []
    local_seconds = _local_duration(inventory)
    top = max((item[0] for item in existing), default=None)
    for recording, _cue, _hit, preliminary in recordings:
        if (
            preliminary < 0.90
            or _duration_materially_conflicts(local_seconds, recording.duration_ms)
            or not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            )
            # 0.7.84 (ruling w): a remix is no brand-new song; ruling k decides its collection.
            or _is_remix_recording(inventory, recording)
        ):
            continue
        collections = [
            release
            for release in recording.releases
            if (release.primary_type or "").casefold() == "album"
            and {"compilation"} <= {kind.casefold() for kind in release.secondary_types}
            and "soundtrack" not in {kind.casefold() for kind in release.secondary_types}
            and (release.status or "official").casefold() == "official"
            and release.artist_credit
            and _normalize(release.artist_credit) != "various artists"
            and release_belongs_to_recording_artist(release, recording.artist_credit)
            and _date_parts(
                release.release_group_first_release_date or release.date, placeholder_year=True
            )
            is not None
        ]
        if not collections:
            continue
        collection = min(
            collections,
            key=lambda release: release_date_order(
                release.release_group_first_release_date or release.date
            ),
        )
        if not _hits_collection_is_debut(inventory, recordings, collection):
            continue
        if policy.album_before_single == "single" and _is_album_before_single(
            collection, recording
        ):
            # 0.7.91 (ruling bl, ``single``): the act's album before its single does not count;
            # the single is the song's album.
            continue
        album = original_album_display_title(collection)
        first = collection.release_group_first_release_date or collection.date
        summary = (
            "Deep Research found no artist album carrying this recording; it is a brand-new song "
            f'of the act\'s own hits collection "{album}" ({first or "undated"}), released before '
            "it at most on the act's own single, so the collection is taken as the album "
            f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}); {HITS_COLLECTION_DEBUT_MARKER}. "
            "Human review remains required."
        )
        proposal = CandidateProposal(
            provider="musicbrainz-deep-research",
            provider_recording_id=recording.recording_id,
            provider_release_id=collection.release_id,
            title=recording.title,
            artist=_current_article_form(
                inventory.artist,
                artist_credit_for_policy(
                    recording.artist_credit, featured_artist_policy, featured_artist_join_style
                ),
            ),
            album=album,
            release_group_id=collection.release_group_id,
            release_date=collection.date,
            original_release_date=first,
            edition=_edition_label(collection),
            source_url=f"https://musicbrainz.org/release/{collection.release_id}",
            confidence_score=min(0.95, preliminary * 0.95),
            rank=1,
            query_summary=summary,
            retrieved_at=recording.retrieved_at,
            recording_confidence_score=preliminary,
            release_confidence_score=0.45,
            evidence=(
                EvidenceItem(
                    source="MusicBrainz",
                    kind="release_chronology",
                    supports=True,
                    weight=0.5,
                    summary=(
                        f'The act\'s own collection "{album}" ({first or "undated"}) is the '
                        "first album carrying the recording; only the act's own single came "
                        "before it."
                    ),
                    source_url=f"https://musicbrainz.org/release/{collection.release_id}",
                    retrieved_at=recording.retrieved_at,
                ),
            ),
        )
        return [(preliminary if top is None else top + 0.01, 2, proposal)]
    return []


def _with_collection_new_recording(
    candidates: Sequence[tuple[float, int, CandidateProposal]],
    collections: Sequence[tuple[float, int, CandidateProposal]],
    policy: AlbumChoicePolicy,
) -> list[tuple[float, int, CandidateProposal]]:
    """Research's proposals with the act's collection the fingerprint's new recording was first
    released on (0.7.77, ruling k), when research's leading proposal is a later release of that
    same recording (the act's next regular album that carried it).

    ``album_choice_collection_new_recording=collection``: the collection leads (held for Review
    by its marker). ``review``: it is offered beside research's proposals, which are marked too, so
    a reviewer chooses. ``next_album`` (or no such collection): research's proposals as they are.
    A leading proposal of another recording (the song's original recording, which the fingerprint
    does not name) or one dated before the collection is left as research ranked it: measured
    review rows showed MusicBrainz linking reissued originals to collections ("Elvis'
    Golden Records"), which are no new recordings.
    """

    items = list(candidates)
    if not items or not collections or policy.collection_new_recording == "next_album":
        return items
    top, _rank, leading = max(items, key=lambda item: item[0])
    present = {proposal.provider_release_id for _score, _rank, proposal in items}
    groups = {proposal.release_group_id for _score, _rank, proposal in items}
    added = [
        item
        for item in collections
        if item[2].provider_release_id not in present
        and (item[2].release_group_id is None or item[2].release_group_id not in groups)
        and leading.provider_recording_id == item[2].provider_recording_id
        and release_date_order(item[2].original_release_date)
        < release_date_order(leading.original_release_date or leading.release_date)
    ]
    if not added:
        return items
    if policy.collection_new_recording == "collection":
        return [*((top + 0.01, rank, proposal) for _score, rank, proposal in added), *items]
    return [
        *(
            (
                score,
                rank,
                replace(
                    proposal,
                    query_summary=_with_marker(
                        proposal.query_summary, COLLECTION_NEW_RECORDING_MARKER
                    ),
                ),
            )
            for score, rank, proposal in items
        ),
        *((top - 0.001, rank, proposal) for _score, rank, proposal in added),
    ]


def _act_collections(recording: MusicBrainzRecording) -> list[MusicBrainzRelease]:
    """The act's own official collections carrying the recording: Album release groups of type
    Compilation (not a soundtrack) credited to the act, dated (0.7.73, 0.7.77)."""

    return [
        release
        for release in recording.releases
        if (release.primary_type or "").casefold() == "album"
        and {"compilation"} <= {kind.casefold() for kind in release.secondary_types}
        and "soundtrack" not in {kind.casefold() for kind in release.secondary_types}
        and (release.status or "official").casefold() == "official"
        and release.artist_credit
        and _normalize(release.artist_credit) != "various artists"
        and release_belongs_to_recording_artist(release, recording.artist_credit)
        and _date_parts(
            release.release_group_first_release_date or release.date, placeholder_year=True
        )
        is not None
    ]


def _hits_collection_after_single(
    inventory: InventoryRecord, recordings: _Recordings
) -> MusicBrainzRelease | None:
    """The act's own hits collection that carried a new song shortly after the act's single
    titled for it, at most a year later, or None (0.7.77, ruling j: Paul Simon "Slip Slidin'
    Away", a single in 1977-09, then "Greatest Hits, Etc." in 1977-11)."""

    found = _hits_collection_single_dates(inventory, recordings)
    return found[0] if found is not None and found[1] == "single_first" else None


def _hits_collection_single_order(
    inventory: InventoryRecord, recordings: _Recordings
) -> Literal["single_first", "unordered"] | None:
    """How the act's single titled for a new song and the act's hits collection that carried
    it are ordered: "single_first" (ruling j), "unordered" when the dates, at the precision both
    share, are the same (0.7.91, ruling az: Kenny Rogers "Lady", a single and "Greatest Hits"
    both dated only 1980), or None (no such pair, or the collection came first)."""

    found = _hits_collection_single_dates(inventory, recordings)
    return None if found is None else found[1]


def _hits_collection_single_dates(
    inventory: InventoryRecord, recordings: _Recordings
) -> tuple[MusicBrainzRelease, Literal["single_first", "unordered"]] | None:
    """The act's hits collection and its order against the act's single of the song (rulings j
    and az); a single first wins over an unordered pair."""

    unordered: MusicBrainzRelease | None = None
    local_seconds = _local_duration(inventory)
    for recording, _cue, _hit, preliminary in recordings:
        if (
            preliminary < 0.90
            or _duration_materially_conflicts(local_seconds, recording.duration_ms)
            or not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            )
        ):
            continue
        collections = _act_collections(recording)
        if not collections:
            continue
        collection = min(
            collections,
            key=lambda release: release_date_order(
                release.release_group_first_release_date or release.date
            ),
        )
        first = _precise_date_parts(collection.release_group_first_release_date, collection.date)
        if first is None:
            continue
        for other, _other_cue, _other_hit, _other_score in recordings:
            if not _research_identity_agrees(
                inventory, title=other.title, artist=other.artist_credit
            ):
                continue
            for release in other.releases:
                if not (
                    is_original_single_context(release, recording_artist=other.artist_credit)
                    and _single_names_song(release, other.title)
                ):
                    continue
                single = _precise_date_parts(release.release_group_first_release_date, release.date)
                if single is None:
                    continue
                shared = min(len(single), len(first))
                if single[:shared] < first[:shared] and first[0] - single[0] <= 1:
                    return collection, "single_first"
                if single[:shared] == first[:shared] and unordered is None:
                    unordered = collection
    return None if unordered is None else (unordered, "unordered")


def _collection_new_recording_candidates(
    inventory: InventoryRecord,
    recordings: _Recordings,
    fingerprint_leads: frozenset[str],
    *,
    policy: AlbumChoicePolicy,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
) -> list[tuple[float, int, CandidateProposal]]:
    """The act's own collection a new recording was first released on (0.7.77, ruling k).

    Only for the recording the file's fingerprint names, whose identity and length agree with
    the file, when no album or original carries the song: its earliest official release is the
    act's own hits, re-recordings or box-set collection (an Album of type Compilation credited to
    the act: Nat King Cole's 1961 stereo "The Christmas Song" on "The Nat King Cole Story"). The
    collection is proposed, marked COLLECTION_NEW_RECORDING_MARKER (Review confirms the
    recording). ``album_choice_collection_new_recording=next_album`` proposes nothing.
    """

    if policy.collection_new_recording == "next_album" or not fingerprint_leads:
        return []
    local_seconds = _local_duration(inventory)
    for recording, _cue, _hit, preliminary in recordings:
        remix = _is_remix_recording(inventory, recording)
        if (
            recording.recording_id not in fingerprint_leads
            or preliminary < 0.90
            or _duration_materially_conflicts(local_seconds, recording.duration_ms)
            or not _research_identity_agrees(
                inventory, title=recording.title, artist=recording.artist_credit
            )
            # 0.7.84 (ruling w, ``album_choice_collection_remix=original_album``): a remix takes
            # the original song's album, not the collection it was first released on.
            or (remix and policy.collection_remix == "original_album")
        ):
            continue
        dated = [
            release
            for release in recording.releases
            if (release.status or "official").casefold() == "official"
            and _date_parts(
                release.release_group_first_release_date or release.date, placeholder_year=True
            )
            is not None
        ]
        if not dated:
            continue
        earliest = min(
            dated,
            key=lambda release: _padded_date_parts(
                _date_parts(
                    release.release_group_first_release_date or release.date,
                    placeholder_year=True,
                )
                or (9999,)
            ),
        )
        collections = _act_collections(recording)
        if earliest not in collections:
            continue
        album = original_album_display_title(earliest)
        first = earliest.release_group_first_release_date or earliest.date
        summary = (
            "Deep Research found no artist album carrying this recording; the recording the "
            f'fingerprint names was first released on the act\'s own collection "{album}" '
            f"({first or 'undated'}), a new recording of the song, so the collection is taken "
            f"as its album ({ORIGINAL_ALBUM_VERIFICATION_MARKER}); "
            f"{COLLECTION_NEW_RECORDING_MARKER}"
            # 0.7.84 (ruling w): a remix, which ruling k treats like any new recording.
            + (f"; {COLLECTION_REMIX_MARKER}" if remix else "")
            + ". Human review remains required."
        )
        proposal = CandidateProposal(
            provider="musicbrainz-deep-research",
            provider_recording_id=recording.recording_id,
            provider_release_id=earliest.release_id,
            title=recording.title,
            artist=_current_article_form(
                inventory.artist,
                artist_credit_for_policy(
                    recording.artist_credit, featured_artist_policy, featured_artist_join_style
                ),
            ),
            album=album,
            release_group_id=earliest.release_group_id,
            release_date=earliest.date,
            original_release_date=first,
            edition=_edition_label(earliest),
            source_url=f"https://musicbrainz.org/release/{earliest.release_id}",
            confidence_score=min(0.95, preliminary * 0.95),
            rank=1,
            query_summary=summary,
            retrieved_at=recording.retrieved_at,
            recording_confidence_score=preliminary,
            release_confidence_score=0.45,
            evidence=(
                EvidenceItem(
                    source="MusicBrainz",
                    kind="release_chronology",
                    supports=True,
                    weight=0.5,
                    summary=(
                        f'The act\'s own collection "{album}" ({first or "undated"}) is the '
                        "earliest official release of the recording the fingerprint names."
                    ),
                    source_url=f"https://musicbrainz.org/release/{earliest.release_id}",
                    retrieved_at=recording.retrieved_at,
                ),
            ),
        )
        return [(preliminary, 2, proposal)]
    return []


def _is_remix_recording(inventory: InventoryRecord, recording: MusicBrainzRecording) -> bool:
    """The recording, or the file's own title, is a remix (0.7.84, ruling w): its title or
    disambiguation names a mix ("'88 remix", "12\" mix", "extended mix"), or MusicBrainz releases
    it only on Remix or DJ-mix albums (``accuracy_engine.recording_version_kind``)."""

    from beatneat.application.accuracy_engine import recording_version_kind, title_version_kind

    return (
        recording_version_kind(recording) == "remix"
        or title_version_kind(inventory.title) == "remix"
    )


def _hits_collection_is_debut(
    inventory: InventoryRecord,
    recordings: _Recordings,
    collection: MusicBrainzRelease,
) -> bool:
    """No release of the song came before the act's collection, but the act's own single or EP
    at most one year earlier (0.7.73, ruling c)."""

    first = _date_parts(
        collection.release_group_first_release_date or collection.date, placeholder_year=True
    )
    if first is None:
        return False
    group = collection.release_group_id or collection.release_id
    for recording, _cue, _hit, _score in recordings:
        if not _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        ):
            continue
        for release in recording.releases:
            if (release.release_group_id or release.release_id) == group or (
                release.status or "official"
            ).casefold() != "official":
                continue
            other = _date_parts(
                release.release_group_first_release_date or release.date, placeholder_year=True
            )
            if other is None:
                continue
            shared = min(len(other), len(first))
            if other[:shared] >= first[:shared]:
                continue
            if not (
                is_original_single_context(release, recording_artist=recording.artist_credit)
                and first[0] - other[0] <= 1
            ):
                return False
    return True


def _soundtrack_debut_release(
    inventory: InventoryRecord,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    *,
    proposal: CandidateProposal | None = None,
) -> MusicBrainzRelease | None:
    """The earlier official soundtrack the proposal's own recording debuted on, if any."""

    for recording, _cue, _hit, preliminary in recordings:
        if proposal is not None and proposal.provider_recording_id != recording.recording_id:
            continue
        if preliminary < 0.90 or _duration_materially_conflicts(
            _local_duration(inventory), recording.duration_ms
        ):
            continue
        for release in recording.releases:
            if proposal is not None:
                if proposal.provider_release_id is not None:
                    if proposal.provider_release_id != release.release_id:
                        continue
                elif (
                    proposal.release_group_id is not None
                    and proposal.release_group_id != release.release_group_id
                ):
                    continue
            if original_album_rank_bonus(release, recording_artist=recording.artist_credit) < 0.10:
                continue
            soundtrack = earlier_current_soundtrack_context(
                release, releases=recording.releases, current_album=None
            )
            if soundtrack is not None:
                return soundtrack
    return None


def _has_current_soundtrack_debut_conflict(
    inventory: InventoryRecord,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    *,
    proposal: CandidateProposal | None = None,
) -> bool:
    """Bind a soundtrack hold to its actual proposed recording and release.

    Without a proposal this is only the conservative no-candidate/fallback diagnostic.
    An unbound release on the same recording retains that conservative hold; an explicit
    release ID is never replaced by a different same-group edition during the check.
    """

    for recording, _cue, _hit, preliminary in recordings:
        if proposal is not None and proposal.provider_recording_id != recording.recording_id:
            continue
        if preliminary < 0.90 or _duration_materially_conflicts(
            _local_duration(inventory), recording.duration_ms
        ):
            continue
        for release in recording.releases:
            if proposal is not None:
                if proposal.provider_release_id is not None:
                    if proposal.provider_release_id != release.release_id:
                        continue
                elif (
                    proposal.release_group_id is not None
                    and proposal.release_group_id != release.release_group_id
                ):
                    continue
            if (
                original_album_rank_bonus(
                    release,
                    recording_artist=recording.artist_credit,
                )
                < 0.10
            ):
                continue
            if (
                earlier_current_soundtrack_context(
                    release,
                    releases=recording.releases,
                    current_album=None,
                )
                is not None
            ):
                return True
    return False


def _retained_fingerprint_proposals(
    inventory: InventoryRecord,
    historical: list[CandidateRecord],
    *,
    scope: Literal["source_snapshot", "audio_cohort"],
) -> tuple[tuple[float, int, CandidateProposal], ...]:
    """Carry canonical fingerprint evidence into a replacement Deep Research run."""

    current_album_artist = (inventory.album_artist or "").strip().casefold()
    current_release_is_contextual = bool(
        not inventory.album
        or looks_like_compilation_title(inventory.album)
        or current_album_artist in {"various artist", "various artists"}
    )
    if not current_release_is_contextual and scope != "audio_cohort":
        return ()
    # 0.7.31: the copies' saved proposals stand for their runs (``same_year_albums_may_change``).
    cohort_may_change = scope == "audio_cohort" and same_year_albums_may_change(historical)
    retained: list[tuple[float, int, CandidateProposal]] = []
    seen: set[tuple[str, str, str]] = set()
    for candidate in historical:
        # A named album is confirmation-only: cross-copy evidence must agree with
        # both its existing title and owner. Do not normalize away edition/version
        # suffixes or broaden exact-source retry semantics to replace named albums.
        if not current_release_is_contextual and (
            " ".join((inventory.album or "").split()).casefold()
            != " ".join((candidate.album or "").split()).casefold()
            or not inventory.album_artist
            or _artist_similarity(inventory.album_artist, candidate.artist) < 0.90
        ):
            continue
        recording_confidence = candidate.recording_confidence_score or candidate.confidence_score
        release_confidence = candidate.release_confidence_score or 0.0
        saved_release_proof = candidate.query_summary.casefold()
        identity = (
            candidate.provider_recording_id or "",
            candidate.provider_release_id or "",
            candidate.release_group_id or "",
        )
        if (
            candidate.provider not in {"acoustid+musicbrainz", "musicbrainz-deep-research"}
            or recording_confidence < 0.95
            or release_confidence < 0.48
            or not all(identity)
            or not candidate.album
            or looks_like_compilation_title(candidate.album)
            or non_original_release_status(candidate.edition)
            or ORIGINAL_ALBUM_VERIFICATION_MARKER not in candidate.query_summary
            # Proposals from before the precision guards never met the original-tracklist
            # check; fresh research decides them (Usher "My Boo" on the 2004 Confessions).
            or PRECISION_GUARDS_POLICY_MARKER not in candidate.query_summary
            # A copy's proposal stands in for this file's research without a provider request,
            # so it must come from research that ran the later-album guards (0.7.22); older
            # ones kept compilations and live sets decades after the song (Nelly "Ride Wit Me"
            # on the 2022 "Still Hot In Herre").
            or (
                scope == "audio_cohort"
                and LATER_ALBUM_GUARDS_POLICY_MARKER not in candidate.query_summary
            )
            # ... and the earlier-album guards (0.7.23): older ones wrote an album the act's
            # earlier album or a much older single preceded (Nick Gilder, Kay Starr).
            or (
                scope == "audio_cohort"
                and EARLIER_ALBUM_GUARDS_POLICY_MARKER not in candidate.query_summary
            )
            # ... and the album-before-single guard (0.7.25) wherever it could have changed the
            # proposal (The Chordettes' 1950 "Little Adventures").
            or (scope == "audio_cohort" and album_before_single_may_change(candidate))
            # ... and the hits-collection rule (0.7.26) likewise (Fats Domino Swings, 1959).
            or (scope == "audio_cohort" and hits_collection_may_change(candidate))
            # ... and the same-year album rules (0.7.31) wherever they could change the copy's
            # research ("Breakaway" for "Miss Independent", "Wheels of Fire: In the Studio").
            or (
                scope == "audio_cohort"
                and cohort_may_change
                and (album_part_may_change(candidate) or year_only_album_may_change(candidate))
            )
            # ... and the official first-release date (0.7.32) wherever the saved date may be a
            # promotional edition's (Ne-Yo "In My Own Words" "2005", official 2006-02-27).
            or (scope == "audio_cohort" and official_first_release_may_change(candidate))
            or "canonical primary album release context" not in saved_release_proof
            or identity in seen
        ):
            continue
        filename_assessment = assess_filename_proposal(
            inventory.path,
            title=candidate.title,
            artist=candidate.artist,
        )
        current_identity_agrees = bool(
            inventory.title
            and inventory.artist
            and _similarity(inventory.title, candidate.title) >= 0.90
            and _artist_similarity(inventory.artist, candidate.artist) >= 0.90
        )
        if filename_assessment.state != "agrees" and not (
            filename_assessment.state == "no_explicit_filename" and current_identity_agrees
        ):
            continue
        seen.add(identity)
        source_label = (
            "the exact current source snapshot"
            if scope == "source_snapshot"
            else "an identity-agreeing file with the same Chromaprint payload and duration"
        )
        summary = (
            f"Deep Research retained canonical primary Album release context from {source_label} "
            "ahead of weaker collection or soundtrack context "
            f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}){_carried_tier_markers(saved_release_proof)}. "
            "Human review remains required."
            # A copy's proposal is final here (no fresh ranking stamps it): it passed the
            # later-album guards against every saved proposal below (0.7.22), and its research
            # ran the earlier-album guards, whose markers are carried (0.7.23). Its bonus-track
            # marker is decided again from the album's standard edition (0.7.24). Its research ran
            # the album-before-single guard, or could not have changed it (0.7.25), and likewise
            # the hits-collection rule, which the release positions decide again (0.7.26), the
            # same-year album rules (0.7.31) and the official first-release date (0.7.32). The
            # live-album check (0.7.33) cannot change it: a copy's proposal is reused for a named
            # album only when it is that album, and the check concerns another album of the act.
            + (
                f" {LATER_ALBUM_GUARDS_POLICY_MARKER}. {EARLIER_ALBUM_GUARDS_POLICY_MARKER}."
                f" {STANDARD_EDITION_BONUS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}."
                f" {HITS_COLLECTION_POLICY_MARKER}. {SAME_YEAR_ALBUM_POLICY_MARKER}."
                f" {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}. {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
                if scope == "audio_cohort"
                else ""
            )
            # 0.7.73: the album-choice rules only when the copy's own research ran them.
            + (
                f" {ALBUM_CHOICE_POLICY_MARKER}."
                if scope == "audio_cohort" and ALBUM_CHOICE_POLICY_MARKER in candidate.query_summary
                else ""
            )
            # 0.7.77: likewise the release rules.
            + (
                f" {RELEASE_RULES_POLICY_MARKER}."
                if scope == "audio_cohort"
                and RELEASE_RULES_POLICY_MARKER in candidate.query_summary
                else ""
            )
        )
        proposal = _reused_under_original_album_policy(
            CandidateProposal(
                provider=candidate.provider,
                provider_recording_id=candidate.provider_recording_id,
                provider_release_id=candidate.provider_release_id,
                title=candidate.title,
                artist=candidate.artist,
                album=candidate.album,
                release_group_id=candidate.release_group_id,
                release_date=candidate.release_date,
                original_release_date=candidate.original_release_date,
                edition=candidate.edition,
                source_url=candidate.source_url,
                # Overall proposal confidence includes both the saved recording score and
                # the exact-source fingerprint/release continuity proven above. Keep the
                # raw recording confidence unchanged for the automatic-approval gate.
                confidence_score=1.0,
                recording_confidence_score=candidate.recording_confidence_score,
                release_confidence_score=candidate.release_confidence_score,
                rank=max(1, candidate.rank),
                query_summary=summary,
                retrieved_at=candidate.retrieved_at,
                evidence=(
                    EvidenceItem(
                        source="Chromaprint + MusicBrainz",
                        kind=(
                            "exact_fingerprint_original_release"
                            if scope == "source_snapshot"
                            else "fingerprint_cohort_original_release"
                        ),
                        supports=True,
                        weight=0.99,
                        summary=(
                            "A completed prior run tied this canonical non-compilation "
                            f"release to {source_label}; the current filename/tag identity "
                            "independently agrees."
                        ),
                        source_url=candidate.source_url,
                        retrieved_at=candidate.retrieved_at,
                    ),
                ),
                genre=candidate.genre,
                composer=candidate.composer,
                producer=candidate.producer,
                publisher=candidate.publisher,
            ),
            # Every saved proposal of this song is evidence, including those not reusable:
            # the earlier original a copy's research ranked above this album (0.7.22).
            _song_originals_from_candidates(
                historical, title=candidate.title, artist=candidate.artist
            ),
            later_edition=_reused_album_is_later_edition(candidate.album),
        )
        if proposal is not None:
            retained.append((recording_confidence + 0.40, -1, proposal))
    return tuple(retained)


@dataclass(frozen=True, slots=True)
class _SongOriginal:
    """A dated release that can be a song's original: its artist's album or its own single."""

    date: str
    year: int
    kind: Literal["album", "single"]
    title: str
    release_group_id: str | None
    # 0.7.23: the opened recording that carries it, and that recording's length.
    recording_id: str | None = None
    duration_ms: int | None = None


# A live, remix, demo or other declared version is not the song's original release.
_VERSION_RECORDING_TITLE = re.compile(
    r"[\(\[][^\)\]]*\b(?:live|remix(?:ed)?|demo|instrumental|karaoke|acoustic|unplugged|"
    r"re-?recorded|re-?recording)\b[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
# An album title naming a later edition of an album rather than the album.
_LATER_EDITION_ALBUM_TITLE = re.compile(
    r"\b(?:deluxe|expanded|anniversary|re-?master(?:ed)?|reissue|legacy edition|"
    r"special edition|collector'?s edition)\b",
    re.IGNORECASE,
)


def _is_same_song_by(title: str, artist: str, *, song: str, song_artist: str) -> bool:
    """The same song by the same act; a declared live, remix or demo version is not."""

    return bool(
        _titles_name_same_song(_without_variant(title), _without_variant(song))
        and _artist_similarity(artist, song_artist) >= 0.90
        and _VERSION_RECORDING_TITLE.search(title) is None
        # 0.7.23: another part is another song ("Another Brick in the Wall, Part 1" / "Part 2").
        and _part_designations(title) == _part_designations(song)
    )


def _song_originals_from_recordings(
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    *,
    title: str,
    artist: str,
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    excluded_release_ids: frozenset[str] = frozenset(),
) -> tuple[_SongOriginal, ...]:
    """The act's albums and song-titled singles carrying this song, from every opened recording.

    MusicBrainz often files the original and a remaster or a compilation's copy as separate
    recordings, so the song's original album can sit on another recording than the proposal's
    (0.7.22). Albums follow the fresh-ranking rules: artist-owned, not a collection or live
    album, and not a group that carries this recording only on much later reissues. 0.7.73:
    ``excluded_release_ids`` are a duet partner's albums (ruling b), which are not the song's
    earlier albums.
    """

    originals: list[_SongOriginal] = []
    for recording, _cue, _hit, _score in recordings:
        if not _is_same_song_by(
            recording.title, recording.artist_credit, song=title, song_artist=artist
        ):
            continue
        predating = _albums_predating_own_single(recording)
        for release in recording.releases:
            date = release.release_group_first_release_date or release.date
            year = _year_prefix(date)
            if date is None or year is None or release.release_id in excluded_release_ids:
                continue
            if (
                original_album_rank_bonus(release, recording_artist=recording.artist_credit) >= 0.10
                and not looks_like_live_album_title(release.title)
                # 0.7.25: an album dated years before the song's own single on MusicBrainz's
                # word alone is not the song's earlier album.
                and release.release_id not in predating
                and is_chronologically_plausible_original_album(
                    release,
                    releases=recording.releases,
                    recording_artist=recording.artist_credit,
                    policy=policy,
                )
            ):
                originals.append(
                    _SongOriginal(
                        date,
                        year,
                        "album",
                        original_album_display_title(release),
                        release.release_group_id,
                        recording.recording_id,
                        recording.duration_ms,
                    )
                )
            elif (
                is_original_single_context(release, recording_artist=recording.artist_credit)
                and _single_names_song(release, recording.title)
                and not _recording_postdates_release(recording.title, release)
            ):
                originals.append(
                    _SongOriginal(
                        date,
                        year,
                        "single",
                        original_album_display_title(release),
                        release.release_group_id,
                        recording.recording_id,
                        recording.duration_ms,
                    )
                )
    return tuple(originals)


def _song_originals_from_candidates(
    historical: Sequence[CandidateRecord],
    *,
    title: str,
    artist: str,
) -> tuple[_SongOriginal, ...]:
    """The act's albums and original singles of this song among saved proposals (0.7.22).

    An album counts when research classified it as the act's canonical primary album; a
    single when research proposed it because no album carries the song. Soundtracks and
    compilations (VA originals), live and bonus-track proposals do not count.
    """

    originals: list[_SongOriginal] = []
    for candidate in historical:
        summary = (candidate.query_summary or "").casefold()
        date = candidate.original_release_date or candidate.release_date
        year = _year_prefix(date)
        if (
            date is None
            or year is None
            or not candidate.album
            or not _is_same_song_by(
                candidate.title, candidate.artist, song=title, song_artist=artist
            )
        ):
            continue
        if ORIGINAL_SINGLE_MARKER in summary:
            kind: Literal["album", "single"] = "single"
        elif (
            "canonical primary album release context" in summary
            and not looks_like_compilation_title(candidate.album)
            and not looks_like_live_album_title(candidate.album)
            and not non_original_release_status(candidate.edition)
            and VA_ORIGINAL_MARKER not in summary
            and BONUS_EDITION_TRACK_MARKER not in summary
            and LATER_ALBUM_BONUS_TRACK_MARKER not in summary
            and ALBUM_PREDATES_SINGLE_MARKER not in summary
            and HITS_COLLECTION_MARKER not in summary
            and ALBUM_PART_MARKER not in summary
        ):
            kind = "album"
        else:
            continue
        originals.append(
            _SongOriginal(date, year, kind, candidate.album, candidate.release_group_id)
        )
    return tuple(originals)


def _reused_album_is_later_edition(album: str | None) -> bool:
    """An album title naming a live set, a remix album or a later edition (0.7.22)."""

    value = (album or "").strip()
    return bool(
        value
        and (
            looks_like_live_album_title(value)
            or looks_like_remix_album_title(value)
            or _album_display_title_without_edition(value) != value
            or _LATER_EDITION_ALBUM_TITLE.search(value)
        )
    )


def _reused_release_is_later_edition(
    proposal: CandidateProposal,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> bool:
    """A reused proposal's release is a later edition, live set or collection (0.7.22).

    By its title, or by what today's MusicBrainz data says about the same release or release
    group: a Compilation, Live or Remix type, another act's or Various Artists credit, or a
    reissue-series volume. Research that saved the proposal may have seen none of that.
    """

    if _reused_album_is_later_edition(proposal.album):
        return True
    for recording, _cue, _hit, _score in recordings:
        for release in recording.releases:
            same_release = bool(
                proposal.provider_release_id is not None
                and release.release_id == proposal.provider_release_id
            ) or bool(
                proposal.release_group_id is not None
                and release.release_group_id == proposal.release_group_id
            )
            if same_release and (
                is_compilation_context(release, recording_artist=recording.artist_credit)
                or _is_reissue_series_edition(release)
                or _reused_album_is_later_edition(release.release_group_title)
            ):
                return True
    return False


def _reused_under_original_album_policy(
    proposal: CandidateProposal,
    originals: Sequence[_SongOriginal],
    *,
    later_edition: bool,
) -> CandidateProposal | None:
    """Today's original-album policy for a proposal reused from an earlier run (0.7.22).

    A reused proposal used to outrank fresh research unconditionally, so a much later album
    that once classified as the act's primary album stayed ahead of the song's original
    (Stevie Wonder "Send One Your Love": A Time to Love, 2005, over Journey Through the Secret
    Life of Plants, 1979). ``originals`` are the act's albums and singles of the same song:

    * the same album dated earlier (its release group or an equivalent title): the reused date
      was a later edition's, so the album keeps its original date (Carla Thomas "Gee Whiz",
      1961, not a 2007 reissue);
    * another original album or single MATERIALLY_EARLIER_ORIGINAL_YEARS or more earlier, or
      any earlier one when the reused release is a later edition, live set or collection: the
      proposal is not reused (``None``) and fresh research decides under the usual policy,
      including the single/later-album rule.

    A genuine original, one within a few years of the song's single, and an album that follows
    a soundtrack debut (not an act's album or single) are kept.
    """

    year = _year_prefix(proposal.original_release_date or proposal.release_date)
    if not proposal.album or year is None:
        return proposal
    album = proposal.album

    def same_album(item: _SongOriginal) -> bool:
        return item.kind == "album" and (
            (
                item.release_group_id is not None
                and item.release_group_id == proposal.release_group_id
            )
            or _album_titles_equivalent_for_original_release(item.title, album)
        )

    earlier_editions = [item for item in originals if same_album(item) and item.year < year]
    if earlier_editions:
        first = min(earlier_editions, key=lambda item: (item.year, item.date))
        year = first.year
        summary = proposal.query_summary
        if RETAINED_ORIGINAL_DATE_MARKER not in summary:
            summary = _with_marker(summary, RETAINED_ORIGINAL_DATE_MARKER)
        proposal = replace(proposal, original_release_date=first.date, query_summary=summary)
    earlier = [item.year for item in originals if not same_album(item) and item.year < year]
    if earlier and (year - min(earlier) >= MATERIALLY_EARLIER_ORIGINAL_YEARS or later_edition):
        return None
    return proposal


def _song_first_releases(
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> tuple[tuple[str, str, int], ...]:
    """(title, artist, year) of each opened recording's earliest official release (0.7.22).

    Any release type counts (album, single, compilation, soundtrack): it shows when the song
    was out, for the much-later bonus-track rule. Declared live, remix and demo versions and
    bootleg, promotional or cancelled releases do not.
    """

    first: list[tuple[str, str, int]] = []
    for recording, _cue, _hit, _score in recordings:
        if _VERSION_RECORDING_TITLE.search(recording.title):
            continue
        predating = _albums_predating_own_single(recording)
        years = [
            year
            for release in recording.releases
            if not non_original_release_status(release.status)
            # 0.7.25: an album dated years before the song's own single is not its first release.
            and release.release_id not in predating
            and (year := _year_prefix(release.release_group_first_release_date or release.date))
            is not None
        ]
        if years:
            first.append((recording.title, recording.artist_credit, min(years)))
    return tuple(first)


def _song_first_year(
    proposal: CandidateProposal, song_first_releases: Sequence[tuple[str, str, int]]
) -> int | None:
    years = [
        year
        for title, artist, year in song_first_releases
        if _is_same_song_by(title, artist, song=proposal.title, song_artist=proposal.artist)
    ]
    return min(years) if years else None


# ---- 0.7.23: earlier-album guards (resolver 22) ------------------------------------------------

# A part designation names another part of a work, not the same song ("Another Brick in the
# Wall, Part 1" and "Part 2"; "Shout, Part I" and "Part II").
_PART_DESIGNATION = re.compile(
    r"\b(?:part|pt\.?)\s*(?P<part>[ivx]+|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b",
    re.IGNORECASE,
)
_PART_NUMBERS = {
    "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8",
    "ix": "9", "x": "10", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}  # fmt: skip
# A demoted later album loses this much overall confidence so Review shows the earlier album
# first; its recording (identity) confidence is kept.
_EARLIER_ALBUM_RANK_PENALTY = 0.35
# At most this many unopened recordings of the song are opened to find its earlier album.
_MAXIMUM_EARLIER_ALBUM_LEADS = 2
# 0.7.32: at most this many same-length sibling recordings of the song are opened.
_MAXIMUM_SIBLING_RECORDING_LEADS = 2
# 0.7.34: the fingerprint's other recordings read for the act's album of the song: at most this
# many requests (cached recordings and those the lead step read are free), and at most this many
# album witnesses kept.
_MAXIMUM_FINGERPRINT_WITNESS_LOOKUPS = 4
_MAXIMUM_FINGERPRINT_ALBUM_WITNESSES = 2
# 0.7.31: at most this many album titles are searched for the album a found part belongs to.
_MAXIMUM_ALBUM_PART_SEARCHES = 2
# 0.7.33: the album search that tells whether the file's own album is a live release reads this
# many release groups: the shared answer the proposed-album classification reads (five), cached.
_TAGGED_ALBUM_SEARCH_LIMIT = 5
_TITLE_JOINING_WORDS = frozenset(
    {"a", "an", "the", "and", "or", "of", "in", "on", "to", "at", "by", "for", "with", "from"}
)


def _part_designations(title: str) -> frozenset[str]:
    return frozenset(
        _PART_NUMBERS.get(match.group("part").casefold(), match.group("part").casefold())
        for match in _PART_DESIGNATION.finditer(title)
    )


def _catalog_single_years(
    matches: Sequence[WikidataOriginalAlbumMatch], *, title: str, artist: str
) -> tuple[int, ...]:
    """Years of the act's singles of this song that a catalog lists (0.7.23).

    A catalog release whose title is the song, or one side of a two-sided single ("Wheel Of
    Fortune / Angry", Kay Starr, 1952; "How Many Hearts Have You Broken / And Her Tears Flowed
    Like Wine", Stan Kenton, 1944), typed as a single or EP or titled with two sides. MusicBrainz
    often files a 78's recording apart from the LP's, so only the catalogs show the single.
    """

    years: list[int] = []
    for match in matches:
        year = _year_prefix(match.release_date)
        sides = [side for side in re.split(r"\s*/\s*", match.album or "") if side.strip()]
        if (
            year is None
            or not sides
            or not (len(sides) >= 2 or (match.album_kind or "").casefold() in {"single", "ep"})
            or not _is_same_song_by(match.title, match.artist, song=title, song_artist=artist)
        ):
            continue
        if any(
            _titles_name_same_song(_without_variant(side), _without_variant(title))
            for side in sides
        ):
            years.append(year)
    return tuple(years)


def _recording_first_year(recording: MusicBrainzRecording) -> int | None:
    """The recording's earliest official release of any type (0.7.23).

    Each edition's own date counts, not its group's first date: a compilation series' group can
    predate the edition that added this recording by decades.
    """

    predating = _albums_predating_own_single(recording)
    years = [
        year
        for release in recording.releases
        if not non_original_release_status(release.status)
        # 0.7.25: nor is an album dated years before the song's own single its first release.
        and release.release_id not in predating
        and (year := _year_prefix(release.date or release.release_group_first_release_date))
        is not None
    ]
    return min(years) if years else None


def _own_single_years(recording: MusicBrainzRecording) -> tuple[int, ...]:
    """Years of the act's own singles of this recording titled for the song (0.7.25)."""

    return tuple(
        year
        for release in recording.releases
        if is_original_single_context(release, recording_artist=recording.artist_credit)
        and _single_names_song(release, recording.title)
        and not _recording_postdates_release(recording.title, release)
        and (year := _year_prefix(release.release_group_first_release_date or release.date))
        is not None
    )


def _albums_predating_own_single(recording: MusicBrainzRecording) -> frozenset[str]:
    """IDs of the recording's album releases dated years before the act's own single of it, on
    MusicBrainz's word alone (0.7.25, ALBUM_PREDATES_SINGLE_MARKER).

    A release is one when all of these hold:
    * the act's first own single of the recording, titled for the song, came
      ALBUM_BEFORE_SINGLE_YEARS to ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS after the release's date
      (its own date, or its group's first date when it has none); a single later than that
      reissues an old hit (Cream "White Room", 1968, as a 1989 single) and proves nothing;
    * the release is the only release of its group that carries the recording, so no other
      edition of the album dates the song there;
    * no other official release of the recording is dated earlier.
    The Chordettes' "Lollipop" (single 1958), "Mr. Sandman" (1954), "Lay Down Your Arms" (1956) and
    "Just Between You and Me" (1957) are linked to "The Little Adventures of The Chordettes", a
    55-track digital collection MusicBrainz dates 1950-03-10, its group's only release. An album
    track the act released as a single years later keeps its album: its other editions or earlier
    releases carry the recording (Jeff Buckley's "Hallelujah" on Grace), or the album release
    carrying it is a later edition (a 2023 reissue of a 1991 album and its 2023 single).
    One pass over the recording's releases; callers compute it once per recording.
    """

    singles = _own_single_years(recording)
    if not singles:
        return frozenset()
    latest_album_year = min(singles) - ALBUM_BEFORE_SINGLE_YEARS
    earliest_album_year = min(singles) - ALBUM_BEFORE_SINGLE_MAXIMUM_YEARS
    groups = Counter(
        release.release_group_id for release in recording.releases if release.release_group_id
    )
    dated = sorted(
        (year, index)
        for index, release in enumerate(recording.releases)
        if not non_original_release_status(release.status)
        and (year := _year_prefix(release.date or release.release_group_first_release_date))
        is not None
    )
    found: set[str] = set()
    for index, release in enumerate(recording.releases):
        year = _year_prefix(release.date or release.release_group_first_release_date)
        if (
            year is None
            or not earliest_album_year <= year <= latest_album_year
            or (release.primary_type or "").casefold() in {"single", "ep"}
            or (release.release_group_id is not None and groups[release.release_group_id] != 1)
        ):
            continue
        earlier = next((other_year for other_year, other in dated if other != index), None)
        if earlier is None or earlier >= year:
            found.add(release.release_id)
    return frozenset(found)


def _proposal_release(
    recording: MusicBrainzRecording, proposal: CandidateProposal
) -> MusicBrainzRelease | None:
    """The recording's release a proposal names: its release, else its group's only release."""

    exact = [
        release
        for release in recording.releases
        if proposal.provider_release_id and release.release_id == proposal.provider_release_id
    ]
    if exact:
        return exact[0]
    grouped = [
        release
        for release in recording.releases
        if proposal.release_group_id and release.release_group_id == proposal.release_group_id
    ]
    return grouped[0] if len(grouped) == 1 else None


def _original_is_album(original: _SongOriginal, proposal: CandidateProposal) -> bool:
    """The song original is the proposal's album: its release group or an equivalent title."""

    return bool(
        original.kind == "album"
        and (
            (
                original.release_group_id is not None
                and original.release_group_id == proposal.release_group_id
            )
            or _album_titles_equivalent_for_original_release(original.title, proposal.album)
        )
    )


def _with_earlier_original_policy(
    inventory: InventoryRecord,
    candidates: Sequence[tuple[float, int, CandidateProposal]],
    *,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    catalog_song_albums: Sequence[WikidataOriginalAlbumMatch] = (),
    fingerprint_witnesses: Sequence[MusicBrainzRecording] = (),
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    excluded_release_ids: frozenset[str] = frozenset(),
) -> list[tuple[float, int, CandidateProposal]]:
    """The original-album policy for every album proposal, fresh or reused (0.7.23).

    v0.7.22 applied it only to a reused proposal, and only for an original eight or more years
    earlier. A review of research on v0.7.22 found fresh proposals written
    strong from albums that were not the song's original album:

    * an earlier studio album of the act carries the same song, as another MusicBrainz recording
      or the same one (``_song_originals_from_recordings``): EARLIER_ALBUM_SAME_SONG_MARKER,
      whatever the gap. When that album's track has the file's length it is the album, so this
      proposal moves just below that album's proposal and loses 0.35 overall confidence. A track
      of another length (the album version of an edit, or perhaps another performance) only
      holds this proposal;
    * the album came MATERIALLY_EARLIER_ORIGINAL_YEARS or more after the act's song-titled single
      (on any opened recording or in a catalog, ``_catalog_single_years``), an earlier album of
      the song, or the recording's own first release: MATERIALLY_LATER_ALBUM_MARKER (Kay Starr
      "Wheel of Fortune", 1952 -> 1964; Stan Kenton, 1944 -> 1952).

    ``candidates`` are sorted best first. A single, soundtrack or compilation original is not an
    act's album and is left alone, as are catalog-only proposals (no MusicBrainz recording).

    0.7.34: ``fingerprint_witnesses`` are recordings the file's fingerprint names that carry the
    song on an album of the act (``fingerprint_album_witness``), also one credited to the act
    under another name: Jimi Hendrix "All Along the Watchtower" for "Hey Joe" (1975), while the
    fingerprint's recording 44f896ea is The Jimi Hendrix Experience's on "Electric Ladyland"
    (1968-10-25). Their albums count as the song's earlier albums.
    """

    local_seconds = _local_duration(inventory)
    opened = {recording.recording_id: recording for recording, _cue, _hit, _score in recordings}
    marked: list[tuple[float, int, CandidateProposal]] = []
    preferred: dict[int, _SongOriginal] = {}
    for index, (score, rank, proposal) in enumerate(candidates):
        folded = proposal.query_summary.casefold()
        year = _year_prefix(proposal.original_release_date or proposal.release_date)
        if (
            not proposal.album
            or year is None
            or proposal.provider not in {"musicbrainz-deep-research", "acoustid+musicbrainz"}
            or any(marker in folded for marker in _NOT_ACT_ALBUM_MARKERS)
        ):
            marked.append((score, rank, proposal))
            continue
        recording = opened.get(proposal.provider_recording_id or "")
        title = proposal.title if recording is None else recording.title
        artist = proposal.artist if recording is None else recording.artist_credit
        originals = (
            *_song_originals_from_recordings(
                recordings,
                title=title,
                artist=artist,
                policy=policy,
                excluded_release_ids=excluded_release_ids,
            ),
            *(
                _SongOriginal(
                    witness.date,
                    witness.year,
                    "album",
                    witness.album,
                    witness.release_group_id,
                    witness.recording_id,
                    witness.duration_ms,
                )
                for other in fingerprint_witnesses
                if (
                    witness := fingerprint_album_witness(
                        other, title=title, artist=artist, local_seconds=local_seconds
                    )
                )
                is not None
            ),
        )
        earlier_albums = [
            item
            for item in originals
            if item.kind == "album" and item.year < year and not _original_is_album(item, proposal)
        ]
        first_years = [
            *(item.year for item in originals if item.kind == "single"),
            *(item.year for item in earlier_albums),
            *_catalog_single_years(catalog_song_albums, title=title, artist=artist),
        ]
        own_first = None if recording is None else _recording_first_year(recording)
        if own_first is not None:
            first_years.append(own_first)
        summary = proposal.query_summary
        release = None if recording is None else _proposal_release(recording, proposal)
        if (
            recording is not None
            and release is not None
            and ALBUM_PREDATES_SINGLE_MARKER not in summary
            and release.release_id in _albums_predating_own_single(recording)
        ):
            # 0.7.25: MusicBrainz dates this album years before the act's own single of the
            # song, and nothing corroborates the date (The Chordettes, 1950 for 1958's Lollipop).
            summary = _with_marker(summary, ALBUM_PREDATES_SINGLE_MARKER)
        if (
            first_years
            and year - min(first_years) >= MATERIALLY_EARLIER_ORIGINAL_YEARS
            and MATERIALLY_LATER_ALBUM_MARKER not in summary
        ):
            summary = _with_marker(summary, MATERIALLY_LATER_ALBUM_MARKER)
        if earlier_albums:
            if EARLIER_ALBUM_SAME_SONG_MARKER not in summary:
                summary = _with_marker(summary, EARLIER_ALBUM_SAME_SONG_MARKER)
            same_length = [
                item
                for item in earlier_albums
                if local_seconds is not None
                and item.duration_ms
                and not _duration_materially_conflicts(local_seconds, item.duration_ms)
            ]
            if same_length:
                preferred[index] = min(same_length, key=lambda item: (item.year, item.date))
        if summary != proposal.query_summary:
            proposal = replace(proposal, query_summary=summary)
        marked.append((score, rank, proposal))
    return _prefer_earlier_albums(marked, preferred)


def _prefer_earlier_albums(
    candidates: list[tuple[float, int, CandidateProposal]],
    preferred: dict[int, _SongOriginal],
) -> list[tuple[float, int, CandidateProposal]]:
    """Move each later album just below its song's earlier same-length album (0.7.23).

    Only when that album was proposed too; otherwise the marker alone holds the later album.
    """

    alternatives: dict[int, int] = {}
    for index, original in preferred.items():
        proposal = candidates[index][2]
        target = next(
            (
                other_index
                for other_index, (_score, _rank, other) in enumerate(candidates)
                if other_index != index
                and other_index not in preferred
                and _original_is_album(original, other)
                and _is_same_song_by(
                    other.title, other.artist, song=proposal.title, song_artist=proposal.artist
                )
            ),
            None,
        )
        if target is not None:
            alternatives[index] = target
    return _moved_below_alternatives(candidates, alternatives, _EARLIER_ALBUM_RANK_PENALTY)


def _moved_below_alternatives(
    candidates: list[tuple[float, int, CandidateProposal]],
    alternatives: Mapping[int, int],
    penalty: float,
) -> list[tuple[float, int, CandidateProposal]]:
    """Each candidate ``alternatives`` names, demoted and moved just below its alternative.

    The demoted proposal loses ``penalty`` overall confidence (``_demoted_below``); one ranked
    above its alternative moves to just below it (0.7.23, shared with 0.7.31's album parts).
    """

    if not alternatives:
        return candidates
    demoted: dict[int, tuple[float, int, CandidateProposal]] = {}
    for index, target in alternatives.items():
        score, rank, proposal = candidates[index]
        demoted[index] = (score, rank, _demoted_below(proposal, candidates[target][2], penalty))
    moved = {index for index, target in alternatives.items() if target > index}
    order: list[tuple[float, int, CandidateProposal]] = []
    for index, item in enumerate(candidates):
        if index in moved:
            continue
        order.append(demoted.get(index, item))
        order.extend(demoted[other] for other in sorted(moved) if alternatives[other] == index)
    return order


def _with_album_part_policy(
    candidates: Sequence[tuple[float, int, CandidateProposal]],
    *,
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> list[tuple[float, int, CandidateProposal]]:
    """A part of the act's same-year album yields to that album (0.7.31, ALBUM_PART_MARKER).

    Example (seen twice, strong tier): Cream "Politician" was proposed on "Wheels of Fire: In the
    Studio" (1968) while the tags name "Wheels of Fire" (1968-06-14), the double album whose two
    LPs were also issued apart ("In the Studio", "Live at the Fillmore"). The file's AcoustID
    recording sits only on the part. An album proposal is a part when its title is another
    title plus a subtitle or a disc number (``album_part_parent_titles``) and an album of
    exactly that title by the same act, from the same year, carries the song: another proposal
    of the song, or a release of an opened recording of it. It is marked; with the album
    proposed too, it moves just below that proposal and loses _EARLIER_ALBUM_RANK_PENALTY
    overall confidence, otherwise the marker holds it. A single, soundtrack or compilation
    original is not an act's album and is left alone.
    """

    marked: list[tuple[float, int, CandidateProposal]] = []
    alternatives: dict[int, int] = {}
    for index, (score, rank, proposal) in enumerate(candidates):
        parents = album_part_parent_titles(proposal.album)
        year = _year_prefix(proposal.original_release_date or proposal.release_date)
        folded = proposal.query_summary.casefold()
        if (
            not parents
            or year is None
            or proposal.provider not in {"musicbrainz-deep-research", "acoustid+musicbrainz"}
            or any(marker in folded for marker in _NOT_ACT_ALBUM_MARKERS)
        ):
            marked.append((score, rank, proposal))
            continue
        target = next(
            (
                other_index
                for other_index, (_score, _rank, other) in enumerate(candidates)
                if other_index != index
                and any(_same_album_title(other.album, parent) for parent in parents)
                and _year_prefix(other.original_release_date or other.release_date) == year
                and not any(
                    marker in other.query_summary.casefold() for marker in _NOT_ACT_ALBUM_MARKERS
                )
                and _is_same_song_by(
                    other.title, other.artist, song=proposal.title, song_artist=proposal.artist
                )
            ),
            None,
        )
        if target is not None or _opened_parent_album_carries_song(
            recordings, parents, year, title=proposal.title, artist=proposal.artist
        ):
            if ALBUM_PART_MARKER not in proposal.query_summary:
                proposal = replace(
                    proposal, query_summary=_with_marker(proposal.query_summary, ALBUM_PART_MARKER)
                )
            if target is not None:
                alternatives[index] = target
        marked.append((score, rank, proposal))
    return _moved_below_alternatives(marked, alternatives, _EARLIER_ALBUM_RANK_PENALTY)


def _same_album_title(left: str | None, right: str | None) -> bool:
    """The same album title: case, accents, punctuation, "&"/"and" and a leading "The" aside
    (``album_title_key``), never a main title or a qualifier alone (0.7.31)."""

    return bool(left and right and album_title_key(left) == album_title_key(right))


def _opened_parent_album_carries_song(
    recordings: Sequence[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    parents: Sequence[str],
    year: int,
    *,
    title: str,
    artist: str,
) -> bool:
    """An opened recording of the song by the act sits on an album of one of these titles whose
    release group was first released in ``year``: the act's own album, not a collection
    (0.7.31)."""

    for recording, _cue, _hit, _score in recordings:
        if not _is_same_song_by(
            recording.title, recording.artist_credit, song=title, song_artist=artist
        ):
            continue
        for release in recording.releases:
            if (
                any(_same_album_title(release.release_group_title, parent) for parent in parents)
                and _year_prefix(release.release_group_first_release_date or release.date) == year
                and original_album_rank_bonus(release, recording_artist=recording.artist_credit)
                >= 0.10
            ):
                return True
    return False


def _tracklist_names_another_song(
    editions: Sequence[MusicBrainzEdition],
    release_id: str | None,
    recording_id: str | None,
    title: str | None,
) -> bool:
    """The release lists the proposal's recording only under another song's title (0.7.23).

    MusicBrainz links Nick Gilder's "Hot Child in the City" single edit to track 2 of the 1980
    album "Rock America", which the album's own tracklist titles "I've Got Your Number". The
    proposed edition decides when it carries the recording, otherwise every edition that does.
    A title that shares a word or most letters with the song (a medley, a subtitle, another
    spelling) still names it.
    """

    if not recording_id or not title:
        return False
    linked = [
        (edition.release_id, track)
        for edition in editions
        for track in edition.tracks
        if track.recording_id == recording_id
    ]
    own = [track for edition_id, track in linked if edition_id == release_id]
    tracks = own or [track for _edition_id, track in linked]
    song_words = _content_words(title)
    if not tracks or not song_words:
        return False
    for track in tracks:
        words = _content_words(track.title)
        if (
            not words
            or words & song_words
            or _titles_name_same_song(track.title, title)
            or _similarity(_without_variant(track.title), _without_variant(title)) >= 0.50
        ):
            return False
    return True


def _content_words(title: str) -> set[str]:
    """Title words other than articles and joiners; case, accents and apostrophes folded."""

    folded = fold_latin_diacritics(title).casefold()
    folded = re.sub("['\u2018\u2019`]", "", folded)
    return {
        word
        for word in re.sub(r"[^\w\s]", " ", folded).split()
        if len(word) >= 2 and word not in _TITLE_JOINING_WORDS
    }


def _retained_exact_fingerprint_proposals(
    inventory: InventoryRecord,
    historical: list[CandidateRecord],
) -> tuple[tuple[float, int, CandidateProposal], ...]:
    """Backward-compatible exact-source entry point for focused policy tests."""

    return _retained_fingerprint_proposals(
        inventory,
        historical,
        scope="source_snapshot",
    )


def _with_shareable_facts(inventory: InventoryRecord) -> InventoryRecord:
    """The record as research may ask about it (0.9.10): a tag that names a place on this
    computer, or an e-mail address, counts as empty."""

    if not any(
        value and is_private(value)
        for value in (inventory.title, inventory.artist, inventory.album, inventory.album_artist)
    ):
        return inventory
    return replace(
        inventory,
        title=song_fact(inventory.title),
        artist=song_fact(inventory.artist),
        album=song_fact(inventory.album),
        album_artist=song_fact(inventory.album_artist),
    )


def research_cues(
    inventory: InventoryRecord, *, trusted_tag_folders: Sequence[str] = ()
) -> tuple[TrackCue, ...]:
    """Derive conservative, ordered search cues from current tags and the filename.

    0.9.10: a file name alone is a cue only in the shape "Artist - Title"; a bare name
    ("My voice note.wav") is a title only beside an artist tag."""

    cues: list[TrackCue] = []
    explicit_identity = _shareable_filename_identity(inventory.path, preserve_variant=True)
    if explicit_identity is not None:
        raw_artist, raw_title = explicit_identity
        cues.append(TrackCue(raw_title, raw_artist, "filename"))
    current_tags_agree = explicit_identity is None
    if explicit_identity is not None and inventory.title and inventory.artist:
        assessment = assess_filename_proposal(
            inventory.path, title=inventory.title, artist=inventory.artist
        )
        current_tags_agree = assessment.agrees
        if assessment.state == "no_explicit_filename":
            # 0.9.2: "Pop - Hello" or "Hello - 1969" names no artist; the tags do.
            cues.clear()
    # Use only the same shareable facts as ordinary research. Retain the name as
    # evidence so the person can still compare conflicts in Review.
    if inventory.title and inventory.artist and trusted_folder(inventory.path, trusted_tag_folders):
        cues.insert(0, TrackCue(inventory.title.strip(), inventory.artist, "current tags"))
    if inventory.title and current_tags_agree:
        parsed_artist, parsed_title = _split_artist_title(inventory.title)
        if parsed_title:
            cues.append(TrackCue(parsed_title, inventory.artist or parsed_artist, "current tags"))
        else:
            cues.append(TrackCue(inventory.title.strip(), inventory.artist, "current tags"))
    if explicit_identity is None:
        stem = song_in_filename(filename_stem_without_copy_marker(inventory.path).replace("_", " "))
        file_artist, file_title = _split_artist_title(stem)
        if is_private(stem):
            pass
        elif file_title:
            cues.append(TrackCue(file_title, file_artist or inventory.artist, "filename"))
        elif stem and inventory.artist:
            cues.append(TrackCue(stem, inventory.artist, "filename"))

    expanded: list[TrackCue] = []
    seen: set[tuple[str, str]] = set()
    for cue in cues:
        variants = [cue]
        # MusicBrainz phrase search misses spelling and credit variants of the same song:
        # "Girls Just Wanna Have Fun" is catalogued as "Girls Just Want to Have Fun", "Orinoco
        # Flow (Sail Away)" as "Orinoco Flow", and "Santana Featuring Chad Kroeger" as a
        # "Santana feat. Chad Kroeger" credit.
        standard_title = _colloquial_title(cue.title)
        if standard_title != cue.title:
            variants.append(
                TrackCue(standard_title, cue.artist, f"{cue.source} with standard spelling")
            )
        plain_title = without_bracketed_genre(cue.title)
        if plain_title != cue.title:
            variants.append(TrackCue(plain_title, cue.artist, f"{cue.source} without the genre"))
        short_title = _without_alternate_title(_without_variant(cue.title))
        if short_title not in {cue.title, _without_variant(cue.title)}:
            variants.append(
                TrackCue(short_title, cue.artist, f"{cue.source} without alternate title")
            )
        primary = _primary_artist(cue.artist)
        if primary and primary != cue.artist:
            variants.append(TrackCue(cue.title, primary, f"{cue.source} primary artist"))
        lead = _lead_credited_artist(primary)
        if lead and lead != primary:
            # "Bing Crosby & Grace Kelly" is catalogued under Bing Crosby's recording (0.7.8).
            variants.append(TrackCue(cue.title, lead, f"{cue.source} lead credited artist"))
        base_title = _without_variant(cue.title)
        if base_title != cue.title:
            variants.append(
                TrackCue(base_title, cue.artist, f"{cue.source} without variant suffix")
            )
        if cue.artist:
            variants.append(TrackCue(cue.title, None, f"{cue.source} title-only fallback"))
            if base_title != cue.title:
                variants.append(
                    TrackCue(
                        base_title,
                        None,
                        f"{cue.source} without unreliable suffix, title-only fallback",
                    )
                )
        for variant in variants:
            key = (_normalize(variant.title), _normalize(variant.artist))
            if variant.title.strip() and key not in seen:
                seen.add(key)
                expanded.append(variant)
    return tuple(expanded[:8])


def _shareable_filename_identity(
    path: Path, *, preserve_variant: bool = False
) -> tuple[str, str] | None:
    identity = explicit_filename_identity(path, preserve_variant=preserve_variant)
    return None if identity is None or any(map(is_private, identity)) else identity


def _filename_identity_cue(inventory: InventoryRecord) -> TrackCue | None:
    """Return only an explicit artist-title filename cue for the last-resort proposal."""

    identity = _shareable_filename_identity(inventory.path)
    if identity is None:
        return None
    artist, title = identity
    return TrackCue(_without_variant(title), artist, "filename-only fallback")


def _filename_fallback_proposal(
    *,
    inventory: InventoryRecord,
    cue: TrackCue,
    hits: tuple[tuple[MusicBrainzSearchHit, TrackCue, float], ...],
    album_matches: tuple[WikidataOriginalAlbumMatch, ...],
    timestamp: datetime,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
) -> CandidateProposal:
    """Build one deliberately conservative, review-only filename identity proposal."""

    if cue.artist is None:
        raise ValueError("A filename fallback requires an explicit artist and title.")
    agreeing_hits = tuple(
        hit
        for hit, _search_cue, _preliminary in hits
        if _similarity(cue.title, hit.title) >= 0.80
        and _artist_similarity(cue.artist, hit.artist_credit) >= 0.80
    )
    local_seconds = _local_duration(inventory)
    reference_hit = max(
        agreeing_hits,
        key=lambda hit: (
            _duration_similarity(local_seconds, hit.duration_ms),
            hit.score,
            hit.recording_id,
        ),
        default=None,
    )
    duration_weight = (
        0.0
        if reference_hit is None
        else _duration_similarity(local_seconds, reference_hit.duration_ms)
    )
    duration_supported = bool(
        reference_hit is not None
        and reference_hit.duration_ms is not None
        and local_seconds is not None
        and not _duration_materially_conflicts(local_seconds, reference_hit.duration_ms)
    )
    album_match = _filename_album_match(cue, album_matches)
    confidence = 0.42
    if album_match is not None:
        confidence += 0.06
    if reference_hit is not None:
        confidence += 0.04
    if duration_supported:
        confidence += 0.14 * duration_weight
    confidence = min(0.72, confidence)
    retrieved_at = max(
        (
            timestamp,
            *(hit.retrieved_at for hit in agreeing_hits),
            *((album_match.retrieved_at,) if album_match is not None else ()),
        )
    )
    evidence: tuple[EvidenceItem, ...] = (
        EvidenceItem(
            source="Local filename",
            kind="filename_only_identity",
            supports=True,
            weight=0.42,
            summary=(
                f"Deep Research found no provider-backed identity that agreed with the explicit "
                f"artist-title cue. As a conservative last-resort "
                f'candidate, the filename was parsed as artist "{cue.artist}" and title '
                f'"{cue.title}"; this assumption requires human Review.'
            ),
            source_url=None,
            retrieved_at=retrieved_at,
        ),
    )
    if reference_hit is None or reference_hit.duration_ms is None or local_seconds is None:
        evidence += (
            EvidenceItem(
                source="Deep Research",
                kind="duration_reference_unavailable",
                supports=False,
                weight=0.0,
                summary=(
                    "No sufficiently agreeing provider result supplied a reference duration; "
                    "audio length could not corroborate the filename-only identity."
                ),
                source_url=None,
                retrieved_at=retrieved_at,
            ),
        )
    else:
        reference_seconds = reference_hit.duration_ms / 1000
        evidence += (
            EvidenceItem(
                source="MusicBrainz indexed search",
                kind="duration_integrity",
                supports=duration_supported,
                weight=duration_weight,
                summary=_with_header_duration_note(
                    duration_integrity_summary(local_seconds, reference_seconds), inventory
                ),
                source_url=(f"https://musicbrainz.org/recording/{reference_hit.recording_id}"),
                retrieved_at=reference_hit.retrieved_at,
            ),
        )
    if album_match is not None:
        evidence += (
            EvidenceItem(
                source="Wikidata",
                kind="original_album_web_search",
                supports=True,
                weight=0.82,
                summary=(
                    f'Structured web research associates "{cue.artist} - {cue.title}" with '
                    f'original album "{album_match.album}". The recording identity still comes '
                    "from the filename and requires human Review."
                ),
                source_url=album_match.source_url,
                retrieved_at=album_match.retrieved_at,
            ),
        )
    provider = (
        "Filename + duration · Deep Research fallback"
        if duration_supported
        else "Filename only · Deep Research fallback"
    )
    reference_url = (
        f"https://musicbrainz.org/recording/{reference_hit.recording_id}"
        if duration_supported and reference_hit is not None
        else (None if album_match is None else album_match.source_url)
    )
    return CandidateProposal(
        provider=provider,
        provider_recording_id=(
            reference_hit.recording_id if duration_supported and reference_hit is not None else None
        ),
        provider_release_id=None,
        title=cue.title,
        artist=artist_credit_for_policy(
            cue.artist,
            featured_artist_policy,
            featured_artist_join_style,
        ),
        album=None if album_match is None else album_match.album,
        release_group_id=(
            None if album_match is None else album_match.musicbrainz_release_group_id
        ),
        release_date=None if album_match is None else album_match.release_date,
        original_release_date=None if album_match is None else album_match.release_date,
        edition="Filename-derived identity · Review required",
        source_url=reference_url,
        confidence_score=confidence,
        recording_confidence_score=confidence,
        release_confidence_score=None if album_match is None else 0.55,
        rank=1,
        query_summary=(
            f"Deep Research completed {ORIGINAL_ALBUM_VERIFICATION_MARKER} and bounded recording "
            "searches did not establish an identity agreeing with the explicit filename. The "
            "proposed "
            "artist and title are a last-resort filename assumption"
            + (" corroborated by reference duration" if duration_supported else "")
            + (
                "; original-album fields come from structured web research"
                if album_match is not None
                else ""
            )
            + ". Human Review is mandatory; nothing is auto-applied."
        ),
        retrieved_at=retrieved_at,
        evidence=evidence,
        genre=select_preferred_genre(
            album_genres=(None if album_match is None else album_match.genre,),
        ).value,
        composer=None if album_match is None else album_match.composer,
        producer=None if album_match is None else album_match.producer,
        publisher=None if album_match is None else album_match.publisher,
    )


_CATALOG_FALLBACK_DURATION_SECONDS = 3.0
_CATALOG_SINGLE_KINDS = frozenset({"single", "ep"})


def _catalog_fallback_proposal(
    *,
    inventory: InventoryRecord,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
    timestamp: datetime,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
) -> CandidateProposal | None:
    """A review-only album proposal from the catalogs alone (0.7.8).

    Used when MusicBrainz produced no proposal. The catalog song must name the file's own
    title and artist, must not contradict the audio length by more than three seconds, and
    must be confirmed either by that length or by a second catalog naming the same album.
    Albums rank ahead of singles and EPs (a single later collected on an album takes the
    album), then the earliest date wins.
    """

    local_seconds = _local_duration(inventory)
    usable: list[tuple[WikidataOriginalAlbumMatch, bool]] = []
    for match in matches:
        if (
            looks_like_compilation_title(match.album)
            or _normalize(match.artist) in _GENERIC_ARTISTS
            or not _research_identity_agrees(inventory, title=match.title, artist=match.artist)
        ):
            continue
        if (
            match.duration_ms
            and local_seconds
            and abs(local_seconds - match.duration_ms / 1000) > _CATALOG_FALLBACK_DURATION_SECONDS
        ):
            continue
        usable.append((match, bool(match.duration_ms and local_seconds)))
    if not usable:
        return None
    providers_by_album: dict[str, set[str]] = {}
    timed_albums: set[str] = set()
    for match, timed in usable:
        album_key = _normalize(match.album)
        providers_by_album.setdefault(album_key, set()).add(match.provider_key)
        if timed:
            timed_albums.add(album_key)
    confirmed = [
        match
        for match, _timed in usable
        if _normalize(match.album) in timed_albums
        or len(providers_by_album[_normalize(match.album)]) >= 2
    ]
    if not confirmed:
        return None
    chosen = min(
        confirmed,
        key=lambda match: (
            (match.album_kind or "").casefold() in _CATALOG_SINGLE_KINDS,
            match.release_date or "9999-99-99",
            match.album.casefold(),
        ),
    )
    album_key = _normalize(chosen.album)
    catalogs = sorted(
        {match.provider_name for match, _timed in usable if _normalize(match.album) == album_key}
    )
    duration_supported = album_key in timed_albums
    confidence = (
        0.50 + (0.06 if len(catalogs) >= 2 else 0.0) + (0.06 if duration_supported else 0.0)
    )
    retrieved_at = max((timestamp, *(match.retrieved_at for match, _timed in usable)))
    evidence: tuple[EvidenceItem, ...] = (
        EvidenceItem(
            source=", ".join(catalogs),
            kind="original_album_web_search",
            supports=True,
            weight=0.6,
            summary=(
                f'{" and ".join(catalogs)} list "{chosen.artist} - {chosen.title}" on '
                f'"{chosen.album}"'
                + (f" ({chosen.release_date[:4]})" if chosen.release_date else "")
                + ". MusicBrainz research found no matching recording, so this album "
                "proposal rests on the catalogs alone and requires human Review."
            ),
            source_url=chosen.source_url,
            retrieved_at=retrieved_at,
        ),
    )
    if duration_supported and chosen.duration_ms and local_seconds:
        evidence += (
            EvidenceItem(
                source=chosen.provider_name,
                kind="duration_integrity",
                supports=True,
                weight=0.6,
                summary=_with_header_duration_note(
                    duration_integrity_summary(local_seconds, chosen.duration_ms / 1000),
                    inventory,
                ),
                source_url=chosen.source_url,
                retrieved_at=chosen.retrieved_at,
            ),
        )
    discogs_track = _discogs_tracklist_corroboration(
        (match for match, timed in usable if timed), chosen, local_seconds
    )
    if discogs_track is not None and discogs_track.duration_ms and local_seconds:
        evidence += (
            EvidenceItem(
                source=discogs_track.provider_name,
                kind="discogs_master_tracklist",
                supports=True,
                weight=0.7,
                summary=(
                    f'Discogs album master "{discogs_track.album}"'
                    + (f" ({discogs_track.release_date[:4]})" if discogs_track.release_date else "")
                    + f' by {discogs_track.artist} lists "{discogs_track.title}" on its own '
                    f"main-release tracklist at {discogs_track.duration_ms / 1000:.0f} s; the "
                    f"file is {local_seconds:.1f} s. This corroborates the catalog-only album "
                    "for Review; it is not MusicBrainz recording proof."
                ),
                source_url=discogs_track.source_url,
                retrieved_at=discogs_track.retrieved_at,
            ),
        )
    return CandidateProposal(
        provider=CATALOG_ONLY_PROVIDER,
        provider_recording_id=None,
        provider_release_id=None,
        title=chosen.title,
        artist=artist_credit_for_policy(
            chosen.artist, featured_artist_policy, featured_artist_join_style
        ),
        album=chosen.album,
        release_group_id=chosen.musicbrainz_release_group_id,
        release_date=chosen.release_date,
        original_release_date=chosen.release_date,
        edition=(
            "Catalog-only album · Discogs tracklist confirms · Review required"
            if discogs_track is not None
            else "Catalog-only album · Review required"
        ),
        source_url=chosen.source_url,
        confidence_score=confidence,
        recording_confidence_score=confidence,
        release_confidence_score=0.45,
        rank=1,
        query_summary=(
            f"Deep Research completed {ORIGINAL_ALBUM_VERIFICATION_MARKER}; {CATALOG_ONLY_MARKER}: "
            f"no MusicBrainz recording matched, and {', '.join(catalogs)} name the album"
            + (" with an agreeing track length" if duration_supported else "")
            + (
                f"; {DISCOGS_TRACKLIST_CORROBORATION_MARKER}: the album's Discogs master lists "
                "the song on its own tracklist within 3 s of the file"
                if discogs_track is not None
                else ""
            )
            + ". Human Review is mandatory; nothing is auto-applied."
        ),
        retrieved_at=retrieved_at,
        evidence=evidence,
        genre=select_preferred_genre(album_genres=(chosen.genre,)).value,
        composer=chosen.composer,
        producer=chosen.producer,
        publisher=chosen.publisher,
    )


def _discogs_tracklist_corroboration(
    timed_matches: Iterable[WikidataOriginalAlbumMatch],
    chosen: WikidataOriginalAlbumMatch,
    local_seconds: float | None,
) -> WikidataOriginalAlbumMatch | None:
    """The Discogs album master that lists the song at the file's length (0.7.17).

    It must be the chosen album (same title), an album master credited to the same artist,
    and its own main-release tracklist must name the song (``collection_verified``) with a
    length within the catalog-only tolerance of the file. Informational: catalog-only
    proposals stay review-only.
    """

    if local_seconds is None:
        return None
    return next(
        (
            match
            for match in timed_matches
            if match.provider_key == "discogs"
            and match.collection_verified
            and match.song_entity_id.startswith("discogs-master-track-")
            and (match.album_kind or "").casefold() == "album"
            and _normalize(match.album) == _normalize(chosen.album)
            and _artist_similarity(match.artist, chosen.artist) >= 0.90
            and match.duration_ms is not None
            and abs(local_seconds - match.duration_ms / 1000) <= _CATALOG_FALLBACK_DURATION_SECONDS
        ),
        None,
    )


def _filename_album_match(
    cue: TrackCue,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
) -> WikidataOriginalAlbumMatch | None:
    if cue.artist is None:
        return None
    eligible = tuple(
        match
        for match in matches
        if _similarity(cue.title, match.title) >= 0.90
        and _artist_similarity(cue.artist, match.artist) >= 0.90
        and (match.provider_key != "wikidata" or match.performer_album_verified)
    )
    return min(
        eligible,
        key=lambda match: (match.release_date or "9999", match.album_entity_id),
        default=None,
    )


def _split_artist_title(value: str) -> tuple[str | None, str | None]:
    for separator in (" - ", " \N{EN DASH} ", " \N{EM DASH} "):
        if separator in value:
            artist, title = value.split(separator, 1)
            if artist.strip() and title.strip():
                return artist.strip(), title.strip()
    return None, None


def _without_variant(title: str) -> str:
    year_match = _BRACKETED_YEAR.search(title)
    if year_match:
        return title[: year_match.start()].strip()
    match = _BRACKETED_VARIANT.search(title)
    if match and any(word in match.group(1).casefold() for word in _VARIANT_WORDS):
        return title[: match.start()].strip()
    return title


def _deep_score(
    inventory: InventoryRecord,
    cue: TrackCue,
    hit: MusicBrainzSearchHit,
) -> float:
    title = _similarity(cue.title, hit.title)
    duration = _duration_similarity(_local_duration(inventory), hit.duration_ms)
    if cue.artist:
        artist = _artist_similarity(cue.artist, hit.artist_credit)
        return min(0.99, 0.35 * title + 0.30 * artist + 0.20 * duration + 0.15 * hit.score)
    return min(0.95, 0.50 * title + 0.30 * duration + 0.20 * hit.score)


def _adaptive_identity_budget_satisfied(
    inventory: InventoryRecord,
    cue: TrackCue,
    hit: MusicBrainzSearchHit,
    *,
    threshold: float,
) -> bool:
    """Stop relaxed identity searches only when identity and album evidence are already strong.

    A precise artist/title/duration match can still be a compilation credit that hides the
    recording's original group (for example, a vocalist credited alone on a collection).  An
    existing, non-collection album therefore remains a required fifth signal before the title-
    only query is skipped.  Tracks whose album is missing or collection-like keep the wider
    search budget so performance work cannot regress original-album accuracy.
    """

    current_album = (inventory.album or "").strip()
    if (
        cue.artist is None
        or not current_album
        or looks_like_compilation_title(current_album)
        or _deep_score(inventory, cue, hit) < threshold
    ):
        return False
    filename = assess_filename_proposal(
        inventory.path,
        title=hit.title,
        artist=hit.artist_credit,
    )
    return bool(
        filename.state in {"agrees", "no_explicit_filename"}
        and _similarity(cue.title, hit.title) >= 0.94
        and _artist_similarity(cue.artist, hit.artist_credit) >= 0.90
        and _duration_similarity(_local_duration(inventory), hit.duration_ms) >= 0.90
        and hit.score >= 0.85
    )


# 0.7.79 (roadmap 24): the performer the credit model credits the researched file with, per
# thread: (inventory record ID, performer). Set when the fingerprint names one performer of a
# composer-credited file (``_performer_leads``), cleared at every track's start and end.
_CREDITED_PERFORMER = threading.local()
# 0.7.91 (ruling bb): (inventory record ID, the file's real path) while research follows a
# machine-renamed file's tags under a name built from them; set and cleared per track.
_SOURCE_PATH = threading.local()


def _exact_edition_source_is_current(path: Path, before: os.stat_result) -> bool:
    after = path.lstat()
    return (
        stat.S_ISREG(after.st_mode)
        and not (getattr(after, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        and os.path.samestat(before, after)
        and (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        == (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
    )


def _source_path(inventory: InventoryRecord) -> Path:
    """The file's real path (0.7.91, ruling bb: research may name the file by its tags)."""

    value = getattr(_SOURCE_PATH, "value", None)
    if value is not None and value[0] == getattr(inventory, "id", None):
        return cast(Path, value[1])
    return inventory.path


# 0.7.91 (ruling bb): a chart folder ("Billboard Hot 100 2006", "Top 40 Hits 1985").
_CHART_FOLDER = re.compile(
    r"\b(billboard|hot\s*100|top\s*(?:10|20|40|50|100|200|500)|charts?|hits|year[\s-]*end|"
    r"number\s+ones?|#1s?)\b",
    re.IGNORECASE,
)
_FOLDER_YEAR = re.compile(r"\b(19[0-9]{2}|20[0-9]{2})\b")


def _folder_names_tags(inventory: InventoryRecord) -> bool:
    """A folder of the file names the tags' song: its two nearest folders contain the tags' title,
    act or album, or one is a chart folder of the tags' year (0.7.91, ruling bb)."""

    folders = [part for part in inventory.path.parent.parts[-2:] if part]
    keys = [
        _normalize(value)
        for value in (inventory.title, inventory.artist, inventory.album)
        if value and len(_normalize(value)) >= 4
    ]
    year = _inventory_source_year(inventory)
    for folder in folders:
        folded = _normalize(folder)
        if any(key in folded for key in keys):
            return True
        if (
            year is not None
            and str(year) in _FOLDER_YEAR.findall(folder)
            and _CHART_FOLDER.search(folder)
        ):
            return True
    return False


def _credited_performer_agrees(inventory: InventoryRecord, *, title: str, artist: str) -> bool:
    """The (title, artist) is the performer's recording of the file's song (0.7.79)."""

    value = getattr(_CREDITED_PERFORMER, "value", None)
    if value is None or value[0] != getattr(inventory, "id", None):
        return False
    return bool(
        names_song(title, inventory.title)
        and _artist_similarity(_primary_artist(artist), _primary_artist(value[1])) >= 0.85
    )


def _research_identity_agrees(inventory: InventoryRecord, *, title: str, artist: str) -> bool:
    """Prioritize a named local identity, without granting recording/release authority.

    A title-only cover can carry a primary-Album search hint while the named
    performer's fragmented recording does not. Inspect the agreeing performer
    before spending the bounded dossier budget on that hint. Recheck the canonical
    dossier before early stop; a search credit alone is insufficient. Other artists
    remain available when these dossiers cannot resolve an original album.

    0.7.79: a composer-credited file's identity is the performer its fingerprint names
    (``_credited_performer_agrees``).
    """
    if _credited_performer_agrees(inventory, title=title, artist=artist):
        return True
    filename = assess_filename_proposal(inventory.path, title=title, artist=artist)
    if filename.state != "no_explicit_filename":
        return filename.agrees
    if _normalize(inventory.artist) in _GENERIC_ARTISTS:
        return False
    return bool(
        inventory.title
        and max(
            _similarity(inventory.title, title),
            # "Orinoco Flow (Sail Away)" names the same song as MusicBrainz's "Orinoco Flow".
            _similarity(_without_alternate_title(inventory.title), _without_alternate_title(title)),
        )
        >= 0.90
        and _artist_similarity(inventory.artist, artist) >= 0.90
    )


_GENERIC_ARTISTS = frozenset(
    {"", "unknown", "unknown artist", "various", "various artist", "various artists"}
)


def _filename_hit_priority(
    inventory: InventoryRecord,
    hit: MusicBrainzSearchHit,
) -> int:
    """Rank explicit filename agreement ahead of possibly stale embedded tag cues."""

    state = assess_filename_proposal(
        inventory.path,
        title=hit.title,
        artist=hit.artist_credit,
    ).state
    return {
        "agrees": 0,
        "no_explicit_filename": 0,
        "artist_conflict": 1,
        "title_conflict": 2,
        "title_and_artist_conflict": 3,
    }[state]


def _deep_evidence(
    inventory: InventoryRecord,
    cue: TrackCue,
    hit: MusicBrainzSearchHit,
    recording: MusicBrainzRecording,
    preliminary: float,
) -> tuple[float, tuple[EvidenceItem, ...]]:
    score = _deep_score(inventory, cue, hit)
    retrieved_at = max(hit.retrieved_at, recording.retrieved_at)
    reference_seconds = None if recording.duration_ms is None else recording.duration_ms / 1000
    local_seconds = _local_duration(inventory)
    duration_delta = (
        None
        if reference_seconds is None or local_seconds is None
        else local_seconds - reference_seconds
    )
    variant = _variant_label(recording.title)
    if duration_delta is None or reference_seconds is None:
        duration_summary = (
            "No provider duration was available; duration could not strengthen this match."
        )
        duration_supports = False
        duration_weight = 0.0
    else:
        measured_seconds = cast(float, local_seconds)
        reference_duration_ms = cast(int, recording.duration_ms)
        duration_supports = not _duration_materially_conflicts(
            measured_seconds, reference_duration_ms
        )
        duration_weight = _duration_similarity(measured_seconds, reference_duration_ms)
        duration_summary = _with_header_duration_note(
            duration_integrity_summary(
                measured_seconds,
                reference_seconds,
                reference_label="expected",
            )
            + (f" Recording is labeled as {variant}." if variant else ""),
            inventory,
        )
    evidence: tuple[EvidenceItem, ...] = (
        EvidenceItem(
            source="Local filename and tags",
            kind="deep_research_cue",
            supports=True,
            weight=min(1.0, preliminary),
            summary=(
                f'Parsed {cue.source} as artist "{cue.artist or "unknown"}" '
                f'and title "{cue.title}".'
            ),
            source_url=None,
            retrieved_at=retrieved_at,
        ),
        EvidenceItem(
            source="MusicBrainz",
            kind="recording_search",
            supports=True,
            weight=hit.score,
            summary=(
                f"Indexed recording search score {hit.score:.2f}; canonical result is "
                f'"{recording.artist_credit} - {recording.title}".'
            ),
            source_url=f"https://musicbrainz.org/recording/{recording.recording_id}",
            retrieved_at=retrieved_at,
        ),
        EvidenceItem(
            source="MusicBrainz",
            kind="duration_integrity",
            supports=duration_supports,
            weight=duration_weight,
            summary=duration_summary,
            source_url=f"https://musicbrainz.org/recording/{recording.recording_id}",
            retrieved_at=retrieved_at,
        ),
    )
    local_artist = (
        cue.artist
        or inventory.artist
        or next((value.artist for value in research_cues(inventory) if value.artist), None)
    )
    if local_artist and _artist_similarity(local_artist, recording.artist_credit) < 0.45:
        evidence += (
            EvidenceItem(
                source="Local filename and tags",
                kind="artist_identity_conflict",
                supports=False,
                weight=0.85,
                summary=(
                    f'Local evidence names "{local_artist}", but the duration-checked canonical '
                    f'recording is credited to "{recording.artist_credit}". The resolved artist '
                    "drives original-album research, but this correction requires human review."
                ),
                source_url=f"https://musicbrainz.org/recording/{recording.recording_id}",
                retrieved_at=retrieved_at,
            ),
        )
    return score, evidence


def _variant_label(title: str) -> str | None:
    lowered = title.casefold()
    return next((word for word in _VARIANT_WORDS if word in lowered), None)


def _matching_album_web_result(
    *,
    recording: MusicBrainzRecording,
    release: object | None,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
) -> WikidataOriginalAlbumMatch | None:
    identity_matches = tuple(
        match
        for match in matches
        if (
            _similarity(recording.title, match.title) >= 0.90
            or _compact_title(recording.title) == _compact_title(match.title)
        )
        and _artist_similarity(recording.artist_credit, match.artist) >= 0.90
        and not looks_like_compilation_title(match.album)
        # Raw Single/EP search results are chronology hints, not Album evidence. Even a
        # matching name or ID cannot bypass the explicit primary-Album classification step.
        and match.provider_key != "musicbrainz-single"
        and (match.provider_key != "wikidata" or match.performer_album_verified)
    )
    if not identity_matches:
        return None
    # Structured catalogs can return the same recording on dozens of later collections.
    # Their response order is not an original-release signal, so prefer the earliest sourced
    # album relationship. A MusicBrainz release-group link remains the strongest tie-breaker.
    identity_matches = tuple(
        sorted(
            identity_matches,
            # 0.7.17: for a MusicBrainz release, an independent catalog (Apple, verified
            # Wikidata) corroborates before any edition preference; an exactly titled Discogs
            # master used to outrank an edition-suffixed Apple collection and cost the proposal
            # its independent catalog evidence. Edition penalties still order the rest.
            key=lambda match: (
                (0 if _is_independent_album_catalog(match) else 1) if release is not None else 0,
                _album_edition_penalty(match.album),
                0 if match.provider_key == "musicbrainz" else 1,
                match.release_date or "9999-99-99",
                0 if match.musicbrainz_release_group_id is not None else 1,
                match.album.casefold(),
                match.album_entity_id,
            ),
        )
    )
    if release is None:
        first = identity_matches[0]
        # A store's backdated collection date must not hide an explicit originating-album
        # statement for the same album. This does not select a different named release.
        return next(
            (
                match
                for match in identity_matches
                if _has_originating_studio_relationship(match)
                and _album_titles_equivalent_for_original_release(match.album, first.album)
            ),
            first,
        )
    release_group_id = getattr(release, "release_group_id", None)
    release_album = getattr(release, "release_group_title", None) or getattr(release, "title", None)
    return next(
        (
            match
            for match in identity_matches
            if (
                match.musicbrainz_release_group_id is None
                or release_group_id is None
                or match.musicbrainz_release_group_id == release_group_id
            )
            and (
                (
                    match.musicbrainz_release_group_id is not None
                    and match.musicbrainz_release_group_id == release_group_id
                )
                or _album_titles_equivalent_for_original_release(match.album, release_album)
            )
        ),
        None,
    )


def _album_match_has_direct_original_release(
    match: WikidataOriginalAlbumMatch,
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
    tracklist_proof: Callable[[MusicBrainzRecording, MusicBrainzRelease], bool] | None = None,
) -> bool:
    """Avoid an extra classification lookup when fetched chronology already proves the album."""

    return any(
        original_album_rank_bonus(
            release,
            recording_artist=recording.artist_credit,
        )
        >= 0.10
        and is_chronologically_plausible_original_album(
            release,
            releases=recording.releases,
            recording_artist=recording.artist_credit,
            # The catalog under test may itself prove the song on the original album (a
            # remaster filed only on a reissue); without this the match was sent to an extra
            # classification lookup and dropped, which also hid the proof from the proposal.
            song_on_original_album_proven=(
                _release_has_originating_album_proof(recording, release, (match,))
                or (tracklist_proof is not None and tracklist_proof(recording, release))
            ),
        )
        and _matching_album_web_result(
            recording=recording,
            release=release,
            matches=(match,),
        )
        is not None
        for recording, _cue, _hit, _score in recordings
        for release in recording.releases
    )


def _album_edition_penalty(album: str) -> int:
    normalized = _normalize(album)
    return int(
        any(
            marker in normalized
            for marker in ("deluxe", "expanded", "anniversary", "remaster", "special edition")
        )
    )


_BRACKETED_ALBUM_EDITION_SUFFIX = re.compile(
    r"\s*[\(\[\{]\s*(?:\d{2,4}(?:st|nd|rd|th)?\s+)?(?:"
    r"re[- ]?master(?:ed)?(?:\s+edition)?|deluxe(?:\s+edition)?|"
    r"expanded(?:\s+edition)?|anniversary(?:\s+edition)?|special\s+edition|"
    r"(?:uk|us)\s+version"
    r")(?:\s+\d{2,4})?\s*[\)\]\}]\s*$",
    re.IGNORECASE,
)
_UNBRACKETED_ALBUM_EDITION_SUFFIX = re.compile(
    r"\s*(?:[-\u2013\u2014:]\s*)?(?:\d{2,4}(?:st|nd|rd|th)?\s+)?(?:"
    r"re[- ]?master(?:ed)?(?:\s+edition)?|deluxe\s+edition|"
    r"expanded\s+edition|anniversary\s+edition|special\s+edition|(?:uk|us)\s+version"
    r")(?:\s+\d{2,4})?\s*$",
    re.IGNORECASE,
)


def _album_title_for_original_release_match(album: str | None) -> str:
    """Remove only a recognized trailing edition qualifier for identity matching."""

    value = (album or "").strip()
    if not value:
        return ""
    for pattern in (_BRACKETED_ALBUM_EDITION_SUFFIX, _UNBRACKETED_ALBUM_EDITION_SUFFIX):
        stripped = pattern.sub("", value).strip()
        if stripped and stripped != value:
            return _normalize(stripped)
    return _normalize(value)


def _album_display_title_without_edition(album: str) -> str:
    """Preserve display casing while removing a recognized reissue-edition suffix."""

    value = album.strip()
    for pattern in (_BRACKETED_ALBUM_EDITION_SUFFIX, _UNBRACKETED_ALBUM_EDITION_SUFFIX):
        stripped = pattern.sub("", value).strip()
        if stripped and stripped != value:
            return stripped
    return value


def _album_titles_equivalent_for_original_release(left: str | None, right: str | None) -> bool:
    """Treat a catalog edition suffix as the same album, while retaining canonical metadata."""

    left_identity = _album_title_for_original_release_match(left)
    right_identity = _album_title_for_original_release_match(right)
    return bool(
        left_identity
        and right_identity
        and (left_identity == right_identity or _similarity(left_identity, right_identity) >= 0.92)
    )


# Catalogs that only widen the search (0.7.8): they never stop relaxed queries early, never
# stand in for the MusicBrainz release-group fallback, and never prove an album for Full Auto.
_SEARCH_ONLY_CATALOGS = frozenset({"deezer", "discogs"})


# ---- Catalog answers and when Discogs is asked (P7, 0.7.17) ------------------------------

_Classification = tuple[
    MusicBrainzReleaseGroupClassification | None,
    Literal["failed_retryable", "failed_terminal"] | None,
]


@dataclass(slots=True)
class _CatalogCueSearch:
    """One album cue's catalog answer: its matches, or the error that stood in for them."""

    cue: TrackCue
    job: ProviderLookupJobRecord | None
    matches: tuple[WikidataOriginalAlbumMatch, ...] = ()
    error: ProviderHttpError | ProviderResponseError | ValueError | None = None


@dataclass(frozen=True, slots=True)
class _Resolution:
    """Proposals from one set of catalog answers, and what could still let Discogs matter."""

    proposals: tuple[CandidateProposal, ...]
    provider_state: str
    summary: str
    progress: tuple[str, ...]
    web_failures: int
    fallback_used: bool
    filename_disagrees: bool
    provider_unavailable: bool = False
    # When each opened recording was first released, for the later-album bonus-track rule.
    song_first_releases: tuple[tuple[str, str, int], ...] = ()
    # 0.7.26: (recording ID, its act's MusicBrainz artist ID), for the hits-collection rule.
    act_ids: tuple[tuple[str, str], ...] = ()
    # 0.7.73 (ruling a): the song's VA originals, should the leading album be a bonus track.
    bonus_alternatives: tuple[CandidateProposal, ...] = ()
    # 0.7.79 (part A): the catalog answers the proposals were ranked with, for the accuracy
    # engine's own ranking of the file's version (``_with_accuracy_engine``).
    album_matches: tuple[WikidataOriginalAlbumMatch, ...] = ()
    catalog_song_albums: tuple[WikidataOriginalAlbumMatch, ...] = ()
    catalogs_consulted: bool = False
    # 0.7.79 (roadmap 23): the Discogs catalog's answers, for the Discogs release proof.
    discogs_matches: tuple[WikidataOriginalAlbumMatch, ...] = ()
    # 0.7.84 (ruling p): every release of the opened recordings, for an edition-only song.
    song_releases: tuple[tuple[str, str, str, MusicBrainzRelease], ...] = ()


def _unique_album_matches(
    matches: Iterable[WikidataOriginalAlbumMatch],
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    """One match per catalog song and album, leaving out compilation titles."""

    return tuple(
        {
            (match.song_entity_id, match.album_entity_id): match
            for match in matches
            if not looks_like_compilation_title(match.album)
        }.values()
    )


def _unique_catalog_results(
    matches: Iterable[WikidataOriginalAlbumMatch],
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    """Drop a catalog's repeated song/album answers, as the combined catalog search does."""

    seen: set[tuple[str, str, str, str]] = set()
    unique: list[WikidataOriginalAlbumMatch] = []
    for match in matches:
        key = (
            match.provider_key,
            match.title.casefold(),
            match.artist.casefold(),
            match.album.casefold(),
        )
        if key not in seen:
            seen.add(key)
            unique.append(match)
    return tuple(unique)


def _merged_catalog_answer(
    established: _CatalogCueSearch, discogs: _CatalogCueSearch | None
) -> tuple[
    tuple[WikidataOriginalAlbumMatch, ...],
    ProviderHttpError | ProviderResponseError | ValueError | None,
]:
    """Every catalog's answer for one cue under the combined search's failure rule.

    An unavailable catalog fails the cue only when no catalog returned a match, and a
    retryable HTTP failure is reported ahead of any other (``CombinedOriginalAlbumGateway``).
    """

    matches = established.matches + (() if discogs is None else discogs.matches)
    errors = [
        error
        for error in (established.error, None if discogs is None else discogs.error)
        if error is not None
    ]
    if matches or not errors:
        return matches, None
    return (), next(
        (error for error in errors if isinstance(error, ProviderHttpError) and error.retryable),
        errors[0],
    )


def _catalog_failure_kind(
    error: ProviderHttpError | ProviderResponseError | ValueError,
) -> Literal["failed_retryable", "failed_terminal"]:
    return (
        "failed_retryable"
        if isinstance(error, ProviderHttpError) and error.retryable
        else "failed_terminal"
    )


# A top proposal carrying any of these still has a question Discogs can answer or sharpen: a
# date, a debut or single policy, a version or edition doubt, a web-only or catalog-only album,
# or evidence reused from an earlier run.
_DISCOGS_MAY_MATTER_MARKERS = tuple(
    marker.casefold()
    for marker in (
        CATALOG_DATE_CONFLICT_MARKER,
        CATALOG_DATE_CONSENSUS_MARKER,
        UNCORROBORATED_DATE_PRECISION_MARKER,
        UNDATED_EDITION_MARKER,
        EARLIER_COMPILATION_DEBUT_MARKER,
        SOURCE_COMPILATION_DEBUT_MARKER,
        SOUNDTRACK_DEBUT_MARKER,
        SOUNDTRACK_BEFORE_SINGLE_MARKER,
        VA_ORIGINAL_MARKER,
        ORIGINAL_SINGLE_MARKER,
        SINGLE_MUCH_LATER_ALBUM_MARKER,
        EDIT_ERA_UNPROVEN_MARKER,
        FINGERPRINT_DISAGREES_MARKER,
        CATALOG_ALBUM_PREDATES_RECORDING_MARKER,
        REISSUE_SERIES_EDITION_MARKER,
        LATER_REMAKE_MARKER,
        LIVE_SOURCE_MARKER,
        REMIX_SOURCE_MARKER,
        POSTDATES_SOURCE_MARKER,
        CATALOG_ONLY_MARKER,
        "original-album reference duration differs",
        "retained canonical primary album release context",
    )
)


def _discogs_may_add_proof(resolution: _Resolution) -> bool:
    """Whether asking Discogs could still change this track's research (P7, 0.7.17).

    Discogs is skipped only when the top proposal is proven without it: a MusicBrainz release
    of the artist's album that an independent catalog corroborates with an exact original-year
    track of the file's length (or the Wikidata + Apple independent studio-album proof), with
    no date, debut, single, version or edition question left. A Discogs answer cannot add an
    evidence-tier marker to such a proposal. Everything else asks Discogs exactly as before:
    no proposal or a fallback proposal, a failed catalog search, proposals that contradict the
    filename, web-only albums, singles, soundtrack or compilation debuts and date conflicts.
    """

    if (
        not resolution.proposals
        or resolution.web_failures
        or resolution.fallback_used
        or resolution.filename_disagrees
    ):
        return True
    # Research rank 1 and the proposal the Review queue (and Full Auto) shows first, which the
    # queue orders by confidence plus a release bonus, must both be proven.
    queue_top = min(
        resolution.proposals,
        key=lambda proposal: (-_review_queue_score(proposal), proposal.rank),
    )
    return not (
        _proven_without_discogs(resolution.proposals[0]) and _proven_without_discogs(queue_top)
    )


def _review_queue_score(proposal: CandidateProposal) -> float:
    """The Review queue's ordering score (``IdentificationReviewRepository``)."""

    release = proposal.release_confidence_score
    bonus = 0.14 if release is not None and release >= 0.48 else 0.0
    if not bonus and release is not None and release >= 0.44:
        bonus = 0.10
    return proposal.confidence_score + bonus


def _proven_without_discogs(proposal: CandidateProposal) -> bool:
    summary = proposal.query_summary.casefold()
    if any(marker in summary for marker in _DISCOGS_MAY_MATTER_MARKERS):
        return False
    if proposal.provider == "independent-original-album":
        return "independent studio album proof v1" in summary
    return bool(
        proposal.provider == "musicbrainz-deep-research"
        and proposal.album
        and proposal.provider_release_id
        and proposal.release_group_id
        and "independent structured catalog evidence" in summary
        and EXACT_CATALOG_TRACK_MARKER.casefold() in summary
        and EXACT_CATALOG_VERSION_MARKER.casefold() in summary
    )


def _established_catalogs(
    matches: tuple[WikidataOriginalAlbumMatch, ...],
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    return tuple(match for match in matches if match.provider_key not in _SEARCH_ONLY_CATALOGS)


def _album_catalog_result_is_decisive(
    matches: tuple[WikidataOriginalAlbumMatch, ...], cue: TrackCue
) -> bool:
    """Stop relaxed album queries after an exact, dated, non-compilation result."""

    if cue.artist is None:
        return False
    return any(
        bool(match.release_date)
        and not looks_like_compilation_title(match.album)
        and _similarity(match.title, cue.title) >= 0.96
        and _artist_similarity(match.artist, cue.artist) >= 0.90
        for match in matches
    )


def _independent_album_group_is_sufficient(
    matches: list[WikidataOriginalAlbumMatch],
) -> bool:
    """Keep exact, dated track-to-album proof when MusicBrainz classification is offline."""

    return bool(
        matches
        and all(
            match.provider_key in {"itunes", "wikidata"}
            and (match.provider_key != "wikidata" or match.performer_album_verified)
            and bool(match.release_date)
            and not looks_like_compilation_title(match.album)
            for match in matches
        )
    )


def _album_matches_need_exact_release_fallback(
    matches: tuple[WikidataOriginalAlbumMatch, ...],
    recordings: list[tuple[MusicBrainzRecording, TrackCue, MusicBrainzSearchHit, float]],
) -> bool:
    if not matches:
        return True
    for match in matches:
        if any(
            release.release_group_id == match.musicbrainz_release_group_id
            and (release.primary_type or "").casefold() in {"single", "ep"}
            and _similarity(match.album, recording.title) < 0.90
            for recording, _cue, _hit, _score in recordings
            for release in recording.releases
        ):
            # A later, separately named EP is valid catalogue evidence, but it does not prove
            # that the recording debuted there. Search for an exact song-titled Single/EP
            # before treating that package as the original release.
            return True
    match_years = [
        year for match in matches if (year := _year_prefix(match.release_date)) is not None
    ]
    context_years = [
        year
        for recording, _cue, _hit, _score in recordings
        for release in recording.releases
        if (year := _year_prefix(release.release_group_first_release_date or release.date))
        is not None
    ]
    return bool(match_years and context_years and min(match_years) > min(context_years) + 5)


def _year_prefix(value: str | None) -> int | None:
    if value is None or len(value) < 4 or not value[:4].isdigit():
        return None
    year = int(value[:4])
    return year if 1000 <= year <= 9999 else None


def _is_independent_album_catalog(match: WikidataOriginalAlbumMatch) -> bool:
    """Only separately governed structured catalogs corroborate MusicBrainz independently."""

    return match.provider_key == "itunes" or (
        match.provider_key == "wikidata" and match.performer_album_verified
    )


def _release_has_originating_album_proof(
    recording: MusicBrainzRecording,
    release: object,
    matches: tuple[WikidataOriginalAlbumMatch, ...],
) -> bool:
    """Whether a structured originating-studio statement ties this song to the release.

    Store inclusion is not proof: Apple backdates expanded collections to the original date,
    sometimes without an edition suffix, so their bonus tracks look original.
    """

    return any(
        _has_originating_studio_relationship(match)
        and _matching_album_web_result(recording=recording, release=release, matches=(match,))
        is not None
        for match in matches
    )


def _has_originating_studio_relationship(match: WikidataOriginalAlbumMatch) -> bool:
    """Wikidata P13602 plus studio type is stronger than store track inclusion.

    Apple collection verification and MusicBrainz album classification establish neither
    original-edition membership nor whether this song was a later bonus track.
    """
    return bool(
        match.provider_key == "wikidata"
        and match.performer_album_verified
        and match.album_kind == "studio"
        and re.fullmatch(r"Q[1-9][0-9]{0,15}", match.song_entity_id)
        and re.fullmatch(r"Q[1-9][0-9]{0,15}", match.album_entity_id)
        and match.release_date
        and not looks_like_compilation_title(match.album)
    )


def _web_album_summary(
    release: object | None,
    match: WikidataOriginalAlbumMatch | None,
) -> str:
    if match is None:
        return ""
    if not _is_independent_album_catalog(match):
        return (
            ", plus exact MusicBrainz artist-album classification"
            if match.provider_key == "musicbrainz"
            else ""
        )
    if release is not None:
        return ", plus independent structured catalog evidence"
    if _has_originating_studio_relationship(match):
        return (
            ", plus independent structured catalog original-album proof: "
            "structured originating studio album relationship"
        )
    if match.musicbrainz_classification_verified and match.musicbrainz_release_group_id is not None:
        return (
            ", plus independent structured catalog evidence and exact "
            "MusicBrainz artist-album classification; original tracklist membership unverified"
        )
    return (
        ", plus independent structured catalog evidence; original tracklist membership unverified"
    )


def _web_album_rank_bonus(
    release: object | None,
    match: WikidataOriginalAlbumMatch | None,
) -> float:
    if match is None or not _is_independent_album_catalog(match):
        return 0.0
    if release is None:
        # A direct track-to-album relationship from an independent structured catalog is
        # stronger than an uncorroborated MusicBrainz release context. This matters when a
        # recording entity is attached only to a generically named compilation whose type data
        # is incomplete.
        return 0.20
    release_group_id = getattr(release, "release_group_id", None)
    if (
        match.musicbrainz_release_group_id is not None
        and match.musicbrainz_release_group_id == release_group_id
    ):
        return 0.18
    return 0.14


def _web_album_evidence(
    recording: MusicBrainzRecording,
    release: object | None,
    match: WikidataOriginalAlbumMatch | None,
) -> tuple[EvidenceItem, ...]:
    if match is None:
        return ()
    group_id = None if release is None else getattr(release, "release_group_id", None)
    cross_catalogue = (
        _is_independent_album_catalog(match)
        and match.musicbrainz_release_group_id is not None
        and match.musicbrainz_release_group_id == group_id
    )
    classified_web_only = (
        _is_independent_album_catalog(match)
        and release is None
        and match.musicbrainz_release_group_id is not None
        and match.musicbrainz_classification_verified
    )
    return (
        EvidenceItem(
            source=match.provider_name,
            kind="original_album_web_search",
            supports=True,
            weight=0.95 if cross_catalogue else (0.91 if classified_web_only else 0.82),
            summary=(
                f'Structured catalog data identifies "{recording.artist_credit} - '
                f'{recording.title}" as taken from "{match.album}".'
                + (
                    f" The album's sourced original release date is {match.release_date}."
                    if match.release_date is not None
                    else ""
                )
                + (
                    " Its MusicBrainz release-group identity independently matches this candidate."
                    if cross_catalogue
                    else (
                        " An exact MusicBrainz artist/title lookup independently classified the "
                        "proposal as a primary Album without compilation, interview, soundtrack, "
                        "live, or mix types."
                        if classified_web_only
                        else " The relationship remains reviewable rather than auto-applied."
                    )
                )
                + (
                    " Original tracklist membership unverified: a catalog appearance or album "
                    "classification does not exclude later bonus-track membership."
                    if release is None and not _has_originating_studio_relationship(match)
                    else (
                        " Wikidata explicitly supplies a performer-scoped originating studio "
                        "album relationship with matching album ownership."
                        if release is None
                        else ""
                    )
                )
            ),
            source_url=match.source_url,
            retrieved_at=match.retrieved_at,
        ),
    )


def _genre_evidence(
    recording: MusicBrainzRecording,
    album_match: WikidataOriginalAlbumMatch | None,
    selection: GenreSelection,
) -> tuple[EvidenceItem, ...]:
    if selection.value is None:
        return ()
    source = (
        album_match.provider_name
        if album_match is not None and album_match.genre
        else "MusicBrainz + library proposal context"
    )
    source_url = (
        album_match.source_url
        if album_match is not None and album_match.genre
        else f"https://musicbrainz.org/recording/{recording.recording_id}"
    )
    retrieved_at = (
        album_match.retrieved_at
        if album_match is not None and album_match.genre
        else recording.retrieved_at
    )
    return (
        EvidenceItem(
            source=source,
            kind="genre_catalog_context",
            supports=True,
            weight=0.45 if album_match is not None and album_match.genre else 0.35,
            summary=selection.reason,
            source_url=source_url,
            retrieved_at=retrieved_at,
        ),
    )


def _similarity(left: str | None, right: str | None) -> float:
    if not left or not right:
        return 0.0
    return SequenceMatcher(
        None, _fold_colloquial(_normalize(left)), _fold_colloquial(_normalize(right))
    ).ratio()


def _artist_similarity(left: str | None, right: str | None) -> float:
    plain = _artist_similarity_plain(left, right)
    styled_left, styled_right = _unstyle_artist(left), _unstyle_artist(right)
    if plain >= 0.90 or (styled_left == left and styled_right == right):
        return plain
    # Stylized names: "P!nk" is credited "Pink" in Wikidata, "Ke$ha" is "Kesha".
    return max(plain, _artist_similarity_plain(styled_left, styled_right))


def _unstyle_artist(value: str | None) -> str | None:
    if not value:
        return value
    return re.sub(r"(?<=\w)!(?=\w)", "i", re.sub(r"(?<=\w)\$(?=\w)", "s", value))


def _artist_similarity_plain(left: str | None, right: str | None) -> float:
    normalized_left = collapse_initials(_normalize((left or "").replace("+", " and ")))
    normalized_right = collapse_initials(_normalize((right or "").replace("+", " and ")))
    if normalized_left.startswith("the "):
        normalized_left = normalized_left[4:]
    if normalized_right.startswith("the "):
        normalized_right = normalized_right[4:]
    if not normalized_left or not normalized_right:
        return 0.0
    sequence_score = SequenceMatcher(None, normalized_left, normalized_right).ratio()
    connectors = {"and", "feat", "featuring", "ft", "with", "presents", "introducing"}
    raw_left_tokens = set(normalized_left.split())
    raw_right_tokens = set(normalized_right.split())
    left_tokens = raw_left_tokens - connectors
    right_tokens = raw_right_tokens - connectors
    if (
        left_tokens
        and right_tokens
        and bool((raw_left_tokens | raw_right_tokens) & connectors)
        and (left_tokens.issubset(right_tokens) or right_tokens.issubset(left_tokens))
    ):
        return max(sequence_score, 0.92)
    return sequence_score


def _project_artist_contains_title(artist: str | None, title: str | None) -> bool:
    """Recognize the narrow project/title bridge without weakening artist aliases."""

    artist_tokens = set(_normalize(artist).split())
    title_tokens = set(_normalize(title).split())
    return bool(artist_tokens and title_tokens and title_tokens < artist_tokens)


def _normalize(value: str | None) -> str:
    # 0.7.18: Latin accents fold too, so an accented MusicBrainz "Janelle Monae" (a-acute)
    # and a filename's plain "Janelle Monae" compare equal.
    folded = fold_latin_diacritics(value or "").casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^\w\s]", " ", folded).split())


def _without_article(value: str | None) -> str:
    """Comparison form without a leading "The" ("Bangles" == "The Bangles")."""

    return _normalize(value).removeprefix("the ")


def _current_article_form(current: str | None, proposed: str) -> str:
    """Keep the file's artist spelling when the credit differs only by a leading "The".

    MusicBrainz credits "Bangles" on Different Light and "Four Aces" on their Decca singles,
    while the library files "The Bangles" and "The Four Aces" (and "Reverend Horton Heat"
    without one); switching the article would split the Plex artist.
    """

    kept = (current or "").strip()
    if credit_differs_only_in_style(kept, proposed):
        # "Huey Lewis & The News" / "Huey Lewis and the News" (0.7.6)
        return kept
    if (
        kept
        and _normalize(kept) != _normalize(proposed)
        and _without_article(kept) == _without_article(proposed)
    ):
        return kept
    return proposed


def _duration_similarity(local_seconds: float | None, reference_ms: int | None) -> float:
    if local_seconds is None or reference_ms is None or local_seconds <= 0 or reference_ms <= 0:
        return 0.0
    reference_seconds = reference_ms / 1000
    delta = abs(local_seconds - reference_seconds)
    return max(0.0, 1.0 - delta / max(10.0, reference_seconds * 0.08))


def _local_duration(inventory: InventoryRecord) -> float | None:
    """The local length every duration check compares (0.7.20: decoded beats a bad header).

    A bogus low-bitrate first MPEG frame made the header claim 4-8 times the real length
    ("Danger" 2692.9 s against 477.8 s decoded), and research reported +500-800 % anomalies.
    """

    return effective_local_duration(
        inventory.duration_seconds,
        inventory.fingerprint_duration_seconds,
        header_estimate=getattr(inventory, "header_duration_seconds", None),
    )


def _header_duration_note(inventory: InventoryRecord) -> str | None:
    return header_duration_note(
        inventory.duration_seconds,
        inventory.fingerprint_duration_seconds,
        header_estimate=getattr(inventory, "header_duration_seconds", None),
    )


def _with_header_duration_note(summary: str, inventory: InventoryRecord) -> str:
    """Append the unreliable-header note to a duration summary that compared the decoded length."""

    note = _header_duration_note(inventory)
    return summary if note is None else f"{summary} {note}"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
