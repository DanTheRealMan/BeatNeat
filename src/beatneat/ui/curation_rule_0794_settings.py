"""Settings > Naming: the album-choice rules for demo albums, score cues, BBC recordings, remix
albums, radio edits, foreign editions and bonus-disc B-sides, the approved twins' decisions and
the approved-contradictions audit's spellings, below the rows of
``ui/curation_rule_0791_settings.py``.

Each rule is the default of a selectable setting with an informational: an act's own demo album,
a score cue on a song soundtrack, a BBC recording first on a soundtrack, a remix album after a
remix single, a radio edit of a collection's later track, a song only on a foreign edition and a
B-side first on a bonus disc. Next come approved twins' decisions (the decision and its precise
date), the release's album credit and ambiguous track positions, and the spelling and Various
Artists authority of the approved-contradictions and spelling-splits audits.
``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md. Each row's tooltip,
info button and search text come from its settings-reference summary and its informational
(``ui/setting_info.py``, ``ui/setting_details/curation_rules_0794.py``).
"""

from __future__ import annotations

from typing import Final

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.v0795_settings import _ComboRows

ROWS: Final[tuple[_Row, ...]] = (
    # Demo albums, score cues, BBC recordings, remix albums, radio edits, foreign editions.
    _Row(
        "album_choice_demo_album",
        "Act's own demo album",
        "albumChoiceDemoAlbumComboBox",
        "Whether an act's own demo album counts as its album",
        (
            ("Its album unless a later album replaces it · Recommended", "album_unless_replaced"),
            ("Always its album", "always_album"),
            ("Never its album", "not_album"),
        ),
        terms=("demo", "Demos 2004", "Full Blown Rose", "demo album"),
    ),
    _Row(
        "album_choice_score_cue_soundtrack",
        "Score cue on a song soundtrack",
        "albumChoiceScoreCueSoundtrackComboBox",
        "The album of a score cue first on a Various Artists song soundtrack and later on the "
        "composer's score album",
        (
            ("The Various Artists soundtrack · Recommended", "va_soundtrack"),
            ("The composer's score album", "score_album"),
        ),
        terms=("score", "cue", "soundtrack", "composer"),
    ),
    _Row(
        "album_choice_bbc_session_soundtrack",
        "BBC recording first on a soundtrack",
        "albumChoiceBbcSessionSoundtrackComboBox",
        "The album of an archival BBC recording first released on a Various Artists soundtrack",
        (
            (
                "The BBC album within a year, else the soundtrack · Recommended",
                "bbc_album_within_year",
            ),
            ("The soundtrack", "soundtrack"),
            ("The BBC album however late", "bbc_album"),
        ),
        terms=("BBC", "sessions", "Peel", "archival"),
    ),
    _Row(
        "album_choice_remix_album",
        "Remix album after a remix single",
        "albumChoiceRemixAlbumComboBox",
        "Whether the act's remix album counts as the later album of a remix first released on a "
        "single",
        (
            ("The remix album · Recommended", "later_album"),
            ("The single", "single"),
        ),
        terms=("remix", "remix album", "single", "later album"),
    ),
    _Row(
        "album_choice_radio_edit_collection",
        "Radio edit of a collection's later track",
        "albumChoiceRadioEditCollectionComboBox",
        "The album of a single's radio edit of a track the act's own collection added in a later "
        "edition",
        (
            ("The collection · Recommended", "collection"),
            ("The single", "single"),
        ),
        terms=("radio edit", "collection", "later edition", "Sunscreen"),
    ),
    _Row(
        "album_choice_foreign_edition_album",
        "Song only on a foreign edition",
        "albumChoiceForeignEditionAlbumComboBox",
        "Whether a later artist album that carries a soundtrack or compilation song only on a "
        "foreign edition takes it",
        (
            ("That foreign edition · Recommended", "foreign_edition"),
            ("Keep the Various Artists original", "keep_va_original"),
        ),
        terms=("foreign edition", "US edition", "Jet", "Hey Kids"),
    ),
    _Row(
        "album_choice_bonus_disc_b_side",
        "B-side first on a bonus disc",
        "albumChoiceBonusDiscBSideComboBox",
        "The album of a B-side first sold on a special edition's bonus disc and later on a "
        "B-sides collection",
        (
            ("The special edition · Recommended", "special_edition"),
            ("The B-sides collection", "b_sides_collection"),
        ),
        terms=("B-side", "bonus disc", "special edition", "Moby"),
    ),
    # Research leads inherit approved twins' decisions.
    _Row(
        "album_choice_twin_decision_lead",
        "Approved twins' decision",
        "albumChoiceTwinDecisionLeadComboBox",
        "Whether research proposes the decision of approved copies with the file's fingerprint",
        (
            ("Lead when it agrees with research · Recommended", "lead_when_consistent"),
            ("Offer it for Review", "offer_only"),
            ("Do not propose it", "off"),
        ),
        terms=("twin", "approved copy", "fingerprint", "earlier decision", "consistency"),
    ),
    _Row(
        "album_choice_twin_precise_date",
        "Twin's precise date",
        "albumChoiceTwinPreciseDateComboBox",
        "Whether a fingerprint twin's precise release date fills a year-only date of the same "
        "release",
        (
            ("Fill a year-only date · Recommended", "fill_year_only"),
            ("Keep the year", "off"),
        ),
        terms=("date", "precise date", "year only", "twin"),
    ),
    # The release's album credit, ambiguous track positions.
    _Row(
        "album_artist_joint_track_credit",
        "Album artist of a joint track credit",
        "albumArtistJointTrackCreditComboBox",
        "Whether an artist album's album artist is the release's own credit or a track's joint "
        "credit",
        (
            ("The release's credit · Recommended", "release_credit"),
            ("The track's credit", "track_credit"),
        ),
        terms=("album artist", "joint credit", "duet", "Hot Space", "Queen & David Bowie"),
    ),
    _Row(
        "album_choice_track_position_ambiguous",
        "Editions that number the song differently",
        "albumChoiceTrackPositionAmbiguousComboBox",
        "Whether a track number is written when the song's original editions number it differently",
        (
            ("No track number · Recommended", "omit"),
            ("The first edition's number", "first_edition"),
        ),
        terms=("track number", "edition", "position", "Glitter", "In Search Of"),
    ),
    # The approved-contradictions audit's spelling and Various Artists authority.
    _Row(
        "approved_contradictions_spelling",
        "Contradiction audit spellings",
        "approvedContradictionsSpellingComboBox",
        "Which spelling the approved-contradictions audit proposes for artists and album titles",
        (
            ("The name authority and the release's title · Recommended", "authority"),
            ("The Library's majority", "library_majority"),
        ),
        terms=("spelling", "contradiction", "Go-Go's", "majority", "Billy Vaughn"),
    ),
    _Row(
        "approved_contradictions_va_authority",
        "Contradiction audit Various Artists copies",
        "approvedContradictionsVaAuthorityComboBox",
        "When a Various Artists copy decides the album of the other approved copies",
        (
            ("Only a proven original · Recommended", "proven_original"),
            ("When no artist copy is dated before it", "dated_original"),
        ),
        terms=("Various Artists", "contradiction", "compilation", "Maximum Joy", "Relax"),
    ),
    # The spelling-splits audit.
    _Row(
        "spelling_splits_authority",
        "Spelling split proposals",
        "spellingSplitsAuthorityComboBox",
        "Which spelling the spelling-splits audit proposes when a file and Plex differ only by "
        "spelling",
        (
            ("The release's title first · Recommended", "release_title"),
            ("Plex's spelling", "plex_spelling"),
        ),
        terms=("spelling split", "Plex", "High School Musical", "Miss E", "release title"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class CurationRule0794SettingsGroup(_ComboRows):
    """Rules for alternate recordings, approved copies and album credits."""

    rows = ROWS
    search_prefix = ("album choice", "curation rule")


__all__ = ["ROWS", "ROW_LABELS", "CurationRule0794SettingsGroup"]
