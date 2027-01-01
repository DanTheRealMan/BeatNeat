"""Settings > Library > Duplicate copies.

The settings of the duplicate copies rule (Duplicates and Library > More > Duplicate copies tool;
``library.duplicates.*``): which folder's copy is kept when the copies' audio ranks equal
(``duplicate_copies_location_priority``: one folder per line, ``*`` for every other folder), whether
the bit rate or the integrity verdict decides first after lossless, the duration tolerance of a
fingerprint or recording-id proof, the weakest proof a removal accepts, whether a removal first
carries the removed copy's reviewed metadata to an unreviewed kept copy, how much audio one audit
may read in full, whether a removal is limited to copies of one album, whether the copy in a folder
that fits its tags is kept first within one location, whether whole albums are kept together
("Retain full albums"), how many tracks a whole album has at least, whether a sync tool's version or
backup folder ranks last, whether the carry holds back a compilation album, whether the best
lossless and the best lossy copy are both kept (one per format class), which retained copy a removed
duplicate's playlist entries point to, and whether the re-audit of past removals leaves swaps
decided only by a tie-break or only by a truncated final frame as they are.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
)

from beatneat.config import UserSettings
from beatneat.ui.exact_values import show_number
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

# 0.7.67: the Settings name of duplicate_copies_keep_whole_albums.
RETAIN_FULL_ALBUMS = "Retain full albums"
RETAIN_FULL_ALBUMS_ROW = "Duplicate copies: retain full albums"

_QUALITY_ORDERS = (
    ("Lossless, then bit rate, then integrity", "lossless_bitrate_integrity"),
    ("Lossless, then integrity, then bit rate", "lossless_integrity_bitrate"),
)
_REQUIRED_PROOFS = (
    ("Any proof: identical audio, fingerprint or reviewed recording", "recording"),
    ("Identical audio or the same (or matching) fingerprint", "fingerprint"),
    ("Identical audio only", "identical_audio"),
)
# 0.7.85: the acoustic comparison of look-alikes (duplicate_copies_acoustic_match).
_ACOUSTIC_MATCHES = (
    ("Compare fingerprints, measuring missing ones in memory · Recommended", "measure"),
    ("Compare stored fingerprints only", "stored"),
    ("Do not compare fingerprints", "off"),
)
ACOUSTIC_MATCH_ROW = "Duplicate copies: matching fingerprints"
_ALBUM_SCOPES = (
    ("Copies of one album only", "same_album"),
    ("Copies on any album (compilations too)", "any_album"),
)
# 0.7.85: one copy per format class (duplicate_copies_keep_per_format_class).
_FORMAT_CLASS_RULES = (
    ("Keep the best lossless and the best lossy copy · Recommended", "per_format_class"),
    ("Keep one copy (the best, lossless first)", "single_best"),
)
FORMAT_CLASSES_ROW = "Duplicate copies: formats"
# 0.7.89: a removed duplicate's playlist entries (duplicate_copies_playlist_target).
_PLAYLIST_TARGETS = (
    ("The best lossless copy · Recommended", "lossless"),
    ("The best lossy copy (smaller)", "lossy"),
    ("The copy of its own format class", "same_class"),
)
PLAYLIST_TARGET_ROW = "Duplicate copies: playlist target"
# 0.7.90: the re-audit of past removals (library.duplicates.reaudit.*).
REAUDIT_TIE_BREAK_ROW = "Duplicate re-audit: tie-break swaps"
REAUDIT_TRUNCATED_ROW = "Duplicate re-audit: truncated final frames"
# 0.8.36 part DQ: the proof a duplicate needs and how the re-audit's swaps are approved.
RECORDING_PROOF_ROW = "Duplicate copies: recording proof"
OTHER_MIX_ROW = "Duplicate copies: same take, another mix"
REAUDIT_EXECUTE_ROW = "Duplicate re-audit: swaps"
# 0.8.59: what the re-audit uses of your backup copies when recovery no longer has the removed
# file: nothing, only exact copies, or exact copies and backup originals to judge.
REAUDIT_BACKUP_COPIES_ROW = "Duplicate re-audit: backup copies"
_RECORDING_PROOFS = (
    ("The fingerprints must agree too · Recommended", "fingerprints_agree"),
    ("The reviewed recording alone", "recording_id"),
)
_OTHER_MIXES = (
    ("Another recording · Recommended", "different_recording"),
    ("The same recording", "same_recording"),
)
# 0.8.61: files with a video track in Duplicates
# (duplicate_copies_video_tracks).
VIDEO_TRACKS_ROW = "Files with a video track in Duplicates"
_VIDEO_TRACKS = (
    ("Leave out · Recommended", "leave_out"),
    ("Include", "include"),
)
# 0.9.11: copies made by the Sound workshop (duplicate_copies_sound_workshop).
SOUND_WORKSHOP_ROW = "Copies made by the Sound workshop"
_SOUND_WORKSHOP = (
    ("Leave them alone, but show them · Recommended", "leave_alone"),
    ("Treat them like any other duplicate", "like_any_other"),
)
_REAUDIT_EXECUTES = (
    ("Review each swap first · Recommended", "approved_proposals"),
    ("Carry out a confirmed preview page", "confirmed_page"),
)
_REAUDIT_BACKUP_COPIES = (
    (
        "Exact copies, and originals to judge (proposals need approval) · Recommended",
        "exact_and_originals",
    ),
    ("Only exact copies", "exact_only"),
    ("Off", "off"),
)


def _combo(name: str, accessible: str, choices: tuple[tuple[str, str], ...]) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(name)
    combo.setAccessibleName(accessible)
    for label, value in choices:
        combo.addItem(label, value)
    return combo


class DuplicateCopiesSettingsGroup:
    """Build, load and read the duplicate-copies rows of the Library settings form."""

    def __init__(
        self, settings: UserSettings, *, open_exclusions: Callable[[], None] | None = None
    ) -> None:
        self._open_exclusions = open_exclusions
        self.compare_after_scan = WrappingCheckBox("Compare copies after a scan")
        self.compare_after_scan.setObjectName("duplicateCopiesCompareAfterScanCheckBox")
        self.compare_after_scan.setToolTip(
            "Compare and save results in the background after a scan."
        )
        self.collect_steps = WrappingCheckBox("Collect decisions before preview")
        self.collect_steps.setObjectName("duplicateCopiesCollectStepsCheckBox")
        self.remember_exclusions = WrappingCheckBox("Remember Not duplicates decisions")
        self.remember_exclusions.setObjectName("duplicateCopiesRememberExclusionsCheckBox")
        self.offer_album_override = WrappingCheckBox("Offer Remove anyway for one group")
        self.offer_album_override.setObjectName("duplicateCopiesOfferAlbumOverrideCheckBox")
        self.pattern_pilot_groups = QSpinBox()
        self.pattern_pilot_groups.setObjectName("duplicateCopiesPatternPilotGroupsSpinBox")
        self.pattern_pilot_groups.setAccessibleName("Groups in a duplicate removal pilot")
        self.pattern_pilot_groups.setRange(1, 256)
        self.pattern_pilot_groups.setToolTip(
            "Compare the first groups in the pattern's preview before removing the rest."
        )
        self.compact_threshold = QSpinBox()
        self.compact_threshold.setObjectName("duplicateCopiesCompactThresholdSpinBox")
        self.compact_threshold.setAccessibleName("Copies needed for the compact comparison table")
        self.compact_threshold.setRange(2, 30)
        self.reaudit_confirm_review = WrappingCheckBox("Confirm reviewed swaps in one step")
        self.reaudit_confirm_review.setObjectName("duplicateReauditConfirmReviewCheckBox")
        self.location_priority = QPlainTextEdit()
        self.location_priority.setObjectName("duplicateCopiesLocationPriorityEdit")
        self.location_priority.setAccessibleName(
            "Folders whose copy is kept first, one per line; an asterisk stands for every other "
            "folder"
        )
        self.location_priority.setToolTip(
            "When copies of one recording have equally good audio, the copy under the first "
            "folder listed here is kept. One folder per line; one line holds '*' for every "
            "folder the list does not name. By default the list holds only '*', so no folder is "
            "preferred; list your main library folder before '*' and a device-backup folder after "
            "it to keep their copies first and last."
        )
        self.location_priority.setMaximumHeight(96)
        self.fitting_folders = WrappingCheckBox(
            "Keep the copy in its album's or artist's folder first"
        )
        self.fitting_folders.setObjectName("duplicateCopiesFittingFoldersCheckBox")
        self.fitting_folders.setAccessibleName(
            "Within one location, keep the copy whose folder fits its tags first"
        )
        self.fitting_folders.setToolTip(
            "On by default. When copies have equally good audio and lie under the same folder "
            "of the list above, the copy in its album's folder (below its artist's folder) is "
            "kept before one in a scrambled iPod folder (F00-F99) or in another album's folder, "
            "ahead of reviewed tags, the standard file name and the shorter path. Off: the "
            "reviewed tags, the standard file name and the shorter path decide without it."
        )
        self.sync_backups_last = WrappingCheckBox(
            "Rank sync tools' version and backup folders last"
        )
        self.sync_backups_last.setObjectName("duplicateCopiesSyncBackupsLastCheckBox")
        self.sync_backups_last.setAccessibleName(
            "Rank a copy in a sync tool's version or backup folder last"
        )
        self.sync_backups_last.setToolTip(
            "On by default. A copy under a sync tool's version or backup folder (GoodSync "
            "_gsdata_ and _saved_, Syncthing .stversions, a NAS or Windows recycle bin, a "
            "snapshot folder) ranks last among copies of equal audio and location, like a "
            "scrambled iPod folder. Needs the folder setting above. Off: such folders are judged "
            "by their names."
        )
        # 0.7.67: the setting is named "Retain full albums"; the key stays
        # duplicate_copies_keep_whole_albums. The former label stays a search term.
        self.keep_whole_albums = WrappingCheckBox(RETAIN_FULL_ALBUMS)
        self.keep_whole_albums.setObjectName("duplicateCopiesKeepWholeAlbumsCheckBox")
        self.keep_whole_albums.setAccessibleName(
            f"{RETAIN_FULL_ALBUMS} (keep whole albums together when removing duplicate copies)"
        )
        set_search_terms(
            self.keep_whole_albums,
            "retain full albums",
            "full albums",
            "whole albums",
            "keep whole albums together",
        )
        self.keep_whole_albums.setToolTip(
            f"{RETAIN_FULL_ALBUMS} (keep whole albums together when removing duplicate copies). "
            "On by default. A copy in a folder that holds a whole album (every track 1 to N of "
            "each disc under one album tag) is never removed for a loose copy; when a loose copy "
            "is better, both are kept. Of two or more whole copies of one album, the album with "
            "the best audio (lossless share, mean bit rate, integrity, then location and folder) "
            "is kept whole, and another album is removed whole only when every one of its tracks "
            "has a proven copy in the kept album; albums that only partly overlap are both kept. "
            "Off: each track's best copy is kept."
        )
        self.format_classes = _combo(
            "duplicateCopiesFormatClassComboBox",
            "Which copies of a song in lossless and lossy formats are kept",
            _FORMAT_CLASS_RULES,
        )
        self.format_classes.setToolTip(
            "Recommended: when a song's copies include a lossless (uncompressed: FLAC, WAV, "
            "AIFF, APE, ALAC, WMA Lossless) and a lossy (compressed: MP3, AAC, Ogg Vorbis, WMA, "
            "MP2) copy, the best copy of each class is kept and the other copies are removed; of "
            "whole albums, the best lossless album and the best lossy album are kept whole. Keep "
            "one copy: only the single best copy (lossless first) is kept."
        )
        set_search_terms(
            self.format_classes,
            "lossless",
            "lossy",
            "flac",
            "mp3",
            "compressed",
            "uncompressed",
            "format class",
        )
        self.playlist_target = _combo(
            "duplicateCopiesPlaylistTargetComboBox",
            "Which retained copy a removed duplicate's playlist entries point to",
            _PLAYLIST_TARGETS,
        )
        self.playlist_target.setToolTip(
            "When duplicates are removed, their Plex playlist entries are pointed to a retained "
            "copy (the position is kept, never a second copy). Recommended: the best retained "
            "lossless copy (highest quality); or the best retained lossy copy (the smaller "
            "file); or the copy of the removed copy's own format class. "
            "Library > More > Duplicate copies tool > More > Repair playlists… repairs the entries "
            "past "
            "removals left."
        )
        set_search_terms(
            self.playlist_target, "playlist", "lossless", "lossy", "retained copy", "repair"
        )
        # 0.7.90: many swaps a re-audit proposes rest on a tie-break alone or only on a
        # truncated final frame.
        self.reaudit_skip_tie_break = WrappingCheckBox(
            "Leave a past removal that only a tie-break would swap as it is"
        )
        self.reaudit_skip_tie_break.setObjectName("duplicateReauditSkipTieBreakCheckBox")
        self.reaudit_skip_tie_break.setAccessibleName(
            "The re-audit leaves past removals whose swap only a tie-break decides"
        )
        self.reaudit_skip_tie_break.setToolTip(
            "On by default. When audio quality ties and only a tie-break would make the "
            "removed copy win, the re-audit leaves the removal as it is. Turn this off to "
            "propose the swap."
        )
        set_search_terms(self.reaudit_skip_tie_break, "re-audit", "reaudit", "tie-break", "churn")
        self.reaudit_skip_truncated = WrappingCheckBox(
            "Leave a past removal that only a truncated final frame would swap as it is"
        )
        self.reaudit_skip_truncated.setObjectName("duplicateReauditSkipTruncatedCheckBox")
        self.reaudit_skip_truncated.setAccessibleName(
            "The re-audit leaves past removals whose swap only a truncated final frame decides"
        )
        self.reaudit_skip_truncated.setToolTip(
            "On by default. When repairing the kept copy's truncated final frame would "
            "make it rank first again, the re-audit leaves the removal as it is. Turn "
            "this off to propose the swap."
        )
        set_search_terms(
            self.reaudit_skip_truncated, "re-audit", "reaudit", "truncated frame", "churn"
        )
        # 0.8.36 part DQ: a duplicate is removed only when its fingerprints agree.
        self.recording_proof = _combo(
            "duplicateCopiesRecordingProofComboBox",
            "Whether copies of one reviewed recording need agreeing fingerprints too",
            _RECORDING_PROOFS,
        )
        self.recording_proof.setToolTip(
            "Recommended: two files of the same reviewed MusicBrainz recording are copies only "
            "when their acoustic fingerprints agree too (a match, or every stretch of the "
            "music matching); without fingerprints they are listed unproven, and when the "
            "fingerprints differ they are kept apart. The other choice trusts the recording "
            "alone."
        )
        set_search_terms(
            self.recording_proof, "recording", "fingerprint", "proof", "different recording"
        )
        self.other_mix = _combo(
            "duplicateCopiesOtherMixComboBox",
            "Whether the same take in another mix counts as another recording",
            _OTHER_MIXES,
        )
        self.other_mix.setToolTip(
            "Recommended: when the fingerprints show the same take in another mix (every "
            "stretch close, few matching, at one offset: a remaster, a stereo or mono mix), the "
            "files are another recording and never removed as copies. The other choice lets "
            "the stretch-by-stretch comparison prove them copies."
        )
        set_search_terms(self.other_mix, "mix", "remaster", "mono", "fingerprint")
        # 0.8.61: files with a video track (an MP4 or M4A music video) stay out of Duplicates.
        self.video_tracks = _combo(
            "duplicateCopiesVideoTracksComboBox",
            "Whether files with a video track take part in Duplicates",
            _VIDEO_TRACKS,
        )
        self.video_tracks.setToolTip(
            "Recommended: a file with a video track (a music video saved as an MP4, M4A or WMA "
            "file) is never grouped, ranked, kept or removed as a copy of a song. It stays in "
            "Library and its tags stay writable; Duplicates says how many files it left out, "
            "and Library's With a video track filter lists them. Include compares them like "
            "any other file."
        )
        set_search_terms(self.video_tracks, "video", "music video", "mp4", "m4a", "movie")
        # 0.9.11: copies a person made in the Sound workshop.
        self.sound_workshop = _combo(
            "duplicateCopiesSoundWorkshopComboBox",
            "What Duplicates does with copies made by the Sound workshop",
            _SOUND_WORKSHOP,
        )
        self.sound_workshop.setToolTip(
            "Recommended: a copy you made in the Sound workshop is shown beside its song and "
            "never ticked for removal by itself. You can still tick it. The other choice "
            "lets the usual rules decide; an enhanced copy, or one made from an MP3, never "
            "ranks above its original."
        )
        set_search_terms(self.sound_workshop, "sound workshop", "enhanced", "converted", "copies")
        self.reaudit_execute = _combo(
            "duplicateReauditExecuteComboBox",
            "How the re-audit's swaps of past removals are approved",
            _REAUDIT_EXECUTES,
        )
        self.reaudit_execute.setToolTip(
            "Recommended: the re-audit of past removals lists each swap for review and carries "
            "out only the swaps you approved. The other choice carries out every swap of a "
            "confirmed preview page at once."
        )
        set_search_terms(self.reaudit_execute, "re-audit", "reaudit", "swap", "review")
        self.reaudit_backup_copies = _combo(
            "duplicateReauditBackupCopiesComboBox",
            "What the re-audit uses of your backup copies when the recovery folder doesn't have "
            "the removed file",
            _REAUDIT_BACKUP_COPIES,
        )
        self.reaudit_backup_copies.setToolTip(
            "Recommended: when a past removal's copy is gone from the recovery folder, the "
            "re-audit looks at the same place in your mirror folders. An exact copy (its recorded "
            "size and SHA-256, or size and fingerprint) is used like the recovery copy. A backup "
            "original with older tags is only used to judge: a different recording or clearly "
            "better audio becomes a proposal you approve, restored with its older tags and "
            "researched afterwards. Backup copies are never moved or changed."
        )
        set_search_terms(
            self.reaudit_backup_copies, "re-audit", "reaudit", "backup", "mirror", "recovery"
        )
        self.whole_album_min_tracks = QSpinBox()
        self.whole_album_min_tracks.setObjectName("duplicateCopiesWholeAlbumMinTracksSpinBox")
        self.whole_album_min_tracks.setAccessibleName("Fewest tracks of a whole album")
        self.whole_album_min_tracks.setRange(2, 99)
        self.whole_album_min_tracks.setSuffix(" tracks")
        self.whole_album_min_tracks.setToolTip(
            "A folder's album counts as a whole album only with at least this many tracks "
            "(every track 1 to N present). Default 4."
        )
        self.quality_order = _combo(
            "duplicateCopiesQualityOrderComboBox",
            "Which audio quality decides first after lossless",
            _QUALITY_ORDERS,
        )
        self.quality_order.setToolTip(
            "Lossless always comes first. By default the higher effective bit rate (the VBR "
            "average, or the rate derived from the audio) decides next and the integrity "
            "verdict (pass, attention, fail) after it; the other order prefers a copy that "
            "passes the integrity check over a higher bit rate."
        )
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setObjectName("duplicateCopiesToleranceSpinBox")
        self.tolerance.setAccessibleName("Duration tolerance of a fingerprint or recording proof")
        self.tolerance.setRange(0.0, 10.0)
        self.tolerance.setSingleStep(0.5)
        self.tolerance.setDecimals(1)
        self.tolerance.setSuffix(" s")
        self.tolerance.setToolTip(
            "Two files proven alike by the same stored fingerprint or the same reviewed "
            "MusicBrainz recording are one recording only when their durations differ by at "
            "most this much; a longer or shorter cut is kept separate. Identical audio needs no "
            "tolerance. Default 2 seconds."
        )
        self.acoustic_match = _combo(
            "duplicateCopiesAcousticMatchComboBox",
            "Whether look-alike files are compared by their acoustic fingerprints",
            _ACOUSTIC_MATCHES,
        )
        self.acoustic_match.setToolTip(
            "Recommended: two files with the same artist, title, length, version and channels "
            "that nothing else proves copies (two rips of one CD track at other bit rates, an "
            "MP3 and a FLAC of one recording) are compared by their Chromaprint fingerprints: "
            "the stored one, else one fpcalc measures now, in memory (nothing is stored). "
            "Fingerprints that differ in a few percent of their bits prove the files copies "
            "(matching fingerprints); another recording differs in about half and is kept "
            "separate. Stored only: unfingerprinted files are not measured. Off: only identical "
            "audio, the same stored fingerprint or the same reviewed recording prove copies."
        )
        set_search_terms(
            self.acoustic_match, "fingerprint", "chromaprint", "fpcalc", "rips", "unproven"
        )
        self.required_proof = _combo(
            "duplicateCopiesRequiredProofComboBox",
            "The weakest proof a duplicates removal accepts",
            _REQUIRED_PROOFS,
        )
        self.required_proof.setToolTip(
            "Groups proven by a weaker proof are listed but not removed. Identical audio: the "
            "same file, or the same audio payload with every tag excluded. Fingerprint: the "
            "same stored Chromaprint fingerprint. Reviewed recording: the same MusicBrainz "
            "recording a reviewer approved, with title, artist and duration agreeing."
        )
        self.carry_metadata = WrappingCheckBox(
            "Carry the removed copy's reviewed tags to the kept copy first"
        )
        self.carry_metadata.setObjectName("duplicateCopiesCarryMetadataCheckBox")
        self.carry_metadata.setAccessibleName(
            "Write the removed copy's reviewed tags to an unreviewed kept copy before removing"
        )
        self.carry_metadata.setToolTip(
            "On by default. When the kept copy's tags were never reviewed but the removed "
            "copy's were (written through Review, or verified as is), the removal first writes "
            "those values to the kept copy through the metadata transaction (verified backup, "
            "Undo), then removes the other copy. Off: such groups are removed without it."
        )
        # 0.7.68: a removed copy's reviewed compilation album is not carried.
        self.carry_skip_compilations = WrappingCheckBox(
            "Do not carry a compilation album to the kept copy"
        )
        self.carry_skip_compilations.setObjectName("duplicateCopiesCarrySkipCompilationsCheckBox")
        self.carry_skip_compilations.setAccessibleName(
            "Hold back the reviewed tags of a removed copy whose album is a compilation"
        )
        self.carry_skip_compilations.setToolTip(
            "On by default. If the removed copy's reviewed album is a compilation, keep "
            "the retained copy's own tags. You can review the retained copy to tag its "
            "album. If both copies have compilation tags and a reviewer explicitly "
            "approved the values, they are carried. Turn this off to carry reviewed tags "
            "from compilations too."
        )
        set_search_terms(
            self.carry_skip_compilations,
            "compilation carry",
            "carry compilation album",
            "promo only",
        )
        self.max_hashed_gb = QSpinBox()
        self.max_hashed_gb.setObjectName("duplicateCopiesMaxHashedSpinBox")
        self.max_hashed_gb.setAccessibleName("Most audio one duplicates audit reads in full")
        self.max_hashed_gb.setRange(1, 4096)
        # 0.7.71: the budget has always been GiB (1,024 x 1,024 x 1,024 bytes).
        self.max_hashed_gb.setSuffix(" GiB")
        self.max_hashed_gb.setToolTip(
            "Comparing audio reads files in full, only files whose format, bit rate and "
            "duration allow identical audio. One audit (a page, or the whole-library report) "
            "reads at most this much; a group that needs identical-audio proof and is not read "
            "is listed as unproven. Default 1,000 GiB."
        )
        self.album_scope = _combo(
            "duplicateCopiesAlbumScopeComboBox",
            "Whether a removal is limited to copies of one album",
            _ALBUM_SCOPES,
        )
        self.album_scope.setToolTip(
            "By default a removal only removes copies of one album (copies in one folder, or "
            "copies whose album titles agree): a compilation's copy of an album track stays "
            "with its compilation. Any album removes those copies too."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Automatic comparison", self.compare_after_scan)
        form.addRow("Step through decisions", self.collect_steps)
        form.addRow("Keep pairs apart", self.remember_exclusions)
        if self._open_exclusions is not None:
            saved_pairs = QPushButton("Saved pairs…")
            saved_pairs.setObjectName("duplicateExclusionsOpen")
            saved_pairs.setAccessibleName("Review pairs marked Not duplicates")
            saved_pairs.setMinimumHeight(24)
            saved_pairs.clicked.connect(self._open_exclusions)
            form.addRow("Not duplicates", saved_pairs)
        form.addRow("Copies on other albums", self.offer_album_override)
        form.addRow("Groups in a removal pilot", self.pattern_pilot_groups)
        form.addRow("Show compact comparison from", self.compact_threshold)
        form.addRow("Duplicate copies: keep first under", self.location_priority)
        form.addRow("Duplicate copies: folders", self.fitting_folders)
        form.addRow("Duplicate copies: sync backups", self.sync_backups_last)
        form.addRow(RETAIN_FULL_ALBUMS_ROW, self.keep_whole_albums)
        form.addRow(FORMAT_CLASSES_ROW, self.format_classes)
        form.addRow(PLAYLIST_TARGET_ROW, self.playlist_target)
        form.addRow("Duplicate copies: whole album size", self.whole_album_min_tracks)
        form.addRow("Duplicate copies: audio quality", self.quality_order)
        form.addRow("Duplicate copies: duration tolerance", self.tolerance)
        form.addRow("Duplicate copies: required proof", self.required_proof)
        form.addRow(ACOUSTIC_MATCH_ROW, self.acoustic_match)
        form.addRow(RECORDING_PROOF_ROW, self.recording_proof)
        form.addRow(OTHER_MIX_ROW, self.other_mix)
        form.addRow(VIDEO_TRACKS_ROW, self.video_tracks)
        form.addRow(SOUND_WORKSHOP_ROW, self.sound_workshop)
        form.addRow("Duplicate copies: reviewed tags", self.carry_metadata)
        form.addRow("Duplicate copies: compilation albums", self.carry_skip_compilations)
        form.addRow("Duplicate copies: audio read per audit", self.max_hashed_gb)
        form.addRow("Duplicate copies: albums", self.album_scope)
        form.addRow(REAUDIT_TIE_BREAK_ROW, self.reaudit_skip_tie_break)
        form.addRow(REAUDIT_TRUNCATED_ROW, self.reaudit_skip_truncated)
        form.addRow("Reviewing past removals", self.reaudit_confirm_review)
        form.addRow(REAUDIT_EXECUTE_ROW, self.reaudit_execute)
        form.addRow(REAUDIT_BACKUP_COPIES_ROW, self.reaudit_backup_copies)

    def set_values(self, settings: UserSettings) -> None:
        self.compare_after_scan.setChecked(settings.duplicate_copies_compare_after_scan)
        self.collect_steps.setChecked(settings.duplicate_copies_collect_steps)
        self.remember_exclusions.setChecked(settings.duplicate_copies_remember_exclusions)
        self.offer_album_override.setChecked(settings.duplicate_copies_offer_album_override)
        self.pattern_pilot_groups.setValue(settings.duplicate_copies_pattern_pilot_groups)
        self.compact_threshold.setValue(settings.duplicate_copies_compact_threshold)
        self.location_priority.setPlainText("\n".join(settings.duplicate_copies_location_priority))
        self.fitting_folders.setChecked(settings.duplicate_copies_prefer_fitting_folders)
        self.sync_backups_last.setChecked(settings.duplicate_copies_rank_sync_backups_last)
        self.keep_whole_albums.setChecked(settings.duplicate_copies_keep_whole_albums)
        self.format_classes.setCurrentIndex(
            max(self.format_classes.findData(settings.duplicate_copies_keep_per_format_class), 0)
        )
        self.playlist_target.setCurrentIndex(
            max(self.playlist_target.findData(settings.duplicate_copies_playlist_target), 0)
        )
        self.whole_album_min_tracks.setValue(settings.duplicate_copies_whole_album_min_tracks)
        self.quality_order.setCurrentIndex(
            max(self.quality_order.findData(settings.duplicate_copies_quality_order), 0)
        )
        show_number(self.tolerance, settings.duplicate_copies_duration_tolerance_seconds)
        self.required_proof.setCurrentIndex(
            max(self.required_proof.findData(settings.duplicate_copies_required_proof), 0)
        )
        self.acoustic_match.setCurrentIndex(
            max(self.acoustic_match.findData(settings.duplicate_copies_acoustic_match), 0)
        )
        self.carry_metadata.setChecked(settings.duplicate_copies_carry_metadata)
        self.carry_skip_compilations.setChecked(settings.duplicate_copies_carry_skip_compilations)
        self.max_hashed_gb.setValue(settings.duplicate_copies_max_hashed_gb)
        self.album_scope.setCurrentIndex(
            max(self.album_scope.findData(settings.duplicate_copies_album_scope), 0)
        )
        self.reaudit_confirm_review.setChecked(settings.duplicate_reaudit_confirm_review)
        self.reaudit_skip_tie_break.setChecked(settings.duplicate_reaudit_skip_tie_break_swaps)
        self.reaudit_skip_truncated.setChecked(settings.duplicate_reaudit_skip_truncated_frame_only)
        for combo, value in (
            (self.recording_proof, settings.duplicate_copies_recording_proof),
            (self.other_mix, settings.duplicate_copies_other_mix),
            (self.video_tracks, settings.duplicate_copies_video_tracks),
            (self.sound_workshop, settings.duplicate_copies_sound_workshop),
            (self.reaudit_execute, settings.duplicate_reaudit_execute),
            (self.reaudit_backup_copies, settings.duplicate_reaudit_use_backup_copies),
        ):
            combo.setCurrentIndex(max(combo.findData(value), 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own (the folder list as entered, validated by
        the settings model when saved)."""

        folders = [line.strip() for line in self.location_priority.toPlainText().splitlines()]
        return {
            "duplicate_copies_compare_after_scan": self.compare_after_scan.isChecked(),
            "duplicate_copies_collect_steps": self.collect_steps.isChecked(),
            "duplicate_copies_remember_exclusions": self.remember_exclusions.isChecked(),
            "duplicate_copies_offer_album_override": self.offer_album_override.isChecked(),
            "duplicate_copies_pattern_pilot_groups": self.pattern_pilot_groups.value(),
            "duplicate_copies_compact_threshold": self.compact_threshold.value(),
            "duplicate_copies_location_priority": [line for line in folders if line],
            "duplicate_copies_prefer_fitting_folders": self.fitting_folders.isChecked(),
            "duplicate_copies_rank_sync_backups_last": self.sync_backups_last.isChecked(),
            "duplicate_copies_keep_whole_albums": self.keep_whole_albums.isChecked(),
            "duplicate_copies_keep_per_format_class": self.format_classes.currentData(),
            "duplicate_copies_playlist_target": self.playlist_target.currentData(),
            "duplicate_copies_whole_album_min_tracks": self.whole_album_min_tracks.value(),
            "duplicate_copies_quality_order": self.quality_order.currentData(),
            "duplicate_copies_duration_tolerance_seconds": self.tolerance.value(),
            "duplicate_copies_required_proof": self.required_proof.currentData(),
            "duplicate_copies_acoustic_match": self.acoustic_match.currentData(),
            "duplicate_copies_carry_metadata": self.carry_metadata.isChecked(),
            "duplicate_copies_carry_skip_compilations": self.carry_skip_compilations.isChecked(),
            "duplicate_copies_max_hashed_gb": self.max_hashed_gb.value(),
            "duplicate_copies_album_scope": self.album_scope.currentData(),
            "duplicate_reaudit_skip_tie_break_swaps": self.reaudit_skip_tie_break.isChecked(),
            "duplicate_reaudit_skip_truncated_frame_only": self.reaudit_skip_truncated.isChecked(),
            "duplicate_copies_recording_proof": self.recording_proof.currentData(),
            "duplicate_copies_other_mix": self.other_mix.currentData(),
            "duplicate_copies_video_tracks": self.video_tracks.currentData(),
            "duplicate_copies_sound_workshop": self.sound_workshop.currentData(),
            "duplicate_reaudit_execute": self.reaudit_execute.currentData(),
            "duplicate_reaudit_confirm_review": self.reaudit_confirm_review.isChecked(),
            "duplicate_reaudit_use_backup_copies": self.reaudit_backup_copies.currentData(),
        }


__all__ = [
    "ACOUSTIC_MATCH_ROW",
    "FORMAT_CLASSES_ROW",
    "OTHER_MIX_ROW",
    "REAUDIT_EXECUTE_ROW",
    "REAUDIT_TIE_BREAK_ROW",
    "REAUDIT_TRUNCATED_ROW",
    "RECORDING_PROOF_ROW",
    "RETAIN_FULL_ALBUMS",
    "RETAIN_FULL_ALBUMS_ROW",
    "SOUND_WORKSHOP_ROW",
    "VIDEO_TRACKS_ROW",
    "DuplicateCopiesSettingsGroup",
]
