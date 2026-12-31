"""Settings > Naming: more album-choice and naming rules, below the rows of
``ui/curation_rule_settings.py``.

Each rule is a selectable setting with an informational, and each row's default is the library
policy: a debut LP titled "The Best of ...", a file whose name and tags name different acts, a
duet's credit order, another region's written title, a retitled reissue's title, the band's
preferred spelling (beside Artist name spelling), charity ensembles, a Various Artists
soundtrack's lead act, the next credited artist's album, the act's album edition after a
soundtrack debut, the order of the date sources, a single and a soundtrack the day cannot order,
concept albums, a duet on both singers' albums the same day, a band's tag on a member's solo
single, a fuller release date no source contradicts, an approved library copy's fingerprint as
identity evidence and a library twin's album title. The cover-country rule
(``artwork_original_country_front``) and the kept-row cover rule (``reviewed_cover_replace_on``)
are in Settings > Artwork. ``application/release_policy.AlbumChoicePolicy``;
docs/album-choice-rules.md. Each row's tooltip, info button and search text come from its
settings-reference summary and its informational (``ui/setting_info.py``,
``ui/setting_details/curation_rules_0790.py``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Final, cast

from PySide6.QtWidgets import QComboBox, QFormLayout, QLineEdit, QPlainTextEdit, QWidget

from beatneat.config import UserSettings
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.exact_values import entered_names, show_names
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_debut_best_of_album",
        "Debut LP titled as a best-of",
        "albumChoiceDebutBestOfAlbumComboBox",
        "Whether an act's debut LP titled The Best of counts as its album",
        (
            ("The act's album · Recommended", "artist_album"),
            ("A compilation", "compilation"),
        ),
        terms=("best of", "debut LP", "compilation"),
    ),
    _Row(
        "album_choice_name_tag_artist_conflict",
        "File name and tags name two acts",
        "albumChoiceNameTagArtistConflictComboBox",
        "Which act a file is when its name and tags disagree without a fingerprint",
        (
            ("Decide from the evidence · Recommended", "evidence"),
            ("Hold it for Review", "review"),
            ("Follow the tags", "tags"),
        ),
        terms=("file name", "tags", "length"),
    ),
    _Row(
        "album_choice_duet_credit_order",
        "Duet credit order",
        "albumChoiceDuetCreditOrderComboBox",
        "The order of the artists in a duet's credit",
        (
            ("The release's order · Recommended", "release_credit"),
            ("The tags' order", "tag_order"),
        ),
        terms=("duet", "credit order"),
    ),
    _Row(
        "album_choice_regional_title",
        "Another region's title",
        "albumChoiceRegionalTitleComboBox",
        "Whether a file written under another region's album title keeps it",
        (
            ("Keep the written title · Recommended", "keep_written"),
            ("Rewrite to the original", "rewrite_original"),
        ),
        terms=("regional edition", "UK title", "US title"),
    ),
    _Row(
        "album_choice_retitled_reissue",
        "Retitled reissue",
        "albumChoiceRetitledReissueComboBox",
        "Which title an album reissued under another title gets",
        (
            ("The title it is issued under · Recommended", "best_known_title"),
            ("The original title", "original_title"),
            ("MusicBrainz's group title", "group_title"),
        ),
        terms=("reissue", "retitled", "album title"),
    ),
    _Row(
        "album_choice_charity_ensemble",
        "Charity ensembles",
        "albumChoiceCharityEnsembleComboBox",
        "Album artist of a charity ensemble's recording",
        (
            ("Various Artists · Recommended", "various_artists"),
            ("The ensemble's name", "ensemble"),
        ),
        terms=("USA for Africa", "Band Aid", "charity"),
    ),
    _Row(
        "album_choice_va_soundtrack_lead_act",
        "Various Artists soundtrack's lead act",
        "albumChoiceVaSoundtrackLeadActComboBox",
        "Whether a soundtrack credited to Various Artists is its lead act's album",
        (
            ("The lead act's album · Recommended", "lead_act_album"),
            ("Various Artists for every song", "various_artists"),
        ),
        terms=("soundtrack", "lead act", "Buster", "La Bamba"),
    ),
    _Row(
        "album_choice_duet_credited_artist_album",
        "Credited artists' albums",
        "albumChoiceDuetCreditedArtistAlbumComboBox",
        "Which credited artist's album takes a song whose primary artist has none",
        (
            ("Any credited artist, in credit order · Recommended", "any_credited_artist"),
            ("The second artist only", "second_artist_only"),
        ),
        terms=("duet", "third artist", "credited artist"),
    ),
    _Row(
        "album_choice_va_original_album_edition",
        "Album edition after a soundtrack",
        "albumChoiceVaOriginalAlbumEditionComboBox",
        "Whether the act's album edition that added a soundtrack song is its album",
        (
            ("The album edition · Recommended", "album_edition"),
            ("Original editions only", "original_editions_only"),
        ),
        terms=("soundtrack", "reissue", "album edition"),
    ),
    _Row(
        "album_choice_unordered_single_soundtrack",
        "Single and soundtrack the day cannot order",
        "albumChoiceUnorderedSingleSoundtrackComboBox",
        "Album of a song whose single and soundtrack the day cannot order",
        (
            ("The soundtrack · Recommended", "soundtrack"),
            ("Both, for Review", "review"),
        ),
        terms=("same month", "single", "soundtrack"),
    ),
    _Row(
        "album_choice_concept_album",
        "Concept albums",
        "albumChoiceConceptAlbumComboBox",
        "Album artist of a concept album credited to its writers",
        (
            ("Various Artists, like a cast album · Recommended", "various_artists"),
            ("The album's own credit", "release_credit"),
            ("Not counted", "not_counted"),
        ),
        terms=("concept album", "rock opera", "Chess"),
    ),
    # Same-day duets, solo singles, precise dates, library fingerprints and twins' titles.
    _Row(
        "album_choice_same_day_duet_albums",
        "Duet on both albums the same day",
        "albumChoiceSameDayDuetAlbumsComboBox",
        "Album of a duet both singers released on their albums the same day",
        (
            ("The single's first credited artist · Recommended", "single_credit"),
            ("The recording's first credited artist", "recording_credit"),
            ("Both albums, for Review", "review"),
        ),
        terms=("duet", "same day", "When You Believe", "Mariah Carey"),
    ),
    _Row(
        "album_choice_solo_single_band_tag",
        "Solo single tagged as the band",
        "albumChoiceSoloSingleBandTagComboBox",
        "Whether a member's solo single tagged as the band is credited to the soloist",
        (
            ("The soloist · Recommended", "soloist"),
            ("The band in the tags", "band_tag"),
        ),
        terms=("solo single", "soloist", "band", "Greg Lake"),
    ),
    _Row(
        "album_choice_uncontradicted_precise_date",
        "Fuller date no source contradicts",
        "albumChoiceUncontradictedPreciseDateComboBox",
        "Whether a fuller release date no source contradicts is written",
        (
            ("Keep the more precise date · Recommended", "keep_precise"),
            ("The first source's precision", "first_source_precision"),
        ),
        terms=("release date", "precise date", "Wikipedia", "September"),
    ),
    _Row(
        "album_choice_library_fingerprint_identity",
        "Library copy's fingerprint as identity",
        "albumChoiceLibraryFingerprintIdentityComboBox",
        "Whether an approved library copy's matching fingerprint decides which act a file is",
        (
            ("Accept it as evidence · Recommended", "accept"),
            ("Ignore it", "ignore"),
        ),
        terms=("fingerprint", "library copy", "identity", "file name"),
    ),
    _Row(
        "album_choice_regional_twin_title",
        "Library twin's album title",
        "albumChoiceRegionalTwinTitleComboBox",
        "When a regional album title follows its library twin's written title",
        (
            ("Only when confirmed as the same song · Recommended", "confirmed_only"),
            ("Whenever the names agree", "twin_title"),
            ("Never", "never"),
        ),
        terms=("regional title", "twin", "Breakdance", "Breakin'"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}
CHARITY_NAMES_ROW = "Charity ensembles, more names"
DATE_ORDER_ROW = "Release date sources"
PREFERRED_SPELLINGS_ROW = "Band's preferred spellings"


PREFERRED_SPELLINGS_FIELD: Final = "artist_name_preferred_spellings"


@dataclass(frozen=True, slots=True)
class _TextRow:
    field: str
    label: str
    object_name: str
    accessible: str
    terms: tuple[str, ...]
    placeholder: str = ""


_CHARITY_NAMES: Final = _TextRow(
    "album_choice_charity_ensemble_names",
    CHARITY_NAMES_ROW,
    "albumChoiceCharityEnsembleNamesEdit",
    "More charity ensembles, one per line",
    ("charity ensemble",),
    "Northern Lights",
)
_DATE_ORDER: Final = _TextRow(
    "album_choice_date_source_order",
    DATE_ORDER_ROW,
    "albumChoiceDateSourceOrderEdit",
    "The release-date sources in order, comma-separated; the first wins a disagreement",
    ("release date", "Wikipedia", "MusicBrainz", "date source"),
)
_PREFERRED_SPELLINGS: Final = _TextRow(
    PREFERRED_SPELLINGS_FIELD,
    PREFERRED_SPELLINGS_ROW,
    "artistNamePreferredSpellingsEdit",
    "The bands' preferred spellings, one 'variant = preferred' pair per line",
    ("98 degrees", "preferred spelling", "artist name"),
)


def _ordered_rows() -> tuple[_Row | _TextRow, ...]:
    rows: list[_Row | _TextRow] = []
    for row in ROWS:
        rows.append(replace(row, terms=("album choice", "curation rule", *row.terms)))
        if row.field == "album_choice_charity_ensemble":
            rows.append(_CHARITY_NAMES)
        elif row.field == "album_choice_concept_album":
            rows.append(_DATE_ORDER)
    rows.append(_PREFERRED_SPELLINGS)
    return tuple(rows)


class CurationRule0790SettingsGroup:
    """Release rules and naming preferences, optionally restricted to one category."""

    rows = _ordered_rows()
    search_prefix: tuple[str, ...] = ()

    def __init__(self, settings: UserSettings, fields: tuple[str, ...] | None = None) -> None:
        self._rows = tuple(row for row in self.rows if fields is None or row.field in fields)
        self._legacy_form = fields is None
        self.controls: dict[str, QWidget] = {}
        for row in self._rows:
            control: QWidget
            if isinstance(row, _Row):
                combo = QComboBox()
                for label, value in row.choices:
                    combo.addItem(label, value)
                control = combo
            elif row.field in {PREFERRED_SPELLINGS_FIELD, _CHARITY_NAMES.field}:
                edit = QPlainTextEdit()
                edit.setPlaceholderText(row.placeholder)
                edit.setMaximumHeight(72)
                control = edit
            else:
                line = QLineEdit()
                line.setPlaceholderText(row.placeholder)
                control = line
            control.setObjectName(row.object_name)
            control.setAccessibleName(row.accessible)
            set_search_terms(control, *row.terms)
            self.controls[row.field] = control
        self.set_values(settings)

    @property
    def charity_names(self) -> QPlainTextEdit:
        return cast(QPlainTextEdit, self.controls[_CHARITY_NAMES.field])

    @property
    def date_order(self) -> QLineEdit:
        return cast(QLineEdit, self.controls[_DATE_ORDER.field])

    @property
    def preferred(self) -> QPlainTextEdit:
        return cast(QPlainTextEdit, self.controls[PREFERRED_SPELLINGS_FIELD])

    def add_rows(self, form: QFormLayout) -> None:
        for row in self._rows:
            if self._legacy_form and row.field == PREFERRED_SPELLINGS_FIELD:
                continue
            form.addRow(row.label, self.controls[row.field])

    def add_spelling_rows(self, form: QFormLayout) -> None:
        """Keep the spelling editor beside Artist name spelling in the legacy form."""

        form.addRow(PREFERRED_SPELLINGS_ROW, self.preferred)

    def set_values(self, settings: UserSettings) -> None:
        for field, control in self.controls.items():
            value = getattr(settings, field)
            if isinstance(control, QComboBox):
                control.setCurrentIndex(max(control.findData(value), 0))
            elif isinstance(control, QPlainTextEdit) and field == _CHARITY_NAMES.field:
                show_names(control, value)
            elif isinstance(control, QPlainTextEdit):
                control.setPlainText(
                    "\n".join(part.strip() for part in value.split(";") if part.strip())
                )
            elif isinstance(control, QLineEdit):
                control.setText(value)

    def values(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for field, control in self.controls.items():
            if isinstance(control, QComboBox):
                values[field] = str(control.currentData())
            elif isinstance(control, QPlainTextEdit) and field == _CHARITY_NAMES.field:
                values[field] = entered_names(control)
            elif isinstance(control, QPlainTextEdit):
                values[field] = "; ".join(
                    line.strip() for line in control.toPlainText().splitlines() if line.strip()
                )
            elif isinstance(control, QLineEdit):
                values[field] = control.text()
        return values

    def field_widgets(self) -> dict[str, QWidget]:
        widget = self.controls.get(PREFERRED_SPELLINGS_FIELD)
        return {PREFERRED_SPELLINGS_FIELD: widget} if widget is not None else {}


__all__ = [
    "CHARITY_NAMES_ROW",
    "DATE_ORDER_ROW",
    "PREFERRED_SPELLINGS_ROW",
    "ROWS",
    "ROW_LABELS",
    "CurationRule0790SettingsGroup",
]
