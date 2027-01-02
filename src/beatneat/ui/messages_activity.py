"""Activity's choices for putting back changes."""

from beatneat.messages import Message

FOUND_HINT = Message(
    "activity.found_hint",
    "Search by track or artist",
    "Activity, song search.",
)
HIDDEN_DONE = Message(
    "activity.hidden_done", "Removed the Hidden mark", "Activity, Windows Hidden mark."
)
HIDDEN_UNDONE = Message(
    "activity.hidden_undone", "Put the Hidden mark back", "Activity, Windows Hidden mark."
)
HIDDEN_STOPPED = Message(
    "activity.hidden_stopped", "Hidden song repair stopped", "Activity, Windows Hidden mark."
)
HIDDEN_UNDO = Message(
    "activity.hidden_undo",
    "Put the Hidden mark back on the same song. The file stays in place.",
    "Activity, Windows Hidden mark.",
)
UNDO_ALBUM = Message(
    "activity.action.undo_album",
    "Undo this album…",
    "Activity. Check the changes to one release in a group of Review writes.",
)
ALBUM_SCOPE = Message(
    "activity.action.album_scope",
    "Only changes to {album} in this entry will be checked.",
    "Activity. The album name comes from the saved changes.",
    fields={"album": "text"},
)
CHANGE_UNAVAILABLE = Message(
    "activity.action.unavailable",
    "Undo is unavailable for this change to {path}.",
    "Activity. A later change or a missing backup prevents a separate Undo.",
    fields={"path": "text"},
)
UNDO_HELP = Message(
    "activity.help.undo_scope",
    "Open a row to see whether you can undo one song, one album or the batch.",
    "Activity Help. Each tool offers only the choices its history supports.",
)
RETAINED_COPIES = Message(
    "activity.covers.retained_copies",
    "BeatNeat keeps full file backups for {kept} of {count} cover changes.",
    "Saved covers. The other songs can still use their saved history for Undo.",
    fields={"kept": "number", "count": "number"},
)
FOUND_CHANGE = Message(
    "activity.found_change",
    "Changed {name}",
    "Activity, song search.",
    fields={"name": "text"},
)
FOUND_COVER = Message(
    "activity.found_cover",
    "Embedded a cover in {name}",
    "Activity, song search.",
    fields={"name": "text"},
)
FOUND_GENRE = Message(
    "activity.found_genre",
    "Repaired the genre of {name}",
    "Activity, song search.",
    fields={"name": "text"},
)
FOUND_REMOVE = Message(
    "activity.found_remove",
    "Removed {n} copy of {name}",
    "Activity, song search.",
    plural="Removed {n} copies of {name}",
    fields={"n": "number", "name": "text"},
)
FOUND_RESTORE = Message(
    "activity.found_restore",
    "Restored {name}",
    "Activity, song search.",
    fields={"name": "text"},
)
FOUND_MORE = Message(
    "activity.found_more",
    "and {n} more song",
    "Activity, song search.",
    plural="and {n} more songs",
    fields={"n": "number"},
)
FOUND_PART = Message(
    "activity.found_part",
    "part of {n} file",
    "Activity, song search.",
    plural="part of {n} files",
    fields={"n": "number"},
)
FOUND_VERIFIED = Message(
    "activity.found_verified",
    "Files verified",
    "Activity, song search.",
)
FOUND_BUSY = Message(
    "activity.found_busy",
    "Searching Activity…",
    "Activity, song search.",
)
LINK_REMOVE = Message(
    "activity.link_remove",
    "Show the removal",
    "Activity, a removal and its restore.",
)
LINK_RESTORE = Message(
    "activity.link_restore",
    "Show the restore",
    "Activity, a removal and its restore.",
)
LINK_BACK = Message(
    "activity.link_back",
    "{n} already put back {when}",
    "Activity, a removal and its restore.",
    plural="{n} already put back {when}",
    fields={"n": "number", "when": "text"},
)
LINK_ORIGIN = Message(
    "activity.link_origin",
    "one of the {n} copies removed {when}",
    "Activity, a removal and its restore.",
    fields={"n": "number", "when": "text"},
)
LINK_GROUP = Message(
    "activity.link_group",
    "removed {when}",
    "Activity, a removal and its restore.",
    fields={"when": "text"},
)
LINK_UNDO = Message(
    "activity.link_undo",
    "Undo the other {n}…",
    "Activity, a removal and its restore.",
    fields={"n": "number"},
)
LINK_PATH = Message(
    "activity.link_path",
    "Put back",
    "Activity, a removal and its restore.",
)
LINK_FROM = Message(
    "activity.link_from",
    "From",
    "Activity, a removal and its restore.",
)
LINK_KEPT = Message(
    "activity.link_kept",
    "Kept",
    "Activity, a removal and its restore.",
)
LINK_DETAILS = Message(
    "activity.link_details",
    "Details: {n} verified step",
    "Activity, a removal and its restore.",
    plural="Details: {n} verified steps",
    fields={"n": "number"},
)
LINK_CHECKED = Message(
    "activity.link_checked",
    "Checked the copy in the recovery folder, byte for byte",
    "Activity, a removal and its restore.",
)
LINK_COMPLETE = Message(
    "activity.link_complete",
    "Put the copy back and checked it again",
    "Activity, a removal and its restore.",
)
