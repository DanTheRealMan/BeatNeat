"""Warnings and decisions in Review."""

from beatneat.messages import Message

INBOX_HINT = Message(
    "review.first.inbox_hint", "New music waiting in Inbox folders.", "Review, other lists."
)
OTHER_LISTS_HELP = Message(
    "review.first.other_lists_help",
    "Other lists opens Damaged files, Your decisions, Inbox and Give back lost approvals.",
    "Help for Review.",
)

NOTHING_TO_DECIDE = Message(
    "review.first.nothing_to_decide", "Nothing to decide yet.", "Empty Review heading."
)
NO_PROPOSALS = Message(
    "review.first.no_proposals", "No proposals yet.", "Empty proposal list after a complete read."
)

CHOOSE_SONG = Message(
    "review.first.choose_song",
    "Choose a song",
    "Review, choose song.",
)

CHOOSE_HELP = Message(
    "review.first.choose_help",
    "Here you see what would change, old beside new, and decide.",
    "Review, choose help.",
)

START_FIRST = Message(
    "review.first.start_first",
    "Start with the first",
    "Review, start first.",
)

WALK_LIST = Message(
    "review.first.walk_list",
    "Up and Down walk through the list",
    "Review, walk list.",
)

THIS_TRACK = Message(
    "review.first.this_track",
    "This track",
    "Review, this track.",
)

DECISION_HINT = Message(
    "review.first.decision_hint",
    "Approve or Keep as is. Neither writes the file.",
    "Review, decision hint.",
)

APPROVED_FILES = Message(
    "review.first.approved_files",
    "Approved files: {n} ready to write",
    "Review, approved files.",
    fields={"n": "number"},
)

CHECK_TITLE = Message(
    "review.first.check_title",
    "Check title",
    "Review, check title.",
)

CHECK_SONG = Message(
    "review.first.check_song",
    "Check song",
    "Review, check song.",
)

CHECK_THE_TITLE = Message(
    "review.first.check_the_title",
    "Check the title",
    "Review, check the title.",
)

RECHECK_TITLE = Message(
    "review.first.recheck_title",
    "MusicBrainz changed this recording after BeatNeat matched your file. Is {title} right?",
    "Review, recheck title.",
    fields={"title": "text"},
)

CHECK_BEFORE = Message(
    "review.first.check_before",
    "Check the title before you approve. Nothing is written yet.",
    "Review, check before.",
)

MATCH_SCORE = Message(
    "review.first.match_score",
    "Match confidence {score}",
    "Review, match score.",
    fields={"score": "text"},
)

REVIEW_BECOMES = Message(
    "review.first.becomes",
    "becomes {title}",
    "Review, becomes.",
    fields={"title": "text"},
)

KEPT_INSTEAD = Message(
    "review.first.kept_instead",
    "kept, not {value}",
    "Review, kept instead.",
    fields={"value": "text"},
)

ALL_TAGS = Message(
    "review.first.all_tags",
    "Show all tags",
    "Review, all tags.",
)

FEWER_TAGS = Message(
    "review.first.fewer_tags",
    "Hide unchanged tags",
    "Review, fewer tags.",
)

UNCHANGED_TAG_COUNT = Message(
    "review.first.same_tags",
    "{n} unchanged",
    "Review, same tags.",
    fields={"n": "number"},
)

COVER_NOW = Message(
    "review.first.cover_now",
    "Cover now",
    "Review, cover now.",
)

COMPARE_LARGE = Message(
    "review.first.compare_large",
    "Compare large",
    "Review, compare large.",
)

SONG_ONLY = Message(
    "review.first.song_only",
    "This song only.",
    "Review, song only.",
)

COVER_KEPT = Message(
    "review.first.cover_kept",
    "You keep this cover.",
    "Review, cover kept.",
)

NO_EMBED = Message(
    "review.first.no_embed",
    "This cover will not be written with the tags.",
    "Review, no embed.",
)

IN_FILE = Message(
    "review.first.in_file",
    "in the file",
    "Review, in file.",
)

LOCAL_COVER = Message(
    "review.first.local_cover",
    "Chosen file",
    "Review, local cover.",
)

LINK_COVER = Message(
    "review.first.link_cover",
    "Chosen link",
    "Review, link cover.",
)

KEPT_COUNT = Message(
    "review.first.kept_count",
    "You keep {n} tag as it is.",
    "Review, kept count.",
    plural="You keep {n} tags as they are.",
    fields={"n": "number"},
)

TITLE_WARNING = Message(
    "review.warning.titles",
    "The titles are very different. Check that this is the same song.",
    "Review, a high fingerprint score does not settle a conflicting title.",
)

APPLY_MAY_WRITE = Message(
    "review.apply_may_write",
    "Apply can write unchanged, approved tags without asking again.",
    "Review, beside Apply when the click can confirm a tag edit.",
)

OTHER_SONG_NAME = Message(
    "why.rule.name.identity.other_song_recording", "Check the song title", "Review rule."
)
OTHER_SONG_REASON = Message(
    "why.reason.identity.other_song_recording",
    "The title differs. The fingerprint did not confirm this recording.",
    "Why this recording needs a decision.",
)

ENDING_SEARCH = Message(
    "review.run.ending_search",
    "Stopping the cover search. Apply will start automatically.",
    "Review will check the same selection before opening the usual preview.",
)
FILE_RECOVERY = Message(
    "review.run.recovery",
    "Recovering files",
    "Name of the recovery task started from Home.",
)
RETRY_AFTER_JOB = Message(
    "review.run.retry",
    "{job}… Click again when this task finishes.",
    "The task name comes from Activity. The click was not queued.",
    fields={"job": "text"},
)

RUN_BUSY = Message(
    "review.run.busy",
    "This write cannot be paused. Keep the backups and history for Undo.",
    "Single transaction safety.",
)
RUN_SELECT = Message("review.run.select", "Select approved songs to apply.", "Empty selection.")
RUN_MISMATCH = Message(
    "review.run.mismatch",
    "The server did not keep the exact Review selection.",
    "The preview does not match the selected songs.",
)
RUN_TIP = Message(
    "review.run.tip", "Preview all selected approvals together before writing.", "Apply help."
)
RUN_HELP = Message(
    "review.run.help",
    "Apply writes approved covers with the tags. Above 256 songs either backup "
    "setting gives one Undo in Activity.",
    "Review help.",
)
RUN_CHECK = Message("review.run.check", "Checking approved songs", "Apply progress.")
RUN_TITLE = Message(
    "review.run.title", "Apply approved changes?", "One confirmation for the selection."
)
RUN_SUMMARY = Message(
    "review.run.summary",
    "Write tags for {planned} of {total} songs. {moves} name or folder changes. "
    "{covers} covers. {extra} other files. {repairs} repairs. {left} left out.",
    "Counts in the confirmation.",
    fields={
        key: "text" for key in ("planned", "total", "moves", "covers", "extra", "repairs", "left")
    },
)
RUN_UNDO = Message(
    "review.run.undo",
    "BeatNeat verifies a backup before each write. "
    "Undo in Activity restores the songs written, even if you cancel.",
    "Backup and Undo.",
)
UNDO_MOVE_UNVERIFIED = Message(
    "review.undo.move_unverified",
    "Nothing was undone. BeatNeat couldn't verify the move and the tag changes together. "
    "Check the file and its backup in Activity before trying again.",
    "Review or Activity cannot safely undo a song and its automatic move together.",
)
UNDO_UNAVAILABLE = Message(
    "review.undo.unavailable",
    "Nothing was undone. Check Activity to see which changes you can still undo.",
    "The last Review change is no longer available for Undo.",
)
UNDO_NEWER = Message(
    "review.undo.newer",
    "Nothing was undone. Check the newer change in Activity before undoing this edit.",
    "A different change followed this Review edit.",
)
RUN_LEFT = Message("review.run.left", "Left out", "A skipped song.")
RUN_MOVE = Message("review.run.move", "Name or folder", "A path change.")
RUN_COVER = Message("review.run.cover", "Saved cover", "A cover included with tags.")
RUN_PROGRESS = Message(
    "review.run.progress",
    "{done} of {total} written",
    "Activity and result.",
    fields={"done": "text", "total": "text"},
)
RUN_PLAYLISTS_WAY_OUT = Message(
    "review.run.playlists_way_out",
    "With the playlist index on, Check for new playlists now in Settings > Tags and names > File "
    "and folder names finds them, and Home lists them under Playlists to catch up.",
    "After an Apply, behind the playlists that another program saved meanwhile.",
)
RUN_NAMES_KEPT = Message(
    "review.run.names_kept",
    "{n} song has its new tags but kept its name, because another file has the new one now: "
    "{names}.",
    "After an Apply. The file names follow.",
    plural="{n} songs have their new tags but kept their names, because other files have the new "
    "ones now: {names}.",
    fields={"n": "number", "names": "text"},
)
RUN_CONTINUE = Message(
    "review.run.continue", "Continue Apply", "Resume an interrupted confirmed choice."
)
RUN_PAUSED = Message(
    "review.run.paused", "Paused. Continue to check the next song.", "Between verified writes."
)
RUN_CANCEL = Message("review.run.cancel", "Cancel Apply?", "Ask before stopping.")
RUN_STOP = Message(
    "review.run.stop",
    "Stop after the current song. Unwritten songs stay approved.",
    "Cancel at a safe point.",
)
RUN_WAIT = Message("review.run.wait", "Pause or continue between songs.", "Apply controls.")


OWN_EDIT = Message(
    "review.own_edit",
    "You changed this on {day}",
    "Why Keep is checked for one field.",
    fields={"day": "text"},
)
OWN_EDIT_COUNT = Message(
    "review.own_edit_count",
    "{n} song will keep fields you changed.",
    "Count of songs in the approval question with the user's own edits.",
    plural="{n} songs will keep fields you changed.",
    fields={"n": "number"},
)
FILTERING = Message("review.filtering", "Filtering proposals…", "Reading a large Review list.")
APPROVED_PENDING = Message(
    "review.decision.approved_pending",
    "Approved. It waits under Approved for Apply.",
    "Where a proposal goes after approval.",
)
APPROVED_SEVERAL = Message(
    "review.decision.approved_several",
    "Approved {n} proposal. It waits under Approved for Apply.",
    "How many proposals were approved and where they wait.",
    plural="Approved {n} proposals. They wait under Approved for Apply.",
    fields={"n": "number"},
)
SKIPPED_ONE = Message(
    "review.decision.skipped_one",
    "Skipped. It waits under Skipped.",
    "Where to find a skipped proposal.",
)
UNDO_KEEP = Message("review.undo_keep", "Undo Keep as is", "Reopen a rejected proposal.")
KEPT_HELP = Message(
    "review.kept_help",
    "Select a song in Kept and choose Undo Keep as is to return its proposal to To decide. "
    "The file stays as it is.",
    "How to undo a rejection in Review.",
)
KEEP_CHANGED = Message(
    "review.keep_changed",
    "This proposal is no longer available. Check the latest decision in Activity.",
    "A stale or missing rejection.",
)
KEEP_BUSY = Message(
    "review.keep_busy",
    "Wait for the current task to finish, then try again.",
    "A task is using a kept song.",
)
DECISION_UNDONE = Message(
    "review.decision.undone",
    "Decision undone. It waits under To decide. No file was changed.",
    "Where to find a proposal after undoing approval.",
)
DECISIONS_UNDONE = Message(
    "review.decision.undone_several",
    "{n} decisions undone. They wait under To decide. No file was changed.",
    "Where to find proposals after undoing approval.",
    fields={"n": "number"},
)

WARNINGS = Message("review.warning.filter", "Check before approving", "Review issues filter.")
WARNING_TIP = Message(
    "review.warning.tip",
    "These proposals need a decision of their own.",
    "Help for the warnings filter.",
)
LEFT_OUT = Message(
    "review.warning.left_out",
    "Left out {n}. Check each one separately. {reason}",
    "Above the queue after selecting or approving several proposals.",
    plural="Left out {n}. Check each one separately. {reason}",
    fields={"reason": "text", "n": "number"},
)
SHOW_WARNINGS = Message("review.warning.show", "Show them", "Find proposals with warnings.")

UNDONE_AT = Message(
    "review.undo.time", "Undone at {time}", "Time of the verified Undo.", fields={"time": "text"}
)
ORIGINAL_SCORE = Message(
    "review.undo.original_score",
    "Original match {score}",
    "Score before Undo.",
    fields={"score": "text"},
)
UNDONE_ROW = Message("review.undo.row", "Undone", "Review row after Undo.")
UNDO_AGAIN = Message(
    "review.undone.research_again",
    "Choose More > Research again to get a fresh proposal.",
    "The previous approval has been used.",
)

COVER_ADDED = Message(
    "review.cover.added",
    "{n} cover is added",
    "First covers in the Apply preview.",
    plural="{n} covers are added",
    fields={"n": "number"},
)
COVER_EMPTY = Message(
    "review.cover.empty", "These files have no embedded cover.", "Why the covers are additions."
)
WRITE_FILES = Message(
    "review.write.files",
    "Write {n} file",
    "Files confirmed together.",
    plural="Write {n} files",
    fields={"n": "number"},
)
WRITE_FILES_BUTTON = Message(
    "review.write.files_button",
    "Write {n} file…",
    "Opens the confirmation.",
    plural="Write {n} files…",
    fields={"n": "number"},
)

MATCH_APPROVED = Message(
    "review.written.match",
    "When matched → Approved",
    "Compare the saved match with the approved values.",
)
WRITTEN_ACTIVITY = Message(
    "review.written.activity",
    "View in Activity",
    "Find the write to check its details and Undo options.",
)
KEPT_TAGS = Message("review.kept.tags", "You kept the tags as they are.", "Reason in Kept.")
CHECK_ROW = Message(
    "review.warning.row",
    "⚠ {score}",
    "Warning beside the confidence score. The explanation is in the tooltip.",
    fields={"score": "text"},
)

RUN_SHORT_SPACE = Message(
    "review.run.short_space",
    "Needs up to {size} for a short while.",
    "Temporary backups.",
    fields={"size": "text"},
)
RUN_KEEP = Message(
    "review.run.keep",
    "Keeps {count} backups (about {size}).",
    "Files kept for Undo.",
    fields={"count": "text", "size": "text"},
)
RUN_LIMIT = Message(
    "review.run.limit",
    "The recovery folder is set to {count} files and {size}. Older backups stay in place.",
    "Saved limits.",
    fields={"count": "text", "size": "text"},
)
RUN_RAISE = Message("review.run.raise", "Raise limits for this run and apply", "One write only.")
RUN_HISTORY = Message(
    "review.run.history", "Use database history for this run", "Check again with temporary backups."
)
RUN_AGAIN = Message("review.run.again", "Check with database history", "No write yet.")
RUN_FIT = Message(
    "review.run.fit",
    "Only {fit} of {total} songs fit in the free space. "
    "Choose fewer songs or a larger recovery folder.",
    "Not enough space.",
    fields={"fit": "text", "total": "text"},
)
RUN_HISTORY_UNDO = Message(
    "review.run.history_undo",
    "Undo restores the old tags and covers from the database or a verified copy of the file.",
    "Temporary backup policy.",
)

RUN_FOLDER_SMALL = Message(
    "review.run.folder_small",
    "The backups will not fit. Choose fewer songs or a larger recovery folder.",
    "No space on disk.",
)

RUN_NAMES_CHANGED = Message(
    "review.run.names_changed",
    "The saved file names changed. Check Activity.",
    "Review Undo stopped.",
)
RUN_TAGS_INCOMPLETE = Message(
    "review.run.tags_incomplete",
    "The saved tags are incomplete. Check Activity.",
    "Review Undo stopped.",
)
RUN_CHECK_LAST = Message(
    "review.run.check_last",
    "Check the last Apply in Activity before continuing.",
    "Review Undo stopped.",
)
RUN_FOLDER_CHANGED = Message(
    "review.run.folder_changed",
    "The recovery folder changed. Preview again.",
    "Review the recovery plan again.",
)
RUN_SETTING_CHANGED = Message(
    "review.run.setting_changed",
    "The backup setting changed. Preview again.",
    "Review the recovery plan again.",
)
RUN_SPACE_CHANGED = Message(
    "review.run.space_changed",
    "The free space changed. Preview again.",
    "Review the recovery plan again.",
)
RUN_CHECK_UNDO = Message(
    "review.run.check_undo",
    "Some songs could not be restored. Check Activity.",
    "Review Undo stopped.",
)
RUN_WROTE_TAGS = Message(
    "review.run.wrote_tags",
    "Wrote tags for {done} of {total} songs",
    "Apply wrote tags but some covers still need checking.",
    fields={"done": "text", "total": "text"},
)
RUN_COVERS_OWED = Message(
    "review.run.covers_owed",
    "Saved covers to check ({count}) · {names}. Check saved covers in Activity and choose "
    "Write them now.",
    "Apply, count and up to three file names. Keep the names unchanged.",
    fields={"count": "text", "names": "text"},
)
RUN_RETRY_UNDO = Message(
    "review.run.retry_undo",
    "Check the listed files and backups in Activity, then retry Undo.",
    "Activity, some parts still need Undo.",
)
RUN_UNDO_PART = Message(
    "review.run.undo_part",
    "Check this part and retry Undo · {reason}",
    "Activity, one part of a run still needs Undo.",
    fields={"reason": "text"},
)
RUN_UNVERIFIED = Message(
    "review.run.unverified",
    "Cover unverified · Check saved covers in Activity",
    "Activity, a missing cover receipt.",
)
RUN_LEFT_AS_BEFORE = Message(
    "review.run.left_as_before",
    "{count} left as before",
    "Activity, number of unchanged songs.",
    fields={"count": "text"},
)
RUN_SHARED_FILE = Message(
    "review.run.shared_file",
    "This part shares a file with a later part still to undo.",
    "Undo cannot reverse the earlier part independently.",
)
RUN_MORE = Message(
    "review.run.more",
    "and {count} more",
    "Activity, after naming the first three songs.",
    fields={"count": "text"},
)

RAIL_ACTIVE = Message("review.rail_active", "{n} active", "Review filters.", fields={"n": "number"})
RAIL_STATE = Message("review.rail_state", "State", "Review filters.")
RAIL_ALL = Message("review.rail_all", "All proposals", "Review filters.")
_RAIL_TICK = "Check box under Review's filters: filters with nothing in the list are left out."
RAIL_ALL_FILTERS = Message("review.rail_all_filters", "Show all filters", _RAIL_TICK)
RAIL_ALL_FILTERS_MORE = Message(
    "review.rail_all_filters_more",
    "Show all filters ({n} more)",
    _RAIL_TICK,
    plural="Show all filters ({n} more)",
    fields={"n": "number"},
)
RAIL_ALL_FILTERS_TIP = Message(
    "review.rail_all_filters_tip",
    "Filters with nothing in this list are left out. Tick to show them too.",
    _RAIL_TICK,
)
RAIL_NOTHING = Message(
    "review.rail_nothing", "No filters for this list.", "In place of Review's filters."
)

# Album cover choices.

ALBUM_WHICH = Message(
    "review.album_covers.which",
    "Which song has which cover",
    "Review, album covers.",
)

ALBUM_SEE = Message(
    "review.album_covers.see",
    "See the covers",
    "Review, album covers.",
)

ALBUM_DIFFERENT = Message(
    "review.album_covers.different",
    "This album has {n} cover",
    "Review, album covers.",
    plural="This album has {n} different covers",
    fields={"n": "number"},
)

ALBUM_SONGS = Message(
    "review.album_covers.songs",
    "{n} song",
    "Review, album covers.",
    plural="{n} songs",
    fields={"n": "number"},
)

ALBUM_BACK = Message(
    "review.album_covers.back",
    "Back to the list",
    "Review, album covers.",
)

ALBUM_POSITION = Message(
    "review.album_covers.position",
    "Album {index} of {total}",
    "Review, album covers.",
    fields={"index": "number", "total": "number"},
)

ALBUM_PREVIOUS = Message(
    "review.album_covers.previous",
    "Previous album",
    "Review, album covers.",
)

ALBUM_NEXT = Message(
    "review.album_covers.next",
    "Next album",
    "Review, album covers.",
)

ALBUM_NONE = Message(
    "review.album_covers.none",
    "No cover",
    "Review, album covers.",
)

ALBUM_UNCHECKED = Message(
    "review.album_covers.unchecked",
    "Not checked",
    "Review, album covers.",
)

ALBUM_USE = Message(
    "review.album_covers.use",
    "Use for this album",
    "Review, album covers.",
)

ALBUM_KEEP = Message(
    "review.album_covers.keep",
    "Keep the covers as they are",
    "Review, album covers.",
)

REVIEW_ALBUM_SCOPE = Message(
    "review.album_covers.scope",
    "You decide for the whole album",
    "Review, album covers.",
)

ALBUM_PROMISE = Message(
    "review.album_covers.promise",
    "Nothing is written yet.",
    "Review, album covers.",
)

ALBUM_SAVING = Message(
    "review.album_covers.saving",
    "Saving your cover choices…",
    "Review, album covers.",
)

ALBUM_SAVED = Message(
    "review.album_covers.saved",
    "Cover choice saved. No files changed.",
    "Review, album covers.",
)

ALBUM_RETRY = Message(
    "review.album_covers.retry",
    "Could not save this choice. Check the album and try again.",
    "Review, album covers.",
)

ALBUM_EXISTING = Message(
    "review.album_covers.existing",
    "Songs with a saved choice keep it.",
    "Review, album covers.",
)

ALBUM_NO_STORE = Message(
    "review.album_covers.no_store",
    "Turn on saving reviewed covers in Settings first.",
    "Review, album covers.",
)

ALBUM_NOTE = Message(
    "review.album_covers.note",
    "Chosen in Review for this album.",
    "Review, album covers.",
)

ALBUM_KEPT_NOTE = Message(
    "review.album_covers.kept_note",
    "Keep the current covers on this album.",
    "Review, album covers.",
)

ALBUM_INCOMPLETE = Message(
    "review.album_covers.incomplete",
    "Check all covers in Albums first.",
    "Review, album covers.",
)

ALBUM_FAILED = Message(
    "review.album_covers.failed",
    "Could not check this album. Go back to the list and try again.",
    "Review, album covers.",
)

ALBUM_CHANGED = Message(
    "review.album_covers.changed",
    "The selection changed. Choose again.",
    "Review, album covers.",
)

ALBUM_LIMIT = Message(
    "review.album_covers.limit",
    "Choose an album with up to 256 songs.",
    "Review, album covers.",
)
