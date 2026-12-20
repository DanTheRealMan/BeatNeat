"""Settings rows for research and approval rules on fingerprints, long versions, remixes,
debuts, reissues, remasters, album titles and dates, and for the approved-contradictions audit.

* Settings > Naming, below the rule-conflict rows (:class:`CurationRule0796aSettingsGroup`): the
  rules research and approvals follow for a file whose length and fingerprint match another song,
  a long version on an LP and a 12-inch, the closest album version titled a remix, an independent
  debut replaced later, a soundtrack song added on a reissue, an outtake on a remaster, the album
  title from the original edition, a MusicBrainz date that looks wrong and a single in a composer
  soundtrack's month, and the release's credit over a raw Various Artists on the act's own album.
* Settings > Naming, below them (:class:`ContradictionAudit0796aSettingsGroup`): the
  approved-contradictions audit's evidence and recording identity, approved copies in album rips,
  longer tape rips and approved regional twins.
* The remaster quality evidence (``duplicate_copies_quality_remaster``) is a row of the duplicate
  quality (``ui/duplicate_quality_settings.py``).

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_info.py``, ``ui/setting_details/v0796a.py``).
"""

from __future__ import annotations

from typing import Final

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.v0795_settings import _ComboRows

NAMING_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_length_fingerprint_identity",
        "Length and fingerprint over tags",
        "albumChoiceLengthFingerprintIdentityComboBox",
        "Whether a file whose length and fingerprint match a song takes that song over its tags",
        (
            ("The length and fingerprint · Recommended", "length_and_fingerprint"),
            ("The tags and folder", "tags_and_folder"),
        ),
        terms=("length", "fingerprint", "file name", "machine renamed", "tags"),
    ),
    _Row(
        "album_choice_long_version_lp",
        "Long version on an LP and a 12-inch",
        "albumChoiceLongVersionLpComboBox",
        "Whether a long version on a same-year LP and a 12-inch single takes the LP",
        (
            ("The LP · Recommended", "lp"),
            ("The 12-inch single", "twelve_inch"),
        ),
        terms=("long version", "12-inch", "maxi single", "from the LP"),
    ),
    _Row(
        "album_choice_near_match_remix_title",
        "Closest album version titled a remix",
        "albumChoiceNearMatchRemixTitleComboBox",
        "Whether the near-match rule's closest album version counts when the album titles it a "
        "remix",
        (
            ("The closest album version · Recommended", "closest_album"),
            ("Pass over a remix title", "not_remix"),
        ),
        terms=("remix", "soundtrack mix", "closest album", "near match"),
    ),
    _Row(
        "album_choice_independent_debut",
        "Independent debut replaced later",
        "albumChoiceIndependentDebutComboBox",
        "Whether an independent debut later replaced by a major-label album is the original album",
        (
            ("The independent debut · Recommended", "original_album"),
            ("The album that replaced it", "major_label_album"),
        ),
        terms=("independent debut", "indie label", "major label", "debut album"),
    ),
    _Row(
        "album_choice_reissue_soundtrack_song",
        "Soundtrack song added on a reissue",
        "albumChoiceReissueSoundtrackSongComboBox",
        "Whether a soundtrack song an album added only on a reissue keeps the soundtrack",
        (
            ("The soundtrack · Recommended", "soundtrack"),
            ("The reissued album", "reissue_album"),
        ),
        terms=("reissue", "soundtrack", "bonus track", "album edition"),
    ),
    _Row(
        "album_choice_remaster_outtake_date",
        "Outtake on a remaster",
        "albumChoiceRemasterOuttakeDateComboBox",
        "Whether an outtake first released on a remaster takes the original album's date",
        (
            ("The original album's date · Recommended", "original_album_date"),
            ("The edition's own date", "edition_date"),
        ),
        terms=("outtake", "remaster", "deluxe edition", "alternate take"),
    ),
    _Row(
        "album_title_original_edition",
        "Album title from the original edition",
        "albumTitleOriginalEditionComboBox",
        "Whether the album title is the one printed on the decided original edition",
        (
            ("The printed original edition · Recommended", "printed_original_edition"),
            ("The chosen release's title", "chosen_release"),
        ),
        terms=(
            "album title",
            "release group title",
            "original edition",
            "regional title",
            "look-alike",
        ),
    ),
    _Row(
        "album_choice_implausible_musicbrainz_date",
        "MusicBrainz date that looks wrong",
        "albumChoiceImplausibleMusicbrainzDateComboBox",
        "Whether MusicBrainz's date wins only when it looks right",
        (
            ("The best reasonable date · Recommended", "best_reasonable"),
            ("MusicBrainz's date always", "musicbrainz"),
        ),
        terms=("release date", "promo", "placeholder date", "MusicBrainz date"),
    ),
    _Row(
        "album_choice_same_month_composer_soundtrack",
        "Single in a composer soundtrack's month",
        "albumChoiceSameMonthComposerSoundtrackComboBox",
        "Whether a single released the same month as a composer-credited soundtrack leads",
        (
            ("The single · Recommended", "single"),
            ("The soundtrack", "soundtrack"),
            ("Review", "review"),
        ),
        terms=("single", "soundtrack", "composer", "same month"),
    ),
    _Row(
        "album_artist_various_on_artist_album",
        "Artist album left as Various Artists",
        "albumArtistVariousOnArtistAlbumComboBox",
        "Whether a candidate approval of the act's own album writes the release's credit over a "
        "raw Various Artists",
        (
            ("The release's credit · Recommended", "release_credit"),
            ("Keep the file's album artist", "keep_current"),
        ),
        terms=("various artists", "album artist", "artist album", "release credit"),
    ),
)
AUDIT_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "approved_contradictions_evidence",
        "Contradiction audit evidence",
        "approvedContradictionsEvidenceComboBox",
        "Whether the approved-contradictions audit reads MusicBrainz's release facts or the tags",
        (
            ("MusicBrainz release facts · Recommended", "release_facts"),
            ("The tags", "tags"),
        ),
        terms=("contradictions", "release group type", "compilation", "bonus track", "dates"),
    ),
    _Row(
        "approved_contradictions_identity",
        "Contradiction audit recordings",
        "approvedContradictionsIdentityComboBox",
        "Whether two approved copies must match directly by an aligned fingerprint",
        (
            ("A direct fingerprint match · Recommended", "aligned_pair"),
            ("Any recording id or fingerprint link", "linked"),
        ),
        terms=("contradictions", "fingerprint", "same recording", "recording id"),
    ),
    _Row(
        "approved_copy_album_rips",
        "Approved copies in album rips",
        "approvedCopyAlbumRipsComboBox",
        "Whether an approved copy inside a complete album rip is left intact",
        (
            ("Leave them intact · Recommended", "leave_intact"),
            ("Rewrite them like other copies", "rewrite"),
        ),
        terms=("album rip", "complete album", "retain full albums"),
    ),
    _Row(
        "approved_longer_copy_no_fingerprint",
        "Longer tape rips",
        "approvedLongerCopyNoFingerprintComboBox",
        "Whether an approved copy 4-6 seconds longer without a fingerprint match is writeable",
        (
            ("Writeable · Recommended", "writeable"),
            ("Hold for review", "hold"),
        ),
        terms=("tape rip", "radio rip", "longer copy", "lead-in"),
    ),
    _Row(
        "approved_regional_twins",
        "Approved regional twins",
        "approvedRegionalTwinsComboBox",
        "Whether approved twins under two countries' titles are kept or follow the original",
        (
            ("Keep differing editions · Recommended", "differing_editions_kept"),
            ("Keep every written title", "keep_written"),
            ("Follow the original edition", "original_edition"),
        ),
        terms=("regional title", "UK edition", "US edition", "retitled"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in (*NAMING_ROWS, *AUDIT_ROWS)}


class CurationRule0796aSettingsGroup(_ComboRows):
    """Settings > Naming: the rules from length and fingerprint identity to a single in a
    composer soundtrack's month, and an artist album left as Various Artists."""

    rows = NAMING_ROWS
    search_prefix = ("album choice", "curation rule")


class ContradictionAudit0796aSettingsGroup(_ComboRows):
    """Settings > Naming: the approved-contradictions audit's evidence and identity, album rips,
    longer tape rips and regional twins."""

    rows = AUDIT_ROWS
    search_prefix = ("approved contradictions", "audit")


__all__ = [
    "AUDIT_ROWS",
    "NAMING_ROWS",
    "ROW_LABELS",
    "ContradictionAudit0796aSettingsGroup",
    "CurationRule0796aSettingsGroup",
]
