"""Artist images, sources, permission, saving and Undo."""

from beatneat.messages import Message

_NOTE = "Artist images, sources, permission, saving and Undo."

ARTIST_IMAGES_TITLE = Message("tools.artist_images.title", "Artist images", _NOTE)

ARTIST_IMAGES_ARTIST = Message("tools.artist_images.artist", "MusicBrainz artist", _NOTE)

ARTIST_IMAGES_SEARCH = Message(
    "tools.artist_images.search", "Search for the scanned track's album artist.", _NOTE
)

ARTIST_IMAGES_MATCHED = Message("tools.artist_images.matched", "Matched MusicBrainz artist", _NOTE)

ARTIST_IMAGES_COMMONS = Message("tools.artist_images.commons", "Include Wikimedia Commons", _NOTE)

ARTIST_IMAGES_WIKIDATA = Message(
    "tools.artist_images.wikidata",
    "Also look up the image linked to this artist in Wikidata.",
    _NOTE,
)

ARTIST_IMAGES_FIND = Message("tools.artist_images.find", "Find artist images", _NOTE)

ARTIST_IMAGES_RESULTS = Message("tools.artist_images.results", "Artist image results", _NOTE)

ARTIST_IMAGES_FIND_HINT = Message(
    "tools.artist_images.find_hint", "Find images for this track's MusicBrainz album artist.", _NOTE
)

ARTIST_IMAGES_CURRENT = Message("tools.artist_images.current", "Current image", _NOTE)

ARTIST_IMAGES_PROPOSED = Message("tools.artist_images.proposed", "Proposed image", _NOTE)

ARTIST_IMAGES_CHOOSE = Message("tools.artist_images.choose", "Choose an image to compare.", _NOTE)

ARTIST_IMAGES_ATTRIBUTION = Message(
    "tools.artist_images.attribution", "Image source, licence and attribution", _NOTE
)

ARTIST_IMAGES_SOURCE = Message("tools.artist_images.source", "Source", _NOTE)

ARTIST_IMAGES_NAME = Message("tools.artist_images.name", "Title", _NOTE)

ARTIST_IMAGES_AUTHOR = Message("tools.artist_images.author", "Author", _NOTE)

ARTIST_IMAGES_LICENCE = Message("tools.artist_images.licence", "Licence", _NOTE)

ARTIST_IMAGES_PAGE = Message("tools.artist_images.page", "Source page", _NOTE)

ARTIST_IMAGES_CREDIT = Message("tools.artist_images.credit", "Credit", _NOTE)

ARTIST_IMAGES_RESTRICTIONS = Message("tools.artist_images.restrictions", "Restrictions", _NOTE)

ARTIST_IMAGES_DESTINATION = Message(
    "tools.artist_images.destination", "Artist image destination", _NOTE
)

ARTIST_IMAGES_FOLDER = Message("tools.artist_images.folder", "Artist folder", _NOTE)

ARTIST_IMAGES_SAVE_TO = Message("tools.artist_images.save_to", "Save to", _NOTE)

ARTIST_IMAGES_REVIEWED = Message("tools.artist_images.reviewed", "Reviewed image change", _NOTE)

ARTIST_IMAGES_HINT = Message(
    "tools.artist_images.hint", "Find images to see their source and licence.", _NOTE
)

ARTIST_IMAGES_STATUS = Message("tools.artist_images.status", "Artist image status", _NOTE)

ARTIST_IMAGES_PREVIEW = Message("tools.artist_images.preview", "Preview save", _NOTE)

ARTIST_IMAGES_SAVE = Message("tools.artist_images.save", "Save image", _NOTE)

ARTIST_IMAGES_UNDO = Message("tools.artist_images.undo", "Undo", _NOTE)

ARTIST_IMAGES_CLOSE = Message("tools.artist_images.close", "Close", _NOTE)

ARTIST_IMAGES_SELECTED = Message(
    "tools.artist_images.selected", "Find images with the selected sources.", _NOTE
)

ARTIST_IMAGES_CHECKING = Message(
    "tools.artist_images.checking", "Checking the exact MusicBrainz artist…", _NOTE
)

ARTIST_IMAGES_PERMISSION = Message(
    "tools.artist_images.permission",
    "I have permission to use this {provider} image in my own library.",
    _NOTE,
    fields={"provider": "text"},
)

ARTIST_IMAGES_RESTRICTED = Message(
    "tools.artist_images.restricted",
    "The licence restricts saving this image. Choose another image.",
    _NOTE,
)

ARTIST_IMAGES_DISCOVERY = Message(
    "tools.artist_images.discovery",
    "Discovery only. Choose an image with a stated reuse licence.",
    _NOTE,
)

ARTIST_IMAGES_CONFIRM = Message(
    "tools.artist_images.confirm", "Confirm personal use before previewing this image.", _NOTE
)

ARTIST_IMAGES_BEFORE = Message(
    "tools.artist_images.before", "Preview the selected artist image before saving.", _NOTE
)

ARTIST_IMAGES_UPDATED = Message(
    "tools.artist_images.updated", "Preview the updated choice before saving.", _NOTE
)

ARTIST_IMAGES_PLEX = Message("tools.artist_images.plex", "Plex artist poster", _NOTE)

ARTIST_IMAGES_NAVIDROME = Message(
    "tools.artist_images.navidrome", "Navidrome artist picture", _NOTE
)

ARTIST_IMAGES_KODI = Message("tools.artist_images.kodi", "Kodi artist picture", _NOTE)

ARTIST_IMAGES_LOCAL = Message("tools.artist_images.local", "artist-folder image", _NOTE)

ARTIST_IMAGES_CURRENT_ITEM = Message(
    "tools.artist_images.current_item",
    "Current {destination}",
    _NOTE,
    fields={"destination": "text"},
)

ARTIST_IMAGES_COMPARE = Message(
    "tools.artist_images.compare",
    "Preview save to compare the current {destination}.",
    _NOTE,
    fields={"destination": "text"},
)

ARTIST_IMAGES_PREPARING = Message(
    "tools.artist_images.preparing",
    "Preparing the exact image and checking the destination…",
    _NOTE,
)

ARTIST_IMAGES_FIRST = Message(
    "tools.artist_images.first", "Preview the image before saving.", _NOTE
)

ARTIST_IMAGES_CHANGED = Message(
    "tools.artist_images.changed",
    "The image choice changed. Preview it again before saving.",
    _NOTE,
)

ARTIST_IMAGES_SAVING = Message("tools.artist_images.saving", "Saving the reviewed image…", _NOTE)

ARTIST_IMAGES_NONE = Message(
    "tools.artist_images.none", "There is no saved artist image to undo.", _NOTE
)

ARTIST_IMAGES_UNDO_TITLE = Message("tools.artist_images.undo_title", "Undo artist image", _NOTE)

ARTIST_IMAGES_RESTORE = Message(
    "tools.artist_images.restore",
    "Restore the artist image that was here before this write.",
    _NOTE,
)

ARTIST_IMAGES_VERIFY = Message("tools.artist_images.verify", "Verify the current image.", _NOTE)

ARTIST_IMAGES_RESTORE_STEP = Message(
    "tools.artist_images.restore_step",
    "Save a recovery copy and restore the previous state.",
    _NOTE,
)

ARTIST_IMAGES_CHANGES_PLEX = Message("tools.artist_images.changes_plex", "Changes Plex", _NOTE)

ARTIST_IMAGES_CHANGES_FILES = Message("tools.artist_images.changes_files", "Changes files", _NOTE)

ARTIST_IMAGES_RESTORING = Message(
    "tools.artist_images.restoring", "Restoring the artist image…", _NOTE
)

ARTIST_IMAGES_SEARCH_JOB = Message(
    "tools.artist_images.search_job", "the artist image search", _NOTE
)

ARTIST_IMAGES_PREVIEW_JOB = Message(
    "tools.artist_images.preview_job", "the artist image preview", _NOTE
)

ARTIST_IMAGES_SAVING_JOB = Message(
    "tools.artist_images.saving_job", "saving the artist image", _NOTE
)

ARTIST_IMAGES_RESTORING_JOB = Message(
    "tools.artist_images.restoring_job", "restoring the artist image", _NOTE
)

ARTIST_IMAGES_JOB = Message("tools.artist_images.job", "the artist image job", _NOTE)

ARTIST_IMAGES_SELECT = Message(
    "tools.artist_images.select", "Choose an artist image to preview.", _NOTE
)

ARTIST_IMAGES_REUSE = Message(
    "tools.artist_images.reuse", "Choose an image with a stated reuse licence.", _NOTE
)

ARTIST_IMAGES_CHOOSE_FIRST = Message(
    "tools.artist_images.choose_first", "Choose an artist image first.", _NOTE
)

ARTIST_IMAGES_UNEXPECTED = Message(
    "tools.artist_images.unexpected",
    "The artist image operation returned an unexpected response.",
    _NOTE,
)

ARTIST_IMAGES_DESTINATION_CHANGED = Message(
    "tools.artist_images.destination_changed",
    "The image or destination changed. Preview it again.",
    _NOTE,
)

ARTIST_IMAGES_PREVIEW_ERROR = Message(
    "tools.artist_images.preview_error", "The exact save preview could not be displayed.", _NOTE
)

ARTIST_IMAGES_CURRENT_ERROR = Message(
    "tools.artist_images.current_error", "The current image could not be displayed.", _NOTE
)

ARTIST_IMAGES_NO_CURRENT = Message("tools.artist_images.no_current", "No current image", _NOTE)

ARTIST_IMAGES_REPLACE = Message("tools.artist_images.replace", "Replace the current image", _NOTE)

ARTIST_IMAGES_NEW = Message("tools.artist_images.new", "Save a new image", _NOTE)

ARTIST_IMAGES_READY = Message(
    "tools.artist_images.ready", "Preview ready. Save image opens the confirmation.", _NOTE
)

ARTIST_IMAGES_SAVED = Message(
    "tools.artist_images.saved",
    "Saved and verified the artist image at {target}.",
    _NOTE,
    fields={"target": "text"},
)

ARTIST_IMAGES_UNDONE = Message(
    "tools.artist_images.undone", "Undo complete. The previous state was verified.", _NOTE
)

ARTIST_IMAGES_STOPPED = Message(
    "tools.artist_images.stopped",
    "The change stopped. Check the artist image receipt in Activity.",
    _NOTE,
)

ARTIST_IMAGES_MATCH = Message("tools.artist_images.match", "Matched in MusicBrainz", _NOTE)

ARTIST_IMAGES_COUNT = Message(
    "tools.artist_images.count",
    "Found {count} artist image.",
    _NOTE,
    plural="Found {count} artist images.",
    fields={"count": "number"},
)

ARTIST_IMAGES_NO_RESULTS = Message(
    "tools.artist_images.no_results",
    "The selected sources returned no images for this artist.",
    _NOTE,
)

ARTIST_IMAGES_UNAVAILABLE = Message(
    "tools.artist_images.unavailable", " Some sources could not be reached.", _NOTE
)

ARTIST_IMAGES_SEARCH_COMMONS = Message(
    "tools.artist_images.search_commons", "Search with Wikimedia Commons", _NOTE
)

ARTIST_IMAGES_AGAIN = Message("tools.artist_images.again", "Search again", _NOTE)

ARTIST_IMAGES_MISMATCH = Message(
    "tools.artist_images.mismatch", "The thumbnail did not match the requested artist image.", _NOTE
)

ARTIST_IMAGES_PIXELS = Message(
    "tools.artist_images.pixels",
    "{width} \N{MULTIPLICATION SIGN} {height} px",
    _NOTE,
    fields={"width": "number", "height": "number"},
)

ARTIST_IMAGES_LOADING = Message("tools.artist_images.loading", "Loading the selected image…", _NOTE)

ARTIST_IMAGES_MISSING = Message(
    "tools.artist_images.missing", "The thumbnail is unavailable.", _NOTE
)

ARTIST_IMAGES_OPEN_PAGE = Message(
    "tools.artist_images.open_page",
    "Open {provider} source page",
    _NOTE,
    fields={"provider": "text"},
)

ARTIST_IMAGES_LIMITED = Message("tools.artist_images.limited", "Reuse restricted", _NOTE)

ARTIST_IMAGES_UNSTATED = Message("tools.artist_images.unstated", "Licence not stated", _NOTE)

ARTIST_IMAGES_ONLY = Message(
    "tools.artist_images.only", "Discovery only · {reason}", _NOTE, fields={"reason": "text"}
)

ARTIST_IMAGES_ORIGINAL = Message(
    "tools.artist_images.original",
    "Original · {width} \N{MULTIPLICATION SIGN} {height} px",
    _NOTE,
    fields={"width": "number", "height": "number"},
)

ARTIST_IMAGES_THUMBNAIL = Message("tools.artist_images.thumbnail", "Loading thumbnail…", _NOTE)

ARTIST_IMAGES_THUMBNAIL_NAME = Message(
    "tools.artist_images.thumbnail_name", "Artist image thumbnail", _NOTE
)

ARTIST_IMAGES_IMAGE_SOURCE = Message("tools.artist_images.image_source", "Image source", _NOTE)

ARTIST_IMAGES_MEASURING = Message("tools.artist_images.measuring", "Checking size…", _NOTE)

ARTIST_IMAGES_DIMENSIONS = Message("tools.artist_images.dimensions", "Image dimensions", _NOTE)

ARTIST_IMAGES_UNAVAILABLE_THUMB = Message(
    "tools.artist_images.unavailable_thumb", "Thumbnail unavailable", _NOTE
)

ARTIST_IMAGES_SIZE = Message(
    "tools.artist_images.size", "Preview · {dimensions}", _NOTE, fields={"dimensions": "text"}
)

ARTIST_IMAGES_UNKNOWN_SIZE = Message("tools.artist_images.unknown_size", "Size unavailable", _NOTE)

ARTIST_IMAGES_PERSONAL = Message(
    "tools.artist_images.personal",
    "Save this {provider} image for personal use in your own library.",
    _NOTE,
    fields={"provider": "text"},
)

ARTIST_IMAGES_FROM = Message(
    "tools.artist_images.from",
    "Save the artist image from {provider}.",
    _NOTE,
    fields={"provider": "text"},
)

ARTIST_IMAGES_SAVE_TITLE = Message("tools.artist_images.save_title", "Save artist image", _NOTE)

ARTIST_IMAGES_HASH = Message("tools.artist_images.hash", "Image SHA-256", _NOTE)

ARTIST_IMAGES_SOURCE_LICENCE = Message(
    "tools.artist_images.source_licence", "Source licence", _NOTE
)

ARTIST_IMAGES_VERIFY_ARTIST = Message(
    "tools.artist_images.verify_artist", "Verify the exact artist and image.", _NOTE
)

ARTIST_IMAGES_KEEP = Message("tools.artist_images.keep", "Save any previous image for Undo.", _NOTE)

ARTIST_IMAGES_READ = Message("tools.artist_images.read", "Read back the result.", _NOTE)

ARTIST_IMAGES_REVERSIBLE = Message(
    "tools.artist_images.reversible",
    "Undo is available from the artist image receipt in Activity.",
    _NOTE,
)

ARTIST_IMAGES_DETAILS = Message("tools.artist_images.details", "Source and attribution", _NOTE)
