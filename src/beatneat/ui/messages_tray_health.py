"""Health and logs, server, backups and folder checks."""

from beatneat.messages import Message

_NOTE = "Health and logs, server, backups and folder checks."

TRAY_HEALTH_OCCUPIED = Message(
    "tray.tray_health.occupied", "Another program has the server address", _NOTE
)

TRAY_HEALTH_VERIFY = Message(
    "tray.tray_health.verify", "BeatNeat could not verify the program using this address.", _NOTE
)

TRAY_HEALTH_RETRY = Message(
    "tray.tray_health.retry", "Check which program is running before trying again.", _NOTE
)

TRAY_HEALTH_SILENT = Message("tray.tray_health.silent", "The server did not answer", _NOTE)

TRAY_HEALTH_LOCAL = Message(
    "tray.tray_health.local", "BeatNeat could not verify the local server.", _NOTE
)

TRAY_HEALTH_VERSIONS = Message(
    "tray.tray_health.versions",
    (
        "Choose Check now to retry. After an update, reopen this icon and check that both "
        "versions match."
    ),
    _NOTE,
)

TRAY_HEALTH_DOWN = Message("tray.tray_health.down", "The server stopped unexpectedly", _NOTE)

TRAY_HEALTH_EXIT = Message("tray.tray_health.exit", "The last server process has exited.", _NOTE)

TRAY_HEALTH_START = Message(
    "tray.tray_health.start", "Choose Start in BeatNeat status, then check again.", _NOTE
)

TRAY_HEALTH_SERVER = Message("tray.tray_health.server", "Background server", _NOTE)

TRAY_HEALTH_STOPPED = Message(
    "tray.tray_health.stopped", "Stopped. Choose Start in BeatNeat status to check it again.", _NOTE
)

TRAY_HEALTH_STARTING = Message(
    "tray.tray_health.starting", "Starting. Check again when the server is ready.", _NOTE
)

TRAY_HEALTH_STOPPING = Message(
    "tray.tray_health.stopping", "Stopping safely. Check again after the next start.", _NOTE
)

TRAY_HEALTH_WRITER = Message("tray.tray_health.writer", "The background server", _NOTE)

TRAY_HEALTH_WINDOW = Message("tray.tray_health.window", "The BeatNeat window", _NOTE)

TRAY_HEALTH_ANOTHER = Message("tray.tray_health.another", "Another program", _NOTE)

TRAY_HEALTH_PERMISSION = Message(
    "tray.tray_health.permission", "Waiting for permission to change files", _NOTE
)

TRAY_HEALTH_AT = Message("tray.tray_health.at", "at {time}", _NOTE, fields={"time": "text"})

TRAY_HEALTH_NOW = Message("tray.tray_health.now", "just now", _NOTE)

TRAY_HEALTH_DAYS = Message(
    "tray.tray_health.days",
    "{count} day ago",
    _NOTE,
    plural="{count} days ago",
    fields={"count": "number"},
)

TRAY_HEALTH_HOURS = Message(
    "tray.tray_health.hours",
    "{count} hour ago",
    _NOTE,
    plural="{count} hours ago",
    fields={"count": "number"},
)

TRAY_HEALTH_MINUTES = Message(
    "tray.tray_health.minutes",
    "{count} minute ago",
    _NOTE,
    plural="{count} minutes ago",
    fields={"count": "number"},
)

TRAY_HEALTH_BYTES = Message(
    "tray.tray_health.bytes",
    "{count} byte",
    _NOTE,
    plural="{count} bytes",
    fields={"count": "number"},
)

TRAY_HEALTH_MISSING = Message("tray.tray_health.missing", "No database backup on record", _NOTE)

TRAY_HEALTH_RECORD = Message(
    "tray.tray_health.record", "BeatNeat has no record of a verified database backup.", _NOTE
)

TRAY_HEALTH_SCHEDULE = Message(
    "tray.tray_health.schedule", "Open backups and choose when to make a copy.", _NOTE
)

TRAY_HEALTH_OVERDUE = Message("tray.tray_health.overdue", "The database backup is overdue", _NOTE)

TRAY_HEALTH_LAST = Message(
    "tray.tray_health.last", "Last recorded backup · {detail}", _NOTE, fields={"detail": "text"}
)

TRAY_HEALTH_FREQUENCY = Message(
    "tray.tray_health.frequency",
    "Home asks for a backup every {days} day.",
    _NOTE,
    plural="Home asks for a backup every {days} days.",
    fields={"days": "number"},
)

TRAY_HEALTH_RECORDED = Message("tray.tray_health.recorded", "Last backup recorded", _NOTE)

TRAY_HEALTH_DATA = Message("tray.tray_health.data", "Data", _NOTE)

TRAY_HEALTH_RECOVERY = Message("tray.tray_health.recovery", "Recovery", _NOTE)

TRAY_HEALTH_MUSIC = Message("tray.tray_health.music", "Music", _NOTE)

TRAY_HEALTH_FREE = Message(
    "tray.tray_health.free",
    "{name} · {free} of {total} free",
    _NOTE,
    fields={"name": "text", "free": "text", "total": "text"},
)

TRAY_HEALTH_DATABASE = Message(
    "tray.tray_health.database", "Database · {size}", _NOTE, fields={"size": "text"}
)

TRAY_HEALTH_LOW = Message("tray.tray_health.low", "Disk space is low", _NOTE)

TRAY_HEALTH_AND = Message("tray.tray_health.and", " and ", _NOTE)

TRAY_HEALTH_ROOM = Message(
    "tray.tray_health.room",
    "{names} · Less than {percent} % free. Make room before changing files.",
    _NOTE,
    fields={"names": "text", "percent": "number"},
)

TRAY_HEALTH_WARNING = Message("tray.tray_health.warning", "Disk space · Getting low", _NOTE)

TRAY_HEALTH_UNKNOWN = Message("tray.tray_health.unknown", "Disk space is unknown", _NOTE)

TRAY_HEALTH_DRIVE = Message(
    "tray.tray_health.drive", "Check that the data drive is available and retry.", _NOTE
)

TRAY_HEALTH_SPACE = Message("tray.tray_health.space", "Disk space", _NOTE)

TRAY_HEALTH_UNAVAILABLE = Message(
    "tray.tray_health.unavailable", "Music folders could not be checked", _NOTE
)

TRAY_HEALTH_INCOMPLETE = Message(
    "tray.tray_health.incomplete", "The check could not finish.", _NOTE
)

TRAY_HEALTH_TRY = Message("tray.tray_health.try", "Choose Check now to retry.", _NOTE)

TRAY_HEALTH_FOLDERS = Message("tray.tray_health.folders", "Music folders", _NOTE)

TRAY_HEALTH_SAVED = Message(
    "tray.tray_health.saved", "Choose Check now to try the saved folders.", _NOTE
)

TRAY_HEALTH_NONE = Message("tray.tray_health.none", "No folders saved", _NOTE)

TRAY_HEALTH_REACHED = Message(
    "tray.tray_health.reached",
    "{reached} of {total} reached",
    _NOTE,
    fields={"reached": "number", "total": "number"},
)

TRAY_HEALTH_UNCHECKED = Message(
    "tray.tray_health.unchecked", " · {count} still unchecked", _NOTE, fields={"count": "number"}
)

TRAY_HEALTH_TIMEOUT = Message("tray.tray_health.timeout", "The folder check ran out of time", _NOTE)

TRAY_HEALTH_AGAIN = Message("tray.tray_health.again", "Choose Check now to try again.", _NOTE)

TRAY_HEALTH_SILENT_FOLDERS = Message(
    "tray.tray_health.silent_folders", "Some music folders did not answer", _NOTE
)

TRAY_HEALTH_CONNECTION = Message(
    "tray.tray_health.connection",
    "Check the drive or connection, then choose Check now to retry.",
    _NOTE,
)

TRAY_HEALTH_CHECKED_AT = Message(
    "tray.tray_health.checked_at", "Checked {time}", _NOTE, fields={"time": "text"}
)

TRAY_HEALTH_STARTUP = Message("tray.tray_health.startup", "At startup", _NOTE)

TRAY_HEALTH_FAILED = Message("tray.tray_health.failed", "A startup check could not finish", _NOTE)

TRAY_HEALTH_INTERRUPTED = Message(
    "tray.tray_health.interrupted",
    "{count} interrupted change at startup",
    _NOTE,
    plural="{count} interrupted changes at startup",
    fields={"count": "number"},
)

TRAY_HEALTH_EARLIER = Message("tray.tray_health.earlier", "Check earlier failures", _NOTE)

TRAY_HEALTH_UNSUCCESSFUL = Message(
    "tray.tray_health.unsuccessful",
    " · {count} unsuccessful check",
    _NOTE,
    plural=" · {count} unsuccessful checks",
    fields={"count": "number"},
)

TRAY_HEALTH_FAILURES = Message(
    "tray.tray_health.failures",
    " · {count} earlier failure",
    _NOTE,
    plural=" · {count} earlier failures",
    fields={"count": "number"},
)

TRAY_HEALTH_ACTIVITY = Message(
    "tray.tray_health.activity", "Open Activity to see which changes still need you.", _NOTE
)

TRAY_HEALTH_CHECKS = Message("tray.tray_health.checks", "Startup checks", _NOTE)

TRAY_HEALTH_NO_RESULT = Message("tray.tray_health.no_result", "No result available", _NOTE)

TRAY_HEALTH_RUNNING = Message("tray.tray_health.running", "Running", _NOTE)

TRAY_HEALTH_SINCE = Message(
    "tray.tray_health.since", "Running since {time}", _NOTE, fields={"time": "text"}
)

TRAY_HEALTH_WHO = Message("tray.tray_health.who", "Who may change files", _NOTE)

TRAY_HEALTH_UPDATE = Message("tray.tray_health.update", "An update is waiting", _NOTE)

TRAY_HEALTH_RESTART = Message("tray.tray_health.restart", "The server needs a restart.", _NOTE)

TRAY_HEALTH_INSTRUCTIONS = Message(
    "tray.tray_health.instructions", "Open BeatNeat and follow the update instructions.", _NOTE
)

TRAY_HEALTH_DETAILS = Message("tray.tray_health.details", "Health details are unavailable", _NOTE)

TRAY_HEALTH_ANSWERED = Message(
    "tray.tray_health.answered", "The server answered without these checks.", _NOTE
)

TRAY_HEALTH_MATCH = Message(
    "tray.tray_health.match",
    "Choose Check now to retry. If this continues, check that both versions match.",
    _NOTE,
)

TRAY_HEALTH_KEY = Message("tray.tray_health.key", "AcoustID application key", _NOTE)

TRAY_HEALTH_INVALID = Message(
    "tray.tray_health.invalid",
    "The built-in application key is invalid. BeatNeat ignores it.",
    _NOTE,
)

TRAY_HEALTH_OWN = Message(
    "tray.tray_health.own",
    ("Use your own application key in Settings > Identification and research > Online sources."),
    _NOTE,
)

TRAY_HEALTH_DATA_DRIVE = Message("tray.tray_health.data_drive", "Data drive", _NOTE)

TRAY_HEALTH_SHORT = Message(
    "tray.tray_health.short",
    "Not enough room for the next backup of the database ({size}).",
    _NOTE,
    fields={"size": "text"},
)

TRAY_HEALTH_OTHER = Message(
    "tray.tray_health.other", "Make room or choose a different drive for the next backup.", _NOTE
)

TRAY_HEALTH_LAST_ANSWER = Message(
    "tray.tray_health.last_answer", "Last answered {age}", _NOTE, fields={"age": "text"}
)

TRAY_HEALTH_MISSING_ANSWER = Message(
    "tray.tray_health.missing_answer", "Did not answer · {age}", _NOTE, fields={"age": "text"}
)

TRAY_HEALTH_PLEX = Message(
    "tray.tray_health.plex", "Check Plex in BeatNeat. This icon only watches it.", _NOTE
)

TRAY_HEALTH_WATCH = Message("tray.tray_health.watch", "Only watching · ", _NOTE)

TRAY_HEALTH_COPY = Message("tray.tray_health.copy", "MusicBrainz copy", _NOTE)

TRAY_HEALTH_ALLOW = Message(
    "tray.tray_health.allow", "Allow time for search to start, then choose Check now.", _NOTE
)

TRAY_HEALTH_TITLE = Message("tray.tray_health.title", "BeatNeat health and logs", _NOTE)

TRAY_HEALTH_TABS = Message("tray.tray_health.tabs", "Health and logs", _NOTE)

TRAY_HEALTH_HEALTH = Message("tray.tray_health.health", "Health", _NOTE)

TRAY_HEALTH_LOGS = Message("tray.tray_health.logs", "Logs", _NOTE)

TRAY_HEALTH_CHECK = Message("tray.tray_health.check", "Check now", _NOTE)

TRAY_HEALTH_REFRESH = Message(
    "tray.tray_health.refresh",
    "Refresh the details and check whether the saved music folders can be reached.",
    _NOTE,
)

TRAY_HEALTH_HEALTH_CHECKS = Message("tray.tray_health.health_checks", "Health checks", _NOTE)

TRAY_HEALTH_ATTENTION = Message("tray.tray_health.attention", "Needs attention", _NOTE)

TRAY_HEALTH_CHECKED = Message("tray.tray_health.checked", "Checked", _NOTE)

TRAY_HEALTH_NOT_CHECKED = Message("tray.tray_health.not_checked", "Not checked", _NOTE)

TRAY_HEALTH_OPEN = Message("tray.tray_health.open", "Open BeatNeat", _NOTE)

TRAY_HEALTH_BACKUPS = Message("tray.tray_health.backups", "Open backups", _NOTE)

TRAY_HEALTH_CHECKING = Message("tray.tray_health.checking", "Checking…", _NOTE)

TRAY_HEALTH_ISSUES = Message(
    "tray.tray_health.issues",
    "{count} of {total} checks need you.",
    _NOTE,
    fields={"count": "number", "total": "number"},
)

TRAY_HEALTH_CLEAR = Message("tray.tray_health.clear", "No problems reported.", _NOTE)

TRAY_HEALTH_WAITING = Message("tray.tray_health.waiting", "Waiting for the server.", _NOTE)

TRAY_HEALTH_PARTIAL = Message(
    "tray.tray_health.partial",
    "Choose Check now to check your music folders and recovery drive.",
    _NOTE,
)

TRAY_HEALTH_GETTING_LOW = Message(
    "tray.tray_health.getting_low", "Disk space is getting low.", _NOTE
)

TRAY_HEALTH_NO_ANSWER = Message("tray.tray_health.no_answer", "Some checks have no result.", _NOTE)

TRAY_HEALTH_RECOVERY_DRIVE = Message(
    "tray.tray_health.recovery_drive", "Could not check free space on the recovery drive.", _NOTE
)

TRAY_HEALTH_ONE = Message("tray.tray_health.one", "1 check needs you.", _NOTE)

TRAY_HEALTH_LOOK = Message(
    "tray.tray_health.look",
    "{summary} Last look · {time}",
    _NOTE,
    fields={"summary": "text", "time": "text"},
)

TRAY_HEALTH_FOOT = Message(
    "tray.tray_health.foot",
    (
        "Opening this window checks the server once. Choose Check now to check the music "
        "folders and the recovery drive. This can wake a sleeping drive."
    ),
    _NOTE,
)
