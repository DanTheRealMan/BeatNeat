"""Plain names, units and icons for the operations that run as operation runs (0.8.59).

Home's Running and next card names a server run by what it does ("Re-auditing past removals",
"Embedding covers") and counts it in its own unit (files, tracks, albums), never by its operation
id ("library.duplicates.reaudit.execute") or a generic "items". The same words go to
``system.status`` (``home.runtime.runs[].name`` and ``unit``), so the API and Home agree.

Each entry is ``RunKind``:

* ``name``: what the job is doing, for a running or paused job ("Fingerprinting").
* ``title``: what the job is, for a finished one or a schedule ("Intake check"); the name when
  not given.
* ``unit``: what its count counts ("files", "tracks", "albums").
* ``icon``: its drawn icon key (``ui/action_icons.py``).
* ``writes``: whether it changes music files (the amber edge and "Changes files"); it matches
  the capability catalog's ``mutates_media`` (a test checks every entry).

Every operation of ``automation.runs.RUN_SPECS`` has an entry (a test checks it); an unknown
operation is "A job on the background server", never its id. Qt-free and import-light.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from beatneat.ui.messages_playlist_additions import ADD_CHECK, ADD_WRITE


@dataclass(frozen=True, slots=True)
class RunKind:
    name: str
    unit: str = "files"
    icon: str = "sync"
    writes: bool = False
    title: str = ""

    @property
    def done_title(self) -> str:
        return self.title or self.name


UNKNOWN_RUN: Final = RunKind("A job on the background server", "items", "sync")

RUN_KINDS: Final[dict[str, RunKind]] = {
    "maintenance.interrupted_stage.clear": RunKind(
        "Clearing interrupted copies", "folders", "delete", False
    ),
    "library.full_auto.execute": RunKind(
        "Running Full Auto", "tracks", "spark", True, title="Full Auto"
    ),
    "library.full_auto.album_undo.execute": RunKind(
        "Undoing a Full Auto album move", "files", "undo", True
    ),
    "review.stopped_batch_undo.execute": RunKind("Undoing Review changes", "files", "undo", True),
    "library.process": RunKind("Processing to approval", "tracks", "cohort", False),
    "library.intake.run": RunKind(
        "Checking the intake folders", "files", "folder", True, title="Intake check"
    ),
    "library.lyrics.batch.lookup": RunKind("Finding lyrics", "tracks", "search", False),
    "library.tempo_key.batch.measure": RunKind("Measuring BPM and key", "tracks", "chart", False),
    "library.duplicates.plex_facts.refresh": RunKind(
        "Reading Plex ratings and plays", "files", "plex", False
    ),
    "plex.nfo.preview": RunKind("Checking a folder for a Plex sidecar", "tracks", "plex"),
    "plex.nfo.execute": RunKind("Writing a Plex sidecar", "tracks", "plex", True),
    "plex.playlists.m3u.preview": RunKind("Checking songs in an M3U file", "tracks", "plex"),
    "plex.playlists.m3u.execute": RunKind("Creating a Plex playlist from M3U", "tracks", "plex"),
    "plex.playlists.m3u.undo": RunKind("Undoing a Plex playlist from M3U", "tracks", "undo"),
    "plex.playlists.recipes.preview": RunKind(
        "Preparing a Plex playlist preview", "tracks", "plex"
    ),
    # 0.8.67: a recipe can also write a playlist file.
    "plex.playlists.recipes.execute": RunKind("Writing a playlist", "tracks", "plex", True),
    "plex.playlists.recipes.undo": RunKind("Undoing a playlist change", "tracks", "undo", True),
    "plex.playlists.recipes.delete.preview": RunKind(
        "Preparing to delete a Plex playlist recipe", "recipes", "plex"
    ),
    "plex.playlists.recipes.delete": RunKind(
        "Deleting a Plex playlist recipe", "recipes", "delete"
    ),
    "plex.playlists.tags.read": RunKind("Reading BPM, key and mood tags", "files", "scan", False),
    "library.mood.batch.measure": RunKind("Measuring mood", "tracks", "chart", False),
    "library.tempo_key.batch.preview": RunKind(
        "Checking the BPM and key tags", "files", "check", False, title="BPM and key tags checked"
    ),
    "library.tempo_key.batch.execute": RunKind("Writing BPM and key tags", "files", "apply", True),
    "library.tempo_key.batch.undo": RunKind(
        "Undoing BPM and key tags", "files", "undo", True, title="BPM and key tags undone"
    ),
    "library.mood.batch.preview": RunKind(
        "Planning mood tags", "songs", "scan", False, title="Mood tags preview"
    ),
    "library.mood.batch.execute": RunKind("Writing mood tags", "songs", "apply", True),
    "library.mood.batch.undo": RunKind(
        "Undoing mood tags", "songs", "undo", True, title="Mood tags undone"
    ),
    "library.rename.batch.preview": RunKind(
        "Checking names in the whole library",
        "steps",
        "scan",
        False,
        title="Whole-library Rename preview",
    ),
    "library.rename.batch.execute": RunKind(
        "Renaming the whole library", "albums", "apply", True, title="Rename whole library"
    ),
    "library.tags.batch.preview": RunKind(
        "Planning a tag edit", "tracks", "scan", False, title="Tag edit preview"
    ),
    "library.tags.release.preview": RunKind(
        "Checking disc titles, sort names, artist lists and conductors",
        "songs",
        "scan",
        False,
        title="Disc titles, sort names, artist lists and conductors preview",
    ),
    "library.tags.undo": RunKind(
        "Undoing a tag edit", "songs", "undo", True, title="Tag edit undone"
    ),
    "review.letters.execute": RunKind(
        "Repairing garbled letters", "songs", "apply", True, title="Garbled letters repaired"
    ),
    "library.tags.batch.apply": RunKind(
        "Writing a tag edit", "tracks", "apply", True, title="Tag edit"
    ),
    # 0.8.59 (T0934, T0909): the custom tag index of existing tracks and a Saved View's CSV
    # export (it writes a report, never a music file).
    "library.tags.custom.index": RunKind(
        "Indexing custom tags", "tracks", "scan", False, title="Custom tag index"
    ),
    "library.saved_views.export": RunKind(
        "Exporting a saved view", "tracks", "export", False, title="Saved view export"
    ),
    "library.leveling.measure": RunKind("Measuring loudness", "tracks", "chart", False),
    "library.leveling.preview": RunKind(
        "Checking the leveling changes", "files", "check", False, title="Leveling changes checked"
    ),
    "library.leveling.execute": RunKind("Leveling audio", "files", "apply", True),
    "library.sound.check": RunKind(
        "Checking songs for the Sound workshop", "songs", "chart", False, title="Songs checked"
    ),
    "library.sound.preview": RunKind(
        "Checking the chosen songs", "songs", "check", False, title="Chosen songs checked"
    ),
    "library.sound.execute": RunKind("Changing the sound of songs", "songs", "apply", True),
    "library.sound.copies.update": RunKind("Updating copies", "copies", "apply", True),
    "library.sound.undo": RunKind("Putting songs back", "songs", "undo", True),
    "library.split_album.find": RunKind(
        "Looking for albums in one file", "files", "scan", False, title="Albums in one file"
    ),
    "library.split_album.execute": RunKind("Splitting an album into songs", "songs", "apply", True),
    "library.split_album.undo": RunKind("Undoing the split of an album", "songs", "undo", True),
    "library.convert_formats.execute": RunKind("Converting formats", "files", "export", True),
    "library.convert_formats.preview": RunKind(
        "Planning a conversion", "files", "check", False, title="Plan a conversion"
    ),
    "artwork.cover_only_batch.execute": RunKind("Embedding covers", "albums", "artwork", True),
    "library.loudness_tags.audit": RunKind("Checking ReplayGain tags", "files", "check", False),
    "library.loudness_tags.preview": RunKind("Measuring ReplayGain", "files", "chart", False),
    "library.loudness_tags.execute": RunKind("Writing ReplayGain tags", "files", "apply", True),
    "library.lossy_origin.audit": RunKind("Checking for lossy sources", "files", "check", False),
    "audio.trim.find": RunKind(
        "Looking for songs to trim", "files", "check", False, title="Find songs to trim"
    ),
    "library.deep_research": RunKind("Deep research", "tracks", "research", False),
    "library.identify": RunKind("Identifying tracks", "tracks", "identify", False),
    "plex.sync.preview": RunKind("Previewing a Plex sync", "files", "plex", False),
    "plex.folder_sync.preview": RunKind("Previewing a Plex folder sync", "files", "plex", False),
    "plex.folder_sync.execute": RunKind(
        "Syncing Plex folders", "files", "plex", False, title="Plex folder sync"
    ),
    "plex.sync.execute": RunKind("Syncing Plex", "files", "plex", False, title="Plex sync"),
    "duplicates.auto_deduplicate.execute": RunKind(
        "Removing duplicate copies", "files", "duplicate", True
    ),
    "library.duplicates.remove.execute": RunKind(
        "Removing duplicate copies", "files", "duplicate", True
    ),
    "library.artist_names.unify.execute": RunKind("Unifying artist names", "files", "rename", True),
    "library.release_ids.repair.execute": RunKind("Repairing release IDs", "files", "apply", True),
    "library.genres.repair.plan": RunKind("Planning the genre repair", "files", "filter", False),
    "library.genres.repair.preview": RunKind(
        "Previewing the genre repair", "files", "filter", False
    ),
    "library.genres.repair.execute": RunKind(
        "Repairing genres", "files", "apply", True, title="Genre repair"
    ),
    "plex.artists.agent_mismatch.file_ids.execute": RunKind(
        "Writing Plex match IDs", "files", "apply", True
    ),
    "library.joint_credit_ids.execute": RunKind("Writing joint-credit IDs", "files", "apply", True),
    "library.manifest.export": RunKind("Writing a library manifest", "files", "export", False),
    "library.manifest.verify": RunKind("Verifying a manifest", "files", "shield", False),
    "library.manifest.check": RunKind(
        "Checking the library manifest", "files", "shield", False, title="Library manifest check"
    ),
    "library.backup_compare.audit": RunKind(
        "Comparing with backup copies", "files", "shield", False
    ),
    "library.genres.loss_audit": RunKind("Finding lost genres", "files", "search", False),
    "library.credits.repair.execute": RunKind("Repairing credits", "files", "apply", True),
    "library.comment_frames.repair.execute": RunKind(
        "Removing copied comments", "files", "apply", True
    ),
    "plex.artists.merge.execute": RunKind("Merging Plex artists", "artists", "plex", False),
    "plex.artists.audit": RunKind("Checking Plex artists", "tracks", "plex", False),
    "plex.artists.repair.execute": RunKind("Repairing Plex artists", "items", "plex", False),
    "plex.album_duplicates.consolidate.preview": RunKind(
        "Checking duplicate Plex albums", "albums", "plex", False
    ),
    "plex.album_duplicates.consolidate.execute": RunKind(
        "Merging duplicate Plex albums", "albums", "plex", False
    ),
    "plex.regroup.execute": RunKind("Regrouping Plex albums", "albums", "plex", False),
    "library.albums.mixed_covers.preview": RunKind(
        "Previewing album covers", "albums", "artwork", False
    ),
    "library.albums.mixed_covers.execute": RunKind(
        "Writing album covers", "albums", "artwork", True
    ),
    "library.delete.execute": RunKind("Moving files to recovery", "files", "delete", True),
    "artwork.cover_only.preview": RunKind("Planning a cover", "tracks", "artwork", False),
    "library.folder_art.quarantine.preview": RunKind(
        "Reading shared folder images", "folders", "artwork", False
    ),
    "library.folder_art.quarantine.execute": RunKind(
        "Moving shared folder images", "images", "artwork", True
    ),
    "library.folder_art.restore": RunKind(
        "Bringing shared folder images back", "folders", "artwork", True
    ),
    "plex.folder_art.repair.preview": RunKind(
        "Reading Plex album posters", "folders", "plex", False
    ),
    "plex.folder_art.repair.execute": RunKind(
        "Repairing Plex album posters", "albums", "plex", False
    ),
    "plex.artists.various.consolidate.execute": RunKind(
        "Merging Various Artists in Plex", "items", "plex", False
    ),
    "maintenance.database.prune": RunKind("Pruning the database", "rows", "settings", False),
    "maintenance.database.compress.execute": RunKind(
        "Compressing the database", "rows", "settings", False
    ),
    "library.full_auto.plan": RunKind("Planning Full Auto", "tracks", "spark", False),
    "library.tranche.execute": RunKind("Running a reviewed tranche", "tracks", "cohort", True),
    "plex.check": RunKind("Checking files in Plex", "files", "plex", False, title="Plex check"),
    "plex.check.resync.preview": RunKind("Previewing a Plex resync", "files", "plex", False),
    "plex.check.resync.execute": RunKind("Resyncing Plex", "files", "plex", False),
    "library.duplicates.remove.batches.preview": RunKind(
        "Planning duplicate removal", "files", "duplicate", False
    ),
    "library.duplicates.remove.batches.execute": RunKind(
        "Removing duplicate copies", "files", "duplicate", True
    ),
    "library.fingerprint.missing": RunKind("Fingerprinting", "files", "fingerprint", False),
    "library.checkup.run": RunKind(
        "Checking the library", "checks", "check", False, title="Library check-up"
    ),
    "library.coverage.audit": RunKind("Checking library coverage", "folders", "folder", False),
    # 0.8.63: JRiver Media Center.
    "media_servers.jriver.check": RunKind(
        "Checking JRiver", "folders", "check", False, title="JRiver check"
    ),
    "media_servers.navidrome.scan": RunKind(
        "Waiting for Navidrome", "scans", "sync", False, title="Navidrome scan"
    ),
    "media_servers.waiting.send": RunKind(
        "Updating media servers", "entries", "sync", False, title="Media server changes sent"
    ),
    "history.recovery_attention": RunKind(
        "Checking earlier failures", "files", "check", False, title="Earlier failures check"
    ),
    "media_servers.history_copy": RunKind(
        "Copying ratings and plays", "folders", "sync", False, title="Copy of ratings and plays"
    ),
    # 0.8.64: JRiver playlist repair.
    "media_servers.jriver.playlists.repair.preview": RunKind(
        "Planning JRiver playlist repairs", "steps", "sync", False, title="JRiver playlists"
    ),
    "media_servers.jriver.playlists.repair.execute": RunKind(
        "Repairing JRiver playlists",
        "playlists",
        "sync",
        False,
        title="JRiver playlists repaired",
    ),
    "media_servers.jriver.playlists.repair.undo": RunKind(
        "Putting JRiver playlists back",
        "playlists",
        "undo",
        False,
        title="JRiver playlists put back",
    ),
    # 0.8.63: Kodi.
    "media_servers.kodi.check": RunKind(
        "Checking Kodi", "songs", "check", False, title="Kodi check"
    ),
    "media_servers.kodi.album_covers.check": RunKind(
        "Checking Kodi album covers", "covers", "check", False, title="Kodi album covers"
    ),
    "media_servers.kodi.album_covers.group.preview": RunKind(
        "Previewing Kodi album covers", "folders", "check", False, title="Kodi album cover preview"
    ),
    "media_servers.kodi.album_covers.group.execute": RunKind(
        "Saving Kodi album covers", "covers", "artwork", True, title="Kodi album covers saved"
    ),
    "media_servers.kodi.album_covers.group.undo.preview": RunKind(
        "Checking Kodi album covers before Undo",
        "covers",
        "check",
        False,
        title="Kodi album cover Undo preview",
    ),
    "media_servers.kodi.album_covers.group.undo.execute": RunKind(
        "Moving Kodi album covers to recovery",
        "covers",
        "undo",
        True,
        title="Kodi album cover Undo",
    ),
    "media_servers.kodi.clean.preview": RunKind(
        "Looking for songs that are gone", "songs", "check", False, title="Kodi songs checked"
    ),
    "media_servers.kodi.covers.preview": RunKind(
        "Looking for Kodi's cached pictures",
        "files",
        "check",
        False,
        title="Kodi cached pictures checked",
    ),
    "media_servers.kodi.clean": RunKind(
        "Cleaning Kodi's library", "songs", "sync", False, title="Kodi library clean"
    ),
    "media_servers.refresh": RunKind(
        "Asking your media servers to refresh", "writes", "sync", False, title="Servers refreshed"
    ),
    "media_servers.kodi.playlists.repair.preview": RunKind(
        "Looking for old paths in Kodi playlists",
        "playlists",
        "check",
        False,
        title="Kodi playlists checked",
    ),
    "media_servers.kodi.playlists.repair.execute": RunKind(
        "Repairing Kodi playlists", "playlists", "sync", True, title="Kodi playlists repaired"
    ),
    "library.playlists.catch_up.undo": RunKind(
        "Putting playlists back", "playlists", "undo", True, title="Playlists put back"
    ),
    # 0.9.11: the Playlists page.
    "library.playlists.read": RunKind(
        "Reading a playlist", "songs", "check", False, title="Playlist read"
    ),
    "library.playlists.arrange.preview": RunKind(
        "Preparing a new playlist order", "playlists", "check", False, title="New order ready"
    ),
    "library.playlists.arrange.execute": RunKind(
        "Arranging playlists", "playlists", "sync", True, title="Playlists arranged"
    ),
    "library.playlists.arrange.undo": RunKind(
        "Putting a playlist's old order back", "songs", "undo", True, title="Old order put back"
    ),
    "library.playlists.arrange.resolve": RunKind(
        "Finishing a playlist change", "songs", "undo", True, title="Playlist change finished"
    ),
    "playlists.songs.add.preview": RunKind(ADD_CHECK.text, "songs", "check"),
    "playlists.songs.add.execute": RunKind(ADD_WRITE.text, "songs", "sync", True),
    "playlists.songs.add.undo.preview": RunKind(ADD_CHECK.text, "songs", "check"),
    "playlists.songs.add.undo.execute": RunKind(ADD_WRITE.text, "songs", "undo", True),
    "library.playlists.export.preview": RunKind(
        "Preparing a playlist file", "songs", "check", False, title="Playlist file ready"
    ),
    "library.playlists.export.execute": RunKind(
        "Writing a playlist file", "songs", "sync", True, title="Playlist file written"
    ),
    "library.playlists.copies.renew": RunKind(
        "Renewing playlist copies", "playlists", "sync", True, title="Playlist copies renewed"
    ),
    "library.moved_folder.compare": RunKind(
        "Comparing a moved folder", "songs", "check", False, title="Moved folder compared"
    ),
    "library.moved_folder.takeover.execute": RunKind(
        "Taking over a moved folder", "songs", "sync", False, title="Moved folder taken over"
    ),
    "library.moved_folder.undo.execute": RunKind(
        "Undoing a folder takeover", "songs", "undo", False, title="Folder takeover undone"
    ),
    "media_servers.kodi.covers.refresh": RunKind(
        "Refreshing Kodi's covers", "covers", "sync", False, title="Kodi covers refreshed"
    ),
    "media_servers.kodi.album_covers.scan": RunKind(
        "Requesting scans in Kodi", "folders", "sync", False, title="Kodi folder scan requests"
    ),
    "library.content_mismatch.audit": RunKind(
        "Finding files named as another format", "files", "search", False
    ),
    "library.approved_contradictions.audit": RunKind(
        "Finding contradicting approvals", "files", "conflict", False
    ),
    "library.approved_placeholders.audit": RunKind(
        "Finding placeholder values", "files", "search", False
    ),
    "library.deep_research.deferred": RunKind(
        "Listing deferred research", "tracks", "research", False
    ),
    "library.approved_contradictions.rewrite.execute": RunKind(
        "Rewriting contradicting approvals", "files", "apply", True
    ),
    "library.spelling_splits.audit": RunKind("Finding spelling splits", "files", "search", False),
    "library.mp2_in_mp3.execute": RunKind("Converting MP2 files", "files", "export", True),
    "library.content_mismatch.rename.execute": RunKind(
        "Renaming files to their format", "files", "rename", True
    ),
    "review.album.apply.execute": RunKind("Applying album changes", "tracks", "apply", True),
    "review.apply.execute": RunKind(
        "Applying Review changes", "tracks", "apply", True, title="Apply"
    ),
    "review.approve_all.confirmed": RunKind(
        "Approving Review proposals", "tracks", "check", False, title="Approve all"
    ),
    "review.undo": RunKind("Restoring a Review Apply", "tracks", "undo", True, title="Undo Apply"),
    "review.bulk_undo": RunKind(
        "Restoring a Bulk Apply", "tracks", "undo", True, title="Undo Bulk Apply"
    ),
    # 0.8.61 (repair before Apply): Bulk Apply runs as an operation run, its repairs first.
    "review.apply.bulk_execute": RunKind(
        "Applying approved changes", "tracks", "apply", True, title="Bulk Apply"
    ),
    # 0.8.65 verification: Approve N as is through the server, and the saved covers an Apply
    # confirmed, written after the server's recovery check.
    "review.approve_as_is": RunKind(
        "Approving tracks as they are", "tracks", "check", False, title="Approve as is"
    ),
    "review.saved_covers.catch_up": RunKind(
        "Writing confirmed saved covers", "files", "artwork", True, title="Saved covers"
    ),
    "review.approval_divergence.audit": RunKind(
        "Checking approvals against writes", "files", "conflict", False
    ),
    "review.approval_divergence.reopen.execute": RunKind(
        "Sending files back to Review", "files", "undo", False
    ),
    "library.riff_wrapped_mp3.execute": RunKind(
        "Remuxing wrapped MP3 files", "files", "apply", True
    ),
    "audio.repair_duration_header.execute": RunKind(
        "Repairing duration headers", "files", "apply", True
    ),
    "audio.rebuild_flac.execute": RunKind("Rebuilding FLAC files", "files", "apply", True),
    "audio.replace_from_backup.execute": RunKind(
        "Replacing files from backup", "files", "apply", True
    ),
    "audio.replace_from_backup.preview": RunKind(
        "Comparing files with backup copies", "files", "scan", False
    ),
    "audio.lossless_repairs.undo": RunKind(
        "Undoing audio repairs", "files", "undo", True, title="Audio repairs undone"
    ),
    # 0.9.9: Activity's Undo of one change, sent to the server as a run.
    "audio.repair.undo": RunKind(
        "Undoing an audio repair", "files", "undo", True, title="Audio repair undone"
    ),
    "audio.trim.undo": RunKind("Undoing a trim", "songs", "undo", True, title="Trim undone"),
    "plex.nfo.undo": RunKind(
        "Undoing an NFO change", "files", "undo", True, title="NFO change undone"
    ),
    "media_servers.kodi.album_covers.undo": RunKind(
        "Undoing an album cover", "covers", "undo", True, title="Album cover undone"
    ),
    "history.sidecar_settlement.preview": RunKind(
        "Comparing the files of an interrupted change", "files", "check", False
    ),
    "history.sidecar_settlement.execute": RunKind(
        "Settling an interrupted change", "files", "undo", True
    ),
    "history.sidecar_settlement.undo": RunKind(
        "Undoing a settled change", "files", "undo", True, title="Settled change undone"
    ),
    "library.rename.undo.preview": RunKind(
        "Checking an album rename before Undo", "files", "check", False
    ),
    "library.rename.undo": RunKind(
        "Undoing an album rename", "files", "undo", True, title="Album rename undone"
    ),
    "audio.repair_mp4_container.execute": RunKind(
        "Repairing MP4 containers", "files", "apply", True
    ),
    "audio.repair_files.preview": RunKind("Looking at songs to repair", "songs", "scan", False),
    "audio.repair_files.execute": RunKind(
        "Repairing songs", "songs", "apply", True, title="Repair files"
    ),
    "audio.repair_files.undo": RunKind(
        "Undoing repairs", "repairs", "undo", True, title="Repairs undone"
    ),
    "audio.trim.execute": RunKind("Trimming songs", "songs", "apply", True, title="Trim songs"),
    "audio.trim.preview": RunKind(
        "Checking the cuts of songs", "songs", "check", False, title="Check the cuts of songs"
    ),
    "library.unreadable.recycle.execute": RunKind(
        "Removing unreadable files", "files", "delete", True
    ),
    "library.artist_names.audit": RunKind("Checking artist names", "files", "search", False),
    "plex.posters.audit": RunKind("Checking Plex posters", "albums", "plex", False),
    "plex.posters.misidentified.audit": RunKind(
        "Finding misidentified albums", "albums", "plex", False
    ),
    "plex.posters.repair.execute": RunKind("Uploading Plex posters", "albums", "plex", False),
    "library.stale_frames.rewrite.execute": RunKind(
        "Rewriting stale album frames", "files", "apply", True
    ),
    "library.spelling_splits.rewrite.execute": RunKind(
        "Rewriting spellings", "files", "apply", True
    ),
    "library.audio_quality.missing": RunKind("Analysing audio quality", "files", "chart", False),
    "library.decode_verify.audit": RunKind(
        "Decoding every file", "files", "shield", False, title="Full decode check"
    ),
    "library.genres.read": RunKind("Reading genres", "files", "scan", False),
    "library.evidence_confidence.refresh": RunKind(
        "Updating evidence confidence", "candidates", "chart", False
    ),
    "library.accuracy_report.run": RunKind(
        "Measuring accuracy", "decisions", "chart", False, title="Monthly accuracy report"
    ),
    "library.evidence_confidence.refit.preview": RunKind(
        "Previewing a refit", "fits", "chart", False
    ),
    "library.cover_facts.read": RunKind("Reading cover facts", "files", "artwork", False),
    "library.changed_files.run": RunKind(
        "Comparing files", "files", "shield", False, title="Files that changed by themselves"
    ),
    "library.changed_files.undo.execute": RunKind(
        "Bringing earlier records back",
        "files",
        "undo",
        False,
        title="Undo of accepted files",
    ),
    # 0.8.63: the files an older version of the integrity audit checked. 0.9.10: others too.
    "library.integrity_recheck.run": RunKind(
        "Checking files for damage", "files", "shield", False, title="Integrity check"
    ),
    "library.duplicates.reaudit.execute": RunKind(
        "Re-auditing past removals", "files", "duplicate", True
    ),
    "library.duplicates.reaudit.propose": RunKind(
        "Ranking past removals again", "removals", "duplicate", False
    ),
    "plex.various_artists_splits.audit": RunKind(
        "Finding Various Artists splits", "albums", "plex", False
    ),
    "plex.various_artists_splits.repair.preview": RunKind(
        "Previewing Various Artists repairs", "albums", "plex", False
    ),
    "plex.various_artists_splits.repair.execute": RunKind(
        "Repairing Various Artists splits", "folders", "plex", False
    ),
    "library.duplicates.user_data.audit": RunKind(
        "Finding lost ratings and plays", "files", "plex", False
    ),
    "library.duplicates.user_data.restore.preview": RunKind(
        "Planning a ratings and plays restore", "files", "plex", False
    ),
    "library.duplicates.user_data.restore.execute": RunKind(
        "Restoring ratings and plays", "files", "plex", True
    ),
    "plex.playlists.duplicate_removals.audit": RunKind(
        "Finding stale playlist entries", "entries", "plex", False
    ),
    "plex.playlists.duplicate_removals.repair.preview": RunKind(
        "Planning playlist repairs", "entries", "plex", False
    ),
    "plex.playlists.duplicate_removals.repair.execute": RunKind(
        "Repairing playlist entries", "entries", "plex", False
    ),
    # 0.8.60: removing repeated tracks inside one Plex playlist.
    "plex.playlists.repeats.execute": RunKind(
        "Removing repeated playlist entries", "entries", "plex", False
    ),
    "library.full_auto.batches.preview": RunKind(
        "Planning Full Auto batches", "files", "spark", False
    ),
    "library.full_auto.batches.execute": RunKind(
        "Running Full Auto", "files", "spark", True, title="Full Auto"
    ),
    "library.recovery.restore.execute": RunKind("Restoring removed files", "files", "undo", True),
    "library.recovery.restore.undo.execute": RunKind("Undoing a restore", "files", "undo", True),
    "library.conductor_research.run": RunKind(
        "Researching conductor credits", "recordings", "search", False
    ),
    "library.artist_names.alphabet_lookup.run": RunKind(
        "Looking up names in your alphabet", "artists", "search", False
    ),
    "library.ai_research_report.run": RunKind(
        "Asking AI for research reports", "tracks", "assistant", False
    ),
    "library.cover_reading.run": RunKind("Reading covers with AI", "tracks", "assistant", False),
    # 0.8.61: an artist's discography read from MusicBrainz, and the re-check of matched tracks
    # (its differences wait in Review; neither changes a file).
    "library.missing_albums.report": RunKind(
        "Finding missing albums", "release groups", "search", False
    ),
    "library.musicbrainz_recheck.start": RunKind(
        "Checking matched tracks against MusicBrainz", "tracks", "research", False
    ),
    # 0.8.62: a plugin's check, source or report (its findings and proposals wait in Review;
    # it never changes a file).
    "library.plugins.run": RunKind("Running a plugin", "tracks", "research", False),
}


# Fill uses the same confirmed batch writer as an ordinary tag edit.
_FILL: Final = RunKind(
    "Filling disc titles, sort names, artist lists and conductors",
    "songs",
    "apply",
    True,
    title="Disc titles, sort names, artist lists and conductors filled",
)
DISPLAY_KINDS: Final = (*RUN_KINDS.values(), _FILL)


def run_kind(operation: str, *, release_fill: bool = False) -> RunKind:
    """The plain name, unit and icon of one run's operation (``UNKNOWN_RUN`` when unknown)."""

    if operation == "library.tags.batch.apply" and release_fill:
        return _FILL
    return RUN_KINDS.get(operation, UNKNOWN_RUN)


__all__ = ["DISPLAY_KINDS", "RUN_KINDS", "UNKNOWN_RUN", "RunKind", "run_kind"]
