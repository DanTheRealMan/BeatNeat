"""Writer menu, Settings and the confirmation before switching writers."""

from beatneat.messages import Message

_NOTE = "Writer menu, Settings and the confirmation before switching writers."

WRITER_CONTROLS_TAKE = Message(
    "window.writer_controls.take",
    (
        "Ask the background server that holds the database writer lease to drain and exit, "
        "then take the lease (asks for confirmation first)."
    ),
    _NOTE,
)

WRITER_CONTROLS_STOP = Message("window.writer_controls.stop", "Stop waiting for the server", _NOTE)

WRITER_CONTROLS_STOP_HINT = Message(
    "window.writer_controls.stop_hint",
    "Stop waiting; the window stays read-only and the server keeps draining.",
    _NOTE,
)

WRITER_CONTROLS_HAND = Message(
    "window.writer_controls.hand",
    (
        "Let the background server on this computer write instead of this window: once "
        "nothing runs here, the server takes writing and this window becomes read-only (asks"
        " for confirmation first)."
    ),
    _NOTE,
)

WRITER_CONTROLS_GIVE = Message(
    "window.writer_controls.give",
    (
        "Start the background server again and let it write instead of this window: once "
        "nothing runs here, it takes writing and this window becomes read-only (asks for "
        "confirmation first)."
    ),
    _NOTE,
)

WRITER_CONTROLS_HERE = Message(
    "window.writer_controls.here", "This window writes the library database.", _NOTE
)

WRITER_CONTROLS_ROW = Message("window.writer_controls.row", "Who writes", _NOTE)

WRITER_CONTROLS_WHO = Message(
    "window.writer_controls.who", "Who writes the library database", _NOTE
)

WRITER_CONTROLS_HAND_HINT = Message(
    "window.writer_controls.hand_hint",
    (
        "Let the background server on this computer write instead of this window (offered "
        "while it runs read-only beside this window)."
    ),
    _NOTE,
)

WRITER_CONTROLS_TAKEOVER = Message(
    "window.writer_controls.takeover",
    (
        "Ask the background server that writes now to stop, then write here (offered while "
        "this window is read-only beside it)."
    ),
    _NOTE,
)

WRITER_CONTROLS_RESTART = Message(
    "window.writer_controls.restart",
    (
        "Start the background server this window took writing from again, and let it write "
        "(offered after Take over writing, while that server is stopped)."
    ),
    _NOTE,
)

WRITER_CONTROLS_QUESTION = Message(
    "window.writer_controls.question",
    (
        "The background server on this computer is running read-only, because this window "
        "writes the library database. Hand writing to it?"
    ),
    _NOTE,
)

WRITER_CONTROLS_FINISH = Message(
    "window.writer_controls.finish",
    "This window first waits until nothing runs here, then stops starting changes.",
    _NOTE,
)

WRITER_CONTROLS_CHECK = Message(
    "window.writer_controls.check",
    "The server takes writing and checks for interrupted work first.",
    _NOTE,
)

WRITER_CONTROLS_READONLY = Message(
    "window.writer_controls.readonly",
    (
        "This window becomes read-only. Changes that can run on the server go through it; "
        "Take over writing… brings writing back here."
    ),
    _NOTE,
)

WRITER_CONTROLS_TIMEOUT = Message(
    "window.writer_controls.timeout",
    (
        "If the server has not taken writing within {seconds} seconds, this window takes it "
        "back and says so."
    ),
    _NOTE,
    fields={"seconds": "number"},
)

WRITER_CONTROLS_UNAVAILABLE = Message(
    "window.writer_controls.unavailable", "Take over writing is not available", _NOTE
)

WRITER_CONTROLS_NO_HOLDER = Message(
    "window.writer_controls.no_holder",
    (
        "This window could not read which process holds the database writer lease, so it "
        "asks nothing of any process. When that process stops, the next change made here "
        "takes the lease (startup recovery runs first)."
    ),
    _NOTE,
)

WRITER_CONTROLS_AFTER = Message(
    "window.writer_controls.after",
    ("After it stops, the next change made here takes the lease (startup recovery runs first)."),
    _NOTE,
)

WRITER_CONTROLS_DESKTOP = Message(
    "window.writer_controls.desktop",
    (
        "{name} holds the database writer lease: another BeatNeat window. A desktop window "
        "cannot be drained, so this window asks nothing of it. Close that window (it "
        "releases the lease when it closes). "
    ),
    _NOTE,
    fields={"name": "text"},
)

WRITER_CONTROLS_MCP = Message(
    "window.writer_controls.mcp",
    (
        "{name} holds the database writer lease: the automation MCP server. This window can "
        "drain only the background server, so it asks nothing of the MCP server; the client "
        "that started it stops it (or drains it over MCP). "
    ),
    _NOTE,
    fields={"name": "text"},
)

WRITER_CONTROLS_PROCESS = Message(
    "window.writer_controls.process",
    (
        "{name} holds the database writer lease. This window can drain only the background "
        "server, so it asks nothing of this process. "
    ),
    _NOTE,
    fields={"name": "text"},
)

WRITER_CONTROLS_REMOTE = Message(
    "window.writer_controls.remote",
    (
        "{name} holds the database writer lease, but it runs on another computer ({host}); "
        "this window drains only a background server on this computer, so it asks nothing of"
        " it. Drain it where it runs (beatneat automation drain). "
    ),
    _NOTE,
    fields={"name": "text", "host": "text"},
)

WRITER_CONTROLS_ASK = Message(
    "window.writer_controls.ask", "Take over writing from the background server?", _NOTE
)

WRITER_CONTROLS_WAIT = Message("window.writer_controls.wait", "Wait until idle", _NOTE)

WRITER_CONTROLS_CHOICES = Message(
    "window.writer_controls.choices",
    (
        "{wait} (recommended): this window asks for the drain only after the server has run "
        "no operation for {duration}. A client's ledger batch runs as separate operations "
        "(approve, Full Auto, verify); waiting keeps a batch from being cut between them. It"
        " waits at most {limit} and then asks nothing. {now} asks at once: a batch between "
        "two of its steps is left half done (recoverable)."
    ),
    _NOTE,
    fields={"wait": "text", "duration": "text", "limit": "text", "now": "text"},
)

WRITER_CONTROLS_OPERATION = Message("window.writer_controls.operation", "an operation", _NOTE)

WRITER_CONTROLS_WRITE = Message("window.writer_controls.write", "a write", _NOTE)

WRITER_CONTROLS_READ = Message("window.writer_controls.read", "a read", _NOTE)

WRITER_CONTROLS_WRITING = Message("window.writer_controls.writing", "Writing now", _NOTE)

WRITER_CONTROLS_RUNNING = Message("window.writer_controls.running", "Running now", _NOTE)

WRITER_CONTROLS_ACCEPTS = Message(
    "window.writer_controls.accepts", "The server accepts writes again", _NOTE
)

WRITER_CONTROLS_NOT_DRAINING = Message(
    "window.writer_controls.not_draining", "The server was not draining", _NOTE
)

WRITER_CONTROLS_EXITING = Message(
    "window.writer_controls.exiting", "The server is already exiting", _NOTE
)

WRITER_CONTROLS_NO_DRAIN = Message("window.writer_controls.no_drain", "No drain to cancel", _NOTE)

WRITER_CONTROLS_LAST = Message(
    "window.writer_controls.last",
    "Last finished: {operation} ({kind}){time}.",
    _NOTE,
    fields={"operation": "text", "kind": "text", "time": "text"},
)

WRITER_CONTROLS_NONE = Message(
    "window.writer_controls.none", "No operation has finished since the server started", _NOTE
)

WRITER_CONTROLS_COMPLETED = Message(
    "window.writer_controls.completed",
    "{count} operation finished since it started.",
    _NOTE,
    plural="{count} operations finished since it started.",
    fields={"count": "number"},
)

WRITER_CONTROLS_STARTED = Message(
    "window.writer_controls.started",
    " started {clock}, {duration} ago",
    _NOTE,
    fields={"clock": "text", "duration": "text"},
)

WRITER_CONTROLS_AT = Message(
    "window.writer_controls.at",
    " at {clock}, {duration} ago",
    _NOTE,
    fields={"clock": "text", "duration": "text"},
)

WRITER_CONTROLS_MINUTES = Message(
    "window.writer_controls.minutes",
    "{count} minute",
    _NOTE,
    plural="{count} minutes",
    fields={"count": "number"},
)
