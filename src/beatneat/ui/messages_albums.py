"""Reading an exact selection on the Albums page."""

from beatneat.messages import Message

READING_SELECTION = Message(
    "albums.reading_selection", "Reading selected tracks", "Albums progress"
)
SELECTION_CHANGED = Message(
    "albums.selection_changed",
    "Some selected tracks are no longer listed. Refresh Albums and select them again.",
    "Albums selection no longer matches the library.",
)
