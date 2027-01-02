"""English texts of the page that splits an album in one file into its songs (0.9.13).

``review_messages.py`` offers them with the other tool texts. Render only at display time.
"""

from beatneat.messages import Message

SPLIT_TITLE = Message(
    "tools.split.title", "Split albums into songs", "The name of a tool, on its page and in Tools."
)
SPLIT_WHAT = Message(
    "tools.split.what",
    "Get one file for each song of an album that is one long FLAC or WAV file with a cue sheet",
    "Tools, what Split albums into songs does.",
)
SPLIT_SUBTITLE = Message(
    "tools.split.subtitle",
    "For albums that are one long file. The cue sheet says where each song begins, and BeatNeat "
    "cuts there to the exact sample.",
    "Split albums into songs, under the title.",
)

_SCOPE = "Split albums into songs, where to look."
SPLIT_WHERE = Message("tools.split.where", "Look in", _SCOPE)
SPLIT_LIBRARY = Message("tools.split.library", "The whole Library", _SCOPE)
SPLIT_FOLDER_CHOOSE = Message("tools.split.folder_choose", "Choose a folder", _SCOPE)
SPLIT_BROWSE = Message("tools.split.browse", "Browse…", "Split albums into songs, button.")
SPLIT_FIND = Message(
    "tools.split.find", "Look for albums", "Split albums into songs, button: starts the search."
)
SPLIT_FILE = Message(
    "tools.split.file",
    "Choose a file…",
    "Split albums into songs, button: opens one long file that the person names.",
)
SPLIT_FILES = Message(
    "tools.split.files", "Albums in one file", "The kind of files in a window to choose one."
)
SPLIT_ONE_FILE = Message(
    "tools.split.one_file", "Choose one long file, or look for albums here.", _SCOPE
)
SPLIT_FINDING = Message(
    "tools.split.finding", "Looking for albums in one file", "Split albums into songs, runs now."
)

_FOUND = "Split albums into songs, what the search found."
SPLIT_NOT_LOOKED = Message("tools.split.not_looked", "Not looked for yet", _FOUND)
SPLIT_FIND_NOTE = Message(
    "tools.split.find_note",
    "BeatNeat looks at files of ten minutes and longer. It changes nothing.",
    _FOUND,
)
SPLIT_READY = Message(
    "tools.split.ready",
    "{n} album can be split",
    _FOUND,
    plural="{n} albums can be split",
    fields={"n": "number"},
)
SPLIT_REFUSED = Message(
    "tools.split.refused",
    "{n} cue sheet doesn't fit its file",
    _FOUND,
    plural="{n} cue sheets don't fit their files",
    fields={"n": "number"},
)
SPLIT_WITHOUT = Message(
    "tools.split.without",
    "{n} long file has no cue sheet",
    _FOUND,
    plural="{n} long files have no cue sheet",
    fields={"n": "number"},
)
SPLIT_PART = Message(
    "tools.split.part",
    "Cancelled after {done} of {total} files",
    _FOUND,
    fields={"done": "number", "total": "number"},
)

_LIST = "Split albums into songs, the list of the albums found."
SPLIT_ALBUMS = Message("tools.split.albums", "Albums in one file", _LIST)
SPLIT_LENGTH = Message("tools.split.length", "Length", _LIST)
SPLIT_SONGS = Message("tools.split.songs", "Songs", _LIST)
SPLIT_FILE_COLUMN = Message("tools.split.file_column", "File", _LIST)
SPLIT_STATE = Message("tools.split.state", "Note", _LIST)
SPLIT_CAN = Message("tools.split.can", "Can be split", _LIST)
SPLIT_WAS = Message("tools.split.was", "Split already", _LIST)

_ALBUM = "Split albums into songs, the album that is shown before the split."
SPLIT_FACTS = Message(
    "tools.split.facts",
    "{length} · {rate} kHz · {bits} bit · {size}",
    _ALBUM,
    fields={"length": "text", "rate": "text", "bits": "number", "size": "text"},
)
SPLIT_SHEET = Message("tools.split.sheet", "Cue sheet", _ALBUM)
SPLIT_SHEET_TEXT = Message("tools.split.sheet_text", "Cue sheet inside the file", _ALBUM)
SPLIT_SHEET_TABLE = Message("tools.split.sheet_table", "Table of songs inside the file", _ALBUM)
SPLIT_LETTERS = Message(
    "tools.split.letters", "Letters", "The character set of a cue sheet, a list to choose from."
)
SPLIT_LETTERS_AUTO = Message(
    "tools.split.letters_auto", "Chosen by BeatNeat: {name}", _ALBUM, fields={"name": "text"}
)
SPLIT_LETTERS_LET = Message("tools.split.letters_let", "Let BeatNeat choose", _ALBUM)
SPLIT_LETTERS_UNSURE = Message(
    "tools.split.letters_unsure",
    "Please check the letters. If a name looks wrong, choose others.",
    _ALBUM,
)
_LETTERS = "The letters a cue sheet was written with, in a list. The name in brackets stays."
SPLIT_LETTERS_UTF8 = Message("tools.split.letters_utf8", "All languages (UTF-8)", _LETTERS)
SPLIT_LETTERS_WEST = Message("tools.split.letters_west", "Western Europe (Windows-1252)", _LETTERS)
SPLIT_LETTERS_CENTRAL = Message(
    "tools.split.letters_central", "Central Europe (Windows-1250)", _LETTERS
)
SPLIT_LETTERS_CYRILLIC = Message(
    "tools.split.letters_cyrillic", "Cyrillic (Windows-1251)", _LETTERS
)
SPLIT_LETTERS_GREEK = Message("tools.split.letters_greek", "Greek (Windows-1253)", _LETTERS)
SPLIT_LETTERS_TURKISH = Message("tools.split.letters_turkish", "Turkish (Windows-1254)", _LETTERS)
SPLIT_LETTERS_JAPANESE = Message("tools.split.letters_japanese", "Japanese (Shift-JIS)", _LETTERS)
SPLIT_LETTERS_CHINESE = Message(
    "tools.split.letters_chinese", "Simplified Chinese (GB 18030)", _LETTERS
)
SPLIT_LETTERS_TAIWAN = Message("tools.split.letters_taiwan", "Traditional Chinese (Big5)", _LETTERS)
SPLIT_LETTERS_KOREAN = Message("tools.split.letters_korean", "Korean (Windows-949)", _LETTERS)
SPLIT_ALBUM = Message("tools.split.album", "Album", _ALBUM)
SPLIT_ALBUM_ARTIST = Message("tools.split.album_artist", "Album artist", _ALBUM)
SPLIT_YEAR = Message("tools.split.year", "Year", _ALBUM)
SPLIT_GENRE = Message("tools.split.genre", "Genre", _ALBUM)
SPLIT_TO = Message("tools.split.to", "Folder for the songs", _ALBUM)
SPLIT_NUMBER = Message("tools.split.number", "No.", "Column of the songs: the track number.")
SPLIT_SONG_TITLE = Message("tools.split.song_title", "Title", _ALBUM)
SPLIT_SONG_ARTIST = Message("tools.split.song_artist", "Artist", _ALBUM)
SPLIT_SONG_LENGTH = Message("tools.split.song_length", "Length", _ALBUM)
SPLIT_SONG_FILE = Message("tools.split.song_file", "New file", _ALBUM)
SPLIT_SONG_TABLE = Message(
    "tools.split.song_table", "The songs. Change a title, artist or file name here.", _ALBUM
)
SPLIT_EDIT_TIP = Message(
    "tools.split.edit_tip", "Double-click a title, an artist or a file name to change it.", _ALBUM
)
SPLIT_NO_TITLE = Message(
    "tools.split.no_title", "The cue sheet has no title for this song.", _ALBUM
)
SPLIT_AFTER_PAUSE = Message(
    "tools.split.after_pause",
    "The pause before this song stays at the end of the song before it.",
    _ALBUM,
)
SPLIT_LONG_LAST = Message(
    "tools.split.long_last",
    "The last song runs {last}. The others are typically {typical} long. "
    "Some songs may be missing from the list.",
    _ALBUM,
    fields={"last": "text", "typical": "text"},
)
SPLIT_SPACE = Message(
    "tools.split.space",
    "The songs need up to {new}. {free} is free there.",
    _ALBUM,
    fields={"new": "text", "free": "text"},
)
SPLIT_COVER = Message("tools.split.cover", "Each song gets the cover of the big file.", _ALBUM)
SPLIT_NO_COVER = Message(
    "tools.split.no_cover", "The big file has no cover, so the songs get none.", _ALBUM
)
SPLIT_DIFFERS = Message(
    "tools.split.differs",
    "{field}: the big file says “{here}”, the cue sheet says “{there}”. BeatNeat takes the big "
    "file's.",
    _ALBUM,
    fields={"field": "text", "here": "text", "there": "text"},
)
SPLIT_NAMED = Message(
    "tools.split.named",
    "The cue sheet calls the file “{name}”. Check that it belongs to this album.",
    _ALBUM,
    fields={"name": "text"},
)
SPLIT_LEFT_BEHIND = Message(
    "tools.split.left_behind",
    "Only the big file keeps: {names}.",
    "Split albums into songs. Tags that the songs don't get.",
    fields={"names": "text"},
)
SPLIT_WAS_NOTE = Message(
    "tools.split.was_note",
    "This file was split already. Undo takes its songs away again.",
    _ALBUM,
)
SPLIT_MOVE = Message(
    "tools.split.move",
    "Move the big file and its cue sheet to the recovery folder afterwards",
    "Split albums into songs, a tick that starts off.",
)
SPLIT_MOVE_NOTE = Message(
    "tools.split.move_note",
    "Only once every song is written and checked. Undo brings both back.",
    _ALBUM,
)

_BAR = "Split albums into songs, the bar with the button that writes."
SPLIT_APPLY = Message(
    "tools.split.apply",
    "Split into {n} song…",
    _BAR,
    plural="Split into {n} songs…",
    fields={"n": "number"},
)
SPLIT_APPLY_NONE = Message("tools.split.apply_none", "Split into songs…", _BAR)
SPLIT_CHOOSE = Message("tools.split.choose", "Choose an album above.", _BAR)
SPLIT_WAITS = Message("tools.split.waits", "Waiting for the album to be read.", _BAR)
SPLIT_BUTTON_NOTE = Message(
    "tools.split.button_note", "BeatNeat asks once more before it writes.", _BAR
)
SPLIT_UNDO = Message("tools.split.undo", "Undo the split", _BAR)

_ASK = "Split albums into songs, the question before the write."
SPLIT_ASK_TITLE = Message(
    "tools.split.ask_title",
    "Split the album into {n} song",
    _ASK,
    plural="Split the album into {n} songs",
    fields={"n": "number"},
)
SPLIT_ASK_SUMMARY = Message(
    "tools.split.ask_summary",
    "BeatNeat writes one new FLAC file for each song. No sound is lost.",
    _ASK,
)
SPLIT_ASK_FIELD = Message("tools.split.ask_field", "New file", _ASK)
SPLIT_ASK_CUT = Message(
    "tools.split.ask_cut", "Cut the big file at the exact samples where the songs begin.", _ASK
)
SPLIT_ASK_PROVE = Message(
    "tools.split.ask_prove",
    "Read every new file again and prove that all of them joined together are the big file's "
    "sound, sample for sample.",
    _ASK,
)
SPLIT_ASK_PLACE = Message(
    "tools.split.ask_place",
    "Only then give the songs their places. If one can't be written, none stays.",
    _ASK,
)
SPLIT_ASK_MOVE = Message(
    "tools.split.ask_move",
    "Then move the big file and its cue sheet to the recovery folder.",
    _ASK,
)
SPLIT_ASK_STAYS = Message(
    "tools.split.ask_stays", "The big file and its cue sheet stay as they are.", _ASK
)
SPLIT_ASK_UNDO = Message(
    "tools.split.ask_undo",
    "Undo moves the new songs to the recovery folder and puts the big file back.",
    _ASK,
)
SPLIT_CONFIRM = Message(
    "tools.split.confirm",
    "Split into {n} song",
    _ASK,
    plural="Split into {n} songs",
    fields={"n": "number"},
)

_RUN = "Split albums into songs, runs now or has ended."
SPLIT_WRITING = Message("tools.split.writing", "Writing the songs", _RUN)
SPLIT_WRITING_NOTE = Message(
    "tools.split.writing_note",
    "The big file isn't touched. After Cancel no song stays.",
    _RUN,
)
SPLIT_DONE = Message(
    "tools.split.done",
    "{n} song is ready, and the Library has it. It is exactly the big file's sound.",
    _RUN,
    plural="{n} songs are ready, and the Library has them. Joined together they are exactly the "
    "big file's sound.",
    fields={"n": "number"},
)
SPLIT_MOVED = Message(
    "tools.split.moved", "The big file and its cue sheet are in the recovery folder.", _RUN
)
SPLIT_MOVED_BIG = Message("tools.split.moved_big", "The big file is in the recovery folder.", _RUN)
SPLIT_SHEET_STAYS = Message(
    "tools.split.sheet_stays", "The cue sheet stays: {reason}", _RUN, fields={"reason": "text"}
)
SPLIT_GONE = Message("tools.split.gone", "The big file isn't at its place any more.", _RUN)
SPLIT_STAYED = Message(
    "tools.split.stayed", "The big file stays: {reason}", _RUN, fields={"reason": "text"}
)
SPLIT_CANCELLED = Message(
    "tools.split.cancelled", "Cancelled. No song was kept, and the big file is as it was.", _RUN
)
SPLIT_INTERRUPTED = Message(
    "tools.split.paused",
    "This was interrupted. Activity shows how far it got.",
    "After a split, or the Undo of one, that BeatNeat could not finish.",
)
SPLIT_PAUSED_SEARCH = Message(
    "tools.split.paused_search", "The search was interrupted. Start it again.", _RUN
)
SPLIT_ACTIVITY = Message("tools.split.activity", "Open Activity", "Button after a split.")

SPLIT_BY = Message(
    "tools.split.by", "by Split albums into songs", "Activity, who made a change: a tool's name."
)

_UNDO = "Undo of an album that was split into songs."
SPLIT_UNDO_TITLE = Message("tools.split.undo_title", "Undo the split of an album", _UNDO)
SPLIT_UNDO_SUMMARY = Message(
    "tools.split.undo_summary",
    "{n} song goes to the recovery folder. The album is one file again.",
    _UNDO,
    plural="{n} songs go to the recovery folder. The album is one file again.",
    fields={"n": "number"},
)
SPLIT_UNDO_BEFORE = Message("tools.split.undo_before", "A song of the album", _UNDO)
SPLIT_UNDO_AFTER = Message("tools.split.undo_after", "In the recovery folder", _UNDO)
SPLIT_UNDO_BIG = Message(
    "tools.split.undo_big",
    "Put the big file and its cue sheet back first, if the split moved them.",
    _UNDO,
)
SPLIT_UNDO_CHECK = Message(
    "tools.split.undo_check",
    "Move each song to the recovery folder if it is still as BeatNeat wrote it. A song that was "
    "changed since, or that a playlist plays, stays.",
    _UNDO,
)
SPLIT_UNDO_CONFIRM = Message("tools.split.undo_confirm", "Undo the split", _UNDO)
SPLIT_UNDO_REDO = Message(
    "tools.split.undo_redo", "You can split the album again at any time.", _UNDO
)
SPLIT_UNDOING = Message("tools.split.undoing", "Taking the songs back", _UNDO)
SPLIT_PLEX_LOSS = Message(
    "tools.split.plex_loss",
    "BeatNeat last saw {n} song in Plex playlists. Its places there will be lost.",
    _UNDO,
    plural="BeatNeat last saw {n} songs in Plex playlists. Their places there will be lost.",
    fields={"n": "number"},
)
SPLIT_UNDO_STARTED = Message("tools.split.undo_started", "Undo of the split started.", _UNDO)
SPLIT_UNDO_DONE = Message("tools.split.undo_done", "The split was undone.", _UNDO)
SPLIT_WAITING = Message(
    "tools.split.waiting",
    "{n} song still waits for Undo.",
    _UNDO,
    plural="{n} songs still wait for Undo.",
    fields={"n": "number"},
)
SPLIT_UNDONE = Message(
    "tools.split.undone",
    "{n} song is in the recovery folder. The big file is at its place.",
    _UNDO,
    plural="{n} songs are in the recovery folder. The big file is at its place.",
    fields={"n": "number"},
)
SPLIT_NOT_UNDONE = Message(
    "tools.split.not_undone",
    "{n} song stays: {reason}",
    _UNDO,
    plural="{n} songs stay: {reason}",
    fields={"n": "number", "reason": "text"},
)
SPLIT_STILL_AWAY = Message(
    "tools.split.still_away",
    "{name} is still in the recovery folder: {reason}",
    _UNDO,
    fields={"name": "text", "reason": "text"},
)
SPLIT_NOTHING_BACK = Message(
    "tools.split.nothing_back", "There was nothing left to take back.", _UNDO
)

# What BeatNeat's service says, word for word: a page shows these in the reader's language.
_SAID = "Split albums into songs. Why an album can't be split, or what stays."
SPLIT_NO_SHEET = Message(
    "tools.split.no_sheet",
    "No cue sheet for this file is beside it, and it has none inside.",
    _SAID,
)
SPLIT_BAD_LETTERS = Message(
    "tools.split.bad_letters",
    "The cue sheet can't be read with these letters. Choose others.",
    _SAID,
)
SPLIT_TABLE_LENGTH = Message(
    "tools.split.table_length",
    "The table of songs inside the file is for a file of another length.",
    _SAID,
)
SPLIT_TABLE_BROKEN = Message(
    "tools.split.table_broken", "The table of songs inside the file can't be read.", _SAID
)
SPLIT_NAMES_ANOTHER = Message(
    "tools.split.names_another", "The cue sheet must name the selected WAV or FLAC file.", _SAID
)
SPLIT_SEVERAL_FILES = Message(
    "tools.split.several_files",
    "The cue sheet names several files, so its songs are not all in this one.",
    _SAID,
)
SPLIT_GAPS = Message(
    "tools.split.gaps",
    "The sheet marks silence outside the file. BeatNeat adds none.",
    _ALBUM,
)
SPLIT_INTRO = Message(
    "tools.split.intro",
    "{duration} of sound comes before song 1",
    _ALBUM,
    fields={"duration": "text"},
)
SPLIT_KEEP_INTRO = Message("tools.split.keep_intro", "Keep it at the start of song 1", _ALBUM)
SPLIT_SEPARATE_INTRO = Message("tools.split.separate_intro", "Make it a song of its own", _ALBUM)
SPLIT_BEFORE = Message("tools.split.before", "Before song 1", _ALBUM)
SPLIT_SONG_FALLBACK = Message(
    "tools.split.song_fallback", "Song {number}", _ALBUM, fields={"number": "number"}
)
SPLIT_LINE = Message(
    "tools.split.line", "Line {line}: {reason}", _SAID, fields={"line": "text", "reason": "text"}
)
SPLIT_DATA_TRACK = Message(
    "tools.split.data_track", "This sheet has a data track. BeatNeat can't split it.", _SAID
)
SPLIT_BAD_TIME = Message(
    "tools.split.bad_time",
    "This time is wrong. Use minutes, seconds and frames, like 0:32:00.",
    _SAID,
)
SPLIT_BAD_MARK = Message("tools.split.bad_mark", "The marks in this song are out of order.", _SAID)
SPLIT_BAD_TEXT = Message(
    "tools.split.bad_text", "There is a letter here that BeatNeat can't read.", _SAID
)
SPLIT_BAD_SIZE = Message("tools.split.bad_size", "The cue sheet is empty or too large.", _SAID)
SPLIT_BAD_ORDER = Message(
    "tools.split.bad_order", "The songs of the cue sheet don't begin one after the other.", _SAID
)
SPLIT_BEYOND_END = Message(
    "tools.split.beyond_end",
    "The cue sheet is for a longer file: song {number} begins at or after its end.",
    _SAID,
    fields={"number": "text"},
)
SPLIT_BETWEEN_SAMPLES = Message(
    "tools.split.between_samples",
    "Song {number} would begin between two samples of this file, so it can't be cut exactly.",
    _SAID,
    fields={"number": "text"},
)
SPLIT_BAD_TRACK = Message(
    "tools.split.bad_track",
    "Use two-digit song numbers from 01 to 99 in order, without skipping any.",
    _SAID,
)
SPLIT_BAD_INDEX = Message(
    "tools.split.bad_index",
    "Song {number} needs exactly one start (INDEX 01) in the cue sheet.",
    _SAID,
    fields={"number": "text"},
)
SPLIT_BAD_LABEL = Message(
    "tools.split.bad_label",
    "Check for a repeated title or artist, or missing quotation marks.",
    _SAID,
)
SPLIT_EMPHASIS = Message(
    "tools.split.emphasis",
    "Song {number} has a mark (FLAGS PRE or 4CH) that a cut file can't keep. It would sound wrong.",
    _SAID,
    fields={"number": "text"},
)
SPLIT_ONE_SONG = Message(
    "tools.split.one_song",
    "The cue sheet has only one song. There is nothing to split.",
    _SAID,
)
SPLIT_BAD_NAME = Message(
    "tools.split.bad_name",
    "Windows can't use this file name. Choose another one that ends in .flac.",
    _SAID,
)
SPLIT_SAME_NAME = Message("tools.split.same_name", "Two songs would get the same file name.", _SAID)
SPLIT_TAKEN = Message(
    "tools.split.taken",
    "A file with this name is there already. Choose another name or folder.",
    _SAID,
)
SPLIT_TOO_LONG = Message("tools.split.too_long", "This text is too long.", _SAID)
SPLIT_BAD_DATE = Message(
    "tools.split.bad_date", "Write the year as 1999, or a date as 1999-12-31.", _SAID
)
SPLIT_SONG_REASON = Message(
    "tools.split.song_reason",
    "Song {number}: {reason}",
    _SAID,
    fields={"number": "text", "reason": "text"},
)
SPLIT_STOPPED = Message(
    "tools.split.stopped", "The split was stopped. The big file is as it was.", _SAID
)
SPLIT_CHANGED = Message(
    "tools.split.changed", "The big file changed after the preview. Look at the album again.", _SAID
)
SPLIT_USED = Message(
    "tools.split.used",
    "This confirmation is too old, or it was used already. Look at the album again.",
    _SAID,
)
SPLIT_CHANGED_SETTINGS = Message(
    "tools.split.changed_settings",
    "The Library folders or the recovery folder changed. Look at the album again.",
    _SAID,
)
SPLIT_NO_RECOVERY = Message(
    "tools.split.no_recovery", "Choose a recovery folder in Settings first. Undo needs it.", _SAID
)
SPLIT_NOT_IN_LIBRARY = Message(
    "tools.split.not_in_library",
    "Choose a FLAC or WAV file inside an available Library folder.",
    _SAID,
)
SPLIT_NOT_READ_YET = Message(
    "tools.split.not_read_yet",
    "The Library doesn't have this file as it is now. Scan its folder first.",
    _SAID,
)
SPLIT_IN_A_PLAYLIST = Message(
    "tools.split.in_a_playlist", "The big file is in a playlist, so it stays.", _SAID
)
SPLIT_NOT_LOOKED_EVERYWHERE = Message(
    "tools.split.not_looked_everywhere",
    "BeatNeat couldn't look for playlists in every Library folder.",
    _SAID,
)
SPLIT_SONGS_CHANGED = Message(
    "tools.split.songs_changed", "Not every new song is there as BeatNeat wrote it.", _SAID
)
SPLIT_SONG_IN_A_PLAYLIST = Message(
    "tools.split.song_in_a_playlist", "A playlist plays this song, so it stays.", _SAID
)
SPLIT_STILL_WRITES = Message(
    "tools.split.still_writes",
    "The split is still running. Wait for its end, or stop it first.",
    _SAID,
)
SPLIT_TAKEN_BACK = Message(
    "tools.split.taken_back",
    "The songs were taken back when BeatNeat ended. Look at the album again.",
    _SAID,
)
SPLIT_FFMPEG = Message(
    "tools.split.ffmpeg",
    "Set the FFmpeg program in Settings first. BeatNeat needs it to write the songs.",
    _SAID,
)
SPLIT_UNDO_WHOLE = Message(
    "tools.split.undo_whole",
    "This song is from an album that was split. Undo the whole split.",
    _SAID,
)

SPLIT_HELP_FIT = Message(
    "tools.split.help_fit",
    "The page points to the line if a sheet names different files, has a data track "
    "or runs past the end of the file. Silence outside the file is never added.",
    "Split albums into songs in the user guide.",
)
SPLIT_HELP_INTRO = Message(
    "tools.split.help_intro",
    "A missing title becomes Song 3, for example. Sound before song 1 stays at its "
    "start unless you choose to make it song 0.",
    "Split albums into songs in the user guide.",
)
SPLIT_HELP_UNDO = Message(
    "tools.split.help_undo",
    "Undo the split, here or in Activity, moves the songs to the recovery "
    "folder and puts the big file back. Changed songs and songs in local playlist "
    "files stay. Undo warns about known places in Plex playlists that will be lost.",
    "Split albums into songs in the user guide.",
)
