"""Settings > Naming: the release rules, below the album-choice rows.

Each rule is a default with a selectable alternative: a new song's single before the act's hits
collection, a new recording first released on the act's collection, a film soundtrack credited
to one composer, a label compilation credited to one artist, a single titled like the act's
album, an EP after a single, flagged releases and other acts' recordings in research's
ranking, and Full Auto's checks of a proposal without a release, of a byte-identical twin's
written values, of a featured credit as album artist, of an album artist that names a related
act and of another act's or version's recording
(``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md). Each row's
tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_info.py``, ``ui/setting_details/release_rules.py``).
"""

from __future__ import annotations

from typing import Final

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.v0795_settings import _ComboRows

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_single_before_hits_collection",
        "Single before a hits collection",
        "albumChoiceSingleBeforeHitsCollectionComboBox",
        "Album of a new song released as a single shortly before the act's hits collection",
        (
            ("The single · Recommended", "single"),
            ("The hits collection", "hits_collection"),
        ),
        terms=("single", "hits collection", "greatest hits"),
    ),
    _Row(
        "album_choice_collection_new_recording",
        "New recording on a collection",
        "albumChoiceCollectionNewRecordingComboBox",
        "Album of a new recording first released on the act's hits, re-recordings or box set",
        (
            ("That collection · Recommended", "collection"),
            ("The next regular album", "next_album"),
            ("Both, for Review", "review"),
        ),
        terms=("re-recording", "box set", "collection"),
    ),
    _Row(
        "album_choice_film_composer_soundtrack_artist",
        "Film soundtrack by one composer",
        "albumChoiceFilmComposerSoundtrackArtistComboBox",
        "Album artist of a film soundtrack credited to one composer or music director",
        (
            ("The composer · Recommended", "composer"),
            ("Various Artists", "various_artists"),
        ),
        terms=("film soundtrack", "composer", "music director"),
    ),
    _Row(
        "album_choice_artist_credited_compilation",
        "Compilation credited to an artist",
        "albumChoiceArtistCreditedCompilationComboBox",
        "Album artist of a label compilation MusicBrainz credits to one artist, for his songs",
        (
            ("The artist · Recommended", "artist_album"),
            ("Various Artists", "various_artists"),
        ),
        terms=("label compilation", "presents", "artist"),
    ),
    _Row(
        "album_choice_single_title_clash",
        "Single named like an album",
        "albumChoiceSingleTitleClashComboBox",
        "Album tag of a single whose title equals one of the act's album titles",
        (
            ('"<title> (single)" · Recommended', "single_suffix"),
            ("The exact title", "exact_title"),
        ),
        terms=("single", "same title", "Plex"),
    ),
    _Row(
        "album_choice_ep_later_album",
        "EP after a single",
        "albumChoiceEpLaterAlbumComboBox",
        "Whether the act's later EP counts as the album of a single",
        (
            ("Counts as the album · Recommended", "ep_counts"),
            ("Full albums only", "full_albums_only"),
        ),
        terms=("EP", "mini-album", "later album"),
    ),
    _Row(
        "album_choice_flagged_release_rank",
        "Flagged releases",
        "albumChoiceFlaggedReleaseRankComboBox",
        "Bonus editions, hits collections, remakes, reissues and undated releases in the ranking",
        (
            ("Below an original research found · Recommended", "below_original"),
            ("Research's order", "research_order"),
        ),
        terms=("bonus", "reissue", "remake", "hits collection"),
    ),
    _Row(
        "album_choice_other_act_recording",
        "Another act's recording",
        "albumChoiceOtherActRecordingComboBox",
        "A title-only or wrong-tag match of another act's or song's recording",
        (
            ("For Review only, below the file's own act · Recommended", "review_only"),
            ("As research ranked it", "as_ranked"),
        ),
        terms=("wrong artist", "title-only", "cover"),
    ),
    _Row(
        "full_auto_proposal_without_release",
        "Proposal without a release",
        "fullAutoProposalWithoutReleaseComboBox",
        "What Full Auto does with a proposal that has no album or no date",
        (
            ("Leave it for Review · Recommended", "review"),
            ("Write its confident title and artist", "identity_fields"),
        ),
        terms=("no album", "no date", "Full Auto"),
    ),
    _Row(
        "written_twin_checks",
        "Byte-identical twin's values",
        "writtenTwinChecksComboBox",
        "Which values written to a byte-identical twin a copy follows automatically",
        (
            ("Only those today's rules accept · Recommended", "todays_rules"),
            ("A reviewer's twin as it stands", "as_written"),
        ),
        terms=("twin", "duplicate copy", "written values"),
    ),
    _Row(
        "album_artist_featured_credit",
        "Featured artist as album artist",
        "albumArtistFeaturedCreditComboBox",
        "Whether a featured or 'with' guest stays in the album artist",
        (
            ("The primary artist only · Recommended", "primary_artist"),
            ("As credited", "as_credited"),
        ),
        terms=("featured", "album artist", "primary artist"),
    ),
    _Row(
        "full_auto_album_artist_variant",
        "Album artist of a related act",
        "fullAutoAlbumArtistVariantComboBox",
        "An album artist that names a related act otherwise than the file's Plex artist",
        (
            ("Leave it for Review · Recommended", "review"),
            ("Write it", "write"),
        ),
        terms=("album artist", "Plex artist", "spelling"),
    ),
    _Row(
        "full_auto_identity_mismatch",
        "Another act or version",
        "fullAutoIdentityMismatchComboBox",
        "A proposal of another act's, song's or performance's recording in Full Auto",
        (
            ("Leave it for Review · Recommended", "review"),
            ("Write its confident fields", "write_confident_fields"),
        ),
        terms=("instrumental", "another artist", "Full Auto"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class ReleaseRuleSettingsGroup(_ComboRows):
    """Release rules shown in their Settings categories."""

    rows = ROWS
    search_prefix = ("release rules",)


__all__ = ["ROWS", "ROW_LABELS", "ReleaseRuleSettingsGroup"]
