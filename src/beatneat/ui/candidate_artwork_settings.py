"""Settings > Artwork: the Discogs sources of a candidate's artwork discovery.

A reviewer's album search asks the Discogs album-master, single-release and linked-release
sources. A discovery for a Review candidate that does not ask them can miss the original cover
of a track held for "no cover" that a ``reviewer_values`` discovery finds (sometimes only with
the A-side title as the album). The rows:

* Candidate covers: Discogs sources (``artwork_candidate_discogs_sources``): a reviewer's
  discovery of a candidate (``artwork.discover``, ``artwork.discover_many``, Review's artwork
  search) asks them, every discovery does (research and Full Auto too), or none;
* Discogs: search the A-side (``artwork_a_side_album_search``): a release titled "A-Side /
  B-Side" is searched by its A-side too;
* Discogs: Various Artists masters (``artwork_discogs_various_artists_master``): a Discogs album
  master credited to Various Artists that carries the album's title and was first released in
  its year is the album's own cover (Baz Luhrmann's "Something for Everybody", master 278046), or
  it stays another act's album.

Each row's info button and search text come from its settings-reference row and its informational
(``ui/setting_details/artwork.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

SOURCES_ROW: Final = "Candidate covers: Discogs sources"
A_SIDE_ROW: Final = "Discogs: search the A-side"
VARIOUS_MASTER_ROW: Final = "Discogs: Various Artists masters"


class CandidateArtworkSettingsGroup:
    """Build, load and read the candidate-discovery rows of the Artwork settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.sources = QComboBox()
        self.sources.setObjectName("artworkCandidateDiscogsSourcesComboBox")
        self.sources.setAccessibleName(
            "Which discoveries of a researched candidate also ask Discogs masters, singles and "
            "linked releases"
        )
        self.sources.addItem("A reviewer's discovery · Recommended", "review_discovery")
        self.sources.addItem("Every discovery (research and Full Auto too)", "always")
        self.sources.addItem("Never", "never")
        self.sources.setToolTip(
            "A discovery for a researched candidate also asks the Discogs sources a "
            "reviewer's album search asks: the linked Discogs releases whatever the "
            "number of covers found, the Discogs album masters of its album (another "
            "act's left out), and the single search for a release before 1970. By "
            "default, only a search started by a reviewer does this. Using this for every "
            "search adds rate-limited Discogs requests to research and Full Auto."
        )
        set_search_terms(
            self.sources, "discogs master", "candidate artwork", "linked release", "no cover"
        )
        self.a_side = WrappingCheckBox("Search an “A-Side / B-Side” release by its A-side too")
        self.a_side.setObjectName("artworkASideAlbumSearchCheckBox")
        self.a_side.setAccessibleName(
            "Search a release titled A-Side / B-Side on Discogs by its A-side too"
        )
        self.a_side.setToolTip(
            "A single titled “Till the End of Time / Love Letters” is “Till the "
            "End of Time” on Discogs (Decca 18699): the single search and the album-master "
            "search also try the A-side. Default on."
        )
        set_search_terms(self.a_side, "a-side", "b-side", "single title")
        # 0.7.94: a Discogs master credited to Various Artists.
        self.various_master = QComboBox()
        self.various_master.setObjectName("artworkDiscogsVariousArtistsMasterComboBox")
        self.various_master.setAccessibleName(
            "Whether a Discogs album master credited to Various Artists of the album's year is "
            "offered as the album's cover"
        )
        self.various_master.addItem(
            "The album's own when of the album's year · Recommended", "same_year"
        )
        self.various_master.addItem("Another act's album", "another_act")
        self.various_master.setToolTip(
            "Discogs credits an act-presented compilation to “Various”: Baz Luhrmann's "
            "“Something for Everybody” is “Various - Bazmark Inq. Presents Something For "
            "Everybody” (master 278046, 1997). Such a master, titled as the album and first "
            "released in the album's year, is offered as the album's cover, and the album is "
            "also searched on Discogs as free text; or it stays another act's album."
        )
        set_search_terms(
            self.various_master, "various artists", "discogs master", "compilation", "no cover"
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(SOURCES_ROW, self.sources)
        form.addRow(A_SIDE_ROW, self.a_side)
        form.addRow(VARIOUS_MASTER_ROW, self.various_master)

    def set_values(self, settings: UserSettings) -> None:
        self.sources.setCurrentIndex(
            max(0, self.sources.findData(settings.artwork_candidate_discogs_sources))
        )
        self.a_side.setChecked(settings.artwork_a_side_album_search)
        self.various_master.setCurrentIndex(
            max(0, self.various_master.findData(settings.artwork_discogs_various_artists_master))
        )

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "artwork_candidate_discogs_sources": self.sources.currentData(),
            "artwork_a_side_album_search": self.a_side.isChecked(),
            "artwork_discogs_various_artists_master": self.various_master.currentData(),
        }
