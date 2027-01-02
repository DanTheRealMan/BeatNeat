"""BeatNeat status menu, server progress and notifications."""

from beatneat.messages import Message

_NOTE = "BeatNeat status menu, server progress and notifications."

TRAY_OCCUPIED = Message("tray.tray.occupied", "Another program has this address", _NOTE)

TRAY_UNREACHABLE = Message("tray.tray.unreachable", "Can't reach the server", _NOTE)

TRAY_DOWN = Message("tray.tray.down", "The server stopped unexpectedly", _NOTE)

TRAY_STARTING = Message("tray.tray.starting", "Starting the server…", _NOTE)

TRAY_STOPPED = Message("tray.tray.stopped", "Server stopped", _NOTE)

TRAY_ATTENTION = Message("tray.tray.attention", "Check interrupted work in BeatNeat", _NOTE)

TRAY_UPDATE = Message("tray.tray.update", "An update is waiting", _NOTE)

TRAY_STOPPING = Message("tray.tray.stopping", "Stopping safely…", _NOTE)

TRAY_WORKING = Message("tray.tray.working", "Server working", _NOTE)

TRAY_RUNNING = Message("tray.tray.running", "Server running", _NOTE)

TRAY_COUNT = Message(
    "tray.tray.count", "{done} of {total}", _NOTE, fields={"done": "number", "total": "number"}
)

TRAY_ESTIMATING = Message(
    "tray.tray.estimating", "{percent}% · estimating time left", _NOTE, fields={"percent": "number"}
)

TRAY_MINUTES = Message("tray.tray.minutes", "{minutes} min", _NOTE, fields={"minutes": "number"})

TRAY_MINUTE = Message("tray.tray.minute", "about a minute", _NOTE)

TRAY_LEFT = Message(
    "tray.tray.left",
    "{percent}% · {left} left",
    _NOTE,
    fields={"percent": "number", "left": "text"},
)

TRAY_REOPEN = Message(
    "tray.tray.reopen", "After an update, close this icon and open it again.", _NOTE
)

TRAY_OLDER = Message(
    "tray.tray.older", "If the server still runs the earlier version, restart it.", _NOTE
)

TRAY_WATCH = Message(
    "tray.tray.watch", "Another user or app may be running it. You can only watch.", _NOTE
)

TRAY_WRITING = Message("tray.tray.writing", "Writing files", _NOTE)

TRAY_WINDOW = Message("tray.tray.window", "The window makes the changes", _NOTE)

TRAY_ANOTHER = Message("tray.tray.another", "Another program makes the changes", _NOTE)

TRAY_ACTIVE = Message("tray.tray.active", "{running} running", _NOTE, fields={"running": "number"})

TRAY_WAITING = Message(
    "tray.tray.waiting", "{waiting} waiting", _NOTE, fields={"waiting": "number"}
)

TRAY_PAUSED = Message("tray.tray.paused", "{paused} paused", _NOTE, fields={"paused": "number"})

TRAY_SCHEDULER = Message("tray.tray.scheduler", "Use Task Scheduler to make changes", _NOTE)

TRAY_TERMINAL = Message("tray.tray.terminal", "Start it again from the terminal", _NOTE)

TRAY_STATUS = Message("tray.tray.status", "BeatNeat status", _NOTE)

TRAY_PANEL = Message("tray.tray.panel", "Show status panel", _NOTE)

TRAY_OPEN = Message("tray.tray.open", "Open BeatNeat", _NOTE)

TRAY_HEALTH = Message("tray.tray.health", "Health and logs", _NOTE)

TRAY_REVIEW = Message("tray.tray.review", "Open Review in the browser", _NOTE)

TRAY_START = Message("tray.tray.start", "Start server", _NOTE)

TRAY_STOP = Message("tray.tray.stop", "Stop server", _NOTE)

TRAY_RESTART = Message("tray.tray.restart", "Restart server", _NOTE)

TRAY_KEEP = Message("tray.tray.keep", "Keep running", _NOTE)

TRAY_AGAIN = Message("tray.tray.again", "Check again", _NOTE)

TRAY_MIRROR = Message("tray.tray.mirror", "MusicBrainz on this computer", _NOTE)

TRAY_MIRROR_START = Message("tray.tray.mirror_start", "Start MusicBrainz", _NOTE)

TRAY_MIRROR_STOP = Message("tray.tray.mirror_stop", "Stop MusicBrainz", _NOTE)

TRAY_MIRROR_CHECK = Message("tray.tray.mirror_check", "Check MusicBrainz again", _NOTE)

TRAY_MIRROR_SETTINGS = Message("tray.tray.mirror_settings", "MusicBrainz settings…", _NOTE)

TRAY_QUIET = Message("tray.tray.quiet", "Quiet until I close this icon", _NOTE)

TRAY_ALLOW = Message("tray.tray.allow", "Allow BeatNeat to start and stop it…", _NOTE)

TRAY_ASK_RESTART = Message("tray.tray.ask_restart", "When should the server restart?", _NOTE)

TRAY_ASK_STOP = Message("tray.tray.ask_stop", "When should the server stop?", _NOTE)

TRAY_FINISH = Message(
    "tray.tray.finish",
    (
        "It will finish the file in progress and take no new changes. A job that can't pause"
        " will finish first. This may take several minutes."
    ),
    _NOTE,
)

TRAY_PAUSE_RESTART = Message("tray.tray.pause_restart", "Pause work and restart", _NOTE)

TRAY_PAUSE_STOP = Message("tray.tray.pause_stop", "Pause work and stop", _NOTE)

TRAY_AFTER_RESTART = Message("tray.tray.after_restart", "Restart after this job", _NOTE)

TRAY_AFTER_STOP = Message("tray.tray.after_stop", "Stop after this job", _NOTE)

TRAY_STOP_MENU = Message("tray.tray.stop_menu", "Stop server…", _NOTE)

TRAY_RESTART_MENU = Message("tray.tray.restart_menu", "Restart server…", _NOTE)

TRAY_CHECKING = Message("tray.tray.checking", "Checking the server…", _NOTE)

TRAY_PROGRESS = Message("tray.tray.progress", "Job progress", _NOTE)

TRAY_CLOSE_MENU = Message("tray.tray.close_menu", "Close status…", _NOTE)

TRAY_CHECKING_TIP = Message("tray.tray.checking_tip", "BeatNeat · Checking the server…", _NOTE)

TRAY_ASK_CLOSE = Message("tray.tray.ask_close", "Close BeatNeat status?", _NOTE)

TRAY_CLOSE_EFFECT = Message(
    "tray.tray.close_effect", "Closing status leaves the server and its work running.", _NOTE
)

TRAY_CLOSE = Message("tray.tray.close", "Close status", _NOTE)

TRAY_STOP_CLOSE = Message("tray.tray.stop_close", "Stop server and close", _NOTE)

TRAY_KEEP_OPEN = Message("tray.tray.keep_open", "Keep open", _NOTE)

TRAY_BACK = Message("tray.tray.back", "The server is running again.", _NOTE)
