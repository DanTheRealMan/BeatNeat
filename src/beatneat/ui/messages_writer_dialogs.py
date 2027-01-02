"""Take over writing and Give writing back, confirmations and progress."""

from beatneat.messages import Message

_NOTE = "Take over writing and Give writing back, confirmations and progress."

WRITER_DIALOGS_WORK = Message("window.writer_dialogs.work", "The server has work in flight:", _NOTE)

WRITER_DIALOGS_NO_WORK = Message(
    "window.writer_dialogs.no_work", "The server has no work in flight:", _NOTE
)

WRITER_DIALOGS_STOPPING = Message("window.writer_dialogs.stopping", "Stopping…", _NOTE)

WRITER_DIALOGS_WAIT = Message(
    "window.writer_dialogs.wait", "Wait until idle, then take over", _NOTE
)

WRITER_DIALOGS_DRAIN = Message("window.writer_dialogs.drain", "Drain now", _NOTE)

WRITER_DIALOGS_CHECKING = Message(
    "window.writer_dialogs.checking", "Reading what the background server is doing…", _NOTE
)

WRITER_DIALOGS_IDLE = Message(
    "window.writer_dialogs.idle", "Waiting until the background server is idle…", _NOTE
)

WRITER_DIALOGS_DRAINING = Message(
    "window.writer_dialogs.draining", "The background server is draining…", _NOTE
)

WRITER_DIALOGS_TAKING = Message(
    "window.writer_dialogs.taking", "Taking the database writer lease…", _NOTE
)

WRITER_DIALOGS_ACTIVE = Message("window.writer_dialogs.active", "The server is in use:", _NOTE)

WRITER_DIALOGS_QUIET = Message(
    "window.writer_dialogs.quiet", "The server looks idle right now:", _NOTE
)

WRITER_DIALOGS_TITLE = Message("window.writer_dialogs.title", "Taking over writing", _NOTE)

WRITER_DIALOGS_DRAIN_TIP = Message(
    "window.writer_dialogs.drain_tip",
    "Ask the server to drain at once, without waiting for it to be idle.",
    _NOTE,
)

WRITER_DIALOGS_STOP = Message("window.writer_dialogs.stop", "Stop", _NOTE)

WRITER_DIALOGS_STOP_TIP = Message(
    "window.writer_dialogs.stop_tip",
    (
        "Stop the take-over: before the drain request nothing is asked of the server; after "
        "it, the server keeps draining."
    ),
    _NOTE,
)

WRITER_DIALOGS_SEND = Message("window.writer_dialogs.send", "Hand writing to the server", _NOTE)

WRITER_DIALOGS_GIVE = Message("window.writer_dialogs.give", "Give writing back", _NOTE)

WRITER_DIALOGS_WAIT_SEND = Message("window.writer_dialogs.wait_send", "Wait, then hand over", _NOTE)

WRITER_DIALOGS_STARTING = Message(
    "window.writer_dialogs.starting", "Starting the background server…", _NOTE
)

WRITER_DIALOGS_ANSWERING = Message(
    "window.writer_dialogs.answering", "Waiting for the background server to answer…", _NOTE
)

WRITER_DIALOGS_WAITING = Message(
    "window.writer_dialogs.waiting", "Waiting until nothing runs in this window…", _NOTE
)

WRITER_DIALOGS_HANDING = Message(
    "window.writer_dialogs.handing", "Handing writing to the server…", _NOTE
)

WRITER_DIALOGS_VERIFYING = Message(
    "window.writer_dialogs.verifying", "Checking that the server writes now…", _NOTE
)

WRITER_DIALOGS_SERVER = Message(
    "window.writer_dialogs.server",
    "The server is writing now; it checks for interrupted work first…",
    _NOTE,
)

WRITER_DIALOGS_TAKING_BACK = Message(
    "window.writer_dialogs.taking_back", "The server did not take writing; taking it back…", _NOTE
)

WRITER_DIALOGS_EXPLAIN = Message(
    "window.writer_dialogs.explain",
    (
        "This window took writing over from the background server, which stopped. Give "
        "writing back to it?"
    ),
    _NOTE,
)

WRITER_DIALOGS_START = Message(
    "window.writer_dialogs.start",
    "BeatNeat starts the server again, as it does when this window closes.",
    _NOTE,
)

WRITER_DIALOGS_AFTER = Message(
    "window.writer_dialogs.after",
    "Once it answers, this window waits until nothing runs here, then hands writing to it.",
    _NOTE,
)

WRITER_DIALOGS_CHECK = Message(
    "window.writer_dialogs.check",
    (
        "The server checks for interrupted work first, then writes. This window becomes "
        "read-only; Take over writing… brings writing back here."
    ),
    _NOTE,
)

WRITER_DIALOGS_TIMEOUT = Message(
    "window.writer_dialogs.timeout",
    (
        "If the server has not taken writing within {seconds} seconds of the hand-over, this"
        " window takes it back and says so."
    ),
    _NOTE,
    fields={"seconds": "number"},
)

WRITER_DIALOGS_ASK_SEND = Message(
    "window.writer_dialogs.ask_send", "Hand writing to the server?", _NOTE
)

WRITER_DIALOGS_ASK_GIVE = Message(
    "window.writer_dialogs.ask_give", "Give writing back to the background server?", _NOTE
)

WRITER_DIALOGS_BUSY = Message(
    "window.writer_dialogs.busy", "Something is still running here", _NOTE
)

WRITER_DIALOGS_RUNNING = Message(
    "window.writer_dialogs.running",
    "This window hands writing over only when nothing runs in it. Running now:",
    _NOTE,
)

WRITER_DIALOGS_DELAY = Message(
    "window.writer_dialogs.delay",
    (
        "{wait} waits until it has finished (its progress shows meanwhile; stop it in the "
        "activity strip to hand over sooner). Cancel changes nothing."
    ),
    _NOTE,
    fields={"wait": "text"},
)

WRITER_DIALOGS_HAND_TITLE = Message(
    "window.writer_dialogs.hand_title", "Handing writing to the server", _NOTE
)

WRITER_DIALOGS_CANCEL = Message("window.writer_dialogs.cancel", "Cancel", _NOTE)

WRITER_DIALOGS_CANCEL_TIP = Message(
    "window.writer_dialogs.cancel_tip",
    "Stop waiting and keep writing here; nothing has changed yet.",
    _NOTE,
)

WRITER_DIALOGS_DURATION = Message(
    "window.writer_dialogs.duration",
    "The hand-over takes at most about a minute; it cannot stop halfway.",
    _NOTE,
)
