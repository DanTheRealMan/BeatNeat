"""Settings > Naming: the album-choice rules.

The rules for how a track's album is chosen, each a default with a selectable alternative:
singles and VA originals, bonus tracks and later editions, duets, hits collections, singles before
soundtracks, soundtracks credited to the artist, to composers or to several names, archival
scores, edits, and Full Auto's pre-LP single year
(``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md). Each row's tooltip,
info button and search text come from its settings-reference summary and its informational
(``ui/setting_info.py``, ``ui/setting_details/album_choice.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.settings_workspace import set_search_terms


@dataclass(frozen=True, slots=True)
class _Row:
    field: str
    label: str
    object_name: str
    accessible: str
    # A choice list, (label, stored value) each; empty for a number.
    choices: tuple[tuple[str, str], ...] = ()
    minimum: int = 0
    maximum: int = 0
    suffix: str = ""
    terms: tuple[str, ...] = ()


ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_single_later_album",
        "Single later on an album",
        "albumChoiceSingleLaterAlbumComboBox",
        "Album of a song first released as a single",
        (
            ("The artist's later album · Recommended", "later_album"),
            ("The single when the album came much later", "original_single"),
        ),
        terms=("single", "later album", "original single"),
    ),
    _Row(
        "album_choice_much_later_album_years",
        "Much later album",
        "albumChoiceMuchLaterAlbumYearsSpinBox",
        "Years after a single or soundtrack after which an album needs catalog proof",
        minimum=1,
        maximum=30,
        suffix=" years",
        terms=("much later", "catalog proof", "years"),
    ),
    _Row(
        "album_choice_va_original_later_album",
        "Soundtrack or compilation original",
        "albumChoiceVaOriginalLaterAlbumComboBox",
        "Album of a song first released on a soundtrack or compilation",
        (
            ("The first artist album that carried it · Recommended", "first_artist_album"),
            ("Keep the original soundtrack or compilation", "keep_va_original"),
        ),
        terms=("various artists", "soundtrack", "compilation", "VA original"),
    ),
    _Row(
        "album_choice_bonus_track_album",
        "Bonus-track album",
        "albumChoiceBonusTrackAlbumComboBox",
        "An album that carries the song only as a bonus track",
        (
            ("Does not count · Recommended", "not_counted"),
            ("Stays first and is held for Review", "review"),
        ),
        terms=("bonus track", "regional edition", "deluxe"),
    ),
    _Row(
        "album_choice_late_edition_years",
        "Later edition",
        "albumChoiceLateEditionYearsSpinBox",
        "Years after an album's first release after which an edition no longer carries the song",
        minimum=0,
        maximum=10,
        suffix=" years",
        terms=("later edition", "reissue", "regional edition"),
    ),
    _Row(
        "album_choice_duet_album",
        "Duet",
        "albumChoiceDuetAlbumComboBox",
        "Album of a duet on both singers' albums",
        (
            ("The credited primary artist's first album · Recommended", "primary_artist"),
            ("The earliest album of either singer", "earliest_album"),
        ),
        terms=("duet", "primary artist", "featured"),
    ),
    _Row(
        "album_choice_hits_collection_debut",
        "New song on a hits collection",
        "albumChoiceHitsCollectionDebutComboBox",
        "Album of a brand-new song first released on the act's hits collection",
        (
            ("The hits collection · Recommended", "hits_collection"),
            ("Its lead single", "single"),
        ),
        terms=("greatest hits", "brand-new song", "collection"),
    ),
    _Row(
        "album_choice_hits_collection_album",
        "Album that collects hits",
        "albumChoiceHitsCollectionAlbumComboBox",
        "An album MusicBrainz types Album that collects the act's earlier recordings",
        (
            ("Not the song's album · Recommended", "not_artist_album"),
            ("The song's album", "artist_album"),
        ),
        terms=("hits collection", "career collection", "singles collection"),
    ),
    _Row(
        "album_choice_b_side_before_soundtrack",
        "B-side before a soundtrack",
        "albumChoiceBSideBeforeSoundtrackComboBox",
        "Album of a song first released as a B-side, later on a soundtrack",
        (
            ("The artist's single · Recommended", "artist_single"),
            ("The soundtrack", "soundtrack"),
        ),
        terms=("B-side", "single", "soundtrack"),
    ),
    _Row(
        "album_choice_lead_single_before_soundtrack",
        "Lead single before its soundtrack",
        "albumChoiceLeadSingleBeforeSoundtrackComboBox",
        "Album of a lead single released before the soundtrack it promotes",
        (
            ("The artist's single · Recommended", "artist_single"),
            ("The soundtrack", "soundtrack"),
        ),
        terms=("lead single", "soundtrack", "promotes"),
    ),
    _Row(
        "album_choice_artist_soundtrack",
        "Soundtrack credited to the artist",
        "albumChoiceArtistSoundtrackComboBox",
        "A soundtrack credited to the one artist who performs the song",
        (
            ("The artist's album · Recommended", "artist_album"),
            ("A soundtrack like any other", "soundtrack"),
        ),
        terms=("soundtrack", "artist album", "Magnolia"),
    ),
    _Row(
        "album_choice_composer_soundtrack_artist",
        "Soundtrack credited to composers",
        "albumChoiceComposerSoundtrackArtistComboBox",
        "Album artist of a cast album or film musical credited to its composers",
        (
            ("Various Artists · Recommended", "various_artists"),
            ("Its own credit (the composers)", "release_credit"),
        ),
        terms=("cast album", "musical", "composers"),
    ),
    _Row(
        "album_choice_archival_score",
        "Archival score album",
        "albumChoiceArchivalScoreComboBox",
        "An album of the artist issued decades after the song's original soundtrack",
        (
            ("Keep the original soundtrack · Recommended", "keep_original_soundtrack"),
            ("Counts as the artist's album", "artist_album"),
        ),
        terms=("score", "archival", "expanded soundtrack"),
    ),
    _Row(
        "album_choice_archival_score_years",
        "Archival score after",
        "albumChoiceArchivalScoreYearsSpinBox",
        "Years after the original soundtrack from which an album of the artist is archival",
        minimum=1,
        maximum=60,
        suffix=" years",
        terms=("decades later", "score", "years"),
    ),
    _Row(
        "album_choice_several_name_soundtrack_artist",
        "Soundtrack credited to several names",
        "albumChoiceSeveralNameSoundtrackArtistComboBox",
        "Album artist of a soundtrack credited to several names",
        (
            ("Various Artists · Recommended", "various_artists"),
            ("The joint credit", "joint_credit"),
        ),
        terms=("several names", "joint credit", "soundtrack"),
    ),
    _Row(
        "album_choice_mixed_credit_soundtrack",
        "Soundtrack credited to an artist and Various Artists",
        "albumChoiceMixedCreditSoundtrackComboBox",
        "A soundtrack MusicBrainz credits to Various Artists and to a lead artist",
        (
            ("The lead artist's album for her songs · Recommended", "lead_artist_album"),
            ("Various Artists", "various_artists"),
        ),
        terms=("lead artist", "Various Artists", "The Bodyguard"),
    ),
    _Row(
        "album_choice_edit_album",
        "Edit's album",
        "albumChoiceEditAlbumComboBox",
        "Album of a radio or single edit",
        (
            ("The song's original album · Recommended", "parent_album"),
            ("Only an album that carries the edit itself", "exact_version"),
        ),
        terms=("radio edit", "single edit", "parent album"),
    ),
    _Row(
        "full_auto_single_only_automatic_last_year",
        "Single-only song, automatic until",
        "fullAutoSingleOnlyAutomaticLastYearSpinBox",
        "Last year of a single Full Auto writes as the album without Review",
        minimum=1900,
        maximum=2100,
        terms=("pre-LP", "single only", "Full Auto"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class AlbumChoiceSettingsGroup:
    """Settings > Naming: the album-choice rules, below the featured-artist rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.controls: dict[str, QWidget] = {}
        for row in ROWS:
            control: QWidget
            if row.choices:
                combo = QComboBox()
                for label, value in row.choices:
                    combo.addItem(label, value)
                control = combo
            else:
                spin = QSpinBox()
                spin.setRange(row.minimum, row.maximum)
                if row.suffix:
                    spin.setSuffix(row.suffix)
                control = spin
            control.setObjectName(row.object_name)
            control.setAccessibleName(row.accessible)
            if row.terms:
                set_search_terms(control, "album choice", *row.terms)
            self.controls[row.field] = control
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in ROWS:
            form.addRow(row.label, self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for row in ROWS:
            control = self.controls[row.field]
            value = getattr(settings, row.field)
            if isinstance(control, QComboBox):
                control.setCurrentIndex(max(control.findData(value), 0))
            elif isinstance(control, QSpinBox):
                control.setValue(int(value))

    def values(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for row in ROWS:
            control = self.controls[row.field]
            if isinstance(control, QComboBox):
                result[row.field] = str(control.currentData())
            elif isinstance(control, QSpinBox):
                result[row.field] = control.value()
        return result


class AlbumSelectionSettingsGroup(ScalarSettingsEditors):
    """The original-edition rule and what to do with track numbers after an album change."""

    rows = (
        ScalarSettingRow(
            "album_change_track_numbers",
            "Track numbers on album change",
            "albumChangeTrackNumbersComboBox",
            "",
            "choice",
            (
                (
                    "Use the new release's numbers, otherwise clear them · Recommended",
                    "release_or_clear",
                ),
                ("Use the new release's numbers, otherwise keep the old ones", "release_or_keep"),
                ("Always keep the file's track and disc numbers", "keep"),
            ),
            tooltip=(
                "When an approved change moves a track to another album, its old track and disc "
                "numbers belong to the old album (often a compilation). Research records the "
                "track's position on the new release; when it is unknown the numbers are cleared "
                "by default rather than left wrong."
            ),
        ),
        ScalarSettingRow(
            "original_album_policy",
            "Original-album policy",
            "originalAlbumPolicyComboBox",
            "",
            "choice",
            (
                ("Original artist album · Recommended", "earliest_album"),
                ("Earliest dated album edition", "earliest_release"),
            ),
        ),
    )


__all__ = ["ROWS", "ROW_LABELS", "AlbumChoiceSettingsGroup", "AlbumSelectionSettingsGroup"]
