"""Settings > Integrations (Plex): the built-in Plex check.

``plex.check`` finds written files in Plex by their exact path and compares their tags, album and
cover; ``plex.check.resync.*`` re-synchronizes the differing ones through ``plex.sync`` in paced
batches. These rows choose what the check compares, how it judges a misfiled artist, which
Various Artists albums Plex files under Various Artists, and how the re-sync is paced
(``automation/plex_check_operations.py``). Each row's info button and search text come from its
settings-reference row and its informational (``ui/setting_details/plex_check.py``).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QFormLayout, QPlainTextEdit, QSpinBox

from beatneat.config import UserSettings
from beatneat.ui.exact_values import entered_names, show_names
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

ARTWORK_ROW = "Plex check: covers"
FOLLOW_ROW = "Plex check: renamed files"
VA_ROW = "Plex check: Various Artists originals"
# 0.7.89: plex_various_artists_tag_authority.
VA_ALBUMS_ROW = "Plex check: Various Artists albums"
_VA_AUTHORITIES = (
    ("Keep them under Various Artists · Recommended", "enforce"),
    ("Let the track artist own them", "allow_track_artist"),
)
# 0.7.90: plex_various_artists_split_repair_scope, plex_various_artists_convention_albums.
VA_SCOPE_ROW = "Plex check: Various Artists tags filed"
_VA_SCOPES = (
    ("Decided Various Artists tags only · Recommended", "decided_only"),
    ("Every Various Artists-tagged track", "all"),
)
VA_CONVENTION_ROW = "Plex check: convention albums"
SIMILARITY_ROW = "Plex check: same act"
SIBLINGS_ROW = "Plex check: album splits"
BATCH_ROW = "Plex re-sync batch"
PAUSE_ROW = "Plex re-sync pause"
MAX_ROW = "Plex re-sync at most"
NOT_IN_PLEX_ROW = "Plex re-sync: missing files"
VERIFY_ROW = "Plex re-sync: check again"


class PlexCheckSettingsGroup:
    """Build, load and read the Plex check rows of the Plex settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.artwork = WrappingCheckBox("Compare each file's cover with Plex's poster")
        self.artwork.setObjectName("plexCheckArtworkCheckBox")
        self.artwork.setAccessibleName("The Plex check compares covers with Plex's posters")
        self.artwork.setToolTip(
            "The Plex check compares the cover embedded in each file with the album poster "
            "Plex shows (by perceptual hash, so a resized copy still matches). Off: only the "
            "tags are compared, which is faster. Default on."
        )
        set_search_terms(self.artwork, "plex check", "poster", "verify plex")
        self.leading_article = WrappingCheckBox(
            "Accept a leading article on an agent-matched album"
        )
        self.leading_article.setObjectName("plexCheckLeadingAlbumArticleCheckBox")
        self.leading_article.setAccessibleName("Plex check accepts leading album articles")
        set_search_terms(self.leading_article, "plex check", "album", "leading article")
        self.follow = WrappingCheckBox("Follow a renamed file to its new path")
        self.follow.setObjectName("plexCheckFollowRenamesCheckBox")
        self.follow.setAccessibleName("The Plex check follows former paths to the files now")
        self.follow.setToolTip(
            "A path that is no Library file now (a selection made before Full Auto renamed the "
            "file) is followed through the Library's path history to the file it became, and "
            "that file is checked. Off: such a path is reported not_in_inventory. Default on."
        )
        set_search_terms(self.follow, "plex check", "rating key", "renamed")
        self.va_originals = WrappingCheckBox(
            "A Various Artists original is right under Various Artists"
        )
        self.va_originals.setObjectName("plexCheckVaOriginalsCheckBox")
        self.va_originals.setAccessibleName(
            "The Plex check accepts Various Artists originals under Plex's Various Artists"
        )
        self.va_originals.setToolTip(
            "A song whose first release is a soundtrack or compilation keeps that album with "
            "album artist Various Artists by decision, so Plex lists it under Various Artists, "
            "which is correct. Off: such tracks are reported misfiled for a reviewer to look at. "
            "Default on."
        )
        set_search_terms(self.va_originals, "plex check", "various artists", "misfiled")
        self.va_authority = QComboBox()
        self.va_authority.setObjectName("plexVariousArtistsTagAuthorityComboBox")
        self.va_authority.setAccessibleName("Who owns a Various Artists album in Plex")
        for label, value in _VA_AUTHORITIES:
            self.va_authority.addItem(label, value)
        self.va_authority.setToolTip(
            "A file whose album artist is Various Artists (in any language), or empty with the "
            "compilation flag set, belongs to a Various Artists album. Recommended: every Plex "
            "sync files it under Various Artists, so the album stays together, and the Plex "
            "check reports one under another artist as va_split (Tools > Duplicate albums > "
            "More > Repair Various Artists splits repairs them). The other choice lets the track "
            "artist own it: Plex then shows the album once per track artist."
        )
        set_search_terms(
            self.va_authority, "various artists", "compilation", "split album", "plex check"
        )
        self.va_scope = QComboBox()
        self.va_scope.setObjectName("plexVariousArtistsSplitRepairScopeComboBox")
        self.va_scope.setAccessibleName(
            "Which Various Artists-tagged tracks Plex files under Various Artists"
        )
        for label, value in _VA_SCOPES:
            self.va_scope.addItem(label, value)
        self.va_scope.setToolTip(
            "Recommended: only tracks whose Various Artists album artist BeatNeat wrote, "
            "research decided (a soundtrack or compilation original) or a reviewer verified, and "
            "the convention albums below, are filed under Various Artists by the repair and every "
            "sync; raw compilation tags are left where Plex has them and reported as needing "
            "research. The other choice files every Various Artists-tagged track."
        )
        set_search_terms(
            self.va_scope, "various artists", "needs research", "split repair", "raw tags"
        )
        self.va_convention = QPlainTextEdit()
        self.va_convention.setMaximumHeight(72)
        self.va_convention.setObjectName("plexVariousArtistsConventionAlbumsEdit")
        self.va_convention.setAccessibleName(
            "Album titles filed under Various Artists by convention, one per line"
        )
        self.va_convention.setToolTip(
            "Albums whose Various Artists tags count as decided whoever wrote them (default "
            "Comedy, Test Tones)."
        )
        set_search_terms(self.va_convention, "comedy", "test tones", "various artists")
        self.similarity = QSpinBox()
        self.similarity.setObjectName("plexCheckMisfileSimilaritySpinBox")
        self.similarity.setAccessibleName(
            "How similar a Plex artist name must be to a tag to count as the same act"
        )
        self.similarity.setRange(30, 100)
        self.similarity.setSuffix(" % similar")
        self.similarity.setToolTip(
            "A track is misfiled when Plex lists it under an artist its tags do not name. Two "
            "spellings of one act ('Brandy & Monica', 'Brandy and Monica'; 'The Dave Brubeck "
            "Quartet') are the same act when one contains the other or they are at least this "
            "similar. 100 % accepts only equal spellings. Default 60 %."
        )
        set_search_terms(self.similarity, "plex check", "misfiled", "misfile audit")
        self.siblings = WrappingCheckBox("Also read the other Plex tracks of each checked folder")
        self.siblings.setObjectName("plexCheckAlbumSiblingsCheckBox")
        self.siblings.setAccessibleName(
            "The Plex check reads each folder's other Plex tracks to find album splits"
        )
        self.siblings.setToolTip(
            "An album split is one folder's album held by two or more Plex album containers. "
            "On: the check also reads the Plex tracks of every checked folder (one query each, "
            "at most 256 folders), so a split with tracks it was not given is found too. Off: "
            "only the checked tracks are compared. Default off."
        )
        set_search_terms(self.siblings, "plex check", "album split")
        self.batch_size = QSpinBox()
        self.batch_size.setObjectName("plexCheckResyncBatchSizeSpinBox")
        self.batch_size.setAccessibleName("Files per Plex re-sync batch")
        self.batch_size.setRange(1, 1_000)
        self.batch_size.setSuffix(" files")
        self.batch_size.setToolTip(
            "The resync works in batches of whole folders. A folder larger than the limit "
            "forms one batch. Default 256."
        )
        set_search_terms(self.batch_size, "plex re-sync", "resync", "plex check")
        self.pause = QSpinBox()
        self.pause.setObjectName("plexCheckResyncPauseSecondsSpinBox")
        self.pause.setAccessibleName("Seconds between Plex re-sync batches")
        self.pause.setRange(0, 900)
        self.pause.setSuffix(" s")
        self.pause.setToolTip(
            "The pause between two re-sync batches, so Plex finishes indexing one batch before "
            "the next asks it to scan again. 0: no pause. Default 30 s."
        )
        set_search_terms(self.pause, "plex re-sync", "pace")
        self.max_paths = QSpinBox()
        self.max_paths.setObjectName("plexCheckResyncMaxPathsSpinBox")
        self.max_paths.setAccessibleName("Most files one Plex re-sync preview selects")
        self.max_paths.setRange(1, 100_000)
        self.max_paths.setSuffix(" files")
        self.max_paths.setToolTip(
            "A re-sync preview selects at most this many files (the first ones checked); the "
            "others stay listed for the next re-sync. Default 5,000."
        )
        set_search_terms(self.max_paths, "plex re-sync")
        self.not_in_plex = WrappingCheckBox("Re-sync files Plex does not list (scan their folders)")
        self.not_in_plex.setObjectName("plexCheckResyncNotInPlexCheckBox")
        self.not_in_plex.setAccessibleName("The Plex re-sync includes files Plex does not list")
        self.not_in_plex.setToolTip(
            "On by default. Plex first scans the folders of files it did not list. Turn "
            "this off to resync only differing and misfiled files unless the selection "
            "specifies other statuses."
        )
        set_search_terms(self.not_in_plex, "plex re-sync", "not in plex")
        self.verify = WrappingCheckBox("Check the files again after the re-sync")
        self.verify.setObjectName("plexCheckResyncVerifyCheckBox")
        self.verify.setAccessibleName("The Plex re-sync checks the files again afterwards")
        self.verify.setToolTip(
            "After the last batch the re-synced files are checked again and the ones still not "
            "synchronized are listed. Default on."
        )
        set_search_terms(self.verify, "plex re-sync", "verify")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ARTWORK_ROW, self.artwork)
        form.addRow("Plex check: leading album article", self.leading_article)
        form.addRow(FOLLOW_ROW, self.follow)
        form.addRow(VA_ROW, self.va_originals)
        form.addRow(
            field_caption("plex_various_artists_tag_authority", VA_ALBUMS_ROW), self.va_authority
        )
        form.addRow(VA_SCOPE_ROW, self.va_scope)
        form.addRow(VA_CONVENTION_ROW, self.va_convention)
        form.addRow(SIMILARITY_ROW, self.similarity)
        form.addRow(SIBLINGS_ROW, self.siblings)
        form.addRow(BATCH_ROW, self.batch_size)
        form.addRow(PAUSE_ROW, self.pause)
        form.addRow(MAX_ROW, self.max_paths)
        form.addRow(NOT_IN_PLEX_ROW, self.not_in_plex)
        form.addRow(VERIFY_ROW, self.verify)

    def set_values(self, settings: UserSettings) -> None:
        self.artwork.setChecked(settings.plex_check_artwork)
        self.leading_article.setChecked(settings.plex_check_leading_album_article)
        self.follow.setChecked(settings.plex_check_follow_renames)
        self.va_originals.setChecked(settings.plex_check_va_originals_correct)
        self.va_authority.setCurrentIndex(
            max(self.va_authority.findData(settings.plex_various_artists_tag_authority), 0)
        )
        self.va_scope.setCurrentIndex(
            max(self.va_scope.findData(settings.plex_various_artists_split_repair_scope), 0)
        )
        show_names(self.va_convention, settings.plex_various_artists_convention_albums)
        self.similarity.setValue(settings.plex_check_misfile_similarity)
        self.siblings.setChecked(settings.plex_check_album_siblings)
        self.batch_size.setValue(settings.plex_check_resync_batch_size)
        self.pause.setValue(settings.plex_check_resync_pause_seconds)
        self.max_paths.setValue(settings.plex_check_resync_max_paths)
        self.not_in_plex.setChecked(settings.plex_check_resync_not_in_plex)
        self.verify.setChecked(settings.plex_check_resync_verify)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "plex_check_artwork": self.artwork.isChecked(),
            "plex_check_leading_album_article": self.leading_article.isChecked(),
            "plex_check_follow_renames": self.follow.isChecked(),
            "plex_check_va_originals_correct": self.va_originals.isChecked(),
            "plex_various_artists_tag_authority": str(self.va_authority.currentData()),
            "plex_various_artists_split_repair_scope": str(self.va_scope.currentData()),
            "plex_various_artists_convention_albums": entered_names(self.va_convention),
            "plex_check_misfile_similarity": self.similarity.value(),
            "plex_check_album_siblings": self.siblings.isChecked(),
            "plex_check_resync_batch_size": self.batch_size.value(),
            "plex_check_resync_pause_seconds": self.pause.value(),
            "plex_check_resync_max_paths": self.max_paths.value(),
            "plex_check_resync_not_in_plex": self.not_in_plex.isChecked(),
            "plex_check_resync_verify": self.verify.isChecked(),
        }
