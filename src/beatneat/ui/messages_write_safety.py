"""Safety preferences and the five checks in Settings."""

from beatneat.messages import Message

QUESTIONS = Message(
    "settings.writes.questions",
    "When to ask before writing",
    "Settings, Backups and recovery, Writes.",
)

INDIVIDUAL = Message(
    "settings.writes.individual",
    "Keep individual settings",
    "Settings, Backups and recovery, Writes.",
)

ASK_ALWAYS = Message(
    "settings.writes.ask_always",
    "Always ask",
    "Settings, Backups and recovery, Writes.",
)

SIGNIFICANT = Message(
    "settings.writes.significant",
    "Significant changes only",
    "Settings, Backups and recovery, Writes.",
)

APPROVED = Message(
    "settings.writes.approved",
    "Do not ask again for an unchanged approval",
    "Settings, Backups and recovery, Writes.",
)

QUESTIONS_HELP = Message(
    "settings.writes.questions_help",
    "Moves, removals and extra files need confirmation under all three new choices.",
    "Settings, Backups and recovery, Writes.",
)

INDIVIDUAL_INFO = Message(
    "settings.writes.individual_info",
    "Keep the saved choices for Apply and Rename, covers and continuing Full Auto.",
    "Settings, Backups and recovery, Writes.",
)

ALWAYS_INFO = Message(
    "settings.writes.always_info",
    "Ask even for a single approved tag edit.",
    "Settings, Backups and recovery, Writes.",
)

SIGNIFICANT_INFO = Message(
    "settings.writes.significant_info",
    "Apply confirms a routine tag edit on one approved song. A group still needs a question.",
    "Settings, Backups and recovery, Writes.",
)

APPROVED_INFO = Message(
    "settings.writes.approved_info",
    "Apply can confirm selected songs if all edits still match unused approvals.",
    "Settings, Backups and recovery, Writes.",
)

QUESTIONS_EXAMPLE = Message(
    "settings.writes.questions_example",
    "A new destination or a space warning brings the question back.",
    "Settings, Backups and recovery, Writes.",
)

QUESTIONS_WHEN = Message(
    "settings.writes.questions_when",
    "Choose Always ask to see each plan before writing.",
    "Settings, Backups and recovery, Writes.",
)

QUESTIONS_RULE = Message(
    "settings.writes.questions_rule",
    "Individual settings use the three switches below. Automation still needs permission.",
    "Settings, Backups and recovery, Writes.",
)

QUESTIONS_SCOPE = Message(
    "settings.writes.questions_scope",
    "Decide when pressing Apply confirms the exact tag edits you approved in Review.",
    "Settings, Backups and recovery, Writes.",
)

QUESTION_CHOICES = {
    "current": INDIVIDUAL,
    "always": ASK_ALWAYS,
    "significant": SIGNIFICANT,
    "approved": APPROVED,
}

RESPONSE = Message(
    "settings.writes.response",
    "When recovery space runs out",
    "Settings, Recovery space.",
)

WRITES_CURRENT = Message(
    "settings.writes.current",
    "Keep the usual space checks",
    "Settings, Recovery space.",
)

PAUSE_SPACE = Message(
    "settings.writes.pause_space",
    "Pause until there is room",
    "Settings, Recovery space.",
)

OPEN_CLEANUP = Message(
    "settings.writes.open_cleanup",
    "Open cleanup preview",
    "Settings, Recovery space.",
)

USE_SECOND = Message(
    "settings.writes.use_second",
    "Use the checked second folder",
    "Settings, Recovery space.",
)

SECOND_FOLDER = Message(
    "settings.writes.second_folder",
    "Second recovery folder",
    "Settings, Recovery space.",
)

SPACE_HELP = Message(
    "settings.writes.space_help",
    "The usual check can offer a higher limit for one run. The other choices keep your limits "
    "and never delete copies.",
    "Settings, Recovery space.",
)

FOLDER_HELP = Message(
    "settings.writes.folder_help",
    "Choose an existing folder outside your library and recovery folder. BeatNeat checks it "
    "before use.",
    "Settings, Recovery space.",
)

RESPONSE_INFO = Message(
    "settings.writes.response_info",
    "Choose what happens when recovery copies no longer fit.",
    "Settings, Recovery space.",
)

DEFAULT_INFO = Message(
    "settings.writes.default_info",
    "The usual check offers a higher limit for one run when the drive has room.",
    "Settings, Recovery space.",
)

PAUSE_INFO = Message(
    "settings.writes.pause_info",
    "Make room, then preview again. For a paused Full Auto run, choose Continue.",
    "Settings, Recovery space.",
)

CLEANUP_INFO = Message(
    "settings.writes.cleanup_info",
    "Review older copies in Free recovery space. You decide whether to remove any.",
    "Settings, Recovery space.",
)

SECOND_INFO = Message(
    "settings.writes.second_info",
    "Only a preview that names the checked second folder can use it. Other tools stop if the "
    "usual folder is full.",
    "Settings, Recovery space.",
)

EXAMPLE_INFO = Message(
    "settings.writes.example_info",
    "If two more copies are needed and only one fits, Pause keeps both songs waiting.",
    "Settings, Recovery space.",
)

WHEN_INFO = Message(
    "settings.writes.when_info",
    "Choose Pause to keep a fixed limit even when the drive has more space.",
    "Settings, Recovery space.",
)

SAFETY_INFO = Message(
    "settings.writes.safety_info",
    "Every write still needs a verified copy. Undo uses the recorded location of that copy.",
    "Settings, Recovery space.",
)

FOLDER_INFO = Message(
    "settings.writes.folder_info",
    "Choose a separate folder for recovery copies on this computer.",
    "Settings, Recovery space.",
)

EMPTY_INFO = Message(
    "settings.writes.empty_info",
    "No second folder is set. A profile never brings a folder from another computer.",
    "Settings, Recovery space.",
)

PICK_INFO = Message(
    "settings.writes.pick_info",
    "Choose this folder under Advanced if you have a second place for recovery copies.",
    "Settings, Recovery space.",
)

EXAMPLE_FOLDER = Message(
    "settings.writes.example_folder",
    "A folder on a second drive can hold the copies while the usual folder is full.",
    "Settings, Recovery space.",
)

FOLDER_RULE = Message(
    "settings.writes.folder_rule",
    "BeatNeat checks the folder, its limits and free space before writing. Leave it connected "
    "for Undo.",
    "Settings, Recovery space.",
)

RECOVERY_RESPONSES = {
    "current": WRITES_CURRENT,
    "pause": PAUSE_SPACE,
    "cleanup": OPEN_CLEANUP,
    "secondary": USE_SECOND,
}

EDIT_LABEL = Message(
    "settings.writes.external.label",
    "When another program changes a file",
    "Writes, response to a file changed by another program.",
)

EDIT_SKIP = Message(
    "settings.writes.external.skip",
    "Skip the file",
    "Writes, response to a file changed by another program.",
)

EDIT_RESCAN = Message(
    "settings.writes.external.rescan",
    "Read again and show differences",
    "Writes, response to a file changed by another program.",
)

EDIT_ASK = Message(
    "settings.writes.external.ask",
    "Ask before reading again",
    "Writes, response to a file changed by another program.",
)

EDIT_SUMMARY = Message(
    "settings.writes.external.summary",
    "BeatNeat leaves the changed file alone and needs a new preview before writing to it.",
    "Writes, response to a file changed by another program.",
)

EDIT_SKIP_EFFECT = Message(
    "settings.writes.external.skip_effect",
    "Leave the file out and give the reason.",
    "Writes, response to a file changed by another program.",
)

EDIT_RESCAN_EFFECT = Message(
    "settings.writes.external.rescan_effect",
    "Compare the file with the preview and the tags saved in the Library. "
    "This does not accept the changes.",
    "Writes, response to a file changed by another program.",
)

EDIT_ASK_EFFECT = Message(
    "settings.writes.external.ask_effect",
    "Ask once whether to compare the files left out. Without an answer they stay skipped.",
    "Writes, response to a file changed by another program.",
)

EDIT_DEFAULT = Message(
    "settings.writes.external.default",
    "Skip the file keeps the usual behavior after an update.",
    "Writes, response to a file changed by another program.",
)

EDIT_GROUP = Message(
    "settings.writes.external.group",
    "Independent files can continue. A group confirmed together may need a new preview as a whole.",
    "Writes, response to a file changed by another program.",
)

EDIT_WHEN = Message(
    "settings.writes.external.when",
    "Choose a comparison if you also edit songs in another program.",
    "Writes, response to a file changed by another program.",
)

EDIT_SAFE = Message(
    "settings.writes.external.safe",
    "Reading again never approves a change or lets Undo replace a file that has changed.",
    "Writes, response to a file changed by another program.",
)

EDIT_HEADING = Message(
    "settings.writes.external.heading",
    "Files changed since preview",
    "Writes, response to a file changed by another program.",
)

EDIT_QUESTION = Message(
    "settings.writes.external.question",
    "Read these files again to see what changed? Closing this window leaves them out.",
    "Writes, response to a file changed by another program.",
)

EDIT_UNREAD = Message(
    "settings.writes.external.unread",
    "The file could not be compared safely. Check it again before a new preview.",
    "Writes, response to a file changed by another program.",
)

EDIT_CONTENTS = Message(
    "settings.writes.external.contents",
    "The file contents changed.",
    "Writes, response to a file changed by another program.",
)

EDIT_SIZE = Message(
    "settings.writes.external.size",
    "Size in bytes",
    "Writes, response to a file changed by another program.",
)

EDIT_MODIFIED = Message(
    "settings.writes.external.modified",
    "Last saved",
    "Writes, response to a file changed by another program.",
)

EDIT_OTHER = Message(
    "settings.writes.external.other",
    "The earlier preview no longer applies. Check the file again.",
    "Writes, response to a file changed by another program.",
)

EDIT_TAGS = Message(
    "settings.writes.external.tags",
    "Tags in the Library → tags in the file",
    "Writes, response to a file changed by another program.",
)

EDIT_TAGS_UNAVAILABLE = Message(
    "settings.writes.external.tags_unavailable",
    "The tags could not be compared with the Library.",
    "Writes, response to a file changed by another program.",
)

EDIT_DECIDES = Message(
    "settings.writes.external.decides",
    "Choose whether to compare songs that a write leaves out because they changed after preview.",
    "Writes, response to a file changed by another program.",
)

EDIT_EXAMPLE = Message(
    "settings.writes.external.example",
    "If another program changes a genre from Jazz to Blues, compare the two values before "
    "you plan the repair again.",
    "Writes, response to a file changed by another program.",
)

EDIT_CHOICES = {"skip": EDIT_SKIP, "rescan": EDIT_RESCAN, "ask": EDIT_ASK}
EDIT_EFFECTS = {"skip": EDIT_SKIP_EFFECT, "rescan": EDIT_RESCAN_EFFECT, "ask": EDIT_ASK_EFFECT}


WRITES_ALBUM = Message(
    "settings.writes.album",
    "Full Auto album move Undo",
    "Settings, Backups and recovery, Writes.",
)

ALWAYS = Message(
    "settings.writes.always",
    "Always on",
    "Settings, Backups and recovery, Writes.",
)

ART = Message(
    "settings.writes.art",
    "Explicit artwork selection",
    "Settings, Backups and recovery, Writes.",
)

ATTENTION = Message(
    "settings.writes.attention",
    "Flag for review",
    "Settings, Backups and recovery, Writes.",
)

BACKUP = Message(
    "settings.writes.backup",
    "Verified backup before every write",
    "Settings, Backups and recovery, Writes.",
)

WRITES_BATCH = Message(
    "settings.writes.batch",
    "Failed batch",
    "Settings, Backups and recovery, Writes.",
)

CAREFUL = Message(
    "settings.writes.careful",
    "Careful",
    "Settings, Backups and recovery, Writes.",
)

CLEANUP = Message(
    "settings.writes.cleanup",
    "Go to cleanup preview",
    "Settings, Backups and recovery, Writes.",
)

COLLISIONS = Message(
    "settings.writes.collisions",
    "Taken file names",
    "Settings, Backups and recovery, Writes.",
)

COMPARE = Message(
    "settings.writes.compare",
    "Compare duplicates and number different songs",
    "Settings, Backups and recovery, Writes.",
)

WRITES_CONTINUE = Message(
    "settings.writes.continue",
    "Continue with the next batch",
    "Settings, Backups and recovery, Writes.",
)

COPY = Message(
    "settings.writes.copy",
    "BeatNeat checks a copy of the original before changing a file.",
    "Settings, Backups and recovery, Writes.",
)

WRITES_COVER = Message(
    "settings.writes.cover",
    "Replacement prompt",
    "Settings, Backups and recovery, Writes.",
)

DESTINATION = Message(
    "settings.writes.destination",
    "If the name is taken, BeatNeat leaves the other file alone.",
    "Settings, Backups and recovery, Writes.",
)

WRITES_EMPTY = Message(
    "settings.writes.empty",
    "Not set",
    "Settings, Backups and recovery, Writes.",
)

FILES = Message(
    "settings.writes.files",
    "BeatNeat rechecks the approved files and destinations. A changed plan needs a new "
    "preview and approval.",
    "Settings, Backups and recovery, Writes.",
)

WRITES_FOLLOW = Message(
    "settings.writes.follow",
    "Follow the suggested limit",
    "Settings, Backups and recovery, Writes.",
)

GROUPING = Message(
    "settings.writes.grouping",
    "Undo for a completed album move needs full backups and must be on before the Full Auto "
    "preview. Restoring removed albums is separate.",
    "Settings, Backups and recovery, Writes.",
)

GUIDANCE = Message(
    "settings.writes.guidance",
    "Preview extra safeguards without changing your profile or permissions. Edit any choice "
    "before you save.",
    "Settings, Backups and recovery, Writes.",
)

HANDS_OFF = Message(
    "settings.writes.hands_off",
    "Hands-off",
    "Settings, Backups and recovery, Writes.",
)

WRITES_HEADING = Message(
    "settings.writes.heading",
    "Enforced safety policies",
    "Settings, Backups and recovery, Writes.",
)

WRITES_HELP = Message(
    "settings.writes.help",
    "In Backups and recovery, open Writes to check Undo, find cleanup or preview safety "
    "settings without changing your profile.",
    "Settings, Backups and recovery, Writes.",
)

HIDE = Message(
    "settings.writes.hide",
    "Hide the five checks",
    "Settings, Backups and recovery, Writes.",
)

IMAGE = Message(
    "settings.writes.image",
    "BeatNeat uses only the cover, release and files you approved or allowed automation to choose.",
    "Settings, Backups and recovery, Writes.",
)

IMMEDIATE = Message(
    "settings.writes.immediate",
    "Apply confirmation",
    "Settings, Backups and recovery, Writes.",
)

WRITES_INVALID = Message(
    "settings.writes.invalid",
    "Fix the highlighted setting to see the preview.",
    "Settings, Backups and recovery, Writes.",
)

ISOLATE = Message(
    "settings.writes.isolate",
    "Isolate a refused class",
    "Settings, Backups and recovery, Writes.",
)

KEEP = Message(
    "settings.writes.keep",
    "Keep current paths",
    "Settings, Backups and recovery, Writes.",
)

LESS = Message(
    "settings.writes.less",
    "Hide advanced settings",
    "Settings, Backups and recovery, Writes.",
)

WRITES_MANUAL = Message(
    "settings.writes.manual",
    "Manually",
    "Settings, Backups and recovery, Writes.",
)

MORE = Message(
    "settings.writes.more",
    "Advanced write settings",
    "Settings, Backups and recovery, Writes.",
)

NO_CHANGES = Message(
    "settings.writes.no_changes",
    "This profile suggests no additional safety changes.",
    "Settings, Backups and recovery, Writes.",
)

WRITES_OFF = Message(
    "settings.writes.off",
    "Off",
    "Settings, Backups and recovery, Writes.",
)

WRITES_ON = Message(
    "settings.writes.on",
    "On",
    "Settings, Backups and recovery, Writes.",
)

WRITES_PATH = Message(
    "settings.writes.path",
    "Advanced mode",
    "Settings, Backups and recovery, Writes.",
)

PATTERN = Message(
    "settings.writes.pattern",
    "Path template",
    "Settings, Backups and recovery, Writes.",
)

PILOT = Message(
    "settings.writes.pilot",
    "Tranche gate failures",
    "Settings, Backups and recovery, Writes.",
)

WRITES_PROFILE = Message(
    "settings.writes.profile",
    "Safety settings only",
    "Settings, Backups and recovery, Writes.",
)

PROMPTS = Message(
    "settings.writes.prompts",
    "Apply can also move files. Removing a date, genre, track number or disc number always "
    "asks. Extra files need fresh approval.",
    "Settings, Backups and recovery, Writes.",
)

RECOMMENDED = Message(
    "settings.writes.recommended",
    "Recommended",
    "Settings, Backups and recovery, Writes.",
)

REHEARSE = Message(
    "settings.writes.rehearse",
    "Rehearse tag writes",
    "Settings, Backups and recovery, Writes.",
)

WRITES_REQUIRED = Message(
    "settings.writes.required",
    "Required · Enforced",
    "Settings, Backups and recovery, Writes.",
)

WRITES_RESTORE = Message(
    "settings.writes.restore",
    "Restore whole albums",
    "Settings, Backups and recovery, Writes.",
)

WRITES_RESUME = Message(
    "settings.writes.resume",
    "Full Auto confirmation",
    "Settings, Backups and recovery, Writes.",
)

RETENTION = Message(
    "settings.writes.retention",
    "The waiting period only decides which backups you can review for cleanup. Nothing is "
    "deleted automatically.",
    "Settings, Backups and recovery, Writes.",
)

WRITES_SCOPE = Message(
    "settings.writes.scope",
    "Exact reviewed path scope",
    "Settings, Backups and recovery, Writes.",
)

WRITES_SHOW = Message(
    "settings.writes.show",
    "Show the five checks",
    "Settings, Backups and recovery, Writes.",
)

SIZING = Message(
    "settings.writes.sizing",
    "Recovery limit sizing",
    "Settings, Backups and recovery, Writes.",
)

WRITES_STAGE = Message(
    "settings.writes.stage",
    "Use these safety settings",
    "Settings, Backups and recovery, Writes.",
)

STANDARD = Message(
    "settings.writes.standard",
    "Use the naming pattern",
    "Settings, Backups and recovery, Writes.",
)

STATUS = Message(
    "settings.writes.status",
    "Status · Enforced",
    "Settings, Backups and recovery, Writes.",
)

STOP = Message(
    "settings.writes.stop",
    "Pause the run",
    "Settings, Backups and recovery, Writes.",
)

WRITES_SUMMARY = Message(
    "settings.writes.summary",
    "These checks stay on even when you change how BeatNeat asks for approval.",
    "Settings, Backups and recovery, Writes.",
)

TAGS_ONLY = Message(
    "settings.writes.tags_only",
    "Tags only",
    "Settings, Backups and recovery, Writes.",
)

TAKEN = Message(
    "settings.writes.taken",
    "Refuse occupied destination",
    "Settings, Backups and recovery, Writes.",
)

WRITES_UNDO = Message(
    "settings.writes.undo",
    "Atomic Apply with exact Undo",
    "Settings, Backups and recovery, Writes.",
)

WRITES_VERIFY = Message(
    "settings.writes.verify",
    "Only one change at a time can replace a file. BeatNeat checks the new copy and protects "
    "the audio when changing tags. Outside edits stop Apply and Undo.",
    "Settings, Backups and recovery, Writes.",
)


NAMES_LEGACY = Message(
    "settings.writes.names.legacy",
    "Keep each tool's usual choice",
    "Settings, Tags and names, Taken file names.",
)


NAMES_SKIP = Message(
    "settings.writes.names.skip",
    "Skip the rename",
    "Settings, Tags and names, Taken file names.",
)


NAMES_NUMBER = Message(
    "settings.writes.names.number",
    "Number the new name",
    "Settings, Tags and names, Taken file names.",
)


NAMES_ASK = Message(
    "settings.writes.names.ask",
    "Ask before numbering",
    "Settings, Tags and names, Taken file names.",
)


TAKEN_NAME_SUMMARY = Message(
    "settings.writes.names.summary",
    "Keep the old name, add a number or compare the songs first.",
    "Settings, Taken file names, row summary.",
)
NAMES_DECIDES = Message(
    "settings.writes.names.decides",
    "Choose what to do when another song already has the proposed file name.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_USUAL = Message(
    "settings.writes.names.usual",
    "Automated tag changes can number different songs. Desktop Review and Rename leave "
    "taken names alone.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_FLAG = Message(
    "settings.writes.names.flag",
    "Keep the previous review flags and the separate choice for repeated titles.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_STAY = Message(
    "settings.writes.names.stay",
    "Keep the current path. Approved tags can still change there.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_FREE = Message(
    "settings.writes.names.free",
    "Preview the first free number from 2 to 99, even for a copy.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_DIFFERENT = Message(
    "settings.writes.names.different",
    "Number only songs that sound different. Copies and uncertain matches keep their names.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_PREVIEW = Message(
    "settings.writes.names.preview",
    "Check the proposed name before confirming. Full Auto leaves the rename for you.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_START = Message(
    "settings.writes.names.start",
    "Your saved choice stays in effect until you change it.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_EXAMPLE = Message(
    "settings.writes.names.example",
    "If Song.mp3 and Song (2).mp3 are taken, Number shows Song (3).mp3 before you confirm.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_WHEN = Message(
    "settings.writes.names.when",
    "Choose Skip to keep both names or Ask to check each new name first.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_SAFE = Message(
    "settings.writes.names.safe",
    "The other file stays untouched. If the new name is taken after preview, preview again.",
    "Settings, Tags and names, Taken file names.",
)


NAMES_QUESTION = Message(
    "settings.writes.names.question",
    "Use the new names shown here?",
    "Settings, Tags and names, Taken file names.",
)

NAME_CHOICES = {
    "report_duplicates": NAMES_LEGACY,
    "attention_only": ATTENTION,
    "skip": NAMES_SKIP,
    "number": NAMES_NUMBER,
    "compare": COMPARE,
    "ask": NAMES_ASK,
}

NAME_EFFECTS = {
    "report_duplicates": NAMES_USUAL,
    "attention_only": NAMES_FLAG,
    "skip": NAMES_STAY,
    "number": NAMES_FREE,
    "compare": NAMES_DIFFERENT,
    "ask": NAMES_PREVIEW,
}

FILE_STOP = Message(
    "settings.writes.file_stop", "Stop at the first failed file", "Settings, Batches and runs."
)

FILE_SKIP = Message(
    "settings.writes.file_skip", "Skip isolated failures", "Settings, Batches and runs."
)

FILE_PAUSE = Message(
    "settings.writes.file_pause", "Pause at the failure limit", "Settings, Batches and runs."
)

FILE_LIMIT = Message(
    "settings.writes.file_limit", "Failed files before a pause", "Settings, Batches and runs."
)

FILE_RULE = Message(
    "settings.writes.file_rule",
    "Each failed file counts once across batches until you choose Continue.",
    "Settings, Batches and runs.",
)

FILE_SAFETY = Message(
    "settings.writes.file_safety",
    "Writes always stop if BeatNeat loses permission to write, "
    "cannot verify a backup or runs out of space.",
    "Settings, Batches and runs.",
)

FILE_COUNTS = Message(
    "settings.writes.file_counts",
    "Failed {failed} · Skipped {skipped} · Not started {left}",
    "Settings, Batches and runs.",
    fields={"failed": "number", "skipped": "number", "left": "number"},
)

FILE_AGAIN = Message(
    "settings.writes.file_again",
    "Preview the remaining files again before continuing.",
    "Settings, Batches and runs.",
)

FILE_SCOPE = Message(
    "settings.writes.file_scope",
    "Continue keeps the confirmed files and settings.",
    "Continue a run that reached the failure limit.",
)

BATCH_CHOICES = {
    "stop": STOP,
    "continue": WRITES_CONTINUE,
    "stop_file": FILE_STOP,
    "skip": FILE_SKIP,
    "pause": FILE_PAUSE,
}
ROOM_NEEDED = Message(
    "settings.writes.room_needed",
    "Recovery needs {count} copies ({needed} bytes). The drive has {free} bytes available.",
    "Settings, Recovery space.",
    fields={"count": "text", "needed": "text", "free": "text"},
)
ROOM_RETRY = Message(
    "settings.writes.room_retry",
    "If space runs out, work stops. Make room and preview again to continue.",
    "Settings, Recovery space.",
)
ROOM_CLEANUP = Message(
    "settings.writes.room_cleanup",
    "If space runs out, stop for a cleanup preview. Review older copies in Free recovery "
    "space, then preview again.",
    "Settings, Recovery space.",
)
ROOM_FIXED = Message(
    "settings.writes.room_fixed",
    "This plan uses the usual folder only. Make room there and preview again.",
    "Settings, Recovery space.",
)
ROOM_OTHER_FULL = Message(
    "settings.writes.room_other_full",
    "Check the second folder and its free space, then preview again.",
    "Settings, Recovery space.",
)
ROOM_NOTICE = Message(
    "settings.writes.room_notice",
    "A tool can use the second folder only when its preview names it. Otherwise it stops if "
    "the usual folder is full.",
    "Settings, Recovery space.",
)
ROOM_DESTINATION = Message(
    "settings.writes.room_destination",
    "Recovery copies will go to the second folder, {folder}. Keep it connected for Undo.",
    "Settings, Recovery space.",
    fields={"folder": "text"},
)
ROOM_CHANGED = Message(
    "settings.writes.room_changed",
    "The recovery folder or the plan changed. Preview again before continuing.",
    "Settings, Recovery space.",
)
