"""Settings > Backups and recovery > Database size: the kept copies of the database (0.9.13)."""

from beatneat.messages import Message

COPIES_TITLE = Message(
    "database_copies.title",
    "Database copies",
    "Title of the window, and the caption of its row in Settings.",
)
COPIES_OPEN = Message(
    "database_copies.open",
    "Review copies…",
    "Button in Settings that opens the window.",
)
COPIES_NOTE = Message(
    "database_copies.note",
    "BeatNeat copies its whole database before a large change and never removes a copy by "
    "itself. Choose the copies that you don't need any more.",
    "Under the title.",
)
COPIES_NONE = Message(
    "database_copies.none",
    "None",
    "In Settings, when there is no copy.",
)
COPIES_COUNT = Message(
    "database_copies.count",
    "{n} copy, {size}",
    "In Settings: how many copies there are and how big they are together.",
    plural="{n} copies, {size}",
    fields={"n": "number", "size": "text"},
)
COPIES_BEFORE = Message(
    "database_copies.before",
    "Made before",
    "Heading of the column that says what the copy was made before.",
)
COPIES_DATE = Message(
    "database_copies.date",
    "Date",
    "Heading of the column with the date of the copy.",
)
COPIES_SIZE = Message(
    "database_copies.size",
    "Size",
    "Heading of the column with the size of the copy.",
)
COPIES_UPGRADE = Message(
    "database_copies.upgrade",
    "An update of BeatNeat",
    "What a copy was made before.",
)
COPIES_RESTORE = Message(
    "database_copies.restore",
    "Restoring the database",
    "What a copy was made before.",
)
COPIES_COMPACTION = Message(
    "database_copies.compaction",
    "Making the database smaller",
    "What a copy was made before.",
)
COPIES_MOVE = Message(
    "database_copies.move",
    "Taking over a moved music folder",
    "What a copy was made before.",
)
COPIES_UNDO = Message(
    "database_copies.undo",
    "The Undo of the takeover of {folder} uses this copy. Without it, the Undo first makes "
    "a new one.",
    "Under a copy.",
    fields={"folder": "text"},
)
COPIES_IN_USE = Message(
    "database_copies.in_use",
    "In use now",
    "Under a copy that can't be chosen, because something works with it.",
)
COPIES_RECYCLE = Message(
    "database_copies.recycle",
    "Move to the Recycle Bin",
    "Button, when no copy is chosen.",
)
COPIES_RECYCLE_CHOSEN = Message(
    "database_copies.recycle_chosen",
    "Move {n} copy ({size}) to the Recycle Bin",
    "Button, when copies are chosen.",
    plural="Move {n} copies ({size}) to the Recycle Bin",
    fields={"n": "number", "size": "text"},
)
COPIES_SPACE = Message(
    "database_copies.space",
    "The space is free after you empty the Recycle Bin.",
    "Beside the button.",
)
COPIES_DONE = Message(
    "database_copies.done",
    "Moved {n} copy to the Recycle Bin.",
    "After the copies were moved.",
    plural="Moved {n} copies to the Recycle Bin.",
    fields={"n": "number"},
)
COPIES_STAYED = Message(
    "database_copies.stayed",
    "{n} copy changed or is in use, so it stayed.",
    "After the copies were moved, when some were left.",
    plural="{n} copies changed or are in use, so they stayed.",
    fields={"n": "number"},
)
COPIES_SAFE_MODE = Message(
    "database_copies.safe_mode",
    "Copies can't be removed in Safe Mode.",
    "When the button is used in Safe Mode.",
)
COPIES_CLOSE = Message("database_copies.close", "Close", "Button.")
