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
SPLIT_ALBUM_ARTIST_SORT = Message(
    "albums.split_album_artist_sort",
    "Album artist sort name",
    "Albums. Why a player may show more than one album.",
)
SPLIT_ALBUM_ID = Message(
    "albums.split_album_id",
    "MusicBrainz release ID",
    "Albums. Why a player may show more than one album.",
)
SPLIT_ALBUM_SORT = Message(
    "albums.split_album_sort",
    "Album sort name",
    "Albums. Why a player may show more than one album.",
)
SPLIT_AMBIGUOUS = Message(
    "albums.split_ambiguous",
    "These songs have more than one value for the album title, edition or release ID. "
    "Check their tags.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_ARTIST_ID = Message(
    "albums.split_artist_id",
    "MusicBrainz album artist ID",
    "Albums. Why a player may show more than one album.",
)
SPLIT_AWAY = Message(
    "albums.split_away",
    "Not connected: {drives}",
    "Albums. Why a player may show more than one album.",
    fields={"drives": "text"},
)
SPLIT_BUSY = Message(
    "albums.split_busy",
    "The songs are still being read. Wait, or choose Cancel.",
    "Albums. Why a player may show more than one album.",
)
WHY_SPLIT_CHANGED = Message(
    "albums.split_changed",
    "Left out: the album title in these files has changed. Scan them again.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_CHECK = Message(
    "albums.split_check",
    "Compare songs",
    "Albums. Why a player may show more than one album.",
)
SPLIT_CLOSE_TIP = Message(
    "albums.split_close_tip",
    "Stop the comparison and close this window.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_COMPILATION = Message(
    "albums.split_compilation",
    "Compilation mark",
    "Albums. Why a player may show more than one album.",
)
SPLIT_COPIES = Message(
    "albums.split_copies",
    "These look like copies of the same songs. That is fine if you want both.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_CURE = Message(
    "albums.split_cure",
    "For one album in {players}: {same}",
    "Albums. Why a player may show more than one album.",
    fields={"players": "text", "same": "text"},
)
SPLIT_DATE = Message(
    "albums.split_date",
    "Year or date",
    "Albums. Why a player may show more than one album.",
)
SPLIT_DISC = Message(
    "albums.split_disc",
    "Disc",
    "Albums. Why a player may show more than one album.",
)
SPLIT_FAIL = Message(
    "albums.split_fail",
    "Could not finish. Refresh the Library and try again.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_FEW = Message(
    "albums.split_few",
    "Fewer than two songs matched. Check the album title and scan your folders again.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_FOLDER = Message(
    "albums.split_folder",
    "Folder",
    "Albums. Why a player may show more than one album.",
)
SPLIT_FORMAT = Message(
    "albums.split_format",
    "File format",
    "Albums. Why a player may show more than one album.",
)
SPLIT_HIDDEN = Message(
    "albums.split_hidden",
    "The marks ␣ and ◇ show extra spaces and hidden characters.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_KEEP = Message(
    "albums.split_keep",
    "Different editions or discs can be right. Keep them as they are.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_LIMIT = Message(
    "albums.split_limit",
    "More than 256 songs share this title. The comparison stopped.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_MISSING = Message(
    "albums.split_missing",
    "Missing",
    "Albums. Why a player may show more than one album.",
)
SPLIT_NONE = Message(
    "albums.split_none",
    "No tested player splits these songs for their tags or folders.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_NO_PLAYER = Message(
    "albums.split_no_player",
    "Different, but no player splits for it",
    "Albums. Why a player may show more than one album.",
)
WHY_SPLIT_NUMBER = Message(
    "albums.split_number",
    "Song number",
    "Albums. Why a player may show more than one album.",
)
SPLIT_OTHERS = Message(
    "albums.split_others",
    "The others",
    "Albums. Why a player may show more than one album.",
)
SPLIT_OTHER_ALBUM = Message(
    "albums.split_other_album",
    "This may be another album with the same title. If so, leave it as it is.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_PLEX_LOCAL = Message(
    "albums.split_plex_local",
    "Plex with “Prefer local metadata”",
    "Albums. Why a player may show more than one album.",
)
SPLIT_PLEX_USUAL = Message(
    "albums.split_plex_usual",
    "Plex with its usual settings",
    "Albums. Why a player may show more than one album.",
)
SPLIT_PREVIEW = Message(
    "albums.split_preview",
    "Review tag change…",
    "Albums. Why a player may show more than one album.",
)
SPLIT_PREVIEW_TIP = Message(
    "albums.split_preview_tip",
    "Open Edit tags for just the songs listed below. Check the preview before you confirm.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_READING = Message(
    "albums.split_reading",
    "Checking the saved album titles…",
    "Albums. Why a player may show more than one album.",
)
SPLIT_READING_SONGS = Message(
    "albums.split_reading_songs",
    "Reading the songs…",
    "Albums. Why a player may show more than one album.",
)
SPLIT_READ_ONLY = Message(
    "albums.split_read_only",
    "You can review the change when you have write access.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_REASON_ALBUM = Message(
    "albums.split_reason_album",
    "has another album title",
    "Albums. Why a player may show more than one album.",
    plural="have another album title",
)
SPLIT_REASON_ARTIST_MIXED = Message(
    "albums.split_reason_artist_mixed",
    "does not have the same artist",
    "Albums. Why a player may show more than one album.",
    plural="do not all have the same artist",
)
SPLIT_REASON_ARTIST_NONE = Message(
    "albums.split_reason_artist_none",
    "has no artist",
    "Albums. Why a player may show more than one album.",
    plural="have no artist",
)
SPLIT_REASON_ARTIST_ONLY = Message(
    "albums.split_reason_artist_only",
    "has an artist",
    "Albums. Why a player may show more than one album.",
    plural="have an artist",
)
SPLIT_REASON_ARTIST_OTHER = Message(
    "albums.split_reason_artist_other",
    "has another artist",
    "Albums. Why a player may show more than one album.",
    plural="have another artist",
)
SPLIT_REASON_COMPILATION = Message(
    "albums.split_reason_compilation",
    "is marked as a compilation",
    "Albums. Why a player may show more than one album.",
    plural="are marked as a compilation",
)
SPLIT_REASON_FOLDER = Message(
    "albums.split_reason_folder",
    "is in another folder",
    "Albums. Why a player may show more than one album.",
    plural="are in another folder",
)
SPLIT_REASON_NO_COMPILATION = Message(
    "albums.split_reason_no_compilation",
    "is not marked as a compilation",
    "Albums. Why a player may show more than one album.",
    plural="are not marked as a compilation",
)
SPLIT_REASON_NUMBER = Message(
    "albums.split_reason_number",
    "has a song number that is already there",
    "Albums. Why a player may show more than one album.",
    plural="have song numbers that are already there",
)
SPLIT_REASON_NUMBER_NONE = Message(
    "albums.split_reason_number_none",
    "has no song number",
    "Albums. Why a player may show more than one album.",
    plural="have no song numbers",
)
SPLIT_REASON_OWNER_MIXED = Message(
    "albums.split_reason_owner_mixed",
    "does not name the same album artist",
    "Albums. Why a player may show more than one album.",
    plural="do not all name the same album artist",
)
SPLIT_REASON_OWNER_NONE = Message(
    "albums.split_reason_owner_none",
    "names no album artist",
    "Albums. Why a player may show more than one album.",
    plural="name no album artist",
)
SPLIT_REASON_OWNER_ONLY = Message(
    "albums.split_reason_owner_only",
    "names an album artist",
    "Albums. Why a player may show more than one album.",
    plural="name an album artist",
)
SPLIT_REASON_OWNER_OTHER = Message(
    "albums.split_reason_owner_other",
    "names another album artist",
    "Albums. Why a player may show more than one album.",
    plural="name another album artist",
)
SPLIT_REASON_RELEASE_NONE = Message(
    "albums.split_reason_release_none",
    "has no MusicBrainz release ID",
    "Albums. Why a player may show more than one album.",
    plural="have no MusicBrainz release ID",
)
SPLIT_REASON_RELEASE_ONLY = Message(
    "albums.split_reason_release_only",
    "has a MusicBrainz release ID",
    "Albums. Why a player may show more than one album.",
    plural="have a MusicBrainz release ID",
)
SPLIT_REASON_RELEASE_OTHER = Message(
    "albums.split_reason_release_other",
    "has another MusicBrainz release ID",
    "Albums. Why a player may show more than one album.",
    plural="have another MusicBrainz release ID",
)
SPLIT_REASON_VERSION_NONE = Message(
    "albums.split_reason_version_none",
    "names no edition",
    "Albums. Why a player may show more than one album.",
    plural="name no edition",
)
SPLIT_REASON_VERSION_ONLY = Message(
    "albums.split_reason_version_only",
    "names an edition",
    "Albums. Why a player may show more than one album.",
    plural="name an edition",
)
SPLIT_REASON_VERSION_OTHER = Message(
    "albums.split_reason_version_other",
    "names another edition",
    "Albums. Why a player may show more than one album.",
    plural="name another edition",
)
SPLIT_RELEASE_TYPE = Message(
    "albums.split_release_type",
    "Release type",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SAME_ALBUM = Message(
    "albums.split_same_album",
    "the same album title",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SAME_COMPILATION = Message(
    "albums.split_same_compilation",
    "the same compilation mark",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SAME_FOLDER = Message(
    "albums.split_same_folder",
    "the same folder",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SAME_NUMBER = Message(
    "albums.split_same_number",
    "other song numbers or a disc number for each disc",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SAME_OWNER = Message(
    "albums.split_same_owner",
    "the same album artist",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SAME_RELEASE = Message(
    "albums.split_same_release",
    "the same MusicBrainz release ID",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SAME_VERSION = Message(
    "albums.split_same_version",
    "the same edition",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SAVED = Message(
    "albums.split_saved",
    "These songs could not be read. Their values from the last scan are used.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SEARCH = Message(
    "albums.split_search",
    "Enter the album title without the artist.",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SEEN = Message(
    "albums.split_seen",
    "Last saved Plex groups for matched songs",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SHOWN = Message(
    "albums.split_shown",
    "{players} shows this album {times} times, because {songs} {reasons}.",
    "Albums. Why a player may show more than one album.",
    plural="{players} show this album {times} times, because {songs} {reasons}.",
    fields={"players": "text", "times": "number", "songs": "text", "reasons": "text"},
)
SPLIT_SIDE = Message(
    "albums.split_side",
    "This song",
    "Albums. Why a player may show more than one album.",
    plural="These songs",
)
WHY_SPLIT_SONGS = Message(
    "albums.split_songs",
    "Songs",
    "Albums. Why a player may show more than one album.",
)
SPLIT_SUGGEST_ALBUM = Message(
    "albums.split_suggest_album",
    "Suggestion: album title “{name}” for this song. It joins it with the rest of the folder "
    "in {players}.",
    "Albums. Why a player may show more than one album.",
    plural="Suggestion: album title “{name}” for these songs. It joins them with the rest of the "
    "folder in {players}.",
    fields={"name": "text", "players": "text"},
)
SPLIT_SUGGEST_OWNER = Message(
    "albums.split_suggest_owner",
    "Suggestion: album artist “{name}” for this song. It joins it with the rest of the "
    "folder in {players}.",
    "Albums. Why a player may show more than one album.",
    plural="Suggestion: album artist “{name}” for these songs. It joins them with the rest of the "
    "folder in {players}.",
    fields={"name": "text", "players": "text"},
)
SPLIT_THESE = Message(
    "albums.split_these",
    "this song",
    "Albums. Why a player may show more than one album.",
    plural="these songs",
)
SPLIT_TIP = Message(
    "albums.split_tip",
    "Read the songs of one album and see which player splits it, and why. No player is contacted.",
    "Albums. Why a player may show more than one album.",
)
WHY_SPLIT_TITLE = Message(
    "albums.split_title",
    "Why is this album split?",
    "Albums. Why a player may show more than one album.",
)
SPLIT_VERSION = Message(
    "albums.split_version",
    "Edition",
    "Albums. Why a player may show more than one album.",
)
