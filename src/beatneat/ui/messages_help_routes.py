"""Help, guide and tour directions. The route names come from the window."""

from beatneat.messages import Message

FINDINGS = Message(
    "help.routes.findings",
    "Show findings lists saved results for you to check. Ctrl+K finds tools by their old names "
    "too.",
    "In Help, the guide and the tour.",
)
TOOLS = Message(
    "help.routes.tools",
    "Four groups hold 14 tools. Some offer several choices.",
    "In Help, the guide and the tour.",
)
MOVED = Message(
    "help.routes.moved",
    "For earlier repairs, open Activity and choose Repair earlier changes. For lost approvals, "
    "open Other lists in Review.",
    "In Help, the guide and the tour.",
)
HELP_ROUTE_ALBUM = Message(
    "help.routes.album",
    "In Library, right-click a song or album for Plex music sidecars. For an album in several "
    "folders, pick a song in the folder you want.",
    "In Help, the guide and the tour.",
)
BOXES = Message(
    "help.routes.boxes",
    "The left menu has four boxes. Home stands alone. Library, Review, Duplicates and Tools "
    "share the next box. Activity and Analytics follow. Settings and Documentation are at the "
    "bottom.",
    "In Help, the guide and the tour.",
)
INBOX = Message(
    "help.routes.inbox",
    "Add a folder in Settings → Inbox. Check new songs in Review → Inbox. Activity → Inbox shows "
    "earlier runs.",
    "In Help, the guide and the tour.",
)
RESEARCH = Message(
    "help.routes.research",
    "In Folder artwork, choose Read the rest now to check covers. In Research, choose Check your "
    "matches again. You can check the suggestions in Review.",
    "In Help, the guide and the tour.",
)
WORKSHOP = Message(
    "help.routes.workshop",
    "Open Sound workshop for Convert, Level the volume or Trim. To compare songs that sound "
    "alike, open Duplicates in the left menu.",
    "In Help, the guide and the tour.",
)
REFERENCE = Message("help.routes.reference", "Reference", "In Help, the guide and the tour.")
GUIDE = Message(
    "help.routes.guide",
    "Find a page by its menu name or search for a word in the guide.",
    "In Help, the guide and the tour.",
)
GUIDE_KEYS = Message(
    "help.routes.guide_keys",
    "Press F1 for Help or Ctrl+F1 for the full guide.",
    "In Help, the guide and the tour.",
)
GUIDE_WIDTH = Message(
    "help.routes.guide_width",
    "Hide the contents list to give tables more room.",
    "In Help, the guide and the tour.",
)
AUTO = Message(
    "help.routes.auto",
    "Full Auto can identify songs and write changes you allow.",
    "In Help, the guide and the tour.",
)
HELP_ROUTE_SCOPE = Message(
    "help.routes.scope",
    "Check which songs or folders you chose before starting.",
    "In Help, the guide and the tour.",
)
HELP_ROUTE_PREVIEW = Message(
    "help.routes.preview",
    "Read the preview before you confirm a change.",
    "In Help, the guide and the tour.",
)
RESULT = Message(
    "help.routes.result",
    "Open Activity to see what happened and what was left alone.",
    "In Help, the guide and the tour.",
)
HELP_ROUTE_CHECK = Message(
    "help.routes.check",
    "Read the results before deciding what to do next.",
    "In Help, the guide and the tour.",
)
WHERE = Message("help.routes.where", "Where to find it", "In Help, the guide and the tour.")
HELP_ROUTE_CHANGES = Message(
    "help.routes.changes", "What it changes", "In Help, the guide and the tour."
)
HELP_ROUTE_UNDO = Message("help.routes.undo", "How to undo it", "In Help, the guide and the tour.")
HELP_ROUTE_READ = Message(
    "help.routes.read", "Viewing this page changes nothing.", "In Help, the guide and the tour."
)
HELP_ROUTE_NONE = Message(
    "help.routes.none", "There is nothing to take back.", "In Help, the guide and the tour."
)
NO_FILES = Message(
    "help.routes.no_files", "No music files change.", "In Help, the guide and the tour."
)
CHECK_UNDO = Message(
    "help.routes.check_undo",
    "Check the preview. Only some changes can be undone.",
    "In Help, the guide and the tour.",
)
AVAILABLE = Message(
    "help.routes.available",
    "Open the change in Activity. Use Undo if offered.",
    "In Help, the guide and the tour.",
)
HELP_ROUTE_DECISIONS = Message(
    "help.routes.decisions",
    "Saves decisions. Apply writes the changes you approve.",
    "In Help, the guide and the tour.",
)
REVISE = Message(
    "help.routes.revise",
    "Review your decision again. After a write, check Activity.",
    "In Help, the guide and the tour.",
)
PREFS = Message(
    "help.routes.prefs", "Saves your choices for future runs.", "In Help, the guide and the tour."
)
HELP_ROUTE_RESET = Message(
    "help.routes.reset",
    "Restore the previous value and save again.",
    "In Help, the guide and the tour.",
)
HELP_ROUTE_FILES = Message(
    "help.routes.files",
    "Can change tags, covers and file locations.",
    "In Help, the guide and the tour.",
)
ARRIVALS = Message(
    "help.routes.arrivals",
    "Can move songs and update playlists with your permission.",
    "In Help, the guide and the tour.",
)
FIND_RUN = Message(
    "help.routes.find_run",
    "Open Activity → Inbox and check the run for Undo.",
    "In Help, the guide and the tour.",
)
COPIES = Message(
    "help.routes.copies",
    "Can move selected copies to the recovery folder.",
    "In Help, the guide and the tour.",
)
TOOL_UNDO = Message(
    "help.routes.tool_undo", "Undo is only on the tool page.", "In Help, the guide and the tour."
)
HELP_ROUTE_SONGS = Message(
    "help.routes.songs",
    "Can update the song list. Scanning leaves files alone.",
    "In Help, the guide and the tour.",
)
