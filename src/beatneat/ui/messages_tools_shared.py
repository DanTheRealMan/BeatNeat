"""English texts of the shared tool pages (0.9.9): steps, chips, scope, results, Apply and Undo.

The texts of one tool go to its group's file (``messages_tools_plex.py``,
``messages_tools_tags.py`` or ``messages_tools_audio.py``). ``review_messages.py`` offers them all.
Render only at display time.
"""

from beatneat import work_wait
from beatneat.application.job_progress import duration_text
from beatneat.messages import Message


class DurationMessage(Message):
    """Accept a stopwatch reading, keeping the translated sentence around the duration."""

    def __call__(self, /, **values: object) -> str:
        seconds = values.get("n")
        if isinstance(seconds, int):
            values["n"] = duration_text(seconds)
        return super().__call__(**values)


_LIVE = "Progress of a running check or change, also shown in the activity strip."
CALL_VALUE_REQUIRED = Message(
    "auto.value_required",
    "Supply a value for {field}.",
    "A script left out a required value or sent an empty one.",
    fields={"field": "text"},
)
_SPACE = "A copy stopped before the original changed. Only the drive letter may be shown."
SPACE_DRIVE = Message(
    "write_space.drive",
    "Drive {drive} is full.",
    _SPACE,
    fields={"drive": "text"},
)
SPACE_BACKUP = Message(
    "write_space.backup",
    "The drive for the backup folder is full.",
    _SPACE,
)
SPACE_DESTINATION = Message(
    "write_space.destination",
    "The drive for the destination folder is full.",
    _SPACE,
)
SPACE_NEEDED = Message(
    "write_space.needed",
    "This copy needs at least {size}.",
    _SPACE,
    fields={"size": "text"},
)
SPACE_FREE = Message(
    "write_space.free",
    "{size} free.",
    _SPACE,
    fields={"size": "text"},
)
SPACE_LEFT = Message(
    "write_space.left",
    "An unfinished file may be left at “{path}”. Check it before you delete it.",
    "A full drive stopped a copy, and BeatNeat can't prove that the file is its own.",
    fields={"path": "text"},
)
SPACE_UNKNOWN = Message(
    "write_space.unknown",
    "BeatNeat couldn't check the free space.",
    _SPACE,
)
SPACE_UNCHANGED = Message(
    "write_space.unchanged",
    "Nothing changed.",
    _SPACE,
)

WORK_DRIVE = Message("tools.work.drive", work_wait.DRIVE, _LIVE)
WORK_PLEX = Message("tools.work.plex", work_wait.PLEX, _LIVE)
WORK_COUNT = Message(
    "tools.work.count",
    "{done} of {total} {unit} done",
    _LIVE,
    fields={"done": "number", "total": "number", "unit": "text"},
)
WORK_LIMIT = Message("tools.work.limit", work_wait.LIMIT, _LIVE)
WORK_MUSICBRAINZ = Message("tools.work.musicbrainz", work_wait.MUSICBRAINZ, _LIVE)
WORK_RETRY = Message("tools.work.retry", "Next try in {n} s.", _LIVE, fields={"n": "number"})
WORK_SHOW = Message("tools.work.show", "Show other job", _LIVE)
WORK_ELAPSED = DurationMessage("tools.work.elapsed", "{n} elapsed", _LIVE, fields={"n": "text"})
WORK_QUIET = DurationMessage("tools.work.quiet", "No news for {n}.", _LIVE, fields={"n": "text"})
WORK_WAIT = DurationMessage(
    "tools.work.wait",
    "{reason} · {n} waiting",
    _LIVE,
    fields={"reason": "text", "n": "text"},
)
WORK_SERVER = Message("tools.work.server", "Waiting for the server to report progress.", _LIVE)
WORK_SERVER_LOST = Message(
    "tools.work.server_lost",
    "The server has not answered. Check Activity to see how the job ended.",
    _LIVE,
)
WORK_LEFT_READ = Message(
    "tools.work.left_read", "You can start again. Any late answer will be ignored.", _LIVE
)
WORK_CANCELLED_CHANGE = Message(
    "tools.work.cancelled_change",
    "Cancelled. Check again to see which changes went through.",
    _LIVE,
)
WORK_FINISH_REQUEST = Message(
    "tools.work.finish_request", "Waiting for the current request to finish.", _LIVE
)
WORK_PARTIAL = Message(
    "tools.work.partial",
    "Last count · {count}. The rest was not checked.",
    _LIVE,
    fields={"count": "text"},
)
WORK_STEP = Message(
    "tools.work.step",
    "Step {stage} of {total}",
    _LIVE,
    fields={"stage": "number", "total": "number"},
)

# The steps of a tool page.
_STEP = "Step of a tool page: Scope, Check, Review, Apply, Done."
TOOL_PAGE_SCOPE = Message("tools.page.scope", "Scope", _STEP)
TOOL_PAGE_CHECK = Message("tools.page.check", "Check", _STEP)
TOOL_PAGE_REVIEW = Message("tools.page.review", "Review", _STEP)
TOOL_PAGE_APPLY = Message("tools.page.apply", "Apply", _STEP)
TOOL_PAGE_DONE = Message("tools.page.done", "Done", _STEP)
TOOL_PAGE_STEP_STOPPED = Message(
    "tools.page.step_stopped",
    "Step {stage}, {name}: stopped",
    "Screen reader, a step of a tool page that ended early.",
    fields={"stage": "number", "name": "text"},
)
TOOL_PAGE_STEP_PARTIAL = Message(
    "tools.page.step_partial",
    "Step {stage}, {name}: something is left open",
    "Screen reader, a step of a tool page: some items could not be checked or can't be put right "
    "here, or the check was cancelled.",
    fields={"stage": "number", "name": "text"},
)
TOOL_PAGE_STEP_PARTIAL_TIP = Message(
    "tools.page.step_partial_tip",
    "Not all of it is done: a part could not be checked, or can't be put right here.",
    "Tooltip, a step of a tool page with an exclamation mark.",
)
TOOL_PAGE_STEP_STOPPED_TIP = Message(
    "tools.page.step_stopped_tip",
    "This step ended early.",
    "Tooltip, a step of a tool page with an exclamation mark.",
)
TOOL_PAGE_STEP_FACT = Message(
    "tools.page.step_fact",
    "{step}. {fact}",
    "Screen reader, a step and its small line, for example: Step 2, Check: done. 214 read.",
    fields={"step": "text", "fact": "text"},
)

# The small line under each step.
_FACT = "Small line under a step of a tool page."
TOOL_PAGE_FACT_ALL = Message("tools.page.fact_all", "Everything this tool covers", _FACT)
TOOL_PAGE_FACT_CHOOSE = Message("tools.page.fact_choose", "Choose what to check", _FACT)
TOOL_PAGE_FACT_READS = Message("tools.page.fact_reads", "Reads only", _FACT)
TOOL_PAGE_FACT_CHECKING = Message("tools.page.fact_checking", "Running", _FACT)
TOOL_PAGE_FACT_PAUSED = Message("tools.page.fact_paused", "Paused", _FACT)
TOOL_PAGE_FACT_READ = Message(
    "tools.page.fact_read", "{n} read", _FACT, plural="{n} read", fields={"n": "number"}
)
TOOL_ANSWERS_NAMES = Message(
    "tools.answers.names",
    "{n} name looked up",
    _FACT + " Also in the line under the heading. The person typed names to check.",
    plural="{n} names looked up",
    fields={"n": "number"},
)
TOOL_PAGE_FACT_CHECKED = Message(
    "tools.page.fact_checked", "Finished {when}", _FACT, fields={"when": "text"}
)
TOOL_PAGE_FACT_FOUND = Message(
    "tools.page.fact_found", "{n} found", _FACT, plural="{n} found", fields={"n": "number"}
)
TOOL_PAGE_FACT_NOTHING = Message("tools.page.fact_nothing", "Nothing found", _FACT)
TOOL_PAGE_FACT_UNFINISHED = Message("tools.page.fact_unfinished", "Not finished", _FACT)
TOOL_PAGE_FACT_PLANNING = Message("tools.page.fact_planning", "Planning", _FACT)
TOOL_PAGE_FACT_WRITING = Message("tools.page.fact_writing", "Running", _FACT)
TOOL_PAGE_FACT_UNDO = Message("tools.page.fact_undo", "Undo here and in Activity", _FACT)
TOOL_PAGE_FACT_UNDO_HERE = Message("tools.page.fact_undo_here", "Undo on this page", _FACT)
TOOL_PAGE_FACT_NO_UNDO = Message("tools.page.fact_no_undo", "No Undo", _FACT)
TOOL_PAGE_FACT_SOME_UNDO = Message("tools.page.fact_some_undo", "Undo for some", _FACT)
TOOL_PAGE_FACT_DONE = Message(
    "tools.page.fact_done", "{n} done", _FACT, plural="{n} done", fields={"n": "number"}
)

# 0.9.10: the person typed names or chose files, and the list has an answer for each.
TOOL_ANSWERS_ALL = Message(
    "tools.answers.all",
    "All",
    "First filter chip above a tool's results when the person typed names or chose files: "
    "everything they named, whatever the answer.",
)
TOOL_ANSWERS_RIGHT = Message(
    "tools.answers.right",
    "Everything is right",
    "With a green check mark in the list of results: nothing has to be changed.",
)
TOOL_ANSWERS_N_RIGHT = Message(
    "tools.answers.n_right",
    "{n} is right",
    "Part of the heading after a check of typed names, and small line under the step Review. "
    "Example: 3 artists checked: 1 to repair, 1 is right, 1 is not in Plex.",
    plural="{n} are right",
    fields={"n": "number"},
)
TOOL_ANSWERS_N_ABSENT = Message(
    "tools.answers.n_absent",
    "{n} not found",
    "Small line under the step Review: so many of the typed names were not found.",
    plural="{n} not found",
    fields={"n": "number"},
)
TOOL_ANSWERS_N_REPAIR = Message(
    "tools.answers.n_repair",
    "{n} to repair",
    "Part of the heading after a check of typed names. Example: 3 artists checked: 1 to repair, "
    "1 is right, 1 is not in Plex.",
    plural="{n} to repair",
    fields={"n": "number"},
)
TOOL_ANSWERS_ONE_RIGHT = Message(
    "tools.answers.one_right",
    "{name}: everything is right.",
    "Heading after a check of one name.",
    fields={"name": "text"},
)
TOOL_ANSWERS_SUM = Message(
    "tools.answers.sum",
    "{checked}: {parts}.",
    "Heading after a check of several names. Example: 3 artists checked: 1 to repair, 1 is "
    "right, 1 is not in Plex.",
    fields={"checked": "text", "parts": "text"},
)
TOOL_ANSWERS_FILES = Message(
    "tools.answers.files",
    "{n} file checked",
    "First part of the heading after a check of chosen files or of one folder. Example: 12 files "
    "checked: 2 to repair, 10 are right.",
    plural="{n} files checked",
    fields={"n": "number"},
)
TOOL_ANSWERS_NO_FILE = Message(
    "tools.answers.no_file",
    "No song of your library",
    "In the list of results, beside a folder that the person chose.",
)
TOOL_ANSWERS_NO_FILE_IN = Message(
    "tools.answers.no_file_in",
    "Your library has no song in “{folder}”.",
    "Heading and detail pane after a check of one folder.",
    fields={"folder": "text"},
)
TOOL_ANSWERS_NO_FILE_HELP = Message(
    "tools.answers.no_file_help",
    "Choose another folder, or scan this one in Library first.",
    "Detail pane, below: Your library has no song in this folder.",
)
TOOL_ANSWERS_NO_FOLDER = Message(
    "tools.answers.no_folder",
    "No such folder",
    "In the list of results, beside a folder that the person typed and that isn't there.",
)
TOOL_ANSWERS_NO_FOLDER_AT = Message(
    "tools.answers.no_folder_at",
    "{folder} isn't there.",
    "Heading and detail pane after a check of a folder that doesn't exist.",
    fields={"folder": "text"},
)
TOOL_ANSWERS_NO_FOLDER_HELP = Message(
    "tools.answers.no_folder_help",
    "Check the folder's name, and whether its drive is connected.",
    "Detail pane, below: This folder isn't there.",
)
TOOL_ANSWERS_CHECK = Message(
    "tools.answers.check",
    "Check {name}",
    "Button beside a name that was not found: checks a name that looks like it.",
    fields={"name": "text"},
)

# What a tool touches, as chips in its header.
_CHIP = "Chip in a tool's header: what the tool touches."
TOOL_PAGE_READS = Message("tools.page.reads", "Reads only", _CHIP)
TOOL_PAGE_READS_TIP = Message(
    "tools.page.reads_tip", "This tool changes nothing outside BeatNeat.", _CHIP
)
TOOL_PAGE_FILES = Message("tools.page.files", "Changes files", _CHIP)
TOOL_PAGE_FILES_TIP = Message(
    "tools.page.files_tip", "Apply writes music files, after one confirmation.", _CHIP
)
TOOL_PAGE_PLEX = Message("tools.page.plex", "Changes Plex", _CHIP)
TOOL_PAGE_PLEX_TIP = Message(
    "tools.page.plex_tip", "Apply changes Plex. Your music files stay as they are.", _CHIP
)
TOOL_PAGE_SERVER = Message(
    "tools.page.server", "Changes {server}", _CHIP, fields={"server": "text"}
)
TOOL_PAGE_SERVER_TIP = Message(
    "tools.page.server_tip",
    "Apply changes {server}. Your music files stay as they are.",
    _CHIP,
    fields={"server": "text"},
)
TOOL_PAGE_RECORDS = Message("tools.page.records", "Changes BeatNeat's records only", _CHIP)
TOOL_PAGE_RECORDS_TIP = Message(
    "tools.page.records_tip", "Your music files and media servers stay as they are.", _CHIP
)
TOOL_PAGE_UNDO = Message("tools.page.undo", "Undo keeps backups", _CHIP)
TOOL_PAGE_UNDO_TIP = Message(
    "tools.page.undo_tip",
    "Each file gets a verified backup first. Undo is on this page and in Activity.",
    _CHIP,
)
TOOL_PAGE_CAN_UNDO = Message("tools.page.can_undo", "Can be undone", _CHIP)
TOOL_PAGE_CAN_UNDO_TIP = Message(
    "tools.page.can_undo_tip", "Undo is on this page and in Activity.", _CHIP
)
TOOL_PAGE_UNDO_HERE = Message(
    "tools.page.undo_here",
    "Undo is only on this page.",
    "Tooltip of the chip Can be undone, and beside Undo after a write. Activity has no Undo then.",
)
SCROLL_LEFT = Message("tools.page.scroll_left", "Scroll Left", "Show the tabs to the left.")
SCROLL_RIGHT = Message("tools.page.scroll_right", "Scroll Right", "Show the tabs to the right.")
TOOL_PAGE_BACK = Message(
    "tools.page.back",
    "As before the write",
    "The question before Undo, last column: a value goes back to what it was. It was empty, or "
    "its old value isn't known here.",
)
TOOL_PAGE_NO_UNDO = Message("tools.page.no_undo", "No Undo", _CHIP)
TOOL_PAGE_NO_UNDO_TIP = Message(
    "tools.page.no_undo_tip", "BeatNeat can't take this change back.", _CHIP
)
TOOL_PAGE_SOME_UNDO = Message("tools.page.some_undo", "Undo for some", _CHIP)
TOOL_PAGE_SOME_UNDO_TIP = Message(
    "tools.page.some_undo_tip",
    "BeatNeat can't take back some of the changes listed here. The question before Apply says "
    "which.",
    _CHIP,
)
TOOL_PAGE_SOME_UNDO_ASKED = Message(
    "tools.page.some_undo_asked",
    "Undo can take back only a part of these changes.",
    "The question before Apply, when the tool does not say which part.",
)
TOOL_PAGE_TOUCHES = Message(
    "tools.page.touches", "What this tool touches", "Screen reader name of the header's chips."
)
TOOL_PAGE_HELP = Message("tools.page.help", "Help", "Button in a tool's header.")

# Scope.
TOOL_PAGE_SCOPES = Message(
    "tools.page.scopes", "What to check", "Screen reader name of the scope cards of a tool."
)
TOOL_PAGE_SCOPE_NONE = Message(
    "tools.page.scope_none",
    "Choose what to check first.",
    "Beside Check, which is off, when no scope card is chosen.",
)
TOOL_PAGE_CHIPS = Message(
    "tools.page.chips", "Show", "Screen reader name of the filter chips above a tool's results."
)
TOOL_PAGE_CHIP_COUNT = Message(
    "tools.page.chip_count",
    "{name}, {n}",
    "Screen reader, a filter chip and how many results it holds, for example: To change, 298.",
    plural="{name}, {n}",
    fields={"name": "text", "n": "number"},
)

# Check.
TOOL_PAGE_CHECK_AGAIN = Message("tools.page.check_again", "Check again", "Button.")
TOOL_PAGE_CHECK_TIP = Message(
    "tools.page.check_tip", "Reads again. Nothing is written.", "Tooltip of Check."
)
TOOL_PAGE_CHECK_TIP_KEEPS = Message(
    "tools.page.check_tip_keeps",
    "Reads again and keeps what it finds. No file changes.",
    "Tooltip of Check.",
)
TOOL_PAGE_NOT_CHECKED = Message(
    "tools.page.not_checked", "Not checked yet", "Headline of a tool before its first check."
)
TOOL_PAGE_CHECK_NOTE = Message(
    "tools.page.check_note", "Check only reads. Nothing is written.", "Under the headline."
)
TOOL_PAGE_CHECK_NOTE_KEEPS = Message(
    "tools.page.check_note_keeps",
    "Check reads your files and keeps what it finds. No file changes.",
    "Under the headline.",
)
TOOL_PAGE_LAST_CHECK = Message(
    "tools.page.last_check",
    "Last check {when}: {summary}",
    "Under the headline, when the tool was used before.",
    fields={"when": "text", "summary": "text"},
)
TOOL_PAGE_CHECKED = Message(
    "tools.page.checked",
    "Checked {when} · {note}",
    "Under the headline after a check. The note says what was read.",
    fields={"when": "text", "note": "text"},
)
TOOL_PAGE_CHECKING = Message(
    "tools.page.checking",
    "Checking: {name}",
    "Running line of a tool, with the tool's name.",
    fields={"name": "text"},
)
TOOL_PAGE_CHECK_CANCELLED = Message(
    "tools.page.check_cancelled", "Check cancelled. Nothing was written.", "After Cancel."
)
TOOL_PAGE_CHECK_FAILED = Message(
    "tools.page.check_failed",
    "The check stopped: {detail} Nothing was written.",
    "Red card after a check that failed.",
    fields={"detail": "text"},
)
TOOL_PAGE_PAUSED = Message(
    "tools.page.paused",
    "Paused after {done} of {total} · the {n} result listed so far stays · "
    "Continue goes on with item {next}",
    "Under the headline while a check is paused.",
    plural="Paused after {done} of {total} · the {n} results listed so far stay · "
    "Continue goes on with item {next}",
    fields={"done": "number", "total": "number", "n": "number", "next": "number"},
)
TOOL_PAGE_CANCELLED = Message(
    "tools.page.cancelled",
    "Cancelled after {done} of {total} · the {n} result listed so far stays · "
    "Check starts over from the first item",
    "Under the headline after a cancelled check.",
    plural="Cancelled after {done} of {total} · the {n} results listed so far stay · "
    "Check starts over from the first item",
    fields={"done": "number", "total": "number", "n": "number"},
)
TOOL_PAGE_CANCELLED_RESULTS = Message(
    "tools.page.cancelled_results",
    "Cancelled · the {n} result listed so far stays · Check starts over from the first item",
    "Under the headline after a paused check was cancelled.",
    plural="Cancelled · the {n} results listed so far stay · Check starts over from the first item",
    fields={"n": "number"},
)
TOOL_PAGE_ENDED = Message(
    "tools.page.ended",
    "Ended after {done} of {total} · the {n} result listed so far stays · "
    "Check reads every item again",
    "Under the headline when a check ended early by itself.",
    plural="Ended after {done} of {total} · the {n} results listed so far stay · "
    "Check reads every item again",
    fields={"done": "number", "total": "number", "n": "number"},
)
# The same four while nothing is listed yet.
TOOL_PAGE_PAUSED_COUNTING = Message(
    "tools.page.paused_counting",
    "Paused while counting · Continue resumes the check",
    "A check paused before the total was known.",
)
TOOL_PAGE_ENDED_COUNTING = Message(
    "tools.page.ended_counting",
    "Stopped while counting · Check starts over from the first item",
    "A check stopped before the total was known.",
)
TOOL_PAGE_PAUSED_EMPTY = Message(
    "tools.page.paused_empty",
    "Paused after {done} of {total} · Continue goes on with item {next}",
    "Under the headline while a check is paused that has listed nothing yet.",
    fields={"done": "number", "total": "number", "next": "number"},
)
TOOL_PAGE_CANCELLED_EMPTY = Message(
    "tools.page.cancelled_empty",
    "Cancelled after {done} of {total} · Check starts over from the first item",
    "Under the headline after a cancelled check that listed nothing.",
    fields={"done": "number", "total": "number"},
)
TOOL_PAGE_CANCELLED_RESULTS_EMPTY = Message(
    "tools.page.cancelled_results_empty",
    "Cancelled · Check starts over from the first item",
    "Under the headline after a paused check was cancelled that had listed nothing.",
)
TOOL_PAGE_ENDED_EMPTY = Message(
    "tools.page.ended_empty",
    "Ended after {done} of {total} · Check reads every item again",
    "Under the headline when a check that listed nothing ended early by itself.",
    fields={"done": "number", "total": "number"},
)
TOOL_PAGE_NO_CHANGE_YET = Message(
    "tools.page.no_change_yet",
    "Nothing to change so far",
    "Headline of a check that did not end and lists only results that stay as they are.",
)
TOOL_PAGE_CONTINUE_TIP = Message(
    "tools.page.continue_tip", "Go on with the paused check where it ended.", "Tooltip."
)
TOOL_PAGE_PAUSE_TIP = Message(
    "tools.page.pause_tip", "Pause the check. What it found stays listed.", "Tooltip."
)
TOOL_PAGE_CANCEL_TIP = Message(
    "tools.page.cancel_tip",
    "Cancel the check (it asks first). Check then starts over from the first item.",
    "Tooltip.",
)
TOOL_PAGE_NOT_PAUSED = Message(
    "tools.page.not_paused", "There is no paused check to continue.", "Refusal at a click."
)
TOOL_PAGE_AUDITING = Message(
    "tools.page.auditing",
    "{name} is still checking (Pause ends it sooner)",
    "Why another tool waits.",
    fields={"name": "text"},
)
TOOL_PAGE_FINISHING = Message(
    "tools.page.finishing",
    "{name} is still ending its check",
    "Why another tool waits.",
    fields={"name": "text"},
)
TOOL_PAGE_BUSY_CHECK = Message(
    "tools.page.busy_check", "check", "In: Available when the Release IDs check finishes."
)
TOOL_PAGE_BUSY_PLAN = Message(
    "tools.page.busy_plan", "plan", "In: Available when the Release IDs plan finishes."
)
TOOL_PAGE_OPEN_FIRST = Message(
    "tools.page.open_first", "Open a tool before you check.", "Refusal at a click."
)
TOOL_PAGE_RUN_NOTE = Message(
    "tools.page.run_note",
    "Nothing is written while this runs.",
    "Under the progress bar of a check or a plan.",
)
TOOL_PAGE_RUN_NOTE_WRITES = Message(
    "tools.page.run_note_writes",
    "Changes already made stay made, also after Cancel.",
    "Under the progress bar of a write.",
)

# Review.
TOOL_PAGE_CHANGE = Message(
    "tools.page.change",
    "{now} → {after}",
    "The value now and after the change, in a table or a detail pane.",
    fields={"now": "text", "after": "text"},
)
TOOL_PAGE_CHANGE_SPOKEN = Message(
    "tools.page.change_spoken",
    "Now {now}, after {after}",
    "Screen reader, the value now and after the change.",
    fields={"now": "text", "after": "text"},
)
TOOL_PAGE_EMPTY_VALUE = Message(
    "tools.page.empty_value", "(empty)", "In place of a value that is empty now or after."
)
TOOL_PAGE_REMOVED_VALUE = Message(
    "tools.page.removed_value", "removed", "In place of the value after the change."
)
TOOL_PAGE_NEEDS_CHOICE = Message(
    "tools.page.needs_choice", "Needs your choice", "Badge in a tool's results."
)
TOOL_PAGE_LEFT_OUT = Message("tools.page.left_out", "Left out", "Badge in a tool's results.")
TOOL_PAGE_BADGE_WHY = Message(
    "tools.page.badge_why",
    "{badge}: {why}",
    "A result's badge and its reason, for example: Left out: changed on disk since the check.",
    fields={"badge": "text", "why": "text"},
)
TOOL_PAGE_WHY = Message("tools.page.why", "Why this change", "Heading of the detail pane.")
TOOL_PAGE_WHY_READ = Message(
    "tools.page.why_read",
    "Selected result",
    "Heading of the detail pane of a reading tool, and of a result that needs no change.",
)
TOOL_PAGE_WHY_EMPTY = Message(
    "tools.page.why_empty", "Select a row to see why.", "Detail pane without a selected row."
)
TOOL_PAGE_WHY_MORE = Message(
    "tools.page.why_more", "Show the details", "Fold with technical facts in the detail pane."
)
TOOL_PAGE_CHIP_EMPTY = Message(
    "tools.page.chip_empty",
    "Nothing listed here. Choose another filter above.",
    "In the empty list of a tool, when another filter chip holds the results.",
)
TOOL_PAGE_PART = Message(
    "tools.page.part",
    "Lists {shown} of {n} result. Check a smaller scope to list the rest.",
    "Below the list of a tool, when a filter chip counts more results than the list holds.",
    plural="Lists {shown} of {n} results. Check a smaller scope to list the rest.",
    fields={"shown": "number", "n": "number"},
)
TOOL_PAGE_BROWSE = Message(
    "tools.page.browse", "Change…", "Button beside a folder field: choose another folder."
)
TOOL_PAGE_BROWSE_TITLE = Message(
    "tools.page.browse_title", "Choose a folder", "Title of the folder dialog of a tool."
)
TICK_WHOLE_LIST = Message(
    "tools.page.whole_all", "Choose the whole list", "Only the full proposal can be sent."
)
UNTICK_WHOLE_LIST = Message(
    "tools.page.whole_none", "Clear the choice", "Remove the choice of the whole proposal."
)
TOOL_PAGE_CHOOSE_ALL = Message(
    "tools.page.choose_all", "Tick all", "Button: tick every listed result."
)
TOOL_PAGE_CHOOSE_NONE = Message(
    "tools.page.choose_none", "Tick none", "Button: untick every listed result."
)
TOOL_PAGE_LOG = Message(
    "tools.page.log", "Show every step", "Button that opens the list of what each step did."
)
TOOL_PAGE_LOG_HIDE = Message(
    "tools.page.log_hide", "Hide the steps", "Button that closes that list."
)

# Apply.
TOOL_PAGE_CHOSEN = Message(
    "tools.page.chosen",
    "{chosen} of {total} chosen",
    "Left in the bar under a tool's results.",
    fields={"chosen": "number", "total": "number"},
)
TOOL_PAGE_NONE_CHOSEN = Message(
    "tools.page.none_chosen", "Nothing chosen", "Left in the bar under a tool's results."
)
TOOL_PAGE_APPLY_BUTTON = Message("tools.page.apply_button", "Apply…", "Button.")
TOOL_PAGE_APPLY_FILES = Message(
    "tools.page.apply_files",
    "Apply to {n} file…",
    "Button.",
    plural="Apply to {n} files…",
    fields={"n": "number"},
)
TOOL_PAGE_APPLY_CHANGES = Message(
    "tools.page.apply_changes",
    "Apply {n} change…",
    "Button.",
    plural="Apply {n} changes…",
    fields={"n": "number"},
)
TOOL_PAGE_WHY_CHECK = Message(
    "tools.page.why_check", "Check first to see what would change.", "Beside Apply, which is off."
)
TOOL_PAGE_WHY_SORTING = Message(
    "tools.page.why_sorting",
    "The results are being sorted. This takes a few seconds.",
    "Beside Apply, which is off: a long list gets another order.",
)
TOOL_PAGE_WHY_CHOOSE = Message(
    "tools.page.why_choose", "Tick the changes you want first.", "Beside Apply, which is off."
)
TOOL_PAGE_WHY_NOTHING = Message(
    "tools.page.why_nothing", "There is nothing to change.", "Beside Apply, which is off."
)
TOOL_PAGE_WHY_PAUSED = Message(
    "tools.page.why_paused",
    "Continue or cancel the paused changes first.",
    "Beside Apply, which is off.",
)
TOOL_PAGE_WHY_READY = Message(
    "tools.page.why_ready",
    "Apply plans exactly these changes and shows them before anything is written.",
    "Beside Apply.",
)
TOOL_PAGE_WHY_LIMIT = Message(
    "tools.page.why_limit",
    "One Apply takes {limit} at most. The others stay ticked for the next Apply.",
    "Beside Apply, when more are ticked than one plan can hold.",
    fields={"limit": "number"},
)
TOOL_PAGE_WAITING = Message(
    "tools.page.waiting",
    "{n} waits for your choice.",
    "Beside Apply.",
    plural="{n} wait for your choice.",
    fields={"n": "number"},
)
TOOL_PAGE_HIDDEN = Message(
    "tools.page.hidden",
    "{n} ticked change is hidden by the filter. Apply includes it.",
    "Beside Apply, on a tool whose ticks stay valid while a filter hides them.",
    plural="{n} ticked changes are hidden by the filter. Apply includes them.",
    fields={"n": "number"},
)
TOOL_PAGE_HIDDEN_CONFIRM = Message(
    "tools.page.hidden_confirm",
    "{n} of these changes is not in the list on the page. A filter hides it there.",
    "First line of the confirmation of such a tool.",
    plural="{n} of these changes are not in the list on the page. A filter hides them there.",
    fields={"n": "number"},
)
TOOL_PAGE_APPLY_TIP = Message(
    "tools.page.apply_tip", "Plans the change, then asks once before it writes.", "Tooltip."
)
TOOL_PAGE_PLANNING = Message(
    "tools.page.planning",
    "Planning {n} change…",
    "Running line after Apply. Nothing is written yet.",
    plural="Planning {n} changes…",
    fields={"n": "number"},
)
TOOL_PAGE_PLAN_CANCELLING = Message(
    "tools.page.plan_cancelling", "Cancelling. Nothing is written.", "Running line."
)
TOOL_PAGE_PLAN_CANCEL_TIP = Message(
    "tools.page.plan_cancel_tip",
    "Stop here. Nothing is written and your ticks stay.",
    "Tooltip of Cancel while the change is planned.",
)
TOOL_PAGE_PLAN_CANCELLED = Message(
    "tools.page.plan_cancelled",
    "Cancelled. Nothing was changed. Your ticks are kept.",
    "Card after Cancel in the plan or in the confirmation.",
)
TOOL_PAGE_PLAN_LEFT = Message(
    "tools.page.plan_left",
    "Nothing was changed, because you left this tool while the change was planned.",
    "Card on a tool that is opened again after that.",
)
TOOL_PAGE_PLAN_CHANGED = Message(
    "tools.page.plan_changed",
    "Your choice changed while the change was planned. Nothing was changed. Press Apply again.",
    "Card.",
)
TOOL_PAGE_PLAN_FAILED = Message(
    "tools.page.plan_failed",
    "The change could not be planned: {detail} Nothing was written.",
    "Red card.",
    fields={"detail": "text"},
)
TOOL_PAGE_CHOICE_TIP = Message(
    "tools.page.choice_tip",
    "Choose the value this row uses. Your choice is saved at once. Files change only after Apply.",
    "Tooltip.",
)

# After a write or an Undo: the page reads again only the files it touched.
TOOL_PAGE_RECHECK = Message(
    "tools.page.recheck",
    "Checking the {n} changed result again…",
    "Running line after a write or an Undo.",
    plural="Checking the {n} changed results again…",
    fields={"n": "number"},
)
TOOL_PAGE_RECHECK_CANCEL_TIP = Message(
    "tools.page.recheck_cancel_tip",
    "Stop this check. What was written stays.",
    "Tooltip of Cancel while the changed files are checked again.",
)
TOOL_PAGE_CHANGED_SINCE = Message(
    "tools.page.changed_since",
    "{n} changed since then",
    "End of the line that says when the last check ran.",
    plural="{n} changed since then",
    fields={"n": "number"},
)
TOOL_PAGE_REST = Message(
    "tools.page.rest",
    "Check again for the rest",
    "End of the same line, when that check did not reach its end.",
)
TOOL_PAGE_UNDONE_ELSEWHERE = Message(
    "tools.page.undone_elsewhere",
    "Check again to list the files that Undo restored",
    "End of the same line, after the Undo of an older write.",
)
TOOL_PAGE_UNSURE = Message(
    "tools.page.unsure",
    "not checked since the last write",
    "Why a result is left out: Left out: not checked since the last write.",
)
TOOL_PAGE_NOT_INCLUDED = Message(
    "tools.page.not_included",
    "The last change did not include it, so its tick is gone.",
    "Why a result has no tick any more after Apply. In the detail pane and in a tooltip.",
)
TOOL_PAGE_NOT_CONFIRMED = Message(
    "tools.page.not_confirmed",
    "It is not what you confirmed any more, so its tick is gone. Look at it first.",
    "Why a result has no tick any more after Apply: it changed after the check.",
)
TOOL_PAGE_MAY_BE_DONE = Message(
    "tools.page.may_be_done",
    "It is not known whether the last change reached it. Check again to see.",
    "Why a result has no tick any more after Apply, when it was not read again.",
)
TOOL_PAGE_STILL_OPEN = Message(
    "tools.page.still_open",
    "It was changed, and something is still left to change.",
    "Why a result is listed again, without a tick, after Apply.",
)
TOOL_PAGE_UNTICKED = Message(
    "tools.page.unticked",
    "{n} came back without its tick: select it to see why",
    "End of the line that says when the last check ran, after Apply.",
    plural="{n} came back without their tick: select one to see why",
    fields={"n": "number"},
)
TOOL_PAGE_FAIL_CHOOSE = Message(
    "tools.page.fail_choose",
    "Saving your choice did not finish: {detail} It may have been saved anyway. Check again.",
    "Failure after a choice in a result's row: whether it is saved is not known.",
    fields={"detail": "text"},
)
TOOL_PAGE_FAIL_SAVE = Message(
    "tools.page.fail_save",
    "The action did not finish: {detail} It may have been saved anyway. Check again.",
    "Failure of a More action that saves a decision: whether it is saved is not known.",
    fields={"detail": "text"},
)
TOOL_PAGE_NOT_SENT = Message(
    "tools.page.not_sent",
    "The background server never got this request. Nothing was changed.",
    "Failure of a tool's check, Apply or Undo: the request was lost on its way.",
)
TOOL_PAGE_LEFT = Message(
    "tools.page.left",
    "{n} result left to change",
    "Heading of the results after a write.",
    plural="{n} results left to change",
    fields={"n": "number"},
)
TOOL_PAGE_NONE_LEFT = Message(
    "tools.page.none_left", "Nothing left to change", "Heading of the results after a write."
)
# What a check leaves open. Never beside "Nothing found".
_UNREAD = (
    "Heading of a tool's results: items of the checked scope that got no answer, by reason. "
    "Several stand side by side: 2 could not be reached · 1 could not be read."
)
TOOL_PAGE_UNREAD = Message(
    "tools.page.unread",
    "{n} not checked",
    "How many items of the scope got no answer. Heading of a tool's results, small line under the "
    "step Review and badge in the list of tools.",
    plural="{n} not checked",
    fields={"n": "number"},
)
TOOL_PAGE_UNREAD_UNREACHABLE = Message(
    "tools.page.unread_unreachable",
    "{n} could not be reached",
    _UNREAD,
    plural="{n} could not be reached",
    fields={"n": "number"},
)
TOOL_PAGE_UNREAD_UNREADABLE = Message(
    "tools.page.unread_unreadable",
    "{n} could not be read",
    _UNREAD,
    plural="{n} could not be read",
    fields={"n": "number"},
)
TOOL_PAGE_UNREAD_MISSING = Message(
    "tools.page.unread_missing",
    "{n} is no longer there",
    _UNREAD,
    plural="{n} are no longer there",
    fields={"n": "number"},
)
TOOL_PAGE_UNREAD_SCAN = Message(
    "tools.page.unread_scan",
    "{n} failed at the last scan",
    _UNREAD,
    plural="{n} failed at the last scan",
    fields={"n": "number"},
)
TOOL_PAGE_UNREAD_CHANGED = Message(
    "tools.page.unread_changed",
    "{n} changed since the last scan",
    _UNREAD,
    plural="{n} changed since the last scan",
    fields={"n": "number"},
)
TOOL_PAGE_UNREAD_RULE = Message(
    "tools.page.unread_rule",
    "{n} left out by a setting",
    _UNREAD,
    plural="{n} left out by a setting",
    fields={"n": "number"},
)
TOOL_PAGE_UNSOLVED = Message(
    "tools.page.unsolved",
    "{n} can't be put right here",
    "How many items were checked, are not right, and that this tool can't repair. Heading of a "
    "tool's results, small line under the step Review and badge in the list of tools.",
    plural="{n} can't be put right here",
    fields={"n": "number"},
)
TOOL_PAGE_UNSOLVED_SETTING = Message(
    "tools.page.unsolved_setting",
    "{n} stopped by a setting",
    "Heading of a tool's results: items that are not right, but a setting keeps this tool from "
    "changing them.",
    plural="{n} stopped by a setting",
    fields={"n": "number"},
)
TOOL_PAGE_OPEN_SHOW = Message(
    "tools.page.open_show",
    "Show only what is left open",
    "Button beside the heading of the results: list only the items that were not checked or can't "
    "be put right here.",
)
TOOL_PAGE_OPEN_ALL = Message(
    "tools.page.open_all",
    "Show all results",
    "The same button while only the items that are left open are listed.",
)
TOOL_PAGE_WHY_OPEN = Message(
    "tools.page.why_open", "No change is listed here.", "Beside Apply, which is off."
)
TOOL_PAGE_STALE_SCOPE = Message(
    "tools.page.stale_scope",
    "The scope changed after this check. Check again to go on.",
    "Under the heading of the results, and beside Apply, which is off.",
)
TOOL_PAGE_STALE_WRITE = Message(
    "tools.page.stale_write",
    "This list is from before the last change. Check again to go on.",
    "Under the heading of the results, and beside Apply, which is off.",
)
TOOL_PAGE_FACT_STALE = Message("tools.page.fact_stale", "Out of date", _FACT)

# Done.
TOOL_PAGE_UNDO_BUTTON = Message("tools.page.undo_button", "Undo…", "Button.")
TOOL_PAGE_UNDO_COUNT = Message(
    "tools.page.undo_count",
    "Undo {n} change…",
    "Button after a write.",
    plural="Undo {n} changes…",
    fields={"n": "number"},
)
TOOL_PAGE_UNDO_HINT = Message(
    "tools.page.undo_hint", "Undo is also in Activity.", "Beside Undo after a write."
)
TOOL_PAGE_FIND_CHANGE = Message(
    "tools.page.find_change",
    "Find a name, field or value",
    "Search box over a long list in a confirmation whose rows are artists, albums or playlists.",
)
TOOL_PAGE_CLOSE = Message("tools.page.close", "Dismiss", "Button that closes a result card.")

# A window that only reads.
TOOL_PAGE_READ_ONLY = Message(
    "tools.page.read_only", "This window only reads.", "Bold start of the notice on a tool page."
)
TOOL_PAGE_READ_ONLY_NOTE = Message(
    "tools.page.read_only_note",
    "Checking works. Apply needs writing.",
    "End of the notice on a tool page.",
)
TOOL_PAGE_READ_ONLY_NOTE_KEEPS = Message(
    "tools.page.read_only_note_keeps",
    "Check and Apply need writing.",
    "End of the notice on the page of a tool whose check keeps what it finds.",
)
TOOL_PAGE_READ_ONLY_NOTE_CHECK = Message(
    "tools.page.read_only_note_check",
    "Checking needs writing.",
    "End of the notice on the page of a tool that has no Apply and whose check keeps what it"
    " finds.",
)
TOOL_PAGE_SWITCH = Message(
    "tools.page.switch", "Switch this window to writing…", "Button in the notice."
)
TOOL_PAGE_SWITCH_ACTION = Message(
    "tools.page.switch_action", "make changes with this tool", "In: To make changes, BeatNeat …"
)

# The question at a click that needs writing while another program writes.
_ASK = "The question at a click while this window only reads."
WRITE_ASK_TITLE = Message("tools.write_ask.title", "This window is read-only", _ASK + " Its title.")
WRITE_ASK_NEEDS = Message(
    "tools.write_ask.needs",
    "To {action}, BeatNeat must write to the library.",
    _ASK + " The action is the text of tools.page.switch_action.",
    fields={"action": "text"},
)
WRITE_ASK_NEEDS_PLAIN = Message(
    "tools.write_ask.needs_plain",
    "For this, BeatNeat must write to the library.",
    _ASK + " Shown in a translation when the action itself has no translated name.",
)
WRITE_ASK_WRITES_NOW = Message(
    "tools.write_ask.writes_now",
    "{program} writes it now, so this window only reads.",
    _ASK + " It: the library. The program is one of the names below.",
    fields={"program": "text"},
)
_PROGRAM = (
    "The program that writes the library now. In: … writes it now, so this window only reads."
)
WRITE_ASK_PROGRAM = Message("tools.write_ask.program", "Another BeatNeat program", _PROGRAM)
WRITE_ASK_PROGRAM_NAMED = Message(
    "tools.write_ask.program_named",
    "Another BeatNeat program ({kind}, {process})",
    _PROGRAM + " The kind is a technical name such as: automation call.",
    fields={"kind": "text", "process": "text"},
)
WRITE_ASK_SERVER = Message(
    "tools.write_ask.server",
    "The background server ({process})",
    _PROGRAM,
    fields={"process": "text"},
)
WRITE_ASK_SERVER_ON = Message(
    "tools.write_ask.server_on",
    "The background server on {host} ({process})",
    _PROGRAM + " It runs on another computer.",
    fields={"host": "text", "process": "text"},
)
WRITE_ASK_HELPER = Message(
    "tools.write_ask.helper",
    "An AI app's helper ({process})",
    _PROGRAM,
    fields={"process": "text"},
)
WRITE_ASK_WINDOW = Message(
    "tools.write_ask.window",
    "Another BeatNeat window ({process})",
    _PROGRAM,
    fields={"process": "text"},
)
WRITE_ASK_PROCESS = Message(
    "tools.write_ask.process",
    "process {id}",
    "Windows' number of a running program, in brackets after its name.",
    fields={"id": "text"},
)
WRITE_ASK_ITS_PROCESS = Message(
    "tools.write_ask.its_process",
    "process number unknown",
    "In brackets after a program's name, when Windows' number for it is not known.",
)
WRITE_ASK_QUIET = Message(
    "tools.write_ask.quiet",
    "It has not answered since {when}.",
    _ASK + " It: the program that writes now.",
    fields={"when": "text"},
)
WRITE_ASK_SWITCH = Message("tools.write_ask.switch", "Switch this window to writing?", _ASK)
WRITE_ASK_YES = Message(
    "tools.write_ask.yes",
    "Yes: the server stops and this window writes.",
    _ASK + " Yes is the button.",
)
WRITE_ASK_CONTINUES = Message(
    "tools.write_ask.continues",
    "Once this window writes, it continues where you clicked.",
    _ASK,
)
WRITE_ASK_AGAIN = Message(
    "tools.write_ask.again",
    "Once this window writes, you can start it again here.",
    _ASK + " It: what was clicked.",
)
WRITE_ASK_NO = Message("tools.write_ask.no", "No: nothing changes.", _ASK + " No is the button.")
WRITE_ASK_SERVER_DOES = Message(
    "tools.write_ask.server_does",
    "Let the server do it: it makes this change and the later ones, until this window writes. "
    "A change can wait there for other work.",
    _ASK + " “Let the server do it” is the button. It: the background server.",
)
WRITE_ASK_SERVER_BUTTON = Message(
    "tools.write_ask.server_button",
    "Let the server do it",
    _ASK + " Button; tools.write_ask.server_does quotes it.",
)
WRITE_ASK_YES_BUTTON = Message(
    "tools.write_ask.yes_button", "Yes", _ASK + " Button; tools.write_ask.yes quotes it."
)
WRITE_ASK_NO_BUTTON = Message(
    "tools.write_ask.no_button", "No", _ASK + " Button; tools.write_ask.no quotes it."
)
WRITE_ASK_UNREADABLE = Message(
    "tools.write_ask.unreadable",
    "Its status could not be read, so this window can't switch to writing now: {reason}",
    _ASK + " Its: of the background server.",
    fields={"reason": "text"},
)
WRITE_ASK_WAIT = Message(
    "tools.write_ask.wait", "Switch when the server is idle", _ASK + " Button."
)
WRITE_ASK_NOW_RUNNING = Message(
    "tools.write_ask.now_running",
    "Switch now: stop the server's running work",
    _ASK + " Button.",
)
WRITE_ASK_NOW_QUIET = Message(
    "tools.write_ask.now_quiet", "Switch now, without waiting", _ASK + " Button."
)

TOOLS_CATALOG_SERVERS_NAME = Message(
    "tools.catalog.servers.name", "Other media servers", "Name of a group in the Tools catalog."
)
TOOLS_CATALOG_FOLDER_ART_DESCRIPTION = Message(
    "tools.catalog.folder_art.description",
    "Compare folder covers, move shared images to the recovery folder and repair Plex posters",
    "Purpose of this tool or group. Keep read-only guarantees explicit.",
)

LIBRARY_FOLDER_ART_NAME = Message(
    "library.folder_art_name",
    "Check folder artwork and move shared images to the recovery folder",
    "Library page, button for the tool Folder artwork: its spoken name.",
)
LIBRARY_FOLDER_ART_TIP = Message(
    "library.folder_art_tip",
    "Find Folder.jpg and Windows Media Player AlbumArt images that Plex shows as the poster of "
    "every album in a mixed-album folder; preview their move to the recovery folder (Undo "
    "available) and repair the Plex posters.",
    "Library page, button for the tool Folder artwork: its tip.",
)

# Settings labels that other texts quote: a quoted name has to be the one that Settings shows.
_FIELD = "Settings field label. Other texts quote it. Keep the stored setting key unchanged."
SETTINGS_FIELD_APPROVED_LAYER_II = Message(
    "settings.field.approved_layer_ii_handling",
    "When an approved file is MPEG Layer II under .mp3",
    _FIELD,
)
SETTINGS_FIELD_CREDITS_RESTORE_GENRES = Message(
    "settings.field.credits_restore_genres", "Restore joined genres", _FIELD
)
SETTINGS_FIELD_CREDITS_RESTORE_COMMENT = Message(
    "settings.field.credits_restore_id3v1_comment", "Restore ID3v1 comments", _FIELD
)
SETTINGS_FIELD_COPIED_COMMENT = Message(
    "settings.field.comment_frames_restore_trailer",
    "Restore the comment with a copied frame",
    _FIELD,
)
SETTINGS_FIELD_VARIOUS_ALBUMS = Message(
    "settings.field.plex_various_artists_tag_authority",
    "Plex check: Various Artists albums",
    _FIELD,
)
SETTINGS_FIELD_PLAYLIST_REPEATS = Message(
    "settings.field.plex_playlist_repeat_write_enabled",
    "Allow removing repeats from Plex playlists",
    _FIELD,
)
SETTINGS_FIELD_REPEAT_KEEP = Message(
    "settings.field.plex_playlist_repeat_keep", "Which occurrence to keep", _FIELD
)
SETTINGS_FIELD_COPY_SHARED_IMAGES = Message(
    "settings.field.copy_shared_album_images", "Copy shared album images", _FIELD
)
SETTINGS_FIELD_REVIEW_EVIDENCE = Message(
    "settings.field.review_evidence_drawer", "Review evidence", _FIELD
)
SETTINGS_FIELD_COPIES_USER_DATA = Message(
    "settings.field.duplicate_copies_carry_user_data", "Duplicate copies: user data", _FIELD
)
SETTINGS_CHOICE_BACKUP_COMPARE_DEPTH_SIZES = Message(
    "settings.choice.backup_compare_depth.sizes",
    "By size · Recommended",
    "Settings choice of Compare with backup copies. Translate the label only.",
)
SETTINGS_CHOICE_BACKUP_COMPARE_DEPTH_HASHES = Message(
    "settings.choice.backup_compare_depth.hashes",
    "By size and SHA-256",
    "Settings choice of Compare with backup copies. tools.backup_compare.by_size names it.",
)
SETTINGS_CHOICE_CARRY_BEST_EFFORT = Message(
    "settings.choice.duplicate_copies_carry_user_data.carry_best_effort",
    "Carry what can be carried",
    "Settings choice of Duplicate copies: user data. Another text quotes it.",
)
SETTINGS_SWITCH_APPLY_AT_ONCE = Message(
    "settings.switch.apply_changes_immediately",
    "Apply approved changes immediately (no confirmation window)",
    "Settings switch, Backups and recovery. home.apply_tip and home.shorten_tip quote it.",
)
OPEN_RELEASE_PAGE = Message(
    "settings.open_release_page",
    "Open Release Page",
    "Settings, Updates and diagnostics: button. Another text quotes it.",
)
INSPECT_MORE_TAGS = Message(
    "library.inspect_more_tags",
    "Inspect more tags",
    "Tag editor: button that shows the tags it does not edit. Another text quotes it.",
)
ACTIVITY_AND_UNDO = Message(
    "review.activity_and_undo",
    "Activity & Undo",
    "Review: button and menu entry that opens Activity. Another text quotes it.",
)
SETTINGS_FIELD_STALE_DECISIONS = Message(
    "settings.field.reviewer_decision_stale_route", "Stale decisions", _FIELD
)
SETTINGS_GROUP_AUTOMATION = Message(
    "settings.group.automation", "Automation", "Settings group in navigation and search."
)
SETTINGS_SECTION_FULL_AUTO = Message(
    "settings.section.full_auto", "Full Auto", "Section heading within a Settings group."
)
SETTINGS_SECTION_WRITES = Message(
    "settings.section.writes", "Writes", "Section heading within a Settings group."
)
_ADVANCED = "Settings: a click on it unfolds the less common settings of a section."
SETTINGS_ADVANCED = Message("settings.advanced", "Advanced", _ADVANCED)
SETTINGS_ADVANCED_SETTINGS = Message(
    "settings.advanced_settings",
    "Advanced · {n} setting",
    _ADVANCED,
    plural="Advanced · {n} settings",
    fields={"n": "number"},
)
SETTINGS_ADVANCED_RULES = Message(
    "settings.advanced_rules",
    "Advanced · {n} rule",
    _ADVANCED,
    plural="Advanced · {n} rules",
    fields={"n": "number"},
)
_PROGRAM_ROW = "Activity, a row for what BeatNeat changed outside your music files."
JOB_WRITER_CHANGED = Message(
    "jobs.writer_changed",
    "Another window or the background server took over writing. Check again.",
    "A job cannot use the same writer any more.",
)
TAKEOVER_HOLDER = Message(
    "jobs.takeover_holder",
    "{holder} can save changes now. This window is read-only.",
    "Take over writing, name of the server that can currently write.",
    fields={"holder": "text"},
)
TAKEOVER_STOP = Message(
    "jobs.takeover_stop",
    "If you take over, the server refuses new writes at once. Other windows and scheduled "
    "tasks cannot save changes through it. If the server is busy, a batch it is already "
    "running finishes first. This may take many minutes. Then the server stops.",
    "Take over writing, what happens to work in progress.",
)
TAKEOVER_RESTART = Message(
    "jobs.takeover_restart",
    "It stays stopped while this window writes, and this window starts it again when it closes.",
    "Take over writing, when automatic restart is on.",
)
TAKEOVER_MANUAL = Message(
    "jobs.takeover_manual",
    "It stays stopped until it is started again (beatneat automation api).",
    "Take over writing, when automatic restart is off. Keep the command unchanged.",
)
TAKEOVER_WAIT = Message(
    "jobs.takeover_wait",
    "This window checks for interrupted changes before you can save. If the server has not "
    "stopped within {n} minute, this window stays read-only and tells you why.",
    "Take over writing, recovery and maximum wait.",
    plural="This window checks for interrupted changes before you can save. If the server has "
    "not stopped within {n} minutes, this window stays read-only and tells you why.",
    fields={"n": "number"},
)
RENAME_UNDO_OCCUPIED = Message(
    "rename.undo_occupied",
    'Undo refused. The original name is in use for "{file}".',
    "Rename, the old name of the file is taken.",
    fields={"file": "text"},
)
RENAME_UNDO_CHANGED = Message(
    "rename.undo_changed",
    'Undo refused. The renamed file changed or is missing. "{file}"',
    "Rename, the file does not match the one that was renamed.",
    fields={"file": "text"},
)
RENAME_UNDO_BACKUP = Message(
    "rename.undo_backup",
    'Undo refused. The backup changed or is missing for "{file}".',
    "Rename, the original copy cannot be verified.",
    fields={"file": "text"},
)
_UNDO_NAMES = "The Undo of a Rename, after the sentence about the first file. Shown as a message."
RENAME_UNDO_ALSO = Message(
    "rename.undo_also",
    "Undo would also stop at {n} more file: {files}.",
    _UNDO_NAMES,
    plural="Undo would also stop at {n} more files: {files}.",
    fields={"n": "number", "files": "text"},
)
RENAME_UNDO_STOPPED = Message(
    "rename.undo_stopped",
    'Nothing was undone. "{file}" could not get its earlier name back.',
    "The Undo of a Rename failed at this file, and every file kept its new name. A reason follows.",
    fields={"file": "text"},
)
RENAME_UNDO_TWICE = Message(
    "rename.undo_twice",
    "Undo refused. This Rename has already been undone.",
    "The Undo of a Rename.",
)
RENAME_UNDO_UNFINISHED = Message(
    "rename.undo_unfinished",
    "Undo refused. This Rename did not finish, so it has no Undo. Refresh Activity to see where "
    "its files are.",
    "The Undo of a Rename. Activity is a page, Refresh a button there.",
)
RENAME_UNDO_BACK = Message(
    "rename.undo_back",
    "{n} song has its earlier name back.",
    "Undo of a Rename of several albums, when some of the albums could not go back.",
    plural="{n} songs have their earlier names back.",
    fields={"n": "number"},
)
RENAME_UNDO_ALBUMS_LEFT = Message(
    "rename.undo_albums_left",
    "{n} album keeps its new names:",
    "Undo of a Rename of several albums. The reasons follow, one line for each album.",
    plural="{n} albums keep their new names:",
    fields={"n": "number"},
)
RENAME_STOPPED = Message(
    "rename.stopped",
    "Rename did not finish",
    "Title and status line when a Rename or its Undo stopped. The reason follows.",
)
WRITE_STOPPED = Message(
    "write.stopped",
    "The change did not finish",
    "Title and status line when a write of tags, names or covers stopped. The reason follows.",
)
WRITE_STOPPED_CHECK = Message(
    "write.stopped_check",
    "Check Activity to see which files changed before you try again.",
    "After a change that stopped, when the reason does not say what happened to the files.",
)
FULL_AUTO_STOPPED = Message(
    "write.full_auto_stopped",
    "Full Auto did not finish",
    "Title and status line when a Full Auto run stopped. The reason follows.",
)
PLEX_ANSWER_UNREADABLE = Message(
    "write.plex_answer_unreadable",
    "BeatNeat can't read the server's answer. Check the address, then connect again.",
    "Settings, Plex: the connection test got an answer that is not one of Plex.",
)
_SYSTEM = "What the system said about a file, and what to do. Follows another sentence."
SYSTEM_MISSING = Message(
    "system.missing",
    "A file or folder is not there any more. Put it back, then try again.",
    _SYSTEM,
)
SYSTEM_MISSING_FILE = Message(
    "system.missing_file",
    '"{file}" is not there any more. Put it back, then try again.',
    _SYSTEM + " {file} is the full path.",
    fields={"file": "text"},
)
SYSTEM_NO_ACCESS = Message(
    "system.no_access",
    "Another program uses the file, or BeatNeat may not change it. Close that program or check "
    "the permissions, then try again.",
    _SYSTEM,
)
SYSTEM_FULL = Message("system.full", "The drive is full. Free some space, then try again.", _SYSTEM)
SYSTEM_AWAY = Message(
    "system.away",
    "The drive or the network did not answer. Check the connection, then try again.",
    _SYSTEM,
)
SYSTEM_OCCUPIED = Message(
    "system.occupied",
    "Another file already has this name. Move it or rename it, then try again.",
    _SYSTEM,
)
SYSTEM_NAME = Message(
    "system.name",
    "The name is too long, or the drive does not take one of its characters. Choose another "
    "name, then try again.",
    _SYSTEM,
)
CHANGE_NOT_RECORDED = Message(
    "system.change_not_recorded",
    "BeatNeat has no record of this change. Refresh Activity, then choose Undo there again.",
    "An Undo that finds nothing. Activity is a page. Refresh and Undo are buttons there.",
)
SONG_NOT_SCANNED = Message(
    "system.song_not_scanned",
    '"{file}" is not in the Library. If it was moved or renamed, scan its folder, then try again.',
    "A tool or a preview asked for a song the Library does not know. {file} is the full path.",
    fields={"file": "text"},
)
CONVERTED_FILE_MISSED = Message(
    "system.converted_file_missed",
    '"{file}" was not there any more, so the FLAC may be there under another name.',
    "After the Undo of a conversion. {file} is the full path of the converted song.",
    fields={"file": "text"},
)
ORIGINAL_MISSING = Message(
    "system.original_missing",
    'Undo refused. "{file}" is missing. It is the original of "{name}". Put it back there, then '
    "undo again. Nothing changed.",
    "The Undo of a conversion can't start. {file} is the full path of the kept original, "
    "{name} the file name of the converted song.",
    fields={"file": "text", "name": "text"},
)
ACTIVITY_ENTRY_UNREADABLE = Message(
    "activity.entry_unreadable",
    "One Activity entry could not be read.",
    "Activity shows this warning in place of an unreadable entry.",
)
ACTIVITY_KODI_UNCERTAIN = Message(
    "activity.program.kodi_uncertain",
    "Kodi may have received the Clean request. Continue checks the result.",
    _PROGRAM_ROW,
)
ACTIVITY_KODI_SUPERSEDED = Message(
    "activity.program.kodi_superseded",
    "A newer check took its place",
    _PROGRAM_ROW,
)
ACTIVITY_KODI_FORGOT = Message(
    "activity.program.kodi_forgot",
    "Kodi forgot {n} picture",
    _PROGRAM_ROW,
    plural="Kodi forgot {n} pictures",
    fields={"n": "number"},
)
ACTIVITY_PLAYLIST_COPY = Message(
    "activity.program.playlist_copy",
    "Playlist copy",
    _PROGRAM_ROW + " Between JRiver and the playlist's name.",
)
ACTIVITY_COPY_FAILED = Message(
    "activity.program.copy_failed",
    "JRiver did not keep every song",
    _PROGRAM_ROW,
)
JRIVER_COPY_UNDO = Message(
    "tools.servers.jriver_copy_undo",
    "Undo the copy in JRiver",
    "JRiver, title of the question before Undo of a copied playlist.",
)
ACTIVITY_GAVE_BACK = Message(
    "activity.program.gave_back",
    "Gave back {n} approval",
    _PROGRAM_ROW + " The tool is Give back lost approvals.",
    plural="Gave back {n} approvals",
    fields={"n": "number"},
)
TOOL_DELETE_UNFINISHED = Message(
    "tools.delete_unfinished",
    "Delete did not finish. Activity shows which files were moved.",
    "Status line, after a removal to the recovery folder that broke off part way.",
)
TOOL_RESTORE_NONE = Message(
    "tools.restore_none",
    "No files were restored.",
    "Status line after a restore that did not put any files back.",
)
RESTORE_COPIES_KEPT = Message(
    "tools.restore_copies_kept",
    "Copies stay in the recovery folder",
    "Title after a restore. The text says which copies had to stay, and why.",
)
TOOL_RESTORE_UNFINISHED = Message(
    "tools.restore_unfinished",
    "Restore did not finish. Activity shows which files are back.",
    "Status line, after files from the recovery folder were only partly put back.",
)

# Library and Review (0.9.10).
LIBRARY_DETAILS_ROOM = Message(
    "library.details_room",
    "Make the window wider to see the details beside the list.",
    "Library, tooltip of the Details button while the window has no room for the pane.",
)
LIBRARY_BADGE_UNDONE = Message(
    "library.badge_undone",
    "Undone",
    "Short badge for a track in the Library. The state key stays unchanged.",
)
LIBRARY_BADGE_UNDONE_TIP = Message(
    "library.badge_undone_tip",
    "A written change was undone. The file is as it was before.",
    "The explanation of this Library badge for a tooltip or screen reader.",
)
LIBRARY_ALBUM_SHOWN = Message(
    "library.album_shown",
    "{shown} of {n} album",
    "Library, Albums. How many of the library's albums the list shows. The chosen filter "
    "follows, such as Needs attention.",
    plural="{shown} of {n} albums",
    fields={"shown": "number", "n": "number"},
)
REVIEW_SKIP_TAKEN_BACK = Message(
    "review.skip_taken_back",
    "{n} skipped proposal waits again",
    "Review, status line after U took a skip back.",
    plural="{n} skipped proposals wait again",
    fields={"n": "number"},
)

# Undo after Review's Apply, for one file or several (0.9.10).
_REVIEW_UNDO = "Question before the Undo of Review's Apply."
REVIEW_UNDO_TITLE = Message(
    "review.undo.title",
    "Undo this Review change",
    _REVIEW_UNDO + " It undoes one file.",
)
REVIEW_UNDO_SUMMARY = Message(
    "review.undo.summary",
    "Puts {n} file back as it was before Apply, from its checked backup.",
    _REVIEW_UNDO,
    plural="Puts {n} files back as they were before Apply, each from its checked backup.",
    fields={"n": "number"},
)
REVIEW_UNDO_SONG = Message("review.undo.song", "Song", _REVIEW_UNDO + " Kind of file.")
REVIEW_UNDO_PICTURE = Message(
    "review.undo.picture", "Copied album picture", _REVIEW_UNDO + " Kind of file."
)
REVIEW_UNDO_LYRICS = Message("review.undo.lyrics", "Lyrics file", _REVIEW_UNDO + " Kind of file.")
REVIEW_UNDO_PLAYLIST = Message("review.undo.playlist", "Playlist", _REVIEW_UNDO + " Kind of file.")
REVIEW_UNDO_MOVES = Message(
    "review.undo.moves",
    "its original, at {path}",
    _REVIEW_UNDO + " What the file goes back to, with its old folder and name.",
    fields={"path": "text"},
)
REVIEW_UNDO_MADE = Message(
    "review.undo.made", "made by Apply", _REVIEW_UNDO + " Where this file comes from."
)
REVIEW_UNDO_GOES = Message(
    "review.undo.goes",
    "goes to the recovery folder",
    _REVIEW_UNDO + " What becomes of a file Apply made.",
)
REVIEW_UNDO_PLAYLIST_BACK = Message(
    "review.undo.playlist_back",
    "as before, unless it changed since",
    _REVIEW_UNDO + " What a playlist goes back to.",
)
REVIEW_UNDO_COVERS = Message(
    "review.undo.covers", "Put back the covers this Apply replaced.", _REVIEW_UNDO + " A step."
)
REVIEW_UNDO_BACK = Message(
    "review.undo.back",
    "Put back each file from its checked backup, the last one first.",
    _REVIEW_UNDO + " A step.",
)
REVIEW_UNDO_STOP = Message(
    "review.undo.stop",
    "Stop if a file changed since, or another file is in its old place. Nothing is written over.",
    _REVIEW_UNDO + " A step.",
)
REVIEW_UNDO_RECORD = Message(
    "review.undo.record",
    "Record the Undo in Activity.",
    _REVIEW_UNDO + " A step.",
)
REVIEW_UNDO_SAME = Message(
    "review.undo.same",
    "Other files, your settings and the earlier entries in Activity",
    _REVIEW_UNDO + " What stays unchanged.",
)
REVIEW_UNDO_AGAIN = Message(
    "review.undo.again",
    "To write the changes again, approve and apply them again in Review.",
    _REVIEW_UNDO + " How to reverse the Undo.",
)

OPEN_LEVELING = Message("tools.open_leveling", "Opening Audio leveling…", "Opening a tool.")

DIR_COVERS = Message("tools.dir_covers", "Covers and art", "Tools navigation and choices.")
DIR_RESEARCH = Message("tools.dir_research", "Research and Review", "Tools navigation and choices.")
DIR_HEALTH = Message(
    "tools.dir_health", "File health and recovery", "Tools navigation and choices."
)
DIR_AUDIO = Message("tools.dir_audio", "Duplicates and audio", "Tools navigation and choices.")
DIR_SERVERS = Message(
    "tools.dir_servers", "Plex and media servers", "Tools navigation and choices."
)
DIR_CONSISTENCY = Message("tools.dir_consistency", "Consistency", "Tools navigation and choices.")
DIR_PREVIOUS = Message(
    "tools.dir_previous", "Repair previous tag writes", "Tools navigation and choices."
)
DIR_COMPARE = Message("tools.dir_compare", "Check and compare", "Tools navigation and choices.")
DIR_REPAIR = Message("tools.dir_repair", "Repair and convert", "Tools navigation and choices.")
DIR_COPIES = Message("tools.dir_copies", "Compare copies", "Tools navigation and choices.")
DIR_MEASURE = Message("tools.dir_measure", "Measure and edit", "Tools navigation and choices.")
DIR_LIBRARY = Message("tools.dir_library", "Library", "Tools navigation and choices.")
DIR_LISTS = Message("tools.dir_lists", "Playlists", "Tools navigation and choices.")
DIR_OTHER = Message("tools.dir_other", "Other servers", "Tools navigation and choices.")
DIR_BUILD = Message("tools.dir_build", "Build or update", "Tools navigation and choices.")
DIR_REPEATS = Message("tools.dir_repeats", "Check Plex repeats", "Tools navigation and choices.")
DIR_FIND = Message("tools.dir_find", "Find a tool or task", "Tools navigation and choices.")
DIR_TOOL = Message("tools.dir_tool", "Tool", "Tools navigation and choices.")
DIR_IMPACT = Message("tools.dir_impact", "Impact", "Tools navigation and choices.")
DIR_STATUS = Message("tools.dir_status", "Status", "Tools navigation and choices.")
DIR_DESCRIBE = Message("tools.dir_describe", "Show descriptions", "Tools navigation and choices.")
DIR_CLEAR = Message("tools.dir_clear", "Clear filters", "Tools navigation and choices.")
DIR_OF = Message(
    "tools.dir_of",
    "{n} of {total} tools",
    "Tools navigation and choices.",
    fields={"n": "number", "total": "number"},
)
DIR_READ = Message("tools.dir_read", "Read only", "Tools navigation and choices.")
DIR_FILE = Message("tools.dir_file", "Files", "Tools navigation and choices.")
DIR_AUDIO_DATA = Message("tools.dir_audio_data", "Audio", "Tools navigation and choices.")
DIR_TAGS = Message("tools.dir_tags", "File tags", "Tools navigation and choices.")
DIR_RECORDS = Message("tools.dir_records", "BeatNeat records", "Tools navigation and choices.")
DIR_SIDECARS = Message("tools.dir_sidecars", "Sidecar files", "Tools navigation and choices.")
DIR_EXPORT = Message("tools.dir_export", "Playlist files", "Tools navigation and choices.")
DIR_RESTORE = Message("tools.dir_restore", "Files on restore", "Tools navigation and choices.")
DIR_LEVEL = Message("tools.dir_level", "Tags or audio", "Tools navigation and choices.")
DIR_OPTION = Message("tools.dir_option", "Optional Plex changes", "Tools navigation and choices.")
DIR_UNKNOWN = Message("tools.dir_unknown", "No history", "Tools navigation and choices.")
DIR_NEVER = Message(
    "tools.dir_never", "{n} never run", "Tools navigation and choices.", fields={"n": "number"}
)
DIR_ATTEND = Message(
    "tools.dir_attend",
    "Need attention · {n}",
    "Tools navigation and choices.",
    fields={"n": "number"},
)
DIR_STALE = Message("tools.dir_stale", "Out of date", "Tools navigation and choices.")
DIR_BLOCKED = Message("tools.dir_blocked", "Blocked", "Tools navigation and choices.")
DIR_FAILED = Message("tools.dir_failed", "Failed", "Tools navigation and choices.")
DIR_DONE = Message("tools.dir_done", "Completed", "Tools navigation and choices.")

DIR_SETTINGS = Message(
    "tools.dir_settings", "Restoration settings", "Tools navigation and choices."
)
DIR_ENABLED = Message("tools.dir_enabled", "On", "Tools navigation and choices.")
DIR_DISABLED = Message("tools.dir_disabled", "Off", "Tools navigation and choices.")

DIR_CHANGE = Message("tools.dir_change", "Show changes", "Tools navigation and choices.")
DIR_TASK = Message("tools.dir_task", "Task", "Tools navigation and choices.")

CHECK_DECODE = Message(
    "tools.check_decode",
    "The quick check found damage. Use Full decode check to look for errors from start to finish.",
    "Tools navigation and choices.",
)
CHECK_BACKUP = Message(
    "tools.check_backup",
    "No repair was found. Compare this file with its backup before deciding whether to restore it.",
    "Tools navigation and choices.",
)
CHECK_UNKNOWN = Message(
    "tools.check_unknown",
    "The repair check could not finish. Check the file again before replacing it.",
    "Tools navigation and choices.",
)

PICK_ARTIST = Message(
    "tools.pick_artist",
    "All artists, or enter names separated by semicolons",
    "Tools navigation and choices.",
)
PICK_PART = Message(
    "tools.pick_part",
    "Type part of a name to search, or choose a suggestion for that Plex artist only.",
    "Tools navigation and choices.",
)
PICK_AGAIN = Message(
    "tools.pick_again",
    "The Plex artist or library changed. Choose the artist again.",
    "Tools navigation and choices.",
)
PICK_GROUP = Message(
    "tools.pick_group",
    "This merge includes other Plex artists. Select all the artists in the merge to review it.",
    "Tools navigation and choices.",
)
PICK_EMPTY = Message(
    "tools.pick_empty",
    "Enter an artist name or clear the field to check all artists.",
    "Tools navigation and choices.",
)

PICK_RECEIPT = Message(
    "tools.pick_receipt",
    "Find a write by artist, file or date, or paste a receipt ID",
    "Tools navigation and choices.",
)

DIR_FOLDER = Message(
    "tools.dir_folder",
    "Compare folder images and move shared pictures to recovery.",
    "Tools navigation and choices.",
)
DIR_NAMES = Message(
    "tools.dir_names",
    "Use one spelling for each artist in your files.",
    "Tools navigation and choices.",
)
DIR_COVER = Message(
    "tools.dir_cover",
    "Preview a front cover and write it to the tags of selected tracks.",
    "Tools navigation and choices.",
)
