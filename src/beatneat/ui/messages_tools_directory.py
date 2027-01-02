"""Labels for the four groups on the Tools page."""

from beatneat.messages import Message

DIRECTORY_NEED = Message(
    "tools.directory.need", "Need you", "Tools with findings or an unfinished task."
)
DIRECTORY_SHOW = Message("tools.directory.show", "Show", "Menu for filtering the list of tools.")
DIRECTORY_WHERE = Message(
    "tools.directory.where", "Where is my tool?", "Menu of former tool names."
)
DIRECTORY_MOVED = Message(
    "tools.directory.moved",
    "{n} older names joined another tool or moved. You can still search for them.",
    "Beside the menu of former tool names.",
    fields={"n": "number"},
)
DIRECTORY_COVERS = Message("tools.directory.covers", "Covers", "Heading for two cover tools.")
DIRECTORY_COVER_NOTE = Message(
    "tools.directory.cover_note", "Find better ones, or choose one yourself", "About cover tools."
)
DIRECTORY_HEALTH = Message("tools.directory.health", "File health", "Heading for five file tools.")
DIRECTORY_HEALTH_NOTE = Message(
    "tools.directory.health_note",
    "Is anything damaged, and can it be repaired?",
    "About file tools.",
)
DIRECTORY_TEMPO = Message(
    "tools.directory.tempo", "Tempo, key and mood", "Heading for sound measurements."
)
DIRECTORY_TEMPO_NOTE = Message(
    "tools.directory.tempo_note", "Measure songs, then save it in their tags", "About measurements."
)
DIRECTORY_PLEX = Message(
    "tools.directory.plex", "Plex artists and albums", "Heading for two Plex tools."
)
DIRECTORY_PLEX_NOTE = Message(
    "tools.directory.plex_note", "Tidy what Plex shows twice or wrongly", "About Plex tools."
)
DIRECTORY_LOOK_UP = Message("tools.directory.look_up", "Look up songs", "Open Research.")
DIRECTORY_SAME = Message("tools.directory.same", "Same song twice", "Open Duplicates.")
DIRECTORY_FILES = Message("tools.directory.files", "Changes files", "What a tool can change.")
DIRECTORY_FILES_PLEX = Message(
    "tools.directory.files_plex", "Changes files and Plex", "Possible changes."
)
DIRECTORY_CHANGES_PLEX = Message(
    "tools.directory.changes_plex", "Changes Plex", "Possible changes."
)
DIRECTORY_RESTORE = Message("tools.directory.restore", "Can restore files", "Possible changes.")
DIRECTORY_RENAME = Message("tools.directory.rename", "Renames files", "Possible changes.")
DIRECTORY_MOVES = Message("tools.directory.moves", "Moves files, with Undo", "Possible changes.")
DIRECTORY_REVIEW = Message(
    "tools.directory.review", "Reads only, then Review", "Research sends suggestions."
)
DIRECTORY_LISTS = Message(
    "tools.directory.lists", "Changes Plex and lists", "What Playlists can change."
)
DIRECTORY_SERVER = Message(
    "tools.directory.server", "Changes the server", "What Media servers can change."
)
DIRECTORY_ARTISTS = Message(
    "tools.directory.artists", "One spelling per artist, in your files and in Plex", "Artist names."
)
DIRECTORY_GENRES = Message(
    "tools.directory.genres", "Junk, missing and misspelled genres", "Genres."
)
DIRECTORY_BACKUPS = Message(
    "tools.directory.backups",
    "Is music missing here that a backup still has?",
    "Backup comparison.",
)
DIRECTORY_MISSING = Message(
    "tools.directory.missing",
    "Albums, EPs and singles you don't have by an artist",
    "Missing albums.",
)
DIRECTORY_SYNC = Message(
    "tools.directory.sync", "Send your tags, dates and covers to Plex", "Sync to Plex."
)
DIRECTORY_PLAYLISTS = Message(
    "tools.directory.playlists",
    "Repeats, order and spread, and copies for other players",
    "Playlists.",
)
DIRECTORY_SERVERS = Message(
    "tools.directory.servers",
    "Jellyfin, Emby, Navidrome, Kodi, JRiver and Lidarr",
    "Media servers.",
)
DIRECTORY_LAST_USED = Message(
    "tools.directory.last_used",
    "Last used {when}",
    "Most recent run of one part of a tool.",
    fields={"when": "text"},
)

DIRECTORY_FINE = Message(
    "tools.directory.fine",
    "Fine · {when}",
    "Date of a complete clean check.",
    fields={"when": "text"},
)
