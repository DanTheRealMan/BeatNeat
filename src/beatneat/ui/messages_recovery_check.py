"""Check interrupted changes and resolve a recovery entry."""

from beatneat.messages import Message

_NOTE = "Check interrupted changes and resolve a recovery entry."

RECOVERY_CHECK_CHECKING = Message(
    "activity.recovery_check.checking", "Checking the files in the background…", _NOTE
)

RECOVERY_CHECK_FILES = Message(
    "activity.recovery_check.files", "The affected files as they are now", _NOTE
)

RECOVERY_CHECK_STATUS = Message("activity.recovery_check.status", "Check and resolve status", _NOTE)

RECOVERY_CHECK_PREVIOUS = Message(
    "activity.recovery_check.previous", "The entry before this one.", _NOTE
)

RECOVERY_CHECK_NEXT = Message("activity.recovery_check.next", "The next entry.", _NOTE)

RECOVERY_CHECK_REFRESH = Message(
    "activity.recovery_check.refresh", "Read the files and the library's records again.", _NOTE
)

RECOVERY_CHECK_REVIEW = Message(
    "activity.recovery_check.review",
    ("Decide the files again in Review instead; a fresh decision is needed before any write."),
    _NOTE,
)

RECOVERY_CHECK_RECORD = Message(
    "activity.recovery_check.record",
    "BeatNeat can prove what happened to this entry: record it. No file is changed.",
    _NOTE,
)

RECOVERY_CHECK_MARK = Message(
    "activity.recovery_check.mark",
    (
        "Record that you checked these files and they are as you expect. Only the journal "
        "changes; Undo puts the entry back."
    ),
    _NOTE,
)

RECOVERY_CHECK_RESTORE = Message(
    "activity.recovery_check.restore",
    "Put this entry back in the recovery list. No file changes.",
    _NOTE,
)

RECOVERY_CHECK_CHECK = Message(
    "activity.recovery_check.check", "checking the recovery entry", _NOTE
)

RECOVERY_CHECK_RECORDING = Message(
    "activity.recovery_check.recording", "recording the recovery decision", _NOTE
)

RECOVERY_CHECK_PUTTING = Message(
    "activity.recovery_check.putting", "putting the entry back in the recovery list", _NOTE
)

RECOVERY_CHECK_SETTLING = Message(
    "activity.recovery_check.settling", "settling the recovery entry", _NOTE
)

RECOVERY_CHECK_JOB = Message("activity.recovery_check.job", "the recovery job", _NOTE)

RECOVERY_CHECK_SAFE = Message(
    "activity.recovery_check.safe", "Available after restarting outside Safe Mode.", _NOTE
)

RECOVERY_CHECK_ENTRY = Message(
    "activity.recovery_check.entry",
    "Entry {pos} of {total}",
    _NOTE,
    fields={"pos": "number", "total": "number"},
)

RECOVERY_CHECK_FIRST = Message("activity.recovery_check.first", "This is the first entry.", _NOTE)

RECOVERY_CHECK_LAST = Message("activity.recovery_check.last", "This is the last entry.", _NOTE)

RECOVERY_CHECK_CHOOSE = Message(
    "activity.recovery_check.choose", "Choose a recovery entry to check.", _NOTE
)

RECOVERY_CHECK_CANNOT = Message(
    "activity.recovery_check.cannot", "This entry cannot be settled from its records.", _NOTE
)

RECOVERY_CHECK_BEFORE = Message(
    "activity.recovery_check.before", "Check this entry before marking it resolved.", _NOTE
)

RECOVERY_CHECK_NO_UNDO = Message(
    "activity.recovery_check.no_undo", "This entry has no recovery decision to undo.", _NOTE
)

RECOVERY_CHECK_SAVING = Message("activity.recovery_check.saving", "Recording your decision…", _NOTE)

RECOVERY_CHECK_RETURNING = Message(
    "activity.recovery_check.returning", "Putting the entry back in the recovery list…", _NOTE
)

RECOVERY_CHECK_PROCESSING = Message(
    "activity.recovery_check.processing", "Settling the entry from its records…", _NOTE
)

RECOVERY_CHECK_ALREADY = Message(
    "activity.recovery_check.already", "This recovery entry is already resolved.", _NOTE
)

RECOVERY_CHECK_EMPTY = Message(
    "activity.recovery_check.empty", "There are no files to open in Review.", _NOTE
)

RECOVERY_CHECK_SETTLED = Message("activity.recovery_check.settled", "Settled. ", _NOTE)

RECOVERY_CHECK_UNSETTLED = Message("activity.recovery_check.unsettled", "Not settled. ", _NOTE)

RECOVERY_CHECK_COMPLETE = Message(
    "activity.recovery_check.complete", "This entry no longer needs attention.", _NOTE
)

RECOVERY_CHECK_MORE = Message(
    "activity.recovery_check.more",
    "And {count} more file of this entry.",
    _NOTE,
    plural="And {count} more files of this entry.",
    fields={"count": "number"},
)

RECOVERY_CHECK_MARKED = Message(
    "activity.recovery_check.marked",
    "Marked as resolved. Undo puts it back in the recovery list.",
    _NOTE,
)

RECOVERY_CHECK_RESOLVE = Message(
    "activity.recovery_check.resolve",
    "If these files are as you expect, mark the entry as resolved. No file changes.",
    _NOTE,
)

RECOVERY_CHECK_FILE = Message("activity.recovery_check.file", "The file", _NOTE)
