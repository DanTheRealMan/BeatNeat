"""Who writes the library database, status and actions in this window."""

from beatneat.messages import Message

_NOTE = "Who writes the library database, status and actions in this window."

WRITER_ACCESS_HERE = Message("window.writer_access.here", "Writing here", _NOTE)

WRITER_ACCESS_HANDING = Message("window.writer_access.handing", "Handing over…", _NOTE)

WRITER_ACCESS_GIVE = Message("window.writer_access.give", "Give writing back", _NOTE)

WRITER_ACCESS_GIVING = Message("window.writer_access.giving", "Giving back…", _NOTE)

WRITER_ACCESS_DETAIL = Message(
    "window.writer_access.detail",
    (
        "This window writes the library database. It took writing over from the background "
        "server, which is stopped; {give} starts it again and lets it write."
    ),
    _NOTE,
    fields={"give": "text"},
)

WRITER_ACCESS_CLOSING = Message(
    "window.writer_access.closing", "Closing: handing writing back to the background server…", _NOTE
)

WRITER_ACCESS_START = Message(
    "window.writer_access.start", "Start the background server again", _NOTE
)

WRITER_ACCESS_MANUAL = Message(
    "window.writer_access.manual",
    (
        "This window stopped the background server for Take over writing, but that server "
        "did not say how it was started (an older version), so it can't be started again "
        "automatically. Until it runs, nothing writes in the background (automation, "
        "operation runs, Plex health and sync from the API)."
    ),
    _NOTE,
)

WRITER_ACCESS_COMMAND = Message(
    "window.writer_access.command", "Start it with: {hint}.", _NOTE, fields={"hint": "text"}
)

WRITER_ACCESS_FAILED = Message(
    "window.writer_access.failed", "The background server didn't restart", _NOTE
)

WRITER_ACCESS_RESTART = Message(
    "window.writer_access.restart",
    (
        "When BeatNeat closed at {when}, it couldn't start the background server it had "
        "stopped for Take over writing: {reason}"
    ),
    _NOTE,
    fields={"when": "text", "reason": "text"},
)

WRITER_ACCESS_AGAIN = Message(
    "window.writer_access.again",
    "Start it again with: {command}",
    _NOTE,
    fields={"command": "text"},
)

WRITER_ACCESS_RESTART_APP = Message("window.writer_access.restart_app", "Restart BeatNeat", _NOTE)

WRITER_ACCESS_FINISH = Message(
    "window.writer_access.finish",
    "BeatNeat will finish or safely stop active work as it closes.",
    _NOTE,
)

WRITER_ACCESS_CLOSE = Message("window.writer_access.close", "Close BeatNeat", _NOTE)

WRITER_ACCESS_REFUSED = Message("window.writer_access.refused", "Change refused · ", _NOTE)

WRITER_ACCESS_CHANGE = Message("window.writer_access.change", "make this change", _NOTE)

WRITER_ACCESS_NOT_STARTED = Message("window.writer_access.not_started", "Not started · ", _NOTE)

WRITER_ACCESS_READING = Message(
    "window.writer_access.reading",
    "reading what the background server is doing; the question opens once it has answered",
    _NOTE,
)

WRITER_ACCESS_WHO = Message(
    "window.writer_access.who",
    "Not started yet · checking what the background server is doing",
    _NOTE,
)

WRITER_ACCESS_SERVER_MAKES = Message(
    "window.writer_access.server_makes",
    "The background server makes the changes now · continuing: {action}",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_SERVER_AGAIN = Message(
    "window.writer_access.server_again",
    "The background server makes the changes now · start it again here: {action}",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_ONLY = Message(
    "window.writer_access.only",
    " (only for your last click: {action} will not ask)",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_ANSWER = Message(
    "window.writer_access.answer",
    "{action} did not start: answer the open question first",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_STOPPED = Message(
    "window.writer_access.stopped", "Not started · {text}", _NOTE, fields={"text": "text"}
)

WRITER_ACCESS_RETRY = Message(
    "window.writer_access.retry",
    "start {action} again here once this window writes",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_CONTINUES = Message(
    "window.writer_access.continues", "; {action} continues", _NOTE, fields={"action": "text"}
)

WRITER_ACCESS_NEXT = Message(
    "window.writer_access.next",
    "{action} continues once this window writes",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_LATEST = Message(
    "window.writer_access.latest",
    "only your last click continues once this window writes: {action}",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_EXCEPT = Message(
    "window.writer_access.except", " ({action} does not)", _NOTE, fields={"action": "text"}
)

WRITER_ACCESS_TAKING = Message("window.writer_access.taking", "Taking over writing · ", _NOTE)

WRITER_ACCESS_THEN = Message(
    "window.writer_access.then",
    "Then: {action} (where you clicked).",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_ACTION = Message(
    "window.writer_access.action", "Not started · {action}: ", _NOTE, fields={"action": "text"}
)

WRITER_ACCESS_UNCHANGED = Message(
    "window.writer_access.unchanged",
    "Not started · this window stays read-only; nothing changed",
    _NOTE,
)

WRITER_ACCESS_CHANGED = Message(
    "window.writer_access.changed",
    "Not started · what writes changed while the question was open; click {button} again",
    _NOTE,
    fields={"button": "text"},
)

WRITER_ACCESS_RETRY_HERE = Message(
    "window.writer_access.retry_here",
    "This window writes now · {action} again here",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_CONTINUING = Message(
    "window.writer_access.continuing",
    "This window writes now · continuing: {action}",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_CLOSED = Message(
    "window.writer_access.closed",
    (
        "Not started · the window you clicked {button} in has closed; open it and click "
        "{again} again"
    ),
    _NOTE,
    fields={"button": "text", "again": "text"},
)

WRITER_ACCESS_SELECTION = Message(
    "window.writer_access.selection",
    (
        "Not started · what you clicked changed while this window switched to writing; click"
        " {button} again"
    ),
    _NOTE,
    fields={"button": "text"},
)

WRITER_ACCESS_OWNER = Message(
    "window.writer_access.owner",
    "Not started · the window you clicked in has closed; open it and {action} again",
    _NOTE,
    fields={"action": "text"},
)

WRITER_ACCESS_DID_NOT = Message(
    "window.writer_access.did_not", "{action} did not start", _NOTE, fields={"action": "text"}
)

WRITER_ACCESS_RECOVERING = Message(
    "window.writer_access.recovering", "startup recovery is running; try again in a moment.", _NOTE
)

WRITER_ACCESS_RECOVERY_FAILURE = Message(
    "window.writer_access.recovery_failure",
    "read-only: startup recovery failed. Close BeatNeat and start it again.",
    _NOTE,
)

WRITER_ACCESS_TRANSITION = Message(
    "window.writer_access.transition",
    "this window is handing writing to the server; {verb} again in a moment.",
    _NOTE,
    fields={"verb": "text"},
)

WRITER_ACCESS_CONNECT = Message(
    "window.writer_access.connect", "connect your AcoustID account", _NOTE
)

WRITER_ACCESS_RUNNING = Message(
    "window.writer_access.running", "startup recovery is running", _NOTE
)

WRITER_ACCESS_READ_ONLY = Message(
    "window.writer_access.read_only", "read-only (startup recovery failed)", _NOTE
)

WRITER_ACCESS_TO_SERVER = Message(
    "window.writer_access.to_server", "handing writing to the server", _NOTE
)

WRITER_ACCESS_CHECKING = Message(
    "window.writer_access.checking", "Checking interrupted changes.", _NOTE
)

WRITER_ACCESS_BROWSE = Message(
    "window.writer_access.browse",
    "{part} You can browse while changes wait.",
    _NOTE,
    fields={"part": "text"},
)

WRITER_ACCESS_CHECK = Message("window.writer_access.check", "Checking interrupted changes", _NOTE)

WRITER_ACCESS_INTERRUPTED = Message(
    "window.writer_access.interrupted", "An interrupted change could not be closed", _NOTE
)

WRITER_ACCESS_ALBUM = Message(
    "window.writer_access.album", "Some files didn't follow their album", _NOTE
)

WRITER_ACCESS_RUN = Message("window.writer_access.run", "run this tool", _NOTE)

WRITER_ACCESS_CHECKING_SERVER = Message(
    "window.writer_access.checking_server", "checking the background server", _NOTE
)

WRITER_ACCESS_WRITER_CHANGED = Message(
    "window.writer_access.writer_changed",
    "The database writer changed. Review the action again.",
    _NOTE,
)

WRITER_ACCESS_UNAVAILABLE = Message(
    "window.writer_access.unavailable", "The application database is unavailable.", _NOTE
)

WRITER_ACCESS_UNDO = Message("window.writer_access.undo", "an Undo", _NOTE)

WRITER_ACCESS_RETRY_UNDO = Message(
    "window.writer_access.retry_undo",
    "Waiting for the background server to connect. Try Undo again once it connects.",
    _NOTE,
)

WRITER_ACCESS_NEEDED = Message("window.writer_access.needed", "Restart needed", _NOTE)

WRITER_ACCESS_WORKING = Message("window.writer_access.working", "working", _NOTE)

WRITER_ACCESS_HAND = Message(
    "window.writer_access.hand",
    "Handing writing to the server: {progress}.",
    _NOTE,
    fields={"progress": "text"},
)

WRITER_ACCESS_TAKE = Message("window.writer_access.take", "Taking over…", _NOTE)

WRITER_ACCESS_TAKING_DETAIL = Message(
    "window.writer_access.taking_detail",
    "Taking over writing: {progress}. {detail}",
    _NOTE,
    fields={"progress": "text", "detail": "text"},
)

WRITER_ACCESS_RECOVERY = Message("window.writer_access.recovery", "Recovering", _NOTE)

WRITER_ACCESS_READONLY_FAILED = Message(
    "window.writer_access.readonly_failed", "Read-only · recovery failed", _NOTE
)

WRITER_ACCESS_RETURNING = Message(
    "window.writer_access.returning",
    "Giving writing back: {progress}.",
    _NOTE,
    fields={"progress": "text"},
)

WRITER_ACCESS_HAND_LABEL = Message(
    "window.writer_access.hand_label", "Hand writing to the server…", _NOTE
)

WRITER_ACCESS_ALONGSIDE = Message(
    "window.writer_access.alongside",
    (
        "This window writes the library database. The background server on this computer "
        "runs read-only beside it; {button} (this chip's menu) lets the server write "
        "instead."
    ),
    _NOTE,
    fields={"button": "text"},
)

WRITER_ACCESS_BESIDE = Message(
    "window.writer_access.beside",
    (
        "This window writes the library database. The background server on this computer "
        "runs read-only beside it."
    ),
    _NOTE,
)

WRITER_ACCESS_NO_SERVER = Message(
    "window.writer_access.no_server",
    (
        "This window writes the library database. No read-only background server answers on "
        "this computer, so there is nothing to hand writing to."
    ),
    _NOTE,
)

WRITER_ACCESS_BEFORE = Message(
    "window.writer_access.before",
    "This window checks for interrupted work before it writes.",
    _NOTE,
)

WRITER_ACCESS_FAILURE = Message(
    "window.writer_access.failure",
    "This window is read-only: its check for interrupted work failed.",
    _NOTE,
)

WRITER_ACCESS_BUSY = Message(
    "window.writer_access.busy",
    "Handing writing to the server · still working; see its progress window",
    _NOTE,
)

WRITER_ACCESS_CANNOT = Message(
    "window.writer_access.cannot", "Hand writing to the server is not available · ", _NOTE
)

WRITER_ACCESS_INACTIVE = Message(
    "window.writer_access.inactive", "this window is not writing now", _NOTE
)

WRITER_ACCESS_SILENT = Message(
    "window.writer_access.silent", "no read-only background server answers on this computer", _NOTE
)

WRITER_ACCESS_CANCELLED = Message(
    "window.writer_access.cancelled",
    "Hand-over cancelled · nothing changed; this window keeps writing",
    _NOTE,
)

WRITER_ACCESS_GIVING_BUSY = Message(
    "window.writer_access.giving_busy",
    "Giving writing back · still working; see its progress window",
    _NOTE,
)

WRITER_ACCESS_CANNOT_GIVE = Message(
    "window.writer_access.cannot_give",
    (
        "Give writing back is not available · this window did not take writing over from the"
        " background server, or it is not writing now"
    ),
    _NOTE,
)

WRITER_ACCESS_GIVE_CANCELLED = Message(
    "window.writer_access.give_cancelled",
    "Give writing back cancelled · nothing changed; this window keeps writing",
    _NOTE,
)

WRITER_ACCESS_STILL = Message(
    "window.writer_access.still",
    (
        "The background server still runs. Once it answers read-only beside this window, "
        "{button} (the writer chip's menu) hands writing to it."
    ),
    _NOTE,
    fields={"button": "text"},
)

WRITER_ACCESS_OLDER = Message(
    "window.writer_access.older",
    (
        "The background server did not say how it was started (an older version), so it "
        "can't be started from here. Start it with: {hint}. Once it answers, {button} hands "
        "writing to it."
    ),
    _NOTE,
    fields={"hint": "text", "button": "text"},
)

WRITER_ACCESS_NO_RETURN = Message(
    "window.writer_access.no_return", "Give writing back not started · ", _NOTE
)

WRITER_ACCESS_RETURN_FAILED = Message(
    "window.writer_access.return_failed", "Give writing back not started", _NOTE
)

WRITER_ACCESS_START_SERVER = Message(
    "window.writer_access.start_server", "starting the background server", _NOTE
)

WRITER_ACCESS_ERROR = Message(
    "window.writer_access.error", "it failed ({error}).", _NOTE, fields={"error": "text"}
)

WRITER_ACCESS_WAIT_SERVER = Message(
    "window.writer_access.wait_server", "waiting for the background server to answer", _NOTE
)

WRITER_ACCESS_RETRY_RETURN = Message(
    "window.writer_access.retry_return", "Give writing back not started · try again", _NOTE
)

WRITER_ACCESS_RESTARTING = Message(
    "window.writer_access.restarting", "Giving writing back · starting the background server", _NOTE
)

WRITER_ACCESS_STOPPING = Message(
    "window.writer_access.stopping",
    "Giving writing back · stopping; this window keeps writing",
    _NOTE,
)

WRITER_ACCESS_RETURNING_STATUS = Message(
    "window.writer_access.returning_status", "Giving writing back · ", _NOTE
)

WRITER_ACCESS_CANNOT_TAKE = Message(
    "window.writer_access.cannot_take", "The background server can't take writing", _NOTE
)

WRITER_ACCESS_REFUSAL = Message(
    "window.writer_access.refusal",
    (
        "It started again, but it can't take writing from this window: {reason} This window "
        "keeps writing."
    ),
    _NOTE,
    fields={"reason": "text"},
)

WRITER_ACCESS_STOPPED_RETURN = Message(
    "window.writer_access.stopped_return", "Give writing back stopped", _NOTE
)

WRITER_ACCESS_RETURNED = Message(
    "window.writer_access.returned",
    (
        "The background server runs again, read-only; this window keeps writing. {button} "
        "(the writer chip's menu) hands writing to it."
    ),
    _NOTE,
    fields={"button": "text"},
)

WRITER_ACCESS_LOST = Message(
    "window.writer_access.lost",
    (
        "The background server runs again, but this window no longer writes, so nothing was "
        "handed over. "
    ),
    _NOTE,
)

WRITER_ACCESS_NOW = Message(
    "window.writer_access.now", "Now: {state}.", _NOTE, fields={"state": "text"}
)

WRITER_ACCESS_ANSWERS = Message(
    "window.writer_access.answers",
    "Giving writing back · the background server answers; handing writing to it",
    _NOTE,
)

WRITER_ACCESS_WAITING_ANSWER = Message(
    "window.writer_access.waiting_answer",
    (
        "The background server runs again, read-only; this window keeps writing. Once it "
        "answers, {button} (the writer chip's menu) hands writing to it."
    ),
    _NOTE,
    fields={"button": "text"},
)

WRITER_ACCESS_STARTED = Message(
    "window.writer_access.started", "The background server started", _NOTE
)

WRITER_ACCESS_NO_ANSWER = Message(
    "window.writer_access.no_answer",
    (
        "It started again but has not answered yet, so this window keeps writing. Once it "
        "answers, {button} (the writer chip's menu) hands writing to it."
    ),
    _NOTE,
    fields={"button": "text"},
)

WRITER_ACCESS_NO_START = Message(
    "window.writer_access.no_start", "The background server didn't start", _NOTE
)

WRITER_ACCESS_NOT_RUNNING = Message(
    "window.writer_access.not_running",
    "It could not be started again: {reason} This window keeps writing.",
    _NOTE,
    fields={"reason": "text"},
)

WRITER_ACCESS_GIVE_STOPPED = Message(
    "window.writer_access.give_stopped",
    "Give writing back stopped · nothing changed; this window keeps writing",
    _NOTE,
)

WRITER_ACCESS_GIVE_FAILED = Message(
    "window.writer_access.give_failed", "Give writing back failed", _NOTE
)

WRITER_ACCESS_START_FAILED = Message(
    "window.writer_access.start_failed",
    "Starting the background server failed ({message}). This window keeps writing.",
    _NOTE,
    fields={"message": "text"},
)

WRITER_ACCESS_HAND_CANCEL = Message(
    "window.writer_access.hand_cancel",
    ("Hand-over cancelled · this window is not writing now, so there is nothing to hand over"),
    _NOTE,
)

WRITER_ACCESS_HAND_STOPPED = Message(
    "window.writer_access.hand_stopped", "Hand-over not started · ", _NOTE
)

WRITER_ACCESS_HAND_RETRY = Message(
    "window.writer_access.hand_retry", "Hand-over not started · try again in a moment", _NOTE
)

WRITER_ACCESS_RELEASE = Message("window.writer_access.release", "letting go of writing here", _NOTE)

WRITER_ACCESS_HANDING_STATUS = Message(
    "window.writer_access.handing_status", "Handing writing to the server…", _NOTE
)

WRITER_ACCESS_WAIT = Message("window.writer_access.wait", "waiting for ", _NOTE)

WRITER_ACCESS_NOW_RUNNING = Message("window.writer_access.now_running", "Running here now:", _NOTE)

WRITER_ACCESS_AFTER = Message(
    "window.writer_access.after", "The hand-over starts once it has finished.", _NOTE
)

WRITER_ACCESS_HAND_STATUS = Message(
    "window.writer_access.hand_status", "Hand writing to the server · ", _NOTE
)

WRITER_ACCESS_DURATION = Message(
    "window.writer_access.duration",
    ("Handing writing to the server · it takes at most about a minute and cannot stop halfway"),
    _NOTE,
)

WRITER_ACCESS_HANDING_PROGRESS = Message(
    "window.writer_access.handing_progress", "Handing writing to the server · ", _NOTE
)

WRITER_ACCESS_PROBLEM = Message(
    "window.writer_access.problem",
    (
        "The hand-over to the server failed ({message}). If the server did not take writing,"
        " the next change made here takes it back; the server also takes it by itself within"
        " about 20 seconds."
    ),
    _NOTE,
    fields={"message": "text"},
)

WRITER_ACCESS_HAND_ERROR = Message("window.writer_access.hand_error", "Hand-over failed · ", _NOTE)

WRITER_ACCESS_HAND_FAILED = Message("window.writer_access.hand_failed", "Hand-over failed", _NOTE)

WRITER_ACCESS_SAFE = Message("window.writer_access.safe", " — Safe Mode", _NOTE)

WRITER_ACCESS_LOCKED = Message("window.writer_access.locked", " — Read-only", _NOTE)

WRITER_ACCESS_WAITING = Message(
    "window.writer_access.waiting",
    "Taking over writing · still waiting for the background server",
    _NOTE,
)

WRITER_ACCESS_CANCEL_WAIT = Message(
    "window.writer_access.cancel_wait",
    (
        "Take over writing · still cancelling the server's drain; try again once the server "
        "has answered"
    ),
    _NOTE,
)

WRITER_ACCESS_CANNOT_TAKEOVER = Message(
    "window.writer_access.cannot_takeover", "Take over writing is not available · ", _NOTE
)

WRITER_ACCESS_NOT_ASKED = Message(
    "window.writer_access.not_asked",
    "Take over writing is not available · nothing was asked of the lease holder",
    _NOTE,
)

WRITER_ACCESS_SERVER_ACTIVITY = Message(
    "window.writer_access.server_activity", "reading what the background server is doing", _NOTE
)

WRITER_ACCESS_TAKE_ACTIVITY = Message(
    "window.writer_access.take_activity",
    "Take over writing · reading what the background server is doing",
    _NOTE,
)

WRITER_ACCESS_NOTHING = Message(
    "window.writer_access.nothing", "Take over writing · nothing to take over: ", _NOTE
)

WRITER_ACCESS_TAKE_CANCELLED = Message(
    "window.writer_access.take_cancelled",
    "Take over cancelled · nothing was asked of the server; the window stays read-only",
    _NOTE,
)

WRITER_ACCESS_IDLE = Message(
    "window.writer_access.idle", "waiting for the background server to be idle", _NOTE
)

WRITER_ACCESS_DRAIN = Message(
    "window.writer_access.drain", "asking the background server to drain", _NOTE
)

WRITER_ACCESS_NO_REQUEST = Message(
    "window.writer_access.no_request",
    "There is no request to take over writing in progress.",
    _NOTE,
)

WRITER_ACCESS_STOP_TAKE = Message(
    "window.writer_access.stop_take",
    "Taking over writing · stopping; once asked to drain, the server keeps draining",
    _NOTE,
)

WRITER_ACCESS_DRAIN_NOW = Message(
    "window.writer_access.drain_now",
    "Taking over writing · draining now, without waiting for the server to be idle",
    _NOTE,
)

WRITER_ACCESS_TAKE_STOPPED = Message(
    "window.writer_access.take_stopped",
    "Take over stopped · nothing was asked of the server; the window stays read-only",
    _NOTE,
)

WRITER_ACCESS_TOOK = Message(
    "window.writer_access.took",
    (
        "Took over writing · the background server has exited; startup recovery runs first, "
        "changes are refused until it has finished"
    ),
    _NOTE,
)

WRITER_ACCESS_STILL_READ = Message("window.writer_access.still_read", "Still read-only · ", _NOTE)

WRITER_ACCESS_CANCEL_DRAIN = Message(
    "window.writer_access.cancel_drain", "Let the server continue (cancel the drain)", _NOTE
)

WRITER_ACCESS_CANCEL_HINT = Message(
    "window.writer_access.cancel_hint",
    (
        "{button} asks the server from here, after checking that it still holds the lease "
        "(refused once it has started exiting)."
    ),
    _NOTE,
    fields={"button": "text"},
)

WRITER_ACCESS_STILL_TITLE = Message("window.writer_access.still_title", "Still read-only", _NOTE)

WRITER_ACCESS_READ_FAILED = Message(
    "window.writer_access.read_failed",
    "reading it failed ({message}).",
    _NOTE,
    fields={"message": "text"},
)

WRITER_ACCESS_TAKE_FAILED = Message(
    "window.writer_access.take_failed", "Still read-only · take over writing failed", _NOTE
)

WRITER_ACCESS_FAILURE_DETAIL = Message(
    "window.writer_access.failure_detail",
    "Take over writing failed ({message}); this window stays read-only.",
    _NOTE,
    fields={"message": "text"},
)

WRITER_ACCESS_CANCELLING = Message(
    "window.writer_access.cancelling",
    "Cancelling the drain · still waiting for the server's answer",
    _NOTE,
)

WRITER_ACCESS_STOP_WAIT = Message(
    "window.writer_access.stop_wait",
    (
        "Drain not cancelled · Take over writing is waiting for the server again; stop "
        "waiting first (the Taking over… chip's menu)"
    ),
    _NOTE,
)

WRITER_ACCESS_ASK_CONTINUE = Message(
    "window.writer_access.ask_continue",
    "Cancelling the drain · asking the background server to accept writes again",
    _NOTE,
)

WRITER_ACCESS_CANCEL_PROGRESS = Message(
    "window.writer_access.cancel_progress", "Cancelling the drain · ", _NOTE
)

WRITER_ACCESS_CANCEL_ERROR = Message(
    "window.writer_access.cancel_error", "Drain not cancelled · cancelling the drain failed", _NOTE
)

WRITER_ACCESS_NOT_CANCELLED = Message(
    "window.writer_access.not_cancelled", "Drain not cancelled", _NOTE
)

WRITER_ACCESS_DRAIN_ERROR = Message(
    "window.writer_access.drain_error",
    (
        "Cancelling the server's drain failed ({message}); it may still be draining. This "
        "window stays read-only."
    ),
    _NOTE,
    fields={"message": "text"},
)

WRITER_ACCESS_PAUSING = Message(
    "window.writer_access.pausing", "pausing the background read of BPM, key and mood tags", _NOTE
)

WRITER_ACCESS_DUPLICATES = Message(
    "window.writer_access.duplicates", "removing or restoring duplicate copies", _NOTE
)

WRITER_ACCESS_SETTLE = Message(
    "window.writer_access.settle", "settling an interrupted file change", _NOTE
)

WRITER_ACCESS_COVERS = Message("window.writer_access.covers", "writing album covers", _NOTE)

WRITER_ACCESS_TOOL = Message("window.writer_access.tool", "a tool's write", _NOTE)

WRITER_ACCESS_JOB = Message("window.writer_access.job", "a background job", _NOTE)

WRITER_ACCESS_QUEUED = Message(
    "window.writer_access.queued",
    "{count} queued Review Apply",
    _NOTE,
    plural="{count} queued Review Applies",
    fields={"count": "number"},
)

WRITER_ACCESS_PLEX = Message(
    "window.writer_access.plex",
    "a queued Plex update of {count} file",
    _NOTE,
    plural="a queued Plex update of {count} files",
    fields={"count": "number"},
)

WRITER_ACCESS_COVER = Message("window.writer_access.cover", "a queued cover write", _NOTE)
