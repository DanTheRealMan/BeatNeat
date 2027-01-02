"""What the Activity workspace lists (0.8.9, Activity and Tools): one row per thing you did.

The journals record each thing the user did as many events. A Review Apply of three tracks is,
for example, three approval decisions, 27 file-transaction events (nine verified steps per file:
intent, prepared, promotion intent, target promoted, source removal intent, filesystem
committed, projection intent, projection updated, committed) and five batch events. History
showed them across seven tabs; Activity folds them into the single thing the user did. The
grouping, newest first:

1. **By transaction.** Every journal operation (its ``operation_id``) is one unit; its events are
   the row's journal steps ("Journal: 27 verified steps").
2. **By batch.** A batch transaction's member file writes (its intent's
   ``member_operation_ids``) are the batch's row; they are never rows of their own.
3. **By run.** Single-file writes of one kind *and one source* (Review, Full Auto, a tool) less
   than ten minutes apart fold into one row (Home's rule, ``home_overview.recent_changes``, plus
   the source). The source is the decision that authorized the write (the manifest's
   ``decision_id``): a tool's decisions (artist names, credits, release IDs, comment frames)
   name the tool, ``full_auto`` decisions name Full Auto. A Full Auto run's workflow outcome and
   the writes inside it are one row.
4. **By decision group.** Consecutive Review decisions of one kind less than ten minutes apart
   are one row ("Approved 3 proposals"). Decisions a tool or Full Auto recorded for its own
   write are part of that write, not rows; approvals an Apply used within two minutes ("Approve
   and apply now") are part of that Apply's row.
5. Scans (one row per scan job), workflow outcomes that wrote nothing (a Plex sync, an
   identification run, an Apply that was refused), conversions to FLAC, final-frame repairs,
   Plex artist and album repairs and artist-name unifications each read as one row per
   operation, the conversions and repairs folded by run. 0.8.59: an Audio leveling or Format
   conversion run (the format conversion journal) is one row too, stopped when it failed or was
   interrupted.

Home's Recent activity (0.8.59, ``read_home_activity``) lists the same rows without the
decisions, the scans and the reads: one row per run, newest first.

A row says what it did in a plain sentence with its count, one line of what it touched and what
was verified, its time (UTC here; the desktop shows local time), and what it offers: Undo for a
write the existing Undo can reverse, Revoke for approvals not applied yet (``review.unapprove``),
Resume for an interrupted scan. ``read_activity_detail`` reads a row's tracks and journal steps;
0.8.37 (part LE): each written track also says what its write replaced, old -> new, from the
write's journal (``field_changes``).

Everything here reads, bounded: at most ``MAX_HEAD_LIMIT`` heads of each undoable journal, the
newest ``DECISION_LIMIT`` decisions, 200 scans and 1,000 workflow events. Nothing writes. The
automation operations ``history.activity`` and ``history.activity.detail`` return the same rows.
A caller can pass a ``profile`` dictionary to learn what a read cost: the seconds of each phase
(``seconds.<phase>``) and how many journal heads, decisions and facts it read
(``count.<name>``); ``scripts/measure_activity.py`` prints them.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import chain
from pathlib import Path, PureWindowsPath
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, Literal
from weakref import WeakKeyDictionary

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.activity_names import PLEX_ARTIST_RUN
from beatneat.application.album_cover_plan import AlbumCoverPlan
from beatneat.application.album_cover_transactions import album_cover_store
from beatneat.application.apply_failure_text import is_plain_failure
from beatneat.application.artist_image_transactions import ArtistFolderPlan, artist_image_store
from beatneat.application.artist_plex_posters import ArtistPlexPlan
from beatneat.application.companion_files import SHARED_COMPANION_UNDO_NOTE, CompanionFileError
from beatneat.application.folder_rest import FolderRestService
from beatneat.application.home_overview import (
    BATCH_GAP,
    RecentChange,
    goes_on,
    plural,
    recent_changes,
    undo_operation_for,
)
from beatneat.application.maintenance_activity import INTERRUPTED_MAINTENANCE, MAINTENANCE_SCOPE
from beatneat.application.moved_undos import detail_without_moved_undos, without_moved_undos
from beatneat.application.moved_undos import reason as moved_undo_reason
from beatneat.application.playlist_addition_words import (
    ENGLISH,
    addition_words,
    place_name,
    song_lines,
)
from beatneat.application.playlist_versions import KEPT_TITLE, KEPT_UNDO_TITLE
from beatneat.application.playlists_left import (
    NAME_KEPT,
    NAMES_KEPT,
    PLAYLISTS_LEFT,
    PlaylistLeft,
    playlists_left_from,
)
from beatneat.application.plex_activity import NO_UNDO, is_update, reached_plex
from beatneat.application.plex_nfo_planning import PlexNfoPlan
from beatneat.application.plex_nfo_transactions import active_backup_path
from beatneat.application.program_activity import (
    FILE_PROGRAMS,
    PROGRAM_SOURCES,
    PROGRAM_UNDO_OPERATIONS,
    AddedSongs,
    ProgramChange,
    clear_program_cache,
    read_program_changes,
)
from beatneat.application.review_tag_history import recorded
from beatneat.application.scan_service import ROOT_UNAVAILABLE
from beatneat.application.sound_activity import BY_WORKSHOP, sound_steps, sound_words
from beatneat.application.split_activity import (
    BY_SPLIT,
    SPLIT_ALBUM,
    SPLIT_UNDO_OPERATION,
    SPLIT_WAITS,
    big_file,
    is_split,
    split_words,
)
from beatneat.application.tool_run_activity import KIND as TOOL_RUN_KIND
from beatneat.application.tool_run_activity import (
    is_summary,
    left_out_tracks,
    summary_line,
)
from beatneat.application.unfinished_carries import CARRY_UNFINISHED_TEXT, unfinished_restores
from beatneat.db.activity_repository import (
    ActivityRepository,
    DecisionRow,
    FileWriteFacts,
    JournalStep,
    StepJournal,
    StoppedReviewBatch,
    plain_word,
)
from beatneat.db.activity_search import PastWrite, rename_paths, song_index
from beatneat.db.album_cover_groups import AlbumCoverGroups
from beatneat.db.artist_name_repository import ArtistNameEventStore
from beatneat.db.bulk_write_runs import (
    FILL_HISTORY,
    FILL_RETAINED,
    MOOD_FILL,
    TEMPO_KEY_FILL,
    BulkWriteRuns,
    FillGroup,
)
from beatneat.db.file_transaction_repository import TAG_BEFORE_STATE_KEY
from beatneat.db.home_overview_repository import (
    MAX_JOURNAL_HEADS,
    HomeOverviewRepository,
    JournalHead,
)
from beatneat.db.inbox_repository import InboxRepository, step_operations
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.playlist_additions import Additions
from beatneat.db.playlist_versions import KeptPlaylist, kept_copies, kept_names
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore
from beatneat.db.plex_artist_repair_repository import (
    PlexArtistRepairEventStore,
    PlexArtistRepairOperation,
)
from beatneat.db.plex_fields import FieldCopy, available
from beatneat.db.plex_fields import preview as field_preview
from beatneat.db.plex_nfo_repository import PlexNfoEvent, PlexNfoEventStore
from beatneat.db.repositories import ScanJobRepository
from beatneat.db.sidecar_settlements import PENDING as SETTLEMENT_PENDING
from beatneat.db.sidecar_settlements import SettlementStore
from beatneat.db.undo_eligibility import COMMITTED_APPLY_EVENTS
from beatneat.db.workflow_activity_repository import (
    WorkflowActivityEvent,
    WorkflowActivityEventStore,
)
from beatneat.domain.identification import (
    ARTIST_NAMES_PROVIDER,
    COMMENT_FRAMES_PROVIDER,
    CREDITS_PROVIDER,
    DUPLICATE_COPIES_PROVIDER,
    GENRE_REPAIR_PROVIDER,
    INBOX_WRITE_PROVIDER,
    RELEASE_IDS_PROVIDER,
    TAG_EDITOR_WRITE_PROVIDER,
    TRANSACTION_ONLY_PROVIDERS,
)
from beatneat.messages import Message
from beatneat.ui.messages_tools_plex import PLEX_PLAYLISTS_SONGS

if TYPE_CHECKING:
    from beatneat.application.playlist_catch_up import CatchUpState
    from beatneat.automation.repair_owners import Stands
    from beatneat.db.format_conversion_repository import FileInRun
    from beatneat.db.plex_repair_journal import JournalEntry
    from beatneat.db.trim_runs import TrimmedSong, TrimRun

ActivityFilter = Literal[
    "everything", "file_changes", "decisions", "duplicates", "plex", "tools", "scans"
]
# The filter row, in its order: (key, label).
ACTIVITY_FILTERS: Final[tuple[tuple[ActivityFilter, str], ...]] = (
    ("everything", "Everything"),
    ("file_changes", "File changes"),
    ("decisions", "Decisions"),
    ("duplicates", "Duplicates"),
    ("plex", "Plex"),
    ("tools", "Tools"),
    ("scans", "Scans"),
)
FILTER_KEYS: Final = frozenset(key for key, _label in ACTIVITY_FILTERS)
# The kind of a row, for its glyph: a write (amber in the desktop), a decision, a scan or read,
# duplicates, Plex, a tool, or something that stopped.
RowKind = Literal["write", "decision", "read", "duplicates", "plex", "tool", "stopped"]
RowOutcome = Literal["done", "undone", "failed", "stopped", "interrupted", "running"]

DEFAULT_ACTIVITY_LIMIT: Final = 200
MAX_ACTIVITY_LIMIT: Final = 1000
DECISION_LIMIT: Final = 2000
SCAN_LIMIT: Final = 200
WORKFLOW_LIMIT: Final = 1000
TOOL_JOURNAL_LIMIT: Final = 200
# A search reads batch members' facts (their search words) newest batch first until it has read
# this many; older batches are searched by their title and source alone.
MEMBER_FACT_LIMIT: Final = 20_000
# Approvals an Apply used this soon after the last of them were "Approve and apply now".
APPLIED_RIGHT_AFTER: Final = timedelta(minutes=2)
# A committed file write's facts never change (its terminal event is final), so a process keeps
# them per database engine: the desktop reads Activity again after every job and the automation
# server serves many reads, and reading a batch's members' manifests is most of a cold read.
FACT_CACHE_LIMIT: Final = 100_000
_FACT_CACHE_LOCK: Final = Lock()
_FACT_CACHE: Final[WeakKeyDictionary[Any, dict[str, FileWriteFacts]]] = WeakKeyDictionary()
# A batch member's source and target alone (a page read without a search), the same way.
_PATH_CACHE: Final[WeakKeyDictionary[Any, dict[str, tuple[str | None, str | None]]]] = (
    WeakKeyDictionary()
)
# 0.9.1: the rows of the trims, each with the number of its run's newest event (a trim of one song:
# its entry's id). A trim can have hundreds of songs, and most never change again.
_TRIM_CACHE: Final[WeakKeyDictionary[Any, dict[str, tuple[int, ActivityEntry | str]]]] = (
    WeakKeyDictionary()
)
MAX_HEAD_LIMIT: Final = MAX_JOURNAL_HEADS

# The decision providers that name a tool (their writes are the tool's), and each tool's name.
LETTER_REPAIR: Final = "review.letters"
TOOL_SOURCES: Final[dict[str, str]] = {
    LETTER_REPAIR: "Review",
    ARTIST_NAMES_PROVIDER: "Artist names tool",
    CREDITS_PROVIDER: "Credits tool",
    RELEASE_IDS_PROVIDER: "Release IDs tool",
    COMMENT_FRAMES_PROVIDER: "Comment frames tool",
    DUPLICATE_COPIES_PROVIDER: "Duplicates",
    GENRE_REPAIR_PROVIDER: "Genres tool",
    # 0.8.58: a tag edit (and a spreadsheet import) is one row with the tag editor's one Undo,
    # every chunk of a large edit included.
    TAG_EDITOR_WRITE_PROVIDER: "Tag editor",
    # 0.9.10: one Apply of these tools is one run, whose files are chunks of their own.
    MOOD_FILL: "Mood tool",
    TEMPO_KEY_FILL: "BPM and key tool",
}
# The source of the writes of such a run, by the run's provider.
_FILE_RUN_SOURCES: Final[dict[str, str]] = {
    FILL_RETAINED: TAG_EDITOR_WRITE_PROVIDER,
    FILL_HISTORY: TAG_EDITOR_WRITE_PROVIDER,
    MOOD_FILL: MOOD_FILL,
    TEMPO_KEY_FILL: TEMPO_KEY_FILL,
}
# The automation Undo of a tool's write, by its source; it takes the row's one transaction (the
# artist-name Undo takes its unification's operation instead, ``tool_operation_id``).
SETTLEMENT_PREVIEW: Final = "history.sidecar_settlement.preview"
SETTLEMENT_EXECUTE: Final = "history.sidecar_settlement.execute"
SETTLEMENT_UNDO: Final = "history.sidecar_settlement.undo"
# 0.9.9: the changes whose Undo was only on the page that made them. The sources of the first two:
# their journal, and a rename by Files named as another format.
COVERS: Final = "artwork"
FORMAT_RENAME: Final = "format_rename"
# 0.9.10: what Activity calls such a run, the name of the tool.
PLEX_ARTIST_TOOL: Final = "Plex artist items"
COVER_UNDO: Final = "artwork.undo"
FOLDER_IMAGE_UNDO: Final = "library.folder_art.restore"
PLEX_ARTIST_UNDO: Final = "plex.artists.repair.undo"
TOOL_UNDO_OPERATIONS: Final[dict[str, str]] = {
    LETTER_REPAIR: "library.tags.undo",
    "sidecar_settlement": SETTLEMENT_UNDO,
    ARTIST_NAMES_PROVIDER: "library.artist_names.unify.undo",
    CREDITS_PROVIDER: "library.credits.repair.undo",
    RELEASE_IDS_PROVIDER: "library.release_ids.repair.undo",
    COMMENT_FRAMES_PROVIDER: "library.comment_frames.repair.undo",
    GENRE_REPAIR_PROVIDER: "library.genres.repair.undo",
    TAG_EDITOR_WRITE_PROVIDER: "library.tags.undo",
    # These two take the run (``run_id``).
    MOOD_FILL: "library.mood.batch.undo",
    TEMPO_KEY_FILL: "library.tempo_key.batch.undo",
    "lossless_conversion": "library.convert_lossless.undo",
    "audio_repair": "audio.repair.undo",
    # 0.8.x (part D): the duration header, FLAC and backup-copy repairs (one entry each).
    "lossless_audio_repair": "audio.lossless_repairs.undo",
    # 0.9.1: a trim of several songs (its run, ``run_id``).
    "audio_trim_run": "audio.trim.undo",
    "plex_nfo": "plex.nfo.undo",
    "album_cover_file": "media_servers.kodi.album_covers.undo",
    "album_cover_group": "media_servers.kodi.album_covers.group.undo.preview",
    "artist_image": "artwork.artist_images.undo",
    # 0.8.64: a catch-up of playlists that still named a moved song's old place.
    "playlist_catch_up": "library.playlists.catch_up.undo",
    "playlist_addition": "playlists.songs.add.undo.preview",
    COVERS: COVER_UNDO,
    FORMAT_RENAME: "library.content_mismatch.rename.undo",
    "plex_sync": "plex.sync.undo",
    "plex_artist_repair": PLEX_ARTIST_UNDO,
    "folder_art": FOLDER_IMAGE_UNDO,
    # 0.9.13: all songs of an album that was split (its run, ``run_id``).
    SPLIT_ALBUM: SPLIT_UNDO_OPERATION,
    # 0.9.9: what changed another program, or only BeatNeat's own Library.
    **PROGRAM_UNDO_OPERATIONS,
}
# 0.8.x (part D): each lossless repair's Activity words (done, undone, stopped).
_LOSSLESS_REPAIR_TITLES: Final[dict[str, tuple[str, str, str]]] = {
    "duration_header": (
        "Repaired a duration header",
        "Undid a duration header repair",
        "Duration header repair stopped",
    ),
    "flac_rebuild": ("Repaired a FLAC file", "Undid a FLAC repair", "FLAC repair stopped"),
    "hidden_songs": (
        "Removed the Hidden mark",
        "Put the Hidden mark back",
        "Hidden song repair stopped",
    ),
    "backup_replacement": (
        "Took a file's audio from a backup copy",
        "Undid audio taken from a backup copy",
        "Audio from a backup copy stopped",
    ),
    # 0.8.63: the media-data size an MP4 file's container declares, corrected.
    "mp4_container": (
        "Repaired an MP4 container",
        "Undid an MP4 container repair",
        "MP4 container repair stopped",
    ),
    # 0.9.1: silence or another song's audio cut off a song's start or end.
    "edge_trim": (
        "Trimmed a song's start or end",
        "Undid the trim of a song",
        "Trim of a song stopped",
    ),
}
_MANUAL_MP3_TITLES: Final[dict[str, tuple[str, str, str]]] = {
    "remove_zero_gaps": (
        "Removed zero bytes from an MP3",
        "Restored zero bytes in an MP3",
        "Removal of zero bytes from an MP3 stopped",
    ),
    "drop_leading_frame": (
        "Removed an unplayed first MP3 frame",
        "Restored an unplayed first MP3 frame",
        "Removal of the first MP3 frame stopped",
    ),
    "replace_vbri": (
        "Replaced a damaged VBRI header",
        "Restored a damaged VBRI header",
        "VBRI header replacement stopped",
    ),
}
_TOOL_TITLES: Final[dict[str, tuple[str, str]]] = {
    LETTER_REPAIR: ("Garbled letters repaired", "Garbled letter repair undone"),
    # source -> (Apply title verb phrase, Undo title verb phrase); {n} is the counted noun.
    ARTIST_NAMES_PROVIDER: ("Unified artist names in {n}", "Restored artist names in {n}"),
    CREDITS_PROVIDER: ("Repaired credits in {n}", "Restored credits in {n}"),
    RELEASE_IDS_PROVIDER: ("Repaired release IDs in {n}", "Restored release IDs in {n}"),
    COMMENT_FRAMES_PROVIDER: ("Removed copied comments from {n}", "Restored comments in {n}"),
    GENRE_REPAIR_PROVIDER: ("Repaired genres in {n}", "Restored the former genres in {n}"),
    TAG_EDITOR_WRITE_PROVIDER: ("Edited tags in {n}", "Restored tags in {n}"),
    MOOD_FILL: ("Wrote mood tags to {n}", "Restored mood tags in {n}"),
    TEMPO_KEY_FILL: ("Wrote BPM and key tags to {n}", "Restored BPM and key tags in {n}"),
}


@dataclass(frozen=True, slots=True)
class FieldChange:
    """One tag a write changed (0.8.37, part LE): its name, the value the file had before (from
    the write's journal, ``tag_before_state``) and the value written; ``None`` is no value."""

    field: str
    label: str
    before: str | None
    after: str | None

    def text(self) -> str:
        return f"{self.label}: {_shown(self.before)} → {_shown(self.after)}"


# Keep the parts of generated captions for the desktop. Search and automation continue
# to use the original title and detail, including journal messages supplied by a job.
@dataclass(frozen=True, slots=True)
class TagWriteDescription:
    undo: bool
    album: str | None
    moved_to: str | None
    renamed_to: str | None


@dataclass(frozen=True, slots=True)
class ScanDescription:
    status: str
    completed: int
    errors: int
    selected_files: bool
    unavailable_folders: bool = False


@dataclass(frozen=True, slots=True)
class DecisionDescription:
    decision: str
    applied: int
    albums: tuple[str | None, ...]


@dataclass(frozen=True, slots=True)
class WriteDescription:
    moved: int
    unified_artist: str | None
    already_back: int = 0
    group_unavailable: bool = False
    release_fill: bool = False
    # 0.9.10: older transactions of the same group were not read.
    at_least: bool = False
    # 0.9.10: a restore broke off before its kept copy gave everything back.
    carry_unfinished: bool = False


@dataclass(frozen=True, slots=True)
class WorkflowDescription:
    state: str
    name: str
    synced: bool
    written: int | None = None
    # Of the artists a Plex repair changed: how many its Undo has put back.
    already_back: int = 0
    field_copies: tuple[FieldCopy, ...] = ()
    fields_back: bool = False
    fields_unverified: bool = False


@dataclass(frozen=True, slots=True)
class InterruptedReviewDescription:
    operation: str
    before_write: bool


@dataclass(frozen=True, slots=True)
class PictureSelectionDescription:
    undone: int


@dataclass(frozen=True, slots=True)
class RepairCleanupDescription:
    restored: bool


@dataclass(frozen=True, slots=True)
class TrimDescription:
    trimmed: int
    undone: int
    still_open: int


@dataclass(frozen=True, slots=True)
class ActivityTrack:
    """One track a row touched: its title and what was done to it."""

    title: str
    detail: str
    path: str | None = None
    # 0.8.37 (part LE): the tags a write changed, old -> new (a row's details only).
    changes: tuple[FieldChange, ...] = ()
    tag_write: TagWriteDescription | None = field(default=None, compare=False)
    kept_path: str | None = None
    current_name: str | None = None
    kept_name: str | None = None
    operation: str = ""
    destination: str | None = None
    original_path: str | None = None
    replacement: str | None = None
    plays_to: str | None = None
    # 0.9.13: a song that was to go to a playlist, and what became of it.
    addition: tuple[AddedSongs, Message] | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class ActivityLink:
    """An operation in the other row, and the original removal IDs it describes."""

    operation: str
    at: datetime
    copies: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ActivityChunk:
    """One chunk of a bulk tool's chunked run (0.8.23): its transaction, how many files
    it wrote, and the Undo of that chunk alone.

    0.8.59: also one file of an Audio leveling or Format conversion run (a row's details,
    ``ActivityDetail.undo_items``), named by ``title`` (its file name), whose Undo is that
    tool's own Undo of the one file."""

    operation_id: str
    count: int
    undo_operation: str = "review.bulk_undo"
    undone: bool = False
    title: str = ""
    # 0.8.61 (part repair-on-apply): the Undo of a tag change together with the repairs Apply
    # ran before it (tags first, then each repair through its own Undo).
    with_repairs: bool = False
    # For separate Review writes in a group, only this song belongs in the confirmation.
    review_path: str | None = None
    album_parent: str | None = None


@dataclass(frozen=True, slots=True)
class ActivityEntry:
    """One row of Activity: one thing the user did."""

    key: str
    kind: RowKind
    filters: tuple[str, ...]
    title: str
    detail: str
    # The newest and the oldest moment of the row (UTC).
    at: datetime
    first_at: datetime
    outcome: RowOutcome = "done"
    # The journal its transactions are in ("decisions", "scan", "workflow" or a tool journal
    # otherwise) and its operations (transactions, decisions, the scan job...), newest first.
    journal: str = ""
    operation_ids: tuple[str, ...] = ()
    count: int = 1
    writes_files: bool = False
    # 0.9.10: some of its files failed, went back since or are not done: no "Verified" for the row.
    in_part: bool = False
    # Where a write came from ("review", "full_auto", a tool's provider).
    source: str = ""
    # Words a search matches (titles, artists, albums, folders), lower-cased.
    search_text: str = ""
    song_names: tuple[str, ...] = ()
    # A search decorates the same receipt. It never changes its identity or Undo scope.
    matched_query: str = field(default="", compare=False)
    match: ActivityTrack | None = field(default=None, compare=False)
    links: tuple[ActivityLink, ...] = ()
    detail_offset: int = 0
    related_steps: tuple[tuple[StepJournal, str], ...] = ()
    refreshes: tuple[ActivityTrack, ...] = ()
    duplicate_run: str = ""
    # What the row offers.
    undo_operation: str | None = None
    undo_operation_id: str | None = None
    # 0.9.9: what the Undo of a row of several changes takes, newest first: covers, each undone on
    # its own, or the artists of one Plex repair. What is back already is not among them.
    undo_parts: tuple[ActivityChunk, ...] = ()
    excluded_covers: tuple[ActivityChunk, ...] = ()
    image_restores: tuple[tuple[str, str], ...] = ()
    revoke_paths: tuple[str, ...] = ()
    scan_job_id: str | None = None
    # The Home row it was folded from (the desktop's Undo routes take it).
    change: RecentChange | None = field(default=None, compare=False)
    # Up to a few tracks known without the detail read (a one-file row, a decision group).
    tracks: tuple[ActivityTrack, ...] = ()
    # 0.8.23: a bulk tool's chunked run is one row; its chunks, oldest first, each with
    # its own Undo in the row's details (for a run stopped part-way).
    chunks: tuple[ActivityChunk, ...] = ()
    # The file receipts folded into a Full Auto workflow row. Read album notes on demand.
    folded_file_operations: tuple[str, ...] = ()
    # A group of individual Review writes uses a digest of the ordered transaction IDs.
    # 0.8.65: a stopped Bulk Apply that kept files it wrote: its batch's operation id, for
    # "Undo everything this batch wrote" (``review.stopped_batch_undo.*``; its preview decides
    # what is left), and (0.8.65 review) why that is not offered now, None when it is.
    batch_undo_operation_id: str | None = None
    batch_undo_blocked: str | None = None
    # 0.9.13: where the music folder is now that these files were in. Their Undo is bound to the
    # old place, so there is none any more (``application/moved_undos``), or not for all of them.
    undo_moved_to: str | None = None
    undo_moved_in_part: bool = False
    # 0.9.10: ``count`` is what was read of a longer group. Undo takes back only that part; the
    # older ones are in All journal entries.
    at_least: bool = False
    review_history: bool = False
    # What an Apply in parts left as it was: playlists, and songs that kept their name.
    run_left: tuple[ActivityTrack, ...] = ()
    inbox_parts: tuple[ActivityEntry, ...] = ()
    description: (
        ScanDescription
        | DecisionDescription
        | WriteDescription
        | WorkflowDescription
        | InterruptedReviewDescription
        | PictureSelectionDescription
        | RepairCleanupDescription
        | TrimDescription
        | ProgramChange
        | None
    ) = field(default=None, compare=False)

    @property
    def undo_count(self) -> int:
        """How many of its changes or files the row's Undo still takes back. 0.9.10: none when
        everything is back, and none for a row without an Undo, such as a scan."""

        return self.undo_asked if self._has_undo else 0

    @property
    def undo_targets(self) -> int:
        """Files in a cover confirmation. Each version still needs its own Undo operation."""
        if self.undo_operation == COVER_UNDO and self.undo_parts:
            paths = {_path_key(part.title) for part in self.undo_parts if part.title}
            return len(paths) + sum(not part.title for part in self.undo_parts)
        return self.undo_asked

    @property
    def undo_asked(self) -> int:
        """How many the question of an Undo names, once an Undo is offered: also for one part of
        a run that stopped, which as a whole has none."""

        if self.undo_parts:
            return sum(part.count for part in self.undo_parts)
        facts = self.description
        back = facts.already_back if isinstance(facts, WriteDescription) else 0
        return max(1, self.count - back)

    @property
    def _has_undo(self) -> bool:
        if self.batch_undo_operation_id:  # also a Bulk Apply that stopped part-way
            return self.batch_undo_blocked is None
        change = self.change
        return self.undo_applies and (
            bool(self.undo_parts)
            or self.undo_operation is not None
            or any(not chunk.undone for chunk in self.chunks)
            # Removed files go back through the window's own Undo.
            or (change is not None and change.journal == "recovery" and not change.is_undo)
        )

    @property
    def undo_applies(self) -> bool:
        """Whether the row's Undo goes with how it ended. 0.9.1: a repair that is still open, or
        whose Undo was refused, can be undone although it stopped. 0.9.9: so can the artists that a
        Plex repair changed before it stopped."""

        if self.undo_moved_to is not None and not self.undo_moved_in_part:
            return False
        if self.source == "full_auto" and self.undo_operation == "review.bulk_undo":
            return self.outcome != "undone"
        if self.undo_operation == PLEX_ARTIST_UNDO:
            return self.outcome != "undone"
        return self.outcome not in {"undone", "failed", "stopped"} or (
            self.outcome == "failed"
            and self.source == "lossless_audio_repair"
            and self.undo_operation is not None
        )

    def matches(self, query: str) -> bool:
        words = [word for word in query.casefold().split() if word]
        if self.matched_query and words == self.matched_query.casefold().split():
            return True
        haystack = f"{self.title} {self.detail} {self.search_text}".casefold()
        return all(word in haystack for word in words)

    def in_filter(self, key: str) -> bool:
        return key == "everything" or key in self.filters


@dataclass(frozen=True, slots=True)
class ActivityFeed:
    """One read of Activity."""

    entries: tuple[ActivityEntry, ...]
    read_at: datetime
    # Unpaged reads reached the requested limit, or a paged read hit a journal cutoff.
    truncated: bool = False
    total: int | None = None
    offset: int = 0


@dataclass(frozen=True, slots=True)
class RecycledFile:
    """A file the Windows Recycle Bin received and how to identify it there."""

    path: str
    removed_at: datetime
    batch: str


@dataclass(frozen=True, slots=True)
class ActivityDetail:
    """A row's tracks and the verified steps of its journal."""

    key: str
    tracks: tuple[ActivityTrack, ...]
    steps: tuple[JournalStep, ...]
    recycled_files: tuple[RecycledFile, ...] = ()
    # 0.8.59: the files of an Audio leveling or Format conversion run that their tool's own
    # Undo can restore one at a time (``format_conversion_undo_item``), oldest first.
    undo_items: tuple[ActivityChunk, ...] = ()
    # 0.9.10: how many files and steps there are when ``tracks`` and ``steps`` are the newest of
    # them only (0: all of them).
    track_count: int = 0
    step_count: int = 0
    track_offset: int = 0
    undo_albums: tuple[ActivityChunk, ...] = ()
    undo_unavailable: tuple[str, ...] = ()

    @property
    def verified_steps(self) -> int:
        return self.step_count or len(self.steps)


# 0.8.59: the journal of Audio leveling and Format conversion writes (``format_conversion_events``),
# and the existing Undo of one file of each, by the write's ``write_kind`` (leveling) or not.
FORMAT_CONVERSION_JOURNAL: Final = "format_conversion"
LEVELING_UNDO_OPERATION: Final = "library.leveling.undo"
# The key of a chunked run's row begins with this, and its run follows.
CHUNK_RUN_PREFIX: Final = "chunkrun"
# 0.9.1: the key of a trim of several songs begins with this, and its journal run follows.
TRIM_RUN_PREFIX: Final = "audio_trim"
CONVERSION_UNDO_OPERATION: Final = "library.convert_formats.undo"
# The journal states their Undo accepts (``FormatConversionTransactions.undo``), and the outcome
# key of a leveling album write still waiting for its recovery (refused until it is settled).
_CONVERSION_UNDOABLE: Final = frozenset({"COMMITTED", "UNDO_FAILED", "RECOVERY_REQUIRED"})
_ALBUM_RECOVERY_PENDING: Final = "leveling_album_compensation"


def format_conversion_undo_item(
    item: Any, *, held: frozenset[str] = frozenset(), waits: bool = False
) -> ActivityChunk | None:
    """One file of an Audio leveling or Format conversion run as a row detail's Undo item, or
    None when its tool's Undo cannot take it now. 0.9.13: a song of an album that was split has
    none either, as the row takes back the whole split.

    ``item`` is the file's journal entry (``db.plex_repair_journal.JournalEntry``). A leveling
    write (``write_kind`` ``audio_leveling``) is undone by ``library.leveling.undo``, any other
    by ``library.convert_formats.undo``; both take the one file's ``operation_id``. Their
    conditions: the write is committed (or it or its Undo stopped and may be tried again), it is not
    a leveling album write waiting for its recovery, and it is not in a leveling album the app
    stopped in the middle of (``held``: settled at the next start). 0.9.9: a file whose program
    ended in the middle (``waits``) has its Undo too. An undone file is listed as undone, without
    an Undo."""

    entry_id = str(getattr(item, "entry_id", "") or "")
    started = getattr(item, "started", None)
    outcome = getattr(item, "outcome", None)
    if not entry_id or not isinstance(started, Mapping) or is_split(started):
        return None
    leveling = started.get("write_kind") == "audio_leveling"
    operation = LEVELING_UNDO_OPERATION if leveling else CONVERSION_UNDO_OPERATION
    title = _file_name(str(getattr(item, "scope", "") or "")) or entry_id
    state = str(getattr(item, "state", "") or "")
    if state == "UNDONE":
        return ActivityChunk(entry_id, 1, operation, undone=True, title=title)
    if (
        not (state in _CONVERSION_UNDOABLE or (waits and state in {"STAGED", "UNDO_STARTED"}))
        or entry_id in held
        or (isinstance(outcome, Mapping) and outcome.get(_ALBUM_RECOVERY_PENDING) is not None)
        or not started.get("target")
    ):
        return None
    return ActivityChunk(entry_id, 1, operation, title=title)


def _format_conversion_detail(
    session_factory: sessionmaker[Session], entry: ActivityEntry
) -> ActivityDetail:
    """0.8.59: a leveling or conversion run's files, all of them, each with its tool's own Undo
    when that Undo can take it (``format_conversion_undo_item``). Read-only; an older database
    without the journal reads as no files."""

    from beatneat.db.audio_leveling_repository import AudioLevelingStore
    from beatneat.db.format_conversion_repository import (
        FORMAT_CONVERSION_SPEC,
        active_runs,
        without_replaced,
    )
    from beatneat.db.plex_repair_journal import RepairJournal

    try:
        journal = RepairJournal(session_factory, FORMAT_CONVERSION_SPEC)
        items = without_replaced(journal.run_entries(entry.key.partition(":")[2]))
        held = frozenset(
            operation
            for batch in AudioLevelingStore(session_factory).pending_albums()
            for operation in batch.operation_ids
        )
        active = active_runs(session_factory, {item.run_id for item in items})
    except Exception:  # an older database without the journal, or a moved file
        return ActivityDetail(entry.key, entry.tracks, ())
    items.sort(key=lambda found: (found.started_at, found.sequence))
    undo_items = tuple(
        chunk
        for found in items
        if (
            chunk := format_conversion_undo_item(
                found, held=held, waits=_conversion_waits(found, active)
            )
        )
        is not None
    )
    # The files listed with their Undo are not listed again as tracks; the others (stopped,
    # waiting for recovery) say what happened to them. 0.9.9: so does each one that is not settled,
    # with the full path of its original, also when it has its Undo.
    listed = {item.operation_id for item in undo_items}
    tracks = tuple(
        _conversion_track(found, active)
        for found in items
        if found.entry_id not in listed or _whole_sentence(found, active)
    )
    tracks += _playlists_left(
        each
        for found in items
        if found.state == "UNDONE"
        for each in playlists_left_from(found.outcome.get(PLAYLISTS_LEFT))
    )
    return ActivityDetail(entry.key, tracks if items else entry.tracks, (), undo_items=undo_items)


# Reading --------------------------------------------------------------------------------------


def read_activity(
    session_factory: sessionmaker[Session],
    *,
    limit: int = DEFAULT_ACTIVITY_LIMIT,
    offset: int | None = None,
    focus: Callable[[ActivityEntry], bool] | None = None,
    activity_filter: str = "everything",
    query: str | None = None,
    head_limit: int = MAX_HEAD_LIMIT,
    now: datetime | None = None,
    profile: dict[str, float] | None = None,
) -> ActivityFeed:
    """The newest ``limit`` Activity rows (after the filter and the search), newest first.

    Give an offset to count the matching rows in the bounded feed and return only the chosen
    page. A focus predicate opens the page containing its newest match. Everything and File
    changes resolve the sources of the page's batches, plus any that can fold into a Full Auto
    run anywhere in the feed for the exact count. Source-specific filters and searches may
    need more facts to decide matches.
    A caller omitting the offset receives the existing bounded list and truncation flag.
    """

    if isinstance(limit, bool) or not 1 <= limit <= MAX_ACTIVITY_LIMIT:
        raise ValueError(f"limit must be from 1 to {MAX_ACTIVITY_LIMIT}.")
    if offset is not None and (isinstance(offset, bool) or offset < 0):
        raise ValueError("Activity offset must be nonnegative.")
    if activity_filter not in FILTER_KEYS:
        raise ValueError(f"Unknown Activity filter: {activity_filter!r}.")
    if isinstance(head_limit, bool) or not 1 <= head_limit <= MAX_HEAD_LIMIT:
        raise ValueError(f"head_limit must be from 1 to {MAX_HEAD_LIMIT}.")
    laps = _Laps(profile)
    collected = _collect(
        session_factory, head_limit=head_limit, laps=laps, check_bounds=offset is not None
    )
    if activity_filter == "everything":
        with session_factory() as session:
            collected.inbox = _inbox_operations(session, head_limit)
    recent_hits: set[str] = set()
    older: list[PastWrite] = []
    older_count = 0
    if query and query.strip():
        index = song_index(session_factory)
        index.update(session_factory)
        current = {op for change in collected.changes for op in change.operation_ids}
        current.update(chain.from_iterable(collected.members.values()))
        recent_hits, older, older_count = index.search(
            query,
            current,
            duplicates=activity_filter == "duplicates",
            limit=(offset or 0) + limit,
            offset=0,
        )
        if activity_filter not in {"everything", "file_changes", "duplicates"}:
            older_count, older = 0, []
    if (
        offset is not None
        and focus is None
        and not query
        and activity_filter
        in {
            "everything",
            "file_changes",
        }
    ):
        wanted = _select_write_page(
            session_factory, collected, activity_filter, offset, limit, laps
        )
    else:
        wanted = _select(
            session_factory,
            collected,
            limit=limit,
            matches=lambda entry: (
                entry.in_filter(activity_filter)
                and (
                    not query
                    or entry.matches(query)
                    or not recent_hits.isdisjoint(entry.operation_ids)
                )
            ),
            # Tools and Duplicates membership depends on a batch's source.
            batches_match=activity_filter in {"everything", "file_changes", "tools", "duplicates"},
            search=tuple((query or "").casefold().split()),
            laps=laps,
            page_offset=offset,
            focus=focus,
        )
    count = len(wanted) + older_count
    if older:
        wanted.extend(_past_entries(session_factory, older, query or ""))
        # Stable merge: recent rows already tie by key and archive pages by family in SQL.
        wanted.sort(key=lambda e: e.at, reverse=True)
    start = 0 if offset is None else _activity_page_start(wanted, offset, limit, focus)
    laps.lap("rows", matching_rows=count)
    page = _undo_rows(session_factory, wanted[start : start + limit], collected)
    if query and query.strip():
        # Keep the full row for Undo. Only the displayed page needs the matching member.
        page = tuple(
            replace(
                row,
                matched_query=query,
                match=row.match
                or _song_hit(
                    row, query, collected.facts, collected.members, collected.paths, recent_hits
                ),
            )
            for row in page
        )
    return ActivityFeed(
        entries=page,
        read_at=now or datetime.now(UTC),
        truncated=count > limit if offset is None else collected.older_activity,
        total=None if offset is None else count,
        offset=start,
    )


def _song_hit(
    row: ActivityEntry,
    query: str,
    facts: Mapping[str, FileWriteFacts],
    members: Mapping[str, tuple[str, ...]],
    paths: Mapping[str, tuple[str | None, str | None]],
    indexed: set[str],
) -> ActivityTrack | None:
    """Require one receipt to account for all words. Row matches can span songs."""
    terms = query.casefold().split()

    def matches(*values: str | None) -> bool:
        text = " ".join(filter(None, values)).casefold()
        return all(term in text for term in terms)

    for track in row.tracks:
        if not track.path:
            continue
        if matches(
            track.title,
            track.path,
            track.original_path,
            track.current_name if row.journal == "artwork" else None,
        ):
            if track.original_path and matches(track.original_path):
                return replace(
                    track,
                    title=_file_name(track.original_path) or track.title,
                    path=track.original_path,
                )
            if track.current_name and row.journal == "artwork":
                return replace(track, title=track.current_name)
            return track
        if track.kept_path and matches(track.kept_path, track.kept_name, track.current_name):
            return replace(
                track,
                title=track.kept_name
                or track.current_name
                or _file_name(track.kept_path)
                or track.kept_path,
                path=track.kept_path,
            )
    operations = row.folded_file_operations or row.operation_ids
    if row.journal == "bulk":
        operations = tuple(member for op in operations for member in members.get(op, ()))
    for op in operations:
        fact = facts.get(op)
        source, target = (fact.source, fact.target) if fact else paths.get(op, (None, None))
        if not (target or source):
            continue
        if fact and matches(fact.title, fact.artist, fact.album, source, target):
            path = source if source and matches(source) else target or source
            return ActivityTrack(
                fact.title or _file_name(path) or str(path), "", path, operation=op
            )
        if op in indexed or matches(source, target):
            path = source if source and matches(source) else target or source
            return ActivityTrack(_file_name(path) or str(path), "", path, operation=op)
    return None


def _past_entries(
    factory: sessionmaker[Session], hits: Sequence[PastWrite], query: str = ""
) -> list[ActivityEntry]:
    """Older search hits have no authority to write, even when a path now exists again."""
    if not hits:
        return []
    index = song_index(factory)
    groups = [index.family(hit.operation) for hit in hits]
    with factory() as session:
        repository = ActivityRepository(session)
        facts = repository.file_write_facts(
            item.operation for group in groups for item in group if item.journal == "file"
        )
    result: list[ActivityEntry] = []
    for hit, group in zip(hits, groups, strict=True):
        if not group:
            continue
        item = group[0]
        heads = [
            JournalHead(
                part.journal,
                n,
                part.operation,
                None,
                part.kind,
                _aware(part.at),
                source=part.path,
                removal_batch=part.group if part.journal == "recovery" else None,
            )
            for n, part in enumerate(group)
        ]
        rows = recent_changes(heads, {}, limit=len(heads))
        if not rows:
            continue
        change = replace(
            rows[0],
            operation_ids=tuple(part.operation for part in group),
            count=len(group),
            source="review" if item.journal == "file" else item.journal,
        )
        entry = _change_entry(
            change,
            facts=facts,
            members={},
            targets={},
            unify={},
            removal_tracks=_removal_tracks(factory, [change]),
            other_songs=_other_songs(factory, heads),
        )
        result.append(
            replace(
                entry,
                key=f"archive:{item.operation}",
                match=_song_hit(entry, query, facts, {}, {}, {hit.operation}) if query else None,
                change=None,
                undo_operation=None,
                undo_operation_id=None,
            )
        )
    return result


def read_activity_detail(
    session_factory: sessionmaker[Session], entry: ActivityEntry
) -> ActivityDetail:
    """A row's tracks (title, what changed, the folder it moved to) and its journal steps."""

    return detail_without_moved_undos(session_factory, entry, _detail(session_factory, entry))


def _detail(session_factory: sessionmaker[Session], entry: ActivityEntry) -> ActivityDetail:
    if entry.inbox_parts:
        inbox_tracks: list[ActivityTrack] = []
        inbox_steps: list[JournalStep] = []
        for part in entry.inbox_parts:
            detail = _detail(session_factory, part)
            inbox_tracks.append(ActivityTrack(part.title, part.detail))
            inbox_tracks.extend(detail.tracks)
            inbox_steps.extend(detail.steps)
        return ActivityDetail(entry.key, tuple(inbox_tracks), tuple(inbox_steps))
    if entry.journal == "album_move_recovery":
        from beatneat.db.move_journal import MoveJournal

        op = entry.operation_ids[0]
        stored = MoveJournal(session_factory).load(op)
        if stored is None:
            return ActivityDetail(entry.key, (), ())
        plan = stored.document.get("plan")
        members = plan.get("members") if isinstance(plan, dict) else None
        tracks = tuple(
            ActivityTrack(Path(member["source"]).name, member["target"], member["source"])
            for member in (members if isinstance(members, list) else ())
            if isinstance(member, dict)
            and isinstance(member.get("source"), str)
            and isinstance(member.get("target"), str)
        )
        steps = tuple(
            JournalStep(
                "filename",
                op,
                event.event_index,
                event.phase,
                datetime.fromtimestamp(event.occurred_at / 1e9, UTC),
            )
            for event in stored.events
        )
        return ActivityDetail(entry.key, tracks, steps)
    if entry.source == "whole_rename" and entry.key.startswith("album_move:"):
        with session_factory() as session:
            op = entry.operation_ids[0]
            steps = tuple(
                JournalStep("filename", op, index, phase, datetime.fromtimestamp(at / 1e9, UTC))
                for index, phase, at in session.connection().exec_driver_sql(
                    "SELECT event_index,phase,occurred_at FROM album_move_events "
                    "WHERE operation_id=? ORDER BY event_index",
                    (op,),
                )
            )
            document = (
                session.connection()
                .exec_driver_sql(
                    "SELECT a.document FROM rename_batch_albums a JOIN rename_batch_receipts r "
                    "USING(preview_id,ordinal) WHERE r.operation_id=?",
                    (op,),
                )
                .scalar_one()
            )
            tracks = tuple(
                ActivityTrack(Path(song["source"]).name, song["target"], song["source"])
                for song in json.loads(document)["songs"]
                if song["status"] == "move"
            )
        return ActivityDetail(entry.key, tracks, steps)
    if entry.journal == FORMAT_CONVERSION_JOURNAL:
        return _format_conversion_detail(session_factory, entry)
    if isinstance(entry.description, ProgramChange) and entry.description.additions:
        return _addition_detail(session_factory, entry, entry.description)
    if entry.key.startswith(f"{TRIM_RUN_PREFIX}:"):
        return _trim_run_detail(session_factory, entry)
    if entry.journal in {"plex_nfo", "artist_image", "album_cover_file"}:
        if entry.journal == "album_cover_file":
            store = album_cover_store(session_factory)
            step_journal: StepJournal = "album_cover_file"
        elif entry.journal == "artist_image":
            store = artist_image_store(session_factory)
            step_journal = "artist_image"
        else:
            store = PlexNfoEventStore(session_factory)
            step_journal = "plex_nfo"
        family = "album_cover" if step_journal == "album_cover_file" else step_journal
        group = entry.source == "album_cover_group"
        events = (
            AlbumCoverGroups(session_factory).history(entry.key.partition(":")[2])
            if group
            else [event for op in entry.operation_ids for event in store.transaction(op)]
        )
        sidecar_steps = [
            JournalStep(
                step_journal,
                event.operation_id,
                event.event_index,
                event.phase,
                datetime.fromtimestamp(event.occurred_at, UTC),
            )
            for event in events
        ]
        sidecar_steps.extend(
            JournalStep(
                "sidecar_settlement",
                action.operation_id,
                action.event_index,
                action.phase,
                datetime.fromtimestamp(action.occurred_at, UTC),
            )
            for event in events
            if event.phase == "RECOVERY_REQUIRED"
            for action in SettlementStore(session_factory).for_parent(family, event.sequence)
        )
        if group:
            heads = {event.operation_id: event for event in events}
            pictures = tuple(
                ActivityChunk(
                    event.operation_id,
                    1,
                    TOOL_UNDO_OPERATIONS["album_cover_file"],
                    undone=event.phase == "UNDONE",
                    title=str(AlbumCoverPlan.deserialize(event.plan_document).target),
                )
                for event in heads.values()
                if event.phase in {"COMMITTED", "UNDO_ABORTED", "UNDONE"}
            )
            return ActivityDetail(
                entry.key, entry.tracks, tuple(sidecar_steps), undo_items=pictures
            )
        return ActivityDetail(entry.key, entry.tracks, tuple(sidecar_steps))

    prefix, _separator, run = entry.key.partition(":")
    if prefix == CHUNK_RUN_PREFIX and entry.journal == "file":
        return _fill_detail(session_factory, entry, run)
    detail = _transaction_detail(session_factory, entry)
    if (
        entry.journal == "file"
        and entry.change is not None
        and entry.change.is_undo
        and entry.count > len(entry.operation_ids)
    ):
        # 0.9.10: the Undo of a large Apply. Activity's window holds the newest of its files.
        count = BulkWriteRuns(session_factory).undo_step_count(entry.operation_ids[0])
        return replace(detail, track_count=entry.count, step_count=count)
    return detail


def _fill_detail(
    session_factory: sessionmaker[Session], entry: ActivityEntry, run: str
) -> ActivityDetail:
    """0.9.10: the newest files of one Apply, read from its run: the row knows only the ones in
    Activity's window. The numbers are those of the whole run."""

    runs = BulkWriteRuns(session_factory)
    newest = tuple(runs.newest_chunks(run, FILL_DETAIL_LIMIT, offset=entry.detail_offset))
    detail = _transaction_detail(session_factory, replace(entry, operation_ids=newest))
    if entry.count <= len(newest):
        return detail
    return replace(
        detail,
        track_count=entry.count,
        step_count=runs.step_count(run),
        track_offset=entry.detail_offset,
    )


def _transaction_detail(
    session_factory: sessionmaker[Session], entry: ActivityEntry
) -> ActivityDetail:
    with session_factory() as session:
        repository = ActivityRepository(session)
        if entry.journal in {"file", "bulk", "artwork", "filename", "recovery"}:
            journal: StepJournal = entry.journal  # type: ignore[assignment]
            operations: list[tuple[StepJournal, str]] = [
                (journal, operation) for operation in entry.operation_ids
            ]
            file_operations = list(entry.operation_ids) if journal == "file" else []
            facts: dict[str, FileWriteFacts] = {}
            if journal == "bulk":
                members = repository.bulk_members(entry.operation_ids)
                for operation in entry.operation_ids:
                    batch = members.get(operation, ())
                    file_operations.extend(batch)
                    facts.update(_cached_member_facts(session, repository, batch))
                operations.extend(("file", member) for member in file_operations)
            steps = repository.journal_steps([*operations, *entry.related_steps])
            if journal == "recovery":
                steps = tuple(sorted(steps, key=lambda step: step.occurred_at))
            if (
                journal == "recovery"
                and entry.change is not None
                and entry.change.category == "duplicate_removal"
                and not entry.change.is_undo
            ):
                removals = repository.removal_details(entry.operation_ids)
                recycled = tuple(
                    RecycledFile(path, item["occurred_at"], item["batch"] or operation_id)
                    for operation_id, item in removals.items()
                    if item["destination"] == "windows_recycle_bin"
                    and isinstance(path := item["path"], str)
                )
                return ActivityDetail(entry.key, entry.tracks + entry.refreshes, steps, recycled)
            facts.update(
                _cached_facts(
                    session,
                    repository,
                    [operation for operation in file_operations if operation not in facts],
                )
            )
            undo = entry.change is not None and entry.change.is_undo
            # 0.8.37 (part LE): what each write replaced, for the tracks the details show.
            changes = (
                {}
                if undo
                else _write_changes(
                    repository,
                    [operation for operation in file_operations if operation in facts],
                )
            )
            tracks = tuple(
                _file_track(facts[operation], undo=undo, changes=changes.get(operation, ()))
                for operation in file_operations
                if operation in facts
            )
            if not tracks:
                tracks = entry.tracks
            if (
                entry.outcome != "undone"
                and not undo
                and (journal == "file" or journal == "filename")
            ):
                tracks = _shared_album_undo_notes(
                    tracks, repository.shared_album_move_targets(journal, entry.operation_ids)
                )
            undo_items: tuple[ActivityChunk, ...] = ()
            undo_albums: tuple[ActivityChunk, ...] = ()
            unavailable = tuple(part.title for part in entry.excluded_covers)
            if (
                journal == "filename"
                and entry.source == "whole_rename"
                and entry.undo_operation_id
                and entry.undo_parts
                and not undo
            ):
                names = repository.rename_album_names(entry.undo_operation_id)
                undo_albums = tuple(
                    replace(
                        part,
                        title=names[part.operation_id],
                        undo_operation="library.rename.undo.preview",
                        album_parent=entry.undo_operation_id,
                    )
                    for part in entry.undo_parts
                    if part.operation_id in names
                )
            if (
                entry.outcome != "undone"
                and not undo
                and journal in {"file", "bulk"}
                and not entry.key.startswith("archive:")
            ):
                undo_items = _repair_undo_items(session_factory, entry, file_operations, facts)
                if journal == "file" and (
                    # 0.9.10: one Apply of Mood or of BPM and key has one Undo, and each of its
                    # songs still has its own.
                    entry.source in {MOOD_FILL, TEMPO_KEY_FILL}
                    or (
                        entry.source == "review"
                        and entry.batch_undo_operation_id
                        and entry.batch_undo_operation_id.startswith("activity-")
                    )
                ):
                    undo_items = _review_song_items(
                        repository,
                        file_operations,
                        facts,
                        undo_items,
                        kept=recorded(session_factory, file_operations),
                    )
                    listed = {item.operation_id for item in undo_items}
                    unavailable = tuple(
                        path
                        for op in file_operations
                        if op not in listed
                        and (fact := facts.get(op)) is not None
                        and (path := fact.target or fact.source)
                    )
                    if (
                        entry.source == "review"
                        and entry.batch_undo_operation_id
                        and not entry.batch_undo_blocked
                        and not entry.at_least
                    ):
                        available = {item.operation_id for item in undo_items if not item.undone}
                        releases = repository.written_releases(file_operations)
                        undo_albums = tuple(
                            ActivityChunk(
                                group,
                                len(members),
                                "review.stopped_batch_undo.preview",
                                title=title,
                                album_parent=entry.batch_undo_operation_id,
                            )
                            for group, title, members in _review_albums(
                                entry.batch_undo_operation_id, entry.operation_ids, releases
                            )
                            if not available.isdisjoint(members)
                        )
            elif journal == "artwork" and len(entry.operation_ids) > 1 and entry.undo_parts:
                undo_items = _cover_items(
                    repository, entry, recorded(session_factory, entry.operation_ids)
                )
            if not undo:
                tracks += _moved_along(session_factory, file_operations or entry.operation_ids)
            # The Undos of a change are in its row, so the playlists they left are named there, too.
            undos = [(journal, op) for op in entry.operation_ids] if undo else entry.related_steps
            for kind in dict.fromkeys(step[0] for step in undos):
                left = repository.playlists_left(kind, [op for each, op in undos if each == kind])
                tracks += _playlists_left(left)
            tracks += entry.run_left
            return ActivityDetail(
                entry.key,
                tracks,
                steps,
                undo_items=undo_items,
                undo_albums=undo_albums,
                undo_unavailable=unavailable,
            )
        if entry.folded_file_operations:
            return ActivityDetail(
                entry.key,
                _shared_album_undo_notes(
                    entry.tracks,
                    # A Full Auto run holds its plain renames, too.
                    repository.shared_album_move_targets("file", entry.folded_file_operations)
                    + repository.shared_album_move_targets(
                        "filename", entry.folded_file_operations
                    ),
                )
                + _moved_along(session_factory, entry.folded_file_operations),
                (),
            )
    return ActivityDetail(entry.key, entry.tracks, ())


def _review_song_items(
    repository: ActivityRepository,
    operations: Sequence[str],
    facts: Mapping[str, FileWriteFacts],
    repairs: tuple[ActivityChunk, ...],
    *,
    kept: Container[str] = (),
) -> tuple[ActivityChunk, ...]:
    """Offer each separate Review write, newest first. Bulk receipts stay indivisible.

    A song written twice offers its newest write only: the earlier one can come back only once
    the later one has, and then this list offers it.
    """
    restored = repository.restored_review_writes(operations)
    backups = repository.review_backup_paths(op for op in operations if op not in restored)
    choices = {item.operation_id: item for item in repairs}
    result: list[ActivityChunk] = []
    songs = {
        op: (path, fact.source or path)
        for op in operations
        if (fact := facts.get(op)) is not None and (path := fact.target or fact.source)
    }
    for op in _newest_writes(operations, songs, restored, backups, kept):
        path = songs[op][0]
        result.append(
            ActivityChunk(
                operation_id=op,
                count=1,
                undo_operation="review.undo",
                undone=op in restored,
                title=path,
                review_path=path,
            )
        )
        if op in choices and op not in restored:
            choice = choices[op]
            result.append(replace(choice, title=f"{path} · {choice.title}", review_path=path))
    return tuple(result)


def _cover_items(
    repository: ActivityRepository, entry: ActivityEntry, kept: Container[str]
) -> tuple[ActivityChunk, ...]:
    """0.9.9: each cover of a row of several with its own Undo, by the rule of a group of songs."""

    left = {part.operation_id for part in (*entry.undo_parts, *entry.excluded_covers)}
    restored = {op for op in entry.operation_ids if op not in left}
    writes = repository.cover_writes(entry.operation_ids)
    return tuple(
        ActivityChunk(op, 1, COVER_UNDO, undone=op in restored, title=writes[op][0])
        for op in _newest_writes(
            entry.operation_ids,
            {op: (song, song) for op, (song, _backup) in writes.items()},
            restored,
            {op: backup for op, (_song, backup) in writes.items()},
            kept,
        )
    )


def _newest_writes(
    operations: Sequence[str],
    songs: Mapping[str, tuple[str, str]],
    restored: Container[str],
    backups: Mapping[str, str],
    kept: Container[str] = (),
) -> Iterator[str]:
    """Of these writes, newest first, those a person can choose or that are back: a song written
    twice has its newest one only, and one without a backup or its old tags (``kept``) is left
    out. ``songs``: where each write left its song, and where it found it."""

    from beatneat.application.stopped_batch_undo import backup_released
    from beatneat.db.inventory_scope import normalize_path

    rewritten: set[str] = set()
    for op in operations:
        if op not in songs:
            continue
        if op not in restored:
            now, before = songs[op]
            later = normalize_path(now) in rewritten
            rewritten.add(normalize_path(before))
            if later or (
                op not in kept and (op not in backups or backup_released(Path(backups[op])))
            ):
                continue
        yield op


def _repair_undo_items(
    session_factory: sessionmaker[Session],
    entry: ActivityEntry,
    file_operations: Sequence[str],
    facts: Mapping[str, FileWriteFacts],
) -> tuple[ActivityChunk, ...]:
    """0.8.61 (part repair-on-apply): a Review write that sits on repairs Apply ran first offers
    their Undo together with the tag change's (one item per write; nothing when no file of the
    row has a repair, which costs two bounded reads)."""

    from pathlib import Path

    from beatneat.application.metadata_mutation import MetadataMutationError, receipt_from_event
    from beatneat.application.repair_chain import chain_to, repair_records
    from beatneat.db.file_transaction_repository import FileTransactionEventStore
    from beatneat.db.inventory_scope import normalize_path

    paths = {
        operation: str(facts[operation].source)
        for operation in file_operations
        if operation in facts and facts[operation].source
    }
    records = repair_records(session_factory, paths.values()) if paths else {}
    if not records:
        return ()
    store = FileTransactionEventStore(session_factory)
    counts: dict[str, int] = {}
    for operation, path in paths.items():
        known = records.get(normalize_path(Path(path)))
        if not known:
            continue
        events = store.load_transaction(operation)
        try:
            # 0.8.65: the journal alone says what was written. Checking the song and its backup
            # here read both files whole each time the details opened, and failed the details of
            # a write whose backup is gone. Undo itself checks both before it changes anything.
            source = (
                receipt_from_event(events[-1], verify_current_files=False).manifest.source
                if events
                else None
            )
        except (KeyError, TypeError, ValueError, MetadataMutationError):
            source = None
        if source is not None and (chain := chain_to(known, source.sha256_hex)):
            counts[operation] = len(chain)
    if not counts:
        return ()
    if entry.journal == "bulk" and entry.kind != "stopped":
        if len(entry.operation_ids) != 1:
            return ()
        total = sum(counts.values())
        return (
            ActivityChunk(
                operation_id=entry.operation_ids[0],
                count=len(counts),
                undo_operation="review.bulk_undo",
                title=(
                    f"The tag changes and the {total:,} "
                    f"{'repair' if total == 1 else 'repairs'} Apply ran first"
                ),
                with_repairs=True,
            ),
        )
    return tuple(
        ActivityChunk(
            operation_id=operation,
            count=1,
            undo_operation="review.undo",
            title=(
                "The tag change and the "
                + ("repair" if count == 1 else f"{count} repairs")
                + " Apply ran first"
            ),
            with_repairs=True,
        )
        for operation, count in counts.items()
    )


def _moved_along(
    session_factory: sessionmaker[Session], operations: Sequence[str]
) -> tuple[ActivityTrack, ...]:
    """0.9.2: the other files of the albums these writes moved."""

    return tuple(
        ActivityTrack(title, text)
        for title, text in FolderRestService(session_factory).lists(operations)
    )


def _playlists_left(left: Iterable[PlaylistLeft]) -> tuple[ActivityTrack, ...]:
    """0.9.10: the playlists that an Undo left as they are, each with the reason."""

    return tuple(
        ActivityTrack(each.path.name, each.document()["message"], str(each.path)) for each in left
    )


def _shared_album_undo_notes(
    tracks: tuple[ActivityTrack, ...], targets: tuple[str, ...]
) -> tuple[ActivityTrack, ...]:
    if not targets:
        return tracks
    paths = set(targets)
    annotated = []
    for track in tracks:
        if track.path is not None and track.path in paths:
            paths.remove(track.path)
            # A custom recovery warning takes precedence over a generated tag caption.
            track = replace(
                track, detail=f"{track.detail} {SHARED_COMPANION_UNDO_NOTE}".strip(), tag_write=None
            )
        annotated.append(track)
    annotated.extend(
        ActivityTrack(_file_name(path) or path, SHARED_COMPANION_UNDO_NOTE, path)
        for path in dict.fromkeys(targets)
        if path in paths
    )
    return tuple(annotated)


def find_entry(
    session_factory: sessionmaker[Session],
    key: str,
    *,
    head_limit: int = MAX_HEAD_LIMIT,
    profile: dict[str, float] | None = None,
) -> ActivityEntry | None:
    """The row with this key among the rows Activity can read, or None.

    A scan's, a tool journal's or a workflow outcome's row does not depend on the transaction
    journals: it is read from its own source alone (a Full Auto run, which folds the writes
    inside it, is not). Otherwise only the sources its kind depends on are read
    (``_PARTS_BY_PREFIX``: a write needs the journals, the Full Auto runs, the unifications and
    the Undo targets; a decision group the decisions and the writes that used them) and only
    the batches around the row (``_select`` with ``row``).
    """

    laps = _Laps(profile)
    prefix = key.partition(":")[0]
    if prefix == "archive":
        index = song_index(session_factory)
        index.update(session_factory)
        rows = _past_entries(session_factory, index.family(key.partition(":")[2])[:1])
        return without_moved_undos(session_factory, tuple(rows))[0] if rows else None
    if prefix in _STANDALONE_SOURCES:
        standalone = next(
            (entry for entry in _STANDALONE_SOURCES[prefix](session_factory) if entry.key == key),
            None,
        )
        laps.lap("rows")
        if standalone is None or not (prefix == "workflow" and standalone.source == "full_auto"):
            return (
                standalone
                and without_moved_undos(
                    session_factory, _artist_undo_rows(session_factory, [standalone])
                )[0]
            )
    collected = _collect(
        session_factory,
        head_limit=head_limit,
        laps=laps,
        parts=_PARTS_BY_PREFIX.get(prefix, ALL_PARTS),
    )
    if prefix == "inbox":
        with session_factory() as session:
            collected.inbox = _inbox_operations(session, head_limit)

    def select() -> ActivityEntry | None:
        found = _select(
            session_factory,
            collected,
            limit=1,
            matches=lambda entry: entry.key == key,
            batches_match=True,
            search=(),
            laps=laps,
            row=True,
        )
        laps.lap("rows")
        return _undo_rows(session_factory, found[:1], collected)[0] if found else None

    found = select()
    # A write's row depends on the Full Auto runs only when Full Auto wrote it (a run may fold
    # it in) and on the unifications only when the artist-name tool did (its title and Undo).
    extra: set[str] = set()
    if found is not None and prefix in _WRITE_PREFIXES:
        if found.source == "full_auto":
            extra.add("workflow")
        if found.source == ARTIST_NAMES_PROVIDER:
            extra.add("unify")
    if extra:
        _add_parts(session_factory, collected, frozenset(extra), laps)
        found = select()
    return found


# 0.8.59 (Home's Recent activity, grouped batches): how many rows Home reads, from how many
# journal heads (Home's 0.8.4 bound), and the parts of Activity it reads. Decisions and scans
# change no file and are left out (Activity lists them); Home reads neither.
HOME_ACTIVITY_LIMIT: Final = 24
HOME_HEAD_LIMIT: Final = 200
HOME_ACTIVITY_PARTS: Final = frozenset({"workflow", "tools", "unify", "targets"})


def home_shows(entry: ActivityEntry) -> bool:
    """A row Home's Recent activity lists: a change to files or to Plex, or one that failed or
    was interrupted; never a Review decision, a scan or a read, and never one still running
    (Running and next shows those)."""

    return (
        entry.kind not in {"decision", "read"}
        and "scans" not in entry.filters
        and entry.outcome != "running"
    )


def read_home_activity(
    session_factory: sessionmaker[Session],
    *,
    limit: int = HOME_ACTIVITY_LIMIT,
    head_limit: int = HOME_HEAD_LIMIT,
    now: datetime | None = None,
    profile: dict[str, float] | None = None,
) -> ActivityFeed:
    """Home's Recent activity (0.8.59): the newest ``limit`` rows of Activity that
    ``home_shows``, one per run, from the same bounded reads as Activity (at most ``head_limit``
    heads of each undoable journal, the newest workflow outcomes and tool journals) but without
    the decisions and the scans. Read-only; the desktop calls it off the GUI thread."""

    if isinstance(limit, bool) or not 1 <= limit <= MAX_ACTIVITY_LIMIT:
        raise ValueError(f"limit must be from 1 to {MAX_ACTIVITY_LIMIT}.")
    if isinstance(head_limit, bool) or not 1 <= head_limit <= MAX_HEAD_LIMIT:
        raise ValueError(f"head_limit must be from 1 to {MAX_HEAD_LIMIT}.")
    laps = _Laps(profile)

    def read(heads: int) -> tuple[_Collected, list[ActivityEntry]]:
        found = _collect(session_factory, head_limit=heads, laps=laps, parts=HOME_ACTIVITY_PARTS)
        return found, _select(
            session_factory,
            found,
            limit=limit,
            matches=home_shows,
            batches_match=True,
            search=(),
            laps=laps,
        )

    collected, wanted = read(head_limit)
    if head_limit < MAX_HEAD_LIMIT and any(entry.at_least for entry in wanted[:limit]):
        # 0.9.10: a group that goes on is counted as Activity counts it, with the same Undo.
        collected, wanted = read(MAX_HEAD_LIMIT)
    # A drive can be away for months. Keep its retry action visible even after newer writes.
    notices = {"file_waiting", "album_move_recovery"}
    waiting = [entry for entry in collected.others if entry.journal in notices]
    if waiting:
        wanted = waiting + [entry for entry in wanted if entry.journal not in notices]
    laps.lap("rows", matching_rows=len(wanted))
    return ActivityFeed(
        entries=_undo_rows(session_factory, wanted[:limit], collected),
        read_at=now or datetime.now(UTC),
        truncated=len(wanted) > limit,
    )


def entry_for_change(change: RecentChange) -> ActivityEntry:
    """One of Home's recent changes as an Activity row, from what the change itself knows (no
    read: no track facts, no Undo target). Home lists a ``HomeOverview`` read without its
    Activity rows this way."""

    return _change_entry(change, facts={}, members={}, targets={}, unify={})


def _tool_rows(session_factory: sessionmaker[Session]) -> list[ActivityEntry]:
    with session_factory() as session:
        audio_repairs = _audio_repairs(session)
    return _tool_entries(session_factory, audio_repairs)


def _file_recovery_entries(session_factory: sessionmaker[Session]) -> list[ActivityEntry]:
    from beatneat.application.pending_file_recovery import waiting_changes
    from beatneat.application.recovery_attention import album_move_notices
    from beatneat.db.filename_rename_repository import FilenameRenameEventStore

    store = FilenameRenameEventStore(session_factory)
    entries: list[ActivityEntry] = []
    for notice in album_move_notices(session_factory, limit=TOOL_JOURNAL_LIMIT):
        stopped = notice.severity == "failure"
        action = (
            "Undo of an album move"
            if notice.transaction_kind == "album_move_undo"
            else "Album move"
        )
        entries.append(
            ActivityEntry(
                key=f"album_move_recovery:{notice.operation_id}",
                kind="stopped",
                filters=("tools", "file_changes"),
                title=f"{action} needs attention" if stopped else f"{action} is waiting",
                detail=notice.detail,
                at=notice.occurred_at,
                first_at=notice.occurred_at,
                outcome="failed" if stopped else "interrupted",
                journal="album_move_recovery",
                operation_ids=(notice.operation_id,),
                source="whole_rename",
                search_text=notice.detail.casefold(),
            )
        )
    for change in waiting_changes(session_factory):
        operation_id, occurred_at = change.operation_id, change.occurred_at
        detail = (
            f"{change.reason} BeatNeat also tries at the next start."
            if change.reason
            else f"{change.needs}. A drive, a file or the library could not be used. Reconnect the "
            "drive, or close the program that uses the file. Then choose Try again now. BeatNeat "
            "also tries at the next start"
            + (
                "."
                if change.label in {"Bulk Apply", "Bulk Undo", "Kodi playlist"}
                else ", and before it changes the same file."
            )
            + (
                " If the drive never comes back, mark the entry as resolved in Needs attention."
                if change.can_mark
                else ""
            )
        )
        entries.append(
            ActivityEntry(
                key=f"file_waiting:{operation_id}",
                kind="stopped",
                filters=("tools", "file_changes"),
                title=f"Interrupted {change.label} is waiting",
                detail=detail,
                at=occurred_at,
                first_at=occurred_at,
                outcome="interrupted",
                journal="file_waiting",
                operation_ids=(operation_id,),
                search_text=detail.casefold(),
            )
        )
    for event, report in store.put_back_with_copies(limit=TOOL_JOURNAL_LIMIT):
        lines = [
            f"Kept {item['source']}. Moved the extra copy from {item['target']} to {item['held']}."
            for item in json.loads(report)["items"]
            if isinstance(item, dict) and {"source", "target", "held"} <= item.keys()
        ]
        if lines:
            detail = " ".join(lines)
            title = (
                "Put back an interrupted Rename"
                if event.transaction_kind == "filename_apply"
                else "Put back an interrupted Rename Undo"
            )
            entries.append(
                ActivityEntry(
                    key=f"rename_recovery:{event.operation_id}",
                    kind="tool",
                    filters=("tools", "file_changes"),
                    title=title,
                    detail=detail,
                    at=event.occurred_at,
                    first_at=event.occurred_at,
                    journal="rename_recovery",
                    operation_ids=(event.operation_id,),
                    writes_files=True,
                    search_text=(title + " " + detail).casefold(),
                )
            )
    return entries


def _unreadable_entry(journal: str, identifier: str) -> ActivityEntry:
    """A warning at read time, never an actionable receipt or a guessed result."""
    now = datetime.now(UTC)
    return ActivityEntry(
        key=f"unreadable:{journal}:{identifier}",
        kind="stopped",
        filters=("tools", "file_changes"),
        title="One Activity entry could not be read.",
        detail="",
        at=now,
        first_at=now,
        outcome="failed",
        source="unreadable_entry",
    )


def _with_settlements(
    factory: sessionmaker[Session],
    family: str,
    receipts: tuple[PlexNfoEvent, ...],
    rows: list[ActivityEntry],
) -> list[ActivityEntry]:
    """Keep the original row and all its proofs. A conflict only opens a comparison."""
    conflicts = {
        event.operation_id: event
        for event in receipts
        if event.phase == "RECOVERY_REQUIRED"
        and (family != "artist_image" or event.target_key.startswith("folder:"))
    }
    if not conflicts:
        return rows
    latest = SettlementStore(factory).latest(family, (e.sequence for e in conflicts.values()))
    for index, row in enumerate(rows):
        if not row.operation_ids:
            continue
        parent = conflicts.get(row.operation_ids[0])
        if parent is None:
            continue
        action = latest.get(parent.sequence)
        track = row.tracks[0]
        retained = action.details.get("kept_stage") if action is not None else None
        kept_note = f" Kept the unfinished file at {retained}." if retained else ""
        if action is None or action.phase == "RECOVERY_REQUIRED":
            rows[index] = replace(
                row,
                writes_files=False,
                undo_operation=SETTLEMENT_PREVIEW,
                undo_operation_id=parent.operation_id,
                tracks=(replace(track, detail=track.detail + kept_note),),
            )
            continue
        moment = datetime.fromtimestamp(action.occurred_at, UTC)
        if action.phase in SETTLEMENT_PENDING:
            rows[index] = replace(
                row,
                at=moment,
                writes_files=False,
                outcome="interrupted",
                title=f"Waiting to finish recovery · {track.title}",
            )
            continue
        undone = action.phase == "UNDONE"
        kept = action.phase == "KEPT"
        title = (
            "Undid the folder choice"
            if undone
            else "Kept the folder as shown"
            if kept
            else "Restored the earlier file"
            if action.plan["earlier"] is not None
            else "Moved the file into recovery"
        )
        can_undo = action.phase in {"SETTLED", "UNDO_ABORTED"} and not any(
            newer.target_key == parent.target_key and newer.sequence > parent.sequence
            for newer in receipts
        )
        detail = f"{title}. Receipt {action.operation_id}." + kept_note
        if not kept:
            document = parent.plan_document
            plan = (
                AlbumCoverPlan.deserialize(document)
                if family == "album_cover"
                else ArtistFolderPlan.deserialize(document)
                if family == "artist_image"
                else PlexNfoPlan.deserialize(document)
            )
            if action.plan["current"] is not None or undone:
                recorded = plan.backup_path(action.operation_id, "saved-2")
                recovery = active_backup_path(plan, recorded).parent
                detail += f" Recovery folder {recovery}."
        if family == "artist_image":
            detail += " " + track.detail
        rows[index] = replace(
            row,
            kind="tool",
            at=moment,
            title=f"{title} · {track.title}",
            outcome="undone" if undone else "done",
            writes_files=not kept,
            undo_operation=SETTLEMENT_UNDO if can_undo else None,
            undo_operation_id=action.operation_id if can_undo else None,
            tracks=(replace(track, detail=detail),),
        )
    return rows


def _plex_nfo_entries(session_factory: sessionmaker[Session]) -> list[ActivityEntry]:
    rows: list[ActivityEntry] = []
    receipts = PlexNfoEventStore(session_factory).recent_receipts(limit=TOOL_JOURNAL_LIMIT)
    for event in receipts:
        try:
            plan = PlexNfoPlan.deserialize(event.plan_document)
        except (CompanionFileError, ValueError, TypeError, KeyError):
            rows.append(_unreadable_entry("plex_nfo", event.operation_id))
            continue
        target = str(plan.target)
        undoable = event.phase in {"COMMITTED", "UNDO_ABORTED"}
        failed = event.phase == "RECOVERY_REQUIRED"
        moment = datetime.fromtimestamp(event.occurred_at, UTC)
        title = (
            "Plex music sidecar needs recovery"
            if failed
            else "Undid a Plex music sidecar"
            if event.phase == "UNDONE"
            else "Wrote a Plex music sidecar"
        )
        recovery = active_backup_path(plan, plan.backup_path(event.operation_id, "original")).parent
        action = (
            f"Review the journal and recovery folder {recovery}."
            if failed
            else "Original sidecar retained for Undo."
            if plan.existing is not None
            else "Created a new sidecar."
        )
        if event.phase == "UNDONE":
            action = "Saved the written sidecar in the recovery folder."
        stopped = event.phase == "ABORTED"
        if stopped:
            title = "Stopped a Plex music sidecar change"
        if kept := event.details.get("kept_stage"):
            note = f"Kept the unfinished file at {kept}."
            action = note if stopped else f"{action} {note}"
        rows.append(
            ActivityEntry(
                key=f"plex_nfo:{event.operation_id}",
                kind="stopped" if failed or stopped else "tool",
                filters=("plex", "tools", "file_changes"),
                title=title,
                detail=f"{short_folder(target)} · {plan.target.name}",
                at=moment,
                first_at=moment,
                outcome="stopped"
                if stopped
                else "failed"
                if failed
                else "undone"
                if not undoable
                else "done",
                journal="plex_nfo",
                operation_ids=(event.operation_id,),
                writes_files=not stopped,
                source="plex_nfo",
                search_text=target.casefold(),
                undo_operation=TOOL_UNDO_OPERATIONS["plex_nfo"] if undoable else None,
                undo_operation_id=event.operation_id if undoable else None,
                tracks=(ActivityTrack(plan.target.name, action, target),),
            )
        )
    return _with_settlements(session_factory, "plex_nfo", receipts, rows)


def _picture_selection(group: str, files: list[PlexNfoEvent]) -> ActivityEntry:
    """Child heads survive a lost reply or an interrupted parent. Never infer a batch by time."""
    saved = undone = 0
    tracks: list[ActivityTrack] = []
    for file in files:
        plan = AlbumCoverPlan.deserialize(file.plan_document)
        if file.phase in {"COMMITTED", "UNDO_ABORTED"}:
            saved += 1
            detail = "Saved. Undo moves this picture to the recovery folder."
        elif file.phase == "UNDONE":
            undone += 1
            detail = "Moved to the recovery folder."
        elif file.phase in {"PREVIEWED", "ABORTED"}:
            detail = "Not saved."
        else:
            detail = "Check recovery in Activity before changing this picture."
        tracks.append(ActivityTrack(plan.album, detail, str(plan.target)))
    total = len(files)
    title = f"Saved {saved + undone:,} of {total:,} " + ("picture" if total == 1 else "pictures")
    if undone:
        title += f" · {undone:,} undone"
    return ActivityEntry(
        key=f"album_cover_group:{group}",
        kind="tool" if saved or undone else "stopped",
        filters=("artwork", "tools", "file_changes"),
        title=title,
        detail=f"{plan.device} · Check the pictures that still match before Undo.",
        at=datetime.fromtimestamp(max(f.occurred_at for f in files), UTC),
        first_at=datetime.fromtimestamp(min(f.occurred_at for f in files), UTC),
        outcome="done" if saved else "undone" if undone else "stopped",
        journal="album_cover_file",
        operation_ids=tuple(f.operation_id for f in files),
        count=saved,
        writes_files=bool(saved or undone),
        source="album_cover_group",
        description=PictureSelectionDescription(undone),
        search_text="Kodi "
        + " ".join(f"{track.title} {track.path}" for track in tracks).casefold(),
        undo_operation=TOOL_UNDO_OPERATIONS["album_cover_group"] if saved else None,
        undo_operation_id=group if saved else None,
        tracks=tuple(tracks),
    )


def _album_cover_entries(session_factory: sessionmaker[Session]) -> list[ActivityEntry]:
    """One row per attempted cover write, including a write or Undo awaiting recovery."""

    rows: list[ActivityEntry] = []
    receipts = album_cover_store(session_factory).recent_receipts(
        limit=TOOL_JOURNAL_LIMIT, include_interrupted=True, separate_album_groups=True
    )
    for event in receipts:
        try:
            plan = AlbumCoverPlan.deserialize(event.plan_document)
        except (CompanionFileError, ValueError, TypeError, KeyError):
            rows.append(_unreadable_entry("album_cover", event.operation_id))
            continue
        outcome: RowOutcome
        if event.phase in {"COMMITTED", "UNDO_ABORTED"}:
            outcome = "done"
            if plan.existing is None:
                title = "Saved an album cover"
                action = "Undo moves the new picture to the recovery folder."
            else:
                title = "Replaced an album cover"
                action = "Undo restores the verified original picture."
        elif event.phase == "UNDONE":
            outcome = "undone"
            title = "Undid an album cover change"
            action = (
                "Moved the new picture to the recovery folder."
                if plan.existing is None
                else "Restored the original picture and saved the replacement in the "
                "recovery folder."
            )
        elif event.phase == "ABORTED":
            outcome = "stopped"
            title = "Stopped an album cover change"
            action = "The album folder kept its previous cover state."
        elif event.phase == "RECOVERY_REQUIRED":
            outcome = "failed"
            title = "Album cover needs recovery"
            recorded = plan.backup_path(event.operation_id, "original")
            folder = active_backup_path(plan, recorded).parent
            action = f"Recovery stopped to protect the files. Check the album folder and {folder}."
        else:
            outcome = "interrupted"
            title = "Album cover awaiting recovery"
            action = "The next startup will check this change before offering Undo."
        if kept := event.details.get("kept_stage"):
            action += f" Kept the unfinished file at {kept}."
        moment = datetime.fromtimestamp(event.occurred_at, UTC)
        rows.append(
            ActivityEntry(
                key=f"album_cover_file:{event.operation_id}",
                kind="tool" if outcome in {"done", "undone"} else "stopped",
                filters=("artwork", "tools", "file_changes"),
                title=f"{title} · {plan.album}",
                detail=f"{plan.device} · {plan.target}"
                + (f" · {action}" if event.details.get("kept_stage") else ""),
                at=moment,
                first_at=moment,
                outcome=outcome,
                journal="album_cover_file",
                operation_ids=(event.operation_id,),
                writes_files=outcome in {"done", "undone"},
                source="album_cover_file",
                search_text=f"Kodi {action}".casefold(),
                undo_operation=TOOL_UNDO_OPERATIONS["album_cover_file"]
                if outcome == "done"
                else None,
                undo_operation_id=event.operation_id if outcome == "done" else None,
                tracks=(ActivityTrack(plan.album, action, str(plan.target)),),
            )
        )
    rows = _with_settlements(session_factory, "album_cover", receipts, rows)
    for group, files in AlbumCoverGroups(session_factory).recent(TOOL_JOURNAL_LIMIT).items():
        try:
            rows.append(_picture_selection(group, files))
        except (CompanionFileError, ValueError, TypeError, KeyError):
            rows.append(_unreadable_entry("album_group", group))
    return rows


def _counted(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def _program_words(change: ProgramChange) -> tuple[str, str]:
    """A change of another program in English (``ui/program_words`` has the displayed texts)."""

    if change.source == "playlist_addition":
        title, detail = addition_words(change, ENGLISH)
        said = _PROGRAM_STATES.get(change.state, "") if change.state != "open" else ""
        return title, " · ".join(part for part in (detail, said) if part)
    source, count, name = change.source, change.count, change.name
    finished = change.state not in {"open", "undo_open"}
    parts: list[str] = []
    if source == "kodi_clean":
        title = "Kodi · Clean library"
        parts.append(name)
        if change.state == "superseded":
            parts.append("A newer check took its place")
        elif change.state == "uncertain":
            parts.append("Kodi may have received the Clean request. Continue checks the result.")
        elif finished:
            parts.append(f"Kodi removed {_counted(count, 'song')}")
    elif source == "kodi_pictures":
        title = "Kodi · Cached pictures"
        parts += (name, f"Kodi forgot {_counted(count, 'picture')}")
    elif source in {"jriver_playlists", "plex_removed_copies"}:
        program = "JRiver" if source == "jriver_playlists" else "Plex"
        title = f"{program} · Repaired {_counted(count, 'playlist')}"
        named = [item for item, _places in change.items]
        parts.append(", ".join(named[:_NAMED_SONGS]) + ("…" if len(named) > _NAMED_SONGS else ""))
        if change.failed:
            were = "was" if change.failed == 1 else "were"
            parts.append(f"{_counted(change.failed, 'playlist')} {were} not repaired")
        if change.left:
            one = change.left == 1
            parts.append(
                f"{_counted(change.left, 'playlist')} that changed in JRiver since "
                f"{'stays as it is' if one else 'stay as they are'}"
            )
    elif source == "jriver_copy":
        title = f"JRiver · Playlist copy · {name}"
        if change.failed:
            parts.append("JRiver did not keep every song")
        elif finished:
            parts.append(_counted(count, "song"))
    elif source == "approval_restore":
        title = f"Gave back {_counted(count, 'approval')}"
        parts.append("Give back lost approvals")
        if change.left:
            stays = "stays as it is" if change.left == 1 else "stay as they are"
            parts.append(f"{change.left:,} changed since and {stays}")
    elif source == "plex_repeats":
        tool = "Plex playlist repeats"
        title = f"Removed {_counted(count, 'repeat')} from {name}" if finished else name
        parts.append(tool)
    else:
        file = source == "playlist_file"
        title = f"Playlists · {PureWindowsPath(name).name}" if file else f"Plex playlists · {name}"
        if file:
            parts += ("Playlist file written",) if change.state in {"done", "undone"} else ()
            parts += (short_folder(name), *_kept_words(change.kept)) if finished else ()
            if change.copy_unavailable:
                parts.append(
                    "Can't undo. The recovery copy is missing, unreadable or the wrong size"
                )
        elif finished:
            parts.append(
                f"Created with {_counted(count, 'song')}"
                if change.before is None
                else f"{change.before:,} → {_counted(count, 'song')}"
            )
    if change.state in _PROGRAM_STATES:
        parts.append(_PROGRAM_STATES[change.state])
    parts.append(change.note)
    if source not in PROGRAM_UNDO_OPERATIONS:
        parts.append("No Undo")
    return title, " · ".join(part for part in parts if part)


def _kept_words(kept: Sequence[KeptPlaylist]) -> tuple[str, ...]:
    """0.9.11: the playlists a change left because another program had saved them."""

    if not kept:
        return ()
    said = f"Saved by another program, so that version stays: {kept_names(kept)}"
    copy = kept_copies(kept)
    return (said, f"Old version: {copy}") if copy else (said,)


_PROGRAM_STATES: Final[dict[str, str]] = {
    "open": "Not finished",
    "undo_open": "The Undo isn't finished. Undo again to finish it",
    "kept": "Kept as it was",
    "gone": "The playlist is no longer in Plex, or this Plex account can't see it. "
    "There is nothing left to undo here",
}


def _program_entries(session_factory: sessionmaker[Session]) -> list[ActivityEntry]:
    """0.9.9: a change of Kodi, JRiver or a Plex playlist, and approvals that were given back."""

    entries = []
    for change in read_program_changes(session_factory, limit=TOOL_JOURNAL_LIMIT):
        if change.state == "unreadable":
            entries.append(_unreadable_entry(change.source, change.change_id))
            continue
        title, detail = _program_words(change)
        source = change.source
        stopped = change.state in {"open", "undo_open", "uncertain"}
        programs = {songs.program for songs in change.additions}
        in_plex = source.startswith("plex_") or source == "m3u_playlist" or programs == {"plex"}
        file = source == "playlist_file" or bool(programs & FILE_PROGRAMS)
        # Each playlist of an addition that still holds its songs has its own Undo.
        back = [songs for songs in change.additions if songs.undoable]
        paths = [path for path, _places in change.items] or (
            [change.name] if source == "playlist_file" else []
        )
        tracks = (
            tuple(
                ActivityTrack(
                    name, f"{_counted(n, 'place')} repaired" if n else "Only a part of its songs"
                )
                for name, n in change.items
            )
            if source in {"jriver_playlists", "plex_removed_copies"}
            else tuple(
                ActivityTrack(
                    place_name(songs, ENGLISH), ENGLISH(PLEX_PLAYLISTS_SONGS, n=songs.count)
                )
                for songs in change.additions
            )
            if change.additions
            else tuple(
                ActivityTrack(_file_name(path) or path, short_folder(path), path) for path in paths
            )
        )
        undo = change.undo_operation
        entries.append(
            ActivityEntry(
                key=f"{source}:{change.change_id}",
                kind="stopped" if stopped else "plex" if in_plex else "tool",
                filters=(
                    *(("plex",) if in_plex or "plex" in programs else ()),
                    "tools",
                    *(("file_changes",) if file else ()),
                ),
                title=title,
                detail=detail,
                at=change.at,
                first_at=change.first_at,
                outcome="interrupted"
                if stopped
                else "undone"
                if change.state == "undone"
                else "done",
                journal=source,
                operation_ids=tuple(songs.addition_id for songs in change.additions)
                or (change.change_id,),
                count=max(1, change.count) if source in _COUNTED_CHANGES else 1,
                writes_files=file,
                source=source,
                search_text=" ".join([change.name, *paths]).casefold(),
                undo_operation=undo,
                undo_operation_id=None
                if not undo or len(back) > 1
                else back[0].addition_id
                if back
                else change.change_id,
                undo_parts=tuple(_addition_part(songs) for songs in back)
                if undo and len(back) > 1
                else (),
                tracks=tracks,
                description=change,
            )
        )
    return entries


def _addition_part(songs: AddedSongs) -> ActivityChunk:
    return ActivityChunk(
        songs.addition_id,
        1,
        PROGRAM_UNDO_OPERATIONS["playlist_addition"],
        undone=songs.state == "undone",
        title=place_name(songs, ENGLISH),
    )


def _addition_detail(
    session_factory: sessionmaker[Session], entry: ActivityEntry, change: ProgramChange
) -> ActivityDetail:
    """0.9.13: the songs of one click, playlist by playlist, a part at a time."""

    history, several = Additions(session_factory), len(change.additions) > 1
    lines = []
    for songs in change.additions:
        _playlist, entries = history.added(songs.addition_id) or ("", [])
        plan = history.load(songs.addition_id)
        lines += [(songs, path, said) for path, said in song_lines(songs, plan, entries)]
    start = entry.detail_offset
    return ActivityDetail(
        entry.key,
        tuple(
            ActivityTrack(
                _file_name(path) or path,
                f"{place_name(songs, ENGLISH)} · {ENGLISH(said)}" if several else ENGLISH(said),
                path,
                addition=(songs, said),
            )
            for songs, path, said in lines[start : start + FILL_DETAIL_LIMIT]
        ),
        (),
        undo_items=tuple(
            _addition_part(songs)
            for songs in change.additions
            if songs.undoable or songs.state == "undone"
        )
        if several
        else (),
        track_count=len(lines),
        track_offset=start,
    )


# Their Undo names a number: so many playlists, repeats or approvals.
_COUNTED_CHANGES: Final = frozenset(
    {"jriver_playlists", "plex_removed_copies", "plex_repeats", "approval_restore"}
)


def _artist_image_entries(session_factory: sessionmaker[Session]) -> list[ActivityEntry]:
    rows: list[ActivityEntry] = []
    receipts = artist_image_store(session_factory).recent_receipts(
        limit=TOOL_JOURNAL_LIMIT, include_interrupted=True
    )
    for event in receipts:
        try:
            plan: ArtistFolderPlan | ArtistPlexPlan
            if event.target_key.startswith("plex:"):
                plan = ArtistPlexPlan.deserialize(event.plan_document)
                target = (
                    f"{plan.title} · Plex artist {plan.rating_key} · Library {plan.library_key}"
                )
                path = None
            else:
                plan = ArtistFolderPlan.deserialize(event.plan_document)
                target = str(plan.target)
                path = target
        except (CompanionFileError, ValueError, TypeError, KeyError):
            rows.append(_unreadable_entry("artist_image", event.operation_id))
            continue
        undoable = event.phase in {"COMMITTED", "UNDO_ABORTED"}
        undone = event.phase == "UNDONE"
        failed = not undoable and not undone
        moment = datetime.fromtimestamp(event.occurred_at, UTC)
        title = (
            "Artist image change needs verification"
            if failed
            else "Undid an artist image"
            if undone
            else "Saved an artist image"
        )
        image = plan.image
        credit = " · ".join(
            value
            for value in (
                image.provider_name,
                image.license_label,
                image.title,
                image.author,
                image.credit,
                image.source_url,
                image.original_source_url,
                image.license_url,
                image.restrictions,
            )
            if value
        )
        if plan.personal_use_confirmed:
            credit += " · Personal use in own library confirmed"
        if failed:
            folder = plan.backup_root / "artist-images" / event.operation_id
            if isinstance(plan, ArtistFolderPlan):
                folder = active_backup_path(plan, folder)
            credit += f" · Recovery: {folder}"
        stopped = event.phase == "ABORTED" and "kept_stage" in event.details
        if stopped:
            title = "Stopped an artist image change"
        if kept := event.details.get("kept_stage"):
            credit += f" · Kept the unfinished file at {kept}."
        rows.append(
            ActivityEntry(
                key=f"artist_image:{event.operation_id}",
                kind="stopped" if failed else "tool",
                filters=("artwork", "tools", "file_changes")
                if path is not None
                else ("artwork", "tools", "plex"),
                title=title,
                detail=target,
                at=moment,
                first_at=moment,
                outcome="stopped"
                if stopped
                else "failed"
                if failed
                else "undone"
                if undone
                else "done",
                journal="artist_image",
                operation_ids=(event.operation_id,),
                writes_files=path is not None and not failed,
                source="artist_image",
                search_text=f"{target} {credit}".casefold(),
                undo_operation=TOOL_UNDO_OPERATIONS["artist_image"] if undoable else None,
                undo_operation_id=event.operation_id if undoable else None,
                tracks=(ActivityTrack(target, credit, path),),
            )
        )
    return _with_settlements(session_factory, "artist_image", receipts, rows)


# Row sources read independently by key prefix (``find_entry``).
_STANDALONE_SOURCES: Final[
    dict[str, Callable[[sessionmaker[Session]], Sequence[ActivityEntry]]]
] = {
    "scan": lambda factory: _scan_entries(factory)[0],
    "workflow": lambda factory: _workflow_entries(factory)[0],
    "conversion": _tool_rows,
    "audio_repair": _tool_rows,
    "lossless_repair": _tool_rows,
    TRIM_RUN_PREFIX: _tool_rows,
    "format_conversion": _tool_rows,
    "plex_artist": _tool_rows,
    "plex_album": _tool_rows,
    "plex_nfo": _plex_nfo_entries,
    "album_cover_file": _album_cover_entries,
    "album_cover_group": _album_cover_entries,
    "artist_image": _artist_image_entries,
    "file_waiting": _file_recovery_entries,
    "album_move_recovery": _file_recovery_entries,
    "rename_recovery": _file_recovery_entries,
    **dict.fromkeys(PROGRAM_SOURCES, _program_entries),
}


class _Laps:
    """Phase times and counts for a ``profile`` dictionary (nothing when there is none)."""

    def __init__(self, profile: dict[str, float] | None) -> None:
        self.profile = profile
        self.mark = time.perf_counter()

    def lap(self, phase: str, **counts: int) -> None:
        if self.profile is None:
            return
        now = time.perf_counter()
        key = f"seconds.{phase}"
        self.profile[key] = self.profile.get(key, 0.0) + now - self.mark
        self.mark = now
        for name, value in counts.items():
            self.profile[f"count.{name}"] = self.profile.get(f"count.{name}", 0) + value


@dataclass(slots=True)
class _Collected:
    """Everything the rows are built from, read once per read of Activity.

    A batch's row needs its source (``batch_sources``: its first member's decision) and, to say
    how many files moved and to be searched, its members' facts; both are read when a row needs
    them (``_resolve_batches``, ``_complete_members``). ``members`` holds the intents read so far:
    every batch committed since the oldest single-file write read (a member write that recent is
    the batch's, not a row of its own) and the batches resolved since.
    """

    batch_of: dict[str, str]
    # Each batch row's operation (an Apply's or an Undo's) and moment.
    batch_rows: dict[str, datetime]
    batch_ids: tuple[str, ...]
    members: dict[str, tuple[str, ...]]
    facts: dict[str, FileWriteFacts]
    batch_sources: dict[str, str]
    changes: tuple[RecentChange, ...]
    targets: Mapping[str, str]
    unify: Mapping[str, tuple[str, str]]
    others: tuple[ActivityEntry, ...]
    runs: tuple[_Run, ...]
    older_activity: bool = False
    inbox: dict[str, tuple[str, str, int, bool]] = field(default_factory=dict)
    removal_tracks: dict[str, ActivityTrack] = field(default_factory=dict)
    other_songs: dict[str, tuple[ActivityTrack, ...]] = field(default_factory=dict)
    cover_parents: dict[str, str] = field(default_factory=dict)
    parents: dict[str, str] = field(default_factory=dict)
    # Grouped Review writes only. A stopped Bulk Apply has its own separate Undo.
    review_groups: dict[str, str] = field(default_factory=dict)
    put_back: frozenset[str] = frozenset()
    selected_renames: dict[str, int] = field(default_factory=dict)
    # Each single write's backup, read with its journal entry. 0.9.9: and each cover's, with its
    # song.
    backups: dict[str, str] = field(default_factory=dict)
    cover_songs: dict[str, str] = field(default_factory=dict)
    # Each removal of folder images -> its confirmed batch, which its Undo takes.
    image_batches: dict[str, str] = field(default_factory=dict)
    # The songs the newest file events put back, one after the other, and the last event before.
    latest_undos: frozenset[str] = frozenset()
    before_undos: int = 0
    # 0.8.23: the runs of the bulk tools' chunk transactions.
    chunk_runs: _ChunkRuns = field(default_factory=lambda: _ChunkRuns())
    # Batches whose members' facts are read (``complete``: titles too, for a search or a
    # detail) or whose members' paths are (``pathed``: enough for moved counts and folders).
    complete: set[str] = field(default_factory=set)
    pathed: set[str] = field(default_factory=set)
    # Batches whose members holding one of a search's words have their facts read.
    searched: set[str] = field(default_factory=set)
    paths: dict[str, tuple[str | None, str | None]] = field(default_factory=dict)

    # Members' facts read so far (a search stops reading them at ``MEMBER_FACT_LIMIT``).
    members_read: int = 0


# What ``_collect`` reads besides the journals' heads: the decision rows, the scans, the
# workflow outcomes (and Full Auto runs), the tool journals, the artist-name unifications and
# the Undo targets. A row found by its key needs only the parts its kind depends on.
ALL_PARTS: Final = frozenset({"decisions", "scans", "workflow", "tools", "unify", "targets"})
_WRITE_PREFIXES: Final = frozenset({"file", "bulk", "artwork", "filename", "recovery"})
_PARTS_BY_PREFIX: Final[dict[str, frozenset[str]]] = {
    "decisions": frozenset({"decisions"}),
    "workflow": frozenset({"workflow", "unify", "targets"}),
    # A write's row: the Undo targets; the runs and unifications when its source needs them.
    **{journal: frozenset({"targets"}) for journal in _WRITE_PREFIXES},
}


def _add_parts(
    session_factory: sessionmaker[Session],
    collected: _Collected,
    parts: frozenset[str],
    laps: _Laps,
) -> None:
    """Read the Full Auto runs (``workflow``) or the unifications (``unify``) a collection left
    out."""

    if "workflow" in parts:
        workflow, runs, _older = _workflow_entries(session_factory)
        collected.others = (*collected.others, *workflow)
        collected.runs = tuple(runs)
        laps.lap("workflow_rows", workflow_rows=len(workflow))
    if "unify" in parts:
        collected.unify = _unifications(session_factory)
        laps.lap("unifications", unifications=len(collected.unify))


def _album_moves(session: Session, limit: int) -> list[ActivityEntry]:
    """Read the newest core commits without loading whole plans into Activity."""
    db = session.connection()
    if not db.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE name='album_move_events'").first():
        return []
    rows = db.exec_driver_sql(
        """
        SELECT e.operation_id, e.occurred_at, json_extract(a.document,'$.name'),
               json_extract(a.document,'$.counts.move'),
               (SELECT b.phase FROM album_move_plans u JOIN album_move_events b
                       ON u.operation_id=b.operation_id
                       WHERE u.parent_operation_id=e.operation_id AND u.kind='undo'
                       ORDER BY b.sequence DESC LIMIT 1)
        FROM album_move_events e JOIN rename_batch_receipts r ON e.operation_id=r.operation_id
        JOIN rename_batch_albums a USING(preview_id,ordinal)
        WHERE e.phase='COMMITTED' AND r.route='move' ORDER BY e.sequence DESC LIMIT ?
    """,
        (limit,),
    )
    result = []
    for op, at, name, count, undo_phase in rows:
        when = datetime.fromtimestamp(at / 1e9, UTC)
        # Only a rolled-back attempt frees this move for another Undo.
        can_undo = undo_phase is None or undo_phase == "ROLLED_BACK"
        result.append(
            ActivityEntry(
                key=f"album_move:{op}",
                kind="write",
                filters=("file_changes",),
                title=f"Renamed {plural(count, 'song')}",
                detail=name,
                at=when,
                first_at=when,
                outcome="undone" if undo_phase == "COMMITTED" else "done",
                journal="filename",
                operation_ids=(op,),
                count=count,
                writes_files=True,
                source="whole_rename",
                search_text=name.casefold(),
                undo_operation="library.rename.undo" if can_undo else None,
                undo_operation_id=op if can_undo else None,
            )
        )
    return result


def _collect(
    session_factory: sessionmaker[Session],
    *,
    head_limit: int,
    laps: _Laps,
    parts: frozenset[str] = ALL_PARTS,
    check_bounds: bool = False,
    newest_file_sequence: int | None = None,
) -> _Collected:
    recent: tuple[DecisionRow, ...] = ()
    pending: frozenset[str] = frozenset()
    applies: dict[str, tuple[str, ...]] = {}
    audio_repairs: list[dict[str, Any]] = []
    targets: Mapping[str, str] = {}
    older_heads = older_decisions = False
    with session_factory() as session:
        repository = ActivityRepository(session)
        overview = HomeOverviewRepository(session)
        album_moves = _album_moves(session, head_limit)
        heads = overview.journal_heads(
            limit=head_limit,
            written_values=True,
            include_boundary=True,
            newest_file_sequence=newest_file_sequence,
        )
        # The next older entry of each journal: it tells whether a row goes on before the window.
        counts: Counter[str] = Counter()
        in_window: list[JournalHead] = []
        beyond: list[JournalHead] = []
        for head in heads:
            counts[head.journal] += 1
            (in_window if counts[head.journal] <= head_limit else beyond).append(head)
        older_heads = check_bounds and bool(beyond)
        heads = overview.whole_selections(tuple(in_window))
        included = {head.operation_id for head in heads if head.selection_id}
        beyond = [head for head in beyond if head.operation_id not in included]
        cover_parents = repository.cover_parents(
            [head.operation_id for head in heads if head.transaction_kind == "artwork_apply"]
        )
        laps.lap("journal_heads", journal_heads=len(heads))
        # A single-file write's facts come with its head (the same row).
        facts: dict[str, FileWriteFacts] = {
            head.operation_id: FileWriteFacts(
                head.operation_id, head.source, head.target, *head.written, head.letter_repair
            )
            for head in (*heads, *beyond)
            if head.journal == "file" and head.written is not None
        }
        batch_of = {
            head.operation_id: (
                head.parent_operation_id
                if head.transaction_kind == "bulk_file_undo" and head.parent_operation_id
                else head.operation_id
            )
            for head in heads
            if head.journal == "bulk"
        }
        batch_rows = {
            head.operation_id: head.occurred_at for head in heads if head.journal == "bulk"
        }
        batch_ids = tuple(dict.fromkeys(batch_of.values()))
        # A member write is the batch's only when the batch is read; every batch committed since
        # the oldest single-file write read can hold one.
        file_times = [head.occurred_at for head in (*heads, *beyond) if head.journal == "file"]
        since = min(file_times) if file_times else None
        recent_batches = [
            batch_of[head.operation_id]
            for head in heads
            if head.journal == "bulk" and since is not None and head.occurred_at >= since
        ]
        members = repository.bulk_members(recent_batches)
        # A stopped batch has no committed head, so the songs it wrote keep a row here. They stay
        # apart from single Review writes beside them, and each of the two keeps its own Undo.
        stopped = (
            {
                member: batch
                for batch, operations in repository.bulk_members(
                    batch.operation_id for batch in repository.stopped_review_batches()
                ).items()
                for member in operations
            }
            if file_times
            else {}
        )
        laps.lap(
            "batch_members",
            batches=len(recent_batches),
            batch_members=sum(map(len, members.values())),
        )
        decisions = repository.decision_facts(
            fact.decision_id for fact in facts.values() if fact.decision_id
        )
        laps.lap("decision_facts", decision_facts=len(decisions))
        if "decisions" in parts:
            recent = repository.recent_decisions(limit=DECISION_LIMIT + int(check_bounds))
            older_decisions = len(recent) > DECISION_LIMIT
            recent = recent[:DECISION_LIMIT]
            laps.lap("recent_decisions", recent_decisions=len(recent))
            pending = repository.pending_approvals(recent)
            laps.lap("pending_approvals", pending_approvals=len(pending))
            approvals = [
                row
                for row in recent
                if row.decision == "approved"
                and row.provider not in TRANSACTION_ONLY_PROVIDERS
                and row.origin != "full_auto"
            ]
            events = repository.apply_events_of_decisions(row.decision_id for row in approvals)
            applies = _applies_by_decision(repository, heads, members, events)
            laps.lap("decision_applies", decision_applies=len(events))
        if "tools" in parts:
            audio_repairs = _audio_repairs(session)
            laps.lap("audio_repairs", audio_repairs=len(audio_repairs))
        if "targets" in parts:
            targets = overview.undo_targets()
            laps.lap("undo_targets")
        inbox_runs = _inbox_runs_of(session, head_limit)
        laps.lap("inbox_runs", inbox_runs=len(inbox_runs))
    sources = _Sources(facts, decisions)
    runs = _chunk_runs(
        session_factory,
        heads,
        beyond,
        stopped=stopped,
        # A row of one write or decision, and a group's Undo, need no runs from before the window.
        earlier=min(head_limit, TOOL_JOURNAL_LIMIT) if "tools" in parts else 0,
    )
    laps.lap("chunk_runs", chunk_runs=len(runs.fills), earlier_runs=len(runs.earlier))
    # Adjacent edits may belong to separate confirmations. Keep each Fill together
    # and apart from ordinary edits before recent_changes folds nearby tag writes.
    # A Tag editor chunk can be one song. Keep its own receipt until we group the run.
    batches = {
        **{op: run if run in runs.fills else op for op, run in runs.of.items()},
        **runs.undos,
    }
    for head in runs.earlier:
        facts[head.operation_id] = FileWriteFacts(
            head.operation_id, head.source, head.target, *(head.written or (None,) * 4)
        )
    # Each whole-library album keeps its own confirmation receipt, even when two
    # transactions commit in the same second. Selection Rename keeps its usual grouping.
    album_ids = [head.operation_id for head in heads if head.transaction_kind == "filename_apply"]
    whole: dict[str, str] = {}
    if album_ids:
        with session_factory() as session:
            whole = {
                op: op
                for op in session.scalars(
                    text(
                        "SELECT operation_id FROM rename_batch_receipts WHERE route='copy' AND "
                        "operation_id IN (SELECT value FROM json_each(:ids))"
                    ),
                    {"ids": json.dumps(album_ids)},
                )
            }
    # So does each run of Files named as another format: its Undo takes exactly that run.
    formats = {
        head.operation_id: head.operation_id
        for head in heads
        if head.format_rename and head.transaction_kind == "filename_apply"
    }

    def source_of(head: JournalHead) -> str:
        if head.operation_id in whole:
            return "whole_rename"
        return runs.source_of(head.operation_id) or sources.of(head)

    fold = partial(
        recent_changes,
        source_of=source_of,
        # An Inbox run has its own Undo: its writes join only the writes of the same run.
        stopped={**inbox_runs, **stopped, **batches, **whole, **formats},
    )
    known = (*heads, *beyond)
    changes = fold(
        _with_their_removal((*heads, *runs.earlier), known, inbox_runs),
        members,
        limit=10 * MAX_HEAD_LIMIT,
    )
    older = fold(_with_their_removal(beyond, known, inbox_runs), members)
    changes = _with_older(_one_undo_for_each_run(changes, runs), heads, older, runs)
    review_groups = _review_groups(changes, stopped)
    laps.lap("group_changes", changes=len(changes))
    unify = _unifications(session_factory) if "unify" in parts else {}
    laps.lap("unifications", unifications=len(unify))
    decision_rows = (
        _decision_entries(recent, pending, _applied_by_decision(changes, members, applies))
        if "decisions" in parts
        else []
    )
    laps.lap("decision_rows", decision_rows=len(decision_rows))
    scan_rows, older_scans = (
        _scan_entries(session_factory, check_bounds=check_bounds)
        if "scans" in parts
        else ([], False)
    )
    laps.lap("scan_rows", scan_rows=len(scan_rows))
    workflow, full_auto_runs, older_workflow = (
        _workflow_entries(session_factory, check_bounds=check_bounds)
        if "workflow" in parts
        else ([], [], False)
    )
    laps.lap("workflow_rows", workflow_rows=len(workflow))
    tool_rows = _tool_entries(session_factory, audio_repairs) if "tools" in parts else []
    laps.lap("tool_rows", tool_rows=len(tool_rows))
    newest_undos: set[str] = set()
    before_undos = 0
    for head in heads:
        if head.transaction_kind != "file_undo" or not head.parent_operation_id:
            break
        newest_undos.add(head.parent_operation_id)
        before_undos = head.sequence - 1
    return _Collected(
        other_songs=_other_songs(session_factory, heads),
        cover_parents=cover_parents,
        parents={
            head.operation_id: head.parent_operation_id
            for head in heads
            if head.parent_operation_id
        },
        removal_tracks=_removal_tracks(session_factory, changes),
        batch_of=batch_of,
        batch_rows=batch_rows,
        batch_ids=batch_ids,
        members=dict(members),
        facts=facts,
        batch_sources={},
        changes=changes,
        review_groups=review_groups,
        latest_undos=frozenset(newest_undos),
        before_undos=before_undos,
        backups={
            head.operation_id: head.backup
            for head in heads
            if head.backup and head.transaction_kind in {"file_apply", "artwork_apply"}
        },
        cover_songs={
            head.operation_id: head.source
            for head in heads
            if head.journal == "artwork" and head.source
        },
        image_batches={
            head.operation_id: head.removal_batch
            for head in heads
            if head.transaction_kind == "folder_art_remove" and head.removal_batch
        },
        selected_renames={
            h.operation_id: h.member_count or 1
            for h in heads
            if h.journal == "filename" and h.selection_id
        },
        put_back=frozenset(
            head.parent_operation_id
            for head in heads
            if head.transaction_kind in {"file_undo", "artwork_undo", "filename_undo"}
            and head.parent_operation_id
        ),
        targets=targets,
        unify=unify,
        others=(*decision_rows, *scan_rows, *workflow, *tool_rows, *album_moves),
        runs=tuple(full_auto_runs),
        older_activity=older_heads or older_decisions or older_scans or older_workflow,
        chunk_runs=runs,
    )


def _applies_by_decision(
    repository: ActivityRepository,
    heads: Sequence[JournalHead],
    members: dict[str, tuple[str, ...]],
    events: Mapping[str, tuple[int, ...]],
) -> dict[str, tuple[str, ...]]:
    """Each decision's Apply operations among the writes read (``events``: the sequences of its
    file Apply events, from the decision index).

    A single-file write's committed event is its head, so its sequence names it without reading
    the event. For the others (a batch's members) the decision's newest Apply event is read:
    committed, it belongs to the first batch committed at or after it, whose intent is read
    (into ``members``) to make sure.
    """

    committed = {head.sequence: head.operation_id for head in heads if head.journal == "file"}
    applies: dict[str, tuple[str, ...]] = {}
    unmatched: dict[int, str] = {}
    for decision, sequences in events.items():
        known = tuple(committed[sequence] for sequence in sequences if sequence in committed)
        if known:
            applies[decision] = known
        elif sequences:
            unmatched[max(sequences)] = decision
    if not unmatched:
        return applies
    batches = sorted(
        (head.occurred_at, head.operation_id)
        for head in heads
        if head.journal == "bulk" and head.transaction_kind == "bulk_file_apply"
    )
    moments = [moment for moment, _batch in batches]
    candidates: dict[str, tuple[str, str]] = {}
    for sequence, (operation, event_type, moment) in repository.events_at(unmatched).items():
        if event_type not in COMMITTED_APPLY_EVENTS:
            continue
        position = bisect_left(moments, moment)
        if position < len(batches):
            candidates[unmatched[sequence]] = (batches[position][1], operation)
    unread = [batch for batch, _operation in candidates.values() if batch not in members]
    members.update(repository.bulk_members(unread))
    for decision, (batch, operation) in candidates.items():
        if operation in members.get(batch, ()):
            applies[decision] = (operation,)
    return applies


def _activity_page_start(
    entries: Sequence[ActivityEntry],
    offset: int,
    limit: int,
    focus: Callable[[ActivityEntry], bool] | None,
) -> int:
    if focus is not None:
        for index, entry in enumerate(entries):
            if focus(entry):
                return index // limit * limit
    if offset >= len(entries):
        return max(0, (len(entries) - 1) // limit) * limit
    return offset


def _select_write_page(
    session_factory: sessionmaker[Session],
    collected: _Collected,
    activity_filter: str,
    offset: int,
    limit: int,
    laps: _Laps,
) -> list[ActivityEntry]:
    # Only a batch within a Full Auto run's window can change the count or ordering.
    # Resolve those first, then fill in the page (the other batches always match).
    if collected.runs:
        in_runs = (
            collected.batch_of.get(change.operation_ids[0], change.operation_ids[0])
            for change in collected.changes
            if change.journal == "bulk"
            and any(
                run.started_at - BATCH_GAP <= change.first_at
                and change.last_at <= run.finished_at + BATCH_GAP
                for run in collected.runs
            )
        )
        _resolve_batches(session_factory, collected, in_runs, laps)
    entries, absorbed, _ = _build(collected)
    wanted = [entry for entry in entries if entry.in_filter(activity_filter)]
    start = _activity_page_start(wanted, offset, limit, None)
    operations = _batches_of(wanted[start : start + limit], absorbed)
    if not operations:
        return wanted
    _resolve_batches(
        session_factory,
        collected,
        (collected.batch_of.get(operation, operation) for operation in operations),
        laps,
    )
    _complete_members(session_factory, collected, operations, laps)
    entries, _, _ = _build(collected)
    return [entry for entry in entries if entry.in_filter(activity_filter)]


def _select(
    session_factory: sessionmaker[Session],
    collected: _Collected,
    *,
    limit: int,
    matches: Callable[[ActivityEntry], bool],
    batches_match: bool,
    search: tuple[str, ...],
    laps: _Laps,
    row: bool = False,
    page_offset: int | None = None,
    focus: Callable[[ActivityEntry], bool] | None = None,
) -> list[ActivityEntry]:
    """The matching rows, newest first, with what the first ``limit`` of them need read.

    A batch row whose source is not read yet may or may not match (its title, kind and filters
    follow its source, and a Full Auto run may absorb it); in a search, one whose members are
    not read yet may or may not match either (their titles, artists, albums and folders are its
    search words). Such a row counts as a match while the page is filled, newest first; then
    what the batches from the page's oldest row on need is read (``2 * BATCH_GAP`` earlier too:
    the writes a Full Auto run there could absorb) and the rows are built again, until the page
    holds no undecided row. With ``batches_match`` false (and no search) no batch row can match
    and nothing is read. ``row`` (``find_entry``: one row, found by ``matches`` whatever its
    source) reads only the batches around that row. Last, the page's batches' members are read
    (moved counts, tracks, search words).
    """

    def undecided(entry: ActivityEntry, absorbed: Mapping[str, tuple[ActivityEntry, ...]]) -> bool:
        return any(
            collected.batch_of.get(operation, operation) not in collected.batch_sources
            or (
                bool(search)
                and operation not in collected.complete
                and operation not in collected.searched
            )
            for operation in _batches_of([entry], absorbed)
        )

    while True:
        entries, absorbed, _unresolved = _build(collected)
        wanted: list[ActivityEntry] = []
        for entry in entries:
            if row or not undecided(entry, absorbed):
                accept = matches(entry)
            else:
                accept = batches_match or bool(search)
            if accept:
                wanted.append(entry)
                if page_offset is None and len(wanted) > limit:
                    break
        # The moments whose undecided batches are read now: (from, to), None for unbounded.
        window: tuple[datetime | None, datetime | None] | None
        if row:
            window = (
                (wanted[0].first_at - 2 * BATCH_GAP, wanted[0].at + 2 * BATCH_GAP)
                if wanted
                else None
            )
        elif not (batches_match or search):
            window = None
        elif page_offset is None and len(wanted) >= limit:
            window = (wanted[limit - 1].first_at - 2 * BATCH_GAP, None)
        else:
            window = (None, None)
        if window is None:
            break
        operations = [
            operation
            for operation, moment in collected.batch_rows.items()
            if (window[0] is None or moment >= window[0])
            and (window[1] is None or moment <= window[1])
        ]
        sources = [
            batch
            for operation in operations
            if (batch := collected.batch_of.get(operation, operation))
            not in collected.batch_sources
        ]
        members = (
            [
                operation
                for operation in operations
                if operation not in collected.complete and operation not in collected.searched
            ]
            if search
            else []
        )
        if not sources and not members:
            break
        _resolve_batches(session_factory, collected, sources, laps)
        if all(plain_word(word) for word in search):
            # The members whose payload holds a word: only they can add a search word.
            _search_members(session_factory, collected, members, search, laps)
        elif collected.members_read >= MEMBER_FACT_LIMIT:
            # Enough read for one search: older batches are searched by what is known of them.
            collected.complete.update(members)
        else:
            _complete_members(session_factory, collected, members, laps)
    # The page's batches: their members' paths (moved counts and folders); a search's
    # matches are decided already.
    wanted = [entry for entry in wanted if matches(entry)]
    start = 0 if page_offset is None else _activity_page_start(wanted, page_offset, limit, focus)
    if _complete_members(
        session_factory,
        collected,
        _batches_of(wanted[start : start + limit], absorbed),
        laps,
        words=False,
    ):
        entries, absorbed, _unresolved = _build(collected)
        wanted = [entry for entry in entries if matches(entry)]
        if page_offset is None:
            return wanted[: limit + 1]
    return wanted


def _other_songs(
    factory: sessionmaker[Session], heads: Sequence[JournalHead]
) -> dict[str, tuple[ActivityTrack, ...]]:
    """A cover has one recorded path. A rename has a plan for every file."""
    covers = {h.operation_id: h.source for h in heads if h.journal == "artwork" and h.source}
    renames = [h.operation_id for h in heads if h.journal == "filename"]
    if not covers and not renames:
        return {}
    with factory() as session:
        repository = ActivityRepository(session)
        names = repository.library_names(covers.values())
        result: dict[str, tuple[ActivityTrack, ...]] = {
            op: (
                ActivityTrack(
                    _file_name(path) or path, path, path, current_name=names.get(path), operation=op
                ),
            )
            for op, path in covers.items()
        }
        for op, document in repository.rename_documents(renames).items():
            result[op] = tuple(
                ActivityTrack(
                    _file_name(target) or target,
                    f"{source} → {target}",
                    target,
                    original_path=source,
                )
                for source, target in rename_paths(document)
            )
    return result


def _removal_tracks(
    session_factory: sessionmaker[Session], changes: Sequence[RecentChange]
) -> dict[str, ActivityTrack]:
    """Index completed removals before filtering. Never follow a path from the journal."""
    operations = [
        op
        for change in changes
        if change.category in {"duplicate_removal", "library_removal"} and not change.is_undo
        for op in change.operation_ids
    ]
    if not operations:
        return {}
    with session_factory() as session:
        repository = ActivityRepository(session)
        receipts = repository.removal_details(operations)
        names = repository.library_names(item["kept"] for item in receipts.values() if item["kept"])
    tracks = {}
    for op, item in receipts.items():
        path, kept = item["path"], item["kept"]
        if not path:
            continue
        removed = " · ".join(filter(None, item["removed_song"]))
        kept_name = " · ".join(filter(None, item["kept_song"]))
        destination = item["recovery"] or item["destination"]
        detail = f"Removed {path}"
        if item["recovery"]:
            detail += f" → {destination}"
        if kept_name:
            detail += f" · {kept_name}"
        if kept:
            detail += f" · Kept {kept}"
        if name := names.get(kept):
            detail += f" · In the Library now · {name}"
        if replacement := item["replacement"]:
            detail += f" · Replacement for the removed copy · {replacement}"
        if plays_to := item["plays_to"]:
            detail += f" · Plex plays went to {plays_to}"
        tracks[op] = ActivityTrack(
            removed or _file_name(path) or path,
            detail,
            path,
            kept_path=kept,
            replacement=replacement,
            plays_to=plays_to,
            current_name=name,
            kept_name=kept_name or None,
            operation=op,
            destination=destination,
        )
    return tracks


def _join_steps(entries: list[ActivityEntry], collected: _Collected) -> list[ActivityEntry]:
    """Fold only recorded relationships. Never extend the operations given to Undo."""
    owners: dict[str, str] = {}
    removals: dict[str, str] = {}
    for entry in entries:
        change = entry.change
        if not change or change.is_undo:
            continue
        for op in entry.operation_ids:
            owners[op] = entry.key
            if entry.journal == "bulk":
                for member in collected.members.get(op, ()):
                    owners[member] = entry.key
        if change.category == "duplicate_removal" and change.batch:
            removals[change.batch] = entry.key

    recovery_scope = {
        entry.key: set(entry.operation_ids) for entry in entries if entry.journal == "recovery"
    }
    songs_waiting = {
        entry.key: set(entry.operation_ids) for entry in entries if entry.journal == "file"
    }
    for entry in entries:
        if entry.change and entry.change.is_undo:
            for op in entry.operation_ids:
                given_back = collected.parents.get(op, "")
                songs_waiting.get(owners.get(given_back, ""), set()).discard(given_back)
    attached: dict[str, list[ActivityEntry]] = {}
    hidden = set()
    for entry in entries:
        if entry.journal != "artwork" or not entry.change or entry.change.is_undo:
            continue
        targets = {owners.get(collected.cover_parents.get(op, "")) for op in entry.operation_ids}
        if len(targets) == 1 and (target := targets.pop()) and target != entry.key:
            attached.setdefault(target, []).append(entry)
            hidden.add(entry.key)
            owners.update(dict.fromkeys(entry.operation_ids, target))

    for entry in entries:
        parent = removals.get(entry.duplicate_run)
        if entry.change and entry.change.is_undo:
            # A per-song receipt can be fully restored while the rest of its run still waits.
            runs = collected.chunk_runs
            if any(
                (run := runs.fill_of(op)) is not None
                and runs.fills[run].undone < runs.fills[run].count
                for op in entry.operation_ids
            ):
                continue
            targets = {owners.get(collected.parents.get(op, "")) for op in entry.operation_ids}
            if len(targets) == 1:
                parent = targets.pop()
            # The same for one song of a group: "Wrote 5 tracks" doesn't say that one came back.
            if parent and songs_waiting.get(parent):
                continue
        # A separate restore of only the songs (leaving pictures or lyrics out)
        # must still show its own outcome, including any interrupted carry.
        if (
            parent
            and entry.journal == "recovery"
            and recovery_scope.get(parent)
            != {collected.parents.get(op) for op in entry.operation_ids}
        ):
            continue
        if parent:
            attached.setdefault(parent, []).append(entry)
            hidden.add(entry.key)

    result = []
    for entry in entries:
        if entry.key in hidden:
            continue
        parts = attached.get(entry.key)
        if not parts:
            result.append(entry)
            continue
        refreshes = tuple(
            ActivityTrack(part.title, part.detail) for part in parts if part.duplicate_run
        )
        steps: list[tuple[StepJournal, str]] = []
        restored: set[str] = set()
        for part in parts:
            if not part.change:
                continue
            journal: StepJournal = part.change.journal
            for op in part.operation_ids:
                steps.append((journal, op))
                if part.change.is_undo:
                    restored.add(collected.parents[op])
        back = restored.issuperset(entry.operation_ids)
        restores = [part for part in parts if part.journal == "recovery"]
        if back and entry.journal == "recovery" and len(restores) == 1:
            # Keep the restore as the visible result. Its exact operations are also how
            # _restore_rows checks whether a kept copy still needs to give anything back.
            restore = restores[0]
            result.append(
                replace(
                    restore,
                    key=entry.key,
                    tracks=entry.tracks,
                    refreshes=refreshes,
                    related_steps=tuple(("recovery", op) for op in entry.operation_ids),
                    search_text=" ".join(
                        [entry.search_text, *(part.search_text for part in parts)]
                    ),
                    filters=tuple(
                        dict.fromkeys([*entry.filters, *(k for p in parts for k in p.filters)])
                    ),
                )
            )
            continue
        change = entry.change
        if change and back and not change.undone:
            change = replace(change, undone=True)
        result.append(
            replace(
                entry,
                change=change,
                at=max(entry.at, *(part.at for part in parts)),
                related_steps=tuple(steps),
                refreshes=refreshes,
                search_text=" ".join(
                    [entry.search_text, *(f"{p.title} {p.detail} {p.search_text}" for p in parts)]
                ).casefold(),
                filters=tuple(
                    dict.fromkeys([*entry.filters, *(k for p in parts for k in p.filters)])
                ),
                outcome="undone" if back else entry.outcome,
                undo_operation=None if back else entry.undo_operation,
                undo_operation_id=None if back else entry.undo_operation_id,
                batch_undo_operation_id=None if back else entry.batch_undo_operation_id,
            )
        )
    return _link_removals(result, collected)


def _link_removals(entries: list[ActivityEntry], collected: _Collected) -> list[ActivityEntry]:
    """Link separate receipts only within the completed, bounded recovery window."""
    removals = {
        op: row
        for row in entries
        if row.change
        and row.change.category == "duplicate_removal"
        and not row.change.is_undo
        and not row.at_least
        for op in row.operation_ids
    }
    links: dict[str, list[ActivityLink]] = {}
    linked = {}
    for restore in entries:
        change = restore.change
        if not change or change.category != "duplicate_removal" or not change.is_undo:
            continue
        parents = tuple(collected.parents.get(op, "") for op in restore.operation_ids)
        if not parents or restore.at_least or len(set(parents)) != len(parents):
            continue
        removal = removals.get(parents[0])
        if removal is None or any(removals.get(op) is not removal for op in parents):
            continue
        tracks = tuple(
            collected.removal_tracks[op] for op in parents if op in collected.removal_tracks
        )
        links.setdefault(removal.key, []).append(
            ActivityLink(restore.operation_ids[0], restore.at, parents)
        )
        linked[restore.key] = replace(
            restore,
            links=(ActivityLink(parents[0], removal.at, removal.operation_ids),),
            tracks=tracks or restore.tracks,
            search_text=" ".join(
                [restore.search_text, *(f"{t.title} {t.detail}" for t in tracks)]
            ).casefold(),
        )
    if not links:
        return entries
    for row in entries:
        if row.key not in links or not isinstance(row.description, WriteDescription):
            continue
        related = links[row.key]
        back = len({op for link in related for op in link.copies})
        linked[row.key] = replace(
            row,
            links=tuple(related),
            in_part=True,
            description=replace(row.description, already_back=back),
            outcome="undone" if back == row.count else row.outcome,
        )
    return [linked.get(row.key, row) for row in entries]


def _inbox_runs_of(session: Session, limit: int) -> dict[str, str]:
    """The Inbox run of each journal operation. Runs a few minutes apart, and a change the person
    made beside them, stay rows of their own in every view, also after one of them came back."""
    found: dict[str, str] = {}
    for run_id, steps, back in InboxRepository(session).operations(limit):
        found.update(dict.fromkeys(steps, f"inbox:{run_id}"))
        # A song that came back leaves the row of its run, which keeps the Undo of the others.
        found.update(dict.fromkeys(back, f"inbox:{run_id}:back"))
    return found


def _with_their_removal(
    heads: Sequence[JournalHead], known: Sequence[JournalHead], inbox_runs: Mapping[str, str]
) -> tuple[JournalHead, ...]:
    """Undo of an Inbox song brings its library copy back first, and the lyrics only after the
    song's own move. Under the number of their removal these are one row again, as it is."""
    numbers = {head.operation_id: head.removal_batch for head in known if head.removal_batch}
    inbox = {number for operation, number in numbers.items() if operation in inbox_runs}
    return tuple(
        replace(head, removal_batch=number)
        if head.transaction_kind == "duplicate_restore"
        and (number := numbers.get(head.parent_operation_id or "")) in inbox
        else head
        for head in heads
    )


def _inbox_operations(session: Session, limit: int) -> dict[str, tuple[str, str, int, bool]]:
    """Link journal operations to their saved Inbox receipts, never by time or filename."""
    repo = InboxRepository(session)
    rows, total = repo.page(limit=limit)
    songs = [row for row in rows if row.run_id and row.state != "undone"]
    saved = repo.receipts(songs)
    counts = Counter(row.run_id for row in songs)
    incomplete = {row.run_id for row in songs if row.state == "working" or row.id not in saved}
    if total > limit and rows:
        incomplete.add(rows[-1].run_id)
    operations: dict[str, tuple[str, str, int, bool]] = {}
    for row in songs:
        for operation in step_operations(saved.get(row.id, {})):
            operations[operation] = (
                row.run_id,
                str(row.folder),
                counts[row.run_id],
                row.run_id not in incomplete,
            )
    return operations


def _fold_inbox(entries: list[ActivityEntry], collected: _Collected) -> list[ActivityEntry]:
    from beatneat.ui.messages_inbox import INBOX_HEADING, INBOX_SONGS

    parts: dict[str, list[ActivityEntry]] = {}
    other = []
    for entry in entries:
        owner = collected.inbox.get(entry.operation_ids[0]) if entry.operation_ids else None
        if owner and all(collected.inbox.get(op) == owner for op in entry.operation_ids):
            parts.setdefault(owner[0], []).append(entry)
        else:
            other.append(entry)
    for run_id, group in parts.items():
        group.sort(key=lambda part: part.at, reverse=True)
        operations = tuple(dict.fromkeys(op for part in group for op in part.operation_ids))
        _, folder, count, complete = collected.inbox[operations[0]]
        other.append(
            ActivityEntry(
                key=f"inbox:{run_id}",
                kind="write",
                filters=("file_changes",),
                title=f"{INBOX_HEADING()} · {INBOX_SONGS(n=count)}",
                detail=folder,
                at=group[0].at,
                first_at=min(part.first_at for part in group),
                journal="inbox",
                operation_ids=operations,
                count=count,
                writes_files=True,
                in_part=not complete
                or any(part.in_part or part.outcome != "done" for part in group),
                source="inbox",
                search_text=" ".join([folder.casefold(), *(part.search_text for part in group)]),
                song_names=tuple(name for part in group for name in part.song_names),
                undo_operation="library.intake.undo.preview" if complete else None,
                undo_operation_id=run_id if complete else None,
                inbox_parts=tuple(group),
            )
        )
    return other


def _build(
    collected: _Collected,
) -> tuple[list[ActivityEntry], dict[str, tuple[ActivityEntry, ...]], set[str]]:
    """Every row, newest first; the writes each Full Auto run row absorbed; and the keys of the
    batch rows whose source is not read yet (built as Review's for now). Pure and cheap."""

    entries: list[ActivityEntry] = []
    unresolved: set[str] = set()
    for change in collected.changes:
        if change.journal == "bulk":
            batch = collected.batch_of.get(change.operation_ids[0], change.operation_ids[0])
            source = collected.batch_sources.get(batch)
            if source is None:
                unresolved.add(change.key)
            change = replace(change, source=source or "review")
        entries.append(
            _change_entry(
                change,
                removal_tracks=collected.removal_tracks,
                other_songs=collected.other_songs,
                facts=collected.facts,
                members=collected.members,
                targets=collected.targets,
                unify=collected.unify,
                paths=collected.paths,
                group_id=collected.review_groups.get(change.key),
            )
        )
    entries.extend(collected.others)
    entries = _join_steps(entries, collected)
    folded, absorbed = _fold_full_auto_runs(entries, collected.runs)
    folded = _fold_chunk_runs(folded, collected.chunk_runs)
    if collected.inbox:
        folded = _fold_inbox(folded, collected)

    def order(entry: ActivityEntry) -> tuple[datetime, str, int, str]:
        change = entry.description
        place = change.addition_order if isinstance(change, ProgramChange) else 0
        return entry.at, entry.key.partition(":")[0], place, entry.key

    folded.sort(key=order, reverse=True)
    return folded, absorbed, unresolved


def clear_fact_cache() -> None:
    """Forget the cached facts of committed file writes (measurements of a cold read, tests)."""

    with _FACT_CACHE_LOCK:
        _FACT_CACHE.clear()
        _PATH_CACHE.clear()
        _TRIM_CACHE.clear()
    clear_program_cache()


def _fact_cache(session: Session) -> dict[str, FileWriteFacts]:
    with _FACT_CACHE_LOCK:
        return _FACT_CACHE.setdefault(session.get_bind(), {})


def _remember[T](cache: dict[str, T], fresh: Mapping[str, T]) -> None:
    # A large batch still reaches the caller in full. Repeated reads of it need all its
    # members, so keeping part of it in the process-wide cache would not save a read.
    if len(fresh) > FACT_CACHE_LIMIT:
        return
    with _FACT_CACHE_LOCK:
        if len(cache) + len(fresh) > FACT_CACHE_LIMIT:
            cache.clear()
        cache.update(fresh)


def _cached(
    cache: dict[str, FileWriteFacts], operations: Iterable[str]
) -> dict[str, FileWriteFacts]:
    # .get, not a membership test and an index: another reader thread may clear the cache.
    return {
        operation: fact for operation in operations if (fact := cache.get(operation)) is not None
    }


def _cached_facts(
    session: Session, repository: ActivityRepository, operation_ids: Iterable[str]
) -> dict[str, FileWriteFacts]:
    """These writes' facts, read once per database engine (``_FACT_CACHE``).

    Only committed writes have facts; an operation without one is read again next time (it
    may commit later).
    """

    cache = _fact_cache(session)
    wanted = list(dict.fromkeys(operation for operation in operation_ids if operation))
    found = _cached(cache, wanted)
    missing = [operation for operation in wanted if operation not in found]
    if missing:
        fresh = repository.file_write_facts(missing)
        _remember(cache, fresh)
        found.update(fresh)
    return found


def _cached_member_facts(
    session: Session, repository: ActivityRepository, members: Sequence[str]
) -> dict[str, FileWriteFacts]:
    """One batch's members' facts (``ActivityRepository.member_facts``: a range of the journal,
    not one lookup per member), read once per database engine."""

    cache = _fact_cache(session)
    found = _cached(cache, members)
    if len(found) < len(set(members)):
        fresh = repository.member_facts(members)
        _remember(cache, fresh)
        found.update(fresh)
    return found


def _cached_member_paths(
    session: Session, repository: ActivityRepository, members: Sequence[str]
) -> dict[str, tuple[str | None, str | None]]:
    """One batch's members' source and target paths (``ActivityRepository.member_paths``),
    read once per database engine."""

    with _FACT_CACHE_LOCK:
        cache = _PATH_CACHE.setdefault(session.get_bind(), {})
    found = {member: pair for member in members if (pair := cache.get(member)) is not None}
    if len(found) < len(set(members)):
        fresh = repository.member_paths(members)
        _remember(cache, fresh)
        found.update(fresh)
    return found


def _resolve_batches(
    session_factory: sessionmaker[Session],
    collected: _Collected,
    batches: Iterable[str],
    laps: _Laps,
) -> None:
    """Read these batches' sources: their intents (when not read) and their first members'
    facts and decisions."""

    wanted = [batch for batch in dict.fromkeys(batches) if batch not in collected.batch_sources]
    if not wanted:
        return
    with session_factory() as session:
        repository = ActivityRepository(session)
        unread = [batch for batch in wanted if batch not in collected.members]
        collected.members.update(repository.bulk_members(unread))
        firsts = {
            batch: collected.members[batch][0] for batch in wanted if collected.members.get(batch)
        }
        collected.facts.update(
            _cached_facts(
                session,
                repository,
                [first for first in firsts.values() if first not in collected.facts],
            )
        )
        decisions = repository.decision_facts(
            fact.decision_id
            for first in firsts.values()
            if (fact := collected.facts.get(first)) is not None and fact.decision_id
        )
    sources = _Sources(collected.facts, decisions)
    for batch in wanted:
        first = firsts.get(batch)
        collected.batch_sources[batch] = sources.of_file(first) if first else "review"
    laps.lap("batch_sources", batch_sources=len(wanted))


def _search_members(
    session_factory: sessionmaker[Session],
    collected: _Collected,
    batches: Iterable[str],
    words: Sequence[str],
    laps: _Laps,
) -> None:
    """Read these batches' members for a search (``ActivityRepository.member_search``): every
    member's paths, and the facts of those whose payload holds one of the search's plain words;
    a member without any adds no search word, so the batches' rows are decided."""

    wanted = [
        batch
        for batch in dict.fromkeys(batches)
        if batch not in collected.complete and batch not in collected.searched
    ]
    if not wanted:
        return
    read = 0
    with session_factory() as session:
        repository = ActivityRepository(session)
        unread = [batch for batch in wanted if batch not in collected.members]
        collected.members.update(repository.bulk_members(unread))
        cache = _fact_cache(session)
        for batch in wanted:
            members = collected.members.get(batch, ())
            unknown = [member for member in members if member not in collected.facts]
            known = _cached(cache, unknown)
            collected.facts.update(known)
            rest = [member for member in unknown if member not in known]
            if rest:
                paths, fresh = repository.member_search(rest, words)
                _remember(cache, fresh)
                collected.facts.update(fresh)
                collected.paths.update(paths)
                read += len(fresh)
    # Every member's paths are read too: the page needs no other read for its moved counts.
    collected.searched.update(wanted)
    collected.pathed.update(wanted)
    laps.lap("member_candidates", member_candidates=read)


def _batches_of(
    entries: Iterable[ActivityEntry], absorbed: Mapping[str, tuple[ActivityEntry, ...]]
) -> list[str]:
    """The batches whose members these rows (and the writes their Full Auto runs absorbed)
    describe."""

    batches: list[str] = []
    for entry in entries:
        for row in (entry, *absorbed.get(entry.key, ())):
            if row.change is not None and row.change.journal == "bulk":
                batches.extend(row.change.operation_ids)
    return batches


def _complete_members(
    session_factory: sessionmaker[Session],
    collected: _Collected,
    batches: Iterable[str],
    laps: _Laps,
    *,
    words: bool = True,
) -> bool:
    """Read these batches' members: their facts (``words``: the titles, artists and albums a
    search matches) or only their paths (moved counts and folder words, half the work); True
    when anything new was read."""

    done = collected.complete if words else collected.complete | collected.pathed
    wanted = [batch for batch in dict.fromkeys(batches) if batch not in done]
    if not wanted:
        return False
    read = 0
    with session_factory() as session:
        repository = ActivityRepository(session)
        unread = [batch for batch in wanted if batch not in collected.members]
        collected.members.update(repository.bulk_members(unread))
        for batch in wanted:
            members = collected.members.get(batch, ())
            if words:
                if any(member not in collected.facts for member in members):
                    collected.facts.update(_cached_member_facts(session, repository, members))
                    read += len(members)
            elif any(
                member not in collected.facts and member not in collected.paths
                for member in members
            ):
                collected.paths.update(_cached_member_paths(session, repository, members))
                read += len(members)
    (collected.complete if words else collected.pathed).update(wanted)
    collected.members_read += read
    phase = "member_facts" if words else "member_paths"
    laps.lap(phase, **{phase: read})
    return read > 0


# Sources of writes ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Sources:
    facts: Mapping[str, FileWriteFacts]
    decisions: Mapping[str, Any]

    def of(self, head: JournalHead) -> str:
        # A file Undo's manifest is its Apply's (``validate_file_undo_payload``), so its own
        # facts name the Apply's decision. A batch's source is read when its row needs it
        # (``_resolve_batches``); a batch never folds with another row, so it is left blank.
        if head.journal == "file":
            return self.of_file(head.operation_id)
        if head.journal == "bulk":
            return ""
        return FORMAT_RENAME if head.format_rename else head.journal

    def of_file(self, operation: str) -> str:
        fact = self.facts.get(operation)
        decision = self.decisions.get(fact.decision_id) if fact and fact.decision_id else None
        if decision is None:
            return "review"
        if fact and fact.letter_repair and decision.provider == TAG_EDITOR_WRITE_PROVIDER:
            return LETTER_REPAIR
        if decision.provider == INBOX_WRITE_PROVIDER or decision.provider in TOOL_SOURCES:
            return str(decision.provider)
        if decision.origin == "full_auto":
            return "full_auto"
        return "review"


# Writes ---------------------------------------------------------------------------------------


def _undo_rows(
    session_factory: sessionmaker[Session],
    rows: Sequence[ActivityEntry],
    collected: _Collected,
) -> tuple[ActivityEntry, ...]:
    """The rows shown, each with what its Undo takes now."""

    folders: dict[Path, Any] = {}
    shown = [
        _cover_undo_row(session_factory, row, collected, folders)
        if row.undo_operation == COVER_UNDO
        else row
        for row in _review_undo_rows(session_factory, rows, collected, folders)
    ]
    for index, row in enumerate(shown):
        if (
            row.source == "whole_rename"
            and row.undo_operation
            and row.change
            and row.change.batch
            and all(op in collected.selected_renames for op in row.operation_ids)
        ):
            parts = tuple(
                ActivityChunk(op, collected.selected_renames[op], row.undo_operation)
                for op in row.operation_ids
                if op not in collected.put_back
            )
            shown[index] = replace(
                row, undo_operation_id=row.change.batch if parts else None, undo_parts=parts
            )
    return without_moved_undos(
        session_factory,
        _artist_undo_rows(
            session_factory,
            _image_undo_rows(
                session_factory, _restore_rows(session_factory, shown), collected.image_batches
            ),
        ),
    )


def _restore_rows(
    session_factory: sessionmaker[Session], rows: Sequence[ActivityEntry]
) -> Sequence[ActivityEntry]:
    """0.9.10: a restore that broke off before its kept copy gave everything back says so."""

    restores = {
        index: row.operation_ids
        if row.change.is_undo
        else tuple(op for journal, op in row.related_steps if journal == "recovery")
        for index, row in enumerate(rows)
        if row.change is not None
        and row.change.category == "duplicate_removal"
        and (row.change.is_undo or any(j == "recovery" for j, _ in row.related_steps))
    }
    if not restores:
        return rows
    unfinished = unfinished_restores(session_factory, chain.from_iterable(restores.values()))
    result = list(rows)
    for index, operations in restores.items():
        row = rows[index]
        if unfinished.isdisjoint(operations) or not isinstance(row.description, WriteDescription):
            continue
        result[index] = replace(
            row,
            detail=f"{row.detail} · {CARRY_UNFINISHED_TEXT}",
            description=replace(row.description, carry_unfinished=True),
        )
    return result


def _image_undo_rows(
    session_factory: sessionmaker[Session],
    rows: Sequence[ActivityEntry],
    batches: Mapping[str, str],
) -> Sequence[ActivityEntry]:
    """0.9.9: folder images come back while one of their batch is in managed recovery (Windows
    restores what went to its Recycle Bin)."""

    from beatneat.application.folder_art import FolderArtJournal

    shown = {
        index: batches[row.operation_ids[0]]
        for index, row in enumerate(rows)
        if row.change is not None
        and row.change.category == "folder_art"
        and not row.change.is_undo
        and row.operation_ids[0] in batches
    }
    if not shown:
        return rows
    left = FolderArtJournal(session_factory).image_restores(shown.values())
    result = list(rows)
    for index, batch in shown.items():
        if images := left.get(batch):
            part = ActivityChunk(batch, len(images), FOLDER_IMAGE_UNDO, title=rows[index].detail)
            result[index] = replace(
                rows[index],
                undo_operation=FOLDER_IMAGE_UNDO,
                undo_operation_id=batch,
                undo_parts=(part,),
                image_restores=tuple(images),
            )
    return result


def _cover_undo_row(
    session_factory: sessionmaker[Session],
    row: ActivityEntry,
    collected: _Collected,
    folders: dict[Path, Any],
) -> ActivityEntry:
    """0.9.9: each cover has its own Undo, so the row of several takes them one after the other,
    newest first. Looks at the backups' names, never at their contents."""

    from beatneat.application.stopped_batch_undo import no_backup_left

    left = [op for op in row.operation_ids if op not in collected.put_back]
    backups = collected.backups
    missing = {op for op in left if op in backups and no_backup_left([Path(backups[op])], folders)}
    if missing:
        missing.difference_update(recorded(session_factory, missing))
    # Never skip a missing newer backup and offer an earlier cover of that same file.
    blocked: set[str] = set()
    offered, excluded = [], []
    for op in left:
        song = collected.cover_songs.get(op, "")
        part = ActivityChunk(op, 1, COVER_UNDO, title=song)
        if op in missing or _path_key(song) in blocked:
            blocked.add(_path_key(song))
            excluded.append(part)
        else:
            offered.append(part)
    parts = tuple(offered)
    gone = not parts
    if len(row.operation_ids) == 1:
        return (
            replace(
                row, undo_operation=None, undo_operation_id=None, excluded_covers=tuple(excluded)
            )
            if gone
            else replace(row, undo_parts=parts)
        )
    count = len(row.operation_ids) - len(left)
    return replace(
        row,
        title=f"{row.title} · {count:,} already put back" if count else row.title,
        detail=f"{row.detail} · None of the songs left has a backup to go back to."
        if gone
        else row.detail,
        description=(
            replace(row.description, already_back=count, group_unavailable=gone)
            if isinstance(row.description, WriteDescription)
            else row.description
        ),
        undo_operation=None if gone else COVER_UNDO,
        undo_parts=parts,
        excluded_covers=tuple(excluded),
    )


def _artist_undo_rows(
    session_factory: sessionmaker[Session], rows: Sequence[ActivityEntry]
) -> tuple[ActivityEntry, ...]:
    """0.9.9: the row of a run of Plex artist items has the Undo of all it repaired, for as long as
    one of them can go back. Reads the journal of the runs shown, and only when there is one."""

    runs = {
        row.operation_ids[0]
        for row in rows
        if row.source == "plex_sync"
        and isinstance(row.description, WorkflowDescription)
        and row.description.name == PLEX_ARTIST_RUN
        and row.description.state != "STARTED"
    }
    if not runs:
        return tuple(rows)
    repairs: dict[str, list[PlexArtistRepairOperation]] = {}
    for repair in PlexArtistRepairEventStore(session_factory).of_batches(runs):
        repairs.setdefault(repair.batch_id or "", []).append(repair)
    return tuple(
        _artist_undo_row(row, repairs[row.operation_ids[0]])
        if row.source == "plex_sync" and row.operation_ids[0] in repairs
        else row
        for row in rows
    )


def _artist_undo_row(
    row: ActivityEntry, repairs: Sequence[PlexArtistRepairOperation]
) -> ActivityEntry:
    left = [repair for repair in repairs if repair.undo_available]
    count = sum(repair.state == "UNDONE" for repair in repairs)
    if count and not left:
        return replace(row, outcome="undone", detail=f"{row.detail} · undone later")
    description = row.description
    if count and isinstance(description, WorkflowDescription):
        description = replace(description, already_back=count)
    return replace(
        row,
        title=f"{row.title} · {count:,} already put back" if count else row.title,
        description=description,
        undo_operation=PLEX_ARTIST_UNDO if left else None,
        undo_operation_id=row.operation_ids[0] if left else None,
        undo_parts=tuple(
            ActivityChunk(repair.operation_id, 1, PLEX_ARTIST_UNDO, title=_artist_title(repair))
            for repair in left
        ),
    )


def _artist_title(repair: PlexArtistRepairOperation) -> str:
    return str(repair.before.get("title") or repair.artist_rating_key)


def _review_undo_rows(
    session_factory: sessionmaker[Session],
    rows: Sequence[ActivityEntry],
    collected: _Collected,
    folders: dict[Path, Any] | None = None,
) -> tuple[ActivityEntry, ...]:
    """Only the visible Review groups need backup checks. Looks at names, never at contents.
    ``folders``: the answers of the recovery folders (``no_backup_left``)."""
    shown = {
        index: tuple(op for op in row.operation_ids if op not in collected.put_back)
        for index, row in enumerate(rows)
        if row.batch_undo_operation_id and row.batch_undo_operation_id.startswith("activity-")
    }
    if not shown:
        return tuple(rows)
    from beatneat.application.stopped_batch_undo import no_backup_left

    backups = collected.backups
    result = list(rows)
    for index, remaining in shown.items():
        row = rows[index]
        count = len(row.operation_ids) - len(remaining)
        blocked = None
        if not remaining:
            blocked = "All the songs in this group are already back."
        elif (
            backups.keys() >= set(remaining)
            and no_backup_left((Path(backups[op]) for op in remaining), folders)
            and not recorded(session_factory, remaining)
        ):
            blocked = "None of the songs left has a backup to go back to."
        result[index] = replace(
            row,
            title=f"{row.title} · {count:,} already put back" if count else row.title,
            description=(
                replace(row.description, already_back=count, group_unavailable=blocked is not None)
                if isinstance(row.description, WriteDescription)
                else row.description
            ),
            detail=" · ".join(part for part in (row.detail, blocked) if part),
            batch_undo_blocked=blocked,
        )
    return tuple(result)


def _review_groups(changes: Sequence[RecentChange], stopped: Mapping[str, str]) -> dict[str, str]:
    """Name only the exact individual Review writes folded into a row, in display order. The
    writes a stopped Bulk Apply kept have that batch's own Undo."""
    grouped = [
        change
        for change in changes
        if change.source == "review"
        and change.journal == "file"
        and change.category == "tags"
        and not change.is_undo
        and len(change.operation_ids) > 1
        and stopped.keys().isdisjoint(change.operation_ids)
    ]
    return {
        change.key: "activity-"
        + hashlib.sha256(
            json.dumps(change.operation_ids, separators=(",", ":")).encode()
        ).hexdigest()
        for change in grouped
    }


def _review_albums(
    parent: str, operations: tuple[str, ...], releases: Mapping[str, tuple[str, str]]
) -> Iterator[tuple[str, str, tuple[str, ...]]]:
    """Exact, newest-first subsets of an intact Review row, including songs since restored."""
    albums: dict[str, list[str]] = {}
    for operation in operations:
        if operation in releases:
            albums.setdefault(releases[operation][0], []).append(operation)
    for release, songs in albums.items():
        if len(songs) < 2:
            continue
        identity = json.dumps([parent, release, songs], separators=(",", ":")).encode()
        yield (
            "activity-" + hashlib.sha256(identity).hexdigest(),
            releases[songs[0]][1],
            tuple(songs),
        )


def _review_members(
    session_factory: sessionmaker[Session], collected: _Collected, operation_id: str
) -> tuple[str, ...]:
    """Resolve only a group reconstructed from history, never a caller's list."""
    groups = collected.review_groups
    for change in collected.changes:
        if groups.get(change.key) == operation_id:
            return change.operation_ids[::-1]
    candidates = [
        change for change in collected.changes if change.key in groups and not change.more
    ]
    with session_factory() as session:
        releases = ActivityRepository(session).written_releases(
            op for change in candidates for op in change.operation_ids
        )
    for change in candidates:
        for group, _, members in _review_albums(groups[change.key], change.operation_ids, releases):
            if group == operation_id:
                return members[::-1]
    return ()


def review_group_members(
    session_factory: sessionmaker[Session],
    operation_id: str,
    *,
    continuing: tuple[str, ...] | None = None,
) -> tuple[str, ...]:
    """Rebuild a group from the journals. A different or expired row cannot authorize Undo."""
    collected = _collect(
        session_factory, head_limit=MAX_HEAD_LIMIT, laps=_Laps(None), parts=frozenset()
    )
    members = _review_members(session_factory, collected, operation_id)
    if members:
        return members if not continuing or members == continuing else ()
    if continuing is None:
        return ()
    # The row's own Undos and whatever was written since took places in Activity's window. Read
    # the journal as it stood when the row's newest song was written: a paused run knows that
    # song. A synchronous call (or a crash before a first result) has no song list, so only the
    # newest Undos, one after the other, are looked past, and each must belong to the row. In
    # both cases the *same* ordered row has to come out.
    if continuing:
        with session_factory() as session:
            newest = HomeOverviewRepository(session).file_write_sequence(continuing[-1])
    else:
        newest = collected.before_undos
    if not newest:
        return ()
    original = _collect(
        session_factory,
        head_limit=MAX_HEAD_LIMIT,
        laps=_Laps(None),
        parts=frozenset(),
        newest_file_sequence=newest,
    )
    members = _review_members(session_factory, original, operation_id)
    if members == continuing if continuing else collected.latest_undos.issubset(members):
        return members
    return ()


def _change_entry(
    change: RecentChange,
    *,
    facts: Mapping[str, FileWriteFacts],
    members: Mapping[str, tuple[str, ...]],
    targets: Mapping[str, str],
    unify: Mapping[str, tuple[str, str]],
    paths: Mapping[str, tuple[str | None, str | None]] | None = None,
    group_id: str | None = None,
    removal_tracks: Mapping[str, ActivityTrack] | None = None,
    other_songs: Mapping[str, tuple[ActivityTrack, ...]] | None = None,
) -> ActivityEntry:
    source = change.source
    file_operations = _file_operations(change, members)
    known_paths = paths or {}

    def member_paths(operation: str) -> tuple[str | None, str | None] | None:
        # A member's facts, or (a page read without a search) its paths alone.
        fact = facts.get(operation)
        return (fact.source, fact.target) if fact is not None else known_paths.get(operation)

    moved = change.moved
    if change.category == "batch":
        moved = sum(
            1
            for operation in file_operations
            if (pair := member_paths(operation)) is not None
            and pair[0] is not None
            and pair[1] is not None
            and _folder_key(pair[0]) != _folder_key(pair[1])
        )
    category = change.category
    count = change.count
    filters: list[str] = ["file_changes"]
    kind: RowKind = "write"
    # 0.9.10: "at least 1,000 files" when older ones of the same group were not read.
    least = "at least " if change.more else ""
    title = _write_title(change, least)
    unified_artist: str | None = None
    detail_parts: list[str] = []
    undo_operation = undo_operation_for(change, targets)
    if not change.is_undo and not change.undone:
        if source == "whole_rename":
            undo_operation = "library.rename.undo"
        elif source in {COVERS, FORMAT_RENAME}:
            undo_operation = TOOL_UNDO_OPERATIONS[source]
    undo_operation_id = change.operation_id if undo_operation is not None else None
    if category in {"tags", "batch"}:
        if source in _TOOL_TITLES:
            filters.append("tools")
            kind = "tool"
            phrase = _TOOL_TITLES[source][1 if change.is_undo else 0]
            title = phrase.format(n=least + plural(count, "file"))
            detail_parts.append(TOOL_SOURCES[source])
            if not change.is_undo and change.operation_id is not None and not change.undone:
                tool_operation = change.operation_id
                if source == ARTIST_NAMES_PROVIDER:
                    unification = unify.get(change.operation_id)
                    tool_operation = unification[0] if unification else ""
                    if unification:
                        unified_artist = unification[1]
                        title = f"Unified artist names: {unified_artist}"
                undo_operation = TOOL_UNDO_OPERATIONS.get(source) if tool_operation else None
                undo_operation_id = tool_operation or None
        elif source == DUPLICATE_COPIES_PROVIDER:
            filters.append("duplicates")
            detail_parts.append("Duplicates")
        elif source == INBOX_WRITE_PROVIDER:
            from beatneat.ui.messages_pages import ACTIVITY_INBOX_FOLDER

            detail_parts.append(ACTIVITY_INBOX_FOLDER())
        elif source == "full_auto":
            detail_parts.append("From Full Auto")
        else:
            detail_parts.append("From Review")
        if change.is_undo:
            detail_parts.append("files and paths restored from verified backups")
        else:
            tagged = f"{least}{plural(count, 'file')} tagged"
            if moved:
                tagged += f", {moved:,} moved to album folders"
            detail_parts.append(tagged)
            # The journal proves verification, not retention after projection. Activity
            # must not probe a recovery drive to describe an earlier write.
            detail_parts.append("files verified")
    elif category == "artwork":
        detail_parts.append(
            "covers restored from their backups"
            if change.is_undo
            else "embedded in the files · files verified"
        )
    elif category == "filename":
        detail_parts.append(
            "original names restored" if change.is_undo else "names only; tags unchanged"
        )
    elif category == "duplicate_removal":
        filters.append("duplicates")
        kind = "duplicates"
        detail_parts.append(
            "restored from the recovery folder"
            if change.is_undo
            else "moved to the Recycle Bin or the recovery folder"
        )
    elif category == "folder_art":
        filters.append("tools")
        kind = "tool"
        detail_parts.append(
            "restored from the recovery folder"
            if change.is_undo
            else "Folder posters · kept in the recovery folder"
        )
    else:  # library_removal
        detail_parts.append("to the Recycle Bin or the recovery folder")
    if change.undone:
        detail_parts.append("undone later")
    if change.more:
        detail_parts.append(
            "the older ones are in All journal entries"
            if (group_id is None and source != COVERS) or change.is_undo or change.undone
            else f"Undo takes back only these {count:,}, the older ones are in All journal entries"
        )
    if change.name and category not in {"tags", "batch"}:
        detail_parts.insert(0, change.name)
    tracks: tuple[ActivityTrack, ...] = ()
    search: list[str] = []
    names: list[str] = []
    for operation in file_operations:
        fact = facts.get(operation)
        if fact is not None:
            search.extend(value for value in (fact.title, fact.artist, fact.album) if value)
        pair = member_paths(operation)
        if pair is not None:
            search.extend(value for value in pair if value)
            if len(names) < 3:
                name = (fact.title if fact else None) or _file_name(pair[1] or pair[0])
                if name:
                    names.append(name)
    if change.path:
        search.extend(_folder_words(change.path))
        if change.name:
            search.append(change.name)
    single = facts.get(change.operation_id) if change.operation_id is not None else None
    if other_songs and category in {"filename", "artwork"} and not change.is_undo:
        tracks = tuple(track for op in change.operation_ids for track in other_songs.get(op, ()))
        names = [track.title for track in tracks[:3]]
        search.extend(f"{track.detail} {track.current_name or ''}" for track in tracks)
    elif (
        category in {"duplicate_removal", "library_removal"}
        and not change.is_undo
        and removal_tracks
    ):
        tracks = tuple(removal_tracks[op] for op in change.operation_ids if op in removal_tracks)
        search.extend(f"{track.title} {track.detail}" for track in tracks)
        names = list(
            dict.fromkeys(
                (
                    track.current_name
                    if not track.kept_name and track.current_name
                    else track.title
                ).split(" · ")[0]
                for track in tracks
            )
        )
    elif count == 1 and single is not None:
        tracks = (_file_track(single, undo=change.is_undo),)
    elif change.path and change.name:
        tracks = (ActivityTrack(change.name, "", change.path),)
    return ActivityEntry(
        key=f"{change.journal}:{change.operation_ids[0]}",
        kind=kind,
        filters=tuple(filters),
        title=title,
        detail=" · ".join(part for part in detail_parts if part),
        at=change.last_at,
        first_at=change.first_at,
        outcome="undone" if change.undone else "done",
        journal=change.journal,
        operation_ids=change.operation_ids,
        count=count,
        writes_files=True,
        source=source,
        search_text=" ".join(search).casefold(),
        undo_operation=undo_operation,
        undo_operation_id=undo_operation_id,
        change=change,
        song_names=tuple(names),
        batch_undo_operation_id=None if change.undone else group_id,
        at_least=change.more,
        description=WriteDescription(moved, unified_artist, at_least=change.more),
        tracks=tracks,
    )


def _write_title(change: RecentChange, least: str) -> str:
    count = change.count
    if change.category in {"tags", "batch"}:
        return f"{'Restored' if change.is_undo else 'Wrote'} {least}{plural(count, 'track')}"
    if change.category == "artwork":
        if change.is_undo:
            return f"Restored {least}{plural(count, 'track')} from cover backups"
        return f"Embedded {least}{plural(count, 'cover')}"
    if change.category == "filename":
        verb = "Restored names of" if change.is_undo else "Renamed"
        return f"{verb} {least}{plural(count, 'file')}"
    if change.category == "duplicate_removal":
        noun = least + plural(count, "duplicate copy", "duplicate copies")
        return f"Restored {noun}" if change.is_undo else f"Recycled {noun}"
    if change.category == "folder_art":
        if change.is_undo:
            return f"Restored {least}{plural(count, 'image')}"
        return f"Moved {least}{plural(count, 'folder image')} to recovery"
    return f"Recycled {least}{plural(count, 'file')}"


def _file_track(
    fact: FileWriteFacts, *, undo: bool, changes: tuple[FieldChange, ...] = ()
) -> ActivityTrack:
    # The tag editor's manifest labels the original file. Its patch names the new title.
    updated = {change.field: change.after for change in changes}
    title = updated.get("title", fact.title) or _file_name(fact.target or fact.source) or "A file"
    if artist := updated.get("artist", fact.artist):
        title = f"{title} · {artist}"
    moved = (
        fact.source is not None
        and fact.target is not None
        and _folder_key(fact.source) != _folder_key(fact.target)
    )
    renamed = (
        fact.source is not None
        and fact.target is not None
        and not moved
        and _path_key(fact.source) != _path_key(fact.target)
    )
    if undo:
        detail = "restored from its backup"
    elif changes:
        # 0.8.37 (part LE): what the write replaced, old -> new.
        shown = "; ".join(change.text() for change in changes[:CHANGES_IN_DETAIL])
        more = len(changes) - CHANGES_IN_DETAIL
        detail = shown + (f"; {more} more" if more > 0 else "")
    else:
        detail = "tags written"
        if fact.album:
            detail += f" (album {fact.album})"
    moved_to = renamed_to = None
    if moved and fact.target:
        moved_to = short_folder(fact.target)
        detail += f"; moved to {moved_to}"
    elif renamed and fact.target:
        renamed_to = _file_name(fact.target)
        detail += f"; renamed to {renamed_to}"
    return ActivityTrack(
        title,
        detail,
        fact.target or fact.source,
        changes,
        tag_write=TagWriteDescription(undo, fact.album, moved_to, renamed_to),
        operation=fact.operation_id,
        original_path=fact.source,
    )


# 0.8.37 (part LE): the tags a row's details compare (old -> new), in this order, and their
# names. The managed text fields a person reads; numbers (track, disc) and identifiers stay out.
CHANGE_FIELDS: Final[tuple[tuple[str, str], ...]] = (
    ("title", "Title"),
    ("artist", "Artist"),
    ("album", "Album"),
    ("artist_sort", "Artist sort"),
    ("album_artist_sort", "Album artist sort"),
    ("album_artist", "Album artist"),
    ("disc_title", "Disc title"),
    ("date", "Date"),
    ("genre", "Genre"),
    ("composer", "Composer"),
)
# A row's details compare at most this many tracks (the desktop shows 50), and a track's line
# names this many changes (the rest are in ``changes``).
CHANGE_TRACK_LIMIT: Final = 50
# How many files of one large Apply the details list, the newest first.
FILL_DETAIL_LIMIT: Final = 1000
CHANGES_IN_DETAIL: Final = 3


def _write_changes(
    repository: ActivityRepository, operations: Sequence[str]
) -> dict[str, tuple[FieldChange, ...]]:
    """What each of these file writes changed, old -> new, from its ``PREPARED`` event: the
    values written (the manifest's ``managed_values``) against the tags the file had before
    (``tag_before_state``, recorded since 0.7.54 while ``journal_tag_before_state`` is on). A
    write without a before-state (older, or the setting off) has none: its line says "tags
    written" as before."""

    if not operations:
        return {}
    found: dict[str, tuple[FieldChange, ...]] = {}
    for operation, document in repository.prepared_payloads(operations).items():
        changes = field_changes(document)
        if changes:
            found[operation] = changes
    return found


def _song_artist_changes(managed: Mapping[str, Any]) -> tuple[FieldChange, ...]:
    """Use the complete recorded order. A protected list never counts as an edit."""
    from beatneat.domain.song_artists import SongArtistPlan
    from beatneat.domain.tag_editor import TagPatch

    def names(values: Sequence[str]) -> str | None:
        return " · ".join(f"{i}. {name}" for i, name in enumerate(values, 1)) or None

    def version(plan: SongArtistPlan | None) -> tuple[FieldChange, ...]:
        change = plan.changes().get("tag_version") if plan is not None else None
        if change is None:
            return ()
        before, after = ("".join(change[key] or ()) or None for key in ("current", "planned"))
        return (FieldChange("tag_version", "Tag version", before, after),)

    patch = managed.get("tag_patch")
    try:
        recorded = managed.get("song_artists")
        plan = None if recorded is None else SongArtistPlan.from_document(recorded)
        if isinstance(patch, dict) and "release_fill" in patch:
            saved = dict(TagPatch.from_document(patch).fields).get("song_artists")
            if saved:
                return (
                    FieldChange("song_artists", "Separate artists", None, names(saved)),
                    *version(plan),
                )
        elif plan is not None and plan.changes():
            return (
                FieldChange(
                    "song_artists", "Separate artists", names(plan.previous), names(plan.values)
                ),
                *version(plan),
            )
    except (TypeError, ValueError):
        return ()
    return ()


def _conductor_changes(managed: Mapping[str, Any]) -> tuple[FieldChange, ...]:
    """A confirmed addition proves the conductor field was empty before the write."""
    from beatneat.domain.conductor import ConductorPlan
    from beatneat.domain.tag_editor import TagPatch

    if not managed.get("conductor"):
        return ()
    try:
        credit = ConductorPlan.from_document(managed["conductor"])
        patch = managed.get("tag_patch")
        if patch is not None:
            saved = dict(TagPatch.from_document(patch).fields).get("conductor")
            if saved != (credit.value,):
                return ()
        if credit.value:
            return (FieldChange("conductor", "Conductor", None, credit.value),)
    except (TypeError, ValueError):
        return ()
    return ()


def _credit_changes(managed: Mapping[str, Any]) -> tuple[FieldChange, ...]:
    """A confirmed addition proves the orchestra or musician credits were empty before."""
    from beatneat.domain.classical_credits import CreditPlan
    from beatneat.domain.tag_editor import TagPatch

    changes: list[FieldChange] = []
    for role, label in (("orchestra", "Orchestra"), ("soloists", "Soloists")):
        if not managed.get(role):
            continue
        try:
            credit = CreditPlan.from_document(managed[role])
            patch = managed.get("tag_patch")
            if patch is not None and dict(TagPatch.from_document(patch).fields).get(role) != (
                credit.values
            ):
                continue
        except (TypeError, ValueError):
            continue
        if credit.values:
            changes.append(FieldChange(role, label, None, "; ".join(credit.values)))
    return tuple(changes)


def field_changes(payload_document: str) -> tuple[FieldChange, ...]:
    """Read changes with a recorded before-state, including an explicit artist list."""

    try:
        payload = json.loads(payload_document)
        manifest = json.loads(payload.get("manifest_document") or "null")
    except (TypeError, ValueError, AttributeError):
        return ()
    if not isinstance(payload, dict) or not isinstance(manifest, dict):
        return ()
    state = payload.get(TAG_BEFORE_STATE_KEY)
    managed = manifest.get("managed_values")
    if not isinstance(managed, dict):
        return ()
    # An explicit plan carries the previous list even without a general tag snapshot.
    artists = _song_artist_changes(managed) + _conductor_changes(managed) + _credit_changes(managed)
    if not isinstance(state, dict):
        return artists
    patch = managed.get("tag_patch")
    if isinstance(inbox := managed.get("inbox"), dict):
        patch = inbox.get("tags")
        if not isinstance(patch, dict):
            return artists
    if managed.get("letter_run_id") and not isinstance(patch, dict):
        return ()
    if isinstance(patch, dict) and "release_fill" not in patch:
        # Other managed values only label the file (0.9.9: also for the tag editor). Only the
        # chosen fields were written, and one without a value was cleared.
        managed = {
            field: "; ".join(text for value in values if (text := str(value).strip())) or None
            for field, values in patch.items()
            if isinstance(values, list)
        }
    elif any(scoped in managed for scoped in ("lyrics", "loudness_tags", "musical_tags")):
        return artists  # 0.9.9: these writes set none of the fields compared here
    items = state.get("items")
    if not isinstance(items, list):
        return ()
    sorts = managed.get("sort_names")
    if isinstance(sorts, dict) and sorts.get("status") == "ready":
        additions = sorts.get("values")
        if isinstance(additions, dict):
            for role in ("artist_sort", "album_artist_sort"):
                if isinstance(additions.get(role), str):
                    managed[role] = additions[role]
    complete = not state.get("omitted")
    before: dict[str, str | None] = {}
    for item in items:
        if isinstance(item, list) and len(item) >= 3 and isinstance(item[2], str):
            name = "album_artist_sort" if item[2] == "album_frames:album_artist_sort" else item[2]
            before.setdefault(name, _before_text(item[1]))
    if isinstance(sorts, dict) and isinstance(previous := sorts.get("previous"), dict):
        for role in ("artist_sort", "album_artist_sort"):
            if isinstance(previous.get(role), str):
                before[role] = previous[role]
                managed.setdefault(role, None)
    # A skipped addition in the manifest is never a clearing of a person's title.
    if "disc_title" in managed:
        disc = managed.pop("disc_title")
        if isinstance(disc, dict) and isinstance(disc.get("previous"), str):
            before["disc_title"] = disc["previous"]
            managed["disc_title"] = None
        if isinstance(disc, dict) and disc.get("status") == "ready":
            title = disc.get("title")
            if isinstance(title, str) and title.strip():
                managed["disc_title"] = title
    fields: tuple[tuple[str, str], ...] = CHANGE_FIELDS
    patch = managed.get("tag_patch")
    if isinstance(patch, dict) and "release_fill" in patch:
        # This manifest's ordinary managed values only label the receipt. In particular,
        # no placeholder for the album or artist is a request to remove it from the song.
        from beatneat.domain.tag_editor import TagPatch

        try:
            fill = TagPatch.from_document(patch)
        except ValueError:
            return ()
        managed = {key: value[0] for key, value in fill.fields}
        fields = (
            ("disc_title", "Disc title"),
            ("artist_sort", "Artist sort"),
            ("album_artist_sort", "Album artist sort"),
        )
    changes = list(artists)
    for field_name, label in fields:
        if field_name not in managed:
            continue
        after = _written_text(managed, field_name)
        if field_name in before:
            old = before[field_name]
        elif complete:
            old = None  # the file had no such tag
        else:
            continue  # the before-state was cut short: unknown
        if (old or None) != (after or None):
            changes.append(FieldChange(field_name, label, old, after))
    return tuple(changes)


def _written_text(managed: Mapping[str, Any], field_name: str) -> str | None:
    if field_name == "genre" and isinstance(managed.get("genres"), list):
        # 0.8.36 part LM: several genres.
        genres = [str(genre).strip() for genre in managed["genres"] if str(genre).strip()]
        return "; ".join(genres) or None
    value = managed.get(field_name)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _before_text(value: object) -> str | None:
    """A before-state item's stored value (canonical JSON) as the text a person reads: an ID3
    frame's ``text`` list, an MP4 or Vorbis value list, or a plain string; several values are
    joined with "; "."""

    decoded: object = value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            decoded = value
    if isinstance(decoded, dict):
        if "sha256" in decoded and "chars" in decoded:
            return None  # a long value the journal keeps by its digest only
        decoded = decoded.get("text", decoded.get("value"))
    if isinstance(decoded, list):
        parts = [str(part).strip() for part in decoded if part is not None and str(part).strip()]
        return "; ".join(parts) or None
    if decoded is None:
        return None
    return str(decoded).strip() or None


def _shown(value: str | None) -> str:
    """A value in a change's words: quoted, shortened past 60 characters; "none" for no value."""

    if value is None:
        return "none"
    shortened = value if len(value) <= 60 else value[:59] + "…"
    return f"“{shortened}”"


def _unifications(session_factory: sessionmaker[Session]) -> dict[str, tuple[str, str]]:
    """Each artist-name unification's write (bulk or file operation) -> (unify id, subject)."""

    links: dict[str, tuple[str, str]] = {}
    for operation in ArtistNameEventStore(session_factory).list_recent(
        limit=TOOL_JOURNAL_LIMIT, kinds=("unify",)
    ):
        subject = _unify_subject(operation.subject)
        bulk = operation.details.get("bulk_operation_id")
        if isinstance(bulk, str) and bulk:
            links[bulk] = (operation.operation_id, subject)
        for single in operation.details.get("file_operation_ids") or ():
            if isinstance(single, str) and single not in links:
                links[single] = (operation.operation_id, subject)
    return links


def _unify_subject(subject: str) -> str:
    # The journal's subject is "22 file(s): Neon Atlas, The Copper Foxes" (the identities).
    _count, _, names = subject.partition(": ")
    return names or subject


def _file_operations(
    change: RecentChange, members: Mapping[str, tuple[str, ...]]
) -> tuple[str, ...]:
    """The file writes of a row: its own, or its batches' members."""

    if change.journal == "bulk":
        operations: list[str] = []
        for batch in change.operation_ids:
            operations.extend(members.get(batch, ()))
        return tuple(operations)
    return change.operation_ids if change.journal == "file" else ()


def _applied_by_decision(
    changes: Sequence[RecentChange],
    members: Mapping[str, tuple[str, ...]],
    applies: Mapping[str, tuple[str, ...]],
) -> dict[str, datetime]:
    """When each decision was written: the first moment of the oldest write row (a file or a
    batch's members, not an Undo) holding an Apply that consumed it (``applies``: decision ->
    its Apply operations, from ``_applies_by_decision``)."""

    written: dict[str, datetime] = {}
    for change in changes:  # newest first: the oldest row's moment is kept
        if change.is_undo or change.category not in {"tags", "batch"}:
            continue
        for operation in _file_operations(change, members):
            written[operation] = change.first_at
    used: dict[str, datetime] = {}
    for decision, operations in applies.items():
        moments = [written[operation] for operation in operations if operation in written]
        if moments:
            used[decision] = min(moments)
    return used


# Decisions ------------------------------------------------------------------------------------

_DECISION_TITLES: Final[dict[str, tuple[str, str]]] = {
    "approved": ("Approved {n}", "proposal"),
    "kept_unresolved": ("Kept {n} unresolved", "track"),
}


def _decision_entries(
    decisions: Sequence[DecisionRow],
    pending: frozenset[str],
    applied: Mapping[str, datetime],
) -> list[ActivityEntry]:
    """Consecutive Review decisions of one kind, ten minutes apart at most, as one row each."""

    rows = [
        row
        for row in decisions
        if row.provider not in TRANSACTION_ONLY_PROVIDERS
        and row.origin != "full_auto"
        and not _applied_right_after(row, applied)
    ]
    groups: list[list[DecisionRow]] = []
    for row in rows:  # newest first
        current = groups[-1] if groups else None
        if (
            current is not None
            and current[-1].decision == row.decision
            and current[-1].decided_at - row.decided_at <= BATCH_GAP
        ):
            current.append(row)
        else:
            groups.append([row])
    entries: list[ActivityEntry] = []
    for group in groups:
        decision = group[0].decision
        words, noun = _DECISION_TITLES.get(decision, ("Decided {n}", "track"))
        count = len(group)
        if decision == "approved":
            title = words.format(n=plural(count, noun))
        else:
            title = words.format(n=plural(count, noun))
        waiting = tuple(row.path for row in group if row.decision_id in pending)
        applied_count = sum(row.decision_id in applied for row in group)
        details = ["Decisions only; nothing written"]
        if decision == "approved":
            if waiting and len(waiting) < count:
                details.append(f"{len(waiting):,} still waiting to be applied")
            elif not waiting and applied_count:
                details = [
                    "Decisions only"
                    + (" · applied later" if applied_count == count else " · some applied later")
                ]
        tracks = tuple(
            ActivityTrack(
                f"{row.title} · {row.artist}",
                "approved" + (f" for {row.album}" if row.album else "")
                if decision == "approved"
                else "kept as it is",
                row.path,
            )
            for row in group[:50]
        )
        search = " ".join(
            value
            for row in group
            for value in (row.title, row.artist, row.album or "", *_folder_words(row.path))
        )
        entries.append(
            ActivityEntry(
                key=f"decisions:{group[0].decision_id}",
                kind="decision",
                filters=("decisions",),
                title=title,
                detail=" · ".join(details),
                at=group[0].decided_at,
                first_at=group[-1].decided_at,
                journal="decisions",
                operation_ids=tuple(row.decision_id for row in group),
                count=count,
                source="review",
                search_text=search.casefold(),
                revoke_paths=waiting,
                description=DecisionDescription(
                    decision, applied_count, tuple(row.album for row in group[:50])
                ),
                tracks=tracks,
            )
        )
    return entries


def _applied_right_after(row: DecisionRow, applied: Mapping[str, datetime]) -> bool:
    written = applied.get(row.decision_id)
    return written is not None and timedelta(0) <= written - row.decided_at <= APPLIED_RIGHT_AFTER


# Scans and workflow outcomes ------------------------------------------------------------------

_SCAN_TITLES: Final[dict[str, tuple[str, RowOutcome]]] = {
    "completed": ("Scan finished", "done"),
    "running": ("Scan running", "running"),
    "queued": ("Scan waiting to start", "interrupted"),
    "interrupted": ("Scan interrupted", "interrupted"),
    "cancelled": ("Scan cancelled", "stopped"),
    "failed": ("Scan failed", "failed"),
}


def _scan_entries(
    session_factory: sessionmaker[Session], *, check_bounds: bool = False
) -> tuple[list[ActivityEntry], bool]:
    with session_factory() as session:
        jobs = ScanJobRepository(session).list_recent(
            limit=SCAN_LIMIT + int(check_bounds), for_activity=True
        )
    entries: list[ActivityEntry] = []
    for job in jobs[:SCAN_LIMIT]:
        title, outcome = _SCAN_TITLES.get(job.status, ("Scan", "done"))
        folders = scan_folders(job.scope_snapshot)
        scope = folders or "Selected files"
        parts = [f"{job.files_completed:,} of {job.files_seen:,} files read"]
        if job.status == "completed":
            parts = [f"{plural(job.files_seen, 'file')} read"]
        if job.error_count:
            parts.append(f"{plural(job.error_count, 'error')}")
        parts.append("nothing written")
        when = job.finished_at or job.updated_at
        entries.append(
            ActivityEntry(
                key=f"scan:{job.id}",
                kind="stopped" if outcome == "failed" else "read",
                filters=("scans",),
                title=title,
                detail=" · ".join(parts),
                at=_aware(when),
                first_at=_aware(job.started_at or job.created_at),
                outcome=outcome,
                journal="scan",
                operation_ids=(job.id,),
                count=job.files_seen,
                search_text=scope.casefold(),
                scan_job_id=job.id if job.status in {"queued", "interrupted"} else None,
                description=ScanDescription(
                    job.status,
                    job.files_completed,
                    job.error_count,
                    not folders,
                    (job.last_error or "").startswith(ROOT_UNAVAILABLE),
                ),
                tracks=(ActivityTrack("Scanned folders", scope),),
            )
        )
    return entries, len(jobs) > SCAN_LIMIT


def scan_scope_text(snapshot: Mapping[str, object] | None) -> str:
    """The folders a scan read, as one line."""

    return scan_folders(snapshot) or "Selected files"


def scan_folders(snapshot: Mapping[str, object] | None) -> str:
    """The supplied folders only, so a selected-files caption never replaces a path."""

    raw_roots = (snapshot or {}).get("roots", [])
    roots = raw_roots if isinstance(raw_roots, list) else []
    return ", ".join(
        str(root.get("path", "")) for root in roots if isinstance(root, dict) and root.get("path")
    )


@dataclass(frozen=True, slots=True)
class _Run:
    operation_id: str
    started_at: datetime
    finished_at: datetime


_WRITE_WORKFLOWS: Final = frozenset({"metadata_apply", "bulk_apply", "artwork_embed"})
_WORKFLOW_OUTCOMES: Final[dict[str, RowOutcome]] = {
    "STARTED": "running",
    "COMPLETED": "done",
    "FAILED": "failed",
    "CANCELLED": "stopped",
    "BLOCKED": "stopped",
}


_REVIEW_ACTIONS: Final = {
    "review.apply.execute": "Apply",
    "review.apply.bulk_execute": "Bulk Apply",
    "review.approve_all.confirmed": "Approve all",
    "review.undo": "Undo Apply",
    "review.bulk_undo": "Undo Bulk Apply",
    "review.stopped_batch_undo.execute": "Undo stopped Bulk Apply",
    "artwork.undo": "Undo cover change",
}


def _workflow_entries(
    session_factory: sessionmaker[Session], *, check_bounds: bool = False
) -> tuple[list[ActivityEntry], list[_Run], bool]:
    """One row per workflow operation that wrote nothing on its own; Full Auto runs apart."""

    store = WorkflowActivityEventStore(session_factory)
    events = store.list_recent(limit=WORKFLOW_LIMIT, include_boundary=check_bounds)

    field_counts = available(
        session_factory,
        list(
            {
                event.operation_id
                for event in events
                if event.operation_kind == "plex_sync" and event.event_type != "STARTED"
            }
        ),
    )
    receipts = store.plex_receipts(
        {event.operation_id for event in events if event.operation_kind == "plex_sync"}
    )
    with session_factory() as session:
        repository = ActivityRepository(session)
        all_stopped = repository.stopped_review_batches()
        interrupted = repository.interrupted_review(limit=WORKFLOW_LIMIT)
    by_operation: dict[str, list[WorkflowActivityEvent]] = {}
    for event in events[:WORKFLOW_LIMIT]:
        by_operation.setdefault(event.operation_id, []).append(event)
    stopped_batches = [batch for batch in all_stopped if batch.kept_written]
    entries = [
        ActivityEntry(
            key=f"bulk:{batch.operation_id}",
            kind="stopped",
            filters=("file_changes",),
            title="Bulk Apply stopped and settled"
            if batch.settled
            else "Bulk Apply needs recovery",
            detail=_bounded(batch.message, 1200),
            at=_aware(batch.occurred_at),
            first_at=_aware(batch.occurred_at),
            outcome="stopped" if batch.settled else "failed",
            journal="bulk",
            operation_ids=(batch.operation_id,),
            source="review",
        )
        for batch in stopped_batches
    ]
    for run in interrupted:
        label = _REVIEW_ACTIONS.get(run.operation)
        if label is None:
            continue
        reason = "The writer changed" if run.lost_writer else "The server stopped"
        if run.before_write:
            title = f"{label} did not run"
            again = (
                "Open Activity and check the change before trying Undo again."
                if "undo" in run.operation
                else "Open a fresh preview in Review and try again."
            )
            detail = f"{reason} before writing began. {again}"
        else:
            title = f"{label} interrupted"
            check = (
                "Check saved decisions in Activity before approving again."
                if run.operation == "review.approve_all.confirmed"
                else "Check file changes and recovery in Activity before trying again."
            )
            detail = f"{reason} before it reported the result. {check}"
        entries.append(
            ActivityEntry(
                key=f"workflow:review-{run.run_id}",
                kind="stopped",
                filters=("decisions",)
                if run.operation == "review.approve_all.confirmed"
                else ("file_changes",),
                title=title,
                detail=detail,
                at=_aware(run.finished_at),
                first_at=_aware(run.submitted_at),
                outcome="interrupted",
                journal="workflow",
                operation_ids=(run.run_id,),
                source="review",
                description=InterruptedReviewDescription(run.operation, run.before_write),
            )
        )
    stopped_messages = {batch.message for batch in stopped_batches}
    runs: list[_Run] = []
    catch_ups = _catch_up_states(session_factory, by_operation)
    # 0.8.65: the stopped Bulk Apply rows, linked to their batches below.
    stopped_batch_rows = [index for index, batch in enumerate(stopped_batches) if batch.settled]
    for operation_id, operation_events in by_operation.items():
        operation_events.sort(key=lambda event: event.event_index)
        first, head = operation_events[0], operation_events[-1]
        kind = head.operation_kind
        state = _workflow_state(head.event_type, head.message)
        outcome = _WORKFLOW_OUTCOMES.get(state, "stopped")
        if kind == TOOL_RUN_KIND and first.source_path in _CATCH_UP_SCOPES:
            kept = catch_ups.get(operation_id)
            if kept is not None and kept.kept and not (kept.replaced or kept.unsettled):
                continue  # the Undo that it was kept for left the playlist as it was
            entries.append(
                _catch_up_entry(
                    operation_id, first, head, by_operation, catch_ups.get(operation_id)
                )
            )
            continue
        if kind in _WRITE_WORKFLOWS and state in {"STARTED", "COMPLETED"}:
            continue  # the transaction's own row says what was written
        if kind == "bulk_apply" and head.message in stopped_messages:
            continue  # the stopped transaction's state comes from its durable journal
        if kind == "full_auto" and state != "STARTED":
            runs.append(_Run(operation_id, _aware(first.occurred_at), _aware(head.occurred_at)))
        title, filters, row_kind = _workflow_title(kind, first.message, head.message, state)
        detail = head.message if head is not first else first.message
        tracks: tuple[ActivityTrack, ...] = ()
        limit = 240
        if kind in _WRITE_WORKFLOWS and is_plain_failure(head.message):
            # 0.8.62: a stopped Apply's own sentence names the file, why it stopped, what was
            # put back and what to do, in full; before, its first sentence said only "Bulk Apply
            # failed and every completed file was restored from its verified backup".
            detail = head.message
            limit = 1200
        elif kind in _WRITE_WORKFLOWS:
            detail = f"{_sentence(head.message)} · nothing written"
        elif kind == "plex_sync":
            # 0.9.9: what still differs, failed or may be missing stands at the end of the message.
            limit = 600
            tracks = tuple(
                ActivityTrack(Path(path).name, " | ".join(lines), path)
                for path, lines in receipts.get(operation_id, {}).items()
            )
            # 0.9.10: also an update that stopped, was cancelled or lost its program half-way.
            if (
                operation_id not in field_counts
                and is_update(head)
                and (
                    state in {"COMPLETED", "PARTIAL"}
                    or (state != "STARTED" and reached_plex(head.message))
                )
            ):
                detail = f"{NO_UNDO}{head.message}"
        elif kind == TOOL_RUN_KIND and first.source_path.startswith(MAINTENANCE_SCOPE):
            scope = first.source_path.removeprefix(MAINTENANCE_SCOPE)
            detail = scope if state == "STARTED" else f"{head.message} · {scope}"
            if state == "FAILED" and head.message == INTERRUPTED_MAINTENANCE:
                outcome = "interrupted"
        elif kind == TOOL_RUN_KIND:
            # 0.8.x (unreleased): a tool run that left files out; each file and its reason.
            tracks = tuple(
                ActivityTrack(name, reason, path)
                for name, reason, path in left_out_tracks(head.message)
            )
            detail = (
                "Not written: "
                + (", ".join(track.title for track in tracks[:3]) or "see the details")
                + (f" and {len(tracks) - 3:,} more" if len(tracks) > 3 else "")
            )
            if is_summary(first.message, head.message):
                # 0.8.58: a run that ended with a summary (a spreadsheet tag import).
                detail = summary_line(head.message)
        entries.append(
            ActivityEntry(
                key=f"workflow:{operation_id}",
                undo_operation="plex.sync.undo" if field_counts.get(operation_id, 0) > 0 else None,
                undo_operation_id=operation_id if field_counts.get(operation_id, 0) > 0 else None,
                kind="stopped" if outcome == "failed" else row_kind,
                filters=filters,
                title=title,
                detail=_bounded(detail, limit),
                at=_aware(head.occurred_at),
                first_at=_aware(first.occurred_at),
                outcome=outcome,
                journal="workflow",
                operation_ids=(operation_id,),
                source=kind,
                description=WorkflowDescription(
                    state,
                    _activity_name(
                        first.message, "Plex change" if kind == "plex_sync" else "Identification"
                    )
                    if kind in {"plex_sync", "research"}
                    else "",
                    kind == "plex_sync"
                    and state == "COMPLETED"
                    and "sync" in head.message.casefold(),
                    field_copies=field_preview(session_factory, operation_id)
                    if field_counts.get(operation_id, 0) > 0
                    else (),
                    fields_back=field_counts.get(operation_id) == -1,
                    fields_unverified=field_counts.get(operation_id) == 0,
                ),
                duplicate_run=first.source_path.partition(" · Duplicates ")[2]
                if kind == "plex_sync"
                else "",
                search_text=f"{first.source_path} {head.message}".casefold(),
                tracks=tracks,
            )
        )
        if kind == "full_auto":
            from beatneat.db.full_auto_runs import writes

            changes = writes(session_factory, operation_id)
            if changes:
                pending_paths = dict.fromkeys(
                    path for change in changes if not change.back for path in change.paths
                )
                paths = pending_paths or dict.fromkeys(
                    path for change in changes for path in change.paths
                )
                if state in {"STARTED", "FAILED"} and pending_paths:
                    from beatneat.application.full_auto_albums import album_folder
                    from beatneat.ui import messages_full_auto as auto_words

                    folders = dict.fromkeys(str(album_folder(Path(path))) for path in pending_paths)
                    detail = auto_words.CHECK_FOLDERS(folders=", ".join(folders))
                entries[-1] = replace(
                    entries[-1],
                    detail=_bounded(detail, limit),
                    writes_files=True,
                    count=len(paths),
                    outcome=outcome if pending_paths else "undone",
                    undo_operation="review.bulk_undo" if pending_paths else None,
                    undo_operation_id=operation_id if pending_paths else None,
                    folded_file_operations=tuple(change.operation for change in changes),
                    tracks=tuple(
                        ActivityTrack(Path(path).name, "Full Auto", path) for path in paths
                    ),
                    description=WorkflowDescription(state, "", False, written=len(paths)),
                )
        if kind == "bulk_apply" and outcome == "failed":
            stopped_batch_rows.append(len(entries) - 1)
    if stopped_batch_rows:
        _link_stopped_batches(session_factory, entries, stopped_batch_rows)
    entries.extend(
        entry
        for batch in all_stopped
        if not batch.kept_written
        and (entry := _waiting_batch_entry(session_factory, batch)) is not None
    )
    return entries, runs, len(events) > WORKFLOW_LIMIT


def _link_stopped_batches(
    session_factory: sessionmaker[Session], entries: list[ActivityEntry], rows: list[int]
) -> None:
    """0.8.65: give each stopped Bulk Apply row the batch it ran, when that batch kept files it
    wrote ("Undo everything this batch wrote" in Activity).

    A row from the batch journal already names its batch. For an older workflow row, the
    batch's journal began between the workflow's start and stop. Only batches that stopped
    keeping their written files are read; a closed one whose files are all put back is left
    out unless its batch Undo ran. The row keeps no action when no batch matches.

    0.8.65 review: the row says why the action is not offered (nothing left, no backup to go
    back to, its Undo running), and, after a batch Undo ran, its counts and each file it left
    with the reason (``stopped_batch_undo.row_state``).
    """

    from beatneat.application.stopped_batch_undo import row_state
    from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    batches = _stopped_batches_with_written_files(session_factory)
    if not batches:
        return
    eligible = {operation_id for _, operation_id in batches}
    bulk_store = BulkFileTransactionEventStore(session_factory)
    file_store = FileTransactionEventStore(session_factory)
    for index in rows:
        entry = entries[index]
        if entry.journal == "bulk":
            operation_id = entry.operation_ids[0]
            if operation_id not in eligible:
                continue
        else:
            started = [
                operation_id
                for began, operation_id in batches
                if entry.first_at <= began <= entry.at
            ]
            if not started:
                continue
            operation_id = started[-1]
        try:
            state = row_state(operation_id, bulk_store=bulk_store, file_store=file_store)
        except Exception:  # nosec B112 - one unreadable batch never hides the others' rows
            continue
        detail = entry.detail
        if state.result:
            detail = f"{detail} · Undo everything this batch wrote: {state.result}"
        if state.blocked:
            detail = f"{detail} · {state.blocked}"
        entries[index] = replace(
            entry,
            detail=_bounded(detail, 1800),
            batch_undo_operation_id=operation_id,
            batch_undo_blocked=state.blocked,
            tracks=tuple(ActivityTrack(name, what) for name, what in state.notes) or entry.tracks,
        )


def _waiting_batch_entry(
    session_factory: sessionmaker[Session], batch: StoppedReviewBatch
) -> ActivityEntry | None:
    """0.9.9: the row of a batch that moved songs and stopped before it updated the playlist
    that names them, with the Undo that puts them back; None for any other batch (its files'
    own rows say what happened)."""

    from beatneat.application.batch_settlement import waiting_playlists
    from beatneat.application.stopped_batch_undo import row_state
    from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    bulk_store = BulkFileTransactionEventStore(session_factory)
    file_store = FileTransactionEventStore(session_factory)
    try:
        waiting = waiting_playlists(bulk_store.load_transaction(batch.operation_id)[-1], file_store)
        if waiting is None:
            return None
        state = row_state(batch.operation_id, bulk_store=bulk_store, file_store=file_store)
    except Exception:  # one unreadable batch never hides the other rows
        return None
    detail = waiting.detail()
    if state.result:
        detail = f"{detail} · Undo everything this batch wrote: {state.result}"
    if state.blocked:
        detail = f"{detail} · {state.blocked}"
    at = _aware(batch.occurred_at)
    return ActivityEntry(
        key=f"bulk:{batch.operation_id}",
        kind="stopped",
        filters=("file_changes",),
        title="Bulk Apply needs recovery",
        detail=_bounded(detail, 1800),
        at=at,
        first_at=at,
        outcome="failed",
        journal="bulk",
        operation_ids=(batch.operation_id,),
        source="review",
        batch_undo_operation_id=batch.operation_id,
        batch_undo_blocked=state.blocked,
        tracks=tuple(ActivityTrack(name, what) for name, what in state.notes),
    )


def _stopped_batches_with_written_files(
    session_factory: sessionmaker[Session],
) -> list[tuple[datetime, str]]:
    """When each stopped Bulk Apply that may still have a written file, or whose batch Undo
    ran, began, and its id, oldest first (``application/stopped_batch_undo`` decides exactly
    what is left)."""

    from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
    from beatneat.db.recovery_resolution_fields import is_closed

    store = BulkFileTransactionEventStore(session_factory)
    found: list[tuple[datetime, str]] = []
    for head in store.list_attention(limit=1000):
        payload = head.payload
        stopped = payload.get("stopped")
        if (
            head.transaction_kind != "bulk_file_apply"
            or head.event_type != "RECOVERY_REQUIRED"
            or not isinstance(stopped, dict)
            or stopped.get("mode") != "keep_written"
        ):
            continue
        undo_ran = isinstance(payload.get("batch_undo"), dict)
        if is_closed(payload, batch=True):
            if not payload.get("written_member_count") and not undo_ran:
                continue  # every file it wrote is put back
        else:
            set_aside = stopped.get("set_aside")
            written_aside = isinstance(set_aside, dict) and set_aside.get("state") == "written"
            if not stopped.get("kept_member_count") and not written_aside and not undo_ran:
                continue  # it wrote nothing
        events = store.load_transaction(head.operation_id)
        if events:
            found.append((_aware(events[0].occurred_at), head.operation_id))
    found.sort()
    return found


# 0.8.64: the History scopes of a playlist catch-up and of its Undo
# (``application/playlist_catch_up``).
# (0.9.10: and of the version of a playlist before an Undo, ``application/playlist_versions``)
_CATCH_UP_SCOPES: Final = frozenset(
    {"Playlists to catch up", "Playlists to catch up · Undo", KEPT_TITLE, KEPT_UNDO_TITLE}
)


def _catch_up_states(
    session_factory: sessionmaker[Session],
    by_operation: Mapping[str, list[WorkflowActivityEvent]],
) -> Mapping[str, CatchUpState]:
    """0.8.64 (review fix): each catch-up's state from its receipt (read only when the feed has
    a catch-up)."""

    from beatneat.application.playlist_catch_up import CATCH_UP_TITLE, catch_up_states

    wanted = [
        operation_id
        for operation_id, events in by_operation.items()
        if events
        and events[0].operation_kind == TOOL_RUN_KIND
        and min(events, key=lambda event: event.event_index).source_path
        in (CATCH_UP_TITLE, KEPT_TITLE)
    ]
    return catch_up_states(session_factory, wanted) if wanted else {}


def _catch_up_entry(
    operation_id: str,
    first: WorkflowActivityEvent,
    head: WorkflowActivityEvent,
    by_operation: Mapping[str, list[WorkflowActivityEvent]],
    receipt: CatchUpState | None = None,
) -> ActivityEntry:
    """0.8.64: a catch-up of playlists (with History's Undo while it can be undone) or its
    Undo.

    Review fix: a catch-up's Undo and title follow its receipt (``receipt``, found as Undo finds
    it): Undo while the receipt says a playlist would be put back (a catch-up stopped after
    changing one too, and an Undo that only needs its final step), undone once the receipt is
    marked so, and no Undo when the receipt is gone. With nowhere to look for it, a finished
    catch-up offers Undo (which checks everything again) and a stopped one does not.

    T1014e: the title follows the receipt even while History has only the catch-up's start (a
    crash, or a takeover that refused its last line), once the receipt names a playlist; a
    playlist it left missing is named, and its Undo offered."""

    from beatneat.application.playlist_catch_up import (
        CATCH_UP_UNDO_TITLE,
        catch_up_running,
        caught_up_words,
        missing_words,
        repaired_words,
        undo_id,
    )

    state = head.event_type
    outcome = _WORKFLOW_OUTCOMES.get(state, "done")
    undo = first.source_path in (CATCH_UP_UNDO_TITLE, KEPT_UNDO_TITLE)
    undone = not undo and (
        (receipt is not None and receipt.undone)
        or any(
            event.event_type == "COMPLETED" for event in by_operation.get(undo_id(operation_id), ())
        )
    )
    counted = receipt if receipt is not None and not receipt.missing else None
    named = counted is not None and bool(
        counted.replaced or counted.unsettled or counted.left_missing
    )
    detail = head.message
    if undo:
        title = "Undid a playlist catch-up" if state == "COMPLETED" else "Playlist catch-up Undo"
        if first.source_path == KEPT_UNDO_TITLE:
            title = "Brought back a playlist as it was before an Undo"
    elif first.source_path == KEPT_TITLE:
        name = Path(counted.kept).name if counted is not None and counted.kept else ""
        title = f'Kept the playlist "{name}" as it was before an Undo' if name else KEPT_TITLE
    elif counted is not None and counted.waiting:
        title = "Kodi playlist repair is waiting"
        detail = "Reconnect the playlist folder and choose Try again now on Home."
        outcome = "interrupted"
    elif state == "STARTED" and (not named or catch_up_running(operation_id)):
        # T1014f: one still running in this process keeps its running title.
        title = "Catching up playlists"
    elif counted is not None:
        words = repaired_words if counted.kodi else caught_up_words
        title = words(counted.replaced, unsettled=counted.unsettled)
        if counted.kodi and not named and state == "FAILED":
            title = "Interrupted Kodi playlist repair"
        if counted.left_missing:
            detail = f"{missing_words(counted.left_missing)} {head.message}"
    else:
        title = _sentence(head.message).split(";")[0].rstrip(".") or "Caught up playlists"
    undoable = (
        not undo
        and not undone
        and (receipt.undoable if receipt is not None else state == "COMPLETED")
    )
    return ActivityEntry(
        key=f"workflow:{operation_id}",
        kind="stopped" if outcome == "failed" else "tool",
        filters=("file_changes", "tools"),
        title=title,
        detail=_bounded(detail, 1200),
        at=_aware(head.occurred_at),
        first_at=_aware(first.occurred_at),
        outcome="undone" if undone else outcome,
        journal="workflow",
        operation_ids=(operation_id,),
        writes_files=True,
        source=TOOL_RUN_KIND,
        search_text=f"{first.source_path} {head.message}".casefold(),
        undo_operation=TOOL_UNDO_OPERATIONS["playlist_catch_up"] if undoable else None,
        undo_operation_id=operation_id if undoable else None,
    )


def _workflow_state(state: str, message: str) -> str:
    """Old journals can close a cancelled or incomplete request as COMPLETED."""
    if state != "COMPLETED":
        return state
    note = message.casefold()
    if note.startswith(("plex synchronization cancelled", "sync to plex cancelled")):
        return "CANCELLED"
    if note.startswith("plex accepted ") and any(
        phrase in note for phrase in (" still differ", " to plex failed", "could not be read back")
    ):
        return "PARTIAL"
    return state


def _workflow_title(
    kind: str, first_message: str, last_message: str, state: str
) -> tuple[str, tuple[str, ...], RowKind]:
    state = _workflow_state(state, last_message)
    finished = {
        "COMPLETED": "finished",
        "FAILED": "failed",
        "CANCELLED": "cancelled",
        "BLOCKED": "was refused",
        "STARTED": "running",
    }.get(state, "needs attention")
    if kind == "plex_sync":
        lowered = last_message.casefold()
        if "targeted plex synchronization" in first_message.casefold():
            return f"Sync to Plex {finished}", ("plex",), "plex"
        if state == "COMPLETED" and "sync" in lowered:
            return "Plex synced", ("plex",), "plex"
        name = _activity_name(first_message, "Plex change")
        if name == PLEX_ARTIST_RUN:
            name = PLEX_ARTIST_TOOL
        return f"{name} {finished}", ("plex",), "plex"
    if kind == "full_auto":
        return f"Full Auto {finished}", ("file_changes",), "write"
    if kind == "backup_clear":
        return f"Backup cleanup {finished}", ("tools",), "tool"
    if kind == TOOL_RUN_KIND:
        # "Genre repair left 2 files out."
        return first_message.rstrip(".") or "A tool left files out", ("tools",), "tool"
    if kind in _WRITE_WORKFLOWS:
        noun = {"metadata_apply": "Apply", "bulk_apply": "Batch Apply"}.get(kind, "Cover embed")
        return f"{noun} {finished}", ("file_changes",), "stopped"
    # research: fingerprinting, identification, processing, deep research.
    name = _activity_name(first_message, "Identification")
    return f"{name} {finished}", ("scans",), "read"


def _activity_name(message: str, default: str) -> str:
    """'Fingerprinting started for 12 files.' -> 'Fingerprinting'."""

    if "targeted plex synchronization" in message.casefold():
        return "Sync to Plex"
    head, separator, _rest = message.partition(" started")
    if separator and 2 <= len(head) <= 60:
        cleaned = head.removeprefix("Confirmed ").strip()
        return cleaned[:1].upper() + cleaned[1:] if cleaned else default
    return default


@dataclass(frozen=True, slots=True)
class _RunCounts:
    files: int
    restored: int
    chunks: int

    @property
    def partial(self) -> bool:
        return 0 < self.restored < self.files

    def detail(self, text: str) -> str:
        if not self.partial:
            return text
        return f"{text} · partly undone · {self.restored:,} of {self.files:,} files restored"


@dataclass(frozen=True, slots=True)
class _ChunkRuns:
    """The recorded runs of the transactions in the window (``bulk_write_runs``)."""

    # Each chunk's run.
    of: Mapping[str, str] = field(default_factory=dict)
    review: Mapping[
        str, tuple[int, int, bool, bool, tuple[ActivityTrack, ...], tuple[ActivityTrack, ...]]
    ] = field(default_factory=dict)
    # The runs whose files are chunks of their own, counted whole, and the run of each Undo of
    # one of their files.
    fills: Mapping[str, FillGroup] = field(default_factory=dict)
    undos: Mapping[str, str] = field(default_factory=dict)
    # The other runs that extend beyond the window.
    clipped: Mapping[str, _RunCounts] = field(default_factory=dict)
    # 0.9.10: the last write of each run whose files are chunks of their own and all lie before
    # the window. A large write fills the window alone; the one before it keeps its row.
    earlier: tuple[JournalHead, ...] = ()

    def fill_of(self, operation: str) -> str | None:
        """The run, when its files are chunks of their own, of this write or this Undo."""

        run = self.undos.get(operation) or self.of.get(operation)
        return run if run in self.fills else None

    def source_of(self, operation: str) -> str | None:
        run = self.fill_of(operation)
        return None if run is None else _FILE_RUN_SOURCES[self.fills[run].provider]


def _chunk_runs(
    session_factory: sessionmaker[Session],
    heads: Sequence[JournalHead],
    beyond: Sequence[JournalHead],
    *,
    earlier: int,
    stopped: Mapping[str, str],
) -> _ChunkRuns:
    """0.8.23: the chunk transactions among these changes and their runs."""

    from beatneat.ui import messages_review as run_words

    ids = [head.operation_id for head in (*heads, *beyond) if head.journal in {"file", "bulk"}]
    parents: dict[str, str] = {
        head.operation_id: head.parent_operation_id
        for head in (*heads, *beyond)
        if head.transaction_kind in {"file_undo", "bulk_file_undo"} and head.parent_operation_id
    }
    runs = BulkWriteRuns(session_factory)
    try:
        known = runs.chunk_groups([*ids, *parents.values(), *set(stopped.values())])
        before = runs.newest_file_runs(earlier) if earlier else []
    except Exception:  # a database without the table (older schema): no grouping
        return _ChunkRuns()
    if not known and not before:
        return _ChunkRuns()
    fills = runs.fill_groups({*known.values(), *(run.run_id for run in before)})
    groups = {
        operation: known[operation] for operation in [*ids, *stopped.values()] if operation in known
    }
    # Any Undo of a visible chunk is newer and in the same journal. Only runs that
    # extend beyond the read window need another look at the journals.
    window = {head.operation_id for head in heads}
    in_window = Counter(run for operation, run in groups.items() if operation in window)
    visible = {run: count for run, count in in_window.items() if run not in fills}
    clipped = {}
    for run, count in runs.chunk_counts(set(visible)).items():
        if visible[run] < count:
            chunks = runs.chunks(run)
            undone = runs.undone_chunks(run)
            clipped[run] = _RunCounts(
                sum(chunk.file_count for chunk in chunks),
                sum(chunk.file_count for chunk in chunks if chunk.chunk_operation_id in undone),
                len(chunks),
            )
    last = {
        run.last_operation_id: run.run_id
        for run in before
        if run.run_id in fills and not in_window[run.run_id]
    }
    older: tuple[JournalHead, ...] = ()
    if last:
        with session_factory() as session:
            older = HomeOverviewRepository(session).file_writes(list(last))
    from beatneat.db.review_runs import confirmed_cover, read_header

    review: dict[
        str, tuple[int, int, bool, bool, tuple[ActivityTrack, ...], tuple[ActivityTrack, ...]]
    ] = {}
    with session_factory() as session:
        for run in set(groups.values()) - set(fills):
            header = read_header(session, run)
            if header:
                unresolved = (
                    ()
                    if header["state"] == "undone"
                    else (
                        *(
                            ActivityTrack(
                                Path(item["path"]).name,
                                run_words.RUN_UNDO_PART(reason=item["reason"]),
                                item["path"],
                            )
                            for item in header.get("undo_left", ())
                        ),
                        *(
                            ActivityTrack(
                                Path(item["path"]).name,
                                run_words.RUN_UNVERIFIED(),
                                item["path"],
                            )
                            for item in header.get("covers_owed", ())
                            if not item["member"]
                            or confirmed_cover(session_factory, item["member"], item["path"])
                            != item["decision_id"]
                        ),
                    )
                )
                review[run] = (
                    header["written"],
                    header["choice"]["total"],
                    header["state"] == "undone",
                    header["choice"].get("history", False),
                    (
                        *_playlists_left(playlists_left_from(header.get(PLAYLISTS_LEFT))),
                        *(
                            ActivityTrack(Path(each["path"]).name, NAME_KEPT, each["path"])
                            for each in header.get(NAMES_KEPT) or ()
                        ),
                    ),
                    unresolved,
                )
    # A stopped part has no committed bulk head. Its durable member writes
    # and its stop notice both belong to the same confirmed Review run.
    groups.update(
        {member: groups[batch] for member, batch in stopped.items() if groups.get(batch) in review}
    )
    groups.update(
        {undo: groups[parent] for undo, parent in parents.items() if groups.get(parent) in review}
    )
    return _ChunkRuns(
        review=review,
        of=groups | last,
        fills=fills,
        undos={
            undo: own
            for undo, parent in parents.items()
            if (own := known.get(parent)) is not None and own in fills
        },
        clipped=clipped,
        earlier=older,
    )


def _one_undo_for_each_run(
    changes: Sequence[RecentChange], runs: _ChunkRuns
) -> tuple[RecentChange, ...]:
    """The Undos of a run's files are one row with its full count, however many of them are in
    the window."""

    rows: list[RecentChange] = []
    places: dict[str, int] = {}
    for change in changes:
        run = runs.undos.get(change.operation_ids[0]) if change.is_undo else None
        if run is None:
            rows.append(change)
        elif (place := places.get(run)) is None:
            places[run] = len(rows)
            fill = runs.fills[run]
            rows.append(
                replace(
                    change,
                    count=max(change.count, fill.undone),
                    first_at=fill.restored_at or change.first_at,
                )
            )
        else:
            newer = rows[place]
            rows[place] = replace(
                newer,
                operation_ids=newer.operation_ids + change.operation_ids,
                first_at=min(newer.first_at, change.first_at),
                name=None,
                path=None,
            )
    return tuple(rows)


def _with_older(
    changes: tuple[RecentChange, ...],
    heads: Sequence[JournalHead],
    beyond: Sequence[RecentChange],
    runs: _ChunkRuns,
) -> tuple[RecentChange, ...]:
    """0.9.10: mark the row that the next older entry of its journal belongs to. Its count and
    its Undo are those of the entries that were read, and it says so. A run is counted whole."""

    oldest = {head.journal: head.operation_id for head in heads}
    cut = {
        oldest[older.journal]: older
        for older in beyond
        if older.journal in oldest and runs.fill_of(older.operation_ids[0]) is None
    }
    if not cut:
        return changes
    return tuple(
        replace(change, more=True)
        if (older := cut.get(change.operation_ids[-1])) is not None and goes_on(change, older)
        else change
        for change in changes
    )


def _fold_chunk_runs(entries: list[ActivityEntry], runs: _ChunkRuns) -> list[ActivityEntry]:
    """A bulk tool's chunked run is one row (0.8.23): its Undo is the tool's run Undo
    (every chunk, newest first); each chunk keeps its own Undo in the row's details."""

    from beatneat.ui import messages_review as run_words

    if not runs.of:
        return entries
    groups: dict[str, list[ActivityEntry]] = {}
    rest: list[ActivityEntry] = []
    for entry in entries:
        operation = entry.operation_ids[0] if entry.operation_ids else ""
        run = runs.of.get(operation)
        if run is None or entry.journal not in {"bulk", "file"}:
            rest.append(entry)
            continue
        groups.setdefault(run, []).append(entry)
    for run, members in groups.items():
        members.sort(key=lambda entry: entry.at)
        newest = members[-1]
        # The covers and Undos of every part, for the details and the playlists they name.
        related = tuple(step for entry in reversed(members) for step in entry.related_steps)
        if run in runs.review:
            done, total, undone, history, left, unresolved = runs.review[run]
            note = ""
            if unresolved:
                names = ", ".join(item.title for item in unresolved[:3])
                more = (
                    " " + run_words.RUN_MORE(count=f"{len(unresolved) - 3:,}")
                    if len(unresolved) > 3
                    else ""
                )
                note = f" · {names}{more} · {unresolved[0].detail}"
            rest.append(
                replace(
                    newest,
                    key=f"{CHUNK_RUN_PREFIX}:{run}",
                    source="review_run",
                    review_history=history,
                    run_left=left + unresolved,
                    kind="write",
                    writes_files=True,
                    title="Apply",
                    detail=run_words.RUN_PROGRESS(done=f"{done:,}", total=f"{total:,}")
                    + (" · " + run_words.RUN_LEFT_AS_BEFORE(count=f"{len(left):,}") if left else "")
                    + note,
                    count=done,
                    outcome="undone" if undone else "stopped" if unresolved else "done",
                    change=None,
                    description=None,
                    chunks=(),
                    batch_undo_operation_id=None,
                    undo_operation=None if undone else "review.bulk_undo",
                    undo_operation_id=None if undone else run,
                    operation_ids=tuple(op for entry in members for op in entry.operation_ids),
                    related_steps=related,
                )
            )
            continue
        if fill := runs.fills.get(run):
            rest.append(_fill_row(run, fill, members))
            continue
        written = [entry for entry in members if entry.change is None or not entry.change.is_undo]
        chunks = tuple(
            ActivityChunk(
                operation_id=entry.operation_ids[0],
                count=entry.count,
                undo_operation="review.undo" if entry.journal == "file" else "review.bulk_undo",
                undone=bool(entry.change is not None and entry.change.undone),
            )
            for entry in written
        )
        counts = runs.clipped.get(run) or _RunCounts(
            sum(chunk.count for chunk in chunks) or newest.count,
            sum(chunk.count for chunk in chunks if chunk.undone),
            len(chunks),
        )
        complete = counts.restored == counts.files
        title = _CHUNK_COUNT.sub(plural(counts.files, "file"), newest.title, count=1)
        detail = newest.detail
        description = newest.description
        undo_operation, undo_id = newest.undo_operation, newest.undo_operation_id
        if newest.source == TAG_EDITOR_WRITE_PROVIDER:
            detail = f"Tag editor · {plural(counts.files, 'file')} tagged · files verified"
        if counts.partial:
            # These tools can undo a run by any chunk's ID, even one already restored.
            if newest.source in {TAG_EDITOR_WRITE_PROVIDER, CREDITS_PROVIDER, RELEASE_IDS_PROVIDER}:
                undo_operation = TOOL_UNDO_OPERATIONS[newest.source]
                undo_id = newest.operation_ids[0]
            detail = counts.detail(detail.removesuffix(" · undone later"))
            if isinstance(description, WriteDescription):
                description = replace(description, already_back=counts.restored)
        if complete:
            undo_operation = undo_id = None
            if "undone later" not in detail:
                detail += " · undone later"
        rest.append(
            replace(
                newest,
                key=f"{CHUNK_RUN_PREFIX}:{run}",
                title=title,
                detail=f"{detail} · in {plural(counts.chunks, 'chunk')}",
                description=description,
                count=counts.files,
                outcome="undone" if complete else "done",
                undo_operation=undo_operation,
                undo_operation_id=undo_id,
                at=max(entry.at for entry in members),
                first_at=min(entry.first_at for entry in members),
                operation_ids=tuple(
                    operation for entry in reversed(members) for operation in entry.operation_ids
                ),
                related_steps=related,
                search_text=" ".join(entry.search_text for entry in members),
                chunks=chunks,
            )
        )
    return rest


_CHUNK_COUNT: Final = re.compile(r"\d[\d,]* files?")


def _fill_row(run: str, fill: FillGroup, members: Sequence[ActivityEntry]) -> ActivityEntry:
    """One Apply whose files are chunks of their own: one row with the count of all its files and
    one Undo for them. Its individual receipts remain internal and are never offered as separate
    bulk Undos."""

    newest = members[-1]
    source = _FILE_RUN_SOURCES[fill.provider]
    release_fill = source == TAG_EDITOR_WRITE_PROVIDER
    files = plural(fill.count, "file")
    complete = fill.undone == fill.count
    can_undo = fill.retained and not complete
    counts = _RunCounts(fill.count, fill.undone, fill.count)
    return replace(
        newest,
        key=f"{CHUNK_RUN_PREFIX}:{run}",
        title=f"Filled missing release fields in {files}"
        if release_fill
        else _TOOL_TITLES[source][0].format(n=files),
        detail=counts.detail(
            "Fill missing disc titles, sort names, artist lists and conductors"
            if release_fill
            else f"{TOOL_SOURCES[source]} · {files} tagged · files verified"
        ),
        description=WriteDescription(
            0,
            None,
            already_back=fill.undone if counts.partial else 0,
            release_fill=release_fill,
        ),
        count=fill.count,
        outcome="undone" if complete else "done",
        first_at=fill.began_at or min(entry.first_at for entry in members),
        operation_ids=tuple(
            operation for entry in reversed(members) for operation in entry.operation_ids
        ),
        search_text=" ".join(entry.search_text for entry in members),
        undo_operation=TOOL_UNDO_OPERATIONS[source] if can_undo else None,
        # The Tag editor finds the run by any of its writes.
        undo_operation_id=(newest.operation_ids[0] if release_fill else run) if can_undo else None,
        tracks=newest.tracks if fill.count == 1 else (),
    )


def _fold_full_auto_runs(
    entries: list[ActivityEntry], runs: Sequence[_Run]
) -> tuple[list[ActivityEntry], dict[str, tuple[ActivityEntry, ...]]]:
    """A Full Auto run and the writes inside it are one row (and what each run absorbed)."""

    indexed = {
        entry.key: entry
        for entry in entries
        if entry.source == "full_auto"
        and entry.journal == "workflow"
        and entry.folded_file_operations
    }
    owners = {op: entry.key for entry in indexed.values() for op in entry.folded_file_operations}
    if not runs and not indexed:
        return entries, {}
    by_key = {
        f"workflow:{run.operation_id}": run
        for run in runs
        if f"workflow:{run.operation_id}" not in indexed
    }
    folded: list[ActivityEntry] = []
    absorbed: dict[str, list[ActivityEntry]] = {key: [] for key in (*by_key, *indexed)}
    for entry in entries:
        if entry.journal in {"file", "filename", "artwork"} and entry.operation_ids:
            owner = owners.get(entry.operation_ids[0])
            if owner and all(owners.get(op) == owner for op in entry.operation_ids):
                absorbed[owner].append(entry)
                continue
        if entry.source == "full_auto" and entry.journal in {"file", "bulk"}:
            run_key = next(
                (
                    key
                    for key, run in by_key.items()
                    if run.started_at - BATCH_GAP <= entry.first_at
                    and entry.at <= run.finished_at + BATCH_GAP
                ),
                None,
            )
            if run_key is not None:
                absorbed[run_key].append(entry)
                continue
        folded.append(entry)
    result: list[ActivityEntry] = []
    for entry in folded:
        writes = absorbed.get(entry.key)
        if entry.key in indexed:
            result.append(entry)
            continue
        if writes:
            written = sum(
                item.count for item in writes if item.change is None or not item.change.is_undo
            )
            entry = replace(
                entry,
                title=f"{entry.title} · wrote {plural(written, 'track')}",
                detail=f"From Full Auto · {plural(written, 'file')} tagged · files verified",
                description=replace(entry.description, written=written)
                if isinstance(entry.description, WorkflowDescription)
                else entry.description,
                writes_files=True,
                kind="write" if entry.outcome != "failed" else "stopped",
                search_text=" ".join([entry.search_text, *(item.search_text for item in writes)]),
                # The writes' rows stay reachable in the journal; the run names their
                # transactions so its detail lists them.
                operation_ids=entry.operation_ids,
                folded_file_operations=tuple(
                    operation
                    for item in writes
                    if item.journal == "file" and item.outcome != "undone"
                    for operation in item.operation_ids
                ),
            )
        result.append(entry)
    return result, {key: tuple(writes) for key, writes in absorbed.items() if writes}


# Tool journals --------------------------------------------------------------------------------


def _tool_entries(
    session_factory: sessionmaker[Session], audio_repairs: Sequence[Mapping[str, Any]]
) -> list[ActivityEntry]:
    entries = _plex_nfo_entries(session_factory)
    entries.extend(_album_cover_entries(session_factory))
    entries.extend(_artist_image_entries(session_factory))
    entries.extend(_file_recovery_entries(session_factory))
    entries.extend(_program_entries(session_factory))
    conversions = LosslessConversionEventStore(session_factory).list_recent(
        limit=TOOL_JOURNAL_LIMIT
    )
    for conversion in conversions:
        undone = conversion.state == "UNDONE"
        failed = conversion.state in {"FAILED", "BLOCKED"}
        title = (
            "Undid a conversion to FLAC"
            if undone
            else "Conversion to FLAC stopped"
            if failed
            else "Converted a file to FLAC"
        )
        name = _file_name(conversion.source_path) or conversion.source_path
        entries.append(
            ActivityEntry(
                key=f"conversion:{conversion.operation_id}",
                kind="stopped" if failed else "tool",
                filters=("tools", "file_changes") if not failed else ("tools",),
                title=title,
                detail=f"{name} · {_sentence(conversion.message)}",
                at=_aware(conversion.updated_at),
                first_at=_aware(conversion.started_at),
                outcome="failed" if failed else "undone" if undone else "done",
                journal="lossless_conversion",
                operation_ids=(conversion.operation_id,),
                writes_files=not failed,
                source="lossless_conversion",
                search_text=" ".join(_folder_words(conversion.source_path)).casefold(),
                undo_operation=(
                    TOOL_UNDO_OPERATIONS["lossless_conversion"]
                    if conversion.undo_available
                    else None
                ),
                undo_operation_id=conversion.operation_id if conversion.undo_available else None,
                tracks=(
                    ActivityTrack(name, _sentence(conversion.message), conversion.source_path),
                    *_playlists_left(conversion.playlists_left),
                ),
            )
        )
    for repair in audio_repairs:
        # 0.8.64: a receipt written before the swap that never finished (pending), and one
        # settled without the trim (rolled back: nothing of it is left).
        state = str(repair.get("state") or "done")
        undoing = state == "undo_pending"
        pending = undoing or state == "pending"
        stopped = pending or state == "rolled_back"
        undone = repair.get("undone_at") is not None and not stopped
        # 0.8.37 (part LA): the receipt keeps the trimmed bytes (or a full-file backup); a repair
        # made before 0.8.37 under "Database history only" kept neither.
        undoable = pending or (not undone and not stopped and bool(repair.get("undoable", True)))
        # 0.8.64: settled, but its cleanup waits (the repaired file could not be judged yet).
        waiting = bool(repair.get("projection_pending")) and not stopped
        path = str(repair.get("path") or "")
        name = _file_name(path) or path
        try:
            removed = int(repair.get("removed_bytes") or 0)
            created = _aware(repair["created_at"])
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            entries.append(_unreadable_entry("audio_repair", str(repair["operation_id"])))
            continue
        kept = "undoable" if undoable or undone else "cannot be undone"
        said = (
            "not finished · the next start of BeatNeat finishes it or puts the repaired file "
            "back; Undo puts the original back"
            if undoing
            else "not finished · the next start of BeatNeat finishes it or puts the original "
            "back; Undo puts the original back"
            if pending
            else "stopped before it changed the file · nothing changed"
            if stopped
            else f"{removed:,} bytes trimmed · {kept}"
        )
        if waiting:
            said += (
                " · cleanup waiting: the repaired file could not be checked (it could not be "
                "read, or it changed after the repair), so both copies of the original are kept; "
                "BeatNeat tries again at each start"
            )
        if repair.get("backup_path") and not pending:
            said += f" · the original is kept at {repair['backup_path']}"
        entries.append(
            ActivityEntry(
                key=f"audio_repair:{repair['operation_id']}",
                kind="stopped" if stopped else "tool",
                filters=("tools",) if state == "rolled_back" else ("tools", "file_changes"),
                title=(
                    "Undo of a final frame repair not finished"
                    if undoing
                    else "Final frame repair not finished"
                    if pending
                    else "Final frame repair stopped"
                    if stopped
                    else "Restored a final frame" + (" · cleanup waiting" if waiting else "")
                    if undone
                    else "Repaired a final frame" + (" · cleanup waiting" if waiting else "")
                ),
                detail=f"{name} · {said}",
                at=created,
                first_at=created,
                outcome="failed" if stopped else "undone" if undone else "done",
                journal="audio_repair",
                operation_ids=(str(repair["operation_id"]),),
                writes_files=state != "rolled_back",
                source="audio_repair",
                description=RepairCleanupDescription(undone) if waiting else None,
                search_text=" ".join(_folder_words(path)).casefold(),
                undo_operation=TOOL_UNDO_OPERATIONS["audio_repair"] if undoable else None,
                undo_operation_id=str(repair["operation_id"]) if undoable else None,
                tracks=(
                    ActivityTrack(name, said if stopped else f"{removed:,} bytes trimmed", path),
                ),
            )
        )
    entries.extend(_lossless_repair_entries(session_factory))
    entries.extend(_format_conversion_entries(session_factory))
    for plex_repair in PlexArtistRepairEventStore(session_factory).list_recent(
        limit=TOOL_JOURNAL_LIMIT
    ):
        title_text = _artist_title(plex_repair)
        failed = plex_repair.state in {"FAILED", "UNDO_FAILED"}
        undone = plex_repair.state == "UNDONE"
        verb = "Merged" if plex_repair.kind == "merge" else "Repaired"
        entries.append(
            ActivityEntry(
                key=f"plex_artist:{plex_repair.operation_id}",
                kind="stopped" if failed else "plex",
                filters=("plex", "tools"),
                title=(
                    f"Restored the Plex artist “{title_text}”"
                    if undone
                    else f"{verb} the Plex artist “{title_text}”"
                ),
                detail=(
                    f"Plex artist items · {_sentence(plex_repair.message)} · media files unchanged"
                ),
                at=_aware(plex_repair.updated_at),
                first_at=_aware(plex_repair.started_at),
                outcome="failed" if failed else "undone" if undone else "done",
                journal="plex_artist_repair",
                operation_ids=(plex_repair.operation_id,),
                source="plex_artist_repair",
                search_text=title_text.casefold(),
                undo_operation=PLEX_ARTIST_UNDO if plex_repair.undo_available else None,
                undo_operation_id=(
                    plex_repair.operation_id if plex_repair.undo_available else None
                ),
            )
        )
    for merge in PlexAlbumMergeEventStore(session_factory).list_recent(limit=TOOL_JOURNAL_LIMIT):
        album = " · ".join(value for value in (merge.artist, merge.title) if value) or "an album"
        failed = merge.state == "FAILED"
        entries.append(
            ActivityEntry(
                key=f"plex_album:{merge.operation_id}",
                kind="stopped" if failed else "plex",
                filters=("plex", "tools"),
                title=f"Merged duplicate Plex albums: {album}",
                detail=(
                    f"Duplicate albums · {_sentence(merge.message)} · media files unchanged"
                    " · No Undo"
                ),
                at=_aware(merge.updated_at),
                first_at=_aware(merge.started_at),
                outcome="failed" if failed else "done",
                journal="plex_album_merge",
                operation_ids=(merge.operation_id,),
                source="plex_album_merge",
                search_text=album.casefold(),
            )
        )
    return entries


def _lossless_repair_entries(session_factory: sessionmaker[Session]) -> list[ActivityEntry]:
    """0.8.x (part D): one row per duration header repair, FLAC repair or backup-copy audio,
    with Undo while the repaired file is in place. 0.9.1: a conversion of MPEG Layer II and a
    repair of a wrapped MP3 have a row while they are not finished, and a trim of several songs is
    one row (``_trim_run_entry``): ``TOOL_JOURNAL_LIMIT`` trims, beside as many other repairs."""

    from beatneat.application.audio_trim import KIND
    from beatneat.db.media_repair_journal import (
        AUDIO_REPAIR_SPEC,
        MP2_CONTAINER_SPEC,
        RIFF_MP3_REPAIR_SPEC,
    )
    from beatneat.db.plex_repair_journal import RepairJournal
    from beatneat.db.trim_runs import recent_repairs

    rows = [
        _unfinished_repair(item, title)
        for spec, title in (
            (MP2_CONTAINER_SPEC, "Conversion of MPEG Layer II audio"),
            (RIFF_MP3_REPAIR_SPEC, "Repair of a wrapped MP3"),
        )
        for item in RepairJournal(session_factory, spec).head_entries(
            _UNFINISHED_REPAIR, limit=TOOL_JOURNAL_LIMIT
        )
    ]
    with session_factory() as session:
        trims, single = recent_repairs(session, kind=KIND, limit=TOOL_JOURNAL_LIMIT)
        found = _trim_rows(session, trims)
    rows.extend(row for row in found if not isinstance(row, str))
    single.extend(entry_id for entry_id in found if isinstance(entry_id, str))
    journal = RepairJournal(session_factory, AUDIO_REPAIR_SPEC)
    seen: set[str] = set()
    entries = []
    selections: dict[str, str] = {}
    for receipt in journal.entries(single):
        if receipt.started.get("selection_id") != receipt.run_id:
            entries.append(receipt)
            continue
        if receipt.run_id in seen:
            continue
        seen.add(receipt.run_id)
        members = journal.run_entries(receipt.run_id)
        # A Repair files run can hold other repairs too: those have their own rows.
        entries.extend(
            part for part in reversed(members) if part.started.get("selection_id") == receipt.run_id
        )
        # Only complete, homogeneous groups may use the native whole-run Undo.
        # Unsettled members retain their individual recovery actions.
        if len(members) > 1 and all(
            part.started.get("selection_id") == receipt.run_id
            and part.started.get("kind") == receipt.started.get("kind")
            and part.state in {"REPAIRED", "UNDONE"}
            for part in members
        ):
            selections.update({part.entry_id: receipt.run_id for part in members})
    for item in entries:
        kind = str(item.started.get("kind") or "duration_header")
        done_title, undone_title, stopped_title = _LOSSLESS_REPAIR_TITLES.get(
            kind, _LOSSLESS_REPAIR_TITLES["duration_header"]
        )
        plan = item.started.get("plan")
        notes: list[str] = []
        if kind == "duration_header" and isinstance(plan, Mapping):
            titles = _MANUAL_MP3_TITLES.get(str(plan.get("manual_repair")))
            if titles:
                done_title, undone_title, stopped_title = titles
                if plan.get("length_evidence") == "unknown":
                    notes.append("May be missing audio.")
                if isinstance(damage := plan.get("damage"), list):
                    notes.extend(
                        _bounded(hit["message"])
                        for hit in damage
                        if isinstance(hit, Mapping) and isinstance(hit.get("message"), str)
                    )
        # 0.9.1: done, but the Library could not follow yet, and the row says so.
        behind = bool(item.outcome.get("library_behind"))
        if behind:
            notes.append(str(item.outcome.get("problem")))
        undone = item.state == "UNDONE" or (behind and item.state == "UNDO_FAILED")
        failed = item.state in {"FAILED", "UNDO_FAILED"} and not undone
        repaired = item.state == "REPAIRED" or (behind and item.state == "ORIGINAL_RECOVERED")
        # 0.8.64: an original kept in recovery (the repaired file could not take the name, or
        # the repair stopped after the move) says why in full, and offers the Undo that puts it
        # back once the name is free.
        kept = item.state == "ORIGINAL_RECOVERED" and not behind
        # 0.9.1: an Undo that was refused (the song's tags changed since) can be asked again once
        # its reason is gone.
        again = item.state == "UNDO_FAILED" and not behind
        if item.state in {"STARTED", "STAGED"}:
            rows.append(_unfinished_repair(item, stopped_title.removesuffix(" stopped")))
            continue
        name = _file_name(item.scope) or item.scope
        said = (
            not_finished(item.message, item.outcome) if kept or again else _sentence(item.message)
        )
        if notes:
            if said and not said.endswith((".", "!", "?", "…")):
                said += "."
            said = " ".join([said, *notes])
        rows.append(
            ActivityEntry(
                key=f"lossless_repair:{item.entry_id}",
                kind="stopped" if failed or kept else "tool",
                filters=("tools",) if failed else ("tools", "file_changes"),
                title=undone_title if undone else stopped_title if failed or kept else done_title,
                detail=f"{name} · {said}",
                at=_aware(item.updated_at),
                first_at=_aware(item.started_at),
                outcome="failed" if failed or kept else "undone" if undone else "done",
                journal="lossless_audio_repair",
                operation_ids=(item.entry_id,),
                writes_files=not failed,
                source="lossless_audio_repair",
                search_text=" ".join(_folder_words(item.scope)).casefold(),
                undo_operation=(
                    TOOL_UNDO_OPERATIONS["lossless_audio_repair"]
                    if repaired or kept or again
                    else None
                ),
                undo_operation_id=item.entry_id if repaired or kept or again else None,
                tracks=(
                    ActivityTrack(
                        name,
                        said,
                        item.scope,
                        operation="hidden_songs" if kind == "hidden_songs" else "",
                    ),
                ),
            )
        )
    if not selections:
        return rows
    grouped: dict[str, list[ActivityEntry]] = {}
    separate = []
    for row in rows:
        selection = selections.get(row.operation_ids[0]) if row.operation_ids else None
        if selection is None:
            separate.append(row)
        else:
            grouped.setdefault(selection, []).append(row)
    for run_id, group in grouped.items():
        pending = [row for row in group if row.undo_operation]
        sample = (pending or group)[0]
        separate.append(
            replace(
                sample,
                key=f"lossless_repair_run:{run_id}",
                count=len(group),
                at=max(row.at for row in group),
                first_at=min(row.first_at for row in group),
                operation_ids=tuple(row.operation_ids[0] for row in group),
                undo_operation_id=run_id if pending else None,
                undo_parts=tuple(
                    ActivityChunk(
                        row.operation_ids[0], 1, TOOL_UNDO_OPERATIONS["lossless_audio_repair"]
                    )
                    for row in pending
                ),
                tracks=tuple(track for row in (pending or group) for track in row.tracks),
                detail=plural(len(group), "song"),
                search_text=" ".join(row.search_text for row in group),
            )
        )
    return separate


# How many songs of a trim a row names with their own words.
_NAMED_SONGS: Final = 3


def _trim_order(songs: Sequence[TrimmedSong]) -> list[tuple[TrimmedSong, Stands, str]]:
    """The songs of a trim, how each stands and what is to be said about it. The ones an Undo of the
    whole trim takes come first: those that are open, those with a Library that is behind or an Undo
    that was refused, and the others. Then those that were left alone or are undone."""

    from beatneat.automation.repair_owners import how_it_stands, looked_at_again

    def placed(song: TrimmedSong) -> tuple[int, TrimmedSong, Stands, str]:
        stands = how_it_stands(song.state, song.outcome)
        place = {"open": 0, "repaired": 3, "failed": 4, "back": 5}[stands]
        if stands == "failed":
            return place, song, stands, _bounded(song.message)
        if looked_at_again(song.state, song.outcome) or song.state == "UNDO_FAILED":
            if stands == "repaired":
                place = 1 if song.outcome.get("library_behind") else 2
            return place, song, stands, not_finished(song.message, song.outcome)
        return place, song, stands, ""

    ordered = sorted((placed(song) for song in songs), key=lambda found: found[0])
    return [(song, stands, words) for _place, song, stands, words in ordered]


def _trim_rows(session: Session, runs: Sequence[TrimRun]) -> list[ActivityEntry | str]:
    """The row of each of these trims, read again only when its run has a new event; a trim of one
    song is its entry's id."""

    from beatneat.db.trim_runs import trimmed_songs

    with _FACT_CACHE_LOCK:
        known = dict(_TRIM_CACHE.get(session.get_bind(), {}))
    changed = [run for run in runs if known.get(run.run_id, (0, ""))[0] != run.newest]
    songs = trimmed_songs(session, [run.run_id for run in changed])
    for run in changed:
        mine = songs[run.run_id]
        known[run.run_id] = (
            run.newest,
            mine[0].entry_id if len(mine) == 1 else _trim_run_entry(run, mine),
        )
    kept = {run.run_id: known[run.run_id] for run in runs}
    with _FACT_CACHE_LOCK:
        _TRIM_CACHE[session.get_bind()] = kept
    return [row for _newest, row in kept.values()]


def _trim_run_entry(run: TrimRun, songs: Sequence[TrimmedSong]) -> ActivityEntry:
    """0.9.1: a trim of several songs, with one Undo for all that are still trimmed or open. Its
    details (``_trim_run_detail``) have each song with its own Undo."""

    ordered = _trim_order(songs)
    count = Counter(stands for _song, stands, _words in ordered)
    trimmed, back, still_open, failed = (
        count[stands] for stands in ("repaired", "back", "open", "failed")
    )
    everything = plural(len(songs), "song")
    outcome: RowOutcome = "done"
    if trimmed:
        title = f"Trimmed {everything}"
        if trimmed < len(songs):
            title = f"Trimmed {trimmed:,} of {everything}"
    elif still_open:
        title, outcome = f"Trim of {everything} is not finished", "failed"
    elif back:
        title, outcome = f"Undid the trim of {plural(back, 'song')}", "undone"
    else:
        title, outcome = f"Trim of {everything} stopped", "failed"
    if trimmed or still_open:
        title += f" · {back:,} undone" if back else ""
        title += f" · {still_open:,} not finished" if still_open and trimmed else ""
    noted = [
        f"{_file_name(song.path) or song.path}: {words}"
        for song, stands, words in ordered
        if words and stands != "failed"
    ]
    parts = [words.rstrip(".") for words in noted[:_NAMED_SONGS]]
    if len(noted) > _NAMED_SONGS:
        parts.append(f"{len(noted) - _NAMED_SONGS:,} more inside")
    folders = list(
        dict.fromkeys(
            (_folder_words(song.path)[-2:-1] or [_file_name(song.path) or song.path])[0]
            for song in songs
        )
    )
    parts.append(
        folders[0] + (f" and {plural(len(folders) - 1, 'more folder')}" if len(folders) > 1 else "")
    )
    if failed:
        stayed = "stayed as it was" if failed == 1 else "stayed as they were"
        why = next(words for _song, stands, words in ordered if stands == "failed")
        parts.append(f"{plural(failed, 'song')} {stayed}: {why}".rstrip("."))
    if trimmed:
        parts.append("originals kept in the backup folder")
    undoable = trimmed + still_open
    stopped = outcome == "failed" or bool(still_open)
    names = {"repaired": "trimmed", "back": "the original is back"}
    return ActivityEntry(
        key=f"{TRIM_RUN_PREFIX}:{run.run_id}",
        kind="stopped" if stopped else "tool",
        filters=("tools", "file_changes") if trimmed or back else ("tools",),
        title=title,
        detail=" · ".join(parts),
        at=max(song.at for song in songs),
        first_at=run.began_at,
        outcome=outcome,
        journal="lossless_audio_repair",
        operation_ids=tuple(song.entry_id for song in songs),
        count=undoable or back or len(songs),
        description=TrimDescription(trimmed, back, still_open),
        writes_files=bool(trimmed or back),
        source="lossless_audio_repair",
        search_text=" ".join(
            dict.fromkeys(word for song in songs for word in _folder_words(song.path))
        ).casefold(),
        undo_operation=TOOL_UNDO_OPERATIONS["audio_trim_run"] if undoable else None,
        undo_operation_id=run.run_id if undoable else None,
        tracks=tuple(
            ActivityTrack(
                _file_name(song.path) or song.path, words or names.get(stands, ""), song.path
            )
            for song, stands, words in ordered[:CHANGE_TRACK_LIMIT]
        ),
    )


def _trim_run_detail(
    session_factory: sessionmaker[Session], entry: ActivityEntry
) -> ActivityDetail:
    """0.9.1: the songs of a trim. The ones with something to be known come first, with their
    words; then each with its own Undo, which is the single repair's."""

    from beatneat.db.trim_runs import trimmed_songs

    run = entry.key.partition(":")[2]
    with session_factory() as session:
        songs = trimmed_songs(session, [run])[run]
    ordered = _trim_order(songs)
    place = {song.entry_id: number for number, song in enumerate(songs)}
    # A song that is undone keeps its place among the ones nothing is said about.
    ordered.sort(key=lambda found: -1 if found[2] else place[found[0].entry_id])
    return ActivityDetail(
        entry.key,
        tuple(
            ActivityTrack(_file_name(song.path) or song.path, words, song.path)
            for song, _stands, words in ordered
            if words
        ),
        (),
        undo_items=tuple(
            ActivityChunk(
                song.entry_id,
                1,
                TOOL_UNDO_OPERATIONS["lossless_audio_repair"],
                undone=stands == "back",
                title=_file_name(song.path) or song.path,
            )
            for song, stands, _words in ordered
            if stands != "failed"
        ),
    )


_UNFINISHED_REPAIR: Final = ("STARTED", "STAGED", "ORIGINAL_RECOVERED", "UNDO_FAILED")


def not_finished(message: str, outcome: Mapping[str, Any]) -> str:
    """0.9.1: why a repair or its Undo is still open, with the place of the backup copy, or what
    happens next. Tools > Trim song starts and ends has the same words (``ui/audio_trim_work``)."""

    if outcome.get("problem"):
        return _bounded(message, 800)
    return (
        "Not finished. If no BeatNeat program is working on it now, each start looks at it again."
    )


def _unfinished_repair(item: JournalEntry, what: str) -> ActivityEntry:
    """0.9.1: a repair that a program is working on now, or that stopped, or whose Undo did."""

    name = _file_name(item.scope) or item.scope
    said = not_finished(item.message, item.outcome)
    undo = item.state == "UNDO_FAILED"
    return ActivityEntry(
        key=f"lossless_repair:{item.entry_id}",
        kind="stopped",
        filters=("tools",),
        title=what
        + (
            ": the Library is not up to date"
            if item.outcome.get("library_behind")
            else ": the Undo stopped"
            if undo
            else " is not finished"
        ),
        detail=f"{name} · {said}",
        at=_aware(item.updated_at),
        first_at=_aware(item.started_at),
        outcome="failed",
        journal="lossless_audio_repair",
        operation_ids=(item.entry_id,),
        writes_files=False,
        source="lossless_audio_repair",
        search_text=" ".join(_folder_words(item.scope)).casefold(),
        tracks=(ActivityTrack(name, said, item.scope),),
    )


# 0.8.59: a format conversion's target format, by the target file's extension.
_FORMAT_NAMES: Final[dict[str, str]] = {
    ".flac": "FLAC",
    ".mp3": "MP3",
    ".opus": "Opus",
    ".ogg": "Ogg Vorbis",
    ".m4a": "M4A",
    ".aac": "AAC",
    ".wv": "WavPack",
    ".wav": "WAV",
    ".aiff": "AIFF",
    ".aif": "AIFF",
}


# One file's Undo takes seconds. After this time it is not at work any more.
_UNDO_TAKES: Final = timedelta(minutes=10)


def _conversion_waits(item: JournalEntry | FileInRun, active: frozenset[str]) -> bool:
    """0.9.9: whether a file's conversion or Undo stopped in the middle, so that neither
    "Converted" nor "running" is true. ``active``: the runs that are still at work."""

    from beatneat.application.format_conversion_transactions import NEW_STAYS, SONG_AWAY

    if item.state in {"STARTED", "STAGED"}:
        return item.run_id not in active
    if item.state == "UNDO_STARTED":
        return datetime.now(UTC) - _aware(item.updated_at) > _UNDO_TAKES
    if item.state == "RECOVERY_REQUIRED":
        return not item.outcome.get(NEW_STAYS)
    return bool(item.outcome.get(SONG_AWAY))


def _conversion_stands(item: JournalEntry | FileInRun, active: frozenset[str]) -> str:
    """How a file counts in its run's row. One that needs recovery and does not wait has its new
    version there, changed since: it is a written one."""

    if _conversion_waits(item, active):
        return "interrupted"
    if item.state in {"STARTED", "STAGED"}:
        return "running"
    return {"UNDONE": "undone", "FAILED": "failed"}.get(item.state, "written")


def _whole_sentence(item: JournalEntry, active: frozenset[str]) -> bool:
    """Whether what a file's row says names its files, so that it is never cut short."""

    from beatneat.application.format_conversion_transactions import ORIGINAL_GONE, UNREAD

    return (
        item.state in {"UNDO_FAILED", "RECOVERY_REQUIRED"}
        or bool(item.outcome.get(ORIGINAL_GONE) or item.outcome.get(UNREAD))
        or _conversion_waits(item, active)
    )


def _conversion_track(item: JournalEntry, active: frozenset[str]) -> ActivityTrack:
    """One file of a conversion run and what became of it. One that stopped in the middle says
    where its original is, so that sentence is never cut short."""

    from beatneat.application.format_conversion_transactions import what_it_says

    whole = _whole_sentence(item, active)
    told = _bounded(what_it_says(item), 2_000) if whole else _sentence(item.message)
    if (
        not whole
        and item.state == "COMMITTED"
        and item.started.get("write_kind") == "audio_leveling"
    ):
        from beatneat.application.format_conversion_transactions import leveling_result_text

        told = _sentence(leveling_result_text(item.outcome.get("verification")))
    # 0.9.13: the songs of an album that was split all come from one file: name the song.
    path = str(item.started["target"]) if is_split(item.started) else item.scope
    return ActivityTrack(_file_name(path) or path, told, path)


def _where_the_originals_are(members: Sequence[JournalEntry]) -> str:
    """0.9.10: before, a conversion that left its originals beside the new files said that they
    were in the recovery folder."""

    moved = sum(item.started.get("retire_source") is True for item in members)
    if moved == len(members):
        return "originals kept in the recovery folder"
    left = f"{len(members) - moved:,} " if moved else ""
    also = f"{plural(moved, 'original')} kept in the recovery folder, " if moved else ""
    return f"{also}{left}{'' if moved else 'originals '}left at their place"


def _format_conversion_entries(session_factory: sessionmaker[Session]) -> list[ActivityEntry]:
    """0.8.59: one row per run of Audio leveling or Format conversion (both write through the
    format conversion journal; a leveling write says so with ``write_kind``), for the runs of the
    newest ``TOOL_JOURNAL_LIMIT`` files and as many runs before them (0.9.10: a large run hid the
    earlier ones). Its counts are those of the whole run (0.9.10). A run
    that stopped in the middle, or whose files all failed, is a stopped row with the reason. The
    row itself has no Undo: its details (``read_activity_detail``) offer each file's own Undo,
    the tool's, where that Undo can take the file (``format_conversion_undo_item``), and Tools
    keeps its Undo by run. A run with files undone since says how many. 0.9.13: an album that was
    split has one Undo, on its row, for all its songs."""

    from beatneat.application.format_conversion_transactions import ORIGINAL_GONE, UNREAD
    from beatneat.db.format_conversion_repository import (
        FORMAT_CONVERSION_SPEC,
        active_runs,
        larger_runs,
        newest_file_of_other_runs,
        without_replaced,
    )
    from beatneat.db.plex_repair_journal import RepairJournal

    runs: dict[str, list[JournalEntry]] = {}
    larger = {}
    try:
        journal = RepairJournal(session_factory, FORMAT_CONVERSION_SPEC)
        items = journal.list_recent(limit=TOOL_JOURNAL_LIMIT)
        for item in items:
            runs.setdefault(item.run_id, []).append(item)
        if len(items) == TOOL_JOURNAL_LIMIT:
            others = newest_file_of_other_runs(session_factory, runs, limit=TOOL_JOURNAL_LIMIT)
            for item in journal.entries(others):
                runs.setdefault(item.run_id, []).append(item)
            # 0.9.11: a song that a run took back and wrote again counts once, as it is now.
            read = {run: len(without_replaced(members)) for run, members in runs.items()}
            larger = larger_runs(session_factory, read)
        active = active_runs(session_factory, runs)
    except Exception:  # an older database without the journal: no rows
        return []
    rows: list[ActivityEntry] = []
    for run_id, entries in runs.items():
        members = without_replaced(entries)
        # list_recent supplies newest first. Match the whole-run folder order even when
        # several starts share a clock tick.
        members.sort(key=lambda item: (item.started_at, item.sequence))
        leveling = any(item.started.get("write_kind") == "audio_leveling" for item in members)
        whole = larger.get(run_id)
        stands = Counter(whole.ended if whole else {})
        stands.update(
            _conversion_stands(item, active) for item in (whole.not_settled if whole else members)
        )
        written, undone, failed, interrupted, running = (
            stands[name] for name in ("written", "undone", "failed", "interrupted", "running")
        )
        unsure = (
            whole.unsure_original
            if whole
            else any(
                item.outcome.get(ORIGINAL_GONE) or item.outcome.get(UNREAD)
                for item in members
                if _conversion_stands(item, active) == "written"
            )
        )
        targets = {
            _FORMAT_NAMES.get(PureWindowsPath(str(item.started.get("target") or "")).suffix.lower())
            for item in members
        }
        target = next(iter(targets)) if len(targets) == 1 and None not in targets else None
        noun, many = ("track", "tracks") if leveling else ("file", "files")
        what = "Leveling" if leveling else f"Conversion to {target}" if target else "Conversion"
        # 0.9.11: the Sound workshop writes here too, and says what it made.
        starts = [item.started for item in members]
        split = split_words(starts)
        split_held = split is not None and (
            {item.state for item in members} & {"STARTED", "STAGED", "RECOVERY_REQUIRED"}
        ) == {"RECOVERY_REQUIRED"}
        sound = split or sound_words(starts)
        if sound is not None:
            (noun, many), what = sound.noun, sound.what
        outcome: RowOutcome
        if interrupted:
            outcome = "interrupted"
            title = f"{what} was interrupted"
        elif split is not None and failed:
            # 0.9.13: it is split as a whole or not at all, so one failed song ended it.
            outcome = "failed"
            title = f"{what} stopped"
        elif written:
            outcome = "done"
            count = plural(written, noun, many)
            title = (
                sound.done.format(count=count)
                if sound is not None
                else f"Leveled {count}"
                if leveling
                else f"Converted {count} to {target}"
                if target
                else f"Converted {count}"
            )
        elif undone:
            outcome = "undone"
            count = plural(undone, noun, many)
            title = (
                sound.undone.format(count=count)
                if sound is not None
                else f"Undid the leveling of {count}"
                if leveling
                else f"Undid a conversion of {count}"
            )
        elif failed:
            outcome = "failed"
            title = f"{what} stopped"
        elif running:
            outcome = "running"
            title = f"{what} running"
        else:
            continue
        folders = list(
            dict.fromkeys(
                (_folder_words(path)[-2:-1] or [_file_name(path) or path])[0]
                for path in (whole.folder_files if whole else [item.scope for item in members])
            )
        )
        where = folders[0] + (
            f" and {plural(len(folders) - 1, 'more folder')}" if len(folders) > 1 else ""
        )
        parts = [where, "by Audio leveling" if leveling else "by Format conversion"]
        if split is not None:
            parts = [where, big_file(members[0].scope), BY_SPLIT]
        elif sound is not None:
            parts = [where, *filter(None, [sound_steps(starts)]), BY_WORKSHOP]
        if interrupted:
            parts.append(
                SPLIT_WAITS
                if split is not None and not split_held
                else f"{plural(interrupted, noun, many)} waiting for recovery; "
                "open the tool to settle"
            )
        elif failed and (split is not None or not written):
            stopped_last = [item for item in members if item.state == "FAILED"][-1:]
            parts.append(
                next((_sentence(item.message) for item in stopped_last), "") or "nothing changed"
            )
        elif failed:
            parts.append(f"{failed:,} stopped")
        if outcome == "done" and undone:
            # One file at a time from the row's details (or the tool): the rest stay written.
            parts.append(f"{undone:,} undone since")
        if outcome == "done" and not unsure:
            parts.append(_where_the_originals_are(members) if sound is None else sound.kept)
        # Home must not certify the whole selection after a partial Undo. The run itself is over,
        # and its files changed: it did not stop.
        in_part = (
            not leveling
            and bool(written)
            and (
                bool(undone or failed or running)
                or any(
                    item.state in {"UNDO_FAILED", "UNDO_STARTED"}
                    for item in (whole.not_settled if whole else members)
                )
            )
        )
        stopped = outcome in {"failed", "interrupted"}
        split_undo = split is not None and (outcome == "done" or (stopped and split_held))
        newest = max(members, key=lambda item: (item.updated_at, item.last_sequence))
        listed = members[:CHANGE_TRACK_LIMIT]
        if split is not None:
            # Its Undo takes every song that is still there, and asks with exactly these.
            there = [item for item in members if item.state not in {"UNDONE", "FAILED"}]
            listed = there if split_undo and there else members
        rows.append(
            ActivityEntry(
                key=f"format_conversion:{run_id}",
                undo_operation=SPLIT_UNDO_OPERATION if split_undo else None,
                undo_operation_id=run_id if split_undo else None,
                kind="stopped" if stopped else "tool",
                filters=("tools",) if stopped else ("tools", "file_changes"),
                title=title,
                detail=" · ".join(parts),
                at=_aware(newest.updated_at),
                first_at=_aware(whole.started_at if whole else members[0].started_at),
                outcome=outcome,
                journal="format_conversion",
                operation_ids=tuple(item.entry_id for item in reversed(members)),
                count=written or undone or (whole.files if whole else len(members)),
                writes_files=bool(written or undone),
                in_part=in_part,
                source=sound.source
                if sound is not None
                else "audio_leveling"
                if leveling
                else "format_conversion",
                search_text=" ".join(
                    word
                    for path in (
                        *(item.scope for item in members),
                        *(whole.folder_files if whole else ()),
                    )
                    for word in _folder_words(path)
                ).casefold(),
                tracks=tuple(_conversion_track(item, active) for item in listed),
            )
        )
    return rows


def _audio_repairs(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT operation_id, path, removed_bytes, created_at, undone_at, state, "
            "projection_pending, backup_path, "
            "(removed_data IS NOT NULL OR backup_path IS NOT NULL) AS undoable "
            "FROM audio_repair_receipts ORDER BY created_at DESC LIMIT :limit"
        ),
        {"limit": TOOL_JOURNAL_LIMIT},
    ).mappings()
    return [dict(row) for row in rows]


# Helpers --------------------------------------------------------------------------------------


def short_folder(path: str) -> str:
    """'M:\\Music\\Neon Atlas\\Afterglow\\01.mp3' -> 'Neon Atlas / Afterglow'."""

    parent = PureWindowsPath(path.replace("/", "\\")).parent
    parts = [
        part for part in parent.parts[-2:] if part not in {"\\", ""} and not part.endswith(":\\")
    ]
    return " / ".join(parts) or str(parent)


# A rooted drive path ("M:\Music\..."): split with string operations (PureWindowsPath took most
# of the time of building thousands of batch members' rows); anything else keeps PureWindowsPath.
def _drive_rooted(path: str) -> bool:
    return len(path) > 3 and path[1:3] == ":\\" and not path.endswith("\\") and "\\\\" not in path


def _folder_words(path: str | None) -> list[str]:
    if not path:
        return []
    normal = path.replace("/", "\\")
    if _drive_rooted(normal):
        return [part for part in normal.split("\\")[1:] if part][-3:]
    pure = PureWindowsPath(normal)
    return [part for part in pure.parts[-3:] if part and not part.endswith("\\")]


def _file_name(value: str | None) -> str | None:
    if not value:
        return None
    normal = value.replace("/", "\\")
    if _drive_rooted(normal):
        return normal.rpartition("\\")[2] or None
    return PureWindowsPath(normal).name or None


def _folder_key(value: str) -> str:
    normal = value.replace("/", "\\")
    if _drive_rooted(normal):
        parent = normal.rpartition("\\")[0]
        return (parent if len(parent) > 2 else parent + "\\").casefold()
    return str(PureWindowsPath(normal).parent).casefold()


def _path_key(value: str) -> str:
    return value.replace("/", "\\").casefold()


def _aware(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _sentence(message: str) -> str:
    text_value = " ".join(message.split())
    head, separator, _rest = text_value.partition(". ")
    return (head + ("." if separator else "")).rstrip(".")[:160]


def _bounded(value: str, limit: int = 240) -> str:
    text_value = " ".join(value.split())
    return text_value if len(text_value) <= limit else text_value[: limit - 1] + "…"


def entry_document(entry: ActivityEntry) -> dict[str, Any]:
    """One row as the automation operations return it (times in UTC)."""

    return {
        "key": entry.key,
        "kind": entry.kind,
        "filters": list(entry.filters),
        "title": entry.title,
        "detail": entry.detail,
        "at": entry.at.isoformat(),
        "first_at": entry.first_at.isoformat(),
        "outcome": entry.outcome,
        "journal": entry.journal,
        "operation_ids": list(entry.operation_ids),
        "count": entry.count,
        # 0.9.10: the group has more files than ``count``, and its Undo takes back these only.
        "at_least": entry.at_least,
        "undo_count": entry.undo_count,
        "matched_song": {"title": entry.match.title, "path": entry.match.path}
        if entry.match
        else None,
        "related_operations": [link.operation for link in entry.links],
        "writes_files": entry.writes_files,
        "source": entry.source,
        # Several covers have no Undo of one call: the details name each one's (``undo_items``).
        "undo_operation": entry.undo_operation if entry.undo_operation_id else None,
        "undo_operation_id": entry.undo_operation_id,
        "revoke_paths": list(entry.revoke_paths),
        "scan_job_id": entry.scan_job_id,
        "batch_undo_operation_id": entry.batch_undo_operation_id,
        "batch_undo_blocked": entry.batch_undo_blocked,
        # 0.9.13: the music folder moved after this change.
        "undo_unavailable_reason": moved_undo_reason(entry),
        "tracks": [
            {"title": track.title, "detail": track.detail, "path": track.path}
            for track in entry.tracks
        ],
    }


def _change_documents(track: ActivityTrack) -> list[dict[str, Any]]:
    return [
        {
            "field": change.field,
            "label": change.label,
            "before": change.before,
            "after": change.after,
        }
        for change in track.changes
    ]


def detail_document(detail: ActivityDetail) -> dict[str, Any]:
    return {
        "key": detail.key,
        # 0.8.37 (part LE): each track's ``changes``: the tags its write changed, old -> new.
        "tracks": [
            {
                "title": track.title,
                "detail": track.detail,
                "path": track.path,
                "changes": _change_documents(track),
            }
            for track in detail.tracks
        ],
        "track_count": detail.track_count or len(detail.tracks),
        "verified_steps": detail.verified_steps,
        "undo_unavailable": list(detail.undo_unavailable),
        "undo_albums": [
            {
                "operation_id": album.operation_id,
                "undo_operation": album.undo_operation,
                "title": album.title,
                "count": album.count,
            }
            for album in detail.undo_albums
        ],
        "recycled_files": [
            {"path": file.path, "removed_at": file.removed_at.isoformat(), "batch": file.batch}
            for file in detail.recycled_files
        ],
        "steps": [
            {
                "journal": step.journal,
                "operation_id": step.operation_id,
                "event_index": step.event_index,
                "event_type": step.event_type,
                "occurred_at": step.occurred_at.isoformat(),
            }
            for step in detail.steps
        ],
        # Each separate Review write or file of a leveling or conversion run.
        "undo_items": [
            {
                "operation_id": item.operation_id,
                "title": item.title,
                "undo_operation": item.undo_operation,
                "undone": item.undone,
                **({"with_repairs": True} if item.with_repairs else {}),
            }
            for item in detail.undo_items
        ],
    }


def group_by_day(
    entries: Iterable[ActivityEntry], *, today: datetime, to_local: Callable[[datetime], datetime]
) -> list[tuple[str, list[ActivityEntry]]]:
    """The rows under day headings: Today, Yesterday, then dates (in the user's local time)."""

    local_today = to_local(today).date()
    groups: list[tuple[str, list[ActivityEntry]]] = []
    for entry in entries:
        day = to_local(entry.at).date()
        if day == local_today:
            label = "Today"
        elif (local_today - day).days == 1:
            label = "Yesterday"
        else:
            label = day.strftime("%A %d %B %Y").replace(" 0", " ")
        if groups and groups[-1][0] == label:
            groups[-1][1].append(entry)
        else:
            groups.append((label, [entry]))
    return groups


__all__ = [
    "ACTIVITY_FILTERS",
    "CONVERSION_UNDO_OPERATION",
    "DEFAULT_ACTIVITY_LIMIT",
    "FILTER_KEYS",
    "FORMAT_CONVERSION_JOURNAL",
    "HOME_ACTIVITY_LIMIT",
    "HOME_ACTIVITY_PARTS",
    "HOME_HEAD_LIMIT",
    "LETTER_REPAIR",
    "LEVELING_UNDO_OPERATION",
    "MAX_ACTIVITY_LIMIT",
    "SETTLEMENT_EXECUTE",
    "SETTLEMENT_PREVIEW",
    "SETTLEMENT_UNDO",
    "TOOL_SOURCES",
    "TOOL_UNDO_OPERATIONS",
    "ActivityChunk",
    "ActivityDetail",
    "ActivityEntry",
    "ActivityFeed",
    "ActivityFilter",
    "ActivityTrack",
    "FieldChange",
    "detail_document",
    "entry_document",
    "entry_for_change",
    "field_changes",
    "find_entry",
    "format_conversion_undo_item",
    "group_by_day",
    "home_shows",
    "read_activity",
    "read_activity_detail",
    "read_home_activity",
    "scan_scope_text",
    "short_folder",
]
