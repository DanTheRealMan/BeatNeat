"""CSV tag import, column mapping, review and summary."""

from beatneat.messages import Message

_NOTE = "CSV tag import, column mapping, review and summary."

TAG_IMPORT_UTF8 = Message("tools.tag_import.utf8", "UTF-8 (with or without byte-order mark)", _NOTE)

TAG_IMPORT_UTF16 = Message("tools.tag_import.utf16", "UTF-16 (with byte-order mark)", _NOTE)

TAG_IMPORT_TITLE = Message("tools.tag_import.title", "Import tags from CSV", _NOTE)

TAG_IMPORT_SPREADSHEET_TITLE = Message(
    "tools.tag_import.spreadsheet_title", "Import tags from a spreadsheet", _NOTE
)

TAG_IMPORT_SPREADSHEET = Message("tools.tag_import.spreadsheet", "Spreadsheet", _NOTE)

TAG_IMPORT_ENCODING = Message("tools.tag_import.encoding", "Text encoding", _NOTE)

TAG_IMPORT_READ = Message("tools.tag_import.read", "Read columns", _NOTE)

TAG_IMPORT_MATCH = Message("tools.tag_import.match", "How to match tracks", _NOTE)

TAG_IMPORT_PATH = Message("tools.tag_import.path", "Exact absolute path", _NOTE)

TAG_IMPORT_ID = Message("tools.tag_import.id", "Track ID", _NOTE)

TAG_IMPORT_IDENTITY = Message(
    "tools.tag_import.identity", "CSV column containing track identity", _NOTE
)

TAG_IMPORT_MATCH_BY = Message("tools.tag_import.match_by", "Match tracks by", _NOTE)

TAG_IMPORT_IDENTITY_COLUMN = Message(
    "tools.tag_import.identity_column", "Track identity column", _NOTE
)

TAG_IMPORT_MAP_COLUMN = Message("tools.tag_import.map_column", "CSV column to map", _NOTE)

TAG_IMPORT_CHANGE = Message("tools.tag_import.change", "Tag to change", _NOTE)

TAG_IMPORT_CHOOSE_TAG = Message("tools.tag_import.choose_tag", "Choose a tag", _NOTE)

TAG_IMPORT_ADD = Message("tools.tag_import.add", "Add mapping", _NOTE)

TAG_IMPORT_MAP = Message("tools.tag_import.map", "Map a tag", _NOTE)

TAG_IMPORT_MAPPED = Message("tools.tag_import.mapped", "CSV columns mapped to tags", _NOTE)

TAG_IMPORT_CSV = Message("tools.tag_import.csv", "CSV column", _NOTE)

TAG_IMPORT_REFUSALS = Message("tools.tag_import.refusals", "CSV import refused rows", _NOTE)

TAG_IMPORT_CHOOSE = Message(
    "tools.tag_import.choose", "Choose the spreadsheet's encoding, then read its columns.", _NOTE
)

TAG_IMPORT_STATUS = Message("tools.tag_import.status", "CSV import status", _NOTE)

TAG_IMPORT_REMOVE = Message("tools.tag_import.remove", "Remove mapping", _NOTE)

TAG_IMPORT_CLOSE = Message("tools.tag_import.close", "Close", _NOTE)

TAG_IMPORT_PREVIEW = Message("tools.tag_import.preview", "Preview changes", _NOTE)

TAG_IMPORT_SUMMARY = Message("tools.tag_import.summary", "CSV import summary", _NOTE)

TAG_IMPORT_PROBLEMS = Message(
    "tools.tag_import.problems", "CSV rows that did not import, with their reasons", _NOTE
)

TAG_IMPORT_ROW = Message("tools.tag_import.row", "Row", _NOTE)

TAG_IMPORT_COLUMN = Message("tools.tag_import.column", "Column", _NOTE)

TAG_IMPORT_PROBLEM = Message("tools.tag_import.problem", "Problem", _NOTE)

TAG_IMPORT_RESULT = Message("tools.tag_import.result", "Result", _NOTE)

TAG_IMPORT_REASON = Message("tools.tag_import.reason", "Reason", _NOTE)

TAG_IMPORT_SAVE = Message("tools.tag_import.save", "Save summary…", _NOTE)

TAG_IMPORT_SAVE_HINT = Message(
    "tools.tag_import.save_hint",
    "Save the counts and every problem row as a CSV report or a text log.",
    _NOTE,
)

TAG_IMPORT_ROWS = Message(
    "tools.tag_import.rows",
    "{count} row: {summary}.",
    _NOTE,
    plural="{count} rows: {summary}.",
    fields={"count": "number", "summary": "text"},
)

TAG_IMPORT_SKIPPED = Message("tools.tag_import.skipped", "Skipped", _NOTE)

TAG_IMPORT_REFUSED = Message("tools.tag_import.refused", "Refused", _NOTE)

TAG_IMPORT_COUNTS = Message(
    "tools.tag_import.counts",
    "{first}, {unchanged} unchanged, {skipped} skipped, {refused} refused",
    _NOTE,
    fields={"unchanged": "number", "skipped": "number", "refused": "number", "first": "text"},
)

TAG_IMPORT_READY = Message(
    "tools.tag_import.ready", "{count} ready", _NOTE, fields={"count": "number"}
)

TAG_IMPORT_IMPORTED = Message(
    "tools.tag_import.imported", "{count} imported", _NOTE, fields={"count": "number"}
)

TAG_IMPORT_WHOLE = Message("tools.tag_import.whole", "Whole row", _NOTE)

TAG_IMPORT_SAVE_TITLE = Message("tools.tag_import.save_title", "Save import summary", _NOTE)

TAG_IMPORT_ERROR = Message(
    "tools.tag_import.error",
    "The summary could not be saved: {error}",
    _NOTE,
    fields={"error": "text"},
)

TAG_IMPORT_SAVED = Message(
    "tools.tag_import.saved", "Saved the import summary to {file}.", _NOTE, fields={"file": "text"}
)

TAG_IMPORT_SELECT = Message("tools.tag_import.select", "Choose a column", _NOTE)

TAG_IMPORT_REREAD = Message(
    "tools.tag_import.reread", "Read the columns again with the selected encoding.", _NOTE
)

TAG_IMPORT_READING = Message("tools.tag_import.reading", "Reading CSV columns.", _NOTE)

TAG_IMPORT_REVIEW = Message(
    "tools.tag_import.review", "Preview changes to review the current and proposed tags.", _NOTE
)

TAG_IMPORT_CHECKING = Message(
    "tools.tag_import.checking", "Checking current tags for the matched tracks.", _NOTE
)

TAG_IMPORT_CHOOSE_IDENTITY = Message(
    "tools.tag_import.choose_identity",
    "Choose a track identity column and map the tags you want to edit.",
    _NOTE,
)

TAG_IMPORT_WRITTEN = Message(
    "tools.tag_import.written",
    "Wrote tags for {count} track. Undo is in Activity.",
    _NOTE,
    plural="Wrote tags for {count} tracks. Undo is in Activity.",
    fields={"count": "number"},
)

TAG_IMPORT_ACTIVITY = Message("tools.tag_import.activity", "The summary is in Activity.", _NOTE)

TAG_IMPORT_FAILED = Message(
    "tools.tag_import.failed",
    "The tag import could not finish. See Activity for the outcome.",
    _NOTE,
)

TAG_IMPORT_ISSUE = Message(
    "tools.tag_import.issue",
    "Row {line}. {reason}",
    _NOTE,
    fields={"line": "number", "reason": "text"},
)

TAG_IMPORT_UNCHANGED = Message(
    "tools.tag_import.unchanged", " {count} unchanged.", _NOTE, fields={"count": "number"}
)

TAG_IMPORT_NONE = Message("tools.tag_import.none", "There are no changes ready to apply.", _NOTE)

TAG_IMPORT_EMPTY = Message("tools.tag_import.empty", "Nothing was imported.", _NOTE)

TAG_IMPORT_CONFIRM = Message("tools.tag_import.confirm", "Ready to review and confirm.", _NOTE)

TAG_IMPORT_REFUSED_COUNT = Message(
    "tools.tag_import.refused_count", " {count} refused.", _NOTE, fields={"count": "number"}
)

TAG_IMPORT_PENDING = Message(
    "tools.tag_import.pending",
    "{count} track ready to review.",
    _NOTE,
    plural="{count} tracks ready to review.",
    fields={"count": "number"},
)

TAG_IMPORT_SMALLER = Message(
    "tools.tag_import.smaller",
    "To leave out waiting songs, open a smaller CSV and preview it again.",
    _NOTE,
)

TAG_IMPORT_CANCELLED = Message(
    "tools.tag_import.cancelled",
    "Cancelled. No tags were changed. {smaller}",
    _NOTE,
    fields={"smaller": "text"},
)

TAG_IMPORT_WRITE = Message(
    "tools.tag_import.write",
    "Write tags for {count} track",
    _NOTE,
    plural="Write tags for {count} tracks",
    fields={"count": "number"},
)

TAG_IMPORT_EFFECT = Message(
    "tools.tag_import.effect",
    "Writes the listed tag values. A verified backup is kept for each track.",
    _NOTE,
)

TAG_IMPORT_ITEM = Message(
    "tools.tag_import.item", "Row {line} · {file}", _NOTE, fields={"line": "number", "file": "text"}
)

TAG_IMPORT_VERIFY = Message("tools.tag_import.verify", "Verify each track again.", _NOTE)

TAG_IMPORT_BACKUP = Message(
    "tools.tag_import.backup", "Back up and journal the confirmed changes.", _NOTE
)

TAG_IMPORT_REJECTED = Message(
    "tools.tag_import.rejected",
    "{count} row was refused. Open More to read each reason.",
    _NOTE,
    plural="{count} rows were refused. Open More to read each reason.",
    fields={"count": "number"},
)

TAG_IMPORT_REJECTED_ROWS = Message("tools.tag_import.rejected_rows", "Refused CSV rows", _NOTE)

TAG_IMPORT_UNDO = Message(
    "tools.tag_import.undo", "One Undo in Activity restores the batch.", _NOTE
)

TAG_IMPORT_CLOSED = Message(
    "tools.tag_import.closed", "Nothing was written: the confirmation was closed.", _NOTE
)

TAG_IMPORT_WRITING = Message(
    "tools.tag_import.writing", "Backing up tracks and writing the confirmed tags.", _NOTE
)
