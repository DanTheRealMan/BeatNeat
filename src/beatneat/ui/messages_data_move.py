"""Move library data and back up before moving."""

from beatneat.messages import Message

_NOTE = "Move library data and back up before moving."

DATA_MOVE_CHANGED = Message(
    "setup.data_move.changed", "The folders changed. Reopen BeatNeat to check them.", _NOTE
)

DATA_MOVE_RETURN = Message(
    "setup.data_move.return",
    "Move the whole folder back, including changes you made since the move.",
    _NOTE,
)

DATA_MOVE_RENAME = Message(
    "setup.data_move.rename",
    (
        "The app's new name is BeatNeat. You can give your library's data the new folder "
        "name too, or leave it where it is. You can move it back at any time."
    ),
    _NOTE,
)

DATA_MOVE_SONGS = Message("setup.data_move.songs", "Your songs stay where they are.", _NOTE)

DATA_MOVE_SOURCE = Message("setup.data_move.source", "From", _NOTE)

DATA_MOVE_TARGET = Message("setup.data_move.target", "To", _NOTE)

DATA_MOVE_LAST = Message(
    "setup.data_move.last", "Last complete backup — {backup}", _NOTE, fields={"backup": "text"}
)

DATA_MOVE_NONE = Message("setup.data_move.none", "None made in this window", _NOTE)

DATA_MOVE_SEPARATE = Message(
    "setup.data_move.separate",
    "Back up first saves your library's data, reviewed covers and saved work separately.",
    _NOTE,
)

DATA_MOVE_PATH = Message(
    "setup.data_move.path",
    "If a backup program or virus scanner uses the old path, give it the new path.",
    _NOTE,
)

DATA_MOVE_WARNING = Message(
    "setup.data_move.warning",
    (
        "These shortcuts or apps may start an older program. It won't start after the move. "
        "Choose Repair in setup to renew the entries."
    ),
    _NOTE,
)

DATA_MOVE_TITLE = Message("setup.data_move.title", "Move your library's data", _NOTE)

DATA_MOVE_WHAT = Message("setup.data_move.what", "What will move", _NOTE)

DATA_MOVE_CHECKING = Message("setup.data_move.checking", "Checking your library…", _NOTE)

DATA_MOVE_PROGRESS = Message("setup.data_move.progress", "Progress", _NOTE)

DATA_MOVE_BACK = Message("setup.data_move.back", "Move back", _NOTE)

DATA_MOVE_MOVE = Message("setup.data_move.move", "Move now", _NOTE)

DATA_MOVE_BACKUP = Message("setup.data_move.backup", "Back up first…", _NOTE)

DATA_MOVE_PAUSE = Message("setup.data_move.pause", "Pause", _NOTE)

DATA_MOVE_RETRY = Message("setup.data_move.retry", "Try again at the next start", _NOTE)

DATA_MOVE_LATER = Message("setup.data_move.later", "Later", _NOTE)

DATA_MOVE_NO_BACKUP = Message("setup.data_move.no_backup", "No extra backup requested.", _NOTE)

DATA_MOVE_WHERE = Message("setup.data_move.where", "Where to save the backup", _NOTE)

DATA_MOVE_SPACE = Message(
    "setup.data_move.space", "Checking how much space the backup needs…", _NOTE
)

DATA_MOVE_CANCEL = Message("setup.data_move.cancel", "Cancel", _NOTE)

DATA_MOVE_RESUME = Message("setup.data_move.resume", "Continue", _NOTE)

DATA_MOVE_PAUSING = Message("setup.data_move.pausing", "Pausing after the current step…", _NOTE)

DATA_MOVE_WAIT = Message(
    "setup.data_move.wait", "Wait for the current step to finish before starting a move.", _NOTE
)

DATA_MOVE_REQUEST = Message(
    "setup.data_move.request", "Ask to move back in Settings > Updates and diagnostics.", _NOTE
)

DATA_MOVE_MOVING = Message("setup.data_move.moving", "Moving your library's data…", _NOTE)

DATA_MOVE_SAVING = Message("setup.data_move.saving", "Backing up…", _NOTE)

DATA_MOVE_COPYING = Message("setup.data_move.copying", "Backing up", _NOTE)

DATA_MOVE_VERIFYING = Message("setup.data_move.verifying", "Checking the backup", _NOTE)

DATA_MOVE_ETA = Message(
    "setup.data_move.eta",
    " · About {minutes} min left in this step",
    _NOTE,
    fields={"minutes": "number"},
)

DATA_MOVE_FINISH = Message(
    "setup.data_move.finish", "Done opens BeatNeat. Restart any server or AI apps you use.", _NOTE
)

DATA_MOVE_NEXT = Message("setup.data_move.next", "Move back at next start…", _NOTE)

DATA_MOVE_DONE = Message("setup.data_move.done", "Done", _NOTE)

DATA_MOVE_UNCHANGED = Message(
    "setup.data_move.unchanged",
    "Later leaves everything in place. You can ask again in Settings.",
    _NOTE,
)

DATA_MOVE_ESTIMATE = Message(
    "setup.data_move.estimate",
    (
        "Save {size} MB in {path} before moving. At 10 MB/s allow about {minutes} min plus "
        "time to check the copy."
    ),
    _NOTE,
    fields={"size": "text", "path": "text", "minutes": "number"},
)

DATA_MOVE_SKIP = Message("setup.data_move.skip", "Skip the extra backup", _NOTE)

DATA_MOVE_REASON = Message("setup.data_move.reason", "Why the move stopped", _NOTE)

DATA_MOVE_NOT_NOW = Message("setup.data_move.not_now", "Not now", _NOTE)

DATA_MOVE_CLOSE = Message("setup.data_move.close", "Close", _NOTE)

DATA_MOVE_DISMISS = Message(
    "setup.data_move.dismiss",
    "{close} clears this request. You can ask again in Settings > Updates and diagnostics.",
    _NOTE,
    fields={"close": "text"},
)

DATA_MOVE_STOPPING = Message("setup.data_move.stopping", "Waiting for a safe place to stop…", _NOTE)

DATA_MOVE_FAILED = Message(
    "setup.data_move.failed", "BeatNeat couldn't clear the request. It may appear again.", _NOTE
)
