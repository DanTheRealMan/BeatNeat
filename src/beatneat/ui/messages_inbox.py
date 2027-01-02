"""Inbox folders, settings, permission and Review. Translate at display time."""

from beatneat.messages import Message

INBOX_HEADING = Message("review.inbox_folders.inbox", "Inbox", "Inbox folders.")
INBOX_ALL = Message("review.inbox_folders.all", "All folders", "Inbox folders.")
INBOX_ADD = Message("review.inbox_folders.add", "+ Add a folder…", "Inbox folders.")
INBOX_OWN = Message("review.inbox_folders.own", "Own choice", "Inbox folders.")
INBOX_RESET = Message(
    "review.inbox_folders.reset", "Back to the choice for all folders", "Inbox folders."
)
INBOX_SAME = Message("review.inbox_folders.same", "Same for all folders", "Inbox folders.")
INBOX_AS_ALL = Message("review.inbox_folders.as_all", "As for all folders", "Inbox folders.")
INBOX_THIS = Message("review.inbox_folders.this", "This folder", "Inbox folders.")
INBOX_FOLDERS = Message("review.inbox_folders.folders", "Your Inbox folders", "Inbox folders.")
INBOX_REMOVE = Message("review.inbox_folders.remove", "Remove…", "Inbox folders.")
INBOX_PERM = Message("review.inbox_folders.perm", "Permission…", "Inbox folders.")
INBOX_REVOKE = Message("review.inbox_folders.revoke", "Take back", "Inbox folders.")
INBOX_WHEN = Message("review.inbox_folders.when", "When", "Inbox folders.")
INBOX_CHECK_SCHEDULE = Message(
    "review.inbox_folders.check_schedule", "How often to look", "Inbox folders."
)
INBOX_CHECK_TIME = Message(
    "review.inbox_folders.check_time", "Time of a daily look", "Inbox folders."
)
INBOX_SETTLE_MINUTES = Message(
    "review.inbox_folders.settle_minutes", "A file is finished", "Inbox folders."
)
INBOX_ALBUM_WAIT_MINUTES = Message(
    "review.inbox_folders.album_wait_minutes", "Wait for the rest of an album", "Inbox folders."
)
INBOX_SOURCE_RETRY_DAYS = Message(
    "review.inbox_folders.source_retry_days",
    "When an online source does not answer",
    "Inbox folders.",
)
INBOX_STEPS = Message("review.inbox_folders.steps", "Steps", "Inbox folders.")
INBOX_MODE = Message("review.inbox_folders.mode", "What happens by itself", "Inbox folders.")
INBOX_REPAIR = Message("review.inbox_folders.repair", "Repair file problems", "Inbox folders.")
INBOX_TEMPO_KEY = Message("review.inbox_folders.tempo_key", "Tempo and key", "Inbox folders.")
INBOX_MOOD = Message("review.inbox_folders.mood", "Mood", "Inbox folders.")
INBOX_LOUDNESS = Message("review.inbox_folders.loudness", "Loudness", "Inbox folders.")
INBOX_TAGS = Message("review.inbox_folders.tags", "Tags and cover", "Inbox folders.")
INBOX_MOVE = Message("review.inbox_folders.move", "Rename and move", "Inbox folders.")
INBOX_UNSURE_ALBUM = Message(
    "review.inbox_folders.unsure_album", "An album with an unsure song", "Inbox folders."
)
INBOX_REMOVE_EMPTY = Message(
    "review.inbox_folders.remove_empty", "Remove empty album folders", "Inbox folders."
)
INBOX_COPIES = Message(
    "review.inbox_folders.copies", "When I already have the song", "Inbox folders."
)
INBOX_COPY_TAGS = Message(
    "review.inbox_folders.copy_tags", "Tags and cover when a new copy stays", "Inbox folders."
)
INBOX_PLAYLIST = Message("review.inbox_folders.playlist", "Add new songs to", "Inbox folders.")
INBOX_PLAYLIST_PROGRAMS = Message(
    "review.inbox_folders.playlist_programs", "In these programs", "Inbox folders."
)
INBOX_PLAYLIST_WAIT_HOURS = Message(
    "review.inbox_folders.playlist_wait_hours",
    "Wait until a program knows the song",
    "Inbox folders.",
)
INBOX_LIMITS = Message("review.inbox_folders.limits", "Limits", "Inbox folders.")
INBOX_RUN_SONGS = Message("review.inbox_folders.run_songs", "Songs in one run", "Inbox folders.")
INBOX_DAILY_LIMIT = Message(
    "review.inbox_folders.daily_limit", "Ask first when many songs arrive", "Inbox folders."
)
INBOX_PAUSE_FULL_SCREEN = Message(
    "review.inbox_folders.pause_full_screen",
    "Pause while an app fills the screen",
    "Inbox folders.",
)
INBOX_FULL_AUTO = Message(
    "review.inbox_folders.full_auto",
    "Full Auto by hand may include Inbox folders",
    "Inbox folders.",
)
INBOX_DESTINATION = Message(
    "review.inbox_folders.destination", "Finished songs go to", "Inbox folders."
)
INBOX_FOLLOW = Message(
    "review.inbox_folders.follow", "The Inbox also follows these settings", "Inbox folders."
)
INBOX_NAMES = Message("review.inbox_folders.names", "File and folder names", "Inbox folders.")
INBOX_FIELDS = Message("review.inbox_folders.fields", "Which tags may change", "Inbox folders.")
INBOX_SURE = Message("review.inbox_folders.sure", "How sure BeatNeat must be", "Inbox folders.")
INBOX_CUE = Message("review.inbox_folders.cue", "Cue sheets", "Inbox folders.")
INBOX_COVERS = Message("review.inbox_folders.covers", "Covers", "Inbox folders.")
INBOX_QUALITY = Message("review.inbox_folders.quality", "Which copy is better", "Inbox folders.")
INBOX_RATINGS = Message(
    "review.inbox_folders.ratings", "Rating, plays and playlist places", "Inbox folders."
)
INBOX_RECIPE = Message("review.inbox_folders.recipe", "Sound recipe on new songs", "Inbox folders.")
INBOX_FAILURES = Message(
    "review.inbox_folders.failures", "File errors before a stop", "Inbox folders."
)
INBOX_BACKUPS = Message("review.inbox_folders.backups", "Backups and Undo", "Inbox folders.")
INBOX_ACCOUNTS = Message("review.inbox_folders.accounts", "Programs and accounts", "Inbox folders.")
INBOX_OFF = Message("review.inbox_folders.off", "Off", "Inbox folders.")
INBOX_ON = Message("review.inbox_folders.on", "On", "Inbox folders.")
INBOX_EACH = Message(
    "review.inbox_folders.each", "Every {time}", "Inbox folders.", fields={"time": "text"}
)
INBOX_HOUR = Message("review.inbox_folders.hour", "Every hour", "Inbox folders.")
INBOX_DAILY = Message(
    "review.inbox_folders.daily", "Daily at {time}", "Inbox folders.", fields={"time": "text"}
)
INBOX_START = Message("review.inbox_folders.start", "When BeatNeat starts", "Inbox folders.")
INBOX_HAND = Message("review.inbox_folders.hand", "Only by hand", "Inbox folders.")
INBOX_ASK = Message("review.inbox_folders.ask", "Ask me", "Inbox folders.")
INBOX_BETTER = Message("review.inbox_folders.better", "Keep the better one", "Inbox folders.")
INBOX_NEW = Message("review.inbox_folders.new", "Keep the new one", "Inbox folders.")
INBOX_BOTH = Message("review.inbox_folders.both", "Keep both", "Inbox folders.")
INBOX_OLD_TAGS = Message("review.inbox_folders.old_tags", "Old tags stay", "Inbox folders.")
INBOX_NEW_TAGS = Message("review.inbox_folders.new_tags", "New tags", "Inbox folders.")
INBOX_GAPS = Message("review.inbox_folders.gaps", "New tags, gaps filled", "Inbox folders.")
INBOX_PLAYBACK = Message("review.inbox_folders.playback", "Playback tags", "Inbox folders.")
INBOX_STAY = Message("review.inbox_folders.stay", "Do not move", "Inbox folders.")
INBOX_NONE = Message("review.inbox_folders.none", "No playlist", "Inbox folders.")
INBOX_MIX = Message("review.inbox_folders.mix", "New Music", "Inbox folders.")
INBOX_NEW_LIST = Message("review.inbox_folders.new_list", "New playlist…", "Inbox folders.")
INBOX_FILE = Message("review.inbox_folders.file", "Playlist file", "Inbox folders.")
INBOX_PLAYLIST_FOLDER = Message(
    "review.inbox_folders.playlist_folder", "Folder for the playlist file", "Inbox folders."
)
INBOX_MORE_PERMISSION = Message(
    "review.inbox_folders.more_permission",
    "This needs new permission. After saving, the folder only prepares until you agree.",
    "Inbox folders.",
)
INBOX_BAD_TIME = Message(
    "review.inbox_folders.bad_time",
    "“{value}” is not a time. Enter a time from 00:00 to 23:59.",
    "Inbox folders.",
    fields={"value": "text"},
)
INBOX_BAD_VALUE = Message(
    "review.inbox_folders.bad_value",
    "Choose another value for {field}. “{value}” cannot be saved.",
    "Inbox folders.",
    fields={"field": "text", "value": "text"},
)
INBOX_PLAYLIST_EFFECT = Message(
    "review.inbox_folders.playlist_effect",
    "Choose a playlist for finished songs or type a name to start a new one.",
    "Inbox folders.",
)
INBOX_PROGRAM_EFFECT = Message(
    "review.inbox_folders.program_effect",
    "Choose where to add the songs. For a playlist file, choose its folder too.",
    "Inbox folders.",
)
INBOX_PLACE_EFFECT = Message(
    "review.inbox_folders.place_effect",
    "BeatNeat saves the playlist file here. Your songs stay in their music folder.",
    "Inbox folders.",
)
INBOX_PLAYLIST_ABOUT = Message(
    "review.inbox_folders.playlist_about",
    "Once BeatNeat has filed a delivery, each of its tracks also goes on this list. "
    "What is already on it stays.",
    "Inbox folders.",
)
INBOX_PROGRAM_ABOUT = Message(
    "review.inbox_folders.program_about",
    "Every program you tick gets the list. While one of them isn't set up, "
    "the whole Inbox folder waits.",
    "Inbox folders.",
)
INBOX_PLACE_ABOUT = Message(
    "review.inbox_folders.place_about",
    'Only "Playlist file" needs this location. The other programs keep the list themselves.',
    "Inbox folders.",
)
INBOX_LIST_DEFAULT = Message(
    "review.inbox_folders.list_default",
    "Starts empty. This choice stays on this computer.",
    "Inbox folders.",
)
INBOX_LIST_EXAMPLE = Message(
    "review.inbox_folders.list_example",
    "For example, choose New music, tick Playlist file and choose your Playlists folder.",
    "Inbox folders.",
)
INBOX_LIST_CHANGE = Message(
    "review.inbox_folders.list_change",
    "Change this when you want new songs in a different playlist, program or folder.",
    "Inbox folders.",
)
INBOX_LIST_SAFE = Message(
    "review.inbox_folders.list_safe",
    "If a choice is missing, the song waits before anything changes. "
    "Check the folder's permission after saving.",
    "Inbox folders.",
)
INBOX_PLAYLIST_IDS = Message(
    "review.inbox_folders.playlist_ids", "Saved playlists", "Inbox folders."
)
INBOX_WAITING = Message("review.inbox_folders.waiting", "Waiting times…", "Inbox folders.")
INBOX_BETTER_LINK = Message("review.inbox_folders.better_link", "What is better…", "Inbox folders.")
INBOX_FIELDS_LINK = Message(
    "review.inbox_folders.fields_link", "Which tags may change…", "Inbox folders."
)
INBOX_TARGET = Message("review.inbox_folders.target", "Target loudness…", "Inbox folders.")
INBOX_NAME_LINK = Message("review.inbox_folders.name_link", "Names…", "Inbox folders.")
INBOX_ADD_ROOT = Message("review.inbox_folders.add_root", "Add a music folder…", "Inbox folders.")
INBOX_SERVERS = Message("review.inbox_folders.servers", "Media servers…", "Inbox folders.")
INBOX_NOT_CONNECTED = Message(
    "review.inbox_folders.not_connected", "This program is not connected.", "Inbox folders."
)
INBOX_NO_TAGS = Message(
    "review.inbox_folders.no_tags", "Playback tags are off in Settings.", "Inbox folders."
)
INBOX_NO_MOOD = Message(
    "review.inbox_folders.no_mood",
    "Mood needs an add-on. Tempo and key work without it.",
    "Inbox folders.",
)
INBOX_NO_SAVE = Message(
    "review.inbox_folders.no_save",
    "These choices could not be saved. This folder only prepares.",
    "Inbox folders.",
)
INBOX_PREPARE = Message("review.inbox_folders.prepare", "Prepare only", "Inbox folders.")
INBOX_CLEAN = Message("review.inbox_folders.clean", "Clean and file", "Inbox folders.")
INBOX_CUSTOM = Message("review.inbox_folders.custom", "My choice", "Inbox folders.")
INBOX_SURE_SONGS = Message(
    "review.inbox_folders.sure_songs", "The sure songs go ahead", "Inbox folders."
)
INBOX_WHOLE = Message("review.inbox_folders.whole", "The whole album waits", "Inbox folders.")
INBOX_NO_WAIT = Message("review.inbox_folders.no_wait", "Do not wait", "Inbox folders.")
INBOX_DAYS = Message(
    "review.inbox_folders.days", "{n} days", "Inbox folders.", fields={"n": "text"}
)
INBOX_DAY = Message("review.inbox_folders.day", "1 day", "Inbox folders.")
INBOX_OVER = Message(
    "review.inbox_folders.over", "More than {n} in a day", "Inbox folders.", fields={"n": "text"}
)
INBOX_TITLE = Message("review.inbox_folders.title", "New Inbox folder", "Inbox folders.")
INBOX_INTRO = Message(
    "review.inbox_folders.intro",
    "Put new music in this folder. BeatNeat does the rest, as far as you allow.",
    "Inbox folders.",
)
INBOX_CHOOSE = Message("review.inbox_folders.choose", "Choose…", "Inbox folders.")
INBOX_SOURCE = Message("review.inbox_folders.source", "New music arrives in", "Inbox folders.")
INBOX_QUESTION = Message(
    "review.inbox_folders.question", "What should happen by itself?", "Inbox folders."
)
INBOX_WAY = Message("review.inbox_folders.way", "The way of a new song", "Inbox folders.")
INBOX_ARRIVE = Message("review.inbox_folders.arrive", "Arrive", "Inbox folders.")
INBOX_IDENTIFY = Message("review.inbox_folders.identify", "Identify", "Inbox folders.")
INBOX_DUPES = Message("review.inbox_folders.dupes", "Copies", "Inbox folders.")
INBOX_FIX = Message("review.inbox_folders.fix", "Repair", "Inbox folders.")
INBOX_MEASURE = Message("review.inbox_folders.measure", "Measure", "Inbox folders.")
INBOX_NAME = Message("review.inbox_folders.name", "Name and folder", "Inbox folders.")
INBOX_LIST = Message("review.inbox_folders.list", "Playlist", "Inbox folders.")
INBOX_ALWAYS = Message("review.inbox_folders.always", "Always", "Inbox folders.")
INBOX_PLAIN = Message("review.inbox_folders.plain", "In plain words", "Inbox folders.")
INBOX_BEFORE = Message("review.inbox_folders.before", "Before it can start", "Inbox folders.")
INBOX_SAVE = Message("review.inbox_folders.save", "Save, prepare only", "Inbox folders.")
INBOX_ALLOW = Message("review.inbox_folders.allow", "Give permission…", "Inbox folders.")
INBOX_CONDITIONAL = Message(
    "review.inbox_folders.conditional",
    "No song changes before you give permission.",
    "Inbox folders.",
)
INBOX_PROPOSE = Message(
    "review.inbox_folders.propose",
    "Finds out what the songs are. You approve every change.",
    "Inbox folders.",
)
INBOX_READY = Message("review.inbox_folders.ready", "Online lookup is on.", "Inbox folders.")
INBOX_OFFLINE = Message(
    "review.inbox_folders.offline",
    "Online lookup is off. This folder can only prepare.",
    "Inbox folders.",
)
INBOX_ROOM = Message("review.inbox_folders.room", "Room for backups", "Inbox folders.")
INBOX_UNKNOWN = Message(
    "review.inbox_folders.unknown",
    "Not checked yet.",
    "Inbox folders.",
)
INBOX_ASK_FIRST = Message(
    "review.inbox_folders.ask_first", "Let BeatNeat file new songs by itself?", "Inbox folders."
)
INBOX_WIDER = Message("review.inbox_folders.wider", "Allow one thing more?", "Inbox folders.")
INBOX_SETTING = Message(
    "review.inbox_folders.setting", "A setting now allows more", "Inbox folders."
)
INBOX_ONLY = Message("review.inbox_folders.only", "For this folder only", "Inbox folders.")
INBOX_MAY = Message("review.inbox_folders.may", "BeatNeat may, without asking", "Inbox folders.")
INBOX_NEVER = Message("review.inbox_folders.never", "BeatNeat never", "Inbox folders.")
INBOX_STOPS = Message("review.inbox_folders.stops", "It stops and asks you", "Inbox folders.")
INBOX_UNTIL = Message(
    "review.inbox_folders.until",
    "Until you allow it, the folder goes on as before.",
    "Inbox folders.",
)
INBOX_UNTIL_SAVE = Message(
    "review.inbox_folders.until_save",
    "Until you answer, this folder only prepares. No song changes.",
    "Inbox folders.",
)
INBOX_NOT_NOW = Message("review.inbox_folders.not_now", "Not now", "Inbox folders.")
INBOX_KEEP_ASKING = Message("review.inbox_folders.keep_asking", "Keep asking me", "Inbox folders.")
INBOX_STILL_PREPARE = Message(
    "review.inbox_folders.still_prepare", "Go on preparing only", "Inbox folders."
)
INBOX_CONFIRM = Message("review.inbox_folders.confirm", "Give permission", "Inbox folders.")
INBOX_MORE = Message("review.inbox_folders.more", "Allow this too", "Inbox folders.")
INBOX_BLOCKED = Message(
    "review.inbox_folders.blocked",
    "Permission is unavailable. This folder only prepares.",
    "Inbox folders.",
)
INBOX_HELP = Message("review.inbox_folders.help", "Help", "Inbox folders.")
INBOX_ALL_CHOICES = Message("review.inbox_folders.all_choices", "All choices…", "Inbox folders.")
INBOX_ARRIVE_HINT = Message(
    "review.inbox_folders.arrive_hint", "Waits until the album is all there", "Inbox folders."
)
INBOX_IDENTIFY_HINT = Message(
    "review.inbox_folders.identify_hint", "Listens and looks the song up", "Inbox folders."
)
INBOX_COPIES_HINT = Message(
    "review.inbox_folders.copies_hint", "You have it already?", "Inbox folders."
)
INBOX_FIX_HINT = Message(
    "review.inbox_folders.fix_hint", "Only what loses nothing", "Inbox folders."
)
INBOX_VOLUME_HINT = Message(
    "review.inbox_folders.volume_hint", "Players play all songs equally loud", "Inbox folders."
)
INBOX_WRITE_HINT = Message(
    "review.inbox_folders.write_hint", "Written once, with a backup", "Inbox folders."
)
INBOX_GOES = Message("review.inbox_folders.goes", "Goes to", "Inbox folders.")
INBOX_ADD_TO = Message("review.inbox_folders.add_to", "Adds the song to", "Inbox folders.")
INBOX_GET = Message("review.inbox_folders.get", "Get it…", "Inbox folders.")
INBOX_RECOMMEND = Message("review.inbox_folders.recommend", "Recommended", "Inbox folders.")
INBOX_CLEAN_HINT = Message(
    "review.inbox_folders.clean_hint",
    "Cleans the songs and files them. Asks when it is not sure.",
    "Inbox folders.",
)
INBOX_CUSTOM_HINT = Message(
    "review.inbox_folders.custom_hint",
    "Switch the steps below on or off, one by one.",
    "Inbox folders.",
)
INBOX_NO_FOLDER = Message(
    "review.inbox_folders.no_folder", "Choose a folder first.", "Inbox folders."
)
INBOX_ALL_HINT = Message(
    "review.inbox_folders.all_hint",
    "These choices count for every Inbox folder. A folder can have its own choice, except "
    "where it says “Same for all folders”.",
    "Inbox folders.",
)
INBOX_ONE_HINT = Message(
    "review.inbox_folders.one_hint",
    "Only for {folder}. What you do not change here follows “All folders”.",
    "Inbox folders.",
    fields={"folder": "text"},
)
INBOX_FOLDER_LIMIT = Message(
    "review.inbox_folders.folder_limit", "Up to 32 folders.", "Inbox folders."
)
INBOX_REMOVE_ASK = Message(
    "review.inbox_folders.remove_ask",
    "Stop looking in this folder? The songs stay where they are.",
    "Inbox folders.",
)
INBOX_GIVEN = Message("review.inbox_folders.given", "Works by itself", "Inbox folders.")
INBOX_APPROVE = Message("review.inbox_folders.approve", "You approve", "Inbox folders.")
INBOX_NO_GENERAL = Message(
    "review.inbox_folders.no_general", "BeatNeat cannot save this choice yet.", "Inbox folders."
)
INBOX_CHANGE = Message("review.inbox_folders.change", "Change…", "Inbox folders.")
INBOX_ARRIVALS = Message(
    "review.inbox_folders.arrivals", "New music, and what BeatNeat does with it", "Inbox folders."
)
INBOX_OPEN = Message("review.inbox_folders.open", "Inbox folders…", "Inbox folders.")
INBOX_CHECK = Message("review.inbox_folders.check", "Check now", "Inbox folders.")
INBOX_PAUSE = Message("review.inbox_folders.pause", "Pause", "Inbox folders.")
INBOX_RESUME = Message("review.inbox_folders.resume", "Continue", "Inbox folders.")
INBOX_ALL_FOLDER = Message(
    "review.inbox_folders.all_folder", "All choices for this folder…", "Inbox folders."
)
INBOX_UNREAD = Message(
    "review.inbox_folders.unread",
    "BeatNeat couldn't check these songs. Try again.",
    "Inbox folders.",
)
INBOX_READING = Message("review.inbox_folders.reading", "Reading new songs…", "Inbox folders.")
INBOX_WAIT = Message("review.inbox_folders.wait", "Waits for you", "Inbox folders.")
INBOX_WORK = Message("review.inbox_folders.work", "On the way", "Inbox folders.")
INBOX_FILED = Message("review.inbox_folders.filed", "Filed today", "Inbox folders.")
INBOX_SONG = Message("review.inbox_folders.song", "Song", "Inbox folders.")
INBOX_WHY = Message("review.inbox_folders.why", "Why it waits", "Inbox folders.")
INBOX_STATE = Message("review.inbox_folders.state", "State", "Inbox folders.")
INBOX_COMPARE = Message("review.inbox_folders.compare", "Compare…", "Inbox folders.")
INBOX_ACTIVITY = Message("review.inbox_folders.activity", "Show in Activity", "Inbox folders.")
INBOX_ARRIVED = Message("review.inbox_folders.arrived", "Arrived", "Inbox folders.")
INBOX_IDENTIFIED = Message("review.inbox_folders.identified", "Identified", "Inbox folders.")
INBOX_COMPARED = Message("review.inbox_folders.compared", "Copies checked", "Inbox folders.")
INBOX_MEASURED = Message("review.inbox_folders.measured", "Measured", "Inbox folders.")
INBOX_DONE = Message("review.inbox_folders.done", "Filed", "Inbox folders.")
INBOX_IN_LIST = Message("review.inbox_folders.in_list", "In playlist", "Inbox folders.")
INBOX_EXISTS = Message(
    "review.inbox_folders.exists", "You already have this song", "Inbox folders."
)
INBOX_INCOMING = Message("review.inbox_folders.incoming", "New, in the Inbox", "Inbox folders.")
INBOX_LIBRARY = Message("review.inbox_folders.library", "In your library", "Inbox folders.")
INBOX_KEEP = Message("review.inbox_folders.keep", "Which one stays?", "Inbox folders.")
INBOX_KEEP_OLD = Message("review.inbox_folders.keep_old", "Keep the one I have", "Inbox folders.")
INBOX_LATER = Message("review.inbox_folders.later", "Decide later", "Inbox folders.")
INBOX_WHAT = Message("review.inbox_folders.what", "What happens then", "Inbox folders.")
INBOX_WHICH = Message("review.inbox_folders.which", "Which song is this?", "Inbox folders.")
INBOX_USE = Message("review.inbox_folders.use", "Use this song", "Inbox folders.")
INBOX_LEAVE = Message("review.inbox_folders.leave", "Leave it here", "Inbox folders.")
INBOX_SEARCH = Message("review.inbox_folders.search", "Search…", "Inbox folders.")
INBOX_DURATION = Message("review.inbox_folders.duration", "Length", "Inbox folders.")
INBOX_UNDO = Message("review.inbox_folders.undo", "Undo", "Inbox folders.")
INBOX_UNDO_SONG = Message("review.inbox_folders.undo_song", "Undo for one song", "Inbox folders.")
INBOX_RUN = Message("review.inbox_folders.run", "Run", "Inbox folders.")
INBOX_ADD_LIST = Message("review.inbox_folders.add_list", "Add to playlist…", "Inbox folders.")
INBOX_WHERE = Message("review.inbox_folders.where", "Where", "Inbox folders.")
INBOX_CANCEL = Message("review.inbox_folders.cancel", "Cancel", "Inbox folders.")
INBOX_ADD_SONGS = Message("review.inbox_folders.add_songs", "Add selected songs", "Inbox folders.")
INBOX_UNAVAILABLE = Message(
    "review.inbox_folders.unavailable",
    "This action is unavailable. Nothing changed.",
    "Inbox folders.",
)
INBOX_RECHECK = Message(
    "review.inbox_folders.recheck", "Check Activity before trying again.", "Inbox folders."
)
INBOX_SPACE = Message(
    "review.inbox_folders.space",
    "{amount} free in the recovery folder.",
    "Inbox folders.",
    fields={"amount": "text"},
)

INBOX_ADDED = Message(
    "review.inbox_folders.added", "{n} added", "Inbox folders.", fields={"n": "text"}
)
INBOX_LOCATION = Message("review.inbox_folders.location", "Folder or device", "Inbox folders.")

INBOX_UNDO_COUNT = Message(
    "review.inbox_folders.undo_count",
    "Remove {remove} · Restore {restore}",
    "Inbox folders.",
    fields={"remove": "text", "restore": "text"},
)
INBOX_UNDONE = Message("review.inbox_folders.undone", "Undone by you", "Inbox folders.")
INBOX_ABOUT = Message(
    "review.inbox_folders.about",
    "About “{topic}”",
    "Inbox folders.",
    fields={"topic": "text"},
)
INBOX_ACCESS = Message(
    "review.inbox_folders.access",
    "BeatNeat can read and change this folder.",
    "Inbox folders.",
)
INBOX_NO_ACCESS = Message(
    "review.inbox_folders.no_access",
    "BeatNeat can't change this folder now. It may be missing or locked.",
    "Inbox folders.",
)
INBOX_CHECKING = Message(
    "review.inbox_folders.checking",
    "BeatNeat checks the folder…",
    "Inbox folders.",
)
INBOX_ADD_ONE = Message(
    "review.inbox_folders.add_one",
    "Add one…",
    "Inbox folders.",
)
INBOX_AFTER = Message(
    "review.inbox_folders.after",
    "After {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_MINUTES = Message(
    "review.inbox_folders.minutes",
    "{n} minutes",
    "Inbox folders.",
    fields={"n": "text"},
)
INBOX_HOURS = Message(
    "review.inbox_folders.hours",
    "{n} hours",
    "Inbox folders.",
    fields={"n": "text"},
)
INBOX_TRY = Message(
    "review.inbox_folders.try",
    "Try for {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_SONGS = Message(
    "review.inbox_folders.songs",
    "{n} song",
    "Inbox folders.",
    plural="{n} songs",
    fields={"n": "number"},
)
INBOX_AND = Message(
    "review.inbox_folders.and",
    "{first} and {last}",
    "Inbox folders.",
    fields={"first": "text", "last": "text"},
)
INBOX_NO_PROGRAM = Message(
    "review.inbox_folders.no_program",
    "No program",
    "Inbox folders.",
)
INBOX_ASKS_FIRST = Message(
    "review.inbox_folders.asks_first",
    "Asks for permission",
    "Inbox folders.",
)
INBOX_PLAYBACK_NOTE = Message(
    "review.inbox_folders.playback_note",
    "{value} LUFS, the sound stays as it is",
    "Inbox folders.",
    fields={"value": "text"},
)
INBOX_OLD_TAGS_NOTE = Message(
    "review.inbox_folders.old_tags_note",
    "The new file gets what your song has",
    "Inbox folders.",
)
INBOX_NEW_TAGS_NOTE = Message(
    "review.inbox_folders.new_tags_note",
    "The new file keeps its own",
    "Inbox folders.",
)
INBOX_GAPS_NOTE = Message(
    "review.inbox_folders.gaps_note",
    "Your song fills empty fields",
    "Inbox folders.",
)
INBOX_STAY_NOTE = Message(
    "review.inbox_folders.stay_note",
    "Finished songs stay in the Inbox",
    "Inbox folders.",
)
INBOX_OLD_TAGS_LONG = Message(
    "review.inbox_folders.old_tags_long",
    "the new file gets what your song has. The new song only fills empty fields.",
    "Inbox folders.",
)
INBOX_NEW_TAGS_LONG = Message(
    "review.inbox_folders.new_tags_long",
    "the file keeps what BeatNeat found for it.",
    "Inbox folders.",
)
INBOX_GAPS_LONG = Message(
    "review.inbox_folders.gaps_long",
    "your song only fills empty fields.",
    "Inbox folders.",
)
INBOX_OWN_COUNT = Message(
    "review.inbox_folders.own_count",
    "{n} own choice",
    "Inbox folders.",
    plural="{n} own choices",
    fields={"n": "number"},
)
INBOX_MORE_FOLDERS = Message(
    "review.inbox_folders.more_folders",
    "and {n} more folder",
    "Inbox folders.",
    plural="and {n} more folders",
    fields={"n": "number"},
)
INBOX_NO_FOLDERS = Message(
    "review.inbox_folders.no_folders",
    "No Inbox folder yet. Add one, and BeatNeat looks there for new music.",
    "Inbox folders.",
)
INBOX_FOLDER = Message(
    "review.inbox_folders.folder",
    "Folder",
    "Inbox folders.",
)
INBOX_HAPPENS = Message(
    "review.inbox_folders.happens",
    "What happens",
    "Inbox folders.",
)
INBOX_ONLY_PREPARES = Message(
    "review.inbox_folders.only_prepares",
    "prepare only",
    "Inbox folders.",
)
INBOX_SINCE = Message(
    "review.inbox_folders.since",
    "since {day}",
    "Inbox folders.",
    fields={"day": "text"},
)
INBOX_GIVEN_ON = Message(
    "review.inbox_folders.given_on",
    "Given on {day}",
    "Inbox folders.",
    fields={"day": "text"},
)
INBOX_PERM_NAME = Message(
    "review.inbox_folders.perm_name",
    "Permission",
    "Inbox folders.",
)
INBOX_SHOW = Message(
    "review.inbox_folders.show",
    "Show…",
    "Inbox folders.",
)
INBOX_CLOSE = Message(
    "review.inbox_folders.close",
    "Close",
    "Inbox folders.",
)
INBOX_COPIES_SAID = Message(
    "review.inbox_folders.copies_said",
    "copies: {choice}",
    "Inbox folders.",
    fields={"choice": "text"},
)
INBOX_LIST_IN = Message(
    "review.inbox_folders.list_in",
    "{name} in {programs}",
    "Inbox folders.",
    fields={"name": "text", "programs": "text"},
)
INBOX_WIDER_HINT = Message(
    "review.inbox_folders.wider_hint",
    "If you allow more, BeatNeat asks you once.",
    "Inbox folders.",
)
INBOX_SCHEDULE_HINT = Message(
    "review.inbox_folders.schedule_hint",
    "Looking only reads names, sizes and times in the folder.",
    "Inbox folders.",
)
INBOX_TIME_HINT = Message(
    "review.inbox_folders.time_hint",
    "Counts when “Daily” is chosen.",
    "Inbox folders.",
)
INBOX_TIME_DAILY = Message(
    "review.inbox_folders.time_daily",
    "With Daily, BeatNeat checks the Inbox folder at this local time on a 24-hour clock.",
    "Inbox folders.",
)
INBOX_TIME_EXAMPLE = Message(
    "review.inbox_folders.time_example",
    "If a check starts at 10:07 with a 15-minute interval, the next one is due at 10:22.",
    "Inbox folders.",
)
INBOX_TIME_HOURLY = Message(
    "review.inbox_folders.time_hourly",
    "Check 60 minutes after the last check started. The daily time has no effect.",
    "Inbox folders.",
)
INBOX_TIME_INTERVALS = Message(
    "review.inbox_folders.time_intervals",
    "“Every 15 minutes” means 15 minutes from the start of the last check. Only Daily uses "
    "the time you set here.",
    "Inbox folders.",
)
INBOX_TIME_MISSED = Message(
    "review.inbox_folders.time_missed",
    "If the computer is asleep or BeatNeat is closed, the check waits. Once the computer "
    "is awake and BeatNeat is running, one check covers all missed times.",
    "Inbox folders.",
)
INBOX_SETTLE_HINT = Message(
    "review.inbox_folders.settle_hint",
    "When it has not changed for this long and no program has it open.",
    "Inbox folders.",
)
INBOX_ALBUM_HINT = Message(
    "review.inbox_folders.album_hint",
    "When songs are missing. Then BeatNeat goes on with what is there.",
    "Inbox folders.",
)
INBOX_RETRY_HINT = Message(
    "review.inbox_folders.retry_hint",
    "BeatNeat tries again. After that it asks you.",
    "Inbox folders.",
)
INBOX_MODE_HINT = Message(
    "review.inbox_folders.mode_hint",
    "Nothing changes before you give a folder permission.",
    "Inbox folders.",
)
INBOX_REPAIR_HINT = Message(
    "review.inbox_folders.repair_hint",
    "Only repairs that lose nothing.",
    "Inbox folders.",
)
INBOX_NEEDS_ADDON = Message(
    "review.inbox_folders.needs_addon",
    "Needs an add-on.",
    "Inbox folders.",
)
INBOX_LOUDNESS_HINT = Message(
    "review.inbox_folders.loudness_hint",
    "Playback tags let players play all songs equally loud. The sound stays as it is.",
    "Inbox folders.",
)
INBOX_TAGS_HINT = Message(
    "review.inbox_folders.tags_hint",
    "What may change and how large covers are: see the end of this page.",
    "Inbox folders.",
)
INBOX_MOVE_HINT = Message(
    "review.inbox_folders.move_hint",
    "Off: finished songs stay in the Inbox folder.",
    "Inbox folders.",
)
INBOX_EMPTY_HINT = Message(
    "review.inbox_folders.empty_hint",
    "After the last song has moved. Never the Inbox folder itself.",
    "Inbox folders.",
)
INBOX_GO_HINT = Message(
    "review.inbox_folders.go_hint",
    "A new copy can replace the old one even with the same file name. "
    "The copy you give up goes to the recovery folder.",
    "Inbox folders.",
)
INBOX_ROOT_HINT = Message(
    "review.inbox_folders.root_hint",
    "One of your music folders.",
    "Inbox folders.",
)
INBOX_END_HINT = Message(
    "review.inbox_folders.end_hint",
    "They go to the end. A song that is there already is not added again.",
    "Inbox folders.",
)
INBOX_PROGRAMS_HINT = Message(
    "review.inbox_folders.programs_hint",
    "Only programs you have connected.",
    "Inbox folders.",
)
INBOX_KNOWS_HINT = Message(
    "review.inbox_folders.knows_hint",
    "Then BeatNeat says which songs are missing in the playlist.",
    "Inbox folders.",
)
INBOX_RUN_HINT = Message(
    "review.inbox_folders.run_hint",
    "Each run is one entry in Activity with one Undo. Albums stay together.",
    "Inbox folders.",
)
INBOX_MANY_HINT = Message(
    "review.inbox_folders.many_hint",
    "BeatNeat prepares them all and asks once.",
    "Inbox folders.",
)
INBOX_GAMES_HINT = Message(
    "review.inbox_folders.games_hint",
    "For games and films. Only on this computer.",
    "Inbox folders.",
)
INBOX_AUTO_HINT = Message(
    "review.inbox_folders.auto_hint",
    "For folders that only prepare. You confirm each run.",
    "Inbox folders.",
)
INBOX_WHEN_HINT = Message(
    "review.inbox_folders.when_hint",
    "How often BeatNeat looks and how long it waits.",
    "Inbox folders.",
)
INBOX_STEPS_HINT = Message(
    "review.inbox_folders.steps_hint",
    "What happens with a new song.",
    "Inbox folders.",
)
INBOX_DUPES_HINT = Message(
    "review.inbox_folders.dupes_hint",
    "When a new song is one you already have.",
    "Inbox folders.",
)
INBOX_LIST_HINT = Message(
    "review.inbox_folders.list_hint",
    "Where new songs show up.",
    "Inbox folders.",
)
INBOX_LIMITS_HINT = Message(
    "review.inbox_folders.limits_hint",
    "How much BeatNeat does before it stops or asks.",
    "Inbox folders.",
)
INBOX_SAME_HINT = Message(
    "review.inbox_folders.same_hint",
    "Change these under “All folders”.",
    "Inbox folders.",
)
INBOX_SAME_REST = Message(
    "review.inbox_folders.same_rest",
    "Also names, covers, quality, loudness target and backups, which have their own pages.",
    "Inbox folders.",
)
INBOX_FOLLOW_HINT = Message(
    "review.inbox_folders.follow_hint",
    "Change them on their own page.",
    "Inbox folders.",
)
INBOX_SETTING_NAME = Message(
    "review.inbox_folders.setting_name",
    "Setting",
    "Inbox folders.",
)
INBOX_NOW = Message(
    "review.inbox_folders.now",
    "Now",
    "Inbox folders.",
)
INBOX_CONNECTED = Message(
    "review.inbox_folders.connected",
    "Connected: {names}",
    "Inbox folders.",
    fields={"names": "text"},
)
INBOX_COVERS_NOW = Message(
    "review.inbox_folders.covers_now",
    "On, up to {size} pixels",
    "Inbox folders.",
    fields={"size": "text"},
)
INBOX_BACKUPS_NOW = Message(
    "review.inbox_folders.backups_now",
    "{days} days, up to {size}",
    "Inbox folders.",
    fields={"days": "text", "size": "text"},
)
INBOX_AT_TAGS = Message(
    "review.inbox_folders.at_tags",
    "Tags and names",
    "Inbox folders.",
)
INBOX_AT_AUTO = Message(
    "review.inbox_folders.at_auto",
    "Automation, Full Auto",
    "Inbox folders.",
)
INBOX_AT_RUNS = Message(
    "review.inbox_folders.at_runs",
    "Automation, Batches and runs",
    "Inbox folders.",
)
INBOX_AT_COVERS = Message(
    "review.inbox_folders.at_covers",
    "Covers and art",
    "Inbox folders.",
)
INBOX_AT_COPIES = Message(
    "review.inbox_folders.at_copies",
    "Duplicates",
    "Inbox folders.",
)
INBOX_AT_AUDIO = Message(
    "review.inbox_folders.at_audio",
    "Audio and formats",
    "Inbox folders.",
)
INBOX_AT_BACKUPS = Message(
    "review.inbox_folders.at_backups",
    "Backups and recovery",
    "Inbox folders.",
)
INBOX_AT_SERVERS = Message(
    "review.inbox_folders.at_servers",
    "Plex and media servers",
    "Inbox folders.",
)
INBOX_NOW_PROPOSE = Message(
    "review.inbox_folders.now_propose",
    "All, as proposed",
    "Inbox folders.",
)
INBOX_NOW_EMPTY = Message(
    "review.inbox_folders.now_empty",
    "Only empty fields",
    "Inbox folders.",
)
INBOX_NOW_STRONG = Message(
    "review.inbox_folders.now_strong",
    "Only with strong evidence",
    "Inbox folders.",
)
INBOX_NOW_NEVER = Message(
    "review.inbox_folders.now_never",
    "None",
    "Inbox folders.",
)
INBOX_NOW_FIELDS = Message(
    "review.inbox_folders.now_fields",
    "Different for some fields",
    "Inbox folders.",
)
INBOX_NOW_CONFIDENT = Message(
    "review.inbox_folders.now_confident",
    "Writes only the fields it is sure of",
    "Inbox folders.",
)
INBOX_NOW_HOLD = Message(
    "review.inbox_folders.now_hold",
    "An unsure song waits for you",
    "Inbox folders.",
)
INBOX_NOW_SKIP = Message(
    "review.inbox_folders.now_skip",
    "Leaves an unsure song out",
    "Inbox folders.",
)
INBOX_NOW_WAITS = Message(
    "review.inbox_folders.now_waits",
    "The album waits for you",
    "Inbox folders.",
)
INBOX_NOW_MOVES = Message(
    "review.inbox_folders.now_moves",
    "The album moves anyway",
    "Inbox folders.",
)
INBOX_NOW_BITRATE = Message(
    "review.inbox_folders.now_bitrate",
    "Lossless first, then bit rate",
    "Inbox folders.",
)
INBOX_NOW_HEALTH = Message(
    "review.inbox_folders.now_health",
    "Lossless first, then a sound file",
    "Inbox folders.",
)
INBOX_NOW_CARRY = Message(
    "review.inbox_folders.now_carry",
    "Move along, or BeatNeat asks",
    "Inbox folders.",
)
INBOX_NOW_TRY = Message(
    "review.inbox_folders.now_try",
    "Move along where possible",
    "Inbox folders.",
)
INBOX_NOW_STAY = Message(
    "review.inbox_folders.now_stay",
    "Do not move along",
    "Inbox folders.",
)
INBOX_NOW_NO = Message(
    "review.inbox_folders.now_no",
    "No",
    "Inbox folders.",
)
INBOX_NOW_COPIES = Message(
    "review.inbox_folders.now_copies",
    "Only copies in another folder",
    "Inbox folders.",
)
INBOX_NOW_LIBRARY = Message(
    "review.inbox_folders.now_library",
    "Also in the Library",
    "Inbox folders.",
)
INBOX_OLD_ONES = Message(
    "review.inbox_folders.old_ones",
    "The old ones",
    "Inbox folders.",
)
INBOX_NEW_ONES = Message(
    "review.inbox_folders.new_ones",
    "The new ones",
    "Inbox folders.",
)
INBOX_NEW_GAPS = Message(
    "review.inbox_folders.new_gaps",
    "The new ones, gaps filled from the old",
    "Inbox folders.",
)
INBOX_WAY_HINT = Message(
    "review.inbox_folders.way_hint",
    "A link opens the setting that a step follows.",
    "Inbox folders.",
)
INBOX_SEES = Message(
    "review.inbox_folders.sees",
    "You see everything it may do, and what it never does.",
    "Inbox folders.",
)
INBOX_MOVES_TO = Message(
    "review.inbox_folders.moves_to",
    "Moves the song to",
    "Inbox folders.",
)
INBOX_AS_WAITING = Message(
    "review.inbox_folders.as_waiting",
    "Waiting:",
    "Inbox folders.",
)
INBOX_AS_SURE = Message(
    "review.inbox_folders.as_sure",
    "How sure:",
    "Inbox folders.",
)
INBOX_AS_QUALITY = Message(
    "review.inbox_folders.as_quality",
    "Quality:",
    "Inbox folders.",
)
INBOX_AS_CHECKS = Message(
    "review.inbox_folders.as_checks",
    "Checks:",
    "Inbox folders.",
)
INBOX_AS_MOOD = Message(
    "review.inbox_folders.as_mood",
    "Mood:",
    "Inbox folders.",
)
INBOX_AS_TARGET = Message(
    "review.inbox_folders.as_target",
    "Target:",
    "Inbox folders.",
)
INBOX_AS_COVERS = Message(
    "review.inbox_folders.as_covers",
    "Covers on:",
    "Inbox folders.",
)
INBOX_AS_NO_COVERS = Message(
    "review.inbox_folders.as_no_covers",
    "Covers off:",
    "Inbox folders.",
)
INBOX_AS_NAMES = Message(
    "review.inbox_folders.as_names",
    "Names:",
    "Inbox folders.",
)
INBOX_AS_ACCOUNTS = Message(
    "review.inbox_folders.as_accounts",
    "Accounts:",
    "Inbox folders.",
)
INBOX_AT_FULL_AUTO = Message(
    "review.inbox_folders.at_full_auto",
    "Full Auto",
    "Inbox folders.",
)
INBOX_AT_DAMAGED = Message(
    "review.inbox_folders.at_damaged",
    "Damaged files",
    "Inbox folders.",
)
INBOX_AT_ADDON = Message(
    "review.inbox_folders.at_addon",
    "get the add-on",
    "Inbox folders.",
)
INBOX_AT_READY = Message(
    "review.inbox_folders.at_ready",
    "installed",
    "Inbox folders.",
)
INBOX_AT_NAMING = Message(
    "review.inbox_folders.at_naming",
    "Naming",
    "Inbox folders.",
)
INBOX_AT_PROGRAMS = Message(
    "review.inbox_folders.at_programs",
    "Servers",
    "Inbox folders.",
)
INBOX_ALBUM_SURE = Message(
    "review.inbox_folders.album_sure",
    "the sure songs go ahead, the unsure one waits for you.",
    "Inbox folders.",
)
INBOX_ALBUM_WHOLE = Message(
    "review.inbox_folders.album_whole",
    "the whole album waits for you.",
    "Inbox folders.",
)
INBOX_ROOM_SONGS = Message(
    "review.inbox_folders.room_songs",
    "That is about {count} songs.",
    "Inbox folders.",
    fields={"count": "text"},
)
INBOX_MOOD_READY = Message(
    "review.inbox_folders.mood_ready",
    "The add-on for mood is installed.",
    "Inbox folders.",
)
INBOX_CHOSEN = Message(
    "review.inbox_folders.chosen",
    "the folder you choose",
    "Inbox folders.",
)
INBOX_LOOK_MINUTES = Message(
    "review.inbox_folders.look_minutes",
    "Every {n} minutes BeatNeat looks in {folder}.",
    "Inbox folders.",
    fields={"n": "text", "folder": "text"},
)
INBOX_LOOK_HOURS = Message(
    "review.inbox_folders.look_hours",
    "Every {n} hours BeatNeat looks in {folder}.",
    "Inbox folders.",
    fields={"n": "text", "folder": "text"},
)
INBOX_LOOK_HOUR = Message(
    "review.inbox_folders.look_hour",
    "Every hour BeatNeat looks in {folder}.",
    "Inbox folders.",
    fields={"folder": "text"},
)
INBOX_LOOK_DAILY = Message(
    "review.inbox_folders.look_daily",
    "Every day at {time} BeatNeat looks in {folder}.",
    "Inbox folders.",
    fields={"time": "text", "folder": "text"},
)
INBOX_LOOK_START = Message(
    "review.inbox_folders.look_start",
    "Each time it starts, BeatNeat looks in {folder}.",
    "Inbox folders.",
    fields={"folder": "text"},
)
INBOX_LOOK_HAND = Message(
    "review.inbox_folders.look_hand",
    "BeatNeat looks in {folder} when you press “Check now”.",
    "Inbox folders.",
    fields={"folder": "text"},
)
INBOX_DOES = Message(
    "review.inbox_folders.does",
    "It {first}, and {last}.",
    "Inbox folders.",
    fields={"first": "text", "last": "text"},
)
INBOX_DOES_FIND = Message(
    "review.inbox_folders.does_find",
    "finds out what the new songs are",
    "Inbox folders.",
)
INBOX_DOES_REPAIR = Message(
    "review.inbox_folders.does_repair",
    "repairs files when nothing gets lost",
    "Inbox folders.",
)
INBOX_DOES_ALL = Message(
    "review.inbox_folders.does_all",
    "adds tags, a cover, tempo, key and mood",
    "Inbox folders.",
)
INBOX_DOES_TAGS_TEMPO = Message(
    "review.inbox_folders.does_tags_tempo",
    "adds tags, a cover, tempo and key",
    "Inbox folders.",
)
INBOX_DOES_TAGS_MOOD = Message(
    "review.inbox_folders.does_tags_mood",
    "adds tags, a cover and the mood",
    "Inbox folders.",
)
INBOX_DOES_TAGS = Message(
    "review.inbox_folders.does_tags",
    "adds tags and a cover",
    "Inbox folders.",
)
INBOX_DOES_TEMPO_MOOD = Message(
    "review.inbox_folders.does_tempo_mood",
    "adds tempo, key and mood",
    "Inbox folders.",
)
INBOX_DOES_TEMPO = Message(
    "review.inbox_folders.does_tempo",
    "adds tempo and key",
    "Inbox folders.",
)
INBOX_DOES_MOOD = Message(
    "review.inbox_folders.does_mood",
    "adds the mood",
    "Inbox folders.",
)
INBOX_DOES_LOUDNESS = Message(
    "review.inbox_folders.does_loudness",
    "adds the loudness for players",
    "Inbox folders.",
)
INBOX_DOES_MOVE = Message(
    "review.inbox_folders.does_move",
    "moves them to {folder}",
    "Inbox folders.",
    fields={"folder": "text"},
)
INBOX_DOES_STAY = Message(
    "review.inbox_folders.does_stay",
    "leaves them in the Inbox",
    "Inbox folders.",
)
INBOX_THEN_LIST = Message(
    "review.inbox_folders.then_list",
    "Then it adds them to {name} in {programs}.",
    "Inbox folders.",
    fields={"name": "text", "programs": "text"},
)
INBOX_THEN_PREPARE = Message(
    "review.inbox_folders.then_prepare",
    "It only prepares all this. No song changes before you approve it.",
    "Inbox folders.",
)
INBOX_THEN_ASK = Message(
    "review.inbox_folders.then_ask",
    "It asks you when it is not sure, and when you already have a song.",
    "Inbox folders.",
)
INBOX_THEN_UNSURE = Message(
    "review.inbox_folders.then_unsure",
    "It asks you when it is not sure.",
    "Inbox folders.",
)
INBOX_THEN_BETTER = Message(
    "review.inbox_folders.then_better",
    "When you already have a song, it keeps the better one.",
    "Inbox folders.",
)
INBOX_THEN_NEW = Message(
    "review.inbox_folders.then_new",
    "When you already have a song, it keeps the new one.",
    "Inbox folders.",
)
INBOX_THEN_BOTH = Message(
    "review.inbox_folders.then_both",
    "When you already have a song, it keeps both.",
    "Inbox folders.",
)
INBOX_ADD_NOW = Message(
    "review.inbox_folders.add_now",
    "Add {n} song",
    "Inbox folders.",
    plural="Add {n} songs",
    fields={"n": "number"},
)
INBOX_ADD_TITLE = Message(
    "review.inbox_folders.add_title",
    "Add {n} song to a playlist",
    "Inbox folders.",
    plural="Add {n} songs to a playlist",
    fields={"n": "number"},
)
INBOX_ALLOWS_BETTER = Message(
    "review.inbox_folders.allows_better",
    "BeatNeat may move a song from your library to the recovery folder when the new one "
    "sounds better. Rating, plays and playlist places move along.",
    "Inbox folders.",
)
INBOX_ALLOWS_NEW = Message(
    "review.inbox_folders.allows_new",
    "BeatNeat may move a song from your library to the recovery folder when a new copy "
    "arrives. Rating, plays and playlist places move along.",
    "Inbox folders.",
)
INBOX_ALLOWS_BOTH = Message(
    "review.inbox_folders.allows_both",
    "BeatNeat may file a new copy beside a song you already have.",
    "Inbox folders.",
)
INBOX_ALLOWS_PARTIAL = Message(
    "review.inbox_folders.allows_partial",
    "BeatNeat may also file songs of which it only knows some fields for sure. The rest "
    "stays empty and shows up in Review.",
    "Inbox folders.",
)
INBOX_ALLOWS_THIS = Message(
    "review.inbox_folders.allows_this",
    "BeatNeat may do this without asking you each time.",
    "Inbox folders.",
)
INBOX_ALWAYS_BETTER = Message(
    "review.inbox_folders.always_better",
    "Always keep the better one…",
    "Inbox folders.",
)
INBOX_ARE_THERE = Message(
    "review.inbox_folders.are_there",
    "{n} is already in it and is left out.",
    "Inbox folders.",
    plural="{n} are already in it and are left out.",
    fields={"n": "number"},
)
INBOX_ARRIVED_AT = Message(
    "review.inbox_folders.arrived_at",
    "arrived {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_ARRIVING = Message(
    "review.inbox_folders.arriving",
    "Still arriving: {name}, {songs} so far. It starts when nothing has changed for "
    "{minutes} minutes.",
    "Inbox folders.",
    fields={"name": "text", "songs": "text", "minutes": "text"},
)
INBOX_ARRIVING_MANY = Message(
    "review.inbox_folders.arriving_many",
    "Still arriving: {count} songs so far. BeatNeat starts with an album when nothing in "
    "it has changed for {minutes} minutes.",
    "Inbox folders.",
    fields={"count": "text", "minutes": "text"},
)
INBOX_ASKS_SURE = Message(
    "review.inbox_folders.asks_sure",
    "when it is not sure (the sure songs of that album go ahead)",
    "Inbox folders.",
)
INBOX_ASKS_ALBUM = Message(
    "review.inbox_folders.asks_album",
    "when it is not sure (the whole album waits)",
    "Inbox folders.",
)
INBOX_ASKS_HAVE = Message(
    "review.inbox_folders.asks_have",
    "when you already have a song",
    "Inbox folders.",
)
INBOX_ASKS_LOSE = Message(
    "review.inbox_folders.asks_lose",
    "when a lossless song would go for a lossy one, when the new song is shorter or "
    "damaged, and before a whole album is replaced",
    "Inbox folders.",
)
INBOX_ASKS_BIN = Message(
    "review.inbox_folders.asks_bin",
    "before a file goes to the Windows recycle bin",
    "Inbox folders.",
)
INBOX_ASKS_ERRORS = Message(
    "review.inbox_folders.asks_errors",
    "after {errors} file errors in a row",
    "Inbox folders.",
    fields={"errors": "number"},
)
INBOX_ASKS_MANY = Message(
    "review.inbox_folders.asks_many",
    "when more than {songs} songs arrive in one day",
    "Inbox folders.",
    fields={"songs": "number"},
)
INBOX_AT_END = Message(
    "review.inbox_folders.at_end",
    "At the end",
    "Inbox folders.",
)
INBOX_AWAY = Message(
    "review.inbox_folders.away",
    "Not reachable",
    "Inbox folders.",
)
INBOX_BACKUP_FIRST = Message(
    "review.inbox_folders.backup_first",
    "Every song gets a backup first.",
    "Inbox folders.",
)
INBOX_ONE_ENTRY = Message(
    "review.inbox_folders.one_entry",
    "Each run is one entry in Activity with one Undo.",
    "Inbox folders.",
)
INBOX_BESIDE = Message(
    "review.inbox_folders.beside",
    "The new file is filed beside the {format}.",
    "Inbox folders.",
    fields={"format": "text"},
)
INBOX_BESIDE_ANY = Message(
    "review.inbox_folders.beside_any",
    "The new file is filed beside the old one.",
    "Inbox folders.",
)
INBOX_BETTER_SOUND = Message(
    "review.inbox_folders.better_sound",
    "Better sound",
    "Inbox folders.",
)
INBOX_BOTH_SAVED = Message(
    "review.inbox_folders.both_saved",
    "Both get a backup first. One Undo in Activity.",
    "Inbox folders.",
)
INBOX_ONE_SAVED = Message(
    "review.inbox_folders.one_saved",
    "It gets a backup first. One Undo in Activity.",
    "Inbox folders.",
)
INBOX_CANT_REACH = Message(
    "review.inbox_folders.cant_reach",
    "BeatNeat can't reach this folder.",
    "Inbox folders.",
)
INBOX_DRIVE_OFF = Message(
    "review.inbox_folders.drive_off",
    "The drive may be off or unplugged. Nothing was changed.",
    "Inbox folders.",
)
INBOX_TRIES_AT = Message(
    "review.inbox_folders.tries_at",
    "It tries again at {time}.",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_CHANGED = Message(
    "review.inbox_folders.changed",
    "Changed",
    "Inbox folders.",
)
INBOX_CHANGES_FILES = Message(
    "review.inbox_folders.changes_files",
    "Changes {n} file.",
    "Inbox folders.",
    plural="Changes {n} files.",
    fields={"n": "number"},
)
INBOX_CHOICES = Message(
    "review.inbox_folders.choices",
    "Choices",
    "Inbox folders.",
)
INBOX_CHOOSE_FOLDER = Message(
    "review.inbox_folders.choose_folder",
    "Choose a folder…",
    "Inbox folders.",
)
INBOX_CHOOSE_LIST = Message(
    "review.inbox_folders.choose_list",
    "Choose a playlist, or type a new name.",
    "Inbox folders.",
)
INBOX_CHOOSE_PLACE = Message(
    "review.inbox_folders.choose_place",
    "Choose where the playlist is.",
    "Inbox folders.",
)
INBOX_CHOOSE_OTHER = Message(
    "review.inbox_folders.choose_other",
    "Choose another folder…",
    "Inbox folders.",
)
INBOX_COMPANIONS = Message(
    "review.inbox_folders.companions",
    "The cover picture, the booklet and the lyrics wait here too. They move with the last song.",
    "Inbox folders.",
)
INBOX_CONDITIONAL_PICK = Message(
    "review.inbox_folders.conditional_pick",
    "Then BeatNeat cleans it and shows you what it will change. You approve that.",
    "Inbox folders.",
)
INBOX_THEN_BY_ITSELF = Message(
    "review.inbox_folders.then_by_itself",
    "Then BeatNeat cleans and files it by itself. You gave permission for this folder.",
    "Inbox folders.",
)
INBOX_COUNT_FILED = Message(
    "review.inbox_folders.count_filed",
    "{count} filed",
    "Inbox folders.",
    fields={"count": "text"},
)
INBOX_COUNT_WAY = Message(
    "review.inbox_folders.count_way",
    "{count} on the way",
    "Inbox folders.",
    fields={"count": "text"},
)
INBOX_COUNT_WAITS = Message(
    "review.inbox_folders.count_waits",
    "{n} waits for you",
    "Inbox folders.",
    plural="{n} wait for you",
    fields={"n": "number"},
)
INBOX_WAITS_BADGE = Message(
    "review.inbox_folders.waits_badge",
    "{n} waits for you",
    "Inbox folders.",
    plural="{n} wait for you",
    fields={"n": "number"},
)
INBOX_WAITING_FOR_YOU = Message(
    "review.inbox_folders.waiting_for_you",
    "{n} waits for you.",
    "Inbox folders.",
    plural="{n} wait for you.",
    fields={"n": "number"},
)
INBOX_DID_NOT_WAIT = Message(
    "review.inbox_folders.did_not_wait",
    "The sure songs did not wait. The others go beside them after your answer.",
    "Inbox folders.",
)
INBOX_GOES_BESIDE = Message(
    "review.inbox_folders.goes_beside",
    "The sure songs did not wait. The last one goes beside them as song {n}.",
    "Inbox folders.",
    fields={"n": "text"},
)
INBOX_FACT_FILE = Message(
    "review.inbox_folders.fact_file",
    "File · {facts}",
    "Inbox folders.",
    fields={"facts": "text"},
)
INBOX_FACT_HISTORY = Message(
    "review.inbox_folders.fact_history",
    "Library · {facts}",
    "Inbox folders.",
    fields={"facts": "text"},
)
INBOX_FACT_LOADING = Message(
    "review.inbox_folders.fact_loading",
    "Reading…",
    "Inbox folders.",
)
INBOX_FACT_NOT_CHECKED = Message(
    "review.inbox_folders.fact_not_checked",
    "Not checked",
    "Inbox folders.",
)
INBOX_FACT_NOT_SET = Message(
    "review.inbox_folders.fact_not_set",
    "Not set",
    "Inbox folders.",
)
INBOX_FACT_RATE = Message(
    "review.inbox_folders.fact_rate",
    "{rate} kbit/s",
    "Inbox folders.",
    fields={"rate": "text"},
)
INBOX_FACT_UNREADABLE = Message(
    "review.inbox_folders.fact_unreadable",
    "Could not read this file.",
    "Inbox folders.",
)
INBOX_FACT_FORMAT = Message(
    "review.inbox_folders.fact_format",
    "Format",
    "Inbox folders.",
)
INBOX_FACT_SIZE = Message(
    "review.inbox_folders.fact_size",
    "Size",
    "Inbox folders.",
)
INBOX_FACT_TAGS = Message(
    "review.inbox_folders.fact_tags",
    "Tags",
    "Inbox folders.",
)
INBOX_FACT_COVER = Message(
    "review.inbox_folders.fact_cover",
    "Cover",
    "Inbox folders.",
)
INBOX_FACT_RATING = Message(
    "review.inbox_folders.fact_rating",
    "Rating, plays",
    "Inbox folders.",
)
INBOX_FACT_LISTS = Message(
    "review.inbox_folders.fact_lists",
    "Playlists",
    "Inbox folders.",
)
INBOX_FILED_AT = Message(
    "review.inbox_folders.filed_at",
    "Filed {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_FILED_OF = Message(
    "review.inbox_folders.filed_of",
    "{n} of {total} songs filed",
    "Inbox folders.",
    fields={"n": "text", "total": "text"},
)
INBOX_SONGS_OF = Message(
    "review.inbox_folders.songs_of",
    "{n} of {total} songs",
    "Inbox folders.",
    fields={"n": "text", "total": "text"},
)
INBOX_PART_OF = Message(
    "review.inbox_folders.part_of",
    "{n} of {total}",
    "Inbox folders.",
    fields={"n": "text", "total": "text"},
)
INBOX_SURE_COUNT = Message(
    "review.inbox_folders.sure_count",
    "{sure} sure, {wait} wait",
    "Inbox folders.",
    fields={"sure": "text", "wait": "text"},
)
INBOX_NEW_COUNT = Message(
    "review.inbox_folders.new_count",
    "{new} new, {wait} wait",
    "Inbox folders.",
    fields={"new": "text", "wait": "text"},
)
INBOX_FILES_STAY = Message(
    "review.inbox_folders.files_stay",
    "Your music files do not change.",
    "Inbox folders.",
)
INBOX_FILE_SHORT = Message(
    "review.inbox_folders.file_short",
    "File",
    "Inbox folders.",
)
INBOX_FILE_THEM = Message(
    "review.inbox_folders.file_them",
    "File them…",
    "Inbox folders.",
)
INBOX_LOOK_THROUGH = Message(
    "review.inbox_folders.look_through",
    "Look through them first",
    "Inbox folders.",
)
INBOX_FILE_WITH = Message(
    "review.inbox_folders.file_with",
    "File it with",
    "Inbox folders.",
)
INBOX_FIND_LIST = Message(
    "review.inbox_folders.find_list",
    "Find a playlist, or type a new name",
    "Inbox folders.",
)
INBOX_FINISHED = Message(
    "review.inbox_folders.finished",
    "Done",
    "Inbox folders.",
)
INBOX_FIRST_TIME = Message(
    "review.inbox_folders.first_time",
    "Choose a folder for new music. BeatNeat cleans what lands there and files it in your library.",
    "Inbox folders.",
)
INBOX_NONE_YET = Message(
    "review.inbox_folders.none_yet",
    "No Inbox folder yet",
    "Inbox folders.",
)
INBOX_FROM_TO = Message(
    "review.inbox_folders.from_to",
    "Before: {old}. Now: {new}.",
    "Inbox folders.",
    fields={"old": "text", "new": "text"},
)
INBOX_FULL_SCREEN = Message(
    "review.inbox_folders.full_screen",
    "While an app uses the full screen, BeatNeat pauses by itself and goes on afterwards.",
    "Inbox folders.",
)
INBOX_GOES_ON = Message(
    "review.inbox_folders.goes_on",
    "After your answer a song goes on by itself.",
    "Inbox folders.",
)
INBOX_GO_ON_FROM = Message(
    "review.inbox_folders.go_on_from",
    "They go on from where they stopped.",
    "Inbox folders.",
)
INBOX_HOW_OFTEN = Message(
    "review.inbox_folders.how_often",
    "How often",
    "Inbox folders.",
)
INBOX_IF_HAVE = Message(
    "review.inbox_folders.if_have",
    "If I have the song",
    "Inbox folders.",
)
INBOX_IF_STAYS = Message(
    "review.inbox_folders.if_stays",
    "If the new copy stays",
    "Inbox folders.",
)
INBOX_IN_LIBRARY = Message(
    "review.inbox_folders.in_library",
    "{n} song is in your library.",
    "Inbox folders.",
    plural="{n} songs are in your library.",
    fields={"n": "number"},
)
INBOX_IS_PAUSED = Message(
    "review.inbox_folders.is_paused",
    "BeatNeat pauses in this folder.",
    "Inbox folders.",
)
INBOX_LEFT_ARCHIVES = Message(
    "review.inbox_folders.left_archives",
    "Left in the folder: {n} archive. BeatNeat does not open archives.",
    "Inbox folders.",
    plural="Left in the folder: {n} archives. BeatNeat does not open archives.",
    fields={"n": "number"},
)
INBOX_LEFT_FILES = Message(
    "review.inbox_folders.left_files",
    "Left in the folder: {n} file. BeatNeat can't read it as music.",
    "Inbox folders.",
    plural="Left in the folder: {n} files. BeatNeat can't read them as music.",
    fields={"n": "number"},
)
INBOX_LEFT_MINUTES = Message(
    "review.inbox_folders.left_minutes",
    "About {n} minute left",
    "Inbox folders.",
    plural="About {n} minutes left",
    fields={"n": "number"},
)
INBOX_LEFT_SOON = Message(
    "review.inbox_folders.left_soon",
    "Less than a minute left",
    "Inbox folders.",
)
INBOX_SAME_LENGTH = Message(
    "review.inbox_folders.same_length",
    "Same length",
    "Inbox folders.",
)
INBOX_SHORTER = Message(
    "review.inbox_folders.shorter",
    "{n} second shorter",
    "Inbox folders.",
    plural="{n} seconds shorter",
    fields={"n": "number"},
)
INBOX_LONGER = Message(
    "review.inbox_folders.longer",
    "{n} second longer",
    "Inbox folders.",
    plural="{n} seconds longer",
    fields={"n": "number"},
)
INBOX_LOOK_FIRST = Message(
    "review.inbox_folders.look_first",
    "Look at the songs first, then go on.",
    "Inbox folders.",
)
INBOX_MAKE_ROOM = Message(
    "review.inbox_folders.make_room",
    "Make room, then go on.",
    "Inbox folders.",
)
INBOX_STOPPED_SAID = Message(
    "review.inbox_folders.stopped_said",
    "BeatNeat stopped in this folder. Your songs are unharmed.",
    "Inbox folders.",
)
INBOX_LOSSLESS = Message(
    "review.inbox_folders.lossless",
    "lossless",
    "Inbox folders.",
)
INBOX_MANY = Message(
    "review.inbox_folders.many",
    "{n} song arrived today.",
    "Inbox folders.",
    plural="{n} songs arrived today.",
    fields={"n": "number"},
)
INBOX_MANY_SAID = Message(
    "review.inbox_folders.many_said",
    "BeatNeat has found out what they are and changed nothing yet. Shall it go on by itself?",
    "Inbox folders.",
)
INBOX_MAY_TAGS_COVER = Message(
    "review.inbox_folders.may_tags_cover",
    "write tags and a cover",
    "Inbox folders.",
)
INBOX_MAY_TAGS = Message(
    "review.inbox_folders.may_tags",
    "write tags (covers are off)",
    "Inbox folders.",
)
INBOX_MAY_TEMPO = Message(
    "review.inbox_folders.may_tempo",
    "add tempo and key",
    "Inbox folders.",
)
INBOX_MAY_MOOD = Message(
    "review.inbox_folders.may_mood",
    "add the mood",
    "Inbox folders.",
)
INBOX_MAY_LOUDNESS = Message(
    "review.inbox_folders.may_loudness",
    "write playback loudness tags, so that all songs play equally loud",
    "Inbox folders.",
)
INBOX_MAY_REPAIR = Message(
    "review.inbox_folders.may_repair",
    "repair files when nothing gets lost",
    "Inbox folders.",
)
INBOX_MAY_MOVE = Message(
    "review.inbox_folders.may_move",
    "move songs to {destination} and keep their names",
    "Inbox folders.",
    fields={"destination": "text"},
)
INBOX_MAY_RENAME = Message(
    "review.inbox_folders.may_rename",
    "rename songs and move them to {destination}",
    "Inbox folders.",
    fields={"destination": "text"},
)
INBOX_MAY_EMPTY = Message(
    "review.inbox_folders.may_empty",
    "remove an album folder of the Inbox after its last song",
    "Inbox folders.",
)
INBOX_MAY_BOTH = Message(
    "review.inbox_folders.may_both",
    "file a new copy beside the song you have",
    "Inbox folders.",
)
INBOX_MAY_BETTER = Message(
    "review.inbox_folders.may_better",
    "keep the better one when you already have a song, and put the other one in the "
    "recovery folder",
    "Inbox folders.",
)
INBOX_MAY_NEW = Message(
    "review.inbox_folders.may_new",
    "put a new copy in the place of the song you have, and put the old file in the recovery folder",
    "Inbox folders.",
)
INBOX_MAY_OLD_TAGS = Message(
    "review.inbox_folders.may_old_tags",
    "give the new file the tags and the cover of your old song",
    "Inbox folders.",
)
INBOX_MAY_NEW_TAGS = Message(
    "review.inbox_folders.may_new_tags",
    "keep the tags and the cover of the new file",
    "Inbox folders.",
)
INBOX_MAY_GAPS = Message(
    "review.inbox_folders.may_gaps",
    "keep the tags and the cover of the new file, and fill gaps from your old song",
    "Inbox folders.",
)
INBOX_MAY_LIST = Message(
    "review.inbox_folders.may_list",
    "add them to {playlist} in {programs}",
    "Inbox folders.",
    fields={"playlist": "text", "programs": "text"},
)
INBOX_MORE_LISTS = Message(
    "review.inbox_folders.more_lists",
    "{count} more. Type a part of the name.",
    "Inbox folders.",
    fields={"count": "text"},
)
INBOX_NAME_IT = Message(
    "review.inbox_folders.name_it",
    "Name it…",
    "Inbox folders.",
)
INBOX_NEVER_DELETE = Message(
    "review.inbox_folders.never_delete",
    "deletes a song for good",
    "Inbox folders.",
)
INBOX_NEVER_LOSSLESS = Message(
    "review.inbox_folders.never_lossless",
    "swaps a lossless copy for a smaller one",
    "Inbox folders.",
)
INBOX_NEVER_SOUND = Message(
    "review.inbox_folders.never_sound",
    "changes or cuts the sound",
    "Inbox folders.",
)
INBOX_NEVER_OTHER = Message(
    "review.inbox_folders.never_other",
    "touches any other song you already have",
    "Inbox folders.",
)
INBOX_NEVER_YOURS = Message(
    "review.inbox_folders.never_yours",
    "touches the songs you already have",
    "Inbox folders.",
)
INBOX_NEW_HERE = Message(
    "review.inbox_folders.new_here",
    "New:",
    "Inbox folders.",
)
INBOX_NEW_SONGS = Message(
    "review.inbox_folders.new_songs",
    "{n} new song",
    "Inbox folders.",
    plural="{n} new songs",
    fields={"n": "number"},
)
INBOX_NEW_THERE = Message(
    "review.inbox_folders.new_there",
    "{n} song is new there",
    "Inbox folders.",
    plural="{n} songs are new there",
    fields={"n": "number"},
)
INBOX_TO_END = Message(
    "review.inbox_folders.to_end",
    "and go to the end.",
    "Inbox folders.",
)
INBOX_NONE_NEW = Message(
    "review.inbox_folders.none_new",
    "Nothing to add.",
    "Inbox folders.",
)
INBOX_NOT_FOUND = Message(
    "review.inbox_folders.not_found",
    "{n} is not known to this program and is left out.",
    "Inbox folders.",
    plural="{n} are not known to this program and are left out.",
    fields={"n": "number"},
)
INBOX_NEXT_AT = Message(
    "review.inbox_folders.next_at",
    "next check {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_NEXT_RUN = Message(
    "review.inbox_folders.next_run",
    "A change counts from the next run. The run below ends as it began.",
    "Inbox folders.",
)
INBOX_NOTHING = Message(
    "review.inbox_folders.nothing",
    "None",
    "Inbox folders.",
)
INBOX_NOT_USED = Message(
    "review.inbox_folders.not_used",
    "Off",
    "Inbox folders.",
)
INBOX_NOW_IN = Message(
    "review.inbox_folders.now_in",
    "Now in",
    "Inbox folders.",
)
INBOX_NO_WAITS = Message(
    "review.inbox_folders.no_waits",
    "Nothing waits for your answer.",
    "Inbox folders.",
)
INBOX_NO_WAY = Message(
    "review.inbox_folders.no_way",
    "Nothing is on the way.",
    "Inbox folders.",
)
INBOX_NO_FILED = Message(
    "review.inbox_folders.no_filed",
    "Nothing was filed today.",
    "Inbox folders.",
)
INBOX_NUMBER = Message(
    "review.inbox_folders.number",
    "No.",
    "Inbox folders.",
)
INBOX_ONLY_CONNECTED = Message(
    "review.inbox_folders.only_connected",
    "Only programs you have connected can be chosen.",
    "Inbox folders.",
)
INBOX_ONLY_TO = Message(
    "review.inbox_folders.only_to",
    "For this folder only: {folder} to {place}",
    "Inbox folders.",
    fields={"folder": "text", "place": "text"},
)
INBOX_OPEN_FOLDER = Message(
    "review.inbox_folders.open_folder",
    "Open the folder",
    "Inbox folders.",
)
INBOX_PUT_MUSIC = Message(
    "review.inbox_folders.put_music",
    "Nothing waits here. Put new music in the folder.",
    "Inbox folders.",
)
INBOX_PAUSED = Message(
    "review.inbox_folders.paused",
    "Paused",
    "Inbox folders.",
)
INBOX_PAUSED_BY_YOU = Message(
    "review.inbox_folders.paused_by_you",
    "By you, since {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_PAUSED_BY_APP = Message(
    "review.inbox_folders.paused_by_app",
    "By BeatNeat, since {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_PAUSED_YOU = Message(
    "review.inbox_folders.paused_you",
    "By you",
    "Inbox folders.",
)
INBOX_PAUSED_APP = Message(
    "review.inbox_folders.paused_app",
    "By BeatNeat",
    "Inbox folders.",
)
INBOX_STOPPED = Message(
    "review.inbox_folders.stopped",
    "Stopped",
    "Inbox folders.",
)
INBOX_STOPPED_AT = Message(
    "review.inbox_folders.stopped_at",
    "At {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_SINCE_TIME = Message(
    "review.inbox_folders.since_time",
    "Since {time}",
    "Inbox folders.",
    fields={"time": "text"},
)
INBOX_SONGS_TODAY = Message(
    "review.inbox_folders.songs_today",
    "{n} song today",
    "Inbox folders.",
    plural="{n} songs today",
    fields={"n": "number"},
)
INBOX_STILL_WAY = Message(
    "review.inbox_folders.still_way",
    "{n} song is on the way.",
    "Inbox folders.",
    plural="{n} songs are on the way.",
    fields={"n": "number"},
)
INBOX_TRY_NOW = Message(
    "review.inbox_folders.try_now",
    "Try now",
    "Inbox folders.",
)
INBOX_SHOW_SONGS = Message(
    "review.inbox_folders.show_songs",
    "Show the {n} song…",
    "Inbox folders.",
    plural="Show the {n} songs…",
    fields={"n": "number"},
)
INBOX_SHOW_FILED = Message(
    "review.inbox_folders.show_filed",
    "Show the {n} in the Library",
    "Inbox folders.",
    plural="Show the {n} in the Library",
    fields={"n": "number"},
)
INBOX_PICK_FIRST = Message(
    "review.inbox_folders.pick_first",
    "Choose which one stays. Then you see here what happens.",
    "Inbox folders.",
)
INBOX_GO_ON = Message("review.inbox_folders.go_on", "Go on", "Inbox comparison.")
INBOX_NO_PREVIEW = Message(
    "review.inbox_folders.no_preview",
    "There is no preview for this choice. Both files stay where they are.",
    "Inbox comparison.",
)
INBOX_CHOICE_REFUSED = Message(
    "review.inbox_folders.choice_refused",
    "BeatNeat refused this choice. Reopen the comparison to check both files again.",
    "Inbox comparison when no further reason was supplied.",
)
INBOX_PLAY = Message(
    "review.inbox_folders.play",
    "Play",
    "Inbox folders.",
)
INBOX_PLAY_BOTH = Message(
    "review.inbox_folders.play_both",
    "Play both in turn",
    "Inbox folders.",
)
INBOX_PLAY_TURN = Message(
    "review.inbox_folders.play_turn",
    "Plays a part of the new song, then the same part of yours.",
    "Inbox folders.",
)
INBOX_REVIEW = Message(
    "review.inbox_folders.review",
    "Review",
    "Inbox folders.",
)
INBOX_SETTING_FOR = Message(
    "review.inbox_folders.setting_for",
    "You changed it in Settings. {folder} uses it too.",
    "Inbox folders.",
    fields={"folder": "text"},
)
INBOX_WIDER_FOR = Message(
    "review.inbox_folders.wider_for",
    "You changed the choices for {folder}. Everything else stays as you allowed it.",
    "Inbox folders.",
    fields={"folder": "text"},
)
INBOX_SINCE_YEAR = Message(
    "review.inbox_folders.since_year",
    "Since {year}",
    "Inbox folders.",
    fields={"year": "text"},
)
INBOX_SONGS_HEAD = Message(
    "review.inbox_folders.songs_head",
    "Songs",
    "Inbox folders.",
)
INBOX_STILL_ALBUM = Message(
    "review.inbox_folders.still_album",
    "It still asks before a whole album is replaced.",
    "Inbox folders.",
)
INBOX_STILL_NEVER = Message(
    "review.inbox_folders.still_never",
    "It still never swaps a lossless copy for a smaller one.",
    "Inbox folders.",
)
INBOX_TAKES = Message(
    "review.inbox_folders.takes",
    "It takes the place of the {format}.",
    "Inbox folders.",
    fields={"format": "text"},
)
INBOX_TAKES_ANY = Message(
    "review.inbox_folders.takes_any",
    "It takes the place of the old one.",
    "Inbox folders.",
)
INBOX_TO_RECOVERY = Message(
    "review.inbox_folders.to_recovery",
    "The new file goes to the recovery folder.",
    "Inbox folders.",
)
INBOX_TAKE_BACK = Message(
    "review.inbox_folders.take_back",
    "You can take this back at any time. If someone allows more later, BeatNeat asks you "
    "again. AI apps can't give this permission.",
    "Inbox folders.",
)
INBOX_TIRED = Message(
    "review.inbox_folders.tired",
    "Tired of this question?",
    "Inbox folders.",
)
INBOX_UNDO_ADDED = Message(
    "review.inbox_folders.undo_added",
    "The songs leave the playlist. Your music files do not change.",
    "Inbox folders.",
)
INBOX_UNDO_ALL = Message(
    "review.inbox_folders.undo_all",
    "Undo everything in this run",
    "Inbox folders.",
)
INBOX_UNDO_MORE = Message(
    "review.inbox_folders.undo_more",
    "Undo…",
    "Inbox folders.",
)
INBOX_UNDO_ONE = Message(
    "review.inbox_folders.undo_one",
    "Undo for one song",
    "Inbox folders.",
)
INBOX_UNDO_ONLY = Message(
    "review.inbox_folders.undo_only",
    "Undo in Activity takes out only these songs.",
    "Inbox folders.",
)
INBOX_UNDO_SONGS = Message(
    "review.inbox_folders.undo_songs",
    "Undo {n} song…",
    "Inbox folders.",
    plural="Undo {n} songs…",
    fields={"n": "number"},
)
INBOX_UNDO_UNTIL = Message(
    "review.inbox_folders.undo_until",
    "You can do this until {day}.",
    "Inbox folders.",
    fields={"day": "text"},
)
INBOX_UNDO_WORDS = Message(
    "review.inbox_folders.undo_words",
    "The songs go back to the Inbox as they were, and leave the playlists. BeatNeat then "
    "leaves them alone.",
    "Inbox folders.",
)
INBOX_WAVE = Message(
    "review.inbox_folders.wave",
    "Waveform of {name}",
    "Inbox folders.",
    fields={"name": "text"},
)
INBOX_WHICH_ONE = Message(
    "review.inbox_folders.which_one",
    "Which one is it?",
    "Inbox folders.",
)
INBOX_WHY_ASKS = Message(
    "review.inbox_folders.why_asks",
    "Why BeatNeat asks:",
    "Inbox folders.",
)
INBOX_RUNS_SHOWN = Message(
    "review.inbox_folders.runs_shown",
    "Show the runs of the Inbox",
    "Inbox folders.",
)
INBOX_PART_SURE = Message(
    "review.inbox_folders.part_sure",
    "when only some fields are sure",
    "Inbox folders.",
)
INBOX_WAIT_FOR_ME = Message(
    "review.inbox_folders.wait_for_me",
    "Wait for me",
    "Inbox folders.",
)
INBOX_WRITE_SURE = Message(
    "review.inbox_folders.write_sure",
    "Write the sure fields",
    "Inbox folders.",
)
INBOX_NEWEST_FIRST = Message(
    "review.inbox_folders.newest_first",
    "What happened, newest first",
    "Inbox folders.",
)

INBOX_RUN_DEFAULT = Message(
    "review.inbox_folders.run_default",
    "A run takes up to 250 songs so you can undo a smaller group at a time.",
    "Inbox folders.",
)

INBOX_DAY_DEFAULT = Message(
    "review.inbox_folders.day_default",
    "After 1,000 songs in a day, BeatNeat waits for your permission to continue.",
    "Inbox folders.",
)

INBOX_SETTLE_DEFAULT = Message(
    "review.inbox_folders.settle_default",
    "Five minutes gives a file time to finish copying before BeatNeat reads it.",
    "Inbox folders.",
)

INBOX_RETRY_DEFAULT = Message(
    "review.inbox_folders.retry_default",
    "BeatNeat gives an online source three days to answer before asking you.",
    "Inbox folders.",
)

INBOX_WAIT_DEFAULT = Message(
    "review.inbox_folders.wait_default",
    "BeatNeat waits 24 hours for a connected program to find a new song.",
    "Inbox folders.",
)

INBOX_EMPTY_DEFAULT = Message(
    "review.inbox_folders.empty_default",
    "On at first. BeatNeat removes an empty album folder after filing its last song.",
    "Inbox folders.",
)

INBOX_SCREEN_DEFAULT = Message(
    "review.inbox_folders.screen_default",
    "On at first. A full-screen game or film pauses the check after the current song.",
    "Inbox folders.",
)

INBOX_SCHEDULE_DEFAULT = Message(
    "review.inbox_folders.schedule_default",
    "BeatNeat checks new Inbox folders every 15 minutes. Older folders keep their schedule.",
    "Inbox folders.",
)
INBOX_SCREEN_OFF = Message(
    "review.inbox_folders.screen_off",
    "BeatNeat keeps checking while a game or film fills the screen.",
    "Inbox folders.",
)
INBOX_EMPTY_OFF = Message(
    "review.inbox_folders.empty_off",
    "BeatNeat leaves the empty album folder in the Inbox.",
    "Inbox folders.",
)

INBOX_COVER_WAIT = Message(
    "review.inbox_folders.cover_wait",
    "Songs that need a cover embedded wait for you. BeatNeat leaves their tags unchanged.",
    "Inbox folders.",
)

INBOX_RESULTS = Message("review.inbox_folders.results", "Results", "Inbox folders.")

INBOX_RECOVERABLE = Message(
    "review.inbox_folders.recoverable", "In the recovery folder", "Inbox folders."
)

INBOX_STAYS = Message("review.inbox_folders.stays", "Stays as it is", "Inbox folders.")

INBOX_LIST_STAYS = Message(
    "review.inbox_folders.list_stays", "Stays in the playlist", "Inbox folders."
)

INBOX_FILE_ONCE = Message(
    "review.inbox_folders.file_once", "File only these songs this time?", "Inbox folders."
)

INBOX_COPIES_LEAVING = Message(
    "review.inbox_folders.copies_leaving", "Copies that go to the recovery folder", "Inbox folders."
)

INBOX_STOP_CHECK = Message("review.inbox_folders.stop_check", "Stop", "Inbox folders.")

INBOX_FILED_COUNT = Message(
    "review.inbox_folders.filed_count",
    "{n} song filed",
    "Inbox folders.",
    plural="{n} songs filed",
    fields={"n": "number"},
)

INBOX_OLDER_RUNS = Message("review.inbox_folders.older_runs", "Older runs", "Inbox folders.")

INBOX_NEWER_RUNS = Message("review.inbox_folders.newer_runs", "Newer runs", "Inbox folders.")

INBOX_WAITING_TIME = Message(
    "review.inbox_folders.waiting_time", "Estimating time left…", "Inbox folders."
)

INBOX_PLEX_PLACE = Message(
    "review.inbox_folders.plex_place",
    'Your playlist "{playlist}" holds "{song}" too. '
    "Plex drops that entry when the song leaves the library.",
    "Inbox folders.",
    fields={"playlist": "text", "song": "text"},
)

INBOX_PLACES = Message(
    "review.inbox_folders.places",
    "{program} · Playlists affected ({lists}) · Entries at risk ({entries}) · {examples}",
    "Inbox folders.",
    fields={"program": "text", "lists": "number", "entries": "number", "examples": "text"},
)

INBOX_PLACE_EXAMPLE = Message(
    "review.inbox_folders.place_example",
    '"{song}" in "{playlist}"',
    "Inbox folders.",
    fields={"playlist": "text", "song": "text"},
)

INBOX_PLEX_DROPS = Message(
    "review.inbox_folders.plex_drops",
    "Plex drops these entries when the songs leave the library.",
    "Inbox folders.",
)

INBOX_UNCHECKED = Message(
    "review.inbox_folders.unchecked",
    "BeatNeat can't tell whether playlists in {program} hold these songs. "
    "You can still undo the changes.",
    "Inbox folders.",
    fields={"program": "text"},
)

INBOX_PLACES_LEFT = Message(
    "review.inbox_folders.places_left",
    "These entries may stop playing when the songs leave the library.",
    "Inbox folders.",
)

INBOX_REVIEW_RUN = Message(
    "review.inbox_folders.review_run", "Check these changes before you undo them.", "Inbox folders."
)

INBOX_NO_RUNS = Message("review.inbox_folders.no_runs", "No Inbox runs yet.", "Inbox folders.")

INBOX_ABOVE_LIMIT = Message(
    "review.inbox_folders.above_limit",
    "Above this limit, check the songs, destination, copies and playlist before you confirm. "
    "Your limit stays the same.",
    "Inbox folders.",
)

INBOX_UNTAGGED = Message("review.inbox_folders.untagged", "No tags in the file", "Inbox folders.")
INBOX_STRIP_FILED = Message(
    "review.inbox_folders.strip_filed",
    "Inbox: {n} of {total} songs filed",
    "Inbox folders.",
    fields={"n": "text", "total": "text"},
)
INBOX_IDENTIFYING = Message(
    "review.inbox_folders.identifying", "Identifying songs", "Inbox folders."
)
INBOX_COMPARING = Message("review.inbox_folders.comparing", "Comparing copies", "Inbox folders.")
INBOX_PREPARING = Message("review.inbox_folders.preparing", "Preparing songs", "Inbox folders.")
INBOX_FILING = Message("review.inbox_folders.filing", "Filing songs", "Inbox folders.")
INBOX_FINISHING = Message("review.inbox_folders.finishing", "Finishing up", "Inbox folders.")
INBOX_HIDE_SONGS = Message("review.inbox_folders.hide_songs", "Hide songs", "Inbox folders.")

INBOX_INFO_SCHEDULE_EFFECT = Message(
    "review.inbox_folders.info_schedule_effect",
    "The schedule sets the next time to look for arrivals. A folder with its own schedule "
    "keeps it when you change the shared one.",
    "Inbox folders.",
)
INBOX_INFO_SCHEDULE_CHANGE = Message(
    "review.inbox_folders.info_schedule_change",
    "Choose a short interval for frequent deliveries, or one daily check if you copy music in "
    "a single batch.",
    "Inbox folders.",
)
INBOX_INFO_TIME_EFFECT = Message(
    "review.inbox_folders.info_time_effect",
    "Pick the hour and minute when you want BeatNeat to look for new music each day. "
    "Daily uses the local time on this computer.",
    "Inbox folders.",
)
INBOX_INFO_TIME_CHANGE = Message(
    "review.inbox_folders.info_time_change",
    "Allow time for the last files to arrive. If you usually finish copying after the check, "
    "move it later.",
    "Inbox folders.",
)
INBOX_INFO_TIME_EXAMPLE = Message(
    "review.inbox_folders.info_time_example",
    "If your copies finish at 21:30, choose Daily and enter 22:00 to check half an hour later.",
    "Inbox folders.",
)
INBOX_INFO_SCREEN_EFFECT = Message(
    "review.inbox_folders.info_screen_effect",
    "BeatNeat lets the current song finish before it pauses work on the remaining arrivals. "
    "The songs keep their place while another app fills the screen.",
    "Inbox folders.",
)
INBOX_INFO_SCREEN_CHANGE = Message(
    "review.inbox_folders.info_screen_change",
    "Leave this on if background work interrupts playback. Turn it off if you always keep a "
    "dashboard open across the whole screen.",
    "Inbox folders.",
)
INBOX_INFO_SCREEN_EXAMPLE = Message(
    "review.inbox_folders.info_screen_example",
    "If you start a film halfway through an album, the next song can wait until you leave full "
    "screen.",
    "Inbox folders.",
)
INBOX_INFO_PLAYLIST_EFFECT = Message(
    "review.inbox_folders.info_playlist_effect",
    "A music player may need to scan its library before it can add a new song. BeatNeat gives "
    "it this long before reporting which songs are missing.",
    "Inbox folders.",
)
INBOX_INFO_PLAYLIST_CHANGE = Message(
    "review.inbox_folders.info_playlist_change",
    "Allow more time if the player is often offline. Shorten the wait if you want to check "
    "gaps in the playlist sooner.",
    "Inbox folders.",
)
INBOX_INFO_PLAYLIST_EXAMPLE = Message(
    "review.inbox_folders.info_playlist_example",
    "If the player scans only at midnight, a 24-hour wait gives an afternoon arrival a chance "
    "to appear.",
    "Inbox folders.",
)
INBOX_INFO_EMPTY_EFFECT = Message(
    "review.inbox_folders.info_empty_effect",
    "A move can leave a folder behind inside the Inbox. BeatNeat can remove that folder only "
    "if nothing is left in it. The Inbox itself stays in place.",
    "Inbox folders.",
)
INBOX_INFO_EMPTY_CHANGE = Message(
    "review.inbox_folders.info_empty_change",
    "Turn this off if another program expects to find the same folder the next time it sends "
    "you music.",
    "Inbox folders.",
)
INBOX_INFO_EMPTY_EXAMPLE = Message(
    "review.inbox_folders.info_empty_example",
    "If the songs have moved but a booklet is still in the album folder, the folder and the "
    "booklet both stay.",
    "Inbox folders.",
)
INBOX_INFO_SETTLE_EFFECT = Message(
    "review.inbox_folders.info_settle_effect",
    "A song that is still being copied can look incomplete. BeatNeat waits for a quiet period "
    "after the last change and checks that the file is free to read.",
    "Inbox folders.",
)
INBOX_INFO_SETTLE_CHANGE = Message(
    "review.inbox_folders.info_settle_change",
    "Choose a longer wait if transfers often pause partway through. A shorter wait suits quick "
    "copies from a local drive.",
    "Inbox folders.",
)
INBOX_INFO_SETTLE_EXAMPLE = Message(
    "review.inbox_folders.info_settle_example",
    "With a five-minute wait, a file last changed at 14:02 is ready no earlier than 14:07. The "
    "next check can pick it up.",
    "Inbox folders.",
)
INBOX_INFO_RETRY_EFFECT = Message(
    "review.inbox_folders.info_retry_effect",
    "When an online source does not answer, BeatNeat leaves the song waiting and tries again "
    "on later checks. Once the wait runs out, it asks you to review the song.",
    "Inbox folders.",
)
INBOX_INFO_RETRY_CHANGE = Message(
    "review.inbox_folders.info_retry_change",
    "Give an unreliable connection more time, or choose a shorter wait if you prefer to look "
    "up missing details yourself.",
    "Inbox folders.",
)
INBOX_INFO_RETRY_EXAMPLE = Message(
    "review.inbox_folders.info_retry_example",
    "A source that goes offline on Friday can still answer on Sunday if you allow three days.",
    "Inbox folders.",
)
