"""Interrupted copies, cleanup preview and progress."""

from beatneat.messages import Message

_NOTE = "Interrupted copies, cleanup preview and progress."

INTERRUPTED_STAGE_INTRO = Message(
    "activity.interrupted_stage.intro",
    (
        "When an Apply, a cover write or an Undo was interrupted before it published "
        "anything, startup recovery moved its own incomplete copy into the backup folder's "
        "interrupted-stage folder and kept it. The file the operation started from was "
        "unchanged, so these copies are no longer needed. Nothing is removed until you "
        "confirm the preview."
    ),
    _NOTE,
)

INTERRUPTED_STAGE_FOLDERS = Message(
    "activity.interrupted_stage.folders",
    "{count} folder",
    _NOTE,
    plural="{count} folders",
    fields={"count": "number"},
)

INTERRUPTED_STAGE_FILES = Message(
    "activity.interrupted_stage.files",
    "{count} file",
    _NOTE,
    plural="{count} files",
    fields={"count": "number"},
)

INTERRUPTED_STAGE_CLEARS = Message(
    "activity.interrupted_stage.clears",
    "Clears the copies of {folders}: {files}, {size}.",
    _NOTE,
    fields={"folders": "text", "files": "text", "size": "text"},
)

INTERRUPTED_STAGE_NONE = Message(
    "activity.interrupted_stage.none",
    "Nothing to clear: no interrupted-stage copy can be cleared now.",
    _NOTE,
)

INTERRUPTED_STAGE_EMPTY = Message(
    "activity.interrupted_stage.empty",
    "Nothing to clear: the backup folder has no interrupted-stage copies.",
    _NOTE,
)

INTERRUPTED_STAGE_PROTECTED = Message(
    "activity.interrupted_stage.protected",
    "{folders} kept: its operation still needs recovery attention or is still open.",
    _NOTE,
    plural="{folders} kept: their operation still needs recovery attention or is still open.",
    fields={"folders": "text"},
)

INTERRUPTED_STAGE_BIN = Message(
    "activity.interrupted_stage.bin",
    "They go to the Windows Recycle Bin, where you can restore them until it is emptied.",
    _NOTE,
)

INTERRUPTED_STAGE_QUESTION = Message(
    "activity.interrupted_stage.question",
    "Clear {folders} of interrupted-stage copies?",
    _NOTE,
    fields={"folders": "text"},
)

INTERRUPTED_STAGE_MOVES = Message(
    "activity.interrupted_stage.moves", "Moves copies to the Recycle Bin", _NOTE
)

INTERRUPTED_STAGE_SUMMARY = Message(
    "activity.interrupted_stage.summary",
    "The incomplete copies of {folders} ({files}, {size}) go to the Windows Recycle Bin.",
    _NOTE,
    fields={"folders": "text", "files": "text", "size": "text"},
)

INTERRUPTED_STAGE_COPIES = Message(
    "activity.interrupted_stage.copies", "Interrupted-stage copies", _NOTE
)

INTERRUPTED_STAGE_IN_BIN = Message(
    "activity.interrupted_stage.in_bin", "In the Windows Recycle Bin", _NOTE
)

INTERRUPTED_STAGE_LIBRARY = Message(
    "activity.interrupted_stage.library", "every library file", _NOTE
)

INTERRUPTED_STAGE_BACKUPS = Message(
    "activity.interrupted_stage.backups", "every transaction backup", _NOTE
)

INTERRUPTED_STAGE_RECOVERY = Message(
    "activity.interrupted_stage.recovery",
    "the copies of operations that still need recovery",
    _NOTE,
)

INTERRUPTED_STAGE_VERIFY = Message(
    "activity.interrupted_stage.verify",
    (
        "Check every planned file is exactly as it was in the preview; stop and remove "
        "nothing if one changed."
    ),
    _NOTE,
)

INTERRUPTED_STAGE_MOVE = Message(
    "activity.interrupted_stage.move", "Move each planned folder to the Windows Recycle Bin.", _NOTE
)

INTERRUPTED_STAGE_RECORD = Message(
    "activity.interrupted_stage.record", "Record the cleanup in Activity.", _NOTE
)

INTERRUPTED_STAGE_RESTORE = Message(
    "activity.interrupted_stage.restore",
    "Restore them from the Windows Recycle Bin until it is emptied.",
    _NOTE,
)

INTERRUPTED_STAGE_CLEAR = Message("activity.interrupted_stage.clear", "Clear the copies", _NOTE)

INTERRUPTED_STAGE_FIRST = Message(
    "activity.interrupted_stage.first", "Preview what would be cleared first.", _NOTE
)

INTERRUPTED_STAGE_PROGRESS = Message(
    "activity.interrupted_stage.progress", "Interrupted-stage cleanup progress", _NOTE
)

INTERRUPTED_STAGE_CHECK = Message(
    "activity.interrupted_stage.check", "the interrupted copies check", _NOTE
)

INTERRUPTED_STAGE_CLEARING = Message(
    "activity.interrupted_stage.clearing", "Clearing interrupted copies", _NOTE
)

INTERRUPTED_STAGE_CHECKING = Message(
    "activity.interrupted_stage.checking",
    "Checking the interrupted-stage folder in the background…",
    _NOTE,
)

INTERRUPTED_STAGE_REVIEW = Message(
    "activity.interrupted_stage.review", "Review what goes, then clear the copies.", _NOTE
)

INTERRUPTED_STAGE_NOTHING = Message(
    "activity.interrupted_stage.nothing", "Nothing to clear.", _NOTE
)

INTERRUPTED_STAGE_WAIT = Message(
    "activity.interrupted_stage.wait", "Available when the cleanup check finishes.", _NOTE
)

INTERRUPTED_STAGE_SAFE = Message(
    "activity.interrupted_stage.safe", "Clearing copies is off in Safe Mode.", _NOTE
)

INTERRUPTED_STAGE_UNCHANGED = Message(
    "activity.interrupted_stage.unchanged", "Nothing was removed.", _NOTE
)

INTERRUPTED_STAGE_ACTION = Message("activity.interrupted_stage.action", "clear these copies", _NOTE)

INTERRUPTED_STAGE_REMOVING = Message(
    "activity.interrupted_stage.removing", "Clearing the previewed copies in the background…", _NOTE
)

INTERRUPTED_STAGE_REQUEST = Message(
    "activity.interrupted_stage.request", "the current cleanup request", _NOTE
)

INTERRUPTED_STAGE_NO_CANCEL = Message(
    "activity.interrupted_stage.no_cancel",
    "There is no interrupted-copies cleanup to cancel.",
    _NOTE,
)

INTERRUPTED_STAGE_LINE = Message(
    "activity.interrupted_stage.line", "Clearing copies · {line}", _NOTE, fields={"line": "text"}
)

INTERRUPTED_STAGE_COPIES_PROGRESS = Message(
    "activity.interrupted_stage.copies_progress", "Clearing copies.", _NOTE
)

INTERRUPTED_STAGE_PAUSE = Message(
    "activity.interrupted_stage.pause",
    "Cleanup paused. Continue to review the remaining folders.",
    _NOTE,
)

INTERRUPTED_STAGE_CANCEL = Message(
    "activity.interrupted_stage.cancel",
    "Cleanup cancelled. The folders already cleared stay in the Recycle Bin.",
    _NOTE,
)

INTERRUPTED_STAGE_CLEARED = Message(
    "activity.interrupted_stage.cleared", "Interrupted copies cleared", _NOTE
)

INTERRUPTED_STAGE_FAILED = Message(
    "activity.interrupted_stage.failed", "The cleanup could not finish.", _NOTE
)

INTERRUPTED_STAGE_ERROR = Message(
    "activity.interrupted_stage.error", "Cleanup could not finish", _NOTE
)

INTERRUPTED_STAGE_DONE = Message(
    "activity.interrupted_stage.done",
    "Cleared the copies of {folders} ({files}, {size}); Activity records it.",
    _NOTE,
    fields={"folders": "text", "files": "text", "size": "text"},
)

INTERRUPTED_STAGE_UPDATE = Message(
    "activity.interrupted_stage.update",
    "Could not update the cleanup. {detail}",
    _NOTE,
    fields={"detail": "text"},
)

INTERRUPTED_STAGE_PREVIEW = Message(
    "activity.interrupted_stage.preview",
    "The preview could not be completed: {detail}",
    _NOTE,
    fields={"detail": "text"},
)
