"""Removal and recovery in Library and Review."""

from beatneat.messages import Message

REMOVAL_UNAVAILABLE = Message(
    "removal.unavailable",
    "Delete unavailable",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_WAIT = Message(
    "removal.wait",
    "Delete waiting",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_FAILED = Message(
    "removal.failed",
    "Delete failed",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_ISSUES = Message(
    "removal.issues",
    "Delete completed with issues",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_NONE = Message(
    "removal.none",
    "No files selected",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_SELECT = Message(
    "removal.select",
    "Select one or more Library or Review tracks first.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_BUSY = Message(
    "removal.busy",
    "BeatNeat is working on one of these files. Wait until it is done, or select other files.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_CHANGED = Message(
    "removal.changed",
    "The selection changed. Choose Delete again.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_INVALID = Message(
    "removal.invalid",
    "The Delete result was invalid.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_PREVIEW = Message(
    "removal.preview",
    "Preview the removal again.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_RESTORING = Message(
    "removal.restoring",
    "Restoring files from the recovery folder",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_RESTORE_OFF = Message(
    "removal.restore_off",
    "Restore unavailable",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_UNDO_GONE = Message(
    "removal.undo_gone",
    "That removal can no longer be undone from here",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_WAITS = Message(
    "removal.waits",
    "Restore waits for the running job to finish",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_CHECKING = Message(
    "removal.checking",
    "Checking the recovery copies…",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_NO_RESULT = Message(
    "removal.no_result",
    "The restore returned no usable result.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_CHECK_ACTIVITY = Message(
    "removal.check_activity",
    "Check Activity for the server's restore result.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_NO_START = Message(
    "removal.no_start",
    "Restore could not start. No file was changed.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_RESTORE_FAILED = Message(
    "removal.restore_failed",
    "Restore failed",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_RESTORE_ISSUES = Message(
    "removal.restore_issues",
    "Restore completed with issues",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_ALREADY = Message(
    "removal.already",
    "These files are already back.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_BIN = Message(
    "removal.bin",
    "Restore the files from the Windows Recycle Bin.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_MISSING = Message(
    "removal.missing",
    "Nothing restored. The recovery copy is missing or has changed.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_TITLE = Message(
    "removal.title",
    "Restore {files} from the recovery folder",
    "Library and Review. Removing files or restoring verified copies.",
    fields={"files": "text"},
)

REMOVAL_EYEBROW = Message(
    "removal.eyebrow",
    "Restores files",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_SUMMARY = Message(
    "removal.summary",
    "BeatNeat puts {files} ({size}) back in their original folders. It checks each copy "
    "against the SHA-256 fingerprint saved at removal and verifies each restored file.",
    "Library and Review. Removing files or restoring verified copies.",
    fields={"files": "text", "size": "text"},
)

REMOVAL_LOCATION = Message(
    "removal.location",
    "Location",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_FOLDER = Message(
    "removal.folder",
    "Recovery folder",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_LINE = Message(
    "removal.line",
    "Restore playlist line {line}",
    "Library and Review. Removing files or restoring verified copies.",
    fields={"line": "text"},
)

REMOVAL_REMOVED = Message(
    "removal.removed",
    "Removed entry",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_OTHER = Message(
    "removal.other",
    "every other file",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_TAGS = Message(
    "removal.tags", "tags", "Library and Review. Removing files or restoring verified copies."
)

REMOVAL_SETTINGS = Message(
    "removal.settings",
    "settings",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_VERIFY = Message(
    "removal.verify",
    "Check each recovery copy is exactly the copy that was removed.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_PUT_BACK = Message(
    "removal.put_back",
    "Copy it back to its folder and verify it there.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_RECORD = Message(
    "removal.record",
    "Record each restore in Activity.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_AGAIN = Message(
    "removal.again",
    "Preview another removal from Library.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_CANCEL = Message(
    "removal.cancel",
    "Restore cancelled · files unchanged",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_DONE = Message(
    "removal.done",
    "Restored {files} from the recovery folder · each copy verified",
    "Library and Review. Removing files or restoring verified copies.",
    fields={"files": "text"},
)

REMOVAL_BACK = Message(
    "removal.back",
    "Restored {files}.",
    "Library and Review. Removing files or restoring verified copies.",
    fields={"files": "text"},
)

REMOVAL_EXACT = Message(
    "removal.exact",
    "Each file came back from the recovery folder, byte for byte the copy that was removed.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_LEFT = Message(
    "removal.left",
    "{count} not restored",
    "Library and Review. Removing files or restoring verified copies.",
    fields={"count": "text"},
)

REMOVAL_PROGRESS = Message(
    "removal.progress",
    "Restoring {files} from the recovery folder…",
    "Library and Review. Removing files or restoring verified copies.",
    fields={"files": "text"},
)

REMOVAL_FRESH = Message(
    "removal.fresh",
    "Open a fresh server restore preview.",
    "Library and Review. Removing files or restoring verified copies.",
)

REMOVAL_MOVED = Message(
    "removal.moved",
    "Moved {files}. Files left unchanged · {left}.",
    "Library. The result after a removal.",
    fields={"files": "text", "left": "text"},
)

REMOVAL_COMPANIONS = Message(
    "removal.companions",
    "Also check these related files. {detail}",
    "Library. The result after a removal.",
    fields={"detail": "text"},
)

REMOVAL_RESTORE_ACTION = Message(
    "removal.restore_action", "restore removed songs", "Library. The result after a removal."
)
