"""Settings > Naming: the album-choice rules for editions, same-day releases, band credits and
repackages, below the album-choice, release-rule, accuracy-engine and accuracy-evidence rows.

Each rule is the default of a selectable setting with an informational on how the rule works: a
song only on an edition or the act's collection, a single and a soundtrack of the same day, the
act's album carrying a single's recording much later, a band's release credited to its singer in
the file, a duet whose primary artist has no album, a longer take first released later, a remix
on the act's hits collection, promotional releases, a soundtrack split between a singer and a
composer, and an EP or budget LP that repackages earlier releases. The classical-credit rule is
``credit_model_classical_artist`` (Settings > Naming, "Classical artist", built by
``ui/accuracy_evidence_settings.py``). ``application/release_policy.AlbumChoicePolicy``;
docs/album-choice-rules.md. Each row's tooltip, info button and search text come from its
settings-reference summary and its informational (``ui/setting_info.py``,
``ui/setting_details/curation_rules.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_edition_only_release",
        "Song only on an edition",
        "albumChoiceEditionOnlyReleaseComboBox",
        "Album of a song whose only release is a bonus, deluxe or later edition",
        (
            ("That edition, with its own date · Recommended", "edition"),
            ("Hold it for Review", "review"),
        ),
        terms=("bonus track", "deluxe edition", "special edition"),
    ),
    _Row(
        "album_choice_same_day_single_soundtrack",
        "Single and soundtrack the same day",
        "albumChoiceSameDaySingleSoundtrackComboBox",
        "Album of a song whose single and soundtrack came out the same day",
        (
            ("The artist's single · Recommended", "artist_single"),
            ("The soundtrack", "soundtrack"),
            ("Both, for Review", "review"),
        ),
        terms=("same day", "lead single", "soundtrack"),
    ),
    _Row(
        "album_choice_single_much_later_album",
        "Album years after the single",
        "albumChoiceSingleMuchLaterAlbumComboBox",
        "Album of a single whose recording reached the act's album years later",
        (
            ("Keep the single · Recommended", "keep_single"),
            ("The later album, for Review", "later_album"),
        ),
        terms=("single", "much later album", "Jingle Bell Rock"),
    ),
    _Row(
        "album_choice_band_credit",
        "Band's release, singer in the file",
        "albumChoiceBandCreditComboBox",
        "Credit and album of a song the singer's band released",
        (
            ("Credit the band, its album · Recommended", "band"),
            ("The singer's name, the band's album", "singer_name"),
            ("The band's releases do not count", "off"),
        ),
        terms=("band", "member of band", "singer"),
    ),
    _Row(
        "album_choice_duet_without_primary_album",
        "Duet without the primary artist's album",
        "albumChoiceDuetWithoutPrimaryAlbumComboBox",
        "Album of a duet whose credited primary artist has no album carrying it",
        (
            ("The second artist's album · Recommended", "second_artist_album"),
            ("The duet's single", "duet_single"),
            ("Keep as is: Review decides", "review"),
        ),
        terms=("duet", "second artist", "primary artist"),
    ),
    _Row(
        "album_choice_longer_take",
        "Longer take",
        "albumChoiceLongerTakeComboBox",
        "Album of a longer or unedited take first released later elsewhere",
        (
            ("Its own first release · Recommended", "own_first_release"),
            ("The song's original album", "song_album"),
        ),
        terms=("longer version", "unedited", "full length"),
    ),
    _Row(
        "album_choice_collection_remix",
        "Remix on a hits collection",
        "albumChoiceCollectionRemixComboBox",
        "Album of a remix first released on the act's hits collection",
        (
            ("That collection · Recommended", "collection"),
            ("The original song's album", "original_album"),
        ),
        terms=("remix", "hits collection"),
    ),
    _Row(
        "album_choice_promo_release",
        "Promotional releases",
        "albumChoicePromoReleaseComboBox",
        "Whether a promotional release counts as the song's first release",
        (
            ("Never the first release · Recommended", "commercial_only"),
            ("Count like any release", "any_official"),
        ),
        terms=("promo", "promotional single", "first release"),
    ),
    _Row(
        "album_choice_split_soundtrack",
        "Soundtrack of a singer and a composer",
        "albumChoiceSplitSoundtrackComboBox",
        "Album artist of a soundtrack split between a singer's songs and a composer's score",
        (
            ("Each track's own act · Recommended", "singer_and_composer"),
            ("Various Artists", "various_artists"),
        ),
        terms=("soundtrack", "score", "singer", "composer"),
    ),
    _Row(
        "album_choice_repackage_release",
        "EP or budget LP of earlier releases",
        "albumChoiceRepackageReleaseComboBox",
        "Whether an EP or budget LP that repackages earlier releases is an album",
        (
            ("A compilation, not the album · Recommended", "compilation"),
            ("Counts as an album", "album"),
        ),
        terms=("EP", "budget LP", "repackage", "compilation"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class CurationRuleSettingsGroup:
    """Settings > Naming: the edition, same-day, band-credit and repackage rules."""

    def __init__(self, settings: UserSettings) -> None:
        self.controls: dict[str, QWidget] = {}
        for row in ROWS:
            combo = QComboBox()
            for label, value in row.choices:
                combo.addItem(label, value)
            combo.setObjectName(row.object_name)
            combo.setAccessibleName(row.accessible)
            if row.terms:
                set_search_terms(combo, "album choice", "curation rule", *row.terms)
            self.controls[row.field] = combo
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in ROWS:
            form.addRow(row.label, self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for row in ROWS:
            control = self.controls[row.field]
            if isinstance(control, QComboBox):
                control.setCurrentIndex(max(control.findData(getattr(settings, row.field)), 0))

    def values(self) -> dict[str, Any]:
        return {
            row.field: str(control.currentData())
            for row in ROWS
            if isinstance(control := self.controls[row.field], QComboBox)
        }


__all__ = ["ROWS", "ROW_LABELS", "CurationRuleSettingsGroup"]
