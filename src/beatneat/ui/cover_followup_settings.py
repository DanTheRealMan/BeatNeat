"""Settings rows for Full Auto covers, Discogs singles and the second Plex poster check.

Settings > Library (Full Auto):

* Covers without a candidate (``full_auto_cover_only_without_candidate``): a held track's
  reviewed cover, or a cover-only retry, whose file has no current Review candidate is written
  as a candidate-free cover-only write (artwork.cover_only);
* Compilation sleeves as folder art (``full_auto_quarantine_compilation_folder_art``): the
  folder images a batch's tracks left behind when they moved off a compilation go to managed
  recovery.

Settings > Artwork: linked Discogs releases for singles, EPs and releases before 1970
(``artwork_linked_discogs_for_singles``) and the Discogs search for a single's own 7-inch and
78 rpm releases (``artwork_discogs_single_search``).

Settings > Integrations: a second delayed Plex poster check (``plex_second_poster_recheck``).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QFormLayout

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

COVER_ONLY_ROW = "Covers without a candidate"
SLEEVE_ROW = "Compilation sleeves as folder art"
LINKED_SINGLES_ROW = "Linked Discogs for singles"
SINGLE_SEARCH_ROW = "Discogs single releases"
SECOND_RECHECK_ROW = "Check posters twice"


class FullAutoCoverSettingsGroup:
    """Settings > Library: the Full Auto cover rules (both on by default)."""

    def __init__(self, settings: UserSettings) -> None:
        self.cover_only = WrappingCheckBox("Write a reviewed cover without a Review candidate")
        self.cover_only.setObjectName("fullAutoCoverOnlyWithoutCandidateCheckBox")
        self.cover_only.setAccessibleName(
            "Write a held track's reviewed cover even when the track has no Review candidate"
        )
        self.cover_only.setToolTip(
            "On by default. A track Full Auto holds that has a reviewed cover, or a "
            "cover-only retry, but no current Review candidate (research found nothing, "
            "or its tags were already right) gets that cover as a cover-only write "
            "without a candidate: the same image checks, backup, verification and Undo; "
            "the tags and the name stay. Off: such a cover is reported and not written."
        )
        set_search_terms(self.cover_only, "cover only", "without candidate", "no candidate cover")
        self.sleeve = WrappingCheckBox(
            "Move a compilation's sleeve out of the folders it no longer fits"
        )
        self.sleeve.setObjectName("fullAutoQuarantineSleeveFolderArtCheckBox")
        self.sleeve.setAccessibleName(
            "Move the folder images of a compilation the batch moved its tracks off to managed "
            "recovery"
        )
        self.sleeve.setToolTip(
            "On by default. When a Full Auto batch moves a folder's tracks off a compilation "
            "(a chart or promo series, or a Various Artists album) to their own albums, the "
            "folder's Folder.jpg or AlbumArt images that show no album of the folder are the "
            "compilation's sleeve, which Plex shows as every album's poster: they are moved to "
            "managed recovery in the backup folder (Tools > Folder artwork can restore "
            "them) "
            "and the albums' posters are checked again. Intake folders and their subfolders "
            "keep their images, as does any album that still embeds the image. Off: the folders "
            "are only reported."
        )
        set_search_terms(self.sleeve, "folder art", "folder.jpg", "compilation sleeve")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(COVER_ONLY_ROW, self.cover_only)
        form.addRow(SLEEVE_ROW, self.sleeve)

    def set_values(self, settings: UserSettings) -> None:
        self.cover_only.setChecked(settings.full_auto_cover_only_without_candidate)
        self.sleeve.setChecked(settings.full_auto_quarantine_compilation_folder_art)

    def values(self) -> dict[str, Any]:
        return {
            "full_auto_cover_only_without_candidate": self.cover_only.isChecked(),
            "full_auto_quarantine_compilation_folder_art": self.sleeve.isChecked(),
        }


class ArtworkSinglesSettingsGroup:
    """Settings > Artwork: Discogs for singles, EPs and releases before 1970 (on by default)."""

    def __init__(self, settings: UserSettings) -> None:
        self.linked_singles = WrappingCheckBox(
            "Always check the linked Discogs releases of singles, EPs and pre-1970 releases"
        )
        self.linked_singles.setObjectName("artworkLinkedDiscogsSinglesCheckBox")
        self.linked_singles.setAccessibleName(
            "Artwork discovery always checks the linked Discogs releases of a single, an EP or a "
            "release before 1970"
        )
        self.linked_singles.setToolTip(
            "On by default. For a single, an EP or a release before 1970 every artwork "
            "search asks the Discogs releases MusicBrainz links for their images (a "
            "pre-LP single's sleeve or label scan), whatever the number of covers found. "
            "The search result says why. Off: only Linked Discogs releases above, or "
            "fewer than three covers, asks them."
        )
        set_search_terms(
            self.linked_singles, "discogs singles", "label scan", "pre-1970", "linked discogs"
        )
        self.single_search = WrappingCheckBox(
            "Search Discogs for a single's 7-inch and 78 rpm releases"
        )
        self.single_search.setObjectName("artworkDiscogsSingleSearchCheckBox")
        self.single_search.setAccessibleName(
            "Search Discogs for a single's or an EP's own 7-inch, 10-inch, 45 and 78 rpm releases"
        )
        self.single_search.setToolTip(
            "On by default; needs the Discogs catalog (Settings > Identification and research) and "
            "its token. For "
            "a single or an EP, Discogs is searched by artist and song title for its own 7-inch, "
            "10-inch, 45 and 78 rpm (shellac) releases, and their sleeve or label image is "
            "offered; another act's single of the song is left out. Off: only album masters "
            "are searched."
        )
        set_search_terms(self.single_search, "78 rpm", "7-inch", "shellac", "discogs single")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(LINKED_SINGLES_ROW, self.linked_singles)
        form.addRow(SINGLE_SEARCH_ROW, self.single_search)

    def set_values(self, settings: UserSettings) -> None:
        self.linked_singles.setChecked(settings.artwork_linked_discogs_for_singles)
        self.single_search.setChecked(settings.artwork_discogs_single_search)

    def values(self) -> dict[str, Any]:
        return {
            "artwork_linked_discogs_for_singles": self.linked_singles.isChecked(),
            "artwork_discogs_single_search": self.single_search.isChecked(),
        }


class PlexPosterRecheckSettingsGroup:
    """Settings > Integrations: a second delayed Plex poster check (on by default)."""

    def __init__(self, settings: UserSettings) -> None:
        self.second_recheck = WrappingCheckBox(
            "Check the album posters a second time after a batch"
        )
        self.second_recheck.setObjectName("plexSecondPosterRecheckCheckBox")
        self.second_recheck.setAccessibleName(
            "Full Auto checks the album posters it changed a second time, one delay later"
        )
        self.second_recheck.setToolTip(
            "On by default. Full Auto checks the Plex album posters it changed once more, one "
            "settle delay after its first delayed check, and synchronizes any poster Plex put "
            "back (Plex re-analyses a changed file in the background). Off: one delayed check."
        )
        set_search_terms(self.second_recheck, "poster", "plex poster", "recheck")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(SECOND_RECHECK_ROW, self.second_recheck)

    def set_values(self, settings: UserSettings) -> None:
        self.second_recheck.setChecked(settings.plex_second_poster_recheck)

    def values(self) -> dict[str, Any]:
        return {"plex_second_poster_recheck": self.second_recheck.isChecked()}


__all__ = [
    "COVER_ONLY_ROW",
    "LINKED_SINGLES_ROW",
    "SECOND_RECHECK_ROW",
    "SINGLE_SEARCH_ROW",
    "SLEEVE_ROW",
    "ArtworkSinglesSettingsGroup",
    "FullAutoCoverSettingsGroup",
    "PlexPosterRecheckSettingsGroup",
]
