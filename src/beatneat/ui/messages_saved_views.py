"""Saved views, columns and preview. Column labels never change saved keys."""

from beatneat.messages import Message

_NOTE = "Saved views, columns and preview. Column labels never change saved keys."

SAVED_VIEWS_RETAINED = Message(
    "library.saved_views.retained",
    "Measured with the earlier method. The new one couldn't confirm it.",
    _NOTE,
)

SAVED_VIEWS_UNCONFIRMED = Message(
    "library.saved_views.unconfirmed", "{value} (unconfirmed)", _NOTE, fields={"value": "text"}
)

SAVED_VIEWS_BPM = Message(
    "library.saved_views.bpm", "Measured from the audio: the file has no BPM tag.", _NOTE
)

SAVED_VIEWS_KEY = Message(
    "library.saved_views.key", "Measured from the audio: the file has no key tag.", _NOTE
)

SAVED_VIEWS_MEASURED = Message(
    "library.saved_views.measured", "{value} (measured)", _NOTE, fields={"value": "text"}
)

SAVED_VIEWS_TRACKS = Message("library.saved_views.tracks", "Tracks saved views", _NOTE)

SAVED_VIEWS_ALBUMS = Message("library.saved_views.albums", "Albums saved views", _NOTE)

SAVED_VIEWS_REVIEW = Message("library.saved_views.review", "Review saved views", _NOTE)

SAVED_VIEWS_VIEW = Message("library.saved_views.view", "Saved view", _NOTE)

SAVED_VIEWS_VIEW_LABEL = Message("library.saved_views.view_label", "&View", _NOTE)

SAVED_VIEWS_NAME = Message("library.saved_views.name", "View name", _NOTE)

SAVED_VIEWS_NAME_LABEL = Message("library.saved_views.name_label", "&Name", _NOTE)

SAVED_VIEWS_STATUS = Message("library.saved_views.status", "Saved view status", _NOTE)

SAVED_VIEWS_REMOVE = Message("library.saved_views.remove", "Remove view…", _NOTE)

SAVED_VIEWS_EXPORT = Message("library.saved_views.export", "Export CSV…", _NOTE)

SAVED_VIEWS_EXPORT_BLOCK = Message(
    "library.saved_views.export_block",
    "Export progress requires the active database writer.",
    _NOTE,
)

SAVED_VIEWS_SAVE = Message("library.saved_views.save", "Save view", _NOTE)

SAVED_VIEWS_SAVE_BLOCK = Message(
    "library.saved_views.save_block",
    "Saving view preferences requires the active database writer.",
    _NOTE,
)

SAVED_VIEWS_CLOSE = Message("library.saved_views.close", "Close", _NOTE)

SAVED_VIEWS_READING = Message("library.saved_views.reading", "Reading saved views…", _NOTE)

SAVED_VIEWS_AVAILABLE = Message("library.saved_views.available", "Available column", _NOTE)

SAVED_VIEWS_ADD = Message("library.saved_views.add", "Add", _NOTE)

SAVED_VIEWS_CUSTOM = Message("library.saved_views.custom", "Custom text column name", _NOTE)

SAVED_VIEWS_FIELD = Message("library.saved_views.field", "Custom field name", _NOTE)

SAVED_VIEWS_ADD_CUSTOM = Message("library.saved_views.add_custom", "Add custom", _NOTE)

SAVED_VIEWS_MATCHING = Message("library.saved_views.matching", "Matching rows", _NOTE)

SAVED_VIEWS_PREVIEW = Message("library.saved_views.preview", "Preview", _NOTE)

SAVED_VIEWS_ROWS = Message("library.saved_views.rows", "Saved view matching rows", _NOTE)

SAVED_VIEWS_REQUEST = Message("library.saved_views.request", "the saved view request", _NOTE)

SAVED_VIEWS_LIMIT = Message(
    "library.saved_views.limit", "A saved view can include up to 40 columns.", _NOTE
)

SAVED_VIEWS_DUPLICATE = Message(
    "library.saved_views.duplicate", "That custom text column is already in the view.", _NOTE
)

SAVED_VIEWS_LOADING = Message("library.saved_views.loading", "Reading matching rows…", _NOTE)

SAVED_VIEWS_SAVING = Message("library.saved_views.saving", "Saving view…", _NOTE)

SAVED_VIEWS_DELETE = Message("library.saved_views.delete", "Remove saved view", _NOTE)

SAVED_VIEWS_QUESTION = Message(
    "library.saved_views.question", "Remove the saved view {name}?", _NOTE, fields={"name": "text"}
)

SAVED_VIEWS_REMOVING = Message("library.saved_views.removing", "Removing view…", _NOTE)

SAVED_VIEWS_EXPORTING = Message("library.saved_views.exporting", "Exporting a saved view", _NOTE)

SAVED_VIEWS_EXPORT_TITLE = Message("library.saved_views.export_title", "Export saved view", _NOTE)

SAVED_VIEWS_ERROR = Message(
    "library.saved_views.error", "The saved view returned an unreadable result.", _NOTE
)

SAVED_VIEWS_FILTERS = Message("library.saved_views.filters", "Current filters", _NOTE)

SAVED_VIEWS_REFRESH = Message("library.saved_views.refresh", "Refreshing saved views…", _NOTE)

SAVED_VIEWS_RANGE = Message(
    "library.saved_views.range",
    "Rows {start} to {last} of {total}",
    _NOTE,
    fields={"start": "number", "last": "number", "total": "number"},
)

SAVED_VIEWS_EMPTY = Message("library.saved_views.empty", "No matching rows", _NOTE)

SAVED_VIEWS_PENDING = Message(
    "library.saved_views.pending",
    (
        ". {count} track on this page needs a custom tag index. Choose Index custom tags "
        "from the Tracks column menu."
    ),
    _NOTE,
    plural=(
        ". {count} tracks on this page need a custom tag index. Choose Index custom tags "
        "from the Tracks column menu."
    ),
    fields={"count": "number"},
)

SAVED_VIEWS_COLUMN_TAGS = Message("library.saved_views.column_tags", "Tags", _NOTE)

SAVED_VIEWS_COLUMN_TITLE = Message("library.saved_views.column_title", "Title", _NOTE)

SAVED_VIEWS_COLUMN_ARTIST = Message("library.saved_views.column_artist", "Artist", _NOTE)

SAVED_VIEWS_COLUMN_ALBUM = Message("library.saved_views.column_album", "Album", _NOTE)

SAVED_VIEWS_COLUMN_ALBUM_ARTIST = Message(
    "library.saved_views.column_album_artist", "Album artist", _NOTE
)

SAVED_VIEWS_COLUMN_DATE = Message("library.saved_views.column_date", "Date", _NOTE)

SAVED_VIEWS_COLUMN_YEAR = Message("library.saved_views.column_year", "Year", _NOTE)

SAVED_VIEWS_COLUMN_TRACK_NUMBER = Message(
    "library.saved_views.column_track_number", "Track number", _NOTE
)

SAVED_VIEWS_COLUMN_TRACK_TOTAL = Message(
    "library.saved_views.column_track_total", "Track total", _NOTE
)

SAVED_VIEWS_COLUMN_DISC_NUMBER = Message(
    "library.saved_views.column_disc_number", "Disc number", _NOTE
)

SAVED_VIEWS_COLUMN_DISC_TOTAL = Message(
    "library.saved_views.column_disc_total", "Disc total", _NOTE
)

SAVED_VIEWS_COLUMN_GENRES = Message("library.saved_views.column_genres", "Genres", _NOTE)

SAVED_VIEWS_COLUMN_COMPOSER = Message("library.saved_views.column_composer", "Composer", _NOTE)

SAVED_VIEWS_COLUMN_PRODUCER = Message("library.saved_views.column_producer", "Producer", _NOTE)

SAVED_VIEWS_COLUMN_PUBLISHER = Message("library.saved_views.column_publisher", "Publisher", _NOTE)

SAVED_VIEWS_COLUMN_WORK = Message("library.saved_views.column_work", "Work", _NOTE)

SAVED_VIEWS_COLUMN_MOVEMENT = Message("library.saved_views.column_movement", "Movement", _NOTE)

SAVED_VIEWS_COLUMN_MOVEMENT_NUMBER = Message(
    "library.saved_views.column_movement_number", "Movement number", _NOTE
)

SAVED_VIEWS_COLUMN_BPM = Message("library.saved_views.column_bpm", "BPM", _NOTE)

SAVED_VIEWS_COLUMN_MUSICAL_KEY = Message(
    "library.saved_views.column_musical_key", "Musical key", _NOTE
)

SAVED_VIEWS_COLUMN_MOOD = Message("library.saved_views.column_mood", "Mood", _NOTE)

SAVED_VIEWS_COLUMN_LYRICS = Message("library.saved_views.column_lyrics", "Lyrics", _NOTE)

SAVED_VIEWS_COLUMN_FILE_FACTS = Message(
    "library.saved_views.column_file_facts", "File facts", _NOTE
)

SAVED_VIEWS_COLUMN_FILENAME = Message("library.saved_views.column_filename", "Filename", _NOTE)

SAVED_VIEWS_COLUMN_TRACK_ID = Message("library.saved_views.column_track_id", "Track ID", _NOTE)

SAVED_VIEWS_COLUMN_FORMAT = Message("library.saved_views.column_format", "Format", _NOTE)

SAVED_VIEWS_COLUMN_SIZE_BYTES = Message(
    "library.saved_views.column_size_bytes", "Size (bytes)", _NOTE
)

SAVED_VIEWS_COLUMN_LENGTH_SECONDS = Message(
    "library.saved_views.column_length_seconds", "Length (seconds)", _NOTE
)

SAVED_VIEWS_COLUMN_BITRATE_BITS_S = Message(
    "library.saved_views.column_bitrate_bits_s", "Bitrate (bits/s)", _NOTE
)

SAVED_VIEWS_COLUMN_SAMPLE_RATE_HZ = Message(
    "library.saved_views.column_sample_rate_hz", "Sample rate (Hz)", _NOTE
)

SAVED_VIEWS_COLUMN_CHANNELS = Message("library.saved_views.column_channels", "Channels", _NOTE)

SAVED_VIEWS_COLUMN_EMBEDDED_PICTURES = Message(
    "library.saved_views.column_embedded_pictures", "Embedded pictures", _NOTE
)

SAVED_VIEWS_COLUMN_AUDIT_RESULTS = Message(
    "library.saved_views.column_audit_results", "Audit results", _NOTE
)

SAVED_VIEWS_COLUMN_AUDIO_INTEGRITY = Message(
    "library.saved_views.column_audio_integrity", "Audio integrity", _NOTE
)

SAVED_VIEWS_COLUMN_AUDIO_AUDIT_DETAIL = Message(
    "library.saved_views.column_audio_audit_detail", "Audio audit detail", _NOTE
)

SAVED_VIEWS_COLUMN_FINGERPRINT_STATE = Message(
    "library.saved_views.column_fingerprint_state", "Fingerprint state", _NOTE
)

SAVED_VIEWS_COLUMN_IDENTIFICATION_STATE = Message(
    "library.saved_views.column_identification_state", "Identification state", _NOTE
)

SAVED_VIEWS_COLUMN_TAG_READ_STATE = Message(
    "library.saved_views.column_tag_read_state", "Tag read state", _NOTE
)

SAVED_VIEWS_COLUMN_REVIEW_STATE = Message(
    "library.saved_views.column_review_state", "Review state", _NOTE
)

SAVED_VIEWS_COLUMN_CONFIDENCE_SCORE = Message(
    "library.saved_views.column_confidence_score", "Confidence score", _NOTE
)

SAVED_VIEWS_COLUMN_CACHED_PLEX_FACTS = Message(
    "library.saved_views.column_cached_plex_facts", "Cached Plex facts", _NOTE
)

SAVED_VIEWS_COLUMN_PLEX_TRACK_ID = Message(
    "library.saved_views.column_plex_track_id", "Plex track ID", _NOTE
)

SAVED_VIEWS_COLUMN_PLEX_ALBUM_ID = Message(
    "library.saved_views.column_plex_album_id", "Plex album ID", _NOTE
)

SAVED_VIEWS_COLUMN_PLEX_RATING = Message(
    "library.saved_views.column_plex_rating", "Plex rating", _NOTE
)

SAVED_VIEWS_COLUMN_PLEX_PLAYS = Message(
    "library.saved_views.column_plex_plays", "Plex plays", _NOTE
)

SAVED_VIEWS_COLUMN_PLEX_PLAYLISTS = Message(
    "library.saved_views.column_plex_playlists", "Plex playlists", _NOTE
)

SAVED_VIEWS_COLUMN_ALBUM_FACTS = Message(
    "library.saved_views.column_album_facts", "Album facts", _NOTE
)

SAVED_VIEWS_COLUMN_YEARS = Message("library.saved_views.column_years", "Years", _NOTE)

SAVED_VIEWS_COLUMN_MOST_COMMON_GENRE = Message(
    "library.saved_views.column_most_common_genre", "Most common genre", _NOTE
)

SAVED_VIEWS_COLUMN_FORMATS = Message("library.saved_views.column_formats", "Formats", _NOTE)

SAVED_VIEWS_COLUMN_TRACKS = Message("library.saved_views.column_tracks", "Tracks", _NOTE)

SAVED_VIEWS_COLUMN_DISCS = Message("library.saved_views.column_discs", "Discs", _NOTE)

SAVED_VIEWS_COLUMN_LAST_TRACK_ADDED = Message(
    "library.saved_views.column_last_track_added", "Last track added", _NOTE
)

SAVED_VIEWS_COLUMN_SINGLE_TRACK_TITLE = Message(
    "library.saved_views.column_single_track_title", "Single track title", _NOTE
)

SAVED_VIEWS_COLUMN_TRACKS_WITH_COVERS = Message(
    "library.saved_views.column_tracks_with_covers", "Tracks with covers", _NOTE
)

SAVED_VIEWS_COLUMN_TRACKS_WITHOUT_COVERS = Message(
    "library.saved_views.column_tracks_without_covers", "Tracks without covers", _NOTE
)

SAVED_VIEWS_COLUMN_TRACKS_IN_REVIEW = Message(
    "library.saved_views.column_tracks_in_review", "Tracks in Review", _NOTE
)

SAVED_VIEWS_COLUMN_COVER_STATE = Message(
    "library.saved_views.column_cover_state", "Cover state", _NOTE
)

SAVED_VIEWS_COLUMN_COVER_FINDING = Message(
    "library.saved_views.column_cover_finding", "Cover finding", _NOTE
)

SAVED_VIEWS_COLUMN_LIVE_SHOW = Message("library.saved_views.column_live_show", "Live show", _NOTE)

SAVED_VIEWS_COLUMN_UNIDENTIFIED_TRACKS = Message(
    "library.saved_views.column_unidentified_tracks", "Unidentified tracks", _NOTE
)

SAVED_VIEWS_COLUMN_EDITION_COMPLETENESS = Message(
    "library.saved_views.column_edition_completeness", "Edition completeness", _NOTE
)

SAVED_VIEWS_COLUMN_MISSING_EDITION_TRACKS = Message(
    "library.saved_views.column_missing_edition_tracks", "Missing edition tracks", _NOTE
)

SAVED_VIEWS_COLUMN_PLEX_ALBUM_IDS = Message(
    "library.saved_views.column_plex_album_ids", "Plex album IDs", _NOTE
)
