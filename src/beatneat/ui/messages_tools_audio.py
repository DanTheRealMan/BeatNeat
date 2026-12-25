"""English texts of the audio file tools (0.9.9). ``review_messages.py`` offers them too.

Each text has a stable context that starts with ``tools.``, a note for the translator and typed
fields; its name starts with the tool's name. Render only at display time. The texts every tool
page shares are in ``messages_tools_shared.py``.

Put a tool's texts under its heading, so additions for other tools merge without a conflict.
"""

from __future__ import annotations

from beatneat.messages import Message

# Fingerprint look-alikes -------------------------------------------------------------------------

# Integrity check ---------------------------------------------------------------------------------

# Changed files -----------------------------------------------------------------------------------

# Full decode check -------------------------------------------------------------------------------

DECODE_SUBTITLE = Message(
    "tools.decode.subtitle",
    "Decode every file to its last frame to find damage inside the audio",
    "Full decode check, the line below the title.",
)
DECODE_LAST = Message(
    "tools.decode.last",
    "last check {when}",
    "Full decode check, in the line about the Library. For example: last check today 22:10.",
    fields={"when": "text"},
)
DECODE_NEVER = Message(
    "tools.decode.never",
    "{n} never checked",
    "Full decode check, in the line about the Library: files without any result.",
    plural="{n} never checked",
    fields={"n": "number"},
)
DECODE_NOT_FOUND = Message(
    "tools.decode.not_found",
    "{n} not found at the last scan",
    "Full decode check, in the line about the Library: files that no check can open.",
    plural="{n} not found at the last scan",
    fields={"n": "number"},
)
DECODE_SCAN_ERRORS = Message(
    "tools.decode.scan_errors",
    "{n} the scan could not read",
    "Full decode check, in the line about the Library: files that no check opens.",
    plural="{n} the scan could not read",
    fields={"n": "number"},
)
DECODE_READS_TIP = Message(
    "tools.decode.reads_tip",
    "The check changes nothing outside BeatNeat. Replace from backup writes music files, after "
    "one confirmation.",
    "Full decode check, tip of the chip Reads only. Replace from backup is a button.",
)
DECODE_CHOICE_MISSING = Message(
    "tools.decode.choice_missing",
    "Not verified yet",
    "Full decode check, card: which files to check.",
)
DECODE_CHOICE_MISSING_NOTE = Message(
    "tools.decode.choice_missing_note",
    "New and changed files, plus MP3s from an older check that need another look.",
    "Full decode check, what the card Not verified yet covers.",
)
DECODE_CHOICE_SINCE = Message(
    "tools.decode.choice_since",
    "Not verified since a date",
    "Full decode check, card: which files to check.",
)
DECODE_CHOICE_SINCE_NOTE = Message(
    "tools.decode.choice_since_note",
    "Also decodes files whose last check is older than the date.",
    "Full decode check, what the card Not verified since a date covers.",
)
DECODE_CHOICE_ALL_NOTE = Message(
    "tools.decode.choice_all_note",
    "Decodes the whole Library. This can take days.",
    "Full decode check, what the card Every file again covers. The number of files stands "
    "before it.",
)
DECODE_CHOICE_STREAM = Message(
    "tools.decode.choice_stream",
    "Quick glitch check for MP3s",
    "Full decode check, card: a check that decodes nothing.",
)
DECODE_CHOICE_STREAM_NOTE = Message(
    "tools.decode.choice_stream_note",
    "No decode: reads frames only, much faster. It can only add the verdict Plays with glitches.",
    "Full decode check, what the card Quick glitch check for MP3s does. Keep the verdict's words.",
)
DECODE_SINCE_LABEL = Message(
    "tools.decode.since_label",
    "Last check before",
    "Full decode check, name of the date field.",
)
DECODE_CHECK_COUNT = Message(
    "tools.decode.check_count",
    "Check {n} file",
    "Full decode check, the button that starts the check. An action, not a result.",
    plural="Check {n} files",
    fields={"n": "number"},
)
DECODE_CHECK_TIP = Message(
    "tools.decode.check_tip",
    "Reads the files and keeps the results in BeatNeat. No file changes.",
    "Full decode check, tip of the button Check.",
)
DECODE_READS_ONLY = Message(
    "tools.decode.reads_only",
    "Files are only read. Pause keeps every result.",
    "Full decode check, beside the button Check, and while the check runs.",
)
DECODE_READS_ONLY_COUNT = Message(
    "tools.decode.reads_only_count",
    "Files are only read, {n} at a time. Pause keeps every result.",
    "Full decode check, beside the button Check, and while the check runs.",
    plural="Files are only read, {n} at a time. Pause keeps every result.",
    fields={"n": "number"},
)
DECODE_ON_SERVER = Message(
    "tools.decode.on_server",
    "Runs on the background server. Files are only read. Pause keeps every result.",
    "Full decode check, beside the button Check in a window that only reads.",
)
DECODE_CANCEL_CHECK_TIP = Message(
    "tools.decode.cancel_check_tip",
    "Ends the check and forgets its place. It asks first. Every result so far is kept.",
    "Full decode check, tip of the button Cancel.",
)
DECODE_CANCEL_COMPARE_TIP = Message(
    "tools.decode.cancel_compare_tip",
    "Ends the comparison. Nothing is written.",
    "Full decode check, tip of the button Cancel while files are compared with backup copies.",
)
DECODE_CANCEL_WRITE_TIP = Message(
    "tools.decode.cancel_write_tip",
    "Ends after the current file. It asks first. Files already done stay as they are.",
    "Full decode check, tip of the button Cancel during Replace from backup or its Undo.",
)
DECODE_CANCELLED_AFTER = Message(
    "tools.decode.cancelled_after",
    "Cancelled after {n} file; the results so far are kept and Check takes the rest.",
    "Full decode check, the result. Check is the button's name.",
    plural="Cancelled after {n} files; the results so far are kept and Check takes the rest.",
    fields={"n": "number"},
)
DECODE_CURRENT_FOUND = Message(
    "tools.decode.current_found",
    "Every file the last scan could read has a result; nothing changed since.",
    "Full decode check, the result when no file is left to check. The files the scan did not "
    "find or could not read are counted after it.",
)
DECODE_NO_FILES = Message(
    "tools.decode.no_files",
    "There is no file to check.",
    "Full decode check, the result when the Library has no file that can be opened.",
)
DECODE_LEFT_NOT_FOUND = Message(
    "tools.decode.left_not_found",
    "{n} file was not found at the last scan and was not checked.",
    "Full decode check, in the result.",
    plural="{n} files were not found at the last scan and were not checked.",
    fields={"n": "number"},
)
DECODE_LEFT_SCAN_ERRORS = Message(
    "tools.decode.left_scan_errors",
    "{n} file could not be read by the last scan and was not checked.",
    "Full decode check, in the result.",
    plural="{n} files could not be read by the last scan and were not checked.",
    fields={"n": "number"},
)
DECODE_LEFT_OTHERS = Message(
    "tools.decode.left_others",
    "{n} more file was not checked.",
    "Full decode check, in the result, after the files left out for a known reason.",
    plural="{n} more files were not checked.",
    fields={"n": "number"},
)
DECODE_RUNNING = Message(
    "tools.decode.running",
    "Decoding files",
    "Full decode check, heading of the running check.",
)
DECODE_RUNNING_STREAM = Message(
    "tools.decode.running_stream",
    "Reading the frames of MP3s",
    "Full decode check, heading of the running quick glitch check.",
)
DECODE_RUNNING_COMPARE = Message(
    "tools.decode.running_compare",
    "Comparing with backup copies",
    "Full decode check, heading while cleaner copies are looked for. Nothing is written.",
)
DECODE_RUNNING_UNDO = Message(
    "tools.decode.running_undo",
    "Putting the originals back",
    "Full decode check, heading of the running Undo.",
)
DECODE_COMPARE_NOTE = Message(
    "tools.decode.compare_note",
    "Nothing is written yet. You see every change before you confirm.",
    "Full decode check, while cleaner copies are looked for.",
)
DECODE_WRITE_NOTE = Message(
    "tools.decode.write_note",
    "Each file's original is kept, so Undo can put it back.",
    "Full decode check, while the audio of files is replaced.",
)
DECODE_CHIP_ALL = Message(
    "tools.decode.chip_all",
    "All findings",
    "Full decode check, filter button above the list: every verdict.",
)
DECODE_CHIP_ALL_TIP = Message(
    "tools.decode.chip_all_tip",
    "Every file the check found something in.",
    "Full decode check, tip of the filter button All findings.",
)
DECODE_CHIP_DAMAGED_TIP = Message(
    "tools.decode.chip_damaged_tip",
    "Audio inside the file is damaged or missing.",
    "Full decode check, tip of the filter button Damaged.",
)
DECODE_CHIP_UNDECODABLE_TIP = Message(
    "tools.decode.chip_undecodable_tip",
    "The decoder could not play the file.",
    "Full decode check, tip of the filter button Can't be decoded.",
)
DECODE_CHIP_GLITCH_TIP = Message(
    "tools.decode.chip_glitch_tip",
    "The music jumps where frames are missing or damaged. This is information: nothing is "
    "held or removed for it.",
    "Full decode check, tip of the filter button Plays with glitches, and beside such a file.",
)
DECODE_CHIP_ATTENTION_TIP = Message(
    "tools.decode.chip_attention_tip",
    "Something to listen to, such as a long silence. It does not count as damage.",
    "Full decode check, tip of the filter button Worth a look, and beside such a file.",
)
DECODE_CHECKED = Message(
    "tools.decode.checked",
    "Checked",
    "Full decode check, column and fact: when the file was checked.",
)
DECODE_NONE_CHECKED = Message(
    "tools.decode.none_checked",
    "No file was checked yet.",
    "Full decode check, instead of the list.",
)
DECODE_NONE_FOUND = Message(
    "tools.decode.none_found",
    "Nothing found in the files checked so far.",
    "Full decode check, instead of the list.",
)
DECODE_LISTED = Message(
    "tools.decode.listed",
    "{shown} of {total} files with findings are listed, damaged files first.",
    "Full decode check, below the list when it is too long to show whole.",
    fields={"shown": "number", "total": "number"},
)
DECODE_CAN_REPLACE = Message(
    "tools.decode.can_replace",
    "Replace from backup looks for a copy of this file that decodes clean.",
    "Full decode check, beside a damaged MP3 or FLAC file. Replace from backup is a button.",
)
DECODE_CANNOT_REPLACE = Message(
    "tools.decode.cannot_replace",
    "Only MP3 and FLAC files can take their audio from a backup copy here.",
    "Full decode check, beside a damaged file of another format.",
)
DECODE_SELECTED = Message(
    "tools.decode.selected",
    "{n} damaged file selected",
    "Full decode check, beside the button Replace from backup.",
    plural="{n} damaged files selected",
    fields={"n": "number"},
)
DECODE_SELECTED_NONE = Message(
    "tools.decode.selected_none",
    "No damaged file selected",
    "Full decode check, beside the button Replace from backup.",
)
DECODE_SELECTED_LIMIT = Message(
    "tools.decode.selected_limit",
    "{n} damaged file selected; one step takes the first {limit}",
    "Full decode check, beside the button Replace from backup.",
    plural="{n} damaged files selected; one step takes the first {limit}",
    fields={"n": "number", "limit": "number"},
)
DECODE_REPLACE_COUNT = Message(
    "tools.decode.replace_count",
    "Replace {n} from backup…",
    "Full decode check, amber button: takes the audio of so many files from backup copies.",
    plural="Replace {n} from backup…",
    fields={"n": "number"},
)
DECODE_REPLACE_WHY = Message(
    "tools.decode.replace_why",
    "The audio comes from a cleaner backup copy. The file keeps its own tags.",
    "Full decode check, beside the button Replace from backup.",
)
DECODE_LEFT_OUT_MORE = Message(
    "tools.decode.left_out_more",
    "and {n} more",
    "Full decode check, after a few files that were left out, each with its reason.",
    plural="and {n} more",
    fields={"n": "number"},
)
DECODE_UNDO_COUNT = Message(
    "tools.decode.undo_count",
    "Undo {n} replacement…",
    "Full decode check, button after audio was replaced.",
    plural="Undo {n} replacements…",
    fields={"n": "number"},
)
DECODE_UNDO_TITLE = Message(
    "tools.decode.undo_title",
    "Undo {n} replacement",
    "Full decode check, title and button of the question before an Undo.",
    plural="Undo {n} replacements",
    fields={"n": "number"},
)
DECODE_UNDO_SUMMARY = Message(
    "tools.decode.undo_summary",
    "Puts back the original of each file from managed recovery.",
    "Full decode check, the question before an Undo.",
)
DECODE_UNDO_FIELD = Message(
    "tools.decode.undo_field",
    "Audio",
    "Full decode check, the question before an Undo: the part of the file that changes.",
)
DECODE_UNDO_NOW = Message(
    "tools.decode.undo_now",
    "From the backup copy",
    "Full decode check, the question before an Undo: whose audio the file has now.",
)
DECODE_UNDO_AFTER = Message(
    "tools.decode.undo_after",
    "The original",
    "Full decode check, the question before an Undo: whose audio the file has afterwards.",
)
DECODE_UNDO_CHECK = Message(
    "tools.decode.undo_check",
    "Check each file against the recorded replacement.",
    "Full decode check, a step of the Undo.",
)
DECODE_UNDO_RESTORE = Message(
    "tools.decode.undo_restore",
    "Put back the recorded original and verify it.",
    "Full decode check, a step of the Undo.",
)
DECODE_UNDO_RECORD = Message(
    "tools.decode.undo_record",
    "Record the Undo in Activity.",
    "Full decode check, a step of the Undo.",
)
DECODE_UNDONE = Message(
    "tools.decode.undone",
    "Put back the original of {n} file.",
    "Full decode check, the result of an Undo.",
    plural="Put back the originals of {n} files.",
    fields={"n": "number"},
)
DECODE_UNDO_CANCELLED = Message(
    "tools.decode.undo_cancelled",
    "Undo cancelled. Nothing changed.",
    "Full decode check, after the question before an Undo.",
)
DECODE_UNDO_STOPPED = Message(
    "tools.decode.undo_stopped",
    "Cancelled. Undo can put back the rest.",
    "Full decode check, below how many originals a cancelled Undo put back.",
)
DECODE_LOST_REPLACE = Message(
    "tools.decode.lost_replace",
    "The background server stopped answering while it replaced the files. Some may be "
    "replaced. Look in Activity before you try again.",
    "Full decode check, when the connection is lost during Replace from backup.",
)
DECODE_LOST_UNDO = Message(
    "tools.decode.lost_undo",
    "The background server stopped answering while it put the originals back. Some may be "
    "back. Look in Activity before you try again.",
    "Full decode check, when the connection is lost during an Undo.",
)
DECODE_UNDO_ENDED = Message(
    "tools.decode.undo_ended",
    "The Undo ended",
    "Full decode check, start of a sentence, followed by the reason.",
)

DECODE_COPY_SUMMARY = Message(
    "tools.decode.copy_summary",
    "{n} file gets the audio of a backup copy that is the same recording and has fewer decoder "
    "errors or an MD5 that checks. Each file keeps its own tags and cover. The backup copies are "
    "only read.",
    "The question before Replace from backup. MD5: the checksum a FLAC file stores of its audio.",
    plural="{n} files get the audio of a backup copy that is the same recording and has fewer "
    "decoder errors or an MD5 that checks. Each file keeps its own tags and cover. The backup "
    "copies are only read.",
    fields={"n": "number"},
)
DECODE_COPY_FROM = Message(
    "tools.decode.copy_from",
    "Audio from {path}",
    "The question before Replace from backup: the copy a file takes its audio from.",
    fields={"path": "text"},
)
DECODE_COPY_SAME_ENCODING = Message(
    "tools.decode.copy_same_encoding",
    "Same recording: the copy holds the undamaged audio of this file",
    "The question before Replace from backup, below the copy's path: how BeatNeat knows that the "
    "copy is the same recording. The copy is this very file from before the damage.",
)
DECODE_COPY_SAME_FINGERPRINT = Message(
    "tools.decode.copy_same_fingerprint",
    "Same recording: the audio fingerprints match",
    "The question before Replace from backup, below the copy's path: how BeatNeat knows that the "
    "copy is the same recording.",
)
DECODE_COPY_LENGTH = Message(
    "tools.decode.copy_length",
    "Decodes to {length}",
    "The question before Replace from backup: how far the audio of a file or its copy plays. "
    "For example: Decodes to 3:41.",
    fields={"length": "text"},
)
DECODE_COPY_ERRORS = Message(
    "tools.decode.copy_errors",
    "{n} decoder error",
    "The question before Replace from backup, beside how far the audio plays.",
    plural="{n} decoder errors",
    fields={"n": "number"},
)
DECODE_COPY_CLEAN = Message(
    "tools.decode.copy_clean",
    "no decoder errors",
    "The question before Replace from backup, beside how far the audio plays.",
)
DECODE_COPY_MD5_FAILS = Message(
    "tools.decode.copy_md5_fails",
    "MD5 fails",
    "The question before Replace from backup: the audio is not what the FLAC file's stored "
    "checksum says.",
)
DECODE_COPY_MD5_MATCHES = Message(
    "tools.decode.copy_md5_matches",
    "MD5 checks",
    "The question before Replace from backup: the audio is what the FLAC file's stored checksum "
    "says. Checks is a verb.",
)
DECODE_COPY_NO_MD5 = Message(
    "tools.decode.copy_no_md5",
    "no MD5 to check",
    "The question before Replace from backup: the FLAC file stores no checksum of its audio.",
)
DECODE_ALREADY_BACK = Message(
    "tools.decode.already_back",
    "{n} original was already back.",
    "Full decode check, when an Undo in Activity put originals back before.",
    plural="{n} originals were already back.",
    fields={"n": "number"},
)

# A cancelled repair of audio files --------------------------------------------------------------

AUDIO_REPAIR_CANCELLED = Message(
    "tools.audio.repair.cancelled",
    "Cancelled",
    "Tools. The result of a repair that was cancelled, before how many files were repaired.",
)
AUDIO_REPAIR_NOT_STARTED = Message(
    "tools.audio.repair.not_started",
    ", {count} not started",
    "Tools. The files a cancelled repair left as they were. Starts with a comma, after how many "
    "files were repaired.",
    fields={"count": "text"},
)
AUDIO_REPAIR_LEFT = Message(
    "tools.audio.repair.left",
    " Cancelled: {n} file was not started.",
    "Tools. After the sentence about the repaired files. Starts with a space.",
    plural=" Cancelled: {n} files were not started.",
    fields={"n": "number"},
)

# Activity's Undo on the automation server -------------------------------------------------------
ACTIVITY_UNDO_WAITING_TIP = Message(
    "tools.activity.undo_waiting_tip",
    "Cancel works while the Undo waits for its turn. Then the change is put back in one piece.",
    "Activity, tip of the button Cancel during the Undo of one file's change.",
)
ACTIVITY_UNDO_REST = Message(
    "tools.activity.undo_rest",
    "Choose Undo again for the rest.",
    "Activity, after how many songs a cancelled Undo put back. Undo is the button's name.",
)
ACTIVITY_UNDO_LOST = Message(
    "tools.activity.undo_lost",
    "The background server stopped answering during the Undo. Some files may be back. Look in "
    "Activity before you try again.",
    "Activity, when the connection is lost during an Undo.",
)
ACTIVITY_CHECK_LOST = Message(
    "tools.activity.check_lost",
    "The background server stopped answering. Nothing was changed.",
    "Activity, when the connection is lost while the files are checked before an Undo.",
)


# Audio leveling ----------------------------------------------------------------------------------

# Trim, BPM and key, Mood and Format conversion show it too.
AUDIO_RUN_WAIT = Message(
    "tools.audio.run_wait",
    "Available when the current request finishes.",
    "Why Pause, Continue or Cancel of a measuring or writing run is off for a moment.",
)

# Trim --------------------------------------------------------------------------------------------

# BPM and key -------------------------------------------------------------------------------------

# Mood --------------------------------------------------------------------------------------------

# Repair files ------------------------------------------------------------------------------------

# Format conversion -------------------------------------------------------------------------------

# Compare with backup copies ----------------------------------------------------------------------

# Duplicates: a copy that waits for a choice, and what a cutoff says ------------------------------
DUP_REFUSAL_KEPT_COPY_LOSSY = Message(
    "duplicates.refusal.kept_copy_lossy",
    "The rule would keep a lossy copy and remove a lossless one. Nothing is removed until "
    "you choose the copy to keep.",
    "Duplicates. This built-in reason explains a comparison or refusal. Preserve technical keys.",
)
DUP_REFUSAL_KEPT_COPY_ORIGIN_UNCLEAR = Message(
    "duplicates.refusal.kept_copy_origin_unclear",
    "Nothing shows for certain which copy is better: the one the rule keeps may come from a "
    "file of lower quality, such as an MP3, or the recording itself has no higher "
    "frequencies. Nothing is "
    "removed until you choose the copy to keep.",
    "Duplicates. This built-in reason explains a comparison or refusal. Preserve technical keys.",
)
DUP_AUDIO_LOSSLESS = Message(
    "duplicates.audio.lossless",
    "ends at about {cutoff} kHz (an old recording or a converted MP3)",
    "Duplicates. Technical facts measured for each copy. The audio of a lossless file stops at "
    "this frequency. That is a hint only: never say that the file was made from an MP3.",
    fields={"cutoff": "text"},
)
DUP_STEP_REACH = Message(
    "duplicates.step.reach",
    "Audio reaches higher",
    "Duplicates. Explain an observed ranking criterion while preserving measured values. The "
    "audio of one copy holds higher frequencies than that of the other.",
)
DUP_FACTOR_REACH = Message(
    "duplicates.factor.reach",
    "audio that reaches a higher frequency",
    "Duplicates. Explain an observed ranking criterion while preserving measured values.",
)
