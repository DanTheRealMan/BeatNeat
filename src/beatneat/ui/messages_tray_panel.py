"""Status panel, server and job controls."""

from beatneat.messages import Message

_NOTE = "Status panel, server and job controls."

TRAY_PANEL_STOPPED = Message("tray.tray_panel.stopped", "Stopped", _NOTE)

TRAY_PANEL_BUSY = Message("tray.tray_panel.busy", "In use", _NOTE)

TRAY_PANEL_ADDRESS = Message("tray.tray_panel.address", "Another program has this address.", _NOTE)

TRAY_PANEL_STATUS_ONLY = Message("tray.tray_panel.status_only", "Only status is available.", _NOTE)

TRAY_PANEL_UNKNOWN = Message("tray.tray_panel.unknown", "Unknown", _NOTE)

TRAY_PANEL_CHECK = Message("tray.tray_panel.check", "Check the server before continuing.", _NOTE)

TRAY_PANEL_DOWN = Message("tray.tray_panel.down", "It stopped unexpectedly.", _NOTE)

TRAY_PANEL_STARTING = Message("tray.tray_panel.starting", "Starting", _NOTE)

TRAY_PANEL_WAITING = Message("tray.tray_panel.waiting", "Waiting for the server.", _NOTE)

TRAY_PANEL_INSTALLATION = Message(
    "tray.tray_panel.installation", "Checking this installation.", _NOTE
)

TRAY_PANEL_STILL = Message("tray.tray_panel.still", "You can still open BeatNeat.", _NOTE)

TRAY_PANEL_HERE = Message("tray.tray_panel.here", "Start it here when needed.", _NOTE)

TRAY_PANEL_JOBS = Message(
    "tray.tray_panel.jobs",
    "{count} job runs",
    _NOTE,
    plural="{count} jobs run",
    fields={"count": "number"},
)

TRAY_PANEL_WAITING_JOBS = Message(
    "tray.tray_panel.waiting_jobs",
    "{count} job waits",
    _NOTE,
    plural="{count} jobs wait",
    fields={"count": "number"},
)

TRAY_PANEL_WAITS = Message(
    "tray.tray_panel.waits",
    "{count} waits",
    _NOTE,
    plural="{count} wait",
    fields={"count": "number"},
)

TRAY_PANEL_PAUSED = Message(
    "tray.tray_panel.paused", "{count} paused", _NOTE, fields={"count": "number"}
)

TRAY_PANEL_RUNNING = Message("tray.tray_panel.running", "Running", _NOTE)

TRAY_PANEL_STOPPING = Message("tray.tray_panel.stopping", "Stopping", _NOTE)

TRAY_PANEL_FINISHING = Message("tray.tray_panel.finishing", "Finishing work safely.", _NOTE)

TRAY_PANEL_WRITING = Message("tray.tray_panel.writing", "Writing files", _NOTE)

TRAY_PANEL_RECOVERY = Message(
    "tray.tray_panel.recovery", "Open BeatNeat to check the recovery details.", _NOTE
)

TRAY_PANEL_UPDATE = Message("tray.tray_panel.update", "The server is waiting for an update.", _NOTE)

TRAY_PANEL_CHANGE = Message("tray.tray_panel.change", "It may change your library.", _NOTE)

TRAY_PANEL_WINDOW = Message("tray.tray_panel.window", "The window makes the changes.", _NOTE)

TRAY_PANEL_ANOTHER = Message("tray.tray_panel.another", "Another program makes the changes.", _NOTE)

TRAY_PANEL_LOCAL = Message("tray.tray_panel.local", "On this computer.", _NOTE)

TRAY_PANEL_TODAY = Message("tray.tray_panel.today", "today", _NOTE)

TRAY_PANEL_ON = Message("tray.tray_panel.on", "on {day}", _NOTE, fields={"day": "text"})

TRAY_PANEL_SINCE = Message(
    "tray.tray_panel.since",
    "Up since {time} {day}. {detail}",
    _NOTE,
    fields={"time": "text", "day": "text", "detail": "text"},
)

TRAY_PANEL_SCHEDULER = Message(
    "tray.tray_panel.scheduler", " Use Task Scheduler to control it.", _NOTE
)

TRAY_PANEL_TERMINAL = Message(
    "tray.tray_panel.terminal", " Start it again from the terminal.", _NOTE
)

TRAY_PANEL_IDLE = Message("tray.tray_panel.idle", "No jobs running.", _NOTE)

TRAY_PANEL_TITLE = Message("tray.tray_panel.title", "BeatNeat status", _NOTE)

TRAY_PANEL_OPTIONS = Message("tray.tray_panel.options", "More status options", _NOTE)

TRAY_PANEL_ASK = Message("tray.tray_panel.ask", "Stop the server while it works?", _NOTE)

TRAY_PANEL_EFFECT = Message(
    "tray.tray_panel.effect",
    (
        "It finishes the current file. Jobs that can pause continue at the next start. Other"
        " jobs finish first."
    ),
    _NOTE,
)

TRAY_PANEL_PAUSE_STOP = Message("tray.tray_panel.pause_stop", "Pause work and stop", _NOTE)

TRAY_PANEL_PAUSE_SERVER = Message(
    "tray.tray_panel.pause_server", "Pause work and stop the server", _NOTE
)

TRAY_PANEL_AFTER = Message("tray.tray_panel.after", "Stop after this job", _NOTE)

TRAY_PANEL_AFTER_JOB = Message("tray.tray_panel.after_job", "Stop the server after this job", _NOTE)

TRAY_PANEL_KEEP = Message("tray.tray_panel.keep", "Keep running", _NOTE)

TRAY_PANEL_KEEP_SERVER = Message("tray.tray_panel.keep_server", "Keep the server running", _NOTE)

TRAY_PANEL_UPDATE_NOTE = Message(
    "tray.tray_panel.update_note",
    "An update is waiting. Finish the update before starting or stopping the server.",
    _NOTE,
)

TRAY_PANEL_PROGRESS = Message("tray.tray_panel.progress", "Job progress", _NOTE)

TRAY_PANEL_PAUSE = Message("tray.tray_panel.pause", "Pause", _NOTE)

TRAY_PANEL_PAUSE_JOB = Message("tray.tray_panel.pause_job", "Pause the job", _NOTE)

TRAY_PANEL_CANCEL = Message("tray.tray_panel.cancel", "Cancel…", _NOTE)

TRAY_PANEL_CANCEL_JOB = Message("tray.tray_panel.cancel_job", "Cancel the job", _NOTE)

TRAY_PANEL_SERVER = Message("tray.tray_panel.server", "Background server", _NOTE)

TRAY_PANEL_START = Message("tray.tray_panel.start", "Start", _NOTE)

TRAY_PANEL_START_SERVER = Message(
    "tray.tray_panel.start_server", "Start the background server", _NOTE
)

TRAY_PANEL_STOP = Message("tray.tray_panel.stop", "Stop", _NOTE)

TRAY_PANEL_STOP_SERVER = Message("tray.tray_panel.stop_server", "Stop the background server", _NOTE)

TRAY_PANEL_BACKGROUND = Message(
    "tray.tray_panel.background", "Keep the background server running", _NOTE
)

TRAY_PANEL_MORE = Message("tray.tray_panel.more", "More for the background server", _NOTE)

TRAY_PANEL_COPY = Message("tray.tray_panel.copy", "MusicBrainz copy", _NOTE)

TRAY_PANEL_START_COPY = Message("tray.tray_panel.start_copy", "Start MusicBrainz", _NOTE)

TRAY_PANEL_MORE_COPY = Message("tray.tray_panel.more_copy", "More for the MusicBrainz copy", _NOTE)

TRAY_PANEL_BACKUPS = Message("tray.tray_panel.backups", "Open backups", _NOTE)

TRAY_PANEL_OPEN_BACKUPS = Message("tray.tray_panel.open_backups", "Open backups in BeatNeat", _NOTE)

TRAY_PANEL_OPEN = Message("tray.tray_panel.open", "Open BeatNeat", _NOTE)

TRAY_PANEL_REVIEW = Message("tray.tray_panel.review", "Review in browser", _NOTE)

TRAY_PANEL_HEALTH = Message("tray.tray_panel.health", "Health and logs", _NOTE)

TRAY_PANEL_READY = Message("tray.tray_panel.ready", "Ready", _NOTE)

TRAY_PANEL_OFF = Message("tray.tray_panel.off", "Off", _NOTE)

TRAY_PANEL_WATCH = Message("tray.tray_panel.watch", "Only watching · ", _NOTE)

TRAY_PANEL_NONE = Message("tray.tray_panel.none", "No database backup recorded", _NOTE)

TRAY_PANEL_LAST = Message(
    "tray.tray_panel.last", "Last backup · {when}", _NOTE, fields={"when": "text"}
)

TRAY_PANEL_LAST_DATABASE = Message(
    "tray.tray_panel.last_database", "Last database backup · {when}", _NOTE, fields={"when": "text"}
)

TRAY_PANEL_DATABASE = Message(
    "tray.tray_panel.database", "Database {size} MB", _NOTE, fields={"size": "text"}
)

TRAY_PANEL_FREE = Message("tray.tray_panel.free", "{size} GB free", _NOTE, fields={"size": "text"})

TRAY_PANEL_LOW = Message("tray.tray_panel.low", "Getting low", _NOTE)

TRAY_PANEL_DISK = Message("tray.tray_panel.disk", "Check disk space in Health", _NOTE)

TRAY_PANEL_FREE_DISK = Message(
    "tray.tray_panel.free_disk",
    "{size} GB free on the database disk",
    _NOTE,
    fields={"size": "text"},
)

TRAY_PANEL_KEPT = Message(
    "tray.tray_panel.kept",
    "Of the {kept} processed, any files already written stay written.",
    _NOTE,
    fields={"kept": "text"},
)

TRAY_PANEL_DONE = Message(
    "tray.tray_panel.done",
    "Work already finished on {kept} is kept.",
    _NOTE,
    fields={"kept": "text"},
)

TRAY_PANEL_NO_DONE = Message(
    "tray.tray_panel.no_done",
    "No completed {unit} reported yet for {job}. ",
    _NOTE,
    fields={"unit": "text", "job": "text"},
)

TRAY_PANEL_THEN = Message("tray.tray_panel.then", "Then: {jobs}", _NOTE, fields={"jobs": "text"})

TRAY_PANEL_RESUME = Message("tray.tray_panel.resume", "Continue", _NOTE)

TRAY_PANEL_CANCEL_NAMED = Message(
    "tray.tray_panel.cancel_named", "Cancel {job}", _NOTE, fields={"job": "text"}
)

TRAY_PANEL_PAUSED_LABEL = Message("tray.tray_panel.paused_label", "Paused", _NOTE)

TRAY_PANEL_ESTIMATING = Message("tray.tray_panel.estimating", "Estimating time left", _NOTE)

TRAY_PANEL_LEFT = Message("tray.tray_panel.left", "{left} left", _NOTE, fields={"left": "text"})

TRAY_PANEL_RUNNING_BADGE = Message("tray.tray_panel.running_badge", "✓ Running", _NOTE)

TRAY_PANEL_STOP_MENU = Message("tray.tray_panel.stop_menu", "Stop…", _NOTE)
