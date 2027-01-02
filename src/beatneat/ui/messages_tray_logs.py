"""Health and logs, local diagnostics and report controls."""

from beatneat.messages import Message

_NOTE = "Health and logs, local diagnostics and report controls."

TRAY_LOGS_SUMMARIES = Message("tray.tray_logs.summaries", "Log summaries, newest first", _NOTE)

TRAY_LOGS_TIME = Message("tray.tray_logs.time", "Local time", _NOTE)

TRAY_LOGS_KIND = Message("tray.tray_logs.kind", "Kind", _NOTE)

TRAY_LOGS_SUMMARY = Message("tray.tray_logs.summary", "Summary", _NOTE)

TRAY_LOGS_SHORT = Message("tray.tray_logs.short", "Info", _NOTE)

TRAY_LOGS_CREATE = Message("tray.tray_logs.create", "Make a report…", _NOTE)

TRAY_LOGS_READ = Message(
    "tray.tray_logs.read", "Read the report for help before saving a local text file", _NOTE
)

TRAY_LOGS_SEARCH_SUMMARIES = Message(
    "tray.tray_logs.search_summaries", "Search log summaries", _NOTE
)

TRAY_LOGS_SEARCH = Message("tray.tray_logs.search", "Search logs", _NOTE)

TRAY_LOGS_REFRESH = Message("tray.tray_logs.refresh", "Refresh", _NOTE)

TRAY_LOGS_FOLDER = Message("tray.tray_logs.folder", "Open folder", _NOTE)

TRAY_LOGS_PRIVACY = Message(
    "tray.tray_logs.privacy",
    "Open the local diagnostics folder. Original files can contain private details.",
    _NOTE,
)

TRAY_LOGS_OFF = Message("tray.tray_logs.off", "Follow new lines · Off", _NOTE)

TRAY_LOGS_COPY = Message("tray.tray_logs.copy", "Copy", _NOTE)

TRAY_LOGS_VISIBLE = Message("tray.tray_logs.visible", "Copy the summaries shown here", _NOTE)

TRAY_LOGS_ON = Message("tray.tray_logs.on", "Follow new lines · On", _NOTE)

TRAY_LOGS_SAVED = Message("tray.tray_logs.saved", "Report saved. Nothing was sent.", _NOTE)

TRAY_LOGS_CHECKING = Message("tray.tray_logs.checking", "Checking the folder…", _NOTE)

TRAY_LOGS_READING = Message("tray.tray_logs.reading", "Reading recent entries…", _NOTE)

TRAY_LOGS_OPENED = Message("tray.tray_logs.opened", "Folder opened.", _NOTE)

TRAY_LOGS_FAILED = Message("tray.tray_logs.failed", "Could not open the folder.", _NOTE)

TRAY_LOGS_UNAVAILABLE = Message(
    "tray.tray_logs.unavailable",
    "The diagnostics folder is unavailable. Choose Refresh to retry.",
    _NOTE,
)

TRAY_LOGS_COUNT = Message(
    "tray.tray_logs.count",
    "{shown} of {total} recent entry shown.",
    _NOTE,
    plural="{shown} of {total} recent entries shown.",
    fields={"shown": "number", "total": "number"},
)

TRAY_LOGS_EMPTY = Message(
    "tray.tray_logs.empty", "No recent entries. Check Diagnostics in Settings.", _NOTE
)

TRAY_LOGS_INCOMPLETE = Message(
    "tray.tray_logs.incomplete", " Some entries could not be read.", _NOTE
)

TRAY_LOGS_COPIED = Message("tray.tray_logs.copied", "Copied the visible summaries.", _NOTE)
