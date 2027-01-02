"""Home's texts: a new library's first steps, its shares and its notes."""

from beatneat.messages import Message

ACCURACY = Message(
    "home.accuracy",
    "96.9% of confident proposals matched past decisions in the last test.",
    "Past agreement, not a prediction.",
)
ACCURACY_TIP = Message(
    "home.accuracy_tip",
    "BeatNeat tested 22,630 past decisions. It counted a proposal as confident at 95% or higher.",
    "How the agreement rate was measured.",
)
NONE_WAITING = Message(
    "home.none_waiting",
    "0 files waiting for an update.",
    "Unsent changes on this computer. The player has not been checked.",
)
EMPTY_FILE = Message(
    "home.empty_file",
    "Restore a copy from a backup or get the song again.",
    "An empty file has no audio to identify or repair.",
)
CHECK_REPAIR = Message(
    "home.check_repair",
    "Select the damaged files and open Repair files to check what can be fixed.",
    "Link from Unreadable files to Repair files.",
)
NO_FINGERPRINT_FAILURES = Message(
    "home.no_fingerprint_failures",
    "No fingerprint failures listed.",
    "Other files may still be unreadable or unchecked.",
)
ADD = Message(
    "home.first_folder", "Choose a folder, then scan it to list your songs.", "Before scanning."
)
SCAN = Message("home.scan_first", "Scan now", "Read the whole scope.")
READ = Message(
    "home.scan_next",
    "Scanning only reads your files. The time depends on the folder size. "
    "Next you can identify the songs.",
    "Scope scan.",
)
FIND = Message("home.find_songs", "Find out what my songs are", "Process to approval.")
PROCESS = Message(
    "home.process_songs",
    "Identify {n} song",
    "Process to approval.",
    plural="Identify {n} songs",
    fields={"n": "number"},
)
LOOKUP = Message(
    "home.lookup_next",
    "BeatNeat checks fingerprints and looks up songs online. "
    "You'll see the time left as songs finish. Review suggestions before changing files.",
    "Read only.",
)
CONFIGURE = Message("home.setup_sound", "Set up identification", "Online lookups need permission.")
PERMISSION = Message(
    "home.sound_permission",
    "Choose whether to send fingerprints and tags to AcoustID and MusicBrainz. "
    "Then return here to identify your songs.",
    "No audio sent.",
)
TOTAL = Message(
    "home.current_share",
    "{done} of {total}",
    "Current Library count.",
    fields={"done": "number", "total": "number"},
)

LEFT_IDENTIFY = Message(
    "home.left_identify",
    "of {total} · {left} left to identify",
    "Home library figures and checks.",
    fields={"total": "number", "left": "number"},
)

LEFT_PRINT = Message(
    "home.left_print",
    "of {total} · {left} left to fingerprint",
    "Home library figures and checks.",
    fields={"total": "number", "left": "number"},
)

LEFT_COVER = Message(
    "home.left_cover",
    "of {total} · {left} without a cover",
    "Home library figures and checks.",
    fields={"total": "number", "left": "number"},
)

COVERS_COMPLETE = Message(
    "home.covers_complete",
    "of {total} · no cover missing",
    "Home library figures and checks.",
    fields={"total": "number"},
)

LOSSLESS_TRACKS = Message(
    "home.lossless_tracks",
    "Lossless: {count} of {total} tracks",
    "Home library figures and checks.",
    fields={"count": "number", "total": "number"},
)

WRITTEN_PERIOD = Message(
    "home.written_period",
    "{count} written in the last {days} days",
    "Home library figures and checks.",
    fields={"count": "number", "days": "number"},
)

LIBRARY_ISSUES = Message(
    "home.library_issues",
    "Library issues",
    "Home library figures and checks.",
)

READY_SEND = Message(
    "home.ready_send",
    "{count} ready to send",
    "Home library figures and checks.",
    fields={"count": "number"},
)

SEND_WHEN = Message(
    "home.send_when",
    "nothing is wrong · send them when you like",
    "Home library figures and checks.",
)

SERIOUS_FIRST = Message(
    "home.serious_first",
    "most serious first",
    "Home library figures and checks.",
)
