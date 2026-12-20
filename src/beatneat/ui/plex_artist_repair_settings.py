"""Settings > Integrations (Plex): Plex artist repair and merge.

How Plex artist items (``plex.artists.repair``) repairs an artist item: whether the title it
sets is locked, whether an agent match that names another act is removed first, whether tracks of
other acts are re-filed by their tags, and what happens to a joint credit sharing an act with the
title; and whether its merge of an artist's duplicate items (``plex.artists.merge``) merges an
item whose tracks are tagged with another spelling of the artist, takes the only
agent-matched item's title as the spelling when the artist-name authority has none, and
which spelling it keeps when two or more of the artist's items are agent-matched under different
spellings (``plex_artist_merge_multi_match_spelling``); and whether a new Various Artists item
merges into the library's Various Artists item after each Plex sync
(``plex_various_artists_after_sync``).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QFormLayout

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

# 0.7.68: the choices of ``plex_artist_merge_multi_match_spelling``.
MULTI_MATCH_SPELLINGS: tuple[tuple[str, str], ...] = (
    ("MusicBrainz spelling (default)", "musicbrainz"),
    ("Spelling of the item with more tracks", "most_tracks"),
    ("Leave for review", "review"),
)
MULTI_MATCH_SPELLING_ROW = "Merge spelling, several matches"
# 0.7.85: plex_various_artists_after_sync.
VARIOUS_ARTISTS_ROW = "Various Artists items"


class PlexArtistRepairSettingsGroup:
    """Build, load and read the Plex artist repair rows of the Plex settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.lock_titles = WrappingCheckBox("Lock the titles a repair sets")
        self.lock_titles.setObjectName("plexArtistRepairLockTitlesCheckBox")
        self.lock_titles.setAccessibleName("Plex artist repair locks the titles it sets")
        self.lock_titles.setToolTip(
            "Plex artist items: a repaired artist's title (and a sort title the repair "
            "sets) is locked in Plex, so the online agent does not rename the item back on its "
            "next refresh (for example to its own styling of Jay-Z). Undo unlocks it "
            "again. Off: the title is set unlocked. Default on."
        )
        self.unmatch = WrappingCheckBox("Remove an agent match that names another act")
        self.unmatch.setObjectName("plexArtistRepairUnmatchCheckBox")
        self.unmatch.setAccessibleName(
            "Plex artist repair removes an agent match that names another act"
        )
        self.unmatch.setToolTip(
            "When an item holds only another act's tracks ('Dan O'Day' holding Alan O'Day's "
            "songs) and no other item is named for that act, the repair names the item after "
            "the tracks. On: the online agent's match (its poster and biography of the other "
            "act) is removed first; Undo matches it again. Off: the match is kept and only the "
            "title is set. Default on."
        )
        self.refile = WrappingCheckBox("Re-file tracks of other acts by their tags")
        self.refile.setObjectName("plexArtistRepairRefileCheckBox")
        self.refile.setAccessibleName("Plex artist repair re-files tracks of other acts")
        self.refile.setToolTip(
            "Tracks Plex lists under an item that names another act are moved, in Plex only, to "
            "the album artist and album their tags name (as Plex sync does). Off: such items are "
            "only reported. Default on."
        )
        self.joint = QComboBox()
        self.joint.setObjectName("plexArtistRepairJointCreditsCombo")
        self.joint.setAccessibleName("Joint-credit tracks under one of their acts")
        self.joint.setToolTip(
            "A track credited to a joint credit that shares an act with the item's title "
            "('Lil Peep & XXXTENTACION' under 'Lil Peep', 'Neil Young & Crazy Horse' under "
            "'Neil Young'). Leave: Plex files a collaboration under one of its acts; it stays. "
            "Re-file: it is moved to the joint credit's own artist like any other act."
        )
        self.joint.addItem("Leave them under the shared act", "leave")
        self.joint.addItem("Re-file them by their tags", "refile")
        self.merge_tags = WrappingCheckBox(
            "Merge only items whose tracks carry the canonical spelling"
        )
        self.merge_tags.setObjectName("plexArtistMergeCanonicalTagsCheckBox")
        self.merge_tags.setAccessibleName(
            "Plex artist merge requires the canonical spelling in the tracks' tags"
        )
        self.merge_tags.setToolTip(
            "Plex artist items, Merge duplicate items: a duplicate item of an artist merges into "
            "the artist's primary item only when every one of its tracks is a file whose album "
            "artist is the canonical spelling; Plex groups tracks by that tag and could split "
            "the others off again (Library > Artist Names writes the tags and merges). Off: the "
            "artist's tracks under another spelling merge too. Default on."
        )
        self.merge_agent_title = WrappingCheckBox(
            "Without an artist-name spelling, use the agent-matched item's title"
        )
        self.merge_agent_title.setObjectName("plexArtistMergeAgentMatchCanonicalCheckBox")
        self.merge_agent_title.setAccessibleName(
            "Plex artist merge takes the only agent-matched item's title as the spelling"
        )
        self.merge_agent_title.setToolTip(
            "When the artist-name authority has no spelling for an artist (it needs a decision) "
            "and exactly one of its duplicate Plex items is matched by the online agent ('The "
            "5th Dimension' beside a local '5th Dimension'), that item's title is the spelling "
            "the merge keeps, provided the other items hold only that artist's tracks: the Plex "
            "name, as Settings > Tags and names > Artist names > Artist name spelling prefers. "
            "Off: such artists are not merged until an override names the spelling. Default on."
        )
        self.merge_multi_spelling = QComboBox()
        self.merge_multi_spelling.setObjectName("plexArtistMergeMultiMatchSpellingCombo")
        self.merge_multi_spelling.setAccessibleName(
            "Plex artist merge spelling when two or more items are agent-matched"
        )
        self.merge_multi_spelling.setToolTip(
            "When two or more of an artist's duplicate Plex items are matched by the online "
            "agent under different spellings ('5th Dimension' and 'The 5th Dimension'), the "
            "artist-name authority has no spelling. MusicBrainz spelling (default): the item "
            "whose title matches the artist's MusicBrainz name, as the tool already stores it "
            "for these tracks (no live lookup), is kept and the others merge into it; when "
            "MusicBrainz agrees with none of the titles, or the tracks belong to several "
            "MusicBrainz artists, the artist is left for review. Spelling of the item with "
            "more tracks: the agent-matched item holding the most of the artist's tracks (a "
            "tie: review). Leave for review: such artists are never merged until an override "
            "names the spelling. Every merge is previewed, journaled and verified."
        )
        for label, value in MULTI_MATCH_SPELLINGS:
            self.merge_multi_spelling.addItem(label, value)
        self.various_after_sync = WrappingCheckBox(
            "Merge a new Various Artists item into Various Artists after each Plex sync"
        )
        self.various_after_sync.setObjectName("plexVariousArtistsAfterSyncCheckBox")
        self.various_after_sync.setAccessibleName(
            "After a Plex sync, new Various Artists items merge into the Various Artists item"
        )
        self.various_after_sync.setToolTip(
            "When a sync sets the album artist Various Artists on a new album, Plex can create "
            "another, unmatched 'Various Artists' artist, so a search for Various Artists shows "
            "several. On: after each Plex sync such an item (titled Various Artists in any "
            "language, or matched to MusicBrainz's Various Artists) is merged into the "
            "library's Various Artists item at once, journaled and verified. Existing items: "
            "plex.artists.various.consolidate (preview first). Default on."
        )
        set_search_terms(
            self.various_after_sync,
            "various artists",
            "compilations",
            "vários artistas",
            "several various artists",
        )
        set_search_terms(
            self.merge_multi_spelling,
            "musicbrainz spelling",
            "duplicate artist spelling",
            "two agent matches",
            "spelling of the item with more tracks",
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Plex artist repair", self.lock_titles)
        form.addRow("Wrong agent matches", self.unmatch)
        form.addRow("Other acts' tracks", self.refile)
        form.addRow("Joint credits", self.joint)
        form.addRow("Plex artist merge", self.merge_tags)
        form.addRow("Merge spelling", self.merge_agent_title)
        form.addRow(MULTI_MATCH_SPELLING_ROW, self.merge_multi_spelling)
        form.addRow(VARIOUS_ARTISTS_ROW, self.various_after_sync)

    def set_values(self, settings: UserSettings) -> None:
        self.lock_titles.setChecked(settings.plex_artist_repair_lock_titles)
        self.unmatch.setChecked(settings.plex_artist_repair_unmatch_contradicting)
        self.refile.setChecked(settings.plex_artist_repair_refile_tracks)
        index = self.joint.findData(settings.plex_artist_repair_joint_credits)
        self.joint.setCurrentIndex(max(index, 0))
        self.merge_tags.setChecked(settings.plex_artist_merge_require_canonical_tags)
        self.merge_agent_title.setChecked(settings.plex_artist_merge_agent_match_canonical)
        spelling = self.merge_multi_spelling.findData(
            settings.plex_artist_merge_multi_match_spelling
        )
        self.merge_multi_spelling.setCurrentIndex(max(spelling, 0))
        self.various_after_sync.setChecked(settings.plex_various_artists_after_sync)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "plex_artist_repair_lock_titles": self.lock_titles.isChecked(),
            "plex_artist_repair_unmatch_contradicting": self.unmatch.isChecked(),
            "plex_artist_repair_refile_tracks": self.refile.isChecked(),
            "plex_artist_repair_joint_credits": str(self.joint.currentData() or "leave"),
            "plex_artist_merge_require_canonical_tags": self.merge_tags.isChecked(),
            "plex_artist_merge_agent_match_canonical": self.merge_agent_title.isChecked(),
            "plex_artist_merge_multi_match_spelling": str(
                self.merge_multi_spelling.currentData() or "musicbrainz"
            ),
            "plex_various_artists_after_sync": self.various_after_sync.isChecked(),
        }
