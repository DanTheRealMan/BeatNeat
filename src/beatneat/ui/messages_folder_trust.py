"""Folder trust in Settings, Review, Library and Sync to Plex."""

from beatneat.messages import Message

FOLDER_TRUST_LABEL = Message(
    "settings.field.trusted_tag_folders",
    "Trust tags by folder",
    "Folder trust in settings.",
)
FOLDER_TRUST_SUMMARY = Message(
    "settings.folder_trust.summary",
    "Prefer the tags and cover in each file during research and Sync to Plex.",
    "Folder trust in settings.",
)
FOLDER_TRUST_HINT = Message(
    "settings.folder_trust.hint",
    "One full folder path per line. Put ! before an exception.",
    "Folder trust in settings.",
)
FOLDER_TRUST_INVALID = Message(
    "settings.folder_trust.invalid",
    "Enter each full folder path only once, without .. or line breaks.",
    "Folder trust in settings.",
)
FOLDER_TRUST_EMPTY = Message(
    "settings.folder_trust.empty",
    "Empty",
    "Folder trust in settings.",
)
FOLDER_TRUST_RULE = Message(
    "settings.folder_trust.rule",
    "Folder path",
    "Folder trust in settings.",
)
FOLDER_TRUST_NEAREST = Message(
    "settings.folder_trust.nearest",
    "List up to 64 folders. Each rule includes subfolders. The closest rule wins.",
    "Folder trust in settings.",
)
FOLDER_TRUST_DEFAULT = Message(
    "settings.folder_trust.default",
    "Leave the list empty to keep your usual settings everywhere.",
    "Folder trust in settings.",
)
FOLDER_TRUST_CHOICE = Message(
    "settings.folder_trust.choice",
    "Your choice for a song comes first. Adding a folder for new music does not make it trusted.",
    "Folder trust in settings.",
)
FOLDER_TRUST_EXAMPLE = Message(
    "settings.folder_trust.example",
    "To use normal research inside a trusted folder, put ! before the full path of that subfolder.",
    "Folder trust in settings.",
)
FOLDER_TRUST_WHEN = Message(
    "settings.folder_trust.when",
    "Choose folders where you have checked the tags and covers yourself.",
    "Folder trust in settings.",
)
FOLDER_TRUST_SAFETY = Message(
    "settings.folder_trust.safety",
    "Full Auto leaves changes for Review. A blank never clears a value in Plex. "
    "These folders stay on this computer.",
    "Folder trust in settings.",
)
FOLDER_TRUST_LIBRARY = Message(
    "library.folder_trust",
    "Trusted tags and cover",
    "Folder trust in library.",
)
FOLDER_TRUST_REVIEW = Message(
    "review.folder_trust",
    "This folder keeps the file's tags and cover. Check differences and blanks "
    "before choosing changes for this song.",
    "Folder trust in review.",
)
FOLDER_TRUST_SYNC = Message(
    "tools.plex_sync.folder_trust",
    "This folder gives the file priority. Check differences here. Empty fields "
    "leave Plex unchanged.",
    "Folder trust in Sync to Plex.",
)
FOLDER_TRUST_PAIR = Message(
    "tools.plex_sync.folder_pair",
    "Plex needs both the album and its artist. Check the blank tag in Review.",
    "Folder trust in Sync to Plex.",
)
FOLDER_TRUST_EMBEDDED = Message(
    "tools.plex_sync.folder_cover",
    "A trusted folder supplied the embedded cover for this album.",
    "Folder trust in Sync to Plex.",
)
FOLDER_TRUST_CONFLICT = Message(
    "tools.plex_sync.folder_conflict",
    "Trusted files have different covers. Check them in Review before changing the album cover.",
    "Folder trust in Sync to Plex.",
)
FOLDER_TRUST_DECIDES = Message(
    "settings.folder_trust.decides",
    "You decide which folders need a song-by-song check before changes.",
    "Folder trust in settings.",
)
