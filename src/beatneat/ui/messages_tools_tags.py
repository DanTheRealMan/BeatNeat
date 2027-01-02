"""English texts of the Tags and names tools (0.9.9). ``review_messages.py`` offers them too.

Each text has a stable context that starts with ``tools.``, a note for the translator and typed
fields; its name starts with the tool's name. Render only at display time. The texts every tool
page shares are in ``messages_tools_shared.py``.

Put a tool's texts under its heading, so additions for other tools merge without a conflict.
"""

from __future__ import annotations

from beatneat.messages import Message

# Artist names ------------------------------------------------------------------------------------

ARTIST_NAMES_HELP_CHOICE = Message(
    "tools.artist_names.help_choice",
    "Click or type a listed spelling to use it instead. Check the files in the preview before "
    "you confirm.",
    "Desktop Help, choosing an artist spelling.",
)
ARTIST_NAMES_SUBTITLE = Message(
    "tools.artist_names.subtitle",
    "One spelling per artist, in your files and in Plex",
    "Artist names, the line below the title.",
)
ARTIST_NAMES_START = Message(
    "tools.artist_names.start",
    "Check finds artists that are spelled more than one way in your files. Nothing is written.",
    "Artist names, before the first check.",
)
ARTIST_NAMES_FIND = Message(
    "tools.artist_names.find", "Find an artist", "Artist names, caption of the search field."
)
ARTIST_NAMES_FIND_HINT = Message(
    "tools.artist_names.find_hint",
    "Any spelling, or leave empty",
    "Artist names, in the empty search field.",
)
ARTIST_NAMES_FIND_TIP = Message(
    "tools.artist_names.find_tip",
    "Checks only the artists with a spelling that holds these words.",
    "Artist names, tip of the search field.",
)
ARTIST_NAMES_LOOK_FOR = Message(
    "tools.artist_names.look_for",
    "Look for",
    "Artist names, caption of the choice of what the check looks for.",
)
ARTIST_NAMES_LOOK_FOR_TIP = Message(
    "tools.artist_names.look_for_tip",
    "Checks only the artists whose spellings differ in this way.",
    "Artist names, tip of that choice.",
)
ARTIST_NAMES_LOOK_ALL = Message(
    "tools.artist_names.look_all",
    "All spellings",
    "Artist names, what the check looks for: every kind of difference.",
)
ARTIST_NAMES_LOOK_PLAIN = Message(
    "tools.artist_names.look_plain",
    "Capitals, spaces and punctuation",
    "Artist names, what the check looks for.",
)
ARTIST_NAMES_LOOK_FEATURED = Message(
    "tools.artist_names.look_featured",
    "Featured artists",
    "Artist names, what the check looks for: names such as “A feat. B”.",
)
ARTIST_NAMES_ALIASES = Message(
    "tools.artist_names.aliases", "Also aliases, typos and accents", "Artist names, check box."
)
ARTIST_NAMES_ALIASES_TIP = Message(
    "tools.artist_names.aliases_tip",
    "These can be another artist, so each one waits for your tick.",
    "Artist names, tip of the check box “Also aliases, typos and accents”.",
)
ARTIST_NAMES_PLEX = Message(
    "tools.artist_names.plex", "Merge the artists in Plex too", "Artist names, check box."
)
ARTIST_NAMES_PLEX_TIP = Message(
    "tools.artist_names.plex_tip",
    "After the files are written, Plex reads them again and merges its duplicate "
    "artists. BeatNeat can't undo a Plex merge, so those artists wait for your tick.",
    "Artist names, tip of the check box “Merge the artists in Plex too”.",
)
ARTIST_NAMES_SHOW = Message(
    "tools.artist_names.show", "Show", "Artist names, spoken name of the filter chips."
)
ARTIST_NAMES_ALL = Message(
    "tools.artist_names.all", "All", "Artist names, filter chip with a count."
)
ARTIST_NAMES_READY = Message(
    "tools.artist_names.ready",
    "Ready",
    "Artist names, filter chip with a count: the spelling to use is known.",
)
ARTIST_NAMES_CHOICE = Message(
    "tools.artist_names.choice", "Needs your choice", "Artist names, filter chip with a count."
)
ARTIST_NAMES_ALIAS = Message(
    "tools.artist_names.alias", "Aliases and typos", "Artist names, filter chip with a count."
)
ARTIST_NAMES_SEPARATE = Message(
    "tools.artist_names.separate",
    "Kept separate",
    "Artist names, filter chip with a count: different artists with similar names.",
)
ARTIST_NAMES_SPELLING = Message(
    "tools.artist_names.spelling",
    "Spelling to use",
    "Artist names, column. Its cells show every spelling; the one to use is marked.",
)
ARTIST_NAMES_TO_CHANGE = Message(
    "tools.artist_names.to_change", "To change", "Artist names, column: how many files change."
)
ARTIST_NAMES_CHOSEN_BY = Message(
    "tools.artist_names.chosen_by", "Chosen by", "Artist names, column: who chose the spelling."
)
ARTIST_NAMES_MOST = Message(
    "tools.artist_names.most",
    "Most files",
    "Artist names, who chose the spelling: most of the files use it.",
)
ARTIST_NAMES_ALPHABET = Message(
    "tools.artist_names.alphabet",
    "Your alphabet",
    "Artist names, who chose the spelling: MusicBrainz lists this name in the person's alphabet.",
)
ARTIST_NAMES_YOU = Message(
    "tools.artist_names.you", "You", "Artist names, who chose the spelling: the person."
)
ARTIST_NAMES_PREFERRED = Message(
    "tools.artist_names.preferred",
    "Preferred spelling",
    "Artist names, who chose the spelling: the preferred spellings in the settings.",
)
ARTIST_NAMES_FOUND = Message(
    "tools.artist_names.found",
    "{n} artist is spelled more than one way",
    "Artist names, heading of the result.",
    plural="{n} artists are spelled more than one way",
    fields={"n": "number"},
)
ARTIST_NAMES_NONE = Message(
    "tools.artist_names.none",
    "Every artist has one spelling",
    "Artist names, heading of the result, only when the check compared every file and Plex.",
)
ARTIST_NAMES_NONE_IN = Message(
    "tools.artist_names.none_in",
    "No spelling to change in the {n} file checked",
    "Artist names, heading of the result, when some files or artists were left out.",
    plural="No spelling to change in the {n} files checked",
    fields={"n": "number"},
)
ARTIST_NAMES_NONE_LOOKED = Message(
    "tools.artist_names.none_looked",
    "No spelling to change among the artists you looked for",
    "Artist names, heading of the result of a check with a name or a kind to look for.",
)
ARTIST_NAMES_ONE_WAY = Message(
    "tools.artist_names.one_way",
    "One spelling",
    "Artist names, with a green check mark beside an artist that the person looked for: every file "
    "spells it the same way.",
)
ARTIST_NAMES_ONE_SEEN = Message(
    "tools.artist_names.one_seen",
    "{name}: one spelling in the files checked",
    "Artist names, heading for an artist that the person looked for, when some files could not be "
    "compared. The line below counts those.",
    fields={"name": "text"},
)
ARTIST_NAMES_N_SEEN = Message(
    "tools.artist_names.n_seen",
    "{n} has one spelling",
    "Artist names, part of the heading after a check of a typed name, when some files could not be "
    "compared.",
    plural="{n} have one spelling",
    fields={"n": "number"},
)
ARTIST_NAMES_ALL_ALIKE = Message(
    "tools.artist_names.all_alike",
    "{n} file has this artist, so there is one spelling.",
    "Artist names, detail pane of an artist that is right.",
    plural="All {n} files spell this artist the same way.",
    fields={"n": "number"},
)
ARTIST_NAMES_N_APART = Message(
    "tools.artist_names.n_apart",
    "{n} stays separate",
    "Artist names, part of the heading after a check of a typed name. Example: 3 artists checked: "
    "1 stays separate, 2 are right.",
    plural="{n} stay separate",
    fields={"n": "number"},
)
ARTIST_NAMES_OTHER = Message(
    "tools.artist_names.other",
    "Differs in another way",
    "Artist names, in the list beside an artist that the person looked for, when it has other "
    "differences than the kind they chose under Look for.",
)
ARTIST_NAMES_OTHER_KIND = Message(
    "tools.artist_names.other_kind",
    "{name} has several spellings, but not of the kind you look for.",
    "Artist names, heading and detail pane of such an artist. A button beside it checks all kinds.",
    fields={"name": "text"},
)
ARTIST_NAMES_N_OTHER = Message(
    "tools.artist_names.n_other",
    "{n} differs in another way",
    "Artist names, part of the heading after a check of a typed name.",
    plural="{n} differ in another way",
    fields={"n": "number"},
)
ARTIST_NAMES_ABSENT = Message(
    "tools.artist_names.absent",
    "Your library has no artist called “{name}”.",
    "Artist names, heading and detail pane for a typed name that no file has.",
    fields={"name": "text"},
)
ARTIST_NAMES_ABSENT_SHORT = Message(
    "tools.artist_names.absent_short",
    "Not in your library",
    "Artist names, in the list beside a typed name that no file has.",
)
ARTIST_NAMES_ABSENT_SEEN = Message(
    "tools.artist_names.absent_seen",
    "No artist called “{name}” in the files checked.",
    "Artist names, heading and detail pane for a typed name that no file has, when some files "
    "could not be compared. The line below counts those.",
    fields={"name": "text"},
)
ARTIST_NAMES_ABSENT_SEEN_SHORT = Message(
    "tools.artist_names.absent_seen_short",
    "Not in the files checked",
    "Artist names, in the list beside such a name.",
)
ARTIST_NAMES_NEAR = Message(
    "tools.artist_names.near",
    "Your library has: {names}",
    "Artist names, names of artists in the library that look like the typed one.",
    fields={"names": "text"},
)
ARTIST_NAMES_NO_FILES = Message(
    "tools.artist_names.no_files",
    "No file was checked",
    "Artist names, heading of the result, when there was no file to compare.",
)
ARTIST_NAMES_UNREAD = Message(
    "tools.artist_names.unread",
    "{n} file could not be read at the last scan",
    "Artist names, below the heading of the result: files left out of the check.",
    plural="{n} files could not be read at the last scan",
    fields={"n": "number"},
)
ARTIST_NAMES_INTAKE = Message(
    "tools.artist_names.intake",
    "{n} file in your intake folders left out",
    "Artist names, below the heading of the result: files left out of the check.",
    plural="{n} files in your intake folders left out",
    fields={"n": "number"},
)
ARTIST_NAMES_SEVERAL = Message(
    "tools.artist_names.several",
    "{n} file with several artists in one tag left out",
    "Artist names, below the heading of the result: files left out of the check.",
    plural="{n} files with several artists in one tag left out",
    fields={"n": "number"},
)
TAGS_HISTORY = Message(
    "tools.tags.history",
    "Checking earlier writes · {n} record read",
    "Release IDs, Credits and Copied comments, before the file count is known.",
    plural="Checking earlier writes · {n} records read",
    fields={"n": "number"},
)
TAGS_MISSING_FOLDER = Message(
    "tools.tags.missing_folder",
    "BeatNeat can't open this folder. Check the name or reconnect the drive. {folder}",
    "Release IDs, Credits and Copied comments, missing or inaccessible folder.",
    fields={"folder": "text"},
)
ARTIST_NAMES_STAY = Message(
    "tools.artist_names.stay",
    "{n} artist stays as it is",
    "Artist names, below the heading of the result: listed artists that are not changed.",
    plural="{n} artists stay as they are",
    fields={"n": "number"},
)
ARTIST_NAMES_LOOKUP_NEEDED = Message(
    "tools.artist_names.lookup_needed",
    "Look up {n} name in your alphabet",
    "Artist names, the next step when MusicBrainz has not been asked yet.",
    plural="Look up {n} names in your alphabet",
    fields={"n": "number"},
)
ARTIST_NAMES_LOOKUP_BUTTON = Message(
    "tools.artist_names.lookup_button",
    "Look up names…",
    "Artist names, count the artists and ask before looking them up.",
)
ARTIST_NAMES_LOOKUP_NOTE = Message(
    "tools.artist_names.lookup_note",
    "BeatNeat checks the spellings again after the lookup.",
    "Artist names, next step in the lookup question.",
)
ARTIST_NAMES_FILES = Message(
    "tools.artist_names.files",
    "At the last check, {n} file needed a change",
    "Artist names, the original count stays visible after a write or Undo.",
    plural="At the last check, {n} files needed changes",
    fields={"n": "number"},
)
ARTIST_NAMES_READ = Message(
    "tools.artist_names.read",
    "Read {n} file",
    "Artist names, below the heading of the result.",
    plural="Read {n} files",
    fields={"n": "number"},
)
ARTIST_NAMES_READ_PLEX = Message(
    "tools.artist_names.read_plex",
    "Read {n} file and Plex",
    "Artist names, below the heading of the result.",
    plural="Read {n} files and Plex",
    fields={"n": "number"},
)
ARTIST_NAMES_PLEX_ERROR = Message(
    "tools.artist_names.plex_error",
    "Plex could not be read",
    "Artist names, below the heading of the result.",
)
ARTIST_NAMES_STEP_FILES = Message(
    "tools.artist_names.step_files",
    "Reading your files…",
    "Artist names, what the running check does.",
)
ARTIST_NAMES_STEP_PLEX = Message(
    "tools.artist_names.step_plex",
    "Reading Plex's artists…",
    "Artist names, what the running check does.",
)
ARTIST_NAMES_STEP_MUSICBRAINZ = Message(
    "tools.artist_names.step_musicbrainz",
    "Reading MusicBrainz names…",
    "Artist names, what the running check does.",
)
ARTIST_NAMES_STEP_COMPARE = Message(
    "tools.artist_names.step_compare",
    "Comparing the spellings…",
    "Artist names, what the running check does.",
)
ARTIST_NAMES_WAIT = Message(
    "tools.artist_names.wait",
    "Choose a spelling",
    "Artist names, why an artist waits for a choice.",
)
ARTIST_NAMES_WAIT_PLEX = Message(
    "tools.artist_names.wait_plex",
    "Plex knows more than one",
    "Artist names, why an artist waits for a choice: Plex matches the name to several artists.",
)
ARTIST_NAMES_WAIT_MUSICBRAINZ = Message(
    "tools.artist_names.wait_musicbrainz",
    "MusicBrainz differs",
    "Artist names, why an artist waits for a choice: MusicBrainz uses another name.",
)
ARTIST_NAMES_WAIT_ALIAS = Message(
    "tools.artist_names.wait_alias",
    "Same artist?",
    "Artist names, why an artist waits for a choice: an alias, a typo or an accent.",
)
ARTIST_NAMES_LEFT_SEPARATE = Message(
    "tools.artist_names.left_separate",
    "Different artists",
    "Artist names, why an artist is left out.",
)
ARTIST_NAMES_LEFT_ALIAS = Message(
    "tools.artist_names.left_alias",
    "Alias or typo",
    "Artist names, why an artist is left out: the check box for aliases is off.",
)
ARTIST_NAMES_LEFT_NOTHING = Message(
    "tools.artist_names.left_nothing",
    "Files already agree",
    "Artist names, why an artist is left out: every file has the same spelling.",
)
ARTIST_NAMES_MORE = Message(
    "tools.artist_names.more",
    "+{n} more",
    "Artist names, after the first spellings of a row; the detail pane lists the rest.",
    fields={"n": "number"},
)
ARTIST_NAMES_SPELLING_FILES = Message(
    "tools.artist_names.spelling_files",
    "{name} · {n} file",
    "Artist names, a spelling and how many files have it.",
    plural="{name} · {n} files",
    fields={"name": "text", "n": "number"},
)
ARTIST_NAMES_SPOKEN = Message(
    "tools.artist_names.spoken",
    "{spelling} is used",
    "Artist names, spoken text of a row. {spelling} is a name with its number of files.",
    fields={"spelling": "text"},
)
ARTIST_NAMES_USE_TIP = Message(
    "tools.artist_names.use_tip", "Click to use this spelling.", "Artist names, tip of a spelling."
)
ARTIST_NAMES_STAND_IN = Message(
    "tools.artist_names.stand_in",
    "Has stand-in characters, so it can't be used.",
    "Artist names, tip of a spelling with look-alike characters, such as a full-width slash.",
)
ARTIST_NAMES_OTHER_NAME = Message(
    "tools.artist_names.other_name",
    "Another name of {artist}, not a spelling of it, so it can't be used.",
    "Artist names, tip of a spelling, such as “98 Degrees” of the artist “98°”.",
    fields={"artist": "text"},
)
ARTIST_NAMES_PANE_CHANGES = Message(
    "tools.artist_names.pane_changes",
    "{n} file changes",
    "Artist names, detail pane.",
    plural="{n} files change",
    fields={"n": "number"},
)
ARTIST_NAMES_SPELLINGS = Message(
    "tools.artist_names.spellings",
    "Spellings",
    "Artist names, heading in the detail pane, above every spelling.",
)
ARTIST_NAMES_TYPE = Message(
    "tools.artist_names.type", "Type another spelling…", "Artist names, button in the detail pane."
)
ARTIST_NAMES_TYPE_TIP = Message(
    "tools.artist_names.type_tip",
    "Use a spelling that none of your files has yet.",
    "Artist names, tip of the button “Type another spelling…”.",
)
ARTIST_NAMES_TYPE_REFUSED = Message(
    "tools.artist_names.type_refused",
    "“{name}” is another name, not a spelling of {artist}. Only capitals, spaces, "
    "punctuation, “The” and “&” can differ.",
    "Artist names, the typed spelling can't be used.",
    fields={"name": "text", "artist": "text"},
)
ARTIST_NAMES_TYPE_STAND_IN = Message(
    "tools.artist_names.type_stand_in",
    "“{name}” has stand-in characters. Type the real ones.",
    "Artist names, the typed spelling can't be used.",
    fields={"name": "text"},
)
ARTIST_NAMES_IN_PLEX = Message(
    "tools.artist_names.in_plex", "In Plex", "Artist names, name of a fact in the detail pane."
)
ARTIST_NAMES_PLEX_MERGE = Message(
    "tools.artist_names.plex_merge",
    "{names}. After the files are written they merge into one.",
    "Artist names, detail pane, the artists Plex lists.",
    fields={"names": "text"},
)
ARTIST_NAMES_PLEX_APART = Message(
    "tools.artist_names.plex_apart",
    "{names}. They stay apart, because “Merge the artists in Plex too” is off.",
    "Artist names, detail pane, the artists Plex lists.",
    fields={"names": "text"},
)
ARTIST_NAMES_FEATURED = Message(
    "tools.artist_names.featured",
    "Featured",
    "Artist names, name of a change in the detail pane: a name such as “A feat. B”.",
)
ARTIST_NAMES_ALIAS_CHANGE = Message(
    "tools.artist_names.alias_change",
    "Alias or typo",
    "Artist names, name of a change in the detail pane.",
)
ARTIST_NAMES_MORE_CHANGES = Message(
    "tools.artist_names.more_changes",
    "and {n} more",
    "Artist names, detail pane, after the first changes.",
    fields={"n": "number"},
)
ARTIST_NAMES_WHY_PLEX = Message(
    "tools.artist_names.why_plex",
    "Plex uses this spelling.",
    "Artist names, detail pane, why this spelling.",
)
ARTIST_NAMES_WHY_MUSICBRAINZ = Message(
    "tools.artist_names.why_musicbrainz",
    "MusicBrainz uses this spelling.",
    "Artist names, detail pane, why this spelling.",
)
ARTIST_NAMES_WHY_MOST = Message(
    "tools.artist_names.why_most",
    "Most of your files use this spelling.",
    "Artist names, detail pane, why this spelling.",
)
ARTIST_NAMES_WHY_ALPHABET = Message(
    "tools.artist_names.why_alphabet",
    "MusicBrainz lists this name in your alphabet.",
    "Artist names, detail pane, why this spelling.",
)
ARTIST_NAMES_WHY_YOU = Message(
    "tools.artist_names.why_you",
    "You chose this spelling.",
    "Artist names, detail pane, why this spelling.",
)
ARTIST_NAMES_WHY_YOU_FIRST = Message(
    "tools.artist_names.why_you_first",
    "Your choice. The preferred spelling is “{name}”.",
    "Artist names, detail pane, why this spelling: the person chose another one than the "
    "preferred spellings in the settings give.",
    fields={"name": "text"},
)
ARTIST_NAMES_WHY_PREFERRED = Message(
    "tools.artist_names.why_preferred",
    "This is the preferred spelling from your settings.",
    "Artist names, detail pane, why this spelling.",
)
ARTIST_NAMES_WHY_SEVERAL = Message(
    "tools.artist_names.why_several",
    "Plex matches this name to more than one artist. Choose the spelling to use, or "
    "leave the artist unticked.",
    "Artist names, detail pane, why a choice is needed.",
)
ARTIST_NAMES_WHY_OTHER_NAME = Message(
    "tools.artist_names.why_other_name",
    "MusicBrainz uses another name for this artist. Choose the spelling to use.",
    "Artist names, detail pane, why a choice is needed.",
)
ARTIST_NAMES_WHY_CHOOSE = Message(
    "tools.artist_names.why_choose",
    "Choose the spelling to use.",
    "Artist names, detail pane, why a choice is needed.",
)
ARTIST_NAMES_WHY_ALIAS = Message(
    "tools.artist_names.why_alias",
    "An alias, a typo or an accent can be another artist. Tick it only when it is the same one.",
    "Artist names, detail pane, why a choice is needed.",
)
ARTIST_NAMES_WHY_ALIAS_OFF = Message(
    "tools.artist_names.why_alias_off",
    "The spellings differ by an alias, a typo or an accent. Turn on “Also aliases, "
    "typos and accents” to choose here.",
    "Artist names, detail pane, why the artist is left out.",
)
ARTIST_NAMES_WHY_SEPARATE = Message(
    "tools.artist_names.why_separate",
    "Plex or MusicBrainz lists these as different artists, so BeatNeat keeps them apart.",
    "Artist names, detail pane, why the artist is left out.",
)
ARTIST_NAMES_WHY_NOTHING = Message(
    "tools.artist_names.why_nothing",
    "Your files use one spelling. Nothing in them changes.",
    "Artist names, detail pane, why the artist is left out.",
)
ARTIST_NAMES_WHY_ONLY_PLEX = Message(
    "tools.artist_names.why_only_plex",
    "Your files use this spelling. Plex still lists the artist more than once, so only Plex "
    "changes.",
    "Artist names, detail pane, an artist whose duplicates in Plex are merged; no file changes.",
)
ARTIST_NAMES_WHY_PLEX_OFF = Message(
    "tools.artist_names.why_plex_off",
    "Your files use one spelling, but Plex lists the artist more than once. Turn on “Merge the "
    "artists in Plex too” to merge them.",
    "Artist names, detail pane, why the artist is left out. The quoted words are a check box.",
)
ARTIST_NAMES_WHY_HELD = Message(
    "tools.artist_names.why_held",
    "The last write did not finish this artist. Check again to see what is left.",
    "Artist names, detail pane, why the artist is left out after a write.",
)
ARTIST_NAMES_NAME_STAYS = Message(
    "tools.artist_names.name_stays",
    "{n} song keeps this name. Show in Library lists it.",
    "Artist names, detail pane, a name in another alphabet that stays.",
    plural="{n} songs keep this name. Show in Library lists them.",
    fields={"n": "number"},
)
ARTIST_NAMES_MERGES = Message(
    "tools.artist_names.merges",
    "merges in Plex",
    "Artist names, in a row after who chose the spelling: the write merges artists in Plex.",
)
ARTIST_NAMES_MERGE_WAITS = Message(
    "tools.artist_names.merge_waits",
    "BeatNeat can't undo a merge in Plex, so this artist waits for your tick.",
    "Artist names, detail pane.",
)
ARTIST_NAMES_NO_BACKUP_WAITS = Message(
    "tools.artist_names.no_backup_waits",
    "With your backup setting this can't be undone, so this artist waits for your tick.",
    "Artist names, detail pane.",
)
ARTIST_NAMES_NEXT = Message(
    "tools.artist_names.next",
    "Only the artist and album artist tags change. A file name that holds the artist changes too.",
    "Artist names, detail pane, what comes next.",
)
ARTIST_NAMES_KEPT = Message(
    "tools.artist_names.kept",
    "Your choice is saved when you apply.",
    "Artist names, detail pane, after a click on a spelling.",
)
ARTIST_NAMES_ORIGINAL = Message(
    "tools.artist_names.original",
    "Original name",
    "Artist names, folded detail: the name before it was written in the person's alphabet.",
)
ARTIST_NAMES_ARTIST_PAGE = Message(
    "tools.artist_names.artist_page",
    "MusicBrainz page",
    "Artist names, folded detail: a web address.",
)
ARTIST_NAMES_ARTIST_ID = Message(
    "tools.artist_names.artist_id", "MusicBrainz artist ID", "Artist names, folded detail."
)
ARTIST_NAMES_APPLY = Message(
    "tools.artist_names.apply",
    "Unify {n} artist…",
    "Artist names, the button that plans the change and asks for the confirmation.",
    plural="Unify {n} artists…",
    fields={"n": "number"},
)
ARTIST_NAMES_CONFIRM = Message(
    "tools.artist_names.confirm",
    "The artist and album artist tags change in {n} file.",
    "Artist names, confirmation.",
    plural="The artist and album artist tags change in {n} files.",
    fields={"n": "number"},
)
ARTIST_NAMES_CONFIRM_RENAMED = Message(
    "tools.artist_names.confirm_renamed",
    "{n} of them gets a new name from your template.",
    "Artist names, confirmation, after the number of files.",
    plural="{n} of them get a new name from your template.",
    fields={"n": "number"},
)
ARTIST_NAMES_CONFIRM_MERGE = Message(
    "tools.artist_names.confirm_merge",
    "Then Plex merges {n} duplicate artist with {songs}. BeatNeat can't undo a Plex merge.",
    "Artist names, confirmation. {songs}: such as “14 songs”.",
    plural="Then Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge.",
    fields={"n": "number", "songs": "text"},
)
ARTIST_NAMES_MERGE_TITLE = Message(
    "tools.artist_names.merge_title",
    "Merge {n} artist in Plex",
    "Artist names, title and button of the confirmation when no file changes.",
    plural="Merge {n} artists in Plex",
    fields={"n": "number"},
)
ARTIST_NAMES_CONFIRM_ONLY_PLEX = Message(
    "tools.artist_names.confirm_only_plex",
    "No file is written, because your files already agree. Plex merges {n} duplicate artist with "
    "{songs}. BeatNeat can't undo a Plex merge.",
    "Artist names, confirmation when no file changes. {songs}: such as “14 songs”.",
    plural="No file is written, because your files already agree. Plex merges {n} duplicate "
    "artists with {songs}. BeatNeat can't undo a Plex merge.",
    fields={"n": "number", "songs": "text"},
)
ARTIST_NAMES_STEP_MERGE = Message(
    "tools.artist_names.step_merge",
    "Merge the duplicate artists in Plex. One that changed since is left out.",
    "Artist names, confirmation when no file changes: what is done.",
)
ARTIST_NAMES_SONGS = Message(
    "tools.artist_names.songs",
    "{n} song",
    "Artist names, confirmation: how many songs Plex lists for an artist.",
    plural="{n} songs",
    fields={"n": "number"},
)
ARTIST_NAMES_PLEX_SONGS = Message(
    "tools.artist_names.plex_songs",
    "{name} · {songs}",
    "Artist names, confirmation: an artist in Plex that joins another one, such as "
    "“AC-DC · 14 songs”.",
    fields={"name": "text", "songs": "text"},
)
ARTIST_NAMES_CONFIRM_ALBUMS = Message(
    "tools.artist_names.confirm_albums",
    "Plex can split an album while the names change. BeatNeat then joins its new parts again, "
    "which has no Undo.",
    "Artist names, confirmation. The list below names the albums.",
)
ARTIST_NAMES_FIELD_ALBUM = Message(
    "tools.artist_names.field_album",
    "Album in Plex",
    "Artist names, confirmation: what a row of the list is about.",
)
ARTIST_NAMES_ALBUM_SPLIT = Message(
    "tools.artist_names.album_split",
    "“{name}”, if Plex splits it",
    "Artist names, confirmation: an album in Plex, before.",
    fields={"name": "text"},
)
ARTIST_NAMES_ALBUM_JOINED = Message(
    "tools.artist_names.album_joined",
    "Its new parts are joined again (no Undo)",
    "Artist names, confirmation: an album in Plex that was split, after.",
)
ARTIST_NAMES_NOT_JOINED = Message(
    "tools.artist_names.not_joined",
    "Not merged in Plex: “{name}”. {reason}",
    "Artist names, confirmation or result: an artist in Plex that stays as it is.",
    fields={"name": "text", "reason": "text"},
)
ARTIST_NAMES_NO_KEPT = Message(
    "tools.artist_names.no_kept",
    "Plex has no artist with this spelling yet, so nothing joins it in this run. "
    "Check again afterwards.",
    "Artist names, why an artist in Plex is not merged.",
)
ARTIST_NAMES_NEW_IN_PLEX = Message(
    "tools.artist_names.new_in_plex",
    "It wasn't in the question you confirmed. Check again to merge it.",
    "Artist names, why an artist in Plex was not merged.",
)
ARTIST_NAMES_PLEX_MOVED = Message(
    "tools.artist_names.plex_moved",
    "It changed in Plex after the question. Check again to merge it.",
    "Artist names, why an artist in Plex was not merged.",
)
ARTIST_NAMES_KEPT_MOVED = Message(
    "tools.artist_names.kept_moved",
    "The artist that Plex keeps changed after the question. Check again to merge it.",
    "Artist names, why an artist in Plex was not merged.",
)
ARTIST_NAMES_AND_MORE = Message(
    "tools.artist_names.and_more",
    "And {n} more. “Show every step” lists them.",
    "Artist names, after the first lines of a list. “Show every step” is a button.",
    fields={"n": "number"},
)
ARTIST_NAMES_FEWER = Message(
    "tools.artist_names.fewer",
    "Fewer files change than this check showed: {names}.",
    "Artist names, confirmation. {names}: such as “Mara Quill (3 of 5), Ada Fern (0 of 2)”.",
    fields={"names": "text"},
)
ARTIST_NAMES_FEWER_OF = Message(
    "tools.artist_names.fewer_of",
    "{name} ({n} of {total})",
    "Artist names, confirmation: how many of an artist's files change now.",
    fields={"name": "text", "n": "number", "total": "number"},
)
ARTIST_NAMES_JOINS = Message(
    "tools.artist_names.joins",
    "You ticked both artists, so these files take the second name: {names}.",
    "Artist names, confirmation. {names}: such as “Zoe Marl → Zoé Marl”.",
    fields={"names": "text"},
)
ARTIST_NAMES_NOTHING_LEFT = Message(
    "tools.artist_names.nothing_left",
    "Nothing was written: {n} file can't be changed now. “Show every step” says why.",
    "Artist names, result. “Show every step” is a button.",
    plural="Nothing was written: {n} files can't be changed now. “Show every step” says why.",
    fields={"n": "number"},
)
ARTIST_NAMES_NO_FILE = Message(
    "tools.artist_names.no_file",
    "No file needs a change. To merge artists in Plex, open “Plex artist items” in Tools.",
    "Artist names, result.",
)
ARTIST_NAMES_CONFIRM_KEPT = Message(
    "tools.artist_names.confirm_kept",
    "Your spelling for {n} artist is saved as your choice, also when you cancel here.",
    "Artist names, confirmation.",
    plural="Your spellings for {n} artists are saved as your choice, also when you cancel here.",
    fields={"n": "number"},
)
ARTIST_NAMES_MERGE_STAYS = Message(
    "tools.artist_names.merge_stays",
    "Undo puts your files back. BeatNeat can't undo a merge in Plex.",
    "Artist names, confirmation: what can be undone.",
)
ARTIST_NAMES_LEFT_CHANGED = Message(
    "tools.artist_names.left_changed",
    "{n} artist changed since this check and is left out. Check again to see it.",
    "Artist names, confirmation, or the result when nothing else is left to write.",
    plural="{n} artists changed since this check and are left out. Check again to see them.",
    fields={"n": "number"},
)
ARTIST_NAMES_LEFT_UNREAD = Message(
    "tools.artist_names.left_unread",
    "The check got no answer from Plex, so {n} artist is left out. Check again.",
    "Artist names, confirmation, or the result when nothing else is left to write.",
    plural="The check got no answer from Plex, so {n} artists are left out. Check again.",
    fields={"n": "number"},
)
ARTIST_NAMES_FIELD_PLEX = Message(
    "tools.artist_names.field_plex",
    "Artist in Plex",
    "Artist names, confirmation, beside an artist that Plex merges into another.",
)
ARTIST_NAMES_FIELD_ARTIST = Message(
    "tools.artist_names.field_artist", "Artist", "Artist names, confirmation, name of a tag."
)
ARTIST_NAMES_FIELD_ALBUM_ARTIST = Message(
    "tools.artist_names.field_album_artist",
    "Album artist",
    "Artist names, confirmation, name of a tag.",
)
ARTIST_NAMES_ROW_CHANGED = Message(
    "tools.artist_names.row_changed",
    "This artist changed since the check, so the write left it out. Check again to see it.",
    "Artist names, detail pane after a write.",
)
ARTIST_NAMES_ROW_UNREAD = Message(
    "tools.artist_names.row_unread",
    "The check got no answer from Plex, so the write left this artist out. Check again.",
    "Artist names, detail pane after a write.",
)
ARTIST_NAMES_ROW_PART = Message(
    "tools.artist_names.row_part",
    "The write took {n} of {total} files.",
    "Artist names, detail pane after a write.",
    fields={"n": "number", "total": "number"},
)
ARTIST_NAMES_LEFT_FILES = Message(
    "tools.artist_names.left_files",
    "{n} more file follows after the next check.",
    "Artist names, confirmation: one write holds a limited number of files.",
    plural="{n} more files follow after the next check.",
    fields={"n": "number"},
)
ARTIST_NAMES_DONE = Message(
    "tools.artist_names.done",
    "Unified {n} file.",
    "Artist names, after the write.",
    plural="Unified {n} files.",
    fields={"n": "number"},
)
ARTIST_NAMES_DONE_RENAMED = Message(
    "tools.artist_names.done_renamed",
    "Renamed {n} file.",
    "Artist names, after the write, after the number of unified files.",
    plural="Renamed {n} files.",
    fields={"n": "number"},
)
ARTIST_NAMES_DONE_PLEX = Message(
    "tools.artist_names.done_plex",
    "Plex merged {n} artist.",
    "Artist names, after the write.",
    plural="Plex merged {n} artists.",
    fields={"n": "number"},
)
ARTIST_NAMES_DONE_ONLY_PLEX = Message(
    "tools.artist_names.done_only_plex",
    "Plex merged {n} artist. No file was written.",
    "Artist names, after a run that changes only Plex. The number can be 0.",
    plural="Plex merged {n} artists. No file was written.",
    fields={"n": "number"},
)
ARTIST_NAMES_FAILED = Message(
    "tools.artist_names.failed",
    "{n} file could not be written. Activity shows why.",
    "Artist names, after the write.",
    plural="{n} files could not be written. Activity shows why.",
    fields={"n": "number"},
)
TOOL_SERVER_RUN_CANCELLED = Message(
    "tools.server.run_cancelled",
    "This was cancelled in Activity before it finished. Activity shows what was done.",
    "A tool's page: the plan or the Undo that the background server ran was cancelled.",
)
ARTIST_NAMES_PLEX_SILENT = Message(
    "tools.artist_names.plex_silent",
    "Plex did not answer, so no artist was merged there.",
    "Artist names, after the write.",
)
ARTIST_NAMES_PLEX_BEHIND = Message(
    "tools.artist_names.plex_behind",
    "Plex did not take over everything. “Show every step” says what.",
    "Artist names, after the write: the files are written, but a step in Plex did not end well.",
)
ARTIST_NAMES_MERGED_STILL = Message(
    "tools.artist_names.merged_still",
    "The artists stay merged in Plex.",
    "Artist names, after restoring files from a write that also merged artists.",
)
ARTIST_NAMES_UNDONE = Message(
    "tools.artist_names.undone",
    "Undo restored {n} file.",
    "Artist names, after Undo.",
    plural="Undo restored {n} files.",
    fields={"n": "number"},
)
ARTIST_NAMES_SAVED = Message(
    "tools.artist_names.saved",
    "“{name}” is the spelling to use. Nothing was written.",
    "Artist names, after a choice was saved.",
    fields={"name": "text"},
)
ARTIST_NAMES_REMOVE = Message(
    "tools.artist_names.remove", "Remove my choice", "Artist names, More menu."
)
ARTIST_NAMES_REMOVE_TIP = Message(
    "tools.artist_names.remove_tip",
    "BeatNeat chooses the spelling of the selected artist again. No file changes.",
    "Artist names, tip in the More menu.",
)
ARTIST_NAMES_REMOVING = Message(
    "tools.artist_names.removing", "Removing your choice…", "Artist names, progress."
)
ARTIST_NAMES_REMOVED = Message(
    "tools.artist_names.removed",
    "Removed your choice for {name}. Nothing was written.",
    "Artist names, after a choice was removed.",
    fields={"name": "text"},
)
ARTIST_NAMES_CHOICES = Message(
    "tools.artist_names.choices", "Show my choices", "Artist names, More menu."
)
ARTIST_NAMES_CHOICES_TIP = Message(
    "tools.artist_names.choices_tip",
    "Lists every spelling you chose.",
    "Artist names, tip in the More menu.",
)
ARTIST_NAMES_CHOICES_READING = Message(
    "tools.artist_names.choices_reading", "Reading your choices…", "Artist names, progress."
)
ARTIST_NAMES_CHOICES_DONE = Message(
    "tools.artist_names.choices_done",
    "You chose {n} spelling. The list is below.",
    "Artist names, after “Show my choices”.",
    plural="You chose {n} spellings. The list is below.",
    fields={"n": "number"},
)
ARTIST_NAMES_JOURNAL_TIP = Message(
    "tools.artist_names.journal_tip",
    "Lists the newest writes, Plex merges and choices.",
    "Artist names, tip in the More menu.",
)
ARTIST_NAMES_NOTHING_TO_DO = Message(
    "tools.artist_names.nothing_to_do",
    "Nothing to do.",
    "Artist names, an action had nothing to do.",
)

# Release IDs -------------------------------------------------------------------------------------

RELEASE_IDS_SUBTITLE = Message(
    "tools.release_ids.subtitle",
    "Album IDs an older write left behind",
    "Release IDs, the line below the title.",
)
RELEASE_IDS_START = Message(
    "tools.release_ids.start",
    "Check reads the files BeatNeat wrote and finds album IDs that a write left behind. Nothing "
    "is written.",
    "Release IDs, before the first check.",
)
RELEASE_IDS_LOOK_IN = Message(
    "tools.release_ids.look_in", "Look in", "Release IDs, caption of the folder field."
)
RELEASE_IDS_LOOK_IN_HINT = Message(
    "tools.release_ids.look_in_hint",
    "Every file BeatNeat wrote",
    "Release IDs, in the empty folder field: without a folder the check covers all of them.",
)
RELEASE_IDS_LOOK_IN_TIP = Message(
    "tools.release_ids.look_in_tip",
    "Checks only the files in this folder and its subfolders.",
    "Release IDs, tip of the folder field.",
)
RELEASE_IDS_UNEXPLAINED = Message(
    "tools.release_ids.unexplained",
    "Also remove IDs that nothing explains",
    "Release IDs, check box.",
)
RELEASE_IDS_UNEXPLAINED_TIP = Message(
    "tools.release_ids.unexplained_tip",
    "Lets you tick the files whose album IDs match no album BeatNeat knows.",
    "Release IDs, tip of the check box.",
)
RELEASE_IDS_SHOW = Message(
    "tools.release_ids.show", "Show", "Release IDs, spoken name of the filter chips."
)
RELEASE_IDS_REPAIR = Message(
    "tools.release_ids.repair", "To repair", "Release IDs, filter chip with a count."
)
RELEASE_IDS_NOTHING = Message(
    "tools.release_ids.nothing",
    "Nothing explains them",
    "Release IDs, filter chip with a count: files whose album IDs match no known album.",
)
RELEASE_IDS_CHANGED = Message(
    "tools.release_ids.changed",
    "Changed since the write",
    "Release IDs, filter chip with a count.",
)
RELEASE_IDS_UNREADABLE = Message(
    "tools.release_ids.unreadable", "Can't be read", "Release IDs, filter chip with a count."
)
RELEASE_IDS_RIGHT = Message(
    "tools.release_ids.right", "Already right", "Release IDs, filter chip with a count."
)
RELEASE_IDS_FILE = Message("tools.release_ids.file", "File", "Release IDs, column.")
RELEASE_IDS_ALBUM = Message("tools.release_ids.album", "Album", "Release IDs, column.")
RELEASE_IDS_CHANGES = Message("tools.release_ids.changes", "What changes", "Release IDs, column.")
RELEASE_IDS_TO_ALBUM = Message(
    "tools.release_ids.to_album",
    "Album IDs → {album}",
    "Release IDs, what a repair changes: the file gets the IDs of this album.",
    fields={"album": "text"},
)
RELEASE_IDS_REMOVES = Message(
    "tools.release_ids.removes", "Removes old album IDs", "Release IDs, what a repair changes."
)
RELEASE_IDS_NO_CHANGE = Message(
    "tools.release_ids.no_change", "Nothing to change", "Release IDs, a file that is right."
)
RELEASE_IDS_FOUND = Message(
    "tools.release_ids.found",
    "{n} file can be repaired",
    "Release IDs, heading of the result.",
    plural="{n} files can be repaired",
    fields={"n": "number"},
)
RELEASE_IDS_NONE = Message(
    "tools.release_ids.none", "Every album ID is right", "Release IDs, heading of the result."
)
RELEASE_IDS_NONE_YET = Message(
    "tools.release_ids.none_yet",
    "Nothing found so far",
    "Heading of a check that stopped before its last file and found nothing.",
)
RELEASE_IDS_READ = Message(
    "tools.release_ids.read",
    "Read the {n} file BeatNeat wrote. Nothing was written.",
    "Release IDs, below the heading of the result.",
    plural="Read all {n} files BeatNeat wrote. Nothing was written.",
    fields={"n": "number"},
)
RELEASE_IDS_READ_FOLDER = Message(
    "tools.release_ids.read_folder",
    "Read the {n} file BeatNeat wrote in this folder. Nothing was written.",
    "Release IDs, below the heading of the result.",
    plural="Read all {n} files BeatNeat wrote in this folder. Nothing was written.",
    fields={"n": "number"},
)
RELEASE_IDS_READ_PART = Message(
    "tools.release_ids.read_part",
    "Read {read} of the {n} file BeatNeat wrote. Nothing was written.",
    "Release IDs, Credits and Copied comments, below the heading of the result: the other files "
    "could not be read.",
    plural="Read {read} of the {n} files BeatNeat wrote. Nothing was written.",
    fields={"read": "number", "n": "number"},
)
RELEASE_IDS_READ_PART_FOLDER = Message(
    "tools.release_ids.read_part_folder",
    "Read {read} of the {n} file BeatNeat wrote in this folder. Nothing was written.",
    "Release IDs, Credits and Copied comments, below the heading of the result: the other files "
    "could not be read.",
    plural="Read {read} of the {n} files BeatNeat wrote in this folder. Nothing was written.",
    fields={"read": "number", "n": "number"},
)
# What takes an "all is right" away, in the headings of Release IDs, Credits, Copied comments and
# Files named as another format. The words every page shares are in ``ui/tool_left_open.py``.
_LEFT_OPEN = (
    "Heading of a tool's results: files that got no answer or can't be put right, by reason. "
    "Several stand side by side: 2 could not be read · 3 changed since the write."
)
TAGS_CHECKED_REST = Message(
    "tools.tags.checked_rest",
    "Nothing to change in the {n} file checked. {rest}.",
    "Heading of a tool's results when nothing can be changed but some files are left open. {rest} "
    "names them: 2 could not be read · 3 changed since the write.",
    plural="Nothing to change in the {n} files checked. {rest}.",
    fields={"n": "number", "rest": "text"},
)
TAGS_NOT_AT_SCAN = Message(
    "tools.tags.not_at_scan",
    "{n} was not there at the last scan",
    _LEFT_OPEN,
    plural="{n} were not there at the last scan",
    fields={"n": "number"},
)
TAGS_GONE = Message(
    "tools.tags.gone",
    "{n} file is no longer there.",
    "Small line under the heading of a tool's results: files that somebody deleted or moved, so "
    "nobody has to do anything about them.",
    plural="{n} files are no longer there.",
    fields={"n": "number"},
)
TAGS_NO_PROOF = Message(
    "tools.tags.no_proof",
    "{n} has nothing left to compare with",
    _LEFT_OPEN,
    plural="{n} have nothing left to compare with",
    fields={"n": "number"},
)
TAGS_UNEXPLAINED = Message(
    "tools.tags.unexplained",
    "{n} has IDs that nothing explains",
    _LEFT_OPEN,
    plural="{n} have IDs that nothing explains",
    fields={"n": "number"},
)
TAGS_UNRECOGNIZED = Message(
    "tools.tags.unrecognized",
    "{n} has a format BeatNeat doesn't know",
    _LEFT_OPEN,
    plural="{n} have a format BeatNeat doesn't know",
    fields={"n": "number"},
)
TAGS_LEFT_NOT_AT_SCAN = Message(
    "tools.tags.left_not_at_scan",
    "Not there at the last scan",
    "Badge of a file that a check left out.",
)
TAGS_LEFT_SCAN_FAILED = Message(
    "tools.tags.left_scan_failed",
    "Failed at the last scan",
    "Badge of a file that a check left out.",
)
TAGS_LEFT_UNRECOGNIZED = Message(
    "tools.tags.left_unrecognized",
    "Format not known",
    "Files named as another format, badge of a file that was read but is of no known format.",
)
TAGS_WHY_NOT_AT_SCAN = Message(
    "tools.tags.why_not_at_scan",
    "The last scan did not find this file, so it was not read. Connect its drive, scan its folder, "
    "then check again.",
    "Why a check left a file out.",
)
TAGS_WHY_SCAN_FAILED = Message(
    "tools.tags.why_scan_failed",
    "The last scan could not read this file, so this check left it out. Scan its folder, then "
    "check again.",
    "Why a check left a file out.",
)
TAGS_WHY_UNRECOGNIZED = Message(
    "tools.tags.why_unrecognized",
    "This file does not start like any format BeatNeat knows. It can be damaged.",
    "Files named as another format, why BeatNeat can't say whether the extension is right.",
)
TAGS_NO_FILES = Message(
    "tools.tags.no_files",
    "BeatNeat wrote no file here",
    "Release IDs, Credits and Copied comments, heading of the result: the checked folder, or the "
    "whole Library, holds no file that BeatNeat wrote.",
)
TAGS_NO_SELECTED_WRITES = Message(
    "tools.tags.no_selected_writes",
    "BeatNeat has no record of writing any file in this selection.",
    "Release IDs, Credits and Copied comments, no earlier writes for the selection.",
)
TAGS_NOT_WRITTEN = Message(
    "tools.tags.not_written",
    "Not written by BeatNeat",
    "Release IDs and Credits, in the list beside a file of the chosen folder. These tools check "
    "only files that BeatNeat wrote.",
)
TAGS_N_NOT_WRITTEN = Message(
    "tools.tags.n_not_written",
    "{n} not written by BeatNeat",
    "Release IDs and Credits, last part of the heading. Example: 12 files checked: 2 to repair, 7 "
    "are right, 3 not written by BeatNeat.",
    plural="{n} not written by BeatNeat",
    fields={"n": "number"},
)
TAGS_WHY_NOT_WRITTEN = Message(
    "tools.tags.why_not_written",
    "BeatNeat never wrote this file, so there is nothing to put right here.",
    "Release IDs and Credits, detail pane of such a file.",
)
TAGS_PARTS_BACKUP = Message(
    "tools.tags.parts_backup",
    "Keep full file backups in Settings so you can undo this repair.",
    "A repair in several parts needs a backup of every file.",
)
TAGS_PARTS_SUMMARY = Message(
    "tools.tags.parts_summary",
    "BeatNeat will work in parts and check a backup of each file first. "
    "Undo here puts all the parts back. In Activity, undo each part separately.",
    "The page keeps all the receipts together until closed.",
)
TAGS_PARTS_DONE = Message(
    "tools.tags.parts_done",
    "Changed {n} of {total} files.",
    "Total changed by a repair in several parts.",
    fields={"n": "number", "total": "number"},
)
TAGS_UNDO_PARTLY = Message(
    "tools.tags.undo_partly",
    "Undo restored {n} file. The other files stay repaired: {why}",
    "Result of an Undo that stopped before its last file. {why} is a sentence.",
    plural="Undo restored {n} files. The other files stay repaired: {why}",
    fields={"n": "number", "why": "text"},
)
TAGS_UNDO_STOPPED = Message(
    "tools.tags.undo_stopped",
    "Undo stopped before them.",
    "Stands for {why} in tools.tags.undo_partly when no reason is known.",
)
RELEASE_IDS_APPLY = Message(
    "tools.release_ids.apply",
    "Repair {n} file…",
    "Release IDs, the button that plans the repair and asks for the confirmation.",
    plural="Repair {n} files…",
    fields={"n": "number"},
)
RELEASE_IDS_CONFIRM = Message(
    "tools.release_ids.confirm",
    "In {n} file, only the album IDs and their details change, such as the album type.",
    "Release IDs, first sentence of the confirmation.",
    plural="In {n} files, only the album IDs and their details change, such as the album type.",
    fields={"n": "number"},
)
RELEASE_IDS_DONE = Message(
    "tools.release_ids.done",
    "Repaired {n} file.",
    "Release IDs, result.",
    plural="Repaired {n} files.",
    fields={"n": "number"},
)
RELEASE_IDS_DONE_PLEX = Message(
    "tools.release_ids.done_plex",
    "Plex: {n} duplicate album can now be merged.",
    "Release IDs, result.",
    plural="Plex: {n} duplicate albums can now be merged.",
    fields={"n": "number"},
)
RELEASE_IDS_OPEN_DUPLICATES = Message(
    "tools.release_ids.open_duplicates",
    "Open Duplicate albums",
    "Release IDs, button after a repair. Duplicate albums is a tool.",
)
RELEASE_IDS_FAILED = Message(
    "tools.release_ids.failed",
    "{n} file failed and was left unchanged.",
    "Release IDs, result.",
    plural="{n} files failed and were left unchanged.",
    fields={"n": "number"},
)
TOOL_FILES_IN_DOUBT = Message(
    "tools.files_in_doubt",
    "{n} file may have changed and could not be put back. Look in Activity.",
    "Result of a repair that broke off in a file: what is in it now is not certain. Activity is a "
    "part of the app and repairs it from the backup.",
    plural="{n} files may have changed and could not be put back. Look in Activity.",
    fields={"n": "number"},
)
RELEASE_IDS_NOT_WRITTEN = Message(
    "tools.release_ids.not_written",
    "{n} file was not written and stays as it was.",
    "Release IDs, Credits and Copied comments, result: the write ended before this file.",
    plural="{n} files were not written and stay as they were.",
    fields={"n": "number"},
)
RELEASE_IDS_NOTHING_WRITTEN = Message(
    "tools.release_ids.nothing_written",
    "Nothing was written.",
    "Release IDs, Credits and Copied comments, result when no file was changed.",
)
RELEASE_IDS_FILE_WHY = Message(
    "tools.release_ids.file_why",
    "{name}: {why}",
    "Release IDs, Credits and Copied comments, result: a file and why it failed.",
    fields={"name": "text", "why": "text"},
)
RELEASE_IDS_OTHER_NOW = Message(
    "tools.release_ids.other_now",
    "{n} file would change in another way than the list shows, so it is left out. Check again.",
    "Tools of files BeatNeat wrote, confirmation: a plan that is not the one the check found.",
    plural="{n} files would change in another way than the list shows, so they are left out. "
    "Check again.",
    fields={"n": "number"},
)
RELEASE_IDS_UNTICKED = Message(
    "tools.release_ids.unticked",
    "Your backup setting keeps no copies, so a repair can't be undone. No file is ticked for you.",
    "Release IDs, Credits and Copied comments, below the heading of the result.",
)
RELEASE_IDS_KEEPS_PATH = Message(
    "tools.release_ids.keeps_path",
    "Each file keeps its path.",
    "Release IDs, Credits and Copied comments, confirmation.",
)
RELEASE_IDS_BACKUP_GOES = Message(
    "tools.release_ids.backup_goes",
    "BeatNeat backs up each file only while it writes.",
    "Release IDs, Credits and Copied comments, confirmation of a repair without Undo.",
)
RELEASE_IDS_NO_UNDO_TICK = Message(
    "tools.release_ids.no_undo_tick",
    "Repair these files without an Undo",
    "Release IDs, Credits and Copied comments, check box the person must tick to go on.",
)
RELEASE_IDS_DONE_NO_UNDO = Message(
    "tools.release_ids.done_no_undo",
    "There is no Undo, because your backup setting keeps no copies.",
    "Release IDs, Credits and Copied comments, second sentence of the result.",
)
RELEASE_IDS_WHY_KEPT = Message(
    "tools.release_ids.why_kept",
    "BeatNeat wrote this file for {album} on {date}, but the file kept the album IDs of {old}. "
    "Plex can list it there.",
    "Release IDs, why a file is listed.",
    fields={"album": "text", "date": "date", "old": "text"},
)
RELEASE_IDS_WHY_OTHER = Message(
    "tools.release_ids.why_other",
    "BeatNeat wrote this file for {album} on {date}, but the file kept the album IDs of another "
    "album. Plex can list it there.",
    "Release IDs, why a file is listed.",
    fields={"album": "text", "date": "date"},
)
RELEASE_IDS_WHY_MISSING = Message(
    "tools.release_ids.why_missing",
    "BeatNeat wrote this file for {album} on {date}, but the file has no album IDs. Plex can "
    "list it apart from its album.",
    "Release IDs, why a file is listed.",
    fields={"album": "text", "date": "date"},
)
RELEASE_IDS_WHY_NOTHING = Message(
    "tools.release_ids.why_nothing",
    "Nothing BeatNeat has saved says which album these IDs belong to. To remove them, turn on "
    "“Also remove IDs that nothing explains” above.",
    "Release IDs, why a file is not repaired.",
)
RELEASE_IDS_WHY_CHOICE = Message(
    "tools.release_ids.why_choice",
    "Nothing BeatNeat has saved says which album these IDs belong to. Tick the file to remove "
    "them.",
    "Release IDs, why a file waits for a choice.",
)
RELEASE_IDS_WHY_CHANGED = Message(
    "tools.release_ids.why_changed",
    "The album of this file changed after BeatNeat wrote it, so it is left alone.",
    "Release IDs, why a file is not repaired.",
)
RELEASE_IDS_WHY_CHANGED_NOW = Message(
    "tools.release_ids.why_changed_now",
    "Another program changed the album or the album artist in this file after the last scan, so it "
    "is left alone. Scan its folder, then check again.",
    "Release IDs, why a file is not repaired.",
)
RELEASE_IDS_CHANGED_NOW = Message(
    "tools.release_ids.changed_now",
    "Changed since the last scan",
    "Release IDs, on a file that is not repaired.",
)
RELEASE_IDS_WHY_UNREADABLE = Message(
    "tools.release_ids.why_unreadable",
    "BeatNeat could not read this file, so it is left alone.",
    "Release IDs, why a file is not repaired.",
)
RELEASE_IDS_WHY_RIGHT = Message(
    "tools.release_ids.why_right",
    "The album IDs fit what BeatNeat wrote.",
    "Release IDs, about a file that is right.",
)
RELEASE_IDS_WHY_ARTIST_ONLY = Message(
    "tools.release_ids.why_artist_only",
    "BeatNeat wrote only the spelling of the artist here, so the album IDs are not its own.",
    "Release IDs, about a file that is right.",
)
RELEASE_IDS_SHARED = Message(
    "tools.release_ids.shared",
    "Files of other albums carry the same album ID.",
    "Release IDs, a second sentence about a file.",
)
RELEASE_IDS_NEXT = Message(
    "tools.release_ids.next",
    "If Plex shows the album twice, merge it afterwards in Tools > Plex > Duplicate albums.",
    "Release IDs, a hint about what comes after the repair.",
)
RELEASE_IDS_OLD_ALBUM = Message(
    "tools.release_ids.old_album",
    "Another album",
    "Release IDs, the album the IDs name now, when its title is not known.",
)
RELEASE_IDS_IDS = Message(
    "tools.release_ids.ids", "Album IDs", "Release IDs, name of a value now and after."
)
RELEASE_IDS_TYPE = Message("tools.release_ids.type", "Album type", "Release IDs, name of a value.")
RELEASE_IDS_STATUS = Message(
    "tools.release_ids.status", "Album status", "Release IDs, name of a value (official, promo)."
)
RELEASE_IDS_COUNTRY = Message(
    "tools.release_ids.country", "Release country", "Release IDs, name of a value."
)
RELEASE_IDS_BARCODE = Message(
    "tools.release_ids.barcode", "Barcode", "Release IDs, name of a value."
)
RELEASE_IDS_CATALOG = Message(
    "tools.release_ids.catalog", "Catalog number", "Release IDs, name of a value."
)
RELEASE_IDS_ID_RELEASE = Message(
    "tools.release_ids.id_release", "MusicBrainz release", "Release IDs, name of an ID."
)
RELEASE_IDS_ID_GROUP = Message(
    "tools.release_ids.id_group", "MusicBrainz release group", "Release IDs, name of an ID."
)
RELEASE_IDS_ID_TRACK = Message(
    "tools.release_ids.id_track", "MusicBrainz release track", "Release IDs, name of an ID."
)
RELEASE_IDS_ID_ALBUM_ARTIST = Message(
    "tools.release_ids.id_album_artist", "MusicBrainz album artist", "Release IDs, name of an ID."
)
RELEASE_IDS_ID_ARTIST = Message(
    "tools.release_ids.id_artist", "MusicBrainz artist", "Release IDs, name of an ID."
)
RELEASE_IDS_ID_RECORDING = Message(
    "tools.release_ids.id_recording", "MusicBrainz recording", "Release IDs, name of an ID."
)
RELEASE_IDS_ID_DISC = Message(
    "tools.release_ids.id_disc", "MusicBrainz disc", "Release IDs, name of an ID."
)
RELEASE_IDS_ID_ASIN = Message(
    "tools.release_ids.id_asin", "Amazon ID", "Release IDs, name of an ID."
)
RELEASE_IDS_OPERATION = Message(
    "tools.release_ids.operation", "Written by", "Release IDs, name of the ID of the write."
)

# Credits -----------------------------------------------------------------------------------------

CREDITS_SUBTITLE = Message(
    "tools.credits.subtitle",
    "Credits an older write dropped or joined into one",
    "Credits, the line below the title.",
)
CREDITS_START = Message(
    "tools.credits.start",
    "Check reads the files BeatNeat wrote and finds credits that a write dropped or joined: "
    "producers, composers, labels and other people. Nothing is written.",
    "Credits, before the first check.",
)
CREDITS_LOST = Message("tools.credits.lost", "Credits lost", "Credits, filter chip with a count.")
CREDITS_BEYOND = Message(
    "tools.credits.beyond",
    "Can't be brought back",
    "Credits, filter chip with a count: values a repair can't write back exactly.",
)
CREDITS_UNKNOWN = Message(
    "tools.credits.unknown",
    "Nothing to compare with",
    "Credits, filter chip with a count: BeatNeat kept nothing from before the write.",
)
CREDITS_BRINGS = Message("tools.credits.brings", "Brings back", "Credits, column.")
CREDITS_FOUND = Message(
    "tools.credits.found",
    "{n} file lost credits that can be brought back",
    "Credits, heading of the result.",
    plural="{n} files lost credits that can be brought back",
    fields={"n": "number"},
)
CREDITS_NONE = Message(
    "tools.credits.none", "No credits to bring back", "Credits, heading of the result."
)
CREDITS_PRODUCERS = Message(
    "tools.credits.producers",
    "{n} producer",
    "Credits, in a list of what a repair brings back: 2 producers, composer, label.",
    plural="{n} producers",
    fields={"n": "number"},
)
CREDITS_ROLES = Message(
    "tools.credits.roles",
    "{n} role",
    "Credits, in a list of what a repair brings back: people with roles such as engineer, mix.",
    plural="{n} roles",
    fields={"n": "number"},
)
CREDITS_CANNOT = Message(
    "tools.credits.cannot", "Can't: see why", "Credits, in place of what a repair brings back."
)
CREDITS_CANNOT_TELL = Message(
    "tools.credits.cannot_tell", "Can't tell", "Credits, in place of what a repair brings back."
)
CREDITS_CONFIRM = Message(
    "tools.credits.confirm",
    "In {n} file, only the lost credits listed below are written back.",
    "Credits, first sentence of the confirmation.",
    plural="In {n} files, only the lost credits listed below are written back.",
    fields={"n": "number"},
)
CREDITS_DONE = Message(
    "tools.credits.done",
    "Brought back the credits of {n} file.",
    "Credits, result.",
    plural="Brought back the credits of {n} files.",
    fields={"n": "number"},
)
CREDITS_WHY_LOST = Message(
    "tools.credits.why_lost",
    "An older write dropped these credits or joined them into one. The repair writes them back "
    "exactly as they were.",
    "Credits, why a file is listed.",
)
CREDITS_FROM_RECORD = Message(
    "tools.credits.from_record",
    "From what BeatNeat noted of the file before the write of {date}.",
    "Credits, where the right values come from.",
    fields={"date": "date"},
)
CREDITS_FROM_BACKUP = Message(
    "tools.credits.from_backup",
    "From the backup kept before the write of {date}.",
    "Credits, where the right values come from.",
    fields={"date": "date"},
)
CREDITS_FROM_COPY = Message(
    "tools.credits.from_copy",
    "From an exact copy of the file as it was before the write of {date}.",
    "Credits, where the right values come from.",
    fields={"date": "date"},
)
CREDITS_PRODUCER_STAYS = Message(
    "tools.credits.producer_stays",
    "The producer was changed since then, so the one in the file stays.",
    "Credits, a second sentence about a file.",
)
CREDITS_WHY_UNKNOWN = Message(
    "tools.credits.why_unknown",
    "BeatNeat kept nothing of this file from before the write, so it can't tell whether a credit "
    "is missing. The file is left alone.",
    "Credits, why a file is not repaired.",
)
CREDITS_WHY_JOINED = Message(
    "tools.credits.why_joined",
    "One credit holds several names in one value. They may have been separate credits once.",
    "Credits, a second sentence about a file.",
)
CREDITS_WHY_CHANGED = Message(
    "tools.credits.why_changed",
    "This file changed after BeatNeat wrote it, so it is left alone.",
    "Credits and Copied comments, why a file is not repaired.",
)
CREDITS_WHY_CHANGED_NOW = Message(
    "tools.credits.why_changed_now",
    "This file changed after the last scan, so it is left alone. Scan its folder, then check "
    "again.",
    "Credits and Copied comments, why a file is not repaired.",
)
CREDITS_WHY_RIGHT = Message(
    "tools.credits.why_right",
    "The producers, composers, labels and other people are all in the file.",
    "Credits, about a file that is right.",
)
CREDITS_WHY_RIGHT_PRODUCER = Message(
    "tools.credits.why_right_producer",
    "The producer was changed since then, so the one in the file stays. The composers, labels and "
    "other people are all in the file.",
    "Credits, about a file that is right and whose producer an approved change replaced.",
)
CREDITS_LEFT_JOINED = Message(
    "tools.credits.left_joined",
    "Left as it is: values an older write joined with “/”. They are too many or too long to "
    "split again exactly.",
    "Credits, why a value is not repaired.",
)
CREDITS_LEFT_SIGNS = Message(
    "tools.credits.left_signs",
    "Left as it is: values an older write joined with “/”. They hold a character the file can't "
    "store.",
    "Credits, why a value is not repaired.",
)
CREDITS_LEFT_GENRES = Message(
    "tools.credits.left_genres",
    "Left as it is: genres an older write joined with “/”. BeatNeat can't split them again "
    "exactly. Set the genres you want in Review.",
    "Credits, why a value is not repaired.",
)
CREDITS_LEFT_GENRES_OFF = Message(
    "tools.credits.left_genres_off",
    "Left as it is: genres an older write joined with “/”. To split them again, turn on "
    "Settings > Backups and recovery > Writes > Restore joined genres, then check again.",
    "Credits, why a value is not repaired. The last names are those of the Settings page.",
)
CREDITS_LEFT_COMMENT_OFF = Message(
    "tools.credits.left_comment_off",
    "Left as it is: an old-style comment (ID3v1) that an older write emptied. To bring it back, "
    "turn on Settings > Backups and recovery > Writes > Restore ID3v1 comments, then check again.",
    "Credits, why a value is not repaired. The last names are those of the Settings page.",
)
CREDITS_LEFT_COMMENT = Message(
    "tools.credits.left_comment",
    "Left as it is: an old-style comment (ID3v1) that an older write emptied. The comment from "
    "before doesn't fit there exactly.",
    "Credits, why a value is not repaired.",
)
CREDITS_LEFT_NO_OLD_TAG = Message(
    "tools.credits.left_no_old_tag",
    "Left as it is: an old-style comment (ID3v1) that an older write emptied. The file has no "
    "place for such a comment any more.",
    "Credits, why a value is not repaired.",
)
CREDITS_LEFT_OTHER = Message(
    "tools.credits.left_other",
    "Left as it is: a value BeatNeat can't write back exactly.",
    "Credits, why a value is not repaired.",
)
CREDITS_NAME_GENRES = Message(
    "tools.credits.name_genres", "genres", "Credits, name of a value that comes back."
)
CREDITS_NAME_OLD_COMMENT = Message(
    "tools.credits.name_old_comment",
    "old-style comment (ID3v1)",
    "Credits and Copied comments, name of a value.",
)
CREDITS_NAME_COMMENT = Message(
    "tools.credits.name_comment", "comment", "Credits, name of a value that comes back."
)
CREDITS_NAME_REMIXER = Message(
    "tools.credits.name_remixer", "remixer", "Credits, name of a value that comes back."
)
CREDITS_NAME_CONDUCTOR = Message(
    "tools.credits.name_conductor", "conductor", "Credits, name of a value that comes back."
)
CREDITS_NAME_LYRICIST = Message(
    "tools.credits.name_lyricist", "lyricist", "Credits, name of a value that comes back."
)
CREDITS_NAME_LANGUAGE = Message(
    "tools.credits.name_language", "language", "Credits, name of a value that comes back."
)
CREDITS_NAME_MOOD = Message(
    "tools.credits.name_mood", "mood", "Credits, name of a value that comes back."
)
CREDITS_NAME_GROUPING = Message(
    "tools.credits.name_grouping", "grouping", "Credits, name of a value that comes back."
)
CREDITS_NAME_TAG = Message(
    "tools.credits.name_tag",
    "tag {name}",
    "Credits, a value that comes back and has no better name: the file format's own name.",
    fields={"name": "text"},
)
CREDITS_COMPARED = Message(
    "tools.credits.compared",
    "Compared with",
    "Credits and Copied comments, name of the older file the values come from.",
)

# Copied comments ---------------------------------------------------------------------------------

COPIED_COMMENTS_NAME = Message(
    "tools.copied_comments.name", "Copied comments", "Name of a tool. It was Comment frames."
)
COPIED_COMMENTS_SUBTITLE = Message(
    "tools.copied_comments.subtitle",
    "A second comment an older write copied",
    "Copied comments, the line below the title and in the list of tools.",
)
COPIED_COMMENTS_START = Message(
    "tools.copied_comments.start",
    "Check reads the MP3 files BeatNeat wrote and finds a second comment that a write copied from "
    "the old-style one (ID3v1). Nothing is written.",
    "Copied comments, before the first check.",
)
COPIED_COMMENTS_COPIED = Message(
    "tools.copied_comments.copied",
    "Copied by a write",
    "Copied comments, filter chip with a count.",
)
COPIED_COMMENTS_UNPROVEN = Message(
    "tools.copied_comments.unproven", "Not proven", "Copied comments, filter chip with a count."
)
COPIED_COMMENTS_KEPT = Message(
    "tools.copied_comments.kept",
    "Yours, kept",
    "Copied comments, filter chip with a count: comments that are not touched.",
)
COPIED_COMMENTS_COLUMN = Message(
    "tools.copied_comments.column", "Extra comment", "Copied comments, column and name of a value."
)
COPIED_COMMENTS_COMMENT = Message(
    "tools.copied_comments.comment", "Comment", "Copied comments, name of a value now and after."
)
COPIED_COMMENTS_QUOTED = Message(
    "tools.copied_comments.quoted",
    "“{comment}”",
    "Copied comments, a comment as the file holds it.",
    fields={"comment": "text"},
)
COPIED_COMMENTS_TWICE = Message(
    "tools.copied_comments.twice",
    "“{comment}” (twice)",
    "Copied comments, a comment the file holds two times.",
    fields={"comment": "text"},
)
COPIED_COMMENTS_FOUND = Message(
    "tools.copied_comments.found",
    "{n} file has a copied comment",
    "Copied comments, heading of the result.",
    plural="{n} files have a copied comment",
    fields={"n": "number"},
)
COPIED_COMMENTS_NONE = Message(
    "tools.copied_comments.none",
    "No copied comment to remove",
    "Copied comments, heading of the result.",
)
COPIED_COMMENTS_CONFIRM = Message(
    "tools.copied_comments.confirm",
    "In {n} file, only the copied comment goes. The old-style comment (ID3v1) stays.",
    "Copied comments, first sentence of the confirmation.",
    plural="In {n} files, only the copied comment goes. The old-style comment (ID3v1) stays.",
    fields={"n": "number"},
)
COPIED_COMMENTS_CONFIRM_BACK = Message(
    "tools.copied_comments.confirm_back",
    "{n} file first gets its old-style comment back, because an older write emptied it.",
    "Copied comments, second sentence of the confirmation.",
    plural="{n} files first get their old-style comment back, because an older write emptied it.",
    fields={"n": "number"},
)
COPIED_COMMENTS_DONE = Message(
    "tools.copied_comments.done",
    "Removed the copied comment from {n} file.",
    "Copied comments, result.",
    plural="Removed the copied comment from {n} files.",
    fields={"n": "number"},
)
COPIED_COMMENTS_UNDO_NOUN = Message(
    "tools.copied_comments.undo_noun",
    "removal of copied comments",
    "Copied comments, in the question before Undo: Every file of this ... goes back.",
)
COPIED_COMMENTS_WHY_COPIED = Message(
    "tools.copied_comments.why_copied",
    "Before the write of {date} the file had no second comment. A write copied the old-style one "
    "(ID3v1) into it. The old one stays; the copy goes.",
    "Copied comments, why a file is listed.",
    fields={"date": "date"},
)
COPIED_COMMENTS_WHY_EMPTIED = Message(
    "tools.copied_comments.why_emptied",
    "Before the write of {date} the file had no second comment. A write copied the old-style one "
    "(ID3v1) into it, and the old one was emptied. The repair puts it back and removes the copy.",
    "Copied comments, why a file is listed.",
    fields={"date": "date"},
)
COPIED_COMMENTS_WHY_RIGHT = Message(
    "tools.copied_comments.why_right",
    "This file has no comment that BeatNeat copied.",
    "Copied comments, detail pane of a file of the chosen folder that is right.",
)
COPIED_COMMENTS_WHY_YOURS = Message(
    "tools.copied_comments.why_yours",
    "This comment was in the file before BeatNeat wrote it, so it stays.",
    "Copied comments, why a comment is kept.",
)
COPIED_COMMENTS_WHY_DIFFERENT = Message(
    "tools.copied_comments.why_different",
    "This comment and the old-style one (ID3v1) are not the same, so it stays.",
    "Copied comments, why a comment is kept.",
)
COPIED_COMMENTS_WHY_NO_COPY = Message(
    "tools.copied_comments.why_no_copy",
    "This comment is no copy of an old-style one (ID3v1), so it stays: it is too long for one, "
    "holds several values, or has a letter that one can't store.",
    "Copied comments, why a comment is kept.",
)
COPIED_COMMENTS_WHY_ONLY = Message(
    "tools.copied_comments.why_only",
    "A write copied this comment, but the old-style one (ID3v1) is gone. This is the only one "
    "left, so it stays.",
    "Copied comments, why a comment is kept.",
)
COPIED_COMMENTS_WHY_ONLY_OFF = Message(
    "tools.copied_comments.why_only_off",
    "A write copied this comment and the old-style one (ID3v1) was emptied. This is the only one "
    "left, so it stays. To put it back, turn on Settings > Backups and recovery > Writes > "
    "Restore the comment with a copied frame, then check again.",
    "Copied comments, why a comment is kept. The last names are those of the Settings page.",
)
COPIED_COMMENTS_WHY_NOTHING = Message(
    "tools.copied_comments.why_nothing",
    "BeatNeat kept nothing of this file from before the write, so it can't tell whether a write "
    "added this comment. It stays.",
    "Copied comments, why a comment is kept.",
)
COPIED_COMMENTS_WHY_UNCLEAR = Message(
    "tools.copied_comments.why_unclear",
    "What an older BeatNeat noted of this file can't tell a copy from a comment of your own. The "
    "comment stays.",
    "Copied comments, why a comment is kept.",
)

# Files named as another format -------------------------------------------------------------------

OTHER_FORMAT_SUBTITLE = Message(
    "tools.other_format.subtitle",
    "Audio stored under another format's name",
    "Files named as another format, one line under the tool's name.",
)
OTHER_FORMAT_START = Message(
    "tools.other_format.start",
    "Check reads what each file really holds. Some hold AAC or another format under an .mp3 "
    "name, so BeatNeat can't write their tags. The rename changes only the extension and never "
    "replaces another file.",
    "Files named as another format, before the first check.",
)
OTHER_FORMAT_LOOK_IN_HINT = Message(
    "tools.other_format.look_in_hint",
    "The whole library",
    "Files named as another format, in the empty folder field.",
)
OTHER_FORMAT_RENAME = Message(
    "tools.other_format.rename",
    "To rename",
    "Files named as another format, filter chip with a count.",
)
OTHER_FORMAT_KEEP = Message(
    "tools.other_format.keep",
    "Keep their name",
    "Files named as another format, filter chip with a count: files the tool does not rename.",
)
OTHER_FORMAT_EXTENSION = Message(
    "tools.other_format.extension",
    "Extension",
    "Files named as another format, column: the end of the file name, now and after.",
)
OTHER_FORMAT_HOLDS = Message(
    "tools.other_format.holds",
    "Holds",
    "Files named as another format, column and label: the format the file really holds.",
)
OTHER_FORMAT_NAME = Message(
    "tools.other_format.name",
    "File name",
    "Files named as another format, detail pane: the name now and after.",
)
OTHER_FORMAT_MP4 = Message(
    "tools.other_format.mp4", "AAC or ALAC", "Files named as another format, what a file holds."
)
OTHER_FORMAT_MATROSKA = Message(
    "tools.other_format.matroska",
    "Matroska or WebM",
    "Files named as another format, a format. Both names stay as they are.",
)
OTHER_FORMAT_WEBM_AUDIO = Message(
    "tools.other_format.webm_audio",
    "WebM, only audio",
    "Files named as another format, a format: a WebM file without video.",
)
OTHER_FORMAT_MATROSKA_AUDIO = Message(
    "tools.other_format.matroska_audio",
    "Matroska, only audio",
    "Files named as another format, a format: a Matroska file without video.",
)
OTHER_FORMAT_MPEG = Message(
    "tools.other_format.mpeg", "MPEG audio", "Files named as another format, a format."
)
OTHER_FORMAT_FOUND = Message(
    "tools.other_format.found",
    "{n} file can be named after what it holds",
    "Files named as another format, heading of the result.",
    plural="{n} files can be named after what they hold",
    fields={"n": "number"},
)
OTHER_FORMAT_N_RENAME = Message(
    "tools.other_format.n_rename",
    "{n} to rename",
    "Files named as another format, part of the heading. Example: 12 files checked: 2 to rename, "
    "10 are right.",
    plural="{n} to rename",
    fields={"n": "number"},
)
OTHER_FORMAT_WHY_RIGHT = Message(
    "tools.other_format.why_right",
    "The file's name fits the format it holds.",
    "Files named as another format, detail pane of a file of the chosen folder that is right.",
)
OTHER_FORMAT_NONE = Message(
    "tools.other_format.none",
    "No file to rename",
    "Files named as another format, heading of the result.",
)
OTHER_FORMAT_NO_FILES = Message(
    "tools.other_format.no_files",
    "The Library has no file here",
    "Files named as another format, heading of the result: the checked folder holds no file of "
    "the Library.",
)
OTHER_FORMAT_READ = Message(
    "tools.other_format.read",
    "Read {n} file. Nothing was written.",
    "Files named as another format, below the heading of the result.",
    plural="Read {n} files. Nothing was written.",
    fields={"n": "number"},
)
OTHER_FORMAT_VIDEO_KEPT = Message(
    "tools.other_format.video_kept",
    "{n} .webm or .mkv file with video or subtitles keeps its name.",
    "Files named as another format, below the heading of the result.",
    plural="{n} .webm or .mkv files with video or subtitles keep their name.",
    fields={"n": "number"},
)
OTHER_FORMAT_TRACKS_KEPT = Message(
    "tools.other_format.tracks_kept",
    "{n} .webm or .mkv file whose tracks can't be read keeps its name.",
    "Files named as another format, below the heading of the result.",
    plural="{n} .webm or .mkv files whose tracks can't be read keep their name.",
    fields={"n": "number"},
)
OTHER_FORMAT_LEFT_TAKEN = Message(
    "tools.other_format.left_taken",
    "Name taken",
    "Files named as another format, badge of a file that keeps its name.",
)
OTHER_FORMAT_UNCHECKED = Message(
    "tools.other_format.unchecked",
    "Name not checked",
    "The destination folder could not be listed.",
)
OTHER_FORMAT_WHY_UNCHECKED = Message(
    "tools.other_format.why_unchecked",
    "The destination folder could not be checked.",
    "The file keeps its name because the destination might be occupied.",
)
OTHER_FORMAT_SHARED = Message(
    "tools.other_format.shared",
    "Same new name",
    "Two proposed names would coincide.",
)
OTHER_FORMAT_LISTED = Message(
    "tools.other_format.listed",
    "Already in Library",
    "The Library has a record for the proposed name.",
)
OTHER_FORMAT_WHY_LISTED = Message(
    "tools.other_format.why_listed",
    "The Library already lists {name}. Check that entry before renaming.",
    "An existing Library entry blocks a rename.",
    fields={"name": "text"},
)
OTHER_FORMAT_LEFT_VIDEO = Message(
    "tools.other_format.left_video",
    "Not only audio",
    "Files named as another format, badge of a file that keeps its name.",
)
OTHER_FORMAT_LEFT_CONVERT = Message(
    "tools.other_format.left_convert",
    "Needs converting",
    "Files named as another format, badge of a file that a new name would not help.",
)
OTHER_FORMAT_WHY_RENAME = Message(
    "tools.other_format.why_rename",
    "The name says one format and the file holds another, so BeatNeat can't write its tags. "
    "Only the extension changes.",
    "Files named as another format, why a file is listed.",
)
OTHER_FORMAT_WHY_MKA = Message(
    "tools.other_format.why_mka",
    "The file holds only audio. Plex, Jellyfin, Emby and Navidrome skip .webm and .mkv files and "
    "add the same file named .mka. Only the extension changes.",
    "Files named as another format, why a file is listed.",
)
OTHER_FORMAT_WHY_LAYER_2 = Message(
    "tools.other_format.why_layer_2",
    "This is older MPEG audio (Layer II), so another name would not make it an MP3. Apply in "
    "Review can convert it: choose what happens in Settings, under “When an approved file is "
    "MPEG Layer II under .mp3”.",
    "Files named as another format, why a file keeps its name. The words in quotation marks name "
    "a setting.",
)
OTHER_FORMAT_WHY_VIDEO = Message(
    "tools.other_format.why_video",
    "The file also holds video, subtitles or another track that is not audio, so its name stays.",
    "Files named as another format, why a file keeps its name.",
)
OTHER_FORMAT_WHY_TRACKS = Message(
    "tools.other_format.why_tracks",
    "BeatNeat can't read which tracks the file holds, so its name stays.",
    "Files named as another format, why a file keeps its name.",
)
OTHER_FORMAT_WHY_TAKEN = Message(
    "tools.other_format.why_taken",
    "The name {name} is taken. Nothing is renamed over it.",
    "Files named as another format, why a file keeps its name.",
    fields={"name": "text"},
)
OTHER_FORMAT_WHY_CLAIMED = Message(
    "tools.other_format.why_claimed",
    "Another file beside it would take the name {name} too, so both keep their name.",
    "Files named as another format, why a file keeps its name.",
    fields={"name": "text"},
)
OTHER_FORMAT_WHY_NO_FORMAT = Message(
    "tools.other_format.why_no_format",
    "The Library doesn't read this format under its own name, so the file would leave the "
    "Library. Convert it instead.",
    "Files named as another format, why a file keeps its name.",
)
OTHER_FORMAT_APPLY = Message(
    "tools.other_format.apply",
    "Rename {n} file…",
    "Files named as another format, the button that plans and asks once.",
    plural="Rename {n} files…",
    fields={"n": "number"},
)
OTHER_FORMAT_DONE = Message(
    "tools.other_format.done",
    "Renamed {n} file.",
    "Files named as another format, result.",
    plural="Renamed {n} files.",
    fields={"n": "number"},
)
OTHER_FORMAT_DONE_PLAYLISTS = Message(
    "tools.other_format.done_playlists",
    "{n} playlist file names it by its new name.",
    "Files named as another format, result: M3U playlist files that BeatNeat wrote too.",
    plural="{n} playlist files follow the new names.",
    fields={"n": "number"},
)
OTHER_FORMAT_NOT_SCANNED = Message(
    "tools.other_format.not_scanned",
    "The Library could not read the renamed files again. Scan their folders.",
    "Files named as another format, result: the rename is done, the scan after it failed.",
)

# Genres ------------------------------------------------------------------------------------------

GENRES_HELP_WAIT = Message(
    "tools.genres.help_wait",
    "When Plex is enabled, the page shows how long each update takes.",
    "Desktop Help, genre repair progress.",
)
GENRES_SUBTITLE = Message(
    "tools.genre_groups.subtitle",
    "Junk, missing and misspelled genres",
    "Genres page, the line below the title.",
)
GENRES_LOOK_FOR = Message(
    "tools.genre_groups.look_for",
    "Fix",
    "Genres page, caption of the choice of what the check looks for.",
)
GENRES_LOOK_FOR_TIP = Message(
    "tools.genre_groups.look_for_tip",
    "What the check looks for.",
    "Genres page, tip of that choice.",
)
GENRES_RULES = Message(
    "tools.genre_groups.rules",
    "Junk, missing and misspelled",
    "Genres page, a choice of what the check looks for.",
)
GENRES_ORDER = Message(
    "tools.genre_groups.order",
    "The order of several genres",
    "Genres page, a choice of what the check looks for.",
)
GENRES_SETTINGS = Message(
    "tools.genre_groups.settings",
    "Genre rules in Settings",
    "Genres page, button that opens Settings.",
)
GENRES_SETTINGS_TIP = Message(
    "tools.genre_groups.settings_tip",
    "Choose what counts as junk, which genres merge and how many a track may have.",
    "Genres page, tip of that button.",
)
GENRES_SCOPE = Message(
    "tools.genre_groups.scope",
    "The whole library",
    "Genres page, what the check covers, below the first step.",
)
GENRES_UNREAD = Message(
    "tools.genre_groups.unread",
    "An older version read only the first genre of {n} track.",
    "Genres page, above the results.",
    plural="An older version read only the first genre of {n} tracks.",
    fields={"n": "number"},
)
GENRES_UNREAD_WHY = Message(
    "tools.genre_groups.unread_why",
    "Read every genre first: it finds more to fix.",
    "Genres page, below that line.",
)
GENRES_START = Message(
    "tools.genre_groups.start",
    "Check compares the genres of every track with your genre rules. No file changes.",
    "Genres page, before the first check.",
)
GENRES_SELECTED = Message(
    "tools.genre_groups.selected",
    "Check compares the selected tracks with your genre rules. No file changes.",
    "Genres, before checking a selection from Library.",
)
GENRES_START_ORDER = Message(
    "tools.genre_groups.start_order",
    "Check compares the order of each track's genres with MusicBrainz. No file changes.",
    "Genres page, before the first check, when the order is checked.",
)
GENRES_CHECKING = Message(
    "tools.genre_groups.checking",
    "Checking genres",
    "Genres page, running line of the check.",
)
GENRES_CHECK_CANCEL_TIP = Message(
    "tools.genre_groups.check_cancel_tip",
    "End the check here. It shows what it read so far.",
    "Genres page, tip of Cancel during a check.",
)
GENRES_FOUND = Message(
    "tools.genre_groups.found",
    "{n} track needs a better genre",
    "Genres page, result of the check.",
    plural="{n} tracks need a better genre",
    fields={"n": "number"},
)
GENRES_FOUND_ORDER = Message(
    "tools.genre_groups.found_order",
    "{n} track gets its genres in a better order",
    "Genres page, result of the check.",
    plural="{n} tracks get their genres in a better order",
    fields={"n": "number"},
)
GENRES_IN_GROUPS = Message(
    "tools.genre_groups.in_groups",
    "{found} · {n} group",
    "Genres page, result of the check and the number of groups.",
    plural="{found} · {n} groups",
    fields={"found": "text", "n": "number"},
)
GENRES_NONE_IN = Message(
    "tools.genre_groups.none_in",
    "Nothing to repair in the {n} track checked",
    "Genres page, result of the check, when some tracks were left out.",
    plural="Nothing to repair in the {n} tracks checked",
    fields={"n": "number"},
)
GENRES_ORDER_CLEAN = Message(
    "tools.genre_groups.order_clean",
    "Every track already has its genres in the best order; nothing to change.",
    "Genres page, result of a check of the genre order, only when every track was checked.",
)
GENRES_NO_TRACKS = Message(
    "tools.genre_groups.no_tracks",
    "No track was checked",
    "Genres page, result of the check, when there was no track to look at.",
)
GENRES_CHECKED = Message(
    "tools.genre_groups.checked",
    "Checked {n} track.",
    "Genres page, below the result of the check.",
    plural="Checked {n} tracks.",
    fields={"n": "number"},
)
GENRES_NOT_REACHED = Message(
    "tools.genre_groups.not_reached",
    "{n} track was not looked at.",
    "Genres page, below the result of the check: what it could not say anything about.",
    plural="{n} tracks were not looked at.",
    fields={"n": "number"},
)
GENRES_FILES_UNREAD = Message(
    "tools.genre_groups.files_unread",
    "{n} track could not be read at the last scan.",
    "Genres page, below the result of the check: what it could not say anything about.",
    plural="{n} tracks could not be read at the last scan.",
    fields={"n": "number"},
)
GENRES_FIRST_ONLY = Message(
    "tools.genre_groups.first_only",
    "Only the first genre of {n} track was checked.",
    "Genres page, below the result of the check: what it could not say anything about.",
    plural="Only the first genre of {n} tracks was checked.",
    fields={"n": "number"},
)
GENRES_MISSING_OUT = Message(
    "tools.genre_groups.missing_out",
    "{n} track without a genre is left out by your genre settings.",
    "Genres page, below the result of the check: what it could not say anything about.",
    plural="{n} tracks without a genre are left out by your genre settings.",
    fields={"n": "number"},
)
GENRES_UNWRITABLE = Message(
    "tools.genre_groups.unwritable",
    "{n} track holds a genre that can't be written, so it is left out.",
    "Genres page, below the result of the check: what it could not say anything about.",
    plural="{n} tracks hold a genre that can't be written, so they are left out.",
    fields={"n": "number"},
)
GENRES_SILENT = Message(
    "tools.genre_groups.silent",
    "MusicBrainz did not answer {n} question.",
    "Genres page, below the result of the check: what it could not say anything about.",
    plural="MusicBrainz did not answer {n} questions.",
    fields={"n": "number"},
)
GENRES_STAY = Message(
    "tools.genre_groups.stay",
    "{n} track stays as it is.",
    "Genres page, below the result of the check: what it could not say anything about.",
    plural="{n} tracks stay as they are.",
    fields={"n": "number"},
)
GENRES_MAY_CHANGED = Message(
    "tools.genre_groups.may_have_changed",
    "Files may have changed since this check.",
    "Genres page, below the result of the check, when a repair broke off.",
)
GENRES_BROKE_WROTE = Message(
    "tools.genre_groups.broke_wrote",
    "{n} track was changed before that. Activity lists it.",
    "Genres page, after a repair that broke off, from the journal.",
    plural="{n} tracks were changed before that. Activity lists them.",
    fields={"n": "number"},
)
GENRES_BROKE_NOTHING = Message(
    "tools.genre_groups.broke_nothing",
    "No track was changed.",
    "Genres page, after a repair that broke off, from the journal.",
)
GENRES_BROKE_UNKNOWN = Message(
    "tools.genre_groups.broke_unknown",
    "Some tracks may be changed already. Look in Activity.",
    "Genres page, after a repair or an Undo that broke off, when nobody knows what it did.",
)
GENRES_PART = Message(
    "tools.genre_groups.part",
    "You ended the check, so this is only a part.",
    "Genres page, below the result of a check that was cancelled.",
)
GENRES_NOTHING_WRITTEN = Message(
    "tools.genre_groups.nothing_written",
    "Nothing was written.",
    "Genres page, below the result of the check.",
)
GENRES_BEFORE = Message(
    "tools.genre_groups.before",
    "Files changed since this check.",
    "Genres page, below the result of the check, once a repair or its Undo wrote files.",
)
GENRES_SOURCE = Message(
    "tools.genre_groups.source",
    "Genres from",
    "Genres page, caption of the choice of one source, above the groups.",
)
GENRES_SOURCE_TIP = Message(
    "tools.genre_groups.source_tip",
    "Show and repair only the tracks whose new genres come from this source.",
    "Genres page, tooltip of the choice of one source.",
)
GENRES_GROUP_DONE = Message(
    "tools.genre_groups.group_done",
    "A repair took these tracks. Check again to see what is left.",
    "Genres page, on the card of a group that was repaired since the check.",
)
GENRES_GROUPS_NAME = Message(
    "tools.genre_groups.groups_name",
    "Groups of tracks to repair",
    "Genres page, screen reader name of the group cards.",
)
GENRES_SPELLING = Message(
    "tools.genre_groups.spelling",
    "Spelled another way",
    "Genres page, name of a group.",
)
GENRES_MERGE = Message(
    "tools.genre_groups.merge",
    "Two names for one genre",
    "Genres page, name of a group.",
)
GENRES_LIST = Message(
    "tools.genre_groups.list",
    "Several in one value",
    "Genres page, name of a group.",
)
GENRES_DESCRIPTOR = Message(
    "tools.genre_groups.descriptor",
    "Describes, not a style",
    "Genres page, name of a group: genres such as Live or Ballad.",
)
GENRES_LOST = Message(
    "tools.genre_groups.lost",
    "Lost by an older write",
    "Genres page, name of a group.",
)
GENRES_LEFT = Message(
    "tools.genre_groups.left",
    "Left alone",
    "Genres page, name of the group of tracks that no repair writes.",
)
GENRES_FROM = Message(
    "tools.genre_groups.from",
    "From: {sources}",
    "Genres page, on a group card, for example: From: MusicBrainz 900, Earliest backup 303.",
    fields={"sources": "text"},
)
GENRES_FROM_SPELLING = Message(
    "tools.genre_groups.from_spelling",
    "The most common spelling in your library",
    "Genres page, on the card of genres spelled another way.",
)
GENRES_FROM_MERGE = Message(
    "tools.genre_groups.from_merge",
    "From your genre merges",
    "Genres page, on the card of genres with two names.",
)
GENRES_FROM_LIST = Message(
    "tools.genre_groups.from_list",
    "Written as separate genres",
    "Genres page, on the card of several genres in one value.",
)
GENRES_FROM_LIST_ONE = Message(
    "tools.genre_groups.from_list_one",
    "Keeps the genre that fits best",
    "Genres page, on that card, when a track may have one genre.",
)
GENRES_FROM_DESCRIPTOR = Message(
    "tools.genre_groups.from_descriptor",
    "Keeps it and adds the style",
    "Genres page, on the card of genres that describe a track.",
)
GENRES_FROM_ORDER = Message(
    "tools.genre_groups.from_order",
    "More specific genres first, as MusicBrainz sorts them",
    "Genres page, on the card of genres in another order.",
)
GENRES_NEVER_WRITTEN = Message(
    "tools.genre_groups.never_written",
    "Listed, never written",
    "Genres page, on the card of tracks that are left alone.",
)
GENRES_NO_SOURCE = Message(
    "tools.genre_groups.no_source",
    "{n} without a source for a better genre",
    "Genres page, why tracks are left alone.",
    plural="{n} without a source for a better genre",
    fields={"n": "number"},
)
GENRES_LETTERS = Message(
    "tools.genre_groups.letters",
    "{n} whose letters the rules would change",
    "Genres page, why tracks are left alone.",
    plural="{n} whose letters the rules would change",
    fields={"n": "number"},
)
GENRES_SINCE = Message(
    "tools.genre_groups.since",
    "{n} whose first genre changed since",
    "Genres page, why tracks are left alone.",
    plural="{n} whose first genre changed since",
    fields={"n": "number"},
)
GENRES_LABELS = Message(
    "tools.genre_groups.labels",
    "{n} with a protected label",
    "Genres page, why tracks are left alone.",
    plural="{n} with a protected label",
    fields={"n": "number"},
)
GENRES_HELD = Message(
    "tools.genre_groups.held",
    "{n} held by your genre rules",
    "Genres page, why tracks are left alone.",
    plural="{n} held by your genre rules",
    fields={"n": "number"},
)
GENRES_ONE_GENRE = Message(
    "tools.genre_groups.one_genre",
    "{n} that may have one genre only",
    "Genres page, why tracks are left alone.",
    plural="{n} that may have one genre only",
    fields={"n": "number"},
)
GENRES_LOOK = Message(
    "tools.genre_groups.look",
    "Look at {n}",
    "Genres page, button on a group card that lists its tracks.",
    plural="Look at {n}",
    fields={"n": "number"},
)
GENRES_LOOK_NAME = Message(
    "tools.genre_groups.look_name",
    "Look at {group}, {n} track",
    "Genres page, screen reader name of that button.",
    plural="Look at {group}, {n} tracks",
    fields={"group": "text", "n": "number"},
)
GENRES_TICK_NAME = Message(
    "tools.genre_groups.tick_name",
    "Repair {group}, {n} track",
    "Genres page, screen reader name of a group's tick.",
    plural="Repair {group}, {n} tracks",
    fields={"group": "text", "n": "number"},
)
GENRES_BACK = Message(
    "tools.genre_groups.back",
    "Groups",
    "Genres page, button above a group's tracks that goes back to the groups.",
)
GENRES_GROUP_TITLE = Message(
    "tools.genre_groups.group_title",
    "{group} · {n}",
    "Genres page, above a group's tracks: its name and how many it has.",
    plural="{group} · {n}",
    fields={"group": "text", "n": "number"},
)
GENRES_TRACKS_NAME = Message(
    "tools.genre_groups.tracks_name",
    "Tracks of this group",
    "Genres page, screen reader name of the table.",
)
GENRES_NOWHERE = Message(
    "tools.genre_groups.nowhere",
    "No source has a better genre for this track, so it stays as it is.",
    "Genres page, in the detail pane.",
)
GENRES_PICK = Message(
    "tools.genre_groups.pick",
    "Genres this track gets",
    "Genres page, heading of the genres in the detail pane.",
)
GENRES_PICK_MANY = Message(
    "tools.genre_groups.pick_many",
    "The first is the main genre.",
    "Genres page, below the genres in the detail pane.",
)
GENRES_PICK_ONE = Message(
    "tools.genre_groups.pick_one",
    "A track may have one genre (Settings).",
    "Genres page, below the genre in the detail pane.",
)
GENRES_PICK_YOURS = Message(
    "tools.genre_groups.pick_yours",
    "This is your choice. Repair writes it.",
    "Genres page, below the genres in the detail pane, after a change.",
)
GENRES_CHIP = Message(
    "tools.genre_groups.chip",
    "{place}. {genre}",
    "Genres page, a genre of the track with its place, for example: 1. Rock.",
    fields={"place": "number", "genre": "text"},
)
GENRES_EARLIER = Message(
    "tools.genre_groups.earlier",
    "Move {genre} forward",
    "Genres page, button on a genre.",
    fields={"genre": "text"},
)
GENRES_LATER = Message(
    "tools.genre_groups.later",
    "Move {genre} back",
    "Genres page, button on a genre.",
    fields={"genre": "text"},
)
GENRES_REMOVE = Message(
    "tools.genre_groups.remove",
    "Leave {genre} out",
    "Genres page, button on a genre.",
    fields={"genre": "text"},
)
GENRES_ADD = Message(
    "tools.genre_groups.add",
    "Add",
    "Genres page, button that offers the other genres found for the track.",
)
GENRES_ADD_TIP = Message(
    "tools.genre_groups.add_tip",
    "Other genres found for this track.",
    "Genres page, tip of that button.",
)
GENRES_OTHER = Message(
    "tools.genre_groups.other",
    "Use another",
    "Genres page, button that offers the other genres, when a track may have one.",
)
GENRES_RESET = Message(
    "tools.genre_groups.reset",
    "Undo my choice",
    "Genres page, button that goes back to the genres the check found.",
)
GENRES_TRACKS = Message(
    "tools.genre_groups.tracks",
    "{n} track",
    "Genres page, a number of tracks, in: 5,105 tracks in 7 groups.",
    plural="{n} tracks",
    fields={"n": "number"},
)
GENRES_GROUPS = Message(
    "tools.genre_groups.groups",
    "{n} group",
    "Genres page, a number of groups, in: 5,105 tracks in 7 groups.",
    plural="{n} groups",
    fields={"n": "number"},
)
GENRES_CHOSEN = Message(
    "tools.genre_groups.chosen",
    "{tracks} in {groups}",
    "Genres page, left in the bar, for example: 5,105 tracks in 7 groups.",
    fields={"tracks": "text", "groups": "text"},
)
GENRES_BACKUPS = Message(
    "tools.genre_groups.backups",
    "Backups need {size} in the recovery folder",
    "Genre repair confirmation. The size includes its unit.",
    fields={"size": "text"},
)
GENRES_OCCUPIED = Message(
    "tools.genre_groups.occupied", "it holds {size} now", "Genre repair.", fields={"size": "text"}
)
GENRES_LIMIT = Message(
    "tools.genre_groups.limit", "limit {size}", "Genre repair.", fields={"size": "text"}
)
GENRES_FREE = Message(
    "tools.genre_groups.free", "{size} free on its drive", "Genre repair.", fields={"size": "text"}
)
GENRES_SPACE = Message(
    "tools.genre_groups.space",
    "Backups need {size}.",
    "Genres page, in the bar.",
    fields={"size": "text"},
)
GENRES_SPACE_FREE = Message(
    "tools.genre_groups.space_free",
    "Backups need {size}. The drive has {free} free.",
    "Genres page, in the bar.",
    fields={"size": "text", "free": "text"},
)
GENRES_SPACE_LIMIT = Message(
    "tools.genre_groups.space_limit",
    "Backups need {size}. The recovery folder has room for {free} more under the limit "
    "in Settings.",
    "Genres page, the recovery folder limit is tighter than free disk space.",
    fields={"size": "text", "free": "text"},
)
GENRES_WRITTEN = Message(
    "tools.genre_groups.written", "Written", "Genres, a song written in this repair."
)
GENRES_CHANGED_LIST = Message(
    "tools.genre_groups.changed_list",
    "The song list changed. Check the genres again before repairing them.",
    "Genres, a selection could not be read back in full.",
)
GENRES_MB = Message(
    "tools.genre_groups.mb", "{size} MB", "Backup space in megabytes.", fields={"size": "text"}
)
GENRES_GB = Message(
    "tools.genre_groups.gb", "{size} GB", "Backup space in gigabytes.", fields={"size": "text"}
)
GENRES_TINY = Message("tools.genre_groups.tiny", "less than 0.1 MB", "Small backup.")
GENRES_UNDO_WHEN = Message(
    "tools.genre_groups.undo_when",
    "Written on {when}. Songs include {songs}.",
    "Genre repair Undo, the time and first songs of this batch.",
    fields={"when": "text", "songs": "text"},
)
GENRES_REPAIR = Message(
    "tools.genre_groups.repair",
    "Repair {n} track…",
    "Genres page, button.",
    plural="Repair {n} tracks…",
    fields={"n": "number"},
)
GENRES_REPAIR_NONE = Message(
    "tools.genre_groups.repair_none",
    "Repair genres…",
    "Genres page, button, while no track is chosen.",
)
GENRES_WHY_READY = Message(
    "tools.genre_groups.why_ready",
    "Repair reads these tracks again and shows the changes before anything is written.",
    "Genres page, beside Repair.",
)
GENRES_WHY_CHOOSE = Message(
    "tools.genre_groups.why_choose",
    "Tick a group first.",
    "Genres page, beside Repair, which is off.",
)
GENRES_WHY_NEXT = Message(
    "tools.genre_groups.why_next",
    "Tick another group, or check again to see what is left.",
    "Genres page, beside Repair, which is off after a repair.",
)
GENRES_WHY_AGAIN = Message(
    "tools.genre_groups.why_again",
    "Check again to see what is left.",
    "Genres page, beside Repair, which is off after a repair.",
)
GENRES_WHY_PART = Message(
    "tools.genre_groups.why_part",
    "The check was cancelled. Check again to the end first.",
    "Genres page, beside Repair, which is off.",
)
GENRES_UNDO_FILES = Message(
    "tools.genre_groups.undo_files",
    "Restore {n} file from its verified backup.",
    "Genres, confirming Undo of the last batch that wrote files.",
    plural="Restore {n} files from their verified backups.",
    fields={"n": "number"},
)
GENRES_UPDATING_PLEX = Message(
    "tools.genre_groups.updating_plex",
    "Waiting for Plex to update the albums",
    "Genres, after writing a batch of files and while waiting for Plex.",
)
GENRES_RUN_NOTE = Message(
    "tools.genre_groups.run_note",
    "Pause waits for the batch being written. What is written stays written.",
    "Genres page, below the progress of a repair.",
)
GENRES_ENDING = Message(
    "tools.genre_groups.ending",
    "Ending the check. It shows what it read so far.",
    "Genres page, running line after Cancel.",
)
GENRES_WAIT_CHECK = Message(
    "tools.genre_groups.wait_check",
    "Available when the check finishes.",
    "Genres page, why a control is off.",
)
GENRES_WAIT_AGAIN = Message(
    "tools.genre_groups.wait_again",
    "Available when the tracks are read again.",
    "Genres page, why a control is off.",
)
GENRES_READ_NEXT = Message(
    "tools.genre_groups.read_next",
    "Check again to use them.",
    "Genres page, after every genre was read.",
)
GENRES_PAGE_FAILED = Message(
    "tools.genre_groups.page_failed",
    "The tracks of this group could not be read: {detail}",
    "Genres page, red card.",
    fields={"detail": "text"},
)
GENRES_SEE_ACTIVITY = Message(
    "tools.genre_groups.see_activity",
    "See them in Activity",
    "Genres page, button after a repair that left tracks out.",
)

# Research ----------------------------------------------------------------------------------------

_RESEARCH = "Research in Tools. "
RESEARCH_SUBTITLE = Message(
    "tools.research_page.subtitle",
    "Find what each track is, from its fingerprint and MusicBrainz",
    _RESEARCH + "The line below the title.",
)
RESEARCH_TRACKS = Message(
    "tools.research_page.tracks",
    "Tracks",
    _RESEARCH + "Caption of a drop-down: Selected in Library, A folder…",
)
RESEARCH_TRACKS_TIP = Message(
    "tools.research_page.tracks_tip",
    "Which tracks to research. For one album, select it in Library and choose Research there.",
    _RESEARCH + "Tip of the drop-down.",
)
RESEARCH_CHOSEN = Message(
    "tools.research_page.chosen",
    "{n} chosen track",
    _RESEARCH + "In the drop-down: the tracks the page was opened with.",
    plural="{n} chosen tracks",
    fields={"n": "number"},
)
RESEARCH_SELECTED = Message(
    "tools.research_page.selected",
    "Selected in Library · {n}",
    _RESEARCH + "In the drop-down.",
    plural="Selected in Library · {n}",
    fields={"n": "number"},
)
RESEARCH_NEW = Message(
    "tools.research_page.new",
    "Not identified yet · {n}",
    _RESEARCH + "In the drop-down: tracks nobody researched yet.",
    plural="Not identified yet · {n}",
    fields={"n": "number"},
)
RESEARCH_SELECTED_PLAIN = Message(
    "tools.research_page.selected_plain",
    "Selected in Library",
    _RESEARCH + "In the drop-down, before the tracks are counted.",
)
RESEARCH_NEW_PLAIN = Message(
    "tools.research_page.new_plain",
    "Not identified yet",
    _RESEARCH + "In the drop-down, before the tracks are counted.",
)
RESEARCH_FOLDER = Message(
    "tools.research_page.folder",
    "A folder…",
    _RESEARCH + "In the drop-down. It opens the list of folders.",
)
RESEARCH_FOLDER_NAMED = Message(
    "tools.research_page.folder_named",
    "Folder {name}",
    _RESEARCH + "In the drop-down: the folder chosen.",
    fields={"name": "text"},
)
RESEARCH_FOLDER_CHOOSE = Message(
    "tools.research_page.folder_choose",
    "Research the tracks of a folder",
    _RESEARCH + "Title of the window that chooses a folder.",
)
RESEARCH_DEEP_BOX = Message(
    "tools.research_page.deep_box",
    "Try deep research on tracks it can't place",
    _RESEARCH + "Check box.",
)
RESEARCH_DEEP_BOX_TIP = Message(
    "tools.research_page.deep_box_tip",
    "Also compares names, tags, lengths and release dates. This takes longer.",
    _RESEARCH + "Tip of the check box.",
)
RESEARCH_COUNTING = Message(
    "tools.research_page.counting",
    "Counting tracks… {n} so far",
    _RESEARCH + "While choosing the songs.",
    fields={"n": "number"},
)
RESEARCH_EARLIER = Message(
    "tools.research_page.earlier",
    "From earlier runs",
    _RESEARCH + "Previous results.",
)
RESEARCH_COUNT_STOPPED = Message(
    "tools.research_page.count_stopped",
    "Counting stopped. Choose the tracks again to start over.",
    _RESEARCH + "The unfinished count is discarded.",
)
RESEARCH_NOT_FOUND = Message(
    "tools.research_page.not_found",
    "{n} not found",
    _RESEARCH + "Outcome.",
    fields={"n": "number"},
)
RESEARCH_ALREADY = Message(
    "tools.research_page.already",
    "{n} already right",
    _RESEARCH + "Outcome.",
    fields={"n": "number"},
)
RESEARCH_SKIPPED = Message(
    "tools.research_page.skipped",
    "{n} left out",
    _RESEARCH + "Outcome.",
    fields={"n": "number"},
)
RESEARCH_ERRORS = Message(
    "tools.research_page.errors",
    "{n} failed",
    _RESEARCH + "Outcome.",
    fields={"n": "number"},
)
RESEARCH_READING = Message(
    "tools.research_page.reading",
    "Counting the tracks…",
    _RESEARCH + "While the chosen tracks are counted.",
)
RESEARCH_CAN = Message(
    "tools.research_page.can",
    "{n} track can be researched",
    _RESEARCH + "Above the button that starts it.",
    plural="{n} tracks can be researched",
    fields={"n": "number"},
)
RESEARCH_NONE = Message(
    "tools.research_page.none",
    "No track is selected in Library",
    _RESEARCH + "Nothing to research.",
)
RESEARCH_NONE_NOTE = Message(
    "tools.research_page.none_note",
    "Select tracks in Library, or choose other tracks above.",
    _RESEARCH + "Below: No track is selected in Library.",
)
RESEARCH_NONE_NEW = Message(
    "tools.research_page.none_new",
    "Research has an answer for every track",
    _RESEARCH + "Headline: no track waits for research.",
)
RESEARCH_NONE_FOLDER = Message(
    "tools.research_page.none_folder",
    "The Library has no track in this folder",
    _RESEARCH + "Nothing to research.",
)
RESEARCH_ALL_WITHOUT = Message(
    "tools.research_page.all_without",
    "{n} track needs a fingerprint first",
    _RESEARCH + "None of the chosen tracks has a fingerprint.",
    plural="{n} tracks need a fingerprint first",
    fields={"n": "number"},
)
RESEARCH_WITHOUT = Message(
    "tools.research_page.without",
    "{n} needs a fingerprint first and is left out.",
    _RESEARCH + "Among the chosen tracks.",
    plural="{n} need a fingerprint first and are left out.",
    fields={"n": "number"},
)
RESEARCH_TAGS_ONLY = Message(
    "tools.research_page.tags_only",
    "{n} could not be fingerprinted and is left out. Deep research can use its tags.",
    _RESEARCH + "Among the chosen tracks. The number is a number of tracks.",
    plural="{n} could not be fingerprinted and are left out. Deep research can use their tags.",
    fields={"n": "number"},
)
RESEARCH_NONE_NOW = Message(
    "tools.research_page.none_now",
    "No track can be researched now",
    _RESEARCH + "Headline: every track is left out. The reasons follow.",
)
RESEARCH_PERSONAL = Message(
    "tools.research_page.personal",
    "{n} is a personal recording, which research leaves out.",
    _RESEARCH + "Why a track is not researched. The number is a number of tracks.",
    plural="{n} are personal recordings, which research leaves out.",
    fields={"n": "number"},
)
RESEARCH_READS = Message(
    "tools.research_page.reads",
    "Reads AcoustID and MusicBrainz.",
    _RESEARCH + "Below: 11 tracks can be researched.",
)
RESEARCH_READS_FOR = Message(
    "tools.research_page.reads_for",
    "Reads AcoustID and MusicBrainz, {time}.",
    _RESEARCH + "Below: 11 tracks can be researched. {time} is for example: about 12 min.",
    fields={"time": "text"},
)
RESEARCH_NO_WRITE = Message(
    "tools.research_page.no_write",
    "No file is changed.",
    _RESEARCH + "Ends the line below: 11 tracks can be researched.",
)
RESEARCH_SERVER_LIMIT = Message(
    "tools.research_page.server_limit",
    "The background server researches {max} tracks at a time.",
    _RESEARCH + "More tracks are chosen than it takes at once.",
    fields={"max": "number"},
)
RESEARCH_START = Message(
    "tools.research_page.start",
    "Research {n} track",
    _RESEARCH + "Button.",
    plural="Research {n} tracks",
    fields={"n": "number"},
)
RESEARCH_START_TIP = Message(
    "tools.research_page.start_tip",
    "Reads online sources and suggests tags. You approve each change in Review.",
    _RESEARCH + "Tip of the button.",
)
RESEARCH_START_OVER_TIP = Message(
    "tools.research_page.start_over_tip",
    "Forget the paused research's place and research the chosen tracks",
    _RESEARCH + "Tip of the button Start over…",
)
RESEARCH_ACTION = Message(
    "tools.research_page.action",
    "research tracks",
    _RESEARCH + "Continues: This window can't … now.",
)
RESEARCH_RUNNING = Message(
    "tools.research_page.running",
    "Researching {done} of {total} tracks",
    _RESEARCH + "Above the progress bar.",
    fields={"done": "number", "total": "number"},
)
RESEARCH_RUNNING_DEEP = Message(
    "tools.research_page.running_deep",
    "Deep research on {done} of {total} tracks",
    _RESEARCH + "Above the progress bar.",
    fields={"done": "number", "total": "number"},
)
RESEARCH_RUNNING_PRINT = Message(
    "tools.research_page.running_print",
    "Fingerprinting and researching",
    _RESEARCH + "Above the progress bar.",
)
RESEARCH_FACT_RUNNING = Message(
    "tools.research_page.fact_running",
    "Researching",
    _RESEARCH + "In the Check step while it runs.",
)
RESEARCH_WAIT_NOTE = Message(
    "tools.research_page.wait_note",
    "Tracks it has not reached yet stay Waiting.",
    _RESEARCH + "Below the progress bar.",
)
RESEARCH_LEAVE = Message(
    "tools.research_page.leave",
    "You can leave this page or close BeatNeat; research goes on.",
    _RESEARCH + "Below the progress bar. The background server runs it.",
)
RESEARCH_LEAVE_HERE = Message(
    "tools.research_page.leave_here",
    "You can leave this page. Closing BeatNeat pauses it.",
    _RESEARCH + "Below the progress bar.",
)
RESEARCH_DONE = Message(
    "tools.research_page.done",
    "Researched {n} track",
    _RESEARCH + "Below the result's title.",
    plural="Researched {n} tracks",
    fields={"n": "number"},
)
RESEARCH_THROUGH = Message(
    "tools.research_page.through",
    "Went through {n} track",
    _RESEARCH + "Below the result's title, when some of the tracks got no answer. A time follows.",
    plural="Went through {n} tracks",
    fields={"n": "number"},
)
RESEARCH_NO_ANSWER = Message(
    "tools.research_page.no_answer",
    "{n} track has no answer yet; the list says why.",
    _RESEARCH + "Below the result: a source did not answer, or research did not reach the track.",
    plural="{n} tracks have no answer yet; the list says why.",
    fields={"n": "number"},
)
RESEARCH_TOOK = Message(
    "tools.research_page.took",
    "in {time}",
    _RESEARCH + "Follows: Researched 12 tracks. {time} is for example: 48 s.",
    fields={"time": "text"},
)
RESEARCH_SECONDS = Message(
    "tools.research_page.seconds",
    "{n} s",
    _RESEARCH + "A short time, in seconds.",
    plural="{n} s",
    fields={"n": "number"},
)
RESEARCH_NOTHING = Message(
    "tools.research_page.nothing",
    "No proposal for these tracks",
    _RESEARCH + "Title of the result when nothing waits in Review.",
)
RESEARCH_APPROVE = Message(
    "tools.research_page.approve",
    "Review shows the evidence. Nothing is written until you approve it there.",
    _RESEARCH + "Beside the button that opens Review.",
)
RESEARCH_WHAT_READS = Message(
    "tools.research_page.what_reads",
    "What research reads",
    _RESEARCH + "Button that opens Help.",
)
RESEARCH_NEED = Message(
    "tools.research_page.need",
    "Need you here",
    _RESEARCH + "Chip: tracks research could not finish.",
)
RESEARCH_NEED_TIP = Message(
    "tools.research_page.need_tip",
    "Tracks research could not place or could not start with",
    _RESEARCH + "Tip of the chip.",
)
RESEARCH_WAITING = Message(
    "tools.research_page.waiting",
    "Waiting",
    _RESEARCH + "Chip and table text: tracks research has not reached yet.",
)
RESEARCH_READY = Message(
    "tools.research_page.ready",
    "Ready",
    _RESEARCH + "Chip: tracks whose proposal waits in Review.",
)
RESEARCH_RIGHT = Message(
    "tools.research_page.right",
    "Already right",
    _RESEARCH + "Chip: tracks whose tags already match.",
)
RESEARCH_UNPLACED = Message(
    "tools.research_page.unplaced",
    "Couldn't place",
    _RESEARCH + "Chip: tracks research found nothing sure for.",
)
RESEARCH_PRINT = Message(
    "tools.research_page.print",
    "Needs a fingerprint",
    _RESEARCH + "Chip: tracks without a fingerprint.",
)
RESEARCH_OTHER = Message(
    "tools.research_page.other",
    "Not finished",
    _RESEARCH + "Chip: tracks research did not finish or start.",
)
RESEARCH_TABLE = Message(
    "tools.research_page.table",
    "Research results",
    _RESEARCH + "Name of the table, read by a screen reader.",
)
RESEARCH_TRACK = Message(
    "tools.research_page.track",
    "Track",
    _RESEARCH + "Column title.",
)
RESEARCH_FOLDER_COLUMN = Message(
    "tools.research_page.folder_column",
    "Folder",
    _RESEARCH + "Column title.",
)
RESEARCH_HAPPENED = Message(
    "tools.research_page.happened",
    "What happened",
    _RESEARCH + "Column title.",
)
RESEARCH_IN_REVIEW = Message(
    "tools.research_page.in_review",
    "Waits in Review: {proposal}",
    _RESEARCH + "{proposal} is an artist and a title.",
    fields={"proposal": "text"},
)
RESEARCH_IN_REVIEW_PLAIN = Message(
    "tools.research_page.in_review_plain",
    "Waits in Review",
    _RESEARCH + "Table text.",
)
RESEARCH_IS_RIGHT = Message(
    "tools.research_page.is_right",
    "Its tags already match, or its proposal is decided",
    _RESEARCH + "Table text.",
)
RESEARCH_NOTHING_SURE = Message(
    "tools.research_page.nothing_sure",
    "Nothing sure was found",
    _RESEARCH + "Table text.",
)
RESEARCH_SILENT = Message(
    "tools.research_page.silent",
    "Nothing sure yet: a source gave no usable answer",
    _RESEARCH + "Table text. A source is for example MusicBrainz.",
)
RESEARCH_NAME_DISAGREES = Message(
    "tools.research_page.name_disagrees",
    "The fingerprint and the file name disagree",
    _RESEARCH + "Table text.",
)
RESEARCH_LENGTH_DISAGREES = Message(
    "tools.research_page.length_disagrees",
    "Its length fits none of the recordings found",
    _RESEARCH + "Table text.",
)
RESEARCH_NO_ALBUM = Message(
    "tools.research_page.no_album",
    "The recording is known, but not its original album",
    _RESEARCH + "Table text.",
)
RESEARCH_REJECTED = Message(
    "tools.research_page.rejected",
    "You rejected its proposal",
    _RESEARCH + "Table text.",
)
RESEARCH_NO_PRINT = Message(
    "tools.research_page.no_print",
    "No fingerprint yet",
    _RESEARCH + "Table text.",
)
RESEARCH_IS_TAGS_ONLY = Message(
    "tools.research_page.is_tags_only",
    "Could not be fingerprinted. Deep research can use its tags.",
    _RESEARCH + "Table text. Its tip has the reason.",
)
RESEARCH_NOT_YET = Message(
    "tools.research_page.not_yet",
    "Not researched yet",
    _RESEARCH + "Table text.",
)
RESEARCH_IS_GONE = Message(
    "tools.research_page.is_gone",
    "No longer in the Library",
    _RESEARCH + "Table text.",
)
RESEARCH_UNFINISHED = Message(
    "tools.research_page.unfinished",
    "Not finished: {reason}",
    _RESEARCH + "Table text. {reason} is a sentence, often in English.",
    fields={"reason": "text"},
)
RESEARCH_SHOW = Message(
    "tools.research_page.show",
    "Show {n} in Library",
    _RESEARCH + "Button for the selected or all listed tracks.",
    plural="Show {n} in Library",
    fields={"n": "number"},
)
RESEARCH_DEEP = Message(
    "tools.research_page.deep",
    "Deep research on {n} track",
    _RESEARCH + "Button for the tracks it could not place.",
    plural="Deep research on {n} tracks",
    fields={"n": "number"},
)
RESEARCH_DEEP_TIP = Message(
    "tools.research_page.deep_tip",
    "Compares names, tags, lengths and release dates too. It takes longer.",
    _RESEARCH + "Tip of the button.",
)
RESEARCH_PRINT_TIME = Message(
    "tools.research_page.print_time",
    "Making the missing fingerprints takes {time}.",
    _RESEARCH + "Estimate from earlier fingerprint runs.",
    fields={"time": "text"},
)
RESEARCH_PRINT_RUN = Message(
    "tools.research_page.print_run",
    "Fingerprint and research {n} track",
    _RESEARCH + "Button for the tracks without a fingerprint.",
    plural="Fingerprint and research {n} tracks",
    fields={"n": "number"},
)
RESEARCH_OPEN_TIP = Message(
    "tools.research_page.open_tip",
    "Double-click a track to open it in Review or Library.",
    _RESEARCH + "Tip of the table.",
)
RESEARCH_OFF = Message(
    "tools.research_page.off",
    "Turn on online lookups and add the AcoustID key in Settings first.",
    _RESEARCH + "A card with the button Open Settings.",
)
RESEARCH_OFF_DEEP = Message(
    "tools.research_page.off_deep",
    "Turn on online lookups and MusicBrainz in Settings first.",
    _RESEARCH + "A card with the button Open Settings.",
)
RESEARCH_FAILED = Message(
    "tools.research_page.failed",
    "Research stopped: {error} What it found so far is saved.",
    _RESEARCH + "A red card. {error} is a sentence.",
    fields={"error": "text"},
)
RESEARCH_ALL_FAILED = Message(
    "tools.research_page.all_failed",
    "No track got an answer. {error} Check the online sources in Settings.",
    _RESEARCH + "A red card. {error} is a sentence.",
    fields={"error": "text"},
)
RESEARCH_CANCELLED = Message(
    "tools.research_page.cancelled",
    "Research was cancelled. What it found stays saved.",
    _RESEARCH + "After Cancel.",
)
RESEARCH_SERVER_FAILED = Message(
    "tools.research_page.server_failed",
    "The background server did not finish the research. {error}",
    _RESEARCH + "A red card: the server stopped or does not answer.",
    fields={"error": "text"},
)
RESEARCH_UNREAD = Message(
    "tools.research_page.unread",
    "The results could not be read. {error}",
    _RESEARCH + "A red card.",
    fields={"error": "text"},
)
RESEARCH_UNCOUNTED = Message(
    "tools.research_page.uncounted",
    "The tracks could not be counted. {error}",
    _RESEARCH + "A red card.",
    fields={"error": "text"},
)
RESEARCH_FACT_TRACKS = Message(
    "tools.research_page.fact_tracks",
    "{n} track",
    _RESEARCH + "In the Scope step.",
    plural="{n} tracks",
    fields={"n": "number"},
)
RESEARCH_FACT_PROPOSALS = Message(
    "tools.research_page.fact_proposals",
    "{n} proposal",
    _RESEARCH + "In the Review step.",
    plural="{n} proposals",
    fields={"n": "number"},
)
RESEARCH_MORE = Message(
    "tools.research_page.more",
    "Up to {max} tracks at a time. Click again for the rest.",
    _RESEARCH + "More tracks were chosen than one run takes.",
    fields={"max": "number"},
)
RESEARCH_TRIED = Message(
    "tools.research_page.tried",
    "Each of these was tried. To try some again, select them in the list.",
    _RESEARCH + "Tip of a button that is off: Deep research on 3 tracks.",
)
RESEARCH_TRIED_SCOPE = Message(
    "tools.research_page.tried_scope",
    "Each of these was tried and got no fingerprint. To try again, choose the tracks again above.",
    _RESEARCH + "Tip of a button that is off: Fingerprint and research 3 tracks.",
)
RESEARCH_SERVER_BUSY = Message(
    "tools.research_page.server_busy",
    "The background server is still busy with another job. Try again when it is done.",
    _RESEARCH + "A card after a click on a button that starts research.",
)

# Missing albums ----------------------------------------------------------------------------------

MISSING_ALBUMS_SUBTITLE = Message(
    "tools.missing_albums.subtitle",
    "What MusicBrainz lists for an artist that your library lacks",
    "Missing albums, the line below the title.",
)
MISSING_ALBUMS_START = Message(
    "tools.missing_albums.start",
    "Type an artist as your library names it, or right-click a track or an album in Library and "
    "choose Missing albums of this artist. Check only reads MusicBrainz. Nothing is downloaded.",
    "Missing albums, before the first check. The menu entry has the same words in Library.",
)
MISSING_ALBUMS_ARTIST_HINT = Message(
    "tools.missing_albums.artist_hint",
    "As your library names it",
    "Missing albums, in the empty Artist field.",
)
MISSING_ALBUMS_NO_ARTIST = Message(
    "tools.missing_albums.no_artist",
    "Choose an artist",
    "Missing albums, small line under the step Scope while the Artist field is empty.",
)
MISSING_ALBUMS_YEARS_HINT = Message(
    "tools.missing_albums.years_hint",
    "Any, or 1990-1999",
    "Missing albums, in the empty Years field: any year, or a range as an example.",
)
MISSING_ALBUMS_AS_SET = Message(
    "tools.missing_albums.as_set",
    "As in Settings",
    "Missing albums, first entry of the choices Types and Releases: what Settings say.",
)
MISSING_ALBUMS_OFFICIAL = Message(
    "tools.missing_albums.official",
    "Official only",
    "Missing albums, entry of the choice Releases: no bootlegs and promotions.",
)
MISSING_ALBUMS_SHOW = Message(
    "tools.missing_albums.show", "Show", "Missing albums, spoken name of the filter chips."
)
MISSING_ALBUMS_MISSING = Message(
    "tools.missing_albums.missing",
    "Missing",
    "Missing albums, filter chip with a count, and the state of an album your library lacks.",
)
MISSING_ALBUMS_BOTH = Message(
    "tools.missing_albums.both",
    "Missing and owned",
    "Missing albums, filter chip with a count: every album, whether your library has it or not.",
)
MISSING_ALBUMS_TITLE = Message("tools.missing_albums.title", "Title", "Missing albums, column.")
MISSING_ALBUMS_FOUND = Message(
    "tools.missing_albums.found",
    "{n} missing of {total}",
    "Missing albums, heading of the results: so many albums of the ones listed are missing.",
    plural="{n} missing of {total}",
    fields={"n": "number", "total": "number"},
)
MISSING_ALBUMS_NONE = Message(
    "tools.missing_albums.none",
    "Nothing missing for {artist} in what you chose: {scope}",
    "Missing albums, heading of the results. The scope names the filters, for example: Albums, "
    "EPs · 1990-1999 · Official only.",
    fields={"artist": "text", "scope": "text"},
)
MISSING_ALBUMS_NONE_OF = Message(
    "tools.missing_albums.none_of",
    "Nothing missing for {artist} in the {n} release group compared",
    "Missing albums, heading of the results when some release groups could not be compared.",
    plural="Nothing missing for {artist} in the {n} release groups compared",
    fields={"artist": "text", "n": "number"},
)
MISSING_ALBUMS_NONE_FIT = Message(
    "tools.missing_albums.none_fit",
    "No release group of {artist} fits what you chose: {scope}",
    "Missing albums, heading of the results. The scope names the filters, for example: Albums, "
    "EPs · 1990-1999 · Official only.",
    fields={"artist": "text", "scope": "text"},
)
MISSING_ALBUMS_UNDATED = Message(
    "tools.missing_albums.undated",
    "{n} without a date, so not compared with your years",
    "Missing albums, heading of the results, after what was found: release groups that "
    "MusicBrainz lists without a date.",
    plural="{n} without a date, so not compared with your years",
    fields={"n": "number"},
)
MISSING_ALBUMS_GROUP = Message(
    "tools.missing_albums.group",
    "{type}: {missing} missing of {total}",
    "Missing albums, above the results, one for each release type. For example: "
    "EPs: 2 missing of 3.",
    fields={"type": "text", "missing": "number", "total": "number"},
)
MISSING_ALBUMS_ARTIST = Message(
    "tools.missing_albums.artist",
    "MusicBrainz artist: {artist}",
    "Missing albums, above the results: whose discography was read.",
    fields={"artist": "text"},
)
MISSING_ALBUMS_ARTIST_FILES = Message(
    "tools.missing_albums.artist_files",
    "MusicBrainz artist: {artist} (from your matched files)",
    "Missing albums, above the results: whose discography was read and how it was found.",
    fields={"artist": "text"},
)
MISSING_ALBUMS_ARTIST_SEARCH = Message(
    "tools.missing_albums.artist_search",
    "MusicBrainz artist: {artist} (found by name)",
    "Missing albums, above the results: whose discography was read and how it was found.",
    fields={"artist": "text"},
)
MISSING_ALBUMS_ARTIST_CHOSEN = Message(
    "tools.missing_albums.artist_chosen",
    "MusicBrainz artist: {artist} (your choice)",
    "Missing albums, above the results: whose discography was read and how it was found.",
    fields={"artist": "text"},
)
MISSING_ALBUMS_LIMITED = Message(
    "tools.missing_albums.limited",
    "the list ends there: one check reads at most {limit}",
    "Missing albums, after: 5,000 of 7,200 release groups read from MusicBrainz.",
    fields={"limit": "number"},
)
MISSING_ALBUMS_WHICH = Message(
    "tools.missing_albums.which",
    "Which {artist}?",
    "Missing albums, heading of the results when several MusicBrainz artists have this name.",
    fields={"artist": "text"},
)
MISSING_ALBUMS_UNKNOWN = Message(
    "tools.missing_albums.unknown",
    "Not in MusicBrainz",
    "Missing albums, in the list beside a typed artist that MusicBrainz doesn't know.",
)
MISSING_ALBUMS_UNKNOWN_HELP = Message(
    "tools.missing_albums.unknown_help",
    "Check the spelling. BeatNeat can only compare artists that MusicBrainz lists.",
    "Missing albums, detail pane of a typed artist that MusicBrainz doesn't know.",
)
MISSING_ALBUMS_WHICH_WHY = Message(
    "tools.missing_albums.which_why",
    "MusicBrainz has several artists of this name. Open their pages to tell them apart, then "
    "select the right one and choose More > Use this artist.",
    "Missing albums, about one of the artists to choose from.",
)
MISSING_ALBUMS_USE_TIP = Message(
    "tools.missing_albums.use_tip",
    "Check the albums of the MusicBrainz artist selected in the results.",
    "Missing albums, tip of Use this artist.",
)
MISSING_ALBUMS_USING = Message(
    "tools.missing_albums.using",
    "Using the MusicBrainz artist {artist}. Choose another artist is in More.",
    "Missing albums, after Use this artist.",
    fields={"artist": "text"},
)
MISSING_ALBUMS_CHANGE = Message(
    "tools.missing_albums.change",
    "Choose another artist…",
    "Missing albums, entry of the More menu: take back the choice of a MusicBrainz artist.",
)
MISSING_ALBUMS_CHANGE_TIP = Message(
    "tools.missing_albums.change_tip",
    "Lists the MusicBrainz artists of this name again, so you can choose another one.",
    "Missing albums, tip of Choose another artist.",
)
MISSING_ALBUMS_CHANGE_PROGRESS = Message(
    "tools.missing_albums.change_progress",
    "Reading the artists…",
    "Missing albums, while the artists of the name are read.",
)
MISSING_ALBUMS_NOTHING_CHOSEN = Message(
    "tools.missing_albums.nothing_chosen",
    "There is no choice to change: only one MusicBrainz artist fits your files or this name.",
    "Missing albums, after Choose another artist when BeatNeat found the artist by itself.",
)
MISSING_ALBUMS_OPEN = Message(
    "tools.missing_albums.open", "Open on MusicBrainz", "Missing albums, entry of the More menu."
)
MISSING_ALBUMS_OPEN_TIP = Message(
    "tools.missing_albums.open_tip",
    "Opens the selected album or artist in your browser.",
    "Missing albums, tip of Open on MusicBrainz.",
)
MISSING_ALBUMS_OPEN_PROGRESS = Message(
    "tools.missing_albums.open_progress",
    "Opening MusicBrainz…",
    "Missing albums, while the browser opens.",
)
MISSING_ALBUMS_NOT_OPENED = Message(
    "tools.missing_albums.not_opened",
    "Your browser did not open. The address is {url}",
    "Missing albums, after Open on MusicBrainz failed.",
    fields={"url": "text"},
)
MISSING_ALBUMS_PAGE = Message(
    "tools.missing_albums.page",
    "MusicBrainz page",
    "Missing albums, name of a web address in the folded details.",
)
MISSING_ALBUMS_EXPORT_TIP = Message(
    "tools.missing_albums.export_tip",
    "Saves the listed albums as a CSV file, once the whole discography was read.",
    "Missing albums, tip of Export as CSV.",
)
MISSING_ALBUMS_NO_ANSWER = Message(
    "tools.missing_albums.no_answer",
    "MusicBrainz did not answer; Continue tries again.",
    "Missing albums, why the check paused by itself.",
)
MISSING_ALBUMS_BAD_PAGE = Message(
    "tools.missing_albums.bad_page",
    "MusicBrainz sent a page that could not be read; Continue tries again.",
    "Missing albums, why the check paused by itself.",
)
MISSING_ALBUMS_EMPTY_PAGE = Message(
    "tools.missing_albums.empty_page",
    "MusicBrainz sent an empty page before the end; Continue tries again.",
    "Missing albums, why the check paused by itself.",
)

# Give back lost approvals ------------------------------------------------------------------------

LOST_APPROVALS_HELP_OPEN = Message(
    "tools.lost_approvals.help_open",
    "Open Approved in Review shows just those files in the list.",
    "Desktop Help, opening restored approvals.",
)
LOST_APPROVALS_NAME = Message(
    "tools.lost_approvals.name",
    "Give back lost approvals",
    "The tool's name in Tools. Until 0.9.8: Approvals put back by a failed Apply.",
)
LOST_APPROVALS_SUBTITLE = Message(
    "tools.lost_approvals.subtitle",
    "Files an old failed Apply put back, still marked as written",
    "Give back lost approvals, one line under the tool's name.",
)
LOST_APPROVALS_START = Message(
    "tools.lost_approvals.start",
    "Before version 0.8.62, an Apply that stopped part-way put its files back as they were, but "
    "left their approvals marked as used. Check finds those files. Giving an approval back "
    "changes only BeatNeat's records, never a file.",
    "Give back lost approvals, before the first check.",
)
LOST_APPROVALS_BACK = Message(
    "tools.lost_approvals.back",
    "Can be given back",
    "Give back lost approvals, filter chip with a count.",
)
LOST_APPROVALS_GONE = Message(
    "tools.lost_approvals.gone",
    "No longer in the Library",
    "Give back lost approvals, filter chip with a count, and the badge of such a file.",
)
LOST_APPROVALS_TRACK = Message(
    "tools.lost_approvals.track", "Track", "Give back lost approvals, column: title and artist."
)
LOST_APPROVALS_APPROVED = Message(
    "tools.lost_approvals.approved",
    "Approved",
    "Give back lost approvals, column: the values you approved.",
)
LOST_APPROVALS_HAPPENED = Message(
    "tools.lost_approvals.happened", "What happened", "Give back lost approvals, column."
)
LOST_APPROVALS_FOUND = Message(
    "tools.lost_approvals.found",
    "{n} approved file shows as written, though nothing was written",
    "Give back lost approvals, heading of the result.",
    plural="{n} approved files show as written, though nothing was written",
    fields={"n": "number"},
)
LOST_APPROVALS_NONE = Message(
    "tools.lost_approvals.none",
    "No approval needs giving back",
    "Give back lost approvals, heading of the result.",
)
LOST_APPROVALS_FROM_ONE = Message(
    "tools.lost_approvals.from_one",
    "From one Apply on {date} that stopped at file {position}. This check wrote nothing.",
    "Give back lost approvals, below the heading of the result.",
    fields={"date": "date", "position": "number"},
)
LOST_APPROVALS_PLACE = Message(
    "tools.lost_approvals.place",
    "Put back, file {position} of {count}",
    "Give back lost approvals, a cell: the place of the file in the Apply that failed.",
    fields={"position": "number", "count": "number"},
)
LOST_APPROVALS_PUT_BACK = Message(
    "tools.lost_approvals.put_back",
    "Put back",
    "Give back lost approvals, a cell: a failed Apply put the file back.",
)
LOST_APPROVALS_INTERRUPTED = Message(
    "tools.lost_approvals.interrupted",
    "Put back after an interruption",
    "Give back lost approvals, a cell: BeatNeat put the file back at its next start.",
)
LOST_APPROVALS_YOU = Message(
    "tools.lost_approvals.you",
    "You approved these values on {date}.",
    "Give back lost approvals, detail pane.",
    fields={"date": "date"},
)
LOST_APPROVALS_STORY = Message(
    "tools.lost_approvals.story",
    "On {date} an Apply wrote this file, then stopped at another one and put it back from its "
    "backup.",
    "Give back lost approvals, detail pane.",
    fields={"date": "date"},
)
LOST_APPROVALS_STORY_PLACE = Message(
    "tools.lost_approvals.story_place",
    "On {date} an Apply of {count} files wrote this one as file {position}, stopped at file "
    "{failed} and put this one back from its backup.",
    "Give back lost approvals, detail pane.",
    fields={"date": "date", "count": "number", "position": "number", "failed": "number"},
)
LOST_APPROVALS_STORY_INTERRUPTED = Message(
    "tools.lost_approvals.story_interrupted",
    "On {date} BeatNeat put back this file, because the Apply that wrote it was interrupted.",
    "Give back lost approvals, detail pane.",
    fields={"date": "date"},
)
LOST_APPROVALS_USED = Message(
    "tools.lost_approvals.used",
    "The approval stayed marked as used.",
    "Give back lost approvals, detail pane, after what happened to the file.",
)
LOST_APPROVALS_PROOF = Message(
    "tools.lost_approvals.proof",
    "The file still holds exactly its bytes from before the Apply. Nothing newer was decided "
    "about it.",
    "Give back lost approvals, detail pane, why the approval can be given back.",
)
LOST_APPROVALS_LEFT_NEWER = Message(
    "tools.lost_approvals.left_newer",
    "Something newer",
    "Give back lost approvals, badge of a file left out: decided or written again since.",
)
LOST_APPROVALS_LEFT_CHANGED = Message(
    "tools.lost_approvals.left_changed",
    "File changed",
    "Give back lost approvals, badge of a file left out: its contents or place changed.",
)
LOST_APPROVALS_LEFT_UNDONE = Message(
    "tools.lost_approvals.left_undone",
    "Undone by you",
    "Give back lost approvals, badge of a file left out: you used Undo on its write.",
)
LOST_APPROVALS_LEFT_KEPT = Message(
    "tools.lost_approvals.left_kept",
    "Kept its approval",
    "Give back lost approvals, badge of a file left out: there is nothing to give back.",
)
LOST_APPROVALS_LEFT_UNFINISHED = Message(
    "tools.lost_approvals.left_unfinished",
    "Apply not finished",
    "Give back lost approvals, badge of a file left out: its Apply still waits in Activity.",
)
LOST_APPROVALS_LEFT_UNPROVED = Message(
    "tools.lost_approvals.left_unproved",
    "Not proven",
    "Give back lost approvals, badge of a file left out: nothing proves what it was approved for.",
)
LOST_APPROVALS_REASON_AWAY = Message(
    "tools.lost_approvals.reason_away",
    "Its drive or share cannot be reached now. Connect it, then check again.",
    "Give back lost approvals, why an approval is not offered. Must match the service's sentence.",
)
LOST_APPROVALS_REASON_NOT_AT_SCAN = Message(
    "tools.lost_approvals.reason_not_at_scan",
    "The last scan did not find this file. Connect its drive or scan its folder, then check again.",
    "Give back lost approvals, why an approval is not offered. Must match the service's sentence.",
)
LOST_APPROVALS_APPLY = Message(
    "tools.lost_approvals.apply",
    "Give back {n} approval…",
    "Give back lost approvals, the button that asks once.",
    plural="Give back {n} approvals…",
    fields={"n": "number"},
)
LOST_APPROVALS_CONFIRM = Message(
    "tools.lost_approvals.confirm",
    "Each file is approved and ready to write in Review again. No file is written. Undo marks "
    "the approvals as used again.",
    "Give back lost approvals, the one question before the records change.",
)
LOST_APPROVALS_OTHER_NOW = Message(
    "tools.lost_approvals.other_now",
    "{n} approval is no longer the one the list shows, so it is left out. Check again.",
    "Give back lost approvals, confirmation.",
    plural="{n} approvals are no longer the ones the list shows, so they are left out. "
    "Check again.",
    fields={"n": "number"},
)
LOST_APPROVALS_DONE = Message(
    "tools.lost_approvals.done",
    "{n} approval given back. It waits in Review's Approved queue. No file was written.",
    "Give back lost approvals, result.",
    plural="{n} approvals given back. They wait in Review's Approved queue. No file was written.",
    fields={"n": "number"},
)
LOST_APPROVALS_OPEN = Message(
    "tools.lost_approvals.open",
    "Open Approved in Review",
    "Give back lost approvals, button on the result card.",
)
LOST_APPROVALS_UNDONE = Message(
    "tools.lost_approvals.undone",
    "{n} approval is marked as used again. No file was written.",
    "Give back lost approvals, result of Undo.",
    plural="{n} approvals are marked as used again. No file was written.",
    fields={"n": "number"},
)
LOST_APPROVALS_STAYED = Message(
    "tools.lost_approvals.stayed",
    "{n} changed since and stays as it is.",
    "Give back lost approvals, result of Undo.",
    plural="{n} changed since and stay as they are.",
    fields={"n": "number"},
)

# MusicBrainz check -------------------------------------------------------------------------------

_MATCHES = "Check matched tracks against MusicBrainz. "
MATCHES_SUBTITLE = Message(
    "tools.matches.subtitle",
    "What MusicBrainz corrected since your tracks were matched",
    _MATCHES + "The line below the title.",
)
MATCHES_AGE = Message(
    "tools.matches.age", "Check", _MATCHES + "Caption of a drop-down: Matches older than 90 days."
)
MATCHES_AGE_TIP = Message(
    "tools.matches.age_tip",
    "How old a match must be. A check counts as a new match. Settings has the same choice.",
    _MATCHES + "Tip of the drop-down.",
)
MATCHES_AGE_ACTION = Message(
    "tools.matches.age_action",
    "choose which matches to check",
    _MATCHES + "Continues: This window can't … now.",
)
MATCHES_AGE_FAILED = Message(
    "tools.matches.age_failed",
    "The choice could not be saved. {error}",
    _MATCHES + "Red card after the drop-down was changed.",
    fields={"error": "text"},
)
MATCHES_SAFE_MODE = Message(
    "tools.matches.safe_mode",
    "Safe Mode saves no settings.",
    _MATCHES + "Why the choice in the drop-down was not kept.",
)
MATCHES_AGAIN = Message(
    "tools.matches.again",
    "Check {n} matched track again",
    _MATCHES + "Every match is selected after a completed run.",
    plural="Check {n} matched tracks again",
    fields={"n": "number"},
)
MATCHES_DUE = Message(
    "tools.matches.due",
    "{n} track is due for a check",
    _MATCHES + "Headline before a check.",
    plural="{n} tracks are due for a check",
    fields={"n": "number"},
)
MATCHES_SELECTED = Message(
    "tools.matches.selected",
    "Only selected tracks with a match are eligible. Requests go to {target}",
    "MusicBrainz check of selected tracks, followed by the request rate.",
    fields={"target": "text"},
)
MATCHES_TAKES = Message(
    "tools.matches.takes",
    "{requests}: {time}",
    _MATCHES + "{requests} ends for example with: Requests go to musicbrainz.org at 1 request per "
    "second. {time} is for example: about 8 min. A full stop follows.",
    fields={"requests": "text", "time": "text"},
)
MATCHES_SELECTED_NONE = Message(
    "tools.matches.selected_none",
    "None of the selected tracks has a match to check",
    _MATCHES + "Result when none of the selected tracks is matched.",
)
MATCHES_NONE_DUE = Message(
    "tools.matches.none_due",
    "No match is old enough to check now. To check anyway, choose newer matches above.",
    _MATCHES + "Headline, while Check is off.",
)
MATCHES_NONE_FOUND = Message(
    "tools.matches.none_found",
    "No track that is due for a check can be found now",
    _MATCHES + "Headline, while Check is off. How many, and why, follows.",
)
MATCHES_NONE_MATCHED = Message(
    "tools.matches.none_matched",
    "No track is matched to MusicBrainz yet",
    _MATCHES + "Headline, while Check is off.",
)
MATCHES_NONE_MATCHED_NOTE = Message(
    "tools.matches.none_matched_note",
    "A track is matched when you approve and apply its MusicBrainz proposal in Review.",
    _MATCHES + "Under that headline.",
)
MATCHES_CHECK = Message(
    "tools.matches.check",
    "Check {n} track",
    _MATCHES + "Button.",
    plural="Check {n} tracks",
    fields={"n": "number"},
)
MATCHES_CHECK_TIP = Message(
    "tools.matches.check_tip",
    "Compares each track with MusicBrainz as it is today. No file changes.",
    _MATCHES + "Tip of the button.",
)
MATCHES_START_OVER = Message(
    "tools.matches.start_over", "Start over…", _MATCHES + "Button while a check is paused."
)
MATCHES_START_OVER_TIP = Message(
    "tools.matches.start_over_tip",
    "Ends the paused check and starts a new one. It asks first.",
    _MATCHES + "Tip of that button.",
)
MATCHES_STARTED_WITH = Message(
    "tools.matches.started_with",
    "Continue goes on with the choice it was started with ({age}); Start over uses the new one.",
    _MATCHES + "On a paused check, once the drop-down was changed. The age is a choice of it.",
    fields={"age": "text"},
)
MATCHES_SETTINGS = Message(
    "tools.matches.settings",
    "Open Settings",
    _MATCHES + "Button beside: Turn on online lookups and MusicBrainz first.",
)
MATCHES_TRY_AGAIN = Message(
    "tools.matches.try_again", "Try again", _MATCHES + "Button in a red card."
)
MATCHES_FACT_TRACKS = Message(
    "tools.matches.fact_tracks",
    "{n} track",
    _MATCHES + "Small line under a step: how many were checked.",
    plural="{n} tracks",
    fields={"n": "number"},
)
MATCHES_FACT_PROPOSALS = Message(
    "tools.matches.fact_proposals",
    "{n} new proposal",
    _MATCHES + "Small line under a step.",
    plural="{n} new proposals",
    fields={"n": "number"},
)
MATCHES_RUNNING = Message(
    "tools.matches.running", "Checking matched tracks", _MATCHES + "Title of the running line."
)
MATCHES_LEAVE = Message(
    "tools.matches.leave",
    "You can leave this page; the check goes on.",
    _MATCHES + "Under the progress bar.",
)
MATCHES_LEAVE_HERE = Message(
    "tools.matches.leave_here",
    "You can leave this page; the check goes on. Closing BeatNeat pauses it.",
    _MATCHES + "Under the progress bar.",
)
MATCHES_CANCELLED = Message(
    "tools.matches.cancelled",
    "The check was cancelled. Its proposals stay in Review.",
    _MATCHES + "After Cancel.",
)
MATCHES_CHECKED = Message(
    "tools.matches.checked",
    "Checked {done} of {total} matched tracks",
    _MATCHES + "Under the result's title. When it was, for example 2 h ago, follows after a dot.",
    fields={"done": "number", "total": "number"},
)
MATCHES_SAME = Message(
    "tools.matches.same",
    "{n} unchanged",
    _MATCHES + "Under the result's title: tracks MusicBrainz has nothing new for.",
    plural="{n} unchanged",
    fields={"n": "number"},
)
MATCHES_NOTHING = Message(
    "tools.matches.nothing",
    "MusicBrainz has nothing new for these tracks",
    _MATCHES + "Title of the result when there is no proposal.",
)
MATCHES_NO_NEW = Message(
    "tools.matches.no_new",
    "No new proposals",
    _MATCHES + "Title of the result when some tracks could not be compared; the reasons follow.",
)
MATCHES_NEVER_AGAIN = Message(
    "tools.matches.never_again",
    "Fields you changed yourself and changes you rejected are never proposed again.",
    _MATCHES + "Beside the button that opens Review.",
)
_MATCHES_LEFT = _MATCHES + "One reason why checked tracks got no proposal."
MATCHES_LEFT_REST = Message(
    "tools.matches.left_rest",
    "{n} has not been checked.",
    _MATCHES_LEFT
    + " Also on the Research page: tracks of the chosen folder or of the Library that "
    "the run did not take.",
    plural="{n} have not been checked.",
    fields={"n": "number"},
)
MATCHES_LEFT_OFFERED = Message(
    "tools.matches.left_offered",
    "{n} has only changes that were proposed before.",
    _MATCHES_LEFT,
    plural="{n} have only changes that were proposed before.",
    fields={"n": "number"},
)
MATCHES_LEFT_FIRST = Message(
    "tools.matches.left_first",
    "{n} was read for the first time; the next check compares it.",
    _MATCHES_LEFT,
    plural="{n} were read for the first time; the next check compares them.",
    fields={"n": "number"},
)
MATCHES_LEFT_REVIEW = Message(
    "tools.matches.left_review",
    "{n} already waits in Review or is being researched.",
    _MATCHES_LEFT,
    plural="{n} already wait in Review or are being researched.",
    fields={"n": "number"},
)
MATCHES_LEFT_MOVED = Message(
    "tools.matches.left_moved",
    "{n} changed or was not available during the check.",
    _MATCHES_LEFT,
    plural="{n} changed or were not available during the check.",
    fields={"n": "number"},
)
MATCHES_LEFT_UNSURE = Message(
    "tools.matches.left_unsure",
    "{n} has a change that is too unsure for Review.",
    _MATCHES_LEFT,
    plural="{n} have changes that are too unsure for Review.",
    fields={"n": "number"},
)
MATCHES_LEFT_ANSWER = Message(
    "tools.matches.left_answer",
    "{n} got no usable answer from MusicBrainz.",
    _MATCHES_LEFT,
    plural="{n} got no usable answer from MusicBrainz.",
    fields={"n": "number"},
)
MATCHES_REPLACED = Message(
    "tools.matches.replaced",
    "{n} recording was merged or removed on MusicBrainz. It gets no proposal; research finds "
    "its current recording.",
    _MATCHES + "Card below the result.",
    plural="{n} recordings were merged or removed on MusicBrainz. They get no proposal; "
    "research finds their current recordings.",
    fields={"n": "number"},
)
MATCHES_RESEARCH = Message(
    "tools.matches.research",
    "Research {n} track",
    _MATCHES + "Button in that card.",
    plural="Research {n} tracks",
    fields={"n": "number"},
)

# Results that wait in Review (Research and the MusicBrainz check) --------------------------------

_HANDOFF = "The result card of a tool that sends proposals to Review. "
HANDOFF_WAIT = Message(
    "tools.handoff.wait",
    "{n} proposal waits in Review",
    _HANDOFF + "Its title.",
    plural="{n} proposals wait in Review",
    fields={"n": "number"},
)
HANDOFF_DECIDED = Message(
    "tools.handoff.decided",
    "Its {n} proposal is decided",
    _HANDOFF + "Its title once nothing waits any more.",
    plural="All {n} proposals are decided",
    fields={"n": "number"},
)
HANDOFF_OPEN = Message(
    "tools.handoff.open",
    "Open {n} in Review",
    _HANDOFF + "Button. The number is how many proposals it opens.",
    plural="Open {n} in Review",
    fields={"n": "number"},
)
HANDOFF_OPEN_TIP = Message(
    "tools.handoff.open_tip",
    "Opens Review with these tracks selected. You approve each change there.",
    _HANDOFF + "Tip of the button.",
)
HANDOFF_OPENING = Message(
    "tools.handoff.opening",
    "Opening…",
    _HANDOFF + "The button while it looks up the tracks.",
)
HANDOFF_READING = Message(
    "tools.handoff.reading",
    "Reading the newest proposals…",
    _HANDOFF + "On the Review page, until the rows of these tracks are read.",
)
HANDOFF_PAUSED_AT = Message(
    "tools.handoff.paused_at",
    "Paused at {done} of {total}",
    _HANDOFF + "Title of the line while the check is paused.",
    fields={"done": "number", "total": "number"},
)
HANDOFF_SO_FAR = Message(
    "tools.handoff.so_far",
    "{n} proposal so far",
    _HANDOFF + "Ends the progress line.",
    plural="{n} proposals so far",
    fields={"n": "number"},
)
HANDOFF_NO_FILE = Message(
    "tools.handoff.no_file", "no file changed", _HANDOFF + "Ends the line under that title."
)
HANDOFF_WHAT = Message("tools.handoff.what", "What changed", _HANDOFF + "Column of the result.")
HANDOFF_TRACKS = Message("tools.handoff.tracks", "Tracks", _HANDOFF + "Column of the result.")
HANDOFF_EXAMPLE = Message(
    "tools.handoff.example", "For example", _HANDOFF + "Column of the result."
)
HANDOFF_TITLES = Message("tools.handoff.titles", "Titles", _HANDOFF + "Row of the result.")
HANDOFF_ARTISTS = Message(
    "tools.handoff.artists", "Artist credits", _HANDOFF + "Row of the result."
)
HANDOFF_ALBUMS = Message("tools.handoff.albums", "Albums", _HANDOFF + "Row of the result.")
HANDOFF_DATES = Message("tools.handoff.dates", "Release dates", _HANDOFF + "Row of the result.")

# Folder artwork ----------------------------------------------------------------------------------

FOLDER_ART_SUBTITLE = Message(
    "tools.folder_art.subtitle",
    "Better covers for each album folder",
    "Folder artwork, the line below the title.",
)
FOLDER_ART_START = Message(
    "tools.folder_art.start",
    "Check compares the image in each album folder with the covers in its tracks, and shows "
    "where a better cover is waiting. Nothing is written.",
    "Folder artwork, before the first check.",
)
FOLDER_ART_LOOK_IN = Message(
    "tools.folder_art.look_in",
    "Look in",
    "Folder artwork, caption of the folder field.",
)
FOLDER_ART_LOOK_IN_HINT = Message(
    "tools.folder_art.look_in_hint",
    "All library folders",
    "Folder artwork, in the empty folder field.",
)
FOLDER_ART_LOOK_IN_TIP = Message(
    "tools.folder_art.look_in_tip",
    "Checks this folder. Leave it empty to check every library folder.",
    "Folder artwork, tip of the folder field.",
)
FOLDER_ART_DEEP = Message(
    "tools.folder_art.deep",
    "{folder}, with subfolders",
    "Folder artwork, what a check covers.",
    fields={"folder": "text"},
)
FOLDER_ART_FLAT = Message(
    "tools.folder_art.flat",
    "Only {folder}",
    "Folder artwork, what a check covers.",
    fields={"folder": "text"},
)
FOLDER_ART_COVERS_ALL = Message(
    "tools.folder_art.covers_all",
    "Checks the folders with an image file in {folders}.",
    "Folder artwork, under the scope. The library folders are named.",
    fields={"folders": "text"},
)
FOLDER_ART_COVERS_BELOW = Message(
    "tools.folder_art.covers_below",
    "Checks every folder below it that holds an image file.",
    "Folder artwork, under the scope, for one folder and its subfolders.",
)
FOLDER_ART_COVERS_ONE = Message(
    "tools.folder_art.covers_one",
    "Checks this folder, with or without an image file.",
    "Folder artwork, under the scope, for one folder.",
)
FOLDER_ART_COVERS_NONE = Message(
    "tools.folder_art.covers_none",
    "No library folder is saved. Choose a folder first.",
    "Folder artwork, under the scope.",
)
FOLDER_ART_COVERS_AWAY = Message(
    "tools.folder_art.covers_away",
    "Not checked, because the last scan could not reach: {folders}.",
    "Folder artwork, under the scope, after the sentence that names the library folders it checks. "
    "One library folder or more, separated by commas.",
    fields={"folders": "text"},
)
FOLDER_ART_SHOW = Message(
    "tools.folder_art.show",
    "Show",
    "Folder artwork, spoken name of the filter chips.",
)
FOLDER_ART_CHIP_WAITING_TIP = Message(
    "tools.folder_art.chip_waiting_tip",
    "Folders with a cover for you to look at.",
    "Folder artwork, tip of a filter chip.",
)
FOLDER_ART_CHIP_CLEAR = Message(
    "tools.folder_art.chip_clear",
    "Clearly better covers",
    "Folder artwork, filter chip with a count.",
)
FOLDER_ART_CHIP_CLEAR_TIP = Message(
    "tools.folder_art.chip_clear_tip",
    "Every track has the same picture, only smaller.",
    "Folder artwork, tip of a filter chip.",
)
FOLDER_ART_CHIP_CHOSEN = Message(
    "tools.folder_art.chip_chosen",
    "Chosen",
    "Folder artwork, filter chip with a count, and the state on a card.",
)
FOLDER_ART_CHIP_CHOSEN_TIP = Message(
    "tools.folder_art.chip_chosen_tip",
    "Apply writes these covers.",
    "Folder artwork, tip of a filter chip.",
)
FOLDER_ART_CHIP_KEPT = Message(
    "tools.folder_art.chip_kept",
    "Kept",
    "Folder artwork, filter chip with a count, and the state on a card.",
)
FOLDER_ART_CHIP_KEPT_TIP = Message(
    "tools.folder_art.chip_kept_tip",
    "You keep the cover these folders have.",
    "Folder artwork, tip of a filter chip.",
)
FOLDER_ART_CHIP_SKIPPED = Message(
    "tools.folder_art.chip_skipped",
    "Skipped",
    "Folder artwork, filter chip with a count, and the state on a card.",
)
FOLDER_ART_CHIP_SKIPPED_TIP = Message(
    "tools.folder_art.chip_skipped_tip",
    "Folders you left for later.",
    "Folder artwork, tip of a filter chip.",
)
FOLDER_ART_CHIP_SHARED = Message(
    "tools.folder_art.chip_shared",
    "Shared by several albums",
    "Folder artwork, filter chip with a count.",
)
FOLDER_ART_CHIP_SHARED_TIP = Message(
    "tools.folder_art.chip_shared_tip",
    "One folder holds several albums, so one image cannot fit them all.",
    "Folder artwork, tip of a filter chip.",
)
FOLDER_ART_CHIP_CURRENT_TIP = Message(
    "tools.folder_art.chip_current_tip",
    "Every track and the folder have the best cover found.",
    "Folder artwork, tip of a filter chip.",
)
FOLDER_ART_CHIP_OUT = Message(
    "tools.folder_art.chip_out",
    "No cover offered",
    "Folder artwork, filter chip with a count, and the state on a card.",
)
FOLDER_ART_CHIP_OUT_TIP = Message(
    "tools.folder_art.chip_out_tip",
    "Folders BeatNeat offers no cover for. Choose one to see why.",
    "Folder artwork, tip of a filter chip.",
)
FOLDER_ART_FOUND = Message(
    "tools.folder_art.found",
    "{n} folder to look at",
    "Folder artwork, the result of a check.",
    plural="{n} folders to look at",
    fields={"n": "number"},
)
FOLDER_ART_FOUND_NONE = Message(
    "tools.folder_art.found_none",
    "No folder needs a new cover",
    "Folder artwork, the result of a check.",
)
FOLDER_ART_NO_IMAGES = Message(
    "tools.folder_art.no_images",
    "No folder here has an image file",
    "Folder artwork, the result of a check. The chosen scope holds no folder that the tool checks.",
)
FOLDER_ART_OPEN_ALBUM = Message(
    "tools.folder_art.open_album",
    "{n} without one clear album",
    "Folder artwork, the result of a check: folders whose tracks name no single album, so their "
    'covers were not compared. It stands beside other counts, such as "2 could not be read".',
    plural="{n} without one clear album",
    fields={"n": "number"},
)
FOLDER_ART_CHECKED = Message(
    "tools.folder_art.checked",
    "{n} folder checked",
    "Folder artwork, under the result of a check.",
    plural="{n} folders checked",
    fields={"n": "number"},
)
FOLDER_ART_CHECK_PAUSED = Message(
    "tools.folder_art.check_paused",
    "The check stopped early",
    "Folder artwork, the result of a check that was paused or cancelled.",
)
FOLDER_ART_APPLY = Message(
    "tools.folder_art.apply",
    "Write covers to {n} track…",
    "Folder artwork, button.",
    plural="Write covers to {n} tracks…",
    fields={"n": "number"},
)
FOLDER_ART_CARD_SIZES = Message(
    "tools.folder_art.card_sizes",
    "{now} → {new} px",
    "Folder artwork, on a card: the size of the cover now and new.",
    fields={"now": "text", "new": "text"},
)
FOLDER_ART_CARD_ONLY = Message(
    "tools.folder_art.card_only",
    "{now} px",
    "Folder artwork, on a card: the size of the only cover.",
    fields={"now": "text"},
)
FOLDER_ART_CARD_FIRST = Message(
    "tools.folder_art.card_first",
    "No cover → {new} px",
    "Folder artwork, on a card: the folder has no cover yet.",
    fields={"new": "text"},
)
FOLDER_ART_CARD_NONE = Message(
    "tools.folder_art.card_none",
    "No cover found",
    "Folder artwork, on a card.",
)
FOLDER_ART_CARD_ALBUMS = Message(
    "tools.folder_art.card_albums",
    "{n} album",
    "Folder artwork, on the card of a folder that several albums share.",
    plural="{n} albums",
    fields={"n": "number"},
)
FOLDER_ART_CARD_SHARED = Message(
    "tools.folder_art.card_shared",
    "Shared",
    "Folder artwork, the state on the card of a folder that several albums share.",
)
FOLDER_ART_CARD_SPOKEN = Message(
    "tools.folder_art.card_spoken",
    "{album}. {covers}. {state}.",
    "Folder artwork, what a screen reader says for a card.",
    fields={"album": "text", "covers": "text", "state": "text"},
)
FOLDER_ART_SHEET = Message(
    "tools.folder_art.sheet",
    "Folders with their cover now and new",
    "Folder artwork, spoken name of the cards.",
)
FOLDER_ART_CLEAR_TITLE = Message(
    "tools.folder_art.clear_title",
    "{n} folder gets the same picture, larger.",
    "Folder artwork, above the cards of the clear upgrades.",
    plural="{n} folders get the same picture, larger.",
    fields={"n": "number"},
)
FOLDER_ART_CLEAR_NOTE = Message(
    "tools.folder_art.clear_note",
    "Choosing them all is a decision. Nothing is written until Apply.",
    "Folder artwork, above the cards of the clear upgrades.",
)
FOLDER_ART_CLEAR_BUTTON = Message(
    "tools.folder_art.clear_button",
    "Use the new cover for {n} folder",
    "Folder artwork, button.",
    plural="Use the new cover for all {n} folders",
    fields={"n": "number"},
)
FOLDER_ART_DRAWER_TRACKS = Message(
    "tools.folder_art.drawer_tracks",
    "{n} track",
    "Folder artwork, beside the album name.",
    plural="{n} tracks",
    fields={"n": "number"},
)
FOLDER_ART_IN_TRACKS = Message(
    "tools.folder_art.in_tracks",
    "{size}, in the tracks",
    "Folder artwork, under a picture: its size and where it is.",
    fields={"size": "text"},
)
FOLDER_ART_FROM = Message(
    "tools.folder_art.from",
    "{size}, {source}",
    "Folder artwork, under a picture: its size and the file or the service it is from.",
    fields={"size": "text", "source": "text"},
)
FOLDER_ART_NEW = Message(
    "tools.folder_art.new",
    "New",
    "Folder artwork, above the new cover.",
)
FOLDER_ART_TILE_NOW = Message(
    "tools.folder_art.tile_now",
    "The cover now. Shows it in full size.",
    "Folder artwork, what a screen reader says for the picture, and its tip.",
)
FOLDER_ART_TILE_NEW = Message(
    "tools.folder_art.tile_new",
    "The new cover. Shows it in full size.",
    "Folder artwork, what a screen reader says for the picture, and its tip.",
)
FOLDER_ART_SHARED_OWN = Message(
    "tools.folder_art.shared_own",
    "Each album's own cover",
    "Folder artwork, under the pictures of the albums that share a folder.",
)
FOLDER_ART_SHARED_WITHOUT = Message(
    "tools.folder_art.shared_without",
    "{n} album has no cover",
    "Folder artwork, under the pictures of the albums that share a folder.",
    plural="{n} albums have no cover",
    fields={"n": "number"},
)
FOLDER_ART_ALBUM_LINE = Message(
    "tools.folder_art.album_line",
    "{album}, {artist}",
    "Folder artwork, one album of a folder that several albums share.",
    fields={"album": "text", "artist": "text"},
)
FOLDER_ART_THIS_FOLDER = Message(
    "tools.folder_art.this_folder",
    "What Apply writes for this folder",
    "Folder artwork, what a screen reader says before the list.",
)
FOLDER_ART_KEEP_IT_TIP = Message(
    "tools.folder_art.keep_it_tip",
    "Keep the cover this folder has (N).",
    "Folder artwork, tip.",
)
FOLDER_ART_SKIP_IT_TIP = Message(
    "tools.folder_art.skip_it_tip",
    "Leave this folder for later (S).",
    "Folder artwork, tip.",
)
FOLDER_ART_AGAIN_TIP = Message(
    "tools.folder_art.again_tip",
    "Take back the decision on this folder (U).",
    "Folder artwork, tip.",
)
FOLDER_ART_READING_IMAGE = Message(
    "tools.folder_art.reading_image",
    "Reading the image…",
    "Folder artwork, while the chosen file is read.",
)
FOLDER_ART_FOUND_OTHER = Message(
    "tools.folder_art.found_other",
    "New pictures were found for {folder}. Choose its card to see them.",
    "Folder artwork, a search ended while another folder was selected.",
    fields={"folder": "text"},
)
FOLDER_ART_USE_IT = Message(
    "tools.folder_art.use_it",
    "Use it",
    "Folder artwork, button: choose the new cover for this folder.",
)
FOLDER_ART_USE_IT_TIP = Message(
    "tools.folder_art.use_it_tip",
    "Choose the new cover for this folder (A). Nothing is written until Apply.",
    "Folder artwork, tip.",
)
FOLDER_ART_KEEP_IT = Message(
    "tools.folder_art.keep_it",
    "Keep",
    "Folder artwork, button: keep the cover the folder has.",
)
FOLDER_ART_SKIP_IT = Message(
    "tools.folder_art.skip_it",
    "Skip",
    "Folder artwork, button: decide on this folder later.",
)
FOLDER_ART_AGAIN = Message(
    "tools.folder_art.again",
    "Decide again",
    "Folder artwork, button: take back the decision on this folder.",
)
FOLDER_ART_OTHERS = Message(
    "tools.folder_art.others",
    "Other covers",
    "Folder artwork, button that opens a menu.",
)
FOLDER_ART_OTHERS_TIP = Message(
    "tools.folder_art.others_tip",
    "Another picture for this folder.",
    "Folder artwork, tip.",
)
FOLDER_ART_KEYS = Message(
    "tools.folder_art.keys",
    "Keys: A uses it, N keeps, S skips, U decides again. J and K go to the next and the "
    "previous folder.",
    "Folder artwork, under the buttons.",
)
FOLDER_ART_PICK_FOUND = Message(
    "tools.folder_art.pick_found",
    "Pick from the {n} picture found…",
    "Folder artwork, menu.",
    plural="Pick from the {n} pictures found…",
    fields={"n": "number"},
)
FOLDER_ART_PICK_TITLE = Message(
    "tools.folder_art.pick_title",
    "Pictures found in this folder",
    "Folder artwork, title of a window.",
)
FOLDER_ART_LOOK_UP = Message(
    "tools.folder_art.look_up",
    "Look up album covers online",
    "Folder artwork, menu.",
)
FOLDER_ART_LOOK_UP_OFF = Message(
    "tools.folder_art.look_up_off",
    "Online lookups are off in Settings.",
    "Folder artwork, why a menu entry is off.",
)
FOLDER_ART_STAND_IN_FIND = Message(
    "tools.folder_art.stand_in_find",
    "Find a stand-in picture",
    "Folder artwork, menu.",
)
FOLDER_ART_STAND_IN_TIP = Message(
    "tools.folder_art.stand_in_tip",
    "For an album without any cover: a photo of the artist, or a picture that fits the title.",
    "Folder artwork, tip.",
)
FOLDER_ART_OWN_IMAGE = Message(
    "tools.folder_art.own_image",
    "Use my own image…",
    "Folder artwork, menu.",
)
FOLDER_ART_COPY_TO = Message(
    "tools.folder_art.copy_to",
    "Copy to {n} other folder of this album…",
    "Folder artwork, menu: also put the new album image there.",
    plural="Copy to the {n} other folders of this album…",
    fields={"n": "number"},
)
FOLDER_ART_COPY_OFF = Message(
    "tools.folder_art.copy_off",
    "Turn on Copy shared album images in Settings to use this.",
    "Folder artwork, why the copy entry is off. The setting has this name.",
)
FOLDER_ART_COPY_NONE = Message(
    "tools.folder_art.copy_none",
    "This cover makes no new album image, so there is nothing to copy.",
    "Folder artwork, why the copy entry is off.",
)
FOLDER_ART_STOP = Message(
    "tools.folder_art.stop",
    "Stop",
    "Folder artwork, button beside a search.",
)
FOLDER_ART_STOPPED = Message(
    "tools.folder_art.stopped",
    "The search was stopped. Nothing changed.",
    "Folder artwork.",
)
FOLDER_ART_ALSO_ALL = Message(
    "tools.folder_art.also_all",
    "Also writes, for every chosen folder",
    "Folder artwork, heading of two check boxes.",
)
FOLDER_ART_BOX_IMAGE = Message(
    "tools.folder_art.box_image",
    "The full-size image in the folder",
    "Folder artwork, check box.",
)
FOLDER_ART_BOX_IMAGE_TIP = Message(
    "tools.folder_art.box_image_tip",
    "When the cover in the tracks is scaled down, the album folder keeps the full-size picture.",
    "Folder artwork, tip of the check box.",
)
FOLDER_ART_BOX_PLEX = Message(
    "tools.folder_art.box_plex",
    "The Plex poster",
    "Folder artwork, check box.",
)
FOLDER_ART_BOX_PLEX_TIP = Message(
    "tools.folder_art.box_plex_tip",
    "Plex shows the new cover after the write.",
    "Folder artwork, tip of the check box.",
)
FOLDER_ART_BEST_SMALL = Message(
    "tools.folder_art.best_small",
    "The best cover found is {size} px, under your {value} px. Use it anyway, or keep looking.",
    "Folder artwork. Your {value} px is the preferred size in Settings.",
    fields={"size": "text", "value": "number"},
)
FOLDER_ART_BEST_HAS = Message(
    "tools.folder_art.best_has",
    "Every track already has the best cover found. It is {size} px, under your {value} px. Look "
    "for a larger one, or keep it.",
    "Folder artwork. Your {value} px is the preferred size in Settings.",
    fields={"size": "text", "value": "number"},
)
FOLDER_ART_USE_SMALL = Message(
    "tools.folder_art.use_small",
    "Use {size} px",
    "Folder artwork, button: accept a cover under the preferred size.",
    fields={"size": "text"},
)
FOLDER_ART_NOT_ONE = Message(
    "tools.folder_art.not_one",
    "BeatNeat could not tell that these tracks are one album, so it offers no cover.",
    "Folder artwork, why a folder is left out.",
)
FOLDER_ART_BY_HAND = Message(
    "tools.folder_art.by_hand",
    "You manage this folder by hand, so BeatNeat leaves it as it is.",
    "Folder artwork, why a folder is left out.",
)
FOLDER_ART_NO_TRACKS = Message(
    "tools.folder_art.no_tracks",
    "This folder holds an image and no tracks, so there is no cover to compare.",
    "Folder artwork, why a folder gets no cover.",
)
FOLDER_ART_FILES_UNREAD = Message(
    "tools.folder_art.files_unread",
    "{n} file in this folder could not be read, so BeatNeat offers no cover.",
    "Folder artwork, why a folder is left out. The file is a track or an image.",
    plural="{n} files in this folder could not be read, so BeatNeat offers no cover.",
    fields={"n": "number"},
)
FOLDER_ART_FOLDER_UNREAD = Message(
    "tools.folder_art.folder_unread",
    "BeatNeat could not read this folder: {reason}",
    "Folder artwork, why a folder is left out. The reason comes from the system, for example "
    '"Access is denied".',
    fields={"reason": "text"},
)
FOLDER_ART_ROOT_AWAY = Message(
    "tools.folder_art.root_away",
    "BeatNeat can't reach this library folder, so its folders were not checked. Connect it, then "
    "scan your library.",
    "Folder artwork, why a library folder is left out.",
)
FOLDER_ART_TOO_MANY = Message(
    "tools.folder_art.too_many",
    "This folder has more than {value} tracks, so BeatNeat offers no cover.",
    "Folder artwork, why a folder is left out.",
    fields={"value": "number"},
)
FOLDER_ART_TRACKS_DIFFER = Message(
    "tools.folder_art.tracks_differ",
    "These tracks have different covers. Choose the right one.",
    "Folder artwork, why a folder is listed.",
)
FOLDER_ART_TRACKS_NONE = Message(
    "tools.folder_art.tracks_none",
    "The tracks have no cover yet.",
    "Folder artwork, why a folder is listed.",
)
FOLDER_ART_TRACKS_SOME = Message(
    "tools.folder_art.tracks_some",
    "{n} track has no cover yet.",
    "Folder artwork, why a folder is listed.",
    plural="{n} tracks have no cover yet.",
    fields={"n": "number"},
)
FOLDER_ART_LOOK = Message(
    "tools.folder_art.look",
    "Compare the two covers, then use the new one or keep yours.",
    "Folder artwork, why a folder is listed.",
)
FOLDER_ART_SHARED_WHY = Message(
    "tools.folder_art.shared_why",
    "{folder} holds {n} album that shares its image, so Plex can show the same poster for all "
    "of them.",
    "Folder artwork, about a folder with several albums.",
    plural="{folder} holds {n} albums that share its image, so Plex can show the same poster "
    "for all of them.",
    fields={"folder": "text", "n": "number"},
)
FOLDER_ART_SHARED_GONE = Message(
    "tools.folder_art.shared_gone",
    "{folder} holds {n} album and no shared image.",
    "Folder artwork, about a folder with several albums.",
    plural="{folder} holds {n} albums and no shared image.",
    fields={"folder": "text", "n": "number"},
)
FOLDER_ART_SHARED_MANUAL = Message(
    "tools.folder_art.shared_manual",
    "{folder} holds {n} album. You manage it by hand, so BeatNeat leaves its image and its "
    "posters as they are.",
    "Folder artwork, about a folder with several albums.",
    plural="{folder} holds {n} albums. You manage it by hand, so BeatNeat leaves its image and "
    "its posters as they are.",
    fields={"folder": "text", "n": "number"},
)
FOLDER_ART_SHARED_MOVE = Message(
    "tools.folder_art.shared_move",
    "Move the shared image to recovery…",
    "Folder artwork, button.",
)
FOLDER_ART_SHARED_ALL = Message(
    "tools.folder_art.shared_all",
    "Show all {n} album…",
    "Folder artwork, button.",
    plural="Show all {n} albums…",
    fields={"n": "number"},
)
FOLDER_ART_RECOVER_ONE = Message(
    "tools.folder_art.recover_one",
    "Move this folder's shared image to recovery…",
    "Folder artwork, More menu.",
)
FOLDER_ART_RECOVER_ONE_TIP = Message(
    "tools.folder_art.recover_one_tip",
    "Check both paths before confirming. Choose Show all files to copy them.",
    "Folder artwork, tip.",
)
FOLDER_ART_RECOVER_MANY = Message(
    "tools.folder_art.recover_many",
    "Move the listed shared images to recovery…",
    "Folder artwork, More menu. Listed: the folders the chip shows.",
)
FOLDER_ART_RECOVER_MANY_TIP = Message(
    "tools.folder_art.recover_many_tip",
    "For every listed folder that several albums share. It asks first.",
    "Folder artwork, tip.",
)
FOLDER_ART_RECOVER_TITLE = Message(
    "tools.folder_art.recover_title",
    "Move {n} shared image to recovery",
    "Folder artwork, title of the confirmation.",
    plural="Move {n} shared images to recovery",
    fields={"n": "number"},
)
FOLDER_ART_RECOVERED = Message(
    "tools.folder_art.recovered",
    "Moved {n} shared image to recovery.",
    "Folder artwork, after the move.",
    plural="Moved {n} shared images to recovery.",
    fields={"n": "number"},
)
FOLDER_ART_RECOVER_UNDO = Message(
    "tools.folder_art.recover_undo",
    "Undo brings back the images last moved to the recovery folder.",
    "Folder artwork, when the tool opens after such a move.",
)
FOLDER_ART_RECOVER_BACK = Message(
    "tools.folder_art.recover_back",
    "Bring the shared images back",
    "Folder artwork, title of the confirmation of Undo.",
)
FOLDER_ART_RECOVER_FIRST = Message(
    "tools.folder_art.recover_first",
    "Move the shared image to recovery first",
    "Folder artwork, why a Plex poster can't be repaired yet.",
)
FOLDER_ART_NO_FOLDER = Message(
    "tools.folder_art.no_folder",
    "Choose a folder to compare its covers.",
    "Folder artwork, in the empty pane.",
)
FOLDER_ART_WAIT_CHECK = Message(
    "tools.folder_art.wait_check",
    "Available when the check ends.",
    "Folder artwork, why a button is off.",
)
FOLDER_ART_CHECK_FIRST = Message(
    "tools.folder_art.check_first",
    "Check the folder first.",
    "Folder artwork.",
)
FOLDER_ART_CHANGED_SINCE = Message(
    "tools.folder_art.changed_since",
    "The cover changed since the check. Check again.",
    "Folder artwork.",
)
FOLDER_ART_SOURCE_CHANGED = Message(
    "tools.folder_art.source_changed",
    "The track that holds the chosen cover changed since the check. Check again.",
    "Folder artwork.",
)
FOLDER_ART_PLAN_CHANGED = Message(
    "tools.folder_art.plan_changed",
    "The preview for {folder} has changed. Check the folder again.",
    "An evicted picture was planned again and no longer matches the confirmation.",
    fields={"folder": "text"},
)
FOLDER_ART_LEFT_OUT = Message(
    "tools.folder_art.left_out",
    "{n} chosen folder is left out:",
    "Folder artwork, in the confirmation, above the reasons.",
    plural="{n} chosen folders are left out:",
    fields={"n": "number"},
)
FOLDER_ART_LEFT_CHANGED = Message(
    "tools.folder_art.left_changed",
    "{folder}: the cover of {n} track is not the one the check showed.",
    "Folder artwork, why a folder is left out of the write.",
    plural="{folder}: the covers of {n} tracks are not the ones the check showed.",
    fields={"folder": "text", "n": "number"},
)
FOLDER_ART_LEFT_UNREAD = Message(
    "tools.folder_art.left_unread",
    "{folder}: a track can't be read now.",
    "Folder artwork, why a folder is left out of the write.",
    fields={"folder": "text"},
)
FOLDER_ART_LEFT_NO_UNDO = Message(
    "tools.folder_art.left_no_undo",
    "{folder}: Settings no longer keep the old covers, so this can't be undone.",
    "Folder artwork, why a folder is left out of the write.",
    fields={"folder": "text"},
)
FOLDER_ART_STAYS_ONE_ALBUM = Message(
    "tools.folder_art.stays_one_album",
    "It holds one album now, so its image stays.",
    "Folder artwork, why a folder's shared image is not moved.",
)
FOLDER_ART_STAYS_NO_ALBUM = Message(
    "tools.folder_art.stays_no_album",
    "Its tracks name no album, so its image stays.",
    "Folder artwork, why a folder's shared image is not moved.",
)
FOLDER_ART_STAYS_NO_TRACKS = Message(
    "tools.folder_art.stays_no_tracks",
    "It has no tracks now, so its image stays.",
    "Folder artwork, why a folder's shared image is not moved.",
)
FOLDER_ART_STAYS_NO_IMAGE = Message(
    "tools.folder_art.stays_no_image",
    "It has no shared image now.",
    "Folder artwork, why nothing in a folder is moved.",
)
FOLDER_ART_KEEPS_NONE = Message(
    "tools.folder_art.keeps_none",
    "No Undo: Settings keep no backup of the old covers.",
    "Folder artwork, below what a write does.",
)
FOLDER_ART_POSTER_NO_UNDO = Message(
    "tools.folder_art.poster_no_undo",
    "BeatNeat can't undo a poster change in Plex.",
    "Folder artwork, in the confirmation of the poster repair.",
)
FOLDER_ART_WROTE_IN = Message(
    "tools.folder_art.wrote_in",
    "Wrote covers to {n} track in {folders}. Each one is verified.",
    "Folder artwork, after a write.",
    plural="Wrote covers to {n} tracks in {folders}. Each one is verified.",
    fields={"n": "number", "folders": "text"},
)
FOLDER_ART_FOLDERS = Message(
    "tools.folder_art.folders",
    "{n} folder",
    "Folder artwork, inside a sentence.",
    plural="{n} folders",
    fields={"n": "number"},
)
FOLDER_ART_UNSURE = Message(
    "tools.folder_art.unsure",
    "This folder was not checked again after the last write. Check again to go on.",
    "Folder artwork, why a folder takes no decision.",
)
FOLDER_ART_PLANNING = Message(
    "tools.folder_art.planning",
    "Reading the folders…",
    "Folder artwork, while a move of images or new Plex posters are planned.",
)

# Folder artwork and Write a cover ----------------------------------------------------------------

COVER_LEFT_CHECK_AGAIN = Message(
    "tools.cover_write.left_check_again",
    "Check again to see it as it is now.",
    "Folder artwork and Write a cover, after the reason why a folder or a track is left out.",
)
COVER_LEFT_PICTURE = Message(
    "tools.cover_write.left_picture",
    "The picture changed after you saw it. Look at it again before you use it.",
    "Folder artwork and Write a cover, why a folder or an album is left out of the write.",
)
COVER_RUN_CANCELLED = Message(
    "tools.cover_write.run_cancelled",
    "Cancelled. Nothing was changed.",
    "Folder artwork and Write a cover, when the work was cancelled in Activity before it began.",
)
COVER_RUN_NOTHING = Message(
    "tools.cover_write.run_nothing",
    "Nothing was changed.",
    "Folder artwork and Write a cover, after the word Cancelled.",
)
COVER_RUN_PAUSED = Message(
    "tools.cover_write.run_paused",
    "Paused in Activity. Continue or cancel it there.",
    "Folder artwork and Write a cover, when the work was paused in Activity before it began.",
)
COVER_RUN_LOST = Message(
    "tools.cover_write.run_lost",
    "The covers may still be written. Activity shows what was done.",
    "Folder artwork and Write a cover, after the reason why the background server gave no answer.",
)
COVER_PLEX_ALSO = Message(
    "tools.cover_write.plex_also",
    "Also updates {n} poster in Plex. Undo brings back the covers in your songs and folders, not "
    "the Plex poster.",
    "Folder artwork and Write a cover, a line of the confirmation.",
    plural="Also updates {n} posters in Plex. Undo brings back the covers in your songs and "
    "folders, not the Plex posters.",
    fields={"n": "number"},
)
COVER_PLEX_ALSO_ONLY = Message(
    "tools.cover_write.plex_also_only",
    "Also updates {n} poster in Plex.",
    "Folder artwork and Write a cover, a line of the confirmation of a write without Undo.",
    plural="Also updates {n} posters in Plex.",
    fields={"n": "number"},
)
COVER_PLEX_UPDATED = Message(
    "tools.cover_write.plex_updated",
    "Updated {n} poster in Plex.",
    "Folder artwork and Write a cover, after a write.",
    plural="Updated {n} posters in Plex.",
    fields={"n": "number"},
)
COVER_PLEX_MISSING = Message(
    "tools.cover_write.plex_missing",
    "Plex does not have {n} of these albums.",
    "Folder artwork and Write a cover, after a write.",
    plural="Plex does not have {n} of these albums.",
    fields={"n": "number"},
)
COVER_PLEX_OPEN = Message(
    "tools.cover_write.plex_open",
    "{n} poster in Plex was not updated. {reason}",
    "Folder artwork and Write a cover, after a write. The reason is a sentence.",
    plural="{n} posters in Plex were not updated. {reason}",
    fields={"n": "number", "reason": "text"},
)
COVER_PLEX_NOT_ASKED = Message(
    "tools.cover_write.plex_not_asked",
    "The posters in Plex were not updated.",
    "Folder artwork and Write a cover, after a write that could not update Plex.",
)
COVER_PLEX_AFTER_UNDO = Message(
    "tools.cover_write.plex_after_undo",
    "The posters in Plex stay as they are. To update them too, choose Sync with Plex for these "
    "songs in Library.",
    "Folder artwork and Write a cover, after an Undo. Sync with Plex is a command of Library.",
)

# Write a cover -----------------------------------------------------------------------------------

COVER_CARDS_SUBTITLE = Message(
    "tools.write_cover.subtitle",
    "A front cover for the tracks you selected",
    "Write a cover, the line below the title.",
)
COVER_CARDS_START = Message(
    "tools.write_cover.start",
    "Check reads the front covers that these tracks have now. Nothing is written.",
    "Write a cover, before the first check.",
)
COVER_CARDS_START_EMPTY = Message(
    "tools.write_cover.start_empty",
    "Choose songs in Library, browse for files or drop songs here. Then check their covers.",
    "Write a cover, opened without tracks.",
)
COVER_CHOOSE_LIBRARY = Message(
    "tools.write_cover.choose_library",
    "Choose in Library",
    "Pick the songs to check.",
)
COVER_LIBRARY_HELP = Message(
    "tools.write_cover.library_help",
    "Select songs, then open Write a cover with Ctrl+K, the menu or a right-click.",
    "How to return from Library.",
)
COVER_SITE = Message(
    "tools.write_cover.site",
    "This site isn't allowed. BeatNeat takes covers only from Cover Art Archive, Apple, Deezer, "
    "Discogs and Wikimedia Commons. Save the picture and choose Image file.",
    "Write a cover. The picture address is outside the allowed sites.",
)
COVER_BAD_PICTURE = Message(
    "tools.write_cover.bad_picture",
    "BeatNeat couldn't read this picture. Choose another picture.",
    "Write a cover. The picture could not be checked.",
)
COVER_OTHER_ARTIST_IMAGE = Message(
    "tools.write_cover.other_artist_image",
    "Another picture of the artist",
    "Alternative to a front cover.",
)
COVER_TITLE_IMAGE = Message(
    "tools.write_cover.title_image",
    "Title as text",
    "A cover made from the title.",
)
COVER_DROP = Message(
    "tools.write_cover.drop",
    "Drop songs here",
    "Empty list in Write a cover.",
)
COVER_SONGS = Message(
    "tools.write_cover.songs",
    "Chosen songs",
    "List and file chooser in Write a cover.",
)
COVER_MIXED = Message(
    "tools.write_cover.mixed",
    "Mixed",
    "The tracks on this album have different covers.",
)
COVER_FREQUENT = Message(
    "tools.write_cover.frequent",
    "Most common",
    "The picture on the most songs in the album.",
)
COVER_USE_MAIN = Message(
    "tools.write_cover.use_main",
    "Use this one for all…",
    "Open the review of a mixed album with the most common picture.",
)
COVER_PUT_BACK = Message(
    "tools.write_cover.put_back",
    "Putting back {done} of {total}",
    "Cover Undo progress.",
    fields={"done": "number", "total": "number"},
)
COVER_BYTES = Message(
    "tools.write_cover.bytes",
    "{n} bytes",
    "Size of a picture.",
    fields={"n": "number"},
)
COVER_FOLDER_KEEP = Message(
    "tools.write_cover.keep",
    "The full-size picture is already in the folder. It stays there.",
    "Write a cover. The matching file is kept.",
)
COVER_FOLDER_NONE = Message(
    "tools.write_cover.none",
    "No separate picture is needed. The songs get the full-size picture.",
    "Write a cover. No change of size.",
)
COVER_FOLDER_PLAN = Message(
    "tools.write_cover.folder_plan",
    "Also save the full-size picture as {name}.",
    "Write a cover. Planned folder picture.",
    fields={"name": "text"},
)
COVER_FOLDER_DONE = Message(
    "tools.write_cover.folder_done",
    "Saved the full-size picture as {name}.",
    "Write a cover. Confirmed folder picture.",
    fields={"name": "text"},
)
COVER_FOLDER_CHECK = Message(
    "tools.write_cover.folder_check",
    "The folder picture could not be confirmed. Check Activity.",
    "Write a cover. Incomplete write.",
)
COVER_CARDS_SCOPE = Message(
    "tools.write_cover.scope",
    "{n} track you selected",
    "Write a cover, what a check covers.",
    plural="{n} tracks you selected",
    fields={"n": "number"},
)
COVER_CARDS_NOT_CHECKED = Message(
    "tools.write_cover.not_checked",
    "Not checked",
    "Write a cover, in place of a picture when the track could not be read.",
)
COVER_CARDS_PARTIAL = Message(
    "tools.write_cover.partial",
    "Checked {done} of {n} track for a front cover",
    "Write a cover, number of tracks checked when some were skipped or could not be read.",
    plural="Checked {done} of {n} tracks for front covers",
    fields={"done": "number", "n": "number"},
)
COVER_CARDS_READS = Message(
    "tools.write_cover.reads",
    "Tracks",
    "Write a cover, the label before a choice: only this track, or the whole album of this track.",
)
COVER_CARDS_ONLY = Message(
    "tools.write_cover.only",
    "Only this track",
    "Write a cover, a choice of what the check reads.",
)
COVER_CARDS_INCLUDE = Message(
    "tools.write_cover.include",
    "The whole album of this track",
    "Write a cover, a choice of what the check reads.",
)
COVER_CARDS_INCLUDE_TIP = Message(
    "tools.write_cover.include_tip",
    "Check also reads the tracks whose tags name the same album and album artist.",
    "Write a cover, hint of the choice of the whole album.",
)
COVER_CARDS_ALBUMS = Message(
    "tools.write_cover.albums",
    "{n} album",
    "Write a cover, what a check found.",
    plural="{n} albums",
    fields={"n": "number"},
)
COVER_CARDS_TRACKS = Message(
    "tools.write_cover.tracks",
    "{n} track",
    "Write a cover, beside an album's name.",
    plural="{n} tracks",
    fields={"n": "number"},
)
COVER_CARDS_APPLY = Message(
    "tools.write_cover.apply",
    "Write covers to {n} track…",
    "Write a cover, the Apply button.",
    plural="Write covers to {n} tracks…",
    fields={"n": "number"},
)
COVER_CARDS_LIST = Message(
    "tools.write_cover.list",
    "Albums",
    "Write a cover, name of the list of cards for a screen reader.",
)
COVER_CARDS_NOW_SEVERAL = Message(
    "tools.write_cover.now_several",
    "{n} different covers",
    "Write a cover, below the picture of the covers now.",
    plural="{n} different covers",
    fields={"n": "number"},
)
COVER_CARDS_WITHOUT = Message(
    "tools.write_cover.without",
    "{n} track without a cover",
    "Write a cover, below the picture of the covers now.",
    plural="{n} tracks without a cover",
    fields={"n": "number"},
)
COVER_CARDS_SCALED = Message(
    "tools.write_cover.scaled",
    "{size}, scaled down from {source}",
    "Write a cover, below the new cover.",
    fields={"size": "text", "source": "text"},
)
COVER_CARDS_TILE_NOW = Message(
    "tools.write_cover.tile_now",
    "The cover now. Shows both covers in full size.",
    "Write a cover, tip of the picture.",
)
COVER_CARDS_TILE_NEW = Message(
    "tools.write_cover.tile_new",
    "The new cover. Shows both covers in full size.",
    "Write a cover, tip of the picture.",
)
COVER_CARDS_TILE_ASK = Message(
    "tools.write_cover.tile_ask",
    "Choose a cover for this album.",
    "Write a cover, tip of the empty picture.",
)
COVER_CARDS_HINT = Message(
    "tools.write_cover.hint",
    "Pick one online, a saved cover, an image file or a web address.",
    "Write a cover, on an album without a new cover.",
)
COVER_CARDS_ANOTHER = Message(
    "tools.write_cover.another",
    "Choose another cover",
    "Write a cover, button on an album that has a new cover.",
)
COVER_CARDS_GET = Message(
    "tools.write_cover.get",
    "{n} track gets it",
    "Write a cover, part of a line about an album's tracks.",
    plural="{n} tracks get it",
    fields={"n": "number"},
)
COVER_CARDS_HAVE = Message(
    "tools.write_cover.have",
    "{n} already has it",
    "Write a cover, part of a line about an album's tracks.",
    plural="{n} already have it",
    fields={"n": "number"},
)
COVER_CARDS_LARGER = Message(
    "tools.write_cover.larger",
    "{n} has a larger cover and keeps it",
    "Write a cover, part of a line about an album's tracks.",
    plural="{n} have a larger cover and keep it",
    fields={"n": "number"},
)
COVER_CARDS_NOT_TICKED = Message(
    "tools.write_cover.not_ticked",
    "{n} not ticked",
    "Write a cover, part of a line about an album's tracks.",
    plural="{n} not ticked",
    fields={"n": "number"},
)
COVER_CARDS_OUT = Message(
    "tools.write_cover.out",
    "{n} left out",
    "Write a cover, part of a line about an album's tracks.",
    plural="{n} left out",
    fields={"n": "number"},
)
COVER_CARDS_TRIM = Message(
    "tools.write_cover.trim",
    "{n} trimmed first",
    "Write a cover, part of a line about an album's tracks: the incomplete last audio frame is "
    "cut off before the cover is written.",
    plural="{n} trimmed first",
    fields={"n": "number"},
)
COVER_CARDS_NO_UNDO = Message(
    "tools.write_cover.no_undo",
    "Settings keep no backup of the old cover, so this can't be undone. Tick it to write it.",
    "Write a cover, why a track starts without a tick.",
)
COVER_CARDS_WAIT = Message(
    "tools.write_cover.wait",
    "{n} waits for your tick (no Undo)",
    "Write a cover, part of a line about an album's tracks.",
    plural="{n} wait for your tick (no Undo)",
    fields={"n": "number"},
)
COVER_CARDS_LEFT_OUT = Message(
    "tools.write_cover.left_out",
    "{n} ticked track is left out:",
    "Write a cover, in the confirmation, above the reasons.",
    plural="{n} ticked tracks are left out:",
    fields={"n": "number"},
)
COVER_CARDS_LEFT_CHANGED = Message(
    "tools.write_cover.left_changed",
    "{track}: it changed since the check.",
    "Write a cover, why a track is left out of the write.",
    fields={"track": "text"},
)
COVER_CARDS_LEFT_UNREAD = Message(
    "tools.write_cover.left_unread",
    "{track}: it can't be read now.",
    "Write a cover, why a track is left out of the write.",
    fields={"track": "text"},
)
COVER_CARDS_LEFT_ALBUM = Message(
    "tools.write_cover.left_album",
    "{album}: {reason}",
    "Write a cover, why an album is left out of the write.",
    fields={"album": "text", "reason": "text"},
)
COVER_CARDS_LEFT_TRIM = Message(
    "tools.write_cover.left_trim",
    "A track now needs its incomplete last frame trimmed.",
    "Write a cover, why an album is left out of the write.",
)
COVER_CARDS_LEFT_NO_UNDO = Message(
    "tools.write_cover.left_no_undo",
    "Settings no longer keep the old covers, so this can't be undone.",
    "Write a cover, why an album is left out of the write.",
)
COVER_CARDS_LEFT_LARGER = Message(
    "tools.write_cover.left_larger",
    "A track has a larger cover now than the check showed.",
    "Write a cover, why an album is left out of the write.",
)
COVER_CARDS_BATCH = Message(
    "tools.write_cover.batch",
    "{n} more track does not fit into this Apply. It stays ticked for the next one.",
    "Write a cover, first line of the confirmation.",
    plural="{n} more tracks do not fit into this Apply. They stay ticked for the next one.",
    fields={"n": "number"},
)
COVER_CARDS_NONE_RESTORED = Message(
    "tools.write_cover.none_restored",
    "No cover was put back.",
    "Write a cover, after an Undo that failed.",
)
COVER_CARDS_SHOW = Message(
    "tools.write_cover.show",
    "Show {n} track",
    "Write a cover, opens the list of an album's tracks.",
    plural="Show {n} tracks",
    fields={"n": "number"},
)
COVER_CARDS_HIDE = Message(
    "tools.write_cover.hide",
    "Hide the tracks",
    "Write a cover, closes the list of an album's tracks.",
)
COVER_CARDS_TRACK_LIST = Message(
    "tools.write_cover.track_list",
    "Tracks of {album}",
    "Write a cover, name of the list for a screen reader.",
    fields={"album": "text"},
)
COVER_CARDS_KEEPS = Message(
    "tools.write_cover.keeps",
    "Its cover is larger than the new {size} one, so it keeps its own. Tick it to replace it "
    "anyway.",
    "Write a cover, below a track with a larger cover.",
    fields={"size": "text"},
)
CHOOSER_ALBUM = Message(
    "tools.chooser.album",
    "In this album",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_CHOOSER = Message(
    "tools.chooser.chooser",
    "Choose a cover",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_ON = Message(
    "tools.chooser.on",
    "On {n} song",
    "Shared album cover chooser in Review, Covers and Albums.",
    plural="On {n} songs",
    fields={"n": "number"},
)
CHOOSER_COMMON = Message(
    "tools.chooser.common",
    "Most common",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_SMALL = Message(
    "tools.chooser.small",
    "Small",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_KEPT = Message(
    "tools.chooser.kept",
    "Kept by you",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_SAME = Message(
    "tools.chooser.same",
    "Same picture",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_EDITION = Message(
    "tools.chooser.edition",
    "Another edition",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_ENLARGED = Message(
    "tools.chooser.enlarged",
    "Looks enlarged",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_FROM = Message(
    "tools.chooser.from",
    "from this album",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_COMPARE = Message(
    "tools.chooser.compare",
    "Compare large",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_COMPARISON = Message(
    "tools.chooser.comparison",
    "Compare the covers",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_SPACE = Message(
    "tools.chooser.space",
    "Press Space to switch pictures",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_CHOOSE = Message(
    "tools.chooser.choose",
    "Choose this one",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_GETS = Message(
    "tools.chooser.gets",
    "{n} song gets this cover",
    "Shared album cover chooser in Review, Covers and Albums.",
    plural="{n} songs get this cover",
    fields={"n": "number"},
)
CHOOSER_HAVE = Message(
    "tools.chooser.have",
    "{n} has it already",
    "Shared album cover chooser in Review, Covers and Albums.",
    plural="{n} have it already",
    fields={"n": "number"},
)
CHOOSER_STAYS = Message(
    "tools.chooser.stays",
    "{n} stays as you kept it",
    "Shared album cover chooser in Review, Covers and Albums.",
    plural="{n} stay as you kept them",
    fields={"n": "number"},
)
CHOOSER_CHANGE = Message(
    "tools.chooser.change",
    "Change {title} too. You kept its cover.",
    "Shared album cover chooser in Review, Covers and Albums.",
    fields={"title": "text"},
)
CHOOSER_SETTINGS = Message(
    "tools.chooser.settings",
    "Cover settings",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_SHARED = Message(
    "tools.chooser.shared",
    "One set of choices for Review, Covers and Albums.",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_WHERE = Message(
    "tools.chooser.where",
    "Where to look",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_HOW = Message(
    "tools.chooser.how",
    "How to choose",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_BEST = Message(
    "tools.chooser.best",
    "Choose the best one for me",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_RANK = Message(
    "tools.chooser.rank",
    "The highest ranked cover is marked. You still confirm.",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_MINIMUM = Message(
    "tools.chooser.minimum",
    "Smallest cover worth writing",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_SIDE = Message(
    "tools.chooser.side",
    "Measured on the shorter side",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_BELOW = Message(
    "tools.chooser.below",
    "Call a cover small below",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_LABEL = Message(
    "tools.chooser.label",
    "The Small label in Albums, Review and Covers",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_TIES = Message(
    "tools.chooser.ties",
    "When two covers are equally common",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_COMPILATIONS = Message(
    "tools.chooser.compilations",
    "Compilations",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_ASK = Message(
    "tools.chooser.ask",
    "Ask me",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_LEAVE = Message(
    "tools.chooser.leave",
    "Leave them",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_INCLUDE = Message(
    "tools.chooser.include",
    "Include them",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_ALL = Message(
    "tools.chooser.all",
    "All cover settings",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_ENABLED = Message(
    "tools.chooser.enabled",
    "On",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_DISABLED = Message(
    "tools.chooser.disabled",
    "Off",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_CONFIDENT = Message(
    "tools.chooser.confident",
    "Only strong matches",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_CHECKING = Message(
    "tools.chooser.checking",
    "Reading the covers…",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_FAILED = Message(
    "tools.chooser.failed",
    "Could not load the pictures. Try again.",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_PARTIAL = Message(
    "tools.chooser.partial",
    "Some covers could not be checked.",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_NONE = Message(
    "tools.chooser.none",
    "No covers in this album",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_EMPTY = Message(
    "tools.chooser.empty",
    "No pictures found",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_PREVIEW = Message(
    "tools.chooser.preview",
    "Show picture",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_MORE = Message(
    "tools.chooser.more",
    "More",
    "Shared album cover chooser in Review, Covers and Albums.",
)
CHOOSER_STOP = Message(
    "tools.chooser.stop",
    "Stop",
    "Shared album cover chooser in Review, Covers and Albums.",
)

COVER_CARDS_ONLINE = Message(
    "tools.write_cover.online",
    "Found online",
    "Write a cover, a tab with covers from online sources.",
)
COVER_CARDS_SAVED = Message(
    "tools.write_cover.saved",
    "Saved covers",
    "Write a cover, a tab with covers chosen before.",
)
COVER_CARDS_FILE = Message(
    "tools.write_cover.file",
    "Image file",
    "Write a cover, a tab to choose a picture on this PC.",
)
COVER_CARDS_ADDRESS = Message(
    "tools.write_cover.address",
    "Web address",
    "Write a cover, a tab to enter the address of a picture.",
)
COVER_CARDS_SERVER = Message(
    "tools.write_cover.server",
    "This window only reads. The server can write a cover from an image file. Switch to writing "
    "to use the other sources.",
    "Write a cover, in a tab that is off.",
)
COVER_CARDS_SEARCHES = Message(
    "tools.write_cover.searches",
    "Searches for {what}",
    "Write a cover, album, artist and date.",
    fields={"what": "text"},
)
COVER_CARDS_CHANGE_SEARCH = Message(
    "tools.write_cover.change_search",
    "Change the search",
    "Write a cover, shows the fields of the search.",
)
COVER_CARDS_STOP = Message(
    "tools.write_cover.stop",
    "Stop",
    "Write a cover, ends a search.",
)
COVER_CARDS_STOPPED = Message(
    "tools.write_cover.stopped",
    "Stopped. The cover stays as it was.",
    "Write a cover, after Stop.",
)
COVER_CARDS_USE = Message(
    "tools.write_cover.use",
    "Use this cover",
    "Write a cover, button.",
)
COVER_CARDS_PICK = Message(
    "tools.write_cover.pick",
    "{n} cover found. Click it to use it.",
    "Write a cover, after a search.",
    plural="{n} covers found. Click one to use it.",
    fields={"n": "number"},
)
COVER_CARDS_PICK_STAND_IN = Message(
    "tools.write_cover.pick_stand_in",
    "{n} image can stand in. Click it to use it.",
    "Write a cover, after a search for images that stand in for a missing cover.",
    plural="{n} images can stand in. Click one to use it.",
    fields={"n": "number"},
)
COVER_CARDS_PICK_SAVED = Message(
    "tools.write_cover.pick_saved",
    "Click a saved cover to use it.",
    "Write a cover, in the tab of saved covers.",
)
COVER_CARDS_MORE = Message(
    "tools.write_cover.more",
    "Show {n} more album",
    "Write a cover, button below the cards.",
    plural="Show {n} more albums",
    fields={"n": "number"},
)
COVER_CARDS_NOT_SHOWN = Message(
    "tools.write_cover.not_shown",
    "{n} album is not shown yet.",
    "Write a cover, below the cards.",
    plural="{n} albums are not shown yet.",
    fields={"n": "number"},
)
COVER_CARDS_UNSURE = Message(
    "tools.write_cover.unsure",
    "Not checked again after the last write. Check again to go on.",
    "Write a cover, why a track of a card can't be ticked.",
)

# Read cover facts --------------------------------------------------------------------------------

COVER_FACTS_SUBTITLE = Message(
    "tools.cover_facts.subtitle",
    "Size, type and fingerprint of each track's cover",
    "Read cover facts, the line below the title. A fingerprint tells two pictures apart.",
)
COVER_FACTS_PERCENT = Message(
    "tools.cover_facts.percent",
    "{percent}% of your tracks have cover facts",
    "Read cover facts, heading of the page: how much of the Library was read.",
    fields={"percent": "number"},
)
COVER_FACTS_NO_TRACKS = Message(
    "tools.cover_facts.no_tracks",
    "Your library has no tracks yet. Scan a folder first.",
    "Read cover facts, when there is nothing to read.",
)
COVER_FACTS_COVERAGE_BAR = Message(
    "tools.cover_facts.coverage_bar",
    "Tracks with cover facts",
    "Read cover facts, spoken name of the bar that shows how much was read.",
)
COVER_FACTS_WITH = Message(
    "tools.cover_facts.with",
    "read",
    "Read cover facts, below a number: so many tracks have cover facts.",
)
COVER_FACTS_WITHOUT = Message(
    "tools.cover_facts.without",
    "to read",
    "Read cover facts, below a number: so many tracks have no cover facts yet.",
)
COVER_FACTS_CHANGED = Message(
    "tools.cover_facts.changed",
    "changed since they were read",
    "Read cover facts, below a number: so many files changed and are read again.",
)
COVER_FACTS_UNREADABLE = Message(
    "tools.cover_facts.unreadable",
    "could not be read",
    "Read cover facts, below a number: so many tracks have a tag or a picture nobody can read.",
)
COVER_FACTS_LAST = Message(
    "tools.cover_facts.last",
    "Last read {when}",
    "Read cover facts, when cover facts were last stored. For example: Last read today 22:10.",
    fields={"when": "text"},
)
COVER_FACTS_NOTE = Message(
    "tools.cover_facts.note",
    "Only the picture in each file's tags is read, never the audio. No file changes. Scans "
    "and writes can keep the facts up to date afterwards: choose it in Settings.",
    "Read cover facts, below the numbers.",
)
COVER_FACTS_SETTINGS = Message(
    "tools.cover_facts.settings",
    "Cover facts in Settings",
    "Read cover facts, button that opens Settings.",
)
COVER_FACTS_SETTINGS_TIP = Message(
    "tools.cover_facts.settings_tip",
    "Opens Settings where you choose whether scans and writes read cover facts.",
    "Read cover facts, tip of the button Cover facts in Settings.",
)
COVER_FACTS_SCOPE = Message(
    "tools.cover_facts.scope",
    "Tracks without cover facts",
    "Read cover facts, small line under the step Scope.",
)
COVER_FACTS_READY = Message(
    "tools.cover_facts.ready",
    "{n} track to read",
    "Read cover facts, small line under the step Check, and heading beside the button.",
    plural="{n} tracks to read",
    fields={"n": "number"},
)
COVER_FACTS_NOTHING_LEFT = Message(
    "tools.cover_facts.nothing_left",
    "Every track was read",
    "Read cover facts, small line under the step Check.",
)
COVER_FACTS_NO_MORE = Message(
    "tools.cover_facts.no_more",
    "No track is left to read.",
    "Read cover facts, when some tracks could not be read. They are counted after it.",
)
COVER_FACTS_CANT_READ = Message(
    "tools.cover_facts.cant_read",
    "{n} track has a tag or a picture that can't be read. It is tried again when its file changes.",
    "Read cover facts, in the result and beside the button.",
    plural="{n} tracks have a tag or a picture that can't be read. They are tried again when "
    "their files change.",
    fields={"n": "number"},
)
COVER_FACTS_SCAN_ERRORS = Message(
    "tools.cover_facts.scan_errors",
    "{n} file was left out: the last scan could not read it.",
    "Read cover facts, in the result and beside the button.",
    plural="{n} files were left out: the last scan could not read them.",
    fields={"n": "number"},
)
COVER_FACTS_NOT_FOUND = Message(
    "tools.cover_facts.not_found",
    "{n} file was left out: the last scan did not find it.",
    "Read cover facts, in the result and beside the button.",
    plural="{n} files were left out: the last scan did not find them.",
    fields={"n": "number"},
)
COVER_FACTS_EMPTY = Message(
    "tools.cover_facts.empty",
    "No tracks yet",
    "Read cover facts, small line under the step Check when the Library is empty.",
)
COVER_FACTS_FOR = Message(
    "tools.cover_facts.for",
    "For Albums' cover filters",
    "Read cover facts, small line under the step Review: what the facts are for.",
)
COVER_FACTS_READ = Message(
    "tools.cover_facts.read",
    "Read {n} track",
    "Read cover facts, the button that starts the read. An action, not a result.",
    plural="Read {n} tracks",
    fields={"n": "number"},
)
COVER_FACTS_HERE = Message(
    "tools.cover_facts.here",
    "Runs in this window. While BeatNeat writes files, the read waits.",
    "Read cover facts, beside the button that starts the read.",
)
COVER_FACTS_ON_SERVER = Message(
    "tools.cover_facts.on_server",
    "Runs on the background server. This page follows its progress.",
    "Read cover facts, beside the button that starts the read, in a window that only reads.",
)
COVER_FACTS_SERVER = Message(
    "tools.cover_facts.server",
    "background server",
    "Read cover facts, after the name of the running step: where it runs.",
)
COVER_FACTS_KEPT = Message(
    "tools.cover_facts.kept",
    "What was read is kept, also after you close BeatNeat. Home and the activity strip offer "
    "the same Continue.",
    "Read cover facts, while the read is paused.",
)
COVER_FACTS_SMALL = Message(
    "tools.cover_facts.small",
    "Show {n} album with a small cover",
    "Read cover facts, button beside the result. Opens Albums.",
    plural="Show {n} albums with a small cover",
    fields={"n": "number"},
)
COVER_FACTS_MIXED = Message(
    "tools.cover_facts.mixed",
    "Show {n} album with mixed covers",
    "Read cover facts, button beside the result. Opens Albums. The tracks of such an album "
    "have different pictures.",
    plural="Show {n} albums with mixed covers",
    fields={"n": "number"},
)
COVER_FACTS_NO_ALBUMS = Message(
    "tools.cover_facts.no_albums",
    "No album has a small cover or mixed covers.",
    "Read cover facts, after the sentence about the finished read.",
)

# Ask Deezer (Settings) ---------------------------------------------------------------------------

ASK_DEEZER_FIELD = Message(
    "tools.deezer.field",
    "Ask Deezer",
    "Settings, name of a switch above Deezer requests per second. Deezer is a music service.",
)
ASK_DEEZER_SWITCH = Message(
    "tools.deezer.switch",
    "Look for covers, artist pictures and albums on Deezer",
    "Settings, Ask Deezer: the switch's own text.",
)
ASK_DEEZER_SILENT = Message(
    "tools.deezer.silent",
    "Deezer hasn't answered since {date}. BeatNeat tries it once a day, and searches don't wait "
    "for it. You can turn it off here.",
    "Settings, Ask Deezer: below the switch while Deezer is tried once a day.",
    fields={"date": "date"},
)

IMAGE_RECEIPT = Message(
    "tools.folder_art.image_receipt",
    "The quarantine receipt is incomplete.",
    "Folder artwork. Why a folder image could not be restored.",
)

IMAGE_MISSING = Message(
    "tools.folder_art.image_missing",
    "The recovery copy is missing or unreadable.",
    "Folder artwork. Why a folder image could not be restored.",
)

IMAGE_ALTERED = Message(
    "tools.folder_art.image_altered",
    "The recovery copy no longer matches its verified receipt.",
    "Folder artwork. Why a folder image could not be restored.",
)

IMAGE_FOLDER = Message(
    "tools.folder_art.image_folder",
    "The original folder no longer exists.",
    "Folder artwork. Why a folder image could not be restored.",
)

IMAGE_VERIFY = Message(
    "tools.folder_art.image_verify",
    "The restored image failed exact verification.",
    "Folder artwork. Why a folder image could not be restored.",
)

IMAGE_KEPT = Message(
    "tools.folder_art.image_kept",
    "The image could not be restored; its verified recovery copy was kept.",
    "Folder artwork. Why a folder image could not be restored.",
)

SPELLING_RETURN = Message(
    "tools_tags.spelling_return",
    "The next check will use the general artist rules. No files or Plex names change now.",
    "Tools, spelling return.",
)

SPELLING_RECHECK = Message(
    "tools_tags.spelling_recheck", "Check the spelling again", "Tools, spelling recheck."
)

SPELLING_STALE = Message(
    "tools_tags.spelling_stale",
    "The saved choice changed. Check this artist again.",
    "Tools, spelling stale.",
)

SPELLING_RESTORE = Message(
    "tools_tags.spelling_restore",
    "To use this spelling again, choose it in Artist names.",
    "Tools, spelling restore.",
)

SPELLING_LIST = Message(
    "tools_tags.spelling_list", "Saved spellings and recent decisions", "Tools, spelling list."
)

SPELLING_COUNT = Message(
    "tools_tags.spelling_count",
    "{n} saved spelling",
    "Settings, saved artist names. How many there are, above their list.",
    plural="{n} saved spellings",
    fields={"n": "number"},
)

SPELLING_RECENT = Message(
    "tools_tags.spelling_recent",
    "Recent decisions",
    "Settings, saved artist names. The heading of the latest entries.",
)

SPELLING_WINS = Message(
    "tools_tags.spelling_wins",
    "Your saved spelling takes priority over the general rules.",
    "Tools, spelling wins.",
)
