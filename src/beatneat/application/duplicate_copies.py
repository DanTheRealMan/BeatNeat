"""Read-only audit of duplicate copies of one recording, with proof and the kept copy (0.7.61).

``library.duplicates.audit`` groups the library's files that are copies of the same recording and
says, per group, which copy the duplicate-copies rule keeps (``domain/duplicate_copies``) and
why. It uses what the inventory and identification tables already store and reads files only
when a proof needs them, bounded:

1. **Candidates** (database only): files whose folded primary artist and title (bracketed labels
   left out) agree and whose durations are within the tolerance plus 3 seconds; files with the
   same stored Chromaprint fingerprint; files with the same reviewed MusicBrainz recording id (an
   applied identification candidate); files of one folder whose names agree without track number
   and copy marker ("01 Hells Bells.mp3", "Hells Bells-Copy(1).mp3"). Candidates are joined into
   clusters; a cluster of more than ``MAX_CLUSTER_MEMBERS`` files is reported, never compared.
   Files of one container family whose bit rate, sample rate, channel count and duration (to
   the millisecond) agree are candidates too, whatever their tags or names say (identical audio
   under other tags), in buckets of at most ``MAX_AUDIO_BUCKET`` files.
2. **Proof** per pair: ``identical_file`` (whole-file SHA-256) and ``identical_audio`` (the audio
   payload digest of one container family, every tag excluded), read only for files of one
   family, bit rate and duration (within 0.5 s) whose payload lengths (MP3/MP2: the ID3 header and
   the last 128 bytes) or sizes allow it, within the hashing budget (setting
   ``duplicate_copies_max_hashed_gb``); ``same_fingerprint`` and ``same_recording`` from the
   database; 0.7.85 ``matching_fingerprint``: look-alikes no other proof links, whose durations,
   versions and channels agree, compared by their Chromaprint fingerprints (the stored one, else
   one ``fpcalc`` measures in memory; setting ``duplicate_copies_acoustic_match``): two rips of
   one recording differ in a few percent of their bits, another recording in about half
   (``fingerprint_differs``: kept separate). Every proof needs durations within
   ``duplicate_copies_duration_tolerance_seconds``, the same version words (live, remix, edit,
   remaster, explicit/clean ...) and channel count, and for a recording id the folded title and
   primary artist agreeing. Proven pairs form groups; a group in
   which two files that are not identical audio disagree on duration, version or channels is not
   a group (``inconsistent_group``). Pairs whose candidate keys or proofs say "same" but whose
   duration or version differ are reported ``keep_separate`` with the reason; candidates without
   proof are ``unproven`` (fingerprinting them, ``library.fingerprint``, can prove them).
3. **Ranking** (``domain.duplicate_copies.rank_copies``): lossless (FLAC, APE, ALAC), the
   effective bit rate the inventory stores (an average for VBR, derived from the audio where the
   header has none, 0.7.58), the integrity verdict (a file not yet audited gets the bounded
   structural check in memory when its verdict would decide), the location priority, the
   folder fit (0.7.63: the copy in its album's or artist's folder before one in a scrambled iPod
   folder or another album's folder; :class:`FolderIndex` counts each folder's albums), tags
   BeatNeat wrote through Review (or a reviewer verified as is), the standard file name.
4. **Metadata carry**: when the kept copy's tags were never reviewed and a removed copy's were,
   the removed copy's reviewed values (the managed values its last write journaled, or the
   verified tags) are planned for the kept copy first (setting ``duplicate_copies_carry_metadata``).
   0.7.68 (setting ``duplicate_copies_carry_skip_compilations``): a compilation album is held back
   (``carry_held_compilation``): album artist Various Artists, a compilation release type the tool
   knows (the MusicBrainz release type the reviewed write recorded, the MusicBrainz secondary type
   of the approved release) or a recognized DJ/promo/compilation series; carried anyway when the
   kept copy's own tags are a compilation too and the values come from an explicit reviewer
   approval.

Nothing here writes; ``automation/duplicate_copy_operations`` previews and executes removals.

0.8.0. Example: the report listed thousands of ``copies`` groups with ``remove_paths``, but a
300-group chunk of it removed 6 and refused 295 ``different_albums``:
the removal's album scope (``duplicate_copies_album_scope`` = ``same_album``) was only a
``not_removable`` code in the audit. Under ``duplicates_audit_album_scope`` =
``kept_by_album_scope`` (default) the audit reports such a group with the status
``kept_by_album_scope`` (:func:`apply_album_scope`): its ``albums`` listed, no ``remove_paths``
(what the scope keeps is ``album_scope_paths``), counted apart in the summary, so the report's
``copies`` groups are what a pass can remove. The removal plans are unchanged.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
import time
import weakref
from collections import OrderedDict, defaultdict, namedtuple
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime
from functools import lru_cache
from itertools import pairwise
from pathlib import Path, PureWindowsPath
from typing import Any, Final, cast

from mutagen import MutagenError
from sqlalchemy import String, bindparam, func, select, text, type_coerce
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import sound_marks
from beatneat.application.audio_origins import AudioOrigins
from beatneat.application.audio_quality import (
    AnalysisSettings,
    QualityProfiles,
    quality_settings,
)
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.credits_audit import (
    JournalGeneration,
    JournalIndex,
    WriteJournal,
    chain_of,
    extend_write_journal,
    journal_generation,
    journal_index,
    load_write_journal,
    path_key,
)
from beatneat.application.duplicate_patterns import PATTERNS, PatternCount, pattern_from_stage
from beatneat.application.file_checks import FileCheckMemory
from beatneat.application.gui_yield import pause_for_gui, release_pausing, sort_pausing
from beatneat.application.media_fields_set import only_labels
from beatneat.application.metadata_comparison import metadata_write_differs
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
    checked_source_status,
)
from beatneat.application.release_policy import (
    VERIFIED_AS_IS_REASON,
    looks_like_live_album_title,
    looks_like_remix_album_title,
)
from beatneat.application.video_tracks import VideoTrackIndex
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.config import UserSettings
from beatneat.db.compressed_text import inventory_fingerprint_sql, sql_text
from beatneat.db.duplicate_exclusion_repository import ExcludedCopy, ExcludedPair
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.moved_places import earlier_places
from beatneat.db.repositories import normalize_path
from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.audit_currency import effective_integrity_state
from beatneat.domain.chromaprint import (
    MATCH_BIT_ERROR_RATE,
    MIN_OVERLAP_ITEMS,
    SEGMENT_MATCH_BIT_ERROR_RATE,
    FingerprintComparison,
    PackedFingerprint,
    decompress_packed,
    fingerprint_bit_error_rate,
    packed_bit_error_rate,
    segmented_bit_error_rate,
    window_compare,
)
from beatneat.domain.curation_rules_0796 import names_remaster
from beatneat.domain.identification import (
    DUPLICATE_COPIES_PROVIDER,
    TRANSACTION_ONLY_PROVIDERS,
)
from beatneat.domain.naming_parts import without_leading_year
from beatneat.domain.sound_note import WorkshopSound
from beatneat.domain.source_damage import classify_source_integrity, repair_codes
from beatneat.filesystem.path_identity import mapped_drive_roots
from beatneat.media_reads import read_slot

STATUSES: Final = ("copies", "kept_by_album_scope", "keep_separate", "unproven")
DEFAULT_ITEM_STATUSES: Final = ("copies", "kept_by_album_scope", "keep_separate")
# 0.8.0: the audit's status of a copies group the album scope keeps whole.
ALBUM_SCOPE_STATUS: Final = "kept_by_album_scope"
# 0.8.10: a removal's kept copy chosen by the user (``keep``) instead of the ranking.
KEPT_BY_RANKING: Final = "ranking"
KEPT_BY_YOU: Final = "you"
KEEP_CHOICE_SENTENCE: Final = "You chose this copy."
KEEP_CHOICE_REMOVED_SENTENCE: Final = "Removed for the copy you chose."
# 0.9.11: a group in which nothing goes but, if they say so, a copy the person made.
OWN_COPIES_SENTENCE: Final = "The other files here are copies you made in the Sound workshop."
OWN_COPY_REMOVED_SENTENCE: Final = "You chose to remove this copy of yours."
# A group the whole-album rule decided keeps its albums together: a chosen copy is refused.
KEEP_CHOICE_ALBUM_CODE: Final = "keep_choice_whole_album"
STATUS_MESSAGES: Final[Mapping[str, str]] = {
    "copies": "Proven copies of one recording: one copy is kept, the others can be removed.",
    "kept_by_album_scope": (
        "Proven copies of one recording on different albums (a compilation and the original "
        "album, say). Your Duplicate copies: albums setting limits removals to copies from the "
        "same album, so every copy in this group is kept."
    ),
    "keep_separate": (
        "The files look alike but are different versions (or their durations differ beyond "
        "the tolerance); they are never grouped."
    ),
    "unproven": (
        "The files look alike, but there is no proof they are the same recording. "
        "Fingerprint them and compare again."
    ),
}
REASON_MESSAGES: Final[Mapping[str, str]] = {
    "reviewer_kept_apart": "You marked these copies as not duplicates.",
    "version_differs": "The titles (or albums) name different versions.",
    "duration_differs": "The durations differ by more than the tolerance.",
    "mono_stereo": "One file is mono and the other stereo.",
    "title_differs": "The folded titles disagree.",
    "artist_differs": "The folded primary artists disagree.",
    "inconsistent_group": (
        "Proofs link the files, but two of them that are not identical audio disagree on "
        "duration, version or channels; the files are not grouped."
    ),
    "too_many_candidates": "Too many look-alike files to compare in one group.",
    "no_proof": (
        "No identical audio, fingerprint (the same, or a matching one) or reviewed recording id "
        "links the files."
    ),
    "proof_below_required": (
        "The group's proof falls short of your Duplicate copies: required proof setting."
    ),
    "kept_copy_damaged": "The copy the rule keeps is a damaged source; nothing is removed.",
    # 0.8.x (unreleased): the kept copy's storage did not answer while it was checked (a NAS
    # outage): not damage, and nothing is removed until it can be read.
    "kept_copy_unreachable": (
        "The copy the rule keeps could not be read just now (its storage did not answer); "
        "compare again when it answers. Nothing is removed."
    ),
    # 0.9.9: what the kept copy promises is not proven, and a real lossless copy would go for it.
    "kept_copy_lossy": (
        "The rule would keep a lossy copy and remove a lossless one. Nothing is removed until "
        "you choose the copy to keep."
    ),
    "kept_copy_origin_unclear": (
        "Nothing shows for certain which copy is better: the one the rule keeps may come from a "
        "file of lower quality, such as an MP3, or the recording itself has no higher "
        "frequencies. Nothing is "
        "removed until you choose the copy to keep."
    ),
    "kept_copy_detail_unproven": (
        "The copy the rule keeps wins only by its higher bit depth or sample rate, and nothing "
        "measured shows that the extra detail is real. Choose Analyse the audio, or choose the "
        "copy to keep."
    ),
    # 0.9.10: a copy known to be whole never goes for a damaged or a never measured one.
    "kept_copy_flawed": (
        "The copy that would stay has more damage. Choose which copy to keep before removing any."
    ),
    "kept_copy_unmeasured": (
        "The sound of one or more copies has not been measured. Choose Analyse the audio "
        "before removing any copies."
    ),
    # 0.9.11: one of the copies was changed or enhanced by the Sound workshop.
    "sound_changed_copy": (
        "The Sound workshop changed the sound of one of these copies, so nothing shows which one "
        "is better. Nothing is removed until you choose the copy to keep."
    ),
    # 0.9.11 (duplicate_copies_sound_workshop = leave_alone): nothing else is in the group.
    "own_copies": (
        "Copies you made in the Sound workshop are left alone, as your setting says. Tick one to "
        "remove it."
    ),
    # 0.7.85: look-alikes whose Chromaprint fingerprints clearly differ.
    "fingerprint_differs": (
        "The files' acoustic fingerprints differ enough to indicate another recording or "
        "performance. Your Duplicate copies: matching fingerprints setting keeps them apart."
    ),
    # 0.8.36 part DQ: a recording id alone no longer proves copies.
    "other_mix": (
        "The fingerprints show the same take in another mix (every stretch close, few matching): "
        "another recording. Your Duplicate copies: same take, another mix setting keeps both."
    ),
    "recording_unconfirmed": (
        "The files carry the same reviewed recording id, but no agreeing fingerprints confirm "
        "it as your Duplicate copies: recording proof setting requires. Fingerprint the files "
        "and compare again."
    ),
    "carry_version_differs": (
        "The removed copy's reviewed title names another version than the kept copy's tags; its "
        "metadata is not carried and the group is not removed."
    ),
    "carry_refused": "The kept copy cannot receive the removed copy's reviewed metadata.",
    "carry_held_compilation": (
        "The removed copy's reviewed album is a compilation. Your Duplicate copies: compilation "
        "albums setting leaves the kept copy's tags as they are."
    ),
    "hash_budget_exhausted": (
        "The comparison reached the limit in Duplicate copies: audio read per audit before "
        "checking these files."
    ),
    # Older saved reports can still carry this reason.
    "fingerprint_limit_reached": (
        "The audit measured as many fingerprints as one audit may before these files were "
        "compared. Fingerprint the library and compare again."
    ),
    "unreadable": "A file could not be read to compare its audio.",
    "audit_failed": "Comparing these files failed unexpectedly; nothing is proven.",
    "different_albums": (
        "The copies are on different albums. Your Duplicate copies: albums setting limits "
        "removal to copies from the same album."
    ),
    "different_album_tracks": (
        "Two positions of one album (different track or disc numbers): never copies of each "
        "other, even with identical audio."
    ),
    # 0.7.98 part B, ruling dh.
    "numbered_title": (
        "Your Duplicates: numbered titles setting treats numbered titles on one album or show "
        "as distinct performances unless their audio is identical."
    ),
    # 0.7.66: whole albums are kept together (duplicate_copies_keep_whole_albums).
    "album_overlap_kept": (
        "The whole albums only partly overlap (not every track of one has a proven copy in the "
        "other); both are kept whole and nothing is removed from them."
    ),
    "album_split_selection": (
        "The selection names only some files of whole albums the rule decides together; name "
        "every file of both albums so the losing album is removed whole, never in part."
    ),
    "album_context_incomplete": (
        "This audit page did not reach every copy of the whole albums this group links; audit "
        "the whole library (report) to decide them."
    ),
    "album_removal_blocked": (
        "Another track of this whole album cannot be removed; an album is removed whole or not "
        "at all, so every copy in it is kept."
    ),
    "album_and_loose_kept": (
        "The copy in a whole album and a better loose copy are both kept; nothing is left to "
        "remove."
    ),
    "album_kept_whole": (
        "Every copy of the group belongs to a whole album that is kept whole; nothing is left "
        "to remove."
    ),
}
MAX_CLUSTER_MEMBERS: Final = 128
# 0.7.85: look-alikes whose fingerprints differ in this share of their bits or more are another
# recording (a live take, a re-recording, another mix): kept separate.
DIFFERENT_RECORDING_BIT_ERROR_RATE: Final = 0.30
CANDIDATE_SLACK_SECONDS: Final = 3.0
# Files of one container family, bit rate, sample rate, channel count and duration (to the
# millisecond) are candidates whatever their tags; a bucket larger than this is a coincidence.
MAX_AUDIO_BUCKET: Final = 16
MAX_AUDIO_CLUSTER: Final = 32
IDENTICAL_DURATION_SLACK: Final = 0.5
MAX_AUDIT_LIMIT: Final = 1_000
DEFAULT_AUDIT_LIMIT: Final = 200
# 0.7.63: the most files of one folder a folder fit reads from the database.
_FOLDER_LIMIT: Final = 5_000
_BATCH: Final = 500
_CHUNK: Final = 1024 * 1024
_UUID: Final = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_GIB: Final = 1024**3


# -- settings ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AuditSettings:
    """The settings that shape an audit (and bind into a removal's confirmation)."""

    tolerance: float = 2.0
    required_proof: rules.RequiredProof = "recording"
    quality_order: rules.QualityOrder = "lossless_bitrate_integrity"
    location_priority: tuple[str, ...] = rules.DEFAULT_LOCATION_PRIORITY
    carry_metadata: bool = True
    # 0.7.68: a compilation album is not carried (carry_held_compilation).
    carry_skip_compilations: bool = True
    max_hashed_bytes: int = 1000 * _GIB
    album_scope: rules.AlbumScope = "same_album"
    # The naming template's file name is the standard name of a copy (the last tie-break).
    naming_template: str = "{album_artist}/{album}/{disc_track} - {title}.mp3"
    include_disc_when_single: bool = True
    # 0.7.63: within one location, the copy whose folder fits its tags is kept first.
    prefer_fitting_folders: bool = True
    # 0.7.66: whole albums are kept together (application/duplicate_albums); a whole album has at
    # least this many tracks; a sync tool's version or backup folder ranks last in the fit.
    keep_whole_albums: bool = True
    whole_album_min_tracks: int = 4
    rank_sync_backups_last: bool = True
    # 0.7.85 (the format-class rule): the best lossless and the best lossy copy of a
    # song are both kept (setting duplicate_copies_keep_per_format_class).
    keep_per_format_class: bool = True
    # 0.7.85: look-alikes are compared by their Chromaprint fingerprints (measure: stored, else
    # measured in memory; stored: stored only; off: never).
    acoustic_match: str = "measure"
    fingerprint_executable: str = "fpcalc"
    # 0.7.88 part B: the quality model (detailed: the audio-quality profiles; basic: 0.7.87) and
    # how profiles are found (the cache, header reads, bounded decodes in memory).
    quality: aq.QualitySettings = field(default_factory=aq.QualitySettings)
    analysis: AnalysisSettings = field(default_factory=AnalysisSettings)
    # 0.7.96 part A, ruling dc (``duplicate_copies_quality_remaster``): a remaster
    # wins when the measured quality ties, and a remaster label alone keeps no copies apart.
    prefer_remasters: bool = True
    # 0.7.98 part B, ruling dh (``duplicate_copies_numbered_titles``): numbered
    # titles of one album or show ("Saint Stephen", "Saint Stephen (2)") are distinct
    # performances, apart unless their audio is identical; "copy_marker": as before 0.7.98.
    numbered_titles: str = "distinct_performances"
    # 0.8.36 part DQ (``duplicate_copies_recording_proof``): a reviewed recording id proves
    # copies only when their fingerprints agree too; (``duplicate_copies_other_mix``) the
    # windowed comparison's "same take, another mix" verdict is another recording.
    recording_proof: str = "fingerprints_agree"
    other_mix: str = "different_recording"
    # 0.8.61 (``duplicate_copies_video_tracks``): a file with
    # a video track is left out of every group (leave_out), or compared as before (include).
    video_tracks: str = "leave_out"
    # 0.9.11 (``duplicate_copies_sound_workshop``): a copy a person made of a song in the Sound
    # workshop is shown and left alone (leave_alone), or ranked as before (like_any_other).
    sound_workshop: str = "leave_alone"

    @classmethod
    def from_user_settings(cls, settings: UserSettings) -> AuditSettings:
        return cls(
            tolerance=float(settings.duplicate_copies_duration_tolerance_seconds),
            required_proof=settings.duplicate_copies_required_proof,
            quality_order=settings.duplicate_copies_quality_order,
            location_priority=rules.validate_location_priority(
                settings.duplicate_copies_location_priority
            ),
            carry_metadata=settings.duplicate_copies_carry_metadata,
            carry_skip_compilations=settings.duplicate_copies_carry_skip_compilations,
            max_hashed_bytes=int(settings.duplicate_copies_max_hashed_gb) * _GIB,
            album_scope=settings.duplicate_copies_album_scope,
            naming_template=settings.naming_template,
            include_disc_when_single=settings.include_disc_when_single,
            prefer_fitting_folders=settings.duplicate_copies_prefer_fitting_folders,
            keep_whole_albums=settings.duplicate_copies_keep_whole_albums,
            whole_album_min_tracks=int(settings.duplicate_copies_whole_album_min_tracks),
            rank_sync_backups_last=settings.duplicate_copies_rank_sync_backups_last,
            keep_per_format_class=(
                settings.duplicate_copies_keep_per_format_class == "per_format_class"
            ),
            acoustic_match=settings.duplicate_copies_acoustic_match,
            fingerprint_executable=settings.fingerprint_executable,
            quality=quality_settings(settings),
            analysis=AnalysisSettings.from_user_settings(settings),
            prefer_remasters=settings.duplicate_copies_quality_remaster == "after_measured",
            numbered_titles=settings.duplicate_copies_numbered_titles,
            recording_proof=settings.duplicate_copies_recording_proof,
            other_mix=settings.duplicate_copies_other_mix,
            video_tracks=settings.duplicate_copies_video_tracks,
            sound_workshop=settings.duplicate_copies_sound_workshop,
        )

    def document(self) -> dict[str, Any]:
        return {
            "duration_tolerance_seconds": self.tolerance,
            "required_proof": self.required_proof,
            "quality_order": self.quality_order,
            "location_priority": list(self.location_priority),
            "carry_metadata": self.carry_metadata,
            "carry_skip_compilations": self.carry_skip_compilations,
            "max_hashed_gb": round(self.max_hashed_bytes / _GIB, 3),
            "album_scope": self.album_scope,
            "naming_template": self.naming_template,
            "prefer_fitting_folders": self.prefer_fitting_folders,
            "keep_whole_albums": self.keep_whole_albums,
            "whole_album_min_tracks": self.whole_album_min_tracks,
            "rank_sync_backups_last": self.rank_sync_backups_last,
            "keep_per_format_class": (
                "per_format_class" if self.keep_per_format_class else "single_best"
            ),
            "acoustic_match": self.acoustic_match,
            "acoustic_match_bit_error_rate": MATCH_BIT_ERROR_RATE,
            # 0.7.88 part B.
            "quality": self.quality.document(),
            "analysis": self.analysis.document() if self.quality.detailed else None,
            # 0.7.96 (ruling dc): remasters win a measured tie.
            "prefer_remasters": self.prefer_remasters,
            # 0.7.98 (ruling dh): numbered titles of one album are distinct performances.
            "numbered_titles": self.numbered_titles,
            # 0.8.36 part DQ: a recording id proves copies only with agreeing fingerprints.
            "recording_proof": self.recording_proof,
            "other_mix": self.other_mix,
            # 0.8.61: files with a video track are left out of every group (or included).
            "video_tracks": self.video_tracks,
            # 0.9.11: copies made in the Sound workshop are left alone (or compared).
            "sound_workshop": self.sound_workshop,
        }


# -- inventory rows ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CopyRow:
    """One current inventory file as the audit sees it."""

    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    title: str | None
    artist: str | None
    album: str | None
    album_artist: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None
    date: str | None
    genre: str | None
    composer: str | None
    producer: str | None
    publisher: str | None
    duration: float | None
    bitrate: int | None
    sample_rate: int | None
    channels: int | None
    integrity_state: str
    integrity_findings: str | None
    review_state: str
    fingerprint_digest: str | None = None
    recording_ids: tuple[str, ...] = ()
    # 0.8.12: when the stored integrity verdict was audited, as stored (None: never).
    integrity_checked_at: str | None = None
    # 0.8.12: the name, suffix and folder key, worked out once (a page's comparison asked for
    # them about three million times); not part of the row's identity.
    _name: str | None = field(default=None, init=False, compare=False, repr=False)
    _suffix: str | None = field(default=None, init=False, compare=False, repr=False)
    _folder_key: str | None = field(default=None, init=False, compare=False, repr=False)
    _normalized: str | None = field(default=None, init=False, compare=False, repr=False)

    def _parts(self) -> None:
        # One parse of the path for its name, suffix and folder key.
        parsed = PureWindowsPath(self.path)
        object.__setattr__(self, "_name", parsed.name)
        object.__setattr__(self, "_suffix", parsed.suffix.casefold())
        object.__setattr__(self, "_folder_key", str(parsed.parent).casefold())

    @property
    def name(self) -> str:
        if self._name is None:
            self._parts()
        return cast(str, self._name)

    @property
    def suffix(self) -> str:
        if self._suffix is None:
            self._parts()
        return cast(str, self._suffix)

    @property
    def family(self) -> str | None:
        return rules.family(self.suffix)

    @property
    def normalized_path(self) -> str:
        """``normalize_path`` of the path (0.8.12: worked out once; the path is absolute)."""

        found = self._normalized
        if found is None:
            found = normalize_path(Path(self.path))
            object.__setattr__(self, "_normalized", found)
        return found

    @property
    def folder_key(self) -> str:
        if self._folder_key is None:
            self._parts()
        return cast(str, self._folder_key)

    @property
    def recording_id(self) -> str | None:
        """The one reviewed MusicBrainz recording id (several distinct ids prove nothing)."""

        return self.recording_ids[0] if len(self.recording_ids) == 1 else None

    @property
    def versions(self) -> frozenset[str]:
        return rules.version_words(
            self.title,
            album_live=looks_like_live_album_title(self.album),
            album_remix=looks_like_remix_album_title(self.album),
        )

    @property
    def integrity_class(self) -> str:
        return classify_source_integrity(
            self.integrity_state, self.integrity_findings
        ).classification

    def tag_values(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in CARRIED_FIELDS}


# 0.8.63: the integrity classes that say nothing about the copy now: never audited, or
# checked by an older version of the audit (domain/audit_currency). The audit checks
# such a copy in memory (bounded, nothing stored) before it is kept.
UNKNOWN_INTEGRITY: Final = frozenset({"not_checked", "outdated"})
CARRIED_FIELDS: Final = (
    "title",
    "artist",
    "album_artist",
    "album",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
)
_TEXT_FIELDS: Final = ("title", "artist", "album_artist", "album", "date", "genre")
_CREDIT_FIELDS: Final = ("composer", "producer", "publisher")
_POSITION_FIELDS: Final = ("track_number", "track_total", "disc_number", "disc_total")


def load_rows(
    session_factory: sessionmaker[Session],
    *,
    paths: Sequence[Path] | None = None,
    include_unavailable: bool = False,
    videos: VideoTrackIndex | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[CopyRow]:
    """The files of your library (all, or exactly ``paths``), with their stored proofs. A file
    that is hidden or outside the saved folders is no copy (0.9.10): keeping it would take the song
    out of the library.

    ``include_unavailable`` (0.7.88 part B, with ``paths``): also the records of files no longer
    there (a removed copy's record keeps its facts while the copy waits in managed recovery).

    ``videos`` (0.8.61): under *Files with a video track in Duplicates* = Leave out, the files
    holding a video track are left out (``application/video_tracks``; the index keeps them for
    the comparison's counts); 0.8.62: under Include, the Matroska and WebM ones still are (read-only
    rows). None: every file, as before.

    0.8.64: the rows are made and sorted pausing for a busy window (``gui_yield``), as they are
    read (:func:`_plain_rows`); the same rows in the same order.
    """

    table = InventoryRecordModel
    fingerprint = FingerprintModel
    columns = (
        table.id,
        table.path,
        table.size_bytes,
        table.modified_time_ns,
        table.title,
        table.artist,
        table.album,
        table.album_artist,
        table.track_number,
        table.track_total,
        table.disc_number,
        table.disc_total,
        table.date,
        table.genre,
        table.composer,
        table.producer,
        table.publisher,
        table.duration_seconds,
        table.bitrate,
        table.sample_rate,
        table.channels,
        table.audio_integrity_state,
        table.audio_integrity_findings,
        # 0.8.63: whether today's audit stands behind the saved verdict
        # (domain/audit_currency; duration_seconds is read above).
        table.audio_integrity_version,
        table.header_duration_seconds,
        table.fingerprint_duration_seconds,
        table.fingerprint_failure_kind,
        # 0.8.12: as stored (text); read as a time only for the copies a document shows.
        type_coerce(table.audio_integrity_checked_at, String).label("integrity_checked_at"),
        table.review_state,
        table.fingerprint_state,
        fingerprint.algorithm,
        fingerprint.algorithm_version,
        fingerprint.fingerprint_digest,
    )
    base = select(*columns).outerjoin(fingerprint, fingerprint.id == table.current_fingerprint_id)
    raw: list[Any] = []
    with session_factory() as session:
        if not (include_unavailable and paths is not None):
            base = base.where(table.status != "error", *library_files(session))
        if paths is None:
            raw.extend(_plain_rows(session, base, progress=progress))
        else:
            keys = sorted({normalize_path(path) for path in paths})
            for start in range(0, len(keys), _BATCH):
                batch = keys[start : start + _BATCH]
                raw.extend(session.execute(base.where(table.normalized_path.in_(batch))))
        recordings = _recording_ids(session, None if paths is None else [int(r.id) for r in raw])
    # 0.8.64: a row at a time, pausing for a busy window. Made in one comprehension, the rows of
    # the whole library (190,000 on the synthetic library) kept the window waiting for the
    # interpreter lock at each of its calls into Python.
    rows: list[CopyRow] = []
    for index, row in enumerate(raw):
        if progress and index % 1000 == 0:
            progress(index, len(raw), "Checking file details.")
        pause_for_gui()
        copy = CopyRow(
            record_id=int(row.id),
            path=str(row.path),
            size_bytes=int(row.size_bytes),
            modified_time_ns=int(row.modified_time_ns),
            title=row.title,
            artist=row.artist,
            album=row.album,
            album_artist=row.album_artist,
            track_number=row.track_number,
            track_total=row.track_total,
            disc_number=row.disc_number,
            disc_total=row.disc_total,
            date=row.date,
            genre=row.genre,
            composer=row.composer,
            producer=row.producer,
            publisher=row.publisher,
            duration=None if row.duration_seconds is None else float(row.duration_seconds),
            bitrate=row.bitrate,
            sample_rate=row.sample_rate,
            channels=row.channels,
            # 0.8.63: an outdated verdict is unknown; the audit checks such a copy
            # in memory before it is kept, as one never audited.
            integrity_state=str(effective_integrity_state(row) or "not_checked"),
            integrity_findings=row.audio_integrity_findings,
            review_state=str(row.review_state or "not_ready"),
            fingerprint_digest=(
                str(row.fingerprint_digest)
                if row.fingerprint_state == "ready"
                and row.algorithm == "chromaprint"
                and row.algorithm_version == "2"
                and row.fingerprint_digest
                else None
            ),
            recording_ids=tuple(sorted(recordings.get(int(row.id), ()))),
            integrity_checked_at=row.integrity_checked_at,
        )
        rows.append(copy)
    # 0.8.64: freed when this function returned, the driver's rows held the lock for 40-50 ms.
    if progress and raw:
        progress(len(raw), len(raw), "Checking file details.")
    release_pausing(raw, recordings)
    if videos is not None:
        rows = videos.leave_out(rows)
    # ``list.sort`` compares in C holding the interpreter lock (0.1-0.2 s for the whole library).
    sort_pausing(rows, key=lambda item: (item.path.casefold(), item.record_id))
    return rows


# 0.8.37 (part SC, U-01): rows taken from the driver's cursor at a time. One ``fetchall`` of the
# whole library (300,000 rows of 29 columns) converted every row in one call that held the
# interpreter lock throughout: the window (Compare copies runs in the desktop) stood still for
# 1.4-2.1 s at 300,000 tracks.
PLAIN_FETCH_ROWS: Final = 5_000


def _plain_rows(
    session: Session, statement: Any, *, progress: Callable[[int, int, str], None] | None = None
) -> list[Any]:
    """0.8.12: every row of ``statement`` read on the driver's cursor, as named tuples of its
    columns: the values the session gives (the columns are integers, reals and text), without
    its per-row processing (about 3 s for the whole library on a production-size one).

    0.8.37 (part SC): :data:`PLAIN_FETCH_ROWS` rows at a time, pausing for a busy window
    between them (``gui_yield``); the same rows in the same order."""

    total = 0
    if progress:
        total = int(session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
        progress(0, total, "Reading file records.")
    compiled = statement.compile(
        dialect=session.get_bind().dialect, compile_kwargs={"literal_binds": True}
    )
    shape = namedtuple("_Row", [column.key for column in statement.selected_columns])  # type: ignore[misc]
    cursor = session.connection().connection.cursor()
    rows: list[Any] = []
    try:
        cursor.execute(str(compiled))
        while chunk := cursor.fetchmany(PLAIN_FETCH_ROWS):
            pause_for_gui()
            rows.extend(shape._make(values) for values in chunk)
            if progress:
                progress(len(rows), total, "Reading file records.")
        return rows
    finally:
        cursor.close()


def _utc_text(value: object) -> str | None:
    """A stored time (as the database holds it) as ISO 8601 in UTC (a time stored without its
    zone is UTC); text that is no time is given as it is."""

    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return str(value)
    if not isinstance(value, datetime):
        return None
    return (value if value.tzinfo is not None else value.replace(tzinfo=UTC)).isoformat()


class FolderIndex:
    """0.7.63: the files directly in each folder, by folded album and album artist (what a
    copy's folder fit compares: is the folder another album's?).

    Built from every inventory row an audit loaded (:meth:`from_rows`), or read from the
    database one folder at a time and cached (a removal plans only the named files).
    """

    def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
        self._session_factory = session_factory
        self._folders: dict[str, rules.FolderNeighbours] = {}
        self._complete = False
        self._lock = threading.Lock()

    @classmethod
    def from_rows(cls, rows: Iterable[CopyRow]) -> FolderIndex:
        albums: dict[str, dict[str, int]] = defaultdict(dict)
        artists: dict[str, dict[str, int]] = defaultdict(dict)
        files: dict[str, int] = defaultdict(int)
        for row in rows:
            pause_for_gui()  # 0.8.64: every file of the library, beside the window
            folder = row.folder_key
            album, artist = rules.neighbour_keys(row.album, row.artist, row.album_artist)
            files[folder] += 1
            albums[folder][album] = albums[folder].get(album, 0) + 1
            artists[folder][artist] = artists[folder].get(artist, 0) + 1
        index = cls()
        index._folders = {
            folder: rules.FolderNeighbours(count, albums[folder], artists[folder])
            for folder, count in files.items()
        }
        index._complete = True
        return index

    def neighbours(self, path: str) -> rules.FolderNeighbours | None:
        """The folder of ``path`` (``None``: unknown, its other files are not compared)."""

        folder = str(PureWindowsPath(path).parent).casefold()
        with self._lock:
            found = self._folders.get(folder)
        if found is not None or self._complete:
            return found
        if self._session_factory is None:
            return None
        found = self._read(path)
        with self._lock:
            self._folders[folder] = found
        return found

    def _read(self, path: str) -> rules.FolderNeighbours:
        # The folder of the file's own stored key (``normalize_path``: the platform's separator
        # and case), so the range below is exactly the folder's files.
        normalized = normalize_path(Path(path))
        separator = os.sep
        prefix = normalized[: normalized.rfind(separator) + 1]
        albums: dict[str, int] = {}
        artists: dict[str, int] = {}
        files = 0
        if not prefix:
            return rules.FolderNeighbours(files, albums, artists)
        session_factory = cast(sessionmaker[Session], self._session_factory)
        with session_factory() as session:
            table = InventoryRecordModel
            rows = session.execute(
                select(table.album, table.artist, table.album_artist)
                .where(
                    table.normalized_path > prefix,
                    table.normalized_path < prefix[:-1] + chr(ord(separator) + 1),
                    func.instr(func.substr(table.normalized_path, len(prefix) + 1), separator) == 0,
                    table.status != "error",
                    *library_files(session),
                )
                .limit(_FOLDER_LIMIT)
            )
            for album_value, artist_value, album_artist_value in rows:
                album, artist = rules.neighbour_keys(album_value, artist_value, album_artist_value)
                files += 1
                albums[album] = albums.get(album, 0) + 1
                artists[artist] = artists.get(artist, 0) + 1
        return rules.FolderNeighbours(files, albums, artists)

    def fit(self, row: CopyRow, *, rank_sync_backups_last: bool = False) -> rules.FolderFit:
        return rules.folder_fit(
            row.path,
            album=row.album,
            artist=row.artist,
            album_artist=row.album_artist,
            neighbours=self.neighbours(row.path),
            rank_sync_backups_last=rank_sync_backups_last,
        )


def _recording_ids(session: Session, record_ids: list[int] | None) -> dict[int, set[str]]:
    candidate = IdentificationCandidateModel
    statement = select(candidate.inventory_record_id, candidate.provider_recording_id).where(
        candidate.status == "applied", candidate.provider_recording_id.is_not(None)
    )
    found: dict[int, set[str]] = defaultdict(set)
    batches: Iterable[list[int] | None] = (
        [None]
        if record_ids is None
        else [record_ids[start : start + _BATCH] for start in range(0, len(record_ids), _BATCH)]
    )
    for batch in batches:
        query = (
            statement
            if batch is None
            else statement.where(candidate.inventory_record_id.in_(batch))
        )
        for record_id, recording in session.execute(query):
            pause_for_gui()
            value = str(recording or "").strip().casefold()
            if _UUID.match(value):
                found[int(record_id)].add(value)
    return found


# -- candidates --------------------------------------------------------------------------------


class _Union:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.size = [1] * size

    def find(self, index: int) -> int:
        while self.parent[index] != index:
            self.parent[index] = self.parent[self.parent[index]]
            index = self.parent[index]
        return index

    def union(self, left: int, right: int, *, limit: int | None = None) -> bool:
        """Join two components; with ``limit``, only while the result holds at most that many."""

        a, b = self.find(left), self.find(right)
        if a == b:
            return False
        if limit is not None and self.size[a] + self.size[b] > limit:
            return False
        root, child = min(a, b), max(a, b)
        self.parent[child] = root
        self.size[root] += self.size[child]
        return True


def candidate_clusters(
    rows: Sequence[CopyRow],
    *,
    tolerance: float,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[list[CopyRow]]:
    """Clusters of look-alike files (database facts only), each sorted by path.

    0.8.64: every loop pauses for a busy window (``gui_yield``; a comparison reads the whole
    library on a worker thread of the desktop); the same clusters in the same order."""

    union = _Union(len(rows))
    window = tolerance + CANDIDATE_SLACK_SECONDS
    by_name: dict[tuple[str, str], list[int]] = defaultdict(list)
    by_fingerprint: dict[str, list[int]] = defaultdict(list)
    by_recording: dict[str, list[int]] = defaultdict(list)
    by_file: dict[tuple[str, str], list[int]] = defaultdict(list)
    by_audio: dict[tuple[object, ...], list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        if progress and index % 1000 == 0:
            progress(index, len(rows), "Finding possible copies.")
        pause_for_gui()
        artist = rules.artist_key(row.artist)
        title = rules.loose_title_key(row.title)
        if artist and title and row.duration is not None:
            by_name[(artist, title)].append(index)
        if row.fingerprint_digest:
            by_fingerprint[row.fingerprint_digest].append(index)
        if row.recording_id:
            by_recording[row.recording_id].append(index)
        name = rules.filename_key(row.name)
        if name:
            by_file[(row.folder_key, name)].append(index)
        if row.family is not None and row.duration is not None and row.bitrate:
            # Identical audio has one duration and bit rate, whatever its tags and name say.
            by_audio[
                (
                    row.family,
                    round(row.bitrate / 1000),
                    row.sample_rate,
                    row.channels,
                    round(row.duration, 3),
                )
            ].append(index)
    if progress and rows:
        progress(len(rows), len(rows), "Finding possible copies.")
    for members in by_name.values():
        if len(members) < 2:
            continue
        pause_for_gui()
        ordered = sorted(members, key=lambda index: cast(float, rows[index].duration))
        for left, right in pairwise(ordered):
            if cast(float, rows[right].duration) - cast(float, rows[left].duration) <= window:
                union.union(left, right)
    for group in (*by_fingerprint.values(), *by_recording.values(), *by_file.values()):
        if len(group) < 2:
            continue
        pause_for_gui()
        for left, right in pairwise(group):
            union.union(left, right)
    for group in by_audio.values():
        # A large bucket is a coincidence of constant bit rates, not copies; and a bucket only
        # joins clusters while they stay small, so coincidences never chain look-alike clusters
        # of other songs into one (in a real library: one cluster of over 50,000 files without
        # the bound).
        if 2 <= len(group) <= MAX_AUDIO_BUCKET:
            pause_for_gui()
            for left, right in pairwise(group):
                union.union(left, right, limit=MAX_AUDIO_CLUSTER)
    # 0.8.64: freed when this function returned, these indexes and the clusters' lists below
    # held the interpreter lock for 129-171 ms on the synthetic library (188,753 files).
    release_pausing(by_name, by_fingerprint, by_recording, by_file, by_audio)
    clusters: dict[int, list[CopyRow]] = defaultdict(list)
    for index, row in enumerate(rows):
        pause_for_gui()
        if progress and index % 1000 == 0:
            progress(index, len(rows), "Counting groups.")
        clusters[union.find(index)].append(row)
    found: list[list[CopyRow]] = []
    for copies in clusters.values():
        if len(copies) >= 2:
            pause_for_gui()
            found.append(sorted(copies, key=lambda item: (item.path.casefold(), item.record_id)))
    if progress and rows:
        progress(len(rows), len(rows), "Counting groups.")
    release_pausing(clusters, union.parent, union.size)
    sort_pausing(found, key=lambda members: members[0].path.casefold())
    return found


# -- reading files (bounded) -------------------------------------------------------------------


class HashBudget:
    """The bytes one audit call may read in full to compare audio (thread-safe)."""

    def __init__(self, limit: int) -> None:
        self.limit = max(0, int(limit))
        self.used = 0
        self.files = 0
        self.exhausted = 0
        self._lock = threading.Lock()

    def take(self, size: int, path: str | None = None) -> bool:
        """Take ``size`` bytes of the budget for a file read in full; False when they would
        exceed it. ``path`` (0.8.61) names the file, for a paused comparison's replay budget
        (``automation/duplicate_compare_checkpoint``), which decides by file."""

        del path
        with self._lock:
            if self.used + size > self.limit:
                self.exhausted += 1
                return False
            self.used += size
            self.files += 1
            return True

    def document(self) -> dict[str, Any]:
        return {
            "limit_gb": round(self.limit / _GIB, 3),
            "hashed_gb": round(self.used / _GIB, 3),
            "files_hashed": self.files,
            "files_over_budget": self.exhausted,
        }


def exclusion_evidence(
    row: CopyRow, budget: HashBudget, *, audio_only: bool, require_scanned: bool = False
) -> ExcludedCopy | None:
    """Read fresh evidence for a remembered copy with the audit's bounded hashing budget."""
    from beatneat.audio.media import media_audio_payload_digest

    path = Path(row.path)
    before = checked_source_status(path)
    expected = before.st_size, before.st_mtime_ns
    if require_scanned and expected != (row.size_bytes, row.modified_time_ns):
        raise ValueError("A copy changed since it was scanned. Scan its folder first.")
    if audio_only and (row.duration is None or row.duration <= 0):
        # An ID3 tag can carry a byte span even when the Library found no playable audio.
        return None
    if not budget.take(before.st_size):
        return None
    if audio_only:
        try:
            payload = media_audio_payload_digest(path)
        except (ID3WriteError, MutagenError, OSError, ValueError):
            return None
        if len(payload) != hashlib.sha256().digest_size:
            return None
        digest = payload.hex()
    else:
        identity = capture_source_identity(path)
        if (identity.size_bytes, identity.modified_time_ns) != expected:
            raise MetadataMutationError("A copy changed while its identity was being checked.")
        digest = identity.sha256_hex
    after = checked_source_status(path)
    if not os.path.samestat(before, after) or expected != (after.st_size, after.st_mtime_ns):
        raise MetadataMutationError("A copy changed while its identity was being checked.")
    return ExcludedCopy(row.path, before.st_size, digest, row.record_id if audio_only else None)


@dataclass(slots=True)
class Signature:
    """What was read of one file to compare its audio."""

    file_sha256: str | None = None
    payload_sha256: str | None = None
    payload_length: int | None = None
    error: str | None = None
    over_budget: bool = False


@dataclass(frozen=True, slots=True)
class IntegrityCheck:
    """0.8.12: one bounded structural integrity check measured in memory: the stored audit's
    state and findings document, when it read the file, and whether an earlier audit of this
    process measured it (the file provably unchanged since)."""

    state: str
    findings: str
    checked_at: str
    reused: bool = False


# A file's identity as the operating system reports it: size, modification time (ns), file id
# and volume, and whether it is a regular file.
type FileIdentity = tuple[int, int, int, int, bool]


def file_identity(path: str) -> FileIdentity | None:
    """The file's identity (``os.lstat``), or None when it cannot be read."""

    try:
        found = os.lstat(path)
    except (OSError, ValueError):
        return None
    return (
        found.st_size,
        found.st_mtime_ns,
        found.st_ino,
        found.st_dev,
        stat.S_ISREG(found.st_mode),
    )


# 0.8.12: the most integrity verdicts one process remembers for later duplicates audits (a few
# pages' kept copies on a large library; about 200 bytes each).
INTEGRITY_MEMORY_LIMIT: Final = 50_000


class IntegrityMemory:
    """0.8.12: the structural integrity verdicts duplicates audits measured in memory, kept for
    the process (thread-safe, least recently used first out).

    On a production-size library about 90 % of the files were never audited, so every Compare
    copies read each kept copy over the network again. A later audit reuses a verdict only for
    the same inventory record (path, id, size, modification time, fingerprint duration) whose
    file still has the identity it had when it was read (size, modification time, file id and
    volume, one ``lstat``); anything else is read and checked again. A removal preview and
    execute never use it: they check what they rely on when they plan."""

    def __init__(self, limit: int = INTEGRITY_MEMORY_LIMIT) -> None:
        self._limit = max(0, int(limit))
        self._entries: OrderedDict[tuple[object, ...], tuple[FileIdentity, IntegrityCheck]] = (
            OrderedDict()
        )
        self._lock = threading.Lock()
        self._owner: weakref.ref[object] | None = None

    def bind(self, owner: object) -> None:
        """Serve ``owner`` (a database's session factory): everything remembered for another
        one is forgotten first, so no verdict outlives a switch to another inventory database."""

        with self._lock:
            if self._owner is None or self._owner() is not owner:
                self._entries.clear()
                self._owner = weakref.ref(owner)

    def recall(self, key: tuple[object, ...], identity: FileIdentity) -> IntegrityCheck | None:
        with self._lock:
            found = self._entries.get(key)
            if found is None or found[0] != identity:
                return None
            self._entries.move_to_end(key)
            return found[1]

    def remember(
        self, key: tuple[object, ...], identity: FileIdentity, check: IntegrityCheck
    ) -> None:
        with self._lock:
            self._entries[key] = (identity, replace(check, reused=False))
            self._entries.move_to_end(key)
            while len(self._entries) > self._limit:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._owner = None

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


# The verdicts ``library.duplicates.audit`` remembers for its later calls in this process.
AUDIT_INTEGRITY_MEMORY: Final = IntegrityMemory()


# 0.8.12: how many fingerprint texts and comparisons one process remembers (a page compared about
# 15,000 pairs of about 8,000 prints; about 150 bytes each).
ACOUSTIC_MEMORY_LIMIT: Final = 120_000


@dataclass(slots=True)
class AcousticPrint:
    """0.8.12: one compared file's fingerprint: the SHA-256 of its compressed text, its algorithm
    and, once decompressed, the packed print."""

    digest: bytes
    algorithm: int
    text: str
    packed: PackedFingerprint | None = None


class AcousticMemory:
    """0.8.12: what decompressing and comparing fingerprint texts gave, kept for the process
    (thread-safe, least recently used first out).

    Both are pure functions of the compressed texts (by their SHA-256): whether a text
    decompresses and its algorithm, and the comparison of two texts in their order. A later audit
    asks again only for texts and pairs it has not seen, so comparing a page again neither
    decompresses nor compares its prints a second time; the results are the ones computed."""

    def __init__(self, limit: int = ACOUSTIC_MEMORY_LIMIT) -> None:
        self._limit = max(0, int(limit))
        self._algorithms: OrderedDict[bytes, int | None] = OrderedDict()
        self._comparisons: OrderedDict[tuple[bytes, bytes], FingerprintComparison | None] = (
            OrderedDict()
        )
        self._lock = threading.Lock()
        self._owner: weakref.ref[object] | None = None

    def bind(self, owner: object) -> None:
        """Serve ``owner`` (a database's session factory): what was remembered for another one
        is forgotten first (the results are the texts' own, but nothing outlives a switch to
        another inventory database)."""

        with self._lock:
            if self._owner is None or self._owner() is not owner:
                self._algorithms.clear()
                self._comparisons.clear()
                self._owner = weakref.ref(owner)

    def algorithm(self, digest: bytes) -> tuple[bool, int | None]:
        """(known, the algorithm or None when the text does not decompress)."""

        with self._lock:
            if digest not in self._algorithms:
                return False, None
            self._algorithms.move_to_end(digest)
            return True, self._algorithms[digest]

    def remember_algorithm(self, digest: bytes, algorithm: int | None) -> None:
        with self._lock:
            self._algorithms[digest] = algorithm
            self._algorithms.move_to_end(digest)
            while len(self._algorithms) > self._limit:
                self._algorithms.popitem(last=False)

    def comparison(self, key: tuple[bytes, bytes]) -> tuple[bool, FingerprintComparison | None]:
        with self._lock:
            if key not in self._comparisons:
                return False, None
            self._comparisons.move_to_end(key)
            return True, self._comparisons[key]

    def remember_comparison(
        self, key: tuple[bytes, bytes], comparison: FingerprintComparison | None
    ) -> None:
        with self._lock:
            self._comparisons[key] = comparison
            self._comparisons.move_to_end(key)
            while len(self._comparisons) > self._limit:
                self._comparisons.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._algorithms.clear()
            self._comparisons.clear()
            self._owner = None

    def __len__(self) -> int:
        with self._lock:
            return len(self._algorithms) + len(self._comparisons)


# The process's fingerprint memory (every audit and removal plan: pure results).
ACOUSTIC_MEMORY: Final = AcousticMemory()


def _unpacked(found: AcousticPrint) -> PackedFingerprint:
    """The packed print, decompressed from its text now when it was not yet (a text this
    process decompressed before; the same print)."""

    if found.packed is None:
        found.packed = decompress_packed(found.text)
        if found.packed is None:  # pragma: no cover - remembered as decompressing
            raise ValueError("A fingerprint remembered as valid no longer decompresses.")
    return found.packed


class FileReader:
    """The audit's file reads: payload spans, digests, ALAC detection, structural integrity,
    (0.7.85) stored and measured Chromaprint fingerprints.

    Tests replace the methods; production reads with ``audio`` helpers, bounded.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None = None,
        *,
        fingerprint_executable: str = "fpcalc",
    ) -> None:
        self._session_factory = session_factory
        self._fingerprint_executable = fingerprint_executable
        # 0.8.12: the executables this reader found (one PATH search per audit, not one per
        # measured fingerprint: 454 per page on a production-size library).
        self._executables: dict[str, str | None] = {}
        self._executables_lock = threading.Lock()
        # 0.8.15: what earlier comparisons measured from a file, by its identity
        # (``application/file_checks``; the audit operation sets it, a removal plan never), and
        # every file this reader read with its identity before the read (``touched``: a
        # remembered page is reused only while each still has it).
        self.checks: FileCheckMemory | None = None
        self.touched: dict[str, FileIdentity | None] | None = None
        self._touched_lock = threading.Lock()

    def touch(self, path: str) -> None:
        """Note that ``path`` is read now (its identity first; once per file)."""

        touched = self.touched
        if touched is None or path in touched:
            return
        identity = file_identity(path)
        with self._touched_lock:
            touched.setdefault(path, identity)

    def find_executable(self, name: str) -> str | None:
        """``filesystem.executables.find_executable``, remembered for this reader (an audit or
        a removal plan); a lookup that fails with an error is not remembered."""

        with self._executables_lock:
            if name in self._executables:
                return self._executables[name]
        from beatneat.filesystem.executables import find_executable

        found = find_executable(name)
        with self._executables_lock:
            self._executables[name] = found
        return found

    def mpeg_span(self, path: str) -> tuple[int, int]:
        from beatneat.audio.id3_writer import mp3_audio_payload_span

        self.touch(path)
        return mp3_audio_payload_span(Path(path))

    def hash_file(self, path: str, span: tuple[int, int] | None) -> tuple[str, str | None]:
        """Whole-file SHA-256 and, with ``span``, the SHA-256 of those bytes (one read).

        0.8.15: with ``checks``, a file whose identity is unchanged since an earlier
        comparison hashed it (the same span) is not read again."""

        self.touch(path)
        checks = self.checks
        wanted = None if span is None else [int(span[0]), int(span[1])]
        before = None
        if checks is not None:
            found, before = checks.recall(path, "file_sha256")
            if found is not None and isinstance(found.get("whole"), str):
                if span is None:
                    return str(found["whole"]), None
                if found.get("span") == wanted and isinstance(found.get("part"), str):
                    return str(found["whole"]), str(found["part"])
        digest, part_digest = self._hash_file(path, span)
        if checks is not None:
            checks.remember(
                path,
                "file_sha256",
                {"whole": digest, "span": wanted, "part": part_digest},
                before,
            )
        return digest, part_digest

    @read_slot()
    def _hash_file(self, path: str, span: tuple[int, int] | None) -> tuple[str, str | None]:
        whole = hashlib.sha256()
        part = hashlib.sha256() if span is not None else None
        position = 0
        with open(path, "rb") as stream:
            while chunk := stream.read(_CHUNK):
                whole.update(chunk)
                if part is not None and span is not None:
                    start = max(span[0], position)
                    end = min(span[1], position + len(chunk))
                    if end > start:
                        part.update(chunk[start - position : end - position])
                position += len(chunk)
        return whole.hexdigest(), None if part is None else part.hexdigest()

    @read_slot()
    def payload_digest(self, path: str) -> str:
        from beatneat.audio.media import media_audio_payload_digest

        self.touch(path)
        checks = self.checks
        before = None
        if checks is not None:
            found, before = checks.recall(path, "audio_payload")
            if found is not None and isinstance(found.get("digest"), str):
                return str(found["digest"])
        digest = media_audio_payload_digest(Path(path)).hex()
        if checks is not None:
            checks.remember(path, "audio_payload", {"digest": digest}, before)
        return digest

    def codec_is_lossless(self, path: str, family: str) -> bool | None:
        """0.9.10: whether the header of a file whose ending doesn't say it (``ASKED_FAMILIES``)
        names a lossless codec. None: the header can't be read, so nobody knows."""

        self.touch(path)
        try:
            if family == "mp4":
                from mutagen.mp4 import MP4

                codec = str(getattr(cast(Any, MP4)(path).info, "codec", ""))
                return codec.casefold().startswith("alac") if codec else None
            if family == "asf":
                from mutagen.asf import ASF

                name = str(getattr(cast(Any, ASF)(path).info, "codec_name", ""))
                return "lossless" in name.casefold() if name else None
            if family == "wavpack":
                from beatneat.audio.wavpack_media import wavpack_is_hybrid

                return not wavpack_is_hybrid(Path(path))
            if family == "ogg":
                from beatneat.audio.ogg_media import ogg_codec_is_lossless

                return ogg_codec_is_lossless(path)
            from beatneat.audio.matroska_media import main_codec_is_lossless

            return main_codec_is_lossless(path)
        except Exception:
            return None

    def is_alac(self, path: str) -> bool:
        return self.codec_is_lossless(path, "mp4") is True

    def is_wma_lossless(self, path: str) -> bool:
        """0.7.85: a WMA whose codec is Windows Media Audio Lossless (read once per file)."""

        return self.codec_is_lossless(path, "asf") is True

    def is_wavpack_lossless(self, path: str) -> bool:
        return self.codec_is_lossless(path, "wavpack") is True

    def is_ogg_lossless(self, path: str) -> bool:
        """0.9.10: FLAC inside an .ogg or .oga file."""

        return self.codec_is_lossless(path, "ogg") is True

    def stored_fingerprint(self, record_id: int) -> str | None:
        """0.7.85: the compressed fingerprint the inventory stores for a ready file (no read
        of the file)."""

        if self._session_factory is None:
            return None
        with self._session_factory() as session:
            found = session.execute(
                text(
                    f"SELECT {inventory_fingerprint_sql()} FROM inventory_records "  # nosec B608 # fixed column expression
                    "WHERE id = :id "
                    "AND fingerprint_state = 'ready'"
                ),
                {"id": record_id},
            ).first()
        value = None if found is None else found[0]
        return value if isinstance(value, str) and value.strip() else None

    def stored_fingerprints(self, record_ids: Iterable[int]) -> dict[int, str | None]:
        """0.8.12: :meth:`stored_fingerprint` of many records, read ``_BATCH`` at a time (one
        query per look-alike cluster instead of one per compared file: 14,137 a page)."""

        wanted = sorted(set(record_ids))
        found: dict[int, str | None] = dict.fromkeys(wanted)
        if self._session_factory is None or not wanted:
            return found
        statement = text(
            f"SELECT id, {inventory_fingerprint_sql()} FROM inventory_records "  # nosec B608 # fixed column expression
            "WHERE id IN :ids "
            "AND fingerprint_state = 'ready'"
        ).bindparams(bindparam("ids", expanding=True))
        with self._session_factory() as session:
            for start in range(0, len(wanted), _BATCH):
                for record_id, value in session.execute(
                    statement, {"ids": wanted[start : start + _BATCH]}
                ):
                    found[int(record_id)] = (
                        value if isinstance(value, str) and value.strip() else None
                    )
        return found

    def measured_fingerprint(self, path: str) -> str | None:
        """0.7.85: the file's Chromaprint fingerprint measured now by ``fpcalc`` (its first
        two minutes, as the fingerprint stage measures them); kept in memory, never stored."""

        from beatneat.audio.fingerprint import ChromaprintAdapter, FingerprintGenerationError

        self.touch(path)
        checks = self.checks
        before = None
        if checks is not None:
            found, before = checks.recall(path, "fingerprint")
            if found is not None and isinstance(found.get("fingerprint"), str):
                return str(found["fingerprint"])
        try:
            result = ChromaprintAdapter(
                executable=self._fingerprint_executable, which=self.find_executable
            ).fingerprint(Path(path))
        except (FingerprintGenerationError, OSError, ValueError):
            return None
        if checks is not None and result.fingerprint:
            # Only a measured print is remembered (never a failure or a missing fpcalc).
            checks.remember(path, "fingerprint", {"fingerprint": result.fingerprint}, before)
        return result.fingerprint

    def whole_fingerprint(self, path: str) -> str | None:
        """0.9.10: the fingerprint of the file's audio to its end, measured now and never stored.
        Its first two minutes are :meth:`measured_fingerprint`'s; None when a part can't be read."""

        from beatneat.audio.fingerprint import ChromaprintAdapter, FingerprintGenerationError

        self.touch(path)
        try:
            return (
                ChromaprintAdapter(
                    executable=self._fingerprint_executable, which=self.find_executable
                )
                .fingerprint(Path(path), full_track=True)
                .fingerprint
            )
        except (FingerprintGenerationError, OSError, ValueError):
            return None

    def structural_integrity(self, path: str) -> tuple[str, str] | None:
        """The bounded structural integrity audit in memory (nothing stored)."""

        found = self.integrity_check(path)
        return None if found is None else (found.state, found.findings)

    def integrity_check(
        self, path: str, memory: IntegrityMemory | None = None
    ) -> IntegrityCheck | None:
        """:meth:`structural_integrity` with when it was measured (0.8.12).

        With ``memory`` (a duplicates audit, never a removal plan) a verdict an earlier audit
        of this process measured is reused when the file is provably unchanged since: the same
        inventory record, size and modification time, the same file (size, modification time,
        file id and volume) as when it was measured, which saw the file unchanged during its
        read; else the file is read and checked, and a clean verdict is remembered."""

        if self._session_factory is None:
            return None

        from beatneat.application.audio_integrity import (
            UNREACHABLE_CODE,
            inspect_audio_integrity,
        )
        from beatneat.db.repositories import InventoryRepository

        with self._session_factory() as session:
            record = InventoryRepository(session).get_by_path(Path(path))
        if record is None:
            return None
        key = (
            normalize_path(Path(path)),
            record.id,
            record.size_bytes,
            record.modified_time_ns,
            record.fingerprint_duration_seconds,
        )
        self.touch(path)
        before = file_identity(path) if memory is not None else None
        if memory is not None and before is not None:
            remembered = memory.recall(key, before)
            if remembered is not None:
                return replace(remembered, reused=True)
        # 0.8.15: a verdict an earlier comparison (any process) measured for the file
        # as it is now, the inventory's record unchanged since its scan.
        checks = self.checks if memory is not None else None
        stored_before = None
        if checks is not None:
            found, stored_before = checks.recall(path, "integrity")
            if (
                found is not None
                and stored_before == (record.size_bytes, record.modified_time_ns)
                and isinstance(found.get("state"), str)
                and isinstance(found.get("findings"), str)
                and isinstance(found.get("checked_at"), str)
                # 0.8.x (unreleased): a remembered "MP4 structure invalid" verdict is measured
                # again (audit v7 tells a stale mdat size from a truncated copy).
                and "mp4_structure_invalid" not in str(found.get("findings"))
            ):
                kept = IntegrityCheck(
                    state=str(found["state"]),
                    findings=str(found["findings"]),
                    checked_at=str(found["checked_at"]),
                )
                if memory is not None and before is not None:
                    memory.remember(key, before, kept)
                return replace(kept, reused=True)
        try:
            result = inspect_audio_integrity(record)
        except Exception:
            return None
        check = IntegrityCheck(
            state=result.state,
            findings=json.dumps([asdict(finding) for finding in result.findings]),
            checked_at=result.checked_at.isoformat(),
        )
        if (
            memory is not None
            and before is not None
            and before[:2] == (record.size_bytes, record.modified_time_ns)
            and not any(finding.code == UNREACHABLE_CODE for finding in result.findings)
            and file_identity(path) == before
        ):
            memory.remember(key, before, check)
            if checks is not None:
                checks.remember(
                    path,
                    "integrity",
                    {
                        "state": check.state,
                        "findings": check.findings,
                        "checked_at": check.checked_at,
                    },
                    stored_before,
                )
        return check


def _storage_unreachable(member: Member) -> bool:
    """Whether the member's in-memory check could not read it: its storage did not answer
    (0.8.x unreleased; ``audio_integrity.UNREACHABLE_CODE``, never damage)."""

    check = member.integrity_check
    if check is None or member.integrity_source != "checked_in_memory":
        return False
    try:
        findings = json.loads(check.findings)
    except (TypeError, ValueError):
        return False
    return isinstance(findings, list) and any(
        isinstance(finding, dict) and finding.get("code") == "unreachable" for finding in findings
    )


# -- tag status --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TagInfo:
    """Whether a copy's current tags are reviewed: written through Review, or verified."""

    status: rules.TagStatus
    reason: str
    operation_id: str | None = None
    occurred_at: str | None = None
    # 0.7.68: the reviewed write's (or the verification's) decision: its origin ("manual",
    # "full_auto") and, for a write, the operation of the Review write in its lineage.
    origin: str | None = None
    approval_operation_id: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "operation_id": self.operation_id,
            "occurred_at": self.occurred_at,
        }


_REVIEWED_WRITES_FROM: Final = (
    "SELECT e.operation_id, d.provider, d.origin, d.candidate_id, "
    "d.provider_release_id FROM file_transaction_events e{index} "
    # 0.8.36 (part JX, migration 0096): every event's decision is its indexed column.
    "JOIN review_decisions d ON d.id = e.manifest_decision_id "
    "WHERE e.transaction_kind = 'file_apply' "
    "AND e.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')"
)
_REVIEWED_WRITES: Final = _REVIEWED_WRITES_FROM.format(index="")
# 0.8.36 (part JX): a batch of operations through the operation index, named: with production's
# statistics (the event type's estimate sampled to 1,001 rows) SQLite read every committed Apply
# for each batch of 400 (0.62-0.75 s; 12 ms through the index).
_REVIEWED_WRITES_OF_OPERATIONS: Final = (
    _REVIEWED_WRITES_FROM.format(index=" INDEXED BY ix_file_event_operation_sequence")
    + " AND e.operation_id IN :operations"
)


@dataclass(slots=True)
class _NarrowState:
    """0.8.12: what a narrowed history has read, kept for the process while the journals do not
    change (``TagHistory.shared``): the journal index it reads through, the writes, keys and
    Review decisions read so far, and the lock that guards them. No session factory is held,
    only a weak reference to the one it belongs to."""

    generation: JournalGeneration
    factory: weakref.ref[sessionmaker[Session]]
    index: JournalIndex
    journal: WriteJournal
    reviewed: set[str] = field(default_factory=set)
    approvals: dict[str, Approval] = field(default_factory=dict)
    loaded_keys: set[str] = field(default_factory=set)
    loaded_operations: set[str] = field(default_factory=set)
    reviewed_checked: set[str] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)


_SHARED_LOCK: Final = threading.Lock()
# One shared narrowed history per database (its URL).
_SHARED_HISTORIES: dict[str, _NarrowState] = {}


class TagHistory:
    """The write journal and Review decisions, read once per audit call (read-only).

    0.8.10, ``narrow``: a removal plan names a few files, so the journal is read only for
    the paths asked about (``statuses``): every write ``chain_of`` can reach from them, found
    through the cached ``credits_audit.journal_index`` (read again only after the journal
    changed), and the Review decisions of those writes. The chains and statuses are the ones the
    whole journal gives; planning one group's removal no longer parses the whole journal (13-22 s
    on a production-size library). A report of the whole library reads it whole, once. 0.8.12: an
    audit page is narrowed too (``shared``: going on from earlier pages while the journals do not
    change, ``prefetch``: a page's rows in a few queries), and neither reads the tag snapshots.
    """

    def __init__(self, session_factory: sessionmaker[Session], *, narrow: bool = False) -> None:
        self._session_factory = session_factory
        self._journal: WriteJournal | None = None
        self._reviewed: set[str] | None = None
        # 0.7.68: operation id -> the Review decision it executed.
        self._approvals: dict[str, Approval] = {}
        self._lock = threading.Lock()
        self._narrow = narrow
        # The narrowed journal's index (one snapshot per history), keys and writes read so far.
        self._index: JournalIndex | None = None
        self._loaded_keys: set[str] = set()
        self._loaded_operations: set[str] = set()
        self._reviewed_checked: set[str] = set()

    @classmethod
    def shared(cls, session_factory: sessionmaker[Session]) -> TagHistory:
        """0.8.12: a narrowed history that goes on from what earlier audits of this process read
        of the same database while its journals have not changed (``journal_generation``: every
        journaled event, appended or pruned, changes it; Review decisions cannot change, a
        trigger refuses it). The writes and decisions read for one file are all the ones its
        chain can reach, so a later audit gets the statuses a new history would give, and reads
        only the files it had not asked about."""

        bind = session_factory.kw.get("bind")
        database = str(getattr(bind, "url", id(session_factory)))
        with session_factory() as session:
            generation = journal_generation(session)
        with _SHARED_LOCK:
            state = _SHARED_HISTORIES.get(database)
            if (
                state is None
                or state.generation != generation
                or state.factory() is not session_factory
            ):
                index = journal_index(session_factory)
                state = _NarrowState(
                    generation=index.generation,
                    factory=weakref.ref(session_factory),
                    index=index,
                    journal=WriteJournal(roots=mapped_drive_roots()),
                )
                _SHARED_HISTORIES[database] = state
        history = cls(session_factory, narrow=True)
        history._journal = state.journal
        history._reviewed = state.reviewed
        history._approvals = state.approvals
        history._index = state.index
        history._loaded_keys = state.loaded_keys
        history._loaded_operations = state.loaded_operations
        history._reviewed_checked = state.reviewed_checked
        history._lock = state.lock
        return history

    def journal(self) -> WriteJournal:
        with self._lock:
            if self._journal is None:
                # 0.8.12: without the tag snapshots the statuses never read (the same chains).
                self._journal = load_write_journal(self._session_factory, before_states=False)
            return self._journal

    def _journal_for(self, rows: Sequence[CopyRow]) -> WriteJournal:
        """The narrowed journal, holding every write the rows' chains can reach."""

        with self._lock:
            if self._journal is None:
                self._journal = WriteJournal(roots=mapped_drive_roots())
                self._reviewed = set()
            if self._index is None:
                self._index = journal_index(self._session_factory)
            journal = self._journal
            added = extend_write_journal(
                self._session_factory,
                journal,
                self._index,
                (path_key(row.path, journal.roots) for row in rows),
                loaded_keys=self._loaded_keys,
                loaded_operations=self._loaded_operations,
                before_states=False,
            )
            self._read_reviewed(write.operation_id for write in added if write.kind == "metadata")
            return journal

    def _read_reviewed(self, operations: Iterable[str]) -> None:
        """The Review decisions of these writes (narrow; under the lock)."""

        wanted = sorted(set(operations) - self._reviewed_checked)
        if not wanted:
            return
        self._reviewed_checked.update(wanted)
        reviewed = self._reviewed if self._reviewed is not None else set()
        with self._session_factory() as session:
            for start in range(0, len(wanted), _BATCH):
                batch = wanted[start : start + _BATCH]
                for operation_id, provider, origin, candidate_id, release_id in session.execute(
                    text(_REVIEWED_WRITES_OF_OPERATIONS).bindparams(
                        bindparam("operations", expanding=True)
                    ),
                    {"operations": batch},
                ):
                    self._note_review(
                        reviewed, operation_id, provider, origin, candidate_id, release_id
                    )
        self._reviewed = reviewed

    def _note_review(
        self,
        reviewed: set[str],
        operation_id: object,
        provider: object,
        origin: object,
        candidate_id: object,
        release_id: object,
    ) -> None:
        if provider not in TRANSACTION_ONLY_PROVIDERS or provider == DUPLICATE_CARRY_PROVIDER:
            reviewed.add(str(operation_id))
            self._approvals[str(operation_id)] = Approval(
                provider=str(provider),
                origin=None if origin is None else str(origin),
                candidate_id=None if candidate_id is None else str(candidate_id),
                release_id=None if release_id is None else str(release_id),
            )

    def reviewed_operations(self) -> set[str]:
        """File Applies that executed a Review decision (or a duplicate carry of one); narrow:
        those among the writes read so far."""

        with self._lock:
            if self._narrow:
                if self._reviewed is None:
                    self._reviewed = set()
                return self._reviewed
            if self._reviewed is None:
                reviewed: set[str] = set()
                self._approvals = {}
                with self._session_factory() as session:
                    for operation_id, provider, origin, candidate_id, release_id in session.execute(
                        text(_REVIEWED_WRITES)
                    ):
                        self._note_review(
                            reviewed, operation_id, provider, origin, candidate_id, release_id
                        )
                self._reviewed = reviewed
            return self._reviewed

    def approval(self, operation_id: str | None) -> Approval | None:
        """The Review decision one reviewed write executed (0.7.68)."""

        if not operation_id:
            return None
        if self._narrow:
            with self._lock:
                if self._reviewed is None:
                    self._reviewed = set()
                self._read_reviewed([operation_id])
            return self._approvals.get(operation_id)
        self.reviewed_operations()
        return self._approvals.get(operation_id)

    def release_types(self, approval: Approval | None) -> tuple[str, ...]:
        """The MusicBrainz primary and secondary types of the release a reviewer approved, from
        the stored recording result of its identification run (0.7.68; nothing is fetched)."""

        if approval is None or not approval.candidate_id or not approval.release_id:
            return ()
        found: list[str] = []
        with self._session_factory() as session:
            candidate = session.execute(
                text(
                    "SELECT identification_run_id, provider_recording_id, provider "
                    "FROM identification_candidates WHERE id = :candidate"
                ),
                {"candidate": approval.candidate_id},
            ).first()
            if candidate is None or not candidate[0] or not candidate[1]:
                return ()
            if "musicbrainz" not in str(candidate[2]):
                return ()
            for secondary, primary in session.execute(
                text(
                    "SELECT json_extract(r.value, '$.secondary_types'), "  # nosec B608 # fixed column expression
                    "json_extract(r.value, '$.primary_type') "
                    f"FROM provider_results p, json_each({sql_text('p.payload')}, "
                    "'$.releases') r "
                    "WHERE p.provider = 'musicbrainz' AND p.result_kind = 'recording' "
                    "AND p.identification_run_id = :run AND p.external_id = :recording "
                    f"AND json_valid({sql_text('p.payload')}) "
                    "AND json_extract(r.value, '$.release_id') = :release"
                ),
                {"run": candidate[0], "recording": candidate[1], "release": approval.release_id},
            ):
                if isinstance(primary, str) and primary:
                    found.append(primary)
                try:
                    kinds = json.loads(secondary) if isinstance(secondary, str) else []
                except ValueError:
                    kinds = []
                found.extend(str(kind) for kind in kinds if isinstance(kind, str))
        return tuple(dict.fromkeys(found))

    def prefetch(self, rows: Iterable[CopyRow]) -> None:
        """0.8.12, narrow: read now, in a few queries, the writes :meth:`statuses` will need for
        these rows (each later call then reads nothing more for them; the chains are the same).
        The whole journal is read on its first use anyway."""

        if self._narrow:
            listed = list(rows)
            if listed:
                self._journal_for(listed)

    def statuses(self, rows: Sequence[CopyRow]) -> dict[int, TagInfo]:
        journal = self._journal_for(rows) if self._narrow else self.journal()
        reviewed = self.reviewed_operations()
        found: dict[int, TagInfo] = {}
        verify: list[CopyRow] = []
        for row in rows:
            chain = chain_of(journal, Path(row.path))
            if chain:
                latest = chain[0]
                current = (
                    latest.after_size == row.size_bytes
                    and latest.after_modified_time_ns == row.modified_time_ns
                )
                metadata = [write for write in chain if write.kind == "metadata"]
                if current and metadata and any(w.operation_id in reviewed for w in metadata):
                    review_write = next(w for w in metadata if w.operation_id in reviewed)
                    approval = self._approvals.get(review_write.operation_id)
                    found[row.record_id] = TagInfo(
                        status="written",
                        reason="written_by_review",
                        operation_id=metadata[0].operation_id,
                        occurred_at=metadata[0].occurred_at,
                        origin=None if approval is None else approval.origin,
                        approval_operation_id=review_write.operation_id,
                    )
                    continue
                if not current:
                    found[row.record_id] = TagInfo(status="none", reason="changed_since_write")
                    continue
            if row.review_state == "rejected":
                verify.append(row)
                continue
            found[row.record_id] = TagInfo(status="none", reason="not_reviewed")
        found.update(self._verified(verify))
        return found

    def _verified(self, rows: Sequence[CopyRow]) -> dict[int, TagInfo]:
        found: dict[int, TagInfo] = {}
        if not rows:
            return found
        latest: dict[int, tuple[int, str, str | None, str | None]] = {}
        with self._session_factory() as session:
            # 0.9.13: also what was said at the place it had before its folder moved.
            earlier = earlier_places(session, {row.record_id: row.path for row in rows})
            songs = {path: row.record_id for row in rows for path in earlier[row.record_id]}
            songs |= {row.path: row.record_id for row in rows}
            paths = sorted(songs)
            for start in range(0, len(paths), _BATCH):
                batch = paths[start : start + _BATCH]
                for path, sequence, decision_kind, reason, origin in session.execute(
                    select(
                        ReviewDecisionModel.path,
                        ReviewDecisionModel.sequence,
                        ReviewDecisionModel.decision,
                        ReviewDecisionModel.reason,
                        ReviewDecisionModel.origin,
                    ).where(
                        ReviewDecisionModel.path.in_(batch),
                        ReviewDecisionModel.provider.not_in(TRANSACTION_ONLY_PROVIDERS),
                    )
                ):
                    song = songs[str(path)]
                    previous = latest.get(song)
                    if previous is None or int(sequence) > previous[0]:
                        latest[song] = (
                            int(sequence),
                            str(decision_kind),
                            reason,
                            None if origin is None else str(origin),
                        )
        for row in rows:
            decision = latest.get(row.record_id)
            verified = (
                decision is not None
                and decision[1] == "kept_unresolved"
                and (decision[2] or "").startswith(VERIFIED_AS_IS_REASON)
            )
            found[row.record_id] = TagInfo(
                status="verified" if verified else "none",
                reason="verified_as_is" if verified else "not_reviewed",
                origin=decision[3] if verified and decision is not None else None,
            )
        return found

    def written_values(self, operation_id: str) -> dict[str, Any] | None:
        """The managed values one committed metadata write journaled (``None``: unreadable, or a
        write of a part of the tags, whose other values are the song's own)."""

        from beatneat.db.file_transaction_repository import FileTransactionEventStore

        try:
            events = FileTransactionEventStore(self._session_factory).load_transaction(operation_id)
        except ValueError:
            return None
        for event in reversed(events):
            if event.event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                continue
            document = event.payload.get("manifest_document")
            try:
                manifest = json.loads(str(document))
            except (TypeError, ValueError):
                return None
            managed = manifest.get("managed_values") if isinstance(manifest, dict) else None
            if not isinstance(managed, dict) or only_labels(managed):
                return None
            return dict(managed)
        return None


# The provider of a duplicate-copies metadata carry (``db/duplicate_copies_repository``).
DUPLICATE_CARRY_PROVIDER: Final = DUPLICATE_COPIES_PROVIDER


@dataclass(frozen=True, slots=True)
class Approval:
    """The Review decision a reviewed write executed (0.7.68): its provider, origin
    (``manual`` or ``full_auto``), the approved candidate and release."""

    provider: str
    origin: str | None
    candidate_id: str | None = None
    release_id: str | None = None

    @property
    def explicit(self) -> bool:
        """A reviewer's own approval (not Full Auto, not an earlier duplicate carry)."""

        return self.origin == "manual" and self.provider != DUPLICATE_CARRY_PROVIDER


# -- groups ------------------------------------------------------------------------------------


@dataclass(slots=True)
class Member:
    """One file of an audited group and what was found about it."""

    row: CopyRow
    signature: Signature = field(default_factory=Signature)
    # Whether it counts as lossless: a FLAC file made from an MP3 file does not (0.9.9).
    lossless: bool = False
    integrity: str = "not_checked"
    integrity_source: str = "stored"
    tags: TagInfo = field(default_factory=lambda: TagInfo(status="none", reason="not_reviewed"))
    ranked: rules.RankedCopy | None = None
    rendered_name: str | None = None
    folder_fit: rules.FolderFit | None = None
    # 0.7.66: the whole album this copy belongs to (None: a loose copy) and what the album rules
    # decided for it; ``album_judged`` is false when the rules did not run (setting off).
    album_judged: bool = False
    album_unit: albums.AlbumUnit | None = None
    album_decision: albums.CopyDecision | None = None
    because: str | None = None
    # The copy's per-track place before the album rules (``ranked`` then holds the decision).
    per_track: rules.RankedCopy | None = None
    # 0.7.88 part B (the detailed quality model): the copy's audio-quality profile, the model's
    # settings, and its fingerprint's mean bit error rate against the group's other copies.
    profile: aq.QualityProfile | None = None
    quality: aq.QualitySettings | None = None
    fingerprint_ber: float | None = None
    # 0.7.96 (ruling dc): the copy is a remaster and remasters count as better audio.
    remaster: bool = False
    # 0.8.12: the integrity check measured in memory for this copy (when, reused or not).
    integrity_check: IntegrityCheck | None = None
    # 0.9.9: the lossy file this lossless one was made from, and the one it may still be when
    # another program changed the file since (it is ranked as a real one then, and never replaces
    # another copy without a person's decision).
    origin: aq.LossyOrigin | None = None
    possible_origin: aq.LossyOrigin | None = None
    # 0.9.11: what the Sound workshop did to it, and the file's own format.
    sound: WorkshopSound | None = None
    stores_lossless: bool = False
    # 0.9.11: the song this is a person's own copy of, which the setting leaves alone. It takes no
    # part in the ranking and goes only when the person names it.
    own_copy_of: str | None = None

    @property
    def successor_path(self) -> str | None:
        """The kept copy a removed copy is removed in favour of (its playlist successor): the
        album rules' choice, else (0.7.85) the kept copy of its own format class."""

        if self.album_decision is not None:
            return self.album_decision.successor
        return None if self.ranked is None or self.ranked.kept else self.ranked.successor

    def verdict(self) -> tuple[str, str | None]:
        """0.8.63: the copy's integrity verdict as a write's damaged-source rule reads it: the one
        this audit measured in memory (an outdated or missing saved verdict is checked before the
        copy is kept), else the saved one (outdated when today's audit does not stand behind it)."""

        check = self.integrity_check
        if check is not None:
            return check.state, check.findings
        return self.row.integrity_state, self.row.integrity_findings

    def repair_codes(self) -> tuple[str, ...]:
        if self.integrity != "repairable":
            return ()
        return repair_codes(self.verdict()[1])

    def facts(self) -> rules.CopyFacts:
        return rules.CopyFacts(
            path=self.row.path,
            lossless=self.lossless,
            bitrate=self.row.bitrate,
            integrity=self.integrity,
            repair_codes=self.repair_codes(),
            tag_status=self.tags.status,
            sample_rate=self.row.sample_rate,
            channels=self.row.channels,
            size_bytes=self.row.size_bytes,
            rendered_name=self.rendered_name,
            folder_fit=self.folder_fit,
            quality=self.profile,
            duration=self.row.duration,
            fingerprint_ber=self.fingerprint_ber,
            remaster=self.remaster,
            origin=self.origin,
            sound=self.sound,
        )

    def quality_document(self) -> dict[str, Any] | None:
        """0.7.88 part B: the copy's audio-quality profile and what the model reads in it."""

        settings = self.quality
        if settings is None or not settings.detailed:
            if self.profile is None or self.profile.decoded is None:
                return None
            return {
                "profile": self.profile.document(),
                "analysed": True,
                "status": self.profile.status,
            }
        view = rules.quality_view(self.facts())
        transcode = aq.transcode_assessment(
            view.header, view.decoded, settings.transcode_sensitivity
        )
        profile = self.profile
        return {
            "summary": rules.quality_summary(self.facts(), settings),
            "status": "not_read" if profile is None else profile.status,
            "analysed": view.analysed,
            "codec": view.header.codec,
            "bitrate_mode": view.header.bitrate_mode,
            "encoder": view.header.encoder,
            "encoder_settings": view.header.encoder_settings,
            "encoder_tier": aq.encoder_tier(view.header) if profile is not None else None,
            "equivalent_kbps": aq.equivalent_kbps(view.header, settings, transcode),
            "transcode": None
            if transcode is None
            else {
                "suspected": transcode.suspected,
                "cutoff_hz": transcode.cutoff_hz,
                "expected_hz": transcode.expected_hz,
                "sharp": transcode.sharp,
                "implied_kbps": transcode.implied_kbps,
            },
            "drm": view.header.drm,
            "fingerprint_bit_error_rate": self.fingerprint_ber,
            "profile": None if profile is None else profile.document(),
        }

    def document(self, priority: Sequence[str]) -> dict[str, Any]:
        row = self.row
        ranked = self.ranked
        location = rules.location_rank(row.path, priority)[1]
        return {
            "path": row.path,
            "record_id": row.record_id,
            "size_bytes": row.size_bytes,
            "modified_time_ns": row.modified_time_ns,
            "format": row.suffix.lstrip("."),
            "lossless": self.lossless,
            "format_class": rules.format_class(self.lossless),
            # 0.9.9: the lossy file it was made from; such a copy counts as that file.
            "made_from": None if self.origin is None else self.origin.document(),
            # 0.9.11: what the Sound workshop did to it; ``original``: the song it is a copy of.
            "sound": None if self.sound is None else self.sound.document(),
            "own_copy_of": self.own_copy_of,
            "bitrate_kbps": None if not row.bitrate else round(row.bitrate / 1000),
            "duration_seconds": row.duration,
            "sample_rate": row.sample_rate,
            "channels": row.channels,
            "integrity": self.integrity,
            "repair_codes": list(self.repair_codes()),
            "integrity_source": self.integrity_source,
            # 0.8.12: how fresh the integrity verdict is.
            "integrity_checked": self.integrity_checked(),
            "location": location,
            "tag_status": self.tags.status,
            "tag_reason": self.tags.reason,
            "tag_operation_id": self.tags.operation_id,
            "standard_name": rules.name_standardness(row.name, self.rendered_name),
            "rendered_name": self.rendered_name,
            "folder_fit": None if self.folder_fit is None else self.folder_fit.code,
            "folder_fit_label": None if self.folder_fit is None else self.folder_fit.label,
            "title": row.title,
            "artist": row.artist,
            "album": row.album,
            # 0.8.10: the Duplicates comparison says whether a copy is on a compilation.
            "album_artist": row.album_artist,
            "fingerprint_digest": row.fingerprint_digest,
            "recording_id": row.recording_id,
            "file_sha256": self.signature.file_sha256,
            "audio_sha256": self.signature.payload_sha256,
            "rank": None if ranked is None else ranked.rank,
            "kept": bool(ranked and ranked.kept),
            "reasons": [] if ranked is None else list(ranked.reasons),
            "decided_by": None if ranked is None else ranked.decided_by,
            "deciding_stage": None if ranked is None else ranked.deciding_stage,
            # 0.7.88 part B: the audio-quality profile and the removed copy's quality reason.
            "quality": self.quality_document(),
            "quality_reason": None if ranked is None else ranked.quality_reason,
            # 0.9.10: the copy that was better at the deciding step, when it isn't the kept one.
            "decided_against": None if ranked is None else ranked.decided_against,
            # 0.8.36 part DQ: kept with a repairable finding, repaired with the removal.
            "repair_planned": bool(ranked is not None and ranked.repair_planned),
            "repair_reason": None if ranked is None or not ranked.kept else ranked.repair,
            **self._album_document(),
        }

    def integrity_checked(self) -> dict[str, Any]:
        """0.8.12: how fresh the integrity verdict is: ``how`` is ``checked_now`` (this call read
        the file), ``reused_unchanged`` (an earlier audit of this process read it; the file has
        the same size, modification time, file id and volume), ``stored_audit`` (the Library's
        integrity audit stored it; a scan that finds the file changed resets it) or
        ``not_checked``; ``at`` is when an earlier audit read the file or the Library's audit
        stored the verdict (ISO 8601; None for a file read now or never checked, so a document
        is the same whenever it is made)."""

        check = self.integrity_check
        if self.integrity_source == "checked_in_memory":
            if check is not None and check.reused:
                return {"how": "reused_unchanged", "at": check.checked_at}
            return {"how": "checked_now", "at": None}
        if self.integrity in UNKNOWN_INTEGRITY:
            return {"how": self.integrity, "at": None}
        return {"how": "stored_audit", "at": _utc_text(self.row.integrity_checked_at)}

    def _album_document(self) -> dict[str, Any]:
        unit = self.album_unit
        decision = self.album_decision
        kept = bool(self.ranked and self.ranked.kept)
        position = None if unit is None else unit.position(self.row.path)
        return {
            "album_role": None
            if not self.album_judged
            else "album_copy"
            if unit is not None
            else "loose_copy",
            "album_unit": None
            if unit is None
            else {
                **unit.document(),
                "position": None
                if position is None
                else {"disc": position[0], "track": position[1]},
            },
            "album_decision": None if decision is None else decision.code,
            "successor_path": None if kept else self.successor_path,
            "kept_because": self.because if kept else None,
            "removed_because": None if kept else self.because,
        }


@dataclass(slots=True)
class GroupItem:
    """One audited group: proven copies, files kept separate, or unproven look-alikes."""

    status: str
    members: list[Member]
    proof_kind: str | None = None
    proofs: list[dict[str, Any]] = field(default_factory=list)
    reasons: list[dict[str, Any]] = field(default_factory=list)
    not_removable: list[str] = field(default_factory=list)
    carry: dict[str, Any] | None = None
    kept_because: str | None = None
    notes: list[str] = field(default_factory=list)
    # 0.7.66: the whole-album rule that decided the group (per_track, whole_album,
    # album_vs_album; None: the rules did not run), its album cluster and what happens to each
    # whole album of the group.
    album_rule: str | None = None
    album_cluster_id: str | None = None
    album_units: list[dict[str, Any]] = field(default_factory=list)
    # 0.7.88 part B: the quality model that ranked the group (None: not ranked).
    quality_model: str | None = None
    # 0.8.10: who chose the kept copy: the ranking, or the user (``keep``).
    kept_by: str = KEPT_BY_RANKING

    @property
    def group_id(self) -> str:
        return rules.group_id(member.row.normalized_path for member in self.members)

    @property
    def kept(self) -> Member | None:
        """The best kept copy (a group keeps two when a whole album's copy and a better loose
        copy are both kept, or whole albums only partly overlap)."""

        return next(
            (member for member in self.members if member.ranked and member.ranked.kept), None
        )

    @property
    def kept_members(self) -> list[Member]:
        return [member for member in self.members if member.ranked and member.ranked.kept]

    @property
    def removed(self) -> list[Member]:
        return [member for member in self.members if member.ranked and not member.ranked.kept]

    def successor_of(self, member: Member) -> Member | None:
        """The kept copy ``member`` is removed in favour of."""

        wanted = member.successor_path
        if wanted is not None:
            key = albums.path_key(wanted)
            found = next(
                (other for other in self.members if albums.path_key(other.row.path) == key), None
            )
            if found is not None:
                return found
        return self.kept

    @property
    def album_unit_ids(self) -> tuple[str, ...]:
        return tuple(
            sorted({member.album_unit.unit_id for member in self.members if member.album_unit})
        )

    @property
    def removable(self) -> bool:
        return self.status == "copies" and not self.not_removable and bool(self.removed)

    @property
    def folder_relation(self) -> str:
        folders = {member.row.folder_key for member in self.members}
        return "same_folder" if len(folders) == 1 else "cross_folder"

    @property
    def album_relation(self) -> str:
        """``same_album`` when every copy is in one folder or every copy's album (bracketed
        labels left out) is the same; ``different_albums`` otherwise."""

        if len({member.row.folder_key for member in self.members}) == 1:
            return "same_album"
        kept = self.kept
        carried = (
            None
            if self.carry is None or self.carry.get("refused") or self.carry.get("held")
            else cast(Mapping[str, Any], self.carry.get("values") or {}).get("album")
        )

        def album_of(member: Member) -> str:
            # A kept copy that receives the removed copy's reviewed values is on their album.
            return rules.loose_title_key(
                carried if carried is not None and member is kept else member.row.album
            )

        if self.album_rule in {"whole_album", "album_vs_album"}:
            # 0.7.66: two copies are kept when a whole album's copy and a better loose copy are
            # both kept; each removed copy must be on the album of the copy it is removed for.
            for member in self.removed:
                successor = self.successor_of(member)
                if successor is None or successor.row.folder_key == member.row.folder_key:
                    continue
                if album_of(member) != album_of(successor) or not album_of(member):
                    return "different_albums"
            return "same_album"
        titles = {
            album_of(member)
            for member in self.members
            if member.own_copy_of is None or not (member.ranked and member.ranked.kept)
        }
        return "same_album" if len(titles) == 1 and "" not in titles else "different_albums"

    def pattern(self) -> str | None:
        """The current audit's reason for grouping this decision in the Duplicates rail."""

        if self.status == ALBUM_SCOPE_STATUS or (
            self.status == "copies" and "different_albums" in self.not_removable
        ):
            return "different_albums"
        if self.status != "copies":
            return None
        if self.album_rule in {"whole_album", "album_vs_album"}:
            return "whole_albums"
        if self.proof_kind == "identical_file":
            digests = {member.signature.file_sha256 for member in self.members}
            if len(digests) == 1 and None not in digests:
                return "identical_files"
        removed = [entry for member in self.removed if (entry := member.ranked) is not None]
        if not removed and any(member.own_copy_of is not None for member in self.members):
            return "own_copies"
        if not removed and len({member.lossless for member in self.kept_members}) > 1:
            return "format_classes"
        closest = min(removed, key=lambda entry: entry.rank, default=None)
        return pattern_from_stage(None if closest is None else closest.deciding_stage)

    def ranking_document(self, settings: AuditSettings) -> dict[str, Any]:
        entries = [
            entry
            for member in self.members
            if member.own_copy_of is None
            and (entry := member.per_track or member.ranked) is not None
        ]
        rounds = rules.ranking_evidence(
            entries,
            order=settings.quality_order,
            priority=settings.location_priority,
            prefer_fitting_folders=settings.prefer_fitting_folders,
            quality=settings.quality,
        )
        policy = []
        if settings.keep_whole_albums:
            message = "Whole albums stay together."
            if self.album_rule in {"whole_album", "album_vs_album"}:
                message += " This rule decided which copies stay in this group."
            policy.append(message)
        if settings.keep_per_format_class:
            policy.append("Keep the best lossless copy and the best lossy copy.")
        if any(member.own_copy_of is not None for member in self.members):
            policy.append("Copies made in the Sound workshop are left alone.")
        return {"rules": policy, "rounds": [asdict(round_data) for round_data in rounds]}

    def albums(self) -> list[dict[str, Any]]:
        """0.8.0: the albums the group's copies are on (bracketed labels left
        out when comparing), each with its album artist, folders and copies."""

        found: dict[str, dict[str, Any]] = {}
        for member in self.members:
            row = member.row
            key = rules.loose_title_key(row.album) or ""
            entry = found.setdefault(
                key,
                {
                    "album": row.album,
                    "album_artist": row.album_artist,
                    "folders": [],
                    "paths": [],
                    "kept": [],
                },
            )
            folder = str(PureWindowsPath(row.path).parent)
            if folder not in entry["folders"]:
                entry["folders"].append(folder)
            entry["paths"].append(row.path)
            if member.ranked is None or member.ranked.kept:
                entry["kept"].append(row.path)
        return list(found.values())

    def document(self, priority: Sequence[str]) -> dict[str, Any]:
        kept = self.kept
        removed = self.removed
        return {
            "group_id": self.group_id,
            "status": self.status,
            "pattern": self.pattern(),
            "status_message": STATUS_MESSAGES[self.status],
            "proof_kind": self.proof_kind,
            "proof_label": None if self.proof_kind is None else rules.PROOF_LABELS[self.proof_kind],
            "proofs": self.proofs,
            "folder_relation": self.folder_relation,
            "album_relation": self.album_relation,
            "member_count": len(self.members),
            "members": [member.document(priority) for member in self.members],
            "kept_path": None if kept is None else kept.row.path,
            "kept_paths": [member.row.path for member in self.kept_members],
            "kept_because": self.kept_because,
            "kept_by": self.kept_by,
            "album_rule": self.album_rule,
            "album_cluster_id": self.album_cluster_id,
            "album_units": self.album_units,
            # 0.8.0: the album scope keeps every copy; what the scope keeps
            # from removal is listed apart, with the albums.
            **(
                {
                    "remove_paths": [],
                    "bytes_freed": 0,
                    "album_scope_paths": [member.row.path for member in removed],
                    "albums": self.albums(),
                }
                if self.status == ALBUM_SCOPE_STATUS
                else {
                    "remove_paths": [member.row.path for member in removed],
                    "bytes_freed": sum(member.row.size_bytes for member in removed),
                }
            ),
            "carry": self.carry,
            "removable": self.removable,
            "not_removable": list(self.not_removable),
            "reasons": self.reasons,
            "notes": self.notes,
            "quality_model": self.quality_model,
        }


def keep_choice_sentence(item: GroupItem, chosen: Member) -> str:
    """Why a group keeps the copy the user chose: "You chose this copy." and, when the other
    format class keeps its own copy, "You chose this copy; Love Shack.mp3 is kept as the best MP3
    copy." (the format's name when every copy of that class shares it, else the class)."""

    others = [member for member in item.kept_members if member is not chosen]
    if not others:
        return KEEP_CHOICE_SENTENCE
    parts = []
    for member in others:
        klass = rules.format_class(member.lossless)
        suffixes = {
            PureWindowsPath(copy.row.path).suffix.lower().lstrip(".")
            for copy in item.members
            if rules.format_class(copy.lossless) == klass
        }
        words = (
            next(iter(suffixes)).upper()
            if len(suffixes) == 1 and next(iter(suffixes))
            else rules.FORMAT_CLASS_LABELS[klass]
        )
        parts.append(f"{PureWindowsPath(member.row.path).name} is kept as the best {words} copy")
    return f"{KEEP_CHOICE_SENTENCE[:-1]}; {'; '.join(parts)}."


def apply_album_scope(item: GroupItem, *, enabled: bool) -> GroupItem:
    """0.8.0: a copies group the album scope keeps (``different_albums`` under
    ``same_album``) becomes ``kept_by_album_scope`` in the audit (``enabled``:
    ``duplicates_audit_album_scope`` = ``kept_by_album_scope``). Removal plans never call it."""

    if enabled and item.status == "copies" and "different_albums" in item.not_removable:
        item.status = ALBUM_SCOPE_STATUS
    return item


@dataclass(frozen=True, slots=True)
class _Edge:
    left: int
    right: int
    kind: str
    # 0.7.85: a matching fingerprint's share of differing bits.
    bit_error_rate: float | None = None


@dataclass(frozen=True, slots=True)
class PrintAgreement:
    """0.8.36 part DQ: whether two fingerprints prove one recording.

    ``verdict``: ``same`` (a match within ``MATCH_BIT_ERROR_RATE``, or the segmented comparison's
    median within ``SEGMENT_MATCH_BIT_ERROR_RATE``), ``other_mix`` (the windowed comparison's
    "same take, another mix", another recording under ``duplicate_copies_other_mix`` =
    ``different_recording``), ``different`` (the bits differ like another recording's) or
    ``unproven`` (neither)."""

    verdict: str
    bit_error_rate: float | None
    segmented_bit_error_rate: float | None = None
    window: str | None = None

    @property
    def agrees(self) -> bool:
        return self.verdict == "same"

    def document(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "bit_error_rate": self.bit_error_rate,
            "segmented_bit_error_rate": self.segmented_bit_error_rate,
            "window_comparison": self.window,
        }


def print_agreement(
    first: Sequence[int],
    second: Sequence[int],
    *,
    other_mix: str = "different_recording",
    whole: FingerprintComparison | None = None,
) -> PrintAgreement:
    """0.8.36 part DQ: compare two decompressed fingerprints (their sub-fingerprints) as a
    duplicate's proof needs (see :class:`PrintAgreement`); ``whole``: the global comparison when
    the caller made it already."""

    found = whole if whole is not None else fingerprint_bit_error_rate(first, second)
    rate = None if found is None else found.bit_error_rate
    if found is not None and found.matches():
        return PrintAgreement("same", rate)
    segmented = segmented_bit_error_rate(first, second)
    window = window_compare(first, second)
    kind = None if window is None else window.kind
    if kind == "same_take_other_mix" and other_mix == "different_recording":
        return PrintAgreement("other_mix", rate, segmented, kind)
    if segmented is not None and segmented <= SEGMENT_MATCH_BIT_ERROR_RATE:
        return PrintAgreement("same", rate, segmented, kind)
    differs = (
        found is not None
        and found.overlap_items >= MIN_OVERLAP_ITEMS
        and found.bit_error_rate >= DIFFERENT_RECORDING_BIT_ERROR_RATE
    )
    if differs or kind in {"other_recording", "edit_or_overlay"}:
        return PrintAgreement("different", rate, segmented, kind)
    return PrintAgreement("unproven", rate, segmented, kind)


def unproven_replacement(
    kept: Member, removed: Member, settings: AuditSettings, *, deciding_stage: str | None = None
) -> str | None:
    """0.9.9: why ``removed`` does not go for ``kept`` without a person's decision (a reason
    code), or None (:func:`domain.duplicate_copies.unproven_replacement`)."""

    return rules.unproven_replacement(
        kept.facts(),
        removed.facts(),
        order=settings.quality_order,
        priority=settings.location_priority,
        prefer_fitting_folders=settings.prefer_fitting_folders,
        quality=settings.quality,
        possible_origin=kept.possible_origin,
        deciding_stage=None if deciding_stage == "album" else deciding_stage,
    )


class DuplicateCopiesAuditor:
    """Prove and rank one cluster of look-alike files at a time (read-only)."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: AuditSettings,
        *,
        reader: FileReader | None = None,
        history: TagHistory | None = None,
        budget: HashBudget | None = None,
        folders: FolderIndex | None = None,
        profiles: QualityProfiles | None = None,
        exclusions: Sequence[ExcludedPair] = (),
        videos: VideoTrackIndex | None = None,
        origins: AudioOrigins | None = None,
        remove_own: Collection[str] = (),
    ) -> None:
        self._session_factory = session_factory
        self.settings = settings
        # 0.9.11: the person's own copies they chose to remove (``albums.path_key``).
        self.remove_own = frozenset(remove_own)
        # 0.9.9: the lossless files made from a lossy one (BeatNeat's own journals).
        self.origins = origins or AudioOrigins(session_factory)
        # 0.8.61: the files with a video track every cluster leaves out (the comparison's shared
        # index; else one that reads each file it decides and remembers nothing, as a removal
        # plan needs).
        self.videos = videos or VideoTrackIndex(
            session_factory, policy=settings.video_tracks, remember=False
        )
        # 0.7.88 part B: the audio-quality profiles of the detailed model (None: basic).
        self.profiles = (
            profiles
            if profiles is not None or not settings.quality.detailed
            else QualityProfiles(session_factory, settings.analysis)
        )
        # Both models need saved playback evidence. Basic never starts a decode.
        self._measured_profiles = (
            QualityProfiles(session_factory, replace(settings.analysis, on_preview="off"))
            if self.profiles is None
            else None
        )
        self.reader = reader or FileReader(
            session_factory, fingerprint_executable=settings.fingerprint_executable
        )
        self.history = history or TagHistory(session_factory)
        self.budget = budget or HashBudget(settings.max_hashed_bytes)
        self.folders = folders or FolderIndex(session_factory)
        self._exclusions: dict[int | str, list[ExcludedPair]] = defaultdict(list)
        for pair in exclusions:
            self._exclusions[pair.first.lookup_key].append(pair)
        self.integrity_checks = 0
        # 0.8.12: the process's remembered verdicts (``library.duplicates.audit`` only; a removal
        # plan leaves it None and checks every file it relies on) and how many were reused.
        self.integrity_memory: IntegrityMemory | None = None
        self.integrity_reused = 0
        self._lock = threading.Lock()
        # Lossless codec answers and in-memory integrity verdicts per file (the album rules rank
        # whole albums with the facts of every track, not only the grouped ones).
        self._lossless: dict[str, bool] = {}
        self._measured: dict[str, str] = {}
        self._checks: dict[str, IntegrityCheck] = {}
        # 0.8.12: each file's folder fit and rendered name, worked out once per audit.
        self._fits: dict[tuple[int, str], rules.FolderFit | None] = {}
        self._names: dict[tuple[int, str], str | None] = {}
        # 0.7.85: decompressed fingerprints per file (None: unavailable), and how many fpcalc
        # measured in this audit. Release prints after the cluster. 0.8.12: kept
        # packed (about 4 KB a print instead of about 40 KB of integers), and the stored ones
        # of a cluster's look-alikes are read in one query before its pairs are compared.
        self._acoustics: dict[str, AcousticPrint | None] = {}
        self._stored: dict[int, str | None] = {}
        # 0.8.12: decompressions and comparisons already computed in this process (for
        # this database: another one's are forgotten first).
        self.acoustic_memory: AcousticMemory | None = ACOUSTIC_MEMORY
        if self.acoustic_memory is not None:
            self.acoustic_memory.bind(session_factory)
        self._batch_stored = (
            getattr(type(self.reader), "stored_fingerprint", None) is FileReader.stored_fingerprint
        )
        self.fingerprints_measured = 0
        self.fingerprints_compared = 0
        # 0.8.36 part DQ: files whose shared recording id no fingerprint confirmed (listed
        # unproven with recording_unconfirmed).
        self._unconfirmed: set[str] = set()
        # The code of a group the album rules cannot decide with what was audited: a removal
        # preview names too few files, an audit page did not reach every copy.
        self.incomplete_code = "album_split_selection"
        # 0.8.61: the files this audit measured that later groups and the album rules reuse
        # (an integrity verdict, a codec answer), in the order measured, for a paused
        # comparison's checkpoint; None: not recorded.
        self.measurements: list[tuple[str, str]] | None = None

    # -- one cluster ---------------------------------------------------------------------------

    def audit_cluster_safely(self, cluster: Sequence[CopyRow]) -> list[GroupItem]:
        """``audit_cluster``; an unexpected error is this cluster's ``unproven`` item, never the
        end of a library-wide audit."""

        try:
            return self.audit_cluster(cluster)
        except Exception as exc:  # one cluster's surprise must not end the report
            return [
                GroupItem(
                    status="unproven",
                    members=[Member(row) for row in cluster[:MAX_CLUSTER_MEMBERS]],
                    reasons=[
                        _reason(
                            "audit_failed",
                            detail={"error": f"{type(exc).__name__}: {exc}"[:500]},
                        )
                    ],
                )
            ]

    def audit_cluster(self, cluster: Sequence[CopyRow]) -> list[GroupItem]:
        """Keep each print for all of its comparisons, then release only this cluster."""
        try:
            return self._audit_cluster(cluster)
        finally:
            for row in cluster:
                key = albums.path_key(row.path)
                with self._lock:
                    self._acoustics.pop(key, None)
                    self._stored.pop(row.record_id, None)

    def _audit_cluster(self, cluster: Sequence[CopyRow]) -> list[GroupItem]:
        # 0.8.61: a file with a video track is never a member of a group (Files with a video
        # track in Duplicates = Leave out): never ranked, kept, removed or swapped. 0.8.62: nor,
        # under Include, a Matroska or WebM one (a read-only row).
        if self.videos.leaves_any_out:
            cluster = self.videos.leave_out(cluster)
            if len(cluster) < 2:
                return []
        if len(cluster) > MAX_CLUSTER_MEMBERS:
            members = [Member(row) for row in cluster[:MAX_CLUSTER_MEMBERS]]
            return [
                GroupItem(
                    status="unproven",
                    members=members,
                    reasons=[_reason("too_many_candidates", detail={"files": len(cluster)})],
                )
            ]
        members = [Member(row) for row in cluster]
        excluded = self._excluded_pairs(members)
        self._sign(members)
        self._prefetch_stored(members)
        edges, separate, unproven_pairs = self._edges(members, excluded)
        groups, inconsistent = self._components(members, edges, excluded)
        grouped = {index for indexes, _kind in groups for index in indexes}
        tags = self.history.statuses(
            [members[index].row for index in sorted(grouped)] if grouped else []
        )
        profiles = self.profiles or self._measured_profiles
        if profiles is not None and grouped:
            profiles.prefetch(
                (
                    members[index].row.path,
                    members[index].row.size_bytes,
                    members[index].row.modified_time_ns,
                )
                for index in sorted(grouped)
            )
        for index in grouped:
            member = members[index]
            member.tags = tags.get(member.row.record_id, member.tags)
        items: list[GroupItem] = []
        # A copies group is one recording: the files kept separate from it are named once,
        # against its kept copy, and its other files are not listed again.
        representative: dict[int, int] = {}
        for indexes, kind in groups:
            item = GroupItem(
                status="copies",
                members=[members[index] for index in indexes],
                proof_kind=kind,
                proofs=[
                    {
                        "paths": [members[edge.left].row.path, members[edge.right].row.path],
                        "kind": edge.kind,
                        **(
                            {"bit_error_rate": edge.bit_error_rate}
                            if edge.bit_error_rate is not None
                            else {}
                        ),
                    }
                    for edge in edges
                    if edge.left in indexes and edge.right in indexes
                ],
            )
            self._rank(item)
            items.append(item)
            kept = item.kept
            keeper = next((index for index in indexes if members[index] is kept), min(indexes))
            for index in indexes:
                representative[index] = keeper
        for _indexes, problems in inconsistent:
            separate.extend(problems)
        pairs: dict[tuple[int, int], dict[str, Any]] = {}
        for problem in separate:
            left, right = (representative.get(index, index) for index in problem["indexes"])
            if left == right:
                continue
            key = (min(left, right), max(left, right))
            pairs.setdefault(
                key,
                {
                    **{name: value for name, value in problem.items() if name != "indexes"},
                    "paths": [members[key[0]].row.path, members[key[1]].row.path],
                },
            )
        involved = sorted({index for key in pairs for index in key})
        if len(involved) >= 2:
            items.append(
                GroupItem(
                    status="keep_separate",
                    members=[
                        Member(members[index].row, signature=members[index].signature)
                        for index in involved
                    ],
                    reasons=list(pairs.values()),
                )
            )
        # Look-alikes nothing proves or separates: named against a group's kept copy.
        unproven: set[tuple[int, int]] = set()
        for pair in unproven_pairs:
            left, right = (representative.get(index, index) for index in pair)
            if left != right:
                unproven.add((min(left, right), max(left, right)))
        loose = sorted({index for pair in unproven for index in pair})
        if len(loose) >= 2:
            items.append(
                GroupItem(
                    status="unproven",
                    members=[
                        Member(members[index].row, signature=members[index].signature)
                        for index in loose
                    ],
                    reasons=self._unproven_hints([members[index] for index in loose]),
                )
            )
        return items

    # -- proof ---------------------------------------------------------------------------------

    def has_saved_pair(self, rows: Sequence[CopyRow]) -> bool:
        """Manual fingerprint decisions must respect the same live exclusions as rankings."""
        return bool(self._exclusions and self._excluded_pairs([Member(row) for row in rows]))

    def _excluded_pairs(self, members: Sequence[Member]) -> dict[tuple[int, int], int]:
        """Index live exclusions by ordered endpoints, with the saved keep bits in that order."""
        if not self._exclusions:
            return {}
        indexes: dict[int | str, int] = {}
        for index, member in enumerate(members):
            indexes[member.row.normalized_path] = index
            indexes[member.row.record_id] = index
        content: dict[tuple[int, bool], ExcludedCopy | None] = {}

        def matches(index: int, saved: ExcludedCopy) -> bool:
            audio_only = saved.record_id is not None
            key = (index, audio_only)
            if key not in content:
                # A missing measurement must not allow a remembered pair to be removed.
                try:
                    found = exclusion_evidence(
                        members[index].row, self.budget, audio_only=audio_only
                    )
                except (OSError, ValueError, MetadataMutationError):
                    found = None
                content[key] = found
            found = content[key]
            return found is None or found.authority == saved.authority

        excluded: dict[tuple[int, int], int] = {}
        for key, first in indexes.items():
            for pair in self._exclusions.get(key, ()):
                second = indexes.get(pair.second.lookup_key)
                if second is None or second == first or not matches(first, pair.first):
                    continue
                if matches(second, pair.second):
                    key_pair = (min(first, second), max(first, second))
                    mask = pair.kept_mask
                    if first > second:
                        mask = (mask & 1) << 1 | (mask & 2) >> 1
                    excluded[key_pair] = excluded.get(key_pair, 0) | mask
        return excluded

    def _sign(self, members: Sequence[Member]) -> None:
        """Read what is needed to compare audio: only files that can be identical audio."""

        buckets: dict[tuple[object, ...], list[Member]] = defaultdict(list)
        for member in members:
            row = member.row
            if row.family is None or row.duration is None:
                continue
            kbps = None if not row.bitrate else round(row.bitrate / 1000)
            buckets[(row.family, kbps, row.sample_rate, row.channels)].append(member)
        for bucket in buckets.values():
            if len(bucket) < 2:
                continue
            bucket.sort(key=lambda member: cast(float, member.row.duration))
            chains: list[list[Member]] = [[bucket[0]]]
            for member in bucket[1:]:
                previous = cast(float, chains[-1][-1].row.duration)
                if cast(float, member.row.duration) - previous <= IDENTICAL_DURATION_SLACK:
                    chains[-1].append(member)
                else:
                    chains.append([member])
            for chain in chains:
                if len(chain) >= 2:
                    self._sign_chain(chain)

    def _sign_chain(self, chain: list[Member]) -> None:
        if chain[0].row.family == "mpeg":
            spans: dict[int, tuple[int, int]] = {}
            for member in chain:
                try:
                    spans[id(member)] = self.reader.mpeg_span(member.row.path)
                except Exception as exc:
                    member.signature.error = type(exc).__name__
            by_length: dict[int, list[Member]] = defaultdict(list)
            for member in chain:
                span = spans.get(id(member))
                if span is not None:
                    member.signature.payload_length = span[1] - span[0]
                    by_length[span[1] - span[0]].append(member)
            for same in by_length.values():
                if len(same) < 2:
                    continue
                for member in same:
                    self._hash(member, spans[id(member)])
            return
        by_size: dict[int, list[Member]] = defaultdict(list)
        for member in chain:
            by_size[member.row.size_bytes].append(member)
        for member in chain:
            if len(by_size[member.row.size_bytes]) >= 2:
                self._hash(member, None)
        hashed = defaultdict(list)
        for member in chain:
            if member.signature.file_sha256:
                hashed[member.signature.file_sha256].append(member)
        for member in chain:
            identical = (
                member.signature.file_sha256 and len(hashed[member.signature.file_sha256]) > 1
            )
            if identical or member.signature.error or member.signature.over_budget:
                continue
            if not self.budget.take(member.row.size_bytes, member.row.path):
                member.signature.over_budget = True
                continue
            try:
                member.signature.payload_sha256 = self.reader.payload_digest(member.row.path)
            except Exception as exc:
                member.signature.error = type(exc).__name__

    def _hash(self, member: Member, span: tuple[int, int] | None) -> None:
        if member.signature.file_sha256 or member.signature.error:
            return
        if not self.budget.take(member.row.size_bytes, member.row.path):
            member.signature.over_budget = True
            return
        try:
            whole, part = self.reader.hash_file(member.row.path, span)
        except OSError as exc:
            member.signature.error = type(exc).__name__
            return
        member.signature.file_sha256 = whole
        member.signature.payload_sha256 = part

    def _versions(self, row: CopyRow) -> frozenset[str]:
        """The version a copy names; 0.7.96 (ruling dc, ``prefer_remasters``): a remaster label
        alone names no other version (the remaster is compared by its quality)."""

        return _version_words(row, self.settings)

    def _edges(
        self, members: Sequence[Member], excluded: Mapping[tuple[int, int], int]
    ) -> tuple[list[_Edge], list[dict[str, Any]], list[tuple[int, int]]]:
        """Proof edges, pairs kept separate (with the reason) and look-alike pairs nothing
        proves or separates (unproven)."""

        tolerance = self.settings.tolerance
        window = tolerance + CANDIDATE_SLACK_SECONDS
        edges: list[_Edge] = []
        separate: list[dict[str, Any]] = []
        unproven: list[tuple[int, int]] = []
        versions = [self._versions(member.row) for member in members]

        def keep_apart(left: int, right: int, code: str, detail: Mapping[str, Any]) -> None:
            separate.append(
                {
                    **_reason(code, detail=detail),
                    "paths": [members[left].row.path, members[right].row.path],
                    "indexes": (left, right),
                }
            )

        for left in range(len(members)):
            a = members[left]
            for right in range(left + 1, len(members)):
                if (left, right) in excluded:
                    keep_apart(left, right, "reviewer_kept_apart", {})
                    continue
                b = members[right]
                identical = _identical(a, b)
                same_fingerprint = bool(
                    a.row.fingerprint_digest
                    and a.row.fingerprint_digest == b.row.fingerprint_digest
                )
                same_recording = bool(
                    a.row.recording_id and a.row.recording_id == b.row.recording_id
                )
                look_alike = _look_alike(a.row, b.row, window)
                positions = _album_positions(a.row, b.row)
                # 0.7.98 part B, ruling dh: numbered titles of one album or show
                # are distinct performances; only identical audio makes them copies.
                numbered = (
                    _numbered_apart(a.row, b.row)
                    if self.settings.numbered_titles == "distinct_performances"
                    else None
                )
                if numbered is not None and identical is None:
                    keep_apart(left, right, "numbered_title", numbered)
                    continue
                problem: tuple[str, dict[str, Any]] | None = None
                agree = _agreement(a.row, b.row, versions[left], versions[right], tolerance)
                # Two positions of one album are never copies by their audio or fingerprint,
                # however identical (the silent tracks of "Kerosene Hat" or "Broken"); only the
                # same reviewed recording, with title, artist and duration agreeing, groups them.
                if identical is not None and positions is None:
                    edges.append(_Edge(left, right, identical))
                    continue
                if same_fingerprint and agree is None and positions is None:
                    edges.append(_Edge(left, right, "same_fingerprint"))
                    continue
                if same_recording:
                    names = _names_agree(a.row, b.row)
                    if agree is None and names is None:
                        # 0.8.36 part DQ: the recording id is confirmed by the fingerprints.
                        confirmed = self._confirm_recording(a, b)
                        if confirmed.agrees:
                            edges.append(
                                _Edge(
                                    left,
                                    right,
                                    "same_recording",
                                    bit_error_rate=confirmed.bit_error_rate,
                                )
                            )
                            continue
                        if confirmed.verdict in {"different", "other_mix"}:
                            keep_apart(
                                left,
                                right,
                                "other_mix"
                                if confirmed.verdict == "other_mix"
                                else "fingerprint_differs",
                                {
                                    key: value
                                    for key, value in confirmed.document().items()
                                    if value is not None and key != "verdict"
                                },
                            )
                            continue
                        with self._lock:
                            self._unconfirmed.update(
                                albums.path_key(member.row.path) for member in (a, b)
                            )
                        unproven.append((left, right))
                        continue
                    problem = agree or names
                if positions is not None and (identical is not None or same_fingerprint):
                    keep_apart(left, right, "different_album_tracks", positions)
                    continue
                if positions is not None:
                    if problem is not None:
                        keep_apart(left, right, problem[0], problem[1])
                    continue
                if same_fingerprint and problem is None:
                    problem = agree
                if problem is None and look_alike:
                    if versions[left] != versions[right]:
                        problem = _version_problem(versions[left], versions[right])
                    elif not rules.durations_agree(a.row.duration, b.row.duration, tolerance):
                        problem = _duration_problem(a.row, b.row)
                    elif _channels_differ(a.row, b.row):
                        problem = "mono_stereo", {"channels": [a.row.channels, b.row.channels]}
                if problem is not None:
                    keep_apart(left, right, problem[0], problem[1])
                elif look_alike or a.row.folder_key == b.row.folder_key:
                    # 0.7.85: two rips of one recording share no fingerprint digest; their
                    # fingerprints match bit by bit (duplicate_copies_acoustic_match).
                    acoustic = (
                        self._acoustic_comparison(a, b)
                        if agree is None and look_alike and versions[left] == versions[right]
                        else None
                    )
                    if acoustic is not None and acoustic.matches():
                        edges.append(
                            _Edge(
                                left,
                                right,
                                "matching_fingerprint",
                                bit_error_rate=acoustic.bit_error_rate,
                            )
                        )
                    elif (
                        acoustic is not None
                        and acoustic.overlap_items >= MIN_OVERLAP_ITEMS
                        and acoustic.bit_error_rate >= DIFFERENT_RECORDING_BIT_ERROR_RATE
                    ):
                        keep_apart(
                            left,
                            right,
                            "fingerprint_differs",
                            {"bit_error_rate": acoustic.bit_error_rate},
                        )
                    else:
                        unproven.append((left, right))
        return edges, separate, unproven

    def _prefetch_stored(self, members: Sequence[Member]) -> None:
        """0.8.12: read in one query the stored fingerprints :meth:`_acoustic` may ask for in
        this cluster: those of the fingerprinted files that look alike to another file (a
        fingerprint comparison needs a look-alike pair); the others are never read."""

        if (
            not self._batch_stored
            or self.settings.acoustic_match == "off"
            or len(members) < 2
            or not any(member.row.fingerprint_digest for member in members)
        ):
            return
        window = self.settings.tolerance + CANDIDATE_SLACK_SECONDS
        keys = [
            (rules.artist_key(member.row.artist), rules.loose_title_key(member.row.title))
            for member in members
        ]
        wanted: list[int] = []
        with self._lock:
            known = {
                index
                for index, member in enumerate(members)
                if member.row.record_id in self._stored
                or albums.path_key(member.row.path) in self._acoustics
            }
        for index, member in enumerate(members):
            row = member.row
            artist, title = keys[index]
            if (
                index in known
                or not row.fingerprint_digest
                or row.duration is None
                or not (artist and title)
            ):
                continue
            if any(
                other != index
                and keys[other] == (artist, title)
                and members[other].row.duration is not None
                and abs(cast(float, members[other].row.duration) - row.duration) <= window
                for other in range(len(members))
            ):
                wanted.append(row.record_id)
        if not wanted:
            return
        found = self.reader.stored_fingerprints(wanted)
        with self._lock:
            self._stored.update(found)

    def _stored_payload(self, row: CopyRow) -> str | None:
        """A file's stored fingerprint: the one read with its cluster, else read now."""

        with self._lock:
            if row.record_id in self._stored:
                return self._stored.pop(row.record_id)
        return self.reader.stored_fingerprint(row.record_id)

    def _acoustic(self, member: Member) -> AcousticPrint | None:
        """0.7.85: a member's decompressed fingerprint: the stored one, else (``measure``) one
        fpcalc measures now, in memory; None when neither is available (or it does not
        decompress). 0.8.12: a text this process decompressed before is not decompressed again
        until a comparison it has not made needs it."""

        key = albums.path_key(member.row.path)
        with self._lock:
            if key in self._acoustics:
                return self._acoustics[key]
        payload = self._stored_payload(member.row) if member.row.fingerprint_digest else None
        if payload is None and self.settings.acoustic_match == "measure":
            with self._lock:
                self.fingerprints_measured += 1
            payload = self.reader.measured_fingerprint(member.row.path)
        found = None if payload is None else self._print(payload)
        with self._lock:
            self._acoustics[key] = found
        return found

    def _print(self, payload: str) -> AcousticPrint | None:
        digest = hashlib.sha256(payload.encode("utf-8", "surrogatepass")).digest()
        memory = self.acoustic_memory
        if memory is not None:
            known, algorithm = memory.algorithm(digest)
            if known:
                if algorithm is None:
                    return None
                return AcousticPrint(digest, algorithm, payload)
        packed = decompress_packed(payload)
        if memory is not None:
            memory.remember_algorithm(digest, None if packed is None else packed.algorithm)
        return None if packed is None else AcousticPrint(digest, packed.algorithm, payload, packed)

    def acoustic_document(self) -> dict[str, Any]:
        """0.7.85: the audit's fingerprint comparisons (``duplicate_copies_acoustic_match``)."""

        with self._lock:
            return {
                "mode": self.settings.acoustic_match,
                "fingerprints_measured": self.fingerprints_measured,
                "fingerprints_compared": self.fingerprints_compared,
                "measure_limit": None,
                "limit_reached": False,
                "files_not_measured": 0,
            }

    def _confirm_recording(self, a: Member, b: Member) -> PrintAgreement:
        """0.8.36 part DQ: whether two copies of one reviewed recording id also have agreeing
        fingerprints (``duplicate_copies_recording_proof``; ``recording_id``: the id alone
        proves them, as before)."""

        if self.settings.recording_proof == "recording_id":
            return PrintAgreement("same", None)
        whole = self._acoustic_comparison(a, b)
        if whole is None:
            return PrintAgreement("unproven", None)
        first, second = self._acoustic(a), self._acoustic(b)
        if first is None or second is None:  # pragma: no cover - compared just now
            return PrintAgreement("unproven", whole.bit_error_rate)
        return print_agreement(
            _unpacked(first).unpacked().items,
            _unpacked(second).unpacked().items,
            other_mix=self.settings.other_mix,
            whole=whole,
        )

    def _acoustic_comparison(self, a: Member, b: Member) -> FingerprintComparison | None:
        if self.settings.acoustic_match == "off":
            return None
        first = self._acoustic(a)
        second = self._acoustic(b) if first is not None else None
        if first is None or second is None or first.algorithm != second.algorithm:
            return None
        with self._lock:
            self.fingerprints_compared += 1
        memory = self.acoustic_memory
        key = (first.digest, second.digest)
        if memory is not None:
            known, remembered = memory.comparison(key)
            if known:
                return remembered
        found = packed_bit_error_rate(_unpacked(first), _unpacked(second))
        if memory is not None:
            memory.remember_comparison(key, found)
        return found

    @staticmethod
    def _remaining_proofs(
        members: Sequence[Member], edges: Sequence[_Edge], excluded: Mapping[tuple[int, int], int]
    ) -> list[_Edge]:
        """Set the protected endpoints aside before any union, including identical audio.

        Partition the rest in stable path order. A file can enter a group only if a direct
        proof connects it to *each* current member. Keep the ordinary agreement checks too.
        Files that no proof connects to a saved pair keep their proofs as they are.
        """
        apart = set()
        linked = _Union(len(members))
        for edge in edges:
            linked.union(edge.left, edge.right)
        for (left, right), mask in excluded.items():
            linked.union(left, right)
            if mask & 1:
                apart.add(left)
            if mask & 2:
                apart.add(right)
        touched = {linked.find(left) for left, _right in excluded}
        others = [edge for edge in edges if linked.find(edge.left) not in touched]
        edges = [edge for edge in edges if linked.find(edge.left) in touched]
        adjacent: dict[int, set[int]] = defaultdict(set)
        for edge in edges:
            if edge.left not in apart and edge.right not in apart:
                adjacent[edge.left].add(edge.right)
                adjacent[edge.right].add(edge.left)

        def order(i: int) -> str:
            return members[i].row.normalized_path

        assigned: dict[int, int] = {}
        for first in sorted(adjacent, key=order):
            if first in assigned:
                continue
            group = {first}
            assigned[first] = first
            for other in sorted(adjacent[first], key=order):
                if other not in assigned and group <= adjacent[other]:
                    group.add(other)
                    assigned[other] = first
        return sorted(
            (
                *others,
                *(
                    edge
                    for edge in edges
                    if edge.left in assigned and assigned[edge.left] == assigned.get(edge.right)
                ),
            ),
            key=lambda edge: (
                min(order(edge.left), order(edge.right)),
                max(order(edge.left), order(edge.right)),
                edge.kind,
            ),
        )

    def _components(
        self,
        members: Sequence[Member],
        edges: Sequence[_Edge],
        excluded: Mapping[tuple[int, int], int],
    ) -> tuple[list[tuple[list[int], str]], list[tuple[list[int], list[dict[str, Any]]]]]:
        if excluded:
            edges = self._remaining_proofs(members, edges, excluded)
        union = _Union(len(members))
        weakest: dict[int, int] = {}
        audio = _Union(len(members))
        for edge in edges:
            if edge.kind in {"identical_file", "identical_audio"}:
                audio.union(edge.left, edge.right)
        tolerance = self.settings.tolerance
        valid: list[tuple[list[int], str]] = []
        inconsistent: list[tuple[list[int], list[dict[str, Any]]]] = []

        def join(edge: _Edge) -> None:
            left_root, right_root = union.find(edge.left), union.find(edge.right)
            strength = max(
                weakest.get(left_root, 0),
                weakest.get(right_root, 0),
                rules.PROOF_STRENGTH[edge.kind],
            )
            union.union(left_root, right_root)
            weakest[union.find(left_root)] = strength

        # The firm proofs (identical audio, the same fingerprint, the same reviewed recording)
        # join their files as before 0.7.85: a group with a disagreeing pair is not formed.
        acoustic_edges = [edge for edge in edges if edge.kind == "matching_fingerprint"]
        for edge in sorted(edges, key=lambda item: rules.PROOF_STRENGTH[item.kind]):
            if edge.kind != "matching_fingerprint" and union.find(edge.left) != union.find(
                edge.right
            ):
                join(edge)
        # 0.7.85: matching fingerprints, the closest first, join two groups only when every
        # pair of the result agrees on duration, version and channels. Rips of one recording
        # chain: 203.6, 204.0, 204.1 and 205.8 s match each other, but 203.6 and 205.8 differ by
        # more than the tolerance; the 205.8 s rip stays apart from the 203.6 s one and the
        # others are copies, where one disagreeing pair kept the whole chain unformed.
        members_of: dict[int, list[int]] = defaultdict(list)
        for index in range(len(members)):
            members_of[union.find(index)].append(index)
        for edge in sorted(acoustic_edges, key=lambda item: item.bit_error_rate or 0.0):
            left_root, right_root = union.find(edge.left), union.find(edge.right)
            if left_root == right_root:
                continue
            conflict = self._merge_conflict(
                members, members_of[left_root], members_of[right_root], audio, tolerance
            )
            if conflict is not None:
                a, b = members[conflict[0]].row, members[conflict[1]].row
                inconsistent.append(
                    (
                        [],
                        [
                            {
                                **_reason(
                                    "inconsistent_group",
                                    detail={"cause": conflict[2][0], **conflict[2][1]},
                                ),
                                "paths": [a.path, b.path],
                                "indexes": (conflict[0], conflict[1]),
                            }
                        ],
                    )
                )
                continue
            join(edge)
            root = union.find(edge.left)
            joined = members_of.pop(left_root, []) + members_of.pop(right_root, [])
            members_of[root] = sorted(joined)
        components: dict[int, list[int]] = defaultdict(list)
        for index in range(len(members)):
            components[union.find(index)].append(index)
        for root, indexes in components.items():
            if len(indexes) < 2:
                continue
            problems: list[dict[str, Any]] = []
            for position, left in enumerate(indexes):
                for right in indexes[position + 1 :]:
                    if audio.find(left) == audio.find(right):
                        continue
                    a, b = members[left].row, members[right].row
                    problem = _agreement(a, b, self._versions(a), self._versions(b), tolerance)
                    if problem is not None:
                        problems.append(
                            {
                                **_reason(
                                    "inconsistent_group",
                                    detail={"cause": problem[0], **problem[1]},
                                ),
                                "paths": [a.path, b.path],
                                "indexes": (left, right),
                            }
                        )
            if problems:
                inconsistent.append((indexes, problems[:8]))
            else:
                valid.append((indexes, rules.PROOF_KINDS[weakest.get(root, 0)]))
        return valid, inconsistent

    def _merge_conflict(
        self,
        members: Sequence[Member],
        first: Sequence[int],
        second: Sequence[int],
        audio: _Union,
        tolerance: float,
    ) -> tuple[int, int, tuple[str, dict[str, Any]]] | None:
        """The first pair of two groups that disagrees on duration, version or channels (not
        identical audio), or None: the groups may join (0.7.85)."""

        for left in first:
            for right in second:
                if audio.find(left) == audio.find(right):
                    continue
                a, b = members[left].row, members[right].row
                problem = _agreement(a, b, self._versions(a), self._versions(b), tolerance)
                if problem is not None:
                    return left, right, problem
        return None

    def _unproven_hints(self, members: Sequence[Member]) -> list[dict[str, Any]]:
        if len(members) < 2:
            return []
        detail: dict[str, Any] = {}
        unfingerprinted = sum(1 for member in members if not member.row.fingerprint_digest)
        if unfingerprinted:
            detail["without_fingerprint"] = unfingerprinted
        if len({member.row.family for member in members}) > 1:
            detail["formats_differ"] = True
        if any(member.signature.over_budget for member in members):
            return [_reason("hash_budget_exhausted", detail=detail)]
        if any(member.signature.error for member in members):
            return [_reason("unreadable", detail=detail)]
        with self._lock:
            unconfirmed = sum(
                1 for member in members if albums.path_key(member.row.path) in self._unconfirmed
            )
        if unconfirmed:
            # 0.8.36 part DQ: a shared recording id without agreeing fingerprints.
            return [_reason("recording_unconfirmed", detail=detail)]
        if any(
            member.signature.payload_sha256 or member.signature.payload_length for member in members
        ):
            detail["audio_differs"] = True
        return [_reason("no_proof", detail=detail)]

    # -- ranking and removability --------------------------------------------------------------

    def lossless(self, row: CopyRow) -> bool:
        """Use the codec header for M4A, WMA, WavPack and Ogg (read once per file)."""

        if rules.lossless_suffix(row.suffix):
            return True
        if row.family not in rules.ASKED_FAMILIES:
            return False
        key = albums.path_key(row.path)
        with self._lock:
            known = self._lossless.get(key)
        if known is None:
            if row.family == "mp4":
                known = self.reader.is_alac(row.path)
            elif row.family == "asf":
                check = getattr(self.reader, "is_wma_lossless", None)
                known = bool(check(row.path)) if callable(check) else False
            elif row.family == "matroska":
                # 0.8.62: the main audio track's codec (FLAC, ALAC or PCM is lossless).
                from beatneat.audio.matroska_media import matroska_lossless

                known = matroska_lossless(row.path)
            else:
                check = getattr(self.reader, f"is_{row.family}_lossless", None)
                known = bool(check(row.path)) if callable(check) else False
            with self._lock:
                self._lossless[key] = known
                if self.measurements is not None:
                    self.measurements.append(("lossless", key))
        return known

    # -- a paused comparison (0.8.61) ----------------------------------------------------------

    def take_measurements(self) -> list[list[Any]]:
        """What this audit measured since the last call (``measurements``), as JSON values: an
        integrity verdict ``["integrity", key, class, state, findings, checked_at, reused]``, a
        codec answer ``["lossless", key, lossless]``."""

        found: list[list[Any]] = []
        with self._lock:
            pending = self.measurements or []
            self.measurements = []
            for kind, key in pending:
                if kind == "integrity" and key in self._checks:
                    check = self._checks[key]
                    found.append(
                        [
                            kind,
                            key,
                            self._measured.get(key),
                            check.state,
                            check.findings,
                            check.checked_at,
                            check.reused,
                        ]
                    )
                elif kind == "lossless" and key in self._lossless:
                    found.append([kind, key, self._lossless[key]])
        return found

    def restore_measurements(self, entries: Iterable[Sequence[Any]]) -> None:
        """Take back what earlier segments of a paused comparison measured
        (:meth:`take_measurements`), so later groups and the album rules decide with it."""

        with self._lock:
            for entry in entries:
                kind, key = str(entry[0]), str(entry[1])
                if kind == "integrity" and len(entry) == 7 and entry[2] is not None:
                    self._measured[key] = str(entry[2])
                    self._checks[key] = IntegrityCheck(
                        state=str(entry[3]),
                        findings=str(entry[4]),
                        checked_at=str(entry[5]),
                        reused=bool(entry[6]),
                    )
                elif kind == "lossless" and len(entry) == 3:
                    self._lossless[key] = bool(entry[2])

    def counters(self) -> dict[str, int]:
        """The audit's running counts (the hashing budget, the fingerprints measured and
        compared, the integrity checks), for a paused comparison's checkpoint."""

        with self._lock:
            return {
                "budget_used": self.budget.used,
                "budget_files": self.budget.files,
                "budget_exhausted": self.budget.exhausted,
                "fingerprints_measured": self.fingerprints_measured,
                "fingerprints_compared": self.fingerprints_compared,
                "integrity_checks": self.integrity_checks,
                "integrity_reused": self.integrity_reused,
            }

    def restore_counters(self, counts: Mapping[str, Any]) -> None:
        """Take back :meth:`counters` of earlier segments."""

        with self._lock:
            self.budget.used = int(counts.get("budget_used") or 0)
            self.budget.files = int(counts.get("budget_files") or 0)
            self.budget.exhausted = int(counts.get("budget_exhausted") or 0)
            self.fingerprints_measured = int(counts.get("fingerprints_measured") or 0)
            self.fingerprints_compared = int(counts.get("fingerprints_compared") or 0)
            self.integrity_checks = int(counts.get("integrity_checks") or 0)
            self.integrity_reused = int(counts.get("integrity_reused") or 0)

    def fit(self, row: CopyRow) -> rules.FolderFit | None:
        if not self.settings.prefer_fitting_folders:
            return None
        # 0.8.12: one fit per file and audit (the album rules ask again for every track).
        key = (row.record_id, row.path)
        with self._lock:
            if key in self._fits:
                return self._fits[key]
        found = self.folders.fit(row, rank_sync_backups_last=self.settings.rank_sync_backups_last)
        with self._lock:
            self._fits[key] = found
        return found

    def rendered_name(self, row: CopyRow) -> str | None:
        """:func:`rendered_name` of the row, once per file and audit (0.8.12)."""

        key = (row.record_id, row.path)
        with self._lock:
            if key in self._names:
                return self._names[key]
        found = rendered_name(row, self.settings)
        with self._lock:
            self._names[key] = found
        return found

    def integrity_of(self, row: CopyRow) -> str:
        """The copy's integrity class: a verdict this audit measured in memory, else the
        stored one."""

        with self._lock:
            measured = self._measured.get(albums.path_key(row.path))
        return measured if measured is not None else row.integrity_class

    def _measure(self, member: Member) -> None:
        """The bounded structural audit in memory of a copy never audited (nothing stored)."""

        key = albums.path_key(member.row.path)
        with self._lock:
            measured = self._measured.get(key)
            check = self._checks.get(key)
        if measured is not None:
            member.integrity = measured
            member.integrity_source = "checked_in_memory"
            member.integrity_check = check
            return
        with self._lock:
            self.integrity_checks += 1
        found = self._integrity_check(member.row.path)
        if found is None:
            return
        member.integrity = classify_source_integrity(found.state, found.findings).classification
        member.integrity_source = "checked_in_memory"
        member.integrity_check = found
        with self._lock:
            self._measured[key] = member.integrity
            self._checks[key] = found
            if found.reused:
                self.integrity_reused += 1
            if self.measurements is not None:
                self.measurements.append(("integrity", key))

    def _integrity_check(self, path: str) -> IntegrityCheck | None:
        """The reader's check with when it was measured; a reader that replaces
        ``structural_integrity`` (a test's) is asked that, measured now."""

        reader = self.reader
        if getattr(type(reader), "structural_integrity", None) is FileReader.structural_integrity:
            return reader.integrity_check(path, self.integrity_memory)
        found = reader.structural_integrity(path)
        if found is None:
            return None
        return IntegrityCheck(found[0], found[1], checked_at=datetime.now(UTC).isoformat())

    def copy_facts(self, member: Member, *, lossless: bool | None = None) -> rules.CopyFacts:
        """Fill a member's ranking facts (lossless, integrity, name, folder fit). ``lossless``:
        the file's own format, when the caller read it (a removed copy where it waits)."""

        member.integrity = self.integrity_of(member.row)
        if member.integrity != member.row.integrity_class:
            member.integrity_source = "checked_in_memory"
            with self._lock:
                member.integrity_check = self._checks.get(albums.path_key(member.row.path))
        if lossless is None:
            lossless = self.lossless(member.row)
        # 0.7.96 (ruling dc): a remaster typically has better audio.
        member.remaster = self.settings.prefer_remasters and names_remaster(
            member.row.title, member.row.album
        )
        member.rendered_name = self.rendered_name(member.row)
        member.folder_fit = self.fit(member.row)
        if self.profiles is not None:
            # 0.7.88 part B: the detailed model's profile (cache, memo, or a read the preview
            # mode allows).
            row = member.row
            member.quality = self.settings.quality
            if member.profile is None:
                member.profile = self.profiles.profile(
                    row.path, row.size_bytes, row.modified_time_ns
                )
        elif self._measured_profiles is not None and member.profile is None:
            row = member.row
            member.profile = self._measured_profiles.profile(
                row.path, row.size_bytes, row.modified_time_ns
            )
        member.stores_lossless = lossless
        self._read_origin(member)
        return member.facts()

    def _read_origin(self, member: Member, note: str | None = None) -> None:
        """0.9.9: whether a lossless file was made from a lossy one, by BeatNeat's own journals
        (it then counts as lossy); what the audio measures never says so. 0.9.11: also a lossy
        file from the Sound workshop, what was done to its sound, and the ``note`` in its tags
        (from its profile, else the caller read it)."""

        lossless = member.stores_lossless
        if note is None and member.profile is not None:
            note = member.profile.header.sound_note
        found = sound_marks.counted_file(self.origins, member.row, note, lossless=lossless)
        member.origin, member.possible_origin = found.origin, found.possible
        member.sound = found.sound
        member.lossless = lossless and found.origin is None

    def _read_note(self, kept: Member) -> None:
        """0.9.11: the note in a kept copy's tags, before anything goes for it. The detailed model
        has it from the file's header; the basic one reads no header, so it asks the file once."""

        if self.profiles is None and (note := sound_marks.note_in(kept.row)) is not None:
            self._read_origin(kept, note)

    def _rank(self, item: GroupItem) -> None:
        settings = self.settings
        for member in item.members:
            self.copy_facts(member)
        if settings.quality.detailed:
            _fingerprint_agreement(item)
        item.quality_model = settings.quality.model
        own = self._own_copies(item)
        compared = [member for member in item.members if member.own_copy_of is None]
        if len(compared) < 2:
            if own:
                self._keep_own(item, compared, own)
                return
            compared = item.members
        checked: set[int] = set()
        while True:
            ranked = rules.rank_copies(
                [member.facts() for member in compared],
                order=settings.quality_order,
                priority=settings.location_priority,
                prefer_fitting_folders=settings.prefer_fitting_folders,
                per_format_class=settings.keep_per_format_class,
                quality=settings.quality,
            )
            by_path = {entry.facts.path: entry for entry in ranked}
            # 0.9.10: every copy that another one would go for is checked, not only the first,
            # and what the check found is ranked again. Each round checks at least one more copy,
            # so this ends. A kept copy that nothing goes for decides nothing: it isn't read.
            favoured = {entry.successor for entry in ranked}
            unchecked = [
                member
                for member in compared
                if member.row.path in favoured
                and member.integrity in UNKNOWN_INTEGRITY
                and id(member) not in checked
            ]
            if not unchecked:
                break
            for member in unchecked:
                checked.add(id(member))
                self._measure(member)
        for member in compared:
            member.ranked = by_path[member.row.path]
        item.kept_because = rules.kept_because(ranked)
        self._keep_own(item, compared, own)

    def _own_copies(self, item: GroupItem) -> list[Member]:
        """0.9.11: the group's copies that a person made and the setting leaves alone."""

        if self.settings.sound_workshop != "leave_alone":
            return []
        own = sound_marks.own_copies([member.sound for member in item.members])
        song = next(
            (member.row.path for member, mine in zip(item.members, own, strict=True) if not mine),
            None,
        )
        found = [member for member, mine in zip(item.members, own, strict=True) if mine]
        for member in found:
            original = None if member.sound is None else member.sound.original
            member.own_copy_of = original or song
        return found

    def _keep_own(self, item: GroupItem, compared: list[Member], own: list[Member]) -> None:
        """Place the person's own copies after the compared ones, kept unless they named one to
        remove, and conclude the group. A group keeps one copy whatever was named."""

        going = [member for member in own if albums.path_key(member.row.path) in self.remove_own]
        if not compared and len(going) == len(own):
            going = going[1:]
        staying = [*compared, *(member for member in own if member not in going)]
        for place, member in enumerate([*staying, *going], start=1):
            if member.own_copy_of is None and member.ranked is not None:
                continue
            facts = member.facts()
            priority = self.settings.location_priority
            location, entry = rules.location_rank(facts.path, priority)
            successor = None
            if member in going:
                successor = next(
                    (
                        kept
                        for kept in staying
                        if kept.lossless == member.lossless and kept.ranked and kept.ranked.kept
                    ),
                    staying[0],
                )
                if successor.integrity in UNKNOWN_INTEGRITY:
                    self._measure(successor)
            stage = "own_copy" if successor is None else "chosen"
            member.ranked = rules.RankedCopy(
                facts=facts,
                rank=place,
                kept=successor is None,
                location=entry,
                location_rank=location,
                reasons=rules.describe(facts, priority),
                decided_by=stage,
                deciding_stage=stage,
                successor=None if successor is None else successor.row.path,
            )
            member.because = None if successor is None else OWN_COPY_REMOVED_SENTENCE
        if own and not any(member.ranked and not member.ranked.kept for member in compared):
            item.kept_because = OWN_COPIES_SENTENCE
        item.members.sort(key=lambda member: cast(rules.RankedCopy, member.ranked).rank)
        self.conclude(item)

    def conclude(self, item: GroupItem) -> None:
        """What keeps a ranked group from being removed, and the metadata carry it plans."""

        settings = self.settings
        item.not_removable = []
        item.carry = None
        keeper = cast(Member, item.kept)
        if item.proof_kind not in rules.REQUIRED_PROOF_KINDS[settings.required_proof]:
            item.not_removable.append("proof_below_required")
        if item.album_rule in {"whole_album", "album_vs_album"} or len(item.kept_members) > 1:
            # Every copy something is removed in favour of is checked like the kept copy (0.7.85:
            # the kept copy of each format class too).
            favoured: dict[int, Member] = {}
            for member in item.removed:
                successor = item.successor_of(member)
                if successor is not None:
                    favoured[id(successor)] = successor
            for member in favoured.values():
                if member.integrity in UNKNOWN_INTEGRITY:
                    self._measure(member)
                    ranked = cast(rules.RankedCopy, member.ranked)
                    if member.integrity == "repairable" and ranked.repair is None:
                        # 0.9.10: a fault found only now is repaired with the removal too.
                        member.ranked = replace(ranked, repair="repairable")
            if any(member.integrity == "damaged" for member in favoured.values()):
                item.not_removable.append("kept_copy_damaged")
            elif any(_storage_unreachable(member) for member in favoured.values()):
                item.not_removable.append("kept_copy_unreachable")
        elif keeper.integrity == "damaged":
            item.not_removable.append("kept_copy_damaged")
        elif _storage_unreachable(keeper):
            item.not_removable.append("kept_copy_unreachable")
        item.not_removable.extend(self._unproven(item))
        if "kept_copy_unmeasured" in item.not_removable:
            item.kept_because = REASON_MESSAGES["kept_copy_unmeasured"]
        self._plan_carry(item, keeper)
        if settings.album_scope == "same_album" and item.album_relation != "same_album":
            item.not_removable.append("different_albums")
        if item.album_rule in {"whole_album", "album_vs_album"} and not item.removed:
            item.not_removable.append(_kept_whole_code(item, self.incomplete_code))
        if any(unit.get("decision") == "split_selection" for unit in item.album_units):
            item.not_removable.append(self.incomplete_code)
        if not item.removed and any(member.own_copy_of is not None for member in item.members):
            item.not_removable.append("own_copies")
        item.not_removable = list(dict.fromkeys(item.not_removable))

    def _unproven(self, item: GroupItem) -> Iterator[str]:
        """0.9.9: why a person decides about a group (:func:`unproven_replacement`): for each
        removed copy but those that go for the copy the person chose."""

        same_audio = {
            frozenset(albums.path_key(path) for path in proof["paths"])
            for proof in item.proofs
            if proof["kind"] in {"identical_file", "identical_audio"}
        }
        for member in item.removed:
            kept = item.successor_of(member)
            if (
                kept is None
                or (kept.ranked is not None and kept.ranked.deciding_stage == "chosen")
                or member.own_copy_of is not None
            ):
                continue
            pair = frozenset((albums.path_key(kept.row.path), albums.path_key(member.row.path)))
            if pair in same_audio:
                hold = rules.playback_hold(
                    rules.quality_view(kept.facts()), rules.quality_view(member.facts())
                )
                if hold is not None:
                    yield hold
                continue
            self._read_note(kept)
            ranked = member.ranked
            same = ranked is not None and ranked.successor == kept.row.path
            code = unproven_replacement(
                kept,
                member,
                self.settings,
                deciding_stage=ranked.deciding_stage if ranked is not None and same else None,
            )
            if code is not None:
                yield code

    def keep_chosen(self, item: GroupItem, path: str) -> str | None:
        """0.8.10: keep the copy the user chose instead of a ranked one (``keep``).

        The choice replaces the kept copy of its own format class only. With one copy per format
        class (``duplicate_copies_keep_per_format_class`` = ``per_format_class``) the other
        class's kept copy stays kept, and a choice in a class that had no kept copy is kept in
        addition; with ``single_best`` the chosen copy is the one copy kept. Each copy of the
        chosen copy's class (and every other copy with ``single_best``) is removed in its favour;
        the other class's copies keep the ranking's decision. ``conclude`` then plans for the kept
        copies what it plans for ranked ones: their integrity (measured in memory when never
        audited; a damaged copy refuses ``kept_copy_damaged``), the reviewed tags carry, the album
        scope and the refusals. The ranks stay as the ranking gave them. A group the whole-album
        rule decided is left as it is (its albums are kept or removed together) and the choice is
        refused: the code is returned, else None.
        """

        key = albums.path_key(path)
        chosen = next(
            (member for member in item.members if albums.path_key(member.row.path) == key), None
        )
        if chosen is None:
            raise ValueError("The chosen copy is not a file of its group.")
        if item.album_rule in {"whole_album", "album_vs_album"}:
            return KEEP_CHOICE_ALBUM_CODE
        if chosen.integrity in UNKNOWN_INTEGRITY:
            self._measure(chosen)
        # 0.9.11: the person's own copies stand apart from the choice, unless it is one of them.
        apart = {
            id(member)
            for member in item.members
            if member is not chosen and member.own_copy_of is not None
        }
        ranked_keepers = [member for member in item.kept_members if id(member) not in apart]
        keepers: dict[str, Member] = {}
        if self.settings.keep_per_format_class:
            for member in ranked_keepers:
                keepers.setdefault(rules.format_class(member.lossless), member)
        keepers[rules.format_class(chosen.lossless)] = chosen
        # A copy whose class keeps nothing (a DRM-protected copy the ranking never keeps beside
        # an unprotected one) goes to the kept copy of the ranking's first class, as before.
        first = ranked_keepers[0] if ranked_keepers else chosen
        fallback = keepers.get(rules.format_class(first.lossless), chosen)
        kept_ids = {id(member) for member in keepers.values()}
        for member in item.members:
            ranked = member.ranked
            if ranked is None or id(member) in apart:
                continue
            kept = id(member) in kept_ids
            successor = None if kept else keepers.get(rules.format_class(member.lossless), fallback)
            successor_path = None if successor is None else successor.row.path
            unchanged = (
                member is not chosen
                and kept == ranked.kept
                and (
                    kept
                    or albums.path_key(ranked.successor or "")
                    == albums.path_key(successor_path or "")
                )
            )
            if unchanged:
                # The other format class: the ranking's decision and its words stand.
                continue
            member.ranked = replace(
                ranked,
                kept=kept,
                successor=successor_path,
                decided_by="chosen",
                deciding_stage="chosen",
                quality_reason=None,
                decided_against=None,
            )
            decision = member.album_decision
            if decision is not None:
                member.album_decision = replace(
                    decision,
                    kept=kept,
                    code="per_track_kept" if kept else "per_track_removed",
                    successor=successor_path,
                )
            member.because = (
                KEEP_CHOICE_SENTENCE if member is chosen else (KEEP_CHOICE_REMOVED_SENTENCE)
            )
        item.members.sort(key=lambda member: 0 if member is chosen else 1)
        item.kept_by = KEPT_BY_YOU
        item.kept_because = keep_choice_sentence(item, chosen)
        self.conclude(item)
        return None

    def chosen_item(self, stays: Sequence[CopyRow], goes: Sequence[CopyRow]) -> GroupItem:
        """0.9.10: a group of identical fingerprints as a person decided it in Fingerprint
        look-alikes: ``stays`` (the best first) and ``goes``. No rule changes the decision. The
        plays, ratings and playlist places of a copy that goes are for the first staying copy of
        its own format class, else for the first staying copy. Staying copies that were never
        checked are measured in memory, so the question can name a damaged one."""

        members = [Member(row) for row in (*stays, *goes)]
        for member in members:
            self.copy_facts(member)
        for member in members[: len(stays)]:
            if member.integrity in UNKNOWN_INTEGRITY:
                self._measure(member)
        ranked = {
            entry.facts.path: entry
            for entry in rules.rank_copies(
                [member.facts() for member in members],
                order=self.settings.quality_order,
                priority=self.settings.location_priority,
                prefer_fitting_folders=self.settings.prefer_fitting_folders,
                quality=self.settings.quality,
            )
        }
        kept = members[: len(stays)]
        for place, member in enumerate(members):
            stays_here = place < len(stays)
            successor = next((each for each in kept if each.lossless == member.lossless), kept[0])
            member.ranked = replace(
                ranked[member.row.path],
                rank=place + 1,
                kept=stays_here,
                successor=None if stays_here else successor.row.path,
                decided_by="chosen",
                deciding_stage="chosen",
                quality_reason=None,
                decided_against=None,
                repair=None,
            )
            member.because = KEEP_CHOICE_SENTENCE if stays_here else KEEP_CHOICE_REMOVED_SENTENCE
        return GroupItem(
            "copies",
            members,
            proof_kind="same_fingerprint",
            kept_because=KEEP_CHOICE_SENTENCE,
            kept_by=KEPT_BY_YOU,
            quality_model=self.settings.quality.model,
        )

    def apply_album_decision(
        self,
        item: GroupItem,
        decisions: albums.AlbumDecisions,
        units: Mapping[str, albums.AlbumUnit],
    ) -> None:
        """Keep and remove the group's copies as the album rules decided, with the words."""

        decision = decisions.groups.get(item.group_id)
        if decision is None:
            return
        settings = self.settings
        item.album_rule = decision.rule
        item.album_cluster_id = decision.cluster_id
        by_key = {albums.path_key(member.row.path): member for member in item.members}
        for member in item.members:
            member.album_unit = units.get(
                next(
                    (
                        copy.unit_id
                        for copy in decision.copies
                        if albums.path_key(copy.path) == albums.path_key(member.row.path)
                    ),
                    None,
                )
                or ""
            )
        for member in item.members:
            copy = decision.copy(member.row.path)
            ranked = member.per_track or member.ranked
            if copy is None or ranked is None:
                continue
            member.per_track = ranked
            member.album_judged = True
            member.album_decision = copy
            stage = ranked.deciding_stage
            reason, against = ranked.quality_reason, None
            if copy.kept != (ranked.rank == 1):
                stage = "album"
            if (
                not copy.kept
                and not ranked.kept
                and copy.successor is not None
                and albums.path_key(copy.successor) == albums.path_key(ranked.successor or "")
            ):
                # 0.9.10: it goes for the copy that the ranking kept too, so the ranking's own
                # step stands (against that copy alone, another one could seem to decide).
                stage, against = ranked.deciding_stage, ranked.decided_against
            elif not copy.kept and copy.successor is not None:
                successor = by_key.get(albums.path_key(copy.successor))
                place = None if successor is None else successor.per_track or successor.ranked
                if successor is not None and place is not None:
                    stage = (
                        rules.deciding_step(
                            successor.facts(),
                            member.facts(),
                            order=settings.quality_order,
                            priority=settings.location_priority,
                            prefer_fitting_folders=settings.prefer_fitting_folders,
                            quality=settings.quality,
                        )
                        if place.rank < ranked.rank
                        else "album"
                    )
                    # 0.8.36 part DQ: the reason names the copy it is really removed for (the
                    # album rules' successor), not the per-track winner: a 205 kbps VBR copy
                    # was recorded as losing to "VBR 235 kbps" when a 128 kbps album copy kept.
                    reason = _album_reason(settings, successor, member, place.rank < ranked.rank)
            member.ranked = replace(
                ranked,
                kept=copy.kept,
                decided_by=None if stage is None else aq.factor_of(stage),
                deciding_stage=stage,
                quality_reason=None if copy.kept else reason,
                decided_against=against,
                repair=(
                    (ranked.repair or ("repairable" if member.integrity == "repairable" else None))
                    if copy.kept
                    else None
                ),
            )
        kept_unit = next(
            (
                member.album_unit.unit_id
                for member in item.members
                if member.album_unit is not None and member.ranked and member.ranked.kept
            ),
            None,
        )
        for member in item.members:
            copy = member.album_decision
            if copy is not None:
                member.because = (
                    albums.copy_sentence(copy, decisions.units, units, kept_album_unit=kept_unit)
                    or None
                )
        item.album_units = [_unit_document(decisions, units, unit) for unit in decision.units]
        if decision.rule != "per_track":
            item.kept_because = _group_sentence(item, decisions, units)
        self.conclude(item)

    def _plan_carry(self, item: GroupItem, keeper: Member) -> None:
        if keeper.tags.status != "none":
            return
        sources = [
            member
            for member in item.removed
            if member.tags.status != "none" and member.own_copy_of is None
        ]
        if not sources:
            return
        sources.sort(
            key=lambda member: (
                0 if member.tags.status == "written" else 1,
                "" if member.tags.occurred_at is None else member.tags.occurred_at,
            ),
        )
        written = [member for member in sources if member.tags.status == "written"]
        if written:
            written.sort(key=lambda member: member.tags.occurred_at or "", reverse=True)
            source = written[0]
        else:
            source = sources[0]
        values: dict[str, Any] | None
        if source.tags.status == "written" and source.tags.operation_id:
            values = self.history.written_values(source.tags.operation_id)
        else:
            values = source.row.tag_values()
        if values is None:
            values = source.row.tag_values()
        carried = {name: values.get(name) for name in CARRIED_FIELDS}
        if not _values_change(carried, keeper.row):
            return
        carry: dict[str, Any] = {
            "source_path": source.row.path,
            "kind": source.tags.status,
            "write_operation_id": source.tags.operation_id,
            "values": carried,
            "musicbrainz": values.get("musicbrainz"),
            "changes": _changes(carried, keeper.row),
            "enabled": self.settings.carry_metadata,
        }
        keeper_versions = rules.version_words(keeper.row.title)
        carried_versions = rules.version_words(str(carried.get("title") or ""))
        if keeper.row.title and keeper_versions != carried_versions:
            carry["refused"] = "carry_version_differs"
            if self.settings.carry_metadata:
                item.not_removable.append("carry_version_differs")
        elif self.settings.carry_skip_compilations:
            self._hold_compilation(carry, source, keeper, carried)
        item.carry = carry

    def _hold_compilation(
        self,
        carry: dict[str, Any],
        source: Member,
        keeper: Member,
        carried: Mapping[str, Any],
    ) -> None:
        """0.7.68: hold back the carry of a compilation album (``carry_held_compilation``)."""

        approval = (
            self.history.approval(source.tags.approval_operation_id)
            if source.tags.status == "written"
            else None
        )
        release_types: list[str] = []
        musicbrainz = carry.get("musicbrainz")
        if isinstance(musicbrainz, Mapping):
            album_type = musicbrainz.get("album_type")
            if isinstance(album_type, (list, tuple)):
                release_types.extend(str(kind) for kind in album_type)
        release_types.extend(self.history.release_types(approval))
        album = cast(str | None, carried.get("album"))
        reasons = rules.compilation_reasons(
            album=album,
            album_artist=cast(str | None, carried.get("album_artist")),
            release_types=release_types,
        )
        if not reasons:
            return
        series = rules.compilation_series(album)
        explicit = (
            approval is not None and approval.explicit
            if source.tags.status == "written"
            else source.tags.origin == "manual"
        )
        keeper_reasons = rules.compilation_reasons(
            album=keeper.row.album, album_artist=keeper.row.album_artist
        )
        detail = {
            "reasons": list(reasons),
            "series": None if series is None else series[1],
            "release_types": sorted(set(release_types)),
            "explicit_approval": explicit,
            "kept_copy_compilation": list(keeper_reasons),
        }
        if keeper_reasons and explicit:
            # The kept copy is on a compilation too and a reviewer approved these values.
            carry["compilation_exception"] = {
                **detail,
                "because": "kept_copy_compilation_reviewer_approved",
            }
            return
        words = "; ".join(rules.COMPILATION_REASON_MESSAGES[code] for code in reasons)
        carry["held"] = "carry_held_compilation"
        carry["held_reason"] = reasons[0]
        carry["held_reasons"] = list(reasons)
        carry["held_series"] = detail["series"]
        carry["held_detail"] = detail
        carry["held_message"] = (
            f"The removed copy's reviewed album {album!r} is a compilation ({words}). Your "
            "Duplicate copies: compilation albums setting leaves the kept copy's tags as they are."
        )


# -- fingerprint agreement (0.7.88 part B) --------------------------------------------------------

_ZERO_BER_PROOFS: Final = frozenset({"identical_file", "identical_audio", "same_fingerprint"})


def _album_reason(
    settings: AuditSettings, successor: Member, member: Member, ranks_better: bool
) -> str | None:
    """0.8.36 part DQ: why an album-decided copy is removed, against the copy it is removed for
    (None under the basic model, whose reasons are the album sentences)."""

    stays, goes = rules.quality_view(successor.facts()), rules.quality_view(member.facts())
    if aq.playback_rank(stays) != aq.playback_rank(goes):
        return (
            f"the album keeps this track ({aq.playback_detail(stays)}) "
            f"in place of this copy ({aq.playback_detail(goes)})"
        )
    if not settings.quality.detailed:
        return None
    if not ranks_better:
        return (
            "the whole-album rule keeps the album's copy, which ranks below this one on its own "
            "audio"
        )
    loss = rules.detailed_pairwise(
        successor.facts(),
        member.facts(),
        quality=settings.quality,
        priority=settings.location_priority,
        prefer_fitting_folders=settings.prefer_fitting_folders,
    )
    return rules.loss_reason(loss)


def _fingerprint_agreement(item: GroupItem) -> None:
    """Each copy's mean fingerprint bit error rate against the copies its proofs compared it
    with (identical audio and the same fingerprint count 0); None without such a proof."""

    rates: dict[str, list[float]] = defaultdict(list)
    for proof in item.proofs:
        kind = str(proof.get("kind"))
        paths = proof.get("paths")
        if not isinstance(paths, list) or len(paths) != 2:
            continue
        if kind in _ZERO_BER_PROOFS:
            value = 0.0
        elif (
            kind in {"matching_fingerprint", "same_recording"}
            and proof.get("bit_error_rate") is not None
        ):
            # 0.8.36 part DQ: a recording id confirmed by the fingerprints carries their rate.
            value = float(proof["bit_error_rate"])
        else:
            continue
        for path in paths:
            rates[albums.path_key(str(path))].append(value)
    for member in item.members:
        found = rates.get(albums.path_key(member.row.path))
        member.fingerprint_ber = None if not found else round(sum(found) / len(found), 4)


# -- album words (0.7.66) ----------------------------------------------------------------------


def _kept_whole_code(item: GroupItem, incomplete: str) -> str:
    """Why an album-decided group removes nothing."""

    codes = {str(unit.get("decision")) for unit in item.album_units}
    if "overlap_kept" in codes:
        return "album_overlap_kept"
    if "split_selection" in codes:
        return incomplete
    if "blocked_kept" in codes:
        return "album_removal_blocked"
    if any(
        member.album_decision is not None
        and member.album_decision.code in {"loose_kept_too", "class_copy_kept"}
        for member in item.members
    ):
        return "album_and_loose_kept"
    return "album_kept_whole"


def _unit_document(
    decisions: albums.AlbumDecisions, units: Mapping[str, albums.AlbumUnit], unit_id: str
) -> dict[str, Any]:
    decision = decisions.units[unit_id]
    unit = units[unit_id]
    ranking = decisions.rankings.get(decision.cluster_id or "")
    beaten = units.get(decision.beaten_by or "")
    return {
        **unit.document(),
        "decision": decision.code,
        "cluster_id": decision.cluster_id,
        "album_rank": decision.rank,
        "albums_in_cluster": None if ranking is None else len(ranking.order),
        "beaten_by": decision.beaten_by,
        "beaten_by_folder": None if beaten is None else beaten.folder,
        "decided_by": decision.decided_by,
        "decided_by_label": albums.album_criterion_label(decision.decided_by) or None,
        "characteristics": None if ranking is None else dict(ranking.summaries[unit_id]),
        "detail": dict(decision.detail),
        "because": albums.unit_sentence(decision, units, ranking),
    }


def _group_sentence(
    item: GroupItem, decisions: albums.AlbumDecisions, units: Mapping[str, albums.AlbumUnit]
) -> str:
    """The group's decision in words: each whole album's fate, then the loose copies'."""

    group = decisions.groups[item.group_id]
    ordered = sorted(
        group.units, key=lambda unit: (decisions.units[unit].rank or 0, units[unit].folder)
    )
    sentences = [
        albums.unit_sentence(
            decisions.units[unit],
            units,
            decisions.rankings.get(decisions.units[unit].cluster_id or ""),
        )
        for unit in ordered
    ]
    for member in item.members:
        view = rules.quality_view(member.facts())
        if aq.damage_known(view) or (view.analysed and view.integrity == "repairable"):
            sentences.append(f"{member.row.name} ({aq.playback_detail(view)}).")
    codes = [copy.code for copy in group.copies]
    if "loose_kept_too" in codes:
        sentences.append(
            "A loose copy has better audio than the album's copy; both are kept (the album "
            "stays whole)."
        )
    if "class_copy_kept" in codes:
        # 0.8.36 part DQ: the better copy of the other format class in a kept album's folder.
        sentences.append(
            "A copy of the other format class in a kept album's folder has better audio than "
            "its class's album copy; both are kept (the best copy of each format class)."
        )
    if "loose_removed" in codes:
        sentences.append("The loose copies that rank below the kept copy can be removed.")
    if "album_copy_removed" in codes:
        sentences.append(
            "A second copy of the track in the kept album's folder can be removed; the album "
            "stays whole."
        )
    return " ".join(sentence for sentence in sentences if sentence)


# -- pair rules --------------------------------------------------------------------------------


def _identical(a: Member, b: Member) -> str | None:
    left, right = a.signature, b.signature
    if (
        left.file_sha256
        and left.file_sha256 == right.file_sha256
        and a.row.size_bytes == b.row.size_bytes
    ):
        return "identical_file"
    if (
        left.payload_sha256
        and left.payload_sha256 == right.payload_sha256
        and a.row.family == b.row.family
    ):
        return "identical_audio"
    return None


_LEADING_NUMBER: Final = re.compile(r"^\s*(?:(\d{1,2})[-.])?(\d{1,3})(?=[\s._-])")


def _filename_position(row: CopyRow) -> tuple[int | None, int] | None:
    return _path_position(row.path)


@lru_cache(maxsize=rules.KEY_MEMORY)
def _path_position(path: str) -> tuple[int | None, int] | None:
    """The (disc, track) a file name leads with (0.8.12: worked out once per path)."""

    match = _LEADING_NUMBER.match(without_leading_year(PureWindowsPath(path).stem))
    if match is None:
        return None
    disc = None if match.group(1) is None else int(match.group(1))
    return disc, int(match.group(2))


def _album_positions(a: CopyRow, b: CopyRow) -> dict[str, Any] | None:
    """Two different positions of one album (the same folded album, or one folder whose file
    names number the tracks), ``None`` otherwise: such files are never copies."""

    album_a, album_b = rules.title_key(a.album), rules.title_key(b.album)
    if album_a and album_a == album_b and a.track_number and b.track_number:
        discs_differ = (
            a.disc_number is not None
            and b.disc_number is not None
            and a.disc_number != b.disc_number
        )
        if a.track_number != b.track_number or discs_differ:
            return {
                "album": a.album,
                "positions": [[a.disc_number, a.track_number], [b.disc_number, b.track_number]],
            }
    if a.folder_key == b.folder_key:
        left, right = _filename_position(a), _filename_position(b)
        if left is not None and right is not None and left != right:
            return {"folder": rules.display_folder(a.path), "positions": [left, right]}
    return None


def _numbered_apart(a: CopyRow, b: CopyRow) -> dict[str, Any] | None:
    """0.7.98 part B, ruling dh: two titles of one album or show (the same folder,
    or the same album title) that are one song numbered differently ("Saint Stephen" and "Saint
    Stephen (2)"), with the reason's detail; None otherwise."""

    base_a, number_a = rules.title_number(a.title)
    base_b, number_b = rules.title_number(b.title)
    if number_a is None and number_b is None:
        return None
    if (number_a or 1) == (number_b or 1):
        return None
    if not rules.title_key(base_a) or rules.title_key(base_a) != rules.title_key(base_b):
        return None
    album_a = rules.title_key(a.album)
    same_album = a.folder_key == b.folder_key or (
        bool(album_a) and album_a == rules.title_key(b.album)
    )
    if not same_album:
        return None
    return {"titles": [a.title, b.title], "album": a.album or b.album}


def rendered_name(row: CopyRow, settings: AuditSettings) -> str | None:
    """The file name the naming template renders from the copy's own tags (None: none).

    0.9.2: a name that holds the album's year or genre is standard with the copy's own value and
    without one, since an album whose songs disagree has none."""

    from beatneat.domain.naming import NamingError, NamingMetadata, render_relative_media_path
    from beatneat.domain.naming_parts import (
        AlbumParts,
        album_genre,
        album_year,
        first_letter,
        parse_naming_pattern,
    )

    year, genre = album_year(row.date), album_genre(row.genre)
    names: list[str] = []
    try:
        metadata = NamingMetadata(
            album_artist=row.album_artist,
            album=row.album,
            title=row.title,
            disc_number=row.disc_number,
            disc_total=row.disc_total,
            track_number=row.track_number,
            track_total=row.track_total,
            artist=row.artist,
        )
        letter = first_letter(row.album_artist or "Unknown Artist")
        shared = parse_naming_pattern(settings.naming_template).album_fields
        for parts in (
            AlbumParts(shown_year, shown_genre, letter)
            for shown_genre in (genre, None)
            for shown_year in (year, None)
        ):
            name = render_relative_media_path(
                settings.naming_template,
                replace(metadata, album_parts=parts),
                source_suffix=row.suffix,
                include_disc_when_single=settings.include_disc_when_single,
            ).name
            if name.casefold() == row.name.casefold():
                return name
            if not shared:
                return name
            names.append(name)
    except (NamingError, TypeError, ValueError):
        return None
    return names[0]


def _channels_differ(a: CopyRow, b: CopyRow) -> bool:
    return a.channels is not None and b.channels is not None and a.channels != b.channels


def _version_words(row: CopyRow, settings: AuditSettings) -> frozenset[str]:
    words = row.versions
    return words - {"remaster"} if settings.prefer_remasters else words


def told_apart(a: CopyRow, b: CopyRow, settings: AuditSettings) -> str | None:
    """0.9.13: why two files with the same fingerprint are no copies of each other, or None: the
    rules that an audit's comparison follows. An Inbox folder asks it for a song that arrived."""

    if settings.numbered_titles == "distinct_performances" and _numbered_apart(a, b) is not None:
        return "numbered_title"
    if _album_positions(a, b) is not None:
        return "different_album_tracks"
    words = _version_words(a, settings), _version_words(b, settings)
    problem = _agreement(a, b, *words, settings.tolerance)
    return None if problem is None else problem[0]


def _agreement(
    a: CopyRow,
    b: CopyRow,
    versions_a: frozenset[str],
    versions_b: frozenset[str],
    tolerance: float,
) -> tuple[str, dict[str, Any]] | None:
    """Why two files proven alike by a fingerprint or recording id are not one recording."""

    if not rules.durations_agree(a.duration, b.duration, tolerance):
        return _duration_problem(a, b)
    if versions_a != versions_b:
        return _version_problem(versions_a, versions_b)
    if _channels_differ(a, b):
        return "mono_stereo", {"channels": [a.channels, b.channels]}
    return None


def _names_agree(a: CopyRow, b: CopyRow) -> tuple[str, dict[str, Any]] | None:
    if rules.title_key(a.title) != rules.title_key(b.title) or not rules.title_key(a.title):
        return "title_differs", {"titles": [a.title, b.title]}
    if rules.artist_key(a.artist) != rules.artist_key(b.artist) or not rules.artist_key(a.artist):
        return "artist_differs", {"artists": [a.artist, b.artist]}
    return None


def _look_alike(a: CopyRow, b: CopyRow, window: float) -> bool:
    if a.duration is None or b.duration is None or abs(a.duration - b.duration) > window:
        return False
    artist = rules.artist_key(a.artist)
    title = rules.loose_title_key(a.title)
    return bool(artist and title) and (
        artist == rules.artist_key(b.artist) and title == rules.loose_title_key(b.title)
    )


def _duration_problem(a: CopyRow, b: CopyRow) -> tuple[str, dict[str, Any]]:
    difference = (
        None if a.duration is None or b.duration is None else round(abs(a.duration - b.duration), 2)
    )
    return "duration_differs", {
        "durations": [a.duration, b.duration],
        "difference_seconds": difference,
    }


def _version_problem(a: frozenset[str], b: frozenset[str]) -> tuple[str, dict[str, Any]]:
    return "version_differs", {"versions": [sorted(a), sorted(b)]}


def _reason(code: str, *, detail: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"code": code, "message": REASON_MESSAGES.get(code, code), "detail": dict(detail or {})}


def _position(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _values_change(values: Mapping[str, Any], current: CopyRow) -> bool:
    return bool(_changes(values, current))


def _changes(values: Mapping[str, Any], current: CopyRow) -> list[dict[str, Any]]:
    """The managed fields the carried values change on the kept copy (the tool's own notion
    of a change: case and spacing alone are none)."""

    changes: list[dict[str, Any]] = []
    for name in _TEXT_FIELDS:
        if metadata_write_differs(getattr(current, name), values.get(name)):
            changes.append({"field": name, "from": getattr(current, name), "to": values.get(name)})
    for name in _CREDIT_FIELDS:
        value = values.get(name)
        if value is not None and metadata_write_differs(getattr(current, name), value):
            changes.append({"field": name, "from": getattr(current, name), "to": value})
    for name in _POSITION_FIELDS:
        value = _position(values.get(name))
        if value != getattr(current, name):
            changes.append({"field": name, "from": getattr(current, name), "to": value})
    return changes


# -- the whole audit ---------------------------------------------------------------------------


@dataclass(slots=True)
class AuditRun:
    """The groups of one audit call and its counters."""

    items: list[GroupItem] = field(default_factory=list)
    clusters: int = 0
    clusters_total: int = 0
    files: int = 0
    seconds: dict[str, float] = field(default_factory=dict)


def run_audit(
    auditor: DuplicateCopiesAuditor,
    clusters: Sequence[Sequence[CopyRow]],
    *,
    workers: int = 4,
    progress: Callable[[int, int | None, str], None] | None = None,
    on_items: Callable[[list[GroupItem]], None] | None = None,
    stop: Callable[[], bool] | None = None,
) -> AuditRun:
    """Audit clusters in bounded parallel lanes, in order (results are deterministic).

    0.8.61: once ``stop()`` is true no further cluster is started; those already in progress are
    finished and handed on, and the run ends (``run.clusters`` says how many)."""

    run = AuditRun(clusters_total=len(clusters))
    started = time.monotonic()
    for index, items in enumerate(
        ordered_reads(
            auditor.audit_cluster_safely,
            list(clusters),
            workers=workers,
            thread_name_prefix="dup",
            stop=stop,
        )
    ):
        run.clusters += 1
        run.files += len(clusters[index])
        if on_items is not None:
            on_items(items)
        else:
            run.items.extend(items)
        if progress is not None and (run.clusters % 25 == 0 or run.clusters == len(clusters)):
            progress(run.clusters, len(clusters), "Look-alike groups compared.")
    run.seconds["compare"] = round(time.monotonic() - started, 3)
    return run


@dataclass(slots=True)
class Summary:
    """Counts over audited groups (the measurement's numbers)."""

    by_status: dict[str, int] = field(default_factory=lambda: dict.fromkeys(STATUSES, 0))
    copies_by_proof: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(rules.PROOF_KINDS, 0)
    )
    files_by_proof: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(rules.PROOF_KINDS, 0)
    )
    by_folder_relation: dict[str, int] = field(
        default_factory=lambda: {"same_folder": 0, "cross_folder": 0}
    )
    by_album_relation: dict[str, int] = field(
        default_factory=lambda: {"same_album": 0, "different_albums": 0}
    )
    removable_groups: int = 0
    removable_files: int = 0
    removable_bytes: int = 0
    removable_by_proof: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(rules.PROOF_KINDS, 0)
    )
    removable_by_folder_relation: dict[str, int] = field(
        default_factory=lambda: {"same_folder": 0, "cross_folder": 0}
    )
    carry_planned: int = 0
    carry_refused: int = 0
    # 0.7.68: carries held back as a compilation album, by reason.
    carry_held_compilation: int = 0
    carry_held_reasons: dict[str, int] = field(default_factory=dict)
    not_removable: dict[str, int] = field(default_factory=dict)
    keep_separate_reasons: dict[str, int] = field(default_factory=dict)
    unproven_reasons: dict[str, int] = field(default_factory=dict)
    kept_because: dict[str, int] = field(default_factory=dict)
    kept_location: dict[str, int] = field(default_factory=dict)
    # 0.7.66: the whole-album rule of each group, what happened to each whole album (counted
    # once) and to each copy the album rules decided.
    by_album_rule: dict[str, int] = field(default_factory=dict)
    album_decisions: dict[str, int] = field(default_factory=dict)
    album_copy_decisions: dict[str, int] = field(default_factory=dict)
    # 0.7.85: the copies kept and removed by format class (lossless, lossy) in copies groups.
    kept_by_format_class: dict[str, int] = field(
        default_factory=lambda: {"lossless": 0, "lossy": 0}
    )
    removable_by_format_class: dict[str, int] = field(
        default_factory=lambda: {"lossless": 0, "lossy": 0}
    )
    groups_keeping_both_classes: int = 0
    # 0.8.0: copies groups the album scope keeps (kept_by_album_scope): the
    # groups, the copies the scope keeps from removal and their bytes.
    kept_by_album_scope_groups: int = 0
    kept_by_album_scope_files: int = 0
    kept_by_album_scope_bytes: int = 0
    # 0.8.61: the files left out because they hold a video track (``video_tracks`` of the
    # comparison: the setting, the count, the first files), when the comparison read them.
    video_tracks: dict[str, Any] | None = None
    _albums_seen: set[str] = field(default_factory=set)
    _patterns: dict[str, PatternCount] = field(default_factory=dict)

    def add(self, item: GroupItem) -> None:
        self.by_status[item.status] = self.by_status.get(item.status, 0) + 1
        pattern = item.pattern()
        if pattern is not None:
            counts = self._patterns.setdefault(pattern, PatternCount())
            counts.groups += 1
            if item.removable:
                counts.removable_groups += 1
                counts.bytes_freed += sum(member.row.size_bytes for member in item.removed)
        if item.status == ALBUM_SCOPE_STATUS:
            self.kept_by_album_scope_groups += 1
            self.kept_by_album_scope_files += len(item.removed)
            self.kept_by_album_scope_bytes += sum(member.row.size_bytes for member in item.removed)
        if item.status == "copies":
            if item.album_rule is not None:
                rule = item.album_rule
                self.by_album_rule[rule] = self.by_album_rule.get(rule, 0) + 1
                for unit in item.album_units:
                    identity = str(unit.get("unit_id"))
                    if identity in self._albums_seen:
                        continue
                    self._albums_seen.add(identity)
                    code = str(unit.get("decision"))
                    self.album_decisions[code] = self.album_decisions.get(code, 0) + 1
                for member in item.members:
                    if member.album_decision is not None:
                        code = member.album_decision.code
                        self.album_copy_decisions[code] = self.album_copy_decisions.get(code, 0) + 1
            kind = cast(str, item.proof_kind)
            kept_classes = {
                rules.format_class(member.lossless)
                for member in item.kept_members
                if member.own_copy_of is None
            }
            for member in item.kept_members:
                self.kept_by_format_class[rules.format_class(member.lossless)] += 1
            if len(kept_classes) > 1:
                self.groups_keeping_both_classes += 1
            if item.removable:
                for member in item.removed:
                    self.removable_by_format_class[rules.format_class(member.lossless)] += 1
            self.copies_by_proof[kind] += 1
            self.files_by_proof[kind] += len(item.members)
            self.by_folder_relation[item.folder_relation] += 1
            self.by_album_relation[item.album_relation] += 1
            kept = item.kept
            if kept is not None and kept.ranked is not None:
                decided = kept.ranked.decided_by or "path"
                self.kept_because[decided] = self.kept_because.get(decided, 0) + 1
                self.kept_location[kept.ranked.location] = (
                    self.kept_location.get(kept.ranked.location, 0) + 1
                )
            for code in item.not_removable:
                self.not_removable[code] = self.not_removable.get(code, 0) + 1
            if item.carry is not None:
                if item.carry.get("refused"):
                    self.carry_refused += 1
                elif item.carry.get("held"):
                    self.carry_held_compilation += 1
                    held = str(item.carry.get("held_reason"))
                    self.carry_held_reasons[held] = self.carry_held_reasons.get(held, 0) + 1
                elif item.carry.get("enabled"):
                    self.carry_planned += 1
            if item.removable:
                self.removable_groups += 1
                self.removable_files += len(item.removed)
                self.removable_bytes += sum(member.row.size_bytes for member in item.removed)
                self.removable_by_proof[kind] += 1
                self.removable_by_folder_relation[item.folder_relation] += 1
        target = (
            self.keep_separate_reasons
            if item.status == "keep_separate"
            else self.unproven_reasons
            if item.status == "unproven"
            else None
        )
        if target is not None:
            for reason in item.reasons:
                code = str(reason.get("code"))
                target[code] = target.get(code, 0) + 1

    def state(self) -> dict[str, Any]:
        """0.8.61: every count so far as JSON values, for a paused comparison's checkpoint
        (:meth:`restore` takes it back)."""

        found: dict[str, Any] = {}
        for entry in fields(self):
            value = getattr(self, entry.name)
            if entry.name == "_albums_seen":
                value = sorted(value)
            elif entry.name == "_patterns":
                value = {
                    pattern: [count.groups, count.removable_groups, count.bytes_freed]
                    for pattern, count in value.items()
                }
            found[entry.name] = value
        return found

    def restore(self, state: Mapping[str, Any]) -> None:
        """Take back :meth:`state` (a field it does not name keeps its value)."""

        for entry in fields(self):
            if entry.name not in state:
                continue
            value = state[entry.name]
            if entry.name == "_albums_seen":
                value = {str(unit) for unit in value}
            elif entry.name == "_patterns":
                value = {
                    str(pattern): PatternCount(
                        groups=int(counts[0]),
                        removable_groups=int(counts[1]),
                        bytes_freed=int(counts[2]),
                    )
                    for pattern, counts in value.items()
                }
            elif isinstance(value, dict):
                value = dict(value)
            setattr(self, entry.name, value)

    def document(self) -> dict[str, Any]:
        return {
            "by_status": self.by_status,
            "patterns": [
                self._patterns.get(pattern.id, PatternCount()).document(pattern)
                for pattern in PATTERNS
            ],
            "copies_by_proof": self.copies_by_proof,
            "files_by_proof": self.files_by_proof,
            "by_folder_relation": self.by_folder_relation,
            "by_album_relation": self.by_album_relation,
            "removable_groups": self.removable_groups,
            "removable_files": self.removable_files,
            "removable_bytes": self.removable_bytes,
            "removable_gb": round(self.removable_bytes / 1e9, 3),
            "removable_by_proof": self.removable_by_proof,
            "removable_by_folder_relation": self.removable_by_folder_relation,
            "carry_planned": self.carry_planned,
            "carry_refused": self.carry_refused,
            "carry_held_compilation": self.carry_held_compilation,
            "carry_held_reasons": dict(sorted(self.carry_held_reasons.items())),
            "not_removable": dict(sorted(self.not_removable.items())),
            "keep_separate_reasons": dict(sorted(self.keep_separate_reasons.items())),
            "unproven_reasons": dict(sorted(self.unproven_reasons.items())),
            "kept_because": dict(sorted(self.kept_because.items())),
            "kept_location": dict(sorted(self.kept_location.items())),
            "by_album_rule": dict(sorted(self.by_album_rule.items())),
            "album_decisions": dict(sorted(self.album_decisions.items())),
            "album_copy_decisions": dict(sorted(self.album_copy_decisions.items())),
            "kept_by_format_class": dict(self.kept_by_format_class),
            "removable_by_format_class": dict(self.removable_by_format_class),
            "groups_keeping_both_classes": self.groups_keeping_both_classes,
            # 0.8.0.
            "kept_by_album_scope": {
                "groups": self.kept_by_album_scope_groups,
                "files": self.kept_by_album_scope_files,
                "bytes": self.kept_by_album_scope_bytes,
            },
            "removable_line": (
                f"{self.removable_groups:,} group(s) can be removed ({self.removable_files:,} "
                f"file(s)); {self.kept_by_album_scope_groups:,} group(s) on different albums "
                "are kept by the album scope"
            ),
            # 0.8.61: None when the comparison did not read the library (a removal plan).
            "video_tracks": None if self.video_tracks is None else dict(self.video_tracks),
        }


def summarize(items: Iterable[GroupItem]) -> dict[str, Any]:
    summary = Summary()
    for item in items:
        summary.add(item)
    return summary.document()


def restricted_to(items: Sequence[GroupItem], statuses: Sequence[str]) -> list[GroupItem]:
    wanted = set(statuses)
    return [item for item in items if item.status in wanted]


def with_member_paths(
    clusters: Sequence[list[CopyRow]], paths: Sequence[Path]
) -> list[list[CopyRow]]:
    """The clusters holding any of ``paths``."""

    wanted = {normalize_path(path) for path in paths}
    return [
        cluster
        for cluster in clusters
        if any(normalize_path(Path(row.path)) in wanted for row in cluster)
    ]


__all__ = [
    "ALBUM_SCOPE_STATUS",
    "AUDIT_INTEGRITY_MEMORY",
    "CARRIED_FIELDS",
    "DEFAULT_AUDIT_LIMIT",
    "DEFAULT_ITEM_STATUSES",
    "DUPLICATE_CARRY_PROVIDER",
    "INTEGRITY_MEMORY_LIMIT",
    "MAX_AUDIT_LIMIT",
    "MAX_CLUSTER_MEMBERS",
    "REASON_MESSAGES",
    "STATUSES",
    "STATUS_MESSAGES",
    "Approval",
    "AuditRun",
    "AuditSettings",
    "CopyRow",
    "DuplicateCopiesAuditor",
    "FileReader",
    "FolderIndex",
    "GroupItem",
    "HashBudget",
    "IntegrityCheck",
    "IntegrityMemory",
    "Member",
    "PrintAgreement",
    "Signature",
    "Summary",
    "TagHistory",
    "TagInfo",
    "apply_album_scope",
    "candidate_clusters",
    "file_identity",
    "load_rows",
    "print_agreement",
    "restricted_to",
    "run_audit",
    "summarize",
    "with_member_paths",
]
