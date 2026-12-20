"""Settings > Tags and names > Genres (0.8.21).

* Junk genres (``junk_genres``): one per line; "(garbled text)" stands for mojibake values;
* Genre spelling (``genre_spelling``), Genres per track (``genre_values``), Genre descriptors
  (``genre_descriptors``) and their values (``genre_descriptor_values``), Genre content labels
  (``genre_content_labels``), Genre merges (``genre_merges``, one "From=To" per line);
* the genre repair's sources (``genre_restore_sources``), files (``genre_repair_scope``) and
  mirror folders (``genre_restore_mirror_roots``, machine-local);
* 0.8.37 part QX: the genres an older write lost (``genre_loss_restore``);
* the genre order audit (``genre_hierarchy``);
* the Discogs styles offer (``genre_discogs_styles``) and, 0.8.58, matching styles as normal genre
  proposals (``genre_discogs_style_proposals``, off by default).

The rows are built on the naming form; ``ui/settings_layout.py`` places them (section Genres).
Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/genres.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.providers.lastfm_top_tags import (
    LASTFM_API_TERMS_URL,
    LASTFM_ARTWORK_WARNING,
    LASTFM_PERSONAL_USE,
    LASTFM_TAGS_ATTRIBUTION_HOLD,
    lastfm_tags_attribution_ready,
)
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox


@dataclass(frozen=True, slots=True)
class _Row:
    field: str
    label: str
    object_name: str
    accessible: str
    choices: tuple[tuple[str, str], ...] = ()
    terms: tuple[str, ...] = ()
    checkbox_text: str = ""


_SOURCE_ORDERS: Final[tuple[tuple[str, str], ...]] = (
    (
        "MusicBrainz, then the earliest backup, then a mirror copy · Recommended",
        "musicbrainz,backups,mirrors",
    ),
    ("MusicBrainz, then a mirror copy, then the earliest backup", "musicbrainz,mirrors,backups"),
    ("A mirror copy, then the earliest backup, then MusicBrainz", "mirrors,backups,musicbrainz"),
    ("The earliest backup, then a mirror copy, then MusicBrainz", "backups,mirrors,musicbrainz"),
    ("MusicBrainz only", "musicbrainz"),
    ("Backups and mirror copies only", "backups,mirrors"),
)
ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "junk_genres",
        "Junk genres",
        "junkGenresEdit",
        "Genres that are junk, one per line; a junk genre counts as no genre",
        terms=("BadMusic", "junk", "placeholder", "Unknown", "Other", "garbled", "genre"),
    ),
    _Row(
        "genre_spelling",
        "Genre spelling",
        "genreSpellingComboBox",
        "Whether each genre is written in its most common spelling",
        (
            ("The most common spelling · Recommended", "most_common"),
            ("Leave every spelling as it is", "leave"),
        ),
        terms=("ROCK", "rock", "case", "capitals", "spelling", "genre"),
    ),
    _Row(
        "genre_values",
        "Genres per track",
        "genreValuesComboBox",
        "Whether a track may carry several genres or one, the most applicable",
        (
            ("Several genres when they fit · Recommended", "multiple"),
            ("One genre: the most applicable", "single"),
        ),
        terms=("multiple genres", "single genre", "list", "genre"),
    ),
    _Row(
        "genre_multi_value_format",
        "Several genres in a file",
        "genreMultiValueFormatComboBox",
        "How a file stores several genres: the form Plex splits, each format's own list, or one "
        "value joined with semicolons",
        (
            ("As Plex reads them · Recommended", "plex"),
            ("Each format's own list", "separate"),
            ("One value joined with semicolons", "semicolon"),
        ),
        terms=("Plex", "ID3v2.4", "ID3v2.3", "semicolon", "separator", "multiple genres"),
    ),
    _Row(
        "genre_hierarchy",
        "Genre order",
        "genreHierarchyComboBox",
        "Whether the genre order audit puts more specific genres first",
        (
            ("Keep the current order · Recommended", "off"),
            ("More specific genres first", "prefer_specific"),
        ),
        terms=("genre order", "subgenre", "genre hierarchy", "audit", "MusicBrainz"),
    ),
    _Row(
        "genre_discogs_styles",
        "Offer genres from Discogs styles",
        "genreDiscogsStylesCheckBox",
        "Offer genres from Discogs styles",
        terms=("Discogs", "styles", "genre suggestions", "verified release", "Review"),
        checkbox_text="Show the offer in Review",
    ),
    # 0.8.58: matching styles as normal genre proposals (off by default).
    _Row(
        "genre_discogs_style_proposals",
        "Offer matching Discogs styles as genre proposals",
        "genreDiscogsStyleProposalsCheckBox",
        "Offer matching Discogs styles as genre proposals",
        terms=("Discogs", "styles", "genre proposals", "MusicBrainz genre", "Review", "research"),
        checkbox_text="Add them to the proposals research makes",
    ),
    _Row(
        "genre_lastfm_tags",
        "Last.fm genre evidence",
        "genreLastfmTagsCheckBox",
        "Enable Last.fm genre lookup for personal use in Review",
        terms=("Last.fm", "AudioScrobbler", "community tags", "genre evidence", "Review"),
        checkbox_text="Allow personal lookups in Review",
    ),
    _Row(
        "genre_descriptors",
        "Genre descriptors",
        "genreDescriptorsComboBox",
        "Whether a descriptor such as Live Performance keeps its place beside the real style",
        (
            ("Keep the descriptor and add the style · Recommended", "add_style"),
            ("Replace the descriptor with the style", "replace"),
        ),
        terms=("Live Performance", "Ballad", "Oldies", "descriptor", "style", "genre"),
    ),
    _Row(
        "genre_descriptor_values",
        "Genre descriptors: values",
        "genreDescriptorValuesEdit",
        "Genre values that are descriptors, one per line",
        terms=("Live Performance", "Ballad", "Vocal", "International", "Oldies"),
    ),
    _Row(
        "genre_content_labels",
        "Genre content labels",
        "genreContentLabelsEdit",
        "Genre values that describe what the files are and are never changed, one per line",
        terms=("Sound Effects", "Audio Test", "Radio Promos", "content label", "genre"),
    ),
    _Row(
        "genre_merges",
        "Genre merges",
        "genreMergesEdit",
        "Genre names merged into one, one From=To per line",
        terms=("merge", "synonym", "Pop Rock", "Hip-Hop/Rap", "General", "Music", "genre"),
    ),
    _Row(
        "genre_restore_sources",
        "Genre repair: sources",
        "genreRestoreSourcesComboBox",
        "Where the genre repair takes a junk or missing genre's real genre from, in order",
        _SOURCE_ORDERS,
        terms=("MusicBrainz", "backup", "mirror", "restore", "genre repair"),
    ),
    _Row(
        "genre_repair_scope",
        "Genre repair: files",
        "genreRepairScopeComboBox",
        "Whether the genre repair also fills files without a genre",
        (
            ("Junk and missing genres · Recommended", "junk_and_missing"),
            ("Junk genres only", "junk_only"),
        ),
        terms=("no genre", "missing genre", "genre repair"),
    ),
    _Row(
        "genre_restore_mirror_roots",
        "Genre repair: mirror folders",
        "genreRestoreMirrorRootsEdit",
        "Folders that mirror each Library root, one <library root>=<mirror folder> per line",
        terms=("mirror", "backup copy", "genre repair", "E:"),
    ),
    # 0.8.37 part QX: genres an older write lost.
    _Row(
        "genre_loss_restore",
        "Genre repair: genres an older write lost",
        "genreLossRestoreComboBox",
        "Whether the genre repair proposes the genres an older write dropped",
        (
            ("When the write kept the first genre · Recommended", "collapsed"),
            ("Also when the first genre changed since", "all"),
            ("Off", "off"),
        ),
        terms=("lost genres", "first genre", "FLAC", "genre repair", "multi-value"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}
_LIST_FIELDS: Final = frozenset(
    {
        "junk_genres",
        "genre_descriptor_values",
        "genre_content_labels",
        "genre_merges",
        "genre_restore_mirror_roots",
    }
)


def lastfm_settings_row(control: QWidget, *, artwork: bool) -> QWidget:
    """Keep terms available even when the genre checkbox is disabled."""
    kind = "Artwork" if artwork else "Genre"
    row = QWidget()
    row.setObjectName(f"lastfm{kind}Row")
    layout = QVBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(control)
    notices = [LASTFM_PERSONAL_USE]
    if artwork:
        notices.append(LASTFM_ARTWORK_WARNING)
    elif not lastfm_tags_attribution_ready():
        notices.append("Genre lookups are off until Last.fm gives written approval.")
    for text in notices:
        notice = QLabel(text)
        notice.setTextFormat(Qt.TextFormat.PlainText)
        notice.setWordWrap(True)
        layout.addWidget(notice)
    terms = QPushButton("Last.fm API terms")
    terms.setObjectName(f"lastfm{kind}TermsButton")
    terms.setAccessibleName("Open Last.fm API terms in your browser")
    terms.setMinimumHeight(28)
    terms.setToolTip(LASTFM_API_TERMS_URL)
    layout.addWidget(terms, 0, Qt.AlignmentFlag.AlignLeft)
    failure = QLabel()
    failure.setTextFormat(Qt.TextFormat.PlainText)
    failure.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    failure.setWordWrap(True)
    failure.hide()
    layout.addWidget(failure)

    def open_terms() -> None:
        if QDesktopServices.openUrl(QUrl(LASTFM_API_TERMS_URL)):
            failure.hide()
        else:
            failure.setText(f"Could not open your browser. Visit {LASTFM_API_TERMS_URL}")
            failure.show()

    terms.clicked.connect(open_terms)
    return row


class GenreSettingsGroup:
    """Build, load and read the Genres rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.controls: dict[str, QCheckBox | QComboBox | QPlainTextEdit] = {}
        for row in ROWS:
            control: QCheckBox | QComboBox | QPlainTextEdit
            if row.field in _LIST_FIELDS:
                edit = QPlainTextEdit()
                edit.setMaximumHeight(160 if row.field == "genre_merges" else 96)
                control = edit
            elif row.checkbox_text:
                control = WrappingCheckBox(row.checkbox_text)
            else:
                combo = QComboBox()
                for label, value in row.choices:
                    combo.addItem(label, value)
                control = combo
            control.setObjectName(row.object_name)
            control.setAccessibleName(row.accessible)
            set_search_terms(control, *row.terms)
            self.controls[row.field] = control
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in ROWS:
            control: QWidget = self.controls[row.field]
            if row.field == "genre_lastfm_tags":
                control = lastfm_settings_row(control, artwork=False)
            form.addRow(row.label, control)

    def set_values(self, settings: UserSettings) -> None:
        self._lastfm_saved_opt_in = settings.genre_lastfm_tags
        for field, control in self.controls.items():
            value = getattr(settings, field)
            if isinstance(control, QPlainTextEdit):
                control.setPlainText("\n".join(str(item) for item in value))
                continue
            if isinstance(control, QCheckBox):
                if field == "genre_lastfm_tags":
                    ready = lastfm_tags_attribution_ready()
                    control.setEnabled(ready)
                    if not ready:
                        control.setToolTip(LASTFM_TAGS_ATTRIBUTION_HOLD)
                        control.setAccessibleDescription(LASTFM_TAGS_ATTRIBUTION_HOLD)
                    value = value and ready
                control.setChecked(bool(value))
                continue
            stored = ",".join(value) if isinstance(value, list) else str(value)
            index = control.findData(stored)
            if index < 0 and field == "genre_restore_sources":
                control.addItem(f"Custom: {stored.replace(',', ', ')}", stored)
                index = control.count() - 1
            control.setCurrentIndex(max(index, 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        found: dict[str, Any] = {}
        for field, control in self.controls.items():
            if isinstance(control, QPlainTextEdit):
                found[field] = [
                    line.strip() for line in control.toPlainText().splitlines() if line.strip()
                ]
            elif field == "genre_lastfm_tags" and not lastfm_tags_attribution_ready():
                found[field] = self._lastfm_saved_opt_in
            elif isinstance(control, QCheckBox):
                found[field] = control.isChecked()
            elif field == "genre_restore_sources":
                found[field] = [part for part in str(control.currentData()).split(",") if part]
            else:
                found[field] = str(control.currentData())
        return found

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self.controls)


__all__ = ["ROWS", "ROW_LABELS", "GenreSettingsGroup"]
