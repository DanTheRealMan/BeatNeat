"""Every maintenance tool the desktop offers, in Tools' groups (0.8.9, Activity and Tools).

``TOOL_GROUPS`` maps each existing tool and audit into one of the wireframe's groups: **Plex**
(shown when Plex is set up), **Tags and names** and **Audio files**. A tool is either converted
to the five steps (``ui/tool_run.py``; its adapter is in ``ADAPTERS``) or opens today's window
or action from its group (``opens``). Nothing here invents a tool: every entry is a window or an
action the desktop already had (the automation operations are the inventory).

The adapters call the shared automation service, the same operations as the HTTP API, MCP and
the CLI, and turn their results into the page's rows, its one structured write confirmation and
its Undo:

* **Artist names**: ``library.artist_names.audit`` / ``.unify.preview`` / ``.unify.execute`` /
  ``.unify.undo``; "Use another value…" saves an override (``.overrides.set``), a decision that
  writes no file.
* **Release IDs**: ``library.release_ids.audit`` / ``.repair.preview`` / ``.execute`` /
  ``.undo``.
* **Credits**: ``library.credits.audit`` / ``.repair.*``.
* **Comment frames**: ``library.comment_frames.audit`` / ``.repair.*``.
* **Files named as another format** (0.8.x, unreleased; part C): ``library.content_mismatch.audit``
  / ``library.content_mismatch.rename.preview`` / ``.execute`` / ``.undo``: MP4/AAC audio under
  an .mp3 name renamed to .m4a (setting ``content_mismatch_files``); 0.8.62: audio-only .webm
  and .mkv files renamed to .mka (setting ``matroska_rename_to_mka``).
* **Compare with backup copies** (0.8.37 part QX; ``ui/backup_compare_tool.py``):
  ``library.backup_compare.audit``, then ``library.recovery.restore.preview`` / ``.execute`` for
  the files managed recovery still holds.

0.8.36 (part RD): Artist names, Release IDs and Credits carry every
option their windows had, and the windows retired:

* **Artist names**: the "find an artist" and class filters, a page of 200 artists and Load more,
  "Include review variants" and "Sync Plex and merge artists", a typed spelling, More > Remove my
  choice / Show my choices / Show the journal (``.overrides.remove``, ``.overrides``,
  ``.journal``), the artist in full, and every renamed file, Plex merge and album split of a
  unification in the Results tab;
* **Release IDs**: the folder and status filters, Load more, "Include unverified files", the
  file in full, and the files repaired and the Plex duplicate-album groups now mergeable;
* **Credits**: the status filter, the folder that narrows the listed files, Load more, the
  "Not repaired" column, the file in full, and every written, failed, isolated, refused or not
  written file.

0.8.37 (part RD2, 6A stage 2): the Comment frames, Duplicate copies, Plex artist items and
Duplicate albums windows retired too (and with them ``CreditsDialog``, the base four windows
shared). Comment frames is here, with Credits' status filter, folder narrowing, Load more and
file in full; the duplicate-copies tool is in ``ui/tool_adapters_duplicates.py``, Plex artist
items and Duplicate albums in ``ui/tool_adapters_plex.py``; the helpers every adapter shares
are in ``ui/tool_common.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from beatneat.application.comment_frames import STATUSES as FRAME_STATUSES
from beatneat.application.credits_audit import STATUSES as CREDIT_STATUSES
from beatneat.application.mka_names import REASON as MKA_REASON
from beatneat.application.move_warnings import warning_lines
from beatneat.application.over_long_paths import renamed_to_fit_rows
from beatneat.audio.mood_signal import ADDON_REQUIRED, mood_addon_available
from beatneat.automation.mood_operations import mood_tool_name
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.album_picture_undo import PictureControls
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.credit_details import changes_text as credit_changes_text
from beatneat.ui.credit_details import code_text as credit_code_text
from beatneat.ui.credit_details import (
    evidence_label,
    frame_details_text,
    in_folder,
    reasons_text,
    status_label,
)
from beatneat.ui.credit_details import field_label as credit_field_label
from beatneat.ui.credit_details import file_details_text as credit_details_text
from beatneat.ui.credit_details import not_repaired_text as credit_not_repaired_text
from beatneat.ui.credit_details import refusal_text as credit_refusal_text
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.missing_albums_tool import MissingAlbumsTool
from beatneat.ui.playlist_file_confirmation import (
    playlist_exception_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool
from beatneat.ui.rolled_back_approvals_tool import RolledBackApprovalsTool
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_adapters_plex import AlbumDuplicatesTool, PlexArtistsTool
from beatneat.ui.tool_common import (
    AUDIT_PAGE,
    MAX_FILES,
    change_rows,
    entries,
    mapping,
    plural,
    refused_lines,
    status_note,
    value_text,
)
from beatneat.ui.tool_details import (
    CLASS_FILTERS,
    CLASS_LABELS,
    RELEASE_REPAIR_STATUSES,
    RELEASE_STATUS_FILTERS,
    RELEASE_STATUS_LABELS,
    SOURCE_LABELS,
    canonical_choices,
    identity_details_text,
    release_changes_text,
    release_file_details_text,
)
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolOption,
    ToolRow,
    step_names,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# A unification names at most this many artists (the operation's own limit).
MAX_IDENTITIES: Final = 100
# The Credits status filter: (words, the audit's statuses; None: the files needing attention).
CREDIT_STATUS_FILTERS: Final[tuple[tuple[str, tuple[str, ...] | None], ...]] = (
    ("Credits lost", ("lost",)),
    ("Needs attention", None),
    ("Unverifiable", ("unverifiable",)),
    ("Changed since the write", ("changed_since_write",)),
    ("Unreadable", ("unreadable",)),
    ("Every written file", CREDIT_STATUSES),
)
# 0.8.37 (6A stage 2): the Comment frames status filter, as its retired window listed them.
FRAME_STATUS_FILTERS: Final[tuple[tuple[str, tuple[str, ...] | None], ...]] = (
    ("Copied by a write", ("copied",)),
    ("Needs attention", None),
    ("Unproven", ("unproven",)),
    ("Already in the file", ("already_present",)),
    ("Changed since the write", ("changed_since_write",)),
    ("Unreadable", ("unreadable",)),
    ("Every file with the frame", FRAME_STATUSES),
)


@dataclass(frozen=True, slots=True)
class ToolShortcut:
    """An exact search phrase that opens a specific mode of the matching tool."""

    phrase: Message
    action: str


@dataclass(frozen=True, slots=True)
class ToolEntry:
    """One tool in the list: its words, its group, and how it opens."""

    key: str
    name: str
    what: str
    group: str
    # "run": a shared Tools page; "page", "dialog" or "settings": an existing opener.
    opens: str
    help_topic: str
    requires_plex: bool = False
    search_aliases: tuple[str, ...] = ()
    # 0.8.58: False for a tool that writes nothing (no file, tag or Plex change): it shows the
    # three read-only steps (``tool_run.step_names``) instead of the five.
    writes: bool = True
    shortcut: ToolShortcut | None = None


def tool_steps(key: str) -> tuple[str, ...]:
    """The steps the catalog's tool ``key`` shows, from its ``writes`` declaration."""

    return step_names(writes=TOOLS_BY_KEY[key].writes)


@dataclass(frozen=True, slots=True)
class ToolGroup:
    key: str
    name: str
    note: str
    tools: tuple[ToolEntry, ...]


TOOL_GROUPS: Final[tuple[ToolGroup, ...]] = (
    ToolGroup(
        "plex",
        "Plex",
        "Sync and organize Plex or configure another server",
        (
            ToolEntry(
                "plex_sync",
                "Sync to Plex",
                "Preview Plex updates for selected tracks or saved folders",
                "plex",
                "run",
                "plex",
                requires_plex=True,
                search_aliases=("Sync a folder to Plex",),
            ),
            ToolEntry(
                "plex_artists",
                "Plex artist items",
                "Artist items that disagree with their tracks, and duplicate artists to merge",
                "plex",
                "run",
                "plex",
                requires_plex=True,
            ),
            ToolEntry(
                "album_duplicates",
                "Duplicate albums",
                "The same album listed more than once in Plex, merged into one",
                "plex",
                "run",
                "plex",
                requires_plex=True,
            ),
            ToolEntry(
                "plex_playlists",
                "Plex playlists",
                "Save a recipe and preview the full order for Plex or a Navidrome playlist file",
                "plex",
                "run",
                "plex",
                search_aliases=("Rule-based playlists", "Recently fixed", "BPM key mood"),
            ),
            ToolEntry(
                "plex_playlist_repeats",
                "Plex playlist repeats",
                "Find repeated Plex tracks and preview the exact entries in one playlist",
                "plex",
                "run",
                "plex",
                requires_plex=True,
                search_aliases=("Repeated tracks", "Playlist duplicate entries"),
            ),
            ToolEntry(
                "plex_sidecars",
                "Plex music sidecars",
                "Preview an artist or album sidecar for one selected track",
                "plex",
                "run",
                "plex",
            ),
            ToolEntry(
                "media_servers",
                "Other media servers",
                "Review verified changes before asking other servers to refresh",
                "plex",
                "run",
                "plex",
            ),
            # 0.8.63: Kodi's Clean on request and a folder's cover refresh (ui/kodi_library_tool).
            ToolEntry(
                "kodi_library",
                "Kodi library",
                "Clean Kodi's library or refresh replaced covers. New pictures need a folder scan",
                "plex",
                "run",
                "media-servers",
                search_aliases=("Kodi clean", "Kodi covers", "Clean library"),
            ),
            ToolEntry(
                "kodi_album_covers",
                "Kodi album covers",
                "Save a shared album cover and ask Kodi to scan folders with new pictures",
                "plex",
                "run",
                "media-servers",
                search_aliases=("Kodi album art", "folder.jpg", "Kodi cover files"),
            ),
            ToolEntry(
                "kodi_playlists",
                "Kodi playlists",
                "Check and repair saved Kodi playlists after library files move",
                "plex",
                "run",
                "media-servers",
                search_aliases=("Kodi saved playlists", "Kodi playlist repair"),
            ),
            # 0.8.64: JRiver's static playlist places of removed copies (ui/jriver_playlists_tool).
            ToolEntry(
                "jriver_playlists",
                "JRiver playlists",
                "Give removed copies' JRiver playlist places to the kept copies, after a preview",
                "plex",
                "run",
                "media-servers",
                search_aliases=("JRiver playlist repair", "Smartlist", "JRiver playlists"),
            ),
        ),
    ),
    ToolGroup(
        "tags",
        "Tags and names",
        "the tags BeatNeat reads and writes",
        (
            ToolEntry(
                "artist_names",
                "Artist names",
                "One spelling per artist across your files and Plex",
                "tags",
                "run",
                "tool-artist-names",
            ),
            ToolEntry(
                "release_ids",
                "Release IDs",
                "MusicBrainz identifiers left from an older album",
                "tags",
                "run",
                "tool-release-ids",
            ),
            ToolEntry(
                "credits",
                "Credits",
                "Credits an older write dropped or joined",
                "tags",
                "run",
                "tool-credits",
            ),
            ToolEntry(
                "comment_frames",
                "Comment frames",
                "Comments an older write copied from the ID3v1 trailer",
                "tags",
                "run",
                "tool-comment-frames",
            ),
            # 0.8.21: junk genres, spellings and merges, and the real genres.
            ToolEntry(
                "genres",
                "Genres",
                "Junk, missing and misspelled genres, and the real genre from MusicBrainz, "
                "backups or mirror copies",
                "tags",
                "run",
                "tool-genres",
            ),
            ToolEntry(
                "research",
                "Research",
                "Look up selected tracks and review the evidence for their original releases",
                "tags",
                "run",
                "deep-research",
                writes=False,
            ),
            # 0.8.61: the albums MusicBrainz knows for an artist that the Library lacks.
            ToolEntry(
                "missing_albums",
                "Missing albums",
                "Albums, EPs and singles MusicBrainz lists for an artist that your Library "
                "lacks; read-only, with a CSV export",
                "tags",
                "run",
                "tool-missing-albums",
                search_aliases=("Discography", "Missing albums of an artist"),
                writes=False,
            ),
            # 0.8.63: approvals a failed Apply marked as used although it put the files back
            # (ui/rolled_back_approvals_tool.py).
            ToolEntry(
                "rolled_back_approvals",
                "Approvals put back by a failed Apply",
                "Files a failed Apply put back but marked as written: their approvals go back "
                "to Review",
                "tags",
                "run",
                "tool-rolled-back-approvals",
                search_aliases=("Failed Apply", "Lost approvals", "Approved files missing"),
            ),
            # 0.8.61: corrections made on MusicBrainz after a track was written, into Review.
            ToolEntry(
                "musicbrainz_recheck",
                "Check matched tracks against MusicBrainz",
                "Send what MusicBrainz corrected since a track was matched to Review as proposals",
                "tags",
                "dialog",
                "musicbrainz-recheck",
                search_aliases=("Recheck MusicBrainz", "MusicBrainz corrections"),
                writes=False,
            ),
            ToolEntry(
                "folder_art",
                "Folder artwork",
                "Compare folder covers, quarantine shared images and repair Plex posters",
                "tags",
                "run",
                "plex",
            ),
            ToolEntry(
                "cover_only",
                "Write a cover",
                "Review current and new front covers for selected tracks and albums",
                "tags",
                "run",
                "cover-only",
            ),
            # Part AF: the cover facts behind the Albums view's small and mixed covers.
            ToolEntry(
                "cover_facts",
                "Read cover facts",
                "Read each track's embedded picture for Albums' small and mixed covers; read-only",
                "tags",
                "run",
                "cover-facts",
                writes=False,
            ),
        ),
    ),
    ToolGroup(
        "audio",
        "Audio files",
        "never changes audio unless the tool says so",
        (
            ToolEntry(
                "look_alikes",
                "Fingerprint look-alikes",
                "Compare tracks that share an acoustic fingerprint",
                "audio",
                "page",
                "duplicates",
            ),
            ToolEntry(
                "integrity",
                "Integrity audit",
                # 0.9.8: it records its findings (its Check asks to switch to writing).
                "Check the tracks selected in Library for damage; saves what it finds, "
                "changes no file",
                "audio",
                "run",
                "audio-integrity",
                writes=False,
            ),
            # 0.8.63: the files an older version of the integrity audit checked.
            ToolEntry(
                "integrity_recheck",
                "Check files again",
                "Audit again the files an older version of the integrity audit checked, so "
                "their badges are current; read-only",
                "audio",
                "run",
                "audio-integrity",
                search_aliases=("Checked by an older version", "Outdated integrity verdicts"),
                writes=False,
            ),
            ToolEntry(
                "changed_files",
                words.CHANGED_TITLE.text,
                words.CHANGED_DESCRIPTION.text,
                "audio",
                "run",
                "audio-integrity",
                search_aliases=("SHA-256", "file comparison", "Remember these files"),
                writes=False,
            ),
            # 0.8.37 (part RP): every file decoded from its first frame to its last.
            ToolEntry(
                "decode_verify",
                "Full decode check",
                "Decode every file to find damage inside the audio (decoder errors, a FLAC's MD5, "
                "silence runs); read-only",
                "audio",
                "run",
                "audio-integrity",
                writes=False,
            ),
            ToolEntry(
                "audio_leveling",
                "Audio leveling",
                "Measure loudness and review track or album gains. Tags only writes ReplayGain.",
                "audio",
                "run",
                "audio-integrity",
                shortcut=ToolShortcut(words.TOOLS_SEARCH_LOUDNESS_TAGS, "audio_leveling_tags"),
            ),
            # 0.9.1: silence, and other songs of a radio recording, at the edges of songs.
            ToolEntry(
                "audio_trim",
                "Trim song starts and ends",
                "Find long silence and parts of other songs at the start and end, listen, and "
                "cut them off",
                "audio",
                "run",
                "trim-songs",
                search_aliases=("Silence", "Radio recordings", "Crossfade", "Cut"),
            ),
            ToolEntry(
                "tempo_key",
                "BPM and key",
                "Measure tempo and opening key, then preview and write tags for a selected track",
                "audio",
                "run",
                "audio-integrity",
            ),
            ToolEntry(
                "mood",
                mood_tool_name(),
                "Measure mood locally, then preview and fill an empty mood tag"
                if mood_addon_available()
                else ADDON_REQUIRED,
                "audio",
                "run",
                "audio-integrity",
            ),
            ToolEntry(
                "final_frames",
                "Repair final frames",
                "Trim an incomplete last MP3 frame of the selected tracks (under 26 ms)",
                "audio",
                "run",
                "audio-integrity",
            ),
            ToolEntry(
                "duration_header",
                "Repair MP3 duration headers",
                "Fix duration headers for the MP3 files selected in Library",
                "audio",
                "run",
                "audio-integrity",
            ),
            ToolEntry(
                "flac_rebuild",
                "Repair FLAC files",
                "Repair a FLAC padding layout after reviewing the selected files",
                "audio",
                "run",
                "audio-integrity",
            ),
            # 0.8.63: an M4A whose container size still counts a removed video track.
            ToolEntry(
                "mp4_container",
                "Repair MP4 containers",
                "Correct the container size of the M4A files selected in Library when audio "
                "taken from a video still counts the removed video; every sample is kept",
                "audio",
                "run",
                "audio-integrity",
                search_aliases=("Repair M4A", "MP4 container size"),
            ),
            ToolEntry(
                "lossless",
                "Format conversion",
                "Convert to a new audio format with a preview, verification and Undo",
                "audio",
                "page",
                "lossless-conversion",
            ),
            # 0.8.x (unreleased; part C): another format under a file's name.
            ToolEntry(
                "content_mismatch",
                "Files named as another format",
                "AAC and other audio stored under an .mp3 name, renamed to their own extension",
                "audio",
                "run",
                "audio-integrity",
            ),
            # 0.8.37 part QX: is any music missing from the Library?
            ToolEntry(
                "backup_compare",
                "Compare with backup copies",
                "Music missing or emptied since a backup copy was made, and its restore; "
                "read-only until you restore",
                "audio",
                "run",
                "tool-backup-compare",
            ),
        ),
    ),
)
TOOLS_BY_KEY: Final[dict[str, ToolEntry]] = {
    tool.key: tool for group in TOOL_GROUPS for tool in group.tools
}


# Shared helpers (0.8.37: in ui/tool_common.py, shared with the adapters of the retired
# windows) ------------------------------------------------------------------------------------

_mapping = mapping
_entries = entries
_plural = plural


def _files(count: int) -> str:
    return words.TOOL_ADAPTER_NUMBER_FILES(n=count)


def _artist_summary(found: int, files: int, offline: bool) -> tuple[str, str]:
    note = words.TOOL_ADAPTER_ARTIST_COUNT(files_text=_files(files))
    if offline:
        note += " · " + words.TOOL_ADAPTER_CANNOT_READ()
    return (
        words.TOOL_ADAPTER_ARTISTS_FOUND(n=found) if found else words.TOOL_ADAPTER_ALL_SPELLED(),
        note,
    )


def _repair_summary(count: int, repairable: int, scanned: int, total: int) -> tuple[str, str]:
    return (
        words.TOOL_ADAPTER_REPAIRABLE(files_text=_files(count), repairable=repairable)
        if count
        else words.TOOL_ADAPTER_NO_REPAIR(),
        words.TOOL_ADAPTER_SCANNED(done=scanned, n=total),
    )


def _rename_summary(
    count: int, renamable: int, checked: int, files: int, kept: int, unread: int
) -> tuple[str, str]:
    note = words.TOOL_ADAPTER_READ_COUNT(done=checked, files_text=_files(files))
    if kept:
        note += " · " + words.TOOL_ADAPTER_MKA_KEPT(n=kept)
    if unread:
        note += " · " + words.TOOL_ADAPTER_MKA_UNREAD(n=unread)
    return (
        words.TOOL_ADAPTER_RENAMABLE(files_text=_files(count), count=renamable)
        if count
        else words.TOOL_ADAPTER_NO_RENAME(),
        note,
    )


def _repair_undo_spec(name: str, outcome: ApplyOutcome, extra: str = "") -> WriteConfirmationSpec:
    count = max(1, outcome.count)
    title = words.TOOL_ADAPTER_UNDO_FILES(n=count)
    return WriteConfirmationSpec(
        title=title,
        summary=words.TOOL_ADAPTER_UNDO_SUMMARY(operation=name) + (f" {extra}" if extra else ""),
        rows=(),
        steps=(
            words.TOOL_ADAPTER_UNDO_VERIFY(),
            words.TOOL_ADAPTER_UNDO_BACKUP(),
            words.TOOL_ADAPTER_UNDO_LOG(),
        ),
        confirm_label=title,
        unchanged=(words.TOOL_ADAPTER_AUDIO(), words.TOOL_ADAPTER_UNCHANGED()),
    )


# Artist names -----------------------------------------------------------------------------------


def unification_lines(result: Mapping[str, Any]) -> tuple[str, ...]:
    """What a unification did, file by file (the retired window's results log): failures,
    renamed files, Plex artist merges and the album splits its sync merged or left."""

    merges = _entries(result.get("plex_artist_merges"))
    # 0.7.48: a file whose write failed was isolated; the rest were written.
    failed = _entries(result.get("failed_files"))
    unwritten = _entries(result.get("not_written"))
    count = int(result.get("file_count") or 0)
    lines = [
        f"Unified {_plural(count, 'file')}, renamed {int(result.get('rename_count') or 0):,} · "
        "Plex artist merges verified: "
        f"{sum(item.get('outcome') == 'verified' for item in merges):,}"
        f"{status_note(result.get('status'))}"
        + (f" · {len(failed):,} failed" if failed else "")
        + (f" · {len(unwritten):,} not written" if unwritten else "")
    ]
    for item in failed:
        lines.append(f"  failed, left unchanged: {item.get('path')} · {item.get('message')}")
    for item in unwritten:
        lines.append(f"  not written: {item.get('path')} · {item.get('reason')}")
    if result.get("recovery_required"):
        lines.append(
            "  Transaction recovery is required: restart BeatNeat and review Activity before "
            "writing again."
        )
    for rename in _entries(result.get("renamed_paths")):
        lines.append(f"  renamed: {rename.get('from')} → {rename.get('to')}")
    for change in _entries(result.get("plex_rating_key_changes")):
        lines.append(
            f"  Plex artist {change.get('from')} merged into {change.get('to')} "
            f"({change.get('identity_id')})"
        )
    for merge in merges:
        if merge.get("outcome") not in {"verified", None}:
            lines.append(
                f"  Plex merge {merge.get('identity_id')}: {merge.get('outcome')} · "
                f"{merge.get('message') or merge.get('reason')}"
            )
        for refusal in _entries(merge.get("refused")):
            lines.append(f"    not merged: {refusal.get('rating_key')} · {refusal.get('message')}")
    lines.extend(album_split_lines(result))
    remaining = int(result.get("remaining_files") or 0)
    if remaining:
        lines.append(f"  {_plural(remaining, 'more file')}: preview again to continue.")
    return tuple(lines)


def album_split_lines(result: Mapping[str, Any]) -> list[str]:
    """0.7.49: album containers the sync or the unification merged, and splits left."""

    lines: list[str] = []
    check = result.get("plex_album_splits")
    for source in (result.get("plex_sync"), check):
        for item in _entries(_mapping(source).get("album_consolidation_items")):
            lines.append(
                f"  Plex album {item.get('artist')} - {item.get('title')}: "
                f"{_plural(len(item.get('duplicate_rating_keys') or []), 'split container')} "
                f"merged into {item.get('primary_rating_key')} ({item.get('outcome')})"
            )
    if not isinstance(check, Mapping):
        return lines
    for item in _entries(check.get("album_consolidation_remaining")):
        if item.get("folder"):
            lines.append(
                f"  album still split in Plex: {item.get('artist')} - {item.get('title')} in "
                f"{item.get('folder')} · {item.get('message')}"
            )
    for item in _entries(check.get("album_consolidation_cross_artist")):
        lines.append(
            f"  album under several Plex artists: {item.get('title')} in {item.get('folder')} · "
            f"{item.get('message')}"
        )
    return lines


ALPHABET_LOOKUP: Final = "library.artist_names.alphabet_lookup.run"


def alphabet_lines(result: Mapping[str, Any]) -> list[str]:
    """0.9.8: the artists MusicBrainz names in none of your languages, each with its page."""

    return [
        f"  no name in your languages: {item.get('name') or item.get('artist_id')} · "
        f"{item.get('musicbrainz_url')}"
        for item in _entries(result.get("without_name"))
    ]


def alphabet_lookup_preview(service: Any) -> PreviewOutcome:
    """0.9.8: count the artists to look up; the confirmation sends one request per artist."""

    result = _mapping(service.invoke(ALPHABET_LOOKUP, {}))
    confirmation = result.get("confirmation_id")
    missing = int(result.get("missing") or 0)
    lines = tuple(alphabet_lines(result))
    if not isinstance(confirmation, str) or not missing:
        return PreviewOutcome(None, 0, str(result.get("message") or ""), lines=lines)
    spec = WriteConfirmationSpec(
        title=f"Look up {_plural(missing, 'artist')}",
        summary=str(result.get("message") or ""),
        rows=(),
        steps=(
            "BeatNeat asks MusicBrainz for each artist's names, one request per artist.",
            "Then audit again and preview the names in Artist names. No file changes now.",
        ),
        kind="change",
        reversibility="Nothing in your files or in Plex changes.",
    )
    return PreviewOutcome(spec, missing, str(result.get("message") or ""), confirmation, lines)


class ArtistNamesTool:
    """One spelling per artist (the wireframe's tool)."""

    key = "artist_names"
    # 0.9.8: Preview plans at most this many artists (the page says so).
    preview_limit = MAX_IDENTITIES
    name = "Artist names"
    description = (
        "Plex lists each spelling of an artist separately. This tool finds artists spelled more "
        "than one way and gives each one spelling, in your files and in Plex. Only the artist "
        "and album artist tags change; files are renamed by your template."
    )
    help_topic = "tool-artist-names"
    columns = ("Use this spelling", "Other spellings found", "Files")
    why_column = "Why this spelling"
    noun = "artist"
    cancellable = True
    # 0.8.36 (6A stage 1): every option of the retired Artist Names window.
    has_full_tool = False
    takes_query = True
    pages = True
    has_details = True
    free_choice = "Type another spelling…"
    filters = (
        ToolFilter(
            "query",
            "Find an artist by any spelling",
            placeholder="Find an artist by any spelling (empty: every artist)",
            tooltip="Lists only the artists with a spelling that holds these words. Applies "
            "when you audit (Enter audits).",
        ),
        ToolFilter(
            "artist_class",
            "Show artists by class",
            kind="choice",
            choices=CLASS_FILTERS,
            tooltip="Lists only the artists of one class. Applies when you audit.",
        ),
    )
    options = (
        ToolOption(
            "include_review",
            "Include review variants",
            "Also unify the checked artists' aliases, typos and diacritics (the Review class). "
            "Checking an artist of the Review class includes its own review variants anyway.",
        ),
        ToolOption(
            "plex",
            "Sync Plex and merge artists",
            "After the write, synchronize Plex for the written files and merge the emptied "
            "duplicate Plex artists into the one spelling. A Plex merge has no automatic Undo.",
            default=True,
        ),
    )
    actions = (
        ToolAction(
            "remove_choice",
            "Remove my choice",
            "Remove the spelling you chose for the selected artist: a decision, no file changes. "
            "The artist's spelling then follows Settings > Tags and names > Artist names > "
            "Artist name spelling, and the audit runs again.",
            progress_text="Removing your choice…",
            needs_row=True,
            applies=lambda row: _mapping(row.payload).get("canonical_source") == "user_override",
        ),
        ToolAction(
            "choices",
            "Show my choices",
            "List every spelling you chose, in the Results tab.",
            progress_text="Reading the spellings you chose…",
            reads_only=True,
        ),
        ToolAction(
            "journal",
            "Show the journal",
            "List the newest unifications, Plex artist merges and choices, in the Results tab.",
            progress_text="Reading the artist-name journal…",
            reads_only=True,
        ),
        # 0.9.8: artist names in your own alphabet.
        ToolAction(
            "alphabet_lookup",
            words.TOOL_ADAPTER_ALPHABET_LOOKUP.text,
            words.TOOL_ADAPTER_ALPHABET_LOOKUP_TIP.text,
            progress_text=words.TOOL_ADAPTER_ALPHABET_COUNTING.text,
            writes="change",
        ),
    )

    def details_text(self, row: ToolRow) -> str:
        return identity_details_text(_mapping(row.payload))

    def row_paths(self, row: ToolRow) -> tuple[Path, ...]:
        """0.9.8: the songs that keep a name in another alphabet as it is (the right-click
        track menu opens them)."""

        blocking = _mapping(_mapping(_mapping(row.payload).get("alphabet")).get("blocking"))
        return tuple(Path(str(path)) for path in blocking.get("paths") or [] if path)

    def apply_action(
        self, service: Any, key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        if key != "alphabet_lookup" or not isinstance(preview.context, str):
            return ApplyOutcome("Nothing to do.", None)
        result = _mapping(
            service.invoke(
                ALPHABET_LOOKUP,
                {"confirmation_id": preview.context},
                controls=PictureControls(progress),
            )
        )
        looked = int(result.get("looked_up") or 0)
        return ApplyOutcome(
            str(result.get("message") or ""),
            None,
            count=looked,
            problems=tuple(alphabet_lines(result)),
        )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        def report(done: int, total: int | None, text: str) -> None:
            progress(done, total or 0, text)

        values = _mapping(query)
        artist_class = values.get("artist_class")
        # 0.8.35 (part QB): the model is a large, long-lived build (gui_thread_priority).
        with long_lived_build():
            result = _mapping(
                service.audit_artist_names(
                    classes=[str(artist_class)] if artist_class else None,
                    query=str(values.get("query") or "") or None,
                    limit=AUDIT_PAGE,
                    offset=offset,
                    refresh=bool(values.get("refresh", True)),
                    progress=report,
                    is_cancelled=is_cancelled,
                )
            )
        rows: list[ToolRow] = []
        for item in _entries(result.get("items")):
            classes = set(item.get("classes") or [])
            canonical = str(item.get("canonical") or "")
            spellings = [
                str(spelling.get("value"))
                for spelling in _entries(item.get("spellings"))
                if str(spelling.get("value")) != canonical
            ]
            source = SOURCE_LABELS.get(str(item.get("canonical_source")), "")
            status_ok = item.get("status") == "ok"
            needs_choice = not canonical or "needs_decision" in classes
            unifiable = status_ok and bool(classes & {"auto", "featured", "review"})
            why = source or "Choose a spelling"
            if "review" in classes and not needs_choice:
                why = f"{why} · {CLASS_LABELS['review']}"
            if needs_choice:
                why = CLASS_LABELS["needs_decision"] + (f" · now {source}" if source else "")
            if "keep_separate" in classes and not unifiable:
                why = CLASS_LABELS["keep_separate"]
            rows.append(
                ToolRow(
                    key=str(item.get("identity_id")),
                    cells=(
                        canonical or "— choose a spelling",
                        "; ".join(spellings[:6]) + (" …" if len(spellings) > 6 else ""),
                        f"{int(item.get('files_to_change') or 0):,}",
                    ),
                    why=why,
                    needs_choice=needs_choice or "review" in classes,
                    selectable=unifiable and bool(canonical),
                    tooltip="; ".join(spellings),
                    choices=tuple(canonical_choices(item)),
                    payload=item,
                )
            )
        # 0.9.8: the counts are those of the filtered list (the headline counted the whole
        # library while "files to change" counted only the page shown).
        summary = _mapping(result.get("filtered_summary") or result.get("summary"))
        found = int(summary.get("reportable_identities") or len(rows))
        sources = _mapping(result.get("sources"))
        plex = _mapping(sources.get("plex"))
        files = (
            int(summary.get("files_with_auto_or_featured_change") or 0)
            if "files_with_auto_or_featured_change" in summary
            else sum(int(row.cells[2].replace(",", "") or 0) for row in rows)
        )
        note = f"{_plural(files, 'file')} to change"
        if plex.get("status") == "error":
            note += " · Plex could not be read"
        class_counts = _mapping(summary.get("class_identity_counts"))
        class_files = _mapping(summary.get("class_file_counts"))
        lines = [
            f"Audit: {_plural(found, 'artist')} to look at"
            + "".join(
                f" · {CLASS_LABELS.get(str(name), str(name))}: {int(count or 0):,} "
                f"({_plural(int(class_files.get(name) or 0), 'file')})"
                for name, count in class_counts.items()
            )
            + f" · this page {offset + 1:,}-{offset + len(rows):,} of "
            f"{int(result.get('total') or len(rows)):,}"
        ]
        if plex.get("status") == "error":
            lines.append(f"  Plex could not be read: {plex.get('message')}")
        alphabet = _mapping(result.get("alphabet"))
        if alphabet:
            # 0.9.8: artist names in your own alphabet.
            lines.append(
                f"  Your alphabet: {int(alphabet.get('names_in_your_alphabet') or 0):,} names "
                f"from MusicBrainz · {int(alphabet.get('needs_lookup') or 0):,} artists to look "
                f"up (More > Look up names in your alphabet) · "
                f"{int(alphabet.get('artists_without_a_name') or 0):,} without a name in your "
                "languages"
            )
            lines.extend(alphabet_lines(alphabet))
        next_offset = result.get("next_offset")
        return AuditOutcome(
            display_summary=partial(_artist_summary, found, files, plex.get("status") == "error"),
            rows=tuple(rows),
            headline=(
                f"{_plural(found, 'artist')} spelled more than one way"
                if found
                else "Every artist has one spelling"
            ),
            read_note=note,
            found=found,
            more_available=next_offset is not None,
            next_offset=next_offset if isinstance(next_offset, int) else None,
            lines=tuple(lines),
        )

    def _request(
        self, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        values = _mapping(query)
        review = bool(values.get("include_review")) or any(
            "review" in set(_mapping(row.payload).get("classes") or []) for row in rows
        )
        plex = bool(values.get("plex", True))
        return {
            "identity_ids": [row.key for row in rows][:MAX_IDENTITIES],
            "classes": ["auto", "featured"] + (["review"] if review else []),
            "synchronize_plex": plex,
            "merge_plex_artists": plex,
            "merge_album_splits": plex,
        }

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        request = self._request(rows, query)
        with long_lived_build():  # the model again when it is older than ten minutes
            preview = _mapping(service.preview_artist_name_unify(**request))
        files = _entries(preview.get("files"))
        refused = _entries(preview.get("refused"))
        lines = tuple(
            f"  not unified: {item.get('path') or item.get('identity_id')} · {item.get('message')}"
            for item in refused[:50]
        )
        if not files or not preview.get("confirmation_id"):
            return PreviewOutcome(
                None,
                0,
                words.TOOL_ADAPTER_NOTHING_UNIFY(
                    excluded=len(refused), skipped=int(preview.get("skipped_count") or 0)
                ),
                lines=lines,
            )
        renames = int(preview.get("rename_count") or 0)
        merges = preview.get("plex_artist_merges_planned") or []
        problems = refused_lines(refused)
        if len(rows) > MAX_IDENTITIES:
            problems += (
                words.TOOL_ADAPTER_ARTIST_LIMIT(
                    limit=MAX_IDENTITIES, first=MAX_IDENTITIES, selected=len(rows)
                ),
            )
        remaining = int(preview.get("remaining_files") or 0)
        if remaining:
            problems += (words.TOOL_ADAPTER_ARTIST_REMAINING(n=remaining),)
        # 0.9.8: the local playlists whose lines the moves leave behind.
        if preview.get("playlist_warning"):
            problems += (str(preview["playlist_warning"]),)
        synchronized = bool(request.get("synchronize_plex"))
        summary = words.TOOL_ADAPTER_ARTIST_SUMMARY(files_text=_files(len(files)))
        if renames:
            summary += words.TOOL_ADAPTER_ARTIST_RENAMES(files_text=_files(renames))
        summary += ". " + words.TOOL_ADAPTER_BACKUP_UNDO()
        if preview.get("merge_plex_artists") and merges:
            summary += " " + words.TOOL_ADAPTER_ARTIST_MERGE(
                artists_text=words.TOOL_ADAPTER_NUMBER_ARTISTS(n=len(merges))
            )
        elif not synchronized:
            summary += " " + words.TOOL_ADAPTER_NO_SYNC()
        steps = (
            words.TOOL_ADAPTER_CHECK_FILE(),
            words.TOOL_ADAPTER_BACKUP(),
            words.TOOL_ADAPTER_TAG_ARTIST(),
            words.TOOL_ADAPTER_RENAME_ARTIST(),
            words.TOOL_ADAPTER_LOG_ARTIST(),
        ) + ((words.TOOL_ADAPTER_SYNC_ARTIST(),) if synchronized else ())
        title = words.TOOL_ADAPTER_UNIFY_FILES(n=len(files))
        spec = WriteConfirmationSpec(
            title=title,
            summary=summary,
            rows=change_rows(files, label=lambda field: str(field).replace("_", " ")),
            steps=steps,
            problems=(*warning_lines(preview), *problems),
            unchanged=(
                words.TOOL_ADAPTER_TITLES(),
                words.TOOL_ADAPTER_ALBUMS(),
                words.TOOL_ADAPTER_OTHER_TAG(),
                words.TOOL_ADAPTER_AUDIO(),
            ),
            confirm_label=title,
        )
        return PreviewOutcome(
            spec,
            len(files),
            words.TOOL_ADAPTER_PREVIEW_READY(files_text=_files(len(files))),
            context={"request": request, "confirmation_id": str(preview["confirmation_id"])},
            lines=(
                f"Unify preview: {_plural(len(files), 'file')}, {_plural(renames, 'rename')}",
                *lines,
            ),
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = _mapping(preview.context)
        result = _mapping(
            service.execute_artist_name_unify(
                confirmation_id=str(context["confirmation_id"]),
                progress=progress,
                **dict(_mapping(context.get("request"))),
            )
        )
        count = int(result.get("file_count") or 0)
        failed = _entries(result.get("failed_files"))
        problems = tuple(
            f"{PureWindowsPath(str(item.get('path'))).name} failed and was left unchanged."
            for item in failed[:10]
        )
        if result.get("recovery_required"):
            problems += ("A file needs transaction recovery: Activity shows it at the top.",)
        return ApplyOutcome(
            f"Unified {_plural(count, 'file')}, renamed {int(result.get('rename_count') or 0):,}.",
            str(result.get("operation_id")) if count else None,
            count,
            problems,
            lines=unification_lines(result),
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        result = _mapping(service.undo_artist_name_unify(operation_id))
        return ActionOutcome(
            f"Undo restored {_plural(int(result.get('restored_count') or 0), 'file')}.",
            tuple(
                f"  restored: {item.get('from')} → {item.get('to')}"
                for item in _entries(result.get("restored"))
            ),
        )

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> ActionOutcome | PreviewOutcome:
        del query
        if key == "alphabet_lookup":
            return alphabet_lookup_preview(service)
        if key == "remove_choice" and rows:
            row = rows[0]
            service.remove_artist_name_override(row.key)
            name = row.cells[0] if row.cells else row.key
            return ActionOutcome(
                f"Removed your choice for {name}. Nothing was written; the audit runs again.",
                (f"Removed your choice for {name} ({row.key})",),
                reaudit=True,
            )
        if key == "choices":
            items = _entries(_mapping(service.artist_name_overrides()).get("items"))
            return ActionOutcome(
                f"{_plural(len(items), 'spelling')} you chose · listed in Results.",
                (
                    f"Your spellings ({len(items):,}):",
                    *(
                        f"  {item.get('canonical')!r} ({item.get('identity_id')})"
                        + (f" · {item.get('note')}" if item.get("note") else "")
                        for item in items
                    ),
                ),
            )
        if key == "journal":
            items = _entries(_mapping(service.artist_name_journal(limit=50)).get("items"))
            return ActionOutcome(
                f"{_plural(len(items), 'journaled operation')} · listed in Results.",
                (
                    f"Artist-name journal ({len(items):,} newest):",
                    *(
                        f"  {item.get('updated_at')} · {item.get('operation_kind')} · "
                        f"{item.get('state')} · {item.get('subject')} · {item.get('message')}"
                        + (" · interrupted" if item.get("interrupted") else "")
                        for item in items
                    ),
                ),
            )
        return ActionOutcome("Nothing to do.")

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return _repair_undo_spec(
            words.TOOL_ADAPTER_UNDO_NOUN_UNIFY(),
            outcome,
            words.TOOL_ADAPTER_UNDO_PLEX(),
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        service.set_artist_name_override(value, identity_id=row.key)
        return (
            f"Saved: “{value}” is the spelling to use. Nothing was written; audit again shows it."
        )


# The repair tools (release IDs, credits, comment frames) -------------------------------------


class _RepairTool:
    """Audit written files, preview the repair of the chosen ones, apply it, undo it."""

    key = ""
    name = ""
    description = ""
    help_topic = ""
    columns: tuple[str, ...] = ()
    why_column = "Why"
    noun = "file"
    # 0.9.8: Preview plans at most this many files (the page says so).
    preview_limit = MAX_FILES
    statuses: tuple[str, ...] = ()
    repair_noun = words.TOOL_ADAPTER_UNDO_NOUN_REPAIRS
    verb = "Repair"
    cancellable = False
    # 0.8.20: the audit pauses and stops between two chunks of files with what it
    # read so far, and a Resume goes on at the next file (``offset``).
    resumable = False
    # 0.8.21: each row is one file (its key is the path): the results' right-click menu plays
    # and shows it (ui/track_menu_controller.py).
    rows_are_files = True
    # 0.8.36 (6A stage 1): a tool whose window retired reads the page's filters and options
    # (``takes_query``), pages through its results (``pages``) and shows a file in full
    # (``has_details``); see ui/tool_run.py.
    takes_query = False
    pages = False
    has_details = False
    filters: tuple[ToolFilter, ...] = ()
    options: tuple[ToolOption, ...] = ()

    def _audit_call(
        self,
        service: Any,
        progress: Any,
        is_cancelled: Callable[[], bool],
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        raise NotImplementedError

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        raise NotImplementedError

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        raise NotImplementedError

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        raise NotImplementedError

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        raise NotImplementedError

    def _label(self, field: object) -> str:
        return str(field)

    def _details(self, item: Mapping[str, Any]) -> str:
        return ""

    def details_text(self, row: ToolRow) -> str:
        return self._details(_mapping(row.payload))

    def adjust_rows(
        self, rows: Sequence[ToolRow], query: Mapping[str, Any] | None
    ) -> tuple[ToolRow, ...]:
        """The rows as the options now list them (an option changed on the page)."""

        del query
        return tuple(rows)

    def _audit_lines(self, result: Mapping[str, Any], rows: Sequence[ToolRow]) -> tuple[str, ...]:
        return ()

    def _refused_problems(self, refused: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
        return refused_lines(refused)

    def _apply_lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        return ()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        def report(done: int, total: int | None, text: str) -> None:
            progress(offset + done, offset + total if total else 0, text)

        # 0.8.35 (part QB): the write journal (175,000 writes on production) is a large,
        # long-lived build (gui_thread_priority).
        with long_lived_build():
            result = _mapping(self._audit_call(service, report, is_cancelled, offset, query))
        rows = self.adjust_rows(
            tuple(self._row(item) for item in _entries(result.get("items"))), query
        )
        repairable = sum(row.selectable for row in rows)
        scanned = int(result.get("offset") or 0) + int(result.get("scanned") or 0)
        total = int(result.get("written_files_total") or scanned)
        next_offset = result.get("next_offset")
        page_end = min(total, int(result.get("offset") or 0) + int(result.get("limit") or 0))
        return AuditOutcome(
            display_summary=partial(_repair_summary, len(rows), repairable, scanned, total),
            rows=rows,
            headline=(
                f"{_plural(len(rows), 'file')} to look at, {repairable:,} repairable"
                if rows
                else "Nothing to repair"
            ),
            read_note=f"{scanned:,} of {_plural(total, 'written file')} read",
            found=repairable,
            more_available=result.get("next_offset") is not None,
            cancelled=bool(result.get("cancelled")),
            next_offset=next_offset if isinstance(next_offset, int) else None,
            read=scanned,
            total=page_end or total,
            lines=self._audit_lines(result, rows),
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        paths = [Path(row.key) for row in rows][:MAX_FILES]
        preview = _mapping(self._preview_call(service, paths, query))
        files = _entries(preview.get("files"))
        refused = _entries(preview.get("refused"))
        lines: tuple[str, ...] = tuple(
            f"  not repaired: {item.get('path')} · "
            + " · ".join(part for part in self._refused_problems([item]) if part)
            for item in refused[:50]
        )
        if len(rows) > MAX_FILES:
            lines = (
                f"A repair names at most {MAX_FILES} files; planning the first {MAX_FILES} of "
                f"{len(rows):,}.",
                *lines,
            )
        if not files or not preview.get("confirmation_id"):
            return PreviewOutcome(
                None,
                0,
                words.TOOL_ADAPTER_NOTHING_REPAIR(
                    excluded=len(refused), skipped=int(preview.get("skipped_count") or 0)
                ),
                lines=lines,
            )
        capacity = _mapping(preview.get("recovery_capacity"))
        if capacity.get("allowed") is False:
            return PreviewOutcome(
                None,
                0,
                words.TOOL_ADAPTER_NO_CAPACITY(detail=str(capacity.get("message"))),
                lines=lines,
            )
        problems = self._refused_problems(refused)
        if len(rows) > MAX_FILES:
            problems += (
                words.TOOL_ADAPTER_FILE_LIMIT(limit=MAX_FILES, first=MAX_FILES, selected=len(rows)),
            )
        if capacity.get("low_disk_warning"):
            problems += (words.TOOL_ADAPTER_LOW_CAPACITY(detail=str(capacity.get("message"))),)
        count = len(files)
        # 0.8.x (unreleased; over_long_paths): files whose path was too long to keep.
        fitted = len(renamed_to_fit_rows(files))
        # 0.8.37: what else the write does (Comment frames: emptied trailer comments restored).
        note = self._preview_note(preview)
        summary = self._summary(count) + (f" {note}" if note else "")
        title = words.TOOL_ADAPTER_REPAIR_FILES(n=count)
        if fitted:
            summary += " " + " ".join(
                (
                    words.TOOL_ADAPTER_BACKUP_UNDO(),
                    words.TOOL_ADAPTER_FITTED(files_text=_files(fitted)),
                    words.TOOL_ADAPTER_OVER_LENGTH(),
                )
            )
        else:
            summary += " " + words.TOOL_ADAPTER_SAME_PATH()
        spec = WriteConfirmationSpec(
            title=title,
            summary=summary,
            rows=change_rows(files, label=self._label, keeps_paths=True),
            steps=(
                words.TOOL_ADAPTER_CHECK_FILE(),
                words.TOOL_ADAPTER_BACKUP(),
                words.TOOL_ADAPTER_TAG_REPAIR(),
                words.TOOL_ADAPTER_LOG_REPAIR(),
            ),
            problems=problems,
            unchanged=(
                (
                    words.TOOL_ADAPTER_OTHER_TAG(),
                    words.TOOL_ADAPTER_NAMES_FOLDERS(),
                    words.TOOL_ADAPTER_AUDIO(),
                )
                if not fitted
                else (
                    words.TOOL_ADAPTER_OTHER_TAG(),
                    words.TOOL_ADAPTER_OTHER_NAMES_FOLDERS(),
                    words.TOOL_ADAPTER_AUDIO(),
                )
            ),
            confirm_label=title,
        )
        return PreviewOutcome(
            spec,
            count,
            words.TOOL_ADAPTER_PREVIEW_READY(files_text=_files(count)),
            context={
                "confirmation_id": str(preview["confirmation_id"]),
                "paths": [str(path) for path in paths],
                "query": dict(_mapping(query)),
            },
            lines=(
                f"Repair preview: {_plural(count, 'file')}"
                + (f", {_plural(len(refused), 'file')} left out" if refused else ""),
                *lines,
            ),
        )

    def _summary(self, count: int) -> str:
        return words.TOOL_ADAPTER_REPAIR_SUMMARY(files_text=_files(count))

    def _preview_note(self, preview: Mapping[str, Any]) -> str:
        """A sentence the confirmation's summary adds (0.8.37); none by default."""

        del preview
        return ""

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = _mapping(preview.context)
        result = _mapping(
            self._execute_call(
                service,
                str(context["confirmation_id"]),
                [Path(str(path)) for path in context.get("paths") or []],
                progress,
                _mapping(context.get("query")),
            )
        )
        undo = _mapping(result.get("undo"))
        count = int(result.get("file_count") or 0)
        failed = int(result.get("failed_count") or 0)
        problems = (
            (
                f"{_plural(failed, 'file')} failed and "
                f"{'was' if failed == 1 else 'were'} left unchanged.",
            )
            if failed
            else ()
        )
        return ApplyOutcome(
            f"{self._done_verb()} {_plural(count, 'file')}.",
            str(undo.get("operation_id"))
            if undo.get("available") and undo.get("operation_id")
            else None,
            count,
            problems,
            lines=self._apply_lines(result),
        )

    def _done_verb(self) -> str:
        return "Repaired"

    def undo(self, service: Any, operation_id: str) -> str | ActionOutcome:
        result = _mapping(self._undo_call(service, operation_id))
        message = f"Undo restored {_plural(int(result.get('restored_count') or 0), 'file')}."
        restored = [
            str(entry.get("path") or f"{entry.get('from')} → {entry.get('to')}")
            if isinstance(entry, Mapping)
            else str(entry)
            for entry in result.get("restored") or []
            if entry
        ]
        if not restored:
            return message
        return ActionOutcome(message, tuple(f"  restored: {path}" for path in restored))

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return _repair_undo_spec(self.repair_noun(), outcome)

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return "This tool has no choices to make."


class ReleaseIdsTool(_RepairTool):
    key = "release_ids"
    name = "Release IDs"
    description = (
        "A file written for one album can keep MusicBrainz identifiers of an album it was on "
        "before, so Plex may group it with the wrong album. This tool writes the chosen "
        "release's identifiers and removes the former ones; nothing else changes."
    )
    help_topic = "tool-release-ids"
    columns = ("File", "Album", "Identifiers to change")
    why_column = "Why this change"
    repair_noun = words.TOOL_ADAPTER_UNDO_NOUN_IDS

    cancellable = True
    # 0.8.36 (6A stage 1): every option of the retired Release IDs window.
    has_full_tool = False
    takes_query = True
    pages = True
    has_details = True
    filters = (
        ToolFilter(
            "folder",
            "Folder to audit; empty for every written file",
            placeholder="Folder to audit (empty: every file BeatNeat wrote)",
            tooltip="Audits only the written files below this folder. Applies when you audit "
            "(Enter audits).",
        ),
        ToolFilter(
            "statuses",
            "Show files by status",
            kind="choice",
            choices=RELEASE_STATUS_FILTERS,
            tooltip="Which written files the audit lists. Applies when you audit.",
        ),
    )
    options = (
        ToolOption(
            "include_unverified",
            "Include unverified files",
            "Also remove the identifiers of files whose former release nothing names (the "
            "Unverified rows become selectable).",
        ),
    )

    def _audit_call(
        self,
        service: Any,
        progress: Any,
        is_cancelled: Callable[[], bool],
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        values = _mapping(query)
        folder = str(values.get("folder") or "").strip()
        statuses = values.get("statuses") or RELEASE_REPAIR_STATUSES
        return service.audit_release_ids(
            is_cancelled=is_cancelled,
            folder=Path(folder) if folder else None,
            statuses=list(statuses),
            limit=AUDIT_PAGE,
            offset=offset,
            progress=progress,
        )

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        status = str(item.get("status"))
        path = str(item.get("path") or "")
        why = RELEASE_STATUS_LABELS.get(status, status)
        if item.get("release_group_conflict"):
            why += " · another album uses this release"
        return ToolRow(
            key=path,
            cells=(
                PureWindowsPath(path).name,
                str(item.get("album") or ""),
                release_changes_text(item),
            ),
            why=why,
            needs_choice=status == "unverified",
            selectable=status in {"set_release", "remove_stale"},
            tooltip=path,
            payload=item,
        )

    def adjust_rows(
        self, rows: Sequence[ToolRow], query: Mapping[str, Any] | None
    ) -> tuple[ToolRow, ...]:
        unverified = bool(_mapping(query).get("include_unverified"))
        return tuple(
            replace(row, selectable=unverified)
            if _mapping(row.payload).get("status") == "unverified"
            else row
            for row in rows
        )

    def _details(self, item: Mapping[str, Any]) -> str:
        return release_file_details_text(item) if item else ""

    def _audit_lines(self, result: Mapping[str, Any], rows: Sequence[ToolRow]) -> tuple[str, ...]:
        by_status = _mapping(_mapping(result.get("summary")).get("by_status"))
        scanned_to = int(result.get("offset") or 0) + int(result.get("scanned") or 0)
        conflicts = int(result.get("conflict_group_count") or 0)
        return (
            f"Audit: {scanned_to:,} of "
            f"{_plural(int(result.get('written_files_total') or 0), 'written file')} read · this "
            f"page: {int(by_status.get('set_release') or 0):,} to write the chosen release, "
            f"{int(by_status.get('remove_stale') or 0):,} to remove a former release, "
            f"{int(by_status.get('unverified') or 0):,} unverified, "
            f"{int(by_status.get('ok') or 0):,} consistent · "
            f"{_plural(conflicts, 'release')} on files of different albums",
        )

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        return service.preview_release_id_repair(
            paths=paths, include_unverified=bool(_mapping(query).get("include_unverified"))
        )

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        return service.execute_release_id_repair(
            confirmation_id=confirmation_id,
            paths=paths,
            include_unverified=bool(_mapping(query).get("include_unverified")),
            progress=progress,
        )

    def _apply_lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        lines = [
            f"Repaired {_plural(int(result.get('file_count') or 0), 'file')} · "
            f"{int(result.get('failed_count') or 0):,} failed (left unchanged)"
            f"{status_note(result.get('status'))}"
        ]
        for item in _entries(result.get("files")):
            count = len(item.get("changes") or [])
            lines.append(f"  {item.get('path')}: {_plural(count, 'change')}")
        for item in _entries(result.get("failed_files")):
            lines.append(f"  failed: {item.get('path')} · {item.get('message')}")
        plex = result.get("plex_album_groups")
        if isinstance(plex, Mapping):
            groups = len(plex.get("groups") or [])
            mergeable = len(plex.get("mergeable_group_ids") or [])
            lines.append(
                f"Plex: {_plural(groups, 'duplicate-album group')} of the repaired files, "
                f"{mergeable:,} can now be merged (Tools > Plex > Duplicate albums)."
            )
        return tuple(lines)

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        return service.undo_release_id_repair(operation_id)

    def _summary(self, count: int) -> str:
        return words.TOOL_ADAPTER_IDS_SUMMARY(files_text=_files(count))


def _credit_in_folder(row: ToolRow, folder: str) -> bool:
    return in_folder(row.key, folder)


class CreditsTool(_RepairTool):
    key = "credits"
    name = "Credits"
    description = (
        "Writes of older versions could drop or join credits (the involved people, several "
        "producers, composers or labels). Where evidence of the original credits remains, this "
        "tool writes them back exactly; nothing else changes."
    )
    help_topic = "tool-credits"
    columns: tuple[str, ...] = ("File", "Credits to write back", "Evidence", "Not repaired")
    why_column = "Why"
    repair_noun = words.TOOL_ADAPTER_UNDO_NOUN_CREDITS
    statuses = ("lost",)
    # 0.8.20 (user feedback); 0.8.61: Pause, Continue and Cancel.
    cancellable = True
    resumable = True
    # 0.8.36 (6A stage 1): every option of the retired Credits window.
    has_full_tool = False
    takes_query = True
    pages = True
    has_details = True
    filters = (
        ToolFilter(
            "statuses",
            "Audit files by status",
            kind="choice",
            choices=CREDIT_STATUS_FILTERS,
            tooltip="Which audited files to list. Applies when you audit.",
        ),
        ToolFilter(
            "folder",
            "Show only listed files below this folder",
            placeholder="Show only files below this folder (empty: all)",
            tooltip="Narrows the listed files to one folder at once; the audit itself reads "
            "every written file, a page at a time.",
            live=True,
            match=_credit_in_folder,
        ),
    )

    def _audit_call(
        self,
        service: Any,
        progress: Any,
        is_cancelled: Callable[[], bool],
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        values = _mapping(query)
        statuses = values.get("statuses", ("lost",))
        return service.audit_credits(
            statuses=None if statuses is None else list(statuses),
            limit=AUDIT_PAGE,
            offset=offset,
            progress=progress,
            is_cancelled=is_cancelled,
        )

    def _label(self, field: object) -> str:
        return credit_field_label(field)

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        status = str(item.get("status"))
        path = str(item.get("path") or "")
        evidence = _mapping(item.get("evidence"))
        kind = str(evidence.get("kind") or "")
        evidence_text = evidence_label(kind) if kind else words.COVERS_CREDIT_NONE()
        repairable = bool(item.get("repairable"))
        why = status_label(status)
        if not repairable and status == "lost":
            why += words.COVERS_CREDIT_INSUFFICIENT()
        return ToolRow(
            key=path,
            cells=(
                PureWindowsPath(path).name,
                credit_changes_text(item),
                evidence_text,
                credit_not_repaired_text(item),
            ),
            why=why,
            selectable=repairable,
            tooltip=path,
            payload=item,
        )

    def _details(self, item: Mapping[str, Any]) -> str:
        return credit_details_text(item) if item else ""

    def _audit_lines(self, result: Mapping[str, Any], rows: Sequence[ToolRow]) -> tuple[str, ...]:
        summary = _mapping(result.get("summary"))
        by_status = _mapping(summary.get("by_status"))
        scanned_to = int(result.get("offset") or 0) + int(result.get("scanned") or 0)
        lines = [
            f"Audit: {scanned_to:,} of "
            f"{_plural(int(result.get('written_files_total') or 0), 'written file')} read · this "
            f"page: {int(by_status.get('lost') or 0):,} with credits lost "
            f"({int(summary.get('repairable') or 0):,} repairable), "
            f"{int(by_status.get('ok') or 0):,} consistent, "
            f"{int(by_status.get('unverifiable') or 0):,} unverifiable, "
            f"{int(by_status.get('changed_since_write') or 0):,} changed since the write, "
            f"{int(by_status.get('unreadable') or 0):,} unreadable"
        ]
        not_repaired = _mapping(summary.get("not_repaired"))
        if not_repaired:
            lines.append(
                "  not repaired on this page: "
                + ", ".join(
                    f"{credit_code_text(code)} {count}" for code, count in not_repaired.items()
                )
            )
        return tuple(lines)

    def _refused_problems(self, refused: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
        lines = [
            words.COVERS_CREDIT_LEFT_OUT(
                name=PureWindowsPath(str(item.get("path") or "")).name
                or words.COVERS_CREDIT_ONE_FILE(),
                why=credit_refusal_text(item, display=True),
            )
            + (f" · {item.get('message')}" if item.get("message") else "")
            for item in refused[:20]
        ]
        if len(refused) > 20:
            lines.append(words.COVERS_CREDIT_MORE(n=len(refused) - 20))
        return tuple(lines)

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        return service.preview_credits_repair(paths=paths)

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        return service.execute_credits_repair(
            confirmation_id=confirmation_id, paths=paths, progress=progress
        )

    def _apply_lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        isolated = _entries(result.get("isolated_failures"))
        not_written = _entries(result.get("not_written"))
        undo = _mapping(result.get("undo"))
        lines = [
            f"{self._done_verb()} {_plural(int(result.get('file_count') or 0), 'file')} · "
            f"{int(result.get('failed_count') or 0):,} failed (left unchanged) · "
            f"{_plural(len(isolated), 'isolated failure')} · {len(not_written):,} not written"
            f"{status_note(result.get('status'))}"
        ]
        if result.get("message"):
            lines.append(f"  {result.get('message')}")
        for item in _entries(result.get("files")):
            changes = len(item.get("changes") or [])
            lines.append(f"  {item.get('path')}: {_plural(changes, 'change')}")
        for item in _entries(result.get("failed_files")):
            lines.append(
                f"  failed: {item.get('path')} · {credit_refusal_text(item)} · "
                f"{item.get('message')}"
            )
        for item in isolated:
            lines.append(
                f"  isolated failure (round {item.get('round')}): {item.get('path')} · "
                f"{credit_refusal_text(item)} · "
                f"{_plural(int(item.get('files_restored') or 0), 'file')} restored"
            )
        for item in not_written:
            lines.append(
                f"  not written: {item.get('path')} · {credit_refusal_text(item)} · "
                f"{item.get('message')}"
            )
        for item in _entries(result.get("refused")):
            lines.append(
                f"  refused: {item.get('path')} · {credit_refusal_text(item)} · "
                f"{item.get('message')}"
            )
        available = bool(undo.get("available") and undo.get("operation_id"))
        if not available and result.get("file_count"):
            lines.append(f"  Undo is not available. {undo.get('note') or ''}".rstrip())
        return tuple(lines)

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        return service.undo_credits_repair(operation_id)

    def _done_verb(self) -> str:
        return "Wrote the credits of"

    def _summary(self, count: int) -> str:
        return words.TOOL_ADAPTER_CREDITS_SUMMARY(files_text=_files(count))


class CommentFramesTool(CreditsTool):
    """ID3v1 comments earlier writes copied into the ID3v2 tag (0.7.57). 0.8.37 (part RD2, 6A
    stage 2): every option of the retired Comment Frames window: the status filter, the folder
    that narrows the listed files, Load more, the frame, trailer and why-kept columns, the file in
    full, and every written, failed, isolated, refused or not written file. Its results read
    like Credits' (the window was the Credits window with its own texts)."""

    key = "comment_frames"
    name = "Comment frames"
    description = (
        "Writes of older versions saved the ID3v1 trailer's comment as an extra ID3v2 frame. "
        "Where evidence proves a write added it, this tool removes that frame; the comment "
        "stays in the trailer and nothing else changes."
    )
    help_topic = "tool-comment-frames"
    columns = ("File", "Frame value", "ID3v1 comment", "Evidence", "Kept because")
    why_column = "Why"
    repair_noun = words.TOOL_ADAPTER_UNDO_NOUN_COMMENT
    verb = "Repair"
    statuses = ("copied",)
    # 0.8.20; 0.8.61: Pause, Continue and Cancel, as Credits.
    cancellable = True
    resumable = True
    has_full_tool = False
    takes_query = True
    pages = True
    has_details = True
    filters = (
        ToolFilter(
            "statuses",
            "Audit files by status",
            kind="choice",
            choices=FRAME_STATUS_FILTERS,
            tooltip="Which audited files to list. Applies when you audit.",
        ),
        ToolFilter(
            "folder",
            "Show only listed files below this folder",
            placeholder="Show only files below this folder (empty: all)",
            tooltip="Narrows the listed files to one folder at once; the audit itself reads "
            "every written file, a page at a time.",
            live=True,
            match=_credit_in_folder,
        ),
    )

    def _audit_call(
        self,
        service: Any,
        progress: Any,
        is_cancelled: Callable[[], bool],
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        values = _mapping(query)
        statuses = values.get("statuses", ("copied",))
        return service.audit_comment_frames(
            statuses=None if statuses is None else list(statuses),
            limit=AUDIT_PAGE,
            offset=offset,
            progress=progress,
            is_cancelled=is_cancelled,
        )

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        status = str(item.get("status"))
        path = str(item.get("path") or "")
        frame = _mapping(item.get("frame"))
        trailer = _mapping(item.get("trailer"))
        evidence = _mapping(item.get("evidence"))
        kind = str(evidence.get("kind") or "")
        repairable = bool(item.get("repairable"))
        why = status_label(status, frame=True)
        if status == "copied" and not repairable:
            why += words.COVERS_CREDIT_SKIPPED_FRAME()
        return ToolRow(
            key=path,
            cells=(
                PureWindowsPath(path).name,
                _quoted(frame.get("value")),
                _quoted(trailer.get("comment"))
                if trailer.get("present")
                else words.COVERS_CREDIT_NO_TRAILER(),
                evidence_label(kind) if kind else words.COVERS_CREDIT_NONE(),
                reasons_text(item),
            ),
            why=why,
            selectable=repairable,
            tooltip=path,
            payload=item,
        )

    def _label(self, field: object) -> str:
        text = str(field)
        return (
            words.COVERS_COMMENT_COPIED()
            if "COMM" in text
            else words.COVERS_CREDIT_COMMENT()
            if "ID3v1" in text
            else text
        )

    def _details(self, item: Mapping[str, Any]) -> str:
        return frame_details_text(item) if item else ""

    def _audit_lines(self, result: Mapping[str, Any], rows: Sequence[ToolRow]) -> tuple[str, ...]:
        summary = _mapping(result.get("summary"))
        by_status = _mapping(summary.get("by_status"))
        scanned_to = int(result.get("offset") or 0) + int(result.get("scanned") or 0)
        return (
            f"Audit: {scanned_to:,} of "
            f"{_plural(int(result.get('written_files_total') or 0), 'written file')} read · this "
            f"page: {int(summary.get('files_with_frame') or 0):,} with the frame · "
            f"{int(by_status.get('copied') or 0):,} copied by a write "
            f"({int(summary.get('repairable') or 0):,} repairable), "
            f"{int(by_status.get('already_present') or 0):,} already in the file, "
            f"{int(by_status.get('unproven') or 0):,} unproven, "
            f"{int(by_status.get('changed_since_write') or 0):,} changed since the write, "
            f"{int(by_status.get('unreadable') or 0):,} unreadable",
        )

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        return service.preview_comment_frames_repair(paths=paths)

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        return service.execute_comment_frames_repair(
            confirmation_id=confirmation_id, paths=paths, progress=progress
        )

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        return service.undo_comment_frames_repair(operation_id)

    def _done_verb(self) -> str:
        return "Removed the copied frame of"

    def _summary(self, count: int) -> str:
        return words.TOOL_ADAPTER_COMMENT_SUMMARY(files_text=_files(count))

    def _preview_note(self, preview: Mapping[str, Any]) -> str:
        restored = int(preview.get("trailer_comments_restored") or 0)
        if not restored:
            return ""
        return words.TOOL_ADAPTER_TRAILER_RESTORE(n=restored)


def _quoted(value: object) -> str:
    """A frame or trailer value as the window showed it: quoted, or "(none)"."""

    return words.COVERS_CREDIT_EMPTY() if value is None else f'"{value}"'


class ContentMismatchTool(_RepairTool):
    """Files whose content is another format than their extension (0.8.x, unreleased; part C):
    the audit lists them, the rename gives each its content's extension in the same folder.

    0.8.62 (``matroska_rename_to_mka``): while the setting is on, the audit also lists each
    audio-only ``.webm`` and ``.mkv`` file with its ``.mka`` name (kind ``mka_name``), which
    Plex, Jellyfin, Emby and Navidrome add; the same preview, rename and Undo serve both."""

    key = "content_mismatch"
    name = "Files named as another format"
    description = (
        "Some files hold AAC (MP4) or other audio under an .mp3 name, so no writer can tag them. "
        "This tool renames each to its content's extension in the same folder (.m4a for AAC), "
        "never over another file; its Plex playlists, stars and plays follow it, and Undo puts "
        "the old name back. MPEG Layer II audio is converted by its own tool instead. With "
        "Matroska: rename audio-only WebM and MKV to .mka on, it also proposes the .mka name "
        "media servers add for each audio-only .webm and .mkv file."
    )
    help_topic = "audio-integrity"
    columns = ("File", "Content", "New name")
    why_column = "Why"
    verb = "Rename"
    cancellable = True
    # 0.8.62 (0.8.61's shared controls): Pause holds the audit between two chunks of files and
    # keeps its position; Continue reads on after the last file read, and its whole list so far
    # replaces the listed one (each name is settled against every listed file); Cancel discards
    # the position. The progress counts files.
    resumable = True
    continue_replaces = True
    progress_unit = "files"
    # No older window: the five steps are the whole tool.
    has_full_tool = False

    def __init__(self) -> None:
        # The position the audit saved when it paused (its checkpoint), for Continue.
        self._position: dict[str, Any] | None = None

    def _audit_call(
        self,
        service: Any,
        progress: Any,
        is_cancelled: Callable[[], bool],
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        del query  # one listing of every file read
        # A fresh audit (offset 0) starts from the first file; a Continue goes on from the
        # position the paused audit saved.
        position = self._position if offset else None
        self._position = None

        def keep(document: dict[str, Any]) -> None:
            self._position = dict(document)

        return service.content_mismatch_audit(
            limit=MAX_FILES,
            offset=0,
            progress=progress,
            is_cancelled=is_cancelled,
            checkpoint=position,
            save_checkpoint=keep,
        )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        def report(done: int, total: int | None, text: str) -> None:
            progress(done, total or 0, text)

        # 0.8.35 (part QB): the listing of every library file is a large build
        # (gui_thread_priority).
        with long_lived_build():
            result = _mapping(self._audit_call(service, report, is_cancelled, offset))
        rows = tuple(self._row(item) for item in _entries(result.get("items")))
        counts = _mapping(result.get("counts"))
        renamable = sum(row.selectable for row in rows)
        checked = int(counts.get("checked") or 0)
        files = int(counts.get("files") or checked)
        # 0.8.62: the .webm and .mkv files the .mka proposal left out (matroska_rename_to_mka).
        left_out = _mapping(counts.get("mka_left_out"))
        kept = int(left_out.get("not_audio_only") or 0)
        unread = int(left_out.get("tracks_unreadable") or 0)
        mka_note = "".join(
            (
                f" · {_plural(kept, '.webm or .mkv file')} with video or subtitles kept"
                if kept
                else "",
                f" · {_plural(unread, '.webm or .mkv file')} whose tracks cannot be read kept"
                if unread
                else "",
            )
        )
        paused = bool(result.get("cancelled"))
        if not paused:
            self._position = None
        return AuditOutcome(
            display_summary=partial(
                _rename_summary, len(rows), renamable, checked, files, kept, unread
            ),
            rows=rows,
            headline=(
                f"{_plural(len(rows), 'file')} named as another format, {renamable:,} to rename"
                if rows
                else "No file is named as another format"
            ),
            read_note=f"{checked:,} of {_plural(files, 'file')} read{mka_note}",
            found=renamable,
            more_available=bool(result.get("truncated")),
            cancelled=paused,
            # 0.8.62: where Continue goes on (the audit's saved position holds the place).
            next_offset=checked if paused and self._position is not None else None,
            read=checked,
            total=files,
        )

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        path = str(item.get("path") or "")
        suggested = str(item.get("suggested_path") or "")
        step = str(_mapping(item.get("next_step")).get("operation") or "")
        taken = bool(item.get("suggested_path_exists") or item.get("suggested_path_in_inventory"))
        claimed = bool(item.get("suggested_path_claimed"))
        renamable = step == "library.content_mismatch.rename.preview" and not taken
        # 0.8.62: an audio-only .webm or .mkv file proposed its .mka name.
        mka = item.get("kind") == "mka_name"
        why = MKA_REASON if mka else "Only the extension changes"
        name = PureWindowsPath(suggested).name
        if step == "library.mp2_in_mp3.preview":
            why = "MPEG Layer II audio: converted to a real MP3 by its own tool"
        elif item.get("matroska_tracks") == "not_audio_only":
            # 0.8.62 (T0994): a Matroska or WebM video under another name stays as it is.
            why = "A video, subtitle or other track that is not audio: never renamed"
        elif item.get("matroska_tracks") is not None:
            why = "Its tracks cannot be read: not renamed"
        elif taken:
            why = f"The name {name} is taken; nothing is renamed over it"
        elif claimed:
            why = f"Another file beside it would take the name {name} too; neither is renamed"
        elif not renamable:
            why = "No Library format reads this content under its own extension"
        return ToolRow(
            key=path,
            cells=(
                PureWindowsPath(path).name,
                str(item.get("content_label") or item.get("content") or ""),
                PureWindowsPath(suggested).name if suggested else "",
            ),
            why=why,
            selectable=renamable,
            tooltip=path,
        )

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        return service.preview_content_mismatch_rename(paths)

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        paths = [Path(row.key) for row in rows][:MAX_FILES]
        preview = _mapping(self._preview_call(service, paths))
        items = _entries(preview.get("items"))
        ready = [item for item in items if item.get("status") == "ready"]
        left = [item for item in items if item.get("status") != "ready"]
        if ready and preview.get("playlist_refusal"):
            # 0.8.62: a local playlist that may name a file cannot be checked.
            problems = _entries(preview.get("playlist_problems"))
            named = next((str(item["path"]) for item in problems if item.get("path")), "")
            return PreviewOutcome(
                None,
                0,
                str(preview["playlist_refusal"]) + (f" ({named})" if named else ""),
            )
        if not ready or not preview.get("confirmation_id"):
            return PreviewOutcome(
                None,
                0,
                words.TOOL_ADAPTER_NOTHING_RENAME(excluded=len(left))
                + (f": {left[0].get('message') or left[0].get('reason')}" if left else "."),
            )
        capacity = _mapping(preview.get("recovery_capacity"))
        if capacity.get("allowed") is False:
            return PreviewOutcome(
                None, 0, words.TOOL_ADAPTER_NO_CAPACITY(detail=str(capacity.get("message")))
            )
        count = len(ready)
        rows_out = tuple(
            ChangeRow(
                PureWindowsPath(str(item["path"])).name,
                words.TOOL_ADAPTER_FILE_NAME(),
                PureWindowsPath(str(item["path"])).name,
                PureWindowsPath(str(item["target_path"])).name,
                f"{item['path']} \u2192 {item['target_path']}",
            )
            for item in ready
        )
        # 0.8.62: the local playlist lines that follow the files (0.8.60's playlist files).
        playlist_rows = playlist_removal_rows(preview)
        mka = sum(item.get("kind") == "mka_name" for item in ready)
        title = words.TOOL_ADAPTER_RENAME_FILES(n=count)
        rename = (
            words.TOOL_ADAPTER_RENAME_SUMMARY
            if not mka
            else words.TOOL_ADAPTER_RENAME_MKA
            if mka == count
            else words.TOOL_ADAPTER_RENAME_MIXED
        )
        summary = " ".join(
            (
                rename(files_text=_files(count)) + ".",
                words.APPLY_RETAINED_ALL(),
                words.TOOL_ADAPTER_RENAME_NEW() if mka else words.TOOL_ADAPTER_RENAME_PLEX(),
            )
        )
        if playlist_rows:
            summary += " " + words.TOOL_ADAPTER_PLAYLIST_LINES(n=len(playlist_rows))
        spec = WriteConfirmationSpec(
            title=title,
            summary=summary,
            rows=(*rows_out, *playlist_rows),
            steps=(
                words.TOOL_ADAPTER_CHECK_RENAME(),
                words.TOOL_ADAPTER_BACKUP(),
                words.TOOL_ADAPTER_LOG_RENAME(),
                *((words.TOOL_ADAPTER_WRITE_PLAYLISTS(),) if playlist_rows else ()),
                words.TOOL_ADAPTER_SCAN_RENAME(),
            ),
            # 0.8.64: library folders the playlist search could not look in, for information,
            # and the playlist review's plain notes, which need no choice.
            **playlist_exception_dialog_fields(
                _entries(preview.get("playlist_problems")),
                (*warning_lines(preview), *refused_lines(left)),
                _entries(preview.get("playlist_notes")),
            ),
            unchanged=(
                words.TOOL_ADAPTER_AUDIO(),
                words.TOOL_ADAPTER_TAGS(),
                words.TOOL_ADAPTER_FOLDERS(),
            ),
            confirm_label=title,
        )
        return PreviewOutcome(
            spec,
            count,
            words.TOOL_ADAPTER_RENAME_READY(files_text=_files(count)),
            context={
                "confirmation_id": str(preview["confirmation_id"]),
                "paths": [str(path) for path in paths],
            },
        )

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        return service.execute_content_mismatch_rename(
            paths, confirmation_id=confirmation_id, progress=progress
        )

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        return service.undo_content_mismatch_rename(operation_id)

    def _done_verb(self) -> str:
        return "Renamed"

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        count = max(1, outcome.count)
        title = words.TOOL_ADAPTER_UNDO_FILES(n=count)
        return WriteConfirmationSpec(
            title=title,
            summary=words.TOOL_ADAPTER_UNDO_NAME(),
            rows=(),
            steps=(
                words.TOOL_ADAPTER_UNDO_CHECK_NAME(),
                words.TOOL_ADAPTER_UNDO_RESTORE_NAME(),
                words.TOOL_ADAPTER_UNDO_LOG(),
            ),
            confirm_label=title,
            unchanged=(
                words.TOOL_ADAPTER_AUDIO(),
                words.TOOL_ADAPTER_TAGS(),
                words.TOOL_ADAPTER_FOLDERS(),
            ),
        )


ADAPTERS: Final[dict[str, Any]] = {
    adapter.key: adapter
    for adapter in (
        ArtistNamesTool(),
        ReleaseIdsTool(),
        CreditsTool(),
        CommentFramesTool(),
        ContentMismatchTool(),
        # 0.8.37 part QX (ui/backup_compare_tool.py).
        BackupCompareTool(),
        # 0.8.61 (ui/missing_albums_tool.py).
        MissingAlbumsTool(),
        # 0.8.63 (ui/rolled_back_approvals_tool.py).
        RolledBackApprovalsTool(),
        PlexArtistsTool(),
        PlexPlaylistRepeatsTool(),
        AlbumDuplicatesTool(),
        FolderArtworkTool(),
    )
}


__all__ = [
    "ADAPTERS",
    "MAX_FILES",
    "TOOLS_BY_KEY",
    "TOOL_GROUPS",
    "AlbumDuplicatesTool",
    "ArtistNamesTool",
    "CommentFramesTool",
    "ContentMismatchTool",
    "CreditsTool",
    "PlexArtistsTool",
    "ReleaseIdsTool",
    "ToolEntry",
    "ToolGroup",
    "change_rows",
    "refused_lines",
    "tool_steps",
    "value_text",
]
