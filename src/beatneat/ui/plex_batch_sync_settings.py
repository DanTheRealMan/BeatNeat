"""Settings > Integrations (Plex): a batch writer's own Plex sync.

What the artist-name unification's sync changes in Plex, and how long a batch's wait for Plex to
index the files it renamed goes on while Plex is still indexing them; whether that wait ends once
Plex reports its scan activity finished, and when sibling folders are scanned through their
shared parent folder once.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QFormLayout, QSpinBox

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

# 0.7.69 row labels.
END_ON_ACTIVITY_ROW = "End the wait when Plex has scanned"
PARENT_SIBLINGS_ROW = "Scan a shared parent folder"
PARENT_SUBFOLDERS_ROW = "Parent folder scan: subfolders"


class PlexBatchSyncSettingsGroup:
    """Build, load and read the batch-sync rows of the Plex settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.all_fields = WrappingCheckBox("Synchronize every Plex field of the unified files")
        self.all_fields.setObjectName("artistUnifyPlexAllFieldsCheckBox")
        self.all_fields.setAccessibleName(
            "Artist-name unification synchronizes every Plex field of the files it wrote"
        )
        self.all_fields.setToolTip(
            "Library > Artist Names: after writing, the unification's own Plex sync also sets "
            "Plex's title, date and artwork from each file it wrote, not only artist, album "
            "artist and album. Plex re-adds a renamed file as a new item and re-groups album "
            "containers, so the albums lose their date and keep stale artwork; a separate full "
            "Plex sync per batch is then unnecessary. The files themselves are unchanged by "
            "this. Off: only the artist fields. Default on."
        )
        self.progress_wait = QSpinBox()
        self.progress_wait.setObjectName("plexScanProgressWaitSpinBox")
        self.progress_wait.setAccessibleName(
            "Seconds a batch's Plex scan wait goes on after Plex last indexed one of its files"
        )
        self.progress_wait.setRange(0, 900)
        self.progress_wait.setSuffix(" s")
        self.progress_wait.setToolTip(
            "After a batch renames files (the artist-name unification, Full Auto and the "
            "duplicate removals), Plex scans each of their folders, one after "
            "another (a few seconds each), and the batch waits until Plex has every renamed "
            "file. At "
            "the five-minute bound the wait goes on for as long as Plex indexed one of the "
            "batch's files within this many seconds, instead of giving up and asking Plex for "
            "a full-library scan while it is still working. 0 keeps the five-minute bound. "
            "Default 120 s."
        )
        self.max_wait = QSpinBox()
        self.max_wait.setObjectName("plexScanWaitMaxSpinBox")
        self.max_wait.setAccessibleName("Longest batch Plex scan wait in seconds")
        self.max_wait.setRange(300, 7200)
        self.max_wait.setSuffix(" s")
        self.max_wait.setToolTip(
            "The longest such a wait goes on in all, however long Plex keeps indexing. Default "
            "1800 s (30 minutes)."
        )
        self.end_on_activity = WrappingCheckBox("End the wait once Plex reports its scan finished")
        self.end_on_activity.setObjectName("plexScanEndOnActivityCheckBox")
        self.end_on_activity.setAccessibleName(
            "A Plex scan wait ends once Plex reports no scan activity for the library"
        )
        self.end_on_activity.setToolTip(
            "A batch's wait for Plex to index the files it changed (and the wait before the "
            "regroup check) also ends once Plex's activity list shows no scan of the music "
            "library for a few seconds, instead of waiting for the library's refreshing flag, "
            "which a busy library keeps set for minutes after the scans finished (so a batch would "
            "often wait the whole five minutes). Used once this server has seen Plex "
            "report a scan activity; otherwise, and when off, the flag decides. The "
            "waits above stay the longest. Default on."
        )
        set_search_terms(self.end_on_activity, "plex scan wait", "plex activities", "scan finished")
        self.parent_siblings = QSpinBox()
        self.parent_siblings.setObjectName("plexScanParentMinSiblingsSpinBox")
        self.parent_siblings.setAccessibleName(
            "Scan the shared parent folder once when this many of its subfolders need a scan"
        )
        self.parent_siblings.setRange(0, 64)
        self.parent_siblings.setSpecialValueText("Off: scan each folder")
        self.parent_siblings.setSuffix(" sibling folders")
        self.parent_siblings.setToolTip(
            "Plex scans folders one after another (about 2.5 s each). When at least this many "
            "sibling folders of one parent need a scan, the parent is scanned once instead; never "
            "a saved library root or the Plex root, nor a folder above them. 0 scans each "
            "folder. Default 3."
        )
        set_search_terms(self.parent_siblings, "parent folder scan", "plex folder scan")
        self.parent_subfolders = QSpinBox()
        self.parent_subfolders.setObjectName("plexScanParentMaxSubfoldersSpinBox")
        self.parent_subfolders.setAccessibleName(
            "Most subfolders a parent folder may have to be scanned instead"
        )
        self.parent_subfolders.setRange(2, 500)
        self.parent_subfolders.setSuffix(" subfolders at most")
        self.parent_subfolders.setToolTip(
            "A parent folder scan visits every subfolder, so only a parent with at most this "
            "many subfolders is scanned instead of its changed folders. Default 40."
        )
        set_search_terms(self.parent_subfolders, "parent folder scan")
        self.nightly_followup = WrappingCheckBox("Retry unfinished Plex updates overnight")
        self.nightly_followup.setObjectName("plexNightlyFollowupCheckBox")
        self.nightly_followup.setAccessibleName("Check and retry unfinished Plex updates overnight")
        self.nightly_followup.setToolTip(
            "During the saved overnight window, check what Plex added and retry unfinished "
            "automatic updates. A pause you set waits for Continue."
        )
        set_search_terms(self.nightly_followup, "plex", "overnight", "nightly check")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Artist-name unification", self.all_fields)
        form.addRow("Wait while Plex indexes", self.progress_wait)
        form.addRow("Longest indexing wait", self.max_wait)
        form.addRow(END_ON_ACTIVITY_ROW, self.end_on_activity)
        form.addRow(PARENT_SIBLINGS_ROW, self.parent_siblings)
        form.addRow(PARENT_SUBFOLDERS_ROW, self.parent_subfolders)
        form.addRow("Overnight Plex check", self.nightly_followup)

    def set_values(self, settings: UserSettings) -> None:
        self.all_fields.setChecked(settings.artist_unify_plex_sync_all_fields)
        self.progress_wait.setValue(settings.plex_scan_progress_wait_seconds)
        self.max_wait.setValue(settings.plex_scan_wait_max_seconds)
        self.end_on_activity.setChecked(settings.plex_scan_end_on_activity)
        self.parent_siblings.setValue(settings.plex_scan_parent_min_siblings)
        self.parent_subfolders.setValue(settings.plex_scan_parent_max_subfolders)
        self.nightly_followup.setChecked(settings.plex_nightly_followup)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "artist_unify_plex_sync_all_fields": self.all_fields.isChecked(),
            "plex_scan_progress_wait_seconds": self.progress_wait.value(),
            "plex_scan_wait_max_seconds": self.max_wait.value(),
            "plex_scan_end_on_activity": self.end_on_activity.isChecked(),
            "plex_scan_parent_min_siblings": self.parent_siblings.value(),
            "plex_scan_parent_max_subfolders": self.parent_subfolders.value(),
            "plex_nightly_followup": self.nightly_followup.isChecked(),
        }
