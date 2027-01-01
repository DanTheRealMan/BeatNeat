"""English texts of the audio file tools (0.9.9). ``review_messages.py`` offers them too.

Each text has a stable context that starts with ``tools.``, a note for the translator and typed
fields; its name starts with the tool's name. Render only at display time. The texts every tool
page shares are in ``messages_tools_shared.py``.

Put a tool's texts under its heading, so additions for other tools merge without a conflict.
"""

from __future__ import annotations

from beatneat.messages import Message

CHANGE_FILES = Message(
    "tools.change.files",
    "{n} file · {names}",
    "Files in a question. The list names the first five.",
    plural="{n} files · {names}",
    fields={"n": "number", "names": "text"},
)
CHANGE_MORE = Message(
    "tools.change.more",
    "{names} and {n} more",
    "After the first five names in a question or result.",
    fields={"names": "text", "n": "number"},
)
CHANGE_FILE_LIST = Message("tools.change.list", "Show all files", "Opens the full list of paths.")
CHANGE_OTHERS = Message("tools.change.others", "other songs", "What Undo leaves alone.")
CHANGE_NO_REDO = Message(
    "tools.change.no_redo",
    "There is no automatic Redo.",
    "Undo of a file change.",
)
CHANGE_UNDO = Message(
    "tools.change.undo",
    "You can use Undo.",
    "A result with an available Undo.",
)

# Fingerprint look-alikes -------------------------------------------------------------------------

LOOK_ALIKES_ABOUT = Message(
    "tools.look_alikes.about",
    "Tracks with the same fingerprint, side by side. Listen, then choose what stays.",
    "Under the tool's name.",
)
LOOK_ALIKES_SCOPE_ALL = Message("tools.look_alikes.scope_all", "The whole library", "Scope card.")
LOOK_ALIKES_SCOPE_ALL_NOTE = Message(
    "tools.look_alikes.scope_all_note",
    "Every track that has a fingerprint",
    "Under Entire Library.",
)
LOOK_ALIKES_SCOPE_SELECTED = Message(
    "tools.look_alikes.scope_selected", "Selected in Library", "Scope card."
)
LOOK_ALIKES_SCOPE_SELECTED_NOTE = Message(
    "tools.look_alikes.scope_selected_note",
    "Groups with {n} selected track in them",
    "Under Selected in Library.",
    plural="Groups with any of {n} selected tracks in them",
    fields={"n": "number"},
)
LOOK_ALIKES_SCOPE_SELECTED_NONE = Message(
    "tools.look_alikes.scope_selected_none",
    "Nothing is selected in Library",
    "Under Selected in Library.",
)
LOOK_ALIKES_SCOPE_FOLDER = Message("tools.look_alikes.scope_folder", "A folder", "Scope card.")
LOOK_ALIKES_SCOPE_FOLDER_NOTE = Message(
    "tools.look_alikes.scope_folder_note", "Groups with a track in this folder", "Under Folder."
)
LOOK_ALIKES_FOLDER_HINT = Message(
    "tools.look_alikes.folder_hint", "Folder path", "Placeholder of that field."
)
LOOK_ALIKES_SCOPE_TRACK = Message(
    "tools.look_alikes.scope_track",
    "One track: {name}",
    "First step of the rail, when the tool was opened for one Library track.",
    fields={"name": "text"},
)
LOOK_ALIKES_SCOPE_EMPTY = Message(
    "tools.look_alikes.scope_empty",
    "Select tracks in Library first, or choose another scope.",
    "Refusal at Check.",
)
LOOK_ALIKES_FOLDER_EMPTY = Message(
    "tools.look_alikes.folder_empty", "Choose a folder first.", "Refusal at Check."
)
LOOK_ALIKES_COVERAGE = Message(
    "tools.look_alikes.coverage",
    "{ready} of {total} tracks can be compared.",
    "Under the scope cards, before a check. What can't be compared may follow.",
    fields={"ready": "number", "total": "number"},
)
LOOK_ALIKES_NO_TRACKS = Message(
    "tools.look_alikes.no_tracks",
    "Your library has no tracks in this scope.",
    "Under the scope cards or the headline: the chosen folder or selection has no tracks.",
)
LOOK_ALIKES_NOT_COMPARED = Message(
    "tools.look_alikes.not_compared",
    "Not compared: {reasons}.",
    "After how many tracks were compared. A dot stands between the reasons, for example: Not "
    "compared: 3 have no fingerprint yet · 1 could not be read.",
    fields={"reasons": "text"},
)
LOOK_ALIKES_GAP_WAITING = Message(
    "tools.look_alikes.gap_waiting",
    "{n} has no fingerprint yet",
    "Why tracks were not compared.",
    plural="{n} have no fingerprint yet",
    fields={"n": "number"},
)
LOOK_ALIKES_GAP_SHORT = Message(
    "tools.look_alikes.gap_short",
    "{n} is too short for a fingerprint",
    "Why tracks were not compared.",
    plural="{n} are too short for a fingerprint",
    fields={"n": "number"},
)
LOOK_ALIKES_GAP_VIDEO = Message(
    "tools.look_alikes.gap_video",
    "{n} has a video track, or its tracks could not be read",
    "Why files were left out: Duplicates leaves out files with a video track.",
    plural="{n} have a video track, or their tracks could not be read",
    fields={"n": "number"},
)
LOOK_ALIKES_GAP_MISSING = Message(
    "tools.look_alikes.gap_missing",
    "{n} is no longer in the Library",
    "Why chosen tracks were not compared.",
    plural="{n} are no longer in the Library",
    fields={"n": "number"},
)
LOOK_ALIKES_ELSEWHERE = Message(
    "tools.look_alikes.elsewhere",
    "{n} other track of your library was not compared, so a look-alike can be missing here.",
    "Under the headline after the check of a folder, a selection or one track.",
    plural="{n} other tracks of your library were not compared, "
    "so look-alikes can be missing here.",
    fields={"n": "number"},
)
LOOK_ALIKES_CHECK_NOTE = Message(
    "tools.look_alikes.check_note",
    "Check only reads. It compares the fingerprints and marks nothing for removal.",
    "Under the headline before the first check.",
)
LOOK_ALIKES_CHECKING = Message(
    "tools.look_alikes.checking", "Comparing fingerprints", "Running line of the check."
)
LOOK_ALIKES_CHECK_PROGRESS = Message(
    "tools.look_alikes.check_progress",
    "{done} of {total} groups read",
    "Beside the progress bar.",
    fields={"done": "number", "total": "number"},
)
LOOK_ALIKES_FOUND = Message(
    "tools.look_alikes.found",
    "{n} group with the same fingerprint",
    "Headline after a check.",
    plural="{n} groups with the same fingerprint",
    fields={"n": "number"},
)
LOOK_ALIKES_FOUND_NONE = Message(
    "tools.look_alikes.found_none",
    "No identical fingerprints",
    "Headline after a check of the whole Library: every track was compared, and it found nothing.",
)
LOOK_ALIKES_NONE_HERE = Message(
    "tools.look_alikes.none_here",
    "No other track has the same fingerprint as the {n} track checked",
    "Headline after the check of a folder, a selection or one track: every track was compared.",
    plural="No other track has the same fingerprint as the {n} tracks checked",
    fields={"n": "number"},
)
LOOK_ALIKES_NONE_COMPARED = Message(
    "tools.look_alikes.none_compared",
    "No identical fingerprint for the {n} track compared",
    "Headline after a check that found nothing but could not compare every track.",
    plural="No identical fingerprints for the {n} tracks compared",
    fields={"n": "number"},
)
LOOK_ALIKES_MISSES = Message(
    "tools.look_alikes.misses",
    "This check can't find a copy with a fingerprint of its own, for example an MP3 made "
    "from a FLAC.",
    "Under the headline after a check that found nothing.",
)
LOOK_ALIKES_MARKS_OFF = Message(
    "tools.look_alikes.marks_off",
    "{n} copy is not marked for removal any more: its group is not in this list, or it changed.",
    "Card after a check or another track, when copies were marked before it.",
    plural="{n} copies are not marked for removal any more: their groups are not in this list, "
    "or they changed.",
    fields={"n": "number"},
)
LOOK_ALIKES_NONE_READ = Message(
    "tools.look_alikes.none_read",
    "No track could be compared",
    "Headline after a check: none of its tracks has a fingerprint.",
)
LOOK_ALIKES_NONE_BEFORE = Message(
    "tools.look_alikes.none_before",
    "The last check found no groups",
    "Headline when the scope or the Library changed after a check that found nothing.",
)
LOOK_ALIKES_UNFINISHED = Message(
    "tools.look_alikes.unfinished",
    "The check did not finish",
    "Headline after a cancelled check that has no group to show.",
)
LOOK_ALIKES_FACT_COMPARED = Message(
    "tools.look_alikes.fact_compared",
    "{done} of {total} compared",
    "Under the step Check, when some tracks could not be compared.",
    fields={"done": "number", "total": "number"},
)
LOOK_ALIKES_CHECKED_NOTE = Message(
    "tools.look_alikes.checked_note",
    "Compared {done} of {total} tracks.",
    "Note after a check, for example: Checked just now · Compared 146,902 of 146,910 tracks.",
    fields={"done": "number", "total": "number"},
)
LOOK_ALIKES_PART = Message(
    "tools.look_alikes.part",
    "Read {done} of {total} groups. Check again to read them all.",
    "Note after a check that was cancelled, for example: Checked just now · Read 500 of 1,200 "
    "groups. Check again to read them all.",
    fields={"done": "number", "total": "number"},
)
LOOK_ALIKES_STALE = Message(
    "tools.look_alikes.stale",
    "Your library or the settings changed after this check. "
    "Check again to see the groups as they are now.",
    "Under the headline.",
)
LOOK_ALIKES_CHECK_CANCEL_TIP = Message(
    "tools.look_alikes.check_cancel_tip",
    "Stop the check. The groups found so far stay listed.",
    "Tooltip of Cancel while the check runs.",
)
LOOK_ALIKES_CHECK_CANCELLED = Message(
    "tools.look_alikes.check_cancelled", "The check was cancelled.", "Grey card."
)
LOOK_ALIKES_EARLIER = Message(
    "tools.look_alikes.earlier",
    "The page still shows the check before it.",
    "After a check that was cancelled or failed, when an earlier one is still shown.",
)
LOOK_ALIKES_FAILED = Message(
    "tools.look_alikes.failed",
    "The look-alikes could not be read: {detail}",
    "Red card after a check that failed.",
    fields={"detail": "text"},
)
LOOK_ALIKES_CHIP_OPEN = Message(
    "tools.look_alikes.chip_open", "To decide", "Filter chip above the groups."
)
LOOK_ALIKES_CHIP_OPEN_TIP = Message(
    "tools.look_alikes.chip_open_tip",
    "Groups without a decision. Every copy of them stays.",
    "Tooltip of To decide.",
)
LOOK_ALIKES_SURE = Message("tools.look_alikes.sure", "Sure", "Badge of a group, and a filter chip.")
LOOK_ALIKES_SURE_TIP = Message(
    "tools.look_alikes.sure_tip",
    "Same fingerprint, format and length, and no names that disagree. Not decided yet.",
    "Tooltip of the chip Sure.",
)
LOOK_ALIKES_EAR = Message(
    "tools.look_alikes.ear", "Check by ear", "Badge of a group, and a filter chip."
)
LOOK_ALIKES_EAR_TIP = Message(
    "tools.look_alikes.ear_tip",
    "Something about the copies differs, so listen before you remove one. Not decided yet.",
    "Tooltip of the chip Check by ear.",
)
LOOK_ALIKES_CHIP_DECIDED = Message(
    "tools.look_alikes.chip_decided", "Decided", "Filter chip above the groups."
)
LOOK_ALIKES_CHIP_DECIDED_TIP = Message(
    "tools.look_alikes.chip_decided_tip",
    "Groups you decided. Nothing moves until you press Remove and confirm.",
    "Tooltip of Decided.",
)
LOOK_ALIKES_CHIP_REMOVED = Message(
    "tools.look_alikes.chip_removed", "Removed", "Filter chip above the groups."
)
LOOK_ALIKES_CHIP_REMOVED_TIP = Message(
    "tools.look_alikes.chip_removed_tip",
    "Groups with copies you removed since you opened this tool.",
    "Tooltip of Removed.",
)
LOOK_ALIKES_GROUPS = Message(
    "tools.look_alikes.groups",
    "Groups with the same fingerprint",
    "Screen reader name of the table.",
)
LOOK_ALIKES_SONG = Message("tools.look_alikes.song", "Song", "Column heading.")
LOOK_ALIKES_COPIES = Message("tools.look_alikes.copies", "Copies", "Column heading.")
LOOK_ALIKES_DIFFERS = Message(
    "tools.look_alikes.differs",
    "Differ in",
    "Column heading: the facts in which the copies differ.",
)
LOOK_ALIKES_DIFFERS_NOTHING = Message(
    "tools.look_alikes.differs_nothing",
    "Nothing listed here",
    "In that column, when quality, length, size, names and cover are equal.",
)
LOOK_ALIKES_HOW_SURE = Message("tools.look_alikes.how_sure", "How sure", "Column heading.")
LOOK_ALIKES_DECISION = Message("tools.look_alikes.decision", "Decision", "Column heading.")
LOOK_ALIKES_UNDECIDED = Message(
    "tools.look_alikes.undecided", "Not decided", "In the column Decision."
)
LOOK_ALIKES_ALL_STAY = Message("tools.look_alikes.all_stay", "Keep all", "In the column Decision.")
LOOK_ALIKES_PART_GOES = Message(
    "tools.look_alikes.part_goes",
    "Keep {stay}, remove {n}",
    "In the column Decision: how many copies.",
    fields={"stay": "number", "n": "number"},
)
LOOK_ALIKES_WENT = Message(
    "tools.look_alikes.went",
    "{n} copy removed",
    "In the column Decision.",
    plural="{n} copies removed",
    fields={"n": "number"},
)
LOOK_ALIKES_MORE_FILES = Message(
    "tools.look_alikes.more_files",
    "and {n} more file",
    "Last line of a tooltip with file names.",
    plural="and {n} more files",
    fields={"n": "number"},
)
LOOK_ALIKES_COMPARE = Message(
    "tools.look_alikes.compare",
    "Compare copies",
    "Button above the table: show the selected group's copies side by side.",
)
LOOK_ALIKES_COMPARE_TIP = Message(
    "tools.look_alikes.compare_tip",
    "Show the copies of the selected group side by side. (Enter)",
    "Tooltip.",
)
LOOK_ALIKES_SURE_WHY = Message(
    "tools.look_alikes.sure_why",
    "Same fingerprint, format and length, and no names that disagree.",
    "Why a group is sure.",
)
LOOK_ALIKES_OWN_WHY = Message(
    "tools.look_alikes.own_why",
    "You made the other copies in the Sound workshop, so nothing is suggested.",
    "Why a group has no suggestion.",
)
LOOK_ALIKES_OWN_COPY = Message(
    "tools.look_alikes.own_copy",
    "Your copy of {name}",
    "Badge on a copy that the person made in the Sound workshop. name: the song's file name.",
    fields={"name": "text"},
)
LOOK_ALIKES_OWN_COPY_TIP = Message(
    "tools.look_alikes.own_copy_tip",
    "You made this copy in the Sound workshop of {path}. BeatNeat never marks it by itself. You "
    "can.",
    "Tooltip of the badge Your copy of ….",
    fields={"path": "text"},
)
LOOK_ALIKES_EAR_WHY = Message(
    "tools.look_alikes.ear_why",
    "Listen first: {reasons}.",
    "Why a group is not sure. The reasons are joined with a semicolon.",
    fields={"reasons": "text"},
)
LOOK_ALIKES_DOUBT_DAMAGED = Message(
    "tools.look_alikes.doubt_damaged",
    "every copy failed the integrity check",
    "A reason in: Listen first: …",
)
LOOK_ALIKES_DOUBT_FORMAT = Message(
    "tools.look_alikes.doubt_format",
    "one copy may have been made from another",
    "A reason in: Listen first: …",
)
LOOK_ALIKES_DOUBT_HELD = Message(
    "tools.look_alikes.doubt_held",
    "nothing proves which copy is better",
    "A reason in: Listen first: …",
)
LOOK_ALIKES_DOUBT_LENGTH = Message(
    "tools.look_alikes.doubt_length",
    "the lengths differ by {seconds} s",
    "A reason in: Listen first: …",
    fields={"seconds": "number"},
)
LOOK_ALIKES_DOUBT_UNKNOWN = Message(
    "tools.look_alikes.doubt_unknown", "a length is not known", "A reason in: Listen first: …"
)
LOOK_ALIKES_DOUBT_TITLE = Message(
    "tools.look_alikes.doubt_title", "the titles differ", "A reason in: Listen first: …"
)
LOOK_ALIKES_DOUBT_ARTIST = Message(
    "tools.look_alikes.doubt_artist", "the artists differ", "A reason in: Listen first: …"
)
LOOK_ALIKES_DOUBT_ALBUM = Message(
    "tools.look_alikes.doubt_album", "the albums differ", "A reason in: Listen first: …"
)
LOOK_ALIKES_DOUBT_MANY = Message(
    "tools.look_alikes.doubt_many",
    "the group has more copies than this page shows",
    "A reason in: Listen first: …",
)
LOOK_ALIKES_TO_LIST = Message(
    "tools.look_alikes.to_list", "All groups", "Button above a group: back to the table."
)
LOOK_ALIKES_TO_LIST_TIP = Message(
    "tools.look_alikes.to_list_tip", "Back to the list of groups. (Esc)", "Tooltip."
)
LOOK_ALIKES_PLACE = Message(
    "tools.look_alikes.place",
    "Group {at} of {total}",
    "Above a group.",
    fields={"at": "number", "total": "number"},
)
LOOK_ALIKES_PREVIOUS = Message(
    "tools.look_alikes.previous", "Previous", "Button: the group before this one."
)
LOOK_ALIKES_PREVIOUS_TIP = Message(
    "tools.look_alikes.previous_tip", "The previous group. (P)", "Tooltip. The key stays P."
)
LOOK_ALIKES_NEXT = Message("tools.look_alikes.next", "Next", "Button: the group after this one.")
LOOK_ALIKES_NEXT_TIP = Message(
    "tools.look_alikes.next_tip", "The next group. (J)", "Tooltip. The key stays J."
)
LOOK_ALIKES_SUGGEST = Message(
    "tools.look_alikes.suggest",
    "Suggested: keep copy {number}.",
    "Above the copies. The reason follows, for example: It has the higher bit rate.",
    fields={"number": "number"},
)
LOOK_ALIKES_SUGGEST_UNCHECKED = Message(
    "tools.look_alikes.suggest_unchecked",
    "It was not checked for damage.",
    "Above the copies, after the suggested copy: the integrity check never read this "
    "file, or an older version did.",
)
LOOK_ALIKES_NONE_SOUND = Message(
    "tools.look_alikes.none_sound",
    "No suggestion: every copy failed the integrity check.",
    "Above the copies.",
)
LOOK_ALIKES_NONE_PROVEN = Message(
    "tools.look_alikes.none_proven",
    "No suggestion: the lossless copy may have been made from the lossy one, so it is "
    "not always the better copy.",
    "Above the copies.",
)
LOOK_ALIKES_NONE_UNREAD = Message(
    "tools.look_alikes.none_unread",
    "No suggestion: a copy could not be opened, so nobody knows whether it is lossless.",
    "Above the copies.",
)
LOOK_ALIKES_NONE_DETAIL = Message(
    "tools.look_alikes.none_detail",
    "No suggestion: the best copy has a higher bit depth or sample rate, but nothing measured "
    "shows that this detail is real.",
    "Above the copies.",
)
LOOK_ALIKES_NONE_MEASURED = Message(
    "tools.look_alikes.none_measured",
    "Measure the sound of these copies first. BeatNeat needs it to suggest which one to keep.",
    "Above the copies.",
)
LOOK_ALIKES_NONE_HELD = Message(
    "tools.look_alikes.none_held",
    "No suggestion. {reason}",
    "Above the copies. reason: one of the reasons (duplicates.refusal...) that keep Duplicates "
    "from removing a copy, as one or more whole sentences.",
    fields={"reason": "text"},
)
LOOK_ALIKES_NO_SUGGESTION = Message(
    "tools.look_alikes.no_suggestion",
    "BeatNeat suggests no copy of this group. Choose one yourself.",
    "Answer to the key A.",
)
LOOK_ALIKES_NOTHING_MARKED = Message(
    "tools.look_alikes.nothing_marked", "Not decided: every copy stays.", "Above the copies."
)
LOOK_ALIKES_KEPT_ALL = Message(
    "tools.look_alikes.kept_all", "Decided: every copy stays.", "Above the copies."
)
LOOK_ALIKES_MARKED = Message(
    "tools.look_alikes.marked",
    "Decided: keep {stay}, remove {n}. Nothing moves until you confirm.",
    "Above the copies: how many stay and go.",
    fields={"stay": "number", "n": "number"},
)
LOOK_ALIKES_ONE_LEFT = Message(
    "tools.look_alikes.one_left",
    "One copy is left, so there is nothing to compare here.",
    "Above the copies, after the others were removed.",
)
LOOK_ALIKES_KEEP_SUGGESTED = Message(
    "tools.look_alikes.keep_suggested", "Keep the suggested copy", "Button."
)
LOOK_ALIKES_KEEP_SUGGESTED_TIP = Message(
    "tools.look_alikes.keep_suggested_tip",
    "Keep the suggested copy, mark the others for removal and go to the next group. Copies you "
    "made in the Sound workshop stay. (A)",
    "Tooltip. The key stays A.",
)
LOOK_ALIKES_KEEP_ALL = Message("tools.look_alikes.keep_all", "Keep all copies", "Button.")
LOOK_ALIKES_KEEP_ALL_TIP = Message(
    "tools.look_alikes.keep_all_tip", "Every copy stays. The group counts as decided.", "Tooltip."
)
LOOK_ALIKES_UNDO_CHOICE = Message("tools.look_alikes.undo_choice", "Undo choice", "Button.")
LOOK_ALIKES_UNDO_CHOICE_TIP = Message(
    "tools.look_alikes.undo_choice_tip",
    "Take back your last choice. No file has moved. (U)",
    "Tooltip. The key stays U.",
)
LOOK_ALIKES_MORE_COPIES = Message(
    "tools.look_alikes.more_copies",
    "Show {n} more copy",
    "Button under the copies.",
    plural="Show {n} more copies",
    fields={"n": "number"},
)
LOOK_ALIKES_KEYS = Message(
    "tools.look_alikes.keys",
    "Keys: J next group, P previous, S next undecided. Left and right choose a copy, Space plays "
    "it, X switches at the same place. K keeps, R removes, A keeps the suggested copy, 1 to 9 keep "
    "that copy, U takes back a choice.",
    "Under the copies. The keys stay as they are.",
)
LOOK_ALIKES_KEY_NEXT = Message(
    "tools.look_alikes.key_next", "Look-alikes: the next group", "Help, what the key J does."
)
LOOK_ALIKES_KEY_PREVIOUS = Message(
    "tools.look_alikes.key_previous",
    "Look-alikes: the previous group",
    "Help, what the key P does.",
)
LOOK_ALIKES_KEY_UNDECIDED = Message(
    "tools.look_alikes.key_undecided",
    "Look-alikes: the next group without a decision",
    "Help, what the key S does.",
)
LOOK_ALIKES_KEY_LEFT = Message(
    "tools.look_alikes.key_left",
    "Look-alikes: the copy to the left",
    "Help, what the left arrow does.",
)
LOOK_ALIKES_KEY_RIGHT = Message(
    "tools.look_alikes.key_right",
    "Look-alikes: the copy to the right",
    "Help, what the right arrow does.",
)
LOOK_ALIKES_KEY_PLAY = Message(
    "tools.look_alikes.key_play",
    "Look-alikes: play or stop the chosen copy",
    "Help, what Space does.",
)
LOOK_ALIKES_KEY_SWITCH = Message(
    "tools.look_alikes.key_switch",
    "Look-alikes: play the next copy from the same place",
    "Help, what the key X does.",
)
LOOK_ALIKES_KEY_KEEP = Message(
    "tools.look_alikes.key_keep", "Look-alikes: keep the chosen copy", "Help, what the key K does."
)
LOOK_ALIKES_KEY_REMOVE = Message(
    "tools.look_alikes.key_remove",
    "Look-alikes: mark the chosen copy for removal",
    "Help, what the key R does.",
)
LOOK_ALIKES_KEY_SUGGESTED = Message(
    "tools.look_alikes.key_suggested",
    "Look-alikes: keep the suggested copy, mark the others and go on",
    "Help, what the key A does.",
)
LOOK_ALIKES_KEY_COPY = Message(
    "tools.look_alikes.key_copy",
    "Look-alikes: keep copy 1 to 9, mark the others and go on",
    "Help, what the keys 1 to 9 do.",
)
LOOK_ALIKES_KEY_UNDO = Message(
    "tools.look_alikes.key_undo",
    "Look-alikes: take back the last choice (Ctrl+Z does the same)",
    "Help, what the key U does.",
)
LOOK_ALIKES_COPY_TITLE = Message(
    "tools.look_alikes.copy_title",
    "Copy {number} · {format}",
    "Heading of a copy, for example: Copy 1 · FLAC.",
    fields={"number": "number", "format": "text"},
)
LOOK_ALIKES_SUGGESTED = Message(
    "tools.look_alikes.suggested", "Suggested", "Badge on the copy BeatNeat would keep."
)
LOOK_ALIKES_SUGGESTED_TIP = Message(
    "tools.look_alikes.suggested_tip",
    "BeatNeat would keep this copy. You decide.",
    "Tooltip of Suggested.",
)
LOOK_ALIKES_STAYS = Message(
    "tools.look_alikes.stays", "Stays", "Badge on a copy that is not marked for removal."
)
LOOK_ALIKES_GOES = Message(
    "tools.look_alikes.goes", "Goes", "Badge on a copy that is marked for removal."
)
LOOK_ALIKES_HELP_FACTS = Message(
    "tools.look_alikes.help_facts",
    "Stays and Goes show your choice. With Plex enabled, opening a group reads ratings "
    "and plays again.",
    "Help for the marks on copies with the same fingerprint.",
)
LOOK_ALIKES_HIGHER_RATE = Message(
    "tools.look_alikes.higher_rate",
    "Higher bit rate",
    "A property of the audio, independent of which copy stays.",
)
LOOK_ALIKES_MORE_TAGS = Message(
    "tools.look_alikes.more_tags",
    "More tags",
    "This copy has more of its title, artist and album filled.",
)
LOOK_ALIKES_BETTER = Message(
    "tools.look_alikes.better", "Better", "Badge beside the better value of a fact."
)
LOOK_ALIKES_IDENTIFIED = Message(
    "tools.look_alikes.identified",
    "Identified",
    "Name of a fact: the song an online service found for this copy.",
)
LOOK_ALIKES_CHECK_FACT = Message(
    "tools.look_alikes.check_fact",
    "Integrity check",
    "Name of a fact: what the integrity check found in this copy.",
)
LOOK_ALIKES_CHECK_PASSED = Message(
    "tools.look_alikes.check_passed",
    "Passed",
    "What the integrity check found in a copy.",
)
LOOK_ALIKES_CHECK_NOTED = Message(
    "tools.look_alikes.check_noted",
    "Passed with a note",
    "What the integrity check found in a copy.",
)
LOOK_ALIKES_CHECK_REPAIRABLE = Message(
    "tools.look_alikes.check_repairable",
    "Problem found, can be repaired",
    "What the integrity check found in a copy.",
)
LOOK_ALIKES_CHECK_PROBLEM = Message(
    "tools.look_alikes.check_problem",
    "Problem found, no damage",
    "What the integrity check found in a copy, for example a very low bit rate.",
)
LOOK_ALIKES_CHECK_DAMAGED = Message(
    "tools.look_alikes.check_damaged",
    "Failed: damaged",
    "What the integrity check found in a copy.",
)
LOOK_ALIKES_CHECK_OLD = Message(
    "tools.look_alikes.check_old",
    "Checked by an older version",
    "The saved answer of the integrity check is out of date.",
)
LOOK_ALIKES_CHECK_NEVER = Message(
    "tools.look_alikes.check_never",
    "Not checked",
    "The integrity check never read this copy.",
)
LOOK_ALIKES_RATE = Message(
    "tools.look_alikes.rate", "{rate} kbps", "Bit rate of a copy.", fields={"rate": "number"}
)
LOOK_ALIKES_SAMPLES = Message(
    "tools.look_alikes.samples", "{rate} kHz", "Sample rate of a copy.", fields={"rate": "number"}
)
LOOK_ALIKES_MONO = Message("tools.look_alikes.mono", "mono", "A copy with one channel.")
LOOK_ALIKES_CHANNELS = Message(
    "tools.look_alikes.channels",
    "{count} channels",
    "A copy with more than two channels.",
    fields={"count": "number"},
)
LOOK_ALIKES_HAS_COVER = Message(
    "tools.look_alikes.has_cover", "Yes", "The copy has an embedded cover."
)
LOOK_ALIKES_NO_COVER = Message(
    "tools.look_alikes.no_cover", "None", "The copy has no embedded cover."
)
LOOK_ALIKES_NO_TAGS = Message(
    "tools.look_alikes.no_tags", "None", "The copy has no title, artist or album tag."
)
LOOK_ALIKES_PLAY_TIP = Message(
    "tools.look_alikes.play_tip",
    "Play this copy in BeatNeat. The copy that plays now stops. (Space)",
    "Tooltip. The key stays Space.",
)
LOOK_ALIKES_PLAY_COPY = Message(
    "tools.look_alikes.play_copy",
    "Play copy {number}: {name}",
    "Screen reader name of Play on a copy.",
    fields={"number": "number", "name": "text"},
)
LOOK_ALIKES_STOP_COPY = Message(
    "tools.look_alikes.stop_copy",
    "Stop copy {number}: {name}",
    "Screen reader name of Stop on the copy that plays.",
    fields={"number": "number", "name": "text"},
)
LOOK_ALIKES_KEEP = Message(
    "tools.look_alikes.keep", "Keep", "One of two choices for a copy: Keep, Remove."
)
LOOK_ALIKES_KEEP_TIP = Message(
    "tools.look_alikes.keep_tip", "Keep this copy. (K)", "Tooltip. The key stays K."
)
LOOK_ALIKES_REMOVE_TIP = Message(
    "tools.look_alikes.remove_tip",
    "Mark this copy for removal. Nothing moves until you confirm. (R)",
    "Tooltip. The key stays R.",
)
LOOK_ALIKES_ONE_STAYS = Message(
    "tools.look_alikes.one_stays",
    "One copy always stays. Keep another copy first.",
    "Refusal when the last copy is marked for removal.",
)
LOOK_ALIKES_LOCKED = Message(
    "tools.look_alikes.locked",
    "This group is part of the removal that is running now. Choose again when it is done.",
    "Refusal at a choice.",
)
LOOK_ALIKES_NO_CHOICE = Message(
    "tools.look_alikes.no_choice", "There is no choice to take back.", "Refusal at Undo choice."
)
LOOK_ALIKES_NO_UNDECIDED = Message(
    "tools.look_alikes.no_undecided", "Every listed group is decided.", "After the key S."
)
LOOK_ALIKES_FACT_DECIDED = Message(
    "tools.look_alikes.fact_decided",
    "{done} of {total} decided",
    "Small line under the step Review.",
    fields={"done": "number", "total": "number"},
)
LOOK_ALIKES_SAFE = Message(
    "tools.look_alikes.safe", "Safe Mode is on, so no file can be moved.", "Why Remove is off."
)
LOOK_ALIKES_OPTIONS_CHANGED = Message(
    "tools.look_alikes.options_changed",
    "Nothing was moved: the recovery settings changed meanwhile. Press Remove again.",
    "Card when the settings changed while the question was open.",
)
LOOK_ALIKES_STILL_PAUSED = Message(
    "tools.look_alikes.still_paused",
    "Still paused, {n} group is left. Nothing more was moved.",
    "Grey card after No to the question that Continue asks.",
    plural="Still paused, {n} groups are left. Nothing more was moved.",
    fields={"n": "number"},
)
LOOK_ALIKES_BACK_CARD = Message(
    "tools.look_alikes.back_card",
    "{n} copy is back in its folder. Decide its group again.",
    "Card after Undo.",
    plural="{n} copies are back in their folders. Decide their groups again.",
    fields={"n": "number"},
)
LOOK_ALIKES_NOT_BACK_CARD = Message(
    "tools.look_alikes.not_back_card",
    "{n} copy did not come back:",
    "Red card after Undo. The file names follow, each with the reason.",
    plural="{n} copies did not come back:",
    fields={"n": "number"},
)
LOOK_ALIKES_NONE_BACK = Message(
    "tools.look_alikes.none_back",
    "Nothing was put back.",
    "Card after an Undo that was declined or could not start.",
)
LOOK_ALIKES_NOT_BACK = Message(
    "tools.look_alikes.not_back",
    "{name}: {why}",
    "On that card and in the question of Undo: a file that can't come back.",
    fields={"name": "text", "why": "text"},
)
LOOK_ALIKES_NOT_BACK_MORE = Message(
    "tools.look_alikes.not_back_more",
    "and {n} more file",
    "After the first files that did not come back.",
    plural="and {n} more files",
    fields={"n": "number"},
)
LOOK_ALIKES_PLAYLISTS_LEFT = Message(
    "tools.look_alikes.playlists_left",
    "{n} playlist stays as it is now, without this change:",
    "On the card after Undo and in its question. The song came back, its line in the playlist "
    "did not. The playlist names follow, each with the reason.",
    plural="{n} playlists stay as they are now, without this change:",
    fields={"n": "number"},
)
LOOK_ALIKES_PLAYLISTS_OWN_LINES = Message(
    "tools.look_alikes.playlists_own_lines",
    "{n} playlist was saved by another program meanwhile. BeatNeat changes only its own lines "
    "there. Activity can bring back the version before:",
    "On the card after Undo and in its question. The playlist names follow.",
    plural="{n} playlists were saved by another program meanwhile. BeatNeat changes only its own "
    "lines there. Activity can bring back the versions before:",
    fields={"n": "number"},
)
LOOK_ALIKES_PLAYLISTS_PLACED = Message(
    "tools.look_alikes.playlists_placed",
    "{n} playlist was changed by something else since. The song is back beside its former "
    "neighbor. Check its place:",
    "On the card after Undo and in its question. The playlist names follow.",
    plural="{n} playlists were changed by something else since. The songs are back beside their "
    "former neighbors. Check their places:",
    fields={"n": "number"},
)
LOOK_ALIKES_PLAYLIST_CHANGED = Message(
    "tools.look_alikes.playlist_changed",
    "it was changed by something else since. Check the song's path in your playlist editor",
    "Why a playlist stays as it is.",
)
LOOK_ALIKES_PLAYLIST_MISSING = Message(
    "tools.look_alikes.playlist_missing",
    "it is not in its place any more",
    "Why a playlist stays as it is.",
)
LOOK_ALIKES_PLAYLIST_CHECK = Message(
    "tools.look_alikes.playlist_check",
    "BeatNeat couldn't tell which entries to change. "
    "Open the playlist in your playlist editor and check {songs}",
    "After Undo leaves a playlist unchanged. The song paths include their folders.",
    fields={"songs": "text"},
)
LOOK_ALIKES_PLAYLIST_KEPT = Message(
    "tools.look_alikes.playlist_kept",
    "This playlist changed since BeatNeat updated it. "
    "It still plays the kept copy wherever it is listed. "
    "Open it in your playlist editor and check {songs}",
    "A duplicate was restored but an edited playlist still names the other copy.",
    fields={"songs": "text"},
)
LOOK_ALIKES_PLAYLIST_COPY_GONE = Message(
    "tools.look_alikes.playlist_copy_gone",
    "its saved copy is missing",
    "Why a playlist stays as it is.",
)
LOOK_ALIKES_PLAYLIST_OUT_OF_REACH = Message(
    "tools.look_alikes.playlist_out_of_reach",
    "its folder is not in the Library now",
    "Why a playlist stays as it is.",
)
LOOK_ALIKES_PLAYLISTS_WAIT = Message(
    "tools.look_alikes.playlists_wait",
    "{n} playlist with these songs can't be opened now:",
    "On the card after an Undo that changed nothing. The playlist names follow, each with the "
    "reason.",
    plural="{n} playlists with these songs can't be opened now:",
    fields={"n": "number"},
)
LOOK_ALIKES_PLAYLIST_BUSY = Message(
    "tools.look_alikes.playlist_busy",
    "another program may be using it",
    "Why a playlist can't be opened now.",
)
LOOK_ALIKES_PLAYLIST_READ_ONLY = Message(
    "tools.look_alikes.playlist_read_only",
    "it is read-only. Allow changes and try again",
    "Why a playlist can't be changed now.",
)
LOOK_ALIKES_PLAYLIST_AWAY = Message(
    "tools.look_alikes.playlist_away",
    "its library folder can't be reached now",
    "Why a playlist can't be opened now. The drive or network share is away.",
)
LOOK_ALIKES_PLAYLIST_UNFINISHED = Message(
    "tools.look_alikes.playlist_unfinished",
    "BeatNeat finishes an earlier change of it at its next start",
    "Why a playlist can't be changed now.",
)
LOOK_ALIKES_UNDO_LATER = Message(
    "tools.look_alikes.undo_later",
    "Undo works again after that.",
    "On the card after an Undo that changed nothing, after the playlists and their reasons.",
)
LOOK_ALIKES_CARRY_UNFINISHED = Message(
    "tools.look_alikes.carry_unfinished",
    "The copy you kept may still have ratings or tags of the restored one.",
    "A restore broke off before it took them back from the copy that was kept. On its "
    "row in Activity, and in the answer when the same song is restored again.",
)
LOOK_ALIKES_CARRY_STAYS = Message(
    "tools.look_alikes.carry_stays",
    "The ratings and plays given to the copies you kept could not be taken back. "
    "Activity says why.",
    "On the card after Undo.",
)
LOOK_ALIKES_RECOVERY_AWAY = Message(
    "tools.look_alikes.recovery_away",
    "the recovery folder can't be reached now",
    "Why a copy did not come back. Its drive or network share is away.",
)
LOOK_ALIKES_RECOVERY_GONE = Message(
    "tools.look_alikes.recovery_gone",
    "its copy in the recovery folder is missing",
    "Why a copy did not come back.",
)
LOOK_ALIKES_RUNNING = Message(
    "tools.look_alikes.running",
    "This page shows the removal that is running now. Look for the copies of the track "
    "when it is done.",
    "Card when a track is opened from Library during a removal.",
)
LOOK_ALIKES_PLAN_CANCEL_TIP = Message(
    "tools.look_alikes.plan_cancel_tip",
    "Stop here. Nothing was moved, and your choices are kept.",
    "Tooltip of Cancel while the marked copies are checked again.",
)
LOOK_ALIKES_READ_FAILED = Message(
    "tools.look_alikes.read_failed",
    "The changed groups could not be read again: {detail} Check again to see them.",
    "Card after a removal or Undo whose groups could not be read.",
    fields={"detail": "text"},
)
LOOK_ALIKES_WHY_PAUSED = Message(
    "tools.look_alikes.why_paused",
    "Continue or cancel what is paused first.",
    "Beside Remove while something is paused.",
)
LOOK_ALIKES_WHY_WAIT = Message(
    "tools.look_alikes.why_wait", "Wait until this is done.", "Beside Remove while the page works."
)
LOOK_ALIKES_NONE_MARKED = Message(
    "tools.look_alikes.none_marked", "Nothing is marked for removal", "Left in the bar."
)
LOOK_ALIKES_MARKED_BAR = Message(
    "tools.look_alikes.marked_bar",
    "{n} copy marked for removal",
    "Left in the bar.",
    plural="{n} copies marked for removal",
    fields={"n": "number"},
)
LOOK_ALIKES_KEEP_SURE = Message(
    "tools.look_alikes.keep_sure",
    "Keep suggested in {n} sure group",
    "Button.",
    plural="Keep suggested in {n} sure groups",
    fields={"n": "number"},
)
LOOK_ALIKES_KEEP_SURE_TIP = Message(
    "tools.look_alikes.keep_sure_tip",
    "Marks the other copies of the undecided groups that are sure. Nothing moves until you "
    "confirm.",
    "Tooltip.",
)
LOOK_ALIKES_SURE_MARKED = Message(
    "tools.look_alikes.sure_marked",
    "Marked {n} copy in sure groups. Look through Decided, then press Remove.",
    "Card after Keep suggested in sure groups.",
    plural="Marked {n} copies in sure groups. Look through Decided, then press Remove.",
    fields={"n": "number"},
)
LOOK_ALIKES_SURE_UNDO = Message("tools.look_alikes.sure_undo", "Take back", "Button on that card.")
LOOK_ALIKES_REMOVE = Message(
    "tools.look_alikes.remove", "Remove copies…", "Button, while nothing is marked."
)
LOOK_ALIKES_REMOVE_N = Message(
    "tools.look_alikes.remove_n",
    "Remove {n} copy…",
    "Button.",
    plural="Remove {n} copies…",
    fields={"n": "number"},
)
LOOK_ALIKES_WHY_CHECK = Message(
    "tools.look_alikes.why_check", "Check first to find the groups.", "Beside Remove, which is off."
)
LOOK_ALIKES_FINGERPRINT_FIRST = Message(
    "tools.look_alikes.fingerprint_first",
    "In Library, select the tracks and choose Fingerprint selected files. Then check again.",
    "Beside Remove when the check found no groups and some tracks need fingerprints.",
)
LOOK_ALIKES_NO_COPIES = Message(
    "tools.look_alikes.no_copies",
    "There are no copies to mark in this list.",
    "Beside Remove when this list has no groups.",
)
LOOK_ALIKES_WHY_MARK = Message(
    "tools.look_alikes.why_mark",
    "Mark the copies to remove first. BeatNeat marks none for you.",
    "Beside Remove, which is off.",
)
LOOK_ALIKES_WHY_READY = Message(
    "tools.look_alikes.why_ready",
    "The question names every copy that goes and the copy that stays.",
    "Beside Remove.",
)
LOOK_ALIKES_WHY_LIMIT = Message(
    "tools.look_alikes.why_limit",
    "One removal takes {limit} copies at most. The others stay marked for the next one.",
    "Beside Remove.",
    fields={"limit": "number"},
)
LOOK_ALIKES_PLANNING = Message(
    "tools.look_alikes.planning",
    "Checking the marked copies, and what goes along with them",
    "Running line after Remove. What goes along: ratings, plays and playlist places. "
    "Nothing has moved.",
)
LOOK_ALIKES_PLAN_FAILED = Message(
    "tools.look_alikes.plan_failed",
    "The removal could not be planned: {detail} Nothing was moved.",
    "Red card.",
    fields={"detail": "text"},
)
LOOK_ALIKES_REMOVE_FAILED = Message(
    "tools.look_alikes.remove_failed",
    "The removal could not start: {detail} No copy was moved now.",
    "Red card.",
    fields={"detail": "text"},
)
LOOK_ALIKES_ENDED_CARD = Message(
    "tools.look_alikes.ended_card",
    "Moved {n} copy, then the removal ended early: {detail}",
    "Red card after an error that belongs to no single file.",
    plural="Moved {n} copies, then the removal ended early: {detail}",
    fields={"n": "number", "detail": "text"},
)
LOOK_ALIKES_NOT_REACHED = Message(
    "tools.look_alikes.not_reached",
    "{n} group was not reached and stays marked.",
    "After a removal that was cancelled or stopped.",
    plural="{n} groups were not reached and stay marked.",
    fields={"n": "number"},
)
LOOK_ALIKES_KEPT_GONE = Message(
    "tools.look_alikes.kept_gone",
    "The copy to keep is not in its place any more, or it changed. This copy was not moved.",
    "After a removal: why a copy stayed. Checked right before each file moves.",
)
LOOK_ALIKES_NOT_MOVED = Message(
    "tools.look_alikes.not_moved",
    "Not moved: {detail}",
    "A group's line: why its copies are not marked for removal any more.",
    fields={"detail": "text"},
)
LOOK_ALIKES_UNSURE = Message(
    "tools.look_alikes.unsure",
    "BeatNeat can't tell whether {name} was moved. Look in Activity.",
    "On a card and on a group's line, after an error during the move of this file.",
    fields={"name": "text"},
)
LOOK_ALIKES_DECIDE_AGAIN = Message(
    "tools.look_alikes.decide_again",
    "A copy changed, so decide again.",
    "A group's line: why its copies are not marked for removal any more.",
)
LOOK_ALIKES_DISCARDED = Message(
    "tools.look_alikes.discarded",
    "Cancelled. The copies moved before the pause stay moved. Activity lists them.",
    "Grey card after Cancel of a paused removal.",
)
LOOK_ALIKES_PLAN_STOPPED = Message(
    "tools.look_alikes.plan_stopped",
    "Cancelled. Nothing was moved. Your choices are kept.",
    "Card after Cancel before the removal started.",
)
LOOK_ALIKES_NOTHING_LEFT = Message(
    "tools.look_alikes.nothing_left",
    "Nothing was moved: every marked group changed after the check. Decide them again.",
    "Card after Remove.",
)
LOOK_ALIKES_CONFIRM_TITLE = Message(
    "tools.look_alikes.confirm_title",
    "Remove {n} copy",
    "Title and button of the question.",
    plural="Remove {n} copies",
    fields={"n": "number"},
)
LOOK_ALIKES_CONFIRM_ALL = Message(
    "tools.look_alikes.confirm_all",
    "{n} copy goes to {place}. The copy you keep stays where it is.",
    "First line of the question.",
    plural="{n} copies go to {place}. The copies you keep stay where they are.",
    fields={"n": "number", "place": "text"},
)
LOOK_ALIKES_CONFIRM_BOTH = Message(
    "tools.look_alikes.confirm_both",
    "Copies on this computer go to {first}, copies on the network to {second}. The copies you "
    "keep stay where they are.",
    "First line of the question, when the copies go to two places.",
    fields={"first": "text", "second": "text"},
)
LOOK_ALIKES_PLACE_RECOVERY = Message(
    "tools.look_alikes.place_recovery",
    "the recovery folder",
    "In: 4 copies go to the recovery folder.",
)
LOOK_ALIKES_PLACE_BIN = Message(
    "tools.look_alikes.place_bin",
    "the Windows Recycle Bin",
    "In: 4 copies go to the Windows Recycle Bin.",
)
LOOK_ALIKES_CONFIRM_ITEM = Message(
    "tools.look_alikes.confirm_item",
    "Copy that goes",
    "Heading of the first column of the question.",
)
LOOK_ALIKES_CONFIRM_KEPT = Message(
    "tools.look_alikes.confirm_kept",
    "Stays: {name}",
    "In the question, beside a copy that goes: the copy of its group that stays.",
    fields={"name": "text"},
)
LOOK_ALIKES_CONFIRM_LEFT = Message(
    "tools.look_alikes.confirm_left",
    "Left out, {n} group: {why}",
    "In the question. The reason follows.",
    plural="Left out, {n} groups: {why}",
    fields={"n": "number", "why": "text"},
)
LOOK_ALIKES_CONFIRM_WAITING = Message(
    "tools.look_alikes.confirm_waiting",
    "{n} group waits for the next removal and stays marked.",
    "In the question.",
    plural="{n} groups wait for the next removal and stay marked.",
    fields={"n": "number"},
)
LOOK_ALIKES_STAYS_DAMAGED = Message(
    "tools.look_alikes.stays_damaged",
    "The copy that stays failed the integrity check. File: {name}",
    "First lines of the question. A person chose to keep a damaged copy.",
    fields={"name": "text"},
)
LOOK_ALIKES_STAYS_DAMAGED_MORE = Message(
    "tools.look_alikes.stays_damaged_more",
    "The copy that stays failed the integrity check in {n} more group.",
    "In the question, after the first files.",
    plural="The copy that stays failed the integrity check in {n} more groups.",
    fields={"n": "number"},
)
LOOK_ALIKES_RATING_TAG = Message(
    "tools.look_alikes.rating_tag",
    "Rating and plays in the file",
    "In the question: tags of the copy that stays that will change.",
)
LOOK_ALIKES_LOST = Message(
    "tools.look_alikes.lost",
    "Lost with {name}: {what}.",
    "In the question: what a removed copy has and the copy that stays does not get.",
    fields={"name": "text", "what": "text"},
)
LOOK_ALIKES_LOST_MORE = Message(
    "tools.look_alikes.lost_more",
    "{n} more copy loses something too.",
    "In the question, after the first files that lose a rating, plays or tags.",
    plural="{n} more copies lose something too.",
    fields={"n": "number"},
)
LOOK_ALIKES_LOST_RATING = Message(
    "tools.look_alikes.lost_rating",
    "its rating in Plex ({stars})",
    "In: Lost with Song.mp3: its rating in Plex (4 stars).",
    fields={"stars": "text"},
)
LOOK_ALIKES_LOST_PLAYS = Message(
    "tools.look_alikes.lost_plays",
    "{n} play in Plex",
    "In: Lost with Song.mp3: 3 plays in Plex.",
    plural="{n} plays in Plex",
    fields={"n": "number"},
)
LOOK_ALIKES_LOST_SKIPS = Message(
    "tools.look_alikes.lost_skips",
    "{n} skip in Plex",
    "In: Lost with Song.mp3: 3 skips in Plex.",
    plural="{n} skips in Plex",
    fields={"n": "number"},
)
LOOK_ALIKES_LOST_TAGS = Message(
    "tools.look_alikes.lost_tags",
    "in Plex {names}",
    "In: Lost with Song.mp3: in Plex Road Trip, Party. The names are collections and labels.",
    fields={"names": "text"},
)
LOOK_ALIKES_LOST_TAG = Message(
    "tools.look_alikes.lost_tag",
    "the rating and plays in the file itself",
    "In: Lost with Song.mp3: the rating and plays in the file itself.",
)
LOOK_ALIKES_LOST_UNREAD = Message(
    "tools.look_alikes.lost_unread",
    "its rating and plays, which can't be read now",
    "In: Lost with Song.mp3: its rating and plays, which can't be read now.",
)
LOOK_ALIKES_LOST_NO_PLEX = Message(
    "tools.look_alikes.lost_no_plex",
    "what Plex has for it, because the copy that stays is not in Plex",
    "In: Lost with Song.mp3: what Plex has for it, because the copy that stays is not in Plex.",
)
LOOK_ALIKES_LOST_OFF = Message(
    "tools.look_alikes.lost_off",
    "Ratings, plays and labels of the copies that go are lost: Settings does not pass them on.",
    "In the question.",
)
LOOK_ALIKES_LOST_PLEX_OFF = Message(
    "tools.look_alikes.lost_plex_off",
    "Plex is off in Settings. Ratings, plays and playlist places that Plex has for the "
    "copies that go are not passed on.",
    "In the question.",
)
LOOK_ALIKES_LOST_FILES = Message(
    "tools.look_alikes.lost_files",
    "Playlist files are not changed (Settings). A line that names a copy that goes will "
    "lead nowhere.",
    "In the question.",
)
LOOK_ALIKES_UNDO_PLAYLISTS = Message(
    "tools.look_alikes.undo_playlists",
    "The places in Plex playlists stay with the copy you keep, also after Undo.",
    "In the question.",
)
LOOK_ALIKES_HELD_CARD = Message(
    "tools.look_alikes.held_card",
    "{n} group was left out and stays marked. Its line says why.",
    "On the card after a removal.",
    plural="{n} groups were left out and stay marked. Their lines say why.",
    fields={"n": "number"},
)
LOOK_ALIKES_NOTHING_HELD = Message(
    "tools.look_alikes.nothing_held",
    "Nothing was moved: {why}. Your marks are kept.",
    "Red card after Remove.",
    fields={"why": "text"},
)
LOOK_ALIKES_PAUSE_LOST = Message(
    "tools.look_alikes.pause_lost",
    "The paused removal can't go on after the update. The groups left were not touched. "
    "Check again to remove their copies.",
    "Card after Continue, when an older version saved the pause.",
)
LOOK_ALIKES_CARRY_FAILED = Message(
    "tools.look_alikes.carry_failed",
    "its rating and plays could not be passed on, so the copy stays",
    "Why a copy was not moved.",
)
LOOK_ALIKES_WENT_ALONG = Message(
    "tools.look_alikes.went_along",
    "{n} file beside them went along.",
    "On the card after a removal: lyrics or other files that belonged only to these copies.",
    plural="{n} files beside them went along.",
    fields={"n": "number"},
)
LOOK_ALIKES_BESIDE_STAYED = Message(
    "tools.look_alikes.beside_stayed",
    "{n} file beside them could not be moved. Activity says why.",
    "On the card after a removal.",
    plural="{n} files beside them could not be moved. Activity says why.",
    fields={"n": "number"},
)
LOOK_ALIKES_LEFT_GROUP = Message(
    "tools.look_alikes.left_group",
    "the copies no longer share a fingerprint",
    "Why a group was left out.",
)
LOOK_ALIKES_LEFT_COPY = Message(
    "tools.look_alikes.left_copy", "a copy changed after the check", "Why a group was left out."
)
LOOK_ALIKES_LEFT_KEEP = Message(
    "tools.look_alikes.left_keep",
    "the copy to keep changed after the check",
    "Why a group was left out.",
)
LOOK_ALIKES_LEFT_SAME = Message(
    "tools.look_alikes.left_same", "two names open the same file", "Why a group was left out."
)
LOOK_ALIKES_LEFT_NOTE = Message(
    "tools.look_alikes.left_note",
    "Left out: {why}.",
    "On a group that was left out of a removal.",
    fields={"why": "text"},
)
LOOK_ALIKES_STEP_CHECK = Message(
    "tools.look_alikes.step_check",
    "Check that each copy and the copy you keep are still the files shown here.",
    "Step in the question.",
)
LOOK_ALIKES_STEP_RECOVERY = Message(
    "tools.look_alikes.step_recovery",
    "Copy the file to the recovery folder and verify the copy before the file leaves its folder.",
    "Step in the question.",
)
LOOK_ALIKES_STEP_BIN = Message(
    "tools.look_alikes.step_bin",
    "Move the file to the Windows Recycle Bin.",
    "Step in the question.",
)
LOOK_ALIKES_STEP_PLEX = Message(
    "tools.look_alikes.step_plex",
    "Give the copy that stays the listed ratings, plays and playlist places.",
    "Step in the question.",
)
LOOK_ALIKES_STEP_RECORD = Message(
    "tools.look_alikes.step_record", "Record each removal in Activity.", "Step in the question."
)
LOOK_ALIKES_UNDO_RECOVERY = Message(
    "tools.look_alikes.undo_recovery",
    "Undo puts the copies back in their folders. It is on this page and in Activity.",
    "In the question.",
)
LOOK_ALIKES_UNDO_BIN = Message(
    "tools.look_alikes.undo_bin",
    "Copies in the Windows Recycle Bin can only be restored there. Undo does not bring them back.",
    "In the question.",
)
LOOK_ALIKES_BYTES_RUN = Message(
    "tools.look_alikes.bytes_run",
    "Comparing the bytes of this group",
    "Running line of Check the bytes match.",
)
LOOK_ALIKES_BYTES_SAME = Message(
    "tools.look_alikes.bytes_same",
    "Files with the same bytes: {n}.",
    "After Check the bytes match, on one group.",
    fields={"n": "number"},
)
LOOK_ALIKES_BYTES_NONE = Message(
    "tools.look_alikes.bytes_none",
    "No two of the files read have the same bytes.",
    "After Check the bytes match, on one group.",
)
LOOK_ALIKES_BYTES_FEW = Message(
    "tools.look_alikes.bytes_few",
    "The bytes could not be compared.",
    "After Check the bytes match: fewer than two files could be read.",
)
LOOK_ALIKES_BYTES_CANCELLED = Message(
    "tools.look_alikes.bytes_cancelled",
    "Cancelled, so there is no answer yet.",
    "After Check the bytes match was cancelled.",
)
LOOK_ALIKES_BYTES_READ = Message(
    "tools.look_alikes.bytes_read",
    "Read {done} of {total} files.",
    "After Check the bytes match, on one group.",
    fields={"done": "number", "total": "number"},
)
LOOK_ALIKES_BYTES_LEFT = Message(
    "tools.look_alikes.bytes_left",
    "Not read: {reasons}.",
    "After Check the bytes match. A dot stands between the reasons.",
    fields={"reasons": "text"},
)
LOOK_ALIKES_BYTES_GONE = Message(
    "tools.look_alikes.bytes_gone",
    "{n} could not be opened",
    "Why files were not read.",
    plural="{n} could not be opened",
    fields={"n": "number"},
)
LOOK_ALIKES_BYTES_DIFFER = Message(
    "tools.look_alikes.bytes_differ",
    "Its bytes differ from the other files read",
    "On a copy, after Check the bytes match.",
)
LOOK_ALIKES_BYTES_UNREAD = Message(
    "tools.look_alikes.bytes_unread", "Not read", "On a copy, after Check the bytes match."
)
LOOK_ALIKES_REMOVED_CARD = Message(
    "tools.look_alikes.removed_card",
    "Moved {n} copy to {place}. The copies you kept stay where they are.",
    "Card after a removal.",
    plural="Moved {n} copies to {place}. The copies you kept stay where they are.",
    fields={"n": "number", "place": "text"},
)
LOOK_ALIKES_REMOVED_BOTH = Message(
    "tools.look_alikes.removed_both",
    "Moved {n} copy to the recovery folder and the Windows Recycle Bin. The copies you "
    "kept stay where they are.",
    "Card after a removal.",
    plural="Moved {n} copies to the recovery folder and the Windows Recycle Bin. The copies you "
    "kept stay where they are.",
    fields={"n": "number"},
)
LOOK_ALIKES_LEFT_CARD = Message(
    "tools.look_alikes.left_card",
    "Left out {n} group that changed after the check. Decide it again.",
    "On the card after a removal.",
    plural="Left out {n} groups that changed after the check. Decide them again.",
    fields={"n": "number"},
)
LOOK_ALIKES_STOPPED_CARD = Message(
    "tools.look_alikes.stopped_card",
    "Moved {n} copy. {name} was not moved: {detail}",
    "Red card after a removal, when one file could not be moved.",
    plural="Moved {n} copies. {name} was not moved: {detail}",
    fields={"n": "number", "name": "text", "detail": "text"},
)
LOOK_ALIKES_PAUSED_CARD = Message(
    "tools.look_alikes.paused_card",
    "Paused after {n} copy. Continue shows the groups that are left and asks again.",
    "Card after Pause.",
    plural="Paused after {n} copies. Continue shows the groups that are left and asks again.",
    fields={"n": "number"},
)
LOOK_ALIKES_CANCELLED_CARD = Message(
    "tools.look_alikes.cancelled_card",
    "Cancelled after {n} copy. What was moved stays moved.",
    "Card after Cancel.",
    plural="Cancelled after {n} copies. What was moved stays moved.",
    fields={"n": "number"},
)
LOOK_ALIKES_PUT_BACK = Message(
    "tools.look_alikes.put_back",
    "Put {n} copy back…",
    "Undo button.",
    plural="Put {n} copies back…",
    fields={"n": "number"},
)
LOOK_ALIKES_PUT_BACK_TIP = Message(
    "tools.look_alikes.put_back_tip",
    "Put back the copies of your last removal from the recovery folder. BeatNeat asks first.",
    "Tooltip of the button that undoes the last removal.",
)
LOOK_ALIKES_ACTIVITY = Message(
    "tools.look_alikes.activity", "View in Activity", "Button on the card after a removal."
)

# Integrity check ---------------------------------------------------------------------------------

INTEGRITY_CHECK_NAME = Message(
    "tools.integrity_check.name",
    "Integrity check",
    "Integrity check, name of the tool.",
)
INTEGRITY_CHECK_SUBTITLE = Message(
    "tools.integrity_check.subtitle",
    "Check the beginning and end of files. Use Full decode check to check the sound throughout.",
    "Integrity check, what the tool does, under its name.",
)
INTEGRITY_CHECK_JOB = Message(
    "tools.integrity_check.job",
    "Checking files for damage",
    "Integrity check, name of the running check.",
)
INTEGRITY_CHECK_ABOUT = Message(
    "tools.integrity_check.about",
    "The check reads parts of each file and saves what it finds. No file changes. A file "
    "that changed since the last scan waits for the next scan.",
    "Integrity check, under the headline.",
)
INTEGRITY_CHECK_COVERAGE = Message(
    "tools.integrity_check.coverage",
    "{checked} of {n} track was checked",
    "Integrity check, first line: how much of the library was checked.",
    plural="{checked} of {n} tracks were checked",
    fields={"n": "number", "checked": "number"},
)
INTEGRITY_CHECK_COVERAGE_OLDER = Message(
    "tools.integrity_check.coverage_older",
    "{n} by an older version",
    "Integrity check, part of the first line: how many of the checked tracks.",
    plural="{n} by an older version",
    fields={"n": "number"},
)
INTEGRITY_CHECK_COVERAGE_FAILED = Message(
    "tools.integrity_check.coverage_failed",
    "The counts could not be read: {error}",
    "Integrity check, in place of the first line.",
    fields={"error": "text"},
)
INTEGRITY_CHECK_COUNTING = Message(
    "tools.integrity_check.counting",
    "Counting the tracks…",
    "Integrity check, in place of the first line while it is read.",
)
INTEGRITY_CHECK_SCOPE = Message(
    "tools.integrity_check.scope",
    "Files to check",
    "Integrity check, name of the cards that choose the files.",
)
INTEGRITY_CHECK_SELECTED = Message(
    "tools.integrity_check.selected",
    "Selected in Library",
    "Integrity check, card.",
)
INTEGRITY_CHECK_SELECTED_NOTE = Message(
    "tools.integrity_check.selected_note",
    "The tracks you selected before opening the tool.",
    "Integrity check, note on a card.",
)
INTEGRITY_CHECK_OUTDATED = Message(
    "tools.integrity_check.outdated",
    "Checked by an older version",
    "Integrity check, card.",
)
INTEGRITY_CHECK_OUTDATED_NOTE = Message(
    "tools.integrity_check.outdated_note",
    "Library says “check again” for them. Today's check judges some files differently.",
    "Integrity check, note on a card.",
)
INTEGRITY_CHECK_NEVER = Message(
    "tools.integrity_check.never",
    "Never checked",
    "Integrity check, card, and the earlier verdict of a file.",
)
INTEGRITY_CHECK_NEVER_NOTE = Message(
    "tools.integrity_check.never_note",
    "Tracks without a verdict, such as new ones.",
    "Integrity check, note on a card.",
)
INTEGRITY_CHECK_PLACE = Message(
    "tools.integrity_check.place",
    "An album or a folder",
    "Integrity check, card.",
)
INTEGRITY_CHECK_PLACE_NOTE = Message(
    "tools.integrity_check.place_note",
    "Every track in the folder you choose, and in its subfolders.",
    "Integrity check, note on a card.",
)
INTEGRITY_CHECK_FOLDER = Message(
    "tools.integrity_check.folder",
    "Folder",
    "Integrity check, box for a folder.",
)
INTEGRITY_CHECK_FOLDER_HINT = Message(
    "tools.integrity_check.folder_hint",
    "The whole library",
    "Integrity check, placeholder in the empty box for a folder.",
)
INTEGRITY_CHECK_FOLDER_TIP = Message(
    "tools.integrity_check.folder_tip",
    "Leave it empty to check the whole library.",
    "Integrity check, tooltip of the box for a folder.",
)
INTEGRITY_CHECK_CHECK_FILES = Message(
    "tools.integrity_check.check_files",
    "Check {n} file",
    "Integrity check, button.",
    plural="Check {n} files",
    fields={"n": "number"},
)
INTEGRITY_CHECK_READY = Message(
    "tools.integrity_check.ready",
    "{n} file to check",
    "Integrity check, headline before a check.",
    plural="{n} files to check",
    fields={"n": "number"},
)
INTEGRITY_CHECK_SELECT_FIRST = Message(
    "tools.integrity_check.select_first",
    "Select tracks in Library first, or choose another card.",
    "Integrity check, why Check is off.",
)
INTEGRITY_CHECK_ALL_CURRENT = Message(
    "tools.integrity_check.all_current",
    "No track waits for a check with today's version.",
    "Integrity check, why Check is off.",
)
INTEGRITY_CHECK_NONE_NEW = Message(
    "tools.integrity_check.none_new",
    "Every track was checked.",
    "Integrity check, why Check is off.",
)
INTEGRITY_CHECK_FOLDER_WHOLE = Message(
    "tools.integrity_check.folder_whole",
    "Enter the whole path of the folder, such as C:\\Music.",
    "Integrity check, why Check is off.",
)
INTEGRITY_CHECK_FOLDER_EMPTY = Message(
    "tools.integrity_check.folder_empty",
    "No track of the library is in this folder.",
    "Integrity check, why Check is off.",
)
INTEGRITY_CHECK_ON_SERVER = Message(
    "tools.integrity_check.on_server",
    "The check runs on the background server and goes on when you close this window.",
    "Integrity check, under the running step.",
)
INTEGRITY_CHECK_BEGIN = Message(
    "tools.integrity_check.begin",
    "Checking {n} file with today's version of the integrity check.",
    "Integrity check, running line.",
    plural="Checking {n} files with today's version of the integrity check.",
    fields={"n": "number"},
)
INTEGRITY_CHECK_LOOK = Message(
    "tools.integrity_check.look",
    "Needs a look",
    "Integrity check, filter chip with a count.",
)
INTEGRITY_CHECK_PASSED = Message(
    "tools.integrity_check.passed",
    "Passes",
    "Integrity check, filter chip with a count, and a verdict.",
)
INTEGRITY_CHECK_DAMAGED = Message(
    "tools.integrity_check.damaged",
    "Damaged",
    "Integrity check, filter chip with a count, and a verdict.",
)
INTEGRITY_CHECK_SKIPPED = Message(
    "tools.integrity_check.skipped",
    "Couldn't check",
    "Integrity check, filter chip with a count.",
)
INTEGRITY_CHECK_ALL = Message(
    "tools.integrity_check.all",
    "Everything",
    "Integrity check, filter chip with a count.",
)
INTEGRITY_CHECK_REPAIRABLE = Message(
    "tools.integrity_check.repairable",
    "Can be repaired",
    "Integrity check, verdict.",
)
INTEGRITY_CHECK_ATTENTION = Message(
    "tools.integrity_check.attention",
    "Worth a look",
    "Integrity check, verdict.",
)
INTEGRITY_CHECK_UNSURE = Message(
    "tools.integrity_check.unsure",
    "No clear result",
    "Integrity check, verdict: the check could not judge the file.",
)
INTEGRITY_CHECK_OLDER = Message(
    "tools.integrity_check.older",
    "Older version",
    "Integrity check, earlier verdict that is no longer known.",
)
INTEGRITY_CHECK_UNKNOWN = Message(
    "tools.integrity_check.unknown",
    "Not known",
    "Integrity check, earlier verdict.",
)
INTEGRITY_CHECK_NOT_CHECKED = Message(
    "tools.integrity_check.not_checked",
    "Not checked",
    "Integrity check, today's verdict of a file that was left out.",
)
INTEGRITY_CHECK_FILE = Message(
    "tools.integrity_check.file",
    "File",
    "Integrity check, column.",
)
INTEGRITY_CHECK_EARLIER = Message(
    "tools.integrity_check.earlier",
    "Earlier",
    "Integrity check, column, and a fact in the detail pane.",
)
INTEGRITY_CHECK_TODAY = Message(
    "tools.integrity_check.today",
    "Today",
    "Integrity check, column, and a fact in the detail pane.",
)
INTEGRITY_CHECK_TABLE = Message(
    "tools.integrity_check.table",
    "Checked files",
    "Integrity check, name of the table, for screen readers.",
)
INTEGRITY_CHECK_CLEAN = Message(
    "tools.integrity_check.clean",
    "Nothing wrong was found in this file.",
    "Integrity check, detail pane.",
)
INTEGRITY_CHECK_EARLIER_FOUND = Message(
    "tools.integrity_check.earlier_found",
    "Found by an older version: {findings}",
    "Integrity check, detail pane. The findings are sentences.",
    fields={"findings": "text"},
)
INTEGRITY_CHECK_REPAIR_NOTE = Message(
    "tools.integrity_check.repair_note",
    "Repair files shows what a repair would change.",
    "Integrity check, detail pane. Repair files is a tool.",
)
INTEGRITY_CHECK_CHANGED = Message(
    "tools.integrity_check.changed",
    "The file changed since the last scan. Scan it, then check again.",
    "Integrity check, why a file was not checked.",
)
INTEGRITY_CHECK_UNREACHABLE = Message(
    "tools.integrity_check.unreachable",
    "Its drive or network share did not answer. Check again when it is back.",
    "Integrity check, why a file was not checked.",
)
INTEGRITY_CHECK_MISSING = Message(
    "tools.integrity_check.missing",
    "The file was not there. Scan its folder again.",
    "Integrity check, why a file was not checked.",
)
INTEGRITY_CHECK_UNREADABLE = Message(
    "tools.integrity_check.unreadable",
    "The file could not be read. Another program may have it open, or its drive may be failing.",
    "Integrity check, why a file was not checked.",
)
INTEGRITY_CHECK_NOT_IN_LIBRARY = Message(
    "tools.integrity_check.not_in_library",
    "The library doesn't list this file now. It may be hidden, moved or deleted. Scan its "
    "folder again.",
    "Integrity check, why a file was not checked.",
)
INTEGRITY_CHECK_FAILED = Message(
    "tools.integrity_check.failed",
    "The check of this file ended with an error.",
    "Integrity check, why a file was not checked.",
)
INTEGRITY_CHECK_SKIPPED_MORE = Message(
    "tools.integrity_check.skipped_more",
    "Lists {shown} of {n} file that could not be checked.",
    "Integrity check, below the list.",
    plural="Lists {shown} of {n} files that could not be checked.",
    fields={"n": "number", "shown": "number"},
)
INTEGRITY_CHECK_FOUND = Message(
    "tools.integrity_check.found",
    "{n} file needs a look",
    "Integrity check, headline after a check.",
    plural="{n} files need a look",
    fields={"n": "number"},
)
INTEGRITY_CHECK_NO_DAMAGE = Message(
    "tools.integrity_check.no_damage",
    "No damage found",
    "Integrity check, headline after a check.",
)
INTEGRITY_CHECK_NO_DAMAGE_IN = Message(
    "tools.integrity_check.no_damage_in",
    "No damage in the {n} file checked",
    "Integrity check, headline after a check that did not reach or read every file.",
    plural="No damage in the {n} files checked",
    fields={"n": "number"},
)
INTEGRITY_CHECK_NONE_CHECKED = Message(
    "tools.integrity_check.none_checked",
    "No file was checked",
    "Integrity check, headline after a check.",
)
INTEGRITY_CHECK_DONE = Message(
    "tools.integrity_check.done",
    "Checked {n} file. No file changed.",
    "Integrity check, result card.",
    plural="Checked {n} files. No file changed.",
    fields={"n": "number"},
)
INTEGRITY_CHECK_DONE_SKIPPED = Message(
    "tools.integrity_check.done_skipped",
    "{n} file could not be checked.",
    "Integrity check, end of the result card.",
    plural="{n} files could not be checked.",
    fields={"n": "number"},
)
INTEGRITY_CHECK_NOT_REACHED = Message(
    "tools.integrity_check.not_reached",
    "{n} file was not reached.",
    "Integrity check, end of the result card: the check stopped before these files.",
    plural="{n} files were not reached.",
    fields={"n": "number"},
)
INTEGRITY_CHECK_LOST = Message(
    "tools.integrity_check.lost",
    "The background server does not answer. The check may go on there. Look in Activity.",
    "Integrity check, red result card. Activity is a page.",
)
INTEGRITY_CHECK_CANCELLED = Message(
    "tools.integrity_check.cancelled",
    "Cancelled after {n} file. Its verdict is saved, and no file changed.",
    "Integrity check, result card.",
    plural="Cancelled after {n} files. Their verdicts are saved, and no file changed.",
    fields={"n": "number"},
)
INTEGRITY_CHECK_RESULTS_FAILED = Message(
    "tools.integrity_check.results_failed",
    "The results could not be read: {error}",
    "Integrity check, red result card.",
    fields={"error": "text"},
)
INTEGRITY_CHECK_OPEN_REPAIR = Message(
    "tools.integrity_check.open_repair",
    "Repair these files",
    "Integrity check, button. Repair files is a tool.",
)
INTEGRITY_CHECK_LEFT = Message(
    "tools.integrity_check.left",
    "The check goes on while you use other pages.",
    "Integrity check, under the running step.",
)

# Changed files -----------------------------------------------------------------------------------

CHANGED_FILES_WHAT = Message(
    "tools.changed_files.what",
    "Contents that changed with the same size and date",
    "Files that changed by themselves, the line below the title.",
)
CHANGED_FILES_RECORDS = Message(
    "tools.changed_files.records",
    "Records for {done} of {n} file",
    "Files that changed by themselves, card above the check: how many files have an earlier "
    "record. {done} is a formatted number.",
    plural="Records for {done} of {n} files",
    fields={"n": "number", "done": "text"},
)
CHANGED_FILES_RECORDS_LATEST = Message(
    "tools.changed_files.records_latest",
    "Latest record {when} · manifest checks and Duplicates count too",
    "Files that changed by themselves, under the number of records. Manifest check and "
    "Duplicates are parts of BeatNeat.",
    fields={"when": "text"},
)
CHANGED_FILES_RECORDS_BAR = Message(
    "tools.changed_files.records_bar",
    "Files with a record",
    "Files that changed by themselves, spoken name of the bar that shows which part of the files"
    " has a record.",
)
CHANGED_FILES_WHICH = Message(
    "tools.changed_files.which",
    "Which files",
    "Files that changed by themselves, name of the drop-down with the whole Library and each "
    "saved folder.",
)
CHANGED_FILES_LIBRARY = Message(
    "tools.changed_files.library",
    "The whole library",
    "Files that changed by themselves, choice of the drop-down Which files.",
)
CHANGED_FILES_NO_LIMIT = Message(
    "tools.changed_files.no_limit",
    "No limit",
    "Files that changed by themselves, Pause after, a number of hours: the check runs to its end.",
)
CHANGED_FILES_WITH = Message(
    "tools.changed_files.with_record",
    "{n} file has a record",
    "Files that changed by themselves, tile above the check.",
    plural="{n} files have a record",
    fields={"n": "number"},
)
CHANGED_FILES_WITH_NOTE = Message(
    "tools.changed_files.with_record_note",
    "Compared with it",
    "Files that changed by themselves, tile, what the check does with files that have a record.",
)
CHANGED_FILES_WITHOUT = Message(
    "tools.changed_files.without_record",
    "{n} file has none yet",
    "Files that changed by themselves, tile above the check: files without an earlier record.",
    plural="{n} files have none yet",
    fields={"n": "number"},
)
CHANGED_FILES_WITHOUT_NOTE = Message(
    "tools.changed_files.without_record_note",
    "Recorded for next time",
    "Files that changed by themselves, tile, what the check does with files that have no record.",
)
CHANGED_FILES_CHECK = Message(
    "tools.changed_files.check",
    "Check {n} file",
    "Files that changed by themselves, the button that starts the check.",
    plural="Check {n} files",
    fields={"n": "number"},
)
CHANGED_FILES_CHECK_TIP = Message(
    "tools.changed_files.check_tip",
    "Read every file, compare it with its record and record the files that have none. Earlier "
    "records stay.",
    "Files that changed by themselves, tip of the button that starts the check.",
)
CHANGED_FILES_SIZE = Message(
    "tools.changed_files.size",
    "{size} · {time} · your music is only read",
    "Files that changed by themselves, beside the check button: how much is read and about how "
    "long that takes.",
    fields={"size": "text", "time": "text"},
)
CHANGED_FILES_RESULT_NOTE = Message(
    "tools.changed_files.result_note",
    "{checked} · {records}",
    "Files that changed by themselves, below the result: when the files were checked, and how "
    "many have a record.",
    fields={"checked": "text", "records": "text"},
)
CHANGED_FILES_ACTION = Message(
    "tools.changed_files.action",
    "check files for changes",
    "Files that changed by themselves, In: To check files for changes, BeatNeat ...",
)
CHANGED_FILES_ACTION_USE = Message(
    "tools.changed_files.action_use",
    "use the present files from now on",
    "Files that changed by themselves, In: To use the present files from now on, BeatNeat ...",
)
CHANGED_FILES_ACTION_UNDO = Message(
    "tools.changed_files.action_undo",
    "bring earlier records back",
    "Files that changed by themselves, In: To bring earlier records back, BeatNeat ...",
)
CHANGED_FILES_LOOK = Message(
    "tools.changed_files.look",
    "Needs a look",
    "Files that changed by themselves, filter chip with a count.",
)
CHANGED_FILES_LOOK_TIP = Message(
    "tools.changed_files.look_tip",
    "The file is missing, or its contents or sound differ from the record and no save explains it.",
    "Files that changed by themselves, tip of the chip Needs a look.",
)
CHANGED_FILES_SAVED_TIP = Message(
    "tools.changed_files.saved_tip",
    "Saved after the record was made. The sound still matches, BeatNeat saved the file, or you "
    "use it from now on.",
    "Files that changed by themselves, tip of the chip Saved since then.",
)
CHANGED_FILES_UNHEARD = Message(
    "tools.changed_files.unheard",
    "Sound not compared",
    "Files that changed by themselves, filter chip with a count: files that were saved since "
    "their record, and the record has no sound to compare with.",
)
CHANGED_FILES_UNHEARD_TIP = Message(
    "tools.changed_files.unheard_tip",
    "Saved after the record was made, and the record has no sound to compare with. Damage would "
    "not be noticed.",
    "Files that changed by themselves, tip of the chip Sound not compared.",
)
CHANGED_FILES_UNHEARD_ROW = Message(
    "tools.changed_files.unheard_row",
    "Saved, sound not compared",
    "Files that changed by themselves, the result of one file in the list.",
)
CHANGED_FILES_UNHEARD_MEANING = Message(
    "tools.changed_files.unheard_meaning",
    "The file was saved after its record was made, and the record has no sound to compare with. "
    "BeatNeat can't tell a normal save from damage.",
    "Files that changed by themselves, about the selected file.",
)
CHANGED_FILES_UNHEARD_COUNT = Message(
    "tools.changed_files.unheard_count",
    "The sound of {n} saved file was not compared",
    "Files that changed by themselves, part of the result.",
    plural="The sound of {n} saved files was not compared",
    fields={"n": "number"},
)
CHANGED_FILES_UNSTABLE_COUNT = Message(
    "tools.changed_files.unstable_count",
    "{n} file changed during the check",
    "Files that changed by themselves, part of the result: files that were not compared.",
    plural="{n} files changed during the check",
    fields={"n": "number"},
)
CHANGED_FILES_NO_SOUND_COUNT = Message(
    "tools.changed_files.no_sound_count",
    "The sound of {n} file could not be compared",
    "Files that changed by themselves, part of the result.",
    plural="The sound of {n} files could not be compared",
    fields={"n": "number"},
)
CHANGED_FILES_UNFINISHED = Message(
    "tools.changed_files.unfinished",
    "The latest check did not end",
    "Files that changed by themselves, part of the result after a check that was cancelled: "
    "BeatNeat can't say that no file changed.",
)
CHANGED_FILES_FIRST_COUNT = Message(
    "tools.changed_files.first_count",
    "{n} recorded for the first time",
    "Files that changed by themselves, part of the result: files without an earlier record. "
    "Nothing was compared yet.",
    plural="{n} recorded for the first time",
    fields={"n": "number"},
)
CHANGED_FILES_MISSING_COUNT = Message(
    "tools.changed_files.missing_count",
    "{n} file is missing",
    "Files that changed by themselves, part of the result.",
    plural="{n} files are missing",
    fields={"n": "number"},
)
CHANGED_FILES_SIZE_NAME = Message(
    "tools.changed_files.size_name",
    "Size",
    "Files that changed by themselves, name of a fact.",
)
CHANGED_FILES_SIZE_CHANGE = Message(
    "tools.changed_files.size_change",
    "{before}, now {now}",
    "Files that changed by themselves, the size in the record and the size now.",
    fields={"before": "text", "now": "text"},
)
CHANGED_FILES_ONLY_FOLDER = Message(
    "tools.changed_files.only_folder",
    "Only {folder} · {note}",
    "Files that changed by themselves, below the result of one folder. {note} says when it was "
    "checked.",
    fields={"folder": "text", "note": "text"},
)
CHANGED_FILES_CHECKED_SPAN = Message(
    "tools.changed_files.checked_span",
    "Checked between {first} and {last}",
    "Files that changed by themselves, below the result, when the files were not checked on one "
    "day.",
    fields={"first": "text", "last": "text"},
)
CHANGED_FILES_SAVES_RECORDS = Message(
    "tools.changed_files.saves_records",
    "Saves BeatNeat's records",
    "Files that changed by themselves, below the step Check: the check writes no music file.",
)
CHANGED_FILES_SAME = Message(
    "tools.changed_files.same",
    "Unchanged",
    "Files that changed by themselves, filter chip with a count.",
)
CHANGED_FILES_SAME_TIP = Message(
    "tools.changed_files.same_tip",
    "The whole file, or its sound, matches the record.",
    "Files that changed by themselves, tip of the chip Unchanged.",
)
CHANGED_FILES_FIRST = Message(
    "tools.changed_files.first",
    "First record",
    "Files that changed by themselves, filter chip with a count: files that had no record before"
    " the check.",
)
CHANGED_FILES_FIRST_TIP = Message(
    "tools.changed_files.first_tip",
    "These files had no record before. The next check compares them.",
    "Files that changed by themselves, tip of the chip First record.",
)
CHANGED_FILES_UNREAD = Message(
    "tools.changed_files.unread",
    "Couldn't read",
    "Files that changed by themselves, filter chip with a count.",
)
CHANGED_FILES_UNREAD_TIP = Message(
    "tools.changed_files.unread_tip",
    "Files that could not be read, or whose sound could not be compared.",
    "Files that changed by themselves, tip of the chip Couldn't read.",
)
CHANGED_FILES_ALL = Message(
    "tools.changed_files.all",
    "All",
    "Files that changed by themselves, filter chip with a count: every checked file.",
)
CHANGED_FILES_ALL_TIP = Message(
    "tools.changed_files.all_tip",
    "Every file that was checked.",
    "Files that changed by themselves, tip of the chip All.",
)
CHANGED_FILES_NONE_LOOK = Message(
    "tools.changed_files.none_look",
    "No checked file needs a look.",
    "Files that changed by themselves, in place of an empty list.",
)
CHANGED_FILES_NONE = Message(
    "tools.changed_files.none",
    "No checked file is in this group.",
    "Files that changed by themselves, in place of an empty list.",
)
CHANGED_FILES_WHILE = Message(
    "tools.changed_files.while_running",
    "These are the saved results. They are read again when the check ends.",
    "Files that changed by themselves, above the list while a check runs or is paused.",
)
CHANGED_FILES_RECORDED = Message(
    "tools.changed_files.recorded",
    "Recorded",
    "Files that changed by themselves, column and name of a fact: when the earlier record was "
    "made, and by what.",
)
CHANGED_FILES_FOUND = Message(
    "tools.changed_files.found",
    "Found",
    "Files that changed by themselves, name of a fact: the result of the comparison.",
)
CHANGED_FILES_COMPARED = Message(
    "tools.changed_files.compared",
    "Compared",
    "Files that changed by themselves, name of a fact: the whole file, or its sound only.",
)
CHANGED_FILES_CHECKED = Message(
    "tools.changed_files.checked",
    "Checked",
    "Files that changed by themselves, name of a fact: when the file was compared.",
)
CHANGED_FILES_DECIDE = Message(
    "tools.changed_files.decide",
    "Before you decide",
    "Files that changed by themselves, heading of a card about the selected file.",
)
CHANGED_FILES_DECIDE_TEXT = Message(
    "tools.changed_files.decide_text",
    "Compare it with a backup copy. A difference alone can't tell what caused it.",
    "Files that changed by themselves, card Before you decide.",
)
CHANGED_FILES_GONE = Message(
    "tools.changed_files.gone",
    "Look for it in a backup copy",
    "Files that changed by themselves, heading of a card about a missing file.",
    plural="Look for them in a backup copy",
)
CHANGED_FILES_GONE_TEXT = Message(
    "tools.changed_files.gone_text",
    "Compare with backup copies says whether the song can come back, and from where.",
    "Files that changed by themselves, card about a missing file. It names another tool.",
    plural="Compare with backup copies says whether the songs can come back, and from where.",
)
CHANGED_FILES_OPEN_BACKUPS = Message(
    "tools.changed_files.open_backups",
    "Open Compare with backup copies",
    "Files that changed by themselves, button that opens another tool; use that tool's name.",
)
CHANGED_FILES_TRUST = Message(
    "tools.changed_files.trust",
    "Trust the present file",
    "Files that changed by themselves, heading of a card with the button Use this file from now "
    "on.",
    plural="Trust the present files",
)
CHANGED_FILES_TRUST_TEXT = Message(
    "tools.changed_files.trust_text",
    "BeatNeat gives up the earlier record. It can't tell any more whether this file was damaged "
    "before.",
    "Files that changed by themselves, card Trust the present file, for a file that needs a look.",
    plural="BeatNeat gives up the earlier records. It can't tell any more whether these files "
    "were damaged before.",
)
CHANGED_FILES_TRUST_SAVE = Message(
    "tools.changed_files.trust_save",
    "BeatNeat reads the file again and compares with this version from then on.",
    "Files that changed by themselves, card Trust the present file, for a file that was saved "
    "since its record.",
)
CHANGED_FILES_TRUST_UNHEARD = Message(
    "tools.changed_files.trust_unheard",
    "BeatNeat did not compare its sound. Listen to it, or compare it with a backup copy first.",
    "Files that changed by themselves, card Trust the present file, for a file whose sound was "
    "not compared.",
)
CHANGED_FILES_UNHEARD_QUESTION = Message(
    "tools.changed_files.unheard_question",
    "Use this file although its sound was not compared?",
    "Files that changed by themselves, question before one file is used from now on.",
)
CHANGED_FILES_UNHEARD_DETAIL = Message(
    "tools.changed_files.unheard_detail",
    "BeatNeat knows only that the file was saved after its record was made. It can't tell whether "
    "the song was damaged or cut short. After this, it will not notice damage that is there now.",
    "Files that changed by themselves, in the question before one file is used from now on.",
)
CHANGED_FILES_USE_ONE = Message(
    "tools.changed_files.use_one",
    "Use this file from now on…",
    "Files that changed by themselves, button.",
)
CHANGED_FILES_USE = Message(
    "tools.changed_files.use",
    "Use {n} file from now on…",
    "Files that changed by themselves, button.",
    plural="Use these {n} files from now on…",
    fields={"n": "number"},
)
CHANGED_FILES_TRUSTED = Message(
    "tools.changed_files.trusted",
    "You use this file from now on",
    "Files that changed by themselves, heading of a card about a file whose earlier record was "
    "replaced.",
    plural="You use these files from now on",
)
CHANGED_FILES_TRUSTED_TEXT = Message(
    "tools.changed_files.trusted_text",
    "Undo brings the earlier record back. The file stays as it is now.",
    "Files that changed by themselves, card about a file whose earlier record was replaced.",
    plural="Undo brings the earlier records back. The files stay as they are now.",
)
CHANGED_FILES_UNDO_ONE = Message(
    "tools.changed_files.undo_one",
    "Undo…",
    "Files that changed by themselves, button that brings the earlier record of the selected "
    "file back; it asks first.",
)
CHANGED_FILES_UNDO = Message(
    "tools.changed_files.undo",
    "Undo for {n} file…",
    "Files that changed by themselves, button that brings the earlier records of the selected "
    "files back; it asks first.",
    plural="Undo for {n} files…",
    fields={"n": "number"},
)
CHANGED_FILES_BULK = Message(
    "tools.changed_files.bulk",
    "BeatNeat still compares {n} saved file with its earlier record.",
    "Files that changed by themselves, beside the button Use the present files from now on.",
    plural="BeatNeat still compares {n} saved files with their earlier records.",
    fields={"n": "number"},
)
CHANGED_FILES_BULK_USE = Message(
    "tools.changed_files.bulk_use",
    "Use {n} saved file from now on…",
    "Files that changed by themselves, button for every file that was saved since its record.",
    plural="Use {n} saved files from now on…",
    fields={"n": "number"},
)
CHANGED_FILES_RUN_USE = Message(
    "tools.changed_files.run_use",
    "Recording the present files",
    "Files that changed by themselves, the running step after Use this file from now on.",
)
CHANGED_FILES_PAUSED = Message(
    "tools.changed_files.paused",
    "Paused after {done} of {n} file",
    "Files that changed by themselves, a paused check. {done} is a formatted number.",
    plural="Paused after {done} of {n} files",
    fields={"n": "number", "done": "text"},
)
CHANGED_FILES_LEAVE = Message(
    "tools.changed_files.leave",
    "You can leave this page. The check goes on.",
    "Files that changed by themselves, under a running check.",
)
CHANGED_FILES_RUN_RECORDS = Message(
    "tools.changed_files.run_records",
    "Only BeatNeat's records change.",
    "Files that changed by themselves, under a running step that replaces records or brings them"
    " back.",
)
CHANGED_FILES_PAUSE_TIP = Message(
    "tools.changed_files.pause_tip",
    "Pause after the file that is being read now. Continue goes on with the next one.",
    "Files that changed by themselves, tip of Pause.",
)
CHANGED_FILES_CONTINUE_TIP = Message(
    "tools.changed_files.continue_tip",
    "Go on with the first file that is not finished.",
    "Files that changed by themselves, tip of Continue.",
)
CHANGED_FILES_CANCEL_TIP = Message(
    "tools.changed_files.cancel_tip",
    "End here (it asks first). What was saved so far stays.",
    "Files that changed by themselves, tip of Cancel.",
)
CHANGED_FILES_CANCELLED = Message(
    "tools.changed_files.cancelled",
    "Cancelled after {done} of {n} file. The results so far are kept.",
    "Files that changed by themselves, a cancelled check. {done} is a formatted number.",
    plural="Cancelled after {done} of {n} files. The results so far are kept.",
    fields={"n": "number", "done": "text"},
)
CHANGED_FILES_USED = Message(
    "tools.changed_files.used",
    "BeatNeat uses {n} present file from now on.",
    "Files that changed by themselves, after Use this file from now on.",
    plural="BeatNeat uses {n} present files from now on.",
    fields={"n": "number"},
)
CHANGED_FILES_KEPT = Message(
    "tools.changed_files.kept",
    "{n} file keeps its earlier record: it changed again or could not be read.",
    "Files that changed by themselves, after Use these files from now on: files that were left "
    "out.",
    plural="{n} files keep their earlier records: they changed again or could not be read.",
    fields={"n": "number"},
)
CHANGED_FILES_USED_NONE = Message(
    "tools.changed_files.used_none",
    "No record was replaced.",
    "Files that changed by themselves, after Use this file from now on, when every file was left"
    " out.",
)
CHANGED_FILES_UNDO_ROW = Message(
    "tools.changed_files.undo_row",
    "{file}: {reason}",
    "Files that changed by themselves, one file whose Undo was refused.",
    fields={"file": "text", "reason": "text"},
)
CHANGED_FILES_NOT_SCANNED = Message(
    "tools.changed_files.not_scanned",
    "The Library still has the file from before it was saved. Scan it, then undo again.",
    "Files that changed by themselves, why the Undo of one file is refused.",
)
CHANGED_FILES_UNDO_MORE = Message(
    "tools.changed_files.undo_more",
    "and {n} more",
    "Files that changed by themselves, under the first files whose Undo was refused.",
    plural="and {n} more",
    fields={"n": "number"},
)
CHANGED_FILES_UNDO_LEFT = Message(
    "tools.changed_files.undo_left",
    "{n} file is not undone yet. Its new record stays until you choose Undo again.",
    "Files that changed by themselves, after an Undo that was cancelled.",
    plural="{n} files are not undone yet. Their new records stay until you choose Undo again.",
    fields={"n": "number"},
)
CHANGED_FILES_READ_FAILED = Message(
    "tools.changed_files.read_failed",
    "The saved results can't be read: {reason}",
    "Files that changed by themselves, the page could not load. {reason} is a complete sentence "
    "or a system message.",
    fields={"reason": "text"},
)
CHANGED_FILES_READ_AGAIN = Message(
    "tools.changed_files.read_again",
    "Try again",
    "Files that changed by themselves, button that reads the saved results again.",
)

# Full decode check -------------------------------------------------------------------------------

TOOLS_CATALOG_DECODE_VERIFY_DESCRIPTION = Message(
    "tools.catalog.decode_verify.description",
    "Check the sound from start to finish. Replace from backup changes files only after you agree.",
    "Full decode check, tool list.",
)
DECODE_SUBTITLE = Message(
    "tools.decode.subtitle",
    "Check the sound of each file from start to finish",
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
    "Full decode check, tip of the chip Changes files. Replace from backup is a button.",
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
DECODE_HELP_REPAIR = Message(
    "tools.decode.help_repair",
    "If Full decode check finds a wrong playing time, open Repair files to review all repairs "
    "for that song.",
    "Help for a song that ends sooner than its recorded playing time.",
)
DECODE_ALL_BRIEF = Message(
    "tools.decode.all_brief",
    "Decodes the whole Library.",
    "What Every file again covers.",
)
DECODE_BEFORE = Message(
    "tools.decode.before",
    "Library before this check · {results}",
    "The last known totals while a check is running.",
    fields={"results": "text"},
)
DECODE_PARTIAL_GLITCH = Message(
    "tools.decode.partial_glitch",
    "Part of the song could not be checked for glitches.",
    "The check could not follow all the audio.",
)
DECODE_TRY_REPAIR = Message(
    "tools.decode.try_repair",
    "Open Repair files to check the playing time and any other repairs together.",
    "A repair preview found a wrong playing time.",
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
    "tools.decode.choice_stream_eligibility",
    "Only MP3s that had a full decode and still need this check. Checks for skips. "
    "It can only add the verdict Plays with glitches.",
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
    "Checking MP3s for skips",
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
    "The music jumps where sound is missing or damaged. No song is held or removed for it.",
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
    "{n} file gets sound from a backup of the same recording with fewer errors or a "
    "match to the original sound. Each file keeps its own tags and cover. The backup "
    "copies are only read.",
    "The question before Replace from backup. MD5: the checksum a FLAC file stores of its audio.",
    plural="{n} files get sound from backups of the same recordings with fewer errors or a "
    "match to the original sound. Each file keeps its own tags and cover. The backup "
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
    "sound differs from the original",
    "The question before Replace from backup: the audio is not what the FLAC file's stored "
    "checksum says.",
)
DECODE_COPY_MD5_MATCHES = Message(
    "tools.decode.copy_md5_matches",
    "sound matches the original",
    "The question before Replace from backup: the audio is what the FLAC file's stored checksum "
    "says. Checks is a verb.",
)
DECODE_COPY_NO_MD5 = Message(
    "tools.decode.copy_no_md5",
    "no record of the original sound",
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

# Large changes in Activity and on Home -----------------------------------------------------------
_ACTIVITY_SERIES = "Activity and Home: a long series of changes. Only its newest ones were read."
ACTIVITY_SERIES_OLDER = Message(
    "tools.activity.series_older", "older ones not counted", _ACTIVITY_SERIES
)
ACTIVITY_SERIES_UNDO = Message(
    "tools.activity.series_undo",
    "Undo takes back only these {n}, the older ones are in All journal entries",
    _ACTIVITY_SERIES,
    fields={"n": "number"},
)
ACTIVITY_SERIES_REST = Message(
    "tools.activity.series_rest", "the older ones are in All journal entries", _ACTIVITY_SERIES
)
ACTIVITY_SERIES_STAY = Message(
    "tools.activity.series_stay",
    "The older songs of this series stay as they are. All journal entries lists them.",
    "Question before undoing such a series.",
)
_ACTIVITY_APPLY = "Activity: the title of everything that one Apply of a tool wrote or restored."
ACTIVITY_MOOD_APPLIED = Message(
    "tools.activity.mood_applied",
    "Wrote mood tags to {n} file",
    _ACTIVITY_APPLY,
    plural="Wrote mood tags to {n} files",
    fields={"n": "number"},
)
ACTIVITY_MOOD_UNDONE = Message(
    "tools.activity.mood_undone",
    "Restored mood tags in {n} file",
    _ACTIVITY_APPLY,
    plural="Restored mood tags in {n} files",
    fields={"n": "number"},
)
ACTIVITY_TEMPO_APPLIED = Message(
    "tools.activity.tempo_applied",
    "Wrote BPM and key tags to {n} file",
    _ACTIVITY_APPLY,
    plural="Wrote BPM and key tags to {n} files",
    fields={"n": "number"},
)
ACTIVITY_TEMPO_UNDONE = Message(
    "tools.activity.tempo_undone",
    "Restored BPM and key tags in {n} file",
    _ACTIVITY_APPLY,
    plural="Restored BPM and key tags in {n} files",
    fields={"n": "number"},
)

# Measuring workbench: Audio leveling, BPM and key, Mood ------------------------------------------

_MEASURE = "Tool page that measures songs: loudness, BPM and key, or mood."
_MEASURE_SETTING = "Settings of a tool page that measures songs."
TOOL_MEASURE_SETTINGS = Message("tools.measure.settings", "Settings", _MEASURE_SETTING)
TOOL_MEASURE_WHICH = Message("tools.measure.which", "Which tracks", _MEASURE_SETTING)
TOOL_MEASURE_SELECTED = Message("tools.measure.selected", "Selected in Library", _MEASURE_SETTING)
TOOL_MEASURE_ALBUM = Message("tools.measure.album", "An album", _MEASURE_SETTING)
TOOL_MEASURE_FOLDER = Message("tools.measure.folder", "A folder", _MEASURE_SETTING)
TOOL_MEASURE_LIBRARY = Message("tools.measure.library", "The whole library", _MEASURE_SETTING)
TOOL_MEASURE_NO_SELECTION = Message(
    "tools.measure.no_selection",
    "Nothing is selected in Library. Choose an album or a folder.",
    _MEASURE_SETTING,
)
TOOL_MEASURE_SCOPE_SELECTED = Message(
    "tools.measure.scope_selected",
    "{n} selected track",
    "What was measured, in the line above the readings.",
    plural="{n} selected tracks",
    fields={"n": "number"},
)
TOOL_MEASURE_SCOPE_ALBUM = Message(
    "tools.measure.scope_album",
    "Album {name}",
    "What was measured, in the line above the readings.",
    fields={"name": "text"},
)
TOOL_MEASURE_COUNT = Message(
    "tools.measure.count",
    "{tracks} of {n} track can be measured.",
    "The chosen tracks, before measuring.",
    plural="{tracks} of {n} tracks can be measured.",
    fields={"tracks": "number", "n": "number"},
)
TOOL_MEASURE_LATEST = Message(
    "tools.measure.latest", "Show the last readings", "Button below the settings."
)
TOOL_MEASURE_LATEST_TIP = Message(
    "tools.measure.latest_tip",
    "BeatNeat keeps the readings of a measurement. Open them without measuring again.",
    "Tooltip.",
)
TOOL_MEASURE_NO_LATEST = Message(
    "tools.measure.no_latest", "Nothing was measured yet.", "Card after that button."
)
TOOL_MEASURE_TICKED = Message(
    "tools.measure.ticked", "Ticked", "Screen reader, the column of check boxes."
)
TOOL_MEASURE_TICK_NAME = Message(
    "tools.measure.tick_name",
    "Change {name}",
    "Screen reader, the check box of one song.",
    fields={"name": "text"},
)
TOOL_MEASURE_READINGS = Message(
    "tools.measure.readings",
    "{name}: readings",
    "Screen reader, the table of measured songs, with the tool's name.",
    fields={"name": "text"},
)
TOOL_MEASURE_EMPTY = Message(
    "tools.measure.empty",
    "Choose which tracks to measure, then press Measure. Their readings appear here.",
    "In the empty table.",
)
TOOL_MEASURE_WAITING = Message(
    "tools.measure.waiting", "The first readings appear in a moment.", "In the empty table."
)
TOOL_MEASURE_LISTING = Message(
    "tools.measure.listing", "Listing the readings…", "Shown in the list for a moment."
)
TOOL_MEASURE_PLAY = Message("tools.measure.play", "Play", "Button: plays the selected song.")
TOOL_MEASURE_STOP = Message("tools.measure.stop", "Stop", "Button: stops the song that plays.")
TOOL_MEASURE_NOT_MEASURED = Message(
    "tools.measure.not_measured", "Not measured yet", "Headline above the readings."
)
TOOL_MEASURE_PREPARING = Message(
    "tools.measure.preparing",
    "Getting the tracks ready. Time left depends on how fast the first tracks are read.",
    "Audio leveling, BPM and key and Mood, before the first progress report.",
)
TOOL_MEASURE_COUNTING = Message(
    "tools.measure.counting", "Counting the tracks…", "Under the headline."
)
TOOL_MEASURE_NOTE = Message(
    "tools.measure.note",
    "Measuring reads your songs and keeps the readings. No file changes.",
    "Under the headline.",
)
TOOL_MEASURE_START = Message("tools.measure.start", "Measure", "Button.")
TOOL_MEASURE_AGAIN = Message("tools.measure.again", "Measure again", "Button.")
TOOL_MEASURE_TIP = Message(
    "tools.measure.tip", "Reads the chosen tracks. No file changes.", "Tooltip of Measure."
)
TOOL_MEASURE_CHANGE = Message("tools.measure.change", "Change…", "Button: shows the settings.")
TOOL_MEASURE_CHANGE_TIP = Message(
    "tools.measure.change_tip", "Show or hide the settings.", "Tooltip of Change…"
)
TOOL_MEASURE_MEASURED = Message(
    "tools.measure.measured",
    "{n} track measured",
    "Headline above the readings.",
    plural="{n} tracks measured",
    fields={"n": "number"},
)
TOOL_MEASURE_LISTED = Message(
    "tools.measure.listed",
    "Lists {shown} of {n} track",
    "Under the headline, beside the button Read more results.",
    plural="Lists {shown} of {n} tracks",
    fields={"shown": "number", "n": "number"},
)
TOOL_MEASURE_MEASURING = Message("tools.measure.measuring", "Measuring", _MEASURE)
TOOL_MEASURE_PAUSED = Message("tools.measure.paused", "Measuring is paused", _MEASURE)
TOOL_MEASURE_CANCELLED = Message(
    "tools.measure.cancelled", "Measuring was cancelled. No file changed.", _MEASURE
)
TOOL_MEASURE_NO_ANSWER = Message(
    "tools.measure.no_answer",
    "The background server doesn't answer. It may still go on with the work. BeatNeat asks again.",
    "Below the progress, when the background server is not reached.",
)
TOOL_MEASURE_NOT_LISTED = Message(
    "tools.measure.not_listed",
    "The readings could not be listed: {detail}",
    "Red card.",
    fields={"detail": "text"},
)
TOOL_MEASURE_FIRST = Message(
    "tools.measure.first", "Measure first to see what would change.", "Beside Apply, which is off."
)
TOOL_MEASURE_TICK_ALL = Message(
    "tools.measure.tick_all",
    "Tick all {n}",
    "Button: tick every song that can change, also those further down the list.",
    plural="Tick all {n}",
    fields={"n": "number"},
)
TOOL_MEASURE_PILOT = Message(
    "tools.measure.pilot",
    "Preview the first {n} track",
    "Check box above the bar, when very many songs are ticked.",
    plural="Preview the first {n} tracks",
    fields={"n": "number"},
)
TOOL_MEASURE_PILOT_TIP = Message(
    "tools.measure.pilot_tip",
    "Each group of changes needs its own preview and confirmation.",
    "Tooltip.",
)
TOOL_MEASURE_NEEDS_WRITER = Message(
    "tools.measure.needs_writer",
    "BeatNeat can't write to the Library now. Try again in a moment.",
    "Red card.",
)
TOOL_MEASURE_PLAN_ENDED = Message(
    "tools.measure.plan_ended", "The check of the files ended early.", "Red card."
)
TOOL_MEASURE_WRITING = Message("tools.measure.writing", "Writing the changes", _MEASURE)
TOOL_MEASURE_WRITE_PAUSED = Message(
    "tools.measure.write_paused", "Writing the changes is paused", _MEASURE
)
TOOL_MEASURE_WRITE_CANCELLED = Message(
    "tools.measure.write_cancelled", "Cancelled. The changes already made stay made.", _MEASURE
)
TOOL_MEASURE_WRITE_ENDED = Message(
    "tools.measure.write_ended", "Writing stopped before it was finished.", "Red card."
)
TOOL_MEASURE_NOT_STARTED = Message(
    "tools.measure.not_started", "No file was changed.", "Card after Apply."
)
TOOL_MEASURE_ACTIVITY = Message("tools.measure.activity", "View in Activity", "Button.")
TOOL_MEASURE_UNDO_ONE = Message(
    "tools.measure.undo_one", "Undo this track…", "Button beside a song that was just changed."
)
TOOL_MEASURE_UNDO_TITLE = Message("tools.measure.undo_title", "Undo these changes?", "Question.")
TOOL_MEASURE_UNDO_SUMMARY = Message(
    "tools.measure.undo_summary",
    "{n} file gets back exactly what it held before.",
    "Question about Undo.",
    plural="{n} files get back exactly what they held before.",
    fields={"n": "number"},
)
TOOL_MEASURE_UNDO_CONFIRM = Message("tools.measure.undo_confirm", "Undo", "Button in the question.")
TOOL_MEASURE_UNDOING = Message("tools.measure.undoing", "Restoring the files", _MEASURE)
TOOL_MEASURE_RESTORED = Message(
    "tools.measure.restored",
    "Restored {n} file.",
    "Card after Undo.",
    plural="Restored {n} files.",
    fields={"n": "number"},
)
TOOL_MEASURE_UNDO_STOPPED = Message(
    "tools.measure.undo_stopped",
    "Cancelled. {n} change stays. Undo goes on with it.",
    "Card after Cancel during Undo.",
    plural="Cancelled. {n} changes stay. Undo goes on with them.",
    fields={"n": "number"},
)
TOOL_MEASURE_UNDO_LEFT = Message(
    "tools.measure.undo_left",
    "{n} file stays as it is: {detail}",
    "Card after Undo, with the reason; for several files each name with its reason.",
    plural="{n} files stay as they are. {detail}",
    fields={"n": "number", "detail": "text"},
)
TOOL_MEASURE_BACKUPS = Message(
    "tools.measure.backups",
    "Verified backups kept.",
    _MEASURE,
)
TOOL_MEASURE_LEFT = Message(
    "tools.measure.left",
    "{n} left out: {detail}",
    _MEASURE,
    plural="{n} left out. The first one: {detail}",
    fields={"n": "number", "detail": "text"},
)
TOOL_MEASURE_IN_DOUBT = Message(
    "tools.measure.in_doubt",
    "{n} in doubt: {file}. {detail}",
    "Red card after Apply or Undo: files whose change stopped in the middle. Then a file name and "
    "one or more sentences that say why, or where its original is.",
    plural="{n} in doubt. The first one is {file}. {detail}",
    fields={"n": "number", "file": "text", "detail": "text"},
)
TOOL_MEASURE_LEFT_GROUP = Message(
    "tools.measure.left_group",
    "{n} track is left out: {detail}",
    "Question before writing.",
    plural="{n} tracks are left out: {detail}",
    fields={"n": "number", "detail": "text"},
)
TOOL_MEASURE_UNDO_THERE = Message(
    "tools.measure.undo_there", "You can undo this change in Activity.", _MEASURE
)
TOOL_MEASURE_FILE_CHANGED = Message(
    "tools.measure.file_changed",
    "The file changed after it was measured. Measure it again.",
    _MEASURE,
)
TOOL_MEASURE_ON = Message(
    "tools.measure.on",
    "Measured {when}",
    "Under the headline: when the readings were made. For example: Measured 3 days ago.",
    fields={"when": "text"},
)
TOOL_MEASURE_OTHER_TRACKS = Message(
    "tools.measure.other_tracks",
    "You chose other tracks. Measure them, or go back to the tracks in the list.",
    "Beside Apply, which is off.",
)
TOOL_MEASURE_OTHER_KIND = Message(
    "tools.measure.other_kind",
    "{n} is of a kind this tool can't measure",
    "Under the headline: songs left out before measuring, because of their file format.",
    plural="{n} are of a kind this tool can't measure",
    fields={"n": "number"},
)
TOOL_MEASURE_NOTHING_READ = Message(
    "tools.measure.nothing_read", "No track could be measured.", "Beside Apply, which is off."
)
TOOL_MEASURE_NOTHING_THERE = Message(
    "tools.measure.nothing_there",
    "Nothing to change in the {n} track that was measured.",
    "Beside Apply, which is off, when other tracks could not be measured.",
    plural="Nothing to change in the {n} tracks that were measured.",
    fields={"n": "number"},
)
TOOL_MEASURE_NEWER = Message(
    "tools.measure.newer",
    "A newer measurement is not finished.",
    "Card above the readings of an older one, with a button that opens the newer one.",
)
TOOL_MEASURE_OPEN_NEWER = Message("tools.measure.open_newer", "Open it", "Button on that card.")
TOOL_MEASURE_LIST_AGAIN = Message(
    "tools.measure.list_again", "Try again", "Button: list the readings again."
)
TOOL_MEASURE_NOT_WRITTEN = Message(
    "tools.measure.not_written", "Cancelled. No file was changed.", "Card after Cancel."
)
TOOL_MEASURE_GONE_ON = Message(
    "tools.measure.gone_on",
    "The background server may have gone on. Look in Activity.",
    "Red card, when the background server did not say what became of a change.",
)
TOOL_MEASURE_UNCONFIRMED = Message(
    "tools.measure.unconfirmed",
    "Not known if it was changed. Look in Activity.",
    "Beside one song, when the background server did not say what became of its change.",
)
TOOL_MEASURE_UNDONE_SINCE = Message(
    "tools.measure.undone_since", "The change was undone.", "Beside one song, after Apply."
)
TOOL_MEASURE_NOT_CHANGED = Message(
    "tools.measure.not_changed",
    "It could not be changed.",
    "Beside one song, after an Apply that ended early.",
)

# Audio leveling ----------------------------------------------------------------------------------

# Trim, BPM and key, Mood and Format conversion show it too.
AUDIO_MEASURE_DECODER = Message(
    "tools.audio.measure_decoder",
    "BeatNeat could not start FFmpeg. Check FFmpeg in Settings → Audio and formats → "
    "Formats and conversion, then choose Continue.",
    "BPM and key or Mood paused because the decoder would not start.",
)
AUDIO_LEVEL_DECODER = Message(
    "tools.audio.level_decoder",
    "Choose FFmpeg in Settings → Audio and formats → Formats and conversion. "
    "Keep FFprobe in the same folder as FFmpeg.",
    "Audio leveling could not find the programs that read the audio.",
)
AUDIO_RUN_WAIT = Message(
    "tools.audio.run_wait",
    "Available when the current request finishes.",
    "Why Pause, Continue or Cancel of a measuring or writing run is off for a moment.",
)

_LEVEL_SETTING = "Settings of the Audio leveling tool."
_LEVEL_LIST = "Readings of the Audio leveling tool."
_LEVEL_ALBUM = (
    "Audio leveling, one gain for an album: why the album gets none and what helps. “{file}” is a "
    "file name. “By track” is the choice Track of the level."
)
_LEVEL_WRITE = "Beside Apply, or after it, in the Audio leveling tool."
_LEVEL_KIND = (
    "Question before writing: one line for each kind of change, with its number of tracks."
)
_LEVEL_LEFT = (
    "Audio leveling: songs of the chosen tracks that were not measured or can't be leveled. "
    "Heading of the results and small line under the step Review."
)
TOOL_LEVEL_DESCRIPTION = Message(
    "tools.level.description",
    "Measure how loud your songs are and even out their playback.",
    "Under the title of the Audio leveling tool.",
)
TOOL_LEVEL_LOSSLESS = Message(
    "tools.level.lossless",
    "Lossless gain",
    _LEVEL_SETTING,
)
TOOL_LEVEL_REENCODE = Message(
    "tools.level.reencode",
    "Re-encode",
    _LEVEL_SETTING,
)
TOOL_LEVEL_UNTOUCHED = Message(
    "tools.level.untouched",
    "Audio untouched",
    _LEVEL_SETTING,
)
TOOL_LEVEL_CHANGES = Message(
    "tools.level.changes",
    "Changes audio",
    _LEVEL_SETTING,
)
TOOL_LEVEL_REENCODES = Message(
    "tools.level.reencodes",
    "Encodes audio again",
    _LEVEL_SETTING,
)
TOOL_LEVEL_BY = Message(
    "tools.level.by",
    "Level by",
    _LEVEL_SETTING,
)
TOOL_LEVEL_TARGET = Message(
    "tools.level.target",
    "{number} LUFS",
    _LEVEL_SETTING,
    fields={"number": "text"},
)
TOOL_LEVEL_USUAL_TARGET = Message(
    "tools.level.usual_target",
    "{number} LUFS, the usual loudness tag target",
    _LEVEL_SETTING,
    fields={"number": "text"},
)
TOOL_LEVEL_KEPT = Message(
    "tools.level.kept",
    "Readings are kept: a new method or target updates the review without measuring again.",
    _LEVEL_SETTING,
)
TOOL_LEVEL_AGAIN = Message(
    "tools.level.again",
    "Re-encode needs its own measurement. Measure again to use it, or choose another method.",
    _LEVEL_SETTING,
)
TOOL_LEVEL_AWAY = Message(
    "tools.level.away",
    "These readings were made for Re-encode. Measure again to use another method.",
    _LEVEL_SETTING,
)
TOOL_LEVEL_NEW = Message("tools.level.new", "Measure again to use this choice.", _LEVEL_SETTING)
TOOL_LEVEL_SPREAD = Message(
    "tools.level.spread",
    "Loudness now",
    _LEVEL_LIST,
)
TOOL_LEVEL_SPREAD_NOTE = Message(
    "tools.level.spread_note",
    "Tracks in each loudness band, in LUFS. The line is the target, {number}.",
    _LEVEL_LIST,
    fields={"number": "text"},
)
TOOL_LEVEL_TARGET_LINE = Message(
    "tools.level.target_line",
    "Target {number}",
    "Label at a line in a chart. Keep it short.",
    fields={"number": "text"},
)
TOOL_LEVEL_BAND = Message(
    "tools.level.band",
    "{low} to {high} LUFS",
    _LEVEL_LIST,
    fields={"low": "text", "high": "text"},
)
TOOL_LEVEL_BAND_FIRST = Message(
    "tools.level.band_first",
    "Below {high} LUFS",
    _LEVEL_LIST,
    fields={"high": "text"},
)
TOOL_LEVEL_BAND_LAST = Message(
    "tools.level.band_last",
    "{low} LUFS and louder",
    _LEVEL_LIST,
    fields={"low": "text"},
)
TOOL_LEVEL_TABLE = Message(
    "tools.level.table",
    "Show as table",
    "Button: the numbers of the chart as a table.",
)
TOOL_LEVEL_CHART = Message(
    "tools.level.chart",
    "Show as chart",
    "Button: the table as a chart again.",
)
TOOL_LEVEL_INSTEAD = Message(
    "tools.level.instead",
    "Tags instead",
    _LEVEL_LIST,
)
TOOL_LEVEL_HELD = Message(
    "tools.level.held",
    "Held",
    _LEVEL_LIST,
)
TOOL_LEVEL_WRITTEN = Message(
    "tools.level.written",
    "Written",
    _LEVEL_LIST,
)
TOOL_LEVEL_READY_TIP = Message(
    "tools.level.ready_tip",
    "Tracks that Apply can level.",
    _LEVEL_LIST,
)
TOOL_LEVEL_INSTEAD_TIP = Message(
    "tools.level.instead_tip",
    "Their audio stays as it is: they get loudness tags instead. Ready lists them too.",
    _LEVEL_LIST,
)
TOOL_LEVEL_HELD_TIP = Message(
    "tools.level.held_tip",
    "Tracks that cannot be leveled now. Each one says why.",
    _LEVEL_LIST,
)
TOOL_LEVEL_SKIPPED_TIP = Message(
    "tools.level.skipped_tip",
    "Tracks that need nothing, or that this method does not cover.",
    _LEVEL_LIST,
)
TOOL_LEVEL_WRITTEN_TIP = Message(
    "tools.level.written_tip",
    "Tracks that this page leveled.",
    _LEVEL_LIST,
)
TOOL_LEVEL_NOW = Message(
    "tools.level.now",
    "Now",
    _LEVEL_LIST,
)
TOOL_LEVEL_GAIN = Message(
    "tools.level.gain",
    "Gain",
    _LEVEL_LIST,
)
TOOL_LEVEL_REMOVE_OLD = Message(
    "tools.level.remove_old",
    "Remove the old playback tags.",
    _LEVEL_LIST,
)
TOOL_LEVEL_BELOW = Message(
    "tools.level.below",
    "The level stays {difference} LU below the target.",
    _LEVEL_LIST,
    fields={"difference": "text"},
)
TOOL_LEVEL_PLAYBACK_PEAKS = Message(
    "tools.level.playback_peaks",
    "Track {track}, album {album} dBTP",
    _LEVEL_LIST,
    fields={"track": "text", "album": "text"},
)
TOOL_LEVEL_AFTER = Message(
    "tools.level.after",
    "Peak after",
    _LEVEL_LIST,
)
TOOL_LEVEL_GAIN_ALBUM = Message(
    "tools.level.gain_album",
    "{track}, album {album}",
    _LEVEL_LIST,
    fields={"track": "text", "album": "text"},
)
TOOL_LEVEL_GAIN_TAGS = Message(
    "tools.level.gain_tags",
    "{gain}, tags only",
    _LEVEL_LIST,
    fields={"gain": "text"},
)
TOOL_LEVEL_GAIN_WRITTEN = Message(
    "tools.level.gain_written",
    "{gain}, written",
    _LEVEL_LIST,
    fields={"gain": "text"},
)
TOOL_LEVEL_LOUDNESS_NOW = Message(
    "tools.level.loudness_now",
    "{number} LUFS over the whole track",
    _LEVEL_LIST,
    fields={"number": "text"},
)
TOOL_LEVEL_PEAK = Message(
    "tools.level.peak",
    "True peak",
    _LEVEL_LIST,
)
TOOL_LEVEL_PEAK_NOW = Message(
    "tools.level.peak_now",
    "{number} dBTP now",
    _LEVEL_LIST,
    fields={"number": "text"},
)
TOOL_LEVEL_LIMITED = Message(
    "tools.level.limited",
    "{gain}, not {wanted}: the peak would pass {peak} dBTP",
    _LEVEL_LIST,
    fields={"gain": "text", "wanted": "text", "peak": "text"},
)
TOOL_LEVEL_LIMITED_ALBUM = Message(
    "tools.level.limited_album",
    "{gain}, less than the target needs: a peak would pass {peak} dBTP",
    _LEVEL_LIST,
    fields={"gain": "text", "peak": "text"},
)
TOOL_LEVEL_WRITES = Message(
    "tools.level.writes",
    "Writes",
    _LEVEL_LIST,
)
TOOL_LEVEL_TAGS_TRACK = Message(
    "tools.level.tags_track",
    "Loudness tags for the track",
    _LEVEL_LIST,
)
TOOL_LEVEL_TAGS_ALBUM = Message(
    "tools.level.tags_album",
    "Loudness tags for the album",
    _LEVEL_LIST,
)
TOOL_LEVEL_TAGS_BOTH = Message(
    "tools.level.tags_both",
    "Loudness tags for the track and its album",
    _LEVEL_LIST,
)
TOOL_LEVEL_WITH_TAGS = Message(
    "tools.level.with_tags",
    "{change}, then loudness tags for the track and its album",
    _LEVEL_LIST,
    fields={"change": "text"},
)
TOOL_LEVEL_NEW_AUDIO = Message(
    "tools.level.new_audio",
    "The audio, encoded again",
    _LEVEL_LIST,
)
TOOL_LEVEL_NEW_FILE = Message(
    "tools.level.new_file",
    "The audio, encoded again as {name}",
    _LEVEL_LIST,
    fields={"name": "text"},
)
TOOL_LEVEL_TAG_NAMES = Message(
    "tools.level.tag_names",
    "Tags",
    _LEVEL_LIST,
)
TOOL_LEVEL_APPLY = Message(
    "tools.level.apply",
    "Apply leveling to {n} track…",
    "Button.",
    plural="Apply leveling to {n} tracks…",
    fields={"n": "number"},
)
TOOL_LEVEL_APPLY_TAGS = Message(
    "tools.level.apply_tags",
    "Tags only: the audio stays as it is.",
    _LEVEL_WRITE,
)
TOOL_LEVEL_APPLY_LOSSLESS = Message(
    "tools.level.apply_lossless",
    "Lossless gain: the audio changes, without encoding it again.",
    _LEVEL_WRITE,
)
TOOL_LEVEL_APPLY_REENCODE = Message(
    "tools.level.apply_reencode",
    "Re-encode: the audio is encoded again.",
    _LEVEL_WRITE,
)
TOOL_LEVEL_KIND_TAGS = Message(
    "tools.level.kind_tags",
    "{n} track gets loudness tags. Its audio stays as it is.",
    _LEVEL_KIND,
    plural="{n} tracks get loudness tags. Their audio stays as it is.",
    fields={"n": "number"},
)
TOOL_LEVEL_KIND_LOSSLESS = Message(
    "tools.level.kind_lossless",
    "{n} track gets a lossless gain: its audio changes, without encoding it again.",
    _LEVEL_KIND,
    plural="{n} tracks get a lossless gain: their audio changes, without encoding it again.",
    fields={"n": "number"},
)
TOOL_LEVEL_KIND_REENCODE = Message(
    "tools.level.kind_reencode",
    "{n} track is encoded again: its audio changes.",
    _LEVEL_KIND,
    plural="{n} tracks are encoded again: their audio changes.",
    fields={"n": "number"},
)
TOOL_LEVEL_KIND_ALSO_TAGS = Message(
    "tools.level.kind_also_tags",
    "{n} of them also gets new loudness tags for the track and its album.",
    _LEVEL_KIND,
    plural="{n} of them also get new loudness tags for the track and its album.",
    fields={"n": "number"},
)
TOOL_LEVEL_TAGS_REPLACED = Message(
    "tools.level.tags_replaced",
    "{n} track has loudness tags already. They get new values.",
    _LEVEL_KIND,
    plural="{n} tracks have loudness tags already. They get new values.",
    fields={"n": "number"},
)
TOOL_LEVEL_TAGS_REMOVED = Message(
    "tools.level.tags_removed",
    "{n} track has loudness tags for its old audio. They are removed.",
    _LEVEL_KIND,
    plural="{n} tracks have loudness tags for their old audio. They are removed.",
    fields={"n": "number"},
)
TOOL_LEVEL_LEFT_TAGGED = Message(
    "tools.level.left_tagged",
    "{n} has loudness tags already",
    _LEVEL_LEFT,
    plural="{n} have loudness tags already",
    fields={"n": "number"},
)
TOOL_LEVEL_LEFT_AGAIN = Message(
    "tools.level.left_again",
    "{n} not measured for this choice",
    _LEVEL_LEFT,
    plural="{n} not measured for this choice",
    fields={"n": "number"},
)
TOOL_LEVEL_LEFT_NO_GAIN = Message(
    "tools.level.left_no_gain",
    "{n} can't get a lossless gain",
    _LEVEL_LEFT,
    plural="{n} can't get a lossless gain",
    fields={"n": "number"},
)
TOOL_LEVEL_LEFT_HELD = Message(
    "tools.level.left_held",
    "{n} can't be leveled now",
    _LEVEL_LEFT,
    plural="{n} can't be leveled now",
    fields={"n": "number"},
)
TOOL_LEVEL_HAS_TAGS = Message(
    "tools.level.has_tags", "This track already has loudness tags.", _LEVEL_LIST
)
TOOL_LEVEL_NO_GAIN_FORMAT = Message(
    "tools.level.no_gain_format", "Lossless gain needs an MP3, M4A or MP4 file.", _LEVEL_LIST
)
TOOL_LEVEL_NO_GAIN_CODEC = Message(
    "tools.level.no_gain_codec",
    "Lossless gain works on MP3 and AAC audio, so this {codec} file is left unchanged.",
    _LEVEL_LIST,
    fields={"codec": "text"},
)
TOOL_LEVEL_NO_TAG_FORMAT = Message(
    "tools.level.no_tag_format",
    "BeatNeat can't write loudness tags in this file format.",
    _LEVEL_LIST,
)
TOOL_LEVEL_TAGS_NOT_READ = Message(
    "tools.level.tags_not_read",
    "It has loudness tags, so it was not measured. Measure again to include it.",
    _LEVEL_LIST,
)
TOOL_LEVEL_ALBUM_NOT_MEASURED = Message(
    "tools.level.album_not_measured", "Select and measure every track in this album.", _LEVEL_ALBUM
)
TOOL_LEVEL_ALBUM_NONE = Message(
    "tools.level.album_none",
    "This track has no album in its tags, so it can only be leveled by track.",
    _LEVEL_ALBUM,
)
TOOL_LEVEL_ALBUM_SIZE = Message(
    "tools.level.album_size",
    "One gain for an album needs 2 to 256 measured tracks. Measure the whole album, or level by "
    "track.",
    _LEVEL_ALBUM,
)
TOOL_LEVEL_ALBUM_SAME_TRACK = Message(
    "tools.level.album_same_track",
    "“{file}” and “{other}” are both track {number} of this album. Correct the track number or "
    "remove one of the files, scan the folder and measure again. Or level by track.",
    _LEVEL_ALBUM,
    fields={"file": "text", "other": "text", "number": "number"},
)
TOOL_LEVEL_ALBUM_INCOMPLETE = Message(
    "tools.level.album_incomplete",
    "The Library misses a track or a track number of this album. Complete the album and measure "
    "it again, or level by track.",
    _LEVEL_ALBUM,
)
TOOL_LEVEL_ALBUM_NO_READING = Message(
    "tools.level.album_no_reading",
    "One gain for the album also needs a reading of “{file}”. The row of that track says why "
    "there is none. Or level by track.",
    _LEVEL_ALBUM,
    fields={"file": "text"},
)
TOOL_LEVEL_ALBUM_FOLDER = Message(
    "tools.level.album_folder",
    "The album folder can't be read. Check that it is there, then try again. Or level by track.",
    _LEVEL_ALBUM,
)
TOOL_LEVEL_UNKNOWN_FILE = Message(
    "tools.level.unknown_file",
    "The Library doesn't know “{file}” in the album folder. Scan the folder and measure again, "
    "or level by track.",
    _LEVEL_ALBUM,
    fields={"file": "text"},
)
TOOL_LEVEL_UNKNOWN_FILES = Message(
    "tools.level.unknown_files",
    "The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and "
    "measure again, or level by track.",
    _LEVEL_ALBUM,
    plural="The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder "
    "and measure again, or level by track.",
    fields={"file": "text", "n": "number"},
)
TOOL_LEVEL_QUESTION = Message(
    "tools.level.question",
    "{n} track gets the listed change.",
    "Question before writing.",
    plural="{n} tracks get the listed changes.",
    fields={"n": "number"},
)
TOOL_LEVEL_NOTHING = Message(
    "tools.level.nothing",
    "No ticked track can be leveled now. Each one says why.",
    _LEVEL_WRITE,
)
TOOL_LEVEL_LOSSY = Message(
    "tools.level.lossy",
    "{n} lossy file is encoded again, which loses audio quality.",
    "Question before writing.",
    plural="{n} lossy files are encoded again, which loses audio quality.",
    fields={"n": "number"},
)
TOOL_LEVEL_MOVES = Message(
    "tools.level.moves",
    "{n} file becomes another file. Its original is kept for Undo.",
    "Question before writing.",
    plural="{n} files become other files. Their originals are kept for Undo.",
    fields={"n": "number"},
)
TOOL_LEVEL_DONE = Message(
    "tools.level.done",
    "Leveled {n} track.",
    _LEVEL_WRITE,
    plural="Leveled {n} tracks.",
    fields={"n": "number"},
)
TOOL_LEVEL_EMPTY = Message(
    "tools.level.empty",
    "Choose the tracks and measure them. The loudness of each track and its gain appear here.",
    _LEVEL_LIST,
)
TOOL_LEVEL_GONE = Message(
    "tools.level.gone",
    "The file is no longer in the Library.",
    _LEVEL_LIST,
)
TOOL_LEVEL_MEASURE_AGAIN = Message(
    "tools.level.measure_again",
    "Measure this track again for this choice.",
    _LEVEL_LIST,
)
TOOL_LEVEL_AAC_UNCHECKED = Message(
    "tools.level.aac_unchecked",
    "Tags only: this AAC file was not checked for lossless gain. Measure it again for that.",
    _LEVEL_LIST,
)
TOOL_LEVEL_OTHER_CHANGE = Message(
    "tools.level.other_change",
    "Its change is no longer the one that was listed. Look at it again.",
    _LEVEL_LIST,
)
TOOL_LEVEL_WHOLE_ALBUM = Message(
    "tools.level.whole_album",
    "Its album shares one gain. Tick every track of the album.",
    _LEVEL_LIST,
)

# Sound workshop -----------------------------------------------------------------------------------

_SOUND = "Sound workshop: change how songs sound, or save them in another format."
_SOUND_GOAL = "Sound workshop. A card on its first view: what a person wants to do."
_SOUND_GOAL_NOTE = "Sound workshop. What the goal on this card does, in one sentence."
_SOUND_STEP = "Sound workshop. The name of a step. Several steps make one new file."
_SOUND_FACT = "Sound workshop. The setting of a step, in very few words on its card."
_SOUND_SETTING = "Sound workshop. A setting of the step that is open."
_SOUND_SONGS = (
    "Sound workshop. Which songs: {songs} in the sentence “Take {songs} and lift the quiet parts.”"
)
_SOUND_CLAUSE = (
    "Sound workshop. One thing that happens to the songs, in the sentence “Take all songs, lift "
    "the quiet parts and save MP3 copies beside the originals.” Starts with a verb, as a request."
)
SOUND_TITLE = Message("tools.sound.title", "Sound workshop", "The name of the tool.")
SOUND_DESCRIPTION = Message(
    "tools.sound.description",
    "Change how your songs sound, or save them in another format.",
    "Under the title of the tool.",
)
SOUND_GOALS = Message("tools.sound.goals", "What do you want to do?", "Above the goals.")
SOUND_RECIPES = Message("tools.sound.recipes", "Your recipes", "Above the saved recipes.")
SOUND_ANOTHER = Message(
    "tools.sound.another", "Another goal", "Button: back to the cards with the goals."
)
SOUND_STEPS = Message("tools.sound.steps", "Steps", "Screen reader: the row of steps.")
SOUND_MARK_KEEPS = Message(
    "tools.sound.mark_keeps",
    "Keeps the sound",
    "Sound workshop. A mark on a step or a song: what you hear stays the same.",
)
SOUND_MARK_CHANGES = Message(
    "tools.sound.mark_changes", "Changes the sound", "Sound workshop. A mark on a step or a song."
)
SOUND_MARK_ADDS = Message(
    "tools.sound.mark_adds",
    "Adds new sound",
    "Sound workshop. A mark on a step or a song: it holds sound that was not recorded.",
)
SOUND_MARK_KEEPS_TIP = Message(
    "tools.sound.mark_keeps_tip",
    "The music in the new file is exactly that of the original.",
    "Tooltip of the mark Keeps the sound.",
)
SOUND_MARK_CHANGES_TIP = Message(
    "tools.sound.mark_changes_tip",
    "The music in the new file is no longer exactly that of the original.",
    "Tooltip of the mark Changes the sound.",
)
SOUND_MARK_ADDS_TIP = Message(
    "tools.sound.mark_adds_tip",
    "The new file holds sound that was never recorded.",
    "Tooltip of the mark Adds new sound.",
)

SOUND_GOAL_EVEN = Message("tools.sound.goal_even", "Same loudness everywhere", _SOUND_GOAL)
SOUND_GOAL_EVEN_NOTE = Message(
    "tools.sound.goal_even_note",
    "Writes loudness tags. Players turn each song up or down with them.",
    _SOUND_GOAL_NOTE,
)
SOUND_GOAL_CAR = Message("tools.sound.goal_car", "Copies for the car", _SOUND_GOAL)
SOUND_GOAL_CAR_NOTE = Message(
    "tools.sound.goal_car_note",
    "MP3 files, equally loud, with the quiet parts lifted.",
    _SOUND_GOAL_NOTE,
)
SOUND_GOAL_PHONE = Message("tools.sound.goal_phone", "Copies for a phone", _SOUND_GOAL)
SOUND_GOAL_PHONE_NOTE = Message(
    "tools.sound.goal_phone_note", "Small MP3 files in a folder of their own.", _SOUND_GOAL_NOTE
)
SOUND_GOAL_FORMAT = Message("tools.sound.goal_format", "Another format", _SOUND_GOAL)
SOUND_GOAL_FORMAT_NOTE = Message(
    "tools.sound.goal_format_note",
    "FLAC copies beside the originals, or any other format.",
    _SOUND_GOAL_NOTE,
)
SOUND_GOAL_SILENCE = Message("tools.sound.goal_silence", "Cut silence", _SOUND_GOAL)
SOUND_GOAL_SILENCE_NOTE = Message(
    "tools.sound.goal_silence_note",
    "Takes long silence away at the start and the end of a song.",
    _SOUND_GOAL_NOTE,
)
SOUND_GOAL_RECORDS = Message("tools.sound.goal_records", "Records and tapes", _SOUND_GOAL)
SOUND_GOAL_RECORDS_NOTE = Message(
    "tools.sound.goal_records_note",
    "Takes away rumble and silence, as FLAC. Clicks and hiss stay.",
    _SOUND_GOAL_NOTE,
)
SOUND_GOAL_DJ = Message("tools.sound.goal_dj", "Ready for DJ players", _SOUND_GOAL)
SOUND_GOAL_DJ_NOTE = Message(
    "tools.sound.goal_dj_note",
    "AIFF files, equally loud and without silence at the start.",
    _SOUND_GOAL_NOTE,
)
SOUND_GOAL_OWN = Message("tools.sound.goal_own", "Build my own", _SOUND_GOAL)
SOUND_GOAL_OWN_NOTE = Message(
    "tools.sound.goal_own_note", "Start empty and add the steps you want.", _SOUND_GOAL_NOTE
)

SOUND_SENTENCE = Message(
    "tools.sound.sentence",
    "Take {songs}, {steps}.",
    "Sound workshop. What will happen, for example: Take all songs, lift the quiet parts and save "
    "MP3 copies beside the originals. {steps} are two or more parts.",
    fields={"songs": "text", "steps": "text"},
)
SOUND_SENTENCE_ONE = Message(
    "tools.sound.sentence_one",
    "Take {songs} and {step}.",
    "Sound workshop. What will happen, when it is one thing: Take all songs and cut silence at "
    "the start and the end.",
    fields={"songs": "text", "step": "text"},
)
SOUND_SENTENCE_NONE = Message(
    "tools.sound.sentence_none",
    "Add the first step.",
    "Sound workshop. In place of the sentence that says what will happen.",
)
SOUND_AND = Message(
    "tools.sound.and",
    "{first} and {last}",
    "Sound workshop. Joins the parts of a sentence. {first} may hold several, with commas.",
    fields={"first": "text", "last": "text"},
)
SOUND_SONGS_SELECTED = Message(
    "tools.sound.songs_selected",
    "the {n} song selected in Library",
    _SOUND_SONGS,
    plural="the {n} songs selected in Library",
    fields={"n": "number"},
)
SOUND_SONGS_ALBUM = Message(
    "tools.sound.songs_album", "the album {name}", _SOUND_SONGS, fields={"name": "text"}
)
SOUND_SONGS_FOLDER = Message(
    "tools.sound.songs_folder",
    "the songs in {folder}",
    _SOUND_SONGS,
    fields={"folder": "text"},
)
SOUND_SONGS_ALL = Message("tools.sound.songs_all", "all songs in the Library", _SOUND_SONGS)
SOUND_SONGS_NONE = Message("tools.sound.songs_none", "the songs you choose", _SOUND_SONGS)

SOUND_DO_CUT = Message("tools.sound.do_cut", "cut silence at the start and the end", _SOUND_CLAUSE)
SOUND_DO_MONO = Message("tools.sound.do_mono", "mix them down to mono", _SOUND_CLAUSE)
SOUND_DO_STEREO = Message("tools.sound.do_stereo", "mix them down to stereo", _SOUND_CLAUSE)
SOUND_DO_RUMBLE = Message(
    "tools.sound.do_rumble",
    "take away what is below {hz} Hz",
    _SOUND_CLAUSE,
    fields={"hz": "number"},
)
SOUND_DO_BASS = Message("tools.sound.do_bass", "take away some bass", _SOUND_CLAUSE)
SOUND_DO_WARMER = Message("tools.sound.do_warmer", "make them sound warmer", _SOUND_CLAUSE)
SOUND_DO_CLEARER = Message("tools.sound.do_clearer", "make them sound clearer", _SOUND_CLAUSE)
SOUND_DO_TONE = Message("tools.sound.do_tone", "change their tone", _SOUND_CLAUSE)
SOUND_DO_RANGE = Message("tools.sound.do_range", "lift the quiet parts", _SOUND_CLAUSE)
SOUND_DO_LOUDNESS = Message("tools.sound.do_loudness", "make all songs equally loud", _SOUND_CLAUSE)
SOUND_DO_LOUDNESS_ALBUM = Message(
    "tools.sound.do_loudness_album", "make all albums equally loud", _SOUND_CLAUSE
)
SOUND_DO_TAGS = Message(
    "tools.sound.do_tags",
    "write tags that make players play them equally loud",
    _SOUND_CLAUSE,
)
SOUND_DO_LIMITER = Message(
    "tools.sound.do_limiter",
    "keep the peaks below {db} dB",
    _SOUND_CLAUSE,
    fields={"db": "text"},
)
SOUND_DO_BESIDE = Message(
    "tools.sound.do_beside", "save copies beside the originals", _SOUND_CLAUSE
)
SOUND_DO_BESIDE_AS = Message(
    "tools.sound.do_beside_as",
    "save {format} copies beside the originals",
    _SOUND_CLAUSE,
    fields={"format": "text"},
)
SOUND_DO_FOLDER = Message(
    "tools.sound.do_folder", "save copies in {folder}", _SOUND_CLAUSE, fields={"folder": "text"}
)
SOUND_DO_FOLDER_AS = Message(
    "tools.sound.do_folder_as",
    "save {format} copies in {folder}",
    _SOUND_CLAUSE,
    fields={"format": "text", "folder": "text"},
)
SOUND_DO_REPLACE = Message(
    "tools.sound.do_replace", "put the results in place of the originals", _SOUND_CLAUSE
)
SOUND_DO_REPLACE_AS = Message(
    "tools.sound.do_replace_as",
    "put {format} files in place of the originals",
    _SOUND_CLAUSE,
    fields={"format": "text"},
)
SOUND_DO_EXPORT = Message(
    "tools.sound.do_export",
    "export copies to {folder}",
    _SOUND_CLAUSE,
    fields={"folder": "text"},
)
SOUND_DO_EXPORT_AS = Message(
    "tools.sound.do_export_as",
    "export {format} copies to {folder}",
    _SOUND_CLAUSE,
    fields={"format": "text", "folder": "text"},
)
SOUND_NO_FOLDER = Message(
    "tools.sound.no_folder",
    "a folder you choose",
    "Sound workshop. {folder} in “save MP3 copies in {folder}”, while no folder is chosen.",
)

SOUND_STEP_CUT = Message("tools.sound.step_cut", "Cut silence", _SOUND_STEP)
SOUND_STEP_CHANNELS = Message("tools.sound.step_channels", "Mono or stereo", _SOUND_STEP)
SOUND_STEP_RUMBLE = Message("tools.sound.step_rumble", "Take away rumble", _SOUND_STEP)
SOUND_STEP_TONE = Message("tools.sound.step_tone", "Tone", _SOUND_STEP)
SOUND_STEP_RANGE = Message("tools.sound.step_range", "Lift quiet parts", _SOUND_STEP)
SOUND_STEP_LOUDNESS = Message("tools.sound.step_loudness", "Same loudness", _SOUND_STEP)
SOUND_STEP_LIMITER = Message("tools.sound.step_limiter", "Peak limit", _SOUND_STEP)
SOUND_STEP_SAVE = Message("tools.sound.step_save", "Save as", _SOUND_STEP)
SOUND_ADD = Message("tools.sound.add", "Add a step", "Sound workshop. Button with a menu.")
SOUND_ADD_TIP = Message(
    "tools.sound.add_tip",
    "BeatNeat puts the steps into the order that is best for the sound.",
    "Tooltip of the button Add a step.",
)
SOUND_TAKE_OUT = Message(
    "tools.sound.take_out", "Take out this step", "Sound workshop. Button below a step's settings."
)
SOUND_STEP_SPOKEN = Message(
    "tools.sound.step_spoken",
    "{name}. {setting}. {mark}.",
    "Screen reader, a step: its name, its setting and what it does to the sound.",
    fields={"name": "text", "setting": "text", "mark": "text"},
)

SOUND_FACT_CUT = Message(
    "tools.sound.fact_cut",
    "From {n} second on",
    _SOUND_FACT,
    plural="From {n} seconds on",
    fields={"n": "number"},
)
SOUND_MONO = Message("tools.sound.mono", "Mono", _SOUND_SETTING)
SOUND_STEREO = Message("tools.sound.stereo", "Stereo", _SOUND_SETTING)
SOUND_BELOW_HZ = Message(
    "tools.sound.below_hz", "Below {hz} Hz", _SOUND_SETTING, fields={"hz": "number"}
)
SOUND_TONE_BASS = Message("tools.sound.tone_bass", "Less bass", _SOUND_SETTING)
SOUND_TONE_WARMER = Message("tools.sound.tone_warmer", "Warmer", _SOUND_SETTING)
SOUND_TONE_CLEARER = Message("tools.sound.tone_clearer", "Clearer", _SOUND_SETTING)
SOUND_TONE_OWN = Message("tools.sound.tone_own", "Own", _SOUND_SETTING)
SOUND_FACT_RANGE = Message(
    "tools.sound.fact_range",
    "Songs over {number} LU",
    _SOUND_FACT + " LU: how far quiet and loud are apart.",
    fields={"number": "text"},
)
SOUND_FACT_RANGE_ALL = Message("tools.sound.fact_range_all", "Every song", _SOUND_FACT)
SOUND_FACT_LOUDNESS = Message(
    "tools.sound.fact_loudness", "{number} LUFS", _SOUND_FACT, fields={"number": "text"}
)
SOUND_FACT_LIMITER = Message(
    "tools.sound.fact_limiter", "{db} dBTP", _SOUND_FACT, fields={"db": "text"}
)
SOUND_FACT_RATE = Message(
    "tools.sound.fact_rate",
    "{format}, {rate} kHz",
    _SOUND_FACT,
    fields={"format": "text", "rate": "text"},
)
SOUND_FACT_KBPS = Message(
    "tools.sound.fact_kbps",
    "{format} {rate} kbps",
    _SOUND_FACT,
    fields={"format": "text", "rate": "number"},
)
SOUND_FACT_QUALITY = Message(
    "tools.sound.fact_quality",
    "{format}, quality {number}",
    _SOUND_FACT,
    fields={"format": "text", "number": "text"},
)
SOUND_FACT_BITS = Message(
    "tools.sound.fact_bits",
    "{format}, {bits} bit",
    _SOUND_FACT,
    fields={"format": "text", "bits": "number"},
)

SOUND_CUT_LEAST = Message("tools.sound.cut_least", "Shortest silence to cut", _SOUND_SETTING)
SOUND_CUT_KEEP = Message("tools.sound.cut_keep", "Silence that stays", _SOUND_SETTING)
SOUND_CUT_LEVEL = Message("tools.sound.cut_level", "Loudest background noise", _SOUND_SETTING)
SOUND_CUT_NOTE = Message(
    "tools.sound.cut_note",
    "Silence inside a song stays. So does a song's own fade-out.",
    _SOUND_SETTING,
)
SOUND_CHANNELS_NOTE = Message(
    "tools.sound.channels_note",
    "Songs with the chosen number of channels or fewer stay as they are.",
    _SOUND_SETTING,
)
SOUND_RUMBLE_NOTE = Message(
    "tools.sound.rumble_note",
    "20 Hz is below the music. 35 Hz takes more rumble away, and the deepest bass with it.",
    _SOUND_SETTING,
)
SOUND_TONE_LOW = Message("tools.sound.tone_low", "Bass", _SOUND_SETTING)
SOUND_TONE_MIDDLE = Message("tools.sound.tone_middle", "Middle", _SOUND_SETTING)
SOUND_TONE_HIGH = Message("tools.sound.tone_high", "Treble", _SOUND_SETTING)
SOUND_TONE_KEPT = Message(
    "tools.sound.tone_kept",
    "A curve with {n} bend. Bass, Middle and Treble replace it.",
    _SOUND_SETTING + " A curve that this page did not make.",
    plural="A curve with {n} bends. Bass, Middle and Treble replace it.",
    fields={"n": "number"},
)
SOUND_TONE_CURVE = Message(
    "tools.sound.tone_curve",
    "Tone curve: {low} dB at 60 Hz, {middle} dB at 1,000 Hz, {high} dB at 10,000 Hz",
    "Screen reader: the picture of a tone curve.",
    fields={"low": "text", "middle": "text", "high": "text"},
)
SOUND_RANGE_HOW = Message("tools.sound.range_how", "How much", _SOUND_SETTING)
SOUND_RANGE_HALF = Message("tools.sound.range_half", "Some", _SOUND_SETTING)
SOUND_RANGE_THIRD = Message("tools.sound.range_third", "A lot", _SOUND_SETTING)
SOUND_RANGE_OVER = Message("tools.sound.range_over", "Only songs over", _SOUND_SETTING)
SOUND_RANGE_NOTE = Message(
    "tools.sound.range_note",
    "Brings quiet and loud closer together. LU says how far they are apart: classical music "
    "often has 15 LU, pop 6. With 0 LU every song is changed.",
    _SOUND_SETTING,
)
SOUND_LOUDNESS_OFF = Message("tools.sound.loudness_off", "Leave songs closer than", _SOUND_SETTING)
SOUND_LOUDNESS_NOTE = Message(
    "tools.sound.loudness_note",
    "The new files hold the new loudness themselves, so every player plays them alike.",
    _SOUND_SETTING,
)
SOUND_LIMITER_NOTE = Message(
    "tools.sound.limiter_note",
    "Turns only the loudest moments down, so that a louder song doesn't clip.",
    _SOUND_SETTING,
)
SOUND_SAVE_FORMAT = Message("tools.sound.save_format", "Format", _SOUND_SETTING)
SOUND_SAVE_QUALITY = Message("tools.sound.save_quality", "Quality", _SOUND_SETTING)
SOUND_SAVE_USUAL = Message("tools.sound.save_usual", "The usual one", _SOUND_SETTING)
SOUND_SAVE_KBPS = Message(
    "tools.sound.save_kbps", "{rate} kbps", _SOUND_SETTING, fields={"rate": "number"}
)
SOUND_SAVE_RATE = Message("tools.sound.save_rate", "Sample rate", _SOUND_SETTING)
SOUND_SAVE_BITS = Message("tools.sound.save_bits", "Bit depth", _SOUND_SETTING)
SOUND_SAVE_KEEP = Message("tools.sound.save_keep", "As the original", _SOUND_SETTING)
SOUND_SAVE_CAP = Message(
    "tools.sound.save_cap", "{rate} kHz at most", _SOUND_SETTING, fields={"rate": "text"}
)
SOUND_SAVE_RAISE = Message(
    "tools.sound.save_raise", "Raise to {rate} kHz", _SOUND_SETTING, fields={"rate": "text"}
)
SOUND_SAVE_BITS_CAP = Message(
    "tools.sound.save_bits_cap", "{bits} bit at most", _SOUND_SETTING, fields={"bits": "number"}
)
SOUND_SAVE_RAISE_NOTE = Message(
    "tools.sound.save_raise_note",
    "A higher sample rate makes larger files. It adds no detail.",
    _SOUND_SETTING,
)
SOUND_SAVE_LOSSY_NOTE = Message(
    "tools.sound.save_lossy_note",
    "Smaller files. They no longer hold every detail of the original.",
    _SOUND_SETTING,
)
SOUND_SAVE_LOSSLESS_NOTE = Message(
    "tools.sound.save_lossless_note",
    "Holds everything the original has. It can't bring back what an MP3 left out.",
    _SOUND_SETTING,
)

SOUND_WHERE = Message("tools.sound.where", "Where the result goes", _SOUND_SETTING)
SOUND_WHERE_BESIDE = Message("tools.sound.where_beside", "Beside the originals", _SOUND_SETTING)
SOUND_WHERE_FOLDER = Message("tools.sound.where_folder", "In another folder", _SOUND_SETTING)
SOUND_WHERE_REPLACE = Message(
    "tools.sound.where_replace", "In place of the originals", _SOUND_SETTING
)
SOUND_WHERE_EXPORT = Message(
    "tools.sound.where_export", "Exported, outside the Library", _SOUND_SETTING
)
SOUND_WHERE_BESIDE_NOTE = Message(
    "tools.sound.where_beside_note", "The originals stay as they are.", _SOUND_SETTING
)
SOUND_WHERE_FOLDER_NOTE = Message(
    "tools.sound.where_folder_note",
    "In the same subfolders as in the Library. The originals stay as they are.",
    _SOUND_SETTING,
)
SOUND_WHERE_REPLACE_NOTE = Message(
    "tools.sound.where_replace_note",
    "BeatNeat backs each original up first.",
    _SOUND_SETTING,
)
SOUND_WHERE_EXPORT_NOTE = Message(
    "tools.sound.where_export_note",
    "The Library doesn't list these copies. The originals stay as they are.",
    _SOUND_SETTING,
)
SOUND_WHERE_ALBUMS = Message(
    "tools.sound.where_albums", "Folders by artist and album", _SOUND_SETTING
)
SOUND_FOLDER = Message("tools.sound.folder", "Folder for the new files", _SOUND_SETTING)
SOUND_WHICH = Message("tools.sound.which", "Which songs", "Heading of the settings.")
SOUND_CHOOSE = Message(
    "tools.sound.choose",
    "Choose a folder or an album, or all songs.",
    "Beside Check, which is off.",
)
SOUND_FOLDER_MISSING = Message(
    "tools.sound.folder_missing", "Choose the folder for the new files.", "Refusal at Check."
)
# Sentences of the service. The page finds them by their English words (sound_words.py), so both
# places have to say the same.
SOUND_SAID_REACH = Message(
    "tools.sound.said_reach",
    "BeatNeat can't reach {place}. Turn on the drive or the share, or choose another folder.",
    "Sound workshop. Beside Check, which is off. The place is a drive such as E:\\ or a share.",
    fields={"place": "text"},
)
SOUND_SAID_GONE = Message(
    "tools.sound.said_gone",
    "The file isn't there now. Turn on its drive or share, or scan its folder if you moved the "
    "file.",
    "Sound workshop. Why a song can't be done.",
)
SOUND_SAID_CHANNELS = Message(
    "tools.sound.said_channels",
    "{format} holds {most} channels and this song has {channels}. Add “Mono or stereo”.",
    "Sound workshop. Why a song can't be done, such as one with 5.1 sound as MP3. The quoted words "
    "are the name of a step.",
    fields={"format": "text", "most": "text", "channels": "text"},
)
_SOUND_MARKS = (
    "Sound workshop. A note on a song, before and after the new file is written. Chapter marks are "
    "the places in a long song or a book to which a player can jump. "
)
SOUND_SAID_MARKS_PICTURES = Message(
    "tools.sound.said_marks_pictures",
    "The chapter pictures make the new file about {n} MB larger, "
    "because an MP3 keeps a copy for each chapter.",
    _SOUND_MARKS + "How much extra space the copies take, in megabytes.",
    fields={"n": "text"},
)
SOUND_SAID_MARKS_FULL = Message(
    "tools.sound.said_marks_full",
    "The chapter pictures take up more room than an MP3 can hold.",
    _SOUND_MARKS + "Why this song can't be saved as MP3.",
)
SOUND_SAID_MARKS_LATE = Message(
    "tools.sound.said_marks_late",
    "A chapter mark comes too late for an M4A file.",
    _SOUND_MARKS + "Why this song can't be saved as AAC or ALAC.",
)
SOUND_SAID_MARKS_LOST = Message(
    "tools.sound.said_marks_lost",
    "{n} chapter mark can't be kept in this format.",
    _SOUND_MARKS + "The new format, such as WAV, has no place for them.",
    plural="The {n} chapter marks can't be kept in this format.",
    fields={"n": "number"},
)
SOUND_SAID_MARKS_CUT = Message(
    "tools.sound.said_marks_cut",
    "{n} chapter mark begins or ends at the cut now.",
    _SOUND_MARKS + "Silence was cut off the song, and a part of these chapters with it.",
    plural="{n} chapter marks begin or end at the cut now.",
    fields={"n": "number"},
)
SOUND_SAID_MARKS_GONE = Message(
    "tools.sound.said_marks_gone",
    "{n} chapter mark lies in the part that is cut away and goes with it.",
    _SOUND_MARKS + "Silence was cut off the song, and these whole chapters with it.",
    plural="{n} chapter marks lie in the part that is cut away and go with it.",
    fields={"n": "number"},
)
TRIM_MARKS = Message(
    "tools.trim.marks",
    "Chapter marks",
    "Trim song starts and ends. A row of the question before a song is cut. The next column says "
    "that they move with the music.",
)
TRIM_MARKS_MOVED = Message(
    "tools.trim.marks_moved",
    "Move with the music",
    "Trim song starts and ends. What happens to the chapter marks of a song that is cut.",
)
SOUND_SAID_MARKS_UNREADABLE = Message(
    "tools.sound.said_marks_unreadable",
    "Its chapter marks can't be read, so they can't move with the cut.",
    _SOUND_MARKS + "Why a song that would be cut is left as it is.",
)
SOUND_SAID_ODD = Message(
    "tools.sound.said_odd",
    "Something in this song can't be written, so the song stays as it is.",
    "Sound workshop and Convert songs. Why one song of a run was not written: its tags hold a "
    "value that no format foresees.",
)

SOUND_RECIPE = Message(
    "tools.sound.recipe", "Recipe", "Sound workshop. Button with a menu: save or delete a recipe."
)
SOUND_RECIPE_SAVE = Message(
    "tools.sound.recipe_save", "Save these steps as a recipe…", "Menu entry."
)
SOUND_RECIPE_UPDATE = Message(
    "tools.sound.recipe_update", "Save into “{name}”", "Menu entry.", fields={"name": "text"}
)
SOUND_RECIPE_DELETE = Message(
    "tools.sound.recipe_delete", "Delete “{name}”…", "Menu entry.", fields={"name": "text"}
)
SOUND_RECIPE_NAME = Message("tools.sound.recipe_name", "Name of the recipe", "Small window.")
SOUND_RECIPE_SAVED = Message(
    "tools.sound.recipe_saved",
    "Saved as “{name}”.",
    "Card above the songs.",
    fields={"name": "text"},
)
SOUND_RECIPE_DELETED = Message(
    "tools.sound.recipe_deleted",
    "Deleted “{name}”. No song changed.",
    "Card above the songs.",
    fields={"name": "text"},
)
SOUND_RECIPE_DELETE_ASK = Message(
    "tools.sound.recipe_delete_ask",
    "Delete the recipe “{name}”? Songs made with it stay.",
    "Question.",
    fields={"name": "text"},
)
SOUND_RECIPE_EXISTS = Message(
    "tools.sound.recipe_exists",
    "There is a recipe “{name}” already. Choose another name.",
    "Red card.",
    fields={"name": "text"},
)
SOUND_RECIPE_BROKEN = Message(
    "tools.sound.recipe_broken",
    "This recipe can't be read. Choose it to delete it.",
    "On the card of a saved recipe, below its name.",
)
SOUND_RECIPES_UNREAD = Message(
    "tools.sound.recipes_unread",
    "Your recipes could not be read: {detail}",
    "Below the goals.",
    fields={"detail": "text"},
)
SOUND_RECIPE_FAILED = Message(
    "tools.sound.recipe_failed",
    "The recipe was not changed: {detail}",
    "Red card.",
    fields={"detail": "text"},
)
SOUND_RECIPE_DELETE_NOW = Message("tools.sound.recipe_delete_now", "Delete recipe", "Button.")
SOUND_STEP_MISSING = Message(
    "tools.sound.step_missing",
    "{name} (not with this FFmpeg)",
    "Sound workshop. A menu entry that is off: the ffmpeg of this computer lacks a part.",
    fields={"name": "text"},
)
SOUND_STEPS_MISSING = Message(
    "tools.sound.steps_missing",
    "The FFmpeg on this computer can't do this: {steps}.",
    "Beside Check, which is off. {steps} are names of steps.",
    fields={"steps": "text"},
)

_SOUND_SONG = "Sound workshop. The songs that were checked."
_SOUND_ASK = "Sound workshop. The question before anything is written."
_SOUND_PICTURE = "Sound workshop. The picture of one song, now and after."
SOUND_COUNT = Message(
    "tools.sound.count",
    "{n} song chosen",
    "Before the check.",
    plural="{n} songs chosen",
    fields={"n": "number"},
)
SOUND_COUNT_SAME = Message(
    "tools.sound.count_same",
    "{n} has this format already",
    "Before the check, after: 12 songs chosen.",
    plural="{n} have this format already",
    fields={"n": "number"},
)
SOUND_COUNT_SURROUND = Message(
    "tools.sound.count_surround",
    "{n} song has more than two channels. This FFmpeg can do “{step}” only if the song says which "
    "loudspeakers they belong to. If not, it stays as it is.",
    "Before the check, beside the button. Step: Lift quiet parts.",
    plural="{n} songs have more than two channels. This FFmpeg can do “{step}” only in songs that "
    "say which loudspeakers they belong to. The others stay as they are.",
    fields={"n": "number", "step": "text"},
)
SOUND_ALL_SAME = Message(
    "tools.sound.all_same",
    "These songs have this format already. There is nothing to do.",
    "Beside Check, which is off.",
)
WORKSHOP_EMPTY = Message(
    "tools.sound.empty",
    "Choose the songs, then press Check. Each one is listed here with what happens to it.",
    "In the empty table.",
)
SOUND_WAITING = Message(
    "tools.sound.waiting", "The first songs appear in a moment.", "In the empty table."
)
SOUND_LISTING = Message("tools.sound.listing", "Listing the songs…", "For a moment.")
SOUND_NOT_LISTED = Message(
    "tools.sound.not_listed",
    "The songs could not be listed: {detail}",
    "Red card.",
    fields={"detail": "text"},
)
SOUND_NOT_CHECKED = Message(
    "tools.sound.not_checked", "Not checked yet", "Headline above the songs."
)
SOUND_NOTE = Message(
    "tools.sound.note", "The check reads your songs. No file changes.", "Under the headline."
)
SOUND_CHECK = Message("tools.sound.check", "Check", "Button: reads the songs, writes nothing.")
SOUND_CHECK_AGAIN = Message("tools.sound.check_again", "Check again", "Button.")
SOUND_CHECK_TIP = Message(
    "tools.sound.check_tip",
    "Works out what happens to each song. No file changes.",
    "Tooltip of Check.",
)
SOUND_CHECKING = Message("tools.sound.checking", "Checking the songs", _SOUND)
SOUND_PAUSED = Message("tools.sound.paused", "The check is paused", _SOUND)
SOUND_CANCELLED = Message(
    "tools.sound.cancelled", "The check was cancelled. No file changed.", _SOUND
)
SOUND_CHECKED = Message(
    "tools.sound.checked",
    "{n} song checked",
    "Headline above the songs.",
    plural="{n} songs checked",
    fields={"n": "number"},
)
SOUND_CHECKED_WHEN = Message(
    "tools.sound.checked_when",
    "Checked {when}",
    "Under the headline. For example: Checked 3 days ago.",
    fields={"when": "text"},
)
SOUND_LATEST = Message("tools.sound.latest", "Show the last check", "Button below the settings.")
SOUND_LATEST_TIP = Message(
    "tools.sound.latest_tip",
    "BeatNeat keeps what it found. Open it without checking again.",
    "Tooltip.",
)
SOUND_NO_LATEST = Message("tools.sound.no_latest", "Nothing was checked yet.", "Card.")
SOUND_NEWER = Message(
    "tools.sound.newer",
    "A newer check is not finished.",
    "Card above an older check, with a button that opens the newer one.",
)
SOUND_FIRST = Message(
    "tools.sound.first",
    "Check first to see what happens to each song.",
    "Beside the button that writes, which is off.",
)
SOUND_OTHER_SONGS = Message(
    "tools.sound.other_songs",
    "You chose other songs. Check them, or go back to the songs in the list.",
    "Beside the button that writes, which is off.",
)
SOUND_OTHER_STEPS = Message(
    "tools.sound.other_steps",
    "The steps changed. Check again to see what they do now.",
    "Beside the button that writes, which is off.",
)
SOUND_TRIM_LENGTHS = Message(
    "tools.sound.trim_lengths",
    "Silence of {least} s or more is cut to {keep} s. Quieter than {level} dB counts as silence. "
    "Settings has these values.",
    "Sound workshop, cutting silence in place: below the choice of songs.",
    fields={"least": "text", "keep": "text", "level": "text"},
)
SOUND_TRIM_OTHER_LENGTHS = Message(
    "tools.sound.trim_other_lengths",
    "The values of these steps are for new files only.",
    "Sound workshop, after the values that Settings has: the chosen steps have others.",
)
SOUND_TRIM_UNREAD = Message(
    "tools.sound.trim_unread",
    "Only the {n} file that could not be read last time",
    "Sound workshop, cutting silence in place: a tick box below the choice of songs.",
    plural="Only the {n} files that could not be read last time",
    fields={"n": "number"},
)
SOUND_TRIM_NONE = Message(
    "tools.sound.trim_none",
    "No MP3, FLAC, WAV or AIFF file is among these songs. Other formats need “Save as” as a "
    "step too.",
    "Sound workshop, cutting silence in place: why nothing is read.",
)
SOUND_ELSEWHERE = Message(
    "tools.sound.elsewhere",
    "Audio leveling or Trim does this. Open it from the list of tools, or add another step.",
    "Beside Check, which is off.",
)
SOUND_NOTHING_READ = Message(
    "tools.sound.nothing_read",
    "No song could be checked.",
    "Beside the button that writes, which is off.",
)
SOUND_NOTHING_THERE = Message(
    "tools.sound.nothing_there",
    "Nothing to do for the {n} song that was checked.",
    "Beside the button that writes, which is off, when other songs could not be checked.",
    plural="Nothing to do for the {n} songs that were checked.",
    fields={"n": "number"},
)
SOUND_ESTIMATE_NEW = Message(
    "tools.sound.estimate_new",
    "About {size} in new files",
    "Sound workshop. A part of a line, such as: 3 of 3 songs can be checked · about 42 MB in "
    "new files.",
    fields={"size": "text"},
)

SOUND_COLUMN_SONG = Message("tools.sound.column_song", "Song", _SOUND_SONG)
SOUND_COLUMN_NOW = Message("tools.sound.column_now", "Now", _SOUND_SONG)
SOUND_COLUMN_DONE = Message("tools.sound.column_done", "What happens", _SOUND_SONG)
SOUND_COLUMN_NEW = Message("tools.sound.column_new", "New file", _SOUND_SONG)
SOUND_COLUMN_MARK = Message("tools.sound.column_mark", "Sound", _SOUND_SONG)
SOUND_CHIP_WRITE = Message("tools.sound.chip_write", "To save", _SOUND_SONG)
SOUND_CHIP_WRITE_TIP = Message(
    "tools.sound.chip_write_tip", "Songs that get a new file.", "Tooltip."
)
SOUND_CHIP_COPY = Message("tools.sound.chip_copy", "Copied as they are", _SOUND_SONG)
SOUND_CHIP_COPY_TIP = Message(
    "tools.sound.chip_copy_tip",
    "The steps have nothing to do here. The new file is an exact copy.",
    "Tooltip.",
)
SOUND_CHIP_HELD = Message("tools.sound.chip_held", "Held back", _SOUND_SONG)
SOUND_CHIP_HELD_TIP = Message(
    "tools.sound.chip_held_tip", "Something has to be settled first. Each says what.", "Tooltip."
)
SOUND_CHIP_REFUSED = Message("tools.sound.chip_refused", "Can't be done", _SOUND_SONG)
SOUND_CHIP_REFUSED_TIP = Message("tools.sound.chip_refused_tip", "Each song says why.", "Tooltip.")
SOUND_CHIP_UNNEEDED = Message("tools.sound.chip_unneeded", "Nothing to do", _SOUND_SONG)
SOUND_CHIP_UNNEEDED_TIP = Message(
    "tools.sound.chip_unneeded_tip",
    "These songs stay as they are. A very large check only counts them.",
    "Tooltip.",
)
SOUND_CHIP_WRITTEN = Message("tools.sound.chip_written", "Saved", _SOUND_SONG)
SOUND_CHIP_WRITTEN_TIP = Message(
    "tools.sound.chip_written_tip", "Written on this page.", "Tooltip."
)
SOUND_LEFT_HELD = Message(
    "tools.sound.left_held",
    "{n} held back",
    "Under the headline.",
    plural="{n} held back",
    fields={"n": "number"},
)
SOUND_LEFT_REFUSED = Message(
    "tools.sound.left_refused",
    "{n} can't be done",
    "Under the headline.",
    plural="{n} can't be done",
    fields={"n": "number"},
)
SOUND_COPIED = Message("tools.sound.copied", "Copied as it is", _SOUND_SONG)
SOUND_SAVED = Message("tools.sound.saved", "Saved", _SOUND_SONG)
SOUND_NEW_SIZE = Message(
    "tools.sound.new_size",
    "{format}, about {size}",
    _SOUND_SONG,
    fields={"format": "text", "size": "text"},
)
SOUND_BITS_RATE = Message(
    "tools.sound.bits_rate",
    "{bits} bit, {rate} kHz",
    _SOUND_SONG,
    fields={"bits": "number", "rate": "text"},
)
SOUND_FACT_FORMAT = Message("tools.sound.fact_format", "Format", _SOUND_SONG)
SOUND_FACT_FILE = Message("tools.sound.fact_file", "New file", _SOUND_SONG)
SOUND_FACT_SOUND = Message("tools.sound.fact_sound", "Sound", _SOUND_SONG)
SOUND_FACT_LEFT = Message(
    "tools.sound.fact_left",
    "Left out: {reason}",
    _SOUND_SONG + " Beside the name of a step that is not done to this song.",
    fields={"reason": "text"},
)
SOUND_SONG_NO_UNDO = Message(
    "tools.sound.song_no_undo", "There is no Undo for this song.", _SOUND_SONG
)
SOUND_PLAY_NEW = Message("tools.sound.play_new", "Play the new file", "Button.")

SOUND_SILENT_SONG = Message("tools.sound.silent_song", "This song is silent.", _SOUND_PICTURE)
SOUND_LOST_MIX = Message(
    "tools.sound.lost_mix",
    "Mixing the channels would leave this song almost silent.",
    _SOUND_PICTURE,
)
SOUND_MISSED = Message(
    "tools.sound.missed",
    "The target can't be reached. The result is {level} LUFS.",
    _SOUND_PICTURE,
    fields={"level": "text"},
)
SOUND_ESTIMATES = Message(
    "tools.sound.estimates",
    "The new sound levels are estimates until the file is saved.",
    _SOUND_PICTURE,
)
SOUND_RETRY = Message(
    "tools.sound.retry",
    "Saved {db} dB quieter to keep peaks below the limit.",
    _SOUND_PICTURE,
    fields={"db": "text"},
)
WORKSHOP_UNKNOWN = Message("tools.sound.unknown", "Not known", _SOUND_PICTURE)
SOUND_PICTURE_LOUDNESS = Message("tools.sound.picture_loudness", "Loudness", _SOUND_PICTURE)
SOUND_PICTURE_PEAK = Message("tools.sound.picture_peak", "Highest peak", _SOUND_PICTURE)
SOUND_PICTURE_RANGE = Message("tools.sound.picture_range", "Quiet to loud", _SOUND_PICTURE)
SOUND_PICTURE_LENGTH = Message("tools.sound.picture_length", "Length", _SOUND_PICTURE)
SOUND_PICTURE_SPOKEN = Message(
    "tools.sound.picture_spoken",
    "{name}: {now}, then {after}",
    "Screen reader: one value of a song, now and after. Loudness: -23 LUFS, then -14 LUFS",
    fields={"name": "text", "now": "text", "after": "text"},
)
SOUND_PICTURE_ONLY = Message(
    "tools.sound.picture_only",
    "{name}: {now}",
    "Screen reader: one value of a song now. The new one is not known yet.",
    fields={"name": "text", "now": "text"},
)

SOUND_ASK_COPIES = Message(
    "tools.sound.ask_copies",
    "Save {n} new file?",
    _SOUND_ASK,
    plural="Save {n} new files?",
    fields={"n": "number"},
)
SOUND_ASK_REPLACE = Message(
    "tools.sound.ask_replace",
    "Replace {n} song?",
    _SOUND_ASK,
    plural="Replace {n} songs?",
    fields={"n": "number"},
)
SOUND_ASK_ROOM = Message(
    "tools.sound.ask_room",
    "About {new} in new files. {free} are free there.",
    _SOUND_ASK,
    fields={"new": "text", "free": "text"},
)
SOUND_ASK_NEW = Message(
    "tools.sound.ask_new", "About {new} in new files.", _SOUND_ASK, fields={"new": "text"}
)
SOUND_ASK_BACKUPS = Message(
    "tools.sound.ask_backups",
    "About {size} in backups of the originals.",
    _SOUND_ASK,
    fields={"size": "text"},
)
SOUND_ASK_NO_ROOM = Message(
    "tools.sound.ask_no_room",
    "There may not be enough room: about {need} are needed and {free} are free.",
    _SOUND_ASK,
    fields={"need": "text", "free": "text"},
)
SOUND_ASK_CHANGES = Message(
    "tools.sound.ask_changes",
    "{n} song sounds different after this.",
    _SOUND_ASK,
    plural="{n} songs sound different after this.",
    fields={"n": "number"},
)
SOUND_ASK_ADDS = Message(
    "tools.sound.ask_adds",
    "{n} song gets sound that was never recorded.",
    _SOUND_ASK,
    plural="{n} songs get sound that was never recorded.",
    fields={"n": "number"},
)
SOUND_ASK_NOTE = Message(
    "tools.sound.ask_note",
    "{n} song: {detail}",
    _SOUND_ASK + " {detail} is a sentence, such as: The chapters can't go along.",
    plural="{n} songs: {detail}",
    fields={"n": "number", "detail": "text"},
)
SOUND_ASK_MORE_NOTES = Message(
    "tools.sound.ask_more_notes",
    "{n} more kind of note: each song in the list says its own.",
    _SOUND_ASK,
    plural="{n} more kinds of notes: each song in the list says its own.",
    fields={"n": "number"},
)
SOUND_ASK_BACKUP = Message(
    "tools.sound.ask_backup", "Keep a verified copy of each original.", _SOUND_ASK
)
SOUND_ASK_VERIFY = Message(
    "tools.sound.ask_verify",
    "Read each new file again and compare it before it takes its place.",
    _SOUND_ASK,
)
SOUND_ASK_UNDO_REPLACE = Message(
    "tools.sound.ask_undo_replace", "Undo brings the originals back.", _SOUND_ASK
)
SOUND_ASK_UNDO_COPIES = Message(
    "tools.sound.ask_undo_copies",
    "Undo takes the new files away. The originals stay as they are.",
    _SOUND_ASK,
)
SOUND_ASK_UNDO_SOME = Message(
    "tools.sound.ask_undo_some",
    "{n} of these songs has no Undo.",
    _SOUND_ASK,
    plural="{n} of these songs have no Undo.",
    fields={"n": "number"},
)
SOUND_ASK_UNDO_NOT_ALL = Message(
    "tools.sound.ask_undo_not_all", "Not all of these songs have an Undo.", _SOUND_ASK
)
SOUND_ASK_UNDO_NONE = Message("tools.sound.ask_undo_none", "There is no Undo for this.", _SOUND_ASK)
SOUND_APPLY_COPIES = Message(
    "tools.sound.apply_copies",
    "Save {n} new file…",
    "Button. It asks before anything is written.",
    plural="Save {n} new files…",
    fields={"n": "number"},
)
SOUND_APPLY_REPLACE = Message(
    "tools.sound.apply_replace",
    "Replace {n} song…",
    "Button. It asks before anything is written.",
    plural="Replace {n} songs…",
    fields={"n": "number"},
)
SOUND_APPLY_NOTE = Message(
    "tools.sound.apply_note", "You see everything once more before it is written.", "Beside it."
)
SOUND_APPLY_NO_UNDO = Message(
    "tools.sound.apply_no_undo",
    "{n} of the ticked songs has no Undo.",
    "Beside the button that writes.",
    plural="{n} of the ticked songs have no Undo.",
    fields={"n": "number"},
)
SOUND_NOTHING = Message(
    "tools.sound.nothing",
    "None of the ticked songs can be written now. No file changed.",
    "Red card.",
)
SOUND_DONE_COPIES = Message(
    "tools.sound.done_copies",
    "Saved {n} new file.",
    "Card after writing.",
    plural="Saved {n} new files.",
    fields={"n": "number"},
)
SOUND_DONE_REPLACE = Message(
    "tools.sound.done_replace",
    "Replaced {n} song.",
    "Card after writing.",
    plural="Replaced {n} songs.",
    fields={"n": "number"},
)
SOUND_UNDO_ASK_REPLACE = Message(
    "tools.sound.undo_ask_replace",
    "{n} original comes back, exactly as it was.",
    "Question before Undo.",
    plural="{n} originals come back, exactly as they were.",
    fields={"n": "number"},
)
SOUND_UNDOING = Message("tools.sound.undoing", "Undoing", "Above the bar while Undo runs.")
SOUND_UNDONE_COPIES = Message(
    "tools.sound.undone_copies",
    "Took {n} new file away.",
    "Card after Undo.",
    plural="Took {n} new files away.",
    fields={"n": "number"},
)
SOUND_UNDONE_REPLACE = Message(
    "tools.sound.undone_replace",
    "Brought {n} original back.",
    "Card after Undo.",
    plural="Brought {n} originals back.",
    fields={"n": "number"},
)
SOUND_UNDO_ASK_COPIES = Message(
    "tools.sound.undo_ask_copies",
    "{n} new file goes away. Its original stays as it is.",
    "Question before Undo.",
    plural="{n} new files go away. Their originals stay as they are.",
    fields={"n": "number"},
)
SOUND_UNDO_GUARD = Message(
    "tools.sound.undo_guard",
    "Check each file before it is touched. One that changed since stays.",
    "Question before Undo.",
)

# Trim --------------------------------------------------------------------------------------------

TRIM_NEEDS_FFMPEG = Message(
    "tools.trim.needs_ffmpeg",
    "Before checking for silence, choose FFmpeg in Settings → Audio and formats → "
    "Formats and conversion.",
    "Trim cannot check for silence until FFmpeg is available.",
)

TRIM_SUBTITLE = Message(
    "tools.trim.subtitle",
    "Listen to each song BeatNeat would cut, then trim the ones you mark",
    "Trim song starts and ends, the line below the title.",
)
TRIM_LIBRARY_NOTE = Message(
    "tools.trim.library_note",
    "Every song in it.",
    "Trim song starts and ends, what the card Entire Library covers.",
)
TRIM_SELECTED = Message(
    "tools.trim.selected",
    "Selected in Library",
    "Trim song starts and ends, card: look at the tracks selected there.",
)
TRIM_SELECTED_NOTE = Message(
    "tools.trim.selected_note",
    "Only the tracks you selected there.",
    "Trim song starts and ends, what the card Selected in Library covers. The number of "
    "tracks stands before it.",
)
TRIM_UNREADABLE = Message(
    "tools.trim.unreadable",
    "Couldn't be read last time",
    "Trim song starts and ends, card: look at these files again.",
)
TRIM_UNREADABLE_NOTE = Message(
    "tools.trim.unreadable_note",
    "Reads these files once more.",
    "Trim song starts and ends, what the card Couldn't be read last time covers. The number "
    "of files stands before it.",
)
TRIM_COVERAGE = Message(
    "tools.trim.coverage",
    "MP3, FLAC, WAV and AIFF · files that did not change are not read again",
    "Trim song starts and ends, below the cards that choose where to look.",
)
TRIM_HELP_TOTALS = Message(
    "tools.trim.help_totals",
    "This check counts only the latest attempt. Library includes songs from earlier checks.",
    "Help for a retry of unreadable songs.",
)
TRIM_THIS_CHECK = Message(
    "tools.trim.this_check",
    "This check · {result}",
    "Files read and songs found during this attempt only.",
    fields={"result": "text"},
)
TRIM_LIBRARY = Message(
    "tools.trim.library",
    "Library · {files}",
    "All files with readings across checks, beside the songs still to decide.",
    fields={"files": "text"},
)
TRIM_TO_DECIDE = Message(
    "tools.trim.to_decide",
    "{n} song to decide",
    "Trim song starts and ends, how many songs were found.",
    plural="{n} songs to decide",
    fields={"n": "number"},
)
TRIM_TO_DECIDE_SO_FAR = Message(
    "tools.trim.to_decide_so_far",
    "{n} song to decide so far",
    "Trim song starts and ends, how many songs were found while the look goes on.",
    plural="{n} songs to decide so far",
    fields={"n": "number"},
)
TRIM_LAST_LOOK = Message(
    "tools.trim.last_look",
    "last look {when}",
    "Trim song starts and ends, in the line about the last look. For example: last look 2 h ago.",
    fields={"when": "text"},
)
TRIM_SURE_NOTE = Message(
    "tools.trim.sure_note",
    "Exact silence. Only silence goes.",
    "Trim song starts and ends, what the group Sure holds.",
)
TRIM_LIKELY_NOTE = Message(
    "tools.trim.likely_note",
    "Near silence with faint noise. Listen first.",
    "Trim song starts and ends, what the group Likely holds.",
)
TRIM_CHECK_NOTE = Message(
    "tools.trim.check_note",
    "Maybe another song at an end, or a click or hum. Only you can tell.",
    "Trim song starts and ends, what the group Check it yourself holds.",
)
TRIM_SAFE = Message(
    "tools.trim.safe",
    "Nothing is cut until you confirm it. Live recordings, albums that play on, other "
    "versions and speech are left alone.",
    "Trim song starts and ends, below the groups of songs.",
)
TRIM_START = Message(
    "tools.trim.start",
    "Start listening",
    "Trim song starts and ends, button: opens the first song found.",
)
TRIM_GO_ON = Message(
    "tools.trim.go_on",
    "Go on listening",
    "Trim song starts and ends, button: back to the songs after a trim.",
)
TRIM_OVERVIEW = Message(
    "tools.trim.overview",
    "Where to look",
    "Trim song starts and ends, button: back from a song to where to look and what was found.",
)
TRIM_OVERVIEW_TIP = Message(
    "tools.trim.overview_tip",
    "Shows where to look and how many songs were found. The songs you marked stay marked.",
    "Trim song starts and ends, tooltip of the button Where to look.",
)
TRIM_PLACE = Message(
    "tools.trim.place",
    "Song {number} of {total}",
    "Trim song starts and ends, which song of the list is shown.",
    fields={"number": "number", "total": "number"},
)
TRIM_PREVIOUS = Message(
    "tools.trim.previous",
    "Previous",
    "Trim song starts and ends, button: the song before this one.",
)
TRIM_PREVIOUS_NAME = Message(
    "tools.trim.previous_name",
    "Previous song",
    "Trim song starts and ends, name of the button Previous for a screen reader.",
)
TRIM_NEXT = Message(
    "tools.trim.next",
    "Next",
    "Trim song starts and ends, button: the song after this one.",
)
TRIM_NEXT_NAME = Message(
    "tools.trim.next_name",
    "Next song",
    "Trim song starts and ends, name of the button Next for a screen reader.",
)
TRIM_KEY_TIP = Message(
    "tools.trim.key_tip",
    "{action} ({key})",
    "Trim song starts and ends, tooltip: what a button does and its key.",
    fields={"action": "text", "key": "text"},
)
TRIM_KEY_DETAIL = Message(
    "tools.trim.key_detail",
    "{action} ({key}): {detail}",
    "Trim song starts and ends, tooltip: what a button does, its key, and what that means.",
    fields={"action": "text", "key": "text", "detail": "text"},
)
TRIM_UNLESS = Message(
    "tools.trim.unless",
    "This file can't be marked to trim until you tick this. The other copy stays as it is.",
    "Trim song starts and ends, tooltip of Trim this file anyway.",
)
TRIM_NO_CUT_START = Message(
    "tools.trim.no_cut_start",
    "Start: nothing to cut",
    "Trim song starts and ends, heading of an end that stays.",
)
TRIM_NO_CUT_END = Message(
    "tools.trim.no_cut_end",
    "End: nothing to cut",
    "Trim song starts and ends, heading of an end that stays.",
)
TRIM_OVERLAP_START = Message(
    "tools.trim.overlap_start",
    "Up to {seconds} s of this song's own start may go with it. Move the line left to keep more.",
    "Trim song starts and ends, below the picture of the start.",
    fields={"seconds": "text"},
)
TRIM_OVERLAP_END = Message(
    "tools.trim.overlap_end",
    "Up to {seconds} s of this song's own ending may go with it. Move the line right to keep more.",
    "Trim song starts and ends, below the picture of the end.",
    fields={"seconds": "text"},
)
TRIM_MARK = Message(
    "tools.trim.mark",
    "Mark to trim",
    "Trim song starts and ends, button: takes the song into the next trim.",
)
TRIM_UNMARK = Message(
    "tools.trim.unmark",
    "Take the mark off",
    "Trim song starts and ends, button of a marked song.",
)
TRIM_MARKED = Message(
    "tools.trim.marked",
    "Marked to trim",
    "Trim song starts and ends, badge of a marked song.",
)
TRIM_MARK_TIP = Message(
    "tools.trim.mark_tip",
    "Adds the song to the ones to trim. Nothing is cut before you confirm it.",
    "Trim song starts and ends, tooltip of the button Mark to trim.",
)
TRIM_KEEP = Message(
    "tools.trim.keep",
    "Keep as is",
    "Trim song starts and ends, button: leaves the song as it is, for good.",
)
TRIM_KEEP_TIP = Message(
    "tools.trim.keep_tip",
    "Takes the song off this list. The next look does not bring it back.",
    "Trim song starts and ends, tooltip of the button Keep as is.",
)
TRIM_BACK_TIP = Message(
    "tools.trim.back_tip",
    "Puts the song back among the ones to decide.",
    "Trim song starts and ends, tooltip of the button Bring back.",
)
TRIM_SKIP = Message(
    "tools.trim.skip",
    "Skip for now",
    "Trim song starts and ends, button: decides nothing and shows the next song.",
)
TRIM_SKIP_TIP = Message(
    "tools.trim.skip_tip",
    "Decides nothing and shows the next song.",
    "Trim song starts and ends, tooltip of the button Skip for now.",
)
TRIM_KEEPS = Message(
    "tools.trim.keeps",
    "{song} stays as it is.",
    "Trim song starts and ends, after Keep as is.",
    fields={"song": "text"},
)
TRIM_RETURNS = Message(
    "tools.trim.returns",
    "{song} is back among the songs to decide.",
    "Trim song starts and ends, after Bring back.",
    fields={"song": "text"},
)
TRIM_UNMARK_TIP = Message(
    "tools.trim.unmark_tip",
    "Takes the song out of the ones to trim.",
    "Trim song starts and ends, tooltip of the button Take the mark off.",
)
TRIM_TAKE_BACK = Message(
    "tools.trim.take_back",
    "Take back",
    "Trim song starts and ends, button beside the last song kept: puts it back among the "
    "songs to decide.",
)
TRIM_KEPT = Message(
    "tools.trim.kept",
    "Kept as is",
    "Trim song starts and ends, chip: the songs the person left as they are.",
)
TRIM_SAME_END = Message(
    "tools.trim.same_end",
    "That was the last song.",
    "Trim song starts and ends, after the last song of the list.",
)
TRIM_MARK_WAITS = Message(
    "tools.trim.mark_waits",
    "Your library has another copy: compare them, or tick Trim this file anyway first.",
    "Trim song starts and ends, why the song can't be marked yet.",
)
TRIM_MARK_NOTHING = Message(
    "tools.trim.mark_nothing",
    "Nothing would be cut from this song.",
    "Trim song starts and ends, why the song can't be marked.",
)
TRIM_MARK_DONE = Message(
    "tools.trim.mark_done",
    "Only a song to decide can be marked.",
    "Trim song starts and ends, why a trimmed song, or one kept as is, can't be marked.",
)
TRIM_NONE_MARKED = Message(
    "tools.trim.none_marked",
    "No song marked yet",
    "Trim song starts and ends, beside the button Trim.",
)
TRIM_COUNT_MARKED = Message(
    "tools.trim.count_marked",
    "{n} song marked to trim",
    "Trim song starts and ends, beside the button Trim.",
    plural="{n} songs marked to trim",
    fields={"n": "number"},
)
TRIM_APPLY = Message(
    "tools.trim.apply",
    "Trim {n} song…",
    "Trim song starts and ends, button: trims the marked songs, after a question.",
    plural="Trim {n} songs…",
    fields={"n": "number"},
)
TRIM_APPLY_NONE = Message(
    "tools.trim.apply_none",
    "Trim…",
    "Trim song starts and ends, button Trim while no song is marked.",
)
TRIM_APPLY_WHY = Message(
    "tools.trim.apply_why",
    "Tags, covers and ratings stay; loudness values go. It asks first.",
    "Trim song starts and ends, beside the button Trim.",
)
TRIM_APPLY_WAITS = Message(
    "tools.trim.apply_waits",
    "Mark a song to trim first.",
    "Trim song starts and ends, why the button Trim is off.",
)
TRIM_APPLY_LOOKING = Message(
    "tools.trim.apply_looking",
    "Pause or cancel the look first.",
    "Trim song starts and ends, why the button Trim is off.",
)
TRIM_APPLY_PAUSED = Message(
    "tools.trim.apply_paused",
    "Continue or cancel the paused trim first.",
    "Trim song starts and ends, why the button Trim is off.",
)
TRIM_MARK_SURE = Message(
    "tools.trim.mark_sure",
    "Mark every Sure song ({n})",
    "Trim song starts and ends, button. Sure is the group's name.",
    fields={"n": "number"},
)
TRIM_MARK_SURE_TIP = Message(
    "tools.trim.mark_sure_tip",
    "Marks the songs that only lose exact silence. Songs with another copy to compare are "
    "left out.",
    "Trim song starts and ends, tooltip of the button Mark every Sure song.",
)
TRIM_SURE_MARKED = Message(
    "tools.trim.sure_marked",
    "{n} Sure song is marked now.",
    "Trim song starts and ends, after Mark every Sure song.",
    plural="{n} Sure songs are marked now.",
    fields={"n": "number"},
)
TRIM_SURE_LEFT = Message(
    "tools.trim.sure_left",
    "{n} has another copy to compare first and is not marked.",
    "Trim song starts and ends, after Mark every Sure song.",
    plural="{n} have another copy to compare first and are not marked.",
    fields={"n": "number"},
)
TRIM_AGAIN = Message(
    "tools.trim.again",
    "Look at this song again",
    "Trim song starts and ends, in the menu More.",
)
TRIM_CLEAR = Message(
    "tools.trim.clear",
    "Take every mark off",
    "Trim song starts and ends, in the menu More.",
)
TRIM_SHOW_ONLY = Message(
    "tools.trim.show_only",
    "Because of",
    "Trim song starts and ends, name of the choice of a reason.",
)
TRIM_NONE_READ = Message(
    "tools.trim.none_read",
    "No files were read.",
    "Trim song starts and ends, after a check with no readings.",
)
TRIM_LOOK_NOTE = Message(
    "tools.trim.look_note",
    "It changes no file. You can listen to what was found while it goes on.",
    "Trim song starts and ends, below the running look.",
)
TRIM_NOTE = Message(
    "tools.trim.note",
    "Each song is checked before it takes the old one's place. Pause waits for the song "
    "being trimmed.",
    "Trim song starts and ends, below the running trim.",
)
TRIM_SPOKEN = Message(
    "tools.trim.spoken",
    "Trimmed songs",
    "Trim song starts and ends, name of the table of the last trim.",
)
TRIM_RESULT = Message(
    "tools.trim.result",
    "Result",
    "Trim song starts and ends, heading of a table column.",
)
TRIM_RESULT_WAITS = Message(
    "tools.trim.result_waits",
    "Waiting",
    "Trim song starts and ends, result of a song whose turn has not come.",
)
TRIM_RESULT_FAILED = Message(
    "tools.trim.result_failed",
    "Not trimmed: {why}",
    "Trim song starts and ends, result of a song.",
    fields={"why": "text"},
)
TRIM_RESULT_LEFT = Message(
    "tools.trim.result_left",
    "Left out: {why}",
    "Trim song starts and ends, result of a song that was not part of the trim.",
    fields={"why": "text"},
)
TRIM_LEFT_UNMARKED = Message(
    "tools.trim.left_unmarked",
    "its mark was taken off while it was checked",
    "Trim song starts and ends, why a song was left out of the trim. For example: Harbor.mp3: "
    "its mark was taken off while it was checked.",
)
TRIM_LEFT_MOVED = Message(
    "tools.trim.left_moved",
    "its cut was moved while it was checked. It stays marked for the next trim",
    "Trim song starts and ends, why a song was left out of the trim. For example: Harbor.mp3: "
    "its cut was moved while it was checked. It stays marked for the next trim.",
)
TRIM_LEFT_DONE = Message(
    "tools.trim.left_done",
    "it needs no trim",
    "Trim song starts and ends, why a song was left out of the trim. For example: Harbor.mp3: "
    "it needs no trim.",
)
TRIM_LEFT_MORE = Message(
    "tools.trim.left_more",
    "And {n} more.",
    "Trim song starts and ends, after the first songs that were left out, each with its reason.",
    fields={"n": "number"},
)
TRIM_RESULT_OPEN = Message(
    "tools.trim.result_open",
    "Not finished yet",
    "Trim song starts and ends, result of a song.",
)
TRIM_RESULT_BACK = Message(
    "tools.trim.result_back",
    "Original is back",
    "Trim song starts and ends, result of a song after Undo.",
)
TRIM_RESULT_SAME = Message(
    "tools.trim.result_same",
    "Stays as it was",
    "Trim song starts and ends, result of a song that was not trimmed.",
)
TRIM_RESULT_SEE = Message(
    "tools.trim.result_see",
    "See Activity",
    "Trim song starts and ends, result of a song when the trim was cut off in the middle.",
)
TRIM_TABLE_NOTE = Message(
    "tools.trim.table_note",
    "Removed with each cut: ReplayGain and Sound Check values and a stored AcoustID "
    "fingerprint. MP3s lose whole frames only. FLAC is encoded again without loss.",
    "Trim song starts and ends, below the table of trimmed songs.",
)
TRIM_BACKUPS = Message(
    "tools.trim.backups",
    "The originals are in the backup folder. Measure their loudness again if you use it.",
    "Trim song starts and ends, after a trim.",
)
TRIM_SEE_ACTIVITY = Message(
    "tools.trim.see_activity",
    "View in Activity",
    "Trim song starts and ends, button after a trim.",
)
TRIM_UNDO = Message(
    "tools.trim.undo",
    "Undo {n} trim…",
    "Trim song starts and ends, button after a trim.",
    plural="Undo {n} trims…",
    fields={"n": "number"},
)
AUDIO_TRIM_STILL_WAITS = Message(
    "tools.audio.trim.still_waits",
    "The trim still waits for Continue. {why}",
    "Tools. Trim beginnings and ends. A paused trim could not go on; why is a whole sentence.",
    fields={"why": "text"},
)
TRIM_FACT_MARKED = Message(
    "tools.trim.fact_marked",
    "{n} marked",
    "Trim song starts and ends, below the step Review.",
    fields={"n": "number"},
)
TRIM_FACT_TRIMMED = Message(
    "tools.trim.fact_trimmed",
    "{n} trimmed",
    "Trim song starts and ends, below the step Done.",
    fields={"n": "number"},
)

# BPM and key -------------------------------------------------------------------------------------

_TEMPO_SETTING = "Settings of the BPM and key tool."
_TEMPO_LIST = "Readings of the BPM and key tool."
_TEMPO_LEFT = (
    "BPM and key tool: songs of the chosen tracks that were not measured or gave no answer. "
    "Heading of the results and small line under the step Review."
)
_TEMPO_PANE = "BPM and key tool, the pane of the selected track."
_TEMPO_WRITE = "Beside Apply, or after it, in the BPM and key tool."
TOOL_TEMPO_DESCRIPTION = Message(
    "tools.tempo.description",
    "Measure the tempo and the opening key of songs, and write them as tags.",
    "Line under the title of the BPM and key tool.",
)
TOOL_TEMPO_TAGS = Message("tools.tempo.tags", "Tags to fill", _TEMPO_SETTING)
TOOL_TEMPO_PROTECTED = Message(
    "tools.tempo.protected",
    "Settings never changes this tag from a measurement.",
    "Tooltip of a switched-off box. The field rules in Settings protect the tag.",
)
TOOL_TEMPO_LAST_TAG = Message(
    "tools.tempo.last_tag", "At least one tag stays chosen.", "Tooltip of a switched-off box."
)
TOOL_TEMPO_BOTH_PROTECTED = Message(
    "tools.tempo.both_protected",
    "Settings keeps the BPM and key tags as they are. Change their rules under Settings to "
    "measure here.",
    _TEMPO_SETTING,
)
TOOL_TEMPO_EXISTING = Message(
    "tools.tempo.existing", "When a tag already has a value", _TEMPO_SETTING
)
TOOL_TEMPO_KEEP = Message("tools.tempo.keep", "Leave it: fill empty tags only", _TEMPO_SETTING)
TOOL_TEMPO_REPLACE = Message("tools.tempo.replace", "Suggest the measured value", _TEMPO_SETTING)
TOOL_TEMPO_REPLACE_TIP = Message(
    "tools.tempo.replace_tip",
    "A song whose tag says something else is listed with both values. Nothing changes until you "
    "tick it and apply.",
    "Tooltip.",
)
TOOL_TEMPO_VOTE = Message(
    "tools.tempo.vote",
    "Three 15-second places of each song vote. Weak or split votes stay blank. Audio stays on "
    "this computer.",
    _TEMPO_SETTING,
)
TOOL_TEMPO_FACT_KEEP = Message(
    "tools.tempo.fact_keep", "Fill empty tags only", "Part of the line above the readings."
)
TOOL_TEMPO_FACT_REPLACE = Message(
    "tools.tempo.fact_replace", "Other values too", "Part of the line above the readings."
)
TOOL_TEMPO_KEY = Message("tools.tempo.key", "Key", "Column: the musical key of a song.")
TOOL_TEMPO_AGREE = Message(
    "tools.tempo.agree", "Agree", "Column: how many places of the song gave the same answer."
)
TOOL_TEMPO_AGREE_SAME = Message(
    "tools.tempo.agree_same",
    "{agreeing} of {n}",
    "Column Agree: 2 of 3 places of the song gave the same answer.",
    fields={"agreeing": "number", "n": "number"},
)
TOOL_TEMPO_AGREE_EACH = Message(
    "tools.tempo.agree_each",
    "BPM {bpm}, key {key} of {n}",
    "Column Agree: how many of the {n} places gave the same tempo, and the same key.",
    fields={"bpm": "number", "key": "number", "n": "number"},
)
TOOL_TEMPO_SUGGESTED = Message("tools.tempo.suggested", "Suggested", _TEMPO_LIST)
TOOL_TEMPO_SUGGESTED_TIP = Message(
    "tools.tempo.suggested_tip", "Songs with a tag that Apply can write.", _TEMPO_LIST
)
TOOL_TEMPO_TAGGED = Message("tools.tempo.tagged", "Already tagged", _TEMPO_LIST)
TOOL_TEMPO_TAGGED_TIP = Message(
    "tools.tempo.tagged_tip",
    "The chosen tags have values, and they stay as they are.",
    _TEMPO_LIST,
)
TOOL_TEMPO_BLANK = Message("tools.tempo.blank", "Left blank", _TEMPO_LIST)
TOOL_TEMPO_BLANK_TIP = Message(
    "tools.tempo.blank_tip",
    "The places of the song gave no clear answer, so nothing is suggested.",
    _TEMPO_LIST,
)
TOOL_TEMPO_FAILED = Message("tools.tempo.failed", "Couldn't measure", _TEMPO_LIST)
TOOL_TEMPO_FAILED_TIP = Message(
    "tools.tempo.failed_tip",
    "The file could not be read, or it changed after it was measured. The list says why.",
    _TEMPO_LIST,
)
TOOL_TEMPO_WRITTEN = Message(
    "tools.tempo.written", "Written", "Chip: songs whose tags this page wrote."
)
TOOL_TEMPO_WRITTEN_TIP = Message(
    "tools.tempo.written_tip", "Songs whose tags were written while this page is open.", _TEMPO_LIST
)
TOOL_TEMPO_RESTORED = Message(
    "tools.tempo.restored", "Restored", "Chip: songs whose earlier tags this page put back."
)
TOOL_TEMPO_RESTORED_TIP = Message(
    "tools.tempo.restored_tip",
    "Songs with their earlier tags again. Measure them again to write new ones.",
    _TEMPO_LIST,
)
TOOL_TEMPO_LEFT_BLANK = Message(
    "tools.tempo.left_blank",
    "{n} gave no clear answer",
    _TEMPO_LEFT,
    plural="{n} gave no clear answer",
    fields={"n": "number"},
)
TOOL_TEMPO_LEFT_AGAIN = Message(
    "tools.tempo.left_again",
    "{n} must be measured again",
    _TEMPO_LEFT,
    plural="{n} must be measured again",
    fields={"n": "number"},
)
TOOL_TEMPO_NO_BOTH = Message("tools.tempo.no_both", "No clear tempo or key", _TEMPO_LIST)
TOOL_TEMPO_NO_BPM = Message("tools.tempo.no_bpm", "No clear tempo", _TEMPO_LIST)
TOOL_TEMPO_NO_KEY = Message("tools.tempo.no_key", "No clear key", _TEMPO_LIST)
TOOL_TEMPO_AGAIN = Message(
    "tools.tempo.again", "An old reading. Measure this song again to write its tags.", _TEMPO_LIST
)
TOOL_TEMPO_UNDONE = Message(
    "tools.tempo.undone", "Its tags were restored. Measure it again to write them.", _TEMPO_LIST
)
TOOL_TEMPO_FACT = Message(
    "tools.tempo.fact",
    "{value}, {agreeing} of {n} places agree",
    _TEMPO_PANE,
    fields={"value": "text", "agreeing": "number", "n": "number"},
)
TOOL_TEMPO_FACT_NONE = Message("tools.tempo.fact_none", "No clear answer", _TEMPO_PANE)
TOOL_TEMPO_BPM_VALUE = Message(
    "tools.tempo.bpm_value", "{number} BPM", _TEMPO_PANE, fields={"number": "text"}
)
TOOL_TEMPO_KEY_VALUE = Message(
    "tools.tempo.key_value",
    "{key} ({tag})",
    "A key in words and as the tag writes it: C minor (Cm).",
    fields={"key": "text", "tag": "text"},
)
TOOL_TEMPO_EARLIER = Message("tools.tempo.earlier", "Earlier reading", _TEMPO_PANE)
TOOL_TEMPO_ONE_PLACE = Message(
    "tools.tempo.one_place",
    "Only one place gave this tempo. Listen before you write it.",
    _TEMPO_PANE,
)
TOOL_TEMPO_SKIPPED = Message(
    "tools.tempo.skipped",
    "The decoder skipped a faulty spot.",
    _TEMPO_PANE,
)
TOOL_TEMPO_PLAY_AT = Message(
    "tools.tempo.play_at",
    "Play at {time}",
    "Button: play one of the measured places of the song, such as 1:34.",
    fields={"time": "text"},
)
TOOL_TEMPO_EMPTY = Message(
    "tools.tempo.empty",
    "Choose the tracks and measure them. Their tempo and key appear here.",
    _TEMPO_LIST,
)
TOOL_TEMPO_APPLY = Message(
    "tools.tempo.apply",
    "Apply tags to {n} track…",
    _TEMPO_WRITE,
    plural="Apply tags to {n} tracks…",
    fields={"n": "number"},
)
TOOL_TEMPO_APPLY_NOTE = Message(
    "tools.tempo.apply_note",
    "Only tags change. Each file gets a verified backup first.",
    _TEMPO_WRITE,
)
TOOL_TEMPO_QUESTION = Message(
    "tools.tempo.question",
    "Write the listed tags to {n} track?",
    "Question before writing.",
    plural="Write the listed tags to {n} tracks?",
    fields={"n": "number"},
)
TOOL_TEMPO_REPLACED = Message(
    "tools.tempo.replaced",
    "{n} tag that has a value gets another one.",
    "Question before writing.",
    plural="{n} tags that have a value get another one.",
    fields={"n": "number"},
)
TOOL_TEMPO_REST = Message(
    "tools.tempo.rest",
    "{n} more ticked track waits for another Apply.",
    "Question before writing, and after the first 50 songs.",
    plural="{n} more ticked tracks wait for another Apply.",
    fields={"n": "number"},
)
TOOL_TEMPO_NOTHING = Message(
    "tools.tempo.nothing", "No ticked track can be written now. Each one says why.", _TEMPO_WRITE
)
TOOL_TEMPO_DONE = Message(
    "tools.tempo.done",
    "Wrote the tags of {n} track.",
    _TEMPO_WRITE,
    plural="Wrote the tags of {n} tracks.",
    fields={"n": "number"},
)
TOOL_TEMPO_UNDO_TITLE = Message(
    "tools.tempo.undo_title",
    "Undo the BPM and key tags of {n} track?",
    "Question before Undo.",
    plural="Undo the BPM and key tags of {n} tracks?",
    fields={"n": "number"},
)
TOOL_TEMPO_OTHER_TAGS = Message(
    "tools.tempo.other_tags",
    "The tags or settings changed after measurement. Measure it again.",
    _TEMPO_LIST,
)
TOOL_TEMPO_NOT_LISTED = Message(
    "tools.tempo.not_listed",
    "Its suggestion is no longer the one that was listed. Look at it again.",
    _TEMPO_LIST,
)
TOOL_TEMPO_OTHER_FILE = Message(
    "tools.tempo.other_file",
    "The audio file changed since measurement. Measure it again.",
    _TEMPO_LIST,
)

# Undo of everything that one Apply wrote: Mood, BPM and key ---------------------------------------
_APPLIED = "Mood, and BPM and key: Undo of everything that one Apply wrote."
TOOL_APPLIED_WHICH = Message(
    "tools.applied.which",
    "Choose what to undo…",
    "Button that opens a list of the last Applies, the newest first.",
)
TOOL_APPLIED_TRACKS = Message(
    "tools.applied.tracks",
    "{track} and {n} more",
    "What one Apply wrote. In that list after its time, such as: Today 14:05 · Harbour Lights and "
    "2 more. Also in the question before Undo.",
    plural="{track} and {n} more",
    fields={"track": "text", "n": "number"},
)
TOOL_APPLIED_PART = Message(
    "tools.applied.part",
    "{n} of {total} left",
    "In that list, when some tracks of the Apply are undone already.",
    fields={"n": "number", "total": "number"},
)
TOOL_APPLIED_OLDER = Message(
    "tools.applied.older",
    "Older ones show here after these",
    "The last line of that list, when there are more than it holds.",
)
TOOL_APPLIED_UNREAD = Message(
    "tools.applied.unread",
    "Earlier changes could not be read, so their Undo is missing here: {detail}",
    _APPLIED,
    fields={"detail": "text"},
)
TOOL_APPLIED_HINT = Message(
    "tools.applied.hint", "It stays here and in Activity, also after a restart.", "Beside Undo."
)
TOOL_APPLIED_UNDO_SUMMARY = Message(
    "tools.applied.undo_summary",
    "Written {when}: {tracks}. Each file gets back exactly what it held before.",
    "Question about Undo. For example: Written today 14:05: Harbour Lights and 2 more.",
    fields={"when": "text", "tracks": "text"},
)
TOOL_APPLIED_GREW = Message(
    "tools.applied.grew",
    "The list of tracks has changed. Nothing was undone. Choose Undo again.",
    _APPLIED,
)
TOOL_APPLIED_UNDO_ENDED = Message(
    "tools.applied.undo_ended",
    "Undo stopped before this file. Choose Undo again.",
    "Beside a file, after an Undo that ended early.",
)
TOOL_APPLIED_ALREADY = Message(
    "tools.applied.already",
    "{n} was undone before.",
    "Card after Undo.",
    plural="{n} were undone before.",
    fields={"n": "number"},
)
TOOL_APPLIED_STAY = Message(
    "tools.applied.stay",
    "{n} track was left as it is. {tracks}",
    "After writing or Undo. Then the first tracks by name, each with its reason.",
    plural="{n} tracks were left as they are. {tracks}",
    fields={"n": "number", "tracks": "text"},
)
TOOL_APPLIED_BEHIND = Message(
    "tools.applied.behind",
    "Library shows {n} restored file after its next update.",
    _APPLIED,
    plural="Library shows {n} restored files after its next update.",
    fields={"n": "number"},
)

# Mood --------------------------------------------------------------------------------------------

_MOOD = "Mood tool. Energy and feel are what a measurement on this computer heard in a track."
_MOOD_MAP = "Mood tool, the map: energy up, feel across, the four moods in the corners."
_MOOD_PANE = "Mood tool, the pane beside the tracks."
_MOOD_WRITE = "Mood tool: writing the suggested mood tags, in the question or at the end."

TOOL_MOOD_DESCRIPTION = Message(
    "tools.mood.description",
    "Measure how songs feel, on this computer, and fill empty mood tags",
    _MOOD,
)
TOOL_MOOD_FEEL = Message(
    "tools.mood.feel", "Feel", "How negative or positive a track feels. A column and a choice."
)
TOOL_MOOD_TAG = Message("tools.mood.tag", "Mood tag", "The mood tag in the file. A column.")
TOOL_MOOD_SUGGESTED = Message("tools.mood.suggested", "Suggested", _MOOD)
TOOL_MOOD_SUGGESTED_TIP = Message(
    "tools.mood.suggested_tip",
    "The mood tag is empty and the measurement is sure of a mood",
    _MOOD,
)
TOOL_MOOD_TO_CONFIRM = Message("tools.mood.to_confirm", "To confirm", _MOOD)
TOOL_MOOD_TO_CONFIRM_TIP = Message(
    "tools.mood.to_confirm_tip",
    "Energy or feel is measured, and you have not confirmed it for playlists",
    _MOOD,
)
TOOL_MOOD_CONFIRMED = Message("tools.mood.confirmed", "Confirmed", _MOOD)
TOOL_MOOD_CONFIRMED_TIP = Message(
    "tools.mood.confirmed_tip", "You confirmed energy or feel for playlists", _MOOD
)
TOOL_MOOD_UNKNOWN = Message("tools.mood.unknown", "Unknown", "Tracks without a sure reading.")
TOOL_MOOD_UNKNOWN_TIP = Message(
    "tools.mood.unknown_tip", "The measurement was not sure, or could not read the file", _MOOD
)
TOOL_MOOD_TAGGED = Message("tools.mood.tagged", "Has a tag", "Tracks whose file has a mood tag.")
TOOL_MOOD_TAGGED_TIP = Message(
    "tools.mood.tagged_tip",
    "The file has a mood tag. BeatNeat leaves it as it is.",
    _MOOD,
)
TOOL_MOOD_BAND_CONFIRMED = Message(
    "tools.mood.band_confirmed",
    "{band} · confirmed",
    "A table cell: the band of energy or feel that the person confirmed.",
    fields={"band": "text"},
)
TOOL_MOOD_NOT_READ = Message("tools.mood.not_read", "Not measured", "A track without a reading.")
_MOOD_OPEN = "Mood tool: how many tracks a measurement left open, with the reason. A heading."
TOOL_MOOD_OPEN_TOO_SHORT = Message(
    "tools.mood.open_too_short",
    "{n} too short",
    _MOOD_OPEN,
    plural="{n} too short",
    fields={"n": "number"},
)
TOOL_MOOD_OPEN_SIGNAL = Message(
    "tools.mood.open_signal",
    "{n} too quiet",
    _MOOD_OPEN,
    plural="{n} too quiet",
    fields={"n": "number"},
)
TOOL_MOOD_OPEN_FORMAT = Message(
    "tools.mood.open_format",
    "{n} in a format without mood tags",
    _MOOD_OPEN,
    plural="{n} in formats without mood tags",
    fields={"n": "number"},
)
TOOL_MOOD_OPEN_NOT_LISTED = Message(
    "tools.mood.open_not_listed",
    "{n} not in the Library",
    _MOOD_OPEN,
    plural="{n} not in the Library",
    fields={"n": "number"},
)
TOOL_MOOD_OPEN_NOT_MEASURED = Message(
    "tools.mood.open_not_measured",
    "{n} not measured yet",
    _MOOD_OPEN,
    plural="{n} not measured yet",
    fields={"n": "number"},
)
TOOL_MOOD_OPEN_UNSURE = Message(
    "tools.mood.open_unsure",
    "{n} without a clear mood",
    _MOOD_OPEN,
    plural="{n} without a clear mood",
    fields={"n": "number"},
)
TOOL_MOOD_NAMED = Message(
    "tools.mood.named", "{title} · {artist}", _MOOD, fields={"title": "text", "artist": "text"}
)
TOOL_MOOD_IDLE = Message(
    "tools.mood.idle",
    "Measure tracks, or show what was measured before. Each track then has its energy and feel "
    "and, when that check is sure, a suggested mood.",
    "In the empty list of the Mood tool.",
)
TOOL_MOOD_SAVED = Message(
    "tools.mood.saved", "Show every measured track", "Button in the settings of the Mood tool."
)
TOOL_MOOD_SAVED_TIP = Message(
    "tools.mood.saved_tip",
    "List the saved readings of the whole Library. Nothing is measured.",
    _MOOD,
)
TOOL_MOOD_SAVED_SCOPE = Message(
    "tools.mood.saved_scope", "Every measured track in Library", "What the list shows."
)
TOOL_MOOD_SAVED_COUNT = Message(
    "tools.mood.saved_count",
    "{n} track with a saved reading",
    "Over the list.",
    plural="{n} tracks with a saved reading",
    fields={"n": "number"},
)
TOOL_MOOD_SETTING_UNSURE = Message(
    "tools.mood.setting_unsure",
    "List unsure tracks under To confirm",
    "Settings, Mood: a check box about the Mood tool's chip To confirm.",
)
TOOL_MOOD_FROM_REVIEW = Message(
    "tools.mood.from_review",
    "Mood measurements",
    "Button in Review that opens the Mood tool on every saved reading.",
)
TOOL_MOOD_FROM_REVIEW_NAME = Message(
    "tools.mood.from_review_name",
    "Open the mood measurements in the Mood tool",
    "Spoken name of the button Mood measurements in Review.",
)
TOOL_MOOD_COUNT = Message(
    "tools.mood.count",
    "{n} track to measure",
    "Mood tool, before measuring.",
    plural="{n} tracks to measure",
    fields={"n": "number"},
)
TOOL_MOOD_COUNT_NOTE = Message(
    "tools.mood.count_note",
    "BeatNeat listens to 10 seconds from the middle of each track. Nothing leaves this computer.",
    "Mood tool, before measuring.",
)
TOOL_MOOD_ADDON = Message(
    "tools.mood.addon",
    "Measuring needs the mood add-on. Saved readings can still be reviewed and written.",
    "Mood tool: why Measure is off.",
)
TOOL_MOOD_ACCURACY = Message(
    "tools.mood.accuracy",
    "In tests 49 of 59 suggested moods (83%) matched what listeners said. Play a few before you "
    "fill many.",
    "Mood tool, in the settings and in the question before it writes.",
)
TOOL_MOOD_ACCURACY_SHORT = Message(
    "tools.mood.accuracy_short",
    "In tests 49 of 59 suggested moods (83%) were right",
    "Mood tool, over the list and the map.",
)
TOOL_MOOD_BUSY = Message(
    "tools.mood.busy",
    "This page is busy. Every measured track can be shown when it is done.",
    "Mood tool: Review's Mood measurements was pressed while the tool measures or writes.",
)
TOOL_MOOD_NOT_IN_LIBRARY = Message(
    "tools.mood.not_in_library", "It is not in Library", "Mood tool: why a track is left out."
)
TOOL_MOOD_NOT_THERE = Message(
    "tools.mood.not_there", "The file is no longer there", "Mood tool: why a track is left out."
)
TOOL_MOOD_MEASURED_ALREADY = Message(
    "tools.mood.measured_already",
    "It is measured already",
    "Mood tool: why a track is left out.",
)
TOOL_MOOD_COUNT_LEFT = Message(
    "tools.mood.count_left",
    "{n} chosen track is not measured. {tracks}",
    "Mood tool, before and after measuring. Then the first tracks by name, each with its reason.",
    plural="{n} chosen tracks are not measured. {tracks}",
    fields={"n": "number", "tracks": "text"},
)
TOOL_MOOD_FILL = Message(
    "tools.mood.fill",
    "Fill {n} mood tag…",
    "The button that writes the suggested moods. It opens a question first.",
    plural="Fill {n} mood tags…",
    fields={"n": "number"},
)
TOOL_MOOD_FILL_ONE_MOOD = Message(
    "tools.mood.fill_with",
    "Fill {n} mood tag with {mood}…",
    "The same button on the map after picking a corner, such as Calm.",
    plural="Fill {n} mood tags with {mood}…",
    fields={"n": "number", "mood": "text"},
)
TOOL_MOOD_FILL_NOTE = Message(
    "tools.mood.fill_note", "Fills empty mood tags only", "Beside the button that writes."
)
TOOL_MOOD_QUESTION = Message(
    "tools.mood.question",
    "Fill the empty mood tag of {n} track?",
    _MOOD_WRITE,
    plural="Fill the empty mood tags of {n} tracks?",
    fields={"n": "number"},
)
TOOL_MOOD_QUESTION_SUMMARY = Message(
    "tools.mood.question_summary",
    "Each track gets the mood its measurement suggests: {moods}.",
    _MOOD_WRITE,
    fields={"moods": "text"},
)
TOOL_MOOD_COUNTED = Message(
    "tools.mood.counted",
    "{mood} {n}",
    "One mood and how many tracks get it, in a list such as Calm 12, Tense 3.",
    fields={"mood": "text", "n": "number"},
)
TOOL_MOOD_QUESTION_CONFIRM = Message(
    "tools.mood.question_confirm",
    "Fill {n} mood tag",
    _MOOD_WRITE,
    plural="Fill {n} mood tags",
    fields={"n": "number"},
)
TOOL_MOOD_QUESTION_LEFT = Message(
    "tools.mood.question_left",
    "{n} track is left out",
    "In the list of what stays unchanged. The names of the tracks follow.",
    plural="{n} tracks are left out",
    fields={"n": "number"},
)
TOOL_MOOD_QUESTION_UNDO = Message(
    "tools.mood.question_undo",
    "One Undo, here or in Activity, puts every file back, also after a restart. Verified backups "
    "are kept.",
    _MOOD_WRITE,
)
TOOL_MOOD_NOTHING_LEFT = Message(
    "tools.mood.nothing_left",
    "Nothing was written. {reason}",
    "Mood tool: every chosen track changed since it was listed.",
    fields={"reason": "text"},
)
TOOL_MOOD_OTHER_NOW = Message(
    "tools.mood.other_now",
    "The suggestion changed after it was listed.",
    "Mood tool: why a track is left out.",
)
TOOL_MOOD_FILLED = Message(
    "tools.mood.filled",
    "Filled {n} mood tag. Verified backup kept.",
    _MOOD_WRITE,
    plural="Filled {n} mood tags. Verified backups kept.",
    fields={"n": "number"},
)
TOOL_MOOD_LEFT_TRACK = Message(
    "tools.mood.left_track",
    "{name}: {reason}",
    "One track that is left out, and why.",
    fields={"name": "text", "reason": "text"},
)
TOOL_MOOD_LEFT_MORE = Message(
    "tools.mood.left_more",
    "and {n} more",
    "After the first tracks that are left out.",
    fields={"n": "number"},
)

# The Undo of whole fills.
TOOL_MOOD_UNDO_TITLE = Message(
    "tools.mood.undo_title",
    "Undo the mood tag of {n} track?",
    _MOOD_WRITE,
    plural="Undo the mood tags of {n} tracks?",
    fields={"n": "number"},
)

# The pane.
TOOL_MOOD_PANE = Message("tools.mood.pane", "The chosen tracks", _MOOD_PANE)
TOOL_MOOD_PANE_EMPTY = Message(
    "tools.mood.pane_empty", "Choose a track to see it here.", _MOOD_PANE
)
TOOL_MOOD_PLAY = Message("tools.mood.play", "Play", _MOOD_PANE)
TOOL_MOOD_PLAY_NAME = Message(
    "tools.mood.play_name",
    "Play {name}",
    "Spoken name of a play button.",
    fields={"name": "text"},
)
TOOL_MOOD_PLAYLISTS = Message(
    "tools.mood.playlists",
    "Playlist recipes can use what you confirm. No file changes.",
    _MOOD_PANE,
)
TOOL_MOOD_CONFIRM_ONE = Message("tools.mood.confirm_one", "Confirm for playlists", _MOOD_PANE)
TOOL_MOOD_CONFIRM_ONE_TIP = Message(
    "tools.mood.confirm_one_tip",
    "Save this energy and feel for playlists. Unknown leaves one open.",
    _MOOD_PANE,
)
TOOL_MOOD_IS_CONFIRMED = Message("tools.mood.is_confirmed", "Confirmed for playlists.", _MOOD_PANE)
TOOL_MOOD_SUGGESTION = Message(
    "tools.mood.suggestion",
    "Suggested mood: {mood}, {percent}% sure",
    _MOOD_PANE,
    fields={"mood": "text", "percent": "number"},
)
TOOL_MOOD_TAG_OF_FILE = Message(
    "tools.mood.tag_of_file",
    "Mood tag: {tag}",
    _MOOD_PANE,
    fields={"tag": "text"},
)
TOOL_MOOD_TAG_SOME = Message(
    "tools.mood.tag_some", "The file has a mood tag.", "The tag itself was not read yet."
)
TOOL_MOOD_NO_SUGGESTION = Message(
    "tools.mood.no_suggestion",
    "No mood tag is suggested: the separate mood check was not sure.",
    _MOOD_PANE,
)
TOOL_MOOD_BACK_TO_PICK = Message(
    "tools.mood.back_to_pick",
    "Show the {n} picked track",
    _MOOD_PANE,
    plural="Show the {n} picked tracks",
    fields={"n": "number"},
)
TOOL_MOOD_START = Message("tools.mood.start", "Pick a corner or drag around dots", _MOOD_PANE)
TOOL_MOOD_START_NOTE = Message(
    "tools.mood.start_note",
    "The tracks you pick show here with their readings. Confirm a mood for playlists, or fill "
    "their empty mood tags.",
    _MOOD_PANE,
)
TOOL_MOOD_START_REST = Message(
    "tools.mood.start_rest",
    "{unsure} unsure · {tagged} already have a mood tag",
    "Under the four moods and their numbers of tracks.",
    fields={"unsure": "number", "tagged": "number"},
)
TOOL_MOOD_TILE = Message(
    "tools.mood.tile",
    "{mood}: pick {n} track",
    "Spoken name of a button that picks every track of one mood.",
    plural="{mood}: pick {n} tracks",
    fields={"mood": "text", "n": "number"},
)
TOOL_MOOD_PICK_MANY = Message(
    "tools.mood.pick_many",
    "{n} track picked",
    _MOOD_PANE,
    plural="{n} tracks picked",
    fields={"n": "number"},
)
TOOL_MOOD_PICK_CORNER = Message(
    "tools.mood.pick_corner",
    "{mood} · {n} track",
    _MOOD_PANE,
    plural="{mood} · {n} tracks",
    fields={"mood": "text", "n": "number"},
)
TOOL_MOOD_PICK_MORE = Message(
    "tools.mood.pick_more",
    "and {n} more",
    "Under the first picked tracks.",
    fields={"n": "number"},
)
TOOL_MOOD_READINGS = Message(
    "tools.mood.readings",
    "{energy} · {feel}",
    "How sure energy and feel are, in percent: 88 · 82.",
    fields={"energy": "number", "feel": "number"},
)
TOOL_MOOD_CONFIRM_AS = Message("tools.mood.confirm_as", "Confirm as", _MOOD_PANE)
TOOL_MOOD_AS_MEASURED = Message(
    "tools.mood.as_measured",
    "As measured",
    "A choice: confirm for each track what was measured.",
)
TOOL_MOOD_CONFIRM_MANY = Message(
    "tools.mood.confirm_many",
    "Confirm {n} track as measured",
    _MOOD_PANE,
    plural="Confirm {n} tracks as measured",
    fields={"n": "number"},
)
TOOL_MOOD_CONFIRM_MOOD = Message(
    "tools.mood.confirm_mood",
    "Confirm {mood} for {n}",
    "Button: confirm this mood for the picked tracks. It changes no file.",
    fields={"mood": "text", "n": "number"},
)
TOOL_MOOD_CONFIRM_NONE = Message(
    "tools.mood.confirm_none", "Nothing left to confirm", "In place of the button."
)
TOOL_MOOD_CONFIRM_NOTHING_SURE = Message(
    "tools.mood.confirm_nothing_sure",
    "Nothing sure left to confirm",
    "In place of the button, when only unsure tracks are open.",
)
TOOL_MOOD_CONFIRM_UNSURE = Message(
    "tools.mood.confirm_unsure",
    "{n} track is unsure and stays open. Choose a mood above to confirm it.",
    _MOOD_PANE,
    plural="{n} tracks are unsure and stay open. Choose a mood above to confirm them.",
    fields={"n": "number"},
)
TOOL_MOOD_CONFIRM_NOTE = Message(
    "tools.mood.confirm_note", "Confirming changes no file.", _MOOD_PANE
)
TOOL_MOOD_CONFIRMING = Message(
    "tools.mood.confirming",
    "Confirming {n} track",
    "Over the progress bar.",
    plural="Confirming {n} tracks",
    fields={"n": "number"},
)
TOOL_MOOD_CONFIRM_DONE = Message(
    "tools.mood.confirm_done",
    "Confirmed {n} track for playlists. No file was changed.",
    _MOOD,
    plural="Confirmed {n} tracks for playlists. No file was changed.",
    fields={"n": "number"},
)
TOOL_MOOD_CONFIRM_LEFT = Message(
    "tools.mood.confirm_left",
    "{n} track was not confirmed. {tracks}",
    "Mood tool. Then the first tracks by name, each with its reason.",
    plural="{n} tracks were not confirmed. {tracks}",
    fields={"n": "number", "tracks": "text"},
)
TOOL_MOOD_CONFIRM_UNKNOWN = Message(
    "tools.mood.confirm_unknown",
    "The background server didn't answer for {n} track. The page reads again what is saved.",
    _MOOD,
    plural="The background server didn't answer for {n} tracks. The page reads again what is "
    "saved.",
    fields={"n": "number"},
)
TOOL_MOOD_CONFIRM_STOPPED = Message(
    "tools.mood.confirm_stopped", "Cancelled: the rest is as it was.", _MOOD
)
TOOL_MOOD_CONFIRM_UNDO = Message("tools.mood.confirm_undo", "Undo confirming", _MOOD)
TOOL_MOOD_CONFIRM_UNDONE = Message(
    "tools.mood.confirm_undone",
    "{n} track is as it was before confirming.",
    _MOOD,
    plural="{n} tracks are as they were before confirming.",
    fields={"n": "number"},
)

# The two views, and the map.
TOOL_MOOD_VIEW = Message("tools.mood.view", "View", "Switch between List and Energy and feel.")
TOOL_MOOD_VIEW_LIST = Message("tools.mood.view_list", "List", "The Mood tool's first view.")
TOOL_MOOD_ENERGY_FEEL = Message(
    "tools.mood.energy_feel", "Energy and feel", "Mood readings shown as a map or table."
)
TOOL_MOOD_VIEW_MAP = Message("tools.mood.view_map", "Map", "Energy and feel as a map.")
TOOL_MOOD_MAP_AS = Message("tools.mood.map_as", "Show as", "Spoken name of the switch Map | Table.")
TOOL_MOOD_MAP_TABLE = Message("tools.mood.map_table", "Table", _MOOD_MAP)
TOOL_MOOD_MAP_LEGEND = Message(
    "tools.mood.map_legend",
    "Filled: energy and feel are sure. Hollow: unsure. Farther from the middle: surer.",
    _MOOD_MAP,
)
TOOL_MOOD_MAP_SHADED = Message(
    "tools.mood.map_shaded",
    "Stronger shade: more tracks. Farther from the middle: surer. In the hatched middle: unsure.",
    "The same line when there are too many tracks to draw one dot for each.",
)
TOOL_MOOD_MAP_MISSING = Message(
    "tools.mood.map_missing",
    "{n} track without a reading is only in the table: {reasons}",
    "After the line that explains the map.",
    plural="{n} tracks without a reading are only in the table: {reasons}",
    fields={"n": "number", "reasons": "text"},
)
TOOL_MOOD_REASON_COUNT = Message(
    "tools.mood.reason_count",
    "{reason} ({n})",
    "One reason and how many tracks have it.",
    fields={"reason": "text", "n": "number"},
)
TOOL_MOOD_MAP_KEYS = Message(
    "tools.mood.map_keys",
    "Arrow keys move, Space starts and ends a box, Escape drops it.",
    _MOOD_MAP,
)
TOOL_MOOD_TABLE_KEYS = Message(
    "tools.mood.table_keys",
    "Space picks the selected rows, Ctrl+A selects them all, Enter plays one.",
    _MOOD_MAP,
)
TOOL_MOOD_MAP_WAIT = Message(
    "tools.mood.readings_wait", "Readings appear here when measuring finishes.", _MOOD_MAP
)
TOOL_MOOD_MAP_IDLE = Message(
    "tools.mood.readings_idle",
    "Measure tracks or show every measured track to see energy and feel.",
    _MOOD_MAP,
)
TOOL_MOOD_MAP_READING = Message("tools.mood.map_reading", "Reading the tracks…", _MOOD_MAP)
TOOL_MOOD_MAP_NONE = Message(
    "tools.mood.readings_none", "No track has a reading for energy and feel.", _MOOD_MAP
)
TOOL_MOOD_MAP_NAME = Message(
    "tools.mood.map_name",
    "Mood map: {n} track by energy and feel",
    "Spoken name of the map.",
    plural="Mood map: {n} tracks by energy and feel",
    fields={"n": "number"},
)
TOOL_MOOD_TABLE_NAME = Message(
    "tools.mood.table_name", "Tracks of the mood map", "Spoken name of the table."
)
TOOL_MOOD_CORNER_UPBEAT = Message("tools.mood.corner_upbeat", "high energy, positive", _MOOD_MAP)
TOOL_MOOD_CORNER_TENSE = Message("tools.mood.corner_tense", "high energy, negative", _MOOD_MAP)
TOOL_MOOD_CORNER_CALM = Message("tools.mood.corner_calm", "low energy, positive", _MOOD_MAP)
TOOL_MOOD_CORNER_MELANCHOLY = Message(
    "tools.mood.corner_melancholy", "low energy, negative", _MOOD_MAP
)
TOOL_MOOD_CORNER_SURE = Message(
    "tools.mood.corner_sure",
    "{sides}, both at least 80% sure or confirmed",
    "What a picked corner holds, such as: low energy, positive, both at least 80% sure.",
    fields={"sides": "text"},
)
TOOL_MOOD_FIELD = Message(
    "tools.mood.field",
    "{place}: {n} track",
    "Spoken while the arrow keys move over the map: where, and how many tracks are there.",
    plural="{place}: {n} tracks",
    fields={"place": "text", "n": "number"},
)
TOOL_MOOD_PLACE = Message(
    "tools.mood.place",
    "{energy} energy, {feel}",
    "A place on the map, spoken: high energy, positive.",
    fields={"energy": "text", "feel": "text"},
)
TOOL_MOOD_PLACE_UNSURE = Message("tools.mood.place_unsure", "unsure", _MOOD_MAP)
TOOL_MOOD_PICK_FILL = Message(
    "tools.mood.pick_fill",
    "{n} of {total} picked can get their mood",
    "Left in the bar: how many picked tracks have an empty tag and a suggested mood.",
    fields={"n": "number", "total": "number"},
)
TOOL_MOOD_PICK_FIRST = Message(
    "tools.mood.pick_first", "Pick tracks on the map or in its table first.", "Beside the button."
)
TOOL_MOOD_PICK_LIMIT = Message(
    "tools.mood.pick_limit",
    "One Apply takes {limit} at most. The others stay picked for the next Apply.",
    "Beside the button, when more tracks are picked on the map.",
    fields={"limit": "number"},
)
TOOL_MOOD_PICK_NO_FILL = Message(
    "tools.mood.pick_no_fill",
    "None of these has an empty mood tag and a sure suggestion.",
    "Beside the button, which is off.",
)
TOOL_MOOD_PICK_OTHERS = Message(
    "tools.mood.pick_others",
    "{n} has another suggestion and is left as it is",
    "Beside the button after picking a corner.",
    plural="{n} have another suggestion and are left as they are",
    fields={"n": "number"},
)
TOOL_MOOD_CLEAR_PICK = Message("tools.mood.clear_pick", "Clear the pick", _MOOD_MAP)
TOOL_MOOD_PICKED_COLUMN = Message(
    "tools.mood.picked_column", "Picked", "Spoken name of the check box column."
)
TOOL_MOOD_PICK_ROW = Message(
    "tools.mood.pick_row", "Pick {name}", "Spoken name of a check box.", fields={"name": "text"}
)


# Repair files ------------------------------------------------------------------------------------

OTHER_FORMAT_PLEX_CARRY = Message(
    "tools.other_format.plex_carry",
    "If you have set up Plex to keep this information, the song's playlist entries, "
    "stars and plays follow it to the new name.",
    "Files named as another format, effect of an ordinary rename when Plex carry is enabled.",
)
REPAIR_FILES_NAME = Message(
    "tools.repair_files.name",
    "Repair files",
    "Repair files, name of the tool.",
)
REPAIR_FILES_SUBTITLE = Message(
    "tools.repair_files.subtitle",
    "Fix damage that stops players or tag writes",
    "Repair files, what the tool does, under its name.",
)
REPAIR_FILES_START = Message(
    "tools.repair_files.start",
    "Choose which files to check and which repairs to look for. The check only reads. "
    "Every repair keeps the tags, covers and ratings, checks the new file before it takes"
    " the old one's place, and keeps the original for Undo.",
    "Repair files, shown before the first check.",
)
REPAIR_FILES_SCOPE = Message(
    "tools.repair_files.scope",
    "Files to check",
    "Repair files, name of the cards that choose the files.",
)
REPAIR_FILES_SELECTED = Message(
    "tools.repair_files.selected",
    "Selected in Library",
    "Repair files, card.",
)
REPAIR_FILES_SELECTED_NOTE = Message(
    "tools.repair_files.selected_note",
    "The tracks you selected before opening the tool.",
    "Repair files, note on a card.",
)
REPAIR_FILES_FLAGGED = Message(
    "tools.repair_files.flagged",
    "Flagged by the integrity check",
    "Repair files, card. Integrity check is a tool.",
)
REPAIR_FILES_FLAGGED_NOTE = Message(
    "tools.repair_files.flagged_note",
    "Files where it found damage that a repair fixes.",
    "Repair files, note on a card.",
)
REPAIR_FILES_PLACE = Message(
    "tools.repair_files.place",
    "An album or a folder",
    "Repair files, card.",
)
REPAIR_FILES_PLACE_NOTE = Message(
    "tools.repair_files.place_note",
    "Every file in the folder you choose, and in its subfolders.",
    "Repair files, note on a card.",
)
REPAIR_FILES_FOLDER = Message(
    "tools.repair_files.folder",
    "Folder",
    "Repair files, box for a folder.",
)
REPAIR_FILES_FOLDER_HINT = Message(
    "tools.repair_files.folder_hint",
    "The whole library",
    "Repair files, placeholder in the empty box for a folder.",
)
REPAIR_FILES_FOLDER_TIP = Message(
    "tools.repair_files.folder_tip",
    "Used with “An album or a folder”. Leave it empty to check the whole library.",
    "Repair files, tooltip of the box for a folder.",
)
REPAIR_FILES_FRAMES = Message(
    "tools.repair_files.frames",
    "Broken MP3 endings",
    "Repair files, check box: a repair to look for.",
)
REPAIR_FILES_FRAMES_TIP = Message(
    "tools.repair_files.frames_tip",
    "Remove an incomplete piece at the end of a song.",
    "Repair files, tooltip of a check box.",
)
REPAIR_FILES_HEADERS = Message(
    "tools.repair_files.headers",
    "Wrong MP3 lengths",
    "Repair files, check box: a repair to look for.",
)
REPAIR_FILES_HEADERS_TIP = Message(
    "tools.repair_files.headers_tip",
    "Correct the playing time shown by music players.",
    "Repair files, tooltip of a check box.",
)
REPAIR_FILES_FLACS = Message(
    "tools.repair_files.flacs",
    "FLAC files",
    "Repair files, check box: a repair to look for.",
)
REPAIR_FILES_FLACS_TIP = Message(
    "tools.repair_files.flacs_tip",
    "Move spare space so tags can be saved, or rewrite the sound without losing quality.",
    "Repair files, tooltip of a check box.",
)
REPAIR_FILES_MP4S = Message(
    "tools.repair_files.mp4s",
    "Wrong MP4 sizes",
    "Repair files, check box: a repair to look for.",
)
REPAIR_FILES_MP4S_TIP = Message(
    "tools.repair_files.mp4s_tip",
    "A size that still counts a removed video is corrected.",
    "Repair files, tooltip of a check box.",
)
REPAIR_FILES_HIDDEN_INCOMPLETE = Message(
    "tools.repair_files.hidden_incomplete",
    "Some songs still need checking.",
    "Repair files, incomplete check.",
)
REPAIR_FILES_HIDDEN = Message(
    "tools.repair_files.hidden",
    "Hidden songs",
    "Hidden songs, hidden.",
)
REPAIR_FILES_HIDDEN_TIP = Message(
    "tools.repair_files.hidden_tip",
    "Check for the Windows Hidden mark. Choose each song to make visible.",
    "Hidden songs, hidden tip.",
)
REPAIR_FILES_HIDDEN_NOW = Message(
    "tools.repair_files.hidden_now",
    "Hidden",
    "Hidden songs, hidden now.",
)
REPAIR_FILES_HIDDEN_AFTER = Message(
    "tools.repair_files.hidden_after",
    "Visible",
    "Hidden songs, hidden after.",
)
REPAIR_FILES_HIDDEN_KNOWN = Message(
    "tools.repair_files.hidden_known",
    "BeatNeat changed this song on {day}.",
    "Hidden songs, hidden known.",
    fields={"day": "text"},
)
REPAIR_FILES_HIDDEN_UNKNOWN = Message(
    "tools.repair_files.hidden_unknown",
    "BeatNeat can't tell what hid this song.",
    "Hidden songs, hidden unknown.",
)
REPAIR_FILES_HIDDEN_GROUP = Message(
    "tools.repair_files.hidden_group",
    "Hidden by name or folder",
    "Hidden songs, hidden group.",
)
REPAIR_FILES_HIDDEN_PLACE = Message(
    "tools.repair_files.hidden_place",
    "A name starts with a dot or a folder is hidden. The song stays as it is.",
    "Hidden songs, hidden place.",
)
REPAIR_FILES_HIDDEN_SYSTEM = Message(
    "tools.repair_files.hidden_system",
    "Windows marks this as a system file. BeatNeat leaves it alone.",
    "Hidden songs, hidden system.",
)
REPAIR_FILES_HIDDEN_ONLINE = Message(
    "tools.repair_files.hidden_online",
    "This song is only online. BeatNeat leaves it alone.",
    "Hidden songs, a song that a cloud drive has not downloaded.",
)
REPAIR_FILES_HIDDEN_CHANGE = Message(
    "tools.repair_files.hidden_change",
    "Only the Hidden mark goes. The song itself is not touched. Undo puts the mark back.",
    "Hidden songs, hidden change.",
)
REPAIR_FILES_HIDDEN_WINDOWS = Message(
    "tools.repair_files.hidden_windows",
    "Only Windows uses the Hidden mark on songs.",
    "Hidden songs, hidden windows.",
)
REPAIR_FILES_HIDDEN_FOLDER = Message(
    "tools.repair_files.hidden_folder",
    "Choose a folder or selected songs to check for hidden songs.",
    "Hidden songs, hidden folder.",
)
REPAIR_FILES_SHOW = Message(
    "tools.repair_files.show",
    "Show",
    "Repair files, name of the filter chips.",
)
REPAIR_FILES_ALL = Message(
    "tools.repair_files.all",
    "All repairs",
    "Repair files, filter chip with a count.",
)
REPAIR_FILES_FRAME = Message(
    "tools.repair_files.frame",
    "Broken ending",
    "Repair files, filter chip with a count, and the name of a repair.",
)
REPAIR_FILES_HEADER = Message(
    "tools.repair_files.header",
    "Playing time",
    "Repair files, filter chip with a count, and the name of a repair.",
)
REPAIR_FILES_FLAC = Message(
    "tools.repair_files.flac",
    "FLAC",
    "Repair files, filter chip with a count, and the name of a repair.",
)
REPAIR_FILES_MP4 = Message(
    "tools.repair_files.mp4",
    "MP4 size",
    "Repair files, filter chip with a count, and the name of a repair.",
)
REPAIR_FILES_CHOICE = Message(
    "tools.repair_files.choice",
    "Needs your choice",
    "Repair files, filter chip with a count: repairs that may lose audio.",
)
REPAIR_FILES_CANNOT = Message(
    "tools.repair_files.cannot",
    "Can't repair",
    "Repair files, filter chip with a count, and shown in place of a repair.",
)
REPAIR_FILES_FINE = Message(
    "tools.repair_files.fine",
    "Nothing to repair",
    "Repair files, filter chip with a count, and shown in place of a repair.",
)
REPAIR_FILES_UNREAD = Message(
    "tools.repair_files.unread",
    "Not checked",
    "Repair files, filter chip with a count, and shown in place of a repair.",
)
REPAIR_FILES_FILE = Message(
    "tools.repair_files.file",
    "File",
    "Repair files, column.",
)
REPAIR_FILES_REPAIR = Message(
    "tools.repair_files.repair",
    "Repair",
    "Repair files, column.",
)
REPAIR_FILES_CHANGES = Message(
    "tools.repair_files.changes",
    "What changes",
    "Repair files, column with the state now and after.",
)
REPAIR_FILES_FRAME_NOW = Message(
    "tools.repair_files.frame_now",
    "Ending cut short",
    "Repair files, state now.",
)
REPAIR_FILES_FRAME_AFTER = Message(
    "tools.repair_files.frame_after",
    "Broken ending removed",
    "Repair files, state after.",
)
REPAIR_FILES_GAPS_NOW = Message(
    "tools.repair_files.gaps_now",
    "{n} gap of zeros",
    "Repair files, state now. The zeros are bytes between MP3 frames.",
    plural="{n} gaps of zeros",
    fields={"n": "number"},
)
REPAIR_FILES_GAPS_AFTER = Message(
    "tools.repair_files.gaps_after",
    "No gap",
    "Repair files, state after.",
)
REPAIR_FILES_FIRST_NOW = Message(
    "tools.repair_files.first_now",
    "Extra piece at the start",
    "Repair files, state now, of an MP3.",
)
REPAIR_FILES_FIRST_AFTER = Message(
    "tools.repair_files.first_after",
    "Removed",
    "Repair files, state after: the extra first frame of an MP3.",
)
REPAIR_FILES_CHECKSUMS_NOW = Message(
    "tools.repair_files.checksums_now",
    "{n} part may be skipped",
    "Repair files, state now, of MP3 frames.",
    plural="{n} parts may be skipped",
    fields={"n": "number"},
)
REPAIR_FILES_CHECKSUMS_AFTER = Message(
    "tools.repair_files.checksums_after",
    "Playback checks corrected",
    "Repair files, state after, of MP3 frames.",
)
REPAIR_FILES_HEADER_NOW = Message(
    "tools.repair_files.header_now",
    "Playing time may be wrong",
    "Repair files, state now.",
)
REPAIR_FILES_HEADER_AFTER = Message(
    "tools.repair_files.header_after",
    "Playing time corrected",
    "Repair files, state after.",
)
REPAIR_FILES_LENGTH_TAG = Message(
    "tools.repair_files.length_tag",
    "Length tag",
    "Repair files, name of a value: the playing time in the tags.",
)
REPAIR_FILES_PADDING_NOW = Message(
    "tools.repair_files.padding_now",
    "Extra space before the sound",
    "Repair files, state now, of a FLAC.",
)
REPAIR_FILES_PADDING_AFTER = Message(
    "tools.repair_files.padding_after",
    "Space moved into the tags",
    "Repair files, state after, of a FLAC.",
)
REPAIR_FILES_FLAC_NOW = Message(
    "tools.repair_files.flac_now",
    "Sound is hard to read",
    "Repair files, state now, of a FLAC.",
)
REPAIR_FILES_FLAC_AFTER = Message(
    "tools.repair_files.flac_after",
    "Sound checked",
    "Repair files, state after, of a FLAC.",
)
REPAIR_FILES_MP4_NOW = Message(
    "tools.repair_files.mp4_now",
    "Counts a part that is gone",
    "Repair files, state now, of an MP4.",
)
REPAIR_FILES_MP4_AFTER = Message(
    "tools.repair_files.mp4_after",
    "Counts what is there",
    "Repair files, state after, of an MP4.",
)
REPAIR_FILES_FOUND = Message(
    "tools.repair_files.found",
    "{n} file can be repaired",
    "Repair files, heading of the result.",
    plural="{n} files can be repaired",
    fields={"n": "number"},
)
REPAIR_FILES_NONE = Message(
    "tools.repair_files.none",
    "Nothing to repair here",
    "Repair files, heading of the result.",
)
REPAIR_FILES_NONE_IN = Message(
    "tools.repair_files.none_in",
    "Nothing to repair in the {n} file checked",
    "Repair files, heading of a result that does not cover every file.",
    plural="Nothing to repair in the {n} files checked",
    fields={"n": "number"},
)
REPAIR_FILES_NONE_CHECKED = Message(
    "tools.repair_files.none_checked",
    "No file was checked",
    "Repair files, heading of the result.",
)
REPAIR_FILES_READ = Message(
    "tools.repair_files.read",
    "Checked {n} file. Nothing was written.",
    "Repair files, below the heading of the result.",
    plural="Checked {n} files. Nothing was written.",
    fields={"n": "number"},
)
REPAIR_FILES_OTHER_KIND = Message(
    "tools.repair_files.other_kind",
    "{n} that no chosen repair fits",
    "Repair files, end of the heading of a result: files of the scope that were left out.",
    plural="{n} that no chosen repair fits",
    fields={"n": "number"},
)
REPAIR_FILES_OTHERS = Message(
    "tools.repair_files.others",
    "{n} other file was left out: no chosen repair fits it.",
    "Repair files, below the cards and below the heading of the result.",
    plural="{n} other files were left out: no chosen repair fits them.",
    fields={"n": "number"},
)
REPAIR_FILES_COVERAGE = Message(
    "tools.repair_files.coverage",
    "{n} file to check",
    "Repair files, below the cards.",
    plural="{n} files to check",
    fields={"n": "number"},
)
REPAIR_FILES_COVERAGE_NONE = Message(
    "tools.repair_files.coverage_none",
    "No file to check.",
    "Repair files, below the cards.",
)
REPAIR_FILES_NO_KIND = Message(
    "tools.repair_files.no_kind",
    "Choose at least one repair to look for.",
    "Repair files, why the check can't start.",
)
REPAIR_FILES_INCOMPLETE = Message(
    "tools.repair_files.incomplete",
    "Some of the {n} selected tracks are missing. Select the tracks again in Library.",
    "Repair files, why the check can't start.",
    fields={"n": "number"},
)
REPAIR_FILES_APPLY = Message(
    "tools.repair_files.apply",
    "Repair {n} file…",
    "Repair files, the button that plans the repairs and asks for the confirmation.",
    plural="Repair {n} files…",
    fields={"n": "number"},
)
REPAIR_FILES_WHY_FRAME = Message(
    "tools.repair_files.why_frame",
    "The song ends abruptly. The repair removes the broken ending. If music is missing, "
    "look for a complete copy first.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_WHY_LENGTH = Message(
    "tools.repair_files.why_length",
    "Players show the wrong length. The repair corrects it without changing the sound.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_WHY_HEADER = Message(
    "tools.repair_files.why_header",
    "Players may show the wrong length. The repair corrects it without changing the sound.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_WHY_GAPS = Message(
    "tools.repair_files.why_gaps",
    "Empty gaps interrupt this MP3. The repair removes the gaps.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_WHY_FIRST = Message(
    "tools.repair_files.why_first",
    "A silent extra piece at the start gives players the wrong length. The repair "
    "removes it without changing the sound.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_WHY_CHECKSUMS = Message(
    "tools.repair_files.why_checksums",
    "Some players skip parts of this song. The repair corrects the playback checks "
    "without changing the sound.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_WHY_PADDING = Message(
    "tools.repair_files.why_padding",
    "A forgotten block of padding stands before the audio, and some programs then refuse "
    "to write tags. The repair joins it to the tags. The audio stays as it is.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_WHY_FLAC = Message(
    "tools.repair_files.why_flac",
    "Some players may skip parts of the song. Repair files rebuilds the file from "
    "the sound it can read.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_WHY_FLAC_LOST = Message(
    "tools.repair_files.why_flac_lost",
    "{seconds} seconds of audio can't be read any more. No repair brings them back.",
    "Repair files, a second sentence about a file.",
    fields={"seconds": "text"},
)
REPAIR_FILES_WHY_MP4 = Message(
    "tools.repair_files.why_mp4",
    "The file still counts a part that was removed, such as a video, and some programs "
    "then refuse to write tags. The repair corrects that size. Nothing else changes.",
    "Repair files, why a file is listed.",
)
REPAIR_FILES_CHOICE_GAPS = Message(
    "tools.repair_files.choice_gaps",
    "Music may have been in these gaps. After the repair, nothing shows where. Listen to "
    "the song, and tick it only if it sounds complete.",
    "Repair files, why a file waits for a choice.",
)
REPAIR_FILES_CHOICE_LENGTH = Message(
    "tools.repair_files.choice_length",
    "The length tag says that the song lasts longer than what plays, so music may be "
    "missing. Listen to the song, and tick it only if it sounds complete.",
    "Repair files, why a file waits for a choice.",
)
REPAIR_FILES_CHOICE_OTHER = Message(
    "tools.repair_files.choice_other",
    "The file also holds about {seconds} seconds of audio in another format. After the repair, "
    "players may show {after} and stop there. Tick it only if that is the right length.",
    "Repair files, why a file waits for a choice. A playing time, as in 3:25.",
    fields={"seconds": "text", "after": "text"},
)
REPAIR_FILES_CHOICE_FLAC = Message(
    "tools.repair_files.choice_flac",
    "The sound could not be matched to the original, so some of it may already be "
    "damaged. After the repair, nothing shows that any more. Listen to the song or "
    "compare it with a backup first, and tick it only if it sounds right.",
    "Repair files, why a file waits for a choice.",
)
REPAIR_FILES_WHY_CANNOT = Message(
    "tools.repair_files.why_cannot",
    "{repair}: {reason}.",
    "Repair files, why a file can't be repaired. The reason is a part of a sentence.",
    fields={"repair": "text", "reason": "text"},
)
REPAIR_FILES_WHY_FINE = Message(
    "tools.repair_files.why_fine",
    "None of the chosen repairs is needed.",
    "Repair files, about a file that is right.",
)
REPAIR_FILES_OTHER_FORMAT = Message(
    "tools.repair_files.other_format",
    "No chosen repair fits",
    "Repair files, in the list beside a file of the chosen folder whose format the chosen repairs "
    "are not for.",
)
REPAIR_FILES_WHY_FORMAT = Message(
    "tools.repair_files.why_format",
    "None of the chosen repairs fits this kind of file.",
    "Repair files, about a file.",
)
REPAIR_FILES_NOTE_UNDO = Message(
    "tools.repair_files.note_undo",
    "The original is kept, and Undo puts it back.",
    "Repair files, a hint about a repair.",
)
REPAIR_FILES_NOTE_COPY = Message(
    "tools.repair_files.note_copy",
    "Look for a complete copy in Tools > Audio files > Compare with backup copies.",
    "Repair files, a hint about a file that can't be repaired. Tool names.",
)
REPAIR_FILES_FACT_FOUND = Message(
    "tools.repair_files.fact_found",
    "What the check found",
    "Repair files, name of the folded technical details.",
)
REPAIR_FILES_REASON_FRAME = Message(
    "tools.repair_files.reason_frame",
    "it isn't an ordinary file",
    "Repair files, part of a sentence: why a file can't be repaired.",
)
REPAIR_FILES_REASON_COPY = Message(
    "tools.repair_files.reason_copy",
    "a temporary copy could not be made",
    "Repair files, part of a sentence: why a file can't be repaired.",
)
REPAIR_FILES_REASON_OTHER = Message(
    "tools.repair_files.reason_other",
    "it can't be repaired safely",
    "Repair files, part of a sentence: why a file can't be repaired.",
)
REPAIR_FILES_REASON_GONE = Message(
    "tools.repair_files.reason_gone",
    "it is no longer in the library",
    "Repair files, part of a sentence: why a file can't be repaired.",
)
REPAIR_FILES_TITLE = Message(
    "tools.repair_files.title",
    "Repair {n} file",
    "Repair files, title and button of the confirmation.",
    plural="Repair {n} files",
    fields={"n": "number"},
)
REPAIR_FILES_CONFIRM = Message(
    "tools.repair_files.confirm",
    "Tags, covers and ratings stay. Each new file is checked before it takes the old "
    "one's place, and the original is kept.",
    "Repair files, first sentences of the confirmation.",
)
REPAIR_FILES_CONFIRM_CHOICE = Message(
    "tools.repair_files.confirm_choice",
    "{n} file may be missing audio. You ticked it yourself. After the repair, nothing "
    "shows that any more.",
    "Repair files, a warning in the confirmation.",
    plural=(
        "{n} files may be missing audio. You ticked them yourself. After the repair, nothing "
        "shows that any more."
    ),
    fields={"n": "number"},
)
REPAIR_FILES_MARKED = Message(
    "tools.repair_files.marked",
    "{repair} (may be missing audio)",
    "Repair files, a repair in the table of the confirmation.",
    fields={"repair": "text"},
)
REPAIR_FILES_CONFIRM_CHANGED = Message(
    "tools.repair_files.confirm_changed",
    "{n} file changed since the check and is left out.",
    "Repair files, a note in the confirmation.",
    plural="{n} files changed since the check and are left out.",
    fields={"n": "number"},
)
REPAIR_FILES_CONFIRM_GONE = Message(
    "tools.repair_files.confirm_gone",
    "{n} file is no longer in the library and is left out.",
    "Repair files, a note in the confirmation.",
    plural="{n} files are no longer in the library and are left out.",
    fields={"n": "number"},
)
REPAIR_FILES_CHANGED_ALL = Message(
    "tools.repair_files.changed_all",
    "These files changed since the check, so nothing was planned. Check again.",
    "Repair files, why no repair can start.",
)
REPAIR_FILES_DONE = Message(
    "tools.repair_files.done",
    "Repaired {n} file.",
    "Repair files, result.",
    plural="Repaired {n} files.",
    fields={"n": "number"},
)
REPAIR_FILES_PARTLY = Message(
    "tools.repair_files.partly",
    "{n} file got only the first of its two repairs.",
    "Repair files, result.",
    plural="{n} files got only the first of their two repairs.",
    fields={"n": "number"},
)
REPAIR_FILES_FAILED = Message(
    "tools.repair_files.failed",
    "{n} file could not be repaired. This repair left it as it was.",
    "Repair files, result. Another window may have changed the file, so don't say 'unchanged'.",
    plural="{n} files could not be repaired. This repair left them as they were.",
    fields={"n": "number"},
)
REPAIR_FILES_UNFINISHED = Message(
    "tools.repair_files.unfinished",
    "{n} file has a repair that did not finish. Activity says why.",
    "Repair files, result. Activity is a part of the app.",
    plural="{n} files have a repair that did not finish. Activity says why.",
    fields={"n": "number"},
)
REPAIR_FILES_NOT_STARTED = Message(
    "tools.repair_files.not_started",
    "{n} file was not started.",
    "Repair files, result after Cancel.",
    plural="{n} files were not started.",
    fields={"n": "number"},
)
REPAIR_FILES_UNKNOWN = Message(
    "tools.repair_files.unknown",
    "It is not known whether {n} file was repaired.",
    "Repair files, result when the background server does not answer any more.",
    plural="It is not known whether {n} files were repaired.",
    fields={"n": "number"},
)
REPAIR_FILES_LOST = Message(
    "tools.repair_files.lost",
    "The background server does not answer. It may have gone on. Look in Activity.",
    "Repair files, result. Activity is a page.",
)
REPAIR_FILES_ELSEWHERE = Message(
    "tools.repair_files.elsewhere",
    "Another window or program is making these repairs now. Look in Activity.",
    "Repair files, result when the same repairs were started twice. Activity is a page.",
)
REPAIR_FILES_CHOOSE_THERE = Message(
    "tools.repair_files.choose_there",
    "May lose audio. Choose the file in Tools > Audio files > Repair files.",
    "Library, Repair FLAC: why a file was left out.",
)
REPAIR_FILES_LEFT_CHANGED = Message(
    "tools.repair_files.left_changed",
    "The file changed since the check.",
    "Repair files, why a file lost its tick.",
)
REPAIR_FILES_LEFT_GONE = Message(
    "tools.repair_files.left_gone",
    "The file is no longer in the library.",
    "Repair files, why a file lost its tick.",
)
REPAIR_FILES_LEFT_PARTLY = Message(
    "tools.repair_files.left_partly",
    "Only the first of its two repairs was made.",
    "Repair files, why a file lost its tick.",
)
REPAIR_FILES_LEFT_UNFINISHED = Message(
    "tools.repair_files.left_unfinished",
    "Its repair did not finish. Activity says why.",
    "Repair files, why a file lost its tick. Activity is a page.",
)
REPAIR_FILES_LEFT_UNKNOWN = Message(
    "tools.repair_files.left_unknown",
    "It is not known whether the file was repaired. Look in Activity.",
    "Repair files, why a file lost its tick. Activity is a page.",
)
REPAIR_FILES_ENDED = Message(
    "tools.repair_files.ended",
    "Stopped before it finished. Check again to see which files still need a repair.",
    "Repair files, result when the background server ended the repairs without a list.",
)
REPAIR_FILES_LINE_DONE = Message(
    "tools.repair_files.line_done",
    "{file}: repaired",
    "Repair files, a line of the result.",
    fields={"file": "text"},
)
REPAIR_FILES_LINE_PROBLEM = Message(
    "tools.repair_files.line_problem",
    "{file}: {reason}",
    "Repair files, a line of the result with the reason.",
    fields={"file": "text", "reason": "text"},
)
REPAIR_FILES_LINE_CHANGED = Message(
    "tools.repair_files.line_changed",
    "{file}: changed since the check, left out",
    "Repair files, a line of the result.",
    fields={"file": "text"},
)
REPAIR_FILES_LINE_GONE = Message(
    "tools.repair_files.line_gone",
    "{file}: no longer in the library, left out",
    "Repair files, a line of the result.",
    fields={"file": "text"},
)
REPAIR_FILES_LINE_CHOICE = Message(
    "tools.repair_files.line_choice",
    "{file}: may be missing audio, ticked by you",
    "Repair files, a line of the plan.",
    fields={"file": "text"},
)
REPAIR_FILES_LINE_WAITING = Message(
    "tools.repair_files.line_waiting",
    "{file}: not started",
    "Repair files, a line of the result after Cancel.",
    fields={"file": "text"},
)
REPAIR_FILES_UNDO_TITLE = Message(
    "tools.repair_files.undo_title",
    "Undo the repair of {n} file",
    "Repair files, title and button of the question before Undo.",
    plural="Undo the repair of {n} files",
    fields={"n": "number"},
)
REPAIR_FILES_UNDO_TEXT = Message(
    "tools.repair_files.undo_text",
    "The original files come back exactly as they were.",
    "Repair files, the question before Undo.",
)
REPAIR_FILES_UNDO_NOW = Message(
    "tools.repair_files.undo_now",
    "Repaired",
    "Repair files, state now, before Undo.",
)
REPAIR_FILES_UNDO_AFTER = Message(
    "tools.repair_files.undo_after",
    "Original",
    "Repair files, state after Undo.",
)
REPAIR_FILES_UNDONE = Message(
    "tools.repair_files.undone",
    "Put back {n} original file.",
    "Repair files, result of Undo.",
    plural="Put back {n} original files.",
    fields={"n": "number"},
)
REPAIR_FILES_UNDO_LEFT = Message(
    "tools.repair_files.undo_left",
    "{n} file could not be put back. Undo tries it again.",
    "Repair files, result of Undo.",
    plural="{n} files could not be put back. Undo tries them again.",
    fields={"n": "number"},
)
REPAIR_FILES_ALREADY_BACK = Message(
    "tools.repair_files.already_back",
    "{n} original file was already back.",
    "Repair files, result of Undo: another window or Activity put it back before.",
    plural="{n} original files were already back.",
    fields={"n": "number"},
)
REPAIR_FILES_REPAIRED_AGAIN = Message(
    "tools.repair_files.repaired_again",
    "{n} file was put back before and then repaired again. It is repaired now.",
    "Repair files, result of Undo: another window put it back and repaired it once more.",
    plural="{n} files were put back before and then repaired again. They are repaired now.",
    fields={"n": "number"},
)
REPAIR_FILES_BACK_UNSURE = Message(
    "tools.repair_files.back_unsure",
    "{n} file was put back before. A later repair may have changed it. Look in Activity.",
    "Repair files, result of Undo. Activity is a page.",
    plural="{n} files were put back before. A later repair may have changed them. Look in "
    "Activity.",
    fields={"n": "number"},
)
REPAIR_FILES_IS_UNDONE = Message(
    "tools.repair_files.is_undone",
    "The repair of {n} file is undone.",
    "Repair files, result of Undo when the background server did not say what it did.",
    plural="The repairs of {n} files are undone.",
    fields={"n": "number"},
)

# Kinds of files ---------------------------------------------------------------------------------

CONVERT_UNSUPPORTED_LAYOUT = Message(
    "tools.convert.unsupported_layout",
    "This format cannot keep the speaker positions. Try WAV instead.",
    "Reason shown when checking a song.",
)
CONVERT_CHANGED_LAYOUT = Message(
    "tools.convert.changed_layout",
    "The new file changed the speaker positions.",
    "Reason shown when checking a song.",
)
CONVERT_CLIP = Message(
    "tools.convert.clip",
    "This song would clip. Keep it or lower the volume with Audio leveling first.",
    "Reason shown when checking a song.",
)
CONVERT_OPUS_CAP = Message(
    "tools.convert.opus_cap",
    "The cap limits the Opus encoder. Players decode Opus at 48 kHz.",
    "Reason shown when checking a song.",
)
CONVERT_FINGERPRINT_SOURCE = Message(
    "tools.convert.fingerprint_source",
    "This song is too short or too steady to check its new file, so it stays as it is.",
    "Reason shown when checking a song.",
)
CONVERT_FINGERPRINT_TOOL = Message(
    "tools.convert.fingerprint_tool",
    "BeatNeat could not read a fingerprint for this song. Check fpcalc in Settings.",
    "Reason shown when checking a song.",
)
CONVERT_KINDS = Message(
    "tools.convert.kinds",
    "Kinds of files",
    "Sound workshop, the chips with a kind each, such as FLAC 1,203.",
)
CONVERT_KIND_TIP = Message(
    "tools.convert.kind_tip",
    "Take the {kind} files",
    "Sound workshop, tooltip of the chip of one kind of files.",
    fields={"kind": "text"},
)
CONVERT_CHOOSE_KIND = Message(
    "tools.convert.choose_kind",
    "Choose at least one kind of file.",
    "Sound workshop, why Check is off.",
)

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
DUP_FACTOR_REACH = Message(
    "duplicates.factor.reach",
    "audio that reaches a higher frequency",
    "Duplicates. Explain an observed ranking criterion while preserving measured values.",
)
BACKUPS_SUBTITLE = Message(
    "tools.backup_compare.subtitle",
    "Is any music missing since a backup copy was made?",
    "Compare with backup copies, the line below the title.",
)
BACKUPS_START = Message(
    "tools.backup_compare.start_pairs",
    "Compare now only reads your music and backup copies. Only files BeatNeat kept "
    "a recovery copy of can be restored here.",
    "Compare with backup copies, before the first check.",
)
BACKUPS_COMPARE = Message(
    "tools.backup_compare.compare",
    "Compare now",
    "Compare with backup copies, the button that starts the first check.",
)
BACKUPS_SELECTED = Message(
    "tools.backup_compare.selected",
    "Only these files and copies with the same name. You cannot restore files here.",
    "Compare with backup copies, the Selected in Library choice.",
)
BACKUPS_SELECTED_CLEAR = Message(
    "tools.backup_compare.selected_clear",
    "No differences found for the selected files.",
    "Compare with backup copies, only after every selected file was compared.",
)
BACKUPS_SCOPE = Message(
    "tools.backup_compare.scope",
    "Every backup copy",
    "Compare with backup copies, short words under the step Scope: what a check covers.",
)
BACKUPS_SHOW = Message(
    "tools.backup_compare.show",
    "Show",
    "Compare with backup copies, spoken name of the filter chips.",
)
BACKUPS_MISSING = Message(
    "tools.backup_compare.missing",
    "Missing, empty or changed",
    "Compare with backup copies, filter chip with a count: files that are missing, empty or "
    "changed and that nothing BeatNeat did explains.",
)
BACKUPS_MISSING_TIP = Message(
    "tools.backup_compare.missing_tip",
    "No move, removal or change by BeatNeat explains these files.",
    "Compare with backup copies, tip of the Missing chip.",
)
BACKUPS_REMOVED = Message(
    "tools.backup_compare.removed",
    "Removed by BeatNeat",
    "Compare with backup copies, filter chip with a count.",
)
BACKUPS_REMOVED_TIP = Message(
    "tools.backup_compare.removed_tip",
    "You deleted them in Library, or BeatNeat moved an unreadable file to the recovery folder.",
    "Compare with backup copies, tip of the Removed by BeatNeat chip.",
)
BACKUPS_BETTER = Message(
    "tools.backup_compare.better",
    "Replaced by a better copy",
    "Compare with backup copies, filter chip with a count.",
)
BACKUPS_BETTER_TIP = Message(
    "tools.backup_compare.better_tip",
    "Removed as a duplicate. The copy that was kept is in the Library.",
    "Compare with backup copies, tip of the Replaced by a better copy chip.",
)
BACKUPS_BEFORE = Message(
    "tools.backup_compare.before",
    "Gone before BeatNeat saw them",
    "Compare with backup copies, filter chip with a count.",
)
BACKUPS_BEFORE_TIP = Message(
    "tools.backup_compare.before_tip",
    "They were gone or different before BeatNeat first scanned their folder.",
    "Compare with backup copies, tip of the Gone before BeatNeat saw them chip.",
)
BACKUPS_ALL = Message(
    "tools.backup_compare.all",
    "All",
    "Compare with backup copies, filter chip with a count: every listed file.",
)
BACKUPS_FILE = Message(
    "tools.backup_compare.file",
    "File",
    "Compare with backup copies, column.",
)
BACKUPS_ALBUM = Message(
    "tools.backup_compare.album",
    "Album folder",
    "Compare with backup copies, column.",
)
BACKUPS_NOW = Message(
    "tools.backup_compare.now",
    "In the Library",
    "Compare with backup copies, column: what is there now (missing, empty, changed).",
)
BACKUPS_BACK = Message(
    "tools.backup_compare.back",
    "Can it come back?",
    "Compare with backup copies, column.",
)
BACKUPS_CAN = Message(
    "tools.backup_compare.can",
    "Yes, from the recovery folder",
    "Compare with backup copies, a file that can be restored.",
)
BACKUPS_COPY_ONLY = Message(
    "tools.backup_compare.copy_only",
    "Only in the backup",
    "Compare with backup copies, a file that BeatNeat can't restore; the backup copy has it.",
)
BACKUPS_COPY_DIFFERS = Message(
    "tools.backup_compare.copy_differs",
    "The backup copy is different",
    "Compare with backup copies, a file that is in the Library but not as in the backup copy.",
)
BACKUPS_NO_COPY = Message(
    "tools.backup_compare.no_copy",
    "No copy found",
    "Compare with backup copies, a file that neither the recovery folder nor a backup copy has.",
)
BACKUPS_NOW_DELETED = Message(
    "tools.backup_compare.now_deleted",
    "Deleted in Library, {when}",
    "Compare with backup copies, how a file is now: a person deleted it in the Library workspace. "
    "{when} is a date.",
    fields={"when": "text"},
)
BACKUPS_NOW_UNREADABLE = Message(
    "tools.backup_compare.now_unreadable",
    "Unreadable, removed {when}",
    "Compare with backup copies, how a file is now: BeatNeat could not read it and moved it to the "
    "recovery folder. {when} is a date.",
    fields={"when": "text"},
)
BACKUPS_NOW_DUPLICATE = Message(
    "tools.backup_compare.now_duplicate",
    "Duplicate, removed {when}",
    "Compare with backup copies, how a file is now: removed as a duplicate, without a record of "
    "the copy that was kept. {when} is a date.",
    fields={"when": "text"},
)
BACKUPS_FOUND = Message(
    "tools.backup_compare.found",
    "{n} file is missing that your backup still has",
    "Compare with backup copies, heading of the result.",
    plural="{n} files are missing that your backup still has",
    fields={"n": "number"},
)
BACKUPS_FOUND_MIXED = Message(
    "tools.backup_compare.found_mixed",
    "{n} file is missing, empty or changed",
    "Compare with backup copies, heading of the result when some of the files are there but "
    "empty or changed.",
    plural="{n} files are missing, empty or changed",
    fields={"n": "number"},
)
BACKUPS_CLEAR = Message(
    "tools.backup_compare.clear",
    "Nothing is missing",
    "Compare with backup copies, heading of the result when every file was accounted for.",
)
BACKUPS_CLEAR_ELSE = Message(
    "tools.backup_compare.clear_else",
    "Nothing else is missing",
    "Compare with backup copies, heading of the result when every file was accounted for, but "
    "BeatNeat removed some of the songs. The line below says how many.",
)
BACKUPS_REMOVED_COUNT = Message(
    "tools.backup_compare.removed_count",
    "{n} song of the backup was removed in BeatNeat",
    "Compare with backup copies, under the heading, beside the button that lists them.",
    plural="{n} songs of the backup were removed in BeatNeat",
    fields={"n": "number"},
)
BACKUPS_REVIEW_REMOVED = Message(
    "tools.backup_compare.review_removed",
    "{n} removed in BeatNeat",
    "Compare with backup copies, small line under the step Review: songs of the backup that were "
    "removed in BeatNeat.",
    plural="{n} removed in BeatNeat",
    fields={"n": "number"},
)
BACKUPS_LIST_GONE = Message(
    "tools.backup_compare.list_gone",
    "{n} removed or gone",
    "List of tools, badge of Compare with backup copies: songs of a backup copy that were removed "
    "in BeatNeat, or were gone before its first scan. Nothing else is missing.",
    plural="{n} removed or gone",
    fields={"n": "number"},
)
BACKUPS_CHECKUP_GONE = Message(
    "tools.backup_compare.checkup_gone",
    "song of a backup copy that was removed in BeatNeat, or gone before its first scan",
    "After its number, in the Library check-up.",
    plural="songs of a backup copy that were removed in BeatNeat, or gone before its first scan",
)
BACKUPS_CLEAR_PART = Message(
    "tools.backup_compare.clear_part",
    "Not everything was compared",
    "Compare with backup copies, heading of the result when BeatNeat can't say that all of it was "
    "compared. It must not sound as if all is well.",
)
BACKUPS_FOUND_BEFORE = Message(
    "tools.backup_compare.found_before",
    "{n} file was gone or different before BeatNeat first saw it",
    "Compare with backup copies, heading of the result: files of a backup copy that BeatNeat "
    "never saw in the Library, so it can't say what happened.",
    plural="{n} files were gone or different before BeatNeat first saw them",
    fields={"n": "number"},
)
BACKUPS_WRONG = Message(
    "tools.backup_compare.wrong",
    "Is this the right backup folder?",
    "Compare with backup copies, heading of the result when almost no file of a backup folder "
    "has a place in the Library.",
)
BACKUPS_WRONG_FOLDER = Message(
    "tools.backup_compare.wrong_folder",
    "Only {n} of {total} files in {folder} has a place in {library}. A backup folder needs the "
    "same folders inside as the Library folder it belongs to. You can change it in Settings.",
    "Compare with backup copies, a backup folder that is probably the wrong one.",
    plural="Only {n} of {total} files in {folder} have a place in {library}. A backup folder "
    "needs the same folders inside as the Library folder it belongs to. You can change it in "
    "Settings.",
    fields={"n": "number", "total": "number", "folder": "text", "library": "text"},
)
BACKUPS_UNREAD = Message(
    "tools.backup_compare.unread",
    "Not compared",
    "Compare with backup copies, filter chip with a count, and the state of a file: BeatNeat "
    "could not read it, or its folder.",
)
BACKUPS_UNREAD_TIP = Message(
    "tools.backup_compare.unread_tip",
    "BeatNeat could not read or check these folders or files, so it can't say whether music is "
    "missing.",
    "Compare with backup copies, tip of the Not compared chip.",
)
BACKUPS_UNREAD_ROW = Message(
    "tools.backup_compare.unread_row",
    "{path} could not be read ({reason}).",
    "Compare with backup copies, a folder or file that was not compared, with the reason from "
    "the operating system.",
    fields={"path": "text", "reason": "text"},
)
BACKUPS_NOT_READ_ROW = Message(
    "tools.backup_compare.not_read_row",
    "{path} could not be read.",
    "Compare with backup copies, a folder or file that was not compared.",
    fields={"path": "text"},
)
BACKUPS_LINK_ROW = Message(
    "tools.backup_compare.link_row",
    "{path} is a link. BeatNeat doesn't follow links.",
    "Compare with backup copies, a link in a backup folder or the Library.",
    fields={"path": "text"},
)
BACKUPS_NO_COPY_ROW = Message(
    "tools.backup_compare.no_copy_row",
    "No backup copy found for {path}.",
    "Compare with backup copies, a selected file without a matching copy.",
    fields={"path": "text"},
)
BACKUPS_EMPTY_COPY_ROW = Message(
    "tools.backup_compare.empty_copy_row",
    "{path} is empty (0 bytes), so there is nothing to compare with.",
    "Compare with backup copies, a file of a backup copy.",
    fields={"path": "text"},
)
BACKUPS_NO_ORIGINAL_ROW = Message(
    "tools.backup_compare.no_original_row",
    "BeatNeat changed or removed {path}, and it can't check that the song is whole. The original "
    "is gone, or another program changed the song since. If you still have it, listen to it to the "
    "end.",
    "Compare with backup copies, a song that can't be compared with its backup copy because "
    "BeatNeat repaired it, gave it another format, or removed it.",
    fields={"path": "text"},
)
BACKUPS_KEPT_UNPROVEN_ROW = Message(
    "tools.backup_compare.kept_unproven_row",
    "BeatNeat removed {path} as a duplicate, and it can't check that the copy it kept still has "
    "the whole song. If you can, listen to that copy to the end.",
    "Compare with backup copies, a song that can't be compared with its backup copy.",
    fields={"path": "text"},
)
BACKUPS_SAME_NAME_ROW = Message(
    "tools.backup_compare.same_name_row",
    "{path} was not compared. Another file there has the same name, only with other capital "
    "letters.",
    "Compare with backup copies, a file on a drive that tells capital letters apart.",
    fields={"path": "text"},
)
BACKUPS_NO_BACKUP = Message(
    "tools.backup_compare.no_backup",
    "{folder} has no backup copy here, so BeatNeat can't say whether music is missing from it.",
    "Compare with backup copies, a Library folder for which no backup folder was compared.",
    fields={"folder": "text"},
)
BACKUPS_UNREAD_MORE = Message(
    "tools.backup_compare.unread_more",
    "and {n} more. They are in the list of files under Not compared.",
    "Compare with backup copies, below the first folders and files that were not compared.",
    fields={"n": "number"},
)
BACKUPS_NOT_KNOWN = Message(
    "tools.backup_compare.not_known",
    "Not known",
    "Compare with backup copies, whether a file can come back that could not be compared.",
)
BACKUPS_BY_SIZE = Message(
    "tools.backup_compare.by_size",
    "Compared by size only: a damaged song that kept its size is not noticed. To compare the "
    "contents too, choose By size and SHA-256 in Settings.",
    "Compare with backup copies, below the result. The setting's choice is called By size and "
    "SHA-256.",
)
BACKUPS_OPEN_FOLDERS = Message(
    "tools.backup_compare.open_folders",
    "{n} folder doesn't answer",
    "Compare with backup copies, part of the heading: folders that were not compared.",
    plural="{n} folders don't answer",
    fields={"n": "number"},
)
BACKUPS_OPEN_NO_BACKUP = Message(
    "tools.backup_compare.open_no_backup",
    "{n} Library folder has no backup copy",
    "Compare with backup copies, part of the heading: nothing was compared for these folders.",
    plural="{n} Library folders have no backup copy",
    fields={"n": "number"},
)
BACKUPS_SYSTEM_FOLDERS = Message(
    "tools.backup_compare.system_folders",
    "Not looked into, because they belong to the system: {folders}.",
    "Compare with backup copies, below the result: recycle bins and other system folders at the "
    "top of a drive, as a list of paths.",
    fields={"folders": "text"},
)
BACKUPS_OPEN_EMPTY = Message(
    "tools.backup_compare.open_empty",
    "{n} backup folder has no audio files",
    "Compare with backup copies, part of the heading.",
    plural="{n} backup folders have no audio files",
    fields={"n": "number"},
)
BACKUPS_OPEN_EMPTY_COPIES = Message(
    "tools.backup_compare.open_empty_copies",
    "{n} backup copy is empty (0 bytes)",
    "Compare with backup copies, part of the heading: files in the backup without any content.",
    plural="{n} backup copies are empty (0 bytes)",
    fields={"n": "number"},
)
BACKUPS_OPEN_NO_ORIGINAL = Message(
    "tools.backup_compare.open_no_original",
    "{n} changed or removed song can't be checked",
    "Compare with backup copies, short state: songs that BeatNeat repaired, converted or removed "
    "and whose original is not there to compare.",
    plural="{n} changed or removed songs can't be checked",
    fields={"n": "number"},
)
BACKUPS_OPEN_KEPT = Message(
    "tools.backup_compare.open_kept",
    "{n} kept copy could not be checked",
    "Compare with backup copies, part of the heading: songs whose duplicate was removed, and "
    "nothing shows that the copy that was kept still has the song.",
    plural="{n} kept copies could not be checked",
    fields={"n": "number"},
)
BACKUPS_OPEN_LINKS = Message(
    "tools.backup_compare.open_links",
    "{n} link was not followed",
    "Compare with backup copies, part of the heading: links in the folders are not compared.",
    plural="{n} links were not followed",
    fields={"n": "number"},
)
BACKUPS_OPEN_WRONG = Message(
    "tools.backup_compare.open_wrong",
    "{n} folder may be the wrong one",
    "Compare with backup copies, part of the heading: backup folders in which almost no file has "
    "a place in the Library.",
    plural="{n} folders may be the wrong ones",
    fields={"n": "number"},
)
BACKUPS_NONE_READ = Message(
    "tools.backup_compare.none_read",
    "No music was compared",
    "Compare with backup copies, heading of the result when no backup copy had an audio file to "
    "compare.",
)
BACKUPS_COPIES = Message(
    "tools.backup_compare.copies",
    "{n} backup copy",
    "Compare with backup copies, part of a sentence: how many backup folders were read.",
    plural="{n} backup copies",
    fields={"n": "number"},
)
BACKUPS_READ = Message(
    "tools.backup_compare.read",
    "Compared {n} file of {copies}",
    "Compare with backup copies, below the heading. {copies} is '2 backup copies'.",
    plural="Compared {n} files of {copies}",
    fields={"n": "number", "copies": "text"},
)
BACKUPS_IN_ALBUMS = Message(
    "tools.backup_compare.in_albums",
    "In {n} album",
    "Compare with backup copies, first part of the line under the heading.",
    plural="In {n} albums",
    fields={"n": "number"},
)
BACKUPS_COME_BACK = Message(
    "tools.backup_compare.come_back",
    "{n} can come back from the recovery folder",
    "Compare with backup copies, part of the line under the heading.",
    fields={"n": "number"},
)
BACKUPS_ONLY_BACKUP = Message(
    "tools.backup_compare.only_backup",
    "{n} is only in the backup",
    "Compare with backup copies, part of the line under the heading.",
    plural="{n} are only in the backup",
    fields={"n": "number"},
)
BACKUPS_DIFFER = Message(
    "tools.backup_compare.differ",
    "{n} differs from the backup",
    "Compare with backup copies, part of the line under the heading.",
    plural="{n} differ from the backup",
    fields={"n": "number"},
)
BACKUPS_NOWHERE = Message(
    "tools.backup_compare.nowhere",
    "{n} has no copy here",
    "Compare with backup copies, part of the line under the heading: neither the recovery "
    "folder nor a backup copy has the file.",
    plural="{n} have no copy here",
    fields={"n": "number"},
)
BACKUPS_UNSURE = Message(
    "tools.backup_compare.unsure",
    "{n} is not checked since the last change",
    "Compare with backup copies, part of the line under the heading.",
    plural="{n} are not checked since the last change",
    fields={"n": "number"},
)
BACKUPS_CLEAR_TEXT = Message(
    "tools.backup_compare.clear_text",
    "Every song of {copies} is in the Library.",
    "Compare with backup copies, the result when nothing is missing. {copies} is '2 backup "
    "copies'.",
    fields={"copies": "text"},
)
BACKUPS_CLEAR_ELSE_TEXT = Message(
    "tools.backup_compare.clear_else_text",
    "Every other song of {copies} is in the Library.",
    "Compare with backup copies, below the number of songs that BeatNeat removed. {copies} is '2 "
    "backup copies'.",
    fields={"copies": "text"},
)
BACKUPS_TILE_REMOVED = Message(
    "tools.backup_compare.tile_removed",
    "removed by BeatNeat",
    "Compare with backup copies, under a large number.",
)
BACKUPS_TILE_BETTER = Message(
    "tools.backup_compare.tile_better",
    "replaced by a better copy",
    "Compare with backup copies, under a large number.",
)
BACKUPS_EXPLAINED = Message(
    "tools.backup_compare.explained",
    "Explained: {removed} removed by BeatNeat · {better} replaced by a better copy",
    "Compare with backup copies, files that are not in the Library for a known reason.",
    fields={"removed": "number", "better": "number"},
)
BACKUPS_EXPLAINED_CLEAR = Message(
    "tools.backup_compare.explained_clear",
    "{n} file is not in the Library for a known reason",
    "Compare with backup copies, beside the button that lists them, when nothing is missing.",
    plural="{n} files are not in the Library for a known reason",
    fields={"n": "number"},
)
BACKUPS_SHOW_EXPLAINED = Message(
    "tools.backup_compare.show_explained",
    "Show the {n}",
    "Compare with backup copies, button that lists the files with a known reason.",
    fields={"n": "number"},
)
BACKUPS_SHOW_FILES = Message(
    "tools.backup_compare.show_files",
    "Show the files",
    "Compare with backup copies, button that lists the missing files one by one.",
)
BACKUPS_SHOW_ANSWER = Message(
    "tools.backup_compare.show_answer",
    "Back to the answer",
    "Compare with backup copies, button that leaves the list of files.",
)
BACKUPS_ALBUM_TITLE = Message(
    "tools.backup_compare.album_title",
    "{album} · {artist}",
    "Compare with backup copies, name of an album: its folder and the folder above it.",
    fields={"album": "text", "artist": "text"},
)
BACKUPS_ALBUM_MISSING = Message(
    "tools.backup_compare.album_missing",
    "{n} missing",
    "Compare with backup copies, part of an album's line.",
    fields={"n": "number"},
)
BACKUPS_ALBUM_EMPTY = Message(
    "tools.backup_compare.album_empty",
    "{n} empty (0 bytes)",
    "Compare with backup copies, part of an album's line.",
    fields={"n": "number"},
)
BACKUPS_ALBUM_CHANGED = Message(
    "tools.backup_compare.album_changed",
    "{n} changed",
    "Compare with backup copies, part of an album's line.",
    fields={"n": "number"},
)
BACKUPS_ALBUM_BEFORE = Message(
    "tools.backup_compare.album_before",
    "{n} from before BeatNeat",
    "Compare with backup copies, part of an album's line: files that were gone or different "
    "before BeatNeat first saw them.",
    fields={"n": "number"},
)
BACKUPS_ALL_BACK = Message(
    "tools.backup_compare.all_back",
    "all can come back",
    "Compare with backup copies, part of an album's line.",
)
BACKUPS_SOME_BACK = Message(
    "tools.backup_compare.some_back",
    "{n} can come back",
    "Compare with backup copies, part of an album's line.",
    fields={"n": "number"},
)
BACKUPS_COPY_YOURSELF = Message(
    "tools.backup_compare.copy_yourself",
    "{n} only in the backup: copy it from {folder} yourself",
    "Compare with backup copies, part of an album's line.",
    plural="{n} only in the backup: copy them from {folder} yourself",
    fields={"n": "number", "folder": "text"},
)
BACKUPS_COPY_FROM_ANY = Message(
    "tools.backup_compare.copy_from_any",
    "{n} only in the backup: copy it yourself from one of your backup copies",
    "Compare with backup copies, part of an album's line when more than one backup copy has the "
    "files.",
    plural="{n} only in the backup: copy them yourself from one of your backup copies",
    fields={"n": "number"},
)
BACKUPS_NOT_CHECKED = Message(
    "tools.backup_compare.not_checked",
    "not checked since the last change",
    "Compare with backup copies, part of an album's line.",
)
BACKUPS_NO_COPY_HERE = Message(
    "tools.backup_compare.no_copy_here",
    "no copy here",
    "Compare with backup copies, part of an album's line: neither the recovery folder nor a "
    "backup copy has the files.",
)
BACKUPS_RESTORE = Message(
    "tools.backup_compare.restore",
    "Restore {n}…",
    "Compare with backup copies, button of one album: it plans the restore and asks for the "
    "confirmation.",
    fields={"n": "number"},
)
BACKUPS_RESTORE_SPOKEN = Message(
    "tools.backup_compare.restore_spoken",
    "Restore {n} file of {album}",
    "Compare with backup copies, spoken name of an album's Restore button.",
    plural="Restore {n} files of {album}",
    fields={"n": "number", "album": "text"},
)
BACKUPS_HELP_SCOPE = Message(
    "tools.backup_compare.help_scope",
    "Restore counts the other songs of the album it will bring back. Only files with "
    "a verified recovery copy can come back here.",
    "Help for restoring an album after comparing backup copies.",
)
BACKUPS_APPLY_ALBUM = Message(
    "tools.backup_compare.apply_album",
    "Restore {n} files of this album…",
    "One tick restores the rest of the album too. Always at least two.",
    fields={"n": "number"},
)
BACKUPS_REVIEW_SCOPE = Message(
    "tools.backup_compare.review_scope",
    "Review restore…",
    "The exact count needs a fresh preview.",
)
BACKUPS_INCLUDED = Message(
    "tools.backup_compare.included",
    "Album total includes {n} earlier difference",
    "The album cards also count differences from before the first scan.",
    plural="Album total includes {n} earlier differences",
    fields={"n": "number"},
)
BACKUPS_APPLY = Message(
    "tools.backup_compare.apply",
    "Restore {n} file…",
    "Compare with backup copies, the main button: it plans the restore and asks for the "
    "confirmation.",
    plural="Restore {n} files…",
    fields={"n": "number"},
)
BACKUPS_FOLDER = Message(
    "tools.backup_compare.folder",
    "Show in folder",
    "Compare with backup copies, button that opens the folder of a backup copy.",
)
BACKUPS_FOLDER_SPOKEN = Message(
    "tools.backup_compare.folder_spoken",
    "Show the backup copy of {album} in its folder",
    "Compare with backup copies, spoken name of an album's button.",
    fields={"album": "text"},
)
BACKUPS_FOLDER_ROW = Message(
    "tools.backup_compare.folder_row",
    "Show the backup copy in its folder",
    "Compare with backup copies, button for the selected file.",
)
BACKUPS_NO_FOLDER = Message(
    "tools.backup_compare.no_folder",
    "The folder {folder} doesn't answer.",
    "Compare with backup copies, after Show in folder.",
    fields={"folder": "text"},
)
BACKUPS_MORE_ALBUMS = Message(
    "tools.backup_compare.more_albums",
    "Show {n} more album",
    "Compare with backup copies, button under the list of albums.",
    plural="Show {n} more albums",
    fields={"n": "number"},
)
BACKUPS_LEFT_BACKUP = Message(
    "tools.backup_compare.left_backup",
    "{folder} doesn't answer. The files of this backup copy were not compared.",
    "Compare with backup copies, a backup copy that was left out.",
    fields={"folder": "text"},
)
BACKUPS_LEFT_LIBRARY = Message(
    "tools.backup_compare.left_library",
    "{folder} doesn't answer. This Library folder was not compared with its backup copy.",
    "Compare with backup copies, a Library folder that was left out.",
    fields={"folder": "text"},
)
BACKUPS_EMPTY_BACKUP = Message(
    "tools.backup_compare.empty_backup",
    "{folder} has no audio files. Is it the right folder?",
    "Compare with backup copies, a backup copy without music.",
    fields={"folder": "text"},
)
BACKUPS_MORE_ROWS = Message(
    "tools.backup_compare.more_rows",
    "The list holds the first {n} files. The heading counts all of them.",
    "Compare with backup copies, under the result of a very long check.",
    fields={"n": "number"},
)
BACKUPS_SCHEDULE = Message(
    "tools.backup_compare.schedule",
    "Library manifest check: next {when}",
    "Compare with backup copies, when the next planned check of the Library against its own "
    "record runs.",
    fields={"when": "text"},
)
BACKUPS_NO_SCHEDULE = Message(
    "tools.backup_compare.no_schedule",
    "Library manifest check: none is planned",
    "Compare with backup copies, no check of the Library against its own record is planned.",
)
BACKUPS_LAST = Message(
    "tools.backup_compare.last",
    "last ran {when}",
    "Compare with backup copies, when the last Library manifest check ran.",
    fields={"when": "text"},
)
BACKUPS_NEVER = Message(
    "tools.backup_compare.never",
    "has not run yet",
    "Compare with backup copies, no Library manifest check ran so far.",
)
BACKUPS_CHECK_MANIFEST = Message(
    "tools.backup_compare.check_manifest",
    "Check the manifest now",
    "Compare with backup copies, button: compares again and runs a Library manifest check first.",
)
BACKUPS_CHECK_MANIFEST_TIP = Message(
    "tools.backup_compare.check_manifest_tip",
    "Compares the Library with the record of its last check, then with the backup copies again. "
    "It reads new and changed files.",
    "Compare with backup copies, tip of Check the manifest now.",
)
BACKUPS_NOTHING_BACK = Message(
    "tools.backup_compare.nothing_back",
    "No file came back. Nothing was written.",
    "Compare with backup copies, a restore that ended without a restored file.",
)
BACKUPS_MAY_BE_BACK = Message(
    "tools.backup_compare.may_be_back",
    "{n} file may be back, but its restore did not end. Look in Activity.",
    "Compare with backup copies, a restore that broke off after the file was in its place. "
    "Activity is a part of the app.",
    plural="{n} files may be back, but their restore did not end. Look in Activity.",
    fields={"n": "number"},
)
BACKUPS_NOT_TRIED = Message(
    "tools.backup_compare.not_tried",
    "{n} file was not tried, because the restore stops after a failure. It is still ticked: "
    "choose Restore to go on.",
    "Compare with backup copies, after a restore that stopped at a failure.",
    plural="{n} files were not tried, because the restore stops after a failure. They are still "
    "ticked: choose Restore to go on.",
    fields={"n": "number"},
)
BACKUPS_NOT_RESTORED_YET = Message(
    "tools.backup_compare.not_restored_yet",
    "{n} file was not restored yet and is still ticked.",
    "Compare with backup copies, after a restore that the person stopped.",
    plural="{n} files were not restored yet and are still ticked.",
    fields={"n": "number"},
)
BACKUPS_STAYS_OUT = Message(
    "tools.backup_compare.stays_out",
    "{file} is not restored. {reason}",
    "Compare with backup copies, in the question before a restore: a ticked file that is left "
    "out. {reason} is a full sentence.",
    fields={"file": "text", "reason": "text"},
)
BACKUPS_STAY_OUT_MORE = Message(
    "tools.backup_compare.stay_out_more",
    "{n} more ticked file is not restored: see the list.",
    "Compare with backup copies, in the question before a restore.",
    plural="{n} more ticked files are not restored: see the list.",
    fields={"n": "number"},
)
BACKUPS_STAY_OUT_LIST = Message(
    "tools.backup_compare.stay_out_list",
    "Files that are not restored",
    "Compare with backup copies, heading of a list in the question before a restore.",
)
BACKUPS_UNKNOWN_REMOVAL = Message(
    "tools.backup_compare.unknown_removal",
    "BeatNeat has no record of its removal any more.",
    "Compare with backup copies, why a ticked file is not restored.",
)
BACKUPS_NO_REASON = Message(
    "tools.backup_compare.no_reason",
    "BeatNeat doesn't know why. Compare again before you try once more.",
    "Compare with backup copies, why a file was not restored.",
)
BACKUPS_DISK_FULL = Message(
    "tools.backup_compare.disk_full",
    "The drive is full.",
    "Compare with backup copies, why a file was not restored.",
)
BACKUPS_NOT_RECORDED = Message(
    "tools.backup_compare.not_recorded",
    "BeatNeat couldn't write its own records. Try again.",
    "Compare with backup copies, why a file did not come back: the library database refused it.",
)
BACKUPS_NO_ACCESS = Message(
    "tools.backup_compare.no_access",
    "BeatNeat may not write there, or another program uses the file.",
    "Compare with backup copies, why a file was not restored.",
)
BACKUPS_PLAYLIST_LINE = Message(
    "tools.backup_compare.playlist_line",
    "Playlist line {line}",
    "Compare with backup copies, in the question before a restore: a line of a playlist file "
    "that names the restored song again.",
    fields={"line": "number"},
)
BACKUPS_KEPT_NOW = Message(
    "tools.backup_compare.kept_now",
    "Has what it got from the removed copy",
    "Compare with backup copies, in the question before a restore: the copy that was kept when "
    "a duplicate was removed got its rating, plays or tags.",
)
BACKUPS_KEPT_RATINGS = Message(
    "tools.backup_compare.kept_ratings",
    "Gives back the rating, plays and Plex tags",
    "Compare with backup copies, in the question before a restore: what changes for the copy "
    "that was kept.",
)
BACKUPS_KEPT_TAGS = Message(
    "tools.backup_compare.kept_tags",
    "Gives back the tags",
    "Compare with backup copies, in the question before a restore: what changes for the copy "
    "that was kept.",
)
BACKUPS_NOTE_SINCE = Message(
    "tools.backup_compare.note_since",
    "It changed after BeatNeat last wrote it.",
    "Compare with backup copies, what is known of a file.",
)
BACKUPS_NOTE_SMALLER = Message(
    "tools.backup_compare.note_smaller",
    "It is smaller than the backup copy, and nothing BeatNeat wrote explains that.",
    "Compare with backup copies, what is known of a file.",
)
BACKUPS_NOTE_SMALLER_BEFORE = Message(
    "tools.backup_compare.note_smaller_before",
    "It was already smaller than the backup copy when BeatNeat changed it.",
    "Compare with backup copies, what is known of a file: it had lost something before BeatNeat "
    "renamed, repaired or converted it.",
)
BACKUPS_NOTE_SOUND_BEFORE = Message(
    "tools.backup_compare.note_sound_before",
    "Its sound already differed from the backup copy before BeatNeat changed it.",
    "Compare with backup copies, what is known of a file: its sound was not the backup "
    "copy's before BeatNeat renamed, repaired or converted it.",
)
BACKUPS_NOTE_SOUND = Message(
    "tools.backup_compare.note_sound",
    "Its sound is not the same as in the backup copy, and nothing BeatNeat wrote explains that.",
    "Compare with backup copies, what is known of a file.",
)
BACKUPS_NOTE_TAKEN = Message(
    "tools.backup_compare.note_taken",
    "It is gone, and another song has its name now.",
    "Compare with backup copies, what is known of a file. BeatNeat renamed the other song.",
)
BACKUPS_NOTE_OTHER_KIND = Message(
    "tools.backup_compare.note_other_kind",
    "BeatNeat doesn't read this kind of file, so it can't say what happened to it.",
    "Compare with backup copies, what is known of an audio file in a format BeatNeat doesn't read.",
)
BACKUPS_NOTE_KEPT_CHANGED = Message(
    "tools.backup_compare.note_kept_changed",
    "BeatNeat removed it as a duplicate, but the copy that was kept has changed since.",
    "Compare with backup copies, what is known of a file.",
)
BACKUPS_NOTE_BOTH_EMPTY = Message(
    "tools.backup_compare.note_both_empty",
    "It is empty (0 bytes) in the Library and in the backup copy.",
    "Compare with backup copies, what is known of a file.",
)
BACKUPS_NOTE_NO_ORIGINAL = Message(
    "tools.backup_compare.note_no_original",
    "BeatNeat changed or removed it, and can't check that it is whole.",
    "Compare with backup copies, what is known of a file.",
)
BACKUPS_NOTE_KEPT_UNPROVEN = Message(
    "tools.backup_compare.note_kept_unproven",
    "BeatNeat removed it as a duplicate, and can't check that the copy it kept has the song.",
    "Compare with backup copies, what is known of a file.",
)
BACKUPS_NOTE_NOT_READ = Message(
    "tools.backup_compare.note_not_read",
    "BeatNeat could not read it, so it can't say whether music is missing.",
    "Compare with backup copies, what is known of a file or folder.",
)
BACKUPS_UNDO_LEFT = Message(
    "tools.backup_compare.undo_left",
    "{n} file was not undone. The reason is below.",
    "Compare with backup copies, after an Undo that refused some files.",
    plural="{n} files were not undone. The reasons are below.",
    fields={"n": "number"},
)
BACKUPS_NOT_UNDONE = Message(
    "tools.backup_compare.not_undone",
    "{n} file was not undone:",
    "Compare with backup copies, files whose Undo was refused or failed; the list with the "
    "reasons follows.",
    plural="{n} files were not undone:",
    fields={"n": "number"},
)
BACKUPS_UNFINISHED = Message(
    "tools.backup_compare.unfinished",
    "{n} file left the Library, but its Undo is not finished yet:",
    "Compare with backup copies, files whose Undo ends when BeatNeat starts again; the list "
    "follows.",
    plural="{n} files left the Library, but their Undo is not finished yet:",
    fields={"n": "number"},
)
BACKUPS_NOT_UNDONE_ROW = Message(
    "tools.backup_compare.not_undone_row",
    "{file}: {reason}",
    "Compare with backup copies, one file whose Undo was refused, failed or did not finish.",
    fields={"file": "text", "reason": "text"},
)
BACKUPS_NOT_UNDONE_MORE = Message(
    "tools.backup_compare.not_undone_more",
    "and {n} more. “Show every step” lists them all.",
    "Compare with backup copies, under the first files whose Undo was refused, or that "
    "did not come back.",
    fields={"n": "number"},
)
BACKUPS_UNDO_LATER = Message(
    "tools.backup_compare.undo_later",
    "You can start Undo again for what is left.",
    "Compare with backup copies, under the files whose Undo did not finish.",
)
BACKUPS_HIDE = Message(
    "tools.backup_compare.hide",
    "Hide",
    "Compare with backup copies, button that closes the list of files that were not undone.",
)
BACKUPS_WHY_COPY = Message(
    "tools.backup_compare.why_copy",
    "Backup copy",
    "Compare with backup copies, name of a fact: where the backup copy is.",
)
BACKUPS_WHY_KEPT = Message(
    "tools.backup_compare.why_kept",
    "Copy that was kept",
    "Compare with backup copies, name of a fact: the duplicate that stayed in the Library.",
)
BACKUPS_WHY_BACK = Message(
    "tools.backup_compare.why_back",
    "Comes back as",
    "Compare with backup copies, name of a fact: the path a restore gives the file.",
)
BACKUPS_WHY_SIZE = Message(
    "tools.backup_compare.why_size",
    "Size",
    "Compare with backup copies, name of a fact: the size of the file in the Library.",
)
BACKUPS_WHY_SIZE_BEFORE = Message(
    "tools.backup_compare.why_size_before",
    "Size before the change",
    "Compare with backup copies, name of a fact: the size of the file before BeatNeat renamed, "
    "repaired or converted it.",
)
BACKUPS_WHY_LESS = Message(
    "tools.backup_compare.why_less",
    "{size}, {less} less than the backup copy",
    "Compare with backup copies, a fact: both are sizes, such as 3.1 MB.",
    fields={"size": "text", "less": "text"},
)
BACKUPS_WHY_MORE = Message(
    "tools.backup_compare.why_more",
    "{size}, {more} more than the backup copy",
    "Compare with backup copies, a fact: both are sizes, such as 3.1 MB.",
    fields={"size": "text", "more": "text"},
)
BACKUPS_WHY_WHEN = Message(
    "tools.backup_compare.why_when",
    "Removed",
    "Compare with backup copies, name of a fact: when BeatNeat removed the file.",
)
BACKUPS_NOTE_CHOICE = Message(
    "tools.backup_compare.note_choice",
    "Tick it to bring it back. BeatNeat removed it on purpose, so it is never ticked for you.",
    "Compare with backup copies, hint for a file that BeatNeat removed.",
)
BACKUPS_NOTE_COPY = Message(
    "tools.backup_compare.note_copy",
    "BeatNeat cannot restore this file from the backup. There is no verified recovery copy.",
    "Compare with backup copies, hint for a file that only the backup has.",
)
BACKUPS_MOVED_LINE = Message(
    "tools.backup_compare.moved_line",
    "Moved to the recovery folder: {path}",
    "Compare with backup copies, a line of the log after Undo, one for each file.",
    fields={"path": "text"},
)
BACKUPS_NOTE_THERE = Message(
    "tools.backup_compare.note_there",
    "A file is still at this place, so nothing is restored over it. Compare it with the backup "
    "copy first.",
    "Compare with backup copies, hint for a file that is empty or changed.",
)
TOOL_META_BACKUP_INTRO = Message(
    "tools.metadata.backup_intro",
    "Looks for every file of your backup copies (the mirror folders in Settings) in your "
    "library, and says what happened to each one that is missing, changed or empty. The "
    "check only reads. A file that BeatNeat still keeps in its recovery folder can be "
    "restored after a preview. A restore has its own Undo.",
    "Compare with backup copies, what the tool does. The files of a mirror folder are "
    "never used to restore a file.",
)

# Duplicates: copies from the Sound workshop -------------------------------------------------------

DUP_PROOF_OWN_COPY = Message(
    "tools.duplicates.proof.own_copy",
    "Your copy of {name}",
    "Duplicates. Tag of a copy that the person made in the Sound workshop. name: the song's file "
    "name.",
    fields={"name": "text"},
)
DUP_WHY_SOUND = Message(
    "tools.duplicates.why.sound",
    "The {format} you keep has the original sound.",
    "Duplicates, Why this copy is kept. Under a removed copy whose sound was changed.",
    fields={"format": "text"},
)
DUP_WHY_IT_OWN_SOUND = Message(
    "tools.duplicates.why.it_own_sound",
    "It has the original sound.",
    "Duplicates, Why this copy is kept. Under a kept copy.",
)
DUP_WHY_OWN_STAYS = Message(
    "tools.duplicates.why.own_stays",
    "You made it in the Sound workshop, and your setting leaves it alone.",
    "Duplicates, Why this copy is kept. Under a copy that the person made.",
)
DUP_WHY_OWN_GOES = Message(
    "tools.duplicates.why.own_goes",
    "You chose to remove this copy of yours.",
    "Duplicates, Why this copy is kept. Under a removed copy that the person made.",
)
DUP_SOUND_CHANGED = Message(
    "tools.duplicates.sound.changed",
    "sound changed in the Sound workshop ({steps})",
    "Duplicates. A fact of a copy, after its format. steps: names such as Tone.",
    fields={"steps": "text"},
)
DUP_SOUND_CHANGED_PLAIN = Message(
    "tools.duplicates.sound.changed_plain",
    "sound changed in the Sound workshop",
    "Duplicates. A fact of a copy, after its format.",
)
DUP_SOUND_ENHANCED = Message(
    "tools.duplicates.sound.enhanced",
    "enhanced in the Sound workshop ({steps})",
    "Duplicates. A fact of a copy, after its format. steps: names such as Enhance.",
    fields={"steps": "text"},
)
DUP_SOUND_ENHANCED_PLAIN = Message(
    "tools.duplicates.sound.enhanced_plain",
    "enhanced in the Sound workshop",
    "Duplicates. A fact of a copy, after its format.",
)
DUP_PATTERN_OWN_COPIES = Message(
    "tools.duplicates.pattern.own_copies",
    "Your own copies",
    "Duplicates. Saved comparison categories. Preserve unfamiliar names and rules.",
)
DUP_PATTERN_OWN_COPIES_RULE = Message(
    "tools.duplicates.pattern.own_copies_rule",
    "You made these copies in the Sound workshop. Your setting leaves them alone.",
    "Duplicates. Saved comparison categories. Preserve unfamiliar names and rules.",
)
DUP_FACTOR_ORIGIN_SOUND = Message(
    "tools.duplicates.factor.origin_sound",
    "the original's sound, not one changed in the Sound workshop",
    "Duplicates. Explain an observed ranking criterion while preserving measured values.",
)
DUP_REFUSAL_SOUND_CHANGED_COPY = Message(
    "tools.duplicates.refusal.sound_changed_copy",
    "The Sound workshop changed the sound of one of these copies, so nothing shows which one "
    "is better. Nothing is removed until you choose the copy to keep.",
    "Duplicates. This built-in reason explains a comparison or refusal. Preserve technical keys.",
)
DUP_REFUSAL_OWN_COPIES = Message(
    "tools.duplicates.refusal.own_copies",
    "Copies you made in the Sound workshop are left alone, as your setting says. Tick one to "
    "remove it.",
    "Duplicates. This built-in reason explains a comparison or refusal. Preserve technical keys.",
)

# 0.9.11: the Sound workshop's writes in Activity.
_SOUND_ACTIVITY = "Activity. A write of the Sound workshop, and the Undo of one of its files."
SOUND_BY = Message("tools.sound.activity.by", "by the Sound workshop", _SOUND_ACTIVITY)
SOUND_UNDO_CHECK = Message(
    "tools.sound.activity.undo_check",
    "Check the file is exactly as the Sound workshop left it; a file changed since is refused.",
    _SOUND_ACTIVITY,
)
SOUND_UNDO_COPY = Message(
    "tools.sound.activity.undo_copy",
    "Your copy goes to the recovery folder. The song it was made from stays as it is. Activity "
    "keeps "
    "both the copy and its Undo.",
    _SOUND_ACTIVITY,
)
SOUND_UNDO_REPLACED = Message(
    "tools.sound.activity.undo_replaced",
    "The new file goes to the recovery folder and the original is in its place again with its "
    "tags. "
    "Activity keeps both the change and its Undo.",
    _SOUND_ACTIVITY,
)
SOUND_UNDO_TAGS = Message(
    "tools.sound.activity.undo_tags",
    "The copy gets back the tags it had before. Its sound and its original stay as they are. "
    "Activity keeps both the change and its Undo.",
    _SOUND_ACTIVITY,
)
SOUND_UNDO_COPY_STEP = Message(
    "tools.sound.activity.undo_copy_step",
    "Move the copy to the recovery folder, verified.",
    _SOUND_ACTIVITY,
)
SOUND_UNDO_TAGS_STEP = Message(
    "tools.sound.activity.undo_tags_step",
    "Save the copy as it is now to the recovery folder and put back the one from before, verified.",
    _SOUND_ACTIVITY,
)
SOUND_WAS_COPY = Message("tools.sound.activity.was_copy", "your copy", _SOUND_ACTIVITY)
SOUND_WAS_NEW = Message("tools.sound.activity.was_new", "the new sound", _SOUND_ACTIVITY)
SOUND_WAS_TAGS = Message("tools.sound.activity.was_tags", "the new tags", _SOUND_ACTIVITY)
SOUND_TO_RECOVERY = Message(
    "tools.sound.activity.to_recovery", "in the recovery folder", _SOUND_ACTIVITY
)
SOUND_TO_EARLIER = Message("tools.sound.activity.to_earlier", "the tags before", _SOUND_ACTIVITY)
SOUND_CONFIRM_COPY = Message("tools.sound.activity.confirm_copy", "Undo the copy", _SOUND_ACTIVITY)
SOUND_CONFIRM_NEW = Message(
    "tools.sound.activity.confirm_new", "Undo the new sound", _SOUND_ACTIVITY
)
SOUND_CONFIRM_TAGS = Message(
    "tools.sound.activity.confirm_tags", "Undo the new tags", _SOUND_ACTIVITY
)
SOUND_COPY_UNDONE = Message(
    "tools.sound.activity.copy_undone",
    "Your copy went to the recovery folder. The original stayed unchanged.",
    _SOUND_ACTIVITY,
)
SOUND_TAGS_UNDONE = Message(
    "tools.sound.activity.tags_undone",
    "The copy has the tags from before again.",
    _SOUND_ACTIVITY,
)

SOUND_UNKNOWN = Message(
    "tools.audio.sound_unknown",
    "The sound of this file couldn't be read. Integrity check says more.",
    "Audio tools, sound unknown.",
)

SOUND_EMPTY = Message(
    "tools.audio.sound_empty",
    "No sound could be read. Compare this file with a backup copy.",
    "Audio tools, sound empty.",
)

SOUND_NAME = Message(
    "tools.audio.sound_name",
    "The file has the wrong ending. Rename it first in Files named as another format.",
    "Audio tools, sound name.",
)

SOUND_MP4 = Message(
    "tools.audio.sound_mp4",
    "The file gives the wrong size for its sound. Try Repair files first.",
    "Audio tools, sound mp4.",
)

SOUND_START = Message(
    "tools.audio.sound_start",
    "The beginning of the file is damaged. Try Repair files first.",
    "Audio tools, sound start.",
)

SOUND_END = Message(
    "tools.audio.sound_end",
    "The end of the song is cut short. Try Repair files or find a complete copy.",
    "Audio tools, sound end.",
)

SOUND_CHANGED = Message(
    "tools.audio.sound_changed",
    "The sound differs from what was saved. Compare it with a backup copy.",
    "Audio tools, sound changed.",
)

SOUND_LENGTH = Message(
    "tools.audio.sound_length",
    "The playing time looks wrong. Try Repair files first.",
    "Audio tools, sound length.",
)

SOUND_BROKEN = Message(
    "tools.audio.sound_broken",
    "Part of the sound is damaged. Try Repair files first.",
    "Audio tools, sound broken.",
)

SOUND_RENAME_LEFT = Message(
    "tools.audio.sound_rename_left",
    "{file} — {reason}",
    "Audio tools, sound rename left.",
    fields={"file": "text", "reason": "text"},
)

SOUND_REPAIR_FLAC = Message(
    "tools.audio.sound_repair_flac",
    "Repair files can rebuild the FLAC file.",
    "Audio tools, sound repair flac.",
)

SOUND_REPAIR_MP4 = Message(
    "tools.audio.sound_repair_mp4",
    "Repair files can correct the recorded size of the sound.",
    "Audio tools, sound repair mp4.",
)

SOUND_REPAIR_LENGTH = Message(
    "tools.audio.sound_repair_length",
    "Repair files can correct the playing time.",
    "Audio tools, sound repair length.",
)

SOUND_REPAIR_END = Message(
    "tools.audio.sound_repair_end",
    "Repair files can remove the broken ending. It cannot bring back missing sound.",
    "Audio tools, sound repair end.",
)

SOUND_MISSING = Message(
    "tools.audio.sound_missing",
    "Sound may be missing. Look for a complete copy first.",
    "Audio tools, sound missing.",
)

SOUND_CHECK_FAILED = Message(
    "tools.audio.sound_check_failed",
    "Repair files could not check this file. Check that it is available and try again.",
    "Audio tools, sound check failed.",
)

SOUND_NEXT_CHECK = Message(
    "tools.audio.sound_next_check", "Check older results", "Audio tools, sound next check."
)


SOUND_SUGGESTIONS = Message(
    "tools.audio.sound_suggestions",
    "Counts show suggestions for empty mood tags. Other songs can still be picked for playlists.",
    "Audio tools, sound suggestions.",
)

SOUND_HAS_TAG = Message(
    "tools.audio.sound_has_tag",
    "Already have a mood — {n}",
    "Audio tools, sound has tag.",
    fields={"n": "number"},
)

SOUND_UNSURE = Message(
    "tools.audio.sound_unsure",
    "No suggestion because the second check was unsure — {n}",
    "Audio tools, sound unsure.",
    fields={"n": "number"},
)

SOUND_VALUES = Message(
    "tools.audio.sound_values", "Confidence in energy and feel (%)", "Audio tools, sound values."
)

SOUND_SHORT = Message("tools.audio.sound_short", "Too short to tell", "Audio tools, sound short.")

SOUND_FORMATS = Message(
    "tools.audio.sound_formats",
    "For MP3 and some AAC files. For FLAC, use tags or re-encode.",
    "Audio tools, sound formats.",
)

SOUND_TRIM_BACK = Message(
    "tools.audio.sound_trim_back", "Back to the songs to decide", "Audio tools, sound trim back."
)

SOUND_TRIM_UNDO = Message(
    "tools.audio.sound_trim_undo",
    "Undo {n} trims?",
    "Audio tools, sound trim undo.",
    fields={"n": "number"},
)

SOUND_REMEASURE = Message(
    "tools.audio.sound_remeasure", "Needs measuring again", "Audio tools, sound remeasure."
)

SOUND_NO_ALBUM = Message(
    "tools.audio.sound_no_album",
    "No album is called “{name}”.",
    "Audio tools, sound no album.",
    fields={"name": "text"},
)

SOUND_ALBUM_LIKE = Message(
    "tools.audio.sound_album_like",
    "Did you mean “{album}”?",
    "Audio tools, sound album like.",
    fields={"album": "text"},
)


SOUND_OPTIONS = Message("tools.audio.sound_options", "Where to look", "Audio tools, sound options.")

SOUND_BACKUPS = Message(
    "tools.audio.sound_backups",
    "Backup folders — {folders}. Change them in Settings under Mirror folders.",
    "Audio tools, sound backups.",
    fields={"folders": "text"},
)

SOUND_MANIFEST = Message(
    "tools.audio.sound_manifest",
    "Check for changes since the last Library check first",
    "Audio tools, sound manifest.",
)

SOUND_MANIFEST_NOTE = Message(
    "tools.audio.sound_manifest_note",
    "Save a file list and compare it with the last one before checking the backup folders.",
    "Audio tools, sound manifest note.",
)


SOUND_SKIP = Message(
    "tools.audio.sound_skip",
    "A small part of the song could not be read. Listen before saving.",
    "Audio tools, sound skip.",
)

SOUND_PAIR = Message(
    "tools.audio.sound_pair",
    "In Settings, search for mirror folders. Enter each pair as Library folder=backup folder.",
    "Audio tools, sound pair.",
)
DECODE_NOT_READ = Message(
    "tools.decode.not_read",
    "Not checked",
    "Full decode check, selected files.",
)
DECODE_NO_RESULT = Message(
    "tools.decode.no_result",
    "No new result. Check that the file is available and scan it again.",
    "Full decode check, selected files.",
)
DECODE_UNSUPPORTED = Message(
    "tools.decode.unsupported",
    "This file format is not supported.",
    "Full decode check, selected files.",
)
LOOK_ALIKES_CONTEXT = Message(
    "tools.look_alikes.context",
    "Copies outside your selection are shown for comparison only.",
    "Fingerprint look-alikes, a copy outside the selected files.",
)

SOUND_START_TIME = Message(
    "tools.sound.start_time",
    "{seconds} s at the start",
    "Sound workshop. A format, a step or a reason in the preview.",
    fields={"seconds": "text"},
)

SOUND_END_TIME = Message(
    "tools.sound.end_time",
    "{seconds} s at the end",
    "Sound workshop. A format, a step or a reason in the preview.",
    fields={"seconds": "text"},
)

SOUND_ABOUT_RATE = Message(
    "tools.sound.about_rate",
    "about {rate} kbps",
    "Sound workshop. A format, a step or a reason in the preview.",
    fields={"rate": "text"},
)

SOUND_BAND_GAIN = Message(
    "tools.sound.band_gain",
    "{gain} dB at {hz} Hz",
    "Sound workshop. A format, a step or a reason in the preview.",
    fields={"gain": "text", "hz": "text"},
)

SOUND_PEAK_MAX = Message(
    "tools.sound.peak_max",
    "At most {peak} dBTP",
    "Sound workshop. A format, a step or a reason in the preview.",
    fields={"peak": "text"},
)

SOUND_MB = Message(
    "tools.sound.mb", "MB", "Sound workshop. A format, a step or a reason in the preview."
)

CONVERSION_RECOVERY = Message(
    "tools.sound.recovery",
    "Choose a recovery folder in Settings before converting files.",
    "Sound workshop. A format, a step or a reason in the preview.",
)

CONVERSION_RECOVERY_CHANGED = Message(
    "tools.sound.recovery_changed",
    "The recovery folder changed.",
    "Sound workshop. A format, a step or a reason in the preview.",
)

CONVERSION_OUTSIDE = Message(
    "tools.sound.outside",
    "Choose an output folder outside the recovery folder.",
    "Sound workshop. A format, a step or a reason in the preview.",
)

CONVERSION_PATH_OUTSIDE = Message(
    "tools.sound.path_outside",
    "Choose a path outside the recovery folder.",
    "Sound workshop. A format, a step or a reason in the preview.",
)

AUDIO_OTHER_TRACKS = Message(
    "tools.audio.audio_other_tracks",
    "The sound of every other song",
    "Leveling or conversion. The Unchanged line in the question.",
)

RESTORE_PATHS = Message(
    "tools_audio.restore_paths",
    "All affected paths and any files left out",
    "Tools, restore paths.",
)

CONVERSION_PRESET = Message("tools_audio.conversion_preset", "Preset", "Tools, conversion preset.")

CONVERSION_OWN = Message("tools_audio.conversion_own", "My own recipe", "Tools, conversion own.")

CONVERSION_WAV = Message(
    "tools_audio.conversion_wav", "WAV and SHN to FLAC", "Tools, conversion wav."
)

CONVERSION_ALAC = Message(
    "tools_audio.conversion_alac", "Lossless to ALAC", "Tools, conversion alac."
)

CONVERSION_MP3 = Message(
    "tools_audio.conversion_mp3", "Lossless to MP3 V0", "Tools, conversion mp3."
)

CONVERSION_PRIVATE = Message(
    "tools_audio.conversion_private",
    "Personal presets keep the format and layout. Choose the folder and replacement separately.",
    "Tools, conversion private.",
)
