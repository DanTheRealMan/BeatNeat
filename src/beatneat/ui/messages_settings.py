"""Settings navigation, shortcuts and profile comparisons."""

from beatneat.messages import Message

ACCOUNT_LINK = Message(
    "settings.places.account_link",
    "Whose Plex plays to count",
    "Settings, account link.",
)

ANALYSIS = Message(
    "settings.places.analysis",
    "Analysis",
    "Settings, analysis.",
)

CHART_LINK = Message(
    "settings.places.chart_link",
    "Chart settings",
    "Settings, chart link.",
)

CHART_NOTE = Message(
    "settings.places.chart_note",
    "Choose what happens when you click a chart.",
    "Settings, chart note.",
)

CHARTS = Message(
    "settings.places.charts",
    "Chart clicks",
    "Settings, charts.",
)

LIST_CLOSE = Message(
    "settings.places.close",
    "Close",
    "Settings, close.",
)

COMPARE_TIP = Message(
    "settings.places.compare_tip",
    "Reset puts the profile value in your unsaved changes. Save or discard it in Settings.",
    "Settings, compare tip.",
)

COVER_CHECKS = Message(
    "settings.places.cover_checks",
    "Cover checks",
    "Settings, cover checks.",
)

COVER_NOTE = Message(
    "settings.places.cover_note",
    "Thumbnails load as tracks come into view. Scans and writes can refresh cover warnings. "
    "Run Read cover facts for stale or unread results before treating a cover as missing, "
    "small or mixed.",
    "Settings, cover note.",
)

COVER_OPTIONS = Message(
    "settings.places.cover_options",
    "Choose when to check embedded covers and how many files to read at once.",
    "Settings, cover options.",
)

DIFFERENCES = Message(
    "settings.places.differences",
    "Changes from profile",
    "Settings, differences.",
)

EDITS_NOTE = Message(
    "settings.places.edits_note",
    "Tags from names, rehearsals and refused writes.",
    "Settings, edits note.",
)

FOLDER_LINK = Message(
    "settings.places.folder_link",
    "Folders that aren't artists",
    "Settings, folder link.",
)

FOLDER_NOTE = Message(
    "settings.places.folder_note",
    "Folders such as Music can hold many artists, so the Plex album check and live show "
    "research ignore these names when identifying artists.",
    "Settings, folder note.",
)

HELP = Message(
    "settings.places.help",
    "Search also finds settings by their former locations. Chart settings opens Analytics "
    "options. Cover checks groups the choices for scans, writes and reading covers.",
    "Settings, help.",
)

INVALID = Message(
    "settings.places.invalid",
    "Check the highlighted value before comparing settings.",
    "Settings, invalid.",
)

LARGE = Message(
    "settings.places.large",
    "Large batches",
    "Settings, large.",
)

LIST_HELP = Message(
    "settings.places.list_help",
    "Open Pinned settings to find and pin a setting on this computer. In the profile menu, "
    "choose See the changed settings to compare saved, profile and unsaved values. "
    "Reset changes only the "
    "selected setting until you save or discard.",
    "Settings, list help.",
)

MENU_NOTE = Message(
    "settings.places.menu_note",
    "The main menu's form, and when it shows Duplicates.",
    "Settings, menu note.",
)

NO_MATCHES = Message(
    "settings.places.no_matches",
    "No matching settings",
    "Settings, no matches.",
)

LIST_OPEN = Message(
    "settings.places.open",
    "Open setting",
    "Settings, open.",
)

OVERNIGHT_LINK = Message(
    "settings.places.overnight_link",
    "Overnight measurements",
    "Settings, overnight link.",
)

PENDING = Message(
    "settings.places.pending",
    "Unsaved",
    "Settings, pending.",
)

PIN = Message(
    "settings.places.pin",
    "Pin",
    "Settings, pin.",
)

PIN_ERROR = Message(
    "settings.places.pin_error",
    "Couldn't save pins. Your previous pins are unchanged.",
    "Settings, pin error.",
)

PIN_TIP = Message(
    "settings.places.pin_tip",
    "Search for a setting to pin it. Clear the search to see your pins.",
    "Settings, pin tip.",
)

PINS = Message(
    "settings.places.pins",
    "Pinned settings",
    "Settings, pins.",
)

PLACES_PREVIEW = Message(
    "settings.places.preview",
    "Preview the first 50",
    "Settings, preview.",
)

PREVIEW_NOTE = Message(
    "settings.places.preview_note",
    "Compare the first 50 with the rest. The automation pilot writes and checks files.",
    "Settings, preview note.",
)

PROFILE = Message(
    "settings.places.profile",
    "Profile",
    "Settings, profile.",
)

RESET = Message(
    "settings.places.reset",
    "Reset",
    "Settings, reset.",
)

LIST_SAVED = Message(
    "settings.places.saved",
    "Saved",
    "Settings, saved.",
)

SEARCH = Message(
    "settings.places.search",
    "Find a setting",
    "Settings, search.",
)

SETTING = Message(
    "settings.places.setting",
    "Setting",
    "Settings, setting.",
)

SOURCES_NOTE = Message(
    "settings.places.sources_note",
    "AcoustID identifies recordings. Research checks releases with MusicBrainz, Wikidata, "
    "Discogs and Deezer. Cover searches also use Discogs and Deezer, and artist pictures can "
    "come from Deezer.",
    "Settings, sources note.",
)

TAG_LINK = Message(
    "settings.places.tag_link",
    "Tag editor settings",
    "Settings, tag link.",
)

UNPIN = Message(
    "settings.places.unpin",
    "Unpin",
    "Settings, unpin.",
)

VIEW_NOTE = Message(
    "settings.places.view_note",
    "The details pane, recent changes and covers in the track list.",
    "Settings, view note.",
)

GROUP_COVERS = Message("settings.group_covers", "Covers and art", "Names of groups in Settings.")

GROUP_PLEX = Message(
    "settings.group_plex", "Plex and media servers", "Names of groups in Settings."
)

MOVE_UP = Message("settings.layout.move_up", "Move up", "Home settings and saved view columns.")

MOVE_DOWN = Message(
    "settings.layout.move_down", "Move down", "Home settings and saved view columns."
)

SECTIONS = Message(
    "settings.layout.sections", "Home sections", "Home settings and saved view columns."
)

SECTIONS_ORDER = Message(
    "settings.layout.sections_order",
    "Home sections and their order",
    "Home settings and saved view columns.",
)

SECTIONS_HINT = Message(
    "settings.layout.sections_hint",
    "Home sections. Check a section to show it.",
    "Home settings and saved view columns.",
)

UP_SECTION = Message(
    "settings.layout.up_section",
    "Move the selected Home section up",
    "Home settings and saved view columns.",
)

DOWN_SECTION = Message(
    "settings.layout.down_section",
    "Move the selected Home section down",
    "Home settings and saved view columns.",
)

VERSION_HINT = Message(
    "settings.layout.version_hint",
    "Minimum fpcalc version shown on Home",
    "Home settings and saved view columns.",
)

VERSION = Message(
    "settings.layout.version",
    "Minimum fpcalc version on Home",
    "Home settings and saved view columns.",
)

PACE_CHECK = Message(
    "settings.layout.pace_check", "Show approval pace", "Home settings and saved view columns."
)

COLUMNS = Message(
    "settings.layout.columns", "Columns in this view", "Home settings and saved view columns."
)

ORDER = Message(
    "settings.layout.order",
    "Columns in display and export order",
    "Home settings and saved view columns.",
)

DROP_COLUMN = Message(
    "settings.layout.drop_column", "Remove", "Home settings and saved view columns."
)

MIN_SINGLE = Message(
    "settings.layout.min_single",
    "Minimum individual decisions",
    "Home settings and saved view columns.",
)

MIN_BATCH = Message(
    "settings.layout.min_batch", "Minimum bulk actions", "Home settings and saved view columns."
)

PACE_BREAK = Message(
    "settings.layout.pace_break", "Approval pace break", "Home settings and saved view columns."
)

PACE_HISTORY = Message(
    "settings.layout.pace_history", "Approval pace history", "Home settings and saved view columns."
)

SYSTEM = Message(
    "settings.layout.system", "System refresh", "Home settings and saved view columns."
)

PROVIDER = Message(
    "settings.layout.provider", "Provider refresh", "Home settings and saved view columns."
)

LAYOUT_HOME_RECOVERY = Message(
    "settings.layout.recovery", "Recovery folder warning", "Home settings and saved view columns."
)

LAYOUT_HOME_BACKUP = Message(
    "settings.layout.backup", "Database backup reminder", "Home settings and saved view columns."
)

LAYOUT_HOME_ACOUSTID = Message(
    "settings.layout.acoustid",
    "AcoustID deadline reminder",
    "Home settings and saved view columns.",
)

INTERRUPTED = Message(
    "settings.layout.interrupted",
    "Interrupted runs on Home",
    "Home settings and saved view columns.",
)

DAYS_SUFFIX = Message(
    "settings.layout.days_suffix", "days", "Home settings and saved view columns."
)

BATCH_TITLE = Message(
    "settings.batch.title",
    "Preview a batch",
    "Settings, read-only batch comparison.",
)

BATCH_NOTE = Message(
    "settings.batch.note",
    "Try a track count. This example won't start a run or change your selection.",
    "Settings, read-only batch comparison.",
)

BATCH_TRACKS = Message(
    "settings.batch.tracks",
    "Tracks in the batch",
    "Settings, read-only batch comparison.",
)

BATCH_AT_ONCE = Message(
    "settings.batch.at_once",
    "At once, up to",
    "Settings, read-only batch comparison.",
)

BATCH_FIRST = Message(
    "settings.batch.first",
    "First group",
    "Settings, read-only batch comparison.",
)

BATCH_LEFT = Message(
    "settings.batch.left",
    "Remaining",
    "Settings, read-only batch comparison.",
)

BATCH_LAST = Message(
    "settings.batch.last",
    "Last run (tracks · time)",
    "Settings, read-only batch comparison.",
)

BATCH_ESTIMATE = Message(
    "settings.batch.estimate",
    "Estimated total time",
    "Settings, read-only batch comparison.",
)

BATCH_UNKNOWN = Message(
    "settings.batch.unknown",
    "Not measured yet",
    "Settings, read-only batch comparison.",
)

BATCH_WAIT = Message(
    "settings.batch.wait",
    "Reading past runs…",
    "Settings, read-only batch comparison.",
)

BATCH_ERROR = Message(
    "settings.batch.error",
    "Couldn't read past runs.",
    "Settings, read-only batch comparison.",
)

BATCH_PACE = Message(
    "settings.batch.pace",
    "Times use hours, minutes and seconds. Estimates assume the same pace as the last "
    "completed run.",
    "Settings, read-only batch comparison.",
)

BATCH_SCOPE = Message(
    "settings.batch.scope",
    "Fingerprints and Full decode always keep the full scope. The sample only shows how the "
    "work splits.",
    "Settings, read-only batch comparison.",
)

BATCH_ON = Message(
    "settings.batch.on",
    "Start with 50 tracks in the example and in BPM and key.",
    "Settings, read-only batch comparison.",
)

BATCH_OFF = Message(
    "settings.batch.off",
    "Start with the whole selection.",
    "Settings, read-only batch comparison.",
)

BATCH_OTHERS = Message(
    "settings.batch.others",
    "In Conversion, Audio leveling and Mood, you can choose the first 50 before Apply. This "
    "starts off.",
    "Settings, read-only batch comparison.",
)

BATCH_EXAMPLE = Message(
    "settings.batch.example",
    "With 1,400 tracks, preview 50 first and review the other 1,350 separately.",
    "Settings, read-only batch comparison.",
)

BATCH_DEFAULT = Message(
    "settings.batch.default",
    "On for BPM and key and the example above 1,000 tracks.",
    "Settings, read-only batch comparison.",
)

BATCH_WHEN = Message(
    "settings.batch.when",
    "Turn this off to review all the ticked tracks together.",
    "Settings, read-only batch comparison.",
)

BATCH_SAFETY = Message(
    "settings.batch.safety",
    "Each group of changes needs its own preview and confirmation.",
    "Settings, read-only batch comparison.",
)

TOOL_SYNC_COMPARE = Message(
    "settings.tool_sync_compare", "Compare for Sync to Plex", "Tools, tool sync compare."
)

TOOL_COVERS = Message("settings.tool_covers", "Covers only", "Tools, tool covers.")

TOOL_TAGS = Message("settings.tool_tags", "Tags only", "Tools, tool tags.")

TOOL_BOTH = Message("settings.tool_both", "Both", "Tools, tool both.")

TOOL_CUSTOM = Message("settings.tool_custom", "Custom fields", "Tools, tool custom.")

TOOL_DEEP_AFTER = Message(
    "settings.tool_deep_after", "Try Deep research for unresolved tracks", "Tools, tool deep after."
)

TOOL_FOLDER_DEPTH = Message(
    "settings.tool_folder_depth", "Folder artwork search", "Tools, tool folder depth."
)

TOOL_HERE = Message("settings.tool_here", "This folder only", "Tools, tool here.")

TOOL_BELOW = Message("settings.tool_below", "Include subfolders", "Tools, tool below.")

TOOL_LIBRARY = Message("settings.tool_library", "Follow Library", "Tools, tool library.")

TOOL_CHECK_FINAL_FRAMES = Message(
    "settings.tool_check_final_frames", "Check final MP3 frames", "Tools, tool check final frames."
)

TOOL_CHECK_DURATION_HEADER = Message(
    "settings.tool_check_duration_header",
    "Check MP3 duration headers",
    "Tools, tool check duration header.",
)

TOOL_CHECK_FLAC_REBUILD = Message(
    "settings.tool_check_flac_rebuild",
    "Check for FLAC files to rebuild",
    "Tools, tool check flac rebuild.",
)

TOOL_CHECK_HIDDEN_SONGS = Message(
    "settings.tool_check_hidden_songs",
    "Check for hidden songs",
    "Hidden songs, tool check hidden songs.",
)
TOOL_USE_CHECK_HIDDEN_SONGS = Message(
    "settings.tool_use_check_hidden_songs",
    "Check songs for the Windows Hidden mark. When an album is in BeatNeat but a player or File "
    "Explorer leaves some of its songs out, this check shows which ones are marked.",
    "Hidden songs, tool use check hidden songs.",
)
TOOL_PREF_HIDDEN_SONGS = Message(
    "settings.tool_pref_hidden_songs",
    "Repair files looks for hidden songs only when you choose it. Only Windows uses this mark, so "
    "the check finds nothing on other systems.",
    "Hidden songs, tool pref hidden songs.",
)
TOOL_START_HIDDEN_SONGS = Message(
    "settings.tool_start_hidden_songs",
    "Off until you choose it. Each song waits for your choice.",
    "Hidden songs, tool start hidden songs.",
)
TOOL_CHECK_MP4_CONTAINER = Message(
    "settings.tool_check_mp4_container", "Check MP4 containers", "Tools, tool check mp4 container."
)

TOOL_TRIM_SECONDS = Message(
    "settings.tool_trim_seconds", "Listening preview", "Tools, tool trim seconds."
)

TOOL_PLAYLIST_ORDER = Message(
    "settings.tool_playlist_order", "New playlist order", "Tools, tool playlist order."
)

TOOL_PLAYLIST_DEFAULTS = Message(
    "settings.tool_playlist_defaults", "Playlist defaults", "Tools, tool playlist defaults."
)

TOOL_COMPARE_MUSIC = Message(
    "settings.tool_compare_music", "Compare music backups", "Tools, tool compare music."
)

TOOL_RESTORES = Message("settings.tool_restores", "Restore whole albums", "Tools, tool restores.")

TOOL_COPIES = Message(
    "settings.tool_copies",
    "Choose external music copies here. Undo copies and database backups are separate.",
    "Tools, tool copies.",
)

TOOL_LINK = Message("settings.tool_link", "Settings for this tool", "Tools, tool link.")

TOOL_RUN = Message("settings.tool_run", "This run", "Tools, tool run.")

TOOL_DEFAULT = Message("settings.tool_default", "Change default", "Tools, tool default.")

TOOL_LISTEN_FIVE = Message("settings.tool_listen_five", "5 s", "Listening preview in seconds.")
TOOL_LISTEN_TEN = Message("settings.tool_listen_ten", "10 s", "Listening preview in seconds.")
TOOL_LISTEN_TWENTY = Message("settings.tool_listen_twenty", "20 s", "Listening preview in seconds.")

TOOL_AUDIO_TARGET = Message(
    "settings.tool_audio_target", "Audio target", "Tools, tool audio target."
)

TOOL_PLAYBACK = Message("settings.tool_playback", "Playback reference", "Tools, tool playback.")

TOOL_SAFETY = Message(
    "settings.tool_safety",
    "A starting choice never gives permission to change files or update a server. Check "
    "the preview before you decide.",
    "Tools, tool safety.",
)

TOOL_WHEN = Message(
    "settings.tool_when",
    "Change this if you often make the same choice when opening the tool.",
    "Tools, tool when.",
)

TOOL_ENABLED = Message(
    "settings.tool_enabled",
    "Start with this box checked. You can clear it for one run.",
    "Tools, tool enabled.",
)

TOOL_DISABLED = Message(
    "settings.tool_disabled",
    "Start with this box clear. You can select it for one run.",
    "Tools, tool disabled.",
)

DOES_COVERS = Message(
    "settings.does.covers",
    "Only covers start ticked. Titles, artists and other tags stay out.",
    "What a starting choice does, below its name.",
)

DOES_TAGS = Message(
    "settings.does.tags",
    "Only tags start ticked. Covers stay out.",
    "What a starting choice does, below its name.",
)

DOES_BOTH = Message(
    "settings.does.both",
    "Tags and covers both start ticked.",
    "What a starting choice does, below its name.",
)

DOES_CUSTOM = Message(
    "settings.does.custom",
    "Nothing starts ticked. You pick the fields each time.",
    "What a starting choice does, below its name.",
)

DOES_HERE = Message(
    "settings.does.here",
    "Looks only in the folder you name, not in the folders inside it.",
    "What a starting choice does, below its name.",
)

DOES_BELOW = Message(
    "settings.does.below",
    "Looks in the folder you name and in every folder inside it.",
    "What a starting choice does, below its name.",
)

DOES_LIBRARY = Message(
    "settings.does.library",
    "Uses what the subfolder switch in Library says when you open the tool.",
    "What a starting choice does, below its name.",
)

DOES_LISTEN_FIVE = Message(
    "settings.does.listen_five",
    "You hear five seconds at each cut. Quick for many songs.",
    "What a starting choice does, below its name.",
)

DOES_LISTEN_TEN = Message(
    "settings.does.listen_ten",
    "You hear ten seconds at each cut.",
    "What a starting choice does, below its name.",
)

DOES_LISTEN_TWENTY = Message(
    "settings.does.listen_twenty",
    "You hear twenty seconds at each cut. Good for slow fades.",
    "What a starting choice does, below its name.",
)

DOES_LISTED = Message(
    "settings.does.listed",
    "Songs stay in the order they come in.",
    "What a starting choice does, below its name.",
)

DOES_SHUFFLED = Message(
    "settings.does.shuffled",
    "Songs are mixed in a random order.",
    "What a starting choice does, below its name.",
)

DOES_FIELD = Message(
    "settings.does.field",
    "Songs are sorted by a field you pick, such as the year.",
    "What a starting choice does, below its name.",
)

DOES_SMOOTH = Message(
    "settings.does.smooth",
    "Each next song fits the one before by key, energy and tempo.",
    "What a starting choice does, below its name.",
)

TOOL_PREF_SYNC = Message(
    "settings.tool_pref_sync",
    "Both includes tags and covers. Custom fields starts with nothing selected. A Plex "
    "refresh can still affect other fields.",
    "Tools, tool pref sync.",
)

TOOL_PREF_REPAIR = Message(
    "settings.tool_pref_repair",
    "Repair files starts with the four audio checks. A shortcut for one problem still checks "
    "only that problem.",
    "Tools, tool pref repair.",
)

TOOL_PREF_TRIM = Message(
    "settings.tool_pref_trim",
    "Listen to ten seconds of the new start or end by default. A longer listen leaves the "
    "cut and silence settings alone.",
    "Tools, tool pref trim.",
)

TOOL_PREF_DEPTH = Message(
    "settings.tool_pref_depth",
    "Subfolders are included unless you choose otherwise. Follow Library uses the Library "
    "switch each time you open Folder artwork.",
    "Tools, tool pref depth.",
)

TOOL_PREF_DEEP = Message(
    "settings.tool_pref_deep",
    "Off by default. After normal research, try only unresolved tracks in this run. "
    "Provider permissions and spending limits still apply.",
    "Tools, tool pref deep.",
)

TOOL_PREF_ORDER = Message(
    "settings.tool_pref_order",
    "New playlists start as listed. Saved recipes keep their order. Smooth transitions "
    "chooses the next song using key, energy and tempo.",
    "Tools, tool pref order.",
)

TOOL_LISTED = Message("settings.tool_listed", "As listed", "Tools, tool listed.")

TOOL_SHUFFLED = Message("settings.tool_shuffled", "Shuffled", "Tools, tool shuffled.")

TOOL_FIELD = Message("settings.tool_field", "By field", "Tools, tool field.")

TOOL_SMOOTH = Message("settings.tool_smooth", "Smooth transitions", "Tools, tool smooth.")

TOOL_EXAMPLE = Message(
    "settings.tool_example",
    "For example, try a different choice for one preview. The next time you open the tool, "
    "your saved choice still applies.",
    "Tools, tool example.",
)

TOOL_ON = Message("settings.tool_on", "On", "Tools, tool on.")

TOOL_USE_SYNC_COMPARE = Message(
    "settings.tool_use_sync_compare",
    "Pick which changes start ticked in a manual comparison. To update pictures, start with "
    "Covers only and check the albums that share a cover.",
    "Tools, tool use sync compare.",
)

TOOL_USE_DEEP_AFTER = Message(
    "settings.tool_use_deep_after",
    "Choose whether to offer a second search for songs the first search could not identify. "
    "If eight of ten songs have matches, only the other two go to Deep research.",
    "Tools, tool use deep after.",
)

TOOL_USE_FOLDER_DEPTH = Message(
    "settings.tool_use_folder_depth",
    "Choose how far to look for album pictures below a folder you name. Say the folder Album "
    "holds a folder CD1, and CD1 holds a folder Scans. This folder only shows you the cover in "
    "Album. Include subfolders also shows you the covers in CD1 and in Scans. Choose the first "
    "if scanned booklets should stay out of the list.",
    "Tools, tool use folder depth.",
)

TOOL_USE_CHECK_FINAL_FRAMES = Message(
    "settings.tool_use_check_final_frames",
    "Look for incomplete sound at the very end of MP3 songs. A song that stops abruptly may "
    "have an unfinished last frame, so review the possible loss before deciding.",
    "Tools, tool use check final frames.",
)

TOOL_USE_CHECK_DURATION_HEADER = Message(
    "settings.tool_use_check_duration_header",
    "Check the length written inside an MP3 file. If a player shows a short running time "
    "for a full song, look at the duration header first.",
    "Tools, tool use check duration header.",
)

TOOL_USE_CHECK_FLAC_REBUILD = Message(
    "settings.tool_use_check_flac_rebuild",
    "Look for FLAC files that could be rebuilt from readable sound. When a player rejects "
    "an album, review which songs can be rebuilt and which have to be skipped.",
    "Tools, tool use check flac rebuild.",
)

TOOL_USE_CHECK_MP4_CONTAINER = Message(
    "settings.tool_use_check_mp4_container",
    "Inspect the structure that holds the sound in an MP4 file. If a player cannot open a "
    "recording, check its container before considering a different format.",
    "Tools, tool use check mp4 container.",
)

TOOL_USE_TRIM_SECONDS = Message(
    "settings.tool_use_trim_seconds",
    "Choose the length of the sample played on either side of a proposed trim. Try twenty "
    "seconds to hear a quiet introduction or the last notes fading away.",
    "Tools, tool use trim seconds.",
)

TOOL_USE_PLAYLIST_ORDER = Message(
    "settings.tool_use_playlist_order",
    "Choose a starting order for a new playlist recipe. To put lively songs first within "
    "each key, choose By field and sort by musical key, then by energy from high to low.",
    "Tools, tool use playlist order.",
)

TOOL_START_SYNC = Message(
    "settings.tool_start_sync",
    "Both keeps the usual comparison of tags and album covers.",
    "Tools, tool start sync.",
)

TOOL_START_DEEP = Message(
    "settings.tool_start_deep",
    "Leave this off to finish after the normal search and avoid extra requests.",
    "Tools, tool start deep.",
)

TOOL_START_DEPTH = Message(
    "settings.tool_start_depth",
    "Include subfolders finds pictures inside each album folder as before.",
    "Tools, tool start depth.",
)

TOOL_START_REPAIR = Message(
    "settings.tool_start_repair",
    "The four audio checks start on. Hidden songs starts off.",
    "Tools, tool start repair.",
)

TOOL_START_TRIM = Message(
    "settings.tool_start_trim",
    "Ten seconds gives you time to hear the music close to each cut.",
    "Tools, tool start trim.",
)

TOOL_START_ORDER = Message(
    "settings.tool_start_order",
    "As listed keeps the starting sequence without sorting or shuffling the songs.",
    "Tools, tool start order.",
)

NEWER_PROFILE = Message(
    "settings.space.newer_profile",
    "This settings file comes from a newer BeatNeat. Nothing was changed. "
    "Please update BeatNeat and open the file again.",
    "Settings, importing a file saved by a newer version.",
)

SAVED_NOW = Message(
    "settings.space.saved_now",
    "Settings saved just now",
    "Settings, profiles, maintenance and recovery space.",
)

FAILED_LINE = Message(
    "settings.space.failed_line",
    "Failed {time} · {title}",
    "Settings, profiles, maintenance and recovery space.",
    fields={"time": "text", "title": "text"},
)

FAILED_AT = Message(
    "settings.space.failed_at",
    "Database backup failed · {time}",
    "Settings, profiles, maintenance and recovery space.",
    fields={"time": "text"},
)

LAST_VERIFIED = Message(
    "settings.space.last_verified",
    "Last verified backup: {time} · {size}",
    "Settings, profiles, maintenance and recovery space.",
    fields={"time": "text", "size": "text"},
)

RETRY_COPY = Message(
    "settings.space.retry_copy",
    "Try again",
    "Settings, profiles, maintenance and recovery space.",
)

SHOW_DETAILS = Message(
    "settings.space.show_details",
    "View details",
    "Settings, profiles, maintenance and recovery space.",
)

NORMAL_MODE = Message(
    "settings.space.normal_mode",
    "Normal mode. After an unexpected shutdown, restart with --safe-mode.",
    "Settings, profiles, maintenance and recovery space.",
)

SETTINGS_FILE = Message(
    "settings.space.settings_file",
    "Settings file",
    "Settings, profiles, maintenance and recovery space.",
)

PORTABLE_NOTE = Message(
    "settings.space.portable_note",
    "Take your settings to another computer. Passwords and folder paths stay out.",
    "Settings, profiles, maintenance and recovery space.",
)

EXPORT_FILE = Message(
    "settings.space.export_file",
    "Export…",
    "Settings, profiles, maintenance and recovery space.",
)

IMPORT_FILE = Message(
    "settings.space.import_file",
    "Import…",
    "Settings, profiles, maintenance and recovery space.",
)

DATABASE_COPY = Message(
    "settings.space.database_copy",
    "Database backup",
    "Settings, profiles, maintenance and recovery space.",
)

NO_RESTORE = Message(
    "settings.space.no_restore",
    "BeatNeat\u2019s own records, not your music files. No restore is scheduled.",
    "Settings, profiles, maintenance and recovery space.",
)

BACK_UP_DATABASE = Message(
    "settings.space.back_up",
    "Back up…",
    "Settings, profiles, maintenance and recovery space.",
)

RESTORE_COPY = Message(
    "settings.space.restore_copy",
    "Restore…",
    "Settings, profiles, maintenance and recovery space.",
)

CRASH = Message(
    "settings.space.crash",
    "Crash report",
    "Settings, profiles, maintenance and recovery space.",
)

NO_CRASH = Message(
    "settings.space.no_crash",
    "None on this computer.",
    "Settings, profiles, maintenance and recovery space.",
)

CLEAR_REPORT = Message(
    "settings.space.clear_report",
    "Clear",
    "Settings, profiles, maintenance and recovery space.",
)

APP_UPDATES = Message(
    "settings.space.app_updates",
    "BeatNeat updates",
    "Settings, profiles, maintenance and recovery space.",
)

CHECK_UPDATE = Message(
    "settings.space.check_update",
    "Check now",
    "Settings, profiles, maintenance and recovery space.",
)

RELEASE_PAGE = Message(
    "settings.space.release_page",
    "Release page",
    "Settings, profiles, maintenance and recovery space.",
)

ADDONS = Message(
    "settings.space.addons",
    "Add-ons",
    "Settings, profiles, maintenance and recovery space.",
)

EXTRAS = Message(
    "settings.space.extras",
    "Extra parts, such as speech and mood.",
    "Settings, profiles, maintenance and recovery space.",
)

CHANGE_ADDONS = Message(
    "settings.space.change_addons",
    "Add or remove…",
    "Settings, profiles, maintenance and recovery space.",
)

SQLITE_NAME = Message(
    "settings.space.sqlite_name",
    "SQLite",
    "Settings, profiles, maintenance and recovery space.",
)

MUSIC_LINK = Message(
    "settings.space.music_link",
    "Copies of your music files are in Backups and recovery",
    "Settings, profiles, maintenance and recovery space.",
)

DATABASE_LINK = Message(
    "settings.space.database_link",
    "Database backup in Updates and diagnostics",
    "Settings, profiles, maintenance and recovery space.",
)

PROFILE_COUNT = Message(
    "settings.space.profile_count",
    "{name} · {n} changed",
    "Settings, profiles, maintenance and recovery space.",
    plural="{name} · {n} changed",
    fields={"name": "text", "n": "number"},
)

PROFILE_DIFFERENCES = Message(
    "settings.space.profile_differences",
    "See the changed settings",
    "Settings, profiles, maintenance and recovery space.",
)

PROFILE_EXPORT = Message(
    "settings.space.profile_export",
    "Export portable profile…",
    "Settings, profiles, maintenance and recovery space.",
)

PROFILE_IMPORT = Message(
    "settings.space.profile_import",
    "Import profile…",
    "Settings, profiles, maintenance and recovery space.",
)

COUNTING_SPACE = Message(
    "settings.space.counting_space",
    "Counting…",
    "Settings, profiles, maintenance and recovery space.",
)

COUNT_JOB = Message(
    "settings.space.count_job",
    "Counting recovery files",
    "Settings, profiles, maintenance and recovery space.",
)

CAPACITY = Message(
    "settings.space.capacity",
    "Recovery space",
    "Settings, profiles, maintenance and recovery space.",
)

CAP_FILES = Message(
    "settings.space.cap_files",
    "Files",
    "Settings, profiles, maintenance and recovery space.",
)

CAP_SPACE = Message(
    "settings.space.cap_space",
    "Space",
    "Settings, profiles, maintenance and recovery space.",
)

CAP_DRIVE = Message(
    "settings.space.cap_drive",
    "Drive {volume} in use",
    "Settings, profiles, maintenance and recovery space.",
    fields={"volume": "text"},
)

CAP_COMPARE = Message(
    "settings.space.cap_compare",
    "{used} of {limit}",
    "Settings, profiles, maintenance and recovery space.",
    fields={"used": "text", "limit": "text"},
)

CAP_LEFT = Message(
    "settings.space.cap_left",
    "{amount} left",
    "Settings, profiles, maintenance and recovery space.",
    fields={"amount": "text"},
)

CAP_FREE = Message(
    "settings.space.cap_free",
    "{free}% free, warns at {limit}%",
    "Settings, profiles, maintenance and recovery space.",
    fields={"free": "text", "limit": "text"},
)

CAP_ROOM = Message(
    "settings.space.cap_room",
    "Room for about {n} more file",
    "Settings, profiles, maintenance and recovery space.",
    plural="Room for about {n} more files",
    fields={"n": "number"},
)

FILES_FIRST = Message(
    "settings.space.files_first",
    "The file limit comes first.",
    "Settings, profiles, maintenance and recovery space.",
)

SIZE_FIRST = Message(
    "settings.space.size_first",
    "The space limit comes first.",
    "Settings, profiles, maintenance and recovery space.",
)

DRIVE_FIRST = Message(
    "settings.space.drive_first",
    "The drive has too little free space.",
    "Settings, profiles, maintenance and recovery space.",
)

DRIVE_WARNING = Message(
    "settings.space.drive_warning",
    "Free space is at or below the warning level.",
    "Settings, profiles, maintenance and recovery space.",
)

FILES_FULL = Message(
    "settings.space.files_full",
    "File limit reached",
    "Settings, profiles, maintenance and recovery space.",
)

SIZE_FULL = Message(
    "settings.space.size_full",
    "Space limit reached",
    "Settings, profiles, maintenance and recovery space.",
)

CAP_NONE = Message(
    "settings.space.cap_none",
    "No limit",
    "Settings, profiles, maintenance and recovery space.",
)

CAP_HISTORY = Message(
    "settings.space.cap_history",
    "Tag history: {size} in the database.",
    "Settings, profiles, maintenance and recovery space.",
    fields={"size": "text"},
)

CAP_ELIGIBLE = Message(
    "settings.space.cap_eligible",
    "{n} file can go.",
    "Settings, profiles, maintenance and recovery space.",
    plural="{n} files can go.",
    fields={"n": "number"},
)

CAP_KEPT = Message(
    "settings.space.cap_kept",
    "{n} stays.",
    "Settings, profiles, maintenance and recovery space.",
    plural="{n} stay.",
    fields={"n": "number"},
)

CAP_UNKNOWN = Message(
    "settings.space.cap_unknown",
    "Could not check every file. Review the preview before cleanup.",
    "Settings, profiles, maintenance and recovery space.",
)

CAP_DAYS = Message(
    "settings.space.cap_days",
    "Older than {n} day:",
    "Settings, profiles, maintenance and recovery space.",
    plural="Older than {n} days:",
    fields={"n": "number"},
)

UPDATES_MANUAL = Message(
    "settings.space.updates_manual",
    "Checks GitHub when you ask. No library data is sent.",
    "Settings, profiles, maintenance and recovery space.",
)

BACKUP_CHECKING = Message(
    "settings.space.backup_checking",
    "Checking the backup destination",
    "Settings, profiles, maintenance and recovery space.",
)

COUNTS_MISSING = Message(
    "settings.space.counts_missing",
    "Backup usage is unavailable",
    "Settings, profiles, maintenance and recovery space.",
)

PROFILE_HELP = Message(
    "settings.space.profile_help",
    "Open the profile row above the groups for See the changed settings, Pinned settings, "
    "Saved profiles, reset, export and import. Switching groups keeps unsaved changes.",
    "Settings, profiles, maintenance and recovery space.",
)

BACKUP_HELP = Message(
    "settings.space.backup_help",
    "In Updates and diagnostics, find Database backup. Back up saves BeatNeat\u2019s records. A "
    "failure stays beside the button with Try again and View details. Last verified backup "
    "describes a separate copy. Settings saved refers only to settings.",
    "Settings, profiles, maintenance and recovery space.",
)

RECOVERY_PANEL_HELP = Message(
    "settings.space.space_help",
    "In Backups and recovery, compare files, space and drive usage above Backups for Undo. "
    "Free recovery space opens a preview. Check what stays for Undo before confirming.",
    "Settings, profiles, maintenance and recovery space.",
)

DRIVE_LIMIT = Message(
    "settings.space.drive_limit",
    "The drive fills first.",
    "Settings, profiles, maintenance and recovery space.",
)

CAP_BLOCKS = Message(
    "settings.space.cap_blocks",
    "Files kept include those needed for Undo.",
    "Settings, profiles, maintenance and recovery space.",
)

MENU_LABEL = Message(
    "settings.menu.label",
    "Main menu",
    "Settings, main menu appearance.",
)

MENU_FIT = Message(
    "settings.menu.fit",
    "Fit the window",
    "Settings, main menu appearance.",
)

MENU_WIDE = Message(
    "settings.menu.wide",
    "Always wide",
    "Settings, main menu appearance.",
)

MENU_NARROW = Message(
    "settings.menu.narrow",
    "Always narrow",
    "Settings, main menu appearance.",
)

MENU_TIP = Message(
    "settings.menu.tip",
    "Fit the window: names beside the pictures, and the narrow menu in a small window. The "
    "button at the bottom of the menu changes the same choice.",
    "Settings, main menu appearance.",
)

MENU_SUMMARY = Message(
    "settings.menu.summary",
    "Whether the menu at the left is wide, narrow, or fits the window.",
    "Settings, main menu appearance.",
)

MENU_DECIDES = Message(
    "settings.menu.decides",
    "Whether the menu at the left shows its names beside the pictures or below them.",
    "Settings, main menu appearance.",
)

MENU_FIT_EFFECT = Message(
    "settings.menu.fit_effect",
    "The wide menu, and the narrow one while the window is too small for both the wide menu"
    " and the page (below about 1,200 pixels at Medium text).",
    "Settings, main menu appearance.",
)

MENU_WIDE_EFFECT = Message(
    "settings.menu.wide_effect",
    "Names beside the pictures, with exact numbers.",
    "Settings, main menu appearance.",
)

MENU_NARROW_EFFECT = Message(
    "settings.menu.narrow_effect",
    "Names below the pictures. A number above 999 shows as 999+; point at it for the exact number.",
    "Settings, main menu appearance.",
)

MENU_DEFAULT = Message(
    "settings.menu.default",
    "The menu is wide when the window has room, and narrow in a small window.",
    "Settings, main menu appearance.",
)

MENU_EXAMPLE = Message(
    "settings.menu.example",
    "At 1,440 pixels the menu is wide. Make the window 1,080 wide and it is narrow.",
    "Settings, main menu appearance.",
)

MENU_INTERACTIONS = Message(
    "settings.menu.interactions",
    "The button at the bottom of the menu changes the same choice. Pressed back to the form"
    " the window would give, it returns to Fit the window. A window that can only read "
    "keeps the button's choice until it closes.",
    "Settings, main menu appearance.",
)

MENU_WHEN = Message(
    "settings.menu.when",
    "Choose Always narrow for wide tables, or Always wide on a large screen.",
    "Settings, main menu appearance.",
)

MENU_SAFETY = Message(
    "settings.menu.safety",
    "This setting changes the menu display. No page, number or key changes with it.",
    "Settings, main menu appearance.",
)

DETAIL_SMALL_COVER = Message(
    "settings.details.small_cover",
    "When the Albums view calls an album's cover small. The album's cover is the picture "
    "most of its tracks embed (when two pictures are equally common, the larger one); it is"
    " Small cover when its shorter side is under this many pixels. The sizes come from the "
    "cover facts, read once per track in the background, so the Small cover filter stays "
    "disabled until they are read. The Needs attention filter includes Small cover albums "
    "once the facts exist, and the Albums list reports the same state. It is a setting of "
    "its own: Reviewed covers: preferred minimum size decides what the writer accepts, this"
    " one only what the Albums view flags. Review uses the same size for the Small label in"
    " the album cover chooser.",
    "Settings and Documentation. Explanation for albums_small_cover_min_pixels.",
)

DETAIL_UPDATE_PERIOD = Message(
    "settings.details.update_period",
    "Daily asks GitHub at start once the last completed check is over 24 hours old and "
    "every 24 hours after; Weekly uses seven days, and Only when I check never asks on its "
    "own. The desktop application and the background server (`beatneat automation api`) "
    "each run the scheduled checks while they run; the check is the same as the explicit "
    "one (BeatNeat updates, Check now, `beatneat update-check`, Check for updates) and "
    "reads Releases to check. A check runs in the background: in the desktop it never "
    "blocks the window, a running job or a maintenance action (while one runs a due check "
    "waits and is tried again in five minutes) and it never shows a dialog; a server that "
    "is draining for a restart checks nothing. The last check, its result and the failures "
    "are kept per release channel in `update-check-state.json` in the application's data "
    "folder, shared by every BeatNeat process of this user, so a check one process "
    "completed is not repeated by another or after a restart. Update status (and `beatneat "
    "update-check --status`) reads that state without contacting GitHub. Every interface "
    "reads the same saved value; the settings update saves it.",
    "Settings and Documentation. Explanation for update_check_schedule.",
)

DETAIL_MANUAL_UPDATES = Message(
    "settings.details.manual_updates",
    "No scheduled check: GitHub is contacted only when you press Check now in BeatNeat "
    "updates, run `beatneat update-check` or call Check for updates. The last result is "
    "still shown at start.",
    "Settings and Documentation. Explanation for update_check_schedule.",
)

DETAIL_UPDATE_RESULT = Message(
    "settings.details.update_result",
    "Releases to check decides which BeatNeat releases are reported. Network privacy "
    "governs music lookups. The BeatNeat version check contacts only GitHub's API "
    "(`api.github.com`). SQLite has a separate check on the same schedule. Neither sends "
    "library data. The GitHub token is optional. Without it a check is anonymous and sees "
    "the releases of a public repository. When GitHub answers 404 (a repository it does not"
    " show without a token, such as a private one) no release is visible, so a scheduled "
    "check reports nothing new until a token is stored. Storing or removing a token makes a"
    " scheduled check due at the next decision. Safe Mode (`--safe-mode`) runs no scheduled"
    " check. A failed scheduled check is retried after 15 minutes, doubling with every "
    "further failure up to six hours, and never before its regular time; one process never "
    "starts two scheduled checks within a minute. A newer release shows a notice in the "
    "activity strip and enables Release page. A refused GitHub token, a rate limit or a "
    "token that cannot be read is such a failure: the status line names the cause.",
    "Settings and Documentation. Explanation for update_check_schedule.",
)

DETAIL_UPDATE_SAFETY = Message(
    "settings.details.update_safety",
    "BeatNeat announces new versions without downloading or installing them. SQLite updates"
    " can allow a source installation to update SQLite automatically. A BeatNeat installer "
    "is offered only for an immutable, final, digest-bound, attested release with the exact"
    " asset name, and opening it stays your choice (Release page); a pre-release is "
    "announced only. No file, tag, decision or database row of your library changes, no "
    "library data is sent, and the background server's scheduler never takes the database "
    "writer lease.",
    "Settings and Documentation. Explanation for update_check_schedule.",
)

DETAIL_COVER_READ = Message(
    "settings.details.cover_read",
    "Cover facts: files read at once sets how the separate job reads the files a scan did "
    "not record (FLAC, M4A and other formats, and files scanned with this off). After a "
    "scan, BeatNeat reads the rest when idle. It waits on battery power or during a "
    "full-screen game. You can also choose Read the rest now in Folder artwork.",
    "Settings and Documentation. Explanation for cover_facts_at_scan.",
)

DETAIL_REPORT_WHEN = Message(
    "settings.details.report_when",
    "On Monthly the server makes the report as an operation run on the chosen day and time,"
    " or soon after starting if it missed that time; Off leaves reports to Analytics on "
    "request. The report shows how often the proposals called confident were right in your "
    "latest decisions. Accuracy uses Review decisions, so Analytics filters pause while you"
    " read the report.",
    "Settings and Documentation. Explanation for accuracy_report_schedule.",
)

DETAIL_COMPACT_GROUP = Message(
    "settings.details.compact_group",
    "At this size or larger the middle shows just the selected copy. In smaller groups you "
    "can compare it with a copy you keep when the window is wide enough.",
    "Settings and Documentation. Explanation for duplicate_copies_compact_threshold.",
)

DETAIL_COMPACT_SMALL = Message(
    "settings.details.compact_small",
    "Show one copy at a time in smaller groups.",
    "Settings and Documentation. Explanation for duplicate_copies_compact_threshold.",
)

DETAIL_COMPACT_DEFAULT = Message(
    "settings.details.compact_default",
    "Compare two copies side by side in groups of up to five.",
    "Settings and Documentation. Explanation for duplicate_copies_compact_threshold.",
)

DETAIL_COMPACT_LARGE = Message(
    "settings.details.compact_large",
    "Compare two copies side by side in larger groups too.",
    "Settings and Documentation. Explanation for duplicate_copies_compact_threshold.",
)

DETAIL_COMPACT_LIMIT = Message(
    "settings.details.compact_limit",
    "Six copies. In smaller groups the kept copy can stay in view.",
    "Settings and Documentation. Explanation for duplicate_copies_compact_threshold.",
)

DETAIL_COMPACT_WINDOW = Message(
    "settings.details.compact_window",
    "A narrow window always shows one copy at a time.",
    "Settings and Documentation. Explanation for duplicate_copies_compact_threshold.",
)

DETAIL_COMPACT_EXAMPLE = Message(
    "settings.details.compact_example",
    "With the threshold at six, select the third copy to compare it with a keeper.",
    "Settings and Documentation. Explanation for duplicate_copies_compact_threshold.",
)

DETAIL_COMPACT_WHEN = Message(
    "settings.details.compact_when",
    "Lower it to give the selected copy more room.",
    "Settings and Documentation. Explanation for duplicate_copies_compact_threshold.",
)

DETAIL_REMEMBER_COPIES = Message(
    "settings.details.remember_copies",
    "Choose whether to remember extra copies and Not duplicates decisions.",
    "Settings and Documentation. Explanation for duplicate_copies_remember_exclusions.",
)

DETAIL_REMEMBER_ON = Message(
    "settings.details.remember_on",
    "Remember extra copies by default and save new Not duplicates decisions.",
    "Settings and Documentation. Explanation for duplicate_copies_remember_exclusions.",
)

DETAIL_REMEMBER_OFF = Message(
    "settings.details.remember_off",
    "Keep extra copies just this time unless you tick Don\u2019t suggest. Skip Not duplicates "
    "without saving.",
    "Settings and Documentation. Explanation for duplicate_copies_remember_exclusions.",
)

DETAIL_TRACK_DETAILS = Message(
    "settings.details.track_details",
    "The Library's Details button or Enter can open the pane during a session. Select a "
    "track to see its cover, pending changes and issues. Use Show full path for its "
    "location and All details for more facts. Select several tracks for a summary.",
    "Settings and Documentation. Explanation for library_track_details_open.",
)

DETAIL_CHART_CLICK = Message(
    "settings.details.chart_click",
    "Either way, the selected marks of one chart open together: the Library lists the "
    "tracks of any of them, and each mark becomes a chip there that you can remove on its "
    "own. A right-click, the Menu key, Shift+F10 or a long press opens the chart's menu. In"
    " the Genre explorer a click always selects, so that its analysis shows; a "
    "double-click, Enter or Show tracks opens the Library. The count beside the filters "
    "shows how many tracks match. Whole library marks figures that ignore the filters.",
    "Settings and Documentation. Explanation for analytics_chart_click.",
)

DETAIL_COVER_STORE = Message(
    "settings.details.cover_store",
    "Whether BeatNeat keeps the bytes of the reviewed covers it fetched and accepted in the"
    " reviewed-cover store (the `reviewed-covers` folder in the data folder, by SHA-256, at"
    " most 2 GB with the oldest removed first) and uses them later. Read by Full Auto's "
    "preview (the Full Auto preview), by every write that resolves a reviewed cover (Full "
    "Auto, the cover write, the cover-only write, the confirmed cover retry) and by cover "
    "embed preview, on every interface and also while Full Auto Process is off. Review "
    "needs this store to save a picture from the album or Saved covers as an album choice.",
    "Settings and Documentation. Explanation for full_auto_reviewed_cover_store.",
)

DETAIL_TAG_FIELDS = Message(
    "settings.details.tag_fields",
    "Edit tags groups fields under Song, Release and Credits. Release date accepts a year, "
    "a year and month or a full date. Maximum tracks per tag edit bounds one selection. "
    "Field write policies still apply, and writes need a recovery folder.",
    "Settings and Documentation. Explanation for tag_editor_enabled.",
)

DETAIL_TAG_LIMIT = Message(
    "settings.details.tag_limit",
    "The most selected tracks one tag edit can preview. An edit of up to 256 tracks is one "
    "batch. A larger edit is previewed and written in chunks of 256 on the job runner, with"
    " a percentage, an estimated time left, and Pause, Continue and Cancel. It still has "
    "one preview, one confirmation and one Undo for the whole edit. Library details shows "
    "this limit and a link to change it for larger selections.",
    "Settings and Documentation. Explanation for tag_editor_batch_size.",
)

DETAIL_RECOVERY_COUNT = Message(
    "settings.details.recovery_count",
    "Only enforced with Recovery capacity limit set to Limit by file count or Limit by "
    "files and disk space; it counts the files under Recovery folder, which Settings > "
    "Backups and recovery > Backups and Undo shows above Backups for Undo. Retention "
    "(Retention (days)) and Clear all backups lower the count.",
    "Settings and Documentation. Explanation for recovery_max_file_count.",
)

DETAIL_PROFILE_VALUES = Message(
    "settings.details.profile_values",
    "Which starting profile your settings are compared with. A profile gives a value to "
    "every portable setting: its own few values, and today's default for all the others. "
    "The profile menu above the Settings groups names the profile and counts the settings "
    "whose value differs from it; each of them is marked Changed from profile, and its "
    "Reset puts the profile's value back. Choosing another profile in the card sets that "
    "profile's values for every portable setting as unsaved changes: the save bar lists "
    "each one, old value to new, and nothing is saved until you press Save. Machine paths, "
    "keyring references, the speech add-on's machine settings and Network privacy are never"
    " part of a profile, so a profile never changes them. the settings presets lists the "
    "profiles, their values and what differs from the chosen one.",
    "Settings and Documentation. Explanation for settings_starting_profile.",
)

DETAIL_PROFILE_EXAMPLE = Message(
    "settings.details.profile_example",
    "With Recommended, set Retention (days) to 60. The profile row says 'Recommended · 1 "
    "changed'. Open See the changed settings. Reset puts 30 back as an unsaved change. "
    "Choosing Careful sets its nine values, and Backup retention becomes 90: the save bar "
    "lists the ten changes until you Save or Discard.",
    "Settings and Documentation. Explanation for settings_starting_profile.",
)

DETAIL_PROFILE_FILES = Message(
    "settings.details.profile_files",
    "Settings profiles (Export portable profile…, Import profile…) carry the chosen profile"
    " like every portable setting. A profile's values go through the same validated save as"
    " any other change: rules without a winner, the recovery limit and every other check "
    "still apply.",
    "Settings and Documentation. Explanation for settings_starting_profile.",
)

DETAIL_SQLITE_UPDATE = Message(
    "settings.details.sqlite_update",
    "Paced by Update checks (Only when I check runs it only from Check now in the SQLite "
    "row, Check for SQLite updates or `beatneat update-check --sqlite`). The library itself"
    " is SQLite library.",
    "Settings and Documentation. Explanation for sqlite_auto_update.",
)

DETAIL_MESSAGES: dict[str, tuple[Message, ...]] = {
    "albums_small_cover_min_pixels": (DETAIL_SMALL_COVER,),
    "update_check_schedule": (
        DETAIL_UPDATE_PERIOD,
        DETAIL_MANUAL_UPDATES,
        DETAIL_UPDATE_RESULT,
        DETAIL_UPDATE_SAFETY,
    ),
    "cover_facts_at_scan": (DETAIL_COVER_READ,),
    "accuracy_report_schedule": (DETAIL_REPORT_WHEN,),
    "duplicate_copies_compact_threshold": (
        DETAIL_COMPACT_GROUP,
        DETAIL_COMPACT_SMALL,
        DETAIL_COMPACT_DEFAULT,
        DETAIL_COMPACT_LARGE,
        DETAIL_COMPACT_LIMIT,
        DETAIL_COMPACT_WINDOW,
        DETAIL_COMPACT_EXAMPLE,
        DETAIL_COMPACT_WHEN,
    ),
    "duplicate_copies_remember_exclusions": (
        DETAIL_REMEMBER_COPIES,
        DETAIL_REMEMBER_ON,
        DETAIL_REMEMBER_OFF,
    ),
    "library_track_details_open": (DETAIL_TRACK_DETAILS,),
    "analytics_chart_click": (DETAIL_CHART_CLICK,),
    "full_auto_reviewed_cover_store": (DETAIL_COVER_STORE,),
    "tag_editor_enabled": (DETAIL_TAG_FIELDS,),
    "tag_editor_batch_size": (DETAIL_TAG_LIMIT,),
    "recovery_max_file_count": (DETAIL_RECOVERY_COUNT,),
    "settings_starting_profile": (
        DETAIL_PROFILE_VALUES,
        DETAIL_PROFILE_EXAMPLE,
        DETAIL_PROFILE_FILES,
    ),
    "sqlite_auto_update": (DETAIL_SQLITE_UPDATE,),
}
