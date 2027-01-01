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
    "Open Pinned settings to find and pin a setting on this computer. Select the profile "
    "change count to compare saved, profile and unsaved values. Reset changes only the "
    "selected setting until you save or discard.",
    "Settings, list help.",
)

MENU_NOTE = Message(
    "settings.places.menu_note",
    "When to show Duplicates in the menu.",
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
