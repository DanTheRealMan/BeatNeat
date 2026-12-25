"""Settings > Tags and names: artist credits and canonical spelling."""

from __future__ import annotations

from typing import cast

from PySide6.QtWidgets import QCheckBox, QComboBox

from beatneat.config import UserSettings
from beatneat.ui import review_messages as words
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors


class ArtistNamingSettingsGroup(ScalarSettingsEditors):
    rows = (
        ScalarSettingRow(
            "featured_artist_policy",
            "Featured-artist credit",
            "featuredArtistPolicyComboBox",
            "",
            "choice",
            (
                ("Primary artist only (remove featured artist) · Recommended", "primary_only"),
                ("Include and standardize featured artist", "include_featured"),
            ),
            tooltip=(
                "Remove the featured artist from the proposed Artist tag, or include it using "
                "the standard format selected below. The complete provider credit remains in "
                "evidence."
            ),
        ),
        ScalarSettingRow(
            "featured_artist_join_style",
            "Featured-artist format",
            "featuredArtistJoinStyleComboBox",
            "",
            "choice",
            (
                ("feat. · Recommended", "feat."),
                ("featuring", "featuring"),
                ("ft.", "ft."),
            ),
            tooltip=(
                "Standard spelling used between primary and featured artists when featured "
                "artists are included. Existing feat., featuring, and ft. variants normalize to "
                "this value."
            ),
        ),
        ScalarSettingRow(
            "artist_name_canonical_source",
            "Artist name spelling",
            "artistNameSourceComboBox",
            "Canonical artist spelling source",
            "choice",
            (
                ("Plex's matched artist, then MusicBrainz · Recommended", "plex"),
                ("MusicBrainz, then Plex's matched artist", "musicbrainz"),
            ),
            tooltip=(
                "Where an artist's one exact spelling comes from when you have not chosen one: "
                "the title of Plex's agent-matched artist (look-alike stand-ins written as the "
                "real characters) or MusicBrainz's name; then the spelling most files use. "
                "Library > Artist Names writes it, and approvals and Full Auto converge to it."
            ),
        ),
        ScalarSettingRow(
            "approved_credit_spelling",
            "Approved credit spelling",
            "approvedCreditSpellingComboBox",
            "The spelling approved artist and album-artist credits are written in",
            "choice",
            (
                ("The Library's spelling · Recommended", "library"),
                ("As researched", "as_researched"),
            ),
            terms=("artist spelling", "credit spelling", "plex artist", "split artist"),
            tooltip=(
                "An approved artist or album artist is written in the spelling the Library (and "
                "so Plex) already uses for that act: the recorded spelling, else the most common "
                "one, else without a quoted nickname, the diacritics a provider dropped or as a "
                'MusicBrainz alias; so a candidate\'s "Tony Toni Tone" does not become a second '
                'Plex artist beside "Tony! Toni! Toné!".'
            ),
        ),
        ScalarSettingRow(
            "fill_missing_sort_names",
            "Fill missing sort names",
            "fillMissingSortNamesCheckBox",
            "",
            "switch",
            terms=("artist sort", "album artist sort", "filing", "MusicBrainz"),
        ),
        ScalarSettingRow(
            "fill_missing_song_artists",
            "Save each song artist separately",
            "fillMissingSongArtistsCheckBox",
            "",
            "switch",
            terms=("artists", "collaborations", "guests", "MusicBrainz", "Navidrome"),
        ),
        ScalarSettingRow(
            "song_artists_id3v24",
            "Change older MP3 tags for the list",
            "songArtistsId3v24CheckBox",
            "",
            "switch",
            terms=("ID3v2.3", "ID3v2.4", "tag version", "car stereo", "artists"),
        ),
        # 0.9.8: artist names in your own alphabet.
        ScalarSettingRow(
            "artist_names_alphabet",
            "Artist names in your alphabet",
            "artistNamesAlphabetCheckBox",
            "Write artist names in your alphabet",
            "switch",
            text="Write artist names in your alphabet",
            terms=("alphabet", "script", "Latin", "Cyrillic", "Japanese", "transliteration"),
            tooltip=(
                "Write an artist's name in your alphabet, using its MusicBrainz name for your "
                "language: Тихий Лис becomes Tikhiy Lis. Library > Artist names previews each "
                "change."
            ),
        ),
        ScalarSettingRow(
            "artist_names_alphabet_languages",
            "Language of the names",
            "artistNamesAlphabetLanguagesLineEdit",
            "Language codes of the names, in order",
            "text",
            text="en",
            text_limit=200,
            terms=("language", "locale", "alias"),
            tooltip=(
                "MusicBrainz language codes in order, separated by commas: en, de, ja. The "
                "first language with a name for the artist is used."
            ),
        ),
        ScalarSettingRow(
            "artist_names_alphabet_scripts",
            "Alphabets you read",
            "artistNamesAlphabetScriptsLineEdit",
            "The alphabets you read",
            "text",
            text="Latin",
            text_limit=300,
            terms=("alphabet", "script", "Cyrillic", "Greek", "Korean"),
            tooltip=(
                "Names written only in these alphabets never change. Separate them with "
                "commas: Latin, Cyrillic, Greek, Arabic, Hebrew, Chinese characters, Japanese "
                "kana, Korean, Thai, Devanagari, Armenian, Georgian."
            ),
        ),
    )

    def __init__(self, settings: UserSettings) -> None:
        super().__init__(settings)
        sorts = cast(QCheckBox, self.controls["fill_missing_sort_names"])
        sorts.setText(words.FILL_SORT_NAMES_SWITCH())
        sorts.setAccessibleName(words.FILL_SORT_NAMES_SWITCH())
        sorts.setToolTip(words.FILL_SORT_NAMES_EXAMPLE())
        policy = cast(QComboBox, self.controls["featured_artist_policy"])
        style = self.controls["featured_artist_join_style"]

        def update_style() -> None:
            style.setEnabled(policy.currentData() == "include_featured")

        policy.currentIndexChanged.connect(update_style)
        update_style()
        alphabet = cast(QCheckBox, self.controls["artist_names_alphabet"])
        alphabet_rows = (
            self.controls["artist_names_alphabet_languages"],
            self.controls["artist_names_alphabet_scripts"],
        )

        def update_alphabet() -> None:
            for control in alphabet_rows:
                control.setEnabled(alphabet.isChecked())

        alphabet.toggled.connect(update_alphabet)
        update_alphabet()
