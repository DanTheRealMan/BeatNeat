"""Unreadable audio files, backup checks, removal and replacement."""

from beatneat.messages import Message

_NOTE = "Unreadable audio files, backup checks, removal and replacement."

UNREADABLE_FILE = Message("library.unreadable.file", "File", _NOTE)

UNREADABLE_WHY = Message("library.unreadable.why", "Why it can't be read", _NOTE)

UNREADABLE_COPY = Message("library.unreadable.copy", "Readable copy", _NOTE)

UNREADABLE_BACKUP = Message("library.unreadable.backup", "Backup", _NOTE)

UNREADABLE_STATE = Message("library.unreadable.state", "State", _NOTE)

UNREADABLE_INTRO = Message(
    "library.unreadable.intro",
    (
        "BeatNeat can't read the audio of these files. Remove the ones you have another "
        "readable copy of. Activity can restore the batch from the recovery folder. When a "
        "backup copy decodes better, replace the file's audio from it instead."
    ),
    _NOTE,
)

UNREADABLE_STOP = Message(
    "library.unreadable.stop",
    (
        "End the replacement after the current file (it asks first); the files done so far "
        "stay replaced, and Undo puts them back. It can't pause part-way."
    ),
    _NOTE,
)

UNREADABLE_TITLE = Message("library.unreadable.title", "Unreadable files", _NOTE)

UNREADABLE_READING = Message("library.unreadable.reading", "Reading the unreadable files…", _NOTE)

UNREADABLE_CHECK = Message("library.unreadable.check", "Check backups", _NOTE)

UNREADABLE_COMPARE = Message(
    "library.unreadable.compare",
    "Compare each file with its copies in the mirror folders (decodes them; slower).",
    _NOTE,
)

UNREADABLE_CANCEL = Message("library.unreadable.cancel", "Cancel…", _NOTE)

UNREADABLE_REPLACE = Message("library.unreadable.replace", "Replace from backup…", _NOTE)

UNREADABLE_REPLACE_TIP = Message(
    "library.unreadable.replace_tip",
    (
        "Take the selected files' audio from the backup copies that decode better, under "
        "their own tags (asks first)."
    ),
    _NOTE,
)

UNREADABLE_REMOVE = Message("library.unreadable.remove", "Remove…", _NOTE)

UNREADABLE_REMOVE_TIP = Message(
    "library.unreadable.remove_tip",
    (
        "Remove the selected files that have a readable copy (all of them when none is "
        "selected): recoverable, asks first."
    ),
    _NOTE,
)

UNREADABLE_CLOSE = Message("library.unreadable.close", "Close", _NOTE)

UNREADABLE_CLOSE_TIP = Message("library.unreadable.close_tip", "Close this list.", _NOTE)

UNREADABLE_JOB = Message("library.unreadable.job", "the unreadable files job", _NOTE)

UNREADABLE_COMPARING = Message(
    "library.unreadable.comparing", "Comparing the backup copies…", _NOTE
)

UNREADABLE_ACTION = Message("library.unreadable.action", "change these files", _NOTE)

UNREADABLE_NONE = Message(
    "library.unreadable.none", "No selected file has a readable copy to keep instead.", _NOTE
)

UNREADABLE_FILES = Message(
    "library.unreadable.files",
    "{count} file",
    _NOTE,
    plural="{count} files",
    fields={"count": "number"},
)

UNREADABLE_BEFORE = Message(
    "library.unreadable.before",
    "Checking {files} before removing…",
    _NOTE,
    fields={"files": "text"},
)

UNREADABLE_CONTINUING = Message(
    "library.unreadable.continuing",
    "Continuing the paused removal · checking the {files} left…",
    _NOTE,
    fields={"files": "text"},
)

UNREADABLE_PAUSED = Message(
    "library.unreadable.paused",
    "{words} · the removal stays paused with {left} left",
    _NOTE,
    fields={"words": "text", "left": "number"},
)

UNREADABLE_SELECT = Message(
    "library.unreadable.select",
    "Select files whose backup decodes better (Check backups finds them).",
    _NOTE,
)

UNREADABLE_COMPARE_COUNT = Message(
    "library.unreadable.compare_count",
    "Comparing {count} backup copy…",
    _NOTE,
    plural="Comparing {count} backup copies…",
    fields={"count": "number"},
)

UNREADABLE_REPLACING = Message("library.unreadable.replacing", "Replacing from backup", _NOTE)

UNREADABLE_CANCELLING = Message(
    "library.unreadable.cancelling", "Cancelling after the current file…", _NOTE
)

UNREADABLE_PROGRESS = Message(
    "library.unreadable.progress",
    "{text} · {done} of {total}",
    _NOTE,
    fields={"text": "text", "done": "number", "total": "number"},
)

UNREADABLE_LIST_ERROR = Message(
    "library.unreadable.list_error", "The list could not be read", _NOTE
)

UNREADABLE_PREVIEW_ERROR = Message(
    "library.unreadable.preview_error", "The check ended safely · nothing changed", _NOTE
)

UNREADABLE_REMOVED = Message("library.unreadable.removed", "The removal ended", _NOTE)

UNREADABLE_COMPARED = Message(
    "library.unreadable.compared", "The comparison ended safely · nothing changed", _NOTE
)

UNREADABLE_REPLACED = Message("library.unreadable.replaced", "The replacement ended", _NOTE)

UNREADABLE_ENDED = Message("library.unreadable.ended", "Ended", _NOTE)

UNREADABLE_MORE = Message(
    "library.unreadable.more",
    " · paused with {files} left; Continue checks them again and asks you to confirm them",
    _NOTE,
    fields={"files": "text"},
)

UNREADABLE_FAILURES = Message(
    "library.unreadable.failures",
    " · {count} more file can't be decoded (Tools > Full decode check lists them)",
    _NOTE,
    plural=" · {count} more files can't be decoded (Tools > Full decode check lists them)",
    fields={"count": "number"},
)

UNREADABLE_MEASUREMENT = Message(
    "library.unreadable.measurement",
    " · {files} could not be read during measurement",
    _NOTE,
    fields={"files": "text"},
)

UNREADABLE_CANNOT = Message(
    "library.unreadable.cannot",
    "{files} can't be read · {copies}",
    _NOTE,
    fields={"files": "text", "copies": "text"},
)

UNREADABLE_READABLE = Message(
    "library.unreadable.readable",
    "{count} has a readable copy",
    _NOTE,
    plural="{count} have a readable copy",
    fields={"count": "number"},
)

UNREADABLE_OLDER = Message(
    "library.unreadable.older",
    " · {count} more file failed on an older version: Retry on Home first",
    _NOTE,
    plural=" · {count} more files failed on an older version: Retry on Home first",
    fields={"count": "number"},
)

UNREADABLE_CANCELLED = Message(
    "library.unreadable.cancelled", "Removal cancelled. No files changed.", _NOTE
)

UNREADABLE_UNCONFIRMED = Message("library.unreadable.unconfirmed", "Not confirmed", _NOTE)

UNREADABLE_BLOCKED = Message("library.unreadable.blocked", "Nothing can be removed: ", _NOTE)

UNREADABLE_UNCHANGED = Message(
    "library.unreadable.unchanged", "Removal cancelled · nothing changed", _NOTE
)

UNREADABLE_NOT_STARTED = Message("library.unreadable.not_started", "Not started", _NOTE)

UNREADABLE_REMOVING = Message(
    "library.unreadable.removing", "Removing {files}…", _NOTE, fields={"files": "text"}
)

UNREADABLE_REPLACE_CANCELLED = Message(
    "library.unreadable.replace_cancelled", "Replacement cancelled · nothing changed", _NOTE
)

UNREADABLE_REPLACE_AUDIO = Message(
    "library.unreadable.replace_audio", "Replacing {files}' audio…", _NOTE, fields={"files": "text"}
)

UNREADABLE_REMOVE_FILES = Message(
    "library.unreadable.remove_files", "Remove {files}…", _NOTE, fields={"files": "text"}
)

UNREADABLE_REMOVABLE = Message("library.unreadable.removable", "Has a readable copy", _NOTE)

UNREADABLE_NO_READABLE_COPY = Message(
    "library.unreadable.no_readable_copy", "No readable copy", _NOTE
)

UNREADABLE_NAME_TAGS_DISAGREE = Message(
    "library.unreadable.name_tags_disagree", "Name and tags disagree", _NOTE
)

UNREADABLE_ONLY_CHANGED_COPY = Message(
    "library.unreadable.only_changed_copy", "Only copies with changed sound", _NOTE
)

UNREADABLE_BACKUP_BETTER = Message(
    "library.unreadable.backup_better", "A backup decodes better", _NOTE
)

UNREADABLE_NOT_UNREADABLE = Message(
    "library.unreadable.not_unreadable",
    "its audio is not recorded as unreadable (fingerprint it first)",
    _NOTE,
)

UNREADABLE_FILE_MISSING = Message(
    "library.unreadable.file_missing", "it is no longer where the Library has it", _NOTE
)

UNREADABLE_NO_PRINT = Message(
    "library.unreadable.no_print", "no other file of the song has a fingerprint", _NOTE
)

UNREADABLE_DIFFERENT_SONG = Message(
    "library.unreadable.different_song", "its name names another song than its tags", _NOTE
)

UNREADABLE_SOUND_CHANGED = Message(
    "library.unreadable.sound_changed",
    "the Sound workshop changed the sound of its only readable copies",
    _NOTE,
)

UNREADABLE_COPY_UNAVAILABLE = Message(
    "library.unreadable.copy_unavailable", "its readable copy is gone", _NOTE
)

UNREADABLE_COPY_NOT_LISTED = Message(
    "library.unreadable.copy_not_listed", "the chosen copy is not one of its copies", _NOTE
)

UNREADABLE_BACKUP_DECODES_BETTER = Message(
    "library.unreadable.backup_decodes_better",
    "a backup copy decodes better: replace its audio instead",
    _NOTE,
)

UNREADABLE_BACKUP_CHECK_UNAVAILABLE = Message(
    "library.unreadable.backup_check_unavailable",
    "the backups could not be compared (ffmpeg is not available)",
    _NOTE,
)

UNREADABLE_USER_DATA_UNREADABLE = Message(
    "library.unreadable.user_data_unreadable",
    "Plex did not answer, so its ratings and plays could not be kept",
    _NOTE,
)

UNREADABLE_USER_DATA_TARGET_NOT_IN_PLEX = Message(
    "library.unreadable.user_data_target_not_in_plex",
    "its readable copy is not in Plex yet; synchronize it first",
    _NOTE,
)

UNREADABLE_USER_DATA_CARRY_FAILED = Message(
    "library.unreadable.user_data_carry_failed",
    "its Plex ratings and plays could not be carried; it was kept",
    _NOTE,
)

UNREADABLE_NO_MIRROR_FOLDERS = Message(
    "library.unreadable.no_mirror_folders", "No mirror folders set", _NOTE
)

UNREADABLE_CHECK_UNAVAILABLE = Message(
    "library.unreadable.check_unavailable", "Could not compare", _NOTE
)

UNREADABLE_NO_BETTER_BACKUP = Message(
    "library.unreadable.no_better_backup", "No better backup", _NOTE
)

UNREADABLE_BETTER = Message("library.unreadable.better", "Decodes better", _NOTE)

UNREADABLE_FINGERPRINTED = Message(
    "library.unreadable.fingerprinted", "Already fingerprinted", _NOTE
)

UNREADABLE_SCAN_FAILED = Message(
    "library.unreadable.scan_failed", "Scan could not inspect the file", _NOTE
)

UNREADABLE_FINGERPRINT = Message(
    "library.unreadable.fingerprint", "Fingerprint to check for readable copies", _NOTE
)

UNREADABLE_NOT_CONFIRMED = Message(
    "library.unreadable.not_confirmed", "{file} (not confirmed)", _NOTE, fields={"file": "text"}
)

UNREADABLE_NO_COPY = Message("library.unreadable.no_copy", "None", _NOTE)

UNREADABLE_UNCHECKED = Message("library.unreadable.unchecked", "Not checked", _NOTE)

UNREADABLE_MISMATCH = Message(
    "library.unreadable.mismatch",
    (
        "The file name names “{name}”, its tags “{title}”: a copy of the tagged song is not "
        "its copy."
    ),
    _NOTE,
    fields={"name": "text", "title": "text"},
)

UNREADABLE_READABLE_COPY = Message(
    "library.unreadable.readable_copy", "Readable copy: {path}", _NOTE, fields={"path": "text"}
)

UNREADABLE_DECODES = Message(
    "library.unreadable.decodes",
    "Backup copy that decodes better: {path}",
    _NOTE,
    fields={"path": "text"},
)

UNREADABLE_DRM = Message("library.unreadable.drm", "Copy-protected (DRM)", _NOTE)

UNREADABLE_ZEROS = Message("library.unreadable.zeros", "All zeros", _NOTE)

UNREADABLE_NOT_AUDIO = Message("library.unreadable.not_audio", "Not audio", _NOTE)

UNREADABLE_MOSTLY = Message("library.unreadable.mostly", "Mostly unreadable", _NOTE)

UNREADABLE_FRAMES = Message("library.unreadable.frames", "Damaged audio frames", _NOTE)

UNREADABLE_DRM_HELP = Message(
    "library.unreadable.drm_help",
    ("Copy-protected (DRM) — BeatNeat cannot read it. Use another copy or rip the disc again."),
    _NOTE,
)

UNREADABLE_ZEROS_HELP = Message(
    "library.unreadable.zeros_help",
    ("The audio is all zeros: nothing to play. Use another copy, a backup, or rip the disc again."),
    _NOTE,
)

UNREADABLE_NOT_AUDIO_HELP = Message(
    "library.unreadable.not_audio_help",
    (
        "Not audio: the file holds no sound (text, a program or other data behind its tags)."
        " Use another copy."
    ),
    _NOTE,
)

UNREADABLE_MOSTLY_HELP = Message(
    "library.unreadable.mostly_help",
    (
        "Mostly unreadable: less than half of its playing time decodes. Use another copy or "
        "a backup."
    ),
    _NOTE,
)

UNREADABLE_FRAMES_HELP = Message(
    "library.unreadable.frames_help",
    ("Damaged audio frames: the fingerprint tool cannot read it. Use another copy or a backup."),
    _NOTE,
)

UNREADABLE_PERCENT = Message(
    "library.unreadable.percent",
    (
        "Mostly unreadable: only {percent} % of its playing time decodes. Use another copy "
        "or a backup."
    ),
    _NOTE,
    fields={"percent": "number"},
)

UNREADABLE_REMOVE_TITLE = Message(
    "library.unreadable.remove_title",
    "Remove {count} unreadable file",
    _NOTE,
    plural="Remove {count} unreadable files",
    fields={"count": "number"},
)

UNREADABLE_MOVES = Message(
    "library.unreadable.moves",
    "This moves {destinations}. ",
    _NOTE,
    fields={"destinations": "text"},
)

UNREADABLE_PLAYLIST = Message(
    "library.unreadable.playlist",
    "Each file's Plex playlist entries go to its readable copy.",
    _NOTE,
)

UNREADABLE_CARRY = Message(
    "library.unreadable.carry",
    (
        "Each file's Plex playlist entries go to its readable copy, and {count} file gives "
        "its Plex rating, plays, collections and labels to its copy."
    ),
    _NOTE,
    plural=(
        "Each file's Plex playlist entries go to its readable copy, and {count} files give "
        "their Plex ratings, plays, collections and labels to their copies."
    ),
    fields={"count": "number"},
)

UNREADABLE_IN_LIBRARY = Message("library.unreadable.in_library", "In the Library", _NOTE)

UNREADABLE_STAYS = Message(
    "library.unreadable.stays",
    "{destination} · its copy {copy} stays",
    _NOTE,
    fields={"destination": "text", "copy": "text"},
)

UNREADABLE_COMPANION = Message("library.unreadable.companion", "Companion file", _NOTE)

UNREADABLE_VERIFIED = Message("library.unreadable.verified", "Verified companion recovery", _NOTE)

UNREADABLE_VERIFY_COPY = Message(
    "library.unreadable.verify_copy",
    "Check each file and its readable copy are exactly as they were in the preview.",
    _NOTE,
)

UNREADABLE_GIVE = Message(
    "library.unreadable.give",
    (
        "Give each file's Plex rating, plays, collections and labels to its readable copy, "
        "and record it."
    ),
    _NOTE,
)

UNREADABLE_MOVE = Message(
    "library.unreadable.move",
    (
        "Move each file to the Recycle Bin or the recovery folder (never deleted) and point "
        "its Plex playlist entries at its copy."
    ),
    _NOTE,
)

UNREADABLE_RESCAN = Message(
    "library.unreadable.rescan",
    "Ask Plex to rescan the folders and check it no longer lists the removed files.",
    _NOTE,
)

UNREADABLE_AUDIO_TAGS = Message(
    "library.unreadable.audio_tags", "the readable copies' audio and tags", _NOTE
)

UNREADABLE_BACKUPS = Message("library.unreadable.backups", "your backup copies", _NOTE)

UNREADABLE_REVERSIBILITY = Message(
    "library.unreadable.reversibility",
    (
        "Undo in Activity brings the files back from the recovery folder and takes back what"
        " moved in Plex. Restore files in the Recycle Bin in Windows."
    ),
    _NOTE,
)

UNREADABLE_REMOVED_COUNT = Message(
    "library.unreadable.removed_count",
    "Removed {count} unreadable file",
    _NOTE,
    plural="Removed {count} unreadable files",
    fields={"count": "number"},
)

UNREADABLE_KEPT = Message(
    "library.unreadable.kept",
    "{count} file kept (Plex data not carried)",
    _NOTE,
    plural="{count} files kept (Plex data not carried)",
    fields={"count": "number"},
)

UNREADABLE_NOT_MOVED = Message(
    "library.unreadable.not_moved",
    "{count} file not moved",
    _NOTE,
    plural="{count} files not moved",
    fields={"count": "number"},
)

UNREADABLE_IN_RECOVERY = Message(
    "library.unreadable.in_recovery",
    "{count} companion in recovery",
    _NOTE,
    plural="{count} companions in recovery",
    fields={"count": "number"},
)

UNREADABLE_COMPANION_FAILED = Message(
    "library.unreadable.companion_failed",
    "{count} companion not moved",
    _NOTE,
    plural="{count} companions not moved",
    fields={"count": "number"},
)

UNREADABLE_STOPPED = Message("library.unreadable.stopped", "cancelled", _NOTE)

UNREADABLE_RESTORE = Message("library.unreadable.restore", "Restore is in Activity", _NOTE)

UNREADABLE_DETAIL = Message(
    "library.unreadable.detail",
    (
        "Their readable copies keep their place in Plex playlists. Restore in Activity "
        "brings them back."
    ),
    _NOTE,
)

UNREADABLE_ENTERED = Message(
    "library.unreadable.entered", "These companion files entered recovery.", _NOTE
)

UNREADABLE_FAILED_COMPANIONS = Message(
    "library.unreadable.failed_companions", "Some companion files could not enter recovery.", _NOTE
)
