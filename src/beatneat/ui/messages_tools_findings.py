"""Words for the findings above the Tools directory."""

from beatneat.messages import Message

FINDING_SHOW = Message(
    "tools.findings.show",
    "Show findings {n}",
    "Button above the tools. Its number counts rows.",
    fields={"n": "number"},
)
FINDING_HIDE = Message(
    "tools.findings.hide",
    "Hide findings {n}",
    "Button above the open findings.",
    fields={"n": "number"},
)
FINDING_ALL = Message(
    "tools.findings.all",
    "Show all {n} findings",
    "Expand the list of six or more findings.",
    fields={"n": "number"},
)
FINDING_FEWER = Message(
    "tools.findings.fewer", "Show only the first 4", "Fold the long list of findings."
)
FINDING_CHANGES = Message("tools.findings.changes", "What changed", "Check again menu.")
FINDING_EVERYTHING = Message("tools.findings.everything", "Everything", "Check again menu.")
FINDING_CHECKS = Message(
    "tools.findings.checks", "See all checks", "Open the full Library check-up with all its notes."
)
FINDING_READ = Message(
    "tools.findings.read",
    "{n} song read",
    "Library size at the last check.",
    plural="{n} songs read",
    fields={"n": "number"},
)
FINDING_AND = Message(
    "tools.findings.and",
    "And {what}",
    "A second finding under the same tool.",
    fields={"what": "text"},
)
FINDING_MISSING = Message(
    "tools.findings.missing",
    "Still to check — {tools}",
    "Whole-library checks without a current clean result.",
    fields={"tools": "text"},
)
FINDING_FAILED = Message("tools.findings.failed", "Last run failed", "Tool status.")
FINDING_ACTIVITY = Message(
    "tools.findings.activity", "In Activity", "Where to find a tool that moved."
)
FINDING_REVIEW = Message("tools.findings.review", "In Review", "Where to find a tool that moved.")
FINDING_ALBUM = Message(
    "tools.findings.album", "In the album menu", "Where to find a tool that moved."
)
FINDING_REPAIR = Message(
    "tools.findings.repair", "Repair in Activity", "Open the corresponding repair page."
)
FINDING_IN_REVIEW = Message(
    "tools.findings.in_review", "Open in Review", "Open the lost approvals."
)
FINDING_CHOOSE = Message("tools.findings.choose", "Choose the spelling", "Open Artist names.")
FINDING_COPIES = Message(
    "tools.findings.copies", "You choose which copy stays.", "What to do about duplicates."
)
FINDING_OLD_IDS = Message(
    "tools.findings.old_ids",
    "An older version of BeatNeat wrote them.",
    "Why earlier release IDs need review.",
)
FINDING_FROM = Message(
    "tools.findings.from",
    "From {when}",
    "Date of a saved result during a check.",
    fields={"when": "text"},
)
FINDING_CHECKING = Message("tools.findings.checking", "Being checked now", "The current tool.")
FINDING_JUST = Message(
    "tools.findings.just", "Checked just now", "A result updated during a check."
)
FINDING_DAMAGE = Message(
    "tools.findings.damage",
    "{n} damaged file was found",
    "Integrity finding.",
    plural="{n} damaged files were found",
    fields={"n": "number"},
)
FINDING_NAMES = Message(
    "tools.findings.names",
    "{n} name has different spellings",
    "Artist names finding.",
    plural="{n} names differ in their spelling",
    fields={"n": "number"},
)
FINDING_GENRES = Message(
    "tools.findings.genres",
    "{n} song has no genre",
    "Genre finding.",
    plural="{n} songs have no genre",
    fields={"n": "number"},
)
FINDING_WRONG = Message(
    "tools.findings.wrong",
    "{n} file is named wrongly",
    "File format finding.",
    plural="{n} files are named wrongly",
    fields={"n": "number"},
)
FINDING_PLEX = Message(
    "tools.findings.plex",
    "{n} artist to repair in Plex",
    "Plex artist finding.",
    plural="{n} artists to repair in Plex",
    fields={"n": "number"},
)
FINDING_IDS = Message(
    "tools.findings.ids",
    "{n} song with old release IDs",
    "Earlier changes finding.",
    plural="{n} songs with old release IDs",
    fields={"n": "number"},
)
FINDING_FILES = Message(
    "tools.findings.files",
    "Look at {n} file",
    "Open a finding.",
    plural="Look at {n} files",
    fields={"n": "number"},
)
FINDING_SONGS = Message(
    "tools.findings.songs",
    "Look at {n} song",
    "Open a finding.",
    plural="Look at {n} songs",
    fields={"n": "number"},
)
FINDING_ARTISTS = Message(
    "tools.findings.artists",
    "Look at {n} artist",
    "Open a finding.",
    plural="Look at {n} artists",
    fields={"n": "number"},
)
FINDING_COMPARE = Message(
    "tools.findings.compare",
    "Compare {n} cover",
    "Open Folder artwork.",
    plural="Compare {n} covers",
    fields={"n": "number"},
)
FINDING_DECIDE = Message(
    "tools.findings.decide",
    "Decide {n} group",
    "Open Duplicates.",
    plural="Decide {n} groups",
    fields={"n": "number"},
)
FINDING_STEP = Message(
    "tools.findings.step",
    "Step {done} of {total}",
    "Completed checks and total in a quick check.",
    fields={"done": "number", "total": "number"},
)
FINDING_ITEMS = Message(
    "tools.findings.items",
    "{done} of {total} items",
    "Work done across different deep checks.",
    fields={"done": "number", "total": "number"},
)
FINDING_SONG_PROGRESS = Message(
    "tools.findings.song_progress",
    "{done} of {total} songs",
    "Work done while checking songs.",
    fields={"done": "number", "total": "number"},
)

FINDING_DAMAGED_FILES = Message(
    "tools.findings.damaged_files",
    "{n} damaged file",
    "Short integrity result.",
    plural="{n} damaged files",
    fields={"n": "number"},
)
FINDING_DIFFERENT_NAMES = Message(
    "tools.findings.different_names",
    "{n} name differs",
    "Short artist result.",
    plural="{n} names differ",
    fields={"n": "number"},
)
FINDING_FOLDERS = Message(
    "tools.findings.folders",
    "{n} folder to check",
    "Folders with artwork to review.",
    plural="{n} folders to check",
    fields={"n": "number"},
)
