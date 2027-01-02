"""Music folder moved: the window, its row in Settings and its line on Home (0.9.13)."""

from beatneat.messages import Message

MOVED_TITLE = Message(
    "moved_folder.title",
    "Music folder moved",
    "Title of the window, and its button and row in Settings.",
)
MOVED_OPEN = Message(
    "moved_folder.open",
    "Folder moved…",
    "Button in Settings that opens the window.",
)
MOVED_OPEN_TIP = Message(
    "moved_folder.open_tip",
    "Your music is at another place now? BeatNeat compares both folders and keeps your "
    "reviews, choices and history.",
    "Tooltip of the button in Settings.",
)
MOVED_NOTE = Message(
    "moved_folder.note",
    "BeatNeat compares the songs at both places. Then it keeps your reviews, choices and "
    "history for the new place. No music file is changed.",
    "Under the title.",
)
MOVED_OLD = Message(
    "moved_folder.old",
    "The folder was here",
    "Caption of the list of library folders.",
)
MOVED_NEW = Message(
    "moved_folder.new",
    "It is here now",
    "Caption of the field with the new folder.",
)
MOVED_BROWSE = Message(
    "moved_folder.browse",
    "Browse…",
    "Button beside the new folder.",
)
MOVED_CHOOSE = Message(
    "moved_folder.choose",
    "Choose where the folder is now",
    "Title of the folder window.",
)
MOVED_LOOKING = Message(
    "moved_folder.looking",
    "Looking for missing folders…",
    "While BeatNeat looks for the songs of missing folders.",
)
MOVED_FOUND = Message(
    "moved_folder.found",
    "{found} of {looked_for} songs that BeatNeat looked for are there.",
    "Under the new folder that BeatNeat proposes.",
    fields={"found": "number", "looked_for": "number"},
)
MOVED_NOTHING_FOUND = Message(
    "moved_folder.nothing_found",
    "BeatNeat didn't find the songs anywhere else. Choose the folder where they are now.",
    "The old folder is missing and there is no proposal.",
)
MOVED_MAYBE_OFF = Message(
    "moved_folder.maybe_off",
    "This drive may only be disconnected. If it is, connect it again and change nothing here.",
    "The drive of the old folder doesn't answer.",
)
MOVED_NONE_MISSING = Message(
    "moved_folder.none_missing",
    "All library folders are where BeatNeat knows them.",
    "Nothing is missing.",
)
MOVED_COMPARE = Message(
    "moved_folder.compare",
    "Compare",
    "Button that starts the comparison.",
)
MOVED_CONTINUE = Message(
    "moved_folder.continue",
    "Continue",
    "Button that goes on with a paused comparison.",
)
MOVED_COMPARE_NOTE = Message(
    "moved_folder.compare_note",
    "BeatNeat reads every song once. With a large library this takes hours. You can pause it "
    "and use BeatNeat meanwhile.",
    "Beside the Compare button.",
)
MOVED_PAUSE = Message(
    "moved_folder.pause",
    "Pause",
    "Button beside the progress.",
)
MOVED_CANCEL = Message(
    "moved_folder.cancel",
    "Cancel",
    "Button beside the progress. What was compared is kept.",
)
MOVED_SAME = Message(
    "moved_folder.same",
    "{n} song is the same.",
    "Result of the comparison.",
    plural="{n} songs are the same.",
    fields={"n": "number"},
)
MOVED_CHANGED = Message(
    "moved_folder.changed",
    "{n} song is different there.",
    "Result of the comparison: these stay out.",
    plural="{n} songs are different there.",
    fields={"n": "number"},
)
MOVED_GONE = Message(
    "moved_folder.gone",
    "{n} song is not there.",
    "Result of the comparison: these stay out.",
    plural="{n} songs are not there.",
    fields={"n": "number"},
)
MOVED_UNPROVEN = Message(
    "moved_folder.unproven",
    "{n} song could not be compared.",
    "Result of the comparison: these stay out.",
    plural="{n} songs could not be compared.",
    fields={"n": "number"},
)
MOVED_CLAIMED = Message(
    "moved_folder.claimed",
    "{n} song has other choices there already.",
    "Result of the comparison: these stay out.",
    plural="{n} songs have other choices there already.",
    fields={"n": "number"},
)
MOVED_EXTRA = Message(
    "moved_folder.extra",
    "{n} file there is new to BeatNeat. Scan the folder later.",
    "Result of the comparison.",
    plural="{n} files there are new to BeatNeat. Scan the folder later.",
    fields={"n": "number"},
)
MOVED_LINKS = Message(
    "moved_folder.links",
    "{n} link was not followed.",
    "Result of the comparison: shortcuts to other folders.",
    plural="{n} links were not followed.",
    fields={"n": "number"},
)
MOVED_ROW_CHANGED = Message(
    "moved_folder.row_changed",
    "different content",
    "After a song's path: why it is left out.",
)
MOVED_ROW_MISSING = Message(
    "moved_folder.row_missing",
    "not there",
    "After a song's path: why it is left out.",
)
MOVED_ROW_UNPROVEN = Message(
    "moved_folder.row_unproven",
    "could not be compared",
    "After a song's path: why it is left out.",
)
MOVED_ROW_CLAIMED = Message(
    "moved_folder.row_claimed",
    "has other choices there already",
    "After a song's path: why it is left out.",
)
MOVED_ROW = Message(
    "moved_folder.row",
    "{song}: {reason}",
    "A song that is left out.",
    fields={"song": "text", "reason": "text"},
)
MOVED_ROWS_MORE = Message(
    "moved_folder.rows_more",
    "{n} more",
    "Last line of the songs that are left out.",
    fields={"n": "number"},
)
MOVED_LEFT = Message(
    "moved_folder.left",
    "These stay at the old place in BeatNeat",
    "Caption of the songs that are left out.",
)
MOVED_WHAT = Message(
    "moved_folder.what",
    "What changes in BeatNeat",
    "Caption above the folders and settings.",
)
MOVED_CHANGE = Message(
    "moved_folder.change",
    "{before} becomes {after}",
    "A saved folder before and after.",
    fields={"before": "text", "after": "text"},
)
MOVED_SETTINGS = Message(
    "moved_folder.settings",
    "{n} setting names the folder and changes with it.",
    "Under what changes.",
    plural="{n} settings name the folder and change with it.",
    fields={"n": "number"},
)
MOVED_AFTERWARDS = Message(
    "moved_folder.afterwards",
    "Good to know",
    "Caption above the notes.",
)
MOVED_COPY = Message(
    "moved_folder.copy",
    "BeatNeat first copies its database to {folder}. The copy needs {size}, and {free} are free. "
    "You can remove it later in Settings > Backups and recovery > Database size.",
    "Before the takeover or its Undo.",
    fields={"folder": "text", "size": "text", "free": "text"},
)
MOVED_COPY_KEPT = Message(
    "moved_folder.copy_kept",
    "The copy of the database from before the takeover is still there, so no new one is made.",
    "Before the Undo.",
)
MOVED_TIME = Message(
    "moved_folder.time",
    "This takes about {time}.",
    "Before the takeover or its Undo.",
    fields={"time": "text"},
)
MOVED_ALONE = Message(
    "moved_folder.alone",
    "For about {time} of it, nothing else can be changed in BeatNeat.",
    "After how long it takes.",
    fields={"time": "text"},
)
MOVED_SECONDS = Message(
    "moved_folder.seconds",
    "{n} second",
    "A length of time.",
    plural="{n} seconds",
    fields={"n": "number"},
)
MOVED_MINUTES = Message(
    "moved_folder.minutes",
    "{n} minute",
    "A length of time.",
    plural="{n} minutes",
    fields={"n": "number"},
)
MOVED_LOST = Message(
    "moved_folder.lost",
    "{n} earlier change to these songs can't be undone any more after this. Its Undo only works "
    "at the old place.",
    "Before the takeover.",
    plural="{n} earlier changes to these songs can't be undone any more after this. Their Undo "
    "only works at the old place.",
    fields={"n": "number"},
)
MOVED_UNDO_LOST = Message(
    "moved_folder.undo_lost",
    "This can't be undone any more: the music folder moved to {folder} afterwards.",
    "In Activity, on a change from before the folder moved.",
    fields={"folder": "text"},
)
MOVED_UNDO_PARTLY_LOST = Message(
    "moved_folder.undo_partly_lost",
    "Some of these files can't be undone any more: their music folder moved to {folder} "
    "afterwards.",
    "In Activity, on several changes from before the folder moved.",
    fields={"folder": "text"},
)
MOVED_STEP_LOOKING = Message(
    "moved_folder.step_looking",
    "Checking that no song changed",
    "While songs are taken over.",
)
MOVED_STEP_COPYING = Message(
    "moved_folder.step_copying",
    "Copying the library database",
    "While songs are taken over.",
)
MOVED_STEP_CHECKING = Message(
    "moved_folder.step_checking",
    "Checking the copy of the library database",
    "While songs are taken over.",
)
MOVED_STEP_TAKING = Message(
    "moved_folder.step_taking",
    "Giving the songs their new place",
    "While songs are taken over.",
)
MOVED_STEP_RETURNING = Message(
    "moved_folder.step_returning",
    "Giving the songs their old place back",
    "During the Undo.",
)
MOVED_STARTING = Message(
    "moved_folder.starting",
    "Starting",
    "Before the first step.",
)
MOVED_TIME_LEFT = Message(
    "moved_folder.time_left",
    "about {time} left",
    "After how much is done, in per cent.",
    fields={"time": "text"},
)
MOVED_WAITS = Message(
    "moved_folder.waits",
    "Everything else in BeatNeat waits until this is done, so that no other change mixes up the "
    "songs' places. Cancel leaves everything as it was.",
    "While songs are taken over or put back.",
)
MOVED_GONE_FOR_GOOD = Message(
    "moved_folder.gone_for_good",
    "The old folder is gone for good. Its drive is not only disconnected.",
    "A checkbox the person has to tick.",
)
MOVED_CHECK_RESULT = Message(
    "moved_folder.check_result",
    "BeatNeat could not check whether the change was saved. The database copy was kept. "
    "Open Music folder moved again to check.",
    "The database could not be read after a problem at the end of a change.",
)
MOVED_PERSON_ONLY = Message(
    "moved_folder.person_only",
    "Only you can confirm that the old folder is gone. Open Music folder moved in BeatNeat.",
    "A connected AI app tried to confirm that a folder is gone.",
)
MOVED_STILL_HAS_SONGS = Message(
    "moved_folder.still_has_songs",
    "The old folder still has songs. Check both folders before continuing.",
    "The old folder has songs that the Library didn't know there.",
)
MOVED_TAKE = Message(
    "moved_folder.take",
    "Take over {n} song",
    "The button that confirms what the window shows.",
    plural="Take over {n} songs",
    fields={"n": "number"},
)
MOVED_TAKEN = Message(
    "moved_folder.taken",
    "{n} song has its new place in BeatNeat. A copy of the library database is saved.",
    "After the takeover.",
    plural="{n} songs have their new place in BeatNeat. A copy of the library database is saved.",
    fields={"n": "number"},
)
MOVED_LEFT_OUT = Message(
    "moved_folder.left_out",
    "{n} song was left out.",
    "After the takeover.",
    plural="{n} songs were left out.",
    fields={"n": "number"},
)
MOVED_UNDO = Message(
    "moved_folder.undo",
    "Undo the takeover",
    "Button.",
)
MOVED_UNDO_NOTE = Message(
    "moved_folder.undo_note",
    "Undo gives the songs of {folder} their old place back in BeatNeat. No music file is changed.",
    "Beside the Undo button.",
    fields={"folder": "text"},
)
MOVED_UNDONE = Message(
    "moved_folder.undone",
    "The songs have their old place back.",
    "After the Undo.",
)
MOVED_STOPPED = Message(
    "moved_folder.stopped",
    "Stopped. What was compared is kept.",
    "A comparison was cancelled.",
)
MOVED_NOT_DONE = Message(
    "moved_folder.not_done",
    "Nothing changed.",
    "A takeover or Undo was cancelled.",
)
MOVED_CLOSE = Message(
    "moved_folder.close",
    "Close",
    "Button.",
)
MOVED_HOME_ROW = Message(
    "moved_folder.home_row",
    "Library folder",
    "Home, a library folder without its songs.",
)
MOVED_HOME_STATE = Message(
    "moved_folder.home_state",
    "Songs not found",
    "Home, a library folder without its songs.",
)
MOVED_HOME_NEED = Message(
    "moved_folder.home_need",
    "The songs in {folder} are not there",
    "Home, a library folder without its songs.",
    fields={"folder": "text"},
)
MOVED_HOME_MOVED = Message(
    "moved_folder.home_moved",
    "{place} has the same songs. If the folder moved, BeatNeat keeps your reviews and history.",
    "Home, where the songs may be now.",
    fields={"place": "text"},
)
MOVED_HOME_GONE = Message(
    "moved_folder.home_gone",
    "If the folder moved, show BeatNeat its new place. Then your reviews and history stay.",
    "Home, the songs were found nowhere.",
)
MOVED_HOME_ACTION = Message(
    "moved_folder.home_action",
    "Show",
    "Home, the button that opens the window.",
)
