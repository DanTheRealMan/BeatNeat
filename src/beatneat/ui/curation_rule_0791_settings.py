"""Settings > Naming: the album-choice rules for unorderable releases, renamed files, credited
names, editions of two countries, approved copies, soundtrack titles and mixes, below the rows of
``ui/curation_rule_0790_settings.py``.

Each rule is the default of a selectable setting with an informational: a single and the hits
collection that introduced the song, unorderable; a later main edition's date; a machine-renamed
file name; an "instrumental" file name; the credited name; a label showcase album; the original
country's album; a re-release with a new mix; an approved copy on a Various Artists compilation; a
single and a VA compilation, unorderable; a debut LP of collected singles; an album before the
single; an LP's year over a later CD's; the plain album artist; and approved copies that
contradict a later decision. Next come the approved copies' fingerprints for unresolved rows, the
original edition's track position, the Library's album spelling, the album title's source and
re-recordings against the tag year; then a pop title song on a composer's soundtrack, a single
before a soundtrack of edits, studio-cast albums, a soundtrack edit of a B-side, long versions and
a classical excerpt on a VA copy; and last a soundtrack mix close to the album version, an album
of the act's earlier themes, a single split between two acts, a hits collection's bonus disc and
a soundtrack original against its re-recording (``ui/setting_details/curation_rules_0792.py``).
``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md. Each row's tooltip,
info button and search text come from its settings-reference summary and its informational
(``ui/setting_info.py``, ``ui/setting_details/curation_rules_0791.py``).
"""

from __future__ import annotations

from typing import Final

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.v0795_settings import _ComboRows

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_unordered_single_hits_collection",
        "Single and hits collection, unorderable",
        "albumChoiceUnorderedSingleHitsCollectionComboBox",
        "Album of a new song whose single and hits collection the dates cannot order",
        (
            ("The single · Recommended", "single"),
            ("The hits collection", "hits_collection"),
            ("Both, for Review", "review"),
        ),
        terms=("hits collection", "single", "Kenny Rogers", "Lady"),
    ),
    _Row(
        "album_choice_later_main_edition_date",
        "Song added on a later main edition",
        "albumChoiceLaterMainEditionDateComboBox",
        "Date of a song added only on a later main edition of an album",
        (
            ("The original album's date · Recommended", "original_album_date"),
            ("That edition's date", "edition_date"),
        ),
        terms=("edition", "US edition", "NSYNC", "album date"),
    ),
    _Row(
        "album_choice_machine_renamed_file_name",
        "Machine-renamed file name",
        "albumChoiceMachineRenamedFileNameComboBox",
        "What decides a file named after a fingerprint match of another song",
        (
            ("The tags and the folder · Recommended", "tags_and_folder"),
            ("The file name", "file_name"),
        ),
        terms=("file name", "renamed", "AcoustID", "chart folder"),
    ),
    _Row(
        "album_choice_instrumental_file_name",
        "Instrumental in the file name",
        "albumChoiceInstrumentalFileNameComboBox",
        "A file name saying instrumental or a cappella while the tags name the vocal song",
        (
            ("Hold for a listen · Recommended", "hold_for_listen"),
            ("Follow the tags", "tags"),
        ),
        terms=("instrumental", "a cappella", "acapella", "file name"),
    ),
    _Row(
        "album_choice_credited_name",
        "Credited name or performer",
        "albumChoiceCreditedNameComboBox",
        "The artist of a recording credited under another name than the performer's",
        (
            ("The credited name · Recommended", "credited_name"),
            ("The performer's own name", "performer"),
        ),
        terms=("credited name", "pseudonym", "Bill Parsons", "Bobby Bare"),
    ),
    _Row(
        "album_choice_showcase_group_album",
        "Label showcase album",
        "albumChoiceShowcaseGroupAlbumComboBox",
        "Whether a label showcase credited to a group name is that group's album",
        (
            ("The group's album · Recommended", "group_album"),
            ("Various Artists", "various_artists"),
        ),
        terms=("showcase", "presents", "QB's Finest", "label compilation"),
    ),
    _Row(
        "album_choice_debut_edition_country",
        "Albums of two countries",
        "albumChoiceDebutEditionCountryComboBox",
        "Which of the act's albums of two countries in one year is the song's album",
        (
            ("The act's original country · Recommended", "original_country"),
            ("The earliest date", "earliest_date"),
            ("Both, for Review", "review"),
        ),
        terms=("UK edition", "US edition", "Herman's Hermits", "country"),
    ),
    _Row(
        "album_choice_new_mix_rerelease",
        "Re-release with a new mix",
        "albumChoiceNewMixRereleaseComboBox",
        "Date of a mix first released on a re-release of the single",
        (
            ("Its own date · Recommended", "own_date"),
            ("The original single's date", "original_date"),
        ),
        terms=("remix", "re-release", "Magic Carpet Ride"),
    ),
    _Row(
        "album_choice_va_library_copy_evidence",
        "Approved copy on a VA compilation",
        "albumChoiceVaLibraryCopyEvidenceComboBox",
        "Whether an approved copy on a Various Artists compilation proves the song's original",
        (
            ("Research the artist's original · Recommended", "research_artist_original"),
            ("Keep the copy's compilation", "keep_with_copy"),
        ),
        terms=("library copy", "compilation", "reopen", "Various Artists"),
    ),
    _Row(
        "album_choice_unordered_single_compilation",
        "Single and VA compilation, unorderable",
        "albumChoiceUnorderedSingleCompilationComboBox",
        "Album of a song whose single and Various Artists compilation the dates cannot order",
        (
            ("The single · Recommended", "single"),
            ("The compilation", "compilation"),
            ("Both, for Review", "review"),
        ),
        terms=("compilation", "B-side", "Santa Baby", "single"),
    ),
    _Row(
        "album_choice_debut_singles_collection",
        "Debut LP of collected singles",
        "albumChoiceDebutSinglesCollectionComboBox",
        "Whether an act's debut LP collecting its singles counts as its album",
        (
            ("The act's album · Recommended", "artist_album"),
            ("A collection", "collection"),
        ),
        terms=("debut LP", "collected singles", "Kitty Wells"),
    ),
    _Row(
        "album_choice_album_before_single",
        "Album before the single",
        "albumChoiceAlbumBeforeSingleComboBox",
        "Album of a song the act's album carried before its single",
        (
            ("The album · Recommended", "album"),
            ("The single", "single"),
            ("Both, for Review", "review"),
        ),
        terms=("album first", "single", "Night Train", "James Brown"),
    ),
    _Row(
        "album_choice_reissue_only_catalog_date",
        "Only a later CD catalogued",
        "albumChoiceReissueOnlyCatalogDateComboBox",
        "Year of an LP MusicBrainz lists only as a later CD reissue",
        (
            ("The original LP's year · Recommended", "original_lp_year"),
            ("The catalog's date", "catalog_date"),
        ),
        terms=("LP year", "CD reissue", "Marty Robbins", "release date"),
    ),
    _Row(
        "album_artist_accompaniment_credit",
        "Orchestra in the album artist",
        "albumArtistAccompanimentCreditComboBox",
        "Whether an album artist keeps an orchestra or accompaniment credit",
        (
            ("The plain Plex name · Recommended", "plain_name"),
            ("The release's credit", "as_credited"),
        ),
        terms=("orchestra", "accompaniment", "album artist", "Neil Sedaka"),
    ),
    _Row(
        "approved_copy_contradictions",
        "Approved copies a later decision contradicts",
        "approvedCopyContradictionsComboBox",
        "Whether approved copies a later decision contradicts are rewritten",
        (
            ("Rewrite them in a follow-up · Recommended", "rewrite_follow_up"),
            ("List them only", "report_only"),
        ),
        terms=("approved copy", "contradiction", "rewrite", "follow-up"),
    ),
    # Approved copies' fingerprints, the original track position and the album spelling.
    _Row(
        "album_choice_library_fingerprint_holds",
        "Unresolved rows against library copies",
        "albumChoiceLibraryFingerprintHoldsComboBox",
        "Whether unresolved rows are compared with approved library copies' fingerprints",
        (
            ("Settle what the copies prove · Recommended", "settle"),
            ("Report the matches only", "report"),
            ("Do not compare", "off"),
        ),
        terms=("fingerprint", "library copy", "hold", "Chromaprint"),
    ),
    _Row(
        "album_choice_track_position_edition",
        "Track position of an original",
        "albumChoiceTrackPositionEditionComboBox",
        "Which edition's tracklist gives an original release's track position",
        (
            ("The original edition · Recommended", "original_edition"),
            ("The proposed release", "proposed_release"),
        ),
        terms=("track number", "reissue", "original edition", "tracklist"),
    ),
    _Row(
        "approved_album_spelling",
        "Approved album spelling",
        "approvedAlbumSpellingComboBox",
        "The spelling an approved album title and album artist are written in",
        (
            ("The Library's majority · Recommended", "library_majority"),
            ("As researched", "as_researched"),
        ),
        terms=("album spelling", "album artist", "split album", "Plex", "majority"),
    ),
    # The album title's source and re-recordings against the tag year.
    _Row(
        "album_title_source",
        "Album title source",
        "albumTitleSourceComboBox",
        "Whether a proposal's album title is its release's own title or the release group's",
        (
            ("The release's own title · Recommended", "release_title"),
            ("The release group's title", "release_group_title"),
        ),
        terms=("release group", "album title", "Rated R", "Steam"),
    ),
    _Row(
        "album_choice_tag_year_original",
        "Re-recordings against the tag year",
        "albumChoiceTagYearOriginalComboBox",
        "Whether the original the tag year dates leads over a re-recording or later release",
        (
            ("The original first · Recommended", "original_first"),
            ("Research's order", "research_order"),
        ),
        terms=("re-recording", "acoustic", "tag year", "chart folder", "reissue"),
    ),
    # Title songs, soundtrack edits, studio casts, long versions and classical excerpts.
    _Row(
        "album_choice_title_song_soundtrack",
        "Title song on a composer's soundtrack",
        "albumChoiceTitleSongSoundtrackComboBox",
        "The album artist of a pop title song on a soundtrack credited to its composer",
        (
            ("Various Artists · Recommended", "various_artists"),
            ("The composer", "composer"),
        ),
        terms=("James Bond", "title song", "Goldfinger", "composer"),
    ),
    _Row(
        "album_choice_soundtrack_edit_single",
        "Single before a soundtrack of edits",
        "albumChoiceSoundtrackEditSingleComboBox",
        "Whether the full version takes the single when the soundtrack carried only edits",
        (
            ("The single · Recommended", "single"),
            ("The soundtrack", "soundtrack"),
        ),
        terms=("edit", "soundtrack", "single", "Word Up"),
    ),
    _Row(
        "album_choice_studio_cast_album",
        "Studio-cast album",
        "albumChoiceStudioCastAlbumComboBox",
        "The album artist of a studio-cast recording",
        (
            ("Various Artists · Recommended", "various_artists"),
            ("Its own credit", "release_credit"),
        ),
        terms=("cast", "studio cast", "musical", "Bali Ha'i"),
    ),
    _Row(
        "album_choice_edit_b_side_parent",
        "Soundtrack edit of a B-side",
        "albumChoiceEditBSideParentComboBox",
        "Whether a soundtrack edit takes the B-side single its full take came out on",
        (
            ("The B-side single · Recommended", "b_side_single"),
            ("The soundtrack", "soundtrack"),
        ),
        terms=("B-side", "edit", "parent", "Roxy Music"),
    ),
    _Row(
        "album_choice_long_version",
        "Long version",
        "albumChoiceLongVersionComboBox",
        "Whether a long version takes the release it first appeared on",
        (
            ("Its first release · Recommended", "first_release"),
            ("Research's order", "research_order"),
        ),
        terms=("long version", "extended", "12-inch", "Der Kommissar"),
    ),
    _Row(
        "album_choice_classical_va_copy",
        "Classical excerpt on a VA copy",
        "albumChoiceClassicalVaCopyComboBox",
        "Whether a classical excerpt held only by a VA copy waits for its original recording",
        (
            ("Hold until the original is matched · Recommended", "hold_until_original"),
            ("Keep the copy's set", "keep_with_copy"),
        ),
        terms=("classical", "Hallelujah Chorus", "Various Artists", "approved copy"),
    ),
    # 0.7.92: near-match mixes, themes collections, split singles, bonus discs, re-recordings.
    _Row(
        "album_choice_near_match_mix",
        "Soundtrack mix close to the album version",
        "albumChoiceNearMatchMixComboBox",
        "The album of a soundtrack mix whose fingerprint is close to the album version",
        (
            ("The album it is closest to · Recommended", "closest_album"),
            ("Its own release", "own_release"),
            ("Both, for Review", "review"),
        ),
        terms=("soundtrack", "mix", "fingerprint", "Days of Thunder"),
    ),
    _Row(
        "album_choice_themes_collection",
        "Album of the act's earlier themes",
        "albumChoiceThemesCollectionComboBox",
        "Whether a themed album collecting the act's earlier themes is the act's album",
        (
            ("The act's album · Recommended", "album"),
            ("A compilation", "compilation"),
        ),
        terms=("themes", "TV theme", "Rawhide", "Frankie Laine"),
    ),
    _Row(
        "album_artist_split_single",
        "Single split between two acts",
        "albumArtistSplitSingleComboBox",
        "The album artist of a single whose A-side and B-side are by different acts",
        (
            ("Each track's own act · Recommended", "track_act"),
            ("The A-side act", "a_side_act"),
            ("Various Artists", "various_artists"),
        ),
        terms=("split single", "A-side", "B-side", "Around the World"),
    ),
    _Row(
        "album_choice_hits_bonus_disc",
        "Hits collection's bonus disc",
        "albumChoiceHitsBonusDiscComboBox",
        "The album of a take released only on a hits collection's bonus disc",
        (
            ("That edition and disc · Recommended", "bonus_disc_edition"),
            ("Research's order", "research_order"),
            ("Both, for Review", "review"),
        ),
        terms=("bonus disc", "hits collection", "live", "Recurring Dream"),
    ),
    _Row(
        "album_choice_soundtrack_rerecording",
        "Soundtrack original and its re-recording",
        "albumChoiceSoundtrackRerecordingComboBox",
        "Which album a soundtrack original and its later acoustic or live re-recording take",
        (
            ("Each recording its own album · Recommended", "by_recording"),
            ("The soundtrack for both", "soundtrack"),
            ("Both, for Review", "review"),
        ),
        terms=("re-recording", "acoustic", "unplugged", "Black Lab"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class CurationRule0791SettingsGroup(_ComboRows):
    """Rules for release order, credited names and alternate versions."""

    rows = ROWS
    search_prefix = ("album choice", "curation rule")


__all__ = ["ROWS", "ROW_LABELS", "CurationRule0791SettingsGroup"]
