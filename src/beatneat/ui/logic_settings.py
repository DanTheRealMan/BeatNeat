"""Settings rows for logic decisions made selectable: the Discogs single search, store graphics,
the held tracks Full Auto settles and a Plex sync's album splits.

Settings > Artwork:

* the Discogs single search's choices, checked against real Discogs responses
  (``artwork_discogs_single_requests``, ``artwork_discogs_single_eps``,
  ``artwork_discogs_single_offer_reissues``, ``artwork_discogs_single_offer_undated``,
  ``artwork_discogs_single_year_window``, ``artwork_discogs_single_countries``);
* what Full Auto does when a pre-1970 single's best cover is a store graphic
  (``full_auto_store_graphic_cover``; by default the current cover stays; "hold" holds the whole
  track, "hold_cover" holds only the cover) and whether an album change that keeps the previous
  album's cover because of it is flagged (``full_auto_store_graphic_album_change``; flagged by
  default).

Settings > Library (Full Auto): kept live and remix sources
(``full_auto_keep_live_remix_sources``) and the album-folder size of "Verified correct as is"
(``full_auto_album_folder_min_tracks``). The stale and pending reviewer decisions are in
``ui/reviewer_decision_settings.py``.

Settings > Integrations: whether a Plex sync merges the album containers it split
(``plex_merge_sync_album_splits``).

``SETTING_DETAILS`` holds the verbose informational of these settings: what it decides, each
option and its effect, the default and why, and its interactions. Each control shows it as its
tooltip. ``V0772B_SETTING_DETAILS`` does the same for the old-cover flag
(``full_auto_store_graphic_album_change``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QLineEdit, QSpinBox

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

SINGLE_REQUESTS_ROW: Final = "Discogs searches per single"
SINGLE_EPS_ROW: Final = "EPs in the single search"
SINGLE_REISSUES_ROW: Final = "Reissues in the single search"
SINGLE_UNDATED_ROW: Final = "Undated releases in the single search"
SINGLE_YEAR_WINDOW_ROW: Final = "Years after the original year"
SINGLE_COUNTRIES_ROW: Final = "Preferred pressing countries"
STORE_GRAPHIC_ROW: Final = "Store graphics of pre-1970 singles"
STORE_GRAPHIC_ALBUM_CHANGE_ROW: Final = "Old cover after an album change"
LIVE_REMIX_ROW: Final = "Live and remix sources"
ALBUM_FOLDER_ROW: Final = "Album folder size"
PLEX_SPLITS_ROW: Final = "Album containers a sync split"
STALE_ROUTE_ROW: Final = "Stale decisions"
PENDING_ATTENTION_ROW: Final = "Pending decisions"

SETTING_DETAILS: Final[dict[str, str]] = {
    "artwork_discogs_single_requests": (
        "What it decides: how many Discogs database searches one single or EP may cost when "
        "artwork discovery (and so Full Auto) looks for the song's own 7-inch, 10-inch, 45 and "
        "78 rpm releases. It applies only while Discogs single releases is on, with the Discogs "
        "catalog and its token. The searches run in this order and stop as soon as one finds "
        "an original single (dated, no reissue, within the year window): 1. 78s (format "
        "Shellac) of the original year, for a single up to 1959; 2. singles (format Single) of "
        "the original year; 3. the unfiltered search, which answers a small catalog whole; "
        "4. 78s of any year. A single after 1959 asks only 2 and 3; an EP asks its own EPs of "
        "the year, then the unfiltered search. Each search is one request at Discogs' limit of "
        "one per second, so 3 costs at most three seconds per single; a search already cached "
        "(30 days; 12 hours for an empty answer) costs nothing. Range 1-6. Default 3: in sample "
        "Discogs searches the first or second search found the originals (Bill Haley's 1954 "
        "78s, the Kingsmen's 1963 45s) and the third covers the small catalogs. Raise it when "
        "original 78s are missing; lower it to speed up large batches."
    ),
    "artwork_discogs_single_eps": (
        "What it decides: where an EP (a four-track 7-inch, a maxi-single or a mini-album) "
        "that carries the song ranks among the Discogs releases offered for a single. After "
        "the singles (default): singles and 78s first, EPs after them; a search for a 1956 "
        "Elvis Presley single, for example, offers mostly four-track EPs above the single, and "
        "an EP's sleeve is not the single's. With the singles: EPs rank like singles. "
        "Never: an EP is not offered for a single. An EP's own search (the release is an EP) "
        "always prefers EPs, whatever this setting. Only the Discogs single search is "
        "affected; the offered covers still pass the usual ranking, the another-act check and "
        "the store-graphic rule."
    ),
    "artwork_discogs_single_offer_reissues": (
        "What it decides: whether a Discogs release marked Reissue, Repress or Remastered may "
        "be offered for a single whose original year is known. Off (default): such releases "
        "are left out, because a reissue's sleeve or label is a later design (such as a 1973 "
        "French or a 1981 UK reissue of a 1950s single), not the original. On: they are "
        "offered after every original release. Without a known year a reissue is always "
        "offered, after the originals. Unofficial releases (bootlegs, such as Thai Patti Page "
        "EPs) are never offered, whatever this setting: a bootleg is never the single's own "
        "artwork."
    ),
    "artwork_discogs_single_offer_undated": (
        "What it decides: whether a Discogs release without a year may be offered for a "
        "single. On (default): only as a last resort, when no dated release of the song is "
        "left after the other rules, and ranked last; an undated release is often a reissue "
        "or a bootleg (a search for a Patti Page single, for example, offers five undated "
        "releases and no dated one, two of them unofficial). Off: an undated release is never "
        "offered, so a single with only undated releases gets no cover from this search."
    ),
    "artwork_discogs_single_year_window": (
        "What it decides: how many years after the song's original year a Discogs release "
        "still counts as an original pressing. Later releases are left out; those within the "
        "window rank by their distance from the original year (the original year first). "
        "Range 0-10. Default 2: a foreign first issue often came out a year or two later (Bill "
        "Haley's 1955 German and 1956 Australian 78s of the 1954 single). 0 keeps only the "
        "original year."
    ),
    "artwork_discogs_single_countries": (
        "What it decides: which pressing countries rank first among the Discogs releases of "
        "one year and format, after the release's own country (the country MusicBrainz gives "
        "the candidate release, such as US or GB, read as Discogs names it). Write Discogs "
        "country names, comma-separated, in order of preference (for example US, UK, Canada); "
        "at most eight, each once; empty prefers only the release's own country. Default US, "
        "UK: many 1950s and 1960s singles were pressed in a dozen countries in their first "
        "year (for example 1956 pressings from Spain, New Zealand and South Africa), and the "
        "US or UK first issue is usually the one meant. It only reorders the offers; it costs "
        "no request."
    ),
    "full_auto_store_graphic_cover": (
        "What it decides: what Full Auto does when the best cover it found for a single, an "
        "EP or a release before 1970 is a store graphic: an Apple or Deezer image whose design "
        "no Cover Art Archive or Discogs image of the release shows (a graphic made for the "
        "download store, not the record's sleeve or label; artwork discovery marks it "
        "non_original store_graphic). Keep the current cover (default): the file's current "
        "cover stays, and a file without a cover gets the graphic, which is better than none. "
        "Never embed the store graphic: the current cover stays, and a file without one stays "
        "without. Embed the store graphic: the graphic is embedded like any other cover. Hold "
        "the whole track for review: nothing is written, no tags, no name, no cover and no "
        "Plex step; the track requires attention (outcome store_graphic_cover_held), stays in "
        "Review unapproved, names the values it would have written and joins the artwork retry "
        "list. Full Auto decides it before its own approval, with the same discovery its cover "
        "step then reuses; a reviewer's existing approval is kept. Write the tags, hold the "
        "cover for review: the tags are written as approved and only the cover waits for a "
        "reviewer. A track whose route embeds no cover (an identity-only approval, a kept "
        "album that has a cover) is never held. A reviewed cover (artwork_choices, a cover "
        "decision) is always the reviewer's, and a cover a reviewer wrote with "
        "artwork.cover_only is kept, so the next pass writes the track. Compatibility: an older "
        "saved setting or settings profile whose Hold meant the cover-only hold now holds the "
        "whole track; choose Write the tags, hold the cover to hold only the cover. Each track "
        "reports artwork_store_graphic and the batch store_graphic_cover_counts. A Full "
        "Auto preview binds a choice other than the default, so changing it after the preview "
        "refuses that confirmation."
    ),
    "reviewer_decision_stale_route": (
        "What it decides: what Full Auto does when a recorded review decision no longer "
        "fits. The file's audio or kept tags might have changed, complete research might "
        "no longer offer the chosen release, or Undo might have restored the old tags. "
        "Take the ordinary route (default): Full Auto uses its normal evidence rules. The "
        "decision stays recorded as stale, the item explains why and the batch counts it. "
        "Take the ordinary route and flag it: Full Auto also calls out the track for "
        "attention. Hold the track: it waits for you before any write. Revoke a stale "
        "decision or record a new one before using it again. Older settings profiles take "
        "the ordinary route by default."
    ),
    "reviewer_decision_pending_attention": (
        "What it decides: whether a track whose reviewer decision names a release research "
        "has not offered yet (research is incomplete, for example a provider was unavailable) "
        "is listed for attention. Off (default): Full Auto writes nothing for it and leaves it "
        "quietly (outcome reviewer_decision_pending) until research "
        "offers the release, when the decision becomes the track's approval. On: the same, "
        "and the track requires attention, so it appears among the attention items. The "
        "decision itself never changes."
    ),
    "full_auto_keep_live_remix_sources": (
        "What it decides: what Full Auto does with a held track whose file comes from a live "
        "or remix album when research proposed another recording of the song (the studio or "
        "album version). On (default): the current tags are kept and the Review row is closed "
        "as Kept current: live or remix source (outcome kept_source_version; a reviewer can "
        "reopen it); without it such tracks go back to Review on every pass. Off: such tracks "
        "stay in Review for a reviewer. A chart or promo compilation-series album is never "
        "settled either way (Hold compilation albums)."
    ),
    "full_auto_album_folder_min_tracks": (
        "What it decides: when a held track counts as part of a consistent album folder and is "
        "settled as Verified correct as is (research proposed another release, but the folder "
        "agrees with the track's tags). The folder must hold at least this many tracks of the "
        "track's album, all with the same album artist; the album must not be a compilation "
        "title or a chart series, and its artist must match the album artist. Range 2-20. "
        "Default 3. Raise it to settle only fuller album folders; 2 also settles "
        "two-track folders. A reviewer can reopen a settled row in Review."
    ),
    "plex_merge_sync_album_splits": (
        "What it decides: whether a Plex sync merges the parts of a split album. Plex makes a "
        "new album for every track whose Album Artist or Album a sync edits. On (default): "
        "after its edits the sync puts those tracks into one album again. It can also merge an "
        "album that Plex had split before. Sync to Plex lists such an album and asks first. A "
        "sync that does not ask (the automatic update, Full Auto, Bulk Apply, a schedule) merges "
        "it only inside one folder. It holds an album whose files are in different folders, also "
        "when each disc has its own. Activity names each merged and each held album. The "
        "duplicate-album keep-separate rules decide first. Plex merges have no "
        "automatic Undo (Split Apart in Plex Web). Off: nothing is merged; every split is "
        "reported (merge_disabled, skipped cohorts) for plex.album_duplicates.consolidate or "
        "Plex Web. A Plex sync preview binds the setting when it is off. The artist-name "
        "unification's own merge_album_splits argument still decides for its own albums."
    ),
}


# 0.7.72: the verbose informational (the tooltip) of the old-cover flag.
V0772B_SETTING_DETAILS: Final[dict[str, str]] = {
    "full_auto_store_graphic_album_change": (
        "What it decides: what Full Auto reports when an album change is written but the file "
        "keeps its previous album's cover because of Store graphics of pre-1970 singles: the "
        "current cover was kept instead of a store graphic (Keep the current cover, or Never "
        "embed with a cover) or the cover was held with Write the tags, hold the cover. A file "
        "retagged from a compilation to its single would otherwise keep the compilation's "
        "cover, which Plex shows for the single. Flag it as the previous album's cover "
        "(default, so an album change that keeps an old compilation cover is seen): the track "
        "requires attention, reports artwork_stale (artwork_stale_reason "
        "store_graphic_kept_current or store_graphic_cover_held) and joins the artwork retry "
        "list, as every other route that keeps an old cover does; the batch counts it in "
        "artwork_stale_count. Report it in the warning only: the store-graphic warning without "
        "attention. The old cover is never removed either way. A cover a reviewer wrote "
        "(artwork.cover_only) is the reviewer's and never flagged; a whole-track hold writes "
        "nothing, so there is nothing to flag. Reporting only: not bound into the Full Auto "
        "preview."
    ),
}


def _details(field: str) -> str:
    return SETTING_DETAILS.get(field) or V0772B_SETTING_DETAILS[field]


def _combo(
    object_name: str, accessible: str, field: str, options: tuple[tuple[str, str], ...]
) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(object_name)
    combo.setAccessibleName(accessible)
    for label, value in options:
        combo.addItem(label, value)
    combo.setToolTip(_details(field))
    return combo


def _select(combo: QComboBox, value: str) -> None:
    index = combo.findData(value)
    combo.setCurrentIndex(max(index, 0))


class DiscogsSingleSearchSettingsGroup:
    """Settings > Artwork: the Discogs single search's choices."""

    def __init__(self, settings: UserSettings) -> None:
        self.requests = QSpinBox()
        self.requests.setObjectName("artworkDiscogsSingleRequestsSpinBox")
        self.requests.setAccessibleName("Discogs searches one single may cost")
        self.requests.setRange(1, 6)
        self.requests.setToolTip(_details("artwork_discogs_single_requests"))
        set_search_terms(self.requests, "discogs requests", "78 rpm", "shellac", "single search")
        self.eps = _combo(
            "artworkDiscogsSingleEpsComboBox",
            "Where an EP ranks in the Discogs single search",
            "artwork_discogs_single_eps",
            (
                ("After the singles and 78s", "after_singles"),
                ("With the singles", "with_singles"),
                ("Never for a single", "never"),
            ),
        )
        set_search_terms(self.eps, "EP", "extended play", "single search")
        self.reissues = WrappingCheckBox("Offer reissues after the originals")
        self.reissues.setObjectName("artworkDiscogsSingleReissuesCheckBox")
        self.reissues.setAccessibleName(
            "Offer a single's Discogs reissues after its original releases"
        )
        self.reissues.setToolTip(_details("artwork_discogs_single_offer_reissues"))
        set_search_terms(self.reissues, "reissue", "repress", "bootleg", "unofficial")
        self.undated = WrappingCheckBox("Offer an undated release when nothing dated is found")
        self.undated.setObjectName("artworkDiscogsSingleUndatedCheckBox")
        self.undated.setAccessibleName(
            "Offer an undated Discogs release only when no dated release is found"
        )
        self.undated.setToolTip(_details("artwork_discogs_single_offer_undated"))
        set_search_terms(self.undated, "undated", "no year", "single search")
        self.year_window = QSpinBox()
        self.year_window.setObjectName("artworkDiscogsSingleYearWindowSpinBox")
        self.year_window.setAccessibleName(
            "Years after the original year a Discogs single release still counts"
        )
        self.year_window.setRange(0, 10)
        self.year_window.setSuffix(" years")
        self.year_window.setToolTip(_details("artwork_discogs_single_year_window"))
        set_search_terms(self.year_window, "original year", "year window", "later pressing")
        self.countries = QLineEdit()
        self.countries.setObjectName("artworkDiscogsSingleCountriesEdit")
        self.countries.setAccessibleName(
            "Pressing countries ranked first in the Discogs single search, comma-separated"
        )
        self.countries.setPlaceholderText("US, UK")
        self.countries.setMaxLength(400)
        self.countries.setToolTip(_details("artwork_discogs_single_countries"))
        set_search_terms(self.countries, "country", "pressing country", "US UK")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(SINGLE_REQUESTS_ROW, self.requests)
        form.addRow(SINGLE_EPS_ROW, self.eps)
        form.addRow(SINGLE_REISSUES_ROW, self.reissues)
        form.addRow(SINGLE_UNDATED_ROW, self.undated)
        form.addRow(SINGLE_YEAR_WINDOW_ROW, self.year_window)
        form.addRow(SINGLE_COUNTRIES_ROW, self.countries)

    def set_values(self, settings: UserSettings) -> None:
        self.requests.setValue(settings.artwork_discogs_single_requests)
        _select(self.eps, settings.artwork_discogs_single_eps)
        self.reissues.setChecked(settings.artwork_discogs_single_offer_reissues)
        self.undated.setChecked(settings.artwork_discogs_single_offer_undated)
        self.year_window.setValue(settings.artwork_discogs_single_year_window)
        self.countries.setText(settings.artwork_discogs_single_countries)

    def values(self) -> dict[str, Any]:
        return {
            "artwork_discogs_single_requests": self.requests.value(),
            "artwork_discogs_single_eps": str(self.eps.currentData()),
            "artwork_discogs_single_offer_reissues": self.reissues.isChecked(),
            "artwork_discogs_single_offer_undated": self.undated.isChecked(),
            "artwork_discogs_single_year_window": self.year_window.value(),
            "artwork_discogs_single_countries": self.countries.text(),
        }


class StoreGraphicSettingsGroup:
    """Settings > Artwork: a pre-1970 single's store graphic in Full Auto and the old cover an
    album change keeps because of it."""

    def __init__(self, settings: UserSettings) -> None:
        self.store_graphic = _combo(
            "fullAutoStoreGraphicCoverComboBox",
            "What Full Auto does when a pre-1970 single's best cover is a store graphic",
            "full_auto_store_graphic_cover",
            (
                ("Keep the current cover", "keep_current"),
                ("Never embed the store graphic", "never_embed"),
                ("Embed the store graphic", "embed"),
                # 0.7.72: Hold holds the whole track.
                ("Hold the whole track for review", "hold"),
                # 0.7.72: 0.7.71's cover-only hold, kept as its own choice.
                ("Write the tags, hold the cover for review", "hold_cover"),
            ),
        )
        set_search_terms(
            self.store_graphic, "store graphic", "pre-1970", "apple graphic", "non original"
        )
        self.album_change = _combo(
            "fullAutoStoreGraphicAlbumChangeComboBox",
            "Whether an album change that keeps the previous album's cover because of a store "
            "graphic is flagged",
            "full_auto_store_graphic_album_change",
            (
                ("Flag it as the previous album's cover", "flag"),
                ("Report it in the warning only", "report"),
            ),
        )
        set_search_terms(
            self.album_change, "old cover", "compilation cover", "stale cover", "previous album"
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(STORE_GRAPHIC_ROW, self.store_graphic)
        form.addRow(STORE_GRAPHIC_ALBUM_CHANGE_ROW, self.album_change)

    def set_values(self, settings: UserSettings) -> None:
        _select(self.store_graphic, settings.full_auto_store_graphic_cover)
        _select(self.album_change, settings.full_auto_store_graphic_album_change)

    def values(self) -> dict[str, Any]:
        return {
            "full_auto_store_graphic_cover": str(self.store_graphic.currentData()),
            "full_auto_store_graphic_album_change": str(self.album_change.currentData()),
        }


class FullAutoSettleSettingsGroup:
    """Settings > Library: which held tracks Full Auto settles."""

    def __init__(self, settings: UserSettings) -> None:
        self.live_remix = WrappingCheckBox("Keep a live or remix source's own tags")
        self.live_remix.setObjectName("fullAutoKeepLiveRemixSourcesCheckBox")
        self.live_remix.setAccessibleName(
            "Full Auto keeps the tags of a live or remix source research proposed another "
            "recording for"
        )
        self.live_remix.setToolTip(_details("full_auto_keep_live_remix_sources"))
        set_search_terms(self.live_remix, "live album", "remix", "kept current", "source version")
        self.album_folder = QSpinBox()
        self.album_folder.setObjectName("fullAutoAlbumFolderMinTracksSpinBox")
        self.album_folder.setAccessibleName(
            "Tracks of one album a folder needs before a held track is verified as is"
        )
        self.album_folder.setRange(2, 20)
        self.album_folder.setSuffix(" tracks")
        self.album_folder.setToolTip(_details("full_auto_album_folder_min_tracks"))
        # Not "verified correct as is": that query names Various Artists originals.
        set_search_terms(self.album_folder, "album folder", "folder size", "consistent folder")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(LIVE_REMIX_ROW, self.live_remix)
        form.addRow(ALBUM_FOLDER_ROW, self.album_folder)

    def set_values(self, settings: UserSettings) -> None:
        self.live_remix.setChecked(settings.full_auto_keep_live_remix_sources)
        self.album_folder.setValue(settings.full_auto_album_folder_min_tracks)

    def values(self) -> dict[str, Any]:
        return {
            "full_auto_keep_live_remix_sources": self.live_remix.isChecked(),
            "full_auto_album_folder_min_tracks": self.album_folder.value(),
        }


class PlexSplitMergeSettingsGroup:
    """Settings > Integrations: a Plex sync's own album splits."""

    def __init__(self, settings: UserSettings) -> None:
        self.merge_splits = WrappingCheckBox("Merge the album containers a sync split")
        self.merge_splits.setObjectName("plexMergeSyncAlbumSplitsCheckBox")
        self.merge_splits.setAccessibleName(
            "A Plex sync merges the album containers it split itself"
        )
        self.merge_splits.setToolTip(_details("plex_merge_sync_album_splits"))
        set_search_terms(self.merge_splits, "album split", "merge albums", "duplicate album")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(PLEX_SPLITS_ROW, self.merge_splits)

    def set_values(self, settings: UserSettings) -> None:
        self.merge_splits.setChecked(settings.plex_merge_sync_album_splits)

    def values(self) -> dict[str, Any]:
        return {"plex_merge_sync_album_splits": self.merge_splits.isChecked()}


__all__ = [
    "ALBUM_FOLDER_ROW",
    "LIVE_REMIX_ROW",
    "PENDING_ATTENTION_ROW",
    "PLEX_SPLITS_ROW",
    "SETTING_DETAILS",
    "SINGLE_COUNTRIES_ROW",
    "SINGLE_EPS_ROW",
    "SINGLE_REISSUES_ROW",
    "SINGLE_REQUESTS_ROW",
    "SINGLE_UNDATED_ROW",
    "SINGLE_YEAR_WINDOW_ROW",
    "STALE_ROUTE_ROW",
    "STORE_GRAPHIC_ALBUM_CHANGE_ROW",
    "STORE_GRAPHIC_ROW",
    "V0772B_SETTING_DETAILS",
    "DiscogsSingleSearchSettingsGroup",
    "FullAutoSettleSettingsGroup",
    "PlexSplitMergeSettingsGroup",
    "StoreGraphicSettingsGroup",
]
