"""Progress in joined tools and the Folder artwork actions."""

from beatneat.messages import Message

AFTER_SCAN = Message(
    "tools.joined.after_scan",
    "After a scan, BeatNeat reads the remaining covers when it is idle.",
    "Folder artwork. Reading embedded covers never changes the files.",
)
COUNTING = Message(
    "tools.joined.counting",
    "Counting…",
    "Shown until the background count of songs arrives.",
)
READ_REST = Message(
    "tools.joined.read_rest",
    "Read the rest now",
    "Folder artwork. Read missing and changed covers across the library.",
)
