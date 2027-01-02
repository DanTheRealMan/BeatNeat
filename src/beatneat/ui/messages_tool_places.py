"""Group headings and search destinations on the Tools page."""

from beatneat.messages import Message

PLACE_COVERS = Message("tools.places.covers", "Covers, names and genres", "Tools group heading.")
PLACE_FILES = Message("tools.places.files", "Files and sound", "Tools group heading.")
PLACE_SONGS = Message("tools.places.songs", "Songs and albums", "Tools group heading.")
PLACE_PLAYERS = Message("tools.places.players", "Plex and players", "Tools group heading.")
PLACE_CONVERT = Message("tools.places.convert", "Convert", "Part of Sound workshop.")
PLACE_LEVEL = Message("tools.places.level", "Level the volume", "Part of Sound workshop.")
PLACE_TRIM = Message("tools.places.trim", "Trim", "Part of Sound workshop.")
PLACE_ALIKE = Message("tools.places.alike", "Songs that sound alike", "Part of Duplicates.")
PLACE_RECHECK = Message("tools.places.recheck", "Check your matches again", "Part of Research.")
PLACE_ACTIVITY = Message(
    "tools.places.activity", "Activity · Repair earlier changes", "Search destination."
)
PLACE_REVIEW = Message("tools.places.review", "Review · Other lists", "Search destination.")
PLACE_ALBUM = Message("tools.places.album", "Library · Album menu", "Search destination.")
PLACE_WAS = Message(
    "tools.places.was",
    "was {name}",
    "Former name of a tool in search results.",
    fields={"name": "text"},
)
