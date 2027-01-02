"""Full Auto, from setup to Undo."""

from beatneat.messages import Message

REVIEWED_METADATA = Message(
    "full_auto.reviewed_metadata",
    "Previously reviewed tags",
    "Full Auto settings and results for review.",
)
REVIEW_PROTECT = Message(
    "full_auto.review_protect",
    "Protect",
    "Full Auto settings and results for review.",
)
REVIEW_SUGGEST = Message(
    "full_auto.review_suggest",
    "Suggest only",
    "Full Auto settings and results for review.",
)
REVIEW_AUTOMATIC = Message(
    "full_auto.review_automatic",
    "Allow automatic updates",
    "Full Auto settings and results for review.",
)
REVIEW_SUMMARY = Message(
    "full_auto.review_summary",
    "Choose what Full Auto does when new research differs from tags you approved and wrote.",
    "Full Auto settings and results for review.",
)
REVIEW_DECIDES = Message(
    "full_auto.review_decides",
    "You can keep the saved tags, compare suggestions in Review or let Full Auto update "
    "unlocked tags.",
    "What the previously reviewed tags setting decides.",
)
REVIEW_WHEN = Message(
    "full_auto.review_when",
    "Choose Suggest only if you want to see new information before deciding.",
    "When to change the previously reviewed tags setting.",
)
REVIEW_DEFAULT = Message(
    "full_auto.review_default",
    "By default, Full Auto keeps the tags you approved.",
    "Full Auto settings and results for review.",
)
REVIEW_SUGGESTION = Message(
    "full_auto.review_suggestion",
    "See the suggested changes in Review. Your approved tags stay as they are.",
    "Full Auto settings and results for review.",
)
REVIEW_UPDATES = Message(
    "full_auto.review_updates",
    "Full Auto can update unlocked tags only after the usual checks.",
    "Full Auto settings and results for review.",
)
REVIEW_LOCKS = Message(
    "full_auto.review_locks",
    "If you kept a field or chose a value yourself, the whole song waits for Review.",
    "Full Auto settings and results for review.",
)
REVIEW_UNDONE = Message(
    "full_auto.review_undone",
    "You undid this change. Check the song in Review before writing it again.",
    "Full Auto settings and results for review.",
)
REVIEW_EXAMPLE = Message(
    "full_auto.review_example",
    "For example, choose Suggest only to compare a new release year with the year you approved.",
    "Full Auto settings and results for review.",
)

SKIP_COVER = Message(
    "full_auto.skip_cover",
    "The chosen cover stayed unchanged because Full Auto could verify only some fields.",
    "A reviewed picture on a skipped song.",
)

SKIP_SONG = Message(
    "full_auto.skip_song",
    "Skip the song and say why",
    "Choice for moderate evidence.",
)
SKIP_DETAIL = Message(
    "full_auto.skip_detail",
    "When only some fields are certain, leave the song and its cover alone and list the reason "
    "in the results.",
    "Skip option in Settings and Help.",
)
MODERATE_OPTIONS = Message(
    "full_auto.moderate_options",
    "Write verified fields, wait for Review or skip a partially verified song.",
    "Help for moderate evidence.",
)
MODERATE_SAFE = Message(
    "full_auto.moderate_safe",
    "Full Auto keeps uncertain fields and respects your approvals in Review.",
    "Protection when only some fields can be verified.",
)
HOLD_DETAIL = Message(
    "full_auto.hold_detail",
    "Leave uncertain releases for Review. Full Auto can still correct a verified title or artist "
    "on the current album.",
    "Existing hold option in Settings and Help.",
)

SKIP_REASON = Message(
    "full_auto.skip_reason",
    "Full Auto skipped this song because it could verify only some fields.",
    "Reason shown beside a skipped song.",
)

SPACE_PAUSE = Message(
    "full_auto.space_pause",
    "Full Auto paused. The recovery folder needs {count} more copies ({needed}). The "
    "drive has {free} free. Make room, then choose Continue to check again.",
    "Full Auto recovery space check.",
    fields={"count": "text", "needed": "text", "free": "text"},
)

SECOND_UNAVAILABLE = Message(
    "full_auto.second_unavailable",
    "Check the second folder and its free space. It must be separate from your library and "
    "recovery folder.",
    "Full Auto recovery space check.",
)

SECOND_DESTINATION = Message(
    "full_auto.second_destination",
    "Full Auto will keep the recovery copies for this run in the second folder, {folder}. Keep "
    "this folder available for Undo.",
    "Full Auto recovery space check.",
    fields={"folder": "text"},
)

CLEANUP_HINT = Message(
    "full_auto.cleanup_hint",
    "Preview cleanup with Free recovery space. No copies are removed automatically.",
    "Full Auto recovery space check.",
)

PREVIOUS = Message("full_auto.previous", "Previous songs", "Previous part of the run.")
NEXT = Message("full_auto.next", "Next songs", "Next part of the run.")
ROOM = Message(
    "full_auto.room",
    "Estimated space in the Recovery folder for the selected songs. Temporary copies need "
    "up to {temporary}. BeatNeat expects to keep {count} copies ({size}).",
    "Full Auto space check.",
    fields={"temporary": "text", "count": "text", "size": "text"},
)
EXTRA = Message(
    "full_auto.extra",
    "Known cover changes: {covers}. A new cover or a change that history cannot restore "
    "needs a full copy. BeatNeat checks space again before each change and stops if it runs out.",
    "Additional copies that research may require.",
    fields={"covers": "text"},
)
CONVERSIONS = Message(
    "full_auto.conversions",
    "Songs to convert: {count} ({names}). Conversions have their own Undo in Activity. "
    "Undo Full Auto will leave them in place.",
    "Separate conversion Undo.",
    fields={"count": "text", "names": "text"},
)
RAISE = Message(
    "full_auto.raise", "Raise limits for this run and start Full Auto", "One confirmed run only."
)
ALTERNATE = Message(
    "full_auto.alternate",
    "If you choose to change songs that could lose play history, the estimate changes.",
    "Alternative space check.",
)
SAMPLE = Message(
    "full_auto.sample",
    "The list shows the first {count} selected songs. The totals include the whole selection.",
    "Large selection.",
    fields={"count": "text"},
)
STARTED = Message(
    "full_auto.started",
    "Full Auto started. If it stops, check moved folders in Activity.",
    "Multi-part run.",
)
CHECK_FOLDERS = Message(
    "full_auto.check_folders",
    "Full Auto has no final result yet. Check for partly moved albums from {folders}. "
    "After the run stops, use Undo to restore the songs.",
    "An unfinished run with recorded writes.",
    fields={"folders": "text"},
)
SPLIT = Message(
    "full_auto.split",
    "Songs from {albums} are now in different folders. Use Undo to put them back together.",
    "Incomplete album moves.",
    fields={"albums": "text"},
)
SPLIT_PAUSED = Message(
    "full_auto.split_paused",
    "Songs from {albums} are now in different folders. Use Continue to try the remaining songs "
    "or Undo to put the moved songs back.",
    "Paused album moves.",
    fields={"albums": "text"},
)
AUTO_UNDO = Message("full_auto.undo", "Undo", "Full Auto on the desktop.")
UNDO_RUN = Message("full_auto.undo_run", "Undo Full Auto", "Full Auto on the desktop.")
AUTO_UNDO_INFO = Message(
    "full_auto.undo_info",
    "Undo restores songs from verified copies or saved tag history, newest changes first.",
    "Full Auto on the desktop.",
)
NEWER = Message(
    "full_auto.newer",
    "A newer change is in Activity. Check it before undoing an older edit.",
    "Full Auto on the desktop.",
)
GONE = Message(
    "full_auto.gone",
    "This Full Auto run has no remaining changes to undo.",
    "Full Auto on the desktop.",
)
UNDO_TITLE = Message(
    "full_auto.undo_title",
    "Undo Full Auto for {songs}?",
    "Full Auto on the desktop.",
    fields={"songs": "text"},
)
UNDO_NOTE = Message(
    "full_auto.undo_note",
    "BeatNeat checks every file and its recovery copy. Files that changed again stay as they are. "
    "Changes on music servers may remain.",
    "Full Auto on the desktop.",
)
RESTORE = Message(
    "full_auto.restore",
    "Restore tags, covers, names, folders and linked playlists.",
    "Full Auto on the desktop.",
)
CHECK = Message(
    "full_auto.check", "Check the saved copies and current files.", "Full Auto on the desktop."
)
WHEN = Message(
    "full_auto.when", "Full Auto at {time}", "Full Auto on the desktop.", fields={"time": "text"}
)

SONGS = Message(
    "full_auto.songs",
    "{n} song",
    "Full Auto on the desktop, inside a heading or a question.",
    plural="{n} songs",
    fields={"n": "number"},
)
TITLE = Message(
    "full_auto.title", "Full Auto: {songs}", "Full Auto on the desktop.", fields={"songs": "text"}
)
CHOICE = Message(
    "full_auto.choice",
    "Change anyway for this run. I may lose playlists, favourites and play counts.",
    "Full Auto on the desktop.",
)
HISTORY = Message(
    "full_auto.history",
    "Automation is set to Ask me in Review. "
    "To protect history in {servers}, BeatNeat will skip {held} of {total} songs.",
    "Full Auto on the desktop.",
    fields={"servers": "text", "held": "text", "total": "text"},
)
NONE = Message(
    "full_auto.none", "No songs will be written with this choice.", "Full Auto on the desktop."
)
HISTORY_LABEL = Message(
    "full_auto.history_label",
    "When a change would lose history in Jellyfin or Emby",
    "Full Auto on the desktop.",
)
LIST = Message(
    "full_auto.list",
    "Keep the names and folders used by local playlists. Tags can still change.",
    "Full Auto on the desktop.",
)
GO = Message("full_auto.go", "Start Full Auto", "Full Auto on the desktop.")
RESULTS = Message("full_auto.results", "Results", "Full Auto on the desktop.")
DETAILS = Message("full_auto.details", "Details", "Full Auto on the desktop.")
BACK = Message("full_auto.back", "Go back one song", "Full Auto on the desktop.")
WAIT = Message("full_auto.wait", "Waiting to start", "Full Auto on the desktop.")
WRITTEN = Message("full_auto.written", "Written", "Full Auto on the desktop.")
SKIPPED = Message("full_auto.skipped", "Left out", "Full Auto on the desktop.")
WAIT_FOR_YOU = Message("full_auto.wait_for_you", "Waits for you", "Full Auto on the desktop.")
NO_CHANGE = Message("full_auto.no_change", "Already up to date", "Full Auto on the desktop.")
CHECKED = Message("full_auto.checked", "Checked", "Full Auto on the desktop.")
NOT_STARTED = Message("full_auto.not_started", "Not checked", "Full Auto on the desktop.")
CONTINUE_CHANGED = Message(
    "full_auto.continue_changed",
    "{name} changed or could not be read. Preview this song again.",
    "Continue a paused Full Auto batch.",
    fields={"name": "text"},
)
REASON = Message(
    "full_auto.reason", "This song needs a closer look in Review.", "Full Auto on the desktop."
)
STALE = Message(
    "full_auto.stale",
    "The tags changed since the check. Check the proposal again.",
    "Full Auto on the desktop.",
)
ERROR = Message("full_auto.error", "Could not finish", "Full Auto on the desktop.")
MATCH = Message("full_auto.match", "MusicBrainz knows this song", "Full Auto on the desktop.")
ALBUM = Message(
    "full_auto.album", "album {album}", "Full Auto on the desktop.", fields={"album": "text"}
)
SURE = Message(
    "full_auto.sure", "{percent} % sure", "Full Auto on the desktop.", fields={"percent": "text"}
)
SUMMARY = Message(
    "full_auto.summary",
    "{written} written · {same} unchanged · {held} left out · {failed} failed",
    "Full Auto on the desktop.",
    fields={"written": "text", "same": "text", "held": "text", "failed": "text"},
)
UNFINISHED = Message(
    "full_auto.unfinished",
    "{count} not checked",
    "Full Auto on the desktop.",
    fields={"count": "text"},
)
COVER = Message("full_auto.cover", "Only the cover was written.", "Full Auto on the desktop.")
SAVED = Message("full_auto.saved", "Saved and verified", "Full Auto on the desktop.")
AUTO_SETUP = Message("full_auto.setup", "Set up Full Auto?", "Full Auto on the desktop.")
SETUP_NOTE = Message(
    "full_auto.setup_note",
    "Set up {needs} now? Your backup choice stays the same.",
    "Full Auto on the desktop.",
    fields={"needs": "text"},
)
ENABLE = Message("full_auto.enable", "Full Auto", "Full Auto on the desktop.")
ONLINE = Message("full_auto.online", "online identification", "Full Auto on the desktop.")
COVERS = Message("full_auto.covers", "writing covers", "Full Auto on the desktop.")
RECOVERY = Message("full_auto.recovery", "Recovery folder", "Full Auto on the desktop.")
REQUIRED = Message(
    "full_auto.required",
    "Set up {needs} in Settings.",
    "Full Auto on the desktop.",
    fields={"needs": "text"},
)
AUTO_READY = Message("full_auto.ready", "Ready", "Full Auto setup is complete.")
FOLDER_EDIT = Message(
    "full_auto.folder_edit",
    "Names kept together because an edit to {file} affects the album folder.",
    "Full Auto keeps an album together after a manual edit.",
    fields={"file": "text"},
)
SETUP_HELP = Message(
    "full_auto.setup_help",
    "Select songs in Library, then choose More → Find and identify → Full Auto Process. "
    "Full Auto starts off. Save any missing settings in Settings → Automation → Full Auto "
    "and return to preview the selection. Saving settings does not start a run.",
    "Full Auto in Help.",
)
PREVIEW = Message("full_auto.preview", "Preview selection", "Full Auto after setup.")
READY_NOTE = Message(
    "full_auto.ready_note",
    "Preview the songs selected in Library before confirming any changes.",
    "Full Auto after setup.",
)
SUGGEST = Message(
    "full_auto.suggest", "Use this Recovery folder for Undo", "Full Auto on the desktop."
)
OUTSIDE = Message(
    "full_auto.outside",
    "Choose a Recovery folder outside the music folders.",
    "Full Auto on the desktop.",
)
RECOVERY_TIP = Message(
    "full_auto.recovery_tip",
    "Undo needs a Recovery folder for copies of your songs.",
    "Full Auto on the desktop.",
)
VIEW = Message("full_auto.view", "View", "Full Auto on the desktop.")

RETRY = Message(
    "full_auto.retry", "To try again: {n}", "Full Auto on the desktop.", fields={"n": "text"}
)
PREPARE = Message(
    "full_auto.prepare", "Checking {songs}…", "Full Auto on the desktop.", fields={"songs": "text"}
)
USAGE = Message(
    "full_auto.usage", "Choose a Recovery folder to measure its size.", "Full Auto on the desktop."
)
ASK_FOLDER = Message(
    "full_auto.ask_folder", "Choose a Recovery folder", "Full Auto on the desktop."
)
ONE = Message("full_auto.one", "One proposal waits for you.", "Full Auto on the desktop.")
MANY = Message(
    "full_auto.many",
    "{n} proposals wait for you.",
    "Full Auto on the desktop.",
    fields={"n": "text"},
)
UNRECOGNIZED = Message(
    "full_auto.unrecognized",
    "{n} songs weren't recognized.",
    "Full Auto on the desktop.",
    fields={"n": "text"},
)
UNRECOGNIZED_ONE = Message(
    "full_auto.unrecognized_one", "One song wasn't recognized.", "Full Auto on the desktop."
)
READ_ERRORS = Message(
    "full_auto.read_errors",
    "{n} could not be read.",
    "Full Auto on the desktop.",
    fields={"n": "text"},
)
UNAVAILABLE = Message(
    "full_auto.unavailable",
    "{n} could not be checked.",
    "Full Auto on the desktop.",
    fields={"n": "text"},
)

BACK_LIST = Message("full_auto.back_list", "Back to songs", "Full Auto on the desktop.")
OPEN = Message("full_auto.open", "Full Auto results", "Full Auto on the desktop.")
RESUME = Message(
    "full_auto.resume",
    "Paused. Check a song or undo its changes before continuing.",
    "Full Auto on the desktop.",
)
AUTO_WHY = Message("full_auto.why", "What happened", "Full Auto on the desktop.")
SONG = Message("full_auto.song", "Song", "Full Auto on the desktop.")
SORT = Message("full_auto.sort", "Result", "Full Auto on the desktop.")

RESTORED = Message("full_auto.restored", "Restored", "Full Auto on the desktop.")
RUN_RESTORED = Message(
    "full_auto.run_restored",
    "Full Auto changes restored from verified copies.",
    "Full Auto on the desktop.",
)
OLD = Message("full_auto.old", "Your earlier file", "Full Auto on the desktop.")
CHANGED = Message("full_auto.changed", "File written by Full Auto", "Full Auto on the desktop.")
FOLDER_CHANGED = Message(
    "full_auto.folder_changed",
    "The Recovery folder changed. Nothing was changed. Check again.",
    "Full Auto on the desktop.",
)
LIMIT = Message(
    "full_auto.limit",
    "BeatNeat checks the Recovery folder before writing. "
    "A copy that would exceed the limit stops the change.",
    "Full Auto on the desktop.",
)
MAX_FILES = Message(
    "full_auto.max_files",
    "Maximum number of files in the Recovery folder.",
    "Full Auto on the desktop.",
)
MAX_SIZE = Message(
    "full_auto.max_size",
    "Maximum total size of files in the Recovery folder.",
    "Full Auto on the desktop.",
)
FINISHED = Message("full_auto.run_finished", "Full Auto finished", "Full Auto on the desktop.")

TRY_LATER = Message(
    "full_auto.try_later",
    "A music service could not answer. BeatNeat will try again.",
    "Full Auto on the desktop.",
)
PICK_RELEASE = Message(
    "full_auto.pick_release",
    "Check which album this song came from in Review.",
    "Full Auto on the desktop.",
)
UNKNOWN = Message(
    "full_auto.unknown", "BeatNeat could not recognize this song.", "Full Auto on the desktop."
)
CANNOT_READ = Message(
    "full_auto.cannot_read",
    "BeatNeat could not read this song. Check the file before trying again.",
    "Full Auto on the desktop.",
)
SPACE = Message(
    "full_auto.space",
    "There is too little space in the Recovery folder for a copy.",
    "Full Auto on the desktop.",
)
REFUSED = Message(
    "full_auto.refused", "BeatNeat could not safely write these tags.", "Full Auto on the desktop."
)
SYNCED = Message(
    "full_auto.synced", "The song already matched. Plex was updated.", "Full Auto on the desktop."
)

CONTINUE_ASK = Message(
    "full_auto.continue_ask",
    "Ask about songs left when I choose Continue",
    "Full Auto on the desktop.",
)
CONTINUE_HELP = Message(
    "full_auto.continue_help",
    "A new run always asks once. This reminder applies after a pause.",
    "Full Auto on the desktop.",
)

HAND_EDIT = Message(
    "full_auto.hand_edit",
    "Edit tags in Library. Full Auto keeps the title and year you enter by hand.",
    "Full Auto on the desktop.",
)
CONTINUE_SUMMARY = Message(
    "full_auto.continue_summary",
    "Ask about the songs left when you continue a paused Full Auto run.",
    "Full Auto on the desktop.",
)

RUN_NAME = Message(
    "full_auto.run_name",
    "Full Auto",
    "Full Auto results on the desktop.",
)

RUN_CHECKED = Message(
    "full_auto.run_checked",
    "{count} checked",
    "Full Auto results on the desktop.",
    fields={"count": "number"},
)

RUN_WRITTEN = Message(
    "full_auto.run_written",
    "{count} written",
    "Full Auto results on the desktop.",
    fields={"count": "number"},
)

RUN_SAME = Message(
    "full_auto.run_same",
    "{count} unchanged",
    "Full Auto results on the desktop.",
    fields={"count": "number"},
)

RUN_HELD = Message(
    "full_auto.run_held",
    "{count} left out",
    "Full Auto results on the desktop.",
    fields={"count": "number"},
)

RUN_FAILED = Message(
    "full_auto.run_failed",
    "{count} failed",
    "Full Auto results on the desktop.",
    fields={"count": "number"},
)

NO_FILE = Message(
    "full_auto.no_file",
    "No file was changed.",
    "Full Auto results on the desktop.",
)

RETRY_SONGS = Message(
    "full_auto.retry_songs",
    "{n} song is tried again when the service answers.",
    "Full Auto results on the desktop.",
    plural="{n} songs are tried again when the service answers.",
    fields={"n": "number"},
)

ALBUM_FOUND = Message(
    "full_auto.album_found",
    "Album found",
    "Full Auto results on the desktop.",
)

UNCERTAIN_ALBUM = Message(
    "full_auto.uncertain_album",
    "Album not certain",
    "Full Auto results on the desktop.",
)

CHECK_ALBUM = Message(
    "full_auto.check_album",
    "Check which album these songs came from.",
    "Full Auto results on the desktop.",
)

SOME_FIELDS = Message(
    "full_auto.some_fields",
    "Only some fields could be verified",
    "Full Auto results on the desktop.",
)

FIELDS_WAIT = Message(
    "full_auto.fields_wait",
    "The suggested changes wait in Review.",
    "Full Auto results on the desktop.",
)

NO_ANSWER = Message(
    "full_auto.no_answer",
    "A music service did not answer",
    "Full Auto results on the desktop.",
)

RETRY_HELP = Message(
    "full_auto.retry_help",
    "BeatNeat tries this song again by itself.",
    "Full Auto results on the desktop.",
)

NO_REPLY = Message(
    "full_auto.no_reply",
    "No answer yet",
    "Full Auto results on the desktop.",
)

HELD_SONG = Message(
    "full_auto.held_song",
    "Left out, nothing written",
    "Full Auto results on the desktop.",
)

RUN_MATCHING_TAGS = Message(
    "full_auto.same_tags",
    "The tags already match",
    "Full Auto results on the desktop.",
)

MATCHING_FIELDS = Message(
    "full_auto.matching_fields",
    "Title, artist, album, date and genre are the same as the ones found.",
    "Full Auto results on the desktop.",
)

ALL_FIELDS = Message(
    "full_auto.all_fields",
    "Show all 10 fields",
    "Full Auto results on the desktop.",
)

FEWER_FIELDS = Message(
    "full_auto.fewer_fields",
    "Hide fields",
    "Full Auto results on the desktop.",
)

RUN_TIME = Message(
    "full_auto.run_time",
    "Finished today, {time}",
    "Full Auto results on the desktop.",
    fields={"time": "text"},
)

RUN_ACTIVITY = Message(
    "full_auto.run_activity",
    "Show in Activity",
    "Full Auto results on the desktop.",
)

RUN_ATTENTION = Message(
    "full_auto.run_attention",
    "Needs attention",
    "Full Auto results on the desktop.",
)

OPEN_GROUP = Message(
    "full_auto.open_group",
    "Open in Review",
    "Full Auto results on the desktop.",
)
