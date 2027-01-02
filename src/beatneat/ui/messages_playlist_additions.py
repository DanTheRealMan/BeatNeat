"""Adding songs and selecting a playlist owner."""

from beatneat.messages import Message

ADD_SMART = Message(
    "playlists.add.smart", "The program fills this playlist by itself.", "Add songs to a playlist."
)
ADD_OTHER = Message(
    "playlists.add.other",
    "BeatNeat did not write this file or someone changed it.",
    "Add songs to a playlist.",
)
ADD_CHANGED = Message(
    "playlists.add.changed", "The playlist changed. Check it again.", "Add songs to a playlist."
)
ADD_AWAY = Message(
    "playlists.add.away",
    "BeatNeat could not check the whole playlist. Check the connection and try again.",
    "Add songs to a playlist.",
)
ADD_KEY = Message(
    "playlists.add.key",
    "Save a key for this program in Settings first.",
    "Add songs to a playlist.",
)
ADD_USER = Message("playlists.add.user", "Playlist user ID", "Add songs to a playlist.")
ADD_CHOOSE = Message(
    "playlists.add.choose",
    "Choose a playlist you can change or give a new playlist a different name.",
    "Add songs to a playlist.",
)
ADD_WAIT = Message(
    "playlists.add.wait",
    "The change could not be checked. Check the playlist before trying again.",
    "Add songs to a playlist.",
)
ADD_OWNER = Message(
    "playlists.add.owner",
    "Save the playlist user ID in Settings first.",
    "Add songs to a playlist.",
)
ADD_CHECK = Message(
    "playlists.add.check", "Checking songs for the playlist", "Add songs to a playlist."
)
ADD_WRITE = Message("playlists.add.write", "Changing the playlist", "Add songs to a playlist.")
ADD_UNDONE = Message(
    "playlists.add.undone",
    "These songs were already taken back.",
    "Undo of songs added to a playlist, a second time.",
)
ADD_UNDO_OPEN = Message(
    "playlists.add.undo_open",
    "The Undo isn't finished. Click Undo again in Activity to finish it.",
    "Undo of songs added to a playlist. The program stopped in the middle.",
)
ADD_UNDO_SHORT = Message(
    "playlists.add.undo_short",
    "An Undo isn't finished, so songs are missing from this playlist. Click Undo again in "
    "Activity to bring them back.",
    "Undo of songs added to a playlist. JRiver stopped while it filled the playlist again.",
)
ADD_UNDO_LATE = Message(
    "playlists.add.undo_late",
    "An Undo isn't finished, so songs can be missing from this playlist, and JRiver may still be "
    "working on it. Click Undo again in Activity in half an hour, or after BeatNeat's next start.",
    "Undo of songs added to a playlist. JRiver gave no answer.",
)
ADD_KEPT = Message(
    "playlists.add.kept",
    "BeatNeat renews this playlist by itself, and added songs would end that.",
    "Add songs to a playlist. A copy that BeatNeat makes anew every night.",
)
ADD_UNDO_GONE = Message(
    "playlists.add.undo_gone",
    "This playlist isn't there any more, or it has another name now. Nothing was changed.",
    "Undo of songs added to a playlist.",
)
ADD_UNDO_CHANGED = Message(
    "playlists.add.undo_changed",
    "Somebody changed this playlist since. BeatNeat can't tell the added songs apart now, so the "
    "playlist stays as it is.",
    "Undo of songs added to a playlist. For files and JRiver, which don't number their entries.",
)
ADD_NONE_LEFT = Message(
    "playlists.add.none_left",
    "Somebody moved or removed these songs in the playlist since. It stays as it is.",
    "Undo of songs added to a playlist. None of them can be taken back.",
)
_ROW = "Activity, a row for songs that were added to playlists."
_LIST = _ROW + " The field is a playlist with its program: Road Songs (Plex)."
_UNDO = "Activity, Undo of songs that were added to playlists."
ADDED_TO = Message(
    "playlists.added.to",
    "Added {n} song to {name}",
    _ROW,
    plural="Added {n} songs to {name}",
    fields={"n": "number", "name": "text"},
)
ADDED_OPEN = Message("playlists.added.open", "Songs for {name}", _ROW, fields={"name": "text"})
ADDED_LISTS = Message(
    "playlists.added.lists",
    "Added songs to {n} playlist",
    _ROW,
    plural="Added songs to {n} playlists",
    fields={"n": "number"},
)
ADDED_LIST = Message(
    "playlists.added.list",
    "{name}: {n} song",
    _LIST,
    plural="{name}: {n} songs",
    fields={"n": "number", "name": "text"},
)
ADDED_FILE = Message("playlists.added.file", "Playlist file", _ROW + " In place of a program.")
ADDED_ALREADY = Message(
    "playlists.added.already",
    "{n} song was already there",
    _ROW,
    plural="{n} songs were already there",
    fields={"n": "number"},
)
ADDED_UNKNOWN = Message(
    "playlists.added.unknown",
    "{n} song stayed out because the program doesn't know it",
    _ROW,
    plural="{n} songs stayed out because the program doesn't know them",
    fields={"n": "number"},
)
ADDED_SHORT = Message(
    "playlists.added.short",
    "{n} song didn't arrive",
    _ROW,
    plural="{n} songs didn't arrive",
    fields={"n": "number"},
)
ADDED_WAITS = Message(
    "playlists.added.waits", "Not finished. BeatNeat checks it at the next start", _ROW
)
ADDED_MISSING = Message(
    "playlists.added.missing",
    "Songs can be missing from the playlist until the Undo is finished",
    _ROW + " JRiver stopped in the middle of an Undo.",
)
ADDED_UNSURE = Message(
    "playlists.added.unsure",
    "Somebody changed the playlist meanwhile. BeatNeat can't tell which songs arrived",
    _ROW,
)
ADDED_SONG = Message("playlists.added.song", "Added", _ROW + " Behind the name of a song.")
ADDED_SONG_ALREADY = Message(
    "playlists.added.song_already", "Already there", _ROW + " Behind the name of a song."
)
ADDED_SONG_UNKNOWN = Message(
    "playlists.added.song_unknown",
    "Stayed out. The program doesn't know this song",
    _ROW + " Behind the name of a song.",
)
ADDED_SONG_SHORT = Message(
    "playlists.added.song_short", "Didn't arrive", _ROW + " Behind the name of a song."
)
ADDED_UNDO = Message("playlists.added.undo", "Undo the added songs", _UNDO + " Title.")
ADDED_UNDO_LIST = Message(
    "playlists.added.undo_list", "Undo this playlist", _UNDO + " Button for one of several."
)
ADDED_UNDO_LIST_TIP = Message(
    "playlists.added.undo_list_tip",
    "Take only the songs of this playlist out again. A confirmation follows.",
    _UNDO,
)
ADDED_CHANGES = Message("playlists.added.changes", "Changes playlists", _UNDO + " Over the title.")
ADDED_UNDO_NOTE = Message(
    "playlists.added.undo_note", "Only the songs that this click added go out again.", _UNDO
)
ADDED_UNDO_FIELD = Message("playlists.added.undo_field", "Added songs", _UNDO)
ADDED_UNDO_STAY = Message(
    "playlists.added.undo_stay",
    "{n} stays",
    _UNDO + " How many of the songs stay.",
    plural="{n} stay",
    fields={"n": "number"},
)
ADDED_UNDO_CHECK = Message(
    "playlists.added.undo_check", "Check each playlist again before it is changed", _UNDO
)
ADDED_UNDO_TAKE = Message(
    "playlists.added.undo_take", "Take the songs out and read the playlist once more", _UNDO
)
ADDED_LEFT = Message(
    "playlists.added.left",
    "Somebody moved or removed in the playlist, so left alone: {names}",
    _UNDO + " Names of songs.",
    fields={"names": "text"},
)
ADDED_BACK = Message(
    "playlists.added.back",
    "{n} song is out of {name} again.",
    _LIST,
    plural="{n} songs are out of {name} again.",
    fields={"n": "number", "name": "text"},
)
ADDED_REASON = Message(
    "playlists.added.reason",
    "{name}: {reason}",
    _LIST + " Then a sentence that says why it can't be undone.",
    fields={"name": "text", "reason": "text"},
)
ADDED_LATER = Message(
    "playlists.added.later",
    "It can't be reached now. Nothing was changed. Try Undo again later.",
    _UNDO + " Behind the name of the playlist.",
)
ADD_STALE = Message(
    "playlists.add.stale",
    "Preview the playlist again before making this change.",
    "Add songs to a playlist.",
)
