"""Database size, preview and compression progress."""

from beatneat.messages import Message

_NOTE = "Database size, preview and compression progress."

DATABASE_SIZE_INTRO = Message(
    "settings.database_size.intro",
    (
        "BeatNeat stores the history of every change, research results, the provider cache "
        "and fingerprints in its database. This stores the largest of those records "
        "compressed and each fingerprint once, then makes the database file smaller at the "
        "next start. Nothing is lost: every record reads back exactly as it was."
    ),
    _NOTE,
)

DATABASE_SIZE_HINT = Message(
    "settings.database_size.hint",
    (
        "Before you start, back up the database (Settings > Updates and diagnostics > "
        "Diagnostics and maintenance > Create Database Backup…). The smaller copy needs free"
        " space on the database's drive at that start, about the size the preview shows."
    ),
    _NOTE,
)

DATABASE_SIZE_MEMORY = Message("settings.database_size.memory", "The database is in memory", _NOTE)

DATABASE_SIZE_UNREADABLE = Message(
    "settings.database_size.unreadable", "The database file could not be read", _NOTE
)

DATABASE_SIZE_DISK = Message(
    "settings.database_size.disk", "{size} on disk", _NOTE, fields={"size": "text"}
)

DATABASE_SIZE_PENDING = Message(
    "settings.database_size.pending",
    " (and {size} not yet merged into it)",
    _NOTE,
    fields={"size": "text"},
)

DATABASE_SIZE_MEASURING = Message("settings.database_size.measuring", "Measuring…", _NOTE)

DATABASE_SIZE_TITLE = Message("settings.database_size.title", "Database size", _NOTE)

DATABASE_SIZE_PREVIEW = Message(
    "settings.database_size.preview",
    (
        "Preview how much smaller the database gets, then compress its largest records and "
        "write a smaller copy. Nothing is lost."
    ),
    _NOTE,
)

DATABASE_SIZE_SAVING = Message(
    "settings.database_size.saving",
    "About {saving} smaller: the database goes from {before} to about {after}.",
    _NOTE,
    fields={"saving": "text", "before": "text", "after": "text"},
)

DATABASE_SIZE_TIME = Message(
    "settings.database_size.time",
    "About {duration} to compress, then a few minutes to write the smaller copy.",
    _NOTE,
    fields={"duration": "text"},
)

DATABASE_SIZE_VERIFIED = Message(
    "settings.database_size.verified",
    (
        "Nothing is lost: every record reads back exactly as it was, and each step is "
        "checked before it is kept."
    ),
    _NOTE,
)

DATABASE_SIZE_RECORDS = Message(
    "settings.database_size.records",
    "{label}: {rows} record, {before} → about {after}",
    _NOTE,
    plural="{label}: {rows} records, {before} → about {after}",
    fields={"rows": "number", "label": "text", "before": "text", "after": "text"},
)

DATABASE_SIZE_MINUTES = Message(
    "settings.database_size.minutes",
    "{count} minute",
    _NOTE,
    plural="{count} minutes",
    fields={"count": "number"},
)

DATABASE_SIZE_HOURS = Message(
    "settings.database_size.hours", "{count} hours", _NOTE, fields={"count": "text"}
)

DATABASE_SIZE_BACKGROUND = Message(
    "settings.database_size.background", "Measuring the database in the background…", _NOTE
)

DATABASE_SIZE_WHAT = Message(
    "settings.database_size.what", "What making the database smaller does", _NOTE
)

DATABASE_SIZE_PROGRESS = Message("settings.database_size.progress", "Compression progress", _NOTE)

DATABASE_SIZE_CHECKING = Message(
    "settings.database_size.checking", "Checking the database size", _NOTE
)

DATABASE_SIZE_PAUSE = Message(
    "settings.database_size.pause",
    "Pause compression in the Make the database smaller window.",
    _NOTE,
)

DATABASE_SIZE_CANCEL = Message(
    "settings.database_size.cancel",
    "Cancel compression in the Make the database smaller window.",
    _NOTE,
)

DATABASE_SIZE_WAIT = Message(
    "settings.database_size.wait", "Available when the database size check finishes.", _NOTE
)

DATABASE_SIZE_DISABLED = Message(
    "settings.database_size.disabled",
    (
        "Database compression is off in Settings, so nothing is compressed. Turn it on "
        "(Database compression) to make the database smaller."
    ),
    _NOTE,
)

DATABASE_SIZE_ALREADY = Message(
    "settings.database_size.already",
    "The database is already stored compressed: nothing to gain.",
    _NOTE,
)

DATABASE_SIZE_REVIEW = Message(
    "settings.database_size.review", "Review what changes, then make the database smaller.", _NOTE
)

DATABASE_SIZE_BUSY = Message(
    "settings.database_size.busy",
    "Available when the running database maintenance finishes.",
    _NOTE,
)

DATABASE_SIZE_SAFE = Message(
    "settings.database_size.safe", "Making the database smaller is off in Safe Mode.", _NOTE
)

DATABASE_SIZE_ACTION = Message("settings.database_size.action", "make the database smaller", _NOTE)

DATABASE_SIZE_STARTING = Message("settings.database_size.starting", "Starting…", _NOTE)

DATABASE_SIZE_COMPRESSING = Message(
    "settings.database_size.compressing",
    "Compressing the database's records in short, checked steps…",
    _NOTE,
)

DATABASE_SIZE_COMPRESS = Message(
    "settings.database_size.compress", "Compressing database records", _NOTE
)

DATABASE_SIZE_PAUSING = Message(
    "settings.database_size.pausing", "Pausing after the current step…", _NOTE
)

DATABASE_SIZE_SMALLER = Message(
    "settings.database_size.smaller", "Making the database smaller", _NOTE
)

DATABASE_SIZE_CANCELLING = Message(
    "settings.database_size.cancelling", "Cancelling after the current step…", _NOTE
)

DATABASE_SIZE_SCHEDULING = Message(
    "settings.database_size.scheduling", "Scheduling the smaller copy…", _NOTE
)

DATABASE_SIZE_COMPRESSED = Message(
    "settings.database_size.compressed",
    "Compressed. Now scheduling the smaller copy for the next start…",
    _NOTE,
)

DATABASE_SIZE_SCHEDULE = Message(
    "settings.database_size.schedule", "Scheduling database compaction", _NOTE
)

DATABASE_SIZE_CANCELLED = Message(
    "settings.database_size.cancelled",
    (
        "Cancelled. {count} record compressed so far ({saved} saved) stays compressed; "
        "nothing is lost."
    ),
    _NOTE,
    plural=(
        "Cancelled. {count} records compressed so far ({saved} saved) stay compressed; "
        "nothing is lost."
    ),
    fields={"count": "number", "saved": "text"},
)

DATABASE_SIZE_CANCEL_NOTE = Message(
    "settings.database_size.cancel_note",
    "Cancelled · the records compressed so far are kept",
    _NOTE,
)

DATABASE_SIZE_PAUSED = Message(
    "settings.database_size.paused",
    (
        "Paused. {count} record compressed so far ({saved} saved); nothing is lost. Continue"
        " picks up where it left off."
    ),
    _NOTE,
    plural=(
        "Paused. {count} records compressed so far ({saved} saved); nothing is lost. "
        "Continue picks up where it left off."
    ),
    fields={"count": "number", "saved": "text"},
)

DATABASE_SIZE_PAUSE_NOTE = Message(
    "settings.database_size.pause_note", "Paused · the records compressed so far are kept", _NOTE
)

DATABASE_SIZE_FINISHED = Message(
    "settings.database_size.finished",
    "{count} record compressed, {saved} freed inside the database",
    _NOTE,
    plural="{count} records compressed, {saved} freed inside the database",
    fields={"count": "number", "saved": "text"},
)

DATABASE_SIZE_SCHEDULED = Message(
    "settings.database_size.scheduled", "Database compaction scheduled", _NOTE
)

DATABASE_SIZE_NEXT = Message(
    "settings.database_size.next",
    "BeatNeat will write and check the smaller copy at the next launch.",
    _NOTE,
)

DATABASE_SIZE_DONE = Message(
    "settings.database_size.done",
    (
        "Done. The database becomes about {size} (now {before}) when BeatNeat next starts "
        "with no other BeatNeat process running (stop the background server too): the start "
        "writes the smaller copy, checks it and swaps it in, a few minutes for a large "
        "database. The current file is kept beside it as {filename}; you can remove it once "
        "you are happy."
    ),
    _NOTE,
    fields={"size": "text", "before": "text", "filename": "text"},
)

DATABASE_SIZE_NEXT_START = Message(
    "settings.database_size.next_start", " · made smaller at the next start", _NOTE
)

DATABASE_SIZE_FAILED = Message(
    "settings.database_size.failed", "Database maintenance could not finish", _NOTE
)

DATABASE_SIZE_PREVIEW_FAILED = Message(
    "settings.database_size.preview_failed",
    "The preview could not be completed: {detail}",
    _NOTE,
    fields={"detail": "text"},
)

DATABASE_SIZE_ERROR = Message(
    "settings.database_size.error",
    (
        "Compression could not go on: {detail} Nothing is lost; the step that failed was not"
        " kept. Continue tries again."
    ),
    _NOTE,
    fields={"detail": "text"},
)

DATABASE_SIZE_NOT_SCHEDULED = Message(
    "settings.database_size.not_scheduled",
    (
        "The smaller copy could not be scheduled: {detail} The database is unchanged and "
        "compressed; try again later."
    ),
    _NOTE,
    fields={"detail": "text"},
)

DATABASE_SIZE_SAFE_NOTE = Message(
    "settings.database_size.safe_note", "Making the database smaller is off in Safe Mode", _NOTE
)

DATABASE_SIZE_ONCE = Message("settings.database_size.once", "Fingerprints stored once", _NOTE)

DATABASE_SIZE_OTHER = Message("settings.database_size.other", "Other file fingerprints", _NOTE)

DATABASE_SIZE_PRINTS = Message("settings.database_size.prints", "Fingerprints", _NOTE)

DATABASE_SIZE_CACHE = Message("settings.database_size.cache", "Provider cache", _NOTE)

DATABASE_SIZE_RESEARCH = Message("settings.database_size.research", "Research results", _NOTE)

DATABASE_SIZE_APPROVED = Message("settings.database_size.approved", "Approved changes", _NOTE)

DATABASE_SIZE_COVERS = Message("settings.database_size.covers", "Approved covers", _NOTE)

DATABASE_SIZE_COVER_HISTORY = Message(
    "settings.database_size.cover_history", "Cover change history", _NOTE
)

DATABASE_SIZE_FILE_HISTORY = Message(
    "settings.database_size.file_history", "File change history", _NOTE
)
