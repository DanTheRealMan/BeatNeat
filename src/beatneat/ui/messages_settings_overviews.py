"""Saved settings summaries and their links. Render only when displayed."""

from beatneat.messages import Message

ACCESS = Message(
    "settings.overview.access",
    "The desktop, command line, API and MCP can request writes with full access. Playback "
    "access cannot write files.",
    "Settings, read-only overview.",
)
OVERVIEW_ACCURACY = Message(
    "settings.overview.accuracy",
    "Accuracy report",
    "Settings, read-only overview.",
)
ACOUSTID = Message(
    "settings.overview.acoustid",
    "AcoustID · sound fingerprint and duration · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
ACROSS = Message(
    "settings.overview.across",
    "Regroup across folders only when the album tags agree.",
    "Settings, read-only overview.",
)
OVERVIEW_ADD = Message(
    "settings.overview.add",
    "add both counts",
    "Settings, read-only overview.",
)
ADVANCED = Message(
    "settings.overview.advanced",
    "Advanced",
    "Settings, read-only overview.",
)
AI_IMAGE = Message(
    "settings.overview.ai_image",
    "Cover images for reading · {name}",
    "Settings, read-only overview.",
    fields={"name": "text"},
)
AI_NAMES = Message(
    "settings.overview.ai_names",
    "AI report · include file and folder names without full paths · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
AI_REPORT = Message(
    "settings.overview.ai_report",
    "AI report · tags, song length and research results · {name}",
    "Settings, read-only overview.",
    fields={"name": "text"},
)
ALBUM_FIRST = Message(
    "settings.overview.album_first",
    "Album choice favors the earliest artist album.",
    "Settings, read-only overview.",
)
ALBUMS = Message(
    "settings.overview.albums",
    "Various Artists decisions",
    "Settings, read-only overview.",
)
ALLOW = Message(
    "settings.overview.allow",
    "Full Auto may accept other compilations if the remaining checks pass.",
    "Settings, read-only overview.",
)
OVERVIEW_APPLY = Message(
    "settings.overview.apply",
    "Browser · request Apply after preview and confirmation · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
ASK = Message(
    "settings.overview.ask",
    "ask before merging",
    "Settings, read-only overview.",
)
ASSISTANT = Message(
    "settings.overview.assistant",
    "Assistant · {name} can receive tags after permission and cannot write files.",
    "Settings, read-only overview.",
    fields={"name": "text"},
)
ASSISTANT_OFF = Message(
    "settings.overview.assistant_off",
    "Assistant sharing · off",
    "Settings, read-only overview.",
)
ASSISTANT_SHOW = Message(
    "settings.overview.assistant_show",
    "Show the Assistant · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
AUTO_RESUME = Message(
    "settings.overview.auto_resume",
    "resume eligible runs automatically once writes are allowed",
    "Settings, read-only overview.",
)
AUTOMATIC = Message(
    "settings.overview.automatic",
    "Automatic sync follows eligible writes.",
    "Settings, read-only overview.",
)
BEST_EFFORT = Message(
    "settings.overview.best_effort",
    "Duplicate removal · try to transfer history and report what could not move.",
    "Settings, read-only overview.",
)
BLOCKED = Message(
    "settings.overview.blocked",
    "Separate editions or conflicting album tags block a batch merge. Plex merges have no "
    "automatic Undo.",
    "Settings, read-only overview.",
)
BROWSER_COVERS = Message(
    "settings.overview.browser_covers",
    "Browser · show small covers · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
BROWSER_JOBS = Message(
    "settings.overview.browser_jobs",
    "Browser · control eligible jobs, including writes · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
BROWSER_OFF = Message(
    "settings.overview.browser_off",
    "Browser Review · off",
    "Settings, read-only overview.",
)
BROWSER_PATHS = Message(
    "settings.overview.browser_paths",
    "Browser · show full paths · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
CARRY = Message(
    "settings.overview.carry",
    "Plex playlists · transfer fixed entries to the renamed or kept copy.",
    "Settings, read-only overview.",
)
CONTINUE = Message(
    "settings.overview.continue",
    "choose Continue",
    "Settings, read-only overview.",
)
CONTRIBUTIONS = Message(
    "settings.overview.contributions",
    "AcoustID contributions · send confirmed recording matches · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
CONVERT_TAGS = Message(
    "settings.overview.convert_tags",
    "convert when formats differ",
    "Settings, read-only overview.",
)
COOLDOWN = Message(
    "settings.overview.cooldown",
    "An online source can rest for up to {seconds} s after repeated failures.",
    "Settings, read-only overview.",
    fields={"seconds": "number"},
)
DECISIONS = Message(
    "settings.overview.decisions",
    "Browser Review · allow decisions",
    "Settings, read-only overview.",
)
DEEP = Message(
    "settings.overview.deep",
    "Deep check-up",
    "Settings, read-only overview.",
)
DESKTOP = Message(
    "settings.overview.desktop",
    "desktop",
    "Settings, read-only overview.",
)
DESKTOP_PAUSE = Message(
    "settings.overview.desktop_pause",
    "Closing the window pauses resumable desktop jobs at a safe point. Choose Continue when "
    "you return.",
    "Settings, read-only overview.",
)
DURING = Message(
    "settings.overview.during",
    "During overnight measurements",
    "Settings, read-only overview.",
)
EDITION_FIRST = Message(
    "settings.overview.edition_first",
    "Album choice favors the earliest dated edition that qualifies.",
    "Settings, read-only overview.",
)
OVERVIEW_EXACT = Message(
    "settings.overview.exact",
    "Full Auto needs an exact tag match to verify the original unchanged.",
    "Settings, read-only overview.",
)
FRAMES = Message(
    "settings.overview.frames",
    "Ratings and plays in file tags · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
FULL = Message(
    "settings.overview.full",
    "Share full access through a local file at server start · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
HELLO = Message(
    "settings.overview.hello",
    "verify with Windows Hello",
    "Settings, read-only overview.",
)
OVERVIEW_HELP = Message(
    "settings.overview.help",
    "Search Settings for Various Artists, split albums or listening history. Automation also "
    "shows Schedule, Privacy and access, and Pause and resume. Open any summary to see saved "
    "choices and go to their settings. Select 1 to 24 songs in Library, then open Various "
    "Artists decisions to see the saved release, Full Auto checks and Plex filing for each song.",
    "Settings, read-only overview.",
)
HIGHER = Message(
    "settings.overview.higher",
    "keep the higher value",
    "Settings, read-only overview.",
)
HISTORY_CLASS = Message(
    "settings.overview.history_class",
    "History goes to the kept copy of the same format class.",
    "Settings, read-only overview.",
)
HISTORY_TARGET = Message(
    "settings.overview.history_target",
    "History goes to the playlist target.",
    "Settings, read-only overview.",
)
HOLD = Message(
    "settings.overview.hold",
    "Full Auto holds unproven Various Artists compilations and chart series for Review.",
    "Settings, read-only overview.",
)
INSTALLS = Message(
    "settings.overview.installs",
    "Allow automation to install plugins and grant permissions after confirmation · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
INTAKE = Message(
    "settings.overview.intake",
    "New music",
    "Settings, read-only overview.",
)
KEPT = Message(
    "settings.overview.kept",
    "prefer the kept copy's rating",
    "Settings, read-only overview.",
)
OVERVIEW_LATER = Message(
    "settings.overview.later",
    "If a song debuted on a soundtrack or compilation, prefer its first later artist album.",
    "Settings, read-only overview.",
)
LATER_PASS = Message(
    "settings.overview.later_pass",
    "Leave deferred songs for a later research run.",
    "Settings, read-only overview.",
)
LISTENING = Message(
    "settings.overview.listening",
    "Playlists and listening history",
    "Settings, read-only overview.",
)
LOADING = Message(
    "settings.overview.loading",
    "Checking next runs…",
    "Settings, read-only overview.",
)
LOCAL_NO = Message(
    "settings.overview.local_no",
    "Rename or remove a duplicate · leave local playlist files unchanged.",
    "Settings, read-only overview.",
)
LOCAL_YES = Message(
    "settings.overview.local_yes",
    "Rename or remove a duplicate · update matching paths in supported playlist files.",
    "Settings, read-only overview.",
)
OVERVIEW_LOOKUP = Message(
    "settings.overview.lookup",
    "Music lookups · {state}. Apple and Cover Art Archive searches may receive artist and "
    "album names when allowed.",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
LOSSLESS = Message(
    "settings.overview.lossless",
    "prefer a lossless copy",
    "Settings, read-only overview.",
)
LOSSY = Message(
    "settings.overview.lossy",
    "prefer a lossy copy",
    "Settings, read-only overview.",
)
MANIFEST = Message(
    "settings.overview.manifest",
    "Library file check",
    "Settings, read-only overview.",
)
MANUAL = Message(
    "settings.overview.manual",
    "Manual sync waits for you. Automatic steps after writes are inactive.",
    "Settings, read-only overview.",
)
MERGE = Message(
    "settings.overview.merge",
    "merge eligible albums",
    "Settings, read-only overview.",
)
MOVE = Message(
    "settings.overview.move",
    "move misfiled songs to the album in their tags",
    "Settings, read-only overview.",
)
NAMES = Message(
    "settings.overview.names",
    "Assistant · file and folder names · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
NO_CARRY = Message(
    "settings.overview.no_carry",
    "Plex playlists · no transfer on rename. A listed copy can block removal.",
    "Settings, read-only overview.",
)
NO_CHECK = Message(
    "settings.overview.no_check",
    "no extra identity check",
    "Settings, read-only overview.",
)
NO_HISTORY = Message(
    "settings.overview.no_history",
    "Duplicate removal · history transfer is off.",
    "Settings, read-only overview.",
)
NO_RENAME = Message(
    "settings.overview.no_rename",
    "Rename · rely on Plex to recognize the same song and keep its history.",
    "Settings, read-only overview.",
)
NO_RETRY = Message(
    "settings.overview.no_retry",
    "No final retry wait while retries are off.",
    "Settings, read-only overview.",
)
NONE_DUE = Message(
    "settings.overview.none_due",
    "no next time set",
    "Settings, read-only overview.",
)
OFF = Message(
    "settings.overview.off",
    "off",
    "Settings, read-only overview.",
)
ON = Message(
    "settings.overview.on",
    "on",
    "Settings, read-only overview.",
)
OVERVIEW_OPEN = Message(
    "settings.overview.open",
    "Open",
    "Settings, read-only overview.",
)
ORIGINAL = Message(
    "settings.overview.original",
    "Keep a Various Artists debut on its soundtrack or compilation even if an artist album "
    "follows.",
    "Settings, read-only overview.",
)
OVERNIGHT = Message(
    "settings.overview.overnight",
    "Overnight measurements",
    "Settings, read-only overview.",
)
PATHS = Message(
    "settings.overview.paths",
    "Assistant · full paths with separate permission · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
PAUSE = Message(
    "settings.overview.pause",
    "Pause and resume",
    "Settings, read-only overview.",
)
PLAYBACK = Message(
    "settings.overview.playback",
    "Offer playback access at server start · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
PLAYLIST_TARGET = Message(
    "settings.overview.playlist_target",
    "Removed copy's playlist entries · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
PLAYS = Message(
    "settings.overview.plays",
    "Duplicate play counts · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
PLEX_DATA = Message(
    "settings.overview.plex_data",
    "Plex sync · tags, paths and covers · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
PLEX_STATE = Message(
    "settings.overview.plex_state",
    "Plex connection · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
PLUGIN_DEV = Message(
    "settings.overview.plugin_dev",
    "Allow development plugins · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
PLUGIN_GRANTS = Message(
    "settings.overview.plugin_grants",
    "Check each installed plugin's access to tags and other data.",
    "Settings, read-only overview.",
)
PLUGINS = Message(
    "settings.overview.plugins",
    "Plugins · {state}. Individual permissions control what each can read. Plugins propose "
    "changes for Review and cannot write files.",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
OVERVIEW_PREVIEW = Message(
    "settings.overview.preview",
    "A job that needs a fresh preview still waits for your confirmation.",
    "Settings, read-only overview.",
)
PRIVACY = Message(
    "settings.overview.privacy",
    "Privacy and access",
    "Settings, read-only overview.",
)
RATING = Message(
    "settings.overview.rating",
    "Duplicate ratings · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
RECOGNITION = Message(
    "settings.overview.recognition",
    "AudD · each audio excerpt needs your approval · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
REGROUP = Message(
    "settings.overview.regroup",
    "After a recheck and sync · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
REMOVED = Message(
    "settings.overview.removed",
    "prefer the removed copy's rating",
    "Settings, read-only overview.",
)
RENAME = Message(
    "settings.overview.rename",
    "Rename · transfer ratings and plays once Plex finds the new file.",
    "Settings, read-only overview.",
)
REPAIR = Message(
    "settings.overview.repair",
    "sync misfiled songs for repair, then follow the regrouping choice",
    "Settings, read-only overview.",
)
REPORT = Message(
    "settings.overview.report",
    "report only",
    "Settings, read-only overview.",
)
OVERVIEW_REQUIRED = Message(
    "settings.overview.required",
    "Duplicate removal · transfer ratings and plays or stop if the required transfer fails.",
    "Settings, read-only overview.",
)
RESEARCH_WAIT = Message(
    "settings.overview.research_wait",
    "Deep Research waits up to {seconds} s per song for a source before setting the song aside.",
    "Settings, read-only overview.",
    fields={"seconds": "number"},
)
RESTART = Message(
    "settings.overview.restart",
    "After a planned server restart and recovery · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
OVERVIEW_RETRY = Message(
    "settings.overview.retry",
    "Retry deferred songs once at the end of Deep Research. No Continue needed.",
    "Settings, read-only overview.",
)
RETRY_WAIT = Message(
    "settings.overview.retry_wait",
    "Wait up to {seconds} s for a source to recover before that retry.",
    "Settings, read-only overview.",
    fields={"seconds": "number"},
)
RETURNS = Message(
    "settings.overview.returns",
    "When all drives respond again · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
REWRITE = Message(
    "settings.overview.rewrite",
    "After rewriting old tags · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
OVERVIEW_SAME = Message(
    "settings.overview.same",
    "Regroup only within one folder.",
    "Settings, read-only overview.",
)
SAME_CLASS = Message(
    "settings.overview.same_class",
    "use the kept copy of the same format class",
    "Settings, read-only overview.",
)
SAME_TAGS = Message(
    "settings.overview.same_tags",
    "same tag format only",
    "Settings, read-only overview.",
)
OVERVIEW_SAVED = Message(
    "settings.overview.saved",
    "These are your saved choices. Open a setting to change it.",
    "Settings, read-only overview.",
)
OVERVIEW_SCAN = Message(
    "settings.overview.scan",
    "After a scan · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
SCHEDULE = Message(
    "settings.overview.schedule",
    "Schedule",
    "Settings, read-only overview.",
)
OVERVIEW_SCOPE = Message(
    "settings.overview.scope",
    "Permissions describe what may be shared. They do not show whether a service is connected.",
    "Settings, read-only overview.",
)
SERVER = Message(
    "settings.overview.server",
    "server",
    "Settings, read-only overview.",
)
SERVER_KEEP = Message(
    "settings.overview.server_keep",
    "Server jobs started here keep running when you close the window.",
    "Settings, read-only overview.",
)
SERVER_PAUSE = Message(
    "settings.overview.server_pause",
    "On close, pause eligible server jobs started here. Choose Continue to resume.",
    "Settings, read-only overview.",
)
SOURCE = Message(
    "settings.overview.source",
    "{name} · search using tags or release details · {state}",
    "Settings, read-only overview.",
    fields={"name": "text", "state": "text"},
)
SPLIT_BATCH = Message(
    "settings.overview.split_batch",
    "After a batch sync · {action} (same folder only).",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
SPLIT_SYNC = Message(
    "settings.overview.split_sync",
    "Splits created by a sync · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
SPLITS = Message(
    "settings.overview.splits",
    "Split albums in Plex",
    "Settings, read-only overview.",
)
SQLITE = Message(
    "settings.overview.sqlite",
    "SQLite updates",
    "Settings, read-only overview.",
)
TIMING = Message(
    "settings.overview.timing",
    "Next starts in local time, as on Home. Jobs may overlap if they start together or during "
    "overnight measurements. Other finish times are unknown.",
    "Settings, read-only overview.",
)
TOGETHER = Message(
    "settings.overview.together",
    "Same start as {jobs}",
    "Settings, read-only overview.",
    fields={"jobs": "text"},
)
OVERVIEW_UNAVAILABLE = Message(
    "settings.overview.unavailable",
    "Next runs unavailable. Reopen Schedule to try again.",
    "Settings, read-only overview.",
)
UPDATES = Message(
    "settings.overview.updates",
    "BeatNeat updates",
    "Settings, read-only overview.",
)
VA_ALL = Message(
    "settings.overview.va_all",
    "Include all albums tagged Various Artists in filing repairs.",
    "Settings, read-only overview.",
)
VA_DECIDED = Message(
    "settings.overview.va_decided",
    "Limit filing repairs to confirmed choices and listed exceptions.",
    "Settings, read-only overview.",
)
VA_ENFORCE = Message(
    "settings.overview.va_enforce",
    "Flag songs filed under another artist when the album tag says Various Artists.",
    "Settings, read-only overview.",
)
VA_OK = Message(
    "settings.overview.va_ok",
    "Plex check accepts a proven original filed and tagged as Various Artists.",
    "Settings, read-only overview.",
)
VA_REVIEW = Message(
    "settings.overview.va_review",
    "Plex check flags even a proven Various Artists original for Review.",
    "Settings, read-only overview.",
)
VA_TRACK = Message(
    "settings.overview.va_track",
    "Allow Plex to file a Various Artists song under the track artist.",
    "Settings, read-only overview.",
)
VERIFICATION = Message(
    "settings.overview.verification",
    "Browser Apply · {action}",
    "Settings, read-only overview.",
    fields={"action": "text"},
)
VERIFIED = Message(
    "settings.overview.verified",
    "merge verified splits in one folder",
    "Settings, read-only overview.",
)
VERIFY = Message(
    "settings.overview.verify",
    "Full Auto can keep a proven original despite small differences in punctuation or date.",
    "Settings, read-only overview.",
)
VERIFY_DESKTOP = Message(
    "settings.overview.verify_desktop",
    "verify in the desktop window",
    "Settings, read-only overview.",
)
VIEW_ONLY = Message(
    "settings.overview.view_only",
    "Browser Review · view only",
    "Settings, read-only overview.",
)
OVERVIEW_WAIT = Message(
    "settings.overview.wait",
    "Storage unavailable · check for up to {seconds} s before pausing at an item boundary.",
    "Settings, read-only overview.",
    fields={"seconds": "number"},
)
WINDOW = Message(
    "settings.overview.window",
    "Overnight window · {start} - {end}",
    "Settings, read-only overview.",
    fields={"start": "text", "end": "text"},
)
WRITER = Message(
    "settings.overview.writer",
    "desktop or server with write access",
    "Settings, read-only overview.",
)

SAVE_PROFILE = Message(
    "settings.overview.save_profile",
    "Save keeps your edits. The profile card counts changes from your starting profile.",
    "Settings, read-only overview.",
)

AT_TIME = Message(
    "settings.overview.at_time",
    "{job} · time · {time}",
    "Settings, read-only overview.",
    fields={"job": "text", "time": "text"},
)

END_TIME = Message(
    "settings.overview.end_time",
    "End measurements at {time}",
    "Settings, read-only overview.",
    fields={"time": "text"},
)

WEEKDAY = Message(
    "settings.overview.weekday",
    "Weekly file check · {day}",
    "Settings, read-only overview.",
    fields={"day": "text"},
)

MONTH_DAY = Message(
    "settings.overview.month_day",
    "Accuracy report · day {day} of the month",
    "Settings, read-only overview.",
    fields={"day": "text"},
)

GENRES = Message(
    "settings.overview.genres",
    "{name} · look up genres using tags · {state}",
    "Settings, read-only overview.",
    fields={"name": "text", "state": "text"},
)

CUSTOM = Message(
    "settings.overview.custom",
    "OpenAI-compatible service",
    "Settings, read-only overview.",
)

NO_PLEX = Message(
    "settings.overview.no_plex",
    "Plex is off. These choices apply when it is enabled.",
    "Settings, read-only overview.",
)

INACTIVE_TARGET = Message(
    "settings.overview.inactive_target",
    "Destination for duplicate history · transfer off",
    "Settings, read-only overview.",
)

RETRY_RULE = Message(
    "settings.overview.retry_rule",
    "After two identical research failures, wait for the file or app version to change.",
    "Settings, read-only overview.",
)

RETRY_EVERY = Message(
    "settings.overview.retry_every",
    "Repeated research failures · try again on every pass",
    "Settings, read-only overview.",
)

PLEX_PAUSE = Message(
    "settings.overview.plex_pause",
    "If Plex goes offline during a batch, the server pauses that step and resumes "
    "automatically when Plex responds.",
    "Settings, read-only overview.",
)

PLEX_FAIL = Message(
    "settings.overview.plex_fail",
    "Plex unavailable during a batch · fail that step instead of pausing.",
    "Settings, read-only overview.",
)
PLAYER_DATA = Message(
    "settings.overview.player_data",
    "{name} · mapped paths, ratings, plays and last played · {state}",
    "Settings, read-only overview.",
    fields={"name": "text", "state": "text"},
)
PLAYER_APPLY = Message(
    "settings.overview.player_apply",
    "{name} · send changes with each Apply · {state}",
    "Settings, read-only overview.",
    fields={"name": "text", "state": "text"},
)
PLAYER_FIELDS = Message(
    "settings.overview.player_fields",
    "JRiver · include my own fields · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
PRIVACY_KODI_HISTORY = Message(
    "settings.overview.kodi_history",
    "Kodi · restore listening history after a move · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
PLAYER_HISTORY = Message(
    "settings.overview.player_history",
    "JRiver and Kodi history copies",
    "Settings, read-only overview.",
)
PLAYER_RETRY = Message(
    "settings.overview.player_retry",
    "JRiver and Kodi retries",
    "Settings, read-only overview.",
)
RETRY_KODI = Message(
    "settings.overview.retry_kodi",
    "Kodi · choose when to send waiting changes",
    "Settings, read-only overview.",
)
CHECKS = Message(
    "settings.overview.checks",
    "Background checks have no fixed start. They may run alongside scheduled jobs.",
    "Settings, read-only overview.",
)
MONTHLY = Message(
    "settings.overview.monthly",
    "Monthly",
    "Settings, read-only overview.",
)
PLAY_CHECK = Message(
    "settings.overview.play_check",
    "Desktop or server · check hourly for the daily Plex plays update · {state}. "
    "Read all plays again between 02:00 and 06:30 · {cadence}",
    "Settings, read-only overview.",
    fields={"state": "text", "cadence": "text"},
)
NIGHT_CHECK = Message(
    "settings.overview.night_check",
    "Desktop or server · check pending Plex changes between {start} and {end} · {state}",
    "Settings, read-only overview.",
    fields={"start": "text", "end": "text", "state": "text"},
)
SWEEP = Message(
    "settings.overview.sweep",
    "Server · check Plex for changes after scans every 5 minutes · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
INDEX_CHECK = Message(
    "settings.overview.index_check",
    "Desktop · look for playlists every 6 hours when idle · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
SCHEDULE_SOUND_CHECK = Message(
    "settings.overview.sound_check",
    "Desktop or server · check for new songs in Sound workshop every 2 minutes · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
COPIES_CHECK = Message(
    "settings.overview.copies_check",
    "Desktop or server · renew the playlist copies you chose between {start} and {end}",
    "Settings, read-only overview.",
    fields={"start": "text", "end": "text"},
)
TAG_CHECK = Message(
    "settings.overview.tag_check",
    "Desktop or server · check for missing playlist tags every 5 minutes",
    "Settings, read-only overview.",
)
STATS_CHECK = Message(
    "settings.overview.stats_check",
    "Desktop or server · save library statistics daily, after scans and after changes settle",
    "Settings, read-only overview.",
)
IDLE_CHECK = Message(
    "settings.overview.idle_check",
    "Desktop · check library changes when idle · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
RULE_CHECK = Message(
    "settings.overview.rule_check",
    "Rescan when idle after a rule change · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
SCAN_CHECK = Message(
    "settings.overview.scan_check",
    "Server · ask Navidrome to scan after changes · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
RESTORED_CHECK = Message(
    "settings.overview.restored_check",
    "Desktop or server · check Plex for restored songs while waiting for ratings "
    "and plays · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
SCHEDULE_RUN_CHECK = Message(
    "settings.overview.run_check",
    "Server · check for expired run results at startup and hourly",
    "Settings, read-only overview.",
)
CACHE_CHECK = Message(
    "settings.overview.cache_check",
    "Desktop · check free space for the cache every 10 minutes",
    "Settings, read-only overview.",
)
EITHER = Message(
    "settings.overview.either",
    "desktop or server",
    "Settings, read-only overview.",
)
STORAGE_CHECK = Message(
    "settings.overview.storage_check",
    "Server · check for storage every 30 seconds to resume paused jobs · {state}",
    "Settings, read-only overview.",
    fields={"state": "text"},
)
SONG_BUTTON = Message(
    "settings.overview.song_button",
    "Explain selected songs",
    "Settings, read-only overview.",
)
SONG_SELECTION = Message(
    "settings.overview.song_selection",
    "Select 1 to 24 songs in Library first.",
    "Settings, read-only overview.",
)
SONG_SCOPE = Message(
    "settings.overview.song_scope",
    "Saved evidence only. Full Auto also checks the song and file before any change. Plex is "
    "not contacted.",
    "Settings, read-only overview.",
)
SONG_NOW = Message(
    "settings.overview.song_now",
    "Current album · {album} · {credit}",
    "Settings, read-only overview.",
    fields={"album": "text", "credit": "text"},
)
SONG_UNKNOWN = Message(
    "settings.overview.song_unknown",
    "No current release evidence. Check this song in Review before deciding.",
    "Settings, read-only overview.",
)
SONG_WINNER = Message(
    "settings.overview.song_winner",
    "Release and album artist · {album} · {credit}",
    "Settings, read-only overview.",
    fields={"album": "text", "credit": "text"},
)
SONG_LEADING = Message(
    "settings.overview.song_leading",
    "This is the leading saved match for the recording.",
    "Settings, read-only overview.",
)
SONG_APPROVED = Message(
    "settings.overview.song_approved",
    "Review already has an approval for this release.",
    "Settings, read-only overview.",
)
SONG_ORIGINAL = Message(
    "settings.overview.song_original",
    "Research found the original on a soundtrack or compilation.",
    "Settings, read-only overview.",
)
SONG_APPROVAL = Message(
    "settings.overview.song_approval",
    "Full Auto checks the saved approval before using it.",
    "Settings, read-only overview.",
)
SONG_COMPILATION = Message(
    "settings.overview.song_compilation",
    "Full Auto leaves this compilation for Review. It lacks proof of an original or belongs to "
    "a series.",
    "Settings, read-only overview.",
)
SONG_VERIFY = Message(
    "settings.overview.song_verify",
    "Full Auto can verify the current album. The names and dates agree within the allowed "
    "differences.",
    "Settings, read-only overview.",
)
SONG_EARLIER = Message(
    "settings.overview.song_earlier",
    "Full Auto keeps the soundtrack. The proposed album did not come first.",
    "Settings, read-only overview.",
)
SONG_SAME = Message(
    "settings.overview.song_same",
    "Full Auto can keep the current album. The proposal agrees.",
    "Settings, read-only overview.",
)
SONG_CHANGE = Message(
    "settings.overview.song_change",
    "Full Auto has evidence to change to the proposed album if the other checks pass.",
    "Settings, read-only overview.",
)
SONG_REVIEW = Message(
    "settings.overview.song_review",
    "Full Auto needs more evidence for this album or date. Check it in Review.",
    "Settings, read-only overview.",
)
SONG_FLAG = Message(
    "settings.overview.song_flag",
    "Plex check would flag this release under Various Artists.",
    "Settings, read-only overview.",
)
SONG_KEEP = Message(
    "settings.overview.song_keep",
    "Plex check would keep this release under Various Artists.",
    "Settings, read-only overview.",
)
SONG_UNSURE = Message(
    "settings.overview.song_unsure",
    "The album artist is missing. Plex filing is uncertain.",
    "Settings, read-only overview.",
)
SONG_FAILED = Message(
    "settings.overview.song_failed",
    "Could not read the selected songs. Select them again in Library.",
    "Settings, read-only overview.",
)
