"""Library. Details of the songs selected in the track table."""

from beatneat.messages import Message

BADGE_CHECK = Message("library.badge_check", "Check", "Library. A proposal needs a closer look.")

EMPTY = Message(
    "library.selection.empty",
    "Choose a song to see its details. Choose several to see what they share.",
    "Library. Details of the selected songs.",
)

ARTISTS = Message(
    "library.selection.artists",
    "{n} artist",
    "Library. Details of the selected songs.",
    plural="{n} artists",
    fields={"n": "number"},
)

LIBRARY_SELECTION_ALBUMS = Message(
    "library.selection.albums",
    "{n} album",
    "Library. Details of the selected songs.",
    plural="{n} albums",
    fields={"n": "number"},
)

MINUTES = Message(
    "library.selection.minutes",
    "{n} min",
    "Library. Details of the selected songs.",
    fields={"n": "number"},
)

HOURS = Message(
    "library.selection.hours",
    "{n} hour",
    "Library. Details of the selected songs.",
    plural="{n} hours",
    fields={"n": "number"},
)

LIBRARY_SELECTION_UNKNOWN = Message(
    "library.selection.unknown",
    "Length unknown for {n}",
    "Library. Details of the selected songs.",
    fields={"n": "number"},
)

LIBRARY_SELECTION_SAME = Message(
    "library.selection.same", "The same in all", "Library. Details of the selected songs."
)

LIBRARY_SELECTION_NONE = Message(
    "library.selection.none", "No tag is the same.", "Library. Details of the selected songs."
)

DIFFERENT = Message(
    "library.selection.different",
    "Different values: {fields}",
    "Library. Details of the selected songs.",
    fields={"fields": "text"},
)

LIBRARY_SELECTION_TRACK = Message(
    "library.selection.track", "Track number", "Library. Details of the selected songs."
)

SHARE = Message(
    "library.selection.share", "What they share", "Library. Details of the selected songs."
)

LEFT = Message("library.selection.left", "Left out", "Library. Details of the selected songs.")

REVIEW = Message(
    "library.selection.review",
    "Show in Review opens {n} of these.",
    "Library. Details of the selected songs.",
    fields={"n": "number"},
)

LIBRARY_SELECTION_LIMIT = Message(
    "library.selection.limit",
    "Edit tags takes up to {n} at a time.",
    "Library. Details of the selected songs.",
    fields={"n": "number"},
)

CHANGE = Message(
    "library.selection.change", "Change the limit", "Library. Details of the selected songs."
)

LIBRARY_SELECTION_SONGS = Message(
    "library.selection.songs", "Songs", "Library. Details of the selected songs."
)

RANGE = Message(
    "library.selection.range",
    "{first} to {last} of {total}",
    "Library. Details of the selected songs.",
    fields={"first": "number", "last": "number", "total": "number"},
)

ALL = Message(
    "library.selection.all",
    "{n} of {total}",
    "Library. Details of the selected songs.",
    fields={"n": "number", "total": "number"},
)

COUNT = Message("library.selection.count", "Counting…", "Library. Details of the selected songs.")

TOTALS = Message(
    "library.selection.totals",
    "Counting artists, albums and length…",
    "Library. Details of the selected songs.",
)

LIBRARY_SELECTION_COMPARE = Message(
    "library.selection.compare", "Comparing the tags…", "Library. Details of the selected songs."
)

SLOW = Message(
    "library.selection.slow",
    "Still counting. You can go on working.",
    "Library. Details of the selected songs.",
)

FAILED = Message(
    "library.selection.failed",
    "The totals could not be read. Your selection is kept.",
    "Library. Details of the selected songs.",
)

LIBRARY_SELECTION_RETRY = Message(
    "library.selection.retry", "Try again", "Library. Details of the selected songs."
)

LIBRARY_SELECTION_LOADING = Message(
    "library.selection.loading", "Loading songs…", "Library. Details of the selected songs."
)

PAGE_ERROR = Message(
    "library.selection.page_error",
    "Some songs could not be read.",
    "Library. Details of the selected songs.",
)

ALL_FOLDERS = Message(
    "library.all_folders", "All folders", "Library. Track details and folder browsing."
)

ADD_MENU = Message("library.add_menu", "Add", "Library. Track details and folder browsing.")

MANAGE_SCAN = Message(
    "library.manage_scan", "Manage scan list", "Library. Track details and folder browsing."
)

REMOVE_SCAN = Message(
    "library.remove_scan", "Remove from scan list", "Library. Track details and folder browsing."
)

FOLDER_OPTIONS = Message(
    "library.folder_options",
    "Options for {folder}",
    "Library. Track details and folder browsing.",
    fields={"folder": "text"},
)

WITH_CHILDREN = Message(
    "library.with_children", "With subfolders.", "Library. Track details and folder browsing."
)

WITHOUT_CHILDREN = Message(
    "library.without_children", "This folder only.", "Library. Track details and folder browsing."
)

READING_FOLDER = Message(
    "library.reading_folder",
    "Reading songs in {folder}…",
    "Library. Track details and folder browsing.",
    fields={"folder": "text"},
)

WAITING_REVIEW = Message(
    "library.waiting_review", "Waiting in Review", "Library. Track details and folder browsing."
)

IN_FOLDER = Message(
    "library.in_folder",
    "in {folder}",
    "Library. Track details and folder browsing.",
    fields={"folder": "text"},
)

COPY_FULL_PATH = Message(
    "library.copy_full_path", "Copy path", "Library. Track details and folder browsing."
)

SHOW_FULL_PATH = Message(
    "library.show_full_path", "Show full path", "Library. Track details and folder browsing."
)

HIDE_FULL_PATH = Message(
    "library.hide_full_path", "Hide full path", "Library. Track details and folder browsing."
)

ALL_DETAILS = Message(
    "library.all_details", "All details", "Library. Track details and folder browsing."
)

MORE_FACTS = Message(
    "library.more_facts",
    "{n} more",
    "Library. Track details and folder browsing.",
    fields={"n": "number"},
)

BECOMES = Message(
    "library.becomes",
    "{field} becomes {value}",
    "Library. Track details and folder browsing.",
    fields={"field": "text", "value": "text"},
)
