"""In-application user and maintainer documentation with contextual deep links.

Sections are declarative (see ``documentation_model``): plain ``details`` paragraphs plus optional
structured ``blocks`` (headings, lists, tables, callouts, theme-aware SVG diagrams) and
``settings_links`` that open the exact Settings control governing a behavior.
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Final

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QKeySequence, QResizeEvent, QShortcut, QShowEvent, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.settings_profile import _MACHINE_LOCAL_FIELDS, PROFILE_SCHEMA
from beatneat.config import DocumentationWidth, UserSettings
from beatneat.messages import viewing_draft
from beatneat.providers.lastfm_top_tags import (
    LASTFM_API_TERMS_URL,
    LASTFM_ARTWORK_WARNING,
    LASTFM_PERSONAL_USE,
)
from beatneat.ui import messages_full_auto, messages_pages, messages_review, messages_settings
from beatneat.ui import messages_help_routes as routes
from beatneat.ui import review_messages as msg
from beatneat.ui.appearance import style_sheet_notifier
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_ai_examples import AI_EXAMPLES_SECTION
from beatneat.ui.documentation_business_logic import (
    BUSINESS_LOGIC_SECTION,
    SETTINGS_BY_FIELD,
    SETTINGS_DETAILS_SECTION,
    reader_settings,
)
from beatneat.ui.documentation_contents import DOCUMENTATION_CHAPTERS, DocumentationContents
from beatneat.ui.documentation_estimates import LineScale, block_lines, frame_lines, reflow_lines
from beatneat.ui.documentation_glossary import GLOSSARY_SECTION
from beatneat.ui.documentation_model import (
    SETTINGS_DETAILS_PREFIX,
    DocBlock,
    DocCallout,
    DocCode,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocList,
    DocRelated,
    DocTable,
    DocText,
    DocumentationSection,
    SettingsLink,
    bullets,
    packaged_diagram,
    steps,
)
from beatneat.ui.documentation_related import guide_footers
from beatneat.ui.documentation_related_widgets import related_widget
from beatneat.ui.documentation_rendering import (
    CodeText,
    CollapsibleWidget,
    RichLabel,
    callout_widget,
    code_widget,
    collapsible_widget,
    diagram_widget,
    heading_widget,
    list_widget,
    navigation_icon,
    settings_links_widget,
    table_widget,
)
from beatneat.ui.documentation_your_data import YOUR_DATA_SECTION
from beatneat.ui.focus_order import first_focus_widget, place_in_tab_order
from beatneat.ui.guide_tasks import TASKS
from beatneat.ui.help_cards import default_settings
from beatneat.ui.messages_tools_plex import PLEX_PLAYLISTS_LONG_HELP
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.related_settings_widgets import RelatedSettings
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.settings_layout import LEGACY_FIELDS
from beatneat.ui.tool_preferences import FIELDS
from beatneat.ui.tool_words import guide_groups

__all__ = [
    "DOCUMENTATION_SECTIONS",
    "SECTION_ORDER",
    "DocumentationLinkButton",
    "DocumentationSection",
    "DocumentationWorkspace",
    "navigation_icon",
    "section_title",
]

# 0.7.69 (SET-1, SET-2): the profile schema number and the machine-local settings, from code.
_PROFILE_SCHEMA_NUMBER = PROFILE_SCHEMA.rsplit("-v", 1)[1]
# 0.8.61 (T0965): Help names an automation operation in plain words; this link opens the
# chapter on automation, which leads to the operation reference.
_AUTOMATION = '<a href="doc:ai-and-cli-examples">Automation</a>'
_MACHINE_LOCAL_LABELS = ", ".join(
    sorted(
        {SETTINGS_BY_FIELD[field].label for field in _MACHINE_LOCAL_FIELDS - LEGACY_FIELDS},
        key=str.casefold,
    )
)


def _fields(*fields: str) -> tuple[SettingsLink, ...]:
    return tuple(SETTINGS_BY_FIELD[field].link for field in fields)


_TITLES = {
    **{topic: task.title for topic, task in TASKS.items()},
    "business-logic": messages_pages.HEADING_BUSINESS_LOGIC,
    "settings-details": messages_pages.HEADING_SETTINGS_DETAILS,
    "your-data": messages_pages.HEADING_YOUR_DATA,
    "ai-and-cli-examples": messages_pages.HEADING_AI_AND_CLI_EXAMPLES,
    "glossary": messages_pages.HEADING_GLOSSARY,
    "overview": messages_pages.HEADING_OVERVIEW,
    "library": messages_pages.HEADING_LIBRARY,
    "fingerprinting": messages_pages.HEADING_FINGERPRINTING,
    "audio-integrity": messages_pages.HEADING_AUDIO_INTEGRITY,
    "damaged-sources": messages_pages.HEADING_DAMAGED_SOURCES,
    "lossless-conversion": messages_pages.HEADING_LOSSLESS_CONVERSION,
    "providers": messages_pages.HEADING_PROVIDERS,
    "review": messages_pages.HEADING_REVIEW,
    "reviewer-decisions": messages_pages.HEADING_REVIEWER_DECISIONS,
    "plex": messages_pages.HEADING_PLEX,
    "media-servers": messages_pages.HEADING_MEDIA_SERVERS,
    "deep-research": messages_pages.HEADING_DEEP_RESEARCH,
    "apply": messages_pages.HEADING_APPLY,
    "albums": messages_pages.HEADING_ALBUMS,
    "cover-only": messages_pages.HEADING_COVER_ONLY,
    "cover-facts": messages_pages.HEADING_COVER_FACTS,
    "trim-songs": messages_pages.HEADING_TRIM_SONGS,
    "split-albums": messages_pages.HEADING_SPLIT_ALBUMS,
    "musicbrainz-recheck": messages_pages.HEADING_MUSICBRAINZ_RECHECK,
    "duplicates": messages_pages.HEADING_DUPLICATES,
    "activity": messages_pages.HEADING_ACTIVITY,
    "tools": messages_pages.HEADING_TOOLS,
    "tool-artist-names": messages_pages.HEADING_TOOL_ARTIST_NAMES,
    "tool-release-ids": messages_pages.HEADING_TOOL_RELEASE_IDS,
    "tool-credits": messages_pages.HEADING_TOOL_CREDITS,
    "tool-genres": messages_pages.HEADING_TOOL_GENRES,
    "tool-backup-compare": messages_pages.HEADING_TOOL_BACKUP_COMPARE,
    "tool-missing-albums": messages_pages.HEADING_TOOL_MISSING_ALBUMS,
    "tool-rolled-back-approvals": messages_pages.HEADING_TOOL_ROLLED_BACK_APPROVALS,
    "tool-comment-frames": messages_pages.HEADING_TOOL_COMMENT_FRAMES,
    "history": messages_pages.HEADING_HISTORY,
    "analytics": messages_pages.HEADING_ANALYTICS,
    "review-in-a-browser": messages_pages.HEADING_REVIEW_IN_A_BROWSER,
    "assistant": messages_pages.HEADING_ASSISTANT,
    "plugins": messages_pages.HEADING_PLUGINS,
    "plugin-authoring": messages_pages.HEADING_PLUGIN_AUTHORING,
    "settings": messages_pages.HEADING_SETTINGS,
    "settings-profiles": messages_pages.HEADING_SETTINGS_PROFILES,
    "maintenance": messages_pages.HEADING_MAINTENANCE,
}

_CHAPTERS = (
    DocumentationSection(
        "overview",
        messages_pages.HEADING_OVERVIEW.text,
        "documentation",
        (
            "BeatNeat inventories, identifies, reviews, and safely updates MP3, M4A, "
            "audio-MP4, FLAC, Ogg Vorbis, Monkey's Audio (APE), MP2, and WMA metadata while "
            "keeping evidence and write authority separate."
        ),
        (
            "The normal workflow is Scan → Fingerprint → Identify → Review → Apply → Applied. "
            "The ribbon groups Scan/Fingerprint/Identify under Library preparation and "
            "Review/Apply/Applied under Review decisions. Scanning, auditing, fingerprinting, "
            "provider lookup, and approval do not modify audio files.",
            "Amber controls are the only controls that can begin a write. Every write checks "
            "the source again, creates and verifies a backup, records what it is about to do "
            "before any file changes, moves the new file into place without overwriting another, "
            "verifies the result and records it in Activity. Full file backup (the default) "
            "keeps the originals for Undo.",
            "Optional Full Auto Process applies strong evidence automatically and, by default, "
            "writes only the proven fields of moderate evidence. The same services back the "
            "desktop, the terminal, the local HTTP API, and MCP.",
        ),
        Workspace.HOME,
        "Open Home",
        blocks=(
            DocText(routes.BOXES.text),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Collapse Menu</b>",
                        "Shrink the navigation rail to icons; Menu restores it.",
                    ),
                    (
                        "<b>Ctrl+1 to Ctrl+9</b>",
                        "Open Home, Library, Review, Duplicates, Tools, Activity, Analytics, "
                        "Settings and Documentation, in the navigation rail's order.",
                    ),
                    (
                        "<b>Back</b> and <b>Forward</b> (Alt+Left / Alt+Right)",
                        "The arrows at the left of the top bar return to the places you visited "
                        "(a workspace, a Settings group, a part of this guide, a tool page) as "
                        "you left them, and forward again. They stay grey until there is "
                        "somewhere to go; the mouse's back and forward buttons do the same, and "
                        "on a Mac the keys are Cmd+[ and Cmd+].",
                    ),
                    (
                        "<b>Completion messages</b>",
                        messages_pages.ACTIVITY_RESULT_HELP.text,
                    ),
                    (
                        "<b>Needs you</b> (in each title row but Home's)",
                        "How many things need you (“3 need you”) and how serious: a "
                        "cross on solid red when something failed, “!” on a red "
                        "outline, “i” on indigo for notices only. It opens the "
                        "notices, each with its buttons and Dismiss, and the checks from Home's "
                        "Configuration and health; Esc closes the list. Home lists the same "
                        "things in Configuration and health.",
                    ),
                    (
                        "<b>Theme switch</b>",
                        "Midnight, Daylight, or Follow Windows from the top bar.",
                    ),
                    (
                        "<b>Activity</b> (the strip)",
                        "Open Activity at the newest row; its All journal entries > Recent jobs "
                        "tab lists recent scans, and <b>Continue selected scan</b> continues one.",
                    ),
                    (
                        "<b>F1</b> or <b>?</b>, <b>Help</b>",
                        "Open Help beside the current workspace: the topic for the focused "
                        "control, its keys and links. Help's <b>Open the full guide</b>, always "
                        "at its bottom (or <b>Ctrl+F1</b>), opens this guide at the matching "
                        "place, and <b>Take the tour again</b> and <b>Set up BeatNeat</b> are "
                        "there too.",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocCallout(
                "info",
                "How it works",
                "The technical section "
                '<a href="doc:business-logic">How it works: business logic and settings</a> '
                "explains every decision rule with diagrams, charts, and a link to the setting "
                "that governs it.",
            ),
        ),
        settings_links=_fields(
            "default_library_location", "online_lookup_enabled", "backup_directory"
        ),
    ),
    DocumentationSection(
        "library",
        messages_pages.HEADING_LIBRARY.text,
        "library",
        (
            "Choose local folders, mapped drives, UNC/SMB shares, or bounded individual "
            "MP3, M4A, audio-MP4, FLAC, Ogg Vorbis, APE, MP2, or WMA files; then build a "
            "read-only inventory."
        ),
        (),
        Workspace.LIBRARY,
        "Open Library",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as headings and lists.
            DocHeading("Folders and the inventory", anchor="library/folders"),
            bullets(
                "Use <b>Default location</b> in Settings &gt; Library and scanning &gt; Folders "
                "and scanning to choose where folder and file dialogs begin. <b>Include "
                "subfolders</b> is captured independently for each new root.",
                "Inventory counts include current MP3, M4A, audio-MP4, FLAC, Ogg Vorbis, APE, MP2 "
                "and WMA files only. File Explorer also counts unsupported audio (WAV, SHN), "
                "images, databases, archives and miscellaneous files, so its all-file total can be "
                "larger.",
                "Every supported format is scanned, audited, fingerprinted, reviewed, written, "
                "renamed with its own extension, and undone by the same verified transaction.",
                "A tag or cover write is compared with the source by a digest of its audio that "
                "excludes every tag, so it never changes an audio byte. Covers other than JPEG or "
                "PNG are converted for every format but MP3.",
            ),
            # 0.8.62: Matroska and WebM audio.
            DocHeading("Matroska and WebM audio", anchor="library/matroska"),
            bullets(
                "<code>.mka</code>, audio-only <code>.mkv</code> and <code>.webm</code> files "
                "are scanned, audited, fingerprinted and written like the other formats, with a "
                "preview, a verified backup and Undo. BeatNeat writes them with its own "
                "Matroska writer.",
                "Album fields go in an album tag (level 50) and track fields in a track tag "
                "(level 30). <b>Matroska: also write FFmpeg names</b> adds the names "
                "FFmpeg-based players read. A file tagged the way FFmpeg tags it keeps that "
                "layout.",
                "The cover is a <code>cover.jpg</code> or <code>cover.png</code> attachment; "
                "other attachments are kept. WebM has no attachments, so a WebM file never gets "
                "a cover.",
                "A write uses the file's free space (Void padding) when the new tags fit, else "
                "it rebuilds the file's layout and updates its seek index. The audio blocks, "
                "chapters and other tracks never change.",
                "A file with a video track is read and never written.",
                "Plex, Jellyfin, Emby and Navidrome skip <code>.webm</code> files and audio-only "
                "<code>.mkv</code> files and add the same file named <code>.mka</code>; Lidarr "
                "takes no Matroska file at all. With <b>Matroska: rename audio-only WebM and MKV "
                "to .mka</b> on (off by default), <b>Files named as another format</b> proposes "
                "the <code>.mka</code> name for each file whose every track is audio, with a "
                "preview, a verified backup and Undo. Keep it off when a web browser plays your "
                "files directly: browsers play <code>.webm</code>, not <code>.mka</code>. A "
                "media server may list a renamed file as a new item.",
            ),
            DocHeading("The track table", anchor="library/table"),
            bullets(
                "The table shows Title, Artist, Album, Year, Length, Format, State and Folder "
                "(relative to its library folder; the full path on hover), with global filters, "
                "paging, sorting and persistent drag-resizable columns. Right-click a column title "
                "for File, Path and the pipeline columns.",
                "Rows are neutral and the State column carries each track's state word.",
                "It is scoped to the current saved roots rather than historical records from "
                "removed folders. The counts in the header open the matching tracks.",
                "Double-click a Library file name to play that exact current MP3 in the default "
                "audio player.",
                "The first track is selected automatically; <code>Up</code> and <code>Down</code> "
                "move the selection and <code>Enter</code> provides the keyboard activation path.",
            ),
            DocHeading("Scanning and rescanning", anchor="library/scan"),
            bullets(
                "<b>Scan all</b> becomes <b>Rescan all</b> after the inventory exists. It detects "
                "new, changed and missing files; unchanged evidence is kept and changed "
                "identities are reset for the later stages that need it.",
                "Rescan shows a history-seeded estimated time remaining at once and recalibrates "
                "it as files complete. Folder totals are visibly approximate because new files may "
                "be discovered; explicit-file totals are exact.",
                "A release that adds a format (or changes which files a scan finds) leaves files "
                "outside the Library until the roots are scanned again: files of a newly supported "
                "format stay uninventoried until then.",
                (
                    "Every completed scan remembers the scan rules it walked each root by. Until "
                    "the roots are scanned whole by the current rules, Home's Configuration and "
                    "health lists them as a need (the Library page does not repeat it), with:",
                    (
                        "<b>Scan library roots</b>, a scan of exactly those roots;",
                        "<b>Check coverage</b> when a coverage check is due: a read-only walk "
                        "that lists the supported files missing from the Library by folder and "
                        "extension, and the rows whose files are gone, then offers to scan "
                        "exactly those folders. Its progress and Cancel Check are in Settings.",
                    ),
                ),
                "Settings &gt; Library and scanning &gt; Folders and scanning &gt; <b>Rescan "
                "after a rule change</b> can start that rescan by itself when nothing runs, and "
                "<b>Coverage check</b> proposes a check every N days.",
            ),
            DocHeading("Processing a selection", anchor="library/process"),
            bullets(
                "Select Inventory rows to reveal <b>Process selected (n)</b>, which snapshots and "
                "runs the complete evidence pipeline only for those tracks. With no Inventory "
                "selection, <b>Scan &amp; process all</b> rescans and processes the complete "
                "Library.",
                "Deep Research runs only for weak or incomplete results "
                '(<a href="doc:deep-research">Deep Research</a>). The final Artwork stage keeps '
                "the exact proposal-bound provider results, so Review loads previews without "
                "repeating catalog research.",
                "The Activity strip and progress bar show the elapsed time at once, seed a "
                "time-remaining countdown from comparable completed Activity, then blend in this "
                "run as Identify and Research work completes. Deep Research uses its own "
                "historical per-track rate instead of averaging in faster local stages.",
                "Each active Library row shows its current stage and changes to the saved result "
                "as soon as that file completes. A visible Review, Research, Duplicates or "
                "Activity list refreshes in short stable bursts without losing its selection, "
                "sort or scroll. Clearing a Library filter immediately restores every visible "
                "active stage.",
                "<b>Approve all proposals</b> records eligible metadata-changing decisions "
                "without writing media. It includes date-only proposals and counts "
                "the tracks with a different date in the confirmation. "
                "Review starts with the proposed Date. Use <b>Keep</b> to approve the file's "
                "date. Proposals from unrecognized sources stay in Review "
                "for individual approval.",
            ),
            DocHeading("Rename, export and removal", anchor="library/actions"),
            bullets(
                "The compact Inventory heading keeps the read-only <b>Audit</b>, "
                "<b>Fingerprint</b>, <b>Identify</b>, <b>Research</b>, <b>Deep Research</b> and "
                "<b>Export</b> actions. The Integrity documentation button explains why Scan and "
                'Audit are separate (<a href="doc:audio-integrity">Audio integrity check</a>).',
                "In Apply stage 5, <b>Rename</b> uses selected proposal rows first and selected "
                "Library rows only when no proposal row is selected. It omits tracks that already "
                "match, safely withholds conflicting destinations, preserves MP3 bytes, tags and "
                "evidence, and records a verified-backup Undo in Activity.",
                "In the Library folder menu, <b>Rename whole library…</b> previews the saved "
                "pattern across every library folder, regardless of selections and filters. "
                "You can also open it in Settings &gt; Tags and names &gt; File and folder names. "
                "Check both paths, held albums, playlists and the space needed. Only the "
                "final Rename button starts moving files, even with immediate Apply on.",
                "Preview checks the files without reading each song in full. Continuing an "
                "interrupted preview checks the library afresh. Rename shows the size of one "
                "full read of the moving songs. When the first albums finish, their measured "
                "read speed helps estimate the time left. Copies and checks take extra time.",
                "<b>Also keep a copy of every song</b> starts off. Some albums always need "
                "copies. The preview explains why. Without a copy, Undo can move unchanged "
                "files back but cannot recover lost or damaged songs. Follow the run on Home. "
                "Pause and Cancel take effect between albums. Continue picks up paused work. "
                "In Activity choose the completed album and Undo, even after Cancel.",
                "<b>Export</b> writes the complete active filter as CSV, JSON or M3U8. "
                "<i>Filenames only</i> is the privacy-preserving default; relative and absolute "
                "paths are explicit choices.",
                "<b>Delete</b> accepts 1-256 selected Library or Review rows, shows an exact count "
                "and size confirmation, and never performs permanent deletion. Local files use "
                "the Windows Recycle Bin; SMB files require a verified managed-recovery copy. "
                "Completed and failed requests appear in Activity.",
            ),
            DocText(routes.INBOX.text),
            DocHeading("Full Auto from the Library", anchor="library/full-auto"),
            bullets(
                messages_full_auto.SETUP_HELP(),
                "The preview shows any risk to your play history before you start.",
                (
                    "Its controls:",
                    (
                        "<b>Pause</b> waits for a safe track boundary;",
                        "<b>Go back one song</b> shows the previous result.",
                        "<b>Undo selected</b> restores that item's verified metadata and artwork "
                        "transactions while the remaining queue stays paused;",
                        "<b>Continue</b> goes on with the unstarted tracks;",
                        "<b>Cancel</b> (it asks first) ends after the current track; completed "
                        "work stays, with its Undo.",
                    ),
                ),
                "See which songs were written, unchanged, left out or failed. Use Undo in "
                "Activity to put back the changes in the run, even after restarting BeatNeat.",
                "A temporary provider failure receives one bounded deferred retry while the saved "
                "evidence remains intact.",
                "High-confidence title and artist evidence can proceed while uncertain album, "
                "date and genre fields remain unchanged, including a normal Review row whose "
                "release evidence remains manual.",
                "Evidence for exact tracks is prepared ahead in concurrent waves of 12-48 tracks, "
                "while backup, artwork, tag and path writes remain serialized in selection order.",
                "Evidence that cannot pass the file-name and current-identity guard is never "
                "approved automatically.",
                msg.HELP_LIBRARY_FRAME(),
                "When automatic Plex sync is enabled, every successfully processed selected track "
                "is reconciled, even when no media write was necessary, and per-track "
                "synchronization is reported only after that exact track verifies.",
            ),
            DocHeading("Every Library control", anchor="library/controls"),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Views and Library folders</b> (left rail)",
                        "Choose a track view and see its count. Add and select folders in the "
                        "same rail, or use the folder menu for individual files and subfolders.",
                    ),
                    (
                        "<b>N scanned &rsaquo; N fingerprinted &rsaquo; N identified "
                        "&rsaquo; N to review</b>",
                        "Each count lists its tracks; to review opens Review.",
                    ),
                    (
                        "<b>Scan now / Cancel scan</b>",
                        "Read-only inventory of the library folders (or the checked ones).",
                    ),
                    (
                        "<b>Filter tracks / State / Format / Details</b>",
                        "Search, the closed state views, one file format; the track details.",
                    ),
                    (
                        "<b>Identify / Research album / Play / Show in Review</b>",
                        "Act on the selected tracks (the selection bar).",
                    ),
                    (
                        "<b>More</b>",
                        "Every other action in groups: Find and identify, Check and repair "
                        "files, Plex, Tags and names, Library (Export).",
                    ),
                    (
                        "<b>Move N files to the Recycle Bin…</b>",
                        "Recoverably remove 1-256 files after one confirmation.",
                    ),
                    (
                        "<b>Pause / Continue / Cancel</b>",
                        "Pause keeps the work for Continue; Cancel asks first and discards it. "
                        "Both act at safe boundaries; completed work stays saved.",
                    ),
                ),
                stretch=(2, 4),
            ),
            # 0.7.47: the built-in player, its automation operations and Plex track links.
            DocHeading("Play a track and link to Plex", "library", "library-play"),
            DocText(
                "<b>Play</b> plays the selected track in BeatNeat's built-in player (Qt "
                "Multimedia, the toolkit the application already uses). Only one track plays at "
                "a time: playing another track, or another copy in Duplicates, stops the first. "
                "MP3, M4A, FLAC, Ogg Vorbis, WMA and MP2 play directly; an APE file is first "
                "decoded by ffmpeg (Settings &gt; Audio and formats &gt; Formats and conversion) "
                "into a temporary WAV file in the application's temporary folder, deleted when "
                "playback stops. A track plays only when it is a current regular audio file "
                "inside the saved library folders; nothing is written to the file, the database "
                "or Plex."
            ),
            DocTable(
                ("Interface", "What it offers"),
                (
                    (
                        "Play a track",
                        "Plays a library file or a Plex track on this PC: in the built-in player "
                        "(from a chosen second, or a preview of 1-600 seconds from about one "
                        "third in) or in the registered Windows player.",
                    ),
                    (
                        "Stop, pause, resume or check playback",
                        "Control the built-in player and report what plays, its position and "
                        "length.",
                    ),
                    (
                        "Link tracks in Plex",
                        "Links that open 1-500 tracks in Plex: this server's Plex Web on the LAN "
                        "(primary) and app.plex.tv. Links never contain the Plex token.",
                    ),
                ),
                stretch=(2, 4),
            ),
            DocCallout(
                "info",
                "For page builders",
                "A page hosted on claude.ai cannot reach this PC: it cannot load local files or "
                "call a localhost server. Use Plex track links and plain links that open in a "
                "new tab, ask Claude to play a track, or, in the Claude desktop app, add the "
                "playback-only server (<code>beatneat automation mcp --playback-only</code>) "
                "as a local server. That server only plays tracks, stops and reports playback "
                "and links tracks in Plex. It opens the database read-only and never becomes the "
                "writer. The Automation guide's page on playback and track links has the details.",
            ),
        ),
        settings_links=_fields(
            "default_library_location",
            "default_recursive",
            "scan_batch_size",
            "library_rescan_after_rule_change",
            "library_coverage_check_days",
            "duration_display",
            "full_auto_processing_enabled",
            "confirm_full_auto_processing",
            "full_auto_moderate_evidence",
            "full_auto_reviewed_metadata",
            "album_change_track_numbers",
            "matroska_ffmpeg_names",
            "matroska_rename_to_mka",
        ),
    ),
    DocumentationSection(
        "fingerprinting",
        messages_pages.HEADING_FINGERPRINTING.text,
        "library",
        "Generate a local Chromaprint fingerprint with fpcalc; no audio is uploaded by this step.",
        (
            "Install or point Settings > Identification and research to fpcalc. Automatic "
            "fingerprinting "
            "can queue newly inspected files in cancellable bounded batches.",
            "A fingerprint is acoustic evidence, not a metadata match and not proof that two "
            "files have identical bytes. Process to Approval fingerprints up to three tracks "
            "concurrently.",
            "The whole library: Fingerprint missing files measures every file "
            "never fingerprinted as one resumable operation run, leaving out the folders Missing "
            "fingerprints: skip folders names (Audio Books, for example), in chunks that hold "
            "only their own files, so writes of other files run beside it.",
        ),
        Workspace.SETTINGS,
        "Open Identification and research settings",
        settings_links=_fields(
            "fingerprint_executable",
            "automatic_fingerprinting",
            "fingerprint_skip_folders",
            "fingerprint_run_chunk_size",
            "fingerprint_run_workers",
        ),
        action_settings_tab="identification",
    ),
    DocumentationSection(
        "audio-integrity",
        messages_pages.HEADING_AUDIO_INTEGRITY.text,
        "library",
        (
            "Check that songs are whole and readable. The check reads parts of each file and "
            "changes none."
        ),
        (
            "Select up to 256 rows in Library and choose Check audio integrity. The check reads "
            "parts of each file, looks at the structure of its MP3 or MP4 parts, and compares the "
            "length the file gives with the length of its fingerprint, when it has one.",
            "Pass, Attention and Fail hold until the file changes; the next scan then clears them. "
            "A finding never repairs or deletes anything by itself. Select one row in Library to "
            "see its result beside Check audio integrity. Not checked means that this check has "
            "not run yet.",
        ),
        Workspace.LIBRARY,
        "Open Library",
        blocks=(
            DocTable(
                ("Result", "Typical findings"),
                (
                    (
                        "<b>Fail</b>",
                        "Unreadable or changed during the audit, damaged ID3 or MP4 structure "
                        "(a truncated MP4 names how much of its media data is present), "
                        "a FLAC, Ogg, APE, or WMA copy that ends before the audio its header "
                        "declares or fails its checksums, "
                        "no MPEG frames, truncated final MP3 frame, missing duration, bitrate, "
                        "or sample rate, or a fingerprint duration off by ≥ 30 s and ≥ 15 % "
                        "that the first frame does not explain. Every Fail other than a "
                        "truncated final frame or a changed/unavailable file is a "
                        '<a href="doc:damaged-sources">damaged source</a>.',
                    ),
                    (
                        "<b>Attention</b>",
                        "Unconfirmed tail or trailing bytes, audio under 10 s, bitrate under "
                        "96 kbps, a sample rate other than 32, 44.1, or 48 kHz, a fingerprint "
                        "duration off by ≥ 10 s and ≥ 5 %, or a first MPEG frame whose bitrate "
                        "differs from the average of the frames after it, which makes the header "
                        "duration wrong (research then compares the decoded length, and a "
                        "fingerprint duration mismatch that frame explains is Attention), or "
                        "an MP4/M4A with a video track (not an audio-only file), or "
                        "a WMA video stream or DRM, stray bytes between Ogg pages, or a "
                        "cut-short final MP2 Layer II frame. FLAC, Ogg, APE, and WMA also accept "
                        "88.2-192 kHz and up to eight channels.",
                    ),
                    ("<b>Pass</b>", "No findings for the exact current size and modified time."),
                ),
                stretch=(1, 5),
            ),
            DocHeading("Integrity check", "integrity"),
            DocText(
                "In Tools, open Files and sound and choose <b>Integrity check</b>. Choose the "
                "tracks "
                "selected in Library, those an older version of the check looked at, those never "
                "checked, or a folder. The check reads parts of each file and saves what it "
                "finds. No file changes. Pause keeps your place, also after a restart."
            ),
            DocText(
                "The files that need a look come first, each with its earlier verdict beside "
                "today's. A file that changed since the last scan waits for the next scan. "
                "<b>Open Repair files</b> goes on with the files that a repair can fix."
            ),
            DocHeading("Repair files", "integrity"),
            DocText(
                "In Tools, open Files and sound and choose <b>Repair files</b>. One check looks "
                "for "
                "four repairs: a cut-short last MP3 frame, a wrong MP3 duration header, a damaged "
                "FLAC and a wrong size in an MP4. It only reads. Tick what you want and choose "
                "<b>Repair</b>. BeatNeat shows every change and asks once. <b>Undo</b> puts the "
                "originals back."
            ),
            DocText(
                "A file that may be missing audio starts unticked. So does a FLAC whose audio "
                "doesn't match its own checksum. Listen to it first."
            ),
            DocHeading("Files that changed by themselves", "integrity"),
            DocText(msg.LIBRARY_CHANGED_HELP()),
            DocText(
                "In Tools, open Files and sound and choose <b>Files that changed by "
                "themselves</b>. "
                "Choose the entire Library or a saved folder, then <b>Check</b>. One check reads "
                "each file, even if its size and date stayed the same: a file with a record is "
                "compared with it, and a file without one gets its <b>First record</b> for next "
                "time. It never changes your music. A manifest check or Duplicates can provide "
                "an earlier record too."
            ),
            DocText(
                "Gentle reads about 30 MB/s, Normal about 100 MB/s. As fast as possible has "
                "no speed limit. Set hours for one session or leave it unlimited. Pause keeps "
                "your place, and you can leave the page. After a restart or a lost connection, "
                "choose Continue. "
                "If the Library database stays busy, the check pauses. Choose Continue to "
                "try again. The check waits for disk work, writes and playback in this app. "
                "It cannot detect playback in another BeatNeat process."
            ),
            DocText(
                "<b>Needs a look</b> shows missing files, differences and earlier records that "
                "disagree. "
                "<b>Changed by itself</b> means the bytes changed but the size and date did "
                "not. <b>The sound differs</b> compares audio alone. It cannot tell you "
                "whether the tags or cover changed. A change cannot tell you "
                "what caused it. Compare with a backup copy of this file before you replace "
                "anything."
            ),
            DocText(
                "A different date alone is a match when every byte is the same. BeatNeat "
                "also remembers the sound when it can separate it from tags and cover art. "
                "A change to the sound needs a look even after a save. <b>Sound not compared</b> "
                "means that the file was saved and its record has no sound to compare with. "
                "BeatNeat can't tell a normal save from damage then."
            ),
            DocText(
                "<b>Tags or cover changed</b>. Only the tags or the cover changed. "
                "That is normal after a save. BeatNeat can't tell a damaged tag from a changed one."
            ),
            DocText(
                "Check the backup if the sound can no longer be read or the file is smaller "
                "and BeatNeat can't separate the sound from the tags. Both results stay in "
                "<b>Needs a look</b> when you accept ordinary saves."
            ),
            DocText(
                "The answer is for the folder you chose, and only after a check that ran to its "
                "end. For one trusted save, select it and choose "
                "<b>Use this file from now on</b>. A file whose sound was not compared is "
                "accepted one at a time, after a question that says so. "
                "For every ordinary save, choose <b>Saved since then</b> above the list, then "
                "the button below it, and confirm the number. This includes every page. It "
                "leaves findings alone. "
                "A proven BeatNeat write or Undo can update its own record. A Rename in "
                "BeatNeat keeps the record. An earlier finding stays with the same Library "
                "track after a tag save or outside move. Check it again at the new location. "
                "If BeatNeat changes a song during the check, the next check shows its new state."
            ),
            DocText(
                "For a finding, select the files you trust in the list and choose "
                "<b>Use this file from now on</b> beside it. The earlier record is given up. "
                "BeatNeat can't tell any more whether this file was damaged before. "
                "Each file must still match what you reviewed. Only the record changes."
            ),
            DocText(
                "<b>Undo the latest decision</b> brings the earlier records of its files back. "
                "To undo it for some files, select them and choose <b>Undo</b> beside the list. "
                "A file saved again since, or with a newer result, keeps its record, and the "
                "page names it with the reason. "
                "Decisions made before version 0.9.10 have no Undo."
            ),
            DocText(
                "A locked file keeps its earlier finding. BeatNeat checks files that changed "
                "during the run once more at the end. Continue keeps the original folders. "
                "<b>Show in folder</b> opens the folder. <b>Copy path</b> copies the full "
                "file name. <b>Save the list</b> saves every file of the group to a new CSV."
            ),
            DocHeading("Truncated final MP3 frame", "integrity"),
            DocText(
                "A file whose last MPEG frame was cut short fails the integrity check. "
                "<b>Repair truncated frames…</b> in Library trims only that partial frame "
                "(about 26 ms that cannot be decoded; never more than 8,192 bytes), keeps every "
                "complete frame, the tags, and any APEv2 or ID3v1 trailer, checks the file again, "
                "and records the repair. It accepts 1-256 selected rows and always asks first."
            ),
            DocText(
                "Undo works with either backup strategy because the repair keeps the few bytes "
                "it removed. Undo any later change to that file first. Full Auto follows "
                + '<a href="settings:safety/truncatedFrameHandlingComboBox">'
                "Safety > Truncated final MP3 frame</a>: repair (default), write tags without "
                "repairing, or skip the file. Repair trims only a file Full Auto actually "
                "writes, immediately before the write; a track it holds for Review, settles or "
                "leaves unchanged keeps its exact bytes."
            ),
            DocDiagram(
                "truncated-frame",
                "Truncated final MP3 frame",
                "Repair removes only the cut-short final frame and keeps trailers; the Safety "
                "setting chooses what Full Auto does.",
            ),
            # 0.8.x (part D): the lossless repairs.
            DocHeading("Lossless repairs: duration header, FLAC, backup copy", "integrity"),
            DocText(msg.DECODE_HELP_REPAIR.text),
            DocText(
                "<b>Repair duration header…</b> gives an MP3 whose header shows players a wrong "
                "playing time (no VBR header on a variable bit rate, a frame the encoder reserved "
                "and never filled, a header without a frame or byte count, bytes before the audio) "
                "a correct header: every audio frame and tag stays byte for byte and both files "
                "are decoded to prove the audio identical. The audit calls such a file "
                "<b>Repairable</b>; Full Auto follows "
                + '<a href="settings:safety/durationHeaderHandlingComboBox">'
                "Safety > Wrong duration header</a> (repair just before it writes the file, by "
                "default)."
            ),
            DocText(
                "<b>Repair FLAC…</b> joins a forgotten padding block to the tags (nothing "
                "re-encoded) or encodes the file again with the same rate, depth and channels, "
                "keeping its comments and pictures; the preview says how many samples, if any, the "
                "decoder already drops. <b>Take audio from a backup copy…</b> gives a file the "
                "audio of a copy in the mirror folders that is the same recording and decodes with "
                "fewer errors, under the file's own tags. Neither runs automatically. Every repair "
                "keeps the original in the recovery folder; Activity offers Undo."
            ),
        ),
        settings_links=_fields(
            "truncated_frame_handling",
            "duration_header_handling",
            "backup_strategy",
            "genre_restore_mirror_roots",
        ),
    ),
    DocumentationSection(
        "damaged-sources",
        messages_pages.HEADING_DAMAGED_SOURCES.text,
        "review",
        (
            "A file whose integrity check found damage a tag write cannot fix is retained for "
            "manual review, with or without a research proposal, and is never written "
            "automatically."
        ),
        (
            "A source is damaged when its audit is Fail because of a finding other than a "
            "truncated final MP3 frame (which Repair Frames trims) and other than a finding that "
            "only says the file changed or was unavailable during the audit (scan and audit it "
            "again). Attention notes such as a low bit rate or a very short file never make a "
            "source damaged on their own; they are listed with the damage.",
            "Review > Damaged sources lists every damaged source with what its audit found in "
            "plain language. Show in Library opens Library filtered to damaged sources with the "
            "file found; Open proposal shows its research proposal, which carries the same "
            "Damaged source badge in the Proposals list and a warning in Evidence. Library's "
            "Integrity column reads Damaged (manual review) or Repairable (truncated final "
            "frame), and the Library filter has Damaged sources (manual review) and Repairable "
            "truncated frames.",
            "Tempo and key and mood measurements count unreadable files and keep going. Open "
            "<b>Unreadable files</b> to see which files could not be read. If a wider error "
            "stops a measurement, fix the problem and choose <b>Continue</b> to keep its "
            "saved results.",
        ),
        Workspace.REVIEW,
        "Open Review",
        blocks=(
            DocTable(
                ("Finding", "What it means"),
                (
                    (
                        "<b>MP4 container truncated</b>",
                        "The media-data box declares more bytes than the file holds: an "
                        "incomplete copy or download (the audit names how much is present).",
                    ),
                    (
                        "<b>Not an audio-only file</b>",
                        "An MP4/M4A carries a video track (H.264 ...): a video renamed as audio. "
                        "Attention on its own; listed with the damage of a damaged file.",
                    ),
                    (
                        "<b>FLAC, Ogg, APE, or WMA incomplete</b>",
                        "The last FLAC frame or Ogg page is cut short or ends before the declared "
                        "length, or APE/WMA data is shorter than its header declares.",
                    ),
                    (
                        "<b>No MPEG audio header</b>",
                        "No consecutive MP3 frames near the start: not MP3 audio, or damaged.",
                    ),
                    (
                        "<b>No bit rate, length, sample rate or channels</b>",
                        "The parser could not read the audio's basic facts. A bit "
                        "rate or length a header leaves empty is taken from the audio itself "
                        "(a fragmented M4A, an MP3 whose VBR header has no byte count); audit "
                        "such a file again to update it.",
                    ),
                    (
                        "<b>Playing time differs</b>",
                        "The decoded audio is much shorter or longer than the file claims.",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocCallout(
                "safety",
                "Never written automatically",
                "Full Auto refuses a damaged source (source recovery required, with the damage "
                "in its classification), and Approve All and multi-row approvals skip it. An "
                "explicit one-row approval stays the reviewer's decision. The fix is a "
                "known-good copy: replace the file from the original CD, a purchase, a download "
                "of the audio itself or a backup, then scan and audit it again.",
            ),
            DocCallout(
                "tip",
                "Repaired first at Apply",
                "Settings &gt; Backups and recovery &gt; Writes &gt; <b>When an approved file is "
                "damaged</b> decides what Apply does with an approved damaged file. By default, "
                "when Repair final frames, Repair duration header or FLAC repair (without losing "
                "a sample) can fix every problem the audit found, the Apply confirmation lists "
                "the repair as its own step before the tag changes. The repair runs first, with "
                "its own Undo in Activity; the file is audited again and its tags are written "
                "only when the audit passes. Other damage, or <b>Skip it</b>, leaves the file "
                "as it is with the reason.",
            ),
        ),
    ),
    DocumentationSection(
        "lossless-conversion",
        messages_pages.HEADING_LOSSLESS_CONVERSION.text,
        "library",
        (
            "With lossless conversion on (the default), Library > More > Check and repair files "
            "> Convert WAV and SHN to "
            "FLAC and Full Auto turn these files into FLAC files whose decoded audio is proven "
            "identical to the original's. To keep WAV files and tag them, set WAV files in Full "
            "Auto and processing to Tag in place. SHN files can't be tagged: they need the "
            "conversion."
        ),
        (
            "Tools > Files and sound > Sound workshop > Convert with the WAV and SHN to FLAC "
            "preset converts the "
            "selected tracks' or a folder's WAV and SHN files as an operation run, with Pause, "
            "Continue (also after a restart) and Cancel. Its preview names each file's audio "
            "format, the WAV INFO tags that become Vorbis comments (title, artist, album, date, "
            "genre, track), sidecar files such as .txt, .md5, .ffp and .cue (reported and never "
            "touched), a FLAC name that is already taken, and a damaged or unsupported source. "
            "Convert asks first, then shows the progress and the time left.",
            "Each conversion is journaled. ffmpeg decodes the source once and encodes a hidden "
            "staging FLAC beside it; the FLAC is kept only when it decodes to exactly the same "
            "samples (MD5 and length) and its STREAMINFO block names the source's sample rate, "
            "channels, bit depth, sample count and sample MD5. Then it is renamed to the source's "
            "name with .flac, never over an existing file, and handed to a Library scan.",
            "With Converted originals on (the default) the original then moves to the recovery "
            "folder in the backup folder (lossless-conversion-recovery); it is never "
            "deleted. Undo (in Activity) restores the original and moves the FLAC to recovery; "
            "it is refused when the FLAC changed since. With the option off the original stays "
            "next to the FLAC.",
            "Full Auto converts WAV and SHN paths of its batch first (its preview binds the "
            "conversion); the new FLAC files are processed by a following run. Process To "
            "Approval never converts: it lists such paths as conversion "
            "pending. When ffmpeg is not found or the conversion is off, WAV and SHN files are "
            "left exactly as they are and nothing else is affected.",
        ),
        Workspace.LIBRARY,
        "Open Library",
        blocks=(
            DocTable(
                ("Outcome", "What happened"),
                (
                    ("<b>Converted</b>", "Verified FLAC in place; the original moved or stayed."),
                    (
                        "<b>Damaged (kept)</b>",
                        "The source did not decode (an empty or broken file); nothing changed.",
                    ),
                    (
                        "<b>Not lossless (kept)</b>",
                        "A verification check failed; the staged FLAC was discarded.",
                    ),
                    (
                        "<b>FLAC name taken</b>",
                        "A file of that name exists; neither file was touched, no numbered "
                        "name was invented.",
                    ),
                    (
                        "<b>Unsupported audio</b>",
                        "Floating-point, 8-bit or 32-bit PCM, or a compressed codec inside a "
                        "WAV container: left as it is.",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocCallout(
                "safety",
                "Originals are never deleted",
                "A replaced original is a byte-verified copy in the recovery folder before the "
                "source is removed, and a crash between steps is finished at the next start "
                "from the journal: a staged copy is removed, a completed move is found again, an "
                "interrupted Undo can be run again.",
            ),
        ),
        settings_links=_fields(
            "lossless_conversion_enabled",
            "lossless_conversion_replace_originals",
            "flac_compression_level",
            "conversion_workers",
            "conversion_location",
            "conversion_export_by_album",
            "conversion_cover_max_dimension",
            "wav_processing",
            "wav_riff_info_tags",
            "wav_riff_info_text",
            "matroska_ffmpeg_names",
            "matroska_rename_to_mka",
            "ffmpeg_executable",
            "backup_directory",
        ),
    ),
    DocumentationSection(
        "providers",
        messages_pages.HEADING_PROVIDERS.text,
        "research",
        (
            "Use AcoustID and MusicBrainz evidence only when online lookup is enabled and the "
            "required client key is available in secure OS storage."
        ),
        (
            "Requests are bounded and rate-limited. Provider responses are normalized before "
            "caching; credential values and raw audio are not stored in the cache.",
            "Original-album research reads the complete bounded MusicBrainz release chronology "
            "and excludes compilations, greatest-hits collections, live releases, remixes, and "
            "soundtracks before creating Review proposals. A recording lookup that lists fewer "
            "than 25 releases, each with its own artist credit, is that complete chronology; "
            "a recording on more releases is browsed page by page.",
            "Cache retention offers common durations or Unlimited. The settings page shows "
            "total logical cache bytes and host-volume free space. Shortening retention prunes "
            "only older designated cache files and normalized provider-cache records, then "
            "reports the exact count and logical bytes removed.",
            "A bounded count-ranked MusicBrainz recording genre can fill a missing broad Genre "
            "proposal with visible provider evidence; it never overrides stronger album evidence.",
            "Featured-artist policy can remove a secondary performer (the default) or include it. "
            "Included credits normalize feat., featuring, and ft. provider variants to the saved "
            "feat. (recommended), featuring, or ft. format while retaining raw evidence.",
            "Deep Research also consults structured catalogs: Wikidata, the Apple and Deezer "
            "public catalogs, and—when Discogs catalog is enabled with a personal access token "
            "stored at keyring:beatneat/discogs—Discogs masters. A Discogs "
            "master confirms the song on its own tracklist (exact catalog track plus duration), "
            "and the same token authenticates exact linked-release artwork; the MusicBrainz "
            "lookup behind that artwork uses MusicBrainz's own rate limit. Discogs "
            "is asked only when MusicBrainz and Apple have not already proven the album and the "
            "song's length, and a catalog-only proposal shows when its Discogs album master "
            "lists the song at the file's length (it stays review-only).",
            "Requests per second applies to every metadata provider up to its own ceiling "
            "(MusicBrainz, Wikidata, Cover Art Archive, and Discogs 1/s; Apple, Deezer, and "
            "Brave 2/s; AcoustID 3/s). Two consecutive retryable failures open a shared circuit "
            "breaker for 45 seconds, doubling to at most five minutes.",
            "MusicBrainz mirror sends every MusicBrainz request to a MusicBrainz server "
            "you run yourself instead of musicbrainz.org, at MusicBrainz mirror requests per "
            "second (10 by default) and with its own circuit breaker. A mirror that is down is "
            "not bypassed: its tracks wait in the retry queue until it answers or the setting is "
            "cleared. The mirror needs indexed search (musicbrainz-docker: about 350 GB of disk "
            "and 16 GB of RAM); the Cover Art Archive, AcoustID and the other catalogs keep their "
            "own servers. Hosting MusicBrainz locally in docs/providers.md describes setting it "
            "up, securing it and keeping it current.",
        ),
        Workspace.SETTINGS,
        "Open Provider settings",
        settings_links=_fields(
            "online_lookup_enabled",
            "acoustid_enabled",
            "acoustid_credential_ref",
            "musicbrainz_enabled",
            "discogs_search_enabled",
            "provider_requests_per_second",
            "musicbrainz_requests_per_second",
            "musicbrainz_mirror_url",
            "musicbrainz_mirror_requests_per_second",
            "deezer_enabled",
            "deezer_requests_per_second",
            "itunes_requests_per_second",
            "acoustid_requests_per_second",
            "cache_ttl_days",
            "cache_space_warning_percent",
            "cache_space_danger_percent",
            "musicbrainz_fixed_id_cache_days",
            "featured_artist_policy",
        ),
        action_settings_tab="identification",
    ),
    DocumentationSection(
        "review",
        messages_pages.HEADING_REVIEW.text,
        "review",
        (
            "Compare each current field with its sourced proposal, confidence, provider, "
            "release chronology, original album date, conflicts, and artwork candidates "
            "with retained decoded pixel dimensions."
        ),
        (),
        Workspace.REVIEW,
        "Open Review",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as headings, lists, a table and a callout.
            packaged_diagram("review-states"),
            DocCallout(
                "safety",
                "Approving writes nothing",
                "Approving records a decision; it does not authorize a write. Only Apply writes, "
                "after one confirmation and a verified backup, and Undo in "
                '<a href="doc:activity">Activity</a> restores it.',
            ),
            DocHeading("The Review page", anchor="review/page"),
            bullets(
                "<b>The title row.</b> The state segment with counts (<b>To decide</b>, "
                "<b>Approved</b>, <b>Applied</b>, <b>Kept</b>, <b>Skipped</b>; choose a state "
                "again to see every state; Review opens on To decide, or on every state with "
                "<b>Review opens on</b>), the progress line (<i>37 of 214 decided · about 20 "
                "min · 5 min in bulk</i>, at the two approval paces Home shows) and "
                "<b>Identify more…</b>.",
                "<b>The filters rail.</b> Saved queues (<b>Strong and ready</b>, <b>Needs a "
                "look</b>, <b>Albums that disagree</b>), Issues (<b>Damaged source</b>, "
                "<b>Checked by an older version</b>, <b>Another copy exists</b>, <b>Low "
                "confidence</b>, <b>Held by you</b>), What "
                "changes and Evidence, each with its live count. Filters combine: any entry "
                "within a group, every group across them. Chips above the list mirror them; "
                "<b>✕</b> removes one. Filters with nothing in the list are left out; tick "
                "<b>Show all filters</b> to see them too. " + messages_review.OTHER_LISTS_HELP(),
                "<b>Search.</b> The search box (<code>/</code>) searches the file name and path, "
                "metadata, provider, state, integrity and the proposal explanations.",
                "<b>The proposal list.</b> Title, Artist, Album, Changes, Confidence (the bar "
                "and its word) and Integrity each sort by their header; <b>Columns</b> shows "
                "Evidence, State, File and Provider and remembers your choice.",
                "<b>The selected proposal</b> fills the right column: the Proposal card (what "
                "would change, now and after) with Why this proposal below its header. The "
                "decisions stay at the bottom. Several selected rows show their summary and a "
                "floating bar instead.",
                "<b>The evidence drawer</b> on the right (the match, the statements, the covers "
                "and the track's decisions) stays closed until <code>E</code>, <b>Evidence</b> or "
                "<b>Open the full evidence</b> opens it, or <b>Always show evidence</b> keeps it "
                "open.",
                "<b>Confidence.</b> Recording and Release confidence use compact percentage pie "
                "indicators to the right of Release, Edition, Provider and Source. The numbers and "
                "the screen-reader values remain authoritative.",
                "<b>Playback.</b> Double-click a Review title or file name to play the source "
                "file.",
            ),
            DocHeading("Deciding", anchor="review/deciding"),
            DocText("The decision row at the bottom of the proposal holds these controls."),
            bullets(
                "<b>Approve</b> (<code>A</code>); its menu holds <b>Approve and apply now…</b> "
                "and <b>Approve with my values…</b>;",
                "<b>Keep as is</b> (<code>K</code>), <b>Skip</b> (<code>S</code>) and <b>More</b>;",
                (
                    "<b>More</b>, which holds:",
                    (
                        "the selection's writes: <b>Apply the selected changes…</b>, <b>Rename "
                        "only…</b>, <b>Remove files…</b>;",
                        "<b>Research again</b>, the original-album and filename-conflict "
                        "rechecks, album-cohort analysis and <b>Set aside selected proposals</b>;",
                        "Review as album…, the reviewer decisions, Undo and Activity.",
                    ),
                ),
                "<b>Several rows</b>: a floating bar (<i>5 selected · Approve 5 · Keep 5 as is "
                "· Skip 5 · Review as album… · ✕</i>) and, in the right column, what they share, "
                "how they differ and <b>Approve the 4 that agree</b>.",
            ),
            bullets(
                "<b>Filename-conflict recheck</b> finds Ready proposals whose title or performer "
                "contradicts an explicit <i>Artist - Title</i> file name, then reruns the "
                "cancellable research pipeline without writing media.",
                "<b>Keep unresolved</b> records an honest negative.",
                "Cohort analysis is bounded, evidence-only, and does not alter tags.",
            ),
            DocText("<b>Proposed values.</b>"),
            bullets(
                "Use <b>Keep</b> to preserve the file's exact spelling and punctuation.",
                "Review proposes the most precise date the evidence supports and keeps a fuller "
                "file date that agrees. When dates differ, use <b>Keep</b> to approve the file's "
                "date. Approve all uses the proposed date unless Keep is selected.",
                "A difference waiting for a decision is filled indigo (<b>Ready</b>); an approved "
                "difference is outlined in indigo (<b>Approved</b>) until Apply writes it. A "
                "changed proposed file name takes the same treatment beneath the current path.",
                "When every actual difference is kept, <b>Approve</b> stays available and "
                "records a durable <b>No Changes</b> decision that is restored after a restart.",
                "Approved rows can be approved again when new metadata or artwork is selected.",
                "With the Genre row's <b>Keep</b> unchecked, a current genre that is not "
                "proposed can be kept as an additional genre: turn its chip on. It follows the "
                "proposed genres. Junk genres are never offered.",
                "When nothing needs to change, or every change is kept back with its "
                "<b>Keep</b> box, the button reads <b>Approve as is</b>: the song leaves Review "
                "as Up to date, nothing is written, and research leaves it alone until the file "
                "changes. With several such songs selected it reads <b>Approve N as is</b> and "
                "confirms them one at a time; a song that has something to change by then is "
                "left out and named.",
                "A cover you approve stays with the approval. The State reads <b>Approved · "
                "Cover</b> (or <b>Cover only</b>). Apply writes the approved cover when the "
                "Cover setting and the file allow it. "
                "<b>Undo the decision</b> withdraws "
                "the cover. An approved cover that waits after Apply shows <b>Applied · Cover "
                "waiting</b>. Activity lists waiting covers and offers <b>Write them now</b>.",
                "With <b>Full file backup</b> (the default), you can put back the cover, tags "
                "and file name after a single Apply. "
                "After a restart or after a Bulk Apply that wrote covers, use <b>Undo</b> in "
                "Activity. After Undo the State reads <b>Undone at 14:05 · Cover kept</b>. The "
                "saved cover stays. It is used only if you choose it in a new approval.",
            ),
            DocTable(
                ("Key", "What it does"),
                (
                    ("<code>J</code> / <code>P</code>", "Move to the next or previous proposal."),
                    ("<code>A</code>", "Approve."),
                    (
                        "<code>K</code>",
                        "Keep as is (or the previous proposal: Settings > Identification and "
                        "research > Review > The K key in Review).",
                    ),
                    (
                        "<code>U</code>",
                        "Undo the decision: an approval not written yet, or a skip, waits again.",
                    ),
                    (
                        "<code>S</code>",
                        "Skip: the proposal waits under Skipped; the next one that needs a "
                        "decision is selected.",
                    ),
                    ("<code>E</code>", "Open the evidence."),
                    ("<code>C</code>", "Correct the values."),
                    ("<code>/</code>", "Search the proposal list."),
                    ("<code>Ctrl+Enter</code>", "Apply."),
                ),
                caption=(
                    "These keys work in Review outside text fields. Press <code>?</code> to "
                    "see the shortcuts."
                ),
                stretch=(1, 4),
            ),
            DocHeading("Applying", anchor="review/applying"),
            DocText(
                "Approved changes wait in the one amber bar at the bottom "
                "(<i>3 approved and ready to write</i>) with <b>Review the 3</b> and <b>Apply 3 "
                "changes…</b> on <code>Ctrl+Enter</code>. Follow the write beside the bar or "
                "in Activity."
            ),
            bullets(
                "One confirmation covers the approved files, including moves. "
                "With immediate Apply on, <code>Ctrl+Enter</code> can write without asking. "
                "BeatNeat always asks before removing a date, genre, track or disc number and "
                "keeps a backup of that file.",
                "A Bulk Apply that stops keeps the completed files. When all their backups "
                "are kept, Activity can offer <b>Undo everything this batch wrote…</b>.",
                (
                    "When Apply asks, the window shows",
                    (
                        "problems first (what is left out and why);",
                        "the before and after values. For a large batch, <b>Show every change</b> "
                        "opens the list you can search and page through;",
                        "the steps, folded under <b>How this is done</b>;",
                        "one button named for the action.",
                    ),
                ),
                "A desktop Apply records fresh authority when it runs, unless the approval just "
                "made is unused and unchanged; then that approval is the authority, so Activity "
                "shows one Approved decision. An older ambiguous transaction therefore cannot trap "
                "the new attempt, and remains available in Activity.",
                "Older approvals that left out a preserved current Album, Date or Genre are turned "
                "into explicit values before the Apply preview, which does not change afterwards.",
                "After Apply, Review shows the values actually written at once, clears the former "
                "selection, keeps the view where it was and selects the next remaining row, "
                "instead of following a renamed or re-sorted track to its new position. An Apply "
                "queued behind another write keeps the next track chosen at the click, but keeps "
                "any other track you deliberately select while it runs.",
            ),
            DocHeading("Covers in Review", anchor="review/covers"),
            bullets(
                "Artwork searches show one stage and source timeline with the elapsed time, while "
                "safe previews appear in a gallery of images only, kept in best-first order as "
                "they arrive.",
                "The gallery highlights the exact <b>Proposed</b> cover candidate in indigo and "
                "outlines that selection after approval. When a provider supplies a bounded "
                "thumbnail and a larger source, the gallery shows the source's size apart from the "
                "decoded preview's size, beneath the image.",
                "<b>Approve and apply now</b> records the choices you see, including the chosen "
                "cover. It stops the rest of the artwork search and checks the approved file "
                "before writing. By default it asks when you click, even if Apply must wait for "
                "a conflicting job. A waiting Apply keeps your place in Review. Closing the "
                "window leaves the recorded approvals in Approved.",
                "Reusing the exact album's artwork takes a bounded database lookup instead of a "
                "walk of the whole inventory, so six-figure libraries stay responsive.",
                "Double-click a proposed cover while the search continues: the checked preview "
                "opens at once without cancelling the search, and the full-resolution view is "
                "available when the search finishes.",
                "Double-click the current embedded cover, or focus it and press "
                "<code>Enter</code>, to see the exact image in a fit-to-window viewer without "
                "choosing a replacement.",
                "A new automatic artwork lookup waits while the previous selection's provider "
                "thread closes, then searches every known exact edition of the selected album "
                "group.",
            ),
            DocText(
                "<b>The rest of the album.</b> After the selected track is written, the other "
                "tracks of its artist and album (current or proposed, each verified by its "
                "candidate) get a separate confirmation naming the source, the artist and album "
                "(fixed for this write) and the total number of files. Collection-like, "
                "substituted or release-unproven albums stay with the selected track only."
            ),
            bullets(
                "<b>Yes</b> writes the same verified image bytes to that whole group; <b>No</b> "
                "keeps the write to the selected track.",
                "BeatNeat verifies a backup of each file and records the change in Activity. "
                "File Undo needs the kept backups. An album title alone is never enough.",
            ),
            DocHeading("Every Review control", anchor="review/controls"),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Approve</b> (A) / <b>Approve and apply now…</b>",
                        "Record the decision (it writes nothing), or approve and open the "
                        "confirmation at once.",
                    ),
                    (
                        "<b>Apply 3 changes…</b> (the apply bar, Ctrl+Enter)",
                        "Write the approved changes as one batch. By default, Apply asks first.",
                    ),
                    (
                        "<b>Keep as is</b> (K)",
                        messages_review.KEPT_HELP(),
                    ),
                    (
                        "<b>Skip</b> (S)",
                        "Go to the next proposal that needs a decision; the skipped one waits "
                        "under Skipped.",
                    ),
                    (
                        "<b>Undo the decision</b> (U)",
                        "An approval not written yet waits for a decision again; nothing is "
                        "written.",
                    ),
                    (
                        "<b>Approve with my values…</b> (C)",
                        "When research never offered the right release, approve your own "
                        "title, artist, album, album artist, date, genre or composer for one "
                        "track with a required evidence note. Untouched fields keep the file's "
                        "values; Apply writes the approval as usual.",
                    ),
                    (
                        "<b>More</b>",
                        "Apply the selected changes…, Rename only…, Remove files…, Review as "
                        "album…, Research again, Analyze the album group, Recheck the selected "
                        "albums, Recheck all original albums, Recheck filename conflicts and Set "
                        "aside selected proposals.",
                    ),
                    (
                        "<b>Find Cover Art / Follow Best / View Full Resolution / Embed Selected "
                        "Artwork</b>",
                        "Search artwork, keep the best-ranked cover selected, inspect "
                        "it, and embed it after confirmation.",
                    ),
                    (
                        "<b>Search MusicBrainz / Search Discogs / Open Provider Source</b>",
                        "Open bounded searches or the allowlisted source in the browser.",
                    ),
                    (
                        "<b>Undo Last Tag/Path Change / Undo Last Artwork Change / Undo Last Bulk "
                        "Apply</b>",
                        "Restore the latest verified transaction.",
                    ),
                    (
                        "<b>Evidence</b> (E) / <b>Hide review queue</b>",
                        "Open or close the evidence drawer; collapse the queue.",
                    ),
                    (
                        "<b>Why this proposal</b>",
                        "Click the title or press Space or Enter while it has focus. When "
                        "collapsed, Song match and Album choice appear if they fit. "
                        "Settings controls how the pane starts.",
                    ),
                    (
                        "<b>Check Wikidata release</b>",
                        "Under Why this proposal, get linked release evidence when the proposal "
                        "has a title and performer and lacks a MusicBrainz release. The "
                        "statement and its cited sources open in your browser.",
                    ),
                ),
                stretch=(2, 4),
            ),
        ),
        settings_links=_fields(
            "original_album_policy",
            "featured_artist_policy",
            "featured_artist_join_style",
            "naming_template",
            "filename_max_characters",
            "filename_max_utf8_bytes",
            "path_length_limit",
            "over_long_paths",
            "album_change_track_numbers",
            "apply_changes_immediately",
            "review_evidence_drawer",
            "review_why_pane_start",
            "wikidata_release_corroboration_enabled",
            "review_row_hover",
            "review_k_key",
            "review_start_state",
            "review_album_mode",
        ),
    ),
    # 0.7.71 (part C): reviewer decisions in the desktop.
    DocumentationSection(
        "reviewer-decisions",
        messages_pages.HEADING_REVIEWER_DECISIONS.text,
        "review",
        (
            "Record what you decided about a track so that it holds: it follows the track through "
            "renames, survives new research and leads Full Auto. Nothing is written to the files."
        ),
        (
            "Reviewer decision, under the candidate picker in Evidence, shows the selected "
            "tracks' open decisions with their status in words (Active, Fits, Written, Pending, "
            "No longer fits, Stale with its reason). Record Decision (also More > "
            "Reviewer Decision) records one for the selected track or tracks; each dialog lists "
            "the tracks it is recorded for and requires a note saying why.",
            "Review's Decisions section lists every decision, stale first (with the active ones "
            "that no longer fit, before a reconcile records them), filtered by kind and "
            "status. Select one to read its note, events, the track's current path, the path it "
            "was decided at and its former paths. Open track (or Enter) selects the track in "
            "Proposals, or shows it in Library when it is no longer in Review. Revoke… withdraws "
            "a decision with a reason; Reconcile… records the decisions that no longer fit as "
            "stale and makes fitting candidate and values decisions the tracks' approvals.",
            "A decision is not recorded while a background task processes the track. A keep is "
            "refused when the file changed since its scan. Automation clients can record, list, "
            "revoke and reconcile the same decisions.",
        ),
        Workspace.REVIEW,
        "Open Review",
        blocks=(
            DocTable(
                ("Decision", "What it does"),
                (
                    (
                        "<b>Keep Current Tags…</b>",
                        "The tags are right: the Review row is closed, new research does not "
                        "reopen it while the kept title, album and year fit, and Full Auto leaves "
                        "the track.",
                    ),
                    ("<b>Hold…</b>", "Never write the track automatically."),
                    (
                        "<b>Reject This Release…</b>",
                        "Never propose or approve automatically a candidate of the chosen "
                        "candidate's MusicBrainz release; a pending approval of it is withdrawn.",
                    ),
                    (
                        "<b>Choose This Candidate's Release…</b>",
                        "The MusicBrainz release (not the candidate id, which research renews) "
                        "and the checked Keep current fields become the track's approval, now "
                        "and after later research. Apply or Full Auto writes it.",
                    ),
                    (
                        "<b>My Values…</b>",
                        "One track: your edited values become its approval now and later, "
                        "optionally with the candidate's MusicBrainz release.",
                    ),
                    (
                        "<b>Cover…</b>",
                        "The reviewed cover: keep the current one, an image file or an image URL "
                        "with its cover code. Full Auto can write it, or use Write a cover.",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocCallout(
                "safety",
                "A stale decision no longer decides its track",
                "When the audio or the kept tags change, research no longer offers the chosen "
                "release or an Undo removed the written values, the decision no longer fits. "
                "Reconcile records it stale; Full Auto then follows Settings > Automation > Full "
                "Auto > Stale decisions: by default the track takes Full Auto's ordinary route "
                "and the decision is reported stale; the other choices flag it for attention or "
                "hold the track, nothing written, until you revoke the decision or record a new "
                "one. A decision never re-applies an undone write.",
            ),
        ),
        settings_links=_fields(
            "reviewer_decisions_in_full_auto",
            "reviewer_decision_stale_route",
            "reviewer_decision_pending_attention",
            "reviewer_decision_covers_in_full_auto",
            "reviewer_decisions_close_research",
        ),
    ),
    DocumentationSection(
        "plex",
        messages_pages.HEADING_PLEX.text,
        "settings",
        (
            "Compare current media metadata with Plex and selectively synchronize exact tracks "
            "without changing Plex's library-wide metadata-agent policy."
        ),
        (),
        Workspace.SETTINGS,
        "Open Plex settings",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as headings and lists.
            DocHeading("Connecting to Plex", anchor="plex/connect"),
            bullets(
                "Open Settings &gt; Plex and media servers &gt; Connection, enable Plex, enter "
                "the local server URL, and use Test &amp; Discover. BeatNeat discovers music "
                "libraries and maps the reachable Windows music root to the Plex-host-local "
                "library root, trying the root you entered, the default location and the saved "
                "library roots with the folders above them.",
                "On a QNAP NAS, for example, D:\\Music maps to /share/Music.",
                "Store a Plex token behind keyring:beatneat/plex. The token is sent only in the "
                "Plex request header and is never exported, logged, or returned by automation.",
                "Plex comparison and synchronization never run without a stored token.",
            ),
            DocHeading("Synchronizing tracks", anchor="plex/sync"),
            bullets(
                "Manual is the default update mode. Sync Plex stays disabled until the complete "
                "saved configuration passes Test &amp; Discover.",
                "Saving the settings keeps only a non-reversible digest of that tested setup, so "
                "readiness survives restart without persisting a token or duplicate configuration "
                "values. Replacing the token or editing a connection field in the desktop, MCP, "
                "API, or CLI invalidates the proof, and every Sync still performs a live "
                "server/token preflight.",
                "Its adjacent Plex Setup indicator explains the missing requirement and opens these"
                " settings. The When media is blank setting preserves an existing Plex value by "
                "default, can flag it for review, or can explicitly clear only supported Album/Date"
                " fields.",
                "Empty Title/Artist and artwork deletion are never automated. After a successful "
                "test, select Library tracks and choose Sync Plex, or choose saved Scan Scope roots"
                " and use Sync Plex Folder.",
                "One operation pages up to 100,000 current tracks instead of inheriting the visible"
                " table page. The preview opens a sortable comparison table with File, Field, MP3 "
                "Track, and Plex Database columns for every differing value, plus synchronized and "
                "not-in-Plex counts and every exact root that will be scanned.",
                "Confirming locks changed Title, track Artist, and Date fields, and reparents Album"
                " Artist and Album together through Plex's supported hierarchy edit, and compares "
                "present artwork by a perceptual content fingerprint rather than presence alone. A "
                "changed cover uploads the current bounded embedded image directly to the exact "
                "track's Plex album parent.",
                "When Album Artist/Album changes re-parent the track, BeatNeat waits for bounded"
                " metadata convergence, reloads the current album parent, and then uploads covers "
                "in a separate parallel phase. Album siblings are collapsed to one highest-"
                "resolution readable cover per current Plex album parent, preventing duplicate "
                "parallel uploads.",
                "Remote artwork comparison fingerprints persist in the bounded non-secret cache for"
                " reuse after restart. The metadata-agent refresh is retained only as a fallback "
                "when no readable front cover is available.",
                "After verified Artist changes, one deduplicated Artist-level Refresh Metadata "
                "request pulls biography and background facts without invoking Match/Fix Match; "
                "exact track fields are re-read and restored if the asynchronous agent drifts. A "
                "specific track Artist takes precedence over a generic Various Artist(s) Album "
                "Artist, preventing compilation credits from preserving the wrong Plex group.",
                "Uploads over Plex's 10 MB ceiling are safely reduced first. Direct updates work "
                "whether Prefer local metadata is enabled or disabled.",
            ),
            DocHeading("How tracks are matched", anchor="plex/match"),
            bullets(
                "Selections of any supported size use 64-path waves and eight bounded parallel "
                "physical-file index reads. Repeated comparisons cache path/rating-key identities "
                "for 30 days but always fetch fresh Plex metadata for those IDs; stale identities "
                "fall back to path discovery.",
                "Every request explicitly includes each nested Media/Part/file value. Each "
                "candidate must match the configured server path exactly or by one unambiguous QNAP"
                " root alias.",
                "Unresolved small scopes retain title and paged fallbacks; larger batches use "
                "2,000-track pages. An exact spelling always wins, and a match that differs only by"
                " letter case or punctuation is refused when the Plex item's own path is another "
                "file still in the folder, so a renamed copy never updates its original's Plex "
                "item; such cached identities are dropped.",
                "A track one complete lookup did not find is then probed by its exact path only for"
                " 10 minutes, or until BeatNeat requests a Plex scan, instead of paging the "
                "whole catalog on every comparison.",
            ),
            DocHeading("Cancelling, automatic mode and reuse", anchor="plex/automatic"),
            bullets(
                "While comparison or synchronization is active, Cancel Plex Sync stops at the next "
                "bounded network checkpoint. A cancelled preview sends no synchronization request.",
                "During execution, requests already accepted by Plex may still finish; the "
                "foreground notice reports those counts and Activity records the cancellation. The "
                "Activity strip streams the current stage, completed/total work, and a stage-"
                "specific ETA while up to eight path-stable updates run beside one monitored scan "
                "per shallow root.",
                f"{messages_pages.CONTENT_PREPARE()} · {messages_pages.CONTENT_PREPARE_NOTE()}",
                "Automatic mode is opt-in. After a verified metadata or artwork Apply, it runs the "
                "same exact preview and selective synchronization.",
                "Multi-file results are coalesced into one job so path changes cause one root scan "
                "instead of one scan per file. A Plex failure never rolls back a successful MP3 "
                "transaction; it is recorded separately in Activity for retry.",
                "A still-current confirmed preview is reused after exact source and settings "
                "revalidation so execution does not download the catalog twice. Rejected writes "
                "fail immediately; final verification refetches only pending metadata paths.",
                "Prefer local metadata may not be exposed reliably by Plex. BeatNeat does not "
                "change that library-wide preference.",
                "Existing Plex-only metadata remains visible in comparison, while tracks changed by"
                " BeatNeat are synchronized selectively from the current file. API, MCP, and CLI"
                " execution results expose the same ordered stage, elapsed-time, rate, and ETA "
                "events.",
            ),
            DocHeading("Retries and Full Auto", anchor="plex/full-auto"),
            bullets(
                "Temporary provider failures use a persisted exponential retry schedule beginning "
                "near 30 seconds and capped at six hours. Full Auto reports the next retry rather "
                "than repeating a provider request immediately.",
                "Actionable specific artist/title rows and missing album, date, genre, or artwork "
                "fields are prioritized; score and reason are visible through the same MCP, API, "
                "and CLI due queue.",
                "Current integrity evidence is reused only when exact source size and modified time"
                " still match and the saved audit version is current. Full Auto reports new and "
                "reused audit work plus separate preparation, decision/write, and Plex durations.",
                "Plex path identities persist for 30 days without caching credentials or metadata; "
                "each hit is refreshed live by rating key. Automatic rename synchronization scans "
                "only affected source and target folders while independent path-stable updates "
                "continue.",
                "Residual metadata re-parenting is retried once serially after that lane settles. "
                "Artwork bytes still download concurrently, while bounded headless perceptual "
                "hashing uses Pillow and never invokes Qt image decoding.",
                "In Full Auto, an exact repair-first Plex lane overlaps read-only preparation. It "
                "runs in write-ordered chunks of whole albums, at most three at a time, and each "
                "track waits only for its own chunk before it is decided, so no track is written "
                "while its own repair runs and tracks outside the lane never wait.",
                "Unchanged tracks already converged by that lane are not sent through a duplicate "
                "final update; changed and renamed tracks are verified again.",
            ),
            DocHeading("Every Plex control", anchor="plex/controls"),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Change…</b>",
                        "Save the Plex token to Windows credential "
                        "storage (keyring:beatneat/plex).",
                    ),
                    (
                        "<b>Test &amp; Discover</b>",
                        "Verify the server and token, list music "
                        "libraries, and record a digest of the tested setup.",
                    ),
                    (
                        "<b>Sync Plex / Sync Plex Folder</b>",
                        "Preview and synchronize the selected "
                        "tracks or every track under saved roots.",
                    ),
                    (
                        "<b>Update Plex</b>",
                        "Send the ticked tracks after one confirmation. Plex "
                        "scans the folders of tracks that it does not list yet.",
                    ),
                    ("<b>Cancel Plex Sync</b>", "End at the next bounded network checkpoint."),
                ),
                stretch=(2, 4),
            ),
            DocDiagram(
                "plex-sync",
                "Plex synchronization",
                "Exact-path comparison, preview, update and lock, cover upload, verification, "
                "and a scan of only the affected folders.",
            ),
            # 0.7.43: folder-level album art in mixed-album folders.
            DocHeading("Folder artwork in mixed-album folders", "artwork", "folder-art"),
            DocText(
                "Plex shows a folder's Folder.jpg (or cover, front, album, albumart, poster, "
                "thumb, "
                "default) and Windows Media Player's AlbumArtSmall.jpg and AlbumArt_{GUID} images "
                "as the poster of <b>every</b> album with tracks in that folder. In a folder of "
                "one "
                "album that is right; in a folder of many albums one album's cover becomes every "
                "album's poster. Library &gt; <b>Folder Artwork</b> audits folders (read-only), "
                "quarantines the images of mixed-album folders after a preview and a confirmation "
                "(the recovery folder by default), repairs the Plex posters and undoes "
                "the quarantine. Single-album folders, "
                "the configured intake folders and their subfolders (the manual lane), and "
                "audio files are never changed by Quarantine."
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Audit / Audit Library</b>",
                        "List folders with folder art, their class, images, albums, tracks and "
                        "albums without an embedded cover. Nothing changes.",
                    ),
                    (
                        f"<b>{msg.FOLDER_ART_SHARED_MOVE()}</b>",
                        msg.FOLDER_ART_RECOVER_ONE_TIP(),
                    ),
                    (
                        "<b>Repair Plex posters…</b>",
                        "Upload each album's embedded cover and verify it, or refresh an album "
                        "whose tracks embed none so Plex drops the folder image; albums left "
                        "without a poster are listed as needing a cover.",
                    ),
                    (
                        f"<b>{msg.FOLDER_ART_RECOVER_BACK()}</b>",
                        "Restore the images with their exact bytes and attributes; an occupied "
                        "name is refused and its recovery copy kept.",
                    ),
                ),
                stretch=(2, 4),
            ),
            DocCallout(
                "info",
                "Reported, never automatic",
                "The Plex comparison reports a poster that is such a folder image as a "
                "folder-art override (with or without an embedded cover); Full Auto "
                "and Plex Sync name written or synchronized tracks in these folders and point to "
                "Folder Artwork. Nothing is quarantined automatically.",
            ),
            # 0.7.44: Plex artists that list the same album more than once.
            DocHeading("Duplicate albums under one artist", "duplicates", "duplicate-albums"),
            DocText(
                "Plex's scanner assumes one album per folder, so the same album held in several "
                "folders (copies from other collections, a disc per folder, a stray track in a "
                "compilation folder) shows as several albums under one artist, even when every "
                "tag agrees; tags that disagree (album artist, title spelling, year) split it "
                "further. Tools &gt; Plex and players &gt; <b>Duplicate albums</b> audits the "
                "Plex library "
                "(read-only), groups album containers by album artist and title (case, dashes, "
                "quotes, punctuation and disc suffixes such as CD1 or Disc 2 do not count; "
                "edition words such as Deluxe, Live, Mono or Remaster do), names why Plex keeps "
                "them apart and proposes a primary album, or the reason a group must stay "
                "separate. It then merges confirmed groups through Plex's own merge command and "
                "verifies the result. Media files are never changed."
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Audit / Load more</b>",
                        "List a page of groups (all, or the artists you type): the cause, the "
                        "number of albums and tracks, the proposal and the tags that differ. "
                        "Selecting a group shows its albums, folders, formats, Plex matches and "
                        "tag disagreements. Nothing changes.",
                    ),
                    (
                        "<b>Preview / Apply…</b>",
                        "Re-read the checked groups that can be consolidated, "
                        "bind every album and track, and confirm; each group is journaled, its "
                        "duplicates are merged into the primary, and the result is verified: one "
                        "album remains, holding every track, with the artist and title unchanged.",
                    ),
                    (
                        "<b>More &gt; Show earlier merges</b>",
                        "List the recorded merges with each album that was merged into which.",
                    ),
                    (
                        "<b>More &gt; Various Artists splits</b>",
                        "Show them: read every Plex track (read-only) and list the Various "
                        "Artists albums Plex files under their track artists, one same-named "
                        "album per artist. Repair them: a pilot (whole folder albums, up to 50 "
                        "tracks) or all, planned, confirmed once, then filed under Various Artists "
                        "through Plex Sync, each track journaled.",
                    ),
                ),
                stretch=(2, 4),
            ),
            DocText(
                "<b>Various Artists albums stay together.</b> A file whose album artist is "
                "Various Artists (in any language), or empty with the compilation flag set, "
                "belongs to a Various Artists album: every Plex Sync files it under Various "
                "Artists and merges the folder's album containers and the empty ones the tracks "
                "left (Settings &gt; Plex and media servers &gt; Plex check: <b>Plex check: "
                "Various Artists albums</b>). An album an older sync filed under each track's "
                "own artist (Plex showed it once per artist) is reported by the Plex check as "
                "a Various Artists split, and Duplicate albums' Repair Various Artists splits "
                "repairs the "
                "library. A soundtrack credited to its composer stays the composer's album."
            ),
            DocTable(
                ("Primary and keep-separate rules", "Meaning"),
                (
                    (
                        "Primary",
                        "The album Plex matched to its online agent first, then the one with the "
                        "most tracks, then the oldest (lowest rating key).",
                    ),
                    (
                        "Different Plex releases",
                        "Plex matched the albums to different agent albums (two different "
                        "&quot;Greatest Hits&quot;): never merged.",
                    ),
                    (
                        "Different album artists, editions or release groups",
                        "Most files of one album name another album artist (not an alias); or "
                        "the titles name different editions, or the files carry different "
                        "MusicBrainz release groups, and no common Plex match proves them one "
                        "album: never merged.",
                    ),
                    (
                        "Years, Various Artists, no title",
                        "Years more than a year apart or a Various Artists title need a common "
                        "Plex match or MusicBrainz release group; Plex's [Unknown Album] is never "
                        "merged.",
                    ),
                ),
                stretch=(2, 4),
            ),
            DocCallout(
                "warning",
                "No automatic Undo; make the tags agree",
                "Plex documents Split Apart only for movies, shows and artists, so a merged album "
                "cannot be split back reliably: the journal keeps every original album and track "
                "for review. Tracks keep their play counts, ratings and playlist entries; the "
                "duplicate albums' own ratings and edits are not carried over. A merge lasts while "
                "the files stay unchanged, but a new folder with the same album becomes a new "
                "album again. The durable fix is to make the tags agree (album artist, title "
                "spelling, year, MusicBrainz release group): each group lists its disagreements "
                "and the files a later tag write would change.",
            ),
            # 0.7.62: Plex artist items the tags disagree with.
            DocHeading("Plex artist items", "sync", "plex-artists"),
            DocText(
                "Plex lists tracks under artist items by their album-artist tag, and its online "
                "agent can then rename an item (it titled the only Jay-Z item with its own "
                "styling while every file is tagged Jay-Z) or file another act's songs under "
                "one. Library &gt; <b>Plex Artists</b> compares every artist item with its "
                "tracks' tags (read-only) and the artist-name spelling BeatNeat uses (your "
                "override first): <b>Title differs</b> (another spelling or credit of the same "
                "artist), <b>Another act's tracks</b>, <b>Several acts</b>, <b>Duplicate "
                "items</b> (two items for one artist: merge them first) and items that agree. "
                "Each item names how its title relates to its tracks' artist and the repair it "
                "gets, or why it is not repaired here (a MusicBrainz alias or a damaged tag is "
                "the tags' problem; Various Artists is never renamed)."
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Audit / Load more</b>",
                        "Read Plex's artists and tracks and list a page of items (those that "
                        "disagree with their tags, the repairable ones, one class, or every "
                        "item); the title box narrows the listed items. The Selected row tab "
                        "shows an item's artists, the agent match and the planned repair. "
                        "Nothing changes.",
                    ),
                    (
                        "<b>Preview / Apply…</b>",
                        "Read the checked repairable items again, up to 256, and confirm. The "
                        "title is set to the canonical spelling and locked so the agent keeps it; "
                        "an agent match that names another act is removed first; tracks of other "
                        "acts are re-filed by their tags (in Plex only). Each "
                        "item is journaled and checked by reading Plex again; a change since the "
                        "preview refuses.",
                    ),
                    (
                        "<b>Undo…</b>",
                        "Put back the previous titles, sort titles, locks and agent matches of "
                        "the last repair; re-filed tracks stay where their tags file them.",
                    ),
                    (
                        "<b>More &gt; Merge duplicate items…</b>",
                        "Merge the duplicate items of the checked mergeable artists into one, "
                        "after one confirmation. The item kept is the online agent's match "
                        "titled with the artist's spelling when there is one; the others' albums "
                        "and tracks move under it (tracks keep their play counts, ratings and "
                        "playlist entries) and, when its title is another spelling, the "
                        "artist's spelling is set and locked. Refused when the artist's "
                        "spelling is undecided, the items are matched to two different online "
                        "artists, an item also holds other artists' tracks, or (setting) its "
                        "tracks are tagged with another spelling. Verified by reading Plex "
                        "again; a merge is not undone by BeatNeat (the journal keeps every "
                        "merged item for a manual reversal).",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocText(
                "Plex shows no sort title when it equals the title, so a repair sets the sort "
                "title together with the title and checks it the way Plex reports it. An item "
                "an older version retitled without its sort title can keep sorting under its "
                "previous name (such as Benny Goodman under 'Arthur Clough/Brunswick Qt.'); such "
                "items are listed as repairable again."
            ),
            DocHeading("From an M3U file to Plex", "sync", "plex/m3u"),
            DocText(
                "In <b>Tools &gt; Plex and players &gt; Playlists</b>, choose <b>From M3U file</b> "
                "or drop a local .m3u or .m3u8 file on the page. Use a new playlist name. "
                "Preview checks exact paths, paths relative to the file and known moves. "
                "It keeps the first occurrence of each song in file order and explains every "
                "skipped line. If a song is new, wait for Plex to scan it and preview again."
            ),
            DocText(
                "Choose <b>Show only skipped lines</b> to check every omission. When some "
                "songs are missing, tick the box to create the playlist with the songs found, "
                "then confirm <b>Create playlist</b>. The file, songs and other playlists "
                "stay unchanged. In <b>Change "
                "history</b>, Undo can remove even a partly created playlist if its details "
                "and songs still match what BeatNeat verified."
            ),
            DocText(
                "If creation stops, check Plex before starting another change. "
                "In <b>Change history</b>, select the unfinished change. If you already "
                "removed the playlist in Plex, Undo checks that it is gone and closes the "
                "change. To leave a playlist as it is, choose <b>Keep the list and close "
                "this change</b> and confirm. You cannot undo it here afterwards. This "
                "choice also applies to unfinished changes made with a recipe."
            ),
            DocText(PLEX_PLAYLISTS_LONG_HELP()),
            # 0.7.45: a moved file's playlist entries follow it to its successor.
            DocHeading("Playlist entries follow moved files", "sync", "playlist-carry"),
            DocText(
                "A Plex playlist entry points at one Plex item, and Plex makes a new item "
                "whenever a file's path changes. When a write renames a file, a lossless "
                "conversion replaces it, or a duplicate copy is removed, Plex's next scan "
                "deletes the old item and its playlist entries disappear. Plex keeps an entry "
                "only when another copy has the same online match, which it then plays instead. "
                "With Settings &gt; Plex and media servers &gt; Sync &gt; <b>Playlists</b> on "
                "(the default), BeatNeat records the static playlist entries of every file "
                "about to move, once per operation, before the first file moves. As soon as the "
                "successor is in Plex, its item takes each entry's place: right away for a kept "
                "duplicate Plex already knows, otherwise during the Plex synchronization that "
                "finds the new file."
            ),
            DocTable(
                ("Operation", "Successor"),
                (
                    (
                        "Apply, Bulk Apply, Full Auto, Rename",
                        "The renamed or moved file; an in-place write keeps its Plex item.",
                    ),
                    ("Artist Names unify", "The file renamed to the canonical spelling."),
                    ("Convert to FLAC (originals replaced)", "The FLAC."),
                    (
                        "Duplicate removal, Auto-deduplicate",
                        "The kept copy (the group's best copy unless one is named).",
                    ),
                    (
                        "Library Delete",
                        "The file named in successor_paths; without one the entry waits until "
                        "a successor is named.",
                    ),
                    ("Undo of a rename or write", "The restored original path."),
                ),
                stretch=(2, 4),
            ),
            DocCallout(
                "info",
                msg.PLAYLIST_PLACES.text,
                msg.PLAYLIST_PLACES_HELP.text + " "
                "A playlist that already holds the successor keeps its first entry. An entry "
                "Plex already relinked to another copy of the song is kept as it is. Smart "
                "playlists are rules and are never changed, and media files are never touched. "
                + _AUTOMATION
                + ": list the playlist entries waiting for Plex or for a successor; "
                "preview and carry out a playlist carry to retry them, name a successor or "
                "dismiss them; save a playlist snapshot to keep every playlist in a report.",
            ),
            # 0.7.46: one exact spelling per artist.
            DocHeading("One spelling per artist", "library", "artist-names"),
            DocText(
                "Plex compares album-artist names exactly, so one band can show as several "
                "artists: &quot;AC/DC&quot; and the same name written with a look-alike slash an "
                "older tagger used in filenames, &quot;Blink-182&quot; and &quot;blink-182&quot;, "
                "&quot;Eagles&quot; and &quot;The Eagles&quot;, &quot;Missy Elliott feat. Da "
                "Brat&quot;. Library &gt; <b>Artist Names</b> groups the spellings into artists "
                "(look-alikes, case, dashes, quotes, &quot;The&quot;, &quot;&amp;&quot;/&quot;and"
                "&quot; and spacing do not count; Plex's agent match, MusicBrainz research and "
                "the MusicBrainz alias graph are evidence) and gives every artist one exact "
                "spelling: your choice, else the title of Plex's matched artist, else "
                "MusicBrainz's name, else the spelling most files use. "
                + msg.ARTIST_NAMES_HELP_CHOICE.text
            ),
            DocTable(
                ("Class", "What happens"),
                (
                    (
                        "Auto",
                        "Spellings that differ only in look-alikes, case, dashes, quotes, "
                        "&quot;The&quot;, &quot;&amp;&quot;/&quot;and&quot; or spacing: written as "
                        "the canonical spelling, no research needed.",
                    ),
                    (
                        "Featured credit",
                        "&quot;X feat. Y&quot;, &quot;X ft. Y&quot;, &quot;X with Y&quot;: the "
                        "album artist becomes X; the track artist follows the featured-artist "
                        "setting.",
                    ),
                    (
                        "Review",
                        "Aliases and typos MusicBrainz proves (BTO, a former name), diacritics, "
                        "&quot;X &amp; His Orchestra&quot;: changed only when you tick <b>Include "
                        "review variants</b> for selected artists.",
                    ),
                    (
                        "Needs a decision",
                        "Two Plex matches, or MusicBrainz names the artist differently: choose "
                        "the spelling (<b>Use This Spelling</b>).",
                    ),
                    (
                        "Keep separate",
                        "Other artists (different MusicBrainz artists or Plex matches, a band "
                        "Plex or MusicBrainz knows on its own): never changed or merged.",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Audit / Load more</b>",
                        "List the artists spelled more than one way (filter by class, find by "
                        "any spelling). Selecting one shows its spellings, variants, sources and "
                        "Plex artists. Nothing changes.",
                    ),
                    (
                        "<b>Use This Spelling / Remove My Choice</b>",
                        "Choose an artist's canonical spelling (a spelling of the same artist), "
                        "or remove your choice.",
                    ),
                    (
                        "<b>Preview Unify…</b>",
                        "Read the selected (or all listed) artists' files again, show the "
                        "changes and renames, and confirm: only the artist and album-artist tags "
                        "are written (verified backups), files are renamed by your template, "
                        "Plex is synchronized and duplicate Plex artists whose tracks all carry "
                        "the canonical spelling are merged into it. Up to 256 files per "
                        "confirmation. The Plex sync also restores the date and cover Plex drops "
                        "when it re-adds a renamed file (Settings &gt; Plex and media servers "
                        "&gt; Sync &gt; Artist-name unification), finds the renamed files among "
                        "the items Plex created instead of searching for each, and waits while "
                        "Plex is still indexing them; the result shows the time of each step. A "
                        "file whose write would need a name or path the file system refuses is "
                        "listed as not writable (path) in the preview instead of failing the "
                        "batch, a failed file shows what the file system answered, and a damaged "
                        "tag frame no reader understands is written back exactly.",
                    ),
                    (
                        "<b>Undo Last Unify / Journal</b>",
                        "Restore the last unification's files from their backups; list "
                        "unifications, merges and your choices.",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocCallout(
                "info",
                "Writes converge afterwards",
                "Once an artist's spelling is recorded, approvals and Full Auto write it instead "
                "of a variant (a locked artist stays). A Plex artist merge has no automatic Undo: "
                "Split Apart in Plex Web reverses it, and the journal keeps every merged artist's "
                "albums and tracks.",
            ),
            # 0.7.50: the MusicBrainz release identity of the files BeatNeat wrote.
            DocHeading("MusicBrainz release ids of written files", "library", "release-ids"),
            DocText(
                "Taggers such as MusicBrainz Picard store in a file the release it came from: the "
                "release and release-group ids, the release track, the album artist, the release "
                "type, status and country, the barcode and the catalog number. Plex, Picard and "
                "the Duplicate Albums rules trust them. Every write that sets the "
                "album writes them too: the MusicBrainz release research chose (and removes the "
                "former release's edition ids), or, when the album changes without a MusicBrainz "
                "release (reviewer values, Apple, Deezer or Discogs), it removes the former "
                "release's ids and keeps the recording id. A write that keeps the album leaves "
                "them alone. Files written by older versions could keep a compilation's ids after "
                "a move to the original album; Library &gt; <b>Release IDs</b> finds and repairs "
                "them."
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Audit / Load more</b>",
                        "Read the identifiers of a page of the files BeatNeat wrote (all, or "
                        "below a folder) and list each file whose identifiers disagree with the "
                        "album that was written: <i>Write the chosen release</i>, <i>Remove the "
                        "former release</i>, or <i>Unverified</i> when nothing tells which album "
                        "the file's release is. Selecting a file shows its current and planned "
                        "identifiers and the evidence. Nothing changes.",
                    ),
                    (
                        "<b>Preview Repair…</b>",
                        "Re-read the selected (or all listed) files and confirm: only the "
                        "MusicBrainz identifiers are written (verified backups, every other tag, "
                        "the audio and the file name stay); a file that fails is left out and "
                        "the rest are written. Unverified files are included only with "
                        "<b>Include unverified files</b>. Up to 256 files per confirmation.",
                    ),
                    (
                        "<b>Undo last repair</b>",
                        "Restore the files of the last repair from their backups.",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocCallout(
                "info",
                "Then merge the albums the old ids kept apart",
                "The repair lists the Plex duplicate-album groups of the repaired files that the "
                "Duplicate Albums rules now merge (the old ids named another release group). "
                "Merge them in Tools &gt; Plex and players &gt; Duplicate albums. A Plex sync "
                "never merges albums it "
                "did not create.",
            ),
            # 0.7.55: credits earlier writes dropped or joined.
            DocHeading("Credits earlier writes dropped", "library", "credits"),
            DocText(
                "Writes of older versions could drop or join credits they did not manage: "
                "engineer, mix and arranger credits beside a producer, several producers or "
                "labels collapsed into one value, and several values of a tag (ISRCs, catalog "
                "numbers, comments such as iTunes' sound-check value) joined with “/”. Library "
                "&gt; <b>Credits</b> compares each written file with evidence of its original "
                "(the write's recorded tags, a kept backup, or a byte-identical copy elsewhere "
                "in the library) and writes back exactly what was lost. Only what the writer can "
                "store and read back exactly is planned; anything else is listed as not "
                "repaired, with what it means and what you can do. It also writes back genres an "
                "old save joined into one value (the first is the file's genre), long joined "
                "comments and the ID3v1 comment an old save emptied (Settings &gt; Backups and "
                "recovery &gt; Writes &gt; Restore joined genres, Restore ID3v1 comments)."
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Audit / Load more</b>",
                        "Read a page of the files BeatNeat wrote, filtered by status (Credits "
                        "lost by default; the folder field narrows the listed rows) and show each "
                        "file's evidence, the changes it would get and what is not repaired. "
                        "Nothing changes.",
                    ),
                    (
                        "<b>Preview Repair…</b>",
                        "Re-read the selected (or all listed repairable) files, up to 256, and "
                        "confirm. The preview rehearses each tag write in memory (Settings &gt; "
                        "Backups and recovery &gt; Writes &gt; Rehearse tag writes), so a file "
                        "whose write would fail is refused here (<i>not writable staging, "
                        "predicted</i>). Only the lost credits are written, with verified "
                        "backups; a file that fails, and every file planned with the same "
                        "refused value, is left out and the rest are written.",
                    ),
                    (
                        "<b>Undo</b>",
                        "Restore the files of the last repair from their backups (Full file "
                        "backup strategy).",
                    ),
                ),
                stretch=(2, 5),
            ),
            # 0.7.61: duplicate copies of one recording.
            DocHeading("Duplicate copies of one recording", "library", "duplicate-copies"),
            DocText(
                "Library &gt; <b>Duplicates</b> finds the copies of one recording and keeps the "
                "best one. Files are grouped only with proof: identical audio (the same file, or "
                "the same audio under other tags), the same stored acoustic fingerprint, or the "
                "same MusicBrainz recording a reviewer approved, with title, artist and duration "
                "agreeing. Other versions (live, remix, edit, remaster, explicit or clean, mono or "
                "stereo), longer or shorter cuts and two tracks of one album are kept separate. "
                "The copy kept has the best audio (lossless, then the higher bit rate, then the "
                "integrity check); a file made from a lossy one counts as that file. When the "
                "audio is equal, the copy whose most specific listed "
                "folder comes first in the location priority (for example Albums, then other "
                "folders, then Device Backups; by default no folder is preferred), then "
                "the copy whose folder fits its tags (its album's folder below its "
                "artist's, its album's, its artist's folder) before one in a scrambled iPod "
                "folder such as F05 or in another album's folder, then the copy with reviewed "
                "tags, then the file without a copy marker. Each group says why its copy is "
                "kept."
            ),
            DocText(
                "<b>Whole albums are kept together.</b> A folder holding every track of "
                "an album, with one album tag and at least the minimum number of tracks, "
                "is a whole album. Retain full albums keeps its copy of a song even if a "
                "loose copy sounds better. If two whole albums overlap only partly, keep "
                "both. A losing album can be removed only when the kept album has a "
                "proven copy of every track. A copy in a sync tool's version or backup "
                "folder ranks last among copies of equal audio and location. The details "
                "name each copy's album or say it is loose, and explain the decision. "
                "Find <b>Retain full albums</b> in Settings &gt; Duplicates."
            ),
            DocText(
                "<b>More files than one batch.</b> Duplicate removal plans can split "
                "oversized batches along whole albums. With the default Duplicates: "
                "groups across batches choice, the planner holds groups whose albums land "
                "in different batches. You can instead let each batch decide the copies "
                "it holds. The preview lists the counts before confirmation."
            ),
            DocText(
                "<b>The audio quality decides.</b> Within each format class, the detailed "
                "model compares file errors, completeness, transcode signs, resolution, "
                "bit rate, encoding, level and fingerprint agreement. The details show "
                "each copy's quality and why it ranks where it does. Use <b>Analyse the "
                "audio</b> to measure copies. For an unchanged file, those measurements "
                "can be reused. Use <b>Past removals</b> to compare earlier removals "
                "again. The audio quality and analysis settings are under Settings &gt; "
                "Duplicates &gt; Audio quality. "
            ),
            DocText(
                "<b>Playlists follow the copy you prefer.</b> When copies are removed, "
                "their Plex playlist entries point to a retained copy. The default is the "
                "best retained lossless copy. Choose another under Settings &gt; "
                "Duplicates &gt; Ratings, plays and playlists &gt; <b>Duplicate copies: "
                "playlist target</b>. <b>Duplicates &gt; More &gt; Repair "
                "playlists...</b> finds entries earlier removals left pointing at removed "
                "copies. It previews every edit and keeps an Undo record for the "
                "confirmed changes."
            ),
            DocText(
                "<b>Stars, plays and collections follow the kept copy.</b> A removal can "
                "carry Plex ratings, plays, collections, labels and user-edited moods and "
                "genres, plus file ratings and play counts. The removal journals the "
                "transfer for Undo. By default the kept copy's rating stays, plays are "
                "added and a group stays if its user data cannot be carried. The options "
                "are in Settings &gt; Duplicates &gt; Ratings, plays and playlists. To "
                "bring back user data lost in earlier removals, find and restore it from "
                "a Plex database backup."
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Compare copies / Next page</b> (Duplicates)",
                        "Compare the full library and page through the saved groups. Select a "
                        "group to see each copy and the evidence behind the ranking.",
                    ),
                    (
                        "<b>Preview / Remove copies…</b>",
                        "Re-audit the checked removable groups, up to 256, and confirm. An "
                        "unreviewed kept copy first gets the removed copy's reviewed tags "
                        "(verified backup, Undo), except a compilation album "
                        "(Various Artists, a compilation release, a DJ, promo or compilation "
                        "series such as Promo Only): that carry is held back and the summary "
                        "counts it. The other copies go to the previewed destination, usually "
                        "the recovery folder. Their "
                        "Plex playlist entries follow the kept copy and Plex is synchronized. A "
                        "damaged kept copy, a changed file, a playlist the carry cannot follow or "
                        "copies on different albums refuse their group.",
                    ),
                    (
                        "<b>Restore…</b>",
                        "Restore the last removal's copies from the recovery folder and undo its "
                        "tag carries (Recycle Bin copies are restored from the Recycle Bin).",
                    ),
                    (
                        "<b>More &gt; Repair playlists…</b>",
                        "List the Plex playlist entries that still point to removed copies, "
                        "each with the retained copy it goes to (listed in Results), then "
                        "after confirmation change the playlists (the position kept, no second "
                        "copy), journaled; the results name the run to undo.",
                    ),
                    (
                        "<b>More &gt; Show broken albums</b>",
                        (
                            "View whole albums earlier removals broke, each removed copy's "
                            "Undo receipt and current state, and the copy it was removed for. "
                            "The report lists broken albums, albums that are whole again and "
                            "albums intentionally removed whole. Only the latest removal of "
                            "each track counts."
                        ),
                    ),
                ),
                stretch=(2, 5),
            ),
        ),
        settings_links=_fields(
            "rehearse_tag_writes",
            "path_length_limit",
            "isolate_failure_class",
            "credits_restore_genres",
            "credits_restore_id3v1_comment",
            "comment_frames_restore_trailer",
            "duplicate_copies_location_priority",
            "duplicate_copies_quality_order",
            "duplicate_copies_duration_tolerance_seconds",
            "duplicate_copies_required_proof",
            "duplicate_copies_carry_metadata",
            "duplicate_copies_carry_skip_compilations",
            "duplicate_copies_max_hashed_gb",
            "duplicate_copies_album_scope",
            "duplicate_copies_prefer_fitting_folders",
            "duplicate_copies_rank_sync_backups_last",
            "duplicate_copies_playlist_target",
            # 0.7.98 part A: a removed duplicate's user data.
            "duplicate_copies_carry_user_data",
            "duplicate_copies_user_data_target",
            "duplicate_copies_user_data_rating",
            "duplicate_copies_user_data_play_counts",
            "duplicate_copies_user_data_tags",
            "duplicate_copies_user_data_file_frames",
            "duplicate_copies_keep_whole_albums",
            "duplicate_copies_whole_album_min_tracks",
            "duplicate_reaudit_skip_tie_break_swaps",
            "duplicate_reaudit_skip_truncated_frame_only",
            "artist_name_canonical_source",
            "artist_name_preferred_spellings",
            "plex_artist_repair_lock_titles",
            "plex_artist_repair_unmatch_contradicting",
            "plex_artist_repair_refile_tracks",
            "plex_artist_repair_joint_credits",
            "plex_artist_merge_require_canonical_tags",
            "plex_artist_merge_agent_match_canonical",
            "plex_artist_merge_multi_match_spelling",
            "plex_various_artists_after_sync",
            "plex_various_artists_tag_authority",
            "plex_various_artists_split_repair_scope",
            "plex_various_artists_convention_albums",
            "featured_artist_policy",
            "plex_enabled",
            "plex_server_url",
            "plex_credential_ref",
            "plex_library_key",
            "plex_windows_root",
            "plex_server_root",
            "plex_sync_mode",
            "plex_refresh_metadata",
            "plex_empty_field_policy",
            "plex_playlist_carry",
            "plex_rename_user_data_carry",
            "plex_read_retry_attempts",
            "plex_read_retry_seconds",
            "artist_unify_plex_sync_all_fields",
            "plex_scan_progress_wait_seconds",
            "plex_scan_wait_max_seconds",
            "plex_scan_end_on_activity",
            "plex_scan_parent_min_siblings",
            "plex_scan_parent_max_subfolders",
            "artwork_plex_source_enabled",
            "automation_token_file_enabled",
            "automation_playback_token_enabled",
            "automation_client_retry_seconds",
            "desktop_takeover_idle_seconds",
            "desktop_takeover_wait_minutes",
            "restart_drained_server_on_close",
            "server_job_on_window_close",
        ),
        action_settings_tab="plex",
    ),
    # 0.8.63: JRiver Media Center (phase 1, "Keep up with moves") beside Jellyfin, Emby,
    # Navidrome and Lidarr.
    DocumentationSection(
        "media-servers",
        messages_pages.HEADING_MEDIA_SERVERS.text,
        "settings",
        (
            "BeatNeat keeps JRiver Media Center and Kodi up to date when it renames, moves "
            "or rewrites files, and tells Jellyfin, Emby and Navidrome what changed."
        ),
        (),
        Workspace.SETTINGS,
        "Open media server settings",
        blocks=(
            DocHeading("What each program gets", anchor="media-servers/what"),
            bullets(
                msg.SERVERS_HELP_OVERVIEW.text,
                "<b>JRiver Media Center</b>: a moved or renamed file's entry is pointed at the "
                "new file name, so its rating, plays, last-played time and playlist places stay. "
                "When a write changed a file's tags, JRiver reads that one file again (never "
                "its folder), and BeatNeat puts back JRiver's own rating and every other "
                "value the write didn't set. JRiver's own Auto-Import can still replace a rating "
                "BeatNeat set.",
                "<b>Kodi</b>: BeatNeat scans the changed folders and gives a moved file's new "
                "song its rating, plays and last-played time back. Refresh cached covers for "
                "replacements. Scan the folder for a new album picture.",
                "<b>Jellyfin</b> and <b>Emby</b> get the exact changed paths; <b>Navidrome</b> a "
                "scan of the changed folders; <b>Lidarr</b> a read-only check of its tag writing.",
                "Each program is off until you turn it on, and its connection stays on this "
                "computer.",
            ),
            DocHeading("Set up JRiver Media Center", anchor="media-servers/jriver-setup"),
            steps(
                "In JRiver, open Tools &gt; Options &gt; Media Network and turn on <b>Use Media "
                "Network to share this library</b>. Add a user just for BeatNeat with full "
                "access, and leave the read-only <b>Everyone</b> access off.",
                "Update JRiver MC 34 to its newest build: BeatNeat needs its \"don't touch the "
                'file" option.',
                "In JRiver's Auto-Import, set <b>Fix broken links</b> to No for the folders "
                "BeatNeat manages. Keep watching and <b>Update for external changes</b> on.",
                "In BeatNeat, open Settings &gt; Plex and media servers &gt; Other media "
                "servers. Turn on <b>JRiver Media Center</b>, enter the address (on this "
                "computer: http://127.0.0.1:52199) and the Media Network user, then store its "
                "password with <b>Change…</b>.",
                "Choose <b>Folders…</b> and pair each BeatNeat folder with the same folder as "
                "JRiver sees it, or use <b>Test</b>: it suggests a mapping from a few files "
                "JRiver names.",
                "Save, then choose <b>Check JRiver</b>. It reports JRiver's version, the fields "
                "JRiver saves in file tags, the Everyone access, broken links and the date of "
                "JRiver's newest library backup.",
            ),
            DocCallout(
                "warning",
                "JRiver can write tags into your files",
                'JRiver\'s "Update tags when file info changes" is on by default, and each field '
                'has "Save in file tags". When JRiver saves Genre or another field BeatNeat '
                'manages, an edit in JRiver rewrites your files. Take those fields out of "Save '
                "in file tags\", or turn the option off. BeatNeat's own changes never make "
                "JRiver write tags.",
            ),
            DocHeading(
                "Removed duplicate copies in JRiver", anchor="media-servers/jriver-removed-copies"
            ),
            bullets(
                "When a duplicate removal moves a copy to the recovery folder or the Recycle Bin, "
                "its JRiver rating, plays and last-played time go to the kept copy's entry, by "
                "your <b>Duplicate copies: user data</b> choices (Off sends nothing). The removal "
                "never reads JRiver: its confirmation only says so, and the changes join the "
                "waiting changes, so <b>Send waiting changes…</b> shows them first.",
                "When a copy's history can't be carried, Home's JRiver row names the files as a "
                "Needs you notice: a warning, the removal itself went ahead.",
                "With <b>JRiver: History to carry</b> set to <b>Also my own JRiver fields</b>, the "
                "fields named in <b>JRiver: My own fields</b> go too, only into fields the kept "
                "entry leaves empty. A field JRiver saves in file tags is never written.",
                "The removed copy's old entry stays in JRiver unless you set <b>JRiver: Old "
                "entries of removed copies</b> to Remove. Then, once the history is carried and "
                "read back, it is removed from JRiver's library by its key and without a delete "
                "mode, so no file is touched. It stays while a static playlist holds it, while "
                "its file is at its old name, when the copy went to the Recycle Bin, or when it "
                "changed in JRiver since the preview.",
                "Removing old entries is verified on JRiver MC 34.0.71 (the entry only, never "
                "the file). <b>On another build it waits until that build is verified</b> on a "
                "real install: until then the preview lists that step as waiting.",
                "Undo gives the kept copy its own history back. An old entry comes back once you "
                "restore the copy to its folder: JRiver reads it again and gets its history. "
                "While the copy is still in recovery, the kept copy keeps what it was given.",
                "Restoring a removed copy from Duplicates gives the kept copy back exactly what "
                "was carried, so no play counts twice: the carried plays come off (plays since "
                "stay), and its rating, last played and own fields go back wherever it still "
                "holds the carried value. Its places in static playlists go back too, at the "
                "same positions, where a playlist still holds exactly what the removal left. "
                "What can't be reversed cleanly stays, and the preview says why.",
            ),
            DocHeading("JRiver playlists", anchor="media-servers/jriver-playlists"),
            bullets(
                "A removed copy's places in JRiver's static playlists go to the kept copy at the "
                "same positions, before its old entry can go. Where a playlist holds the kept "
                "copy already, the place goes: no playlist gets a second copy.",
                "For past removals, open <b>Tools &gt; Plex and players &gt; Media servers &gt; "
                "JRiver</b>: Check lists "
                "each place and the Smartlists, Repair runs in Activity with Pause, Continue and "
                "Cancel, and Undo the repair… rebuilds each playlist exactly. Check looks at the "
                "removals since the last repair; choose All past removals to check older ones.",
                "Each playlist is read again first; one changed in JRiver since the preview is "
                "refused. Its full order is journaled, so Undo rebuilds it exactly.",
                "Smartlists are rules: they are listed and never read or edited. Smartlist rules "
                "aren't read; check rules that name a folder yourself.",
                "Playlist edits are verified on JRiver MC 34.0.71: the exact order and the "
                "playlist's ID are kept. <b>On another build they wait until that build is "
                "verified</b> on a real install: until then the preview shows what would change "
                "and nothing is sent.",
            ),
            DocHeading("Set up Kodi", anchor="media-servers/kodi-setup"),
            steps(
                "Kodi can run as a normal install or in portable mode (started with -p, keeping "
                "its settings beside the program). Either works; BeatNeat only talks to its "
                "web server.",
                "In Kodi, open Settings &gt; Services &gt; Control and turn on <b>Allow remote "
                "control via HTTP</b>. Keep <b>Require authentication</b> on and give Kodi a "
                "user and password just for BeatNeat. The port is 8080 unless you change it.",
                "Leave <b>Allow remote control from applications on other systems</b> off "
                "unless another program needs it: that port has no password, and BeatNeat "
                "never uses it.",
                "In Kodi's Settings &gt; Media &gt; Music, keep <b>Update library on startup</b> "
                "off. BeatNeat asks Kodi to scan right after its own changes; a scan at "
                "start-up can drop a moved song's history first.",
                "In BeatNeat, open Settings &gt; Plex and media servers &gt; Other media "
                "servers. In the <b>Kodi</b> row choose <b>Add device…</b>, name it, turn on "
                "<b>Enabled</b>, enter its address (such as http://192.168.1.30:8080) and the "
                "web-server user, then store its password with <b>Change…</b>.",
                "Choose <b>Folders…</b> and pair each BeatNeat folder with the folder as "
                "Kodi names it, such as smb://nas/Music/ on a TV box, or use <b>Test</b>: it "
                "suggests a mapping from a few songs Kodi names.",
                "To keep Kodi's saved playlists up to date too, enter its music playlist folder "
                "in <b>Playlist folder</b> (see Kodi's playlist files below).",
                "Save, then choose <b>Check Kodi</b>. It reports the version, Kodi's start-up "
                "scan and remote-control settings, unreachable music sources, songs whose files "
                "are gone, library files Kodi lacks, and whether the playlist folder is set, "
                "reachable and has playlists.",
            ),
            DocHeading("What Kodi gets", anchor="media-servers/kodi"),
            bullets(
                "Kodi can't point a song at a moved file: its next scan makes a new song with "
                "no history. So the preview journals the old song's rating and plays, "
                "BeatNeat scans the new folder (and the old one, with <b>Kodi: Scan the folders "
                "moved files left</b>), and gives the new song its rating, plays and last "
                "played back.",
                "Ratings go to Kodi's <b>user rating</b>, your own. One star equals two points; "
                "an odd value rounds to the nearest star, a half up, wherever BeatNeat shows "
                "stars. The new song's own rating from its tags wins; plays are added.",
                msg.KODI_HELP_SCAN.text,
                "For a replaced picture, use <b>Kodi: Refresh cached covers</b>. For a new "
                "picture, choose <b>More &gt; Scan saved folders in Kodi</b> after saving "
                "in <b>Tools &gt; Plex and players &gt; Media servers &gt; Kodi &gt; Album "
                "covers</b>, or use Kodi's "
                "<b>Update library</b>.",
                "Several devices on one MySQL or MariaDB library are recognised. Scans and "
                "history go through the first device in Settings only, so plays are never added "
                "twice; each device still gets its own cover refresh.",
                "When Duplicates removes a copy, its Kodi rating, plays and last played go to "
                "the copy you keep, as <b>Duplicate copies: user data</b> says. Kodi can't "
                "remove one song, so the removed copy's song stays until <b>Clean "
                "library</b> removes it. A Duplicates restore gives back exactly what the kept "
                "copy received; Kodi can't clear a last-played time, so a kept copy that had "
                "none keeps the carried one.",
                "Kodi keeps one song for two files with the same tags, at whichever path it "
                "scanned last. Copies that share one song share one history, so nothing is "
                "carried between them and plays are never counted twice.",
            ),
            DocHeading("Kodi's playlist files", anchor="media-servers/kodi-playlists"),
            bullets(
                "Kodi's remote control never changes a saved playlist, so BeatNeat edits "
                "Kodi's playlist files instead, as it edits the ones in your library folders "
                "(<b>Update playlist files when BeatNeat moves or removes files</b>).",
                "Set the device's <b>Playlist folder</b>: for Kodi on Windows "
                "%APPDATA%\\Kodi\\userdata\\playlists\\music (the Microsoft Store build keeps it "
                "under its package's LocalCache\\Roaming\\Kodi folder), for a LibreELEC box its "
                "shared Userdata folder.",
                "Renames, moves, conversions and duplicate removals then rewrite Kodi's .m3u and "
                ".m3u8 entries too, in Kodi's own form (such as smb://nas/Music/...), with the "
                "same preview, backup and Undo or restore. A removed copy's places go to the copy "
                "you keep.",
                "A playlist with a user name and password in an entry's address is never "
                "changed or copied, and the entry is never shown. <b>Smart playlists</b> are "
                "never edited: the preview names one whose rule names a moved file, so you can "
                "change it in Kodi.",
                "With the folder blank or out of reach, nothing in it is read or written, and "
                "the preview says Kodi's playlist files weren't checked, and why.",
            ),
            DocHeading("Kodi's Clean", anchor="media-servers/kodi-clean"),
            bullets(
                "Kodi's Clean removes every song whose file it can't find, with its history. It "
                "never runs on its own: open <b>Tools &gt; Plex and players &gt; Media servers "
                "&gt; Kodi &gt; Clean "
                "library</b>, choose <b>Check</b>, review the songs it would remove and confirm. "
                "Nothing undoes a Clean.",
                msg.KODI_HELP_RENAMES.text.format(update=f"<b>{msg.KODI_HELP_UPDATE.text}</b>"),
                "It is refused, with the reason, while a mapped folder is not reachable here, "
                "while a Kodi music source looks missing from this computer (its folder isn't "
                "reachable here, or none of its songs is on disk), while Kodi's own library no "
                "longer knows a music source that has songs, or while Kodi lists songs "
                "outside your mapped folders. Kodi 22 doesn't let BeatNeat look into its "
                "folders, so what this computer sees decides.",
                "Just before it is sent everything is checked again and the songs' ratings and "
                "plays are journaled. Kodi can't put removed songs back, so it has no Undo.",
            ),
            DocHeading("When changes are sent", anchor="media-servers/sending"),
            bullets(
                "<b>JRiver: Update mode</b> is <b>On request</b> until the check on a real JRiver "
                'install passes: Home shows "JRiver: N changes waiting", and <b>Send waiting '
                "changes…</b> shows the exact preview (each file, field, value now and new value) "
                "before it sends them.",
                "<b>With each Apply</b> sends them right after each verified write. A "
                "Duplicates removal never waits: its changes join the waiting list and go with "
                "the next send.",
                "<b>Kodi: Update mode</b> works the same way, and one preview covers JRiver and "
                "every Kodi device.",
                "Just before each change BeatNeat reads the entry again. If it changed since "
                "the preview it is refused; otherwise its values are backed up and read back, the "
                "change is sent, and the entry is read back. Undo restores what it held, unless "
                "you changed it in JRiver since.",
                "When JRiver is closed, the file write still happens and JRiver's changes wait. "
                "They are sent at the next write, on Test, or by the hourly retry.",
                "A long send, the Check and the copy of ratings and plays have Pause, Continue "
                "and Cancel, a percentage and a time left in Activity. A send JRiver cuts off "
                "(it doesn't answer, or refuses the sign-in) pauses and says why; Continue in "
                "Activity, on Home or in Send waiting changes finishes it.",
            ),
            DocHeading("Versions and certificates", anchor="media-servers/versions"),
            bullets(
                'MC 34 from the build with the "don\'t touch the file" option, MC 35 and MC 36 '
                "are tested. A newer version is read and checked, and its changes wait. An older "
                "build gets no entry changes: only a file it doesn't list yet is imported, and "
                "its other lines are reported.",
                "For HTTPS with JRiver's own certificate, <b>Test</b> shows its fingerprint, "
                "subject, dates and names, and offers <b>Trust this certificate</b>. If it ever "
                "changes or expires, nothing is sent until you trust the new one. Plain HTTP stays "
                "available on your own network.",
            ),
        ),
        settings_links=_fields(
            "media_server_jriver",
            "jriver_update_mode",
            "jriver_moved_files",
            "jriver_history_to_carry",
            "jriver_own_fields",
            "jriver_old_entries",
            "media_server_kodi",
            "kodi_update_mode",
            "kodi_scan_old_folders",
            "kodi_carry_history",
            "kodi_rating_field",
            "kodi_clean",
            "kodi_refresh_covers",
            "media_server_history_copy",
            "media_server_request_pace",
            "media_server_trusted_certificates",
            "media_server_jellyfin",
            "media_server_emby",
            "media_server_navidrome",
            "media_server_lidarr",
        ),
        action_settings_tab="plex",
    ),
    DocumentationSection(
        "deep-research",
        messages_pages.HEADING_DEEP_RESEARCH.text,
        "research",
        (
            "Resolve multiple fingerprinted tracks from filename and current-tag clues when "
            "ordinary fingerprint identification remains unresolved."
        ),
        (),
        Workspace.RESEARCH,
        "Open Research",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as headings and lists.
            DocHeading("Running Deep Research", anchor="deep-research/run"),
            DocTable(
                ("Research workspace control", "What it does"),
                (
                    (
                        "<b>Choose Tracks in Library</b>",
                        "Return to Library to select fingerprinted tracks.",
                    ),
                    (
                        "<b>Research selected tracks</b>",
                        "Search fingerprint and structured release "
                        "evidence, then create Review proposals.",
                    ),
                    (
                        "<b>Deep research unresolved tracks</b>",
                        "Search filename and tag cues with "
                        "duration and version checks for tracks that stayed unresolved.",
                    ),
                ),
                stretch=(2, 4),
            ),
            bullets(
                "Select up to 256 Library rows and choose Deep research. Online lookup and "
                "MusicBrainz must be enabled, but no AcoustID API key is required.",
                "Every provider attempt is durable, progress includes file/stage/ETA, and Pause, "
                "Continue and Cancel preserve completed tracks. Results remain sourced "
                "Review proposals; filenames without a reliable artist-title cue remain unresolved "
                "and nothing is written.",
                "A 180-second total budget and 45-second provider-progress watchdog turn a stalled "
                "track into a retryable failure while retaining evidence.",
                messages_pages.GUIDE_TOGETHER.text,
                messages_pages.GUIDE_QUEUE.text,
                "Fingerprint and identification stages process up to three tracks concurrently; "
                "Deep Research and artwork stages process up to six. All lanes share the same "
                "provider limits and contiguous restart checkpoints.",
                "Review and verified Apply may continue beside background processing. Only exact "
                "tracks currently being read are temporarily protected, and completed states "
                "refresh across visible lists in real time.",
                "Library and Review do not stop at 500 tracks. Inventory fetches 500-row database "
                "pages while scrolling and loads the complete current filter for Select All; Review"
                " loads its complete queue through bounded pages so thousands of proposals remain "
                "visible and selectable.",
            ),
            DocHeading("How it searches", anchor="deep-research/search"),
            DocDiagram(
                "deep-research",
                "Deep Research candidate ranking",
                "Reuse identical audio, search with relaxed queries, open the best eight "
                "recordings, consult catalogs, then score, rank, and mark each candidate.",
            ),
            bullets(
                "Queries are progressively relaxed across at most 25 search hits, then fully enrich"
                " the top eight ranked recording candidates. The Candidate picker appends only the "
                "values that differ between choices—such as album, date, edition, provider, release"
                " identity, or confidence—and its tooltip exposes the full comparison.",
                "Candidate titles, artists, known edit/remix/version labels, and expected "
                "MusicBrainz duration are compared with the local fingerprint duration before full "
                "original-release chronology is loaded.",
                "When artist, title, filename, provider score, duration, and an existing credible "
                "album all agree strongly, relaxed title-only identity searches stop early and the "
                "remaining budget goes directly to original-release chronology. MusicBrainz artist "
                "IDs retain credited, canonical, sort, and explicit alias names for exact Plex "
                "comparison across that artist's recordings.",
                "An explicit Artist - Title filename is searched before embedded tags because those"
                " tags may be stale. Ordinary identification cannot mark a conflicting fingerprint "
                "candidate Ready regardless of raw provider confidence.",
                "A duration difference over 12 seconds or 8% also blocks the ordinary result unless"
                " a known version is declared.",
                "Filename artists and parenthesized years are fallible cues. Structured album "
                "research compares the canonical identity with independently resolved filename "
                "artist/title evidence.",
                "A shared title and close duration cannot replace an explicit performer; "
                "unsupported cross-artist results are discarded, while aliases normalize as "
                "agreement. Title conflicts are rejected.",
                "Only after every bounded recording and structured-web path is exhausted may an "
                "explicit Artist - Title filename support a last-resort proposal, and only when "
                "structured evidence also identifies an original album. Library and Review label it"
                " Filename only or Filename + duration; the Evidence shows exact duration "
                "agreement, mismatch, or an unavailable reference.",
                "Retryable outages do not trigger this fallback, and its confidence never bypasses "
                "human Review.",
            ),
            DocHeading("Proposals that need a recheck", anchor="deep-research/recheck"),
            bullets(
                "Review shows File name disagrees when the proposal contradicts an explicit "
                "Artist - Title file name. The warning row"
                " and operator guidance lead to Research again, and conservative Approve All skips "
                "them.",
                "A single exact approval remains available for a deliberately verified exception.",
                "An older persisted collection proposal, missing album, or Deep Research result "
                "without the current proof marker is labelled Album Recheck Needed. Approve and "
                "Approve and apply now stay available for an explicit user choice; More / Recheck "
                "Selected Albums runs optional cancellable research without replacing the primary "
                "control.",
                "CLI, API, and MCP return an album-recheck recommendation after explicit approval "
                "and expose exact-path Deep Research or a queue-wide recheck. "
                "Releases "
                "credited to an unrelated artist are rejected as original-album evidence.",
            ),
            DocHeading("Original albums and their dates", anchor="deep-research/original"),
            bullets(
                "A high-confidence recording linked only to compilations does not end the search. "
                "Deep Research continues through artist-constrained and title-only alternatives, "
                "refreshes older limited chronology caches, and rejects collection-titled "
                "structured web results.",
                "Collection signals include Best Of/anthology language, Billboard or other chart "
                "brands, numbered Hits/Classics sets, explicit year ranges, and decade-plus-genre "
                "series. The search continues until it finds a non-compilation artist album or "
                "exhausts MusicBrainz and structured Wikidata original-album evidence.",
                "If both are exhausted, the track remains unresolved rather than offering a "
                "collection as its original album.",
                "The original album's first-release date is proposed with the album. MusicBrainz "
                "chronology is preferred, structured Wikidata publication evidence fills a missing "
                "date, and an unproven date is never invented.",
                "The accuracy engine then checks research's answer against the song's other "
                "MusicBrainz recordings (the ones the file's fingerprint names and the search's "
                "matching hits; cached ones are free, at most four are requested). It keeps the "
                "file's own version (a live take, remix, re-recording or recording of another "
                "length is another version; an edit still takes its parent album) and ranks their "
                "releases with the same album-choice rules.",
                "The earliest qualifying release leads when research's first proposal is later or "
                "missing, carries a release flag (postdating, much later, catalog-only, bonus, hits"
                " collection, remake) or is another version, and the fingerprint and tags overrule "
                "a file name that names another song; every such lead is marked and waits for "
                "Review. Settings holds a setting for each choice.",
                "Two kinds of evidence follow the engine. With the Discogs catalog on, Discogs "
                "release data (a master's sides and year, its main release's format, label and "
                "catalog number) propose the pre-1965 single, LP or 78 MusicBrainz lacks; "
                "MusicBrainz's own release as early only gains the Discogs evidence.",
                "When the artist tag names the song's composer, research proposes the performer the"
                " fingerprint's recording credits and moves the composer to the composer field. "
                "Both wait for Review unless a setting lets Full Auto write them.",
            ),
            DocHeading("The album-choice rules by default", anchor="deep-research/rules"),
            bullets(
                "The album-choice rules are settings in Settings &gt; Albums and releases (the "
                "cover rules in Settings &gt; Covers and art); each setting's information "
                "explains its rule with an example.",
                "By default, these rules decide which release a song takes: a song only on a bonus "
                "or deluxe edition takes that edition with its date (for Review); a song only on a "
                "later album's foreign edition takes that edition; a B-side first sold on a special"
                " edition's bonus disc takes that edition; a take released only on a hits "
                "collection's bonus disc takes that edition and disc; the act's album edition that "
                "added a soundtrack song; the act's own country's edition.",
                "A single and a soundtrack of the same day give the single, and of the same month "
                "the soundtrack; a single and a hits collection or VA compilation the dates cannot "
                "order give the single; the act's album years after a single keeps the single.",
                "Promotional pressings never count; an EP or budget LP of earlier releases is a "
                "compilation, and a later hits compilation is never settled by an agreement.",
                "An act's debut LP titled as a best-of, a debut LP of collected singles, an album "
                "before its single, a label showcase credited to a group and a themed album of the "
                "act's earlier themes are the act's album; an act's own demo album counts unless a "
                "later regular album replaces it with the same songs.",
                "A score cue first on a Various Artists song soundtrack keeps it; an archival BBC "
                "recording takes the act's BBC album when it came within a year of the soundtrack.",
                (
                    "Versions:",
                    (
                        "a longer take first released later takes its own first release;",
                        "a remix takes the hits collection it first came out on, and a remix album "
                        "counts as a remix single's later album when a Library copy's fingerprint "
                        "confirms the mix;",
                        "a radio edit takes the act's collection that added the track in a later "
                        "edition;",
                        "a new mix keeps its own date;",
                        "the original the tag year or a chart folder dates leads over a later re-"
                        "recording. On soundtracks, a single shortly before a soundtrack of edits "
                        "takes the full version;",
                        "a soundtrack edit takes its full take's B-side single and a long version "
                        "its first release (both for Review);",
                        "a soundtrack mix whose fingerprint is close to a Library copy of the album"
                        " version takes the album it is closest to;",
                        "a soundtrack original stays on the soundtrack while a later acoustic or "
                        "live re-recording takes its own album, held when fingerprint and length "
                        "cannot tell them apart.",
                    ),
                ),
                (
                    "Credits:",
                    (
                        "a song the singer's band released is credited to the band on its album "
                        "(for Review), and a member's solo single tagged as the band is credited to"
                        " the soloist (for Review);",
                        "a duet keeps the release's credit order;",
                        "a duet whose primary artist has no album takes the other singer's, then "
                        "the next credited artist's album in credit order;",
                        "a duet both singers released on their albums the same day takes the album "
                        "of the artist its single credits first;",
                        "a single split between two acts keeps each track's own act, and a "
                        "soundtrack of a singer and a composer takes each track's own act;",
                        "the credited name stays and the album artist is the plain name;",
                        "an artist album's album artist is the release's own credit, not a track's "
                        "joint credit.",
                    ),
                ),
                "Charity ensembles, cast albums, concept albums, a studio-cast album, a pop title "
                "song on a composer's film soundtrack (the James Bond songs) and a Various Artists "
                "soundtrack keep album artist Various Artists, while a soundtrack credited only to "
                "Various Artists is its lead act's album.",
                "Classical recordings are credited to the performer, the composer in the composer "
                "tag.",
                (
                    "Dates:",
                    (
                        "MusicBrainz comes first when release dates disagree (the order is a "
                        "setting);",
                        "an uncontradicted full date of MusicBrainz's year is kept;",
                        "a song added on a later main edition takes the original album's date;",
                        "the original LP's year stays when only a later CD is catalogued;",
                        "the year 1970 is a real date (only 1970-01-01 is a placeholder).",
                    ),
                ),
                (
                    "Titles and spellings:",
                    (
                        "another region's written title and a reissue's best-known title are kept;",
                        "a regional album title follows its library twin only when the same "
                        "recording or fingerprint confirms the song;",
                        "a proposal's album title is its release's own, not the release group's;",
                        "the band's preferred spelling (98° for 98 Degrees) wins and is unified "
                        "library-wide;",
                        "album spellings follow the Library's majority;",
                        "a misspelled credit from a file name and typographic dashes take the "
                        "Library's spelling.",
                    ),
                ),
                (
                    "Evidence:",
                    (
                        "a file whose name and tags name two acts, with no fingerprint match, is "
                        "decided by its length against each act's recordings;",
                        "an approved library copy with the file's fingerprint tells which act a "
                        "file is when its name and tags disagree;",
                        "unresolved rows are checked against approved library copies' "
                        "fingerprints;",
                        "approved copies whose fingerprint matches lend their decision (no "
                        "compilation decides, the first artist album wins) and their precise date;",
                        "fingerprints are aligned before they are scored, twins up to 60 seconds;",
                        "a machine-renamed file name gives way to the tags and folder;",
                        "gone files and placeholder values (the approved placeholders audit "
                        "lists them) are never evidence.",
                    ),
                ),
                "An instrumental file name with vocal tags, a file whose AcoustID match names "
                "another act, a likely sound-alike and an unreadable file wait for a listen.",
                "A file whose decoded audio runs far longer than its header is damaged or several "
                "recordings joined: held for a listen and named in Review and "
                "the audit.",
                "A classical excerpt kept only by a VA copy waits for its original recording.",
            ),
            DocHeading("Approved copies and spellings", anchor="deep-research/approved"),
            bullets(
                "Approved copies a later decision contradicts are listed by the approved "
                "contradictions audit and rewritten after "
                "confirmation. The audit "
                "follows the album-choice rules: a copy on a hits compilation never decides, an "
                "artist-album copy is never moved onto a compilation, the first artist album wins, "
                "what the rules cannot order is listed for review with both candidates, and "
                "spellings follow the Library's majority. "
                "The spelling splits audit lists "
                "written files whose album, album artist or artist differs from Plex's only by "
                "spelling, with a confirmed rewrite to Plex's spelling; a credit is never "
                "rewritten.",
                "A Deep Research call researches the rows a provider outage deferred once more "
                "(the deferred research list names them).",
            ),
            DocHeading("Genres, composers and labels"),
            bullets(
                "Structured genre, composer, producer, and record-label claims are retained with "
                "the same provider evidence. Review can apply them to ID3 frames or MP4 atoms; "
                "missing claims preserve the current tag.",
            ),
            DocHeading("Artwork searches", anchor="deep-research/artwork"),
            bullets(
                "Covers come from the album's original country first, and a kept row's cover is "
                "replaced only when it is wrong or missing (Settings &gt; Covers and art).",
                "Artwork searches run exact-release, album-group, local folder/sibling, configured "
                "Plex, Apple, credential-free strictly matched Deezer, and enabled structured "
                "sources together within the saved parallel-source limit. Fanart.tv, TheAudioDB, "
                "and Last.fm are optional exact-album sources. Brave Image Search runs only "
                "after stronger sources are empty and requires manual review by default.",
                "Last.fm covers are off by default. Only the desktop Settings can turn them on. "
                f"{LASTFM_ARTWORK_WARNING} {LASTFM_PERSONAL_USE} "
                f"Read the Last.fm API terms at {LASTFM_API_TERMS_URL}",
                "Provider requests have a 12-second ceiling and share a 55-second deadline, so one "
                "slow source cannot discard safe results already found.",
                "Fewer than three structured covers widens the search through known album editions "
                "and exact linked catalogs instead of stopping on one mediocre image. Safe previews"
                " validate concurrently under the same worker, byte, and 10-second transport "
                "limits.",
                "Changing Review tracks cancels queued provider and preview work immediately. If an"
                " already-running provider ignores cancellation, its bounded request is detached "
                "and its late result is discarded, so it cannot hold the new track's artwork search"
                " open.",
                "If the first wave remains empty and no MusicBrainz group was supplied, a bounded "
                "exact artist/album match resolves a non-collection release group and checks its "
                "Cover Art Archive editions. If those covers also remain empty, an exact "
                "MusicBrainz-to-Discogs release link can supply artwork without keyword scraping.",
                "No credential is required; a stored Discogs personal access token authenticates "
                "the request when present.",
            ),
            DocHeading("Full Auto batches and tranches", anchor="deep-research/batches"),
            bullets(
                "Full Auto batches and tranches: every Full Auto batch and tranche receipt says "
                "where its time went (the preview, recovery checks, transactions, cover downloads, "
                "decisions, Plex during and after the writes, waits). A tranche's pilot gate counts"
                " only write failures (Tranche gate counts) and a job stopped at its gate continues"
                " in place; a clean pilot may go on by itself (Tranche pilot after the gate).",
                "The next batch writes while the earlier batch's Plex work finishes (Full Auto Plex"
                " tail), and a preview reuses the plan's hashes (Full Auto preview reads). A Plex "
                "outage pauses a tranche until Plex answers (Tranche Plex outage).",
                "A storage outage never fails a tranche item: the job waits (Unreachable storage "
                "wait), reads the files again and retries them, or pauses and is resumed when the "
                "storage answers (Runs paused by an outage). A tranche's receipt reports the post-"
                "write audits (Tranche post-write audits), transient failures are retried once "
                "(Tranche retry round), and its Plex re-sync publishes only the fields each row's "
                "write may.",
                "Recovery capacity checks answer from the last walk of the recovery folder plus the"
                " backups allowed since while a background walk refreshes it (Recovery usage "
                "check); near a limit and before a refusal the folder is walked first. A very large"
                " Cover Art Archive original falls back to the pinned rendition (Reviewed covers: "
                "large Cover Art Archive originals) and each cover retry checks the written cover "
                "(Reviewed covers: verify each retry).",
            ),
        ),
        settings_links=_fields(
            "online_lookup_enabled",
            "musicbrainz_enabled",
            "discogs_search_enabled",
            "original_album_policy",
            "featured_artist_policy",
            "artwork_max_parallel_sources",
        ),
    ),
    DocumentationSection(
        "apply",
        messages_pages.HEADING_APPLY.text,
        "review",
        (
            "Apply uses an exact preview, verifies a backup and records the write in Activity. "
            "Full file backup (the default) keeps originals for Undo."
        ),
        (),
        Workspace.REVIEW,
        "Open Review",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as headings, lists and callouts.
            DocHeading("Applying approved changes", anchor="apply/apply"),
            bullets(
                "Tag and path Apply requires a current approved proposal and a backup directory "
                "outside the library scope.",
                messages_review.RUN_HELP(),
                "Right arrows show Scan through Review proposals to Apply approved changes and "
                "Applied. The Applied card shows its file count and opens Review with completed "
                "rows first. Opening pipeline stage 5 outlines the decision row in amber.",
                "The apply bar's <b>Apply</b> (or <b>More &gt; Apply the selected changes…</b>) "
                "authorizes the write; when immediate Apply is off, one confirmation lists every "
                "change first.",
                "The Review comparison shows the current and proposed Album date. Approval "
                "freezes the effective date, and Apply writes it only when the exact manifest "
                "still matches that durable decision.",
                "Original-album research rejects catalogue contexts such as Icon, Playlist, The "
                "Collection and The Singles even when provider type metadata is incomplete. A "
                "short ambiguous title such as Gold requires an exact online primary-album "
                "classification.",
            ),
            DocCallout(
                "safety",
                "Damaged files at Apply",
                "An approved file whose audit found damage is repaired first or skipped, as "
                "Settings &gt; Backups and recovery &gt; Writes &gt; <b>When an approved file is "
                "damaged</b> says. A repair is its own <b>Repair first</b> row in the "
                "confirmation, which always opens for it. In a batch the repairs run one file "
                "at a time with Pause, Continue and Cancel; Cancel writes no tags, and the "
                "files repaired before it stay repaired. If the tag write keeps its backup, "
                "Activity can offer <b>Undo the change and its repair…</b>, tags first. A later "
                "change to the same file that you cannot undo also blocks Undo of the repair.",
            ),
            DocCallout(
                "tip",
                "Apply approved changes immediately",
                "Settings &gt; Backups and recovery &gt; Writes can opt into <b>Apply approved "
                "changes immediately (no confirmation window)</b>. It is off by default. With it "
                "on, Apply and Rename can write or move files without asking. Removing a date, "
                "genre, track or disc number always asks and keeps a backup of that file. "
                "BeatNeat still asks when companion files move, a playlist changes or you need "
                "to make a choice. Automation still requires confirmation IDs.",
            ),
            DocHeading("How a write stays safe", anchor="apply/safety"),
            DocDiagram(
                "write-transaction",
                "Verified write transaction",
                "Authorize, revalidate, check capacity, back up, stage, guard the audio payload, "
                "promote without replacement, verify, commit, then keep or release the backup.",
            ),
            DocText(
                "Metadata and artwork staging uses a guard for each format, so the audio is never "
                "changed:"
            ),
            bullets(
                "MP3 verifies a real MPEG Layer III frame before and after writing;",
                "AAC or ALAC M4A and audio-MP4 require the compressed <code>mdat</code> payload "
                "to remain byte-for-byte exact;",
                "FLAC, Ogg Vorbis, APE, MP2 and WMA compare a digest of their frames, packets or "
                "data object.",
            ),
            bullets(
                "AAC/ADTS stored under an <code>.mp3</code> name and raw AAC without an MP4 "
                "container are refused without promotion; filename-only Rename remains safe "
                "because it does not rewrite media bytes.",
                "Valid unmanaged tags and artwork survive staging. If a damaged legacy ID3 tag "
                "contains a synthetic link-recovery frame with an invalid embedded frame "
                "identifier that cannot be serialized, Apply removes only that invalid recovery "
                "object from the staged copy. Audio-payload and requested-value verification "
                "remain mandatory.",
                "Apply safety checks read and hash network files in the background, with visible "
                "progress.",
            ),
            DocHeading("Renaming", anchor="apply/rename"),
            bullets(
                "Filename-only <b>Rename</b> also lives in stage 5 because it changes filesystem "
                "paths. Select 1-256 Apply proposal rows and use Rename; when no proposal row is "
                "selected, the Library selection is the explicit fallback.",
                "Already-matching tracks and unsafe destination conflicts are skipped without "
                "blocking independent safe changes.",
                "When a standardized Review Apply name is already occupied, the existing "
                "destination is never overwritten. The approved metadata and artwork remain "
                "applicable at the current path, and the preview and completion status name the "
                "skipped rename.",
                "A rename that changes only letter case (for example "
                "<code>artist - title.mp3</code> to <code>Artist - Title.mp3</code>) is applied "
                "after the in-place write through a temporary staging name, so case-insensitive "
                "Windows and SMB volumes still show the new spelling.",
            ),
            DocHeading("Artwork", anchor="apply/artwork"),
            bullets(
                "Artwork embedding requires a selected candidate, but viewing its full-resolution "
                "preview is optional. Double-click the current or proposed cover, or focus it and "
                "press <code>Enter</code>, to open the fit-and-zoom viewer.",
                "Artwork lookup shows one graphical stage, source, candidate-count and duration "
                "panel.",
                "<b>Cancel Artwork Search</b> stops after the active bounded provider request, "
                "and interactive discovery stops automatically after 90 seconds. Safe previews "
                "already found remain available; candidates with no safely decoded rendition are "
                "omitted.",
                "A same-row refresh preserves the search. A different selection reports "
                "<i>Selection Changed</i>, a deadline reports <i>Time Limit Reached</i>, and only "
                "the explicit control reports <i>Cancelled</i>.",
                "Matching-album writes publish each member's Started, Completed or Failed file "
                "operation in Activity and retain an individual transaction receipt in its "
                "journal.",
                "For direct cover writes in Review, <b>Confirm before replacing embedded "
                "artwork</b> is off by default. Writing linked album images always asks and "
                "keeps a backup. File Undo needs the kept backups.",
            ),
            DocHeading("Undo and backups", anchor="apply/undo"),
            bullets(
                "Undo checks the transaction record and exact file identity. When all the backups "
                "are kept, Bulk Undo restores them in reverse order, even after a restart.",
                "<b>Backup strategy</b> decides what BeatNeat keeps for Undo. <i>Full file "
                "backup</i> (the default) keeps each verified original until manual cleanup. "
                "<i>Database history only</i> still creates and verifies a temporary backup for "
                "crash safety. It usually releases the copy after the write and library update. "
                "BeatNeat saves the old tags and covers first and checks that they can restore "
                "the exact file. If it cannot prove that, it keeps the whole original. "
                "Changes to the sound always keep the whole original for Undo.",
            ),
            DocCallout(
                "warning",
                "Leave the journal and the backups alone",
                "Never manually edit the transaction database or remove backup operation folders "
                "while Undo or recovery may still be required.",
            ),
            DocHeading("Freeing recovery space", anchor="apply/space"),
            bullets(
                "Safety settings can preview old transaction backups eligible for manual cleanup. "
                "Recovery-required and Undo-eligible evidence stays protected; deletion needs a "
                "separate detailed confirmation and never runs automatically.",
                "<b>Free recovery space…</b> previews the backups of changes older than an age, at "
                "most 10,000 changes at a time, oldest first: only backups Undo no longer needs by "
                "default, or, chosen on each run, also the Undo backups of older changes, which "
                "can then no longer be undone. A local folder's backups go to the Recycle Bin; on "
                "a network share the NAS may keep them in its own recycle bin until it is emptied.",
                (
                    "<b>Clear all backups</b> first previews exact terminal transaction "
                    "directories.",
                    (
                        "Local Windows backups can go to the Recycle Bin; permanent deletion "
                        "carries an explicit non-recoverable confirmation.",
                        "Active and recovery-required evidence stays protected.",
                        "Settings streams visible per-file progress, and every started clear "
                        "receives one terminal result in Activity.",
                        "Large journals count one latest state per transaction, not every "
                        "historical event.",
                    ),
                ),
            ),
            DocHeading("Recovery limits and the database size", anchor="apply/limits"),
            bullets(
                "Safety shows the total backup files, bytes and disk-free percentage. File-count "
                "and storage limits are both on by default, at 3,000 files and 5 GiB; a separate "
                "warning defaults to 5% free space. Every write preview reports the projected "
                "usage.",
                (
                    "Safety also proposes a recovery limit sized to the recovery volume: "
                    "<i>Proposed: N GiB</i>, based on the free space on the volume and keeping the "
                    "low-disk reserve free.",
                    (
                        "It is the folder's usage plus a share (default 50%, at most 90%) of "
                        "the free space beyond the reserve, rounded down, so it never uses all the "
                        "free space; with no headroom it is the current usage.",
                        "<b>Use proposed</b> sets it. A larger value is allowed after a "
                        "confirmation (a stronger warning when it is more than the volume could "
                        "hold); <b>Recovery limit sizing</b> can make every check enforce the "
                        "proposal instead.",
                        "A refusal names the need, the limit and the proposal, and a planned "
                        "duplicates or Full Auto preview forecasts which batches the limit would "
                        "refuse before anything runs.",
                    ),
                ),
                "<b>Database size</b> (Backups and recovery) shows how big BeatNeat's own "
                "database is. Its largest records are stored compressed and each fingerprint once "
                "(<b>Database compression</b>, on by default), and every record reads back exactly "
                "as written.",
                "<b>Make the database smaller…</b> previews the saving, compresses the older "
                "records in short checked steps with Pause, Continue and Cancel, then schedules "
                "the smaller copy: the next start with no other BeatNeat process running "
                "writes it while nothing can write, checks it and swaps it in, keeping the "
                "previous file beside it.",
            ),
        ),
        settings_links=_fields(
            "backup_directory",
            "backup_strategy",
            "apply_changes_immediately",
            "embed_artwork",
            "confirm_artwork_replacement",
            "artwork_max_dimension",
            "recovery_limit_mode",
            "recovery_limit_sizing",
            "backup_retention_days",
            "truncated_frame_handling",
            "duration_header_handling",
        ),
    ),
    # The Albums view: Library's Tracks | Albums switch.
    DocumentationSection(
        "albums",
        messages_pages.HEADING_ALBUMS.text,
        "artwork",
        (
            "Find the albums whose covers need attention, and fix them through Write a cover or "
            "Review. The view reads only: nothing changes until a write's confirmation."
        ),
        (),
        Workspace.LIBRARY,
        "Open Library",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(
                "Open it with Albums in Library's header (Tracks | Albums); the choice is "
                "remembered, as are the grid or list, the tile size, the filter, the sort and the "
                "one-track choice. Home's library health counts the albums without a cover; Open "
                "Albums opens the view on Needs attention."
            ),
            bullets(
                "An album is the tracks that share an album title and album artist (the track "
                "artist when there is no album-artist tag), compared without case: the same albums "
                "a cover write's This album's files scope uses. A title with its own disc number, "
                "such as Hits (Disc 2), stays an album of its own.",
                "Tracks without an album tag stay in Tracks; the count line says how many.",
                "Filters: Needs attention (the default: no cover, some missing, check cover, and "
                "mixed or small covers once the cover facts are read), No cover, Some missing and "
                "All as chips; More filters holds Check cover, Small cover, Mixed covers and Not "
                "identified. Small cover and Mixed covers need the cover facts (each track's "
                "picture size and fingerprint, read once in the background); until then they are "
                "listed disabled with Read cover facts… beside them.",
                "Sort by album artist, album, year, tracks, genre, cover state, tracks missing a "
                "cover, recently added or tracks waiting in Review, ascending or descending; the "
                "whole library is sorted, not just a page. One-track albums can be shown (the tile "
                "names the song), hidden, or grouped in one Singles tile that opens them.",
                "Each tile shows the cover (a placeholder until the picture is read), the album, "
                "the album artist, the year and tracks, and at most one badge: Applied (a cover "
                "written in this session), Approved (a cover chosen in Review, not written yet), No"
                " cover, Check cover, Mixed covers, Small cover, Some missing or Ready (a proposal "
                "waits in Review). Details shows the cover, where it comes from, its size, whether "
                "the tracks agree, why the album is flagged in one sentence, and the actions.",
                "Actions: Choose a cover… opens Write a cover with the album's files as its scope "
                "and the album's values in its search; Find a stand-in image… opens it on the "
                "stand-in search. Research, Identify, Show tracks, Show in Review, Sync with Plex, "
                "Folder artwork opens with this album's folders already audited. Play the first "
                "track uses the Library player.",
                "Remove N files… moves the selected albums' files after the remove"
                " confirmation, at most 256 files at a time.",
                "A live show's cover is the show's poster if one exists, otherwise the act's "
                "closest album cover: a poster's shape is never flagged, and the Why sentence says "
                "so. Albums view: live shows decides how a live show is told (genre Live "
                "Performance by default).",
                "Mixed covers (its tracks carry more than one picture): Use the album's main cover "
                "on N tracks… in the details panel (or the selection bar, for several albums) "
                "writes the album's main cover to its odd tracks. The main cover is the picture "
                "most of its tracks carry (Mixed covers: main cover), its largest copy in the "
                "album's own files; the confirmation shows it large with its size and the file it "
                "comes from, and every odd track with its current cover and a checkbox.",
                "A reviewed cover, one a reviewer kept, one waiting to be written or a stand-in "
                "starts unchecked. When its most common pictures tie, the confirmation shows the "
                "tied pictures side by side and you pick the one written (Choose the album's main "
                "cover…; Mixed covers: ties can leave such albums alone).",
                "An album whose main cover is small is left out, and a compilation album is not "
                "Mixed covers at all unless Mixed covers: compilation albums includes it.",
            ),
            DocTable(
                ("Key", "In the Albums view"),
                (
                    ("Arrow keys", "Move between albums"),
                    ("Home, End, Page Up, Page Down", "First, last, a screen up or down"),
                    ("Space", "Add the focused album to the selection, or take it out"),
                    ("Shift+arrow", "Extend the selection"),
                    ("Ctrl+A", "Select every album shown"),
                    ("Enter", "Show the album's details (open the Singles tile)"),
                    ("Esc", "Clear the selection, then close the details"),
                ),
            ),
            DocCallout(
                "safety",
                "No new way to change files",
                "Write a cover, Review and Use the album's main cover all verify a backup before "
                "writing. Full file backup (the default) keeps the originals for Undo. Removing "
                "files from Albums always asks first.",
            ),
        ),
        settings_links=_fields(
            "albums_small_cover_min_pixels",
            "albums_live_show_detection",
            "mixed_covers_main_cover",
            "mixed_covers_compilations",
            "mixed_covers_ties",
        ),
    ),
    # 0.7.71 (part C): artwork.cover_only in the desktop.
    DocumentationSection(
        "cover-only",
        messages_pages.HEADING_COVER_ONLY.text,
        "library",
        ("Compare and write front covers for selected tracks and albums."),
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(msg.COVER_LIBRARY_HELP()),
            bullets(
                "Compare Now and New. Choose an image file, an image URL, a saved picture or a "
                "cover found by searching for the album. Each album waits for its own choice "
                "unless you choose to use one cover for every album.",
                "Preview shows the selected and embedded sizes, files that will change, and any "
                "new album images. Exact matches and tracks kept by the Cover policy stay "
                "unticked. Tick a track to review replacing its larger cover.",
                "Write… asks first and shows which files you can restore. Full file backup "
                "(the default) keeps the originals for Undo. A cover write that trims a final "
                "MP3 frame or adds a linked album image always keeps the backup. "
                + _AUTOMATION
                + ": preview a cover-only write, then carry it out.",
                "A release without any cover: Find a Representative Image lists images that stand "
                "in for it, nearest first and each marked representative: the act's own album "
                "closest in time, a photo of the act, a free-licensed Wikimedia Commons image of "
                "what the title or album names (with its licence and author), and a generated text "
                "cover last. The write is recorded as representative so a later check "
                "for cover upgrades can find an original.",
                "A cover under the preferred minimum size is written when nothing larger was found,"
                " and marked the same way.",
            ),
            DocCallout(
                "safety",
                "The preview binds the write",
                "The write uses exactly the previewed bytes and files: a track or image file that "
                "changed after the preview is refused and nothing is written. Each file is backed "
                "up and verified; tags and file names never change. Safe Mode and a background "
                "task processing a file block the write.",
            ),
        ),
        settings_links=_fields(
            "backup_directory",
            "full_auto_reviewed_cover_store",
            "full_auto_cover_only_without_candidate",
            "embed_artwork",
            "field_policy_cover",
            "artwork_folder_image_format",
        ),
    ),
    # Part AF: the cover facts behind the Albums view's Small cover and Mixed covers.
    DocumentationSection(
        "cover-facts",
        messages_pages.HEADING_COVER_FACTS.text,
        "library",
        (
            "Read what each track's embedded picture is (its size, type and a fingerprint of the "
            "image) so Albums can show small and mixed covers. Only the tags are read; no file "
            "changes."
        ),
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(
                "Open Folder artwork in Tools and choose Read the rest now. The window says how "
                "far the Library is covered: Covers read for N of M "
                "tracks, and when facts were last read (local time)."
            ),
            bullets(
                "Read cover facts reads every Library track that has no facts for its current file:"
                " the picture in its tags (the front cover, else the first picture), its width and "
                "height from the image header, its bytes and type, the SHA-256 of its bytes and a "
                "difference hash of the image (one decode). The audio is never read and nothing is "
                "written next to a file.",
                "A track whose file changed since its facts were read is read again; the others are"
                " skipped.",
                "Pause holds the read before the next file and Continue goes on; Cancel (it asks "
                "first) ends it, and what was read stays stored, so the next start reads only the "
                "rest. Closing the window hides it and the read goes on; closing BeatNeat "
                "pauses it.",
                "While a write runs, the read waits between files. Activity lists each read under "
                "Scans.",
                "A scan records the same facts for the MP3s it inspects (Cover facts during scans),"
                " because it loads their tags anyway; FLAC, M4A and other files wait for this read."
                " On a network share a read of about 148,000 tracks takes roughly an hour with two "
                "files at once (Cover facts: files read at once), once.",
                _AUTOMATION + ": read cover facts; start, follow or stop a background read; "
                "summarize each album's mixed and small covers.",
            ),
            DocCallout(
                "safety",
                "Reading only",
                "The read changes no file, tag or picture: it stores what it learned in the "
                "database only, never the picture itself, and a file that changes while it is "
                "read is not recorded.",
            ),
        ),
        settings_links=_fields(
            "cover_facts_read_workers", "cover_facts_at_scan", "cover_facts_at_write"
        ),
    ),
    # 0.9.1: silence, and other songs of a radio recording, at the edges of songs.
    DocumentationSection(
        "trim-songs",
        messages_pages.HEADING_TRIM_SONGS.text,
        "library",
        (
            "Find long silence, and parts of the previous or next song on radio recordings, at the "
            "start and end of songs; see and hear each cut, then trim the ones you choose."
        ),
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            DocText(
                "Open it from Tools &gt; Files and sound &gt; Sound workshop &gt; Trim. <b>Look "
                "for "
                "songs to trim</b> reads the entire Library, or the tracks selected there, and "
                "changes no file. Nothing looks or trims by itself, and Full Auto never trims."
            ),
            DocText(msg.TRIM_HELP_TOTALS.text),
            DocTable(
                ("How sure", "What it means"),
                (
                    ("<b>Sure</b>", "Exact silence."),
                    (
                        "<b>Likely</b>",
                        "Near silence, with faint noise in it. Listen before you trim.",
                    ),
                    (
                        "<b>Check it yourself</b>",
                        "Something points to a cut, and only you can tell. <b>Another song at an "
                        "end is always here</b>, whatever speaks for it.",
                    ),
                ),
                stretch=(1, 4),
            ),
            DocHeading("Look, listen, trim"),
            bullets(
                "The picture shows the sound around the cut, with what goes shaded. Drag the line, "
                "or use Left and Right (a hundredth of a second), with Shift a tenth, and Page Up "
                "and Page Down a second. <b>Put back</b> returns it to where it was proposed.",
                "<b>Play what is removed</b>, <b>Play the new start</b> and <b>Play the new end</b>"
                " play that part of the original file.",
                "<b>Another copy in your library</b> comes first: compare the two, as BeatNeat "
                "can't tell which one is complete. Trim selected leaves such a file out until you "
                "tick <b>Trim this file anyway</b>.",
                "<b>Compare first</b> can also stand beside a file with nothing to cut: it starts "
                "with speech, for example, and ends about as much earlier than the other copy.",
                "Where two songs overlap, the cut goes where the other one can no longer be heard. "
                "The preview says how much of this song's own start or end was under it.",
                "<b>Trim selected…</b> shows every cut and asks. The original goes to the backup "
                "folder, and Undo puts it back.",
                "When a trim stops in the middle, the page says how many songs were trimmed and "
                "names a song that is not finished yet, with the reason Activity gives. The next "
                "start finishes it or puts the original back.",
                "Activity has each trim as one row, with one Undo for all its songs. Open the row "
                "to undo one song.",
                "<b>Dismiss</b> takes a song off the list; Show: Dismissed brings it back.",
                "<b>Look again</b> reads the selected songs once more. Look in: Files that could "
                "not be read takes all of those.",
                _AUTOMATION + ": look for songs to trim; list what was found; dismiss a song.",
            ),
            DocCallout(
                "info",
                "What is left alone",
                "Files as long as their recording, other versions of a song, albums that play on "
                "from track to track, live recordings, medleys, spoken intros, songs whose name "
                "says that silence belongs to them, and hidden tracks.",
            ),
        ),
        settings_links=_fields(
            "audio_trim_silence_seconds", "audio_trim_keep_seconds", "audio_trim_silence_level_db"
        ),
    ),
    # 0.9.13: an album that is one long file, by its cue sheet.
    DocumentationSection(
        "split-albums",
        messages_pages.HEADING_SPLIT_ALBUMS.text,
        "library",
        (
            "An album can be one long FLAC or WAV file with a cue sheet, a small text file that "
            "says where each song begins. Get one FLAC file for each song, without any loss."
        ),
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            DocText(
                "Open it from Tools &gt; Songs and albums &gt; Split albums into songs. "
                "<b>Look for albums</b> goes through the long files of the whole Library or of "
                "one folder. "
                "<b>Choose a file…</b> opens one file. In Library, select one long file and choose "
                "the tool there. Looking changes no file."
            ),
            DocHeading("What fits"),
            bullets(
                "The cue sheet lies beside the big file and names it, or it is inside the FLAC.",
                msg.SPLIT_HELP_FIT.text,
                "Old cue sheets don't say which letters they use. BeatNeat chooses the ones that "
                "fit and says so when it can't be sure. If a name looks wrong, choose others under "
                "<b>Letters</b>.",
            ),
            DocHeading("Check and change"),
            bullets(
                "Album, year, genre and cover come from the big file, the rest from the sheet. "
                "Where the two disagree, you see both.",
                "File names follow your own naming rules. Double-click a title, an artist or a "
                "file name to change it. What you see is what is written.",
                msg.SPLIT_HELP_INTRO.text,
                "Lyrics, ratings and loudness values belong to the whole file, so the songs don't "
                "get them. The page names what stays behind.",
            ),
            DocHeading("Split"),
            bullets(
                "BeatNeat cuts at the exact sample. Before the first song gets its place, it reads "
                "all new files again and proves that joined together they are the big file's "
                "sound, sample for sample.",
                "All songs are written, or none. After Cancel, a failure or a power cut the big "
                "file is as it was, and BeatNeat clears what was begun at its next start.",
                "The new songs appear in the Library at once, without another scan. Duplicates "
                "doesn't offer them because of the big file, nor the big file because of them.",
                "The big file and its cue sheet stay. Tick <b>Move the big file and its cue "
                "sheet to the recovery folder afterwards</b> to put them away once every song is "
                "written and checked.",
                msg.SPLIT_HELP_UNDO.text,
                _AUTOMATION + ": look for albums in one file; show the songs of one; split it; "
                "undo the split.",
            ),
            DocCallout(
                "info",
                "What it needs",
                "FFmpeg, set in Settings, writes the FLAC files. Undo needs a recovery folder.",
            ),
        ),
        settings_links=_fields(
            "naming_template",
            "flac_compression_level",
            "conversion_cover_max_dimension",
            "ffmpeg_executable",
        ),
    ),
    # 0.8.61: corrections made on MusicBrainz after a track was matched, into Review.
    DocumentationSection(
        "musicbrainz-recheck",
        messages_pages.HEADING_MUSICBRAINZ_RECHECK.text,
        "library",
        (
            "Bring the corrections MusicBrainz's editors made after a track was matched to the "
            "track: each difference waits in Review as a normal proposal; no file changes."
        ),
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            DocText(
                "Open it from Tools &gt; Songs and albums &gt; Research &gt; Check your matches "
                "again. The window says how many tracks are matched to MusicBrainz, how "
                "many are due, where the requests go and about how long the check takes."
            ),
            bullets(
                "<b>Nothing is written.</b> The check reads each due track's recording from "
                "MusicBrainz as it is today. A title, artist, album or release date MusicBrainz "
                "changed since the match, and that the file still carries as it was, goes to "
                "Review as a proposal; you approve and apply it there, with its preview, backup "
                "and Undo. A value you typed yourself is never proposed over, and a change you "
                "rejected is not offered again until MusicBrainz changes it again.",
                "<b>Pause, Continue and Cancel.</b> Pause ends the check before the next "
                "track and Continue checks the tracks left; Cancel (it asks first) ends it and "
                "forgets where it was. The check keeps running when you close "
                "the window, and Home lists it with the same controls. Closing BeatNeat "
                "pauses it, and Home lists it again at the next start. When MusicBrainz does not "
                "answer, the check pauses itself.",
                "<b>The match age.</b> Only matches older than Check matched tracks after (90 "
                "days by default) are checked; a match counts from its approval or its last "
                "check. On musicbrainz.org each track takes a second, so a longer age keeps a "
                "large Library's check short; with your own MusicBrainz mirror it goes faster.",
                "The desktop checks the whole Library; "
                + _AUTOMATION
                + " can also check selected tracks, a folder or an album.",
            ),
            DocCallout(
                "safety",
                "No file changes",
                "The check stores proposals and check times in the database only. Nothing "
                "changes in a file until you apply a proposal in Review.",
            ),
        ),
        settings_links=_fields("musicbrainz_recheck_age", "musicbrainz_mirror_url"),
    ),
    DocumentationSection(
        "duplicates",
        messages_pages.HEADING_DUPLICATES.text,
        "duplicates",
        (
            "Compare the copies of one recording, keep the best (or the one you "
            "choose) and move the others to the Recycle Bin or the recovery folder, with their "
            "Plex ratings, plays and playlist entries carried to the kept copy."
        ),
        (),
        Workspace.DUPLICATES,
        "Open Duplicates",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as headings, lists and a callout.
            packaged_diagram("duplicate-decision"),
            DocHeading("Comparing", anchor="duplicates/compare"),
            bullets(
                "Duplicates compares only when asked. <b>Compare copies</b> reads the library's "
                "look-alike files in the background and changes nothing.",
                "The first comparison can take several minutes on a large library, because it "
                "checks the files; comparing again is faster.",
                "<b>Pause</b> holds the comparison after the groups it is comparing and saves its "
                "progress (closing the app pauses it too). <b>Continue</b> picks up at the next "
                "group, also after a restart.",
                "With a paused comparison, <b>Compare copies</b> asks: <b>Continue from group N "
                "of M</b> (the default) or <b>Start over</b>, which asks again because it "
                "discards the progress. One that can't continue says why.",
                "<b>Cancel</b> asks, then ends the comparison and discards its progress; the "
                "groups listed stay until a new comparison replaces them.",
                "The last complete comparison is saved with the time it finished.",
                "The groups on the left come from the duplicate-copies audit: only files proven "
                "to be one recording (identical audio, the same fingerprint or the same reviewed "
                "recording).",
                "Choose <b>By what decides</b> to filter the groups by their ranking pattern. "
                "<b>Next</b> reads the next page of the saved comparison. The page size, "
                "column layout and sort order are remembered.",
            ),
            DocHeading("Files with a video track", anchor="duplicates/video-tracks"),
            bullets(
                "A music video saved as an MP4 or M4A file can sound exactly like the song. "
                "Duplicates leaves files with a video track out: they are never grouped, ranked, "
                "kept or removed as copies of a song.",
                "They stay in Library, and their tags stay writable. After a comparison, "
                "Duplicates says how many it left out; <b>Show in Library</b> lists them (the "
                "State filter <b>With a video track</b>).",
                "The first comparison checks each MP4, M4A, WMA, MKA, MKV and WebM file once, "
                "with a progress bar. It "
                "reads only the file's list of tracks, never the audio, and remembers the answer "
                "until the file changes.",
                '<a href="settings:library/duplicateCopiesVideoTracksComboBox">Files with a '
                "video track in Duplicates</a> decides it: <b>Leave out</b> (recommended) or "
                "<b>Include</b>, which compares them like any other file. A Matroska or WebM "
                "music video (.mkv, .webm) stays out under both: BeatNeat reads it and never "
                "removes or changes it.",
                "A Matroska or WebM file whose list of tracks can't be read is left out until it "
                "can be checked, and Duplicates says how many files it couldn't check. A removal "
                "never relies on a file it couldn't check.",
            ),
            DocHeading("A group", anchor="duplicates/group"),
            bullets(
                "Select a copy on the left. The middle compares it with the copy you keep. "
                "Use the arrows to change copies or choose another kept copy from the menu. "
                "A narrow window or a group at or above <b>Show compact comparison from</b> "
                "shows just the selected copy. "
                "Drag either divider between the columns or the divider between the lists to "
                "adjust them. The layout is saved on this computer, including during a "
                "read-only session.",
                "The kept copy comes first. Clear <b>Remove this copy</b> to keep another "
                "copy too. <b>Play</b> plays the selected copy. <b>Show 30-second waveforms</b> "
                "measures waveforms to show beside Play.",
                "<b>Why this copy is kept</b> on the right lists the copies that stay and the "
                "ones that go, each with one short reason. Two bars or two values show what "
                "decided: this copy beside the one you keep.",
                "<b>Show every step</b> opens the whole comparison, in the order that "
                '<a href="settings:library/duplicateCopiesLocationPriorityEdit">Settings &gt; '
                "Duplicates &gt; Comparing and ranking copies</a> sets.",
                "<b>Keep a different copy</b> keeps another copy instead (<b>Keep · your "
                "choice</b>); the removal then carries the other copies' Plex data and reviewed "
                "tags to it. A group kept or removed with its whole albums cannot keep a "
                "different copy.",
                "<b>Check the bytes match</b> reads every copy in full and compares their bytes; "
                "nothing is changed.",
            ),
            DocHeading("Removing copies", anchor="duplicates/remove"),
            bullets(
                "<b>Remove N copies…</b> asks once: every copy that leaves and every value the "
                "kept copy receives, problems first.",
                "<b>Files that go</b> lists the first files. Open <b>How this is done</b> "
                "to see every location. Use <b>Change the list</b> to go back to the ticks.",
                "Open a row in <b>Past removals</b> to see file names and folders. "
                "Undo appears only for recovery copies that passed the check. If you cancel, "
                "open Past removals again to check the files.",
                "The completion message's <b>Undo</b> restores the copies from the recovery folder "
                "and takes the carries back.",
            ),
            DocCallout(
                "safety",
                "Permanent deletion is never used",
                "Removed copies go to the Recycle Bin or the recovery folder. Undo brings them "
                "back from the recovery folder. Restore the ones in the Recycle Bin in Windows. "
                'See <a href="doc:activity">Activity</a> for every removal and its Undo.',
            ),
            DocHeading("More tools", anchor="duplicates/more"),
            bullets(
                "<b>More &gt; Fingerprint look-alikes…</b> shows the groups that only sound "
                "alike, side by side. <b>Keep suggested in N sure groups</b> marks the other "
                "copies of the sure groups. Look through <b>Decided</b>, then choose <b>Remove N "
                "copies…</b> and confirm.",
                msg.LOOK_ALIKES_HELP_FACTS.text,
                "<b>More &gt; Broken albums…</b> shows which albums earlier removals broke.",
                "<b>More &gt; Repair playlists…</b> previews missing Plex playlist entries and "
                "repairs them after you confirm.",
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Compare copies / Compare again / Compare more</b>",
                        "Compare the copies (reads files, changes nothing); again; page on.",
                    ),
                    (
                        "<b>Pause / Continue</b>",
                        "Hold the comparison and keep its progress; go on from the next group.",
                    ),
                    (
                        "<b>Cancel</b>",
                        "End the comparison and discard its progress (asked first).",
                    ),
                    (
                        "<b>Play</b>",
                        "Play that copy in the built-in player (one copy at a time).",
                    ),
                    (
                        "<b>Keep a different copy</b>",
                        "Keep another copy instead; its carries are planned for it.",
                    ),
                    (
                        "<b>Check the bytes match</b>",
                        "Compare the copies' full-file bytes (read-only).",
                    ),
                    (
                        "<b>Remove N copies…</b>",
                        "One confirmation. Undo brings copies back from the recovery folder.",
                    ),
                    (
                        "<b>More > Fingerprint look-alikes…</b>",
                        "Copies side by side: listen, mark what goes, confirm once.",
                    ),
                    (
                        "<b>More > Broken albums… / Repair playlists…</b>",
                        "Review past complete albums or preview a Plex playlist repair.",
                    ),
                ),
                stretch=(2, 4),
            ),
        ),
        settings_links=_fields(
            "duplicate_copies_location_priority",
            "duplicate_copies_keep_whole_albums",
            "duplicate_copies_carry_user_data",
            "duplicate_copies_required_proof",
            "duplicate_copies_video_tracks",
        ),
    ),
    # 0.8.9 (Activity and Tools): Activity replaced History and the transaction drawer.
    DocumentationSection(
        "activity",
        messages_pages.HEADING_ACTIVITY.text,
        "history",
        "See and undo what happened: one row per thing you did, newest first, times local.",
        (),
        Workspace.ACTIVITY,
        "Open Activity",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as headings, lists, a diagram and callouts.
            DocText(
                "Activity lists one row per thing you did, newest first, under <b>Today</b>, "
                "<b>Yesterday</b> and then dates; every time is your local time."
            ),
            bullets(
                "The first line says what happened in a plain sentence: <i>Wrote 3 tracks</i>, "
                "<i>Approved 3 proposals</i>, <i>Scan finished</i>, <i>Recycled 2 duplicate "
                "copies</i>, <i>Plex synced</i>.",
                "The second line says what it touched and what was verified: <i>From Review · 3 "
                "files tagged, 2 moved to album folders · backups verified</i>; <i>Decisions "
                "only; nothing written</i>.",
            ),
            DocHeading("One row for one thing you did", anchor="activity/rows"),
            DocText(
                "The journals record one Apply as many steps: each file's intent, backup, staged "
                "copy, promotion and commit, the batch's own events and the approvals. Activity "
                "groups them:"
            ),
            bullets(
                "a transaction is one row;",
                "a batch's files are the batch's row;",
                "single-file writes of one kind and one source (Review, Full Auto, a tool) less "
                "than ten minutes apart are one row;",
                "consecutive approvals are one row, and approvals an Apply used right away are "
                "part of that Apply.",
            ),
            DocHeading("What a row offers", anchor="activity/actions"),
            bullets(
                "An amber <b>Undo…</b> for a write the existing Undo can reverse. It asks once, "
                "through the same confirmation Review uses.",
                "<b>Revoke</b> for approvals not applied yet: the proposals wait again; no file "
                "changes.",
                "<b>Continue scan</b> for a scan that was interrupted.",
                "Click a row, or its arrow, to see its tracks (the title, what each write "
                "replaced, old → new, and the folder it moved to) and <b>Journal: N verified "
                "steps</b>, the step-level journal of that change.",
                "Songs that one click added to playlists are one row. Its Undo takes only those "
                "songs out again. A song that somebody moved in the playlist stays.",
                "A Library removal into the recovery folder offers Undo too, also one from an "
                "earlier session, until a restore brings it back.",
            ),
            packaged_diagram("undo-recovery"),
            DocCallout(
                "safety",
                "Undo restores verified backups",
                "Undo writes files, so it is amber and asks first. It restores the exact files "
                "and paths from the backups the change verified, and the journal keeps both the "
                "change and its Undo. Activity itself never writes: opening, filtering or "
                "expanding a row only reads.",
            ),
            DocHeading("Finding a row", anchor="activity/find"),
            bullets(
                "The filters show <b>Everything</b>, <b>File changes</b>, <b>Decisions</b>, "
                "<b>Duplicates</b>, <b>Plex</b>, <b>Tools</b> or <b>Scans</b>.",
                "<b>Search activity</b> finds rows by title, artist, album or folder.",
                "The activity strip's <b>Activity</b> button, Home's <b>View</b> and <b>All "
                "activity</b>, and a completion message's <b>View</b> open Activity at the right "
                "row.",
            ),
            DocCallout(
                "warning",
                "A change that stopped in the middle",
                "When BeatNeat stopped in the middle of a change, a banner at the top names it "
                "first, with the existing recovery choices. <b>Check and settle</b> checks each "
                "file and finishes recording the change, or records that the original was never "
                "replaced, and never writes a media file. <b>Open in Review</b> decides the files "
                "again; <b>Details</b> opens the journal's recovery list. When BeatNeat starts, "
                "it also finishes the playlist changes of a removal or restore that you "
                "confirmed. A playlist that something else saved since stays as it is.",
            ),
            DocText(
                '<b>All journal entries</b> (<a href="doc:history">its own section</a>) opens '
                "the full step-level journal: the decisions, operations, file, filename, batch and "
                "artwork transactions, recovery attention and the recent jobs table. "
                + _AUTOMATION
                + ": read the same Activity rows, and a row's tracks and steps."
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Filters</b>",
                        "Everything, File changes, Decisions, Duplicates, Plex, Tools or Scans.",
                    ),
                    (
                        "<b>Search activity</b>",
                        "Rows whose tracks, artists, albums or folders match every word.",
                    ),
                    (
                        "<b>Undo…</b>",
                        "Restore the change's files and paths from their verified "
                        "backups, after one confirmation.",
                    ),
                    ("<b>Revoke</b>", "Withdraw approvals that are not applied yet."),
                    (
                        "<b>Continue scan</b>",
                        "Continue an interrupted scan from its saved folders.",
                    ),
                    (
                        "<b>Journal: N verified steps</b>",
                        "The change's journal steps, with a link to all journal entries.",
                    ),
                    (
                        "<b>All journal entries</b>",
                        "Every decision, transaction step and recovery item, and recent jobs.",
                    ),
                ),
                stretch=(2, 4),
            ),
        ),
        settings_links=_fields("backup_strategy", "backup_retention_days"),
    ),
    DocumentationSection(
        "tools",
        messages_pages.HEADING_TOOLS.text,
        "tuning",
        routes.TOOLS.text,
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(routes.FINDINGS.text),
            DocText(routes.MOVED.text),
            DocText(routes.HELP_ROUTE_ALBUM.text),
            DocText(routes.WORKSHOP.text),
            bullets(
                "Most tools have the new tool page: Scope, Check, Review, Apply and Done. Apply "
                "plans the ticked rows, shows every change and asks once, so there is no Preview "
                "to run first.",
                "The steps stand on the page from top to bottom. If an action has to wait, its "
                "tooltip or the tool's message names the job. A shortcut gives the same reason.",
                routes.RESEARCH.text,
                routes.CHECK_UNDO.text,
                "Files that changed by themselves has three steps: Scope, Check and Review. It "
                "changes no file, so there is no Apply.",
                "More about this tool opens the tool's page in Help. More holds its other "
                "actions, for example Artist names' earlier changes. A tool can also have filters "
                "above the results and Load more for the next page.",
                msg.LIBRARY_OPEN_TOOL_HELP(),
                msg.LIBRARY_ARTIST_HINT(),
                msg.LIBRARY_FOLDER_HINT(),
                "A running audit shows its progress; it reads only, so it is safe to leave. A write"
                " keeps the window open until it has finished.",
                routes.AVAILABLE.text,
            ),
            DocTable(
                ("Group", "Tools"),
                guide_groups(),
                stretch=(2, 5),
            ),
            DocCallout(
                "safety",
                "Nothing is written before Apply",
                "Audit and Preview leave your files unchanged. Apply uses a verified backup, "
                "a staged copy and a journal. Full file backup (the default) keeps the originals "
                "for Undo.",
            ),
        ),
    ),
    DocumentationSection(
        "tool-artist-names",
        messages_pages.HEADING_TOOL_ARTIST_NAMES.text,
        "tuning",
        "One spelling per artist across your files and Plex.",
        (
            "Plex lists each spelling of an artist as its own artist. Check finds the artists "
            "spelled more than one way, in your files and in Plex, and marks the spelling to "
            "use: your choice, else Plex's, else MusicBrainz's, else the one most files have. "
            "Click another spelling to use that one. Nothing is saved or written before Apply.",
            "Artists whose spellings differ only in case, dashes, quotes, 'The', '&' or spacing "
            "are ticked for you. Aliases, typos and accents wait for your tick. Two artists who "
            "may share a name wait for your choice.",
            "Apply shows every change and asks once. It writes only the artist and album artist "
            "tags, with verified backups, renames the files by your template, synchronizes Plex "
            "and merges the emptied duplicate Plex artists. Undo restores the files when their "
            "backups are kept. A Plex artist merge stays.",
        ),
        Workspace.TOOLS,
        "Open Tools",
    ),
    DocumentationSection(
        "tool-release-ids",
        messages_pages.HEADING_TOOL_RELEASE_IDS.text,
        "tuning",
        "MusicBrainz identifiers left from an older album, repaired.",
        (),
        Workspace.ACTIVITY,
        "Open Activity",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(
                "A file written for one album can keep the MusicBrainz identifiers of an album it "
                "was on before, so Plex may group it with the wrong album."
            ),
            bullets(
                "Check reads the files BeatNeat wrote and sorts them: to repair, nothing explains "
                "them, changed since the write, can't be read, already right.",
                "A repair fills in missing identifiers and replaces old ones if the album's "
                "release changes. Identifiers that nothing explains are removed only if you turn "
                "that on and tick the files. Undo restores the files when their backups are kept.",
                _AUTOMATION + ": audit release identities, then preview, carry out or undo a "
                "repair.",
            ),
        ),
    ),
    DocumentationSection(
        "tool-credits",
        messages_pages.HEADING_TOOL_CREDITS.text,
        "tuning",
        "Credits an older write dropped or joined, written back exactly.",
        (),
        Workspace.ACTIVITY,
        "Open Activity",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(
                "An older version of BeatNeat could drop people from the credits, or join several "
                "producers, composers or labels into one value. Credits brings them back."
            ),
            bullets(
                "Check reads every file BeatNeat wrote, or those in one folder, and compares each "
                "with what is known of it from before the write: what BeatNeat noted, a kept "
                "backup or an exact copy.",
                "Credits lost lists the files to repair and says what comes back. Can't be brought "
                "back, Nothing to compare with and the other buttons say why a file is left alone.",
                "Repair writes only what was lost, exactly as it was. Undo restores the files from "
                "kept backups.",
                _AUTOMATION + ": audit credits, then preview, carry out or undo a repair.",
            ),
        ),
        settings_links=_fields(*FIELDS["credits"]),
    ),
    DocumentationSection(
        "tool-genres",
        messages_pages.HEADING_TOOL_GENRES.text,
        "tuning",
        "Junk, missing and misspelled genres, and the real genre restored.",
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(
                "A junk genre (Junk genres: BadMusic, Other, Unknown and similar placeholders) "
                "counts as no genre everywhere: no proposal, approval or tool write carries it."
            ),
            bullets(
                "Check shows a card for each kind of fix: junk, no genre, another spelling, two "
                "names for one genre, several in one value, a descriptor, a Holiday whose holiday "
                "is clear, and genres an older write lost. Tick the groups to repair. The real "
                "genre comes from MusicBrainz first, then the earliest backup, then a mirror copy "
                "(Genre repair: sources). Tracks that no source can help are left alone.",
                "Look at lists a group's tracks with the evidence for each. Genres this track "
                "gets holds its genres in order: move one, leave one out or add another. The "
                "first is the main genre.",
                "Repair reads the ticked tracks again and shows one confirmation, then writes in "
                "batches. " + msg.GENRES_HELP_WAIT.text + " "
                "Each batch has one Activity row with Undo "
                "when its backups are kept.",
                "Pause waits for the batch being written and keeps the rest for Continue; "
                "Cancel (it asks first) ends there and discards the rest, and the written files "
                "keep their Undo.",
                "The order of several genres (under Fix) uses the MusicBrainz genre hierarchy to "
                "find tracks whose narrower genre could come first. Turn on More specific genres "
                "first under Genre order. Every genre stays, and the tracks that need Read every "
                "genre are counted.",
                # 0.8.37 part QX.
                "Genres an older write lost: older versions kept only the first genre when "
                "they wrote a FLAC, Ogg, MP4, WMA or APE file. The group Lost by an older write "
                "has such tracks with the genres their earliest backup held (Genre repair: genres "
                "an older write lost).",
                _AUTOMATION + ": classify genres, plan a genre repair, then preview, carry out "
                "or undo it; the lost genres audit lists the lost genres alone.",
                "Last.fm genre evidence stays off pending written approval, even for earlier "
                f"opt-ins. {LASTFM_PERSONAL_USE} Read the Last.fm API terms at "
                f"{LASTFM_API_TERMS_URL}",
            ),
        ),
        settings_links=_fields(
            "junk_genres",
            "genre_spelling",
            "genre_values",
            "genre_multi_value_format",
            "genre_hierarchy",
            "genre_discogs_styles",
            "genre_discogs_style_proposals",
            "genre_lastfm_tags",
            "genre_descriptors",
            "genre_descriptor_values",
            "genre_content_labels",
            "genre_merges",
            "genre_restore_sources",
            "genre_repair_scope",
            "genre_restore_mirror_roots",
            "genre_loss_restore",
        ),
    ),
    # 0.8.37 part QX: Compare with backup copies and the scheduled Library manifest check.
    DocumentationSection(
        "tool-backup-compare",
        messages_pages.HEADING_TOOL_BACKUP_COMPARE.text,
        "tuning",
        "Whether any music is missing from the Library, compared with its backup copies.",
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            DocText(msg.LIBRARY_BACKUPS_HELP()),
            DocText(
                "A backup copy of the Library (a mirror folder) holds each file at the same path "
                "relative to its Library root. The check looks in the Library for every audio "
                "file of each backup copy, and the page answers first: is any music missing? "
                "The check only reads. A restore moves files, after one confirmation."
            ),
            bullets(
                msg.BACKUPS_HELP_SCOPE.text,
                "Nothing is missing shows only when every file of every backup copy was "
                "compared and accounted for. What could not be read, and links, are named under "
                "Not compared.",
                "Is this the right backup folder? shows when almost no file has a place in the "
                "Library. A backup folder needs the same folders inside as its Library folder.",
                "By size compares sizes, not the contents: a damaged song that kept its size is "
                "not noticed. By size and SHA-256 in Settings reads both copies.",
                "Show the files lists each file in a group: "
                + msg.BACKUPS_MISSING.text
                + ", Not compared, Removed by BeatNeat, "
                "Replaced by a better copy (removed as a duplicate, its kept copy is in the "
                "Library) or Gone before BeatNeat saw them. Unchanged files and BeatNeat's own "
                "moves and writes are only counted.",
                "A ticked file that is not restored is named with its reason. The files a "
                "stopped restore did not try stay ticked: choose Restore… to go on.",
                "Undo… after a restore, or More, Undo the latest restore… later, puts things "
                "back. The page names each song that stays, with the reason.",
                "The scheduled Library manifest check (weekly, Sunday 03:00 by default) runs in "
                "the background server. Its findings, such as a file that became empty since the "
                "last check, join this list. Tick Run a Library manifest check first to run one "
                "now.",
                "Pause keeps what was found; Continue goes on from there, and Cancel starts the "
                "next check from the beginning. "
                + _AUTOMATION
                + ": compare with the backups, check the Library manifest, then "
                "preview and carry out a restore from recovery.",
            ),
        ),
        settings_links=_fields(
            "backup_compare_mirror_roots",
            "backup_compare_depth",
            "genre_restore_mirror_roots",
            "library_manifest_check_schedule",
            "library_manifest_check_day",
            "library_manifest_check_time",
            "library_manifest_check_missed",
            "library_manifest_check_depth",
            "library_manifest_scope",
        ),
    ),
    # 0.8.61: the albums MusicBrainz knows for an artist that the Library lacks.
    DocumentationSection(
        "tool-missing-albums",
        messages_pages.HEADING_TOOL_MISSING_ALBUMS.text,
        "tuning",
        "The albums MusicBrainz knows for an artist that your library lacks.",
        (),
        Workspace.TOOLS,
        "Open Tools",
        blocks=(
            DocText(
                "Missing albums reads an artist's discography from MusicBrainz and lists the "
                "release groups your library lacks, sorted by release type: albums, EPs, "
                "singles, live, compilations and other releases. It only reads: it never "
                "downloads music and never changes a file or a Library record."
            ),
            bullets(
                "Open it from a track or an album in Library (right-click, Missing albums of "
                "this artist…), or from Tools and type the artist.",
                msg.LIBRARY_ARTIST_HINT(),
                "Your library has a release group when your matched files belong to it. An "
                "album whose files are not matched yet counts as one release group of the same "
                "title (case, accents, punctuation, a leading The and a qualifier such as "
                "(Remastered) are ignored): the single, EP or album its track count suggests, "
                "then the one released nearest its year.",
                "Choose the release types, a year range and official releases only or all. "
                "Show the albums you have too lists the release groups your library has, with "
                "how each was matched.",
                "The discography is read 100 release groups at a time, with the percentage and "
                "the time left. Pause ends it between pages, and so does a MusicBrainz that "
                "does not answer; Continue goes on with the filters it started with, and Cancel "
                "(it asks first) ends it.",
                "More > Export as CSV… saves the listed report of a run that read the whole "
                "discography, without reading MusicBrainz again. A stopped run is never "
                "exported.",
                "When several MusicBrainz artists have the name, the results list them: select "
                "one and choose More > Use this artist.",
                _AUTOMATION + ": find the missing albums of an artist, as Tools does.",
            ),
        ),
        settings_links=_fields(
            "missing_albums_types",
            "missing_albums_official_only",
            "missing_albums_title_match",
            "musicbrainz_mirror_url",
        ),
    ),
    # 0.8.63: approvals a failed Apply marked as used although it put the files back.
    DocumentationSection(
        "tool-rolled-back-approvals",
        messages_pages.HEADING_TOOL_ROLLED_BACK_APPROVALS.text,
        "tuning",
        "Approvals a failed Apply used up although it put the files back.",
        (),
        Workspace.REVIEW,
        "Open Review",
        blocks=(
            DocText(
                "Before 0.8.62, a Bulk Apply that stopped part-way put every file it had written "
                "back, but left each file's approval marked as used. Review then showed the file "
                "as applied, though its tags were never written. A batch that stops keeps its "
                "approvals now; this tool gives the earlier ones back."
            ),
            bullets(
                "Check finds these files in BeatNeat's record of its own writes and reads each "
                "one. A file must hold exactly its bytes from before the write.",
                "Can be given back lists the files that qualify, with what you approved and what "
                "happened.",
                "Left out lists files in doubt, with the reason: a newer decision of yours or an "
                "agent's (a Keep counts, also without current research), a write or research "
                "since, a changed file, or a write you undid yourself with Undo.",
                "No longer in the Library lists files removed to the recovery folder or gone from "
                "disk. There is nothing to do.",
                "Give back asks once. It changes only BeatNeat's records: no file is written, and "
                "the files are approved and ready to write in Review again. "
                + msg.LOST_APPROVALS_HELP_OPEN.text
                + " Each file is read "
                "again just before its record changes; one that changed is left out. Undo "
                "marks the approvals as used again, unless something about the file changed "
                "since.",
                _AUTOMATION + ": preview, give back and undo, as Tools does.",
            ),
        ),
    ),
    DocumentationSection(
        "tool-comment-frames",
        messages_pages.HEADING_TOOL_COMMENT_FRAMES.text,
        "tuning",
        "Second comments an older write copied from the old-style (ID3v1) one, removed.",
        (
            "An older version of BeatNeat copied a file's old-style (ID3v1) comment into a second "
            "one. This tool, named Comment frames until 0.9.8, removes the copy. It does so only "
            "where the file is proven to have had no such comment before the write. The old-style "
            "comment stays; one that a write emptied is put back first. Undo restores files from "
            "kept backups. Automation: audit comment frames, then preview, carry out or undo a "
            "repair.",
        ),
        Workspace.ACTIVITY,
        "Open Activity",
        settings_links=_fields(*FIELDS["comment_frames"]),
    ),
    DocumentationSection(
        "history",
        messages_pages.HEADING_HISTORY.text,
        "history",
        "Inspect immutable decisions, operational outcomes, and append-only transaction events.",
        (),
        Workspace.ACTIVITY,
        "Open Activity",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(
                "Activity's All journal entries is the step-level journal: seven tabs and, as an "
                "eighth, the recent jobs table (Continue selected scan stays beside it)."
            ),
            bullets(
                "Times are local. The tables are paged, sortable, and drag-resizable.",
                "Historical approval is evidence, not reusable write authority.",
                "Recovery warnings direct you here when an interrupted transaction needs "
                "attention. The Recovery attention tab lists the exact current operation heads "
                "behind the startup count, even when their original events are older than the "
                "recent-history page.",
                "Operations includes duplicate recovery plus Apply and artwork attempts that failed"
                " before a media transaction could safely begin.",
                "Inventory projection blocked means a verified file write may already be durable "
                "while Library or Review reconciliation remains incomplete. Recovery required means"
                " startup could not classify the filesystem safely.",
                "Opening or refreshing the journal never retries a media write.",
                "Select one or more Recovery attention rows to use Reconcile inventory for eligible"
                " already-durable writes, or Open in Review for fresh authority. Reconciliation "
                "only updates Library/Review projection after exact file revalidation; it never "
                "writes MP3 bytes.",
                "Recovery-required states cannot be retried from Activity.",
                "Check and resolve (the selected rows, Enter or a double-click on a row, and the "
                "recovery notice on Home and in the Needs you list) shows each affected file as "
                "it is now: whether it exists, its size, the integrity check, whether it matches "
                "the library's record and the later changes recorded on it. Settle automatically "
                "records what BeatNeat can prove; Mark as resolved records your own decision in "
                "the journal only, changes no file and has Undo.",
                "Filename transactions records byte-preserving Library Rename operations. Undo "
                "latest rename restores all original paths only after current files and backups "
                "revalidate.",
                "Truncated-frame repairs keep their own receipt (operation, removed bytes, before "
                "and after SHA-256, and the backup path when one was kept). Automation clients undo"
                " one (undo an audio repair) while its full-file backup still exists.",
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    ("<b>Refresh / Previous / Next</b>", "Reload and page the tables."),
                    (
                        "<b>Undo latest tag/path change</b>",
                        "Restore the most recent committed "
                        "metadata or path transaction from its verified backup.",
                    ),
                    (
                        "<b>Undo latest artwork change</b>",
                        "Restore the most recent artwork transaction.",
                    ),
                    (
                        "<b>Undo latest batch</b>",
                        "Restore every file of the latest Bulk Apply in reverse order.",
                    ),
                    (
                        "<b>Undo latest rename</b>",
                        "Restore the original paths of the latest filename-only Rename.",
                    ),
                    (
                        "<b>View Recovery Items / Reconcile inventory / Open in Review</b>",
                        "Inspect, reconcile, or re-review operations behind a recovery warning.",
                    ),
                    (
                        "<b>Check and resolve</b>",
                        "See each affected file as it is now; settle what BeatNeat can prove "
                        "and mark the rest as resolved (no file changes; Undo puts it back).",
                    ),
                ),
                stretch=(2, 4),
            ),
        ),
        settings_links=_fields("backup_strategy", "backup_retention_days"),
    ),
    DocumentationSection(
        "analytics",
        messages_pages.HEADING_ANALYTICS.text,
        "analytics",
        (
            "See the library in charts: formats and quality, lengths, years and decades, genres, "
            "artists and albums, tag health, the changes applied, Plex and the providers."
        ),
        (
            messages_pages.ANALYTICS_HELP.text,
            messages_pages.ANALYTICS_FILTER_HELP.text,
            messages_pages.ANALYTICS_READ_HELP.text,
            "Genres, artists and folders whose names differ only in capitals are one group, "
            "named with the spelling most of their tracks use (Rock, not ROCK). Tracks without a "
            "genre, or with a junk genre such as BadMusic, count as No genre on every tab, each "
            "as a share of the tracks Library lists.",
            "In Genre explorer, open Owned &amp; played and choose Played in from Year. "
            "You own shows the tracks you own, and No dates shows plays without a year on "
            "All years. Pause holds Read all plays again after its current page. Continue "
            "starts from the beginning. The nightly schedule waits while the read is paused.",
            "Every bar, segment, point and headline number opens what it counts: the matching "
            "tracks in Library (named above the table, with Clear, on the Tracks page even when "
            "the Library last showed Albums), Activity for changes, or Duplicates and Review. "
            "The Library lists exactly the tracks the bar counts. A chart that counts albums or "
            "artists (Albums by decade, Albums by genre, Artists by first decade, Complete "
            "albums, Compilations) lists their tracks, and the count above the table says how "
            "many albums or artists they are: the chart's number. Artists by first decade "
            "counts each artist in the decade of their earliest track, so its 1950s lists every "
            "track of those artists, from every decade; Tracks by decade lists only the "
            "1950s' tracks.",
            "A track's year is its year tag, else the year in its date tag: the first four "
            "digits (1957-06-01) or the last four (8/6/1957, July 27, 1957). A year before 1800 "
            "or after next year, a two-digit year or a date without a year counts as Unknown "
            "year; the Library's Year column shows the same year.",
            "Several marks at once: hold Ctrl and click bars, slices or points (Cmd on a Mac, "
            "where Ctrl+click is a right-click), or press Space on the focused mark. The "
            "selected marks are outlined and hatched; a bar under the chart says how many and "
            "offers Open N selected in Library and Clear selection. Enter opens them, Esc clears "
            "them, and a right-click, the Menu key, Shift+F10 or a long press (touch, or a mouse "
            "with one button) opens the chart's menu: Select or Deselect the mark, Open N "
            "selected in Library, Clear selection. The Library lists the tracks of any of the "
            "selected marks (the 1950s or the 1960s), and each mark and each filter of the "
            "filter row becomes a chip above the table that you can remove on its own. A plain "
            "click still opens one mark; the Clicking a chart setting (Settings, Library and "
            "scanning) can make it select instead, and a double-click then opens.",
            "Every chart has a table view (Table), a tooltip with the exact value of the mark "
            "under the pointer, and keyboard access: Tab moves to a chart, the arrow keys move "
            "between its marks with their values, Space selects the focused mark and Enter opens "
            "it (or the selected marks). In the table, Ctrl+click and Shift+click select rows "
            "with the chart. Export saves a chart's figures as CSV or the chart as a PNG image; "
            "the Export button above the tabs saves the whole tab.",
            "The charts of how the library changed over time come from the statistics "
            "snapshots BeatNeat keeps, one point a day; until there are two "
            "days of history they say there is not enough history yet. Changes, Plex and "
            "providers read the transaction journals, which go back to the first change.",
            "Accuracy measures how often the proposals the evidence confidence called confident "
            "were right in your decisions of the last 30 days, by field and by kind of evidence, "
            "each with its 95 % interval and count. A band below the saved minimum is too small. "
            "The background server makes a report each month on the chosen day and time (the "
            "1st at 04:00 by default), and Run report now makes one at once. When the "
            "confident share falls behind the target, Preview refit compares the model before "
            "and after; a refit is applied only after you confirm it, and Undo brings the "
            "previous model back.",
            "Analytics never changes a file or a tag; the only thing it stores is an accuracy "
            "report. Automation clients read the same figures, the list of metrics and a bar's "
            "tracks (several bars at once, as a multi-selection opens them, with its facets).",
        ),
        Workspace.ANALYTICS,
        "Open Analytics",
        blocks=(
            DocTable(
                ("Tab", "What it shows"),
                (
                    (
                        "<b>Overview</b>",
                        "Tracks, albums, artists, size and playing time; tracks by decade, "
                        "albums by genre, song lengths, files by format, artists by first decade "
                        "and changes per month.",
                    ),
                    (
                        "<b>Collection</b>",
                        "The library's size over time, tracks by the month BeatNeat first "
                        "scanned them, and the space each folder below a root uses.",
                    ),
                    (
                        "<b>Formats &amp; quality</b>",
                        "Files and space by format, the lossless share, bit rates, sample rates "
                        "and channels.",
                    ),
                    ("<b>Lengths</b>", "Longest, shortest, average and median; song lengths."),
                    ("<b>Time</b>", "Tracks by decade and by release year; albums by decade."),
                    ("<b>Genres</b>", "Albums by genre (each album once) and tracks by genre."),
                    (
                        "<b>Artists &amp; albums</b>",
                        "Artists by first decade and by decade, the artists with the most "
                        "tracks, complete albums and compilations.",
                    ),
                    (
                        "<b>Health</b>",
                        "Identification, covers, cover sizes (the embedded cover's shorter "
                        "side, from the stored cover facts), missing tags, recording "
                        "confidence, fingerprints, the audio check, duplicates, and how the "
                        "identified share and the review backlog changed.",
                    ),
                    (
                        "<b>Changes</b>",
                        "Changes per month and per week, moves and renames, removals, the share "
                        "undone and the space freed.",
                    ),
                    ("<b>Plex</b>", "Plex syncs per month and the repairs made in Plex."),
                    (
                        "<b>Providers</b>",
                        "Lookups by provider and their outcomes, requests and errors of the "
                        "last three months, and the provider cache and its freshness.",
                    ),
                    (
                        "<b>Accuracy</b>",
                        "How often confident proposals were right in your latest decisions, by "
                        "field and evidence kind with error bars, and the history of reports.",
                    ),
                ),
                stretch=(2, 5),
            ),
            DocCallout(
                "info",
                "Not shown yet, and why",
                "The codec inside a container (formats are counted by file type, so AAC and "
                "ALAC in an M4A are one bar), MusicBrainz ID coverage (the Library rows "
                "do not keep the IDs), studio and live albums (no stored fact says which), "
                "writes by field (the journals keep the values written, not which changed), Plex "
                "plays and ratings per track (Plex keeps them in its own database) and the "
                "provider cache hit rate (hits are not stored).",
            ),
        ),
    ),
    # 0.8.62 (T0913): Review in a browser on this computer.
    DocumentationSection(
        "review-in-a-browser",
        messages_pages.HEADING_REVIEW_IN_A_BROWSER.text,
        "review",
        (
            "Open Review in a web browser on this computer. You can allow decisions and "
            "Apply separately."
        ),
        (),
        Workspace.SETTINGS,
        "Open Review in a browser settings",
        blocks=(
            DocText(
                "Set Review in a browser to View only or Allow Review decisions, restart the "
                "background server, then choose More &gt; Open Review in a browser… in Review. "
                "Select Open Review on the page within a minute."
            ),
            bullets(
                "The page shows the same queue: To decide, Approved, Applied, Kept, Skipped and "
                "All, search, the orders and the filters with their counts.",
                "Select a row to read its Proposal and Why this proposal. With decisions "
                "allowed, Approve (A), Keep as is (K), Skip (S) and Undo decision (U) work as "
                "here; P and J move between proposals.",
                "Select up to 50 rows on a page to approve, keep or skip them together; the "
                "page lists them before you confirm.",
                "A proposal that changed meanwhile records nothing; read it again and decide.",
                "With Apply files from browser Review on, open a new session from the desktop. "
                "In Approved, select 1 to 256 tracks, preview the exact changes, verify as "
                "configured, then confirm in the browser. Find the result and Undo in "
                "desktop Activity. Lyrics and cover tools run from the desktop.",
                "Apply in the browser works with either backup setting, and Activity can undo it.",
                "The page lists the background server's jobs with how many items are done and "
                "the time left. With Control jobs from browser Review on, Pause and Continue "
                "work there; Pause keeps the progress.",
            ),
            DocCallout(
                "safety",
                "Safety",
                "The browser never receives the API token and answers only this computer. "
                "Sign out ends its session; it also ends after Browser session length and "
                "Browser idle limit.",
            ),
        ),
        settings_links=_fields(
            "browser_review_mode",
            "browser_review_port",
            "browser_review_session_hours",
            "browser_review_idle_minutes",
            "browser_review_job_controls",
            "browser_review_single_key_shortcuts",
            "browser_review_cover_thumbnails",
            "browser_review_full_paths",
            "browser_review_apply_enabled",
            "browser_review_apply_verification",
            "browser_review_apply_preview_minutes",
            "browser_review_apply_verified_minutes",
        ),
        action_settings_tab="automation",
    ),
    # The Assistant side panel (ui/assistant_panel.py, ui/assistant_controller.py).
    DocumentationSection(
        "assistant",
        messages_pages.HEADING_ASSISTANT.text,
        "automation",
        (
            "Ask about your library in plain words. The Assistant reads the Library and "
            "proposes; research starts only when you click, and it never changes files, tags, "
            "Plex or settings."
        ),
        (),
        Workspace.SETTINGS,
        "Open Assistant settings",
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as a lead and a list.
            DocText(
                "Open it with the Assistant button in the top bar or Ctrl+Shift+A. It opens beside "
                "the current workspace, on the right side it shares with Help (one at a time), and "
                "says what it sees: the workspace and the tracks you selected there."
            ),
            bullets(
                "Choose who answers in Settings &gt; AI providers &gt; Assistant: "
                "Claude (Anthropic) with your Anthropic API key, any OpenAI-compatible endpoint "
                "(its address and model, and a key if it needs one) or a model on this computer "
                "through Ollama. Store key… keeps a key in the Windows Credential Manager; it is "
                "sent only to that provider and never shown, logged or exported.",
                "Nothing is sent until you have chosen a provider and confirmed, once, what may be "
                "sent to it.",
                "What is sent: what you type, the workspace and up to 25 selected tracks, and the "
                "results of what the Assistant reads. By default titles, artists, albums and the "
                "other tag values, without folder paths or file names (tracks are named by short "
                "references such as t12); Assistant privacy can allow paths.",
                "Credentials, fingerprints and audio are never sent. The line under the input "
                "always says what is sent and how many tokens this chat has used.",
                "The Assistant reads through the same read-only operations the API and MCP offer "
                "(the Library search, albums, a track's details and proposals, the Review queue, "
                "progress, statistics, recent changes, duplicates and settings) and shows what it "
                "read under each answer. To change something it offers Deep Research of exact "
                "tracks (at most 250): a card asks, for example, Prepare proposals for 43 tracks "
                "with Deep Research? with Start Deep Research and Not now.",
                "Nothing starts without your click, which checks again that the research can run. "
                "Deep Research then researches the tracks under your own album-choice rules and "
                "puts its results in Review as normal proposals, and the card says how many; you "
                "review, approve and apply them as always, with their backup, verification and "
                "Undo.",
                "Not now, a newer offer or a new chat ends an offer that was not started.",
                "Links under an answer show the tracks in Library, open Review on them, or open "
                "Activity or Duplicates. Errors appear as a banner in the panel; nothing is retried"
                " on its own, so no tokens are spent without you.",
                "Stop ends an answer at once. The chat lives only while the window is open; New "
                "chat starts again.",
            ),
            DocTable(
                ("Key", "What it does"),
                (
                    ("<b>Ctrl+Shift+A</b>", "Open or close the Assistant."),
                    ("<b>Enter</b>", "Send the question."),
                    ("<b>Shift+Enter</b>", "Start a new line in the question."),
                    ("<b>Esc</b>", "Close the Assistant and return to where you were."),
                ),
                stretch=(2, 5),
            ),
            DocCallout(
                "safety",
                "Read and propose, nothing more",
                "The Assistant can only call read-only operations and offer Deep Research, "
                "which only your click starts; any other operation is refused in code. It cannot "
                "start research, apply, undo, move to the Recycle Bin, sync Plex or change a "
                "setting. Every change still needs your approval and Apply.",
            ),
        ),
        settings_links=_fields(
            "assistant_enabled",
            "assistant_provider",
            "assistant_claude_model",
            "assistant_model",
            "assistant_endpoint_url",
            "assistant_privacy",
        ),
        action_settings_tab="providers",
    ),
    # 0.8.62: plugins that propose (application/plugin_service.py, Settings > Plugins).
    DocumentationSection(
        "plugins",
        messages_pages.HEADING_PLUGINS.text,
        "settings",
        (
            "Plugins are small reviewed programs that add evidence, checks and reports and "
            "propose changes into Review. They never change a file themselves: what they propose "
            "waits for your approval and Apply."
        ),
        (),
        Workspace.SETTINGS,
        "Open Plugins settings",
        blocks=(
            DocText(
                "A plugin is one signed package (a .mp3cplugin file). Only plugins on the reviewed "
                "list can be installed: the project reads each one, checks every permission it "
                "asks for and signs the list that ships with the app."
            ),
            steps(
                "Open Settings > Plugins > Installed plugins and choose Install…, then the "
                "plugin's package.",
                "Read the preview: the plugin, its version, its author, the reviewed list that "
                "holds it, and every permission it asks for with a tick box and what it means. "
                "Network hosts and reading audio always start unticked.",
                "Tick what it may do; each change checks the plugin again and shows the new "
                "preview. Install installs exactly what the preview shows.",
            ),
            bullets(
                "Update… does the same for a newer version; Enable and Disable switch a plugin "
                "on and off; Remove… shows where its package goes and how many of its proposals "
                "wait, then moves the package to the plugin folder's removed folder (nothing is "
                "deleted). When a plugin is removed decides whether its waiting proposals are "
                "withdrawn.",
                "Permissions… changes what a plugin may do. Unticking (a revoke) takes effect at "
                "once without a confirmation and ends every earlier one, so ticking it again "
                "needs a new preview.",
                "Reading audio together with a network host needs its own grant, Send what it "
                "hears, with a warning that names the hosts.",
                "Each plugin's proposals carry a badge, From a plugin with its name and version. "
                "Full Auto, Approve all and Album mode never approve them; you approve them one "
                "at a time, or with others only when the reviewed list allows it. Apply writes "
                "them with the usual backup, and Undo puts the file back.",
                "A plugin may send at most Proposals per run (500) and Proposals per day (2,000) "
                "proposals by default.",
                "A plugin runs sealed in WebAssembly, from the optional Plugins add-on, in a "
                "process of its own inside the system's sandbox (on Windows an AppContainer of "
                "its own), within Time per batch, Memory per plugin and Processor share per "
                "plugin. It has no files, and it reaches only the network hosts you granted.",
                "Remove plugin sandbox… lists every plugin AppContainer profile the app made "
                "and the plugin-host runtime folder, asks you, removes them and says what it "
                "removed. Installed plugins stay; the next plugin start makes them again.",
                "Every install, update, grant, revoke and removal is recorded in the plugin "
                "journal. The API, MCP and the command line can do the same, with the same "
                "preview and confirmation, unless Automation may install plugins is off.",
            ),
            DocCallout(
                "info",
                "Not running yet",
                "This version installs, grants and removes plugins, guards Review against them "
                "and has the sandbox they run in, but nothing starts a plugin yet. Plugins "
                "allowed is off by default.",
            ),
            DocCallout(
                "safety",
                "Propose, nothing more",
                "Plugins never write files, tags or the database and never see a password or key "
                "the app stores. A change a plugin proposes is written only when you approve it "
                "and Apply, with the usual backup and Undo.",
            ),
        ),
        settings_links=_fields(
            "plugins_allowed",
            "plugin_automation_installs",
            "plugin_proposals_per_run",
            "plugin_proposals_per_day",
            "plugin_batch_time_limit_seconds",
            "plugin_memory_limit_mb",
            "plugin_cpu_limit_percent",
            "plugin_removal_proposals",
            "plugins_developer_mode",
        ),
        action_settings_tab="plugins",
    ),
    # 0.8.62 (phase 5): writing a plugin (examples/plugins, beatneat plugin).
    DocumentationSection(
        "plugin-authoring",
        messages_pages.HEADING_PLUGIN_AUTHORING.text,
        "settings",
        (
            "For plugin authors and the project's reviewer: the templates, the SDK, building a "
            "plugin, checking and packing it, and the reviewer signing step."
        ),
        (),
        Workspace.SETTINGS,
        "Open Plugins settings",
        blocks=(
            DocText(
                "A plugin is a WebAssembly component of the plugin world beatneat:plugin@1.0.0 "
                "with a manifest, plugin.toml, that names its permissions and its contributions: "
                "a source (evidence), a check (findings) or a report (a table), each with typed "
                "options and never a secret."
            ),
            steps(
                "Start from an example in the source's examples/plugins folder: Library "
                "Catalogue Source (one album a batch, a declared network host), Capital Letters "
                "Check (findings and proposals) or Credits Index (a report a page at a time).",
                "Write it in Python on the SDK (examples/plugins/sdk, MIT), with tests on "
                "synthetic data, and a README that says what it does, what it sends where and why "
                "it needs each permission.",
                "Build the component with the pinned componentize-py "
                "(scripts/plugin_author_tools.py build).",
                "Check it: beatneat plugin check <folder> --component plugin.wasm reads the "
                "layout, the manifest, the README, the changelog and the licence, says what it "
                "needs of Memory per plugin and runs it once on synthetic tracks with no network.",
                "Pack it: beatneat plugin key create --role author, then beatneat plugin "
                "pack <folder> --component plugin.wasm --output <package>, signed with the author "
                "key in your keyring.",
            ),
            bullets(
                "To try a plugin before it is reviewed, put its folder in the plugin folder's "
                "development folder and turn on Developer mode.",
                "Only the designated reviewer signs the reviewed list. Use Settings > Plugins > "
                "Installed plugins > Reviewer signing (Create reviewer key…, Export public key…, "
                "Sign a reviewed list…), or beatneat plugin key and plugin review. The preview "
                "shows each plugin's id, version and digests, and signing refuses any other list.",
                "The reviewer key is made in the reviewer's keyring once, is never replaced or "
                "shown, and only its public half leaves it.",
            ),
        ),
        settings_links=_fields("plugins_developer_mode", "plugin_folder", "plugin_memory_limit_mb"),
        action_settings_tab="plugins",
    ),
    BUSINESS_LOGIC_SECTION,
    SETTINGS_DETAILS_SECTION,
    DocumentationSection(
        "settings",
        messages_pages.HEADING_SETTINGS.text,
        "settings",
        (
            "Configure library defaults, fpcalc, providers, naming, artwork, safety, themes, "
            "reduced motion, and redacted diagnostics."
        ),
        (
            "Settings come in fourteen groups, listed on the left under the profile row. A "
            "group shows its essential settings first, section by section, and folds the rest "
            "under Advanced; Always show advanced keeps every fold open.",
            "Sub-groups gather the settings that work together, each in a framed panel with its "
            "own title and one-line description. A setting that depends on another sits under "
            "it, joined by a line, with Used when ... above it while the other is off; the tiles "
            "under a group's title show the switches others wait for and open them.",
            "The search above the groups matches group names, setting names, choices, help "
            "text and the words of each setting's details as each character is typed, folded "
            "settings included; settings found only through their details are listed after the "
            "others. Choose a result with the pointer or press Enter to open its group (and its "
            "Advanced) and focus the related control.",
            messages_settings.LIST_HELP.text,
            messages_settings.HELP.text,
            "The profile row names the starting profile (Recommended is today's defaults; "
            "Careful, Hands-off and Tags only change a few settings) and counts the settings "
            "changed from it. Each one is marked Changed from profile, with a Reset; choosing "
            "another profile sets its values as unsaved changes.",
            "Every setting has an informational: what it decides and which operations read it, "
            "each choice and its effect, the default and why, the settings it works with, when "
            "to change it and what never changes. F1 on a setting opens it in the Help panel and "
            "Shift+F1 shows it as What's This help. Where it adds more than the row shows, a "
            "round i button beside the setting's name opens it beside the setting: Tab reaches "
            "the button just before the setting and Space or Enter opens it; Escape closes it "
            "and returns to the button. A setting whose informational adds only its default has "
            "no button: its row shows the default. Settings in detail lists them all.",
            "A path template takes ten parts, among them the year, the genre and the first letter. "
            "Text between &lt; and &gt; is left out when a part in it has no value. All songs of "
            "an album get the same year and stay in one folder. An album that has a folder keeps "
            "it until you select all its songs in the Library and choose Rename. Its scans, logs "
            "and playlists move along, and the empty old folder goes; Undo brings both back.",
            "Maximum artwork "
            "dimension guidance balances compatibility, quality, and tag size. Required safety "
            "policies are status statements, not switches.",
            "Filename-only naming formats keep every track in its current folder. Formats with "
            "artist/album folders reorganize from the saved library root. The Example and "
            "Review target preview state which behavior will occur.",
            "Featured-artist credit defaults to the primary artist only. An opt-in Naming choice "
            "normalizes a sourced guest as Primary featuring Secondary; raw provider credit "
            "remains in evidence. Saving this preference also updates how existing Review "
            "candidates are presented and approved, without repeating identification.",
            "Library settings can display durations everywhere as decimal seconds or "
            "minutes:seconds.",
            "Changing a setting never saves it. The save bar lists each unsaved change, old "
            "value to new; Discard puts them back and Save (Ctrl+Enter) saves them and reports "
            "Settings saved just now. Validation or Safe Mode reports Not saved with the reason, "
            "so persistence is never implied silently. Leaving Settings with unsaved changes asks "
            "first.",
            "Hover any interactive control for a concise description. Press F1 (or ? outside a "
            "text field) from any workspace to open Help beside it on the focused control's "
            "topic.",
            "Under Where to go from here, Settings shows the saved values by group. Choose a "
            "row to open the control. Use Show all for longer lists. Private details such as "
            "folders show only Set or Not set. The reference in How it works lists every saved "
            "setting with its default and the rule it governs.",
        ),
        Workspace.SETTINGS,
        "Open Settings",
        blocks=(
            DocText(
                "Thirteen categories hold every setting: Library and scanning, Identification "
                "and research, Albums and releases, Tags and names, Covers and art, Duplicates, "
                "Audio and formats, Plex and media servers, AI providers, Automation, Backups "
                "and recovery, Appearance, and Updates and diagnostics. See "
                '<a href="doc:business-logic/settings-reference">the settings reference</a> '
                "for defaults and effects."
            ),
        ),
        settings_links=_fields(
            "theme",
            "font_size",
            "documentation_width",
            "table_row_height_mode",
            "reduced_motion",
            "diagnostics_enabled",
            "diagnostics_file_kib",
            "responsiveness_monitor_enabled",
        ),
    ),
    DocumentationSection(
        "settings-profiles",
        messages_pages.HEADING_SETTINGS_PROFILES.text,
        "settings",
        (
            "Move validated behavioral preferences between installations without copying secrets "
            "or machine-bound paths."
        ),
        (),
        Workspace.SETTINGS,
        "Open Settings",
        blocks=(
            DocText(messages_settings.PROFILE_HELP.text),
            DocText(
                # 0.7.69 (SET-1, SET-2): the schema number and the list come from the code.
                "Export portable profile writes a versioned UTF-8 JSON document (schema "
                f"v{_PROFILE_SCHEMA_NUMBER} of this version). Machine-local values are always "
                "excluded and kept on import, because they name this computer's folders, "
                "programs, credentials and Plex server, or time its background server: "
                f"{_MACHINE_LOCAL_LABELS}."
            ),
            bullets(
                "Import validates the exact schema and every setting, previews each change, and "
                "requires confirmation. Existing local paths and credential references are "
                "preserved.",
                "Older profiles import with defaults for newer settings. Media files and provider "
                "secrets are never read by profile import.",
            ),
        ),
        settings_links=(
            SettingsLink(
                "appearance_diagnostics", "exportSettingsProfileButton", "Export portable profile"
            ),
            SettingsLink("appearance_diagnostics", "importSettingsProfileButton", "Import profile"),
        ),
    ),
    DocumentationSection(
        "maintenance",
        messages_pages.HEADING_MAINTENANCE.text,
        "settings",
        (
            "Keep the application, fpcalc, provider policy, backups, database, and diagnostics "
            "healthy without weakening safety boundaries."
        ),
        (),
        blocks=(
            # 0.8.36 (part DOC): the former paragraphs as headings, lists, a diagram and callouts.
            DocHeading("Keeping it healthy", anchor="maintenance/healthy"),
            bullets(
                "Before upgrading, close active jobs and keep the local data directory and the "
                "configured backup directory available.",
                "Test new builds with a synthetic copy before writable production use.",
                "Keep <code>fpcalc</code> current, review provider terms and quotas, and retain "
                "backups until related transactions are terminal.",
                "Use redacted diagnostic logs when reporting failures.",
                "The <code>smb-check</code> command runs read-only share probes in a bounded child "
                "process and reports reconnection, latency, case collisions, readability, and "
                "identity changes without creating files on the share.",
            ),
            DocCallout(
                "warning",
                "Keep secrets out of logs and settings",
                "Do not place secrets in logs, screenshots, repository files, or ordinary "
                "settings fields. Keys and tokens belong in the Windows Credential Manager, "
                "through each <b>Store…</b> button.",
            ),
            # 0.8.61: Test beside each stored key (application/credential_test.py).
            DocText(
                "<b>Test a stored key.</b> Once a key is set, <b>Test</b> beside it sends one "
                "small signed-in request and shows the answer in the row: <b>OK: the key "
                "works</b>, with the account name where the service gives one, or what went "
                "wrong (rejected, expired, no permission, rate-limited, can't reach the service "
                "or timed out). <b>Cancel</b> ends a running test. It works in a read-only "
                "window "
                "and never shows the key. A test follows the network rule of the feature that "
                "uses the key: Network privacy for the identification services, each media "
                "server's Enabled switch, Offer the Assistant for AI keys, and only Safe Mode "
                "for Plex and GitHub. AudD checks the prepaid balance, so no recognition credit "
                "is spent."
            ),
            DocHeading("Updates and diagnostics", anchor="maintenance/appearance"),
            bullets(
                messages_settings.BACKUP_HELP.text,
                messages_settings.RECOVERY_PANEL_HELP.text,
                "<b>Updates and diagnostics</b> can export or clear a privacy-filtered local "
                "crash report, create a verified application-database backup, stage a "
                "restore for the next start, and check GitHub for a newer release.",
                "When the desktop writes, Activity shows the backup destination, copying and "
                "verification. Home shows the running backup and its result. Take over "
                "writing to use the backup and restore controls in a read-only window.",
                "When other work holds a maintenance action, the control names the job.",
                "<b>Safe Mode</b> is session-only and disables network, settings persistence, and "
                "media writes.",
                "<b>Text size</b> offers five choices from Small to Large. Saving it updates the "
                "application's text at once; table and list rows follow <b>Row height</b> "
                "(Compact, Standard, Comfortable or Spacious), scaled by the text size, so no "
                "text or checkbox is clipped.",
            ),
            DocText("<b>Update checks.</b>"),
            DocText(
                "Update checks decides when BeatNeat checks on its own "
                "(Only when I check, At each start, Daily by default: at start when the last check "
                "is older than 24 hours, then every 24 hours while it runs, or Weekly); the "
                "desktop and the background server both schedule them and share one record "
                "of the last check, so a restart does not check again."
            ),
            bullets(
                "A scheduled check runs in the background and waits while a job or a maintenance "
                "action runs; a failed one is retried after 15 minutes, doubling to at most 6 "
                "hours, quietly (no dialog).",
                "Releases to check decides what is reported: Pre-releases too (default, because "
                "every BeatNeat release is published as a GitHub pre-release; a pre-release is "
                "announced with its release page only) or Final releases only.",
                "A newer release shows a notice in the activity strip and enables Open Release "
                "Page. An installer is offered only for an immutable, final, digest-bound, "
                "attested release. BeatNeat announces new versions without installing them.",
                "The BeatNeat check uses only GitHub's API. SQLite has a separate check on the "
                "same schedule. A source installation can update SQLite automatically. Neither "
                "check sends library data or depends on Network privacy. Safe Mode runs no "
                "scheduled check.",
            ),
            DocText(
                "<b>GitHub token</b> (optional): it raises GitHub's rate limit for update checks, "
                "and while the repository is private (or for a private fork) GitHub answers an "
                "anonymous check 'not found', so no release is visible without it."
            ),
            steps(
                "Create a fine-grained personal access token on GitHub (repository access: only "
                "DanTheRealMan/beatneat; permissions: Contents: Read-only, with Metadata: "
                "Read-only).",
                "Use <b>Change…</b> on the GitHub token row, then save settings.",
            ),
            bullets(
                "The token is kept in the Windows Credential Manager (settings hold only its "
                "reference, <code>keyring:beatneat/github</code>), is never shown, exported or "
                "logged, and every update check sends it to api.github.com only.",
                "A refused token, a rate limit or a token that cannot be read is named in the "
                "status line. <b>Remove Token</b> removes it after a confirmation.",
            ),
            DocHeading("One writer at a time", anchor="maintenance/writer-lease"),
            DocText(
                "The local HTTP API and MCP servers take a database writer lease at startup and "
                "renew it every 20 seconds (it expires after 90). A second server started while "
                "the lease is fresh runs read-only and names the holder; short-lived commands are "
                "unaffected."
            ),
            packaged_diagram("writer-lease"),
            bullets(
                "This window takes the lease too. Started while a server writes, it opens "
                "read-only (in the title, and a <b>Read-only</b> chip in the top bar) and leaves "
                "startup recovery to that server; a change made after the server stopped takes "
                "the lease and recovers first.",
                "<b>Take over writing…</b> (the Read-only chip's menu or the read-only notice) "
                "asks a local background server holding the lease to drain and exit after a "
                "confirmation, then takes the lease. A running batch finishes first. "
                "By default the desktop restarts the server when you close the window.",
                "It says what the server is running and by default waits until the server has run "
                "nothing for 2 minutes (<b>Drain now</b> asks at once). When the server has not "
                "exited in time (or the wait was stopped), the <b>Still read-only</b> notice "
                "offers <b>Let the server continue</b> (cancel the drain), so the server accepts "
                "writes again.",
                "For a library move or a choice of libraries, keep the server stopped. Once "
                "the desktop can save changes, open <b>Settings &gt; Automation &gt; Automation "
                "access &gt; Advanced</b>. Set <b>After a take-over, on close</b> to "
                "<b>Leave it stopped</b> and click <b>Save</b>. Close BeatNeat and open only "
                "the desktop again without signing out.",
                "<b>Hand writing to the server…</b> works the other way round: while this window "
                "writes and a read-only background server runs on this computer, the top bar shows "
                "<b>Writing here</b> with the action in its menu (also in Settings, beside the "
                "take-over times). Once nothing runs here (it offers to wait, or to cancel), the "
                "server takes writing and this window becomes read-only; changes that can run on "
                "the server go through it. When the server has not taken writing within 30 "
                "seconds, this window takes it back and says so.",
                "A server recovers interrupted writes whenever it takes the lease, also when it "
                "got it only after the previous process exited, and refuses writes until then "
                "(HTTP 503 <code>writer_lease_unavailable</code>, <code>writer_recovering</code> "
                "or <code>writer_draining</code>, never a 500).",
                "For a deploy, <code>beatneat automation drain</code> refuses new writes, lets "
                "the batch in flight finish and exits the server.",
                "Starts skip the whole-database foreign-key check unless a migration ran, and "
                "startup recovery skips the recovery-required entries it already judged while "
                "nothing about them changed.",
            ),
            DocHeading("Long jobs on the server", anchor="maintenance/runs"),
            bullets(
                "A long job can run in the background on the server (<code>beatneat "
                "automation runs submit</code>, or a run an automation client submits). The server "
                "keeps its progress per track, each track's receipt and the result, so a closed "
                "terminal or a crashed client loses nothing.",
                "A run has Pause, Continue and Cancel: Pause holds it at its next safe point, "
                "between tracks or files, and keeps its progress, so Continue picks it up, after "
                "a restart too; Cancel (it asks first) ends it and discards its progress, and "
                "what it already wrote stays, with its Undo. A run a stopped server left is shown "
                "as interrupted, and finished runs are kept for Run retention.",
                "Research beside writes lets the server research other tracks while it writes a "
                "Full Auto batch, never a track it is writing; both share the provider limits, "
                "and a drain with <code>--stop-runs</code> pauses both at their next track.",
            ),
            DocText(
                "<b>Full Auto's dry-run plan</b> lists for "
                "each track what Full Auto would do (its evidence tier, the route, the fields it "
                "writes and keeps, the hold reason, the candidate and the cover) from the tool's "
                "own rules, writing nothing: each track's decision runs in a database transaction "
                "that is rolled back."
            ),
            DocText(
                "A reviewed decisions document then runs as one resumable <b>tranche job</b> "
                "(preview a tranche, then carry it out):"
            ),
            steps(
                "a pilot is written and checked first;",
                "a gate stops the job when the pilot fails (Tranche gate failures);",
                "the rest runs in planned Full Auto batches (Full Auto batch);",
                "the Plex check, then the deferred items are finished;",
                "every untouched file is hash-checked, and one receipt is written (reading the "
                "tranche shows it).",
            ),
            DocCallout(
                "info",
                "For contributors",
                "Run formatting, lint, strict typing, the full test suite, isolated-wheel smoke "
                "tests, and exact-tree artifact verification. Update the project status, the user "
                "guide, and <code>docs/business-logic.md</code> with every behavior change.",
            ),
            DocTable(
                ("Control", "What it does"),
                (
                    (
                        "<b>Database backup · Back up… / Restore…</b>",
                        "Back up committed application state or stage a verified restore for the "
                        "next launch. Activity shows copying and verification, with Cancel for "
                        "a partial backup. Home records the backup once it is verified.",
                    ),
                    (
                        "<b>Crash report · Export… / Clear</b>",
                        "Save or delete the privacy-filtered local crash report.",
                    ),
                    (
                        "<b>BeatNeat updates · Check now / Release page</b>",
                        "Check GitHub now (Update checks also runs it on a schedule) and open "
                        "the verified page of a newer release.",
                    ),
                    (
                        "<b>Change… / Remove Token</b>",
                        "Store the optional GitHub token in the Windows Credential Manager, or "
                        "remove it there (it raises the rate limit; a private repository or "
                        "fork needs it).",
                    ),
                    (
                        "<b>Settings file · Export… / Import…</b>",
                        "Move validated preferences between installations.",
                    ),
                    (
                        "<b>Review eligible backups / Clear all backups</b>",
                        "Preview old backups "
                        "for manual cleanup, or clear every safe terminal backup.",
                    ),
                ),
                stretch=(2, 4),
            ),
        ),
        settings_links=(
            SettingsLink(
                "appearance_diagnostics", "databaseBackupButton", "Create database backup"
            ),
            SettingsLink(
                "appearance_diagnostics", "exportCrashReportButton", "Export crash report"
            ),
            SettingsLink(
                "appearance_diagnostics", "checkUpdatesButton", "Check for verified updates"
            ),
            SettingsLink("appearance_diagnostics", "updateCheckScheduleComboBox", "Update checks"),
            SettingsLink(
                "appearance_diagnostics", "updateCheckReleasesComboBox", "Releases to check"
            ),
            SettingsLink("appearance_diagnostics", "githubCredentialRefEdit", "GitHub token"),
            SettingsLink("safety", "clearAllBackupsButton", "Clear all backups"),
            SettingsLink("safety", "reviewBackupRetentionButton", "Review eligible backups"),
        ),
    ),
    # 0.8.61: where data is kept and how it moves (the short form of docs/data-model.md).
    YOUR_DATA_SECTION,
    # 0.8.x (unreleased, part X): AI and command-line examples, after the automation material.
    AI_EXAMPLES_SECTION,
    # 0.8.36 (part DOC): the glossary, last, as the reference of the words above.
    GLOSSARY_SECTION,
)


def _task_section(topic: str, *, display: bool = False) -> DocumentationSection:
    task = TASKS[topic]
    return DocumentationSection(
        topic,
        task.title() if display else task.title.text,
        "documentation",
        task.summary() if display else task.summary.text,
        (),
        task.workspace,
        blocks=(bullets(*(point() if display else point.text for point in task.points)),),
        settings_links=_fields(
            *(
                ("full_auto_processing_enabled", "full_auto_moderate_evidence")
                if topic == "full-auto"
                else FIELDS.get(task.tool, ())
            )
        ),
    )


_BY_TOPIC = {s.section_id: s for s in _CHAPTERS}
_BY_TOPIC.update({topic: _task_section(topic) for topic in TASKS})
DOCUMENTATION_SECTIONS = tuple(
    _BY_TOPIC[topic] for _, topics in DOCUMENTATION_CHAPTERS for topic in topics
)

SECTION_IDS: frozenset[str] = frozenset(section.section_id for section in DOCUMENTATION_SECTIONS)
SECTION_ANCHORS: frozenset[str] = frozenset(
    block.anchor
    for section in DOCUMENTATION_SECTIONS
    for block in section.blocks
    if isinstance(block, DocHeading) and block.anchor
)


def _section_names(section: DocumentationSection) -> tuple[str, ...]:
    """A section's id and its sub-heading anchors, in reading order."""

    return (
        section.section_id,
        *(
            block.anchor
            for block in section.blocks
            if isinstance(block, DocHeading) and block.anchor
        ),
    )


# 0.8.x (faster start-up): every section id and sub-heading anchor in reading order, and the
# index (in DOCUMENTATION_SECTIONS) of the section that holds each, known before any is built.
SECTION_ORDER: tuple[str, ...] = tuple(
    name for section in DOCUMENTATION_SECTIONS for name in _section_names(section)
)
_SECTION_OF: dict[str, int] = {
    name: index
    for index, section in enumerate(DOCUMENTATION_SECTIONS)
    for name in _section_names(section)
}
# 0.8.61: the words Back and Forward use for a part of the guide (a section's title, or a
# sub-heading's text).
_PART_TITLES: dict[str, str] = {
    **{
        block.anchor: block.text
        for section in DOCUMENTATION_SECTIONS
        for block in section.blocks
        if isinstance(block, DocHeading) and block.anchor
    },
    **{section.section_id: section.title for section in DOCUMENTATION_SECTIONS},
}


class DocumentationLinkButton(QPushButton):
    """Compact, consistent deep link to one in-app documentation section."""

    def __init__(self, section_id: str, open_section: Callable[[str], None]) -> None:
        super().__init__()
        self.section_id = section_id
        self.setObjectName("documentationLinkButton")
        self.setIcon(navigation_icon("documentation"))
        self.setIconSize(QSize(18, 18))
        self.setFixedSize(28, 28)
        self.setAccessibleName(msg.ACTIVITY_JOURNAL_HELP_NAME())
        self.setToolTip(msg.ACTIVITY_JOURNAL_HELP_TIP())
        self.clicked.connect(lambda: open_section(section_id))


@dataclass(slots=True)
class _SectionBuild:
    """How far one section of the guide is built: its frame (``panel``, with its title, summary
    and paragraphs), then its blocks one by one (``blocks``; its related links last)."""

    pieces: tuple[DocBlock, ...]
    panel: QFrame | None = None
    body: QVBoxLayout | None = None
    # The frame's last widget that takes the focus (its summary or last paragraph): the Tab
    # order's anchor of the section's first block.
    frame_focus: QWidget | None = None
    blocks: list[QWidget | None] = field(default_factory=list)
    # Whether something in each built block takes the focus (its Tab-order anchor).
    block_focus: list[bool] = field(default_factory=list)
    # 0.8.x (unreleased, part U): about the height of what is not built yet, in its place: the
    # whole section (in the guide's column) until its frame is built, then one per block not
    # built yet (in its body, where the block goes).
    placeholder: QWidget | None = None
    holders: list[QWidget | None] = field(default_factory=list)

    @property
    def done(self) -> bool:
        return self.panel is not None and all(block is not None for block in self.blocks)


DOCUMENTATION_WIDTH_CHOICES: tuple[tuple[str, DocumentationWidth], ...] = (
    ("Automatic", "automatic"),
    ("Comfortable", "comfortable"),
    ("Wide", "wide"),
    ("Full window", "full"),
)
CONTENTS_WIDTH = 250
# Section margins, body margins and column margins, respectively.
BODY_INSET = 16 + 16 + 42 + 8
COLUMN_INSET = 18 + 24
_UNLIMITED_WIDTH = 16_777_215


_READING_PLANS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="documentation-layout")
_ReflowLines = dict[tuple[int, int], tuple[int, float]]


@dataclass(frozen=True, slots=True)
class _Reflow:
    width: int
    limit: int
    chars: tuple[int, int]


@dataclass(slots=True)
class _ReflowTarget:
    piece: tuple[int, int]
    group_block: int | None
    requested: bool = False
    widget: QWidget | None = None

    def reset(self) -> None:
        self.requested = False
        self.widget = None


@dataclass(slots=True)
class _ReadingBookmark:
    target: _ReflowTarget
    offset: int


@dataclass(slots=True)
class _GuideSelection:
    target: _ReflowTarget
    path: tuple[int, ...]
    anchor: int
    cursor: int
    expected_focus: QWidget | None = None


class _GuideLayoutCheck(QObject):
    """Check guide geometry after Qt has delivered its ordinary layout requests."""

    _CHECK = QEvent.Type(QEvent.registerEventType())

    def __init__(self, parent: QObject, check: Callable[[], None]) -> None:
        super().__init__(parent)
        self._check = check
        self._pending = False

    def post(self) -> None:
        if not self._pending:
            self._pending = True
            QCoreApplication.postEvent(
                self, QEvent(self._CHECK), Qt.EventPriority.LowEventPriority.value
            )

    def event(self, event: QEvent) -> bool:
        if event.type() == self._CHECK:
            self._pending = False
            self._check()
            return True
        return super().event(event)


def _child_widgets(widget: QWidget) -> list[QWidget]:
    return widget.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)


def _child_path(root: QWidget, widget: QWidget) -> tuple[int, ...]:
    path: list[int] = []
    while widget is not root:
        parent = widget.parentWidget()
        if parent is None:
            raise ValueError("The selected guide widget is outside its text block.")
        path.append(_child_widgets(parent).index(widget))
        widget = parent
    return tuple(reversed(path))


class _GuideSurface(QWidget):
    """The scroll area's permanent widget, sized by the active reading column."""

    column: _GuideColumn | None = None


class _GuideColumn(QWidget):
    """The guide's column (0.8.34, part SC): its size hint is its height at its own width.

    The scroll area asks the column's size hint each time it sets its scroll range. Qt's own
    hint is the height at the column's natural width (its widest diagram or code block), a
    second width beside the one it is laid out at, and each layout keeps the height of one
    width only: every built section's paragraphs were laid out again at the other width each
    time (0.07-0.2 s per ask with most of the guide built).
    """

    def sizeHint(self) -> QSize:
        if self.held_width is not None:
            return self.size()
        width = self.laid_out_width()
        height = self.heightForWidth(width) if self.layout() is not None else -1
        return QSize(width, max(0, height))

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest and self.layout() is not None:
            if self.held_width is not None:
                return True  # the drag must not activate the old tree's layout
            # 0.8.34: a block that changed height after the guide's own layout (Qt lays out
            # what lies inside a block on a later event-loop turn) refits the column, instead of
            # the column's layout squeezing its pieces into the old height, which moved the part
            # being read up the screen (seen under load in CI).
            view = self.viewport()
            width = self.laid_out_width()
            height = max(view.height() if view is not None else 0, self.heightForWidth(width))
            if self.width() != width or self.height() != height:
                self.resize(width, height)
        return super().event(event)

    def viewport(self) -> QWidget | None:
        surface = self.parentWidget()
        return surface.parentWidget() if surface is not None else None

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        surface = self.parentWidget()
        if isinstance(surface, _GuideSurface) and surface.column is self:
            surface.resize(event.size())

    # 0.8.36 (part RB): the width a drag of the window's border holds the
    # column at (``DocumentationWorkspace``), or None.
    held_width: int | None = None

    def hold_layout(self) -> None:
        self.held_width = self.width()
        layout = self.layout()
        if layout is not None:
            # Qt can activate the layout before delivering QWidget's LayoutRequest.
            layout.setEnabled(False)

    def release_layout(self) -> None:
        self.held_width = None
        layout = self.layout()
        if layout is not None:
            layout.setEnabled(True)

    def laid_out_width(self) -> int:
        """The width the scroll area gives the column: its view's, or its minimum when that
        is wider (a wide table); 600 before it has a view. During a drag, the width it is held
        at (0.8.36)."""

        view = self.viewport()
        width = view.width() if view is not None and view.width() > 0 else self.width()
        if self.held_width is not None:
            return self.held_width
        width = max(width, self.minimumSizeHint().width())
        return width if width > 0 else 600


@dataclass(slots=True)
class _Batch:
    """Pieces built in one go: the piece the view keeps and its place before the batch."""

    shown: tuple[tuple[int, int], QWidget] | None
    top: int
    # Whether a piece was placed above the view's top piece.
    above: bool = False


def _section_policy(section: DocumentationSection) -> QSizePolicy.Policy:
    """A section frame's vertical size policy (0.8.x, unreleased, part X).

    A section's size hint is its height at its widest child's width: a diagram's 960 px, or a
    code block's. In a narrower column it needs more height than that, and Maximum held it to the
    hint, squeezing its blocks: paragraphs of How it works, Deep Research, Plex, Apply and the
    audio integrity check lost their last lines (8,854 px short in How it works at 1366 x 768,
    14,310 px at 1024 with Large text), and an opened example card's list items their second
    line. Such a section is Preferred; the column's stretch takes any spare space. The others
    keep Maximum, which they never exceed: Preferred everywhere changed how Settings in detail
    fills while it opens (two scroll-range changes instead of one, once by 42,000 px).

    0.8.62: a paragraph longer than :data:`LONG_PARAGRAPH` characters counts as wide too. A
    word-wrapped label's size hint is its height at a width of its own choosing, wider than the
    column for a very long paragraph: Portable settings profiles, whose list of the settings
    kept on this computer grew to about 2,800 characters with browser Review's and the plugins'
    settings, was held 42 px short of its last line at Medium text.

    A two-column Settings footer can also give the section a wider hint than the reading
    column. Allow the text above it to grow when it wraps, including after Show all."""

    wide = bool(section.settings_links) or any(
        isinstance(block, (DocDiagram, DocCode))
        or (isinstance(block, DocCollapsible) and block.style == "card")
        or (isinstance(block, DocText) and len(_plain_text(block.text)) > LONG_PARAGRAPH)
        for block in section.blocks
    )
    return QSizePolicy.Policy.Preferred if wide else QSizePolicy.Policy.Maximum


# 0.8.62: a paragraph of more characters than this sizes its section like a diagram does (see
# _section_policy); the guide's other paragraphs stay under 700.
LONG_PARAGRAPH: Final = 1_000


def _plain_text(html_text: str) -> str:
    """A paragraph's text without its markup, for its length."""

    return re.sub(r"<[^>]+>", "", html_text)


GUIDE_FOOTERS = guide_footers(
    DOCUMENTATION_SECTIONS,
    tuple(section_id for _, sections in DOCUMENTATION_CHAPTERS for section_id in sections),
)


def _current_setting_anchor(section_id: str) -> str:
    if section_id.startswith(SETTINGS_DETAILS_PREFIX):
        _, separator, field = section_id.removeprefix(SETTINGS_DETAILS_PREFIX).partition("/")
        if separator and (reference := SETTINGS_BY_FIELD.get(field)) is not None:
            return f"{SETTINGS_DETAILS_PREFIX}{reference.placement.group}/{field}"
    return section_id


def _setting_group_anchor(section_id: str) -> str | None:
    """The Settings in detail group heading of a setting's paragraph anchor
    (``settings-details/<group>/<field>`` -> ``settings-details/<group>``), when that group
    exists; else None (0.8.37, part LE)."""

    if not section_id.startswith(SETTINGS_DETAILS_PREFIX):
        return None
    group, separator, field = section_id.removeprefix(SETTINGS_DETAILS_PREFIX).partition("/")
    anchor = f"{SETTINGS_DETAILS_PREFIX}{group}"
    return anchor if separator and field and anchor in _SECTION_OF else None


def section_title(section_id: str) -> str:
    """The title of the guide's part ``section_id`` (a section, a sub-heading, or a setting's
    paragraph: its group's heading); "" for none (0.8.61: Back and Forward's tooltips)."""

    section_id = _current_setting_anchor(section_id)
    if section_id in _TITLES:
        return _TITLES[section_id]()
    title = _PART_TITLES.get(section_id)
    if title is None:
        title = _PART_TITLES.get(_setting_group_anchor(section_id) or "", "")
    return title


def _reader_sections() -> tuple[DocumentationSection, ...]:
    """Resolve the guide at display time. Keep English anchors and search sources stable."""

    messages = (
        routes.INBOX,
        routes.AVAILABLE,
        routes.RESEARCH,
        routes.CHECK_UNDO,
        routes.FINDINGS,
        routes.TOOLS,
        routes.MOVED,
        routes.HELP_ROUTE_ALBUM,
        routes.BOXES,
        routes.WORKSHOP,
        messages_pages.GUIDE_TOGETHER,
        messages_pages.GUIDE_QUEUE,
        messages_pages.ACTIVITY_RESULT_HELP,
        messages_pages.ANALYTICS_HELP,
        messages_pages.ANALYTICS_FILTER_HELP,
        messages_pages.ANALYTICS_READ_HELP,
        messages_settings.LIST_HELP,
        messages_settings.HELP,
        messages_settings.PROFILE_HELP,
        messages_settings.BACKUP_HELP,
        messages_settings.RECOVERY_PANEL_HELP,
        msg.SPLIT_HELP_FIT,
        msg.SPLIT_HELP_INTRO,
        msg.SPLIT_HELP_UNDO,
        messages_pages.GUIDE_SPLIT_SUMMARY,
        messages_pages.GUIDE_OPEN_TOOLS,
        messages_pages.GUIDE_SPLIT_START,
        messages_pages.GUIDE_SPLIT_FITS,
        messages_pages.GUIDE_SPLIT_CUE,
        messages_pages.GUIDE_SPLIT_LETTERS,
        messages_pages.GUIDE_SPLIT_CHECK,
        messages_pages.GUIDE_SPLIT_TAGS,
        messages_pages.GUIDE_SPLIT_NAMES,
        messages_pages.GUIDE_SPLIT_LEFT,
        messages_pages.GUIDE_SPLIT_CUT,
        messages_pages.GUIDE_SPLIT_VERIFY,
        messages_pages.GUIDE_SPLIT_CANCEL,
        messages_pages.GUIDE_SPLIT_LIBRARY,
        messages_pages.GUIDE_SPLIT_MOVE,
        messages_pages.GUIDE_SPLIT_AUTO,
        messages_pages.GUIDE_SPLIT_NEEDS,
        messages_pages.GUIDE_SPLIT_FFMPEG,
        messages_pages.GUIDE_COPIES_COMPARE,
        messages_pages.GUIDE_COPIES_LIST,
        messages_pages.GUIDE_COPIES_HISTORY,
        messages_pages.GUIDE_GROUPS,
        messages_pages.GUIDE_PROFILES,
        messages_pages.GUIDE_SAVING,
        messages_pages.GUIDE_BACKUP,
        messages_pages.GUIDE_CRASH,
        messages_pages.GUIDE_UPDATE,
        messages_pages.GUIDE_FILE,
    )
    if not viewing_draft():
        return DOCUMENTATION_SECTIONS
    notes = {message.text: message() for message in messages}

    def line(text: str) -> str:
        # Only the source supplies markup. Keep the link and table emphasis outside catalogs.
        if text.startswith(_AUTOMATION + ": "):
            return (
                _AUTOMATION
                + ": "
                + notes.get(text[len(_AUTOMATION) + 2 :], text[len(_AUTOMATION) + 2 :])
            )
        plain = text.replace("<b>", "").replace("</b>", "")
        if plain not in notes:
            return text
        if text == f"<b>{plain}</b>":
            return f"<b>{notes[plain]}</b>"
        return notes[plain]

    def reading_block(block: DocBlock) -> DocBlock:
        if isinstance(block, DocTable):
            if block.rows == guide_groups():
                return replace(block, rows=guide_groups(display=True))
            return replace(
                block, rows=tuple(tuple(line(cell) for cell in row) for row in block.rows)
            )
        if isinstance(block, DocList):
            return replace(
                block, items=tuple(replace(item, text=line(item.text)) for item in block.items)
            )
        if isinstance(block, DocCallout):
            return replace(block, title=line(block.title), text=line(block.text))
        if isinstance(block, (DocText, DocHeading)):
            return replace(block, text=line(block.text))
        return block

    sections = []
    for section in DOCUMENTATION_SECTIONS:
        if section.section_id in TASKS:
            section = _task_section(section.section_id, display=True)
        elif section.section_id == "settings-details":
            section = reader_settings(section)
        elif section.section_id in {
            "overview",
            "library",
            "tools",
            "review",
            "deep-research",
            "analytics",
            "maintenance",
            "settings",
            "settings-profiles",
            "duplicates",
            "split-albums",
        }:
            section = replace(
                section,
                summary=line(section.summary),
                details=tuple(map(line, section.details)),
                action_label=line(section.action_label) if section.action_label else None,
                blocks=tuple(map(reading_block, section.blocks)),
            )
        sections.append(replace(section, title=_TITLES[section.section_id]()))
    return tuple(sections)


def _pieces(section: DocumentationSection) -> tuple[DocBlock, ...]:
    return (*section.blocks, GUIDE_FOOTERS[section.section_id])


class DocumentationWorkspace(QWidget):
    """Readable overview, walkthrough, function reference, and maintenance guide.

    0.8.x (faster start-up): the guide (31 sections, about 3,700 widgets, a third of the
    window's) is built as it is read, a piece at a time: a section's frame (its title, summary
    and paragraphs) and each of its blocks (a table, a list, a diagram...). Opening it fills the
    contents and builds the part it opens on and what follows it; scrolling builds what comes
    near the view, below or above it, a few pieces per event-loop turn (a piece built above what
    is shown leaves the view where it was), so the scroll bar covers what is built so far.
    Opening any part (the contents, a ``doc:`` link, Help's "Open the full guide") builds it at
    once. ``build_all`` builds everything now (tests, screenshots).

    0.8.x (unreleased, part U): the guide used to stream the content in over time: the
    scroll range grew with every piece and what came into view was built while it was read.
    Opening a part now builds about ``AHEAD_SCREENS`` screens from it at once (``OPEN_SECONDS`` at
    most), what is not built yet keeps a placeholder of about its height
    (``documentation_estimates``), so the scroll range is close to its final size from the first
    paint, and what scrolling brings near the view (a screen above it, a screen below it) is
    built in batches (``FILL_SECONDS`` per turn) before it is seen. Each batch keeps the view
    where it was. The rest waits until it is read: building all of it costs the window several
    seconds of half-second pauses (every block placed lays its whole section out again).
    """

    workspace_requested = Signal(int)
    # (Settings tab key, control object name or ""): open Settings on that exact control.
    settings_requested = Signal(str, str)
    # 0.8.x (faster start-up): a section's frame was placed (its panel).
    section_built = Signal(QWidget)
    # 0.8.x: widgets were added to the guide (a section's frame or one of its blocks): the window
    # gives their buttons icons and their controls hover help, as for the pages it builds.
    widgets_built = Signal(QWidget)
    reflow_finished = Signal()
    # 0.8.61: a part was opened (a section, a heading or a setting's paragraph): Back and
    # Forward record it (ui/navigation_places.py).
    section_opened = Signal(str)

    # Opening a part builds about this many screens from it at once: the view always, the screen
    # below it for at most OPEN_SECONDS (0.8.34: 0.35 s for both before; the rest follows a batch
    # per turn, FILL_SECONDS).
    AHEAD_SCREENS = 2.0
    OPEN_SECONDS = 0.06
    # Scrolling: what comes within a screen above or below the view, a batch per turn.
    FILL_SECONDS = 0.05
    REFLOW_INTERVAL_MS = 24
    # The placeholders are sized again only when the pixels a line takes moved this much.
    RESCALE_SHARE = 0.4

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        width_mode: DocumentationWidth = "automatic",
        settings: UserSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self.width_mode = width_mode
        self._settings = settings
        self._prose_limit = _UNLIMITED_WIDTH
        # 0.8.61: the part last opened (Back and Forward return to it).
        self._current_section = "overview"
        self.setObjectName("documentationPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 12)
        outer.setSpacing(12)

        title_row = QHBoxLayout()
        title = QLabel("Documentation")
        title.setObjectName("documentationTitle")
        title.setAccessibleName("Documentation workspace")
        title_row.addWidget(title)
        title_row.addStretch(1)
        shortcut = QLabel("F1 or ? opens Help beside any workspace")
        shortcut.setObjectName("documentationShortcutHint")
        title_row.addWidget(shortcut)
        self.contents_search = QLineEdit()
        self.contents_search.setObjectName("documentationContentsSearch")
        self.contents_search.setAccessibleName("Search the guide")
        self.contents_search.setPlaceholderText("Search the guide")
        self.contents_search.setToolTip("Filter the guide's contents by title or heading (Ctrl+F).")
        enable_search_clear(self.contents_search)
        self.contents_search.setMinimumHeight(28)
        self.contents_search.setMaximumWidth(260)
        title_row.addWidget(self.contents_search, 1)
        find = QShortcut(QKeySequence("Ctrl+F"), self)
        find.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find.activated.connect(self._focus_contents_search)
        self.contents_toggle = QPushButton("Hide contents")
        self.contents_toggle.setObjectName("documentationContentsToggle")
        self.contents_toggle.setCheckable(True)
        self.contents_toggle.setChecked(True)
        self.contents_toggle.setMinimumHeight(24)
        self.contents_toggle.setToolTip("Show or hide the guide's table of contents.")
        self.contents_toggle.toggled.connect(self._show_contents)
        title_row.addWidget(self.contents_toggle)
        outer.addLayout(title_row)

        reading_area = QHBoxLayout()
        reading_area.setSpacing(8)
        outer.addLayout(reading_area, 1)

        self._contents_panel = QFrame()
        self._contents_panel.setObjectName("documentationContentsPanel")
        self._contents_panel.setFixedWidth(CONTENTS_WIDTH)
        contents_layout = QVBoxLayout(self._contents_panel)
        contents_layout.setContentsMargins(8, 8, 8, 8)
        contents_layout.setSpacing(4)
        contents_label = QLabel("Contents")
        contents_label.setObjectName("documentationContentsLabel")
        contents_layout.addWidget(contents_label)
        self.contents = DocumentationContents()
        contents_layout.addWidget(self.contents, 1)
        self._contents_empty = QLabel("No sections match.")
        self._contents_empty.setObjectName("documentationContentsEmpty")
        self._contents_empty.setWordWrap(True)
        self._contents_empty.hide()
        contents_layout.addWidget(self._contents_empty)
        self.contents_search.textChanged.connect(self.contents.filter)
        self._found_item: QTreeWidgetItem | None = None
        self.contents_search.textChanged.connect(self._new_search)
        self.contents_search.installEventFilter(self)
        self.contents.match_count_changed.connect(
            lambda count: self._contents_empty.setVisible(count == 0)
        )
        reading_area.addWidget(self._contents_panel)

        scroll = QScrollArea()
        scroll.setObjectName("documentationScroll")
        # 0.8.34 (part SC): the guide sizes its column itself (_fit_column). A resizable scroll
        # area measured the column at two widths (with and without its scroll bar) on every
        # layout request, and each layout keeps one width's height: every built section was
        # laid out again each time (about 0.1 s per request with the guide built, many per open).
        scroll.setWidgetResizable(False)
        scroll.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._surface = _GuideSurface()
        self._new_content()
        self._section_widgets: dict[str, QWidget] = {}
        # 0.7.71: the collapsed group right after an anchored heading, expanded when the anchor
        # is opened (Settings in detail).
        self._collapsibles: dict[str, CollapsibleWidget] = {}
        # 0.8.x: how far each section is built and whether the guide was opened; the timer
        # builds what scrolling brought near the view (on the next event-loop turn).
        self._reader_guide = _reader_sections()
        self._sections = [_SectionBuild(_pieces(section)) for section in self._reader_guide]
        self._started = False
        self._show_timer = deferred_layout_timer(self, self._prepare_visible)
        self._filler = QTimer(self)
        self._filler.setObjectName("documentationSectionBuilder")
        self._filler.setSingleShot(True)
        self._filler.setTimerType(Qt.TimerType.PreciseTimer)
        # 1 ms: a turn of its own, after the event loop laid the last piece out.
        self._filler.setInterval(1)
        self._filler.timeout.connect(self._fill_view)
        # 0.8.x (unreleased, part U): the pixels an estimated line takes (learnt, and the one
        # the placeholders use), each piece's estimated lines, and a batch being built.
        self._scale = LineScale(float(self.fontMetrics().lineSpacing()))
        self._lines: dict[tuple[int, int], tuple[int, float]] = {}
        self._applied: tuple[float, tuple[int, int]] | None = None
        # The characters a line holds (prose, a table), while all placeholders are sized.
        self._line_widths: tuple[int, int] | None = None
        self._batch: _Batch | None = None
        # 0.8.34: the piece the last batch kept, where it left it, and the scroll position then
        # (see _restore_kept_view; 0.8.61: also put back when a late layout moves it).
        self._kept_view: tuple[QWidget, int, int] | None = None
        # 0.8.34 (part SC): the piece at the top of the view (and how far below the view's top
        # it started) when a style sheet change let go of the built guide, shown again next, and
        # the Show/Hide groups that were open then.
        self._restore: tuple[tuple[int, int], int] | None = None
        self._bookmark: _ReadingBookmark | None = None
        self._selection: _GuideSelection | None = None
        self._reflow_anchor: tuple[tuple[int, int], QWidget] | None = None
        self._open_after_reflow: str | None = None
        self._expanded: set[tuple[int, int]] = set()
        # 0.8.35 (part QA): what a style sheet change let go of, deleted a few per turn.
        self._disposing: deque[QWidget] = deque()
        self._disposer = QTimer(self)
        self._disposer.setObjectName("documentationDisposer")
        self._disposer.setSingleShot(True)
        self._disposer.setTimerType(Qt.TimerType.PreciseTimer)
        self._disposer.setInterval(8)
        self._disposer.timeout.connect(self._dispose_some)
        # 0.8.37 (part LE): a setting's own paragraph an open keeps at the top of the view while
        # the guide settles around it (see ``_hold_at_top``); None once the reader scrolls.
        self._held: QWidget | None = None
        self._held_until = 0.0
        self._held_limit = 0.0
        self._held_still_since = 0.0
        self._hold_timer = QTimer(self)
        self._hold_timer.setObjectName("documentationHoldAtTop")
        self._hold_timer.setInterval(self.HOLD_INTERVAL_MS)
        self._hold_timer.timeout.connect(self._keep_held)
        scroll.setWidget(self._surface)
        self._content.show()
        self.content_scroll = scroll
        self._fit_column()
        bar = scroll.verticalScrollBar()
        bar.valueChanged.connect(self._schedule_fill)
        bar.rangeChanged.connect(self._schedule_fill)
        bar.actionTriggered.connect(self._release_held)  # the reader moved the bar
        bar.actionTriggered.connect(self._release_reading_position)
        self._contents_scroll = QTimer(self)
        self._contents_scroll.setSingleShot(True)
        self._contents_scroll.setInterval(50)
        self._contents_scroll.timeout.connect(self._sync_contents_to_view)
        bar.actionTriggered.connect(lambda _action: self._contents_scroll.start())
        scroll.viewport().installEventFilter(self)
        # 0.8.36 (part RB): a drag of the window's border holds the column's
        # width until it pauses (``REFLOW_PAUSE_MS``); see ``_queue_reflow``.
        self._shown_at = 0.0
        self._reflow: tuple[_Reflow, Future[_ReflowLines]] | None = None
        self._reflow_filling = False
        self._layout_check = _GuideLayoutCheck(self, self._check_reflow_layout)
        self._checked_geometry: tuple[int, int, int] | None = None
        self._reflow_timer = QTimer(self)
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.setInterval(5)
        self._reflow_timer.timeout.connect(self._apply_reflow)
        self._drag_pause = QTimer(self)
        self._drag_pause.setObjectName("documentationDragPause")
        self._drag_pause.setSingleShot(True)
        self._drag_pause.setInterval(self.REFLOW_PAUSE_MS)
        self._drag_pause.timeout.connect(self._release_column_width)
        scroll.installEventFilter(self)
        reading_area.addWidget(scroll, 1)
        self.contents.open_requested.connect(self.open_section)
        notifier = style_sheet_notifier()
        notifier.changing.connect(self._before_style_sheet_change)
        notifier.changed.connect(self._after_style_sheet_change)

    def _new_content(self) -> QWidget:
        """The guide's column (empty but for its stretch): ``_content`` and ``content_layout``."""

        self._prose_widgets: list[QWidget] = []
        content = _GuideColumn(self._surface)
        self._surface.column = content
        content.setObjectName("documentationContent")
        self._content = content
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(18, 10, 24, 24)
        self.content_layout.setSpacing(14)
        self.content_layout.addStretch(1)
        return content

    def _show_contents(self, shown: bool) -> None:
        self._contents_panel.setVisible(shown)
        self.contents.setVisible(shown)
        self.contents_search.setVisible(shown)
        self.contents_toggle.setText("Hide contents" if shown else "Show contents")

    def _new_search(self) -> None:
        self._found_item = None

    def _focus_contents_search(self) -> None:
        self.contents_toggle.setChecked(True)
        self.contents_search.setFocus()
        self.contents_search.selectAll()

    def set_settings(self, settings: UserSettings) -> None:
        """Refresh only materialized footers. Future sections read the same saved snapshot."""
        self._settings = settings
        for build in self._sections:
            if (
                build.blocks
                and (footer := build.blocks[-1]) is not None
                and (rows := footer.findChild(RelatedSettings)) is not None
            ):
                rows.set_settings(settings)

    def set_width_mode(self, mode: DocumentationWidth) -> None:
        if mode == self.width_mode:
            return
        self.width_mode = mode
        if self._started and not self.isVisible() and isinstance(self._content, _GuideColumn):
            # Apply the new measure when the guide next opens.
            self._content.hold_layout()
        elif not self._queue_reflow():
            self._fit_column()
            self._schedule_fill()

    def _reading_limit(self) -> int:
        mode = self.width_mode
        if mode == "full":
            return _UNLIMITED_WIDTH
        wide = mode == "wide"
        return (140 if wide else 90) * max(1, self.fontMetrics().averageCharWidth())

    def _prose(self, widget: QWidget) -> QWidget:
        """Limit running text while leaving the section's structured blocks free to expand."""

        self._prose_widgets.append(widget)
        widget.setMaximumWidth(self._reading_limit())
        wrapper = QWidget()
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(widget, 1)
        layout.addStretch()
        return wrapper

    @property
    def section_ids(self) -> tuple[str, ...]:
        """Every reachable section id and sub-heading anchor, in reading order (built or not)."""

        return SECTION_ORDER

    @property
    def started(self) -> bool:
        """True once the guide was opened (its contents list is filled)."""

        return self._started

    def is_built(self, section_id: str | None = None) -> bool:
        """Whether ``section_id``'s section (its frame) or sub-heading is built (``None``: the
        whole guide)."""

        if section_id is None:
            return all(build.done for build in self._sections)
        return section_id in self._section_widgets

    def build_all(self) -> None:
        """Build the whole guide now.

        Opening the guide builds what it shows; this is for code that looks the guide's widgets
        up (``findChildren``) without opening it: tests and screenshots."""

        self._start()
        for index, build in enumerate(self._sections):
            for position in range(-1, len(build.pieces)):
                self._build_piece(index, position)
        self._update_placeholders()

    def prepare(self, section_id: str) -> None:
        """Build what shows ``section_id`` before the guide is shown (opening the guide on it:
        the guide then shows it first, not the overview)."""

        # 0.8.37 (part LE): a setting's own paragraph is built with its group.
        section_id = _current_setting_anchor(section_id)
        self._build_for(_setting_group_anchor(section_id) or section_id)

    @property
    def current_section(self) -> str:
        """The part last opened ("overview" before any): what Back and Forward return to."""

        return self._current_section

    def open_section(self, section_id: str) -> None:
        section_id = _current_setting_anchor(section_id)
        if section_id != self._current_section:
            self._current_section = section_id
            self.section_opened.emit(section_id)
        self._discard_reflow_restore()
        if self._column_held():
            self._open_after_reflow = section_id
            return
        self._open_after_reflow = None
        self._contents_scroll.stop()
        self._kept_view = None  # the part opened is what the view shows now
        # 0.8.37 (part LE): a setting's own paragraph in Settings in detail
        # ("settings-details/<group>/<field>") opens its group and scrolls to the paragraph.
        paragraph_anchor: str | None = None
        if section_id not in _SECTION_OF:
            group_anchor = _setting_group_anchor(section_id)
            if group_anchor is None:
                section_id = "overview"
            else:
                paragraph_anchor, section_id = section_id, group_anchor
        self._restore = None  # an explicit part wins over where the guide was left
        if self.isVisible():
            # 0.8.x (unreleased): the page just shown gets its size first, so what is built
            # and estimated is measured at the column's real width.
            self._settle_layout()
        self._build_for(section_id)
        self._settle_layout()
        widget = self._section_widgets[section_id]
        group = self._collapsibles.get(section_id)
        if group is not None:
            group.set_expanded(True)
            if paragraph_anchor is not None:
                paragraph = group.reveal(paragraph_anchor)
                if paragraph is not None:
                    # The paragraphs above it are new: lay the group out now, so the paragraph
                    # is where it will stay (Qt would lay it out on the next turn, after the
                    # scroll).
                    for holder in (group.body, group):
                        QCoreApplication.sendPostedEvents(holder, QEvent.Type.LayoutRequest)
                        holder_layout = holder.layout()
                        if holder_layout is not None:
                            holder_layout.activate()
                    self._settle_layout()
                    widget = paragraph
        self.content_scroll.ensureWidgetVisible(widget, 0, 8)
        self._scroll_to_top_of(widget)
        QTimer.singleShot(0, lambda target=widget: self._scroll_to_top_of(target))
        if paragraph_anchor is not None and widget is not self._section_widgets[section_id]:
            self._hold_at_top(widget)
        self.contents.mark_reading(section_id, select=True)

    def _sync_contents_to_view(self) -> None:
        """Mark the section or heading at the top after the reader scrolls."""
        if not self._started or not self.isVisible() or self._column_held():
            return
        top = self.content_scroll.verticalScrollBar().value() + 12
        for section, build in zip(self._reader_guide, self._sections, strict=True):
            frame = build.panel if build.panel is not None else build.placeholder
            if frame is None or not frame.y() <= top < frame.y() + frame.height():
                continue
            for position in range(len(section.blocks) - 1, -1, -1):
                block = section.blocks[position]
                if isinstance(block, DocHeading) and block.anchor:
                    widget = build.blocks[position]
                    if widget is not None and widget.mapTo(self._content, QPoint()).y() <= top:
                        self.contents.mark_reading(block.anchor)
                        return
            self.contents.mark_reading(section.section_id)
            return

    def open_link(self, href: str) -> None:
        """Resolve ``settings:`` and ``doc:`` links used by documentation rich text and chips."""

        if href.startswith("settings:"):
            tab, _separator, control = href.removeprefix("settings:").partition("/")
            self.settings_requested.emit(tab, control)
        elif href.startswith("doc:"):
            self.open_section(href.removeprefix("doc:"))

    # How long a setting's paragraph is held at the top after an open, and how often. 0.8.64: on
    # a busy computer the guide builds the pieces around the view more slowly than that, so the
    # hold lasts until they are built and the paragraph has stayed put for ``HOLD_QUIET_SECONDS``
    # (``HOLD_LIMIT_SECONDS`` at most).
    HOLD_SECONDS = 2.0
    HOLD_QUIET_SECONDS = 0.3
    HOLD_LIMIT_SECONDS = 15.0
    HOLD_INTERVAL_MS = 40

    def _hold_at_top(self, widget: QWidget) -> None:
        """Keep ``widget`` (a setting's paragraph inside its group) at the top of the view for
        ``HOLD_SECONDS`` (0.8.37, part LE). The guide keeps its topmost *piece* in place while it
        builds the pieces around the view, but the group is one piece: the paragraphs above the
        setting are laid out over the next turns and slide it down. Ends when the reader moves
        the view (the wheel, a click in the guide, the scroll bar)."""

        self._held = widget
        now = time.monotonic()
        self._held_until = now + self.HOLD_SECONDS
        self._held_limit = now + self.HOLD_LIMIT_SECONDS
        self._held_still_since = now
        self._hold_timer.start()

    def _keep_held(self) -> None:
        widget = self._held
        if widget is None or not shiboken6.isValid(widget) or not self.isVisible():
            self._release_held()
            return
        now = time.monotonic()
        # Every turn puts it back at the top, the last one too: on a busy computer a turn can
        # come long after the one before, when the guide has laid out more above it.
        if self._scroll_to_top_of(widget):
            self._held_still_since = now
        settled = (
            now > self._held_until
            and not self._filler.isActive()
            and now - self._held_still_since >= self.HOLD_QUIET_SECONDS
        )
        if settled or now > self._held_limit:
            self._release_held()

    def _release_held(self, *_args: object) -> None:
        self._held = None
        self._hold_timer.stop()

    def _scroll_to_top_of(self, widget: QWidget) -> bool:
        """Scroll ``widget`` to the top of the view; whether the view moved."""

        if (
            not shiboken6.isValid(widget)
            or not self._content.isAncestorOf(widget)
            or not widget.isVisibleTo(self._content)
        ):
            return False  # deferred navigation may outlive its column
        top = widget.mapTo(self._content, QPoint(0, 0)).y()
        bar = self.content_scroll.verticalScrollBar()
        before = bar.value()
        bar.setValue(max(0, min(bar.maximum(), top - 8)))
        return bar.value() != before

    # -- building on first open (0.8.x, faster start-up) ----------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._shown_at = time.monotonic()
        if self._column_held():
            self._drag_pause.start()
        self._show_timer.start()

    def _prepare_visible(self) -> None:
        if not self.isVisible():
            return
        if not self._started:
            # Opened without a part (the history, a test): the guide shows from the top.
            self._build_for("overview")
        elif self._restore is not None or self._open_after_reflow is not None:
            # 0.8.34: where it was left before a style sheet change (unless a part is opened).
            self._show_restored()
        self._schedule_fill()

    def hideEvent(self, event: QHideEvent) -> None:
        self._shown_at = 0.0
        self._show_timer.stop()
        self._discard_reflow_restore()
        self._drag_pause.stop()
        self._cancel_reflow()
        self._filler.stop()
        self._contents_scroll.stop()
        self._reflow_filling = False
        self._filler.setInterval(1)
        self._schedule_disposal()
        super().hideEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        from PySide6.QtGui import QKeyEvent

        if (
            watched is self.contents_search
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and self.contents_search.text().strip()
        ):
            if event.key() == Qt.Key.Key_Escape:
                self.contents_search.clear()
                return True
            if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                found = self.contents.found()
                if found:
                    # The page that is open can match, too. Only this search's own step counts.
                    index = found.index(self._found_item) if self._found_item in found else -1
                    if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                        best = found[index] if index >= 0 else self.contents.best(found)
                        self.contents.itemClicked.emit(best, 0)
                    else:
                        step = 1 if event.key() == Qt.Key.Key_Down else -1
                        if index >= 0:
                            self._found_item = found[(index + step) % len(found)]
                        else:
                            self._found_item = self.contents.best(found) if step == 1 else found[-1]
                        self.contents.setCurrentItem(self._found_item)
                return True
        if (
            watched is self.content_scroll
            and isinstance(event, QResizeEvent)
            and event.oldSize().width() != event.size().width()
        ):
            self._queue_reflow()  # hold the column before the area resizes its view
        elif watched is self.content_scroll.viewport():
            if event.type() == QEvent.Type.Wheel:
                self._contents_scroll.start()
            if event.type() in (QEvent.Type.Wheel, QEvent.Type.MouseButtonPress):
                self._release_held()  # the reader moves the view: it is theirs now
                self._release_reading_position()
            if event.type() == QEvent.Type.Resize:
                self._fit_column()  # 0.8.34: the column follows the view's width
                self._schedule_fill()  # a taller view shows more (not during a drag)
            elif event.type() == QEvent.Type.LayoutRequest:
                self._fit_column()  # 0.8.34: the column's height changed
        elif (
            event.type() in (QEvent.Type.Move, QEvent.Type.Resize)
            and self._kept_view is not None
            and isinstance(watched, QWidget)
        ):
            # 0.8.61: Qt lays out what lies inside a new block on a later event-loop turn, which
            # under load can come after the last batch (on Linux CI a section above the view
            # ended 78 px shorter and the part being read slid up the screen). A section frame
            # moves when a piece above it changes height and is resized when one inside it does
            # (its layout has placed its blocks by then): put the kept piece back before paint.
            anchor = self._kept_view[0]
            if shiboken6.isValid(anchor) and (
                watched is anchor
                or (self._content.isAncestorOf(watched) and watched.isAncestorOf(anchor))
            ):
                self._restore_kept_view(retain=True)
        return super().eventFilter(watched, event)

    # 0.8.36 (part RB): the guide's column keeps its width while a border is dragged faster
    # than this apart, and is laid out again at the final width once the drag pauses.
    REFLOW_PAUSE_MS = 100
    # No hold this soon after the guide is shown (the window lays the page out then).
    SHOWN_SETTLE_SECONDS = 0.5

    def _column_held(self) -> bool:
        column = self._content
        return isinstance(column, _GuideColumn) and column.held_width is not None

    def _queue_reflow(self) -> bool:
        """Keep live widgets at their old measure until the new reading layout is ready."""

        column = self._content
        if column.held_width is None:
            if not self._may_hold_column():
                return False
            column.hold_layout()
        self._cancel_reflow()
        self._filler.stop()
        self._drag_pause.start()
        self._disposer.stop()
        return True

    def _cancel_reflow(self) -> None:
        if self._reflow is not None:
            self._reflow[1].cancel()
            self._reflow = None
        self._reflow_timer.stop()

    def _may_hold_column(self) -> bool:
        return (
            self._started
            and self.isVisible()
            and self._batch is None
            and self._restore is None
            and self._shown_at > 0
            and (
                time.monotonic() - self._shown_at >= self.SHOWN_SETTLE_SECONDS
                or self._has_large_built_content()
            )
        )

    def _target_reflow(self) -> _Reflow:
        width = self.content_scroll.viewport().width()
        limit = self._reading_limit()
        usable = width - COLUMN_INSET - BODY_INSET
        char_width = max(1, self.fontMetrics().averageCharWidth())
        chars = (
            max(24, round(min(usable, limit) / char_width)),
            max(24, round(usable / char_width)),
        )
        return _Reflow(width, limit, chars)

    def _release_column_width(self) -> None:
        """Measure the new layout on the worker after the resize pauses."""

        if not self._column_held():
            return
        target = self._target_reflow()
        self._reflow = (
            target,
            _READING_PLANS.submit(
                reflow_lines,
                self._reader_guide,
                tuple(b.pieces for b in self._sections),
                *target.chars,
            ),
        )
        self._reflow_timer.start()

    def _apply_reflow(self) -> None:
        pending = self._reflow
        if pending is None:
            return
        target, result = pending
        if target != self._target_reflow():
            self._cancel_reflow()
            self._release_column_width()
            return
        if not result.done():
            self._reflow_timer.start()
            return
        self._reflow = None
        column = self._content
        if not isinstance(column, _GuideColumn) or column.held_width is None:
            return
        # The ordinary lazy estimator can fill missing values if planning was interrupted.
        lines = {} if result.cancelled() or result.exception() is not None else result.result()
        self._reflow_filling = True
        self._filler.setInterval(self.REFLOW_INTERVAL_MS)
        if target.width == column.width() and target.limit == self._prose_limit:
            column.release_layout()
            self._fit_column()
        elif self._has_large_built_content():
            # The whole live tree can take half a second to rewrap. Let the reading view
            # rebuild only the nearby blocks, and use the worker's new heights elsewhere.
            if self._open_after_reflow is None:
                bookmark = self._remember_bookmark()
                self._bookmark = self._bookmark or bookmark
                if self._bookmark is not None:
                    self._bookmark.target.reset()
                self._selection = self._remember_selection() or self._selection
                if self._selection is not None:
                    self._selection.target.reset()
            self._replace_content(lines=lines, defer_disposal=True)
            if self._selection is not None:
                self._selection.expected_focus = self.window().focusWidget()
        else:
            # Keeping a small neighborhood live preserves selection and keyboard focus.
            self._lines = lines
            shown = self._topmost_shown()
            bar = self.content_scroll.verticalScrollBar()
            offset = shown[1].mapTo(column, QPoint()).y() - bar.value() if shown else 0
            column.release_layout()
            self._fit_column()
            if shown is not None:
                bar.setValue(shown[1].mapTo(column, QPoint()).y() - offset)
        self._kept_view = None
        if self._open_after_reflow is not None:
            QTimer.singleShot(0, self, self._show_restored)
        else:
            self._schedule_fill()
            self._schedule_disposal()

    def _has_large_built_content(self) -> bool:
        return sum(build.panel is not None for build in self._sections) > 2 or any(
            isinstance(widget, CollapsibleWidget) and widget.expanded
            for build in self._sections
            for widget in build.blocks
        )

    def _fit_column(self) -> None:
        """Size the column to its height at the width it is laid out at (0.8.34, part SC: the
        scroll area is not resizable; see ``__init__``). One width only, so each section's
        height at it stays known between layouts."""

        column = self._content
        if not shiboken6.isValid(column) or column.held_width is not None:
            return
        limit = self._reading_limit()
        if limit != self._prose_limit:
            self._prose_limit = limit
            for widget in self._prose_widgets:
                widget.setMaximumWidth(limit)
        width = column.laid_out_width()
        height = max(self.content_scroll.viewport().height(), column.heightForWidth(width))
        if column.width() != width or column.height() != height:
            column.resize(width, height)

    def _start(self) -> None:
        """Fill the contents (the first call)."""

        if self._started:
            return
        self._started = True
        self.contents.populate(self._reader_guide)
        self._place_placeholders()

    def _place_placeholders(self) -> None:
        """Every section's placeholder in the column (no section built yet)."""

        for index, build in enumerate(self._sections):
            build.blocks = [None] * len(build.pieces)
            build.block_focus = [False] * len(build.pieces)
            # 0.8.x (unreleased): its place in the column until its frame is built.
            holder = self._new_placeholder(self._reader_guide[index].title)
            build.placeholder = holder
            self.content_layout.insertWidget(index, holder)
        self._update_placeholders()

    # -- a style sheet change (0.8.34, part SC) ----------------------------------------------

    def _before_style_sheet_change(self) -> None:
        """Let go of the built guide before the application style sheet changes (the theme or
        the Text size); it is built again as it is read, under the new sheet.

        Restyling it cost more than building it: on the synthetic library, the whole guide built
        (4,500 widgets), a theme switch blocked the window for 41-66 s (13-15 s for the guide
        alone with the sheet cleared first). Deleting its column takes about 0.1 s. Where the
        reader was (the piece at the top of the view) and the open Show/Hide groups are kept.
        """

        if not self._started or all(build.panel is None for build in self._sections):
            return
        self._discard_reflow_restore()
        self._remember_view()
        self._replace_content(defer_disposal=style_sheet_notifier().in_turns)

    def _remember_view(self) -> None:
        if self.isVisible():
            shown = self._topmost_shown()
            if shown is not None:
                bar = self.content_scroll.verticalScrollBar()
                top = shown[1].mapTo(self._content, QPoint()).y()
                self._restore = (shown[0], top - bar.value())

    def _reading_piece(self) -> tuple[tuple[int, int], QWidget] | None:
        """Anchor the current piece even when its beginning is above the viewport."""

        top = self.content_scroll.verticalScrollBar().value()
        for index, build in enumerate(self._sections):
            panel = build.panel
            if panel is None or not panel.y() <= top < panel.y() + panel.height():
                continue
            for position in range(len(build.blocks) - 1, -1, -1):
                block = build.blocks[position]
                if block is not None and block.mapTo(self._content, QPoint()).y() <= top:
                    return (index, position), block
            return (index, -1), panel
        return self._topmost_shown()

    def _remember_bookmark(self) -> _ReadingBookmark | None:
        shown = self._reading_piece()
        if shown is None:
            return None
        piece, widget = shown
        value = self.content_scroll.verticalScrollBar().value()
        top = widget.mapTo(self._content, QPoint()).y()
        # The outer block gives a provisional position while an expanded group's body fills.
        self._restore = (piece, top - value)
        group_block = None
        if isinstance(widget, CollapsibleWidget):
            block = widget.block_at(value - top)
            if block is not None:
                group_block, widget = block
                top = widget.mapTo(self._content, QPoint()).y()
        return _ReadingBookmark(_ReflowTarget(piece, group_block), top - value)

    def _remember_selection(self) -> _GuideSelection | None:
        """Save the focused text range and its address in the immutable guide."""

        widget = self.window().focusWidget()
        if isinstance(widget, QLabel) and widget.hasSelectedText():
            anchor = widget.selectionStart()
            # Qt counts UTF-16 code units, including any rich text break marks.
            cursor = anchor + len(widget.selectedText().encode("utf-16-le")) // 2
        elif isinstance(widget, CodeText) and widget.textCursor().hasSelection():
            text_cursor = widget.textCursor()
            anchor, cursor = text_cursor.anchor(), text_cursor.position()
        else:
            return None
        for index, build in enumerate(self._sections):
            panel = build.panel
            if panel is None or not panel.isAncestorOf(widget):
                continue
            position, root = next(
                (
                    (position, block)
                    for position, block in enumerate(build.blocks)
                    if block is not None and (block is widget or block.isAncestorOf(widget))
                ),
                (-1, panel),
            )
            group_block = None
            if isinstance(root, CollapsibleWidget):
                match = root.block_containing(widget)
                if match is not None:
                    group_block, root = match
            return _GuideSelection(
                _ReflowTarget((index, position), group_block),
                _child_path(root, widget),
                anchor,
                cursor,
            )
        return None

    def _release_reading_position(self, *_args: object) -> None:
        self._kept_view = None  # the reader moves the view: no piece is put back
        self._discard_reflow_restore()
        if self._reflow_filling:
            self._restore = None
            self._schedule_fill()

    def _discard_reflow_restore(self) -> None:
        for target in self._reflow_targets():
            if target.group_block is not None:
                index, position = target.piece
                group = self._sections[index].blocks[position]
                if isinstance(group, CollapsibleWidget):
                    group.cancel_block_restore()
        self._bookmark = None
        self._selection = None
        self._reflow_anchor = None

    def _reflow_targets(self) -> Iterator[_ReflowTarget]:
        if self._bookmark is not None:
            yield self._bookmark.target
        if self._selection is not None:
            yield self._selection.target

    def _request_reflow_target(self, target: _ReflowTarget) -> None:
        index, position = target.piece
        build = self._sections[index]
        root = build.panel if position < 0 else build.blocks[position]
        if root is None:
            return
        target.requested = True

        def mounted(widget: QWidget) -> None:
            if self._content.isAncestorOf(widget):
                target.widget = widget
                self._schedule_fill()

        if isinstance(root, CollapsibleWidget) and target.group_block is not None:
            root.restore_block(target.group_block, mounted)
        else:
            target.widget = root

    def _restore_selection(self, selection: _GuideSelection, root: QWidget) -> None:
        if self.window().focusWidget() is not selection.expected_focus:
            return
        widget = root
        for index in selection.path:
            children = _child_widgets(widget)
            if index >= len(children):
                return
            widget = children[index]
        if not widget.isVisibleTo(self._content):
            return
        widget.setFocus()
        if isinstance(widget, QLabel):
            if isinstance(widget, RichLabel):
                widget.sync_theme()
            widget.setSelection(selection.anchor, selection.cursor - selection.anchor)
        elif isinstance(widget, CodeText):
            cursor = widget.textCursor()
            cursor.setPosition(selection.anchor)
            cursor.setPosition(selection.cursor, QTextCursor.MoveMode.KeepAnchor)
            widget.setTextCursor(cursor)

    def _replace_content(self, *, lines: _ReflowLines | None = None, defer_disposal: bool) -> None:
        self._drag_pause.stop()
        self._cancel_reflow()
        self._expanded.update(
            (index, position)
            for index, build in enumerate(self._sections)
            for position, widget in enumerate(build.blocks)
            if isinstance(widget, CollapsibleWidget) and widget.expanded
        )
        self._release_held()
        self._filler.stop()
        self._batch = None
        self._kept_view = None
        self._reflow_anchor = None
        self._checked_geometry = None
        self._reflow_filling = lines is not None
        self._filler.setInterval(self.REFLOW_INTERVAL_MS if self._reflow_filling else 1)
        old = self._content
        old_surface = None
        if lines is None:
            # Remove the previous surface so a theme change can style only the new tree.
            if defer_disposal:
                old_surface = self.content_scroll.takeWidget()
            else:
                # 0.8.58: deleted where it is, before Qt restyles every widget of the
                # application. Taking it out of the scroll area first restyled each of its
                # widgets on the way (3.3 s of a 3.5 s theme switch with the whole guide built).
                if (shown_surface := self.content_scroll.widget()) is not None:
                    shiboken6.delete(shown_surface)
            self._surface = _GuideSurface()
        else:
            old.hide()
        retired_sections = self._sections
        self._sections = [_SectionBuild(build.pieces) for build in retired_sections]
        self._section_widgets.clear()
        self._collapsibles.clear()
        self._applied = None
        self._lines = {} if lines is None else lines
        content = self._new_content()
        if lines is None:
            self.content_scroll.setWidget(self._surface)
        if defer_disposal:
            self._dispose(old, retired_sections)
            if old_surface is not None:
                self._disposing.append(old_surface)
        elif lines is not None:
            shiboken6.delete(old)  # before Qt restyles every widget of the application
        self._fit_column()
        self._place_placeholders()
        content.show()

    # 0.8.35 (part QA): a let-go column is deleted this long per event-loop turn.
    DISPOSE_SECONDS = 0.004

    def _dispose(self, column: QWidget, sections: list[_SectionBuild]) -> None:
        """Retire a few blocks per event-loop turn so large sections fit the GUI budget."""

        for build in sections:
            for block in build.blocks:
                if isinstance(block, CollapsibleWidget):
                    self._disposing.extend(
                        block.body.findChildren(
                            QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly
                        )
                    )
                if block is not None:
                    self._disposing.append(block)
            if build.panel is not None:
                self._disposing.append(build.panel)
        self._disposing.append(column)
        self._schedule_disposal()

    def _schedule_disposal(self) -> None:
        if self._disposing and not self._reflow_filling and not self._disposer.isActive():
            self._disposer.start()

    def _dispose_some(self) -> None:
        deadline = time.perf_counter() + self.DISPOSE_SECONDS
        while self._disposing:
            widget = self._disposing.popleft()
            if shiboken6.isValid(widget):
                shiboken6.delete(widget)
            if time.perf_counter() >= deadline:
                break
        if self._disposing:
            self._disposer.start()

    def dispose_now(self) -> None:
        """Delete what the guide let go of at once (tests; the window closing)."""

        self._disposer.stop()
        while self._disposing:
            widget = self._disposing.popleft()
            if shiboken6.isValid(widget):
                shiboken6.delete(widget)

    def _after_style_sheet_change(self) -> None:
        """Show again, under the new sheet, where the reader was (next event-loop turn)."""

        if self.isVisible() and (self._restore is not None or self._open_after_reflow is not None):
            QTimer.singleShot(0, self, self._show_restored)

    def _show_restored(self, *, budgeted: bool = False) -> None:
        if not self.isVisible() or self._column_held():
            return
        if self._open_after_reflow is not None:
            self.open_section(self._open_after_reflow)
            return
        keep = self._restore
        if keep is None:
            return  # an explicit open already chose the reading position
        self._restore = None
        (index, position), offset = keep
        if budgeted:
            self._build_piece(index, position)
            self._settle_column()
        else:
            self._build_from(index, position)
            self._settle_layout()
        build = self._sections[index]
        widget = build.panel if position < 0 else build.blocks[position]
        if widget is not None:
            bar = self.content_scroll.verticalScrollBar()
            top = widget.mapTo(self._content, QPoint(0, 0)).y()
            bar.setValue(max(0, min(bar.maximum(), top - offset)))
            if budgeted:
                self._reflow_anchor = ((index, position), widget)
            else:
                self._kept_view = (widget, top, bar.value())
        self._schedule_fill()

    def _build_for(self, section_id: str) -> None:
        """Build what shows ``section_id`` now: its section's frame, its block (a sub-heading)
        and the blocks after it for ``OPEN_AHEAD_SECONDS``; scrolling builds the rest."""

        self._start()
        index = _SECTION_OF.get(section_id, 0)
        build = self._sections[index]
        first = next(
            (
                position
                for position, block in enumerate(build.pieces)
                if isinstance(block, DocHeading) and block.anchor == section_id
            ),
            -1,
        )
        self._build_from(index, first, section_id)

    def _build_from(self, index: int, first: int, section_id: str | None = None) -> None:
        """Build section ``index``'s frame and, from its block ``first`` (-1: its start), what
        fills about ``AHEAD_SCREENS`` screens, ``OPEN_SECONDS`` at most (it stops at the Show/Hide
        group ``section_id`` opens, which fills the view itself)."""

        self._start()
        # 0.8.x (unreleased, part U): about AHEAD_SCREENS screens from the opened part, so the
        # guide shows complete (it built 6 blocks before, then one piece per turn in view).
        self._learn(measured=True)
        screen = self._view_height()
        wanted = screen * self.AHEAD_SCREENS
        deadline = time.perf_counter() + self.OPEN_SECONDS
        with self._keeping_view():
            self._build_piece(index, -1)
            filled = 0 if first >= 0 else self._scale.to_pixels(self._piece_lines((index, -1)))
            for piece in self._reading_order((index, max(first, 0))):
                # 0.8.34: the view itself is always filled; the screen below it only within
                # OPEN_SECONDS (the rest follows a batch per turn).
                if filled >= wanted or (filled >= screen and time.perf_counter() >= deadline):
                    break
                self._build_piece(*piece)
                if section_id is not None and section_id in self._collapsibles:
                    break  # the group the part opens fills the view itself (open_section)
                filled += self._scale.to_pixels(self._piece_lines(piece))
            # The placeholders' scale from what was just built, at the column's width.
            self._learn(measured=True)
        self._schedule_fill()

    def _schedule_fill(self, *_changed: object) -> None:
        if self._column_held() or self._open_after_reflow is not None:
            # 0.8.36 (part RB): no piece is built while a drag holds the column (a taller view
            # asked for pieces at every step); the release fills the view.
            return
        if self._started and self.isVisible() and not self._filler.isActive():
            self._filler.start()

    def _fill_view(self) -> None:
        """Build the missing pieces nearest the view (within a view's height above and below
        it), a batch of ``FILL_SECONDS`` per event-loop turn, so each batch is laid out before
        the next is chosen."""

        if not self._started or not self.isVisible() or self._column_held():
            return
        if self._reflow_filling and self._restore is not None:
            self._show_restored(budgeted=True)
            return
        targets = tuple(self._reflow_targets())
        for target in targets:
            if self._missing(target.piece):
                self._build_batch(target.piece, 0.0)
                self._schedule_fill()
                return
            if not target.requested:
                self._request_reflow_target(target)
        bookmark = self._bookmark
        if bookmark is not None and bookmark.target.widget is not None:
            anchor = (bookmark.target.piece, bookmark.target.widget)
            if anchor != self._reflow_anchor:
                self._reflow_anchor = anchor
                self._align_reflow_bookmark(bookmark, anchor[1])
        self._learn()
        piece = self._piece_needed()
        if piece is not None:
            # A resize has its new scroll range already. Build one nearby block per frame
            # before retiring the old tree, so creation, layout and deletion never compete.
            budget = 0.0 if self._reflow_filling else self.FILL_SECONDS
            self._build_batch(piece, budget)
            self._filler.start()
        else:
            with self._keeping_view():
                pass  # the placeholders at the scale learnt from what is laid out
            if self._reflow_filling and all(target.widget is not None for target in targets):
                self._finish_reflow_if_settled()

    def _align_reflow_bookmark(self, bookmark: _ReadingBookmark, widget: QWidget) -> None:
        # The column settles its own rows, and the bookmark can be inside a group's body.
        # Activate that branch as well before reading coordinates.
        self._settle_column()
        branch: list[QWidget] = []
        holder = widget.parentWidget()
        while holder is not None and holder is not self._content:
            branch.append(holder)
            holder = holder.parentWidget()
        for parent in reversed(branch):
            layout = parent.layout()
            if layout is not None:
                layout.activate()
        self._settle_column()
        top = widget.mapTo(self._content, QPoint()).y()
        self.content_scroll.verticalScrollBar().setValue(top - bookmark.offset)

    def _finish_reflow_if_settled(self) -> None:
        if self._reflow_groups_pending():
            return
        if self._bookmark is not None or self._selection is not None:
            self._layout_check.post()
        else:
            self._complete_reflow()

    def _check_reflow_layout(self) -> None:
        if not self._reflow_filling or self._column_held() or self._open_after_reflow is not None:
            return
        if self._piece_needed() is not None or any(
            target.widget is None for target in self._reflow_targets()
        ):
            self._schedule_fill()
            return
        if self._reflow_groups_pending():
            return
        selection, self._selection = self._selection, None
        bar = self.content_scroll.verticalScrollBar()
        if selection is not None and selection.target.widget is not None:
            value = bar.value()
            self._restore_selection(selection, selection.target.widget)
            bar.setValue(value)
            # Focus and a rich label's selection may post more native layout work.
            self._checked_geometry = None
            self._layout_check.post()
            return
        bookmark = self._bookmark
        widget = bookmark.target.widget if bookmark is not None else None
        if bookmark is not None and widget is not None:
            top = widget.mapTo(self._content, QPoint()).y()
            wanted = max(0, min(bar.maximum(), top - bookmark.offset))
            geometry = (top, bar.maximum(), bar.value())
            if geometry != self._checked_geometry or bar.value() != wanted:
                self._checked_geometry = geometry
                if bar.value() != wanted:
                    self._align_reflow_bookmark(bookmark, widget)
                self._layout_check.post()
                return
        self._complete_reflow()

    def _complete_reflow(self) -> None:
        self._bookmark = None
        self._reflow_anchor = None
        self._kept_view = None
        self._checked_geometry = None
        self._reflow_filling = False
        self._filler.setInterval(1)
        self._schedule_disposal()
        self.reflow_finished.emit()

    def _reflow_groups_pending(self) -> bool:
        # A group's own fill batch asks the workspace to check again.
        return any(
            group.reflow_layout_pending()
            for build in self._sections
            for group in build.blocks
            if isinstance(group, CollapsibleWidget)
        )

    def _build_batch(self, first: tuple[int, int], seconds: float) -> None:
        """Build ``first`` and the missing pieces after it (before it, when it lies above the
        piece the view keeps), for ``seconds`` at most, keeping the view where it is."""

        deadline = time.perf_counter() + seconds
        with self._keeping_view():
            shown = self._batch.shown if self._batch is not None else None
            upward = shown is not None and first < shown[0]
            for piece in self._reading_order(first, backwards=upward):
                if not self._missing(piece):
                    continue
                self._build_piece(*piece)
                if time.perf_counter() >= deadline:
                    break

    def _reading_order(
        self, first: tuple[int, int], *, backwards: bool = False
    ) -> Iterator[tuple[int, int]]:
        """Every piece from ``first`` on, in reading order (or back to the start)."""

        pieces = [
            (index, position)
            for index, build in enumerate(self._sections)
            for position in range(-1, len(build.pieces))
        ]
        if backwards:
            yield from (piece for piece in reversed(pieces) if piece <= first)
        else:
            yield from (piece for piece in pieces if piece >= first)

    def _missing(self, piece: tuple[int, int]) -> bool:
        index, position = piece
        build = self._sections[index]
        if position < 0:
            return build.panel is None
        return build.blocks[position] is None

    def _piece_needed(self) -> tuple[int, int] | None:
        """The missing piece nearest the view: one whose placeholder is in the view, else the
        nearest within a view's height above and below it, in reading order among equals;
        ``None`` when none is."""

        bar = self.content_scroll.verticalScrollBar()
        height = max(1, self.content_scroll.viewport().height())
        top, bottom = bar.value(), bar.value() + height
        low, high = top - height, bottom + height
        best: tuple[int, tuple[int, int]] | None = None
        for piece, holder in self._placeholders():
            y = holder.mapTo(self._content, QPoint(0, 0)).y()
            end = y + holder.height()
            if end >= top and y <= bottom:
                return piece  # in view
            distance = top - end if end < top else y - bottom
            if not (end >= low and y <= high):
                continue
            if best is None or distance < best[0]:
                best = (distance, piece)
        return None if best is None else best[1]

    def _placeholders(self) -> Iterator[tuple[tuple[int, int], QWidget]]:
        """Each missing piece's placeholder, in reading order (an unbuilt section: its frame)."""

        for index, build in enumerate(self._sections):
            if build.panel is None:
                if build.placeholder is not None:
                    yield (index, -1), build.placeholder
                continue
            for position, holder in enumerate(build.holders):
                if holder is not None and build.blocks[position] is None:
                    yield (index, position), holder

    def _build_piece(self, index: int, position: int) -> None:
        """Build section ``index``'s frame (``position`` -1, and before any block) or a block."""

        build = self._sections[index]
        if build.panel is None:
            self._build_frame(index)
        if position >= 0 and build.blocks[position] is None:
            self._build_block(index, position)

    def _build_frame(self, index: int) -> None:
        section = self._reader_guide[index]
        build = self._sections[index]
        panel, body, frame_focus = self._section_frame(section)
        holder = build.placeholder
        build.holders = [self._new_placeholder(section.title) for _block in build.pieces]

        def place() -> None:
            # 0.8.x (unreleased): in its placeholder's place (each section has one item in the
            # column), its blocks' placeholders in their places in its body.
            if holder is not None:
                self.content_layout.removeWidget(holder)
                holder.hide()
                holder.deleteLater()
            self.content_layout.insertWidget(index, panel)
            build.panel, build.body, build.frame_focus = panel, body, frame_focus
            for position, block_holder in enumerate(build.holders):
                if block_holder is not None:
                    block_holder.setFixedHeight(self._placeholder_height((index, position)))
                    body.addWidget(block_holder)

        build.placeholder = None
        self._insert_keeping_view((index, -1), place, panel)
        self._section_widgets[section.section_id] = panel
        self.section_built.emit(panel)
        self.widgets_built.emit(panel)
        # Tab: after the last widget that takes the focus in the sections before it.
        anchor, inside = self._focus_before(index)
        place_in_tab_order(panel, anchor, after_inside=inside)

    def _build_block(self, index: int, position: int) -> None:
        build = self._sections[index]
        body = build.body
        if body is None or build.panel is None:
            return  # its frame comes first (_build_piece)
        block = build.pieces[position]
        widget = self._block_widget(block)
        placed = widget if isinstance(block, DocTable | DocCode) else self._prose(widget)
        holder = build.holders[position] if position < len(build.holders) else None
        if holder is not None:
            build.holders[position] = None

        def place() -> None:
            # 0.8.x (unreleased): in its placeholder's place; else below the frame's summary
            # and paragraphs, among the blocks built before it.
            if holder is not None:
                row = body.indexOf(holder)
                body.removeWidget(holder)
                holder.hide()
                holder.deleteLater()
            else:
                row = 1 + len(self._reader_guide[index].details)
                row += sum(1 for built in build.blocks[:position] if built is not None)
            body.insertWidget(row, placed)
            build.blocks[position] = widget

        # Show the layout item now so a wrapped block has geometry before restoring its anchor.
        self._insert_keeping_view((index, position), place, placed)
        if isinstance(block, DocHeading) and block.anchor:
            self._section_widgets[block.anchor] = widget
        previous = build.pieces[position - 1] if position else None
        if (
            isinstance(widget, CollapsibleWidget)
            and isinstance(previous, DocHeading)
            and previous.anchor
        ):
            self._collapsibles[previous.anchor] = widget
        self.widgets_built.emit(widget)
        if isinstance(widget, CollapsibleWidget) and (index, position) in self._expanded:
            # 0.8.34: open again, as it was before a style sheet change let go of it.
            self._expanded.discard((index, position))
            if self._reflow_filling:
                widget.expand_incrementally(self._schedule_fill)
                widget.toggle.clicked.connect(self._release_reading_position)
            else:
                widget.set_expanded(True)
        build.block_focus[position] = first_focus_widget(widget) is not None
        # Tab: after the block before it that takes the focus, else after the frame.
        anchor: QWidget | None = next(
            (
                build.blocks[earlier]
                for earlier in range(position - 1, -1, -1)
                if build.block_focus[earlier]
            ),
            None,
        )
        if anchor is not None:
            place_in_tab_order(widget, anchor, after_inside=True)
        elif build.frame_focus is not None:
            place_in_tab_order(widget, build.frame_focus)

    def _focus_before(self, index: int) -> tuple[QWidget, bool]:
        """Where a section's frame goes in the Tab order: after the last widget that takes the
        focus in the nearest section before it that is built, else first in the content."""

        for earlier in range(index - 1, -1, -1):
            build = self._sections[earlier]
            if build.panel is None:
                continue
            for position in range(len(build.blocks) - 1, -1, -1):
                widget = build.blocks[position]
                if widget is not None and build.block_focus[position]:
                    return widget, True
            if build.frame_focus is not None:
                return build.frame_focus, False
        return self._content, False

    def _insert_keeping_view(
        self, piece: tuple[int, int], insert: Callable[[], object], widget: QWidget
    ) -> None:
        """Run ``insert`` (it places ``widget``, piece ``(section, block)``, the frame being block
        -1); placed above the topmost piece in view, it leaves the view where it was."""

        if self._batch is not None:
            # 0.8.x (unreleased): the batch keeps the view once, when it ends.
            shown = self._batch.shown
            if shown is not None and piece < shown[0]:
                self._batch.above = True
            insert()
            if self._content.isVisible():
                widget.show()
            return
        # The piece the last batch kept back in its place first, and let go of: this insert keeps
        # the view itself (put back again while its layout moves it, it would be moved twice).
        self._restore_kept_view()
        bar = self.content_scroll.verticalScrollBar()
        shown = (self._reflow_anchor or self._topmost_shown()) if self.isVisible() else None
        keep = shown is not None and piece < shown[0]
        top = 0 if shown is None else shown[1].mapTo(self._content, QPoint(0, 0)).y()
        insert()
        if self._content.isVisible():
            widget.show()  # styled now, within this step
        if keep and shown is not None:
            self._settle_layout()
            bar.setValue(bar.value() + shown[1].mapTo(self._content, QPoint(0, 0)).y() - top)

    @contextmanager
    def _keeping_view(self) -> Iterator[None]:
        """Build several pieces, then size the placeholders and lay the guide out once, the
        piece at the top of the view where it was (pieces and placeholders above it changed)."""

        if self._batch is not None:
            yield
            return
        if self.isVisible():
            # First: the piece the last batch kept, back where it was (before the topmost piece
            # is chosen: a piece that slid above the view's top is no longer the topmost one).
            self._restore_kept_view()
        shown = (self._reflow_anchor or self._topmost_shown()) if self.isVisible() else None
        top = 0 if shown is None else shown[1].mapTo(self._content, QPoint(0, 0)).y()
        batch = _Batch(shown, top)
        self._batch = batch
        try:
            yield
        finally:
            self._batch = None
            rescaled = self._update_placeholders()
            bar = self.content_scroll.verticalScrollBar()
            if shown is not None and self.isVisible() and (batch.above or rescaled):
                # Something above the view's top piece changed: lay out now and put it back.
                if self._reflow_filling:
                    self._settle_column()
                else:
                    self._settle_layout()
                moved = shown[1].mapTo(self._content, QPoint(0, 0)).y() - top
                if moved:
                    bar.setValue(bar.value() + moved)
            self._kept_view = (
                None
                if shown is None or not self.isVisible()
                else (shown[1], shown[1].mapTo(self._content, QPoint(0, 0)).y(), bar.value())
            )

    def _restore_kept_view(self, *, retain: bool = False) -> None:
        """Put the piece the last batch kept back where the batch left it, when a block above it
        changed height since and the reader has not scrolled. Correct moves from late layouts
        before paint, then keep the bookmark until the next batch takes over (or the reader
        moves the view: scrolls, holds the scroll bar, or clicks or turns the wheel in the guide).
        """

        kept = self._kept_view
        if not retain:
            self._kept_view = None
        if kept is None:
            return
        widget, kept_top, kept_value = kept
        bar = self.content_scroll.verticalScrollBar()
        if (
            not shiboken6.isValid(widget)
            or not self._content.isAncestorOf(widget)
            or bar.value() != kept_value
            or bar.isSliderDown()
        ):
            self._kept_view = None
            return
        top = widget.mapTo(self._content, QPoint(0, 0)).y()
        if top != kept_top:
            bar.setValue(kept_value + top - kept_top)
            if retain:
                self._kept_view = (widget, top, bar.value())

    # -- placeholders (0.8.x unreleased, part U) ---------------------------------------------

    def _view_height(self) -> int:
        """What the reader sees of the guide (the window's height before it is first shown)."""

        height = self.content_scroll.viewport().height()
        if height >= 200 and self.isVisible():
            return height
        window = self.window()
        return max(400, (window.height() if window is not None else 900) - 160)

    def _column_width(self) -> int:
        """The width of the guide's column (the window's, less the contents, before it shows)."""

        width = self.content_scroll.viewport().width()
        if width < 300 or not self.isVisible():
            window = self.window()
            width = max(500, (window.width() if window is not None else 1200) - 560)
        elif self._column_held():
            width = self._content.width()
        return width - COLUMN_INSET

    def _chars_per_line(self, *, full: bool = False) -> int:
        """About the characters a paragraph's line holds in the guide's column."""

        if self._line_widths is not None:
            return self._line_widths[full]
        usable = self._column_width() - BODY_INSET
        if not full:
            usable = min(
                usable, self._prose_limit if self._column_held() else self._reading_limit()
            )
        return max(24, round(usable / max(1, self.fontMetrics().averageCharWidth())))

    def _piece_lines(self, piece: tuple[int, int]) -> float:
        """A piece's estimated lines at the column's width (remembered per width)."""

        index, position = piece
        block = self._sections[index].pieces[position] if position >= 0 else None
        chars = self._chars_per_line(full=isinstance(block, DocTable | DocCode))
        known = self._lines.get(piece)
        if known is not None and abs(known[0] - chars) <= 2:
            return known[1]
        if block is None:
            lines = frame_lines(self._reader_guide[index], chars)
        else:
            lines = block_lines(block, chars)
        self._lines[piece] = (chars, lines)
        return lines

    def _new_placeholder(self, title: str) -> QWidget:
        holder = QWidget()
        holder.setObjectName("documentationPlaceholder")
        holder.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        holder.setAccessibleName(f"{title}: not shown yet")
        holder.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return holder

    def _learn(self, *, measured: bool = False) -> None:
        """The pixels a line takes, from the sections laid out so far (``measured``: from the
        built sections' own heights at the column's width, before they are laid out; an opened
        Show/Hide group's paragraphs left out: its button is what the estimate counts)."""

        if not self._started or (not measured and not self.isVisible()):
            return
        self._scale.reset()
        spacing = self.content_layout.spacing()
        width = self._column_width()
        for index, build in enumerate(self._sections):
            panel = build.panel
            body = build.body
            if panel is None or body is None:
                continue
            # 0.8.34: a section's Show/Hide groups are its blocks (no search of its widgets).
            groups = [
                group
                for group in build.blocks
                if isinstance(group, CollapsibleWidget) and group.expanded
            ]
            if measured and groups:
                continue  # an opened group's paragraphs: not laid out, so not measured yet
            if measured:
                panel.ensurePolished()
                height = panel.heightForWidth(width)
                pixels = (height if height > 0 else panel.sizeHint().height()) + spacing
            elif panel.isVisible() and panel.height() > 0:
                pixels = panel.height() + spacing
            else:
                continue
            for holder in build.holders:
                if holder is not None and holder.isVisibleTo(panel):
                    pixels -= holder.height() + body.spacing()
            for group in groups:
                pixels -= group.body.height()
            lines = self._piece_lines((index, -1)) + sum(
                self._piece_lines((index, position))
                for position, widget in enumerate(build.blocks)
                if widget is not None
            )
            self._scale.observe(lines, pixels)

    def _predicted_line_height(self) -> float:
        # Keep two screens' worth of the font's baseline in the prediction. One section may
        # be mostly a table or diagram, especially at wide sizes.
        baseline = 2 * self._view_height() / self._scale.initial
        observed = self._scale.lines
        return (baseline * self._scale.initial + observed * self._scale.per_line) / (
            baseline + observed
        )

    def _placeholder_height(self, piece: tuple[int, int]) -> int:
        """A missing block's estimated height; a section not built yet: its frame and blocks."""

        per_line = self._applied[0] if self._applied is not None else self._predicted_line_height()
        lines = self._piece_lines(piece)
        index, position = piece
        if position < 0:
            lines += sum(
                self._piece_lines((index, block))
                for block in range(len(self._sections[index].pieces))
            )
        return max(1, round(lines * per_line))

    def _update_placeholders(self) -> bool:
        """Size the placeholders: a new one at the scale in use; all of them again when the
        learnt scale moved more than ``RESCALE_SHARE`` from it (a different width, the first
        sections laid out). True when they were all sized again."""

        if not self._started:
            return False
        learnt = self._predicted_line_height()
        widths = (self._chars_per_line(), self._chars_per_line(full=True))
        rescale = (
            self._applied is None
            or abs(learnt - self._applied[0]) > self.RESCALE_SHARE * self._applied[0]
            or any(abs(new - old) > 2 for new, old in zip(widths, self._applied[1], strict=True))
        )
        if rescale:
            self._applied = (learnt, widths)
        # 0.9.13: measured once for all pieces. Each question to Qt may wait for a worker's turn
        # to end, and asked for every block of the guide they held its first opening for 0.1 s.
        self._line_widths = widths
        try:
            for piece, holder in self._placeholders():
                if not rescale and holder.height() > 0:
                    continue
                height = self._placeholder_height(piece)
                if holder.height() != height or holder.minimumHeight() != height:
                    holder.setFixedHeight(height)
                if holder.isHidden():
                    holder.show()
        finally:
            self._line_widths = None
        return rescale and self._applied is not None

    def _topmost_shown(self) -> tuple[tuple[int, int], QWidget] | None:
        """The piece the view keeps when something is placed above it: the first piece, in
        reading order, that starts in or below the view (else the one the view is inside)."""

        top = self.content_scroll.verticalScrollBar().value()
        above: tuple[tuple[int, int], QWidget] | None = None
        for index, build in enumerate(self._sections):
            panel = build.panel
            if panel is None:
                continue
            if panel.y() >= top:
                return (index, -1), panel
            above = (index, -1), panel
            if panel.y() + panel.height() <= top:
                continue
            for position, widget in enumerate(build.blocks):
                if widget is None:
                    continue
                if widget.mapTo(self._content, QPoint(0, 0)).y() >= top:
                    return (index, position), widget
                above = (index, position), widget
        return above

    def _settle_layout(self) -> None:
        """Lay the guide out now (new pieces' geometry and the scroll range) rather than on the
        next event-loop turn.

        0.8.34 (part SC): only the guide and the widgets that hold it. The layouts from the
        window down to the guide's view are laid out where they are out of date (the page was
        just shown), the column is sized to its height (``_fit_column``), and the column, then
        each built section and its body, lays out what changed in it. It used to deliver every
        layout request of the whole window, six times over: 1-5 s per section on a production
        library once many sections were built (16 s on the synthetic one), 23 s after a theme
        switch.
        What lies inside each block is laid out by Qt on the next event-loop turn, as before.
        """

        chain: list[QWidget] = []
        holder: QWidget | None = self.content_scroll
        while holder is not None:
            chain.append(holder)
            holder = holder.parentWidget()
        for widget in reversed(chain):
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.LayoutRequest)
            layout = widget.layout()
            if layout is not None:
                layout.activate()
        self._settle_column()

    def _settle_column(self) -> None:
        """Fit a guide whose scroll area and parent layouts are already in place."""

        self._fit_column()
        QCoreApplication.sendPostedEvents(self._content, QEvent.Type.LayoutRequest)
        self.content_layout.activate()
        for build in self._sections:
            if build.panel is None:
                continue
            panel_layout = build.panel.layout()
            if panel_layout is not None:
                panel_layout.activate()
            if build.body is not None:
                build.body.activate()
        # 0.8.36 merge: the sections' own layouts can change the column's height for its width
        # (placeholders sized again by a rescale, which part DOC's longer guide makes large): fit
        # the column again, so a move measured after this is final. Before, a theme switch could
        # put the view up to 20,000 px above the piece it was keeping (the scroll range was
        # still the old column's).
        column = self._content
        if isinstance(column, _GuideColumn) and column.layout() is not None:
            height = max(
                self.content_scroll.viewport().height(),
                column.heightForWidth(column.laid_out_width()),
            )
            if column.height() != height:
                self._fit_column()
                QCoreApplication.sendPostedEvents(column, QEvent.Type.LayoutRequest)
                self.content_layout.activate()

    def _section_frame(self, section: DocumentationSection) -> tuple[QFrame, QVBoxLayout, QWidget]:
        """One section's frame (its title row, summary and paragraphs; its blocks follow), not yet
        placed in the page, with its body's layout and its last widget that takes the focus."""

        panel = QFrame()
        panel.setObjectName("documentationSection")
        panel.installEventFilter(self)
        panel.setSizePolicy(QSizePolicy.Policy.Expanding, _section_policy(section))
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(8)
        heading_row = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(navigation_icon(section.icon_name).pixmap(30, 30))
        icon.setAccessibleName(f"{section.title} function icon")
        heading_row.addWidget(icon)
        heading = QLabel(section.title)
        heading.setObjectName("documentationSectionTitle")
        # 0.8.x (unreleased, part X): a long title wraps in a narrow window at Large text.
        heading.setWordWrap(True)
        heading_row.addWidget(heading, 1)
        if section.workspace_row is not None and section.action_label is not None:
            action = QPushButton(section.action_label.replace("&", "&&"))
            action.setObjectName("documentationWorkspaceLink")
            action.setToolTip(f"Leave Documentation and {section.action_label.lower()}.")
            if section.action_settings_tab:
                action.clicked.connect(
                    lambda _checked=False, tab=section.action_settings_tab: (
                        self.settings_requested.emit(tab, "")
                    )
                )
            else:
                action.clicked.connect(
                    lambda _checked=False, row=section.workspace_row: self.workspace_requested.emit(
                        row
                    )
                )
            heading_row.addWidget(action)
        layout.addLayout(heading_row)
        body = QWidget()
        body.setObjectName("documentationBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(42, 2, 8, 2)
        body_layout.setSpacing(9)
        summary = QLabel(section.summary)
        summary.setObjectName("documentationSummary")
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body_layout.addWidget(self._prose(summary))
        last: QWidget = summary
        for detail in section.details:
            paragraph = QLabel(detail)
            paragraph.setObjectName("documentationParagraph")
            paragraph.setWordWrap(True)
            paragraph.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            body_layout.addWidget(self._prose(paragraph))
            last = paragraph
        layout.addWidget(body)
        return panel, body_layout, last

    def _block_widget(self, block: DocBlock) -> QWidget:
        if isinstance(block, DocHeading):
            return heading_widget(block)
        if isinstance(block, DocText):
            return RichLabel(block.text, "documentationParagraph", self.open_link)
        if isinstance(block, DocList):
            return list_widget(block, self.open_link)
        if isinstance(block, DocTable):
            return table_widget(block, self.open_link)
        if isinstance(block, DocCallout):
            return callout_widget(block, self.open_link)
        if isinstance(block, DocCode):
            return code_widget(block)
        if isinstance(block, DocDiagram):
            return diagram_widget(block)
        if isinstance(block, DocCollapsible):
            return collapsible_widget(block, self.open_link, layout_held=self._column_held)
        if isinstance(block, DocRelated):
            return related_widget(
                block,
                self.open_section,
                settings=self._settings or default_settings(),
                open_link=self.open_link,
            )
        return settings_links_widget(block, self.open_link)
