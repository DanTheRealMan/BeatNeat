"""English texts with new words in 0.9.10. ``review_messages.py`` offers them too.

These are texts of Home, Library, Review, Duplicates, Activity and the older tool windows that
say the same thing in plainer words. Like the texts of the tool pages they wait for their
translation here: until all three drafts have it, they show in English.

A text has a stable context, a note for the translator and typed fields. Render only at display
time. Keep the texts in the order of their contexts.
"""

from __future__ import annotations

from beatneat.messages import Message
from beatneat.ui.messages_tools_shared import DurationMessage

BACKUP_INCOMPLETE_TITLE = Message(
    "settings.backup.incomplete_title",
    "Incomplete backup",
    "Settings. Review an incomplete backup before removal.",
)
BACKUP_INCOMPLETE_DETAIL = Message(
    "settings.backup.incomplete_detail",
    "{size} in {n} file",
    "Settings. Size and number of files in the incomplete backup.",
    plural="{size} in {n} files",
    fields={"size": "text", "n": "number"},
)
BACKUP_INCOMPLETE_NOTE = Message(
    "settings.backup.incomplete_note",
    "Back up first stopped before this copy was ready. Removing this folder leaves "
    "your library, music and completed backups in place.",
    "Settings. What happens when removing an incomplete backup.",
)
BACKUP_VERIFIED_SIZE = Message(
    "settings.backup.verified_size",
    "Database backup verified · {size} · SHA-256 {digest}…",
    "Settings. The beginning of the verified backup's checksum.",
    fields={"size": "text", "digest": "text"},
)
PROFILE_EXPORT_SIZE = Message(
    "settings.profile.export_size",
    "Portable profile exported · {count} preferences · {size} · no credentials or machine paths",
    "Settings. A profile exported without private information.",
    fields={"count": "number", "size": "text"},
)
PROGRAM_DOWNLOAD_SIZE = Message(
    "settings.program.download_size",
    "{size} · Licence {licence}",
    "Settings. Size and licence of a program offered for download.",
    fields={"size": "text", "licence": "text"},
)
UNREAD_CAREFUL = Message(
    "settings.unread.careful",
    "BeatNeat couldn't read this setting. It uses the careful choice until you choose again.",
    "Settings. Explanation below a saved choice.",
)
UNREAD_DEFAULT = Message(
    "settings.unread.default",
    "BeatNeat couldn't read this setting. It uses the default until you choose again.",
    "Settings. Explanation below a saved choice.",
)
UNREAD_PART = Message(
    "settings.unread.part",
    "BeatNeat kept the parts it couldn't read and uses only the parts it knows.",
    "Settings. Explanation below a saved choice.",
)
PROFILE_MIRROR = Message(
    "settings.unread.profile_mirror",
    "MusicBrainz stays off because BeatNeat couldn't read the mirror address. "
    "Turn it on to use the public service.",
    "Settings. A loaded profile or Reset would have turned MusicBrainz on.",
)
UNREAD_MIRROR = Message(
    "settings.unread.mirror",
    "MusicBrainz stayed off because BeatNeat couldn't read the mirror address. "
    "To use the public service, turn MusicBrainz on and send an empty mirror address "
    "in the same request.",
    "Settings. Answer to a request from a connected app.",
)
UNREAD_LIST = Message(
    "settings.unread.list",
    "BeatNeat kept the old list separately, including entries it couldn't read. "
    "Only the list shown here is in use.",
    "Settings. Explanation below a saved choice.",
)
FOLDERS_MORE = Message(
    "startup.folders_more",
    "{n} more in Activity",
    "Startup. Check the places listed in Activity.",
    fields={"n": "number"},
)
FOLDERS_ACTIVITY = Message(
    "startup.folders_activity",
    "Open Activity",
    "Startup. Check the places listed in Activity.",
)
RECOVERY_ACCESS = Message(
    "recovery.hidden.access",
    "BeatNeat couldn't access this place. It will try again.",
    "Activity. Recovery after a stopped change.",
)
RECOVERY_SPACE = Message(
    "recovery.hidden.space",
    "Check the recovery folder and its free space. BeatNeat will try again.",
    "Activity. Recovery after a stopped change.",
)
RECOVERY_COMPARE = Message(
    "recovery.hidden.compare",
    "Compare the files with your songs before moving or deleting anything.",
    "Activity. Recovery after a stopped change.",
)
RECOVERY_FOLDERS = Message(
    "recovery.hidden.check",
    "Hidden folders to check",
    "Activity. Recovery after a stopped change.",
)
RECOVERY_BACK = Message(
    "recovery.hidden.returned",
    "Songs back in place after a stopped change",
    "Activity. Recovery after a stopped change.",
)
RECOVERY_ORIGINAL = Message(
    "recovery.hidden.original",
    "Songs in their original places",
    "Activity. Recovery after a stopped change.",
)
RECOVERY_ASIDE = Message(
    "recovery.hidden.aside",
    "Unfinished files set aside",
    "Activity. Recovery after a stopped change.",
)
RECOVERY_DESTINATION = Message(
    "recovery.hidden.destination",
    "Files in the recovery folder",
    "Activity. Recovery after a stopped change.",
)
SAVED_CHOICES = Message(
    "startup.saved_choices",
    "Saved preferences",
    "Startup notice title.",
)
UNKNOWN_CHOICES = Message(
    "startup.unknown_choices",
    "This version doesn't know everything that is saved for: {names}. It leaves out what it "
    "doesn't know. What is saved stays for a version that knows it.",
    "Startup, saved settings a newer version wrote. The names of the settings, with commas.",
    fields={"names": "text"},
)
HIDDEN_FOLDERS = Message(
    "startup.hidden_folders",
    "Files in a hidden folder",
    "Startup notice title. An earlier run stopped in the middle of a change to files.",
)
HIDDEN_FOLDERS_LEFT = Message(
    "startup.hidden_folders_left",
    "BeatNeat stopped in the middle of a change and left {n} hidden folder. "
    "Activity lists the places to check. Compare the files with your songs "
    "before moving or deleting anything. {places}",
    "Startup. The places of the folders, with commas. Activity lists them too.",
    plural="BeatNeat stopped in the middle of a change and left {n} hidden folders. "
    "Activity lists the places to check. Compare the files with your songs "
    "before moving or deleting anything. {places}",
    fields={"n": "number", "places": "text"},
)
REPLACED_CHOICES = Message(
    "startup.replaced_choices",
    "BeatNeat can't read what is saved for: {names}. For now it uses the default or a more "
    "careful choice. What is saved stays until you choose another value in Settings.",
    "Startup, saved settings with a value this version can't read. Their names, with commas.",
    fields={"names": "text"},
)
UNREADABLE_SETTINGS = Message(
    "startup.unreadable_settings",
    "BeatNeat can't read your saved settings. For now it uses the defaults, and the most careful "
    "choices for writing, backups and online services. Check them in Settings. The old text "
    "stays in your library's database.",
    "Startup, the whole saved settings text is damaged.",
)
UPGRADE_COPY = Message(
    "startup.upgrade_copy",
    "The database update stopped. Your verified backup from before the update is here. {path}",
    "Startup, database update failed. Keep the backup path.",
    fields={"path": "text"},
)

SOUNDS_FIELD = Message(
    "settings.sounds.field",
    "Sounds",
    "Settings, Appearance, Notifications. Sounds (field).",
)
SOUNDS_ATTENTION = Message(
    "settings.sounds.attention",
    "Only when something needs me",
    "Settings, Appearance, Notifications. Sounds (attention).",
)
SOUNDS_NEVER = Message(
    "settings.sounds.never",
    "Off",
    "Settings, Appearance, Notifications. Sounds (never).",
)
SOUNDS_DESCRIPTION = Message(
    "settings.sounds.description",
    "Silence alerts without hiding notices. Music playback stays the same.",
    "Settings, Appearance, Notifications. Sounds (description).",
)
SOUNDS_DECIDES = Message(
    "settings.sounds.decides",
    "Choose when BeatNeat can play an alert. Your music and the volume stay the same.",
    "Settings, Appearance, Notifications. Sounds (decides).",
)
SOUNDS_WHEN = Message(
    "settings.sounds.when",
    "An alert can sound once if work has to wait for your answer or "
    "a job fails after at least 30 seconds.",
    "Settings, Appearance, Notifications. Sounds (when).",
)
SOUNDS_QUIET = Message(
    "settings.sounds.quiet",
    "BeatNeat keeps all alerts silent. Messages still appear.",
    "Settings, Appearance, Notifications. Sounds (quiet).",
)
SOUNDS_DEFAULT = Message(
    "settings.sounds.default",
    "Only when something needs me keeps everyday work quiet, including "
    "questions you open yourself.",
    "Settings, Appearance, Notifications. Sounds (default).",
)
SOUNDS_EXAMPLE = Message(
    "settings.sounds.example",
    "You start a long scan and switch to another window. If "
    "Windows shows a notice when the scan succeeds, it makes no sound.",
    "Settings, Appearance, Notifications. Sounds (example).",
)
SOUNDS_INTERACTION = Message(
    "settings.sounds.interaction",
    "The Windows notifications setting controls whether you see a notice outside "
    "BeatNeat after a long job.",
    "Settings, Appearance, Notifications. Sounds (interaction).",
)
SOUNDS_CHANGE = Message(
    "settings.sounds.change",
    "Choose Off to work without alert sounds.",
    "Settings, Appearance, Notifications. Sounds (change).",
)
SOUNDS_SAFETY = Message(
    "settings.sounds.safety",
    "You still see every question and decide whether to go ahead.",
    "Settings, Appearance, Notifications. Sounds (safety).",
)
SOUNDS_SECTION = Message(
    "settings.sounds.section",
    "Notifications",
    "Settings, Appearance, Notifications. Sounds (section).",
)

TRY_ALBUM = Message("settings.try.album", "Album", "Settings, try rules on selected songs.")
TRY_ALBUM_UNIT = Message(
    "settings.try.album_unit",
    "Folder, album and album artist",
    "Settings, try rules on selected songs.",
)
TRY_ARTIST = Message("settings.try.artist", "Artist", "Settings, try rules on selected songs.")
TRY_AUTHENTICITY = Message(
    "settings.try.authenticity",
    "Fewer signs of conversion",
    "Settings, try rules on selected songs.",
)
TRY_BITRATE = Message("settings.try.bitrate", "Bit rate", "Settings, try rules on selected songs.")
TRY_COMPLETENESS = Message(
    "settings.try.completeness", "More complete audio", "Settings, try rules on selected songs."
)
TRY_COVER = Message("settings.try.cover", "Cover", "Settings, try rules on selected songs.")
TRY_COVER_SIZE = Message(
    "settings.try.cover_size", "Minimum cover size", "Settings, try rules on selected songs."
)
TRY_DRAFT = Message("settings.try.draft", "Draft", "Settings, try rules on selected songs.")
TRY_DRM = Message(
    "settings.try.drm", "No copy protection", "Settings, try rules on selected songs."
)
TRY_EARLIEST_ALBUM = Message(
    "settings.try.earliest_album", "Earliest album", "Settings, try rules on selected songs."
)
TRY_EARLIEST_RELEASE = Message(
    "settings.try.earliest_release", "Earliest release", "Settings, try rules on selected songs."
)
TRY_EMBEDDED = Message(
    "settings.try.embedded", "Embedded cover check", "Settings, try rules on selected songs."
)
TRY_ENCODING = Message(
    "settings.try.encoding", "Audio encoding", "Settings, try rules on selected songs."
)
TRY_FAILED = Message(
    "settings.try.failed",
    "Could not finish the comparison. Nothing changed.",
    "Settings, try rules on selected songs.",
)
TRY_FIELD = Message(
    "settings.try.field", "What to compare", "Settings, try rules on selected songs."
)
TRY_FILENAME = Message(
    "settings.try.filename", "File name", "Settings, try rules on selected songs."
)
TRY_FINGERPRINT = Message(
    "settings.try.fingerprint", "Closer audio fingerprint", "Settings, try rules on selected songs."
)
TRY_FOLDER_FIT = Message(
    "settings.try.folder_fit", "Folder matches tags", "Settings, try rules on selected songs."
)
TRY_FORMAT_CLASS = Message(
    "settings.try.format_class",
    "Keep one per format class",
    "Settings, try rules on selected songs.",
)
TRY_HELP = Message(
    "settings.try.help",
    "Select up to 24 songs in Library to see which rule decides each value. Change a setting "
    "first to compare before you save.",
    "Settings, try rules on selected songs.",
)
TRY_INTEGRITY = Message(
    "settings.try.integrity", "File integrity", "Settings, try rules on selected songs."
)
TRY_KEEPER = Message(
    "settings.try.keeper", "Copies to keep", "Settings, try rules on selected songs."
)
TRY_LARGE_ENOUGH = Message(
    "settings.try.large_enough", "Large enough", "Settings, try rules on selected songs."
)
TRY_LEVEL = Message("settings.try.level", "Audio level", "Settings, try rules on selected songs.")
TRY_LIMITS = Message(
    "settings.try.limits",
    "Unknown means the saved details are not enough. Copy rankings come before whole-album "
    "decisions and file checks.",
    "Settings, try rules on selected songs.",
)
TRY_LOCATION = Message(
    "settings.try.location", "Folder priority", "Settings, try rules on selected songs."
)
TRY_LOSSLESS = Message(
    "settings.try.lossless", "Lossless audio", "Settings, try rules on selected songs."
)
TRY_MISSING = Message(
    "settings.try.missing", "No embedded cover", "Settings, try rules on selected songs."
)
TRY_ORIGIN = Message(
    "settings.try.origin", "Original recording source", "Settings, try rules on selected songs."
)
TRY_OWN_COPY = Message(
    "settings.try.own_copy",
    "Keep your Sound workshop copy",
    "Settings, try rules on selected songs.",
)
TRY_OWN_PICK = Message(
    "settings.try.own_pick", "Your spelling", "Settings, try rules on selected songs."
)
TRY_PATH = Message(
    "settings.try.path", "Shorter path, then A to Z", "Settings, try rules on selected songs."
)
TRY_PLEX = Message("settings.try.plex", "Plex group", "Settings, try rules on selected songs.")
TRY_PREFER_USER_EDITION = Message(
    "settings.try.prefer_user_edition",
    "Prefer my edition",
    "Settings, try rules on selected songs.",
)
TRY_PREFERRED = Message(
    "settings.try.preferred", "Preferred spelling", "Settings, try rules on selected songs."
)
TRY_PROGRESS = Message(
    "settings.try.progress",
    "{done} of {total} steps · about {seconds} s left",
    "Settings, try rules on selected songs.",
    fields={"done": "number", "total": "number", "seconds": "number"},
)
TRY_REACH = Message(
    "settings.try.reach", "Higher frequencies", "Settings, try rules on selected songs."
)
TRY_RELEASE_GROUP_TITLE = Message(
    "settings.try.release_group_title",
    "Release group title",
    "Settings, try rules on selected songs.",
)
TRY_RELEASE_TITLE = Message(
    "settings.try.release_title", "Release title", "Settings, try rules on selected songs."
)
TRY_REMASTER = Message(
    "settings.try.remaster", "Remastered edition", "Settings, try rules on selected songs."
)
TRY_REPAIR = Message(
    "settings.try.repair", "No repair needed", "Settings, try rules on selected songs."
)
TRY_RESOLUTION = Message(
    "settings.try.resolution", "Audio resolution", "Settings, try rules on selected songs."
)
TRY_SAVED = Message("settings.try.saved", "Saved", "Settings, try rules on selected songs.")
TRY_SCOPE = Message(
    "settings.try.scope",
    "This uses saved details only. It checks cover size and groups songs for Plex by folder "
    "and tags. Nothing is saved or changed.",
    "Settings, try rules on selected songs.",
)
TRY_SELECTION = Message(
    "settings.try.selection",
    "Select 1 to 24 songs in Library first. For a duplicate group, select just its copies.",
    "Settings, try rules on selected songs.",
)
TRY_SMALL = Message("settings.try.small", "Small cover", "Settings, try rules on selected songs.")
TRY_STANDARD_NAME = Message(
    "settings.try.standard_name",
    "Matches the file name pattern",
    "Settings, try rules on selected songs.",
)
TRY_TAG = Message("settings.try.tag", "Saved tag", "Settings, try rules on selected songs.")
TRY_TAGS = Message("settings.try.tags", "Verified tags", "Settings, try rules on selected songs.")
TRY_TEMPLATE = Message(
    "settings.try.template", "File name pattern", "Settings, try rules on selected songs."
)
TRY_TITLE = Message("settings.try.title", "Try rules", "Settings, try rules on selected songs.")
TRY_TRACK = Message("settings.try.track", "Selected song", "Settings, try rules on selected songs.")
TRY_UNKNOWN = Message("settings.try.unknown", "Unknown", "Settings, try rules on selected songs.")
TRY_WORKING = Message(
    "settings.try.working", "Comparing rules…", "Settings, try rules on selected songs."
)

TRY_LABELS = {
    "album": TRY_ALBUM,
    "artist": TRY_ARTIST,
    "cover": TRY_COVER,
    "filename": TRY_FILENAME,
    "plex": TRY_PLEX,
    "keeper": TRY_KEEPER,
    "tag": TRY_TAG,
    "release_title": TRY_RELEASE_TITLE,
    "release_group_title": TRY_RELEASE_GROUP_TITLE,
    "earliest_album": TRY_EARLIEST_ALBUM,
    "earliest_release": TRY_EARLIEST_RELEASE,
    "prefer_user_edition": TRY_PREFER_USER_EDITION,
    "preferred": TRY_PREFERRED,
    "own_pick": TRY_OWN_PICK,
    "template": TRY_TEMPLATE,
    "album_unit": TRY_ALBUM_UNIT,
    "embedded": TRY_EMBEDDED,
    "cover_size": TRY_COVER_SIZE,
    "missing": TRY_MISSING,
    "small": TRY_SMALL,
    "large_enough": TRY_LARGE_ENOUGH,
    "location": TRY_LOCATION,
    "folder_fit": TRY_FOLDER_FIT,
    "tags": TRY_TAGS,
    "standard_name": TRY_STANDARD_NAME,
    "path": TRY_PATH,
    "format_class": TRY_FORMAT_CLASS,
    "own_copy": TRY_OWN_COPY,
    "lossless": TRY_LOSSLESS,
    "bitrate": TRY_BITRATE,
    "integrity": TRY_INTEGRITY,
    "origin": TRY_ORIGIN,
    "repair": TRY_REPAIR,
    "reach": TRY_REACH,
    "remaster": TRY_REMASTER,
    "drm": TRY_DRM,
    "completeness": TRY_COMPLETENESS,
    "authenticity": TRY_AUTHENTICITY,
    "resolution": TRY_RESOLUTION,
    "encoding": TRY_ENCODING,
    "level": TRY_LEVEL,
    "fingerprint": TRY_FINGERPRINT,
}

LOG_SIZE = Message(
    "settings.log.size",
    "Size per log file",
    "Settings, limits and previews.",
)
LOG_LIMIT = Message(
    "settings.log.limit",
    "Keep the current file and three older files, each with this size limit.",
    "Settings, limits and previews.",
)
LOG_SMALL_LIMIT = Message(
    "settings.log.small_limit",
    "256 to 1023 KiB",
    "Diagnostic file sizes below the default.",
)
LOG_SMALL_EFFECT = Message(
    "settings.log.small_effect",
    "Save space by keeping less history.",
    "Effect of smaller diagnostic files.",
)
LOG_LARGE_LIMIT = Message(
    "settings.log.large_limit",
    "1024 to 8192 KiB",
    "Diagnostic file sizes at or above the default.",
)
LOG_LARGE_EFFECT = Message(
    "settings.log.large_effect",
    "Keep more history to help investigate longer jobs.",
    "Effect of larger diagnostic files.",
)
LOG_PREVIEW = Message(
    "settings.log.preview",
    "Preview log summaries",
    "Settings, limits and previews.",
)
LOG_SAFE = Message(
    "settings.log.private",
    "Check up to 500 recent summaries before sharing. Names, paths, keys and "
    "settings are left out.",
    "Settings, limits and previews.",
)
LOG_EMPTY = Message(
    "settings.log.empty",
    "No recent summaries available.",
    "Settings, limits and previews.",
)
LOG_INCOMPLETE = Message(
    "settings.log.incomplete",
    "Some entries could not be read.",
    "Settings, limits and previews.",
)
LOG_ERROR = Message(
    "settings.log.error",
    "The log folder is unavailable.",
    "Settings, limits and previews.",
)
LOG_REPORT = Message(
    "settings.log.report",
    "Read the report before saving. It includes versions, health checks and "
    "up to 500 recent summaries, even those hidden by filters.",
    "Settings, limits and previews.",
)
LOG_READ = Message(
    "settings.log.read",
    "Reading recent entries…",
    "Settings, limits and previews.",
)
WORKLOAD = Message(
    "settings.workload.open",
    "Compare workloads",
    "Settings, limits and previews.",
)
WORKLOAD_INTRO = Message(
    "settings.workload.intro",
    "Choose a column to try its limits. Save in Settings when ready.",
    "Settings, limits and previews.",
)
WORKLOAD_OWN = Message(
    "settings.workload.own",
    "Own values",
    "Settings, limits and previews.",
)
WORKLOAD_QUIET = Message(
    "settings.workload.quiet",
    "Quiet",
    "Settings, limits and previews.",
)
WORKLOAD_BALANCED = Message(
    "settings.workload.balanced",
    "Balanced",
    "Settings, limits and previews.",
)
WORKLOAD_FAST = Message(
    "settings.workload.fast",
    "Fast",
    "Settings, limits and previews.",
)
WORKLOAD_AUTO = Message(
    "settings.workload.automatic",
    "Automatic",
    "Settings, limits and previews.",
)
WORKLOAD_WORKERS = Message(
    "settings.workload.workers",
    "Worker processes",
    "Settings, limits and previews.",
)
WORKLOAD_READS = Message(
    "settings.workload.reads",
    "Shared reads",
    "Settings, limits and previews.",
)
WORKLOAD_DUPLICATES = Message(
    "settings.workload.duplicates",
    "Duplicate analysis",
    "Settings, limits and previews.",
)
WORKLOAD_CONVERSION = Message(
    "settings.workload.conversion",
    "Conversion",
    "Settings, limits and previews.",
)
WORKLOAD_DECODE = Message(
    "settings.workload.decode",
    "Full decode",
    "Settings, limits and previews.",
)
PAID_COMPARE = Message(
    "settings.paid.compare",
    "Compare paid services",
    "Settings, limits and previews.",
)
PAID_CEILING = Message(
    "settings.paid.ceiling",
    "Combined monthly limit",
    "Settings, limits and previews.",
)
PAID_HINT = Message(
    "settings.paid.hint",
    "Zero blocks paid requests. A limit never gives permission to send anything.",
    "Settings, limits and previews.",
)
PAID_INFO = Message(
    "settings.paid.info",
    "Limits use your current choices. AudD includes uncertain charges "
    "and still asks before each excerpt.",
    "Settings, limits and previews.",
)
PAID_OFF = Message(
    "settings.paid.off",
    "No shared limit",
    "Settings, limits and previews.",
)
PAID_REPORT = Message(
    "settings.paid.reports",
    "Research reports",
    "Settings, limits and previews.",
)
PAID_COVER = Message(
    "settings.paid.covers",
    "Cover reading",
    "Settings, limits and previews.",
)
PAID_ALL = Message(
    "settings.paid.all",
    "Combined",
    "Settings, limits and previews.",
)
PAID_CHARGES = Message(
    "settings.paid.spend",
    "Spent or held",
    "Settings, limits and previews.",
)
PAID_CAP = Message(
    "settings.paid.cap",
    "Limit",
    "Settings, limits and previews.",
)
PAID_LEFT = Message(
    "settings.paid.left",
    "Left",
    "Settings, limits and previews.",
)
PAID_RESET = Message(
    "settings.paid.reset",
    "Resets",
    "Settings, limits and previews.",
)
PAID_MONTHLY = Message(
    "settings.paid.monthly",
    "Monthly (UTC)",
    "Settings, limits and previews.",
)
PAID_NEVER = Message(
    "settings.paid.never",
    "Never",
    "Settings, limits and previews.",
)
PAID_LINK = Message(
    "settings.paid.link",
    "AudD settings",
    "Settings, limits and previews.",
)
PAID_CHECK = Message(
    "settings.paid.loading",
    "Checking recorded costs…",
    "Settings, limits and previews.",
)
PAID_ERROR = Message(
    "settings.paid.unavailable",
    "Recorded costs are unavailable.",
    "Settings, limits and previews.",
)
PAID_REFUSAL = Message(
    "settings.paid.refusal",
    "The combined monthly limit cannot cover this request.",
    "Settings, limits and previews.",
)
PAID_AUDD = Message(
    "settings.paid.audd",
    "Each lookup must fit both the AudD limit and the combined monthly limit.",
    "Settings, limits and previews.",
)
CONTENT_LINKS = Message(
    "settings.content_links",
    "Saved choices",
    "Links below the enforced protections.",
)
CONTENT_TIP = Message(
    "settings.content_tip",
    "Open a setting to change it. Your choice never adds files to a confirmed preview.",
    "How to use the safety links.",
)
CONTENT_EXACT = Message(
    "settings.content_exact",
    "Only the cover you or an authorized tool chose for the reviewed release and files can be "
    "written.",
    "Exact cover protection.",
)
CONTENT_REVIEW = Message(
    "settings.content_review",
    "Reviewer decisions",
    "Link to reviewer decisions in Full Auto.",
)
CONTENT_MODERATE = Message(
    "settings.content_moderate",
    "Moderate evidence",
    "Link to Full Auto moderate evidence.",
)
CONTENT_PLEX = Message(
    "settings.content_plex",
    "Update mode",
    "Link to the Plex update mode.",
)
CONTENT_PIN = Message(
    "settings.content_pin",
    "Cover decisions",
    "Use reviewed covers in Full Auto.",
)
CONTENT_REPLACE = Message(
    "settings.content_replace",
    "Replace a kept row's cover",
    "When a reviewed cover replaces one on a kept song.",
)
CONTENT_IDENTICAL = Message(
    "settings.content_identical",
    "Identical covers",
    "Link to the identical cover policy.",
)
CONTENT_LARGER = Message(
    "settings.content_larger",
    "Larger covers",
    "Link to the larger cover policy.",
)
CONTENT_THRESHOLD = Message(
    "settings.content_threshold",
    "Confidence threshold",
    "Link to the calibrated research threshold.",
)
CONTENT_INACTIVE = Message(
    "settings.content_inactive",
    "{value} (inactive)",
    "A saved value whose parent setting is off.",
    fields={"value": "text"},
)
CONTENT_FIELDS = Message(
    "settings.content_fields",
    "Write verified fields",
    "The saved moderate evidence choice.",
)
CONTENT_HOLD = Message(
    "settings.content_hold",
    "Hold for Review",
    "The saved hold choice.",
)
CONTENT_MANUAL = Message(
    "settings.content_manual",
    "Manual",
    "The saved Plex sync mode.",
)
CONTENT_PREPARE = Message(
    "settings.content_prepare",
    "Prepare and show me",
    "The saved Plex sync mode that waits for approval.",
)
CONTENT_PREPARE_NOTE = Message(
    "settings.content_prepare_note",
    "BeatNeat compares the songs it changed and waits for you to confirm in Sync to Plex.",
    "The Plex choice that prepares a comparison after a write.",
)
CONTENT_AUTO = Message(
    "settings.content_auto",
    "Automatic after a write",
    "The saved Plex sync mode.",
)
CONTENT_WRONG = Message(
    "settings.content_wrong",
    "Only when wrong or missing",
    "The saved cover replacement choice.",
)
CONTENT_SMALL = Message(
    "settings.content_small",
    "Also when small or from another edition",
    "The saved cover replacement choice.",
)
CONTENT_USUAL = Message(
    "settings.content_usual",
    "Use the usual rules",
    "The saved choice for outdated decisions.",
)
CONTENT_FLAG = Message(
    "settings.content_flag",
    "Use the usual rules and flag the song",
    "The saved choice for outdated decisions.",
)

COVER_SELECTION = Message(
    "settings.cover_selection",
    "Who chooses the cover",
    "Choosing and replacing covers.",
)
COVER_REPLACEMENT = Message(
    "settings.cover_replacement",
    "Reason to replace a cover",
    "Choosing and replacing covers.",
)
COVER_RANKED = Message(
    "settings.cover_ranked",
    "Best ranked",
    "Choosing and replacing covers.",
)
COVER_MANUAL = Message(
    "settings.cover_manual",
    "Manual",
    "Choosing and replacing covers.",
)
COVER_CONFIDENT = Message(
    "settings.cover_confident",
    "Automatic with high confidence",
    "Choosing and replacing covers.",
)
COVER_MATCH = Message(
    "settings.cover_match",
    "Higher-confidence match",
    "Choosing and replacing covers.",
)
COVER_QUALITY = Message(
    "settings.cover_quality",
    "Better quality",
    "Choosing and replacing covers.",
)
COVER_PICK_SUMMARY = Message(
    "settings.cover_pick_summary",
    "Pick a picture, use the top suggestion or require a verified match.",
    "Settings, Writing covers, row summary.",
)
COVER_REPLACE_SUMMARY = Message(
    "settings.cover_replace_summary",
    "Require a more reliable match or a sharper copy of the same picture.",
    "Settings, Writing covers, row summary.",
)
COVER_SELECTION_HELP = Message(
    "settings.cover_selection_help",
    "Choose a cover yourself or let BeatNeat suggest one.",
    "Choosing and replacing covers.",
)
COVER_REPLACEMENT_HELP = Message(
    "settings.cover_replacement_help",
    "Choose why automatic selection with high confidence may replace an existing cover.",
    "Choosing and replacing covers.",
)
COVER_RANKED_HELP = Message(
    "settings.cover_ranked_help",
    "Keep the usual ranking and your current rules for writing covers.",
    "Choosing and replacing covers.",
)
COVER_MANUAL_HELP = Message(
    "settings.cover_manual_help",
    "Use only pictures you choose, including your saved choices.",
    "Choosing and replacing covers.",
)
COVER_CONFIDENT_HELP = Message(
    "settings.cover_confident_help",
    "Full Auto needs a verified front cover for the original release. "
    "Choose uncertain covers in Review.",
    "Choosing and replacing covers.",
)
COVER_MATCH_HELP = Message(
    "settings.cover_match_help",
    "Replace a less reliable automatic choice with the verified original cover.",
    "Choosing and replacing covers.",
)
COVER_QUALITY_HELP = Message(
    "settings.cover_quality_help",
    "Use a sharper copy of the same verified picture. Size alone is not enough.",
    "Choosing and replacing covers.",
)
COVER_PROTECTED = Message(
    "settings.cover_protected",
    "Automatic choices respect pinned covers and your cover protection settings.",
    "Choosing and replacing covers.",
)
COVER_EXAMPLE_MATCH = Message(
    "settings.cover_example_match",
    "A larger picture from a compilation still needs your review.",
    "Choosing and replacing covers.",
)
COVER_CHOOSE = Message(
    "settings.cover_choose",
    "Choose the cover in Review.",
    "Choosing and replacing covers.",
)
COVER_PICK_MAIN = Message(
    "settings.cover_pick_main",
    "Choose the album cover before writing it to other songs.",
    "Choosing and replacing covers.",
)
COVER_POLICY_CHANGED = Message(
    "settings.cover_policy_changed",
    "Your cover settings changed. Preview the tracks again.",
    "Choosing and replacing covers.",
)
COVER_MISSING_REASON = Message(
    "settings.cover_missing_reason",
    "Missing cover",
    "Choosing and replacing covers.",
)
COVER_PINNED = Message(
    "settings.cover_pinned",
    "This song has a saved cover choice. Check it in Review.",
    "Choosing and replacing covers.",
)

COVER_AUTO_WARNING = Message(
    "settings.cover_auto_warning",
    "Full Auto may approve matches, write covers, update tags "
    "and rename or move files using your saved settings.",
    "Choosing and replacing covers.",
)

COVER_SCOPE = Message(
    "settings.cover_scope",
    "Tracks for a cover",
    "Setting in Writing covers.",
)
COVER_SELECTED = Message(
    "settings.cover_selected",
    "Selected tracks",
    "Cover scope choice.",
)
COVER_ALBUM = Message(
    "settings.cover_album",
    "Verified album",
    "Cover scope choice.",
)
COVER_ASK = Message(
    "settings.cover_ask",
    "Ask each time",
    "Cover scope choice.",
)
COVER_SUMMARY = Message(
    "settings.cover_summary",
    "Choose which tracks to show before writing a cover.",
    "Cover scope in Settings.",
)
COVER_DECIDES = Message(
    "settings.cover_decides",
    "Set how Review and Write a cover start when you choose one song.",
    "Setting in Help.",
)
COVER_ONLY = Message(
    "settings.cover_only",
    "Start with the songs you chose and leave other tracks out of Review's cover change.",
    "Selected tracks in Help.",
)
COVER_OFFER = Message(
    "settings.cover_offer",
    "Show other tracks from the same verified album. Choose which ones to include.",
    "Verified album in Help.",
)
COVER_QUESTION = Message(
    "settings.cover_question",
    "Review asks before sharing a cover. Write a cover starts with one song.",
    "Default scope in Help.",
)
COVER_LIBRARY = Message(
    "settings.cover_library",
    "Opening the tool from Library always starts with the exact selection.",
    "Opening a cover tool from Library.",
)
COVER_EXAMPLE = Message(
    "settings.cover_example",
    "Choose Selected tracks when one song has its own cover.",
    "Example in Help.",
)
COVER_SAFETY = Message(
    "settings.cover_safety",
    "A larger selection needs your approval. Only the files in the confirmed preview can change.",
    "Cover safety in Help.",
)
COVER_SCOPE_ADDED = Message(
    "settings.cover_added",
    "This song is on the same album. Tick it to include it.",
    "An extra song suggested by the album setting.",
)
COVER_SCOPE_CHANGED = Message(
    "settings.cover_scope_changed",
    "The cover scope changed. Preview the tracks again.",
    "The saved scope changed after the cover preview.",
)

SETTINGS_UNDO_CHOICE = Message(
    "settings.undo.choice",
    "Full file backup keeps every original. With database history, Full Auto and every Apply in "
    "Review restore tags from history and keep copies for covers and other changes that need "
    "them. Some tools still need full backups for Undo.",
    "Settings, backup strategy.",
)
SETTINGS_COVER_STATUS = Message(
    "settings.undo.covers",
    "Status · Choose a Recovery folder before writing covers.",
    "Settings, cover writing.",
)
SETTINGS_SLEEVE = Message(
    "settings.undo.sleeve",
    "When Full Auto moves songs off a compilation, its old cover can hide the new album covers "
    "in Plex. Move unused pictures to the Recovery folder. Restore them from Folder artwork. "
    "Pictures still used by an album and pictures in intake folders stay where they are.",
    "Settings, compilation covers.",
)
SETTINGS_CONVERT_ORIGINALS = Message(
    "settings.undo.originals",
    "After checking the new FLAC, move the original WAV or SHN to the Recovery folder. "
    "Undo brings it back. Turn this off to keep both files together. Other files stay in place.",
    "Settings, format conversion.",
)
SETTINGS_RECOVERY_LIMIT = Message(
    "settings.undo.limit", "Choose a Recovery folder to see a suggested limit.", "Settings, space."
)
SETTINGS_INTERRUPTED_COPIES = Message(
    "settings.undo.interrupted",
    "Preview incomplete copies in the Recovery folder. BeatNeat keeps any it still needs.",
    "Settings, interrupted changes.",
)
SETTINGS_PAUSED_FOLDER = Message(
    "settings.undo.paused",
    "The Recovery folder changed. Start over to check the new folder.",
    "Settings, paused backup cleanup.",
)

SCAN_READING = Message("library.scan.reading", "Reading files", "First part of a scan.")
SCAN_MISSING = Message(
    "library.scan.missing", "Finishing: looking for missing files", "After reading tracks."
)
SCAN_PLAYLISTS = Message(
    "library.scan.playlists", "Finishing: checking playlists", "Checking folders after a scan."
)
LIBRARY_READING = Message("library.filter.reading", "Reading…", "Previous tracks still visible.")

SETTINGS_NAMED = Message(
    "settings.search.named",
    "{n} setting is called so, {mentions}",
    "Settings with the search phrase in the name, then the other results.",
    plural="{n} settings are called so, {mentions}",
    fields={"n": "number", "mentions": "text"},
)
SETTINGS_MENTIONS = Message(
    "settings.search.mentions",
    "{n} mentions it",
    "Results outside the setting names.",
    plural="{n} mention it",
    fields={"n": "number"},
)

ASSISTANT_WAITING = Message(
    "assistant.question.waiting", "Waiting for the Assistant", "A question is still open."
)
ASSISTANT_LEFT = Message(
    "assistant.question.left",
    "Stopped waiting. Any late reply will be ignored. "
    "Your next question starts a new conversation.",
    "Stop while an Assistant request is unanswered.",
)
WINDOW_CAN_CHANGE = Message(
    "window.access.ready", "This window can make changes.", "After the startup checks."
)
WINDOW_CHECKING = Message(
    "window.access.checking",
    "Checking interrupted work before this window can make changes.",
    "During startup checks.",
)
WINDOW_OTHER = Message(
    "window.access.other",
    "read-only · Another BeatNeat is making changes. Switch to it or wait for it to close.",
    "Read-only window.",
)
WINDOW_WRITER = Message(
    "window.access.holder",
    "{holder} is making changes. After it stops, BeatNeat checks for interrupted work "
    "before the next change here.",
    "Details in the read-only window.",
    fields={"holder": "text"},
)
WINDOW_SERVER = Message(
    "window.access.server",
    "Supported tools use the background server. This window stays read-only.",
    "Read-only window connected to the server.",
)
WINDOW_CHECK_FAILED = Message(
    "window.access.failed",
    "BeatNeat could not check interrupted work ({error}). Close BeatNeat and start it again.",
    "Startup checks failed.",
    fields={"error": "text"},
)
PAUSE_SCAN = Message(
    "activity.pause.scan", "Saving the current batch of files first.", "Pause during a scan."
)
PAUSE_ITEM = Message(
    "activity.pause.item", "Waiting for the current item to finish.", "Pause between items."
)
WORK_NO_STOP = Message(
    "activity.control.no_stop",
    "This step has to finish before the job can stop.",
    "A single operation with no safe stopping point.",
)
CLOSE_WAIT = DurationMessage(
    "window.close.wait",
    "Closing BeatNeat. Waiting for jobs to pause safely. {n} elapsed.",
    "Window shown during a slow shutdown.",
    fields={"n": "text"},
)

CLOSE_CHANGES = DurationMessage(
    "window.close.changes",
    "Closing BeatNeat. Waiting for this change to stop safely: {work}. {n} elapsed.",
    "Window shown during a slow shutdown. {work} is the name of a running job.",
    fields={"work": "text", "n": "text"},
)
CLOSE_CHANGE = Message(
    "window.close.change",
    "Changing files",
    "Name of a running job without a name of its own, inside the text shown while closing.",
)

ACTIVITY_FILE_CHANGED = Message(
    "activity.journal.file_changed",
    "The file has changed since then.",
    "A scan saw a change after the approval shown in the journal.",
)
ACTIVITY_LEVEL_TAGS = Message(
    "activity.level.tags",
    "Verified the playback tags.",
    "Reason shown when checking a song.",
)
ACTIVITY_LEVEL_MP3 = Message(
    "activity.level.mp3",
    "Verified the MP3 volume change.",
    "Reason shown when checking a song.",
)
ACTIVITY_LEVEL_AAC = Message(
    "activity.level.aac",
    "Verified the AAC volume change.",
    "Reason shown when checking a song.",
)
ACTIVITY_LEVEL_ENCODE = Message(
    "activity.level.encode",
    "Verified the new audio level.",
    "Reason shown when checking a song.",
)
ACTIVITY_ACTION_FILE_TIP = Message(
    "activity.action.file_tip",
    "Undo this file with its tool's own Undo: the changed file goes to the recovery "
    "folder and the original is in its place again. A confirmation follows.",
    "Activity actions. Undo restores a completed write. Revoke withdraws an unused approval.",
)
ACTIVITY_ACTION_PICTURE_TIP = Message(
    "activity.action.picture_tip",
    "Move just this matching picture to the recovery folder after confirmation.",
    "Activity actions. Undo restores a completed write. Revoke withdraws an unused approval.",
)
RECOVERY_ALBUM_EXPLAIN = Message(
    "activity.album.explain",
    "Check every file before you confirm. This closes the recovery entry and records "
    "your decision in Activity. BeatNeat will leave every file where it is.",
    "Explain the decision before the person confirms an interrupted album move or Undo.",
)
RECOVERY_ALBUM_KEPT = Message(
    "activity.album.kept",
    "Decision recorded in Activity. No files changed.",
    "One interrupted album move or Undo was closed at the person's request.",
)
RECOVERY_ALBUM_NOTE = Message(
    "activity.album.note",
    "Note for Activity (optional, up to 500 characters)",
    "Optional note recorded alongside the decision.",
)
RECOVERY_ALBUM_SAFE = Message(
    "activity.album.safe",
    "Restart BeatNeat outside Safe Mode to record a decision in Activity.",
    "Explain why this action is unavailable in Safe Mode.",
)
ACTIVITY_BANNER_DETAILS_TIP = Message(
    "activity.banner.details_tip",
    "Open the list of interrupted changes in Activity.",
    "Activity banner. An interrupted change needs a decision before further writes.",
)
RECOVERY_ATTENTION = Message(
    "activity.check.attention",
    "Interrupted changes need attention",
    "Warning banner for interrupted transactions requiring a check.",
)
ACTIVITY_CLOSING_ART_WRITE = Message(
    "activity.closing.art_write",
    "Waiting for the cover write to finish before exit...",
    "Closing the desktop waits for these operations. Each remains under its existing controller.",
)
ACTIVITY_CLOSING_INTEGRITY = Message(
    "activity.closing.integrity",
    "Cancelling the integrity check before exit...",
    "Closing the desktop waits for these operations. Each remains under its existing controller.",
)
ACTIVITY_CLOSING_NAME_WRITE = Message(
    "activity.closing.name_write",
    "Waiting for the rename to finish before exit...",
    "Closing the desktop waits for these operations. Each remains under its existing controller.",
)
ACTIVITY_CLOSING_TAGS = Message(
    "activity.closing.tags",
    "Waiting for the tag or folder change to finish before exit...",
    "Closing the desktop waits for these operations. Each remains under its existing controller.",
)
ACTIVITY_CONTROL_WRITE = Message(
    "activity.control.write",
    "This step writes one file with a backup and checks it. It can't pause or be "
    "cancelled part-way. Activity shows what can be undone.",
    "Job controls. Pausing keeps progress. Cancelling discards it after confirmation.",
)
ACTIVITY_COVERS_INTERRUPTED = Message(
    "activity.covers.interrupted",
    "The waiting covers or the write access changed meanwhile. Open Activity again.",
    "Saved-cover notices. Receipt text from the background server is displayed as received.",
)
ACTIVITY_COVERS_WRITER = Message(
    "activity.covers.writer",
    "The write access changed meanwhile. Open Activity again.",
    "Saved-cover notices. Receipt text from the background server is displayed as received.",
)
ACTIVITY_FEED_ALWAYS = Message(
    "activity.feed.always",
    "Always show every step",
    "Activity workspace. Filter labels and screen reader names.",
)
ACTIVITY_FEED_ALWAYS_NAME = Message(
    "activity.feed.always_name",
    "Always show every step when a row is opened",
    "Activity workspace. Filter labels and screen reader names.",
)
ACTIVITY_FEED_ALWAYS_TIP = Message(
    "activity.feed.always_tip",
    "Show the verified steps as soon as a row is opened. BeatNeat remembers this choice.",
    "Activity workspace. Filter labels and screen reader names.",
)
ACTIVITY_FILE_CONVERT_SUMMARY = Message(
    "activity.file.convert_summary",
    "The changed file goes to the recovery folder and the original is in its place again "
    "with its tags, as before the conversion. Activity keeps both the change and its "
    "Undo.",
    "Conversion and leveling use their own verified Undo for one file.",
)
ACTIVITY_FILE_LEVEL_SUMMARY = Message(
    "activity.file.level_summary",
    "The changed file goes to the recovery folder and the original is in its place again "
    "with its tags, as before the leveling. Activity keeps both the change and its Undo.",
    "Conversion and leveling use their own verified Undo for one file.",
)
ACTIVITY_FILE_RECORD = Message(
    "activity.file.record",
    "Record the Undo in Activity and update the library.",
    "Conversion and leveling use their own verified Undo for one file.",
)
ACTIVITY_FILE_RESTORE = Message(
    "activity.file.restore",
    "Move the changed file to the recovery folder and put back an original it replaced, verified.",
    "Conversion and leveling use their own verified Undo for one file.",
)
ACTIVITY_FILE_REVERSIBILITY = Message(
    "activity.file.reversibility",
    "The changed copy stays in the recovery folder.",
    "Conversion and leveling use their own verified Undo for one file.",
)
ACTIVITY_GROUP_NO_BACKUP = Message(
    "activity.group.no_backup",
    "None of the songs left has a backup to go back to.",
    "Grouped Review Undo. Counts and unavailability belong only to this group.",
)
ACTIVITY_JOURNAL_ERROR = Message(
    "activity.journal.error",
    "The entries could not be read · open Activity again",
    "Journal navigation and accessible table names. The journal grants no write permission.",
)
ACTIVITY_JOURNAL_REFRESH_NAME = Message(
    "activity.journal.refresh_name",
    "Refresh the entries",
    "Journal navigation and accessible table names. The journal grants no write permission.",
)
ACTIVITY_JOURNAL_REFRESH_TIP = Message(
    "activity.journal.refresh_tip",
    "Read the decisions, steps and interrupted changes again.",
    "Journal navigation and accessible table names. The journal grants no write permission.",
)
ACTIVITY_JOURNAL_SAFETY = Message(
    "activity.journal.safety",
    "Decisions and the steps of each change, in your local time. This list is a record: "
    "nothing here writes a file.",
    "Journal navigation and accessible table names. The journal grants no write permission.",
)
ACTIVITY_JOURNAL_TABS = Message(
    "activity.journal.tabs",
    "Kinds of entries",
    "Journal navigation and accessible table names. The journal grants no write permission.",
)
ACTIVITY_NOTICE_BUSY_WRITER = Message(
    "activity.notice.busy_writer",
    "The write access changed, or another job is writing. Review Undo again.",
    "Activity notices. Service outcomes, recovery notes and individual failure reasons "
    "stay verbatim.",
)
ACTIVITY_NOTICE_CHECK_RESULT = Message(
    "activity.notice.check_result",
    "BeatNeat can't tell whether the Undo worked. Look in Activity.",
    "Activity notices. Service outcomes, recovery notes and individual failure reasons "
    "stay verbatim.",
)
ACTIVITY_NOTICE_FOLDER_WRITER = Message(
    "activity.notice.folder_writer",
    "The write access changed meanwhile. Check the folder again.",
    "Activity notices. Service outcomes, recovery notes and individual failure reasons "
    "stay verbatim.",
)
ACTIVITY_NOTICE_ORIGINAL = Message(
    "activity.notice.original",
    "The changed file went to the recovery folder; the original is in its place.",
    "Activity notices. Service outcomes, recovery notes and individual failure reasons "
    "stay verbatim.",
)
ACTIVITY_NOTICE_PICTURES_WRITER = Message(
    "activity.notice.pictures_writer",
    "The write access changed meanwhile. Review the pictures again.",
    "Activity notices. Service outcomes, recovery notes and individual failure reasons "
    "stay verbatim.",
)
ACTIVITY_NOTICE_SIDECAR_RECOVERED = Message(
    "activity.notice.sidecar_recovered",
    "The written sidecar was moved to the recovery folder.",
    "Activity notices. Service outcomes, recovery notes and individual failure reasons "
    "stay verbatim.",
)
ACTIVITY_NOTICE_UNREADABLE = Message(
    "activity.notice.unreadable",
    "The result of the Undo is not known",
    "Activity notices. Service outcomes, recovery notes and individual failure reasons "
    "stay verbatim.",
)
ACTIVITY_NOTICE_WRITER = Message(
    "activity.notice.writer",
    "The write access changed meanwhile. Review Undo again.",
    "Activity notices. Service outcomes, recovery notes and individual failure reasons "
    "stay verbatim.",
)
ACTIVITY_PICTURE_RECOVER = Message(
    "activity.picture.recover",
    "Move it to the recovery folder and restore any picture it replaced.",
    "Tool Undo. Keep the restore target and the unchanged files explicit.",
)
ACTIVITY_PICTURES_MOVE = Message(
    "activity.pictures.move",
    "Move to the recovery folder",
    "Matching album pictures only. Rejected pictures stay listed with the reasons supplied.",
)
ACTIVITY_PICTURES_RECEIPTS = Message(
    "activity.pictures.receipts",
    "The saved pictures could not be checked. Look in Activity.",
    "Matching album pictures only. Rejected pictures stay listed with the reasons supplied.",
)
ACTIVITY_PICTURES_SUMMARY = Message(
    "activity.pictures.summary",
    "Move {n} picture to the recovery folder. Leave all other files in place.",
    "Matching album pictures only. Rejected pictures stay listed with the reasons supplied.",
    plural="Move {n} pictures to the recovery folder. Leave all other files in place.",
    fields={"n": "number"},
)
ACTIVITY_RECYCLE_INFO = Message(
    "activity.recycle.info",
    "These files stay in the Windows Recycle Bin, including items removed before the "
    "recovery folder became the default. Right-click a file in the Recycle Bin and "
    "choose Restore to put it back.",
    "Activity actions. Undo restores a completed write. Revoke withdraws an unused approval.",
)
ACTIVITY_REPAIR_RECORD = Message(
    "activity.repair.record",
    "Record the Undo in Activity and read the file's facts again.",
    "The repaired file stays in managed recovery when its original is restored.",
)
ACTIVITY_REPAIR_RESTORE = Message(
    "activity.repair.restore",
    "Move the repaired file to the recovery folder and copy the original back, verified.",
    "The repaired file stays in managed recovery when its original is restored.",
)
ACTIVITY_REPAIR_REVERSIBILITY = Message(
    "activity.repair.reversibility",
    "The repaired file stays in the recovery folder.",
    "The repaired file stays in managed recovery when its original is restored.",
)
AUDIO_FRAMES_UNCHECKED = Message(
    "tools.audio.frames.unchecked",
    "Could not check {n} file.",
    "Some selected tracks could not be checked for incomplete frames.",
    plural="Could not check {n} files.",
    fields={"n": "number"},
)
AUDIO_FRAMES_INTACT = Message(
    "tools.audio.frames.intact",
    "No incomplete final frame found.",
    "Why a checked file stays out of a frame repair.",
)
LIBRARY_PLAYLISTS_BLOCKED = Message(
    "library.playlists.blocked",
    "{action} · {reason}",
    "Disabled playlist action in the track menu.",
    fields={"action": "text", "reason": "text"},
)
ACTIVITY_REPAIR_SUMMARY = Message(
    "activity.repair.summary",
    "The original file comes back from the recovery folder, byte for byte; the repaired "
    "file goes there in its place. Activity keeps both the repair and its Undo.",
    "The repaired file stays in managed recovery when its original is restored.",
)
ACTIVITY_RESOLVE_CHECKING = Message(
    "activity.resolve.checking",
    "Checking the interrupted changes…",
    "Journal recovery. Reconciliation updates the library inventory and leaves media untouched.",
)
ACTIVITY_RESOLVE_CURRENT = Message(
    "activity.resolve.current",
    "{n} interrupted change needs attention",
    "Recovery selection. These actions may record an existing outcome without writing media.",
    plural="{n} interrupted changes need attention",
    fields={"n": "number"},
)
ACTIVITY_RESOLVE_EMPTY = Message(
    "activity.resolve.empty",
    "No interrupted change needs attention.",
    "Journal recovery. Reconciliation updates the library inventory and leaves media untouched.",
)
ACTIVITY_RESOLVE_EXPLANATION = Message(
    "activity.resolve.explanation",
    "This list shows what still needs attention now, not every earlier warning. Some "
    "files may be written already, and only Library or Review still shows the old state. "
    "Nothing here writes a music file.",
    "Journal recovery. Reconciliation updates the library inventory and leaves media untouched.",
)
ACTIVITY_RESOLVE_INVENTORY_TIP = Message(
    "activity.resolve.inventory_tip",
    "Check a file that was written already, and show its new state in Library and "
    "Review. No music file is changed.",
    "Journal recovery. Reconciliation updates the library inventory and leaves media untouched.",
)
ACTIVITY_RESOLVE_NONE = Message(
    "activity.resolve.none",
    "No interrupted change needs attention. Earlier events stay in the other tabs.",
    "Recovery selection. These actions may record an existing outcome without writing media.",
)
ACTIVITY_RESOLVE_OPEN_NAME = Message(
    "activity.resolve.open_name",
    "Open the interrupted changes",
    "Journal recovery. Reconciliation updates the library inventory and leaves media untouched.",
)
ACTIVITY_RESOLVE_OPEN_TIP = Message(
    "activity.resolve.open_tip",
    "Show the changes that the warning at the start is about.",
    "Journal recovery. Reconciliation updates the library inventory and leaves media untouched.",
)
ACTIVITY_RESOLVE_OPENED = Message(
    "activity.resolve.opened",
    "Opened {matched} of {n} affected file · nothing is written before you approve it "
    "again in Review",
    "Recovery selection. These actions may record an existing outcome without writing media.",
    plural="Opened {matched} of {n} affected files · nothing is written before you approve them "
    "again in Review",
    fields={"matched": "number", "n": "number"},
)
ACTIVITY_RESOLVE_PROJECT = Message(
    "activity.resolve.project",
    "{count} to show in Library",
    "Recovery selection. These actions may record an existing outcome without writing media.",
    fields={"count": "number"},
)
ACTIVITY_RESOLVE_RECOVER = Message(
    "activity.resolve.recover",
    "{count} interrupted",
    "Recovery selection. These actions may record an existing outcome without writing media.",
    fields={"count": "number"},
)
ACTIVITY_RESOLVE_REVIEW_REQUIRED = Message(
    "activity.resolve.review_required",
    "The selected files need a new decision in Review. Activity never writes them again by itself.",
    "Recovery selection. These actions may record an existing outcome without writing media.",
)
ACTIVITY_RESOLVE_REVIEW_TIP = Message(
    "activity.resolve.review_tip",
    "Open the affected files in Review. Nothing is written before you approve it there.",
    "Journal recovery. Reconciliation updates the library inventory and leaves media untouched.",
)
ACTIVITY_RESOLVE_SELECT = Message(
    "activity.resolve.select",
    "Select one or more rows to see what can be done for each.",
    "Journal recovery. Reconciliation updates the library inventory and leaves media untouched.",
)
ACTIVITY_RESOLVE_SELECTED = Message(
    "activity.resolve.selected",
    "For {n} selected item, BeatNeat can check the file and bring Library and Review up "
    "to date, or close a change that never wrote the file. No music file is changed.",
    "Recovery selection. These actions may record an existing outcome without writing media.",
    plural="For {n} selected items, BeatNeat can check the files and bring Library and Review "
    "up to date, or close changes that never wrote a file. No music file is changed.",
    fields={"n": "number"},
)
ACTIVITY_ROW_JOURNAL = Message(
    "activity.row.journal",
    "Steps",
    "A row and its journal. The summary and control name include the same title.",
)
ACTIVITY_ROW_OPEN_ALL_TIP = Message(
    "activity.row.open_all_tip",
    "Open All journal entries in Activity at this kind.",
    "A row and its journal. The summary and control name include the same title.",
)
ACTIVITY_ROW_READ_ERROR = Message(
    "activity.row.read_error",
    "Steps: could not be read · open the row again",
    "A row and its journal. The summary and control name include the same title.",
)
ACTIVITY_ROW_READING = Message(
    "activity.row.reading",
    "Steps: reading…",
    "A row and its journal. The summary and control name include the same title.",
)
ACTIVITY_ROW_TIP = Message(
    "activity.row.tip",
    "Show the tracks and the steps of this change",
    "A row and its journal. The summary and control name include the same title.",
)
ACTIVITY_ROW_VERIFIED = Message(
    "activity.row.verified",
    "Steps: {n} verified step",
    "A row and its journal. The summary and control name include the same title.",
    plural="Steps: {n} verified steps",
    fields={"n": "number"},
)
ACTIVITY_SCAN_FOUND = Message(
    "activity.scan.found",
    "{n} file found so far",
    "Files seen by a scan that has not finished.",
    plural="{n} files found so far",
    fields={"n": "number"},
)
ACTIVITY_SIDECAR_RECORD = Message(
    "activity.sidecar.record",
    "Record the Undo in Activity.",
    "The separate confirmation for restoring a written sidecar.",
)
ACTIVITY_STATUS_NEEDS_ATTENTION = Message(
    "activity.status.needs_attention",
    "{n} needs attention",
    "Journal event counts. Report the number of currently displayed transaction events.",
    plural="{n} need attention",
    fields={"n": "number"},
)
ACTIVITY_STRIP_CANCEL_INTEGRITY = Message(
    "activity.strip.cancel_integrity",
    "Cancelling the integrity check after the current file...",
    "The bottom strip names the pending work and the next safe point for cancellation.",
)
ACTIVITY_BACKUP_TAGS = Message(
    "activity.undo.backup_tags",
    "Tags from the verified backup",
    "The file's tags after Undo.",
)
ACTIVITY_EDITED_TAGS = Message(
    "activity.undo.edited_tags",
    "Edited tags",
    "Tags before Undo when the journal has no individual values.",
)
ACTIVITY_RESULT_HELP = Message(
    "activity.strip.help",
    "Read the current job or result at the bottom of the window. Full Auto "
    "shows the counts above the songs. A failure stays above the strip until "
    "you dismiss it. Show in Activity opens that run. Undo asks for "
    "confirmation first. Ctrl+Shift+M goes to the message. Esc dismisses it.",
    "Help for completion messages in the desktop overview.",
)
ACTIVITY_STRIP_LAST = Message(
    "activity.strip.last",
    "Last activity {time} · {title}",
    "The job left the list without confirming an outcome.",
    fields={"time": "text", "title": "text"},
)
ACTIVITY_UNDO_RECORD = Message(
    "activity.undo.record",
    "Record the Undo in Activity, which keeps both.",
    "Activity Undo confirmations. Keep a change distinct from cancelling the dialog.",
)
ACTIVITY_UNDO_REVERSIBILITY = Message(
    "activity.undo.reversibility",
    "The Undo stays in Activity too; the files' backups stay until backup cleanup.",
    "Activity Undo confirmations. Keep a change distinct from cancelling the dialog.",
)
ACTIVITY_WRITE_FOLDER_ART = Message(
    "activity.write.folder_art",
    "Folder posters · kept in the recovery folder",
    "Verified writes. The change and its source are kept distinct from later Undo.",
)
ACTIVITY_WRITE_RECOVERABLE = Message(
    "activity.write.recoverable",
    "moved to the Recycle Bin or the recovery folder",
    "Verified writes. The change and its source are kept distinct from later Undo.",
)
ACTIVITY_WRITE_RECOVERED = Message(
    "activity.write.recovered",
    "restored from the recovery folder",
    "Verified writes. The change and its source are kept distinct from later Undo.",
)
ACTIVITY_WRITE_REMOVAL = Message(
    "activity.write.removal",
    "to the Recycle Bin or the recovery folder",
    "Verified writes. The change and its source are kept distinct from later Undo.",
)
ANALYTICS_GROWTH = Message(
    "analytics.tab.growth",
    "Growth and storage",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
)
ANALYTICS_QUALITY = Message(
    "analytics.group.quality",
    "Quality",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
)
ANALYTICS_SERVICES = Message(
    "analytics.group.services",
    "Changes and services",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
)
ANALYTICS_PAGES = Message(
    "analytics.pages",
    "Pages of {group}",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
    fields={"group": "text"},
)
ANALYTICS_SHORT_CAPTION = Message(
    "analytics.caption.short",
    "Every chart opens its tracks in Library. Nothing here changes files.",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
)
ANALYTICS_TOUR = Message(
    "analytics.tour",
    "Choose a tab, then a page below it. The count beside the filters shows how many tracks match.",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
)
ANALYTICS_HELP = Message(
    "analytics.help",
    "Choose one of five tabs. Collection starts with Growth and storage. Quality has Health "
    "and Accuracy. Genre explorer sits beside Quality. Changes and services has Changes, "
    "Plex and Providers. Each tab remembers your last page until you close the window. "
    "Whole library marks figures that ignore the filters. Accuracy pauses the filters.",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
)
ANALYTICS_ACCURACY_PATH = Message(
    "analytics.accuracy.path",
    "The server runs reports in the background. You can pause, continue or cancel them. Find "
    "them in Analytics > Quality > Accuracy. Choose Run report now for a new one.",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
)
ANALYTICS_READ_PAGE = Message(
    "analytics.reading.page",
    "Reading {page}…",
    "Analytics. Navigation, help or reading status. Keep page names consistent.",
    fields={"page": "text"},
)
ANALYTICS_WHOLE_LIBRARY = Message(
    "analytics.whole_library",
    "Whole library",
    "Analytics. Under a chart or number unaffected by the chosen filters.",
)
ANALYTICS_FILTERED_TRACKS = Message(
    "analytics.filtered_tracks",
    "{n} track",
    "Analytics. How many tracks match the filters, including tracks with several genres.",
    plural="{n} tracks",
    fields={"n": "number"},
)
ANALYTICS_ACCURACY_SCOPE = Message(
    "analytics.accuracy_scope",
    "Filters are off because Accuracy measures your decisions in Review.",
    "Analytics. Why the filters are unavailable on Accuracy.",
)
ANALYTICS_FILTER_HELP = Message(
    "analytics.filter_help",
    "Choose Folders, Genres or Years above the tabs. The count beside them tells you how many "
    "tracks match. A track with two chosen genres counts once. Clear filters shows everything "
    "again.",
    "Analytics. How to use filters in Help.",
)
ANALYTICS_READ_HELP = Message(
    "analytics.read_help",
    "Each page reads its figures in the background. When you change filters, the previous "
    "figures disappear until the new ones are ready.",
    "Analytics. Reading figures in Help.",
)
ANALYTICS_COPY_COVERAGE = Message(
    "analytics.copy_coverage",
    "Only {done} of {total} tracks have a fingerprint. Other copies may be missing here.",
    "Analytics, duplicate figures when some tracks have no fingerprint.",
    fields={"done": "number", "total": "number"},
)
ANALYTICS_NOTE_DAY = Message(
    "analytics.note.day",
    "One point a day, from the statistics BeatNeat saves each day.",
    "Analytics. Read a chart, select marks or show their tracks. Leave user data intact.",
)
ANALYTICS_NOTE_HISTORY = Message(
    "analytics.note.history",
    "Not enough history yet. BeatNeat saves statistics each day, so this chart fills in "
    "as the days pass.",
    "Analytics. Read a chart, select marks or show their tracks. Leave user data intact.",
)
ANALYTICS_NOTE_MONTHS = Message(
    "analytics.note.months",
    "The last 12 months, from BeatNeat's record of its changes.",
    "Analytics. Read a chart, select marks or show their tracks. Leave user data intact.",
)
ANALYTICS_NOTE_PLEX_REPAIRS = Message(
    "analytics.note.plex_repairs",
    "Repairs BeatNeat made in Plex.",
    "Analytics. Read a chart, select marks or show their tracks. Leave user data intact.",
)
ANALYTICS_NOTE_PLEX_REPORT = Message(
    "analytics.note.plex_report",
    "BeatNeat's windows have no list of these repairs yet. A program that uses the "
    "automation interface can read them.",
    "Analytics. Read a chart, select marks or show their tracks. Leave user data intact.",
)
ANALYTICS_NOTE_REMOVED_SIZE = Message(
    "analytics.note.removed_size",
    "From the removals that recorded the file's size.",
    "Analytics. Read a chart, select marks or show their tracks. Leave user data intact.",
)
CHANGED_NO_UNDO = Message(
    "changed_files.no_undo",
    "This decision has no Undo. It was made before BeatNeat kept the earlier record.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_ACTION = Message(
    "changed_files.undo_action",
    "Bring back",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_ALREADY = Message(
    "changed_files.undo_already",
    "This decision was already undone.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_DETAIL = Message(
    "changed_files.undo_detail",
    "Each file shows the result it had before. BeatNeat then compares with the earlier "
    "record again. Your music stays untouched.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_DONE = Message(
    "changed_files.undo_done",
    "The earlier record of {n} file is back.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
    plural="The earlier records of {n} files are back.",
    fields={"n": "number"},
)
CHANGED_UNDO_GONE = Message(
    "changed_files.undo_gone",
    "No longer in the Library.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_JOB = Message(
    "changed_files.undo_job",
    "Bringing earlier records back",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_LATEST = Message(
    "changed_files.undo_latest",
    "Undo the latest decision…",
    "Files that changed by themselves. The decision is the latest choice to use present "
    "files from now on. Undo brings the earlier records back.",
)
CHANGED_UNDO_LATEST_TIP = Message(
    "changed_files.undo_latest_tip",
    "{n} file was accepted on {when}. Undo brings its earlier record back.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
    plural="{n} files were accepted on {when}. Undo brings their earlier records back.",
    fields={"n": "number", "when": "text"},
)
CHANGED_UNDO_NEWER = Message(
    "changed_files.undo_newer",
    "A later check or decision has a newer result.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_NOTE = Message(
    "changed_files.undo_note",
    "Undo brings the earlier record back while the file stays as it is now. Your music "
    "stays untouched.",
    "Files that changed by themselves. Said in each question before a saved record is replaced.",
)
CHANGED_UNDO_NOTHING = Message(
    "changed_files.undo_nothing",
    "Nothing can be undone now.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_QUESTION = Message(
    "changed_files.undo_question",
    "Bring back the earlier record of {n} file?",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
    plural="Bring back the earlier records of {n} files?",
    fields={"n": "number"},
)
CHANGED_UNDO_SAVED = Message(
    "changed_files.undo_saved",
    "Saved again after the decision.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
CHANGED_UNDO_STAYS = Message(
    "changed_files.undo_stays",
    "{n} file keeps its record: {reason}",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
    plural="{n} files keep their records: {reason}",
    fields={"n": "number", "reason": "text"},
)
CHANGED_UNDO_UNREADABLE = Message(
    "changed_files.undo_unreadable",
    "The file can't be read now.",
    "Files that changed by themselves. Undo brings the earlier record of a file back. It "
    "never changes music.",
)
DECODE_NEW_CHECK = Message(
    "decode.new_check",
    "The write access changed meanwhile. Start a new check.",
    "Tools. Checking only reads files. Replacing from backup is a separate action with "
    "confirmation.",
)
DECODE_WRITER_CHANGED = Message(
    "decode.writer_changed",
    "The write access changed meanwhile. Reopen Full decode check.",
    "Tools. Checking only reads files. Replacing from backup is a separate action with "
    "confirmation.",
)
DUP_ACTIONS_HISTORY = Message(
    "duplicates.actions.history",
    "Open Activity to review the run.",
    "Duplicates. File counts describe the confirmed action. Keep reported errors and data intact.",
)
DUP_ACTIONS_MOVED = Message(
    "duplicates.actions.moved",
    "Moved to the Recycle Bin or the recovery folder.",
    "Duplicates. File counts describe the confirmed action. Keep reported errors and data intact.",
)
DUP_CONFIRM_FALLBACK = Message(
    "duplicates.confirm.fallback",
    "Moves files where you can get them back",
    "Duplicates removal confirmation. Keep paths, playlist names and tags unchanged. "
    "Trash needs manual restoration.",
)
DUP_INTEGRITY_PASS = Message(
    "duplicates.integrity.pass",
    "passes the integrity check",
    "Duplicates. Explain an observed ranking criterion while preserving measured values.",
)
DUP_MAINT_RESTORE = Message(
    "duplicates.maint.restore",
    "Put the affected playlist entries back as they were before this repair.",
    "Duplicates. Playlist repairs affect playlist entries in Plex. File contents stay unchanged.",
)
DUP_PLAYLIST_EFFECTS = Message(
    "duplicates.playlist.effects",
    "When the copy you keep is not in a playlist yet, it takes the place of the removed "
    "one. When it is there already, only the entry of the removed copy goes. No song is "
    "in a playlist twice after that. Smart playlists and music files are not changed. "
    "Undo takes the added entries out and puts the old ones back, as long as Plex still "
    "has them.",
    "Playlist repair in Duplicates. Preserve titles, paths and the effect of each "
    "confirmed change.",
)
DUP_PLAYLIST_RECORD = Message(
    "duplicates.playlist.record",
    "Record the repair in Activity, so it can be undone.",
    "Playlist repair in Duplicates. Preserve titles, paths and the effect of each "
    "confirmed change.",
)
DUP_RESTORE_FROM = Message(
    "duplicates.restore.from",
    "{trash} or the recovery folder",
    "Duplicates. Undo restores verified copies without overwriting files. Trash is the "
    "system location.",
    fields={"trash": "text"},
)
DUP_RESTORE_PLEX = Message(
    "duplicates.restore.plex",
    "{n} song still waits for Plex.",
    "After an Undo that restored songs from the recovery folder. Plex lists them again once it "
    "has read their folders.",
    plural="{n} songs still wait for Plex.",
    fields={"n": "number"},
)
DUP_RESTORE_PLEX_FOLLOW = Message(
    "duplicates.restore.plex_follow",
    "{n} song still waits for Plex. Its stars, plays and playlist places follow by themselves; "
    "Activity says when.",
    "After an Undo that restored songs from the recovery folder. Plex lists them again once it "
    "has read their folders.",
    plural="{n} songs still wait for Plex. Their stars, plays and playlist places follow by "
    "themselves; Activity says when.",
    fields={"n": "number"},
)
DUP_RESTORE_PLEX_WAIT = Message(
    "duplicates.restore.plex_wait",
    "Playlist changes paused. Retry the interrupted song first. Open Playlists to bring back "
    "the saved list or leave it as it is.",
    "Plex playlist, retry the interrupted change first.",
)
DUP_RESTORE_PLEX_VERIFIED = Message(
    "duplicates.restore.plex_verified",
    "Verified the saved place in Plex.",
    "Plex playlist, saved place checked.",
)
DUP_RESTORE_PLEX_FOUND = Message(
    "duplicates.restore.plex_found",
    "Plex shows the restored song with its rating, plays and tags.",
    "Plex already has the restored information.",
)
DUP_RESTORE_PLEX_PATHS = Message(
    "duplicates.restore.plex_paths",
    "Some paths were ambiguous. Check that Plex lists one item per exact file path and "
    "scan the folder again.",
    "After a restore, more than one song may match.",
)
DUP_RESTORE_PLEX_RESCAN = Message(
    "duplicates.restore.plex_rescan",
    "Check the songs and their play history in Plex and scan the folder again.",
    "After a restore, verify play history.",
)
DUP_RESTORE_PLEX_INCOMPLETE = Message(
    "duplicates.restore.plex_incomplete",
    "BeatNeat could not confirm all stars, plays and tags of {songs}. Check the songs in "
    "Plex before making further changes.",
    "The count includes the word for songs.",
    fields={"songs": "text"},
)
DUP_RESTORE_PLEX_PLACE = Message(
    "duplicates.restore.plex_place",
    "BeatNeat could not confirm the song's place in the Plex playlist.",
    "Activity, while checking a playlist change or when its order cannot be verified.",
)
DUP_RESTORE_PLEX_CHECK = Message(
    "duplicates.restore.plex_check",
    "BeatNeat still needs to check what Plex received.",
    "Activity, when a transfer may have stopped before it was checked.",
)
DUP_RESTORE_PLEX_PARTIAL = Message(
    "duplicates.restore.plex_partial",
    "BeatNeat could not confirm all the restored stars, plays and tags in Plex.",
    "Activity, when a transfer was interrupted or only part of it could be checked.",
)
DUP_RESTORE_PLEX_PLAYS = Message(
    "duplicates.restore.plex_plays",
    "Some plays are still missing in Plex. The original count is saved in BeatNeat.",
    "Activity, after restoring only part of a song's play count.",
)
DUP_RESTORE_PLEX_CHANGED = Message(
    "duplicates.restore.plex_changed",
    "A file no longer matches the restored song. BeatNeat left its Plex stars, plays "
    "and tags alone.",
    "Activity, when a different file may now be in the restored song's place.",
)
DUP_RESTORE_PLEX_NOT_ALL = Message(
    "duplicates.restore.plex_not_all",
    "Plex did not take all stars, plays and tags of {n} song. Activity says why.",
    "After an Undo that restored songs from the recovery folder. Plex lists them again once it "
    "has read their folders.",
    plural="Plex did not take all stars, plays and tags of {n} songs. Activity says why.",
    fields={"n": "number"},
)
DUP_RESTORE_PLEX_OWN = Message(
    "duplicates.restore.plex_own",
    "Plex shows {n} song again with its stars and plays.",
    "After an Undo that restored songs from the recovery folder. Plex lists them again once it "
    "has read their folders.",
    plural="Plex shows the {n} songs again with their stars and plays.",
    fields={"n": "number"},
)
DUP_RESTORE_PLEX_SHOWN = Message(
    "duplicates.restore.plex_shown",
    "Plex shows {n} song again.",
    "After an Undo that restored songs from the recovery folder. Plex lists them again once it "
    "has read their folders.",
    plural="Plex shows the {n} songs again.",
    fields={"n": "number"},
)
DUP_RESTORE_PLEX_STEP = Message(
    "duplicates.restore.plex_step",
    "Give the songs their own stars, plays and playlist places again once Plex shows them.",
    "A step in the question before an Undo that restores songs from the recovery folder.",
)
DUP_SWAP_VERIFY = Message(
    "duplicates.swap.verify",
    "Restore each better copy from the recovery folder, or copy it from your backup, and "
    "check that it is the same file.",
    "Past removals confirmation. Swapping may restore a backup original with its older tags.",
)
EFFECT_CHECK = Message(
    "effect.check",
    "Check the folders and songs again and save the ratings and plays.",
    "Tools. A library change leaves music files alone. Keep product names and values.",
)
FULL_AUTO_CHECK_RESULTS = Message(
    "full_auto.check_results",
    "Check the results in Library. Some tracks may still need Review.",
    "Full Auto, when a run leaves work outstanding.",
)
FULL_AUTO_FINISHED = Message(
    "full_auto.finished",
    "Full Auto finished",
    "Full Auto, a batch may have written covers even if no tag changes were applied.",
)
FULL_AUTO_NO_APPLY = Message(
    "full_auto.no_apply",
    "No changes applied",
    "Full Auto, no writes reported.",
)
FULL_AUTO_SEE_TRACKS = Message(
    "full_auto.see_tracks",
    "See the results for each track in Library.",
    "Full Auto, when no tag changes were applied.",
)
HELP_SETTINGS_OVERVIEW = Message(
    "help.settings.overview",
    "Search for a setting, choose a group or open Advanced for more options.",
    "Opening advice in the Settings help card.",
)
HELP_SETTINGS_SHORT = Message(
    "help.settings.short",
    "Find a setting and save changes.",
    "Settings link in Help.",
)
HOME_ACTIVITY_TIP = Message(
    "home.activity_tip",
    "Open Activity: one row per thing you did, with Undo and every step.",
    "Home recent activity.",
)
HOME_INTEGRITY = Message(
    "home.integrity",
    "today's integrity check may judge them differently",
    "Home decision stages and queues.",
)
HOME_INVENTORY = Message(
    "home.inventory",
    "Read the files in the chosen folders.",
    "Suggested next step on Home.",
)
HOME_JOURNAL_ERROR = Message(
    "home.journal_error",
    "Could not read what was done so far",
    "Home library figures.",
)
HOME_LATEST = Message(
    "home.latest",
    "The formats above are from the latest saved statistics.",
    "Home library charts, snapshots and table.",
)
HOME_LATEST_SNAPSHOT = Message(
    "home.latest_snapshot",
    "Latest statistics",
    "Home library charts, snapshots and table.",
)
HOME_MANAGED = Message(
    "home.managed",
    "to the recovery folder",
    "Home recent activity filters and change rows.",
)
HOME_NO_SNAPSHOT = Message(
    "home.no_snapshot",
    "Library health appears after BeatNeat has saved its first statistics. It does that "
    "the first time each day it can write to the library.",
    "Home library charts, snapshots and table.",
)
HOME_OLD_SNAPSHOT = Message(
    "home.old_snapshot",
    "since the oldest statistics",
    "Home library figures.",
)
HOME_OPEN_SCAN = Message(
    "home.open_scan",
    "Open Library",
    "The button opens Library, where Scan now starts reading music.",
)
HOME_OTHER_CHECKS = Message(
    "home.other_checks",
    "Other checks",
    "Heading over mixed healthy and unfinished library checks.",
)
HOME_READ_ONLY_DETAIL = Message(
    "home.read_only_detail",
    "This window can only read, because another window or the background server is writing.",
    "Home configuration status and actions.",
)
HOME_READONLY_WHY = Message(
    "home.readonly_why",
    "This window can only read, because another window or the background server is "
    "writing. It can't save decisions or apply changes.",
    "Home configuration status and actions.",
)
HOME_RECOVERABLE = Message(
    "home.recoverable",
    "moved to the Recycle Bin or the recovery folder",
    "Home recent activity filters and change rows.",
)
HOME_RUN_TIP = Message(
    "home.run_tip",
    "Open Activity at this run: its items and its steps.",
    "Home running jobs and schedule.",
)
HOME_SNAPSHOT = Message(
    "home.snapshot",
    "Statistics",
    "Home library figures.",
)
HOME_SNAPSHOT_MISSING = Message(
    "home.snapshot_missing",
    "No statistics",
    "Home library figures.",
)
HOME_SNAPSHOT_TAKEN = Message(
    "home.snapshot_taken",
    "Statistics from {when}",
    "Home library charts, snapshots and table.",
    fields={"when": "text"},
)
HOME_SOURCE = Message(
    "home.source",
    "The formats above are from the statistics saved {when}.",
    "Home library charts, snapshots and table.",
    fields={"when": "text"},
)
HOME_UPDATING_TOTALS = Message(
    "home.updating_totals",
    "Updating library totals…",
    "Home while new figures replace the previous counts.",
)
HOME_VIEW_CHANGE = Message(
    "home.view_change",
    "Open Activity at this change: its tracks and its steps.",
    "Home recent activity filters and change rows.",
)
HOME_WAITING_SNAPSHOT = Message(
    "home.waiting_snapshot",
    "Waiting for statistics",
    "Home library figures.",
)
ACTIVITY_INBOX_FOLDER = Message(
    "activity.inbox_folder",
    "Inbox folder",
    "Activity. Source of a change made with this folder's permission.",
)
INTAKE_STATUS = Message("intake.status", "Inbox status", "Inbox, saved comparisons.")
INTAKE_FAILED = Message(
    "intake.failed",
    "Could not read the Inbox. {reason}",
    "Inbox, saved comparisons.",
    fields={"reason": "text"},
)
INTAKE_EMPTY = Message(
    "intake.empty",
    "No intake results yet",
    "Review inbox with no saved comparisons. A folder may still contain songs.",
)
INTAKE_SCHEDULE = Message(
    "intake.schedule",
    "Choose intake folders in Settings. The background server checks them on schedule. "
    "Refresh shows saved results only.",
    "The desktop reads the server's results and does not start a check.",
)
JOINALBUM_CHANGED = Message(
    "joinalbum.changed",
    "The renamed file changed before BeatNeat recorded it.",
    "The file no longer matched the rename when recording the receipt.",
)
JOINALBUM_RESTORED = Message(
    "joinalbum.restored",
    "The rename failed, and the files moved so far are back in their places. The renamed "
    "file changed before BeatNeat recorded it.",
    "The rename failed and all completed moves were restored before this warning.",
)
LIBRARY_ALBUM_JOURNAL_FAILED = Message(
    "library.album_journal_failed",
    "The cover changes could not be read; Check cover stays empty for now",
    "Library, Albums. Describe album evidence and available actions. Keep reasons, "
    "limits and user tags separate.",
)
LIBRARY_ALBUM_JOURNALS = Message(
    "library.album_journals",
    "Reading the cover changes…",
    "Library, Albums. Describe album evidence and available actions. Keep reasons, "
    "limits and user tags separate.",
)
LIBRARY_ALBUM_JOURNALS_READING = Message(
    "library.album_journals_reading",
    " · the cover changes are being read",
    "Library, Albums. Describe album evidence and available actions. Keep reasons, "
    "limits and user tags separate.",
)
LIBRARY_APPLIED_STAGE = Message(
    "library.applied_stage",
    "Applied files are at the top. Activity has their Undo.",
    "Library track view, drill-down chips and status. User paths, genre tags, export "
    "settings and stage identifiers never change.",
)
LIBRARY_AUDIT_COUNT = Message(
    "library.audit_count",
    "{count} file selected · Check audio integrity only reads it.",
    "Library action state or accessible name. The count comes from the current selection.",
    plural="{count} files selected · Check audio integrity only reads them.",
    fields={"count": "text"},
)
LIBRARY_AUDIT_NAME = Message(
    "library.audit_name",
    "Check the audio integrity of the selected files",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_AUDIT_OLD = Message(
    "library.audit_old",
    "an older version of the check said: {summary}",
    "Library action state or accessible name. The count comes from the current selection.",
    fields={"summary": "text"},
)
LIBRARY_AUDIT_TIP = Message(
    "library.audit_tip",
    "Checks parts of each selected file for damage. Nothing is changed or uploaded.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_AUTO_ENABLED = Message(
    "library.auto_enabled",
    "For the selected tracks, BeatNeat chooses the best cover, approves the best "
    "proposals and writes the changes, with a backup of each file and Undo in Activity. "
    "Process to approval can run beside it with other songs.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_AUTO_SELECT = Message(
    "library.auto_select",
    "Select one or more tracks in Library to run Full Auto Process.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_CUSTOM_WRITER = Message(
    "library.custom_writer",
    "BeatNeat can't write to the library now, so it can't collect custom tags.",
    "Library track view, drill-down chips and status. User paths, genre tags, export "
    "settings and stage identifiers never change.",
)
LIBRARY_DAMAGE_GUIDANCE = Message(
    "library.damage_guidance",
    "Replace this file with a good copy (from the original CD, a purchase, a download of "
    "the audio itself or a backup), then scan and check it again. BeatNeat doesn't write "
    "to a damaged file automatically: Full Auto refuses it, and Approve All and "
    "approvals of several rows skip it.",
    "Advice for a damaged source. No automatic repair is implied.",
)
_DELETE_QUESTION = "Library, Delete: the question before files are moved."
_DELETE_LINE = "Library, Delete: status line."
DELETE_BUSY = Message("library.delete.busy", "Another Delete is still running.", _DELETE_LINE)
DELETE_CANCELLED = Message(
    "library.delete.cancelled",
    "Delete was cancelled. The files stay where they are.",
    _DELETE_LINE,
)
DELETE_CHECKING = Message(
    "library.delete.checking",
    "Checking {n} file before Delete…",
    _DELETE_LINE,
    plural="Checking {n} files before Delete…",
    fields={"n": "number"},
)
DELETE_COMPANION_STAYS = Message(
    "library.delete.companion_stays",
    "Stays in place. {reason}",
    "Library, Delete: a lyrics or cue file that is not moved with its song, and why.",
    fields={"reason": "text"},
)
DELETE_FINISHED = Message(
    "library.delete.finished",
    "Delete finished · {moved} moved · {failed} failed",
    _DELETE_LINE,
    fields={"moved": "number", "failed": "number"},
)
DELETE_PLAYLIST_STAYS = Message(
    "library.delete.playlist_stays",
    "If it still names a removed song, take that line out in the program that saved it.",
    "After Delete or a removal in Duplicates, behind the playlists that stay as they are: another "
    "program saved them while the song left its folder.",
)
DELETE_LEFT_UNCHECKED = Message(
    "library.delete.left_unchecked",
    "Delete is still paused. The files left could not be checked. Continue checks them again.",
    _DELETE_LINE,
)
DELETE_MOVING = Message(
    "library.delete.moving",
    "Moving {n} file…",
    _DELETE_LINE,
    plural="Moving {n} files…",
    fields={"n": "number"},
)
DELETE_NOT_STARTED = Message(
    "library.delete.not_started", "Delete could not start. No file was moved.", _DELETE_LINE
)
DELETE_PAUSED = Message(
    "library.delete.paused",
    "Delete paused · {moved} moved · {left} left · Continue moves them",
    _DELETE_LINE,
    fields={"moved": "number", "left": "number"},
)
DELETE_STILL_PAUSED = Message(
    "library.delete.still_paused",
    "Delete is still paused. No more files were moved.",
    _DELETE_LINE,
)
DELETE_STOPPED = Message(
    "library.delete.stopped",
    "Delete was cancelled · {moved} moved · {left} not moved",
    _DELETE_LINE,
    fields={"moved": "number", "left": "number"},
)
DELETE_SUMMARY = Message(
    "library.delete.summary",
    "{n} file ({size}) moves out of its folder and leaves the Library. The list below "
    "shows where it goes.",
    _DELETE_QUESTION,
    plural="{n} files ({size}) move out of their folders and leave the Library. The list below "
    "shows where they go.",
    fields={"n": "number", "size": "text"},
)
DELETE_TITLE = Message(
    "library.delete.title",
    "Remove {n} file",
    "Library, Delete: title and button of the question.",
    plural="Remove {n} files",
    fields={"n": "number"},
)
DELETE_TOO_MANY = Message(
    "library.delete.too_many",
    "Delete takes at most 256 files at a time. Select fewer files.",
    "Library, Delete: notice when too many files are selected.",
)
DELETE_UNDO_BIN = Message(
    "library.delete.undo_bin",
    "Files in the Windows Recycle Bin can only be restored there. Undo does not bring them back.",
    _DELETE_QUESTION,
)
DELETE_UNDO_RECOVERY = Message(
    "library.delete.undo_recovery",
    "Undo in Activity brings the files back from the recovery folder.",
    _DELETE_QUESTION,
)
LIBRARY_DURATION_TIP = Message(
    "library.duration_tip",
    "Give each selected MP3 whose header shows players a wrong playing time a correct "
    "header. The sound stays the same, and BeatNeat checks that. The original goes to "
    "the recovery folder, and Undo is in Activity.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_FILTER_DAMAGE = Message(
    "library.filter_damage",
    "Files whose damage a tag write can't fix: an MP4 that was cut off, no MPEG audio, "
    "or an unreadable bit rate or length. BeatNeat never writes them automatically.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_FILTER_OLD = Message(
    "library.filter_old",
    "Files that an older version of the integrity check looked at. Today's check judges "
    "some files differently, so check them again (Home > Check again, or Tools > Audio "
    "files > Integrity check).",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_FILTER_REPAIR = Message(
    "library.filter_repair",
    "MP3 files whose only fault is a cut-off last frame. Repair truncated frames fixes that.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_FIX_DURATION = Message(
    "library.fix_duration",
    "{label} · Repair duration header (or Full Auto, as set in Backups and recovery) "
    "rewrites the header; the audio does not change.",
    "Library inventory tooltip. Keep supplied diagnostics, format and fingerprint ID exact.",
    fields={"label": "text"},
)
LIBRARY_FIX_FRAMES = Message(
    "library.fix_frames",
    "{label} · Repair Frames (or Full Auto, as set in Backups and recovery) trims the "
    "cut-short last frame.",
    "Library inventory tooltip. Keep supplied diagnostics, format and fingerprint ID exact.",
    fields={"label": "text"},
)
LIBRARY_FRAMES_TIP = Message(
    "library.frames_tip",
    "Remove the incomplete last piece (at most 26 ms, which no player can play) of the "
    "selected MP3 files that need it. The rest of the sound and the tags stay exactly "
    "the same. You can undo it in Activity.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_INTEGRITY_HINT = Message(
    "library.integrity_hint",
    "A scan doesn't look for damage. Check audio integrity does, for the selected files. "
    "A later change of a file clears its result.",
    "Library inventory, column or value. The English header remains the saved layout key.",
)
LIBRARY_INTEGRITY_NOTE = Message(
    "library.integrity_note",
    "Integrity check · select the files to check. The check only reads.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_INTEGRITY_NOTE_TIP = Message(
    "library.integrity_note_tip",
    "A scan lists files and reads tags. Check audio integrity looks for damage, wrong "
    "lengths and poor quality.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_INTEGRITY_SELECT = Message(
    "library.integrity_select",
    "A scan doesn't look for damage. Select files, then choose Check audio integrity.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_INTEGRITY_STATUS = Message(
    "library.integrity_status",
    "Status of the integrity check",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_LATEST_AUDIT = Message(
    "library.latest_audit",
    "Check audio integrity checks it with today's version.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_NO_AUDIT = Message(
    "library.no_audit",
    "This file was never checked for damage.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_NOT_AUDITED = Message(
    "library.not_audited",
    "Not checked · select this row and choose Check audio integrity.",
    "Library, saved facts about audio, identification and cover states.",
)
LIBRARY_OLD_GUIDANCE = Message(
    "library.old_guidance",
    "An older version of the integrity check looked at this file, and today's check "
    "judges some files differently. Check it again: Home > Check again, Tools > Audio "
    "files > Integrity check, or select it in Library and choose Check audio integrity. "
    "The check changes nothing in the file.",
    "Why an older integrity verdict is no longer used.",
)
LIBRARY_OLD_RESULTS = Message(
    "library.old_results",
    "The older check said:",
    "Library, saved facts about audio, identification and cover states.",
)
LIBRARY_OUTSIDE_TIP = Message(
    "library.outside_tip",
    "A later scan found a change that BeatNeat didn't make.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_PAGE_LIMIT = Message(
    "library.page_limit",
    "The check reached its limit of results. Narrow it to see more.",
    "Navigation of a paged list. The page size is a number of rows.",
)
PASTE_LIST_WRITER = Message(
    "library.paste_list.writer",
    "The write access changed meanwhile. Preview again.",
    "Library, Paste a track list: tag the selected songs of one album from a pasted "
    "list. Each line is paired with one song; nothing changes before the write "
    "confirmation.",
)
LIBRARY_PLEX_SELECT = Message(
    "library.plex_select",
    "Select tracks in Library to sync with Plex.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_PLEX_SELECTION = Message(
    "library.plex_selection",
    "Compare the selected tracks with Plex, update what differs there and check it. No "
    "music file changes.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_PROCESS_SELECTION = Message(
    "library.process_selection",
    "Process {count} selected track up to approval in Review",
    "Library action state or accessible name. The count comes from the current selection.",
    plural="Process {count} selected tracks up to approval in Review",
    fields={"count": "text"},
)
LIBRARY_PROCESS_TIP = Message(
    "library.process_tip",
    "Check, fingerprint, identify and research the selected tracks, with deep research "
    "where it helps. No music file is changed.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
LIBRARY_QUEUE_PROCESS_TIP = Message(
    "library.queue_process_tip",
    "Do the same for these other tracks when the running batch is done. A Full Auto "
    "batch with other tracks may run beside it.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_RENAME_APPLY = Message(
    "library.rename_apply",
    "The files selected in Apply are renamed, not those selected in Library.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_IDENTIFY_WAIT = Message(
    "library.identify_wait",
    "Wait for the Library file count, then try again",
    "Identify, the file count is already running.",
)
LIBRARY_IDENTIFY_STOPPED = Message(
    "library.identify_stopped",
    "Stopped while counting Library files",
    "Identify stopped before the scope was ready.",
)
LIBRARY_IDENTIFY_EMPTY = Message(
    "library.identify_empty",
    "No inventoried audio files in this scope",
    "Identify, empty inventory for the chosen scope.",
)
LIBRARY_IDENTIFY_COUNTING = Message(
    "library.identify_counting",
    "Counting Library files for Identify…",
    "Library, progress before Identify starts.",
)
LIBRARY_IDENTIFY_RETRY = Message(
    "library.identify_retry",
    "{detail} · Check the Library scope and retry Identify",
    "Identify could not prepare the selected scope.",
    fields={"detail": "text"},
)
LIBRARY_RENAME_CHOOSE = Message(
    "library.rename_choose",
    "Select files in Apply. If none is selected there, the tracks selected in Library are used.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
WHOLE_COVER_CONTROLS = Message(
    "library.albums.main_cover.controls",
    "You can't pause or cancel this cover write here. The preview says which covers you can undo.",
    "Albums, main cover write controls.",
)
WHOLE_OVERSIZED_ALBUM = Message(
    "library.rename_whole.oversized",
    "This album stays together. To rename it in parts, select up to 256 songs at a time "
    "in Library and choose Rename.",
    "Why Rename whole albums leaves a large album in place.",
)
LIBRARY_RENAME_LIMIT = Message(
    "library.rename_limit",
    "One rename takes up to 256 files.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_RENAME_PREVIEW = Message(
    "library.rename_preview",
    "{precedence} Preview the new names from the saved naming format, then confirm. Only "
    "the names change, and Undo puts them back.",
    "Library action state or accessible name. The count comes from the current selection.",
    fields={"precedence": "text"},
)
LIBRARY_RENAME_SCOPE = Message(
    "library.rename_scope",
    "Nothing is selected in Apply, so the tracks selected in Library are renamed.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_RENAME_TIP = Message(
    "library.rename_tip",
    "Preview the new names from the saved naming format, then confirm. Only the names "
    "change, and Undo puts them back.",
    "Track context menu. Commands keep their original IDs, permissions and shortcuts.",
)
LIBRARY_REPEAT_AUDIT = Message(
    "library.repeat_audit",
    "Check audio integrity checks the file as it is now.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_RESCAN_PROCESS_TIP = Message(
    "library.rescan_process_tip",
    "Scan the chosen folders again, then check, fingerprint, identify and research every "
    "track, with deep research where it helps.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_RUN_AUDIT = Message(
    "library.run_audit",
    "Choose Check audio integrity to check it.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_SCAN_ACCESS = Message(
    "library.scan.access",
    "scan the music folders",
    "Action needing access to save the scan results.",
)
LIBRARY_SCAN_CLOSING = Message(
    "library.scan.closing",
    "Pause the scan before closing. Continue it in Activity.",
    "Closing a window while the scan is running.",
)
LIBRARY_SCAN_COUNTING = Message(
    "library.scan.counting",
    "Counting files…",
    "First scan. The total is not yet known.",
)
LIBRARY_SCAN_EMPTY = Message(
    "library.scan.empty",
    "No music files found. Check the folders and drives, then scan again.",
    "No files were read. A folder may be unavailable.",
)
LIBRARY_SCAN_SEEN = Message(
    "library.scan.seen",
    "{n} file read so far",
    "Progress without a known total.",
    plural="{n} files read so far",
    fields={"n": "number"},
)
LIBRARY_SCAN_UNAVAILABLE = Message(
    "library.scan.unavailable",
    "A folder was unavailable. Check the drive and folder, then scan again.",
    "A selected music folder could not be reached, even if other folders were scanned.",
)
LIBRARY_SELECT_PRINTED = Message(
    "library.select_printed",
    "Select one or more tracks that have a fingerprint.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_SELECTION_TIP = Message(
    "library.selection_tip",
    "Check, fingerprint, identify and research only the selected tracks, with deep "
    "research where it helps. What you select later doesn't change this run. No music "
    "file is changed. A Full Auto batch with other tracks may run beside it.",
    "Library selection. Explain what an action does or why it is unavailable.",
)
LIBRARY_EARLIER_PRINT = Message(
    "library.earlier_print",
    "Read before the last tag change. Waiting to check the sound again.",
    "Library fingerprint tooltip after an outside change.",
)
LIBRARY_EDIT_TITLE = Message(
    "library.edit_title",
    "Title",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_ARTIST = Message(
    "library.edit_artist",
    "Artist",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_ALBUM = Message(
    "library.edit_album",
    "Album",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_ALBUM_ARTIST = Message(
    "library.edit_album_artist",
    "Album artist",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_DATE = Message(
    "library.edit_date",
    "Release date",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_TRACK = Message(
    "library.edit_track",
    "Track",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_DISC = Message(
    "library.edit_disc",
    "Disc",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_TRACK_TOTAL = Message(
    "library.edit_track_total",
    "Total tracks",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_DISC_TOTAL = Message(
    "library.edit_disc_total",
    "Total discs",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_OF = Message(
    "library.edit_of",
    "of",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_GENRE = Message(
    "library.edit_genre",
    "Genre(s)",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_COMPOSER = Message(
    "library.edit_composer",
    "Composer",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_COMMENT = Message(
    "library.edit_comment",
    "Comment",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_READ_ONLY = Message(
    "library.edit_read_only",
    "Read only",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_DIFFERENT = Message(
    "library.edit_different",
    "Different values",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_RESET = Message(
    "library.edit_reset",
    "Reset",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_RESET_FIELD = Message(
    "library.edit_reset_field",
    "Reset {field}",
    "Library. Edit tags for the selected songs.",
    fields={"field": "text"},
)
LIBRARY_EDIT_NUMBER = Message(
    "library.edit_number",
    "Number them 1 to {n} in this order",
    "Library. Edit tags for the selected songs.",
    fields={"n": "number"},
)
LIBRARY_EDIT_NUMBER_LIMIT = Message(
    "library.edit_number_limit",
    "To number songs in order, select up to {n} at a time.",
    "Library. Edit tags for the selected songs.",
    fields={"n": "number"},
)
LIBRARY_EDIT_MORE = Message(
    "library.edit_more",
    "More ways",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_WRITE_ONE = Message(
    "library.edit_write_one",
    "Write to 1 song…",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_WRITE_MANY = Message(
    "library.edit_write_many",
    "Write to {n} songs…",
    "Library. Edit tags for the selected songs.",
    fields={"n": "number"},
)
LIBRARY_EDIT_LOADING = Message(
    "library.edit_loading",
    "Reading the selected songs…",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_PROGRESS = Message(
    "library.edit_progress",
    "Reading {name} · {progress}",
    "Library. Edit tags for the selected songs.",
    fields={"name": "text", "progress": "text"},
)
LIBRARY_EDIT_CHANGED = Message(
    "library.edit_changed",
    "{name} has changed. Scan again before editing.",
    "Library. Edit tags for the selected songs.",
    fields={"name": "text"},
)
LIBRARY_EDIT_MISSING = Message(
    "library.edit_missing",
    "Can't read {name}. Check the file and its drive, then scan again.",
    "Library. Edit tags for the selected songs.",
    fields={"name": "text"},
)
LIBRARY_EDIT_SELECTION = Message(
    "library.edit_selection",
    "The selection changed. Select the songs again.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_SCAN = Message(
    "library.edit_scan",
    "Scan again",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_RECOVERY = Message(
    "library.edit_recovery",
    "Choose a recovery folder so you can undo your changes.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_SETTINGS = Message(
    "library.edit_settings",
    "Choose recovery folder…",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_QUESTION = Message(
    "library.edit_question",
    "Discard your changes?",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_DISCARD = Message(
    "library.edit_discard",
    "Close without writing your tag changes?",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_KEEP = Message(
    "library.edit_keep",
    "Other tags stay as they are. Undo is available in Activity.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_REMOVE_ONE = Message(
    "library.edit_remove_one",
    "Remove {field} from 1 song?",
    "Library. Edit tags for the selected songs.",
    fields={"field": "text"},
)
LIBRARY_EDIT_REMOVE_MANY = Message(
    "library.edit_remove_many",
    "Remove {field} from {n} songs?",
    "Library. Edit tags for the selected songs.",
    fields={"field": "text", "n": "number"},
)
LIBRARY_EDIT_MORE_HINT = Message(
    "library.edit_more_hint",
    "Add actions to run after the changes above.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_NAME_ONLY = Message(
    "library.edit_name_only",
    "Only file and folder names are used here. Return to the form for your other changes.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_CLEAR = Message(
    "library.edit_clear",
    "Remove {field}",
    "Library. Edit tags for the selected songs.",
    fields={"field": "text"},
)
LIBRARY_EDIT_DONE_ONE = Message(
    "library.edit_done_one",
    "Changed 1 song",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_DONE = Message(
    "library.edit_done",
    "Changed {n} songs",
    "Library. Edit tags for the selected songs.",
    fields={"n": "number"},
)
LIBRARY_EDIT_LEFT = Message(
    "library.edit_left",
    "{n} left out. See Activity for details.",
    "Library. Edit tags for the selected songs.",
    fields={"n": "number"},
)
LIBRARY_EDIT_UNDO_WAIT = Message(
    "library.edit_undo_wait",
    "Checking this edit for Undo…",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_UNDO_MISSING = Message(
    "library.edit_undo_missing",
    "This edit can't be undone here. Check Activity for details.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_PATTERN = Message(
    "library.edit_pattern",
    "01 Title",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_MULTI = Message(
    "library.edit_multi",
    "Separate artists, genres or composers with a semicolon.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_REMOVE = Message(
    "library.edit_remove",
    "Remove",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_HELP_TAB = Message(
    "library.edit_help_tab",
    "In Edit tags, move to the next field",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_HELP_WRITE = Message(
    "library.edit_help_write",
    "In Edit tags, check the changes before writing",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_HELP_ESCAPE = Message(
    "library.edit_help_escape",
    "In Edit tags, close or discard changes",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_HELP = Message(
    "library.edit_help",
    "Open Edit tags with F2. Shared values appear in the form. Leave a field alone to keep "
    "each song's value or choose Reset to put it back. More ways offers actions and tags "
    "from names. Check the changes before writing. Undo is in Library and Activity.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_MISSING_COVERS = Message(
    "library.missing_covers",
    "Some songs lack covers",
    "Library. Album or song details.",
)
LIBRARY_SCANNED = Message(
    "library.scanned",
    "Scanned",
    "Library. Album or song details.",
)
LIBRARY_TAGS_READ = Message(
    "library.tags_read",
    "Tags read",
    "Library. Album or song details.",
)
LIBRARY_EDIT_COUNT = Message(
    "library.edit_count",
    "Counting the tags to remove…",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_ACTION_COUNT = Message(
    "library.edit_action_count",
    "More ways · {n} queued",
    "Library. Edit tags for the selected songs.",
    fields={"n": "number"},
)
LIBRARY_EDIT_READ_PROGRESS = Message(
    "library.edit_read_progress",
    "Reading songs",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_CANCELLED = Message(
    "library.edit_cancelled",
    "Nothing was written. You can keep editing.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_STAGE_AUDIT = Message(
    "library.stage_audit",
    "Checking…",
    "Library track view, drill-down chips and status. User paths, genre tags, export "
    "settings and stage identifiers never change.",
)
LIBRARY_WRITE_COVER_TIP = Message(
    "library.write_cover_tip",
    "Review and write front covers for selected tracks that have no proposal in Review. "
    "Use an image file, a link to an image, a saved cover or one BeatNeat found. "
    "Preview, confirm, write; Undo is available.",
    "Library, track browsing, inspection and actions. Keep preview and confirmation distinct.",
)
NAV_LIBRARY_TIP = Message(
    "nav.library_tip",
    "Open Library: your folders, your tracks and what BeatNeat can do with them.",
    "Library rail tooltip.",
)
NAV_TOOLS_TIP = Message(
    "nav.tools_tip",
    "Maintenance tools for your files and Plex: check, review, apply, undo.",
    "Tools rail tooltip.",
)
RECHECK_WRITER_UNAVAILABLE = Message(
    "recheck.writer_unavailable",
    "The check paused because the write access changed. Continue goes on with the tracks left.",
    "Read-only MusicBrainz check. Changes become proposals for the user to review.",
)
RECIPE_EDITOR_WRITER_CHANGED = Message(
    "recipe.editor.writer_changed",
    "The write access changed meanwhile. Reopen Plex playlists.",
    "Playlist recipe editor text in Tools. Keep music and server names intact.",
)
RECOVERY_BACKUP_PAUSED = Message(
    "recover.backup.paused",
    "Review eligible backups paused · {done} of {total} backup folders checked; Continue "
    "reads the records again and checks the rest",
    "Desktop backup cleanup status. Continue rechecks the remaining work.",
    fields={"done": "number", "total": "number"},
)
RECOVER_NONE = Message(
    "recover.none",
    "No removal of duplicates can be undone now.",
    "Duplicate recovery or Tools guidance. Keep file names and product names intact.",
)
REVIEW_ALBUM_GROUP_CHOOSE = Message(
    "review.album_group.choose",
    "Select at least two songs to compare their album details.",
    "Review. The comparison uses only the selected songs.",
)
REVIEW_ALBUM_GROUP_READING = Message(
    "review.album_group.reading",
    "Comparing album details for the selected songs...",
    "Review. A read-only comparison is running.",
)
REVIEW_ALBUM_GROUP_RETRY = Message(
    "review.album_group.retry",
    "Could not compare these songs. Refresh Review and select them again.",
    "Review. The selected songs may have changed.",
)
REVIEW_EDIT_NOTE = Message(
    "review.edit_note",
    "Change a value and fill in Evidence note below the fields to approve.",
    "Review, while editing a proposal. The required note can be below the visible area.",
)
LETTERS_DONE = Message(
    "review.letters_done",
    "Letters fixed. You can undo this change in Activity.",
    "A successful repair.",
)
QUEUE_CHOOSE_RECOVERY = Message(
    "review.queue.choose_recovery",
    "Choose folder…",
    "Review, opens Settings on the recovery folder.",
)
QUEUE_APPROVED_WAITING = Message(
    "review.queue.approved_waiting",
    "{n} approved",
    "Review, changes are approved but cannot be written yet.",
    fields={"n": "number"},
)
QUEUE_NEED_RECOVERY = Message(
    "review.queue.need_recovery",
    "Choose a recovery folder for Undo before applying changes.",
    "Review, explains why Apply is disabled.",
)
REVIEW_ALREADY_SO = Message(
    "review.queue.already_so",
    "Already so",
    "Review, all proposed tags now match the song.",
)
REVIEW_LOOKING_UP = Message(
    "review.queue.looking_up",
    "Being looked up again",
    "Review, waiting for identification after a file changed.",
)
REVIEW_NOW_CHANGED = Message(
    "review.queue.now_changed",
    "The values under Now changed. Check the proposal and approve it again.",
    "Review, a prior approval no longer applies to the current values.",
)
QUEUE_OLD_REASON = Message(
    "review.queue.old_reason",
    "Check again first. An older version of the integrity check found a problem in this "
    "file, and it could not be checked again just now, so Apply leaves it as it is. Use "
    "Tools > Audio files > Integrity check, then apply it again.",
    "Review decisions, policy links and refusals. Keep the distinction between approval "
    "and writing.",
)
STANDING_RECORD_HINT = Message(
    "standing.record_hint",
    "Record a decision that stays for the selected track or tracks: it is kept when "
    "BeatNeat researches or renames them again, and Full Auto follows it first. Nothing "
    "is written to the files.",
    "Review evidence, decision menu and availability for the selected tracks.",
)
SETUP_ACOUSTID_OFF = Message(
    "setup.acoustid_off",
    "AcoustID account saved. AcoustID lookups are off.",
    "A saved account does not mean online identification is enabled.",
)
SYNC_DIALOG_FAILED = Message(
    "sync_dialog.failed",
    "The Plex sync did not finish · your music files are unchanged",
    "Shared progress for Sync to Plex. Cancellation cannot recall a request Plex already accepted.",
)
SYNC_DIALOG_KEEP_WRITER = Message(
    "sync_dialog.keep_writer",
    "Keeping Plex's artist needs write access to the library.",
    "Plex follow-up refusal. Nothing was recorded.",
)
SYNC_DIALOG_SELECT = Message(
    "sync_dialog.select",
    "Select one or more tracks in Library for Plex Sync",
    "Compare tracks or folders with Plex. Keep setup directions and unrecognized reasons intact.",
)
TOOL_ADAPTER_JOURNAL = Message(
    "tools.adapter.journal",
    "Show earlier changes",
    "Tools adapter, static column, filter or option. Never translate user data.",
)
TOOL_ADAPTER_LOG_ARTIST = Message(
    "tools.adapter.log_artist",
    "Record the new spelling in Activity.",
    "Tools, write or undo confirmation. Preserve the exact scope, backups and refusal conditions.",
)
TOOL_ADAPTER_LOG_RENAME = Message(
    "tools.adapter.log_rename",
    "Rename each file, check it and record the rename in Activity.",
    "Tools, write or undo confirmation. Preserve the exact scope, backups and refusal conditions.",
)
TOOL_ADAPTER_LOG_REPAIR = Message(
    "tools.adapter.log_repair",
    "Record the repair in Activity.",
    "Tools, write or undo confirmation. Preserve the exact scope, backups and refusal conditions.",
)
TOOL_ADAPTER_READING_JOURNAL = Message(
    "tools.adapter.reading_journal",
    "Reading the earlier changes…",
    "Tools adapter, static column, filter or option. Never translate user data.",
)
TOOL_ADAPTER_UNDO_LOG = Message(
    "tools.adapter.undo_log",
    "Record the Undo in Activity, which keeps both.",
    "Tools, write or undo confirmation. Preserve the exact scope, backups and refusal conditions.",
)
ALBUM_DUPLICATES_JOURNAL = Message(
    "tools.album_duplicates.journal",
    "Show earlier merges",
    "Duplicate albums, entry of the More menu.",
)
ALBUM_DUPLICATES_JOURNAL_READ = Message(
    "tools.album_duplicates.journal_read",
    "{n} earlier merge.",
    "Duplicate albums, after the journal was read.",
    plural="{n} earlier merges.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_JOURNAL_READING = Message(
    "tools.album_duplicates.journal_reading",
    "Reading the earlier merges",
    "Duplicate albums, while the journal is read.",
)
ARTIST_NAMES_JOURNAL = Message(
    "tools.artist_names.journal",
    "Show earlier changes",
    "Artist names, More menu.",
)
ARTIST_NAMES_JOURNAL_DONE = Message(
    "tools.artist_names.journal_done",
    "{n} earlier change. The list is below.",
    "Artist names, after “Show the journal”.",
    plural="{n} earlier changes. The list is below.",
    fields={"n": "number"},
)
ARTIST_NAMES_JOURNAL_READING = Message(
    "tools.artist_names.journal_reading",
    "Reading the earlier changes…",
    "Artist names, progress.",
)
AUDIO_AUDIT_ACTIVE = Message(
    "tools.audio.audit.active",
    "Checking…",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_AUDITING = Message(
    "tools.audio.audit.auditing",
    "Checking {count} selected file(s) · the check only reads",
    "Tools. Audio integrity checks and verified repairs.",
    fields={"count": "text"},
)
AUDIO_AUDIT_CANCEL = Message(
    "tools.audio.audit.cancel",
    "Cancel integrity check",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_CANCEL_SPOKEN = Message(
    "tools.audio.audit.cancel_spoken",
    "Cancel the running integrity check",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_DONE = Message(
    "tools.audio.audit.done",
    "Integrity check complete",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_ENDED = Message(
    "tools.audio.audit.ended",
    "Integrity check cancelled",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_FAILURE = Message(
    "tools.audio.audit.failure",
    "The integrity check failed · your files and the earlier results are unchanged",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_GONE = Message(
    "tools.audio.audit.gone",
    "The files of the paused integrity check are no longer in the library",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_PAUSED = Message(
    "tools.audio.audit.paused",
    "Integrity check paused · {done} of {n} file done · Continue checks the rest",
    "Tools. Audio integrity checks and verified repairs.",
    plural="Integrity check paused · {done} of {n} files done · Continue checks the rest",
    fields={"done": "number", "n": "number"},
)
AUDIO_AUDIT_SELECT = Message(
    "tools.audio.audit.select",
    "Select at least one file in Library to check.",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_STAGE = Message(
    "tools.audio.audit.stage",
    "Checking {done} of {total} · {name}",
    "Tools. Audio integrity checks and verified repairs.",
    fields={"done": "text", "total": "text", "name": "text"},
)
AUDIO_AUDIT_STOP = Message(
    "tools.audio.audit.stop",
    "Each file's repair is one step with a backup and a check of the new file: it can't "
    "pause or be cancelled part-way, and Undo in Activity takes it back.",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_STOPPED_PAUSED = Message(
    "tools.audio.audit.stopped_paused",
    "Integrity check paused",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_WRITER = Message(
    "tools.audio.audit.writer",
    "The write access changed meanwhile. Open a fresh preview.",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_AUDIT_WRITER_CHANGED = Message(
    "tools.audio.audit.writer_changed",
    "The write access changed meanwhile. Preview again.",
    "Tools. Audio integrity checks and verified repairs.",
)
AUDIO_GAIN_WRITER = Message(
    "tools.audio.gain.writer",
    "BeatNeat can't write to the library now. Try again in a moment.",
    "Tools. ReplayGain tags and their audit, preview and verified writes.",
)
AUDIO_LEVEL_KEPT = Message(
    "tools.audio.level.kept",
    "The original is kept in the recovery folder for Undo.",
    "Tools. Audio leveling, loudness measurements and gain changes.",
)
AUDIO_REPAIR_RECOVERY = Message(
    "tools.audio.repair.recovery",
    "Move the original to the recovery folder and verify it, then give the repaired file its name.",
    "Tools. Repair audio files. Preserve codec names, verified originals and Undo.",
)
AUDIO_REPAIR_SAVED = Message(
    "tools.audio.repair.saved",
    "Every file verified; the originals are in the recovery folder and Undo is in Activity.",
    "Tools. Repair audio files. Preserve codec names, verified originals and Undo.",
)
AUDIO_REPAIR_UNDO = Message(
    "tools.audio.repair.undo",
    "Undo in Activity puts the original back from the recovery folder.",
    "Tools. Repair audio files. Preserve codec names, verified originals and Undo.",
)
AUDIO_REPAIR_UNDO_HERE = Message(
    "tools.audio.repair.undo_here",
    "Undo on this page, or later in Activity, puts the original back from the recovery folder.",
    "Tools. Repair audio files on a page that has its own Undo button.",
)
AUDIO_TEMPO_WRITER = Message(
    "tools.audio.tempo.writer",
    "BeatNeat can't write to the library now. Try again in a moment.",
    "Tools. Local tempo, key and mood analysis and the optional tag write.",
)
AUDIO_TRIM_WRITER = Message(
    "tools.audio.trim.writer",
    "BeatNeat can't write to the library now. Try again in a moment.",
    "Tools. Trim beginnings and ends. Compare copies before changing a file.",
)
TOOLS_BADGE_EARLIER = Message(
    "tools.badge.earlier",
    "{n} track was checked by an older version of the integrity check.",
    "Details of the read-only integrity and cover checks.",
    plural="{n} tracks were checked by an older version of the integrity check.",
    fields={"n": "number"},
)
TOOLS_BADGE_RECHECKED = Message(
    "tools.badge.rechecked",
    "Every checked track was checked by today's integrity check.",
    "State of a tool in the catalog. Historical summaries stay as recorded.",
)
FOLDER_ART_BLOCKED = Message(
    "tools.covers.folder.blocked",
    "{n} image could not be put back.",
    "Folder artwork. Confirmation and Undo. Preserve exact destinations and any limitations.",
    plural="{n} images could not be put back.",
    fields={"n": "number"},
)
FOLDER_ART_TAKEN = Message(
    "tools.covers.folder.taken",
    "A file is still at this place, so nothing is restored over it.",
    "Folder artwork, after an Undo: why this image could not be put back.",
)
FOLDER_ART_WRITER = Message(
    "tools.covers.folder.writer",
    "BeatNeat can't write to the library now. Try again in a moment.",
    "Folder artwork. Confirmation and Undo. Preserve exact destinations and any limitations.",
)
COVERS_WRITE_CONTINUE = Message(
    "tools.covers.write.continue",
    "BeatNeat can't write to the library now. Try again in a moment.",
    "Tools. Compare and write front covers. Preserve scope, file checks and recovery information.",
)
COVERS_WRITE_RECEIPT = Message(
    "tools.covers.write.receipt",
    "The write access changed meanwhile. Look in Activity for this change.",
    "Tools. Compare and write front covers. Preserve scope, file checks and recovery information.",
)
COVERS_WRITE_WRITER = Message(
    "tools.covers.write.writer",
    "BeatNeat can't write to the library now. Try again in a moment.",
    "Tools. Compare and write front covers. Preserve scope, file checks and recovery information.",
)
DECODE_UNDO_SUMMARY = Message(
    "tools.decode.undo_summary",
    "Puts back the original of each file from the recovery folder.",
    "Full decode check, the question before an Undo.",
)
TOOL_JRIVER_JOURNAL = Message(
    "tools.jriver.journal",
    "Save the playlist's full order and read it back.",
    "JRiver playlist repair or restoration. Keep product and command names intact.",
)
TOOL_JRIVER_REBUILD = Message(
    "tools.jriver.rebuild",
    "Rebuild the playlist in the new order and read it back.",
    "JRiver playlist repair or restoration. Keep product and command names intact.",
)
TOOL_JRIVER_REVERSIBLE = Message(
    "tools.jriver.reversible",
    "Undo puts each playlist back exactly in its saved order.",
    "JRiver playlist repair or restoration. Keep product and command names intact.",
)
TOOL_JRIVER_UNDO_NOTE = Message(
    "tools.jriver.undo_note",
    "Each repaired playlist gets back exactly the order it had just before the change. A "
    "playlist changed in JRiver since is left alone.",
    "JRiver playlist repair or restoration. Keep product and command names intact.",
)
TOOL_JRIVER_UNDO_REBUILD = Message(
    "tools.jriver.undo_rebuild",
    "Rebuild it in its saved order and read it back.",
    "JRiver playlist repair or restoration. Keep product and command names intact.",
)
TOOL_KODI_MOVE_PICTURE = Message(
    "tools.kodi.move_picture",
    "Move the new picture to the recovery folder.",
    "Kodi album picture preview, replacement acknowledgement, scan or undo. Device names "
    "and paths are data.",
)
TOOL_KODI_RECOVER = Message(
    "tools.kodi.recover",
    "Undo moves the picture to the recovery folder.",
    "Kodi album picture preview, replacement acknowledgement, scan or undo. Device names "
    "and paths are data.",
)
TOOL_KODI_RECOVER_TOGETHER = Message(
    "tools.kodi.recover_together",
    "Undo the saved pictures together or one at a time in Activity. Undo moves matching "
    "pictures to the recovery folder.",
    "Kodi album picture preview, replacement acknowledgement, scan or undo. Device names "
    "and paths are data.",
)
LOST_APPROVALS_READ = Message(
    "tools.lost_approvals.read",
    "Found {n} file in the record of earlier writes. This check wrote nothing.",
    "Give back lost approvals, below the heading of the result.",
    plural="Found {n} files in the record of earlier writes. This check wrote nothing.",
    fields={"n": "number"},
)
LOST_APPROVALS_SCOPE = Message(
    "tools.lost_approvals.scope",
    "The record of earlier writes",
    "Give back lost approvals, what the check reads: BeatNeat's record of its own writes.",
)
TOOL_META_GIVE_CHECK = Message(
    "tools.metadata.give_check",
    "Read each file again, and check that it is still as before the write and that "
    "nothing newer was decided about it.",
    "Failed Apply. A restored approval is permission to write later. No file is written "
    "by this tool.",
)
TOOL_META_GIVE_INTRO = Message(
    "tools.metadata.give_intro",
    "In earlier versions, a Bulk Apply that stopped part-way put every file it had "
    "written back from its backup, but left the files' approvals marked as used: Review "
    "showed them as applied and no longer offered them. This tool finds those files and "
    "gives their approvals back. No file is written; Undo marks them as used again.",
    "Failed Apply. A restored approval is permission to write later. No file is written "
    "by this tool.",
)
TOOL_META_GIVE_RECORD = Message(
    "tools.metadata.give_record",
    "Record how each approval was marked before, so Undo can put it back.",
    "Failed Apply. A restored approval is permission to write later. No file is written "
    "by this tool.",
)
TOOL_META_GIVE_UNDO_PUT = Message(
    "tools.metadata.give_undo_put",
    "Mark each approval as it was before.",
    "Failed Apply. A restored approval is permission to write later. No file is written "
    "by this tool.",
)
TOOL_META_REASON_BATCH_UNFINISHED = Message(
    "tools.metadata.reason_batch_unfinished",
    "The Bulk Apply that wrote it was interrupted. Use Check and resolve in Activity first.",
    "Journal reasons for excluding an approval. Display only an exact match. Keep evidence intact.",
)
TOOL_META_REASON_EVIDENCE_MISSING = Message(
    "tools.metadata.reason_evidence_missing",
    "BeatNeat has no exact record of the file this approval was written for, so nothing "
    "proves that the file is unchanged. Approve it again in Review.",
    "Journal reasons for excluding an approval. Display only an exact match. Keep evidence intact.",
)
TOOL_META_REASON_REPAIR_UNPROVED = Message(
    "tools.metadata.reason_repair_unproved",
    "A repair of the file was undone too, and nothing proves that this Apply made and "
    "undid it. Approve it again in Review.",
    "Journal reasons for excluding an approval. Display only an exact match. Keep evidence intact.",
)
TOOL_META_RECOVERY_PRESENT = Message(
    "tools.metadata.recovery_present",
    "In the recovery folder",
    "Compare with backup copies. The audit reads only. Restoration uses managed "
    "recovery, never the mirror.",
)
TOOL_META_RESTORE_SUMMARY = Message(
    "tools.metadata.restore_summary",
    "{n} file comes back from the recovery folder to the place it was removed from. "
    "BeatNeat checks that it is the same file, and never writes over another one.",
    "Managed recovery preview. Verify the record, never replace an existing file, "
    "include companions.",
    plural="{n} files come back from the recovery folder to the places they were removed from. "
    "BeatNeat checks that they are the same files, and never writes over another one.",
    fields={"n": "number"},
)
TOOL_META_RESTORE_UNDO_NOTE = Message(
    "tools.metadata.restore_undo_note",
    "Undo moves the restored files back to the recovery folder and gives playlists, "
    "ratings and Plex back what the restore changed. A file that changes until then "
    "stays.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_AGAIN = Message(
    "tools.metadata.undo_again",
    "The files can be restored again from the recovery folder.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_CHECKING = Message(
    "tools.metadata.undo_checking",
    "Checking which restored files still match…",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_DONE = Message(
    "tools.metadata.undo_done",
    "Moved {n} restored file back to the recovery folder.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    plural="Moved {n} restored files back to the recovery folder.",
    fields={"n": "number"},
)
TOOL_META_UNDO_EYEBROW = Message(
    "tools.metadata.undo_eyebrow",
    "Moves files to the recovery folder",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_FROM = Message(
    "tools.metadata.undo_from",
    "In the Library",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_GETS_RATINGS = Message(
    "tools.metadata.undo_gets_ratings",
    "Gets its ratings, plays and Plex tags back",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_GETS_TAGS = Message(
    "tools.metadata.undo_gets_tags",
    "Gets its file tags back",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_KEPT = Message(
    "tools.metadata.undo_kept",
    "Kept copy",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_KEPT_BEFORE = Message(
    "tools.metadata.undo_kept_before",
    "As it is since the restore",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_LATEST_TIP = Message(
    "tools.metadata.undo_latest_tip",
    "Checks which files of the latest restore can go back to the recovery folder, then "
    "asks once. Restores made before this version have no Undo.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_NONE = Message(
    "tools.metadata.undo_none",
    "This restore can't be undone now. {reason}",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    fields={"reason": "text"},
)
TOOL_META_UNDO_NOT_STARTED = Message(
    "tools.metadata.undo_not_started",
    "The Undo could not start. The restored files stay in the Library.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_ONLY_COPY = Message(
    "tools.metadata.undo_only_copy",
    "{n} file has no other copy in the Library. After the Undo it exists only in the "
    "recovery folder.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    plural="{n} files have no other copy in the Library. After the Undo they exist only in the "
    "recovery folder.",
    fields={"n": "number"},
)
TOOL_META_UNDO_STARTED = Message(
    "tools.metadata.undo_started",
    "The Undo has started. Follow it in Activity, where you can also stop it.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_STAYS = Message(
    "tools.metadata.undo_stays",
    "{file} stays. {reason}",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    fields={"file": "text", "reason": "text"},
)
TOOL_META_UNDO_STEP_CHECK = Message(
    "tools.metadata.undo_step_check",
    "Check that every file is exactly what the restore put there.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_STEP_GIVE = Message(
    "tools.metadata.undo_step_give",
    "Give the kept copies back what the restore took from them.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_STEP_MOVE = Message(
    "tools.metadata.undo_step_move",
    "Copy each file to the recovery folder, verify it, then remove it from the Library.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_STOPPED = Message(
    "tools.metadata.undo_stopped",
    "Stopped. Undo again for the files that are left.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_SUMMARY = Message(
    "tools.metadata.undo_summary",
    "{n} file goes back to the recovery folder. Playlists, ratings and Plex return to "
    "what they were before the restore.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    plural="{n} files go back to the recovery folder. Playlists, ratings and Plex return to "
    "what they were before the restore.",
    fields={"n": "number"},
)
TOOL_META_UNDO_TITLE = Message(
    "tools.metadata.undo_title",
    "Undo the restore of {n} file",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    plural="Undo the restore of {n} files",
    fields={"n": "number"},
)
TOOL_META_UNDO_TO = Message(
    "tools.metadata.undo_to",
    "Recovery folder",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
)
TOOL_META_UNDO_UNFINISHED = Message(
    "tools.metadata.undo_unfinished",
    "{n} file left the Library. BeatNeat finishes its record at the next start.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    plural="{n} files left the Library. BeatNeat finishes their records at the next start.",
    fields={"n": "number"},
)
TOOL_META_UNDO_UNFINISHED_SERVER = Message(
    "tools.metadata.undo_unfinished_server",
    "{n} file left the Library. Restart the background server, not this window, to "
    "finish its record.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    plural="{n} files left the Library. Restart the background server, not this window, to "
    "finish their records.",
    fields={"n": "number"},
)
TOOL_META_UNDO_WAITED = Message(
    "tools.metadata.undo_waited",
    "{n} more file waited and is still in the Library. Undo again after the restart.",
    "Compare with backup copies (0.9.10): Undo of a restore. Keep the scope and what stays exact.",
    plural="{n} more files waited and are still in the Library. Undo again after the restart.",
    fields={"n": "number"},
)
TOOL_PLEXPLAN_MERGE_CHECK = Message(
    "tools.plexplan.merge_check",
    "Read Plex again to check each merge, and record it in Activity.",
    "Plex artist merge and Undo limitations. Keep product names, counts and identifiers intact.",
)
TOOL_PLEXPLAN_MERGE_SEPARATE = Message(
    "tools.plexplan.merge_separate",
    "The tool can't undo a merge of Plex artists: Plex doesn't bring back a merged item. "
    "Split Apart in Plex Web makes new items. BeatNeat keeps the names and Plex IDs of "
    "every merged item, for a repair by hand.",
    "Plex artist merge and Undo limitations. Keep product names, counts and identifiers intact.",
)
TOOL_PLEXPLAN_REPAIR_REVERSIBLE = Message(
    "tools.plexplan.repair_reversible",
    "Undo puts the earlier title, sort title and locks back. When a repair removed the "
    "match with an artist, Undo matches the item to that artist again. An item whose "
    "title changed since then needs a look first. Tracks that moved to another artist "
    "stay where their tags place them.",
    "Plex artist merge and Undo limitations. Keep product names, counts and identifiers intact.",
)
TOOL_PLEXPLAN_UNDO_JOURNAL = Message(
    "tools.plexplan.undo_journal",
    "Record the Undo in Activity.",
    "Plex artist repair confirmation. Only the Plex item changes. Keep names and rating "
    "keys untouched.",
)
TOOL_PLEXPLAN_VA_READ = Message(
    "tools.plexplan.va_read",
    "Read Plex again to check each track, and record each one in Activity.",
    "Plex album consolidation or Various Artists repair. Preserve the literal artist "
    "value Various Artists.",
)
TOOL_PLEXPLAN_VERIFY = Message(
    "tools.plexplan.verify",
    "Read each item again and check that it is as the check found it.",
    "Plex artist repair confirmation. Only the Plex item changes. Keep names and rating "
    "keys untouched.",
)
TOOL_SERVER_MERGE_LOG = Message(
    "tools.server.merge_log",
    "Show earlier merges",
    "Server tool, built-in button, filter, column or option. Keep device names unchanged.",
)
TOOL_SERVER_MERGE_LOG_READ = Message(
    "tools.server.merge_log_read",
    "Reading the earlier merges…",
    "Server tool, built-in button, filter, column or option. Keep device names unchanged.",
)
TOOL_SERVER_MERGE_LOG_TIP = Message(
    "tools.server.merge_log_tip",
    "Lists the newest Plex album merges in the Results tab.",
    "Server tool, built-in button, filter, column or option. Keep device names unchanged.",
)
KODI_JOURNAL = Message(
    "tools.servers.kodi_journal",
    "Kept by BeatNeat",
    "Kodi, Clean library, column: the rating and the plays BeatNeat saves.",
)
KODI_WHY_GONE_NOTE = Message(
    "tools.servers.kodi_why_gone_note",
    "BeatNeat saves its rating and plays first. Kodi can't put the song back.",
    "Kodi, Clean library, below why a song is listed.",
)
TOOL_SYNC_PREVIEW_CHANGED = Message(
    "tools.sync.preview_changed",
    "The preview or the write access changed meanwhile. Compare the scope again.",
    "Plex synchronization, scope, counts, confirmation or refusal. No update before confirmation.",
)
TOOL_SYNC_WRITER_CHANGED = Message(
    "tools.sync.writer_changed",
    "The Plex setup or the write access changed meanwhile. Compare the scope again.",
    "Plex synchronization, scope, counts, confirmation or refusal. No update before confirmation.",
)


ACTIVITY_COVERS_TOGETHER = Message(
    "activity.songs.covers",
    "{n} cover",
    "Activity, covers included in an Apply.",
    plural="{n} covers",
    fields={"n": "number"},
)
ACTIVITY_BIN = Message("activity.songs.bin", "Recycle Bin", "Activity, where the copy went.")
BACKUP_HISTORY_SIZE = Message(
    "activity.history_size",
    "{size} of old tags in the database",
    "Settings, database space separate from backup files.",
    fields={"size": "text"},
)
BACKUP_HISTORY_KEPT = Message(
    "activity.history_kept",
    "Old tags stay in the database. Choose permanent removal to clear them.",
    "Settings, the Recycle Bin can only accept files.",
)
ACTIVITY_RECOVERY = Message(
    "activity.songs.recovery", "Recovery folder", "Activity, where the copy went."
)
ACTIVITY_SONGS_BACK = Message(
    "activity.songs.back", "Previous songs", "Activity, previous page of songs."
)
ACTIVITY_SONGS_NEXT = Message("activity.songs.next", "Next songs", "Activity, next page of songs.")
ACTIVITY_COPIES_NAMED = Message(
    "activity.copies.named",
    "{name}: {n} copy removed",
    "Activity, removed copies.",
    plural="{name}: {n} copies removed",
    fields={"n": "number", "name": "text"},
)
ACTIVITY_SONGS_CHANGED = Message(
    "activity.songs.changed",
    "Changed {n} song: {names}",
    "Activity, an Apply.",
    plural="Changed {n} songs: {names}",
    fields={"n": "number", "names": "text"},
)
BACKUP_FAILED = Message(
    "settings.backup.failed",
    "Database backup failed",
    "Settings, creating a verified database backup.",
)
BACKUP_FOLDER = Message(
    "settings.backup.folder",
    "Cannot save the backup in {folder}. {reason} Try a writable folder such as {other}.",
    "Settings, creating a verified database backup.",
    fields={"folder": "text", "reason": "text", "other": "text"},
)
BACKUP_DENIED = Message(
    "settings.backup.denied",
    "BeatNeat does not have permission to access the files.",
    "Settings, creating a verified database backup.",
)
BACKUP_SPACE = Message(
    "settings.backup.space",
    "There is too little free space.",
    "Settings, creating a verified database backup.",
)
BACKUP_MISSING = Message(
    "settings.backup.missing",
    "A file or folder is unavailable.",
    "Settings, creating a verified database backup.",
)
BACKUP_CHECK = Message(
    "settings.backup.check",
    "BeatNeat could not copy and verify the database.",
    "Settings, creating a verified database backup.",
)
BACKUP_LOW_SPACE = Message(
    "settings.backup.low_space",
    "The backup needs {needed}. Only {free} is free in {folder}. Choose a folder with more room.",
    "Settings, creating a verified database backup.",
    fields={"needed": "text", "free": "text", "folder": "text"},
)
RECOVERY_FULL = Message(
    "settings.recovery.full",
    "The recovery folder is full.",
    "Recovery limit reached before a write.",
)
RECOVERY_LIMIT_LINK = Message(
    "settings.recovery.limit_link",
    "Open limit in Settings",
    "Recovery limit reached before a write.",
)
RECOVERY_USAGE_LINK = Message(
    "settings.recovery.usage_link",
    "Open Recovery",
    "Recovery limit reached before a write.",
)
RECOVERY_COUNT_FULL = Message(
    "settings.recovery.file_total",
    "Files after this change · {needed} (limit {limit})",
    "Recovery limit reached before a write.",
    fields={"needed": "text", "limit": "text"},
)
RECOVERY_BYTES_FULL = Message(
    "settings.recovery.space_total",
    "Space after this change · {needed} (limit {limit})",
    "Recovery limit reached before a write.",
    fields={"needed": "text", "limit": "text"},
)
HELP_LIBRARY_FRAME = Message(
    "help.library.full_auto_frame",
    "For a cut-short final MP3 frame, choose how to proceed in Settings → Backups and "
    "recovery → Writes → Truncated final MP3 frame.",
    "Help, how Full Auto handles the last frame.",
)
ACTIVITY_REMOVING = Message(
    "activity.step.removing", "Started removing", "Recovery journal, before a song name."
)
ACTIVITY_REMOVED = Message(
    "activity.step.removed", "Removed", "Recovery journal, before a song name."
)
ACTIVITY_RESTORING = Message(
    "activity.step.restoring", "Started restoring", "Recovery journal, before a song name."
)
ACTIVITY_RESTORED = Message(
    "activity.step.restored", "Restored", "Recovery journal, before a song name."
)
ACTIVITY_REMOVED_PATH = Message(
    "activity.removed_path",
    "Removed {path}",
    "Activity, original path of a removed copy.",
    fields={"path": "text"},
)
ACTIVITY_KEPT_PATH = Message(
    "activity.kept_path",
    "Kept {path}",
    "Activity, kept copy in the removal receipt.",
    fields={"path": "text"},
)
ACTIVITY_REPLACEMENT = Message(
    "activity.replacement",
    "Replacement for the removed copy · {path}",
    "Activity, another retained copy chosen as the removed file's replacement.",
    fields={"path": "text"},
)
ACTIVITY_PLAYS_TO = Message(
    "activity.plays_to",
    "Plex plays went to {path}",
    "Activity, the copy that received verified Plex plays at removal time.",
    fields={"path": "text"},
)
ACTIVITY_KEPT_NAME = Message(
    "activity.kept_name",
    "In the Library now · {name}",
    "Activity, current Library name at the kept path.",
    fields={"name": "text"},
)
LIBRARY_EDIT_BAD_DATE = Message(
    "library.edit_bad_date",
    "Enter a year or a date like 2009-04 or 2009-04-18.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_POSITION = Message(
    "library.edit_position",
    "Enter a whole number from 1 to 9999.",
    "Library. Edit tags for the selected songs.",
)
LIBRARY_EDIT_BLANK = Message(
    "library.edit_blank",
    "Fill in each value or clear the field.",
    "Library. Edit tags for the selected songs.",
)

LIBRARY_CHANGED_HELP = Message(
    "library.changed_help",
    "Open this tool from Library to check only the selected songs. "
    "Pause and Continue keep the same selection.",
    "Help for Files that changed by themselves.",
)
LIBRARY_BACKUPS_HELP = Message(
    "library.backups_help",
    "Selected in Library checks only the chosen files at their current names. "
    "Choose Every backup copy to preview a restore.",
    "Help for Compare with backup copies.",
)
LIBRARY_ARTIST_HINT = Message(
    "library.artist_hint",
    "The artist from Library is used as a search hint. Other songs by that artist can appear.",
    "Artist names and album searches, before Check.",
)
LIBRARY_FOLDER_HINT = Message(
    "library.folder_hint",
    "The folder is used as a search hint. Its picture can be shared by several albums.",
    "Folder artwork, before Check.",
)
LIBRARY_SERVER_SCOPE = Message(
    "library.server_scope",
    "This tool works across the server and cannot be limited to selected songs.",
    "Why a server tool is absent from Open in Tool.",
)
LIBRARY_OPEN_IN_TOOL = Message(
    "library.open_in_tool",
    "Open in Tool",
    "Song menus and tool scope.",
)
LIBRARY_SCOPE_OTHER = Message(
    "library.scope_other",
    "Library or folder",
    "Song menus and tool scope.",
)
LIBRARY_SCOPE_NAMED = Message(
    "library.scope_named",
    "Selected in Library ({count})",
    "Song menus and tool scope.",
    fields={"count": "number"},
)
LIBRARY_EDIT_UNDO_TITLE = Message(
    "library.edit_undo_title",
    "Undo this tag edit",
    "Library, tools and tag edits.",
)
LIBRARY_EDIT_UNDO_SUMMARY = Message(
    "library.edit_undo_summary",
    "Restore the file from its checked backup before the edit.",
    "Library, tools and tag edits.",
)
LIBRARY_EDIT_UNDO_CHECK = Message(
    "library.edit_undo_check",
    "Check that the file still matches the edit.",
    "Library, tools and tag edits.",
)
LIBRARY_EDIT_UNDO_AGAIN = Message(
    "library.edit_undo_again",
    "To make the change again, edit the tags again.",
    "Library, tools and tag edits.",
)
LIBRARY_OPEN_TOOL_HELP = Message(
    "library.open_tool_help",
    "Right-click the selected songs or albums and choose Open in Tool. "
    "Full decode check reads those files again, even ones already verified. "
    "The coverage count is for the whole Library.",
    "Library, tools and tag edits.",
)
ACTIVITY_UNDO_COPY = Message(
    "activity.undo_copy",
    "Undo left a hidden file, “{path}”. Keep it until you have checked it against the song "
    "and its backup.",
    "Activity, Recovery. The hidden file is named in the file column.",
    fields={"path": "text"},
)

CLEAR_SEARCH = Message(
    "search.clear_search",
    "Press Escape to clear the search.",
    "Keyboard help announced for a search field.",
)

BUSY_SONGS = Message(
    "processing.busy_songs",
    "Choose other songs. Each file can be in only one job at a time.",
    "Library jobs, Help and Rename recovery.",
)

WAITING_SONGS = Message(
    "processing.waiting_songs",
    "BeatNeat will check these songs automatically when their turn comes. Full Auto can work "
    "on other songs at the same time.",
    "Library jobs, Help and Rename recovery.",
)

RESEARCH_BUSY = Message(
    "processing.research_busy",
    "Choose other songs. BeatNeat is saving changes to these files.",
    "Library jobs, Help and Rename recovery.",
)

WRITE_BUSY = Message(
    "processing.write_busy",
    "Choose other songs. BeatNeat is already checking these files.",
    "Library jobs, Help and Rename recovery.",
)

JOBS_TOGETHER = Message(
    "processing.jobs_together",
    "BeatNeat can check one group of songs while Full Auto saves changes to another. Waiting "
    "checks start automatically.",
    "Library jobs, Help and Rename recovery.",
)

GUIDE_TOGETHER = Message(
    "processing.guide_together",
    "BeatNeat can check one selection for approval while Full Auto works on another. It checks"
    " the file paths first and stops you from using the same file twice. Cancel stops both "
    "jobs after the current songs and keeps finished work.",
    "Library jobs, Help and Rename recovery.",
)

GUIDE_QUEUE = Message(
    "processing.guide_queue",
    "Up to eight more selections can wait for approval checks. Each must have different songs."
    " You can see which checks are running or waiting until the queue is empty.",
    "Library jobs, Help and Rename recovery.",
)

RENAME_RECOVERY = Message(
    "processing.rename_recovery",
    "The files need recovery after renaming. BeatNeat saved the details. Check Activity before"
    " you continue.",
    "Library jobs, Help and Rename recovery.",
)

HEADING_OVERVIEW = Message("guide.heading_overview", "Overview", "Heading in the full guide.")

HEADING_LIBRARY = Message("guide.heading_library", "Library", "Heading in the full guide.")

HEADING_FINGERPRINTING = Message(
    "guide.heading_fingerprinting", "Fingerprinting", "Heading in the full guide."
)

HEADING_AUDIO_INTEGRITY = Message(
    "guide.heading_audio_integrity", "Audio integrity check", "Heading in the full guide."
)

HEADING_DAMAGED_SOURCES = Message(
    "guide.heading_damaged_sources", "Damaged sources (manual review)", "Heading in the full guide."
)

HEADING_LOSSLESS_CONVERSION = Message(
    "guide.heading_lossless_conversion",
    "WAV and SHN to FLAC (lossless conversion)",
    "Heading in the full guide.",
)

HEADING_PROVIDERS = Message(
    "guide.heading_providers", "Identification providers and cache", "Heading in the full guide."
)

HEADING_REVIEW = Message(
    "guide.heading_review", "Review proposals and evidence", "Heading in the full guide."
)

HEADING_REVIEWER_DECISIONS = Message(
    "guide.heading_reviewer_decisions", "Reviewer decisions", "Heading in the full guide."
)

HEADING_PLEX = Message("guide.heading_plex", "Plex synchronization", "Heading in the full guide.")

HEADING_MEDIA_SERVERS = Message(
    "guide.heading_media_servers", "Other media servers", "Heading in the full guide."
)

HEADING_DEEP_RESEARCH = Message(
    "guide.heading_deep_research", "Deep Research", "Heading in the full guide."
)

HEADING_APPLY = Message(
    "guide.heading_apply", "Apply, artwork, backups, and Undo", "Heading in the full guide."
)

HEADING_ALBUMS = Message("guide.heading_albums", "Albums", "Heading in the full guide.")

HEADING_COVER_ONLY = Message(
    "guide.heading_cover_only", "Write a cover", "Heading in the full guide."
)

HEADING_COVER_FACTS = Message(
    "guide.heading_cover_facts", "Read cover facts", "Heading in the full guide."
)

HEADING_TRIM_SONGS = Message(
    "guide.heading_trim_songs", "Trim song starts and ends", "Heading in the full guide."
)

HEADING_SPLIT_ALBUMS = Message(
    "guide.heading_split_albums", "Split albums into songs", "Heading in the full guide."
)

HEADING_MUSICBRAINZ_RECHECK = Message(
    "guide.heading_musicbrainz_recheck",
    "Check matched tracks against MusicBrainz",
    "Heading in the full guide.",
)

HEADING_DUPLICATES = Message("guide.heading_duplicates", "Duplicates", "Heading in the full guide.")

HEADING_ACTIVITY = Message("guide.heading_activity", "Activity", "Heading in the full guide.")

HEADING_TOOLS = Message("guide.heading_tools", "Tools", "Heading in the full guide.")

HEADING_TOOL_ARTIST_NAMES = Message(
    "guide.heading_tool_artist_names", "Artist names", "Heading in the full guide."
)

HEADING_TOOL_RELEASE_IDS = Message(
    "guide.heading_tool_release_ids", "Release IDs", "Heading in the full guide."
)

HEADING_TOOL_CREDITS = Message(
    "guide.heading_tool_credits", "Credits", "Heading in the full guide."
)

HEADING_TOOL_GENRES = Message("guide.heading_tool_genres", "Genres", "Heading in the full guide.")

HEADING_TOOL_BACKUP_COMPARE = Message(
    "guide.heading_tool_backup_compare", "Compare with backup copies", "Heading in the full guide."
)

HEADING_TOOL_MISSING_ALBUMS = Message(
    "guide.heading_tool_missing_albums", "Missing albums", "Heading in the full guide."
)

HEADING_TOOL_ROLLED_BACK_APPROVALS = Message(
    "guide.heading_tool_rolled_back_approvals",
    "Give back lost approvals",
    "Heading in the full guide.",
)

HEADING_TOOL_COMMENT_FRAMES = Message(
    "guide.heading_tool_comment_frames", "Copied comments", "Heading in the full guide."
)

HEADING_HISTORY = Message(
    "guide.heading_history", "All journal entries", "Heading in the full guide."
)

HEADING_ANALYTICS = Message("guide.heading_analytics", "Analytics", "Heading in the full guide.")

HEADING_REVIEW_IN_A_BROWSER = Message(
    "guide.heading_review_in_a_browser", "Review in a browser", "Heading in the full guide."
)

HEADING_ASSISTANT = Message(
    "guide.heading_assistant", "The Assistant", "Heading in the full guide."
)

HEADING_PLUGINS = Message("guide.heading_plugins", "Plugins", "Heading in the full guide.")

HEADING_PLUGIN_AUTHORING = Message(
    "guide.heading_plugin_authoring", "Writing a plugin", "Heading in the full guide."
)

HEADING_SETTINGS = Message(
    "guide.heading_settings", "Settings and accessibility", "Heading in the full guide."
)

HEADING_SETTINGS_PROFILES = Message(
    "guide.heading_settings_profiles", "Portable settings profiles", "Heading in the full guide."
)

HEADING_MAINTENANCE = Message(
    "guide.heading_maintenance", "Maintenance and support", "Heading in the full guide."
)

HEADING_BUSINESS_LOGIC = Message(
    "guide.heading_business_logic",
    "How it works: business logic and settings",
    "Heading in the full guide.",
)

HEADING_SETTINGS_DETAILS = Message(
    "guide.heading_settings_details", "Settings in detail", "Heading in the full guide."
)

HEADING_YOUR_DATA = Message(
    "guide.heading_your_data", "Your data and where it is kept", "Heading in the full guide."
)

HEADING_AI_AND_CLI_EXAMPLES = Message(
    "guide.heading_ai_and_cli_examples", "Using BeatNeat with AI", "Heading in the full guide."
)

HEADING_GLOSSARY = Message("guide.heading_glossary", "Glossary", "Heading in the full guide.")


LOCAL_FILTER = Message(
    "library.filter_choices",
    "Filter choices",
    "library. Local picker label.",
)
LIBRARY_COVER_STATUS = Message(
    "library.cover_status_menu",
    "Cover status",
    "library. Local picker label.",
)
LIBRARY_FIND_COLUMNS = Message(
    "library.find_columns",
    "Find a column",
    "library. Local picker label.",
)
LIBRARY_TEMPORARY_COLUMN = Message(
    "library.temporary_column",
    "{name} (hidden for space)",
    "Library columns menu. A ticked column that did not fit.",
    fields={"name": "text"},
)
AUTO_RECOVERY_BROWSE = Message(
    "auto.recovery_browse",
    "Browse…",
    "auto. Local picker label.",
)
REVIEW_SEARCH_TRACKS = Message(
    "review.find_tracks",
    "Search tracks    /",
    "review. Local picker label.",
)


REVIEW_RESEARCH_MENU = Message(
    "review.research_menu",
    "Research and evidence",
    "review. Local picker label.",
)

LIBRARY_EDIT_WINDOW = Message(
    "library.edit_window", "Edit tags", "Library. Edit tags for the selected songs."
)
LIBRARY_EDIT_CHANGED_TAGS = Message(
    "library.edit_changed_tags",
    "{n} tag changed",
    "Library. Edit tags for the selected songs.",
    plural="{n} tags changed",
    fields={"n": "number"},
)
LIBRARY_EDIT_SONG = Message(
    "library.edit_song", "Song", "Library. Edit tags for the selected songs."
)

LIBRARY_EDIT_RELEASE = Message(
    "library.edit_release", "Release", "Library. Edit tags for the selected songs."
)

LIBRARY_EDIT_CREDITS = Message(
    "library.edit_credits", "Credits", "Library. Edit tags for the selected songs."
)

LIBRARY_EDIT_SELECTED = Message(
    "library.edit_selected",
    "Selected tracks: {n}",
    "Library. Edit tags for the selected songs.",
    fields={"n": "number"},
)

LIBRARY_EDIT_EXAMPLE = Message(
    "library.edit_example",
    "2009, 2009-03 or 2009-03-21",
    "Library. Edit tags for the selected songs.",
)

LIBRARY_EDIT_PRECISION = Message(
    "library.edit_precision",
    "Some players and servers show only the year. "
    "BeatNeat checks that the file keeps the date you entered.",
    "Library. Edit tags for the selected songs.",
)

GUIDE_SPLIT_SUMMARY = Message(
    "guide.reading.split_summary",
    "An album can be one long FLAC or WAV file with a cue sheet, a small text file that "
    "says where each song begins. Get one FLAC file for each song, without any loss.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_OPEN_TOOLS = Message(
    "guide.reading.open_tools",
    "Open Tools",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_START = Message(
    "guide.reading.split_start",
    "Open it from Tools &gt; Songs and albums &gt; Split albums into songs. Look for albums"
    " goes through the long files of the whole Library or of one folder. Choose a file… "
    "opens one file. In Library, select one long file and choose the tool there. Looking "
    "changes no file.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_FITS = Message(
    "guide.reading.split_fits",
    "What fits",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_CUE = Message(
    "guide.reading.split_cue",
    "The cue sheet lies beside the big file and names it, or it is inside the FLAC.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_LETTERS = Message(
    "guide.reading.split_letters",
    "Old cue sheets don't say which letters they use. BeatNeat chooses the ones that fit "
    "and says so when it can't be sure. If a name looks wrong, choose others under Letters.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_CHECK = Message(
    "guide.reading.split_check",
    "Check and change",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_TAGS = Message(
    "guide.reading.split_tags",
    "Album, year, genre and cover come from the big file, the rest from the sheet. Where "
    "the two disagree, you see both.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_NAMES = Message(
    "guide.reading.split_names",
    "File names follow your own naming rules. Double-click a title, an artist or a file "
    "name to change it. What you see is what is written.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_LEFT = Message(
    "guide.reading.split_left",
    "Lyrics, ratings and loudness values belong to the whole file, so the songs don't get "
    "them. The page names what stays behind.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_CUT = Message(
    "guide.reading.split_cut",
    "Split",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_VERIFY = Message(
    "guide.reading.split_verify",
    "BeatNeat cuts at the exact sample. Before the first song gets its place, it reads all "
    "new files again and proves that joined together they are the big file's sound, sample "
    "for sample.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_CANCEL = Message(
    "guide.reading.split_cancel",
    "All songs are written, or none. After Cancel, a failure or a power cut the big file is"
    " as it was, and BeatNeat clears what was begun at its next start.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_LIBRARY = Message(
    "guide.reading.split_library",
    "The new songs appear in the Library at once, without another scan. Duplicates doesn't "
    "offer them because of the big file, nor the big file because of them.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_MOVE = Message(
    "guide.reading.split_move",
    "The big file and its cue sheet stay. Tick Move the big file and its cue sheet to the "
    "recovery folder afterwards to put them away once every song is written and checked.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_AUTO = Message(
    "guide.reading.split_auto",
    "look for albums in one file; show the songs of one; split it; undo the split.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_NEEDS = Message(
    "guide.reading.split_needs",
    "What it needs",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SPLIT_FFMPEG = Message(
    "guide.reading.split_ffmpeg",
    "FFmpeg, set in Settings, writes the FLAC files. Undo needs a recovery folder.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_COPIES_COMPARE = Message(
    "guide.reading.copies_compare",
    "Select a copy on the left. The middle compares it with the copy you keep. Use the "
    "arrows to change copies or choose another kept copy from the menu. A narrow window or "
    "a group at or above Show compact comparison from shows just the selected copy. Drag "
    "either divider between the columns or the divider between the lists to adjust them. "
    "The layout is saved on this computer, including during a read-only session.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_COPIES_LIST = Message(
    "guide.reading.copies_list",
    "Files that go lists the first files. Open How this is done to see every location. Use "
    "Change the list to go back to the ticks.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_COPIES_HISTORY = Message(
    "guide.reading.copies_history",
    "Open a row in Past removals to see file names and folders. Undo appears only for "
    "recovery copies that passed the check. If you cancel, open Past removals again to "
    "check the files.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_GROUPS = Message(
    "guide.reading.groups",
    "Settings come in fourteen groups, listed on the left under the profile row. A group "
    "shows its essential settings first, section by section, and folds the rest under "
    "Advanced; Always show advanced keeps every fold open.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_PROFILES = Message(
    "guide.reading.profiles",
    "The profile row names the starting profile (Recommended is today's defaults; Careful, "
    "Hands-off and Tags only change a few settings) and counts the settings changed from "
    "it. Each one is marked Changed from profile, with a Reset; choosing another profile "
    "sets its values as unsaved changes.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_SAVING = Message(
    "guide.reading.saving",
    "Changing a setting never saves it. The save bar lists each unsaved change, old value "
    "to new; Discard puts them back and Save (Ctrl+Enter) saves them and reports Settings "
    "saved just now. Validation or Safe Mode reports Not saved with the reason, so "
    "persistence is never implied silently. Leaving Settings with unsaved changes asks "
    "first.",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_BACKUP = Message(
    "guide.reading.backup",
    "Database backup · Back up… / Restore…",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_CRASH = Message(
    "guide.reading.crash",
    "Crash report · Export… / Clear",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_UPDATE = Message(
    "guide.reading.update",
    "BeatNeat updates · Check now / Release page",
    "Documentation. Keep the names of controls consistent with their pages.",
)

GUIDE_FILE = Message(
    "guide.reading.file",
    "Settings file · Export… / Import…",
    "Documentation. Keep the names of controls consistent with their pages.",
)
