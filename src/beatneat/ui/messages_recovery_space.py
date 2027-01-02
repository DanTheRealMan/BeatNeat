"""Free recovery space, choice of backups, preview and final confirmation."""

from beatneat.messages import Message

_NOTE = "Free recovery space, choice of backups, preview and final confirmation."

RECOVERY_SPACE_INTRO = Message(
    "activity.recovery_space.intro",
    (
        "Full file backup (the default) keeps the originals for Undo. Remove older backups "
        "to free space in the recovery folder. Library files are never touched, and nothing "
        "is removed until you confirm the preview."
    ),
    _NOTE,
)

RECOVERY_SPACE_NETWORK = Message(
    "activity.recovery_space.network",
    (
        "On a network share the Windows Recycle Bin cannot take them, so they are removed "
        "from the recovery folder. The NAS may keep them in its own recycle bin until it is "
        "emptied, so the space may not come back until then."
    ),
    _NOTE,
)

RECOVERY_SPACE_CHANGES = Message(
    "activity.recovery_space.changes",
    "{count} change",
    _NOTE,
    plural="{count} changes",
    fields={"count": "number"},
)

RECOVERY_SPACE_FILES = Message(
    "activity.recovery_space.files",
    "{count} file",
    _NOTE,
    plural="{count} files",
    fields={"count": "number"},
)

RECOVERY_SPACE_DAYS = Message(
    "activity.recovery_space.days",
    "{count} day",
    _NOTE,
    plural="{count} days",
    fields={"count": "number"},
)

RECOVERY_SPACE_THIS = Message("activity.recovery_space.this", "this change", _NOTE)

RECOVERY_SPACE_THESE = Message(
    "activity.recovery_space.these", "these {count} changes", _NOTE, fields={"count": "number"}
)

RECOVERY_SPACE_BIN = Message(
    "activity.recovery_space.bin",
    "They go to the Windows Recycle Bin, where you can restore them until it is emptied.",
    _NOTE,
)

RECOVERY_SPACE_SHARE = Message(
    "activity.recovery_space.share",
    (
        "On a network share the Windows Recycle Bin cannot take them, so they are removed "
        "from the recovery folder. This share has a recycle bin folder ({folder}): while the"
        " NAS recycle bin is on, it keeps them until it is emptied, so the space may not "
        "come back until then."
    ),
    _NOTE,
    fields={"folder": "text"},
)

RECOVERY_SPACE_REMOVED = Message(
    "activity.recovery_space.removed", "They are removed from the recovery folder.", _NOTE
)

RECOVERY_SPACE_EMPTY = Message(
    "activity.recovery_space.empty",
    (
        "Nothing to remove: no change older than {days} (before {cutoff}) has a backup this "
        "choice removes."
    ),
    _NOTE,
    fields={"days": "text", "cutoff": "text"},
)

RECOVERY_SPACE_REMOVES = Message(
    "activity.recovery_space.removes",
    ("Removes the backups of {changes} older than {days} (before {cutoff}): {files}, {size}."),
    _NOTE,
    fields={"changes": "text", "days": "text", "cutoff": "text", "files": "text", "size": "text"},
)

RECOVERY_SPACE_SPACE = Message(
    "activity.recovery_space.space",
    "Space that comes back: {size} once the Recycle Bin is emptied.",
    _NOTE,
    fields={"size": "text"},
)

RECOVERY_SPACE_NETWORK_SPACE = Message(
    "activity.recovery_space.network_space",
    (
        "Space that comes back: up to {size}, once the NAS recycle bin is emptied if the "
        "share keeps one."
    ),
    _NOTE,
    fields={"size": "text"},
)

RECOVERY_SPACE_FREED = Message(
    "activity.recovery_space.freed",
    "Space that comes back: {size}.",
    _NOTE,
    fields={"size": "text"},
)

RECOVERY_SPACE_LOST = Message(
    "activity.recovery_space.lost",
    "Undo is lost: {changes} can no longer be undone.",
    _NOTE,
    fields={"changes": "text"},
)

RECOVERY_SPACE_KEPT = Message(
    "activity.recovery_space.kept",
    (
        "Undo is kept: these changes failed, were rolled back or were already undone; every "
        "change you can still undo keeps its backup."
    ),
    _NOTE,
)

RECOVERY_SPACE_REMAINING = Message(
    "activity.recovery_space.remaining",
    (
        "{changes} older than the cutoff remains for the next run (at most {limit} at a "
        "time); run Free recovery space again to continue."
    ),
    _NOTE,
    plural=(
        "{changes} older than the cutoff remain for the next run (at most {limit} at a "
        "time); run Free recovery space again to continue."
    ),
    fields={"limit": "number", "changes": "text"},
)

RECOVERY_SPACE_INTERRUPTED = Message(
    "activity.recovery_space.interrupted",
    "{count} backup stays, because a change that is not finished still needs it.",
    _NOTE,
    plural="{count} backups stay, because a change that is not finished still needs them.",
    fields={"count": "number"},
)

RECOVERY_SPACE_NEEDED = Message(
    "activity.recovery_space.needed",
    (
        "{changes} older than the cutoff keeps its backup because Undo still needs it. "
        "Choose Also the Undo backups of older changes to remove it too."
    ),
    _NOTE,
    plural=(
        "{changes} older than the cutoff keep their backups because Undo still needs them. "
        "Choose Also the Undo backups of older changes to remove them too."
    ),
    fields={"changes": "text"},
)

RECOVERY_SPACE_CANNOT = Message(
    "activity.recovery_space.cannot",
    "{changes} can no longer be undone.",
    _NOTE,
    fields={"changes": "text"},
)

RECOVERY_SPACE_KEEP = Message(
    "activity.recovery_space.keep", "Every change you can still undo keeps its backup.", _NOTE
)

RECOVERY_SPACE_RECYCLE = Message(
    "activity.recovery_space.recycle", "the Windows Recycle Bin", _NOTE
)

RECOVERY_SPACE_REMOVAL = Message(
    "activity.recovery_space.removal", "removal from the network recovery folder", _NOTE
)

RECOVERY_SPACE_QUESTION = Message(
    "activity.recovery_space.question",
    "Free {size} of recovery space?",
    _NOTE,
    fields={"size": "text"},
)

RECOVERY_SPACE_MOVES = Message(
    "activity.recovery_space.moves", "Moves backups to the Recycle Bin", _NOTE
)

RECOVERY_SPACE_DELETES = Message("activity.recovery_space.deletes", "Removes backups", _NOTE)

RECOVERY_SPACE_SUMMARY = Message(
    "activity.recovery_space.summary",
    "The backups of {changes} older than {days} ({files}, {size}) go to {where}. {undo}",
    _NOTE,
    fields={
        "changes": "text",
        "days": "text",
        "files": "text",
        "size": "text",
        "where": "text",
        "undo": "text",
    },
)

RECOVERY_SPACE_OLDER = Message("activity.recovery_space.older", "Backups of older changes", _NOTE)

RECOVERY_SPACE_IN_BIN = Message(
    "activity.recovery_space.in_bin", "In the Windows Recycle Bin", _NOTE
)

RECOVERY_SPACE_GONE = Message(
    "activity.recovery_space.gone", "Removed from the recovery folder", _NOTE
)

RECOVERY_SPACE_UNDO = Message("activity.recovery_space.undo", "Undo of these changes", _NOTE)

RECOVERY_SPACE_AVAILABLE = Message("activity.recovery_space.available", "Available", _NOTE)

RECOVERY_SPACE_IMPOSSIBLE = Message(
    "activity.recovery_space.impossible", "No longer possible", _NOTE
)

RECOVERY_SPACE_LIBRARY = Message("activity.recovery_space.library", "every library file", _NOTE)

RECOVERY_SPACE_ACTIVITY = Message("activity.recovery_space.activity", "the Activity history", _NOTE)

RECOVERY_SPACE_SETTINGS = Message(
    "activity.recovery_space.settings", "settings and decisions", _NOTE
)

RECOVERY_SPACE_VERIFY = Message(
    "activity.recovery_space.verify",
    (
        "Check every planned backup file is exactly as it was in the preview; stop and "
        "remove nothing if one changed."
    ),
    _NOTE,
)

RECOVERY_SPACE_MOVE = Message(
    "activity.recovery_space.move",
    "Move the planned backup folders to the Windows Recycle Bin together.",
    _NOTE,
)

RECOVERY_SPACE_REMOVE = Message(
    "activity.recovery_space.remove",
    (
        "Remove the planned backup files and their emptied folders from the network recovery"
        " folder (the NAS may keep them in its own recycle bin)."
    ),
    _NOTE,
)

RECOVERY_SPACE_MEASURE = Message(
    "activity.recovery_space.measure", "Measure the recovery folder again.", _NOTE
)

RECOVERY_SPACE_RESTORE = Message(
    "activity.recovery_space.restore",
    "Restore them from the Windows Recycle Bin until it is emptied.",
    _NOTE,
)

RECOVERY_SPACE_NAS = Message(
    "activity.recovery_space.nas",
    "Only the NAS recycle bin, if the share has one, can give them back.",
    _NOTE,
)

RECOVERY_SPACE_FOLDER = Message(
    "activity.recovery_space.folder", "Recovery folder: {root}", _NOTE, fields={"root": "text"}
)

RECOVERY_SPACE_FIRST = Message(
    "activity.recovery_space.first", "Preview what would be removed first.", _NOTE
)

RECOVERY_SPACE_PREVIEW = Message(
    "activity.recovery_space.preview", "Preview of what would be removed", _NOTE
)

RECOVERY_SPACE_FREEING = Message("activity.recovery_space.freeing", "Freeing recovery space", _NOTE)

RECOVERY_SPACE_STEP = Message(
    "activity.recovery_space.step", "Each verified cleanup is one step.", _NOTE
)

RECOVERY_SPACE_WAIT = Message(
    "activity.recovery_space.wait",
    "Available when the running recovery folder check finishes.",
    _NOTE,
)

RECOVERY_SPACE_CHECKING = Message(
    "activity.recovery_space.checking",
    "Checking the recovery folder's backups in the background…",
    _NOTE,
)

RECOVERY_SPACE_CHECK = Message("activity.recovery_space.check", "Checking recovery space", _NOTE)

RECOVERY_SPACE_REVIEW = Message(
    "activity.recovery_space.review", "Review what goes, then free the space.", _NOTE
)

RECOVERY_SPACE_NOTHING = Message(
    "activity.recovery_space.nothing", "Nothing to free with this choice.", _NOTE
)

RECOVERY_SPACE_SAFE = Message(
    "activity.recovery_space.safe", "Freeing recovery space is off in Safe Mode.", _NOTE
)

RECOVERY_SPACE_NONE = Message("activity.recovery_space.none", "Nothing was removed.", _NOTE)

RECOVERY_SPACE_ACTION = Message("activity.recovery_space.action", "free recovery space", _NOTE)

RECOVERY_SPACE_REMOVING = Message(
    "activity.recovery_space.removing", "Removing the previewed backups in the background…", _NOTE
)

RECOVERY_SPACE_COMPLETE = Message(
    "activity.recovery_space.complete", "Recovery space cleanup finished", _NOTE
)

RECOVERY_SPACE_TO_BIN = Message(
    "activity.recovery_space.to_bin", "to the Windows Recycle Bin", _NOTE
)

RECOVERY_SPACE_FROM = Message("activity.recovery_space.from", "from the recovery folder", _NOTE)

RECOVERY_SPACE_RESULT = Message(
    "activity.recovery_space.result",
    "Removed the backups of {changes} ({files}, {size}) {where}.",
    _NOTE,
    fields={"changes": "text", "files": "text", "size": "text", "where": "text"},
)

RECOVERY_SPACE_NAS_KEPT = Message(
    "activity.recovery_space.nas_kept",
    " The NAS may keep them in its own recycle bin until it is emptied.",
    _NOTE,
)

RECOVERY_SPACE_MORE = Message(
    "activity.recovery_space.more",
    " {changes} older than the cutoff remains: preview again to continue.",
    _NOTE,
    plural=" {changes} older than the cutoff remain: preview again to continue.",
    fields={"changes": "text"},
)

RECOVERY_SPACE_FAILED = Message(
    "activity.recovery_space.failed",
    "Nothing was removed: {detail} Preview again.",
    _NOTE,
    fields={"detail": "text"},
)

RECOVERY_SPACE_PREVIEW_FAILED = Message(
    "activity.recovery_space.preview_failed",
    "The preview could not be completed: {detail}",
    _NOTE,
    fields={"detail": "text"},
)

RECOVERY_SPACE_ERROR = Message(
    "activity.recovery_space.error", "Recovery space cleanup could not finish", _NOTE
)
