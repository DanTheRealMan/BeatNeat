"""Activity's choices for putting back changes."""

from beatneat.messages import Message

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
