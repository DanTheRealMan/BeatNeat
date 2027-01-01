"""English texts of the Plex and media server tools (0.9.9). ``review_messages.py`` offers them too.

Each text has a stable context that starts with ``tools.``, a note for the translator and typed
fields; its name starts with the tool's name. Render only at display time. The texts every tool
page shares are in ``messages_tools_shared.py``.

Put a tool's texts under its heading, so additions for other tools merge without a conflict.
"""

from __future__ import annotations

from beatneat.messages import Message

# Sync to Plex ------------------------------------------------------------------------------------

PLEX_SYNC_PREPARED = Message(
    "tools.plex_sync.prepared",
    "Plex is waiting for your review",
    "Home, a comparison is ready for review.",
)
PLEX_SYNC_AFTER_WRITES = Message(
    "tools.plex_sync.after_writes",
    "Songs BeatNeat changed",
    "Sync to Plex, scope opened from Home.",
)
PLEX_SYNC_WAITING_REVIEW = Message(
    "tools.plex_sync.waiting_review",
    "Open Sync to Plex to review the changed songs ({n}).",
    "Home, how many songs wait for approval.",
    fields={"n": "number"},
)
PLEX_SYNC_PREPARING = Message(
    "tools.plex_sync.preparing",
    "Comparing changed songs with Plex",
    "Home, preparing a comparison without sending.",
)
PLEX_SYNC_SUBTITLE = Message(
    "tools.plex_sync.subtitle",
    "Show in Plex what your files say",
    "Sync to Plex, header or start of the page.",
)
PLEX_SYNC_TRACKS_CARD = Message(
    "tools.plex_sync.tracks_card",
    "Selected in Library",
    "Sync to Plex, what to compare.",
)
PLEX_SYNC_TRACKS_NOTE = Message(
    "tools.plex_sync.tracks_note",
    "selected in Library",
    "Sync to Plex, small line on a card, after the number of tracks: 24 · selected in Library.",
)
PLEX_SYNC_TRACKS_NONE = Message(
    "tools.plex_sync.tracks_none",
    "Nothing is selected in Library",
    "Sync to Plex, what to compare.",
)
PLEX_SYNC_CHOSEN_FOLDERS = Message(
    "tools.plex_sync.chosen_folders",
    "Folders chosen in Library",
    "Sync to Plex, a card: what to compare.",
)
PLEX_SYNC_ALL_FOLDERS = Message(
    "tools.plex_sync.all_folders",
    "All scanned folders",
    "Sync to Plex, a card: what to compare.",
)
PLEX_SYNC_NO_FOLDERS = Message(
    "tools.plex_sync.no_folders",
    "No folder was scanned yet",
    "Sync to Plex, small line on a card: what to compare.",
)
PLEX_SYNC_MORE_FOLDERS = Message(
    "tools.plex_sync.more_folders",
    "{names} and {n} more",
    "Sync to Plex, small line on a card: the names of the folders to compare.",
    plural="{names} and {n} more",
    fields={"names": "text", "n": "number"},
)
PLEX_SYNC_NONE_SELECTED = Message(
    "tools.plex_sync.none_selected",
    "No tracks are listed because none are selected in Library.",
    "Sync to Plex, card in place of the list.",
)
PLEX_SYNC_UNSENT_CHANGES = Message(
    "tools.plex_sync.unsent_changes",
    "You left {n} change unticked.",
    "Sync to Plex, change left out on a song that was sent.",
    plural="You left {n} changes unticked.",
    fields={"n": "number"},
)
PLEX_SYNC_PAIR = Message(
    "tools.plex_sync.pair",
    "Plex moves a song only with Album and Album Artist together. Tick both changes or neither.",
    "Sync to Plex, one of the two changes for moving a song was left out.",
)
PLEX_SYNC_FILTERED = Message(
    "tools.plex_sync.filtered",
    "Library is filtered, but no tracks are selected for comparison.",
    "Sync to Plex, empty selection in a filtered view.",
)
PLEX_SYNC_STOP = Message(
    "tools.plex_sync.stop",
    "Stop now? What Plex already took over stays.",
    "Sync to Plex, question when stopping.",
)
PLEX_SYNC_SETTLING = Message(
    "tools.plex_sync.settling",
    "Plex is still taking over the changes.",
    "Sync to Plex, waiting for Plex.",
)
PLEX_SYNC_PROGRESS = Message(
    "tools.plex_sync.progress",
    "{done} of {total} · {percent}%",
    "Sync to Plex, progress in the current step.",
    fields={"done": "number", "total": "number", "percent": "number"},
)
PLEX_SYNC_ESTIMATING = Message(
    "tools.plex_sync.estimating",
    "Estimating time left…",
    "Sync to Plex, before the first time estimate.",
)
PLEX_SYNC_UPDATED = Message(
    "tools.plex_sync.updated",
    "Updated",
    "Sync to Plex, a track read back after an update.",
)
PLEX_SYNC_GO_TO_LIBRARY = Message(
    "tools.plex_sync.go_to_library",
    "Choose tracks in Library",
    "Sync to Plex, button of that card.",
)
PLEX_SYNC_LISTED_HERE = Message(
    "tools.plex_sync.listed_here",
    "The tracks you choose are listed here.",
    "Sync to Plex, the list before anything is chosen.",
)
PLEX_SYNC_READING_SONGS = Message(
    "tools.plex_sync.reading_songs",
    "Reading the list of tracks",
    "Sync to Plex, while the page reads what it is going to list.",
)
PLEX_SYNC_SONGS_SO_FAR = Message(
    "tools.plex_sync.songs_so_far",
    "{n} track so far",
    "Sync to Plex, while the page reads what it is going to list.",
    plural="{n} tracks so far",
    fields={"n": "number"},
)
PLEX_SYNC_MERGE_LEFT_OUT = Message(
    "tools.plex_sync.merge_left_out",
    "You chose to keep these albums separate in Plex.",
    "Sync to Plex, a split album left out of a confirmed update.",
)
PLEX_SYNC_FOLDERS_REQUIRED = Message(
    "tools.plex_sync.folders_required",
    "Choose at least one folder to scan in Plex.",
    "Sync to Plex, an empty or invalid list of folders.",
)
PLEX_SYNC_INCOMPLETE = Message(
    "tools.plex_sync.incomplete",
    "Some songs could not be compared. Compare again before sending changes.",
    "Sync to Plex, a part of a large comparison did not cover all its files.",
)
PLEX_SYNC_SONGS_FAILED = Message(
    "tools.plex_sync.songs_failed",
    "The list of tracks could not be read. {reason}",
    "Sync to Plex, card in place of the list. {reason} is the reason, a sentence of its own.",
    fields={"reason": "text"},
)
PLEX_SYNC_WAITING_N = Message(
    "tools.plex_sync.waiting_n",
    "{n} track, not compared yet",
    "Sync to Plex, headline before a comparison.",
    plural="{n} tracks, not compared yet",
    fields={"n": "number"},
)
PLEX_SYNC_SHORT = Message(
    "tools.plex_sync.short",
    "It takes less than a minute.",
    "Sync to Plex, after the headline: how long a comparison takes.",
)
PLEX_SYNC_MINUTES = Message(
    "tools.plex_sync.minutes",
    "It takes about {n} minute.",
    "Sync to Plex, after the headline: how long a comparison takes.",
    plural="It takes about {n} minutes.",
    fields={"n": "number"},
)
PLEX_SYNC_LIBRARY_CARD = Message(
    "tools.plex_sync.library_card",
    "The whole library",
    "Sync to Plex, what to compare.",
)
PLEX_SYNC_CHOOSE = Message(
    "tools.plex_sync.choose",
    "Select tracks in Library, or choose the folders.",
    "Sync to Plex, what to compare.",
)
PLEX_SYNC_NO_TRACKS = Message(
    "tools.plex_sync.no_tracks",
    "No tracks in these folders yet. Scan them in Library first.",
    "Sync to Plex, what to compare.",
)
PLEX_SYNC_NOT_COMPARED = Message(
    "tools.plex_sync.not_compared",
    "Not compared yet",
    "Sync to Plex, the line with the Compare button.",
)
PLEX_SYNC_START = Message(
    "tools.plex_sync.start",
    "Compare looks at your files as last scanned, and at Plex. It changes nothing.",
    "Sync to Plex, the line with the Compare button.",
)
PLEX_SYNC_COMPARE = Message(
    "tools.plex_sync.compare",
    "Compare with Plex",
    "Sync to Plex, the line with the Compare button.",
)
PLEX_SYNC_COMPARE_TRACKS = Message(
    "tools.plex_sync.compare_tracks",
    "Compare {n} track",
    "Sync to Plex, the line with the Compare button.",
    plural="Compare {n} tracks",
    fields={"n": "number"},
)
PLEX_SYNC_COMPARE_AGAIN = Message(
    "tools.plex_sync.compare_again",
    "Compare again",
    "Sync to Plex, the line with the Compare button.",
)
PLEX_SYNC_COMPARE_TIP = Message(
    "tools.plex_sync.compare_tip",
    "Reads your files and Plex. Nothing changes.",
    "Sync to Plex, the line with the Compare button.",
)
PLEX_SYNC_SETUP = Message(
    "tools.plex_sync.setup",
    "Set up Plex first.",
    "Sync to Plex, the line with the Compare button.",
)
PLEX_SYNC_UNTESTED = Message(
    "tools.plex_sync.untested",
    "BeatNeat hasn't reached your Plex server with these settings yet.",
    "Sync to Plex, card before the first connection test; its button starts the test.",
)
PLEX_SYNC_TEST = Message(
    "tools.plex_sync.test",
    "Test & Discover",
    "Sync to Plex, button of that card: the button of the same name in Settings.",
)
PLEX_SYNC_TESTING = Message(
    "tools.plex_sync.testing",
    "Testing the connection to Plex…",
    "Sync to Plex, card while the test runs.",
)
PLEX_SYNC_TESTED = Message(
    "tools.plex_sync.tested",
    "BeatNeat reached your Plex server.",
    "Sync to Plex, card after a good test.",
)
PLEX_SYNC_TEST_FAILED = Message(
    "tools.plex_sync.test_failed",
    "BeatNeat couldn't reach your Plex server. Check its address and token in Settings.",
    "Sync to Plex, card after a failed test.",
)
PLEX_SYNC_REFUSED = Message(
    "tools.plex_sync.refused",
    "Plex refused the saved token, so BeatNeat could not compare your tracks.",
    "Sync to Plex, card that stays until the connection works.",
)
PLEX_SYNC_NO_TOKEN = Message(
    "tools.plex_sync.no_token",
    "BeatNeat can't read the saved Plex token. Store it again in Settings.",
    "Sync to Plex, card that stays until the connection works.",
)
PLEX_SYNC_NO_LIBRARY = Message(
    "tools.plex_sync.no_library",
    "The saved music library isn't on this Plex server. Choose it again in Settings.",
    "Sync to Plex, card that stays until the connection works.",
)
PLEX_SYNC_NO_FOLDER = Message(
    "tools.plex_sync.no_folder",
    "BeatNeat cannot compare your tracks because this Plex library does not use {folder}.",
    "Sync to Plex, card that stays until the connection works. The folder is a path on the "
    "Plex server.",
    fields={"folder": "text"},
)
PLEX_SYNC_TEST_OTHER = Message(
    "tools.plex_sync.test_other",
    "Plex answered, but with another library or folder than the saved one. Look at them in "
    "Settings, then save.",
    "Sync to Plex, card after a test that found something else than the saved settings.",
)
PLEX_SYNC_PAUSED_UPDATE = Message(
    "tools.plex_sync.paused_update",
    "An automatic update of Plex is paused with {n} file left. Continue it, or only compare: "
    "nothing is sent then.",
    "Sync to Plex, card shown when Compare is clicked while an automatic update is paused.",
    plural="An automatic update of Plex is paused with {n} files left. Continue it, or only "
    "compare: nothing is sent then.",
    fields={"n": "number"},
)
PLEX_SYNC_CONTINUE_UPDATE = Message(
    "tools.plex_sync.continue_update",
    "Continue the update",
    "Sync to Plex, card shown when Compare is clicked while an automatic update is paused.",
)
PLEX_SYNC_COMPARE_ONLY = Message(
    "tools.plex_sync.compare_only",
    "Compare only",
    "Sync to Plex, card shown when Compare is clicked while an automatic update is paused.",
)
PLEX_SYNC_CONTINUED = Message(
    "tools.plex_sync.continued",
    "The automatic update goes on. Compare again when it has ended.",
    "Sync to Plex, card shown when Compare is clicked while an automatic update is paused.",
)
PLEX_SYNC_LOOK_ONLY = Message(
    "tools.plex_sync.look_only",
    "Only compared: an automatic update of Plex is paused. Continue or cancel it before you "
    "update Plex here.",
    "Sync to Plex, card shown when Compare is clicked while an automatic update is paused.",
)
PLEX_SYNC_COMPARING = Message(
    "tools.plex_sync.comparing",
    "Comparing with Plex",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_PLANNING_ALL = Message(
    "tools.plex_sync.planning_all",
    "Comparing once more before you confirm",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_PLANNING = Message(
    "tools.plex_sync.planning",
    "Comparing the {n} chosen track once more",
    "Sync to Plex, the running step.",
    plural="Comparing the {n} chosen tracks once more",
    fields={"n": "number"},
)
PLEX_SYNC_UPDATING = Message(
    "tools.plex_sync.updating",
    "Updating Plex",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_PAUSED = Message(
    "tools.plex_sync.paused",
    "Paused",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_PAUSED_NOTE = Message(
    "tools.plex_sync.paused_note",
    "Continue compares again and goes on with what is left.",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_PAUSE_TIP = Message(
    "tools.plex_sync.pause_tip",
    "Ends after the current request to Plex. Continue goes on with what is left.",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_CANCEL_TIP = Message(
    "tools.plex_sync.cancel_tip",
    "Ends after the current request to Plex. It asks first.",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_SENT = Message(
    "tools.plex_sync.sent",
    "This comparison was sent. Compare again to see what is left.",
    "Sync to Plex, bar with the Update button.",
)
PLEX_SYNC_CANCELLED = Message(
    "tools.plex_sync.cancelled",
    "Cancelled. Nothing was sent to Plex.",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_CANCELLED_ONLY = Message(
    "tools.plex_sync.cancelled_only",
    "Cancelled.",
    "Sync to Plex, card after a cancelled update. What was sent follows.",
)
PLEX_SYNC_STEP_CANCELLED = Message(
    "tools.plex_sync.step_cancelled",
    "Cancelled",
    "Sync to Plex, under the step at which a person cancelled the update.",
)
PLEX_SYNC_MATCHED_N = Message(
    "tools.plex_sync.matched_n",
    "Already matched in Plex ({n}).",
    "Sync to Plex, tracks that matched before a stopped update could send them.",
    fields={"n": "number"},
)
PLEX_SYNC_ROW_MATCHED = Message(
    "tools.plex_sync.row_matched",
    "Already matched in Plex",
    "Sync to Plex, a track that needed no change during a stopped update.",
)
PLEX_SYNC_SENT_N = Message(
    "tools.plex_sync.sent_n",
    "{n} track was sent to Plex.",
    "Sync to Plex, card after a cancelled update.",
    plural="{n} tracks were sent to Plex.",
    fields={"n": "number"},
)
PLEX_SYNC_PART_N = Message(
    "tools.plex_sync.part_n",
    "{n} track was sent in part.",
    "Sync to Plex, card after a cancelled update.",
    plural="{n} tracks were sent in part.",
    fields={"n": "number"},
)
PLEX_SYNC_UNSENT_N = Message(
    "tools.plex_sync.unsent_n",
    "{n} track was not sent.",
    "Sync to Plex, card after a cancelled update.",
    plural="{n} tracks were not sent.",
    fields={"n": "number"},
)
PLEX_SYNC_LOOK_AGAIN = Message(
    "tools.plex_sync.look_again",
    "Compare again to see what Plex took over.",
    "Sync to Plex, card after a cancelled update.",
)
PLEX_SYNC_ALBUM_UNKNOWN = Message(
    "tools.plex_sync.album_unknown",
    "Plex did not confirm which album this song is in. Compare again.",
    "Sync to Plex, the final check could not confirm the song's album.",
)
PLEX_SYNC_UNCONFIRMED = Message(
    "tools.plex_sync.unconfirmed",
    "Sent, but not confirmed. Compare again.",
    "Sync to Plex, a request without a matching read from Plex.",
)
PLEX_SYNC_VERIFIED = Message(
    "tools.plex_sync.verified",
    "Sent and checked in Plex",
    "Sync to Plex, a change read back from Plex.",
)
PLEX_SYNC_COVER_HELD = Message(
    "tools.plex_sync.cover_held",
    "Cover not sent. Check the album in Plex and compare again.",
    "Sync to Plex, the confirmed album could not be verified before upload.",
)
PLEX_SYNC_ROW_SENT = Message(
    "tools.plex_sync.row_sent",
    "Sent to Plex",
    "Sync to Plex, what became of a track in a cancelled update.",
)
PLEX_SYNC_ROW_PART = Message(
    "tools.plex_sync.row_part",
    "Sent in part",
    "Sync to Plex, what became of a track in a cancelled update.",
)
PLEX_SYNC_SKIPPED = Message(
    "tools.plex_sync.skipped",
    "Skipped",
    "Sync to Plex, a difference left out of the update.",
)
PLEX_SYNC_ROW_UNSENT = Message(
    "tools.plex_sync.row_unsent",
    "Not sent",
    "Sync to Plex, what became of a track in a cancelled update.",
)
PLEX_SYNC_CANCELLED_SENT = Message(
    "tools.plex_sync.cancelled_sent",
    "Cancelled. Plex keeps what it already received.",
    "Sync to Plex, the running step.",
)
PLEX_SYNC_STOPPED_PART = Message(
    "tools.plex_sync.stopped_part",
    "The update stopped before it finished, so Plex may have only some of the changes. "
    "Compare again to see what is left.",
    "Sync to Plex, red card after an update that failed.",
)
PLEX_SYNC_SERVER_LOST = Message(
    "tools.plex_sync.server_lost",
    "The connection to the background server was lost. It may have gone on: look in "
    "Activity, then compare again.",
    "Sync to Plex, red card after an update that failed.",
)
PLEX_SYNC_FOUND_IN = Message(
    "tools.plex_sync.found_in",
    "{changes} in {tracks}",
    "Sync to Plex, changes and the tracks they affect.",
    fields={"changes": "text", "tracks": "text"},
)
PLEX_SYNC_FOUND = Message(
    "tools.plex_sync.found",
    "{n} track would change in Plex",
    "Sync to Plex, headline after a comparison.",
    plural="{n} tracks would change in Plex",
    fields={"n": "number"},
)
PLEX_SYNC_SCANS_ONLY = Message(
    "tools.plex_sync.scans_only",
    "The tags already match. Plex can scan the {n} folder for new tracks.",
    "Sync to Plex, headline after a comparison.",
    plural="The tags already match. Plex can scan the {n} folders for new tracks.",
    fields={"n": "number"},
)
PLEX_SYNC_SCANS_PART = Message(
    "tools.plex_sync.scans_part",
    "Nothing to update. Plex can scan the {n} folder for new tracks.",
    "Sync to Plex, headline after a comparison. Used when a part was not compared, or "
    "Plex keeps other values.",
    plural="Nothing to update. Plex can scan the {n} folders for new tracks.",
    fields={"n": "number"},
)
PLEX_SYNC_MATCHES = Message(
    "tools.plex_sync.matches",
    "Plex already matches your {n} track. There is nothing to send.",
    "Sync to Plex, headline after a comparison.",
    plural="Plex already matches your {n} tracks. There is nothing to send.",
    fields={"n": "number"},
)
PLEX_SYNC_MATCHES_PART = Message(
    "tools.plex_sync.matches_part",
    "Plex matches the {n} track that was compared in full.",
    "Sync to Plex, headline after a comparison. The number of the others follows.",
    plural="Plex matches the {n} tracks that were compared in full.",
    fields={"n": "number"},
)
PLEX_SYNC_NOT_COMPARED_N = Message(
    "tools.plex_sync.not_compared_n",
    "{n} track could not be compared in full.",
    "Sync to Plex, headline after a comparison.",
    plural="{n} tracks could not be compared in full.",
    fields={"n": "number"},
)
PLEX_SYNC_AWAY_N = Message(
    "tools.plex_sync.away_n",
    "{n} file could not be reached at the last scan.",
    "Sync to Plex, headline after a comparison.",
    plural="{n} files could not be reached at the last scan.",
    fields={"n": "number"},
)
PLEX_SYNC_UNSCANNED_N = Message(
    "tools.plex_sync.unscanned_n",
    "{n} folder needs a scan first: songs can be missing here.",
    "Sync to Plex, headline after a comparison.",
    plural="{n} folders need a scan first: songs can be missing here.",
    fields={"n": "number"},
)
PLEX_SYNC_NOTHING_LEFT = Message(
    "tools.plex_sync.nothing_left",
    "There is nothing to send.",
    "Sync to Plex, headline after a comparison.",
)
PLEX_SYNC_APART_N = Message(
    "tools.plex_sync.apart_n",
    "{n} artist needs Plex artist items.",
    "Sync to Plex, under the headline. Plex artist items is the name of another tool.",
    plural="{n} artists need Plex artist items.",
    fields={"n": "number"},
)
PLEX_SYNC_OTHER_COVERS_N = Message(
    "tools.plex_sync.other_covers_n",
    "{n} track has another cover than its album.",
    "Sync to Plex, under the headline.",
    plural="{n} tracks have another cover than their album.",
    fields={"n": "number"},
)
PLEX_SYNC_NOTHING_KEPT = Message(
    "tools.plex_sync.nothing_kept",
    "Nothing to send. Plex keeps its own value for {n} track.",
    "Sync to Plex, headline after a comparison.",
    plural="Nothing to send. Plex keeps its own value for {n} tracks.",
    fields={"n": "number"},
)
PLEX_SYNC_KEEPS = Message(
    "tools.plex_sync.keeps",
    "Plex keeps its own value for {n} track.",
    "Sync to Plex, headline after a comparison.",
    plural="Plex keeps its own value for {n} tracks.",
    fields={"n": "number"},
)
PLEX_SYNC_NOTHING_SENT = Message(
    "tools.plex_sync.nothing_sent",
    "Nothing to send: tag updates to Plex are off in Settings.",
    "Sync to Plex, headline after a comparison.",
)
PLEX_SYNC_READ_AT = Message(
    "tools.plex_sync.read_at",
    "{n} track compared at {time}",
    "Sync to Plex, headline after a comparison.",
    plural="{n} tracks compared at {time}",
    fields={"n": "number", "time": "text"},
)
PLEX_SYNC_UPDATES_OFF = Message(
    "tools.plex_sync.updates_off",
    "Tag updates to Plex are off (“Reconciliation” in Settings), so Plex keeps its values.",
    "Sync to Plex, headline after a comparison. The quoted name is a row in "
    "Settings that stands in English in every language.",
)
PLEX_SYNC_TABLE = Message(
    "tools.plex_sync.table",
    "Choose the changes to send to Plex",
    "Sync to Plex, column of the list of differences.",
)
PLEX_SYNC_SEARCH = Message(
    "tools.plex_sync.search",
    "Find a track",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_SEARCH_NONE = Message(
    "tools.plex_sync.search_none",
    "No row matches these words.",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_WOULD_CHANGE = Message(
    "tools.plex_sync.would_change",
    "Would change",
    "Sync to Plex, filter above the list: every change.",
)
PLEX_SYNC_MATCHING = Message(
    "tools.plex_sync.matching",
    "Matches",
    "Sync to Plex, filter above the list, and the state of a track: Plex shows it as the "
    "file says.",
)
PLEX_SYNC_MATCHING_TIP = Message(
    "tools.plex_sync.matching_tip",
    "Plex shows these tracks as your files say.",
    "Sync to Plex, filter above the list.",
)
PLEX_SYNC_WHY_MATCHES = Message(
    "tools.plex_sync.why_matches",
    "Plex shows this track as your file says.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_COLUMN_NAME = Message(
    "tools.plex_sync.column_name",
    "File",
    "Sync to Plex, column of the list of tracks: the name of the file.",
)
PLEX_SYNC_COLUMN_STATE = Message(
    "tools.plex_sync.column_state",
    "State",
    "Sync to Plex, column of the list of tracks: Matches, or Not compared yet.",
)
PLEX_SYNC_ALBUM_ARTIST = Message(
    "tools.plex_sync.album_artist",
    "Album artist",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_DATE = Message(
    "tools.plex_sync.date",
    "Date",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_COVER = Message(
    "tools.plex_sync.cover",
    "Cover",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_NEW = Message(
    "tools.plex_sync.new",
    "Not in Plex yet",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_SPLIT = Message(
    "tools.plex_sync.split",
    "Split album",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_ARTIST_ITEM = Message(
    "tools.plex_sync.artist_item",
    "Plex artist",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_APART = Message(
    "tools.plex_sync.apart",
    "Needs Plex artist items",
    "Sync to Plex: filter above the list, and what a sync can't change. Plex artist items is the "
    "name of another tool.",
)
PLEX_SYNC_APART_TIP = Message(
    "tools.plex_sync.apart_tip",
    "Artists that Plex shows under a name of its own. A sync can't change that.",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_OTHER_COVER = Message(
    "tools.plex_sync.other_cover",
    "Has another cover",
    "Sync to Plex: filter above the list, for files whose album has another cover.",
)
PLEX_SYNC_OTHER_COVER_TIP = Message(
    "tools.plex_sync.other_cover_tip",
    "Plex has one cover for an album. These files carry another one, which is never sent.",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_KEPT = Message(
    "tools.plex_sync.kept",
    "Kept in Plex",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_KEPT_TIP = Message(
    "tools.plex_sync.kept_tip",
    "The update leaves these as they are.",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_UNREAD = Message(
    "tools.plex_sync.unread",
    "Not compared yet",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_UNREAD_TIP = Message(
    "tools.plex_sync.unread_tip",
    "These could not be compared in full. Each says why.",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_TAGS = Message(
    "tools.plex_sync.tags",
    "Tags",
    "Sync to Plex, column Field: all tags of the file.",
)
PLEX_SYNC_FOLDER = Message(
    "tools.plex_sync.folder",
    "Folder",
    "Sync to Plex, column Field: the row is a folder, not a track.",
)
PLEX_SYNC_NEEDS = Message(
    "tools.plex_sync.needs",
    "Needs you",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_COLUMN_TRACK = Message(
    "tools.plex_sync.column_track",
    "Track",
    "Sync to Plex, column of the list of differences.",
)
PLEX_SYNC_COLUMN_FIELD = Message(
    "tools.plex_sync.column_field",
    "Field",
    "Sync to Plex, column of the list of differences.",
)
PLEX_SYNC_COLUMN_FILE = Message(
    "tools.plex_sync.column_file",
    "In your file",
    "Sync to Plex, column of the list of differences.",
)
PLEX_SYNC_COLUMN_PLEX = Message(
    "tools.plex_sync.column_plex",
    "In Plex now",
    "Sync to Plex, column of the list of differences.",
)
PLEX_SYNC_COLUMN_AFTER = Message(
    "tools.plex_sync.column_after",
    "After sync",
    "Sync to Plex, column of the list of differences.",
)
PLEX_SYNC_COLUMN_REASON = Message(
    "tools.plex_sync.column_reason",
    "What to know",
    "Sync to Plex, column of the list of differences.",
)
PLEX_SYNC_SAME_TRACK = Message(
    "tools.plex_sync.same_track",
    "same track",
    "Sync to Plex, column of the list of differences.",
)
PLEX_SYNC_TRACKS = Message(
    "tools.plex_sync.tracks",
    "{n} track",
    "Sync to Plex, a value in the list of differences.",
    plural="{n} tracks",
    fields={"n": "number"},
)
PLEX_SYNC_COVER_FILE = Message(
    "tools.plex_sync.cover_file",
    "Cover in the file",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_COVER_NONE = Message(
    "tools.plex_sync.cover_none",
    "No cover",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_COVER_PLEX = Message(
    "tools.plex_sync.cover_plex",
    "A cover",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_COVER_OTHER = Message(
    "tools.plex_sync.cover_other",
    "Another picture",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_COVER_LOST = Message(
    "tools.plex_sync.cover_lost",
    "A cover Plex can't load",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_COVER_AFTER = Message(
    "tools.plex_sync.cover_after",
    "The file's cover, for the whole album",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_NEW_PLEX = Message(
    "tools.plex_sync.new_plex",
    "Not listed",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_NEW_SEVERAL = Message(
    "tools.plex_sync.new_several",
    "Listed more than once",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_NEW_OTHER = Message(
    "tools.plex_sync.new_other",
    "Another file",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_NEW_AFTER = Message(
    "tools.plex_sync.new_after",
    "Scan folder, then update",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_NEW_AFTER_SCAN = Message(
    "tools.plex_sync.new_after_scan",
    "Scan folder",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_SPLIT_ONE = Message(
    "tools.plex_sync.split_one",
    "One album",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_SPLIT_MANY = Message(
    "tools.plex_sync.split_many",
    "{n} albums",
    "Sync to Plex, a value in the list of differences.",
    plural="{n} albums",
    fields={"n": "number"},
)
PLEX_SYNC_ALBUM_COVER = Message(
    "tools.plex_sync.album_cover",
    "The album's cover",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_ONE_COVER = Message(
    "tools.plex_sync.one_cover",
    "Stays: an album has one cover",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_KEPT_BLANK = Message(
    "tools.plex_sync.kept_blank",
    "Kept: blank in your file",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_KEPT_OFF = Message(
    "tools.plex_sync.kept_off",
    "Kept: tag updates are off",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_KEPT_UNDECIDED = Message(
    "tools.plex_sync.kept_undecided",
    "Kept: not decided yet",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_UNREADABLE = Message(
    "tools.plex_sync.unreadable",
    "File not readable",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_UNSCANNED_FILE = Message(
    "tools.plex_sync.unscanned_file",
    "Not scanned yet",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_NOT_FOUND = Message(
    "tools.plex_sync.not_found",
    "File not found",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_REST_N = Message(
    "tools.plex_sync.rest_n",
    "{n} track is not compared yet.",
    "Sync to Plex, headline after a comparison that was stopped.",
    plural="{n} tracks are not compared yet.",
    fields={"n": "number"},
)
PLEX_SYNC_STOPPED_EARLY = Message(
    "tools.plex_sync.stopped_early",
    "The comparison was stopped. What it found is listed, and you can update Plex with it.",
    "Sync to Plex, card after a comparison of many tracks that was stopped.",
)
PLEX_SYNC_LISTED_SO_FAR = Message(
    "tools.plex_sync.listed_so_far",
    "What was found until then is listed, and you can update Plex with it.",
    "Sync to Plex, card after a comparison of many tracks that failed: stands after the reason.",
)
PLEX_SYNC_COMPARE_REST = Message(
    "tools.plex_sync.compare_rest",
    "Compare the other {n} track",
    "Sync to Plex, button: goes on with a comparison that was stopped.",
    plural="Compare the other {n} tracks",
    fields={"n": "number"},
)
PLEX_SYNC_UPDATE_STOPPED = Message(
    "tools.plex_sync.update_stopped",
    "The update stopped before it was done.",
    "Sync to Plex, headline after an update of many tracks that failed.",
)
PLEX_SYNC_STEP_AGAIN = Message(
    "tools.plex_sync.step_again",
    "Compares the albums once more, a part at a time. What changed meanwhile is left out.",
    "Sync to Plex, confirmation of an update of many tracks: the first step.",
)
PLEX_SYNC_NOT_REACHED = Message(
    "tools.plex_sync.not_reached",
    "File out of reach",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_COVER_UNREAD = Message(
    "tools.plex_sync.cover_unread",
    "Cover not compared",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_NO_ANSWER = Message(
    "tools.plex_sync.no_answer",
    "No answer from Plex",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_UNSCANNED_FOLDER = Message(
    "tools.plex_sync.unscanned_folder",
    "Needs a scan first",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_NOT_READ_BACK = Message(
    "tools.plex_sync.not_read_back",
    "Not read back",
    "Sync to Plex, in the column After sync of a row the update leaves alone.",
)
PLEX_SYNC_WHY_FIELD = Message(
    "tools.plex_sync.why_field",
    "Plex shows something else than your file. The update sends your file's value and locks it, "
    "so Plex keeps it.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_CLEAR = Message(
    "tools.plex_sync.why_clear",
    "Your file has no value here. Your setting for blank values clears it in Plex too.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_COVER = Message(
    "tools.plex_sync.why_cover",
    "Plex has one cover per album. If the song changes albums, compare again before sending "
    "the cover.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_ALBUM_WAITS = Message(
    "tools.plex_sync.album_waits",
    "Plex needs Album and Album Artist together. Both stay as they are in Plex.",
    "Sync to Plex, an album change waits for its artist.",
)
PLEX_SYNC_STEP_COMPARE = Message(
    "tools.plex_sync.step_compare",
    "Step 1 of 2 · Comparing",
    "Sync to Plex, checking again before sending.",
)
PLEX_SYNC_STEP_SENDING = Message(
    "tools.plex_sync.step_sending",
    "Step 2 of 2 · Sending and checking",
    "Sync to Plex, sending after a new comparison.",
)
PLEX_SYNC_WHY_ALBUM = Message(
    "tools.plex_sync.why_album",
    "Plex files this track under another album. The update moves it to the album in your file: "
    "the one Plex already shows, or a new one. Tracks that are not sent stay where they are.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_JOINS = Message(
    "tools.plex_sync.joins",
    "joins the album {album} already in Plex",
    "Sync to Plex, after the new value in the list of differences.",
    fields={"album": "text"},
)
PLEX_SYNC_WHY_NEW = Message(
    "tools.plex_sync.why_new",
    "Plex scans the folder first. BeatNeat can then send the file's tags. Compare again to "
    "choose a cover for the album.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_SEVERAL = Message(
    "tools.plex_sync.why_several",
    "Plex lists this file more than once, so BeatNeat can't tell which entry to update. Remove "
    "the extra one in Plex.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_OTHER = Message(
    "tools.plex_sync.why_other",
    "Plex shows another file at this place. Check the folder mapping in the Plex settings.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_SPLIT = Message(
    "tools.plex_sync.why_split",
    "Plex shows this album {n} times, with some of its tracks in each. The update merges them. "
    "Plex has no Undo for that.",
    "Sync to Plex, why the selected row is listed.",
    plural="Plex shows this album {n} times, with some of its tracks in each. The update merges "
    "them. Plex has no Undo for that.",
    fields={"n": "number"},
)
PLEX_SYNC_WHY_APART = Message(
    "tools.plex_sync.why_apart",
    "Plex shows this artist under a name of its own. A sync can't change that: Plex finds the "
    "same artist again and keeps its name. Plex artist items gives it the name in your files.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_COVER_FILE = Message(
    "tools.plex_sync.why_cover_file",
    "Plex has one cover for an album. This album's cover is the one in its folder's cover file. "
    "This file carries another one.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_COVER_MOST = Message(
    "tools.plex_sync.why_cover_most",
    "Plex has one cover for an album. This album's cover is the one that most of its files carry: "
    "{n} of {total}. This file carries another one.",
    "Sync to Plex, why the selected row is listed.",
    plural="Plex has one cover for an album. This album's cover is the one that most of its files "
    "carry: {n} of {total}. This file carries another one.",
    fields={"n": "number", "total": "number"},
)
PLEX_SYNC_WHY_COVER_PLEX = Message(
    "tools.plex_sync.why_cover_plex",
    "Plex has one cover for an album. No cover is in more of this album's files than another, so "
    "the one that Plex shows stays. This file carries another one.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_COVER_FIRST = Message(
    "tools.plex_sync.why_cover_first",
    "Plex has one cover for an album. No cover is in more of this album's files than another, so "
    "the first file's is used. This file carries another one.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_OPEN_ARTISTS = Message(
    "tools.plex_sync.open_artists",
    "Open Plex artist items",
    "Sync to Plex, button for an artist that a sync can't change. It opens that tool.",
)
PLEX_SYNC_OPEN_FOLDER_ART = Message(
    "tools.plex_sync.open_folder_art",
    "Open Folder artwork",
    "Sync to Plex, button for a file with another cover than its album. It opens that tool.",
)
PLEX_SYNC_WRITE_COVER = Message(
    "tools.plex_sync.write_cover",
    "Write a cover",
    "Sync to Plex, button for a file with another cover than its album. It opens that tool.",
)
PLEX_SYNC_WHY_SENT = Message(
    "tools.plex_sync.why_sent",
    "Plex accepted all changes of this track before you cancelled. Compare again to see whether "
    "it shows them.",
    "Sync to Plex, why the selected row is listed after a cancelled update.",
)
PLEX_SYNC_WHY_PART = Message(
    "tools.plex_sync.why_part",
    "Plex accepted some changes of this track before you cancelled, not all of them. Compare "
    "again to see what is left.",
    "Sync to Plex, why the selected row is listed after a cancelled update.",
)
PLEX_SYNC_WHY_UNSENT = Message(
    "tools.plex_sync.why_unsent",
    "You cancelled before Plex got anything for this track.",
    "Sync to Plex, why the selected row is listed after a cancelled update.",
)
PLEX_SYNC_WHY_KEPT = Message(
    "tools.plex_sync.why_kept",
    "Your file has no value here, so Plex keeps its own.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_UNDECIDED = Message(
    "tools.plex_sync.why_undecided",
    "Your file says Various Artists, but nobody confirmed that yet, so Plex keeps its "
    "own album artist. Research the track or confirm its tags in Review.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_UNREADABLE = Message(
    "tools.plex_sync.why_unreadable",
    "The last scan could not read this file, so its tags were not compared. Scan it "
    "again in Library.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_UNSCANNED_FILE = Message(
    "tools.plex_sync.why_unscanned_file",
    "This file was not scanned yet, so its tags were not compared. Scan it in Library, "
    "then compare again.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_NOT_FOUND = Message(
    "tools.plex_sync.why_not_found",
    "The last scan did not find this file, so it was not compared. If it is back, scan "
    "its folder again.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_ALBUM_UNREAD = Message(
    "tools.plex_sync.why_album_unread",
    "Plex could not list the songs on this album, so its cover was not checked. "
    "Compare again later.",
    "Sync to Plex, why the album cover waits.",
)
PLEX_SYNC_WHY_NOT_REACHED = Message(
    "tools.plex_sync.why_not_reached",
    "The last scan could not reach this file, so it was not compared. Connect its drive or "
    "server, then scan its folder again.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_COVER_UNREAD = Message(
    "tools.plex_sync.why_cover_unread",
    "The cover in your file or the one in Plex could not be read, so the two were not "
    "compared. Compare again later.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_NO_ANSWER = Message(
    "tools.plex_sync.why_no_answer",
    "Plex gave no answer about the artist it lists this track under. Compare again later.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_UNSCANNED_FOLDER = Message(
    "tools.plex_sync.why_unscanned_folder",
    "No scan has read this whole folder yet, or a new version finds more kinds of files, so "
    "songs can be missing here. Scan it in Library, then compare again.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_NOT_READ_BACK = Message(
    "tools.plex_sync.why_not_read_back",
    "The update ended before BeatNeat read this track back from Plex. Compare again to see it.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_WHY_OFF = Message(
    "tools.plex_sync.why_off",
    "Tag updates to Plex are off (“Reconciliation” in Settings), so Plex keeps this value.",
    "Sync to Plex, why the selected row is listed. The quoted name is a row in "
    "Settings that stands in English in every language.",
)
PLEX_SYNC_WHY_NEEDS = Message(
    "tools.plex_sync.why_needs",
    "The update ran, but this file still needs you.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_COMPARED = Message(
    "tools.plex_sync.compared",
    "Compared",
    "Sync to Plex, small line beside the selected row.",
)
PLEX_SYNC_BLANKS = Message(
    "tools.plex_sync.blanks",
    "Blank values",
    "Sync to Plex, small line beside the selected row.",
)
PLEX_SYNC_BLANKS_KEEP = Message(
    "tools.plex_sync.blanks_keep",
    "Plex keeps its value",
    "Sync to Plex, small line beside the selected row.",
)
PLEX_SYNC_BLANKS_CLEAR = Message(
    "tools.plex_sync.blanks_clear",
    "Album and date are cleared",
    "Sync to Plex, small line beside the selected row.",
)
PLEX_SYNC_PLEX_ITEM = Message(
    "tools.plex_sync.plex_item",
    "Plex item number",
    "Sync to Plex, small line beside the selected row.",
)
PLEX_SYNC_PLEX_PATH = Message(
    "tools.plex_sync.plex_path",
    "Path in Plex",
    "Sync to Plex, small line beside the selected row.",
)
PLEX_SYNC_PLEX_FOUND = Message(
    "tools.plex_sync.plex_found",
    "How it was found",
    "Sync to Plex, small line beside the selected row.",
)
PLEX_SYNC_PLEX_ARTIST_NOW = Message(
    "tools.plex_sync.plex_artist_now",
    "Artist in Plex",
    "Sync to Plex, small line beside the selected row.",
)
PLEX_SYNC_CHOSEN = Message(
    "tools.plex_sync.chosen",
    "{chosen} of {n} track chosen",
    "Sync to Plex, bar with the Update button.",
    plural="{chosen} of {n} tracks chosen",
    fields={"n": "number", "chosen": "number"},
)
PLEX_SYNC_CHANGES = Message(
    "tools.plex_sync.changes",
    "{n} change",
    "Sync to Plex, bar with the Update button.",
    plural="{n} changes",
    fields={"n": "number"},
)
PLEX_SYNC_UPDATE = Message(
    "tools.plex_sync.update",
    "Update Plex…",
    "Sync to Plex, bar with the Update button.",
)
PLEX_SYNC_UPDATE_TRACKS = Message(
    "tools.plex_sync.update_tracks",
    "Update Plex for {n} track…",
    "Sync to Plex, bar with the Update button.",
    plural="Update Plex for {n} tracks…",
    fields={"n": "number"},
)
PLEX_SYNC_SCAN_FOLDERS = Message(
    "tools.plex_sync.scan_folders",
    "Scan {n} folder in Plex…",
    "Sync to Plex, bar with the Update button.",
    plural="Scan {n} folders in Plex…",
    fields={"n": "number"},
)
PLEX_SYNC_SENDS = Message(
    "tools.plex_sync.sends",
    "Plex gets only these fields, locked so it keeps them. Your music files never change.",
    "Sync to Plex, bar with the Update button.",
)
PLEX_SYNC_SENDS_NOTHING = Message(
    "tools.plex_sync.sends_nothing",
    "Plex only scans the folders. Your music files never change.",
    "Sync to Plex, bar with the Update button.",
)
PLEX_SYNC_WAITS = Message(
    "tools.plex_sync.waits",
    "{n} track waits until Plex has scanned its folder.",
    "Sync to Plex, bar with the Update button.",
    plural="{n} tracks wait until Plex has scanned their folders.",
    fields={"n": "number"},
)
PLEX_SYNC_CHOOSE_TRACKS = Message(
    "tools.plex_sync.choose_tracks",
    "Tick the changes to send to Plex.",
    "Sync to Plex, bar with the Update button.",
)
PLEX_SYNC_COMPARE_FIRST = Message(
    "tools.plex_sync.compare_first",
    "Compare first to see what would change.",
    "Sync to Plex, bar with the Update button.",
)
PLEX_SYNC_CONFIRM = Message(
    "tools.plex_sync.confirm",
    "Update Plex for {n} track",
    "Sync to Plex, the one confirmation before Plex changes.",
    plural="Update Plex for {n} tracks",
    fields={"n": "number"},
)
PLEX_SYNC_CONFIRM_SCAN = Message(
    "tools.plex_sync.confirm_scan",
    "Scan {n} folder in Plex",
    "Sync to Plex, the one confirmation before Plex changes.",
    plural="Scan {n} folders in Plex",
    fields={"n": "number"},
)
PLEX_SYNC_CONFIRM_BUTTON = Message(
    "tools.plex_sync.confirm_button",
    "Update Plex",
    "Sync to Plex, the one confirmation before Plex changes.",
)
PLEX_SYNC_CONFIRM_BUTTON_SCAN = Message(
    "tools.plex_sync.confirm_button_scan",
    "Scan in Plex",
    "Sync to Plex, the one confirmation before Plex changes.",
)
PLEX_SYNC_CONFIRM_CHANGES = Message(
    "tools.plex_sync.confirm_changes",
    "{n} change in Plex, locked so Plex keeps it.",
    "Sync to Plex, the one confirmation before Plex changes.",
    plural="{n} changes in Plex, locked so Plex keeps them.",
    fields={"n": "number"},
)
PLEX_SYNC_CONFIRM_NEW = Message(
    "tools.plex_sync.confirm_new",
    "{n} track is not in Plex yet: BeatNeat asks Plex to scan its folder, waits, then updates it.",
    "Sync to Plex, the one confirmation before Plex changes.",
    plural="{n} tracks are not in Plex yet: BeatNeat asks Plex to scan their folders, waits, then "
    "updates them.",
    fields={"n": "number"},
)
PLEX_SYNC_CONFIRM_NEW_SCAN = Message(
    "tools.plex_sync.confirm_new_scan",
    "{n} track is not in Plex yet: BeatNeat asks Plex to scan its folder and waits.",
    "Sync to Plex, the one confirmation before Plex changes.",
    plural="{n} tracks are not in Plex yet: BeatNeat asks Plex to scan their folders and waits.",
    fields={"n": "number"},
)
PLEX_SYNC_CONFIRM_FOLDERS = Message(
    "tools.plex_sync.confirm_folders",
    "Plex scans {n} folder first.",
    "Sync to Plex, the one confirmation before Plex changes.",
    plural="Plex scans {n} folders first.",
    fields={"n": "number"},
)
PLEX_SYNC_CONFIRM_MATCH = Message(
    "tools.plex_sync.confirm_match",
    "If Plex's online match gives one of the changed artists another name, BeatNeat takes that "
    "match off.",
    "Sync to Plex, the one confirmation before Plex changes.",
)
PLEX_SYNC_CONFIRM_ONLY = Message(
    "tools.plex_sync.confirm_only",
    "Only Plex changes. Your music files and Plex's own library settings stay as they are.",
    "Sync to Plex, the one confirmation before Plex changes.",
)
PLEX_SYNC_NO_UNDO = Message(
    "tools.plex_sync.no_undo",
    "Activity can undo verified fields and their locks. Covers and merges stay as they are.",
    "Sync to Plex, the one confirmation before Plex changes.",
)
PLEX_SYNC_STEP_SCAN = Message(
    "tools.plex_sync.step_scan",
    "Plex scans only the requested folders.",
    "Sync to Plex, confirmation, one step under How this is done.",
)
PLEX_SYNC_STEP_SEND = Message(
    "tools.plex_sync.step_send",
    "BeatNeat sends only the listed fields and locks them in Plex.",
    "Sync to Plex, confirmation, one step under How this is done.",
)
PLEX_SYNC_STEP_READ = Message(
    "tools.plex_sync.step_read",
    "BeatNeat reads every track back from Plex.",
    "Sync to Plex, confirmation, one step under How this is done.",
)
PLEX_SYNC_STEP_ACTIVITY = Message(
    "tools.plex_sync.step_activity",
    "Activity keeps what was sent.",
    "Sync to Plex, confirmation, one step under How this is done.",
)
PLEX_SYNC_KEEPS_FILES = Message(
    "tools.plex_sync.keeps_files",
    "Your music files",
    "Sync to Plex, the one confirmation before Plex changes.",
)
PLEX_SYNC_KEEPS_SETTINGS = Message(
    "tools.plex_sync.keeps_settings",
    "Plex's library settings",
    "Sync to Plex, the one confirmation before Plex changes.",
)
PLEX_SYNC_DONE = Message(
    "tools.plex_sync.done",
    "Plex confirmed the chosen changes for {n} track.",
    "Sync to Plex, card after an update.",
    plural="Plex confirmed the chosen changes for {n} tracks.",
    fields={"n": "number"},
)
PLEX_SYNC_DONE_PART = Message(
    "tools.plex_sync.done_part",
    "Plex confirmed the chosen changes for {confirmed} of {n} track.",
    "Sync to Plex, only some of the chosen tracks could be confirmed.",
    plural="Plex confirmed the chosen changes for {confirmed} of {n} tracks.",
    fields={"confirmed": "number", "n": "number"},
)
PLEX_SYNC_DONE_NONE = Message(
    "tools.plex_sync.done_none",
    "Plex does not show these tracks as your files say yet.",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_DONE_READ = Message(
    "tools.plex_sync.done_read",
    "Read back from Plex at {time}.",
    "Sync to Plex, card after an update.",
    fields={"time": "text"},
)
PLEX_SYNC_DONE_NEEDS = Message(
    "tools.plex_sync.done_needs",
    "{n} needs you.",
    "Sync to Plex, card after an update.",
    plural="{n} need you.",
    fields={"n": "number"},
)
PLEX_SYNC_DONE_UNREAD = Message(
    "tools.plex_sync.done_unread",
    "{n} track could not be read back in full.",
    "Sync to Plex, card after an update.",
    plural="{n} tracks could not be read back in full.",
    fields={"n": "number"},
)
PLEX_SYNC_FINISHED_PART = Message(
    "tools.plex_sync.finished_part",
    "Plex Sync finished · {n} track could not be read back in full",
    "Status line after a sync of Plex.",
    plural="Plex Sync finished · {n} tracks could not be read back in full",
    fields={"n": "number"},
)
PLEX_SYNC_LINE_VERIFIED = Message(
    "tools.plex_sync.line_verified",
    "Plex Sync verified",
    "Status line after a sync of Plex, first part. The counts follow, for example: 2 root scans.",
)
PLEX_SYNC_LINE_NEEDS = Message(
    "tools.plex_sync.line_needs",
    "Plex Sync finished, but {n} track still needs you",
    "Status line after a sync of Plex, first part. The counts follow, for example: 2 root scans.",
    plural="Plex Sync finished, but {n} tracks still need you",
    fields={"n": "number"},
)
PLEX_SYNC_LINE_FINISHED = Message(
    "tools.plex_sync.line_finished",
    "Plex Sync finished",
    "Status line after a sync of Plex whose requests partly failed, first part. The counts follow.",
)
PLEX_SYNC_LINE_SENT = Message(
    "tools.plex_sync.line_sent",
    "Plex Sync cancelled · Plex already has {counts}",
    "Status line after a cancelled sync of Plex. The counts: 2 root scans, 1 artwork refresh.",
    fields={"counts": "text"},
)
PLEX_SYNC_COUNT_SCANS = Message(
    "tools.plex_sync.count_scans",
    "{n} folder scanned",
    "Status line after a sync of Plex, one of its counts. Counts name the work done.",
    plural="{n} folders scanned",
    fields={"n": "number"},
)
PLEX_SYNC_COUNT_UPDATES = Message(
    "tools.plex_sync.count_updates",
    "{n} song updated",
    "Status line after a sync of Plex, one of its counts. Counts name the work done.",
    plural="{n} songs updated",
    fields={"n": "number"},
)
PLEX_SYNC_COUNT_ARTWORK = Message(
    "tools.plex_sync.count_artwork",
    "{n} cover refreshed",
    "Status line after a sync of Plex, one of its counts. Counts name the work done.",
    plural="{n} covers refreshed",
    fields={"n": "number"},
)
PLEX_SYNC_COUNT_FALLBACK = Message(
    "tools.plex_sync.count_fallback",
    "{n} extra library scan",
    "Status line after a sync of Plex, one of its counts. Counts name the work done.",
    plural="{n} extra library scans",
    fields={"n": "number"},
)
PLEX_SYNC_COUNT_FAILED = Message(
    "tools.plex_sync.count_failed",
    "{n} request failure",
    "Status line after a sync of Plex, one of its counts. Counts name the work done.",
    plural="{n} request failures",
    fields={"n": "number"},
)
PLEX_SYNC_COUNT_FORMER = Message(
    "tools.plex_sync.count_former",
    "{n} former folder scan",
    "Status line after a sync of Plex: scans of the folders that moved files left.",
    plural="{n} former folder scans",
    fields={"n": "number"},
)
PLEX_SYNC_SENT_UPDATES = Message(
    "tools.plex_sync.sent_updates",
    "{n} direct update completed.",
    "Notice after a sync of Plex that needs you, first sentence.",
    plural="{n} direct updates completed.",
    fields={"n": "number"},
)
PLEX_SYNC_STILL_DIFFERS = Message(
    "tools.plex_sync.still_differs",
    "{n} track is still missing or different in Plex.",
    "Notice after a sync of Plex that needs you.",
    plural="{n} tracks are still missing or different in Plex.",
    fields={"n": "number"},
)
PLEX_SYNC_KEEPS_STEPS = Message(
    "tools.plex_sync.keeps_steps",
    "Activity keeps the operation. The first affected tracks and what to do are below.",
    "Notice after a sync of Plex that needs you, last sentence before the list of tracks.",
)
PLEX_SYNC_DONE_FAILED = Message(
    "tools.plex_sync.done_failed",
    "{n} request to Plex failed.",
    "Sync to Plex, card after an update.",
    plural="{n} requests to Plex failed.",
    fields={"n": "number"},
)
PLEX_SYNC_DONE_KEPT = Message(
    "tools.plex_sync.done_kept",
    "Activity shows which fields you can undo.",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_DONE_LIST = Message(
    "tools.plex_sync.done_list",
    "{n} result needs you",
    "Sync to Plex, card after an update.",
    plural="{n} results need you",
    fields={"n": "number"},
)
PLEX_SYNC_DONE_CLEAR = Message(
    "tools.plex_sync.done_clear",
    "Nothing needs you.",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_UNTICKED_CHANGED = Message(
    "tools.plex_sync.unticked_changed",
    "Plex changed the unticked field “{field}”. Compare again.",
    "Sync to Plex, result for a field left unticked.",
    fields={"field": "text"},
)
PLEX_SYNC_UNTICKED_UNKNOWN = Message(
    "tools.plex_sync.unticked_unknown",
    "BeatNeat could not check whether Plex kept “{field}” unchanged. Compare again.",
    "Sync to Plex, result for a field left unticked.",
    fields={"field": "text"},
)
PLEX_SYNC_SCAN_RISK = Message(
    "tools.plex_sync.scan_risk",
    "When Plex scans this folder, it may also read these unticked fields "
    "from the file for “{track}” — {fields}.",
    "Sync to Plex, confirmation before a folder scan.",
    fields={"track": "text", "fields": "text"},
)
PLEX_SYNC_STEP_ARTIST = Message(
    "tools.plex_sync.step_artist",
    "Plex is checking the artist details.",
    "Sync to Plex, progress while checking an artist.",
)
PLEX_SYNC_STEP_DONE = Message(
    "tools.plex_sync.step_done",
    "Read back from Plex",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_TRY_AGAIN = Message(
    "tools.plex_sync.try_again",
    "Try again",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_OPEN_SETTINGS = Message(
    "tools.plex_sync.open_settings",
    "Open Plex settings",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_OPEN_REVIEW = Message(
    "tools.plex_sync.open_review",
    "Open in Review",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_OPEN_REVIEW_TIP = Message(
    "tools.plex_sync.open_review_tip",
    "Shows this song in Review, where you can fix its tags.",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_LOG = Message(
    "tools.plex_sync.log",
    "Show every step",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_COVERS_TOGETHER = Message(
    "tools.plex_sync.covers_together",
    "{n} cover rows of {album} go together.",
    "Sync to Plex, why cover rows are ticked together.",
    fields={"n": "number", "album": "text"},
)
PLEX_SYNC_MERGES_TICKED = Message(
    "tools.plex_sync.merges_ticked",
    "Merges {n} split album. Plex has no Undo for a merge.",
    "Sync to Plex, bar with the Update button.",
    plural="Merges {n} split albums. Plex has no Undo for a merge.",
    fields={"n": "number"},
)
PLEX_SYNC_MERGES_OTHERS = Message(
    "tools.plex_sync.merges_others",
    "{n} split album is not ticked.",
    "Sync to Plex, bar with the Update button.",
    plural="{n} split albums are not ticked.",
    fields={"n": "number"},
)
PLEX_SYNC_PARTED = Message(
    "tools.plex_sync.parted",
    "Only some tracks of {n} album get another album or album artist, so Plex shows it apart.",
    "Sync to Plex, bar with the Update button.",
    plural="Only some tracks of {n} albums get another album or album artist, so Plex shows "
    "them apart.",
    fields={"n": "number"},
)
PLEX_SYNC_NO_FOLDER_SCAN = Message(
    "tools.plex_sync.no_folder_scan",
    "Plex scans the folders only when every change is ticked.",
    "Sync to Plex, bar with the Update button.",
)
PLEX_SYNC_FOLDERS_NOT_SCANNED = Message(
    "tools.plex_sync.folders_not_scanned",
    "Plex does not scan the folders this time, because not every change is sent.",
    "Sync to Plex, the one confirmation before Plex changes.",
)
PLEX_SYNC_SOME_FOLDERS = Message(
    "tools.plex_sync.some_folders",
    "Plex scans every folder only when every change is ticked.",
    "Sync to Plex, bar with the Update button. Some folders are scanned: those of new tracks.",
)
PLEX_SYNC_FOLDERS_PART = Message(
    "tools.plex_sync.folders_part",
    "Plex scans only {n} folder this time, because not every change is sent.",
    "Sync to Plex, the one confirmation before Plex changes.",
    plural="Plex scans only {n} folders this time, because not every change is sent.",
    fields={"n": "number"},
)
PLEX_SYNC_BAR_NO_UNDO = Message(
    "tools.plex_sync.bar_no_undo",
    "Activity can undo verified fields.",
    "Sync to Plex, bar with the Update button.",
)
PLEX_SYNC_MERGES_UNTICKED = Message(
    "tools.plex_sync.merges_unticked",
    "{n} split album is not ticked: Plex has no Undo for a merge.",
    "Sync to Plex, bar with the Update button.",
    plural="{n} split albums are not ticked: Plex has no Undo for a merge.",
    fields={"n": "number"},
)
PLEX_SYNC_CONFIRM_MERGES = Message(
    "tools.plex_sync.confirm_merges",
    "{n} split album is merged into one.",
    "Sync to Plex, the one confirmation before Plex changes.",
    plural="{n} split albums are merged, each into one.",
    fields={"n": "number"},
)
PLEX_SYNC_LEFT_NOTHING = Message(
    "tools.plex_sync.left_nothing",
    "Nothing was sent to Plex.",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_LEFT_TRACKS = Message(
    "tools.plex_sync.left_tracks",
    "{n} track is left out: it changed since the comparison.",
    "Sync to Plex, card after an update.",
    plural="{n} tracks are left out: they changed since the comparison.",
    fields={"n": "number"},
)
PLEX_SYNC_LIST_UNSTABLE = Message(
    "tools.plex_sync.list_unstable",
    "The list kept changing. BeatNeat skipped the remaining changes. Compare again.",
    "Sync to Plex, why an update stopped after repeated comparisons.",
)
PLEX_SYNC_LEFT_UNREAD = Message(
    "tools.plex_sync.left_unread",
    "{n} track is left out: it could not be compared again.",
    "Sync to Plex, card after an update.",
    plural="{n} tracks are left out: they could not be compared again.",
    fields={"n": "number"},
)
PLEX_SYNC_LEFT_AWAY = Message(
    "tools.plex_sync.left_away",
    "{n} track is left out: its file could not be reached.",
    "Sync to Plex, card after an update.",
    plural="{n} tracks are left out: their files could not be reached.",
    fields={"n": "number"},
)
PLEX_SYNC_LEFT_ALBUMS = Message(
    "tools.plex_sync.left_albums",
    "{n} split album is left out: it changed since the comparison.",
    "Sync to Plex, card after an update.",
    plural="{n} split albums are left out: they changed since the comparison.",
    fields={"n": "number"},
)
PLEX_SYNC_LEFT_UNLISTED = Message(
    "tools.plex_sync.left_unlisted",
    "{n} track is left out: its change is newer than the list. Compare again to see it.",
    "Sync to Plex, card after an update.",
    plural="{n} tracks are left out: their changes are newer than the list. Compare again to see "
    "them.",
    fields={"n": "number"},
)
PLEX_SYNC_ALREADY = Message(
    "tools.plex_sync.already",
    "Plex already matches the {n} ticked track. The other changes are still listed.",
    "Sync to Plex, card after an update.",
    plural="Plex already matches the {n} ticked tracks. The other changes are still listed.",
    fields={"n": "number"},
)
PLEX_SYNC_NEW_LIST = Message(
    "tools.plex_sync.new_list",
    "Nothing was sent to Plex. This list is new: something changed since the last comparison.",
    "Sync to Plex, card after an update.",
)
PLEX_SYNC_LEFT = Message(
    "tools.plex_sync.left",
    "Left out",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_LEFT_REASON = Message(
    "tools.plex_sync.left_reason",
    "Changed since the comparison",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_WHY_LEFT = Message(
    "tools.plex_sync.why_left",
    "The file or Plex changed after the comparison, so the update left this out. Compare again to "
    "see it.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_UNREAD_AGAIN = Message(
    "tools.plex_sync.unread_again",
    "Could not be compared again",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_WHY_UNREAD_AGAIN = Message(
    "tools.plex_sync.why_unread_again",
    "This track could not be compared once more before the update, so the update left it "
    "out. Compare again later.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_DONE_SPLIT = Message(
    "tools.plex_sync.done_split",
    "{n} album is still split.",
    "Sync to Plex, card after an update.",
    plural="{n} albums are still split.",
    fields={"n": "number"},
)
PLEX_SYNC_TOGETHER = Message(
    "tools.plex_sync.together",
    "Plex split {n} album when its artist or title changed; BeatNeat put it back together.",
    "Sync to Plex, card after an update, and Activity.",
    plural="Plex split {n} albums when their artist or title changed; BeatNeat put them back "
    "together.",
    fields={"n": "number"},
)
PLEX_SYNC_IN_PIECES = Message(
    "tools.plex_sync.in_pieces",
    "Plex split {n} album. Compare again to put it together.",
    "Sync to Plex, card after an update, and Activity.",
    plural="Plex split {n} albums. Compare again to put them together.",
    fields={"n": "number"},
)
PLEX_SYNC_IN_PIECES_DATES = Message(
    "tools.plex_sync.in_pieces_dates",
    "Plex split {n} album. BeatNeat doesn't merge it, because the dates of its songs differ or are "
    "missing. Give them one date, then compare again.",
    "Sync to Plex, card after an update, and Activity: BeatNeat merges only albums of one date.",
    plural="Plex split {n} albums. BeatNeat doesn't merge them, because the dates of their songs "
    "differ or are missing. Give the songs of each album one date, then compare again.",
    fields={"n": "number"},
)
PLEX_SYNC_OWN_ALBUM = Message(
    "tools.plex_sync.own_album",
    "Plex keeps {n} song in an album of its own. Compare again to put it with its album.",
    "Sync to Plex, card after an update, and Activity: the songs did not join the album that is "
    "already in Plex.",
    plural="Plex keeps {n} songs in an album of their own. Compare again to put them together.",
    fields={"n": "number"},
)
PLEX_SYNC_OWN_ALBUM_DATE = Message(
    "tools.plex_sync.own_album_date",
    "Plex keeps {n} song in an album of its own. BeatNeat doesn't put it with its album, because "
    "the dates differ or are missing. Give them one date, then compare again.",
    "Sync to Plex, card after an update, and Activity: BeatNeat merges only albums of one date.",
    plural="Plex keeps {n} songs in an album of their own. BeatNeat doesn't put them with their "
    "album, because the dates differ or are missing. Give the songs of each album one date, then "
    "compare again.",
    fields={"n": "number"},
)
PLEX_SYNC_STILL_SPLIT = Message(
    "tools.plex_sync.still_split",
    "Still split",
    "Sync to Plex, filter above the list of differences.",
)
PLEX_SYNC_STILL_SPLIT_REASON = Message(
    "tools.plex_sync.still_split_reason",
    "Plex still shows this album more than once",
    "Sync to Plex, a value in the list of differences.",
)
PLEX_SYNC_WHY_STILL_SPLIT = Message(
    "tools.plex_sync.why_still_split",
    "The update did not merge this album. Show every step has the reason.",
    "Sync to Plex, why the selected row is listed.",
)
PLEX_SYNC_TRACK_OR_ALBUM = Message(
    "tools.plex_sync.track_or_album",
    "Track or album",
    "Sync to Plex, the one confirmation before Plex changes.",
)

# Plex artist items -------------------------------------------------------------------------------

PLEX_ARTISTS_SUBTITLE = Message(
    "tools.plex_artists.subtitle",
    "Artists in Plex that disagree with their tracks",
    "Plex artist items, the line below the title.",
)
PLEX_ARTISTS_START = Message(
    "tools.plex_artists.start",
    "Check reads every artist in Plex and compares it with the tags of its tracks. Nothing "
    "changes.",
    "Plex artist items, before the first check.",
)
PLEX_ARTISTS_NAMES = Message(
    "tools.plex_artists.names",
    "Artists",
    "Plex artist items, caption of the field for artist names.",
)
PLEX_ARTISTS_NAMES_HINT = Message(
    "tools.plex_artists.names_hint",
    "Every artist in Plex, or names with ; between them",
    "Plex artist items, in the empty field for artist names. Keep the semicolon.",
)
PLEX_ARTISTS_NAMES_TIP = Message(
    "tools.plex_artists.names_tip",
    "Checks only the artists whose name contains what you type. Put a semicolon between two names.",
    "Plex artist items, tip of the field for artist names.",
)
PLEX_ARTISTS_EVERY = Message(
    "tools.plex_artists.every",
    "Every artist in Plex",
    "Plex artist items, the scope when no name is typed.",
)
PLEX_ARTISTS_SHOW = Message(
    "tools.plex_artists.show",
    "Show",
    "Plex artist items, spoken name of the filter chips.",
)
PLEX_ARTISTS_ALL = Message(
    "tools.plex_artists.all",
    "To repair",
    "Plex artist items, filter chip.",
)
PLEX_ARTISTS_MERGES = Message(
    "tools.plex_artists.merges",
    "Merge duplicates",
    "Plex artist items, filter chip: artists that Plex lists more than once.",
)
PLEX_ARTISTS_MERGES_TIP = Message(
    "tools.plex_artists.merges_tip",
    "Artists that Plex lists more than once. A merge has no Undo.",
    "Plex artist items, tip of a filter chip.",
)
PLEX_ARTISTS_TITLE = Message(
    "tools.plex_artists.title",
    "Title spelled differently",
    "Plex artist items, filter chip and what is wrong with an artist.",
)
PLEX_ARTISTS_OTHER = Message(
    "tools.plex_artists.other",
    "Holds another act's tracks",
    "Plex artist items, filter chip and what is wrong with an artist.",
)
PLEX_ARTISTS_SEVERAL = Message(
    "tools.plex_artists.several",
    "Several acts",
    "Plex artist items, filter chip: the item holds tracks of several artists.",
)
PLEX_ARTISTS_LEFT = Message(
    "tools.plex_artists.left",
    "Not repaired here",
    "Plex artist items, filter chip.",
)
PLEX_ARTISTS_AGREE = Message(
    "tools.plex_artists.agree",
    "Agree",
    "Plex artist items, filter chip: artist items that agree with their tracks.",
)
PLEX_ARTISTS_FIND = Message(
    "tools.plex_artists.find",
    "Find an artist",
    "Plex artist items, field above the results that narrows the list at once.",
)
PLEX_ARTISTS_COL_ARTIST = Message(
    "tools.plex_artists.col_artist",
    "Plex artist",
    "Plex artist items, column heading.",
)
PLEX_ARTISTS_COL_WRONG = Message(
    "tools.plex_artists.col_wrong",
    "What is wrong",
    "Plex artist items, column heading.",
)
PLEX_ARTISTS_COL_CHANGE = Message(
    "tools.plex_artists.col_change",
    "Now → after",
    "Plex artist items, column heading. The arrow points from the value now to the value after.",
)
PLEX_ARTISTS_COL_TRACKS = Message(
    "tools.plex_artists.col_tracks",
    "Tracks",
    "Plex artist items, column heading: number of tracks.",
)
PLEX_ARTISTS_READING = Message(
    "tools.plex_artists.reading",
    "Reading Plex artists and their tracks",
    "Plex artist items, progress while a check runs.",
)
PLEX_ARTISTS_READ = Message(
    "tools.plex_artists.read",
    "{n} artist read",
    "Plex artist items, number of items the check read.",
    plural="{n} artists read",
    fields={"n": "number"},
)
PLEX_ARTISTS_CHECKED = Message(
    "tools.plex_artists.checked",
    "{n} artist checked",
    "Plex artist items, start of the heading after a check of typed names. Example: 3 artists "
    "checked: 1 to repair, 1 is right, 1 is not in Plex.",
    plural="{n} artists checked",
    fields={"n": "number"},
)
PLEX_ARTISTS_N_MERGE = Message(
    "tools.plex_artists.n_merge",
    "{n} to merge",
    "Plex artist items, part of the heading after a check of typed names, like: 1 to repair.",
    plural="{n} to merge",
    fields={"n": "number"},
)
PLEX_ARTISTS_N_PARTLY = Message(
    "tools.plex_artists.n_partly",
    "{n} could not be fully compared",
    "Plex artist items, part of the heading after a check of typed names, like: 1 is right. Some "
    "of the artist's tracks are not known.",
    plural="{n} could not be fully compared",
    fields={"n": "number"},
)
PLEX_ARTISTS_N_ABSENT = Message(
    "tools.plex_artists.n_absent",
    "{n} is not in Plex",
    "Plex artist items, part of the heading after a check of typed names, like: 1 is right.",
    plural="{n} are not in Plex",
    fields={"n": "number"},
)
PLEX_ARTISTS_ABSENT = Message(
    "tools.plex_artists.absent",
    "Plex has no artist called “{name}”.",
    "Plex artist items, heading and detail pane for a typed name that Plex doesn't have.",
    fields={"name": "text"},
)
PLEX_ARTISTS_ABSENT_SHORT = Message(
    "tools.plex_artists.absent_short",
    "Not in Plex yet",
    "Plex artist items, in the list beside a typed name that Plex doesn't have.",
)
PLEX_ARTISTS_NEAR = Message(
    "tools.plex_artists.near",
    "Plex has: {names}",
    "Plex artist items, names of artists in Plex that look like the typed one.",
    fields={"names": "text"},
)
PLEX_ARTISTS_IN_LIBRARY = Message(
    "tools.plex_artists.in_library",
    "Your library has {n} track by {name}. Plex doesn't list it yet.",
    "Plex artist items, for a typed name that Plex doesn't have.",
    plural="Your library has {n} tracks by {name}. Plex doesn't list them yet.",
    fields={"n": "number", "name": "text"},
)
PLEX_ARTISTS_ELSEWHERE = Message(
    "tools.plex_artists.elsewhere",
    "Your library has {n} track by {name} on an album of another artist. Plex lists it there.",
    "Plex artist items, for a typed name that Plex doesn't have.",
    plural="Your library has {n} tracks by {name} on albums of other artists. Plex lists them "
    "there.",
    fields={"n": "number", "name": "text"},
)
PLEX_ARTISTS_NOWHERE = Message(
    "tools.plex_artists.nowhere",
    "Your library has no tracks by this name either.",
    "Plex artist items, for a typed name that Plex doesn't have.",
)
PLEX_ARTISTS_COMPARED = Message(
    "tools.plex_artists.compared",
    "Tracks compared",
    "Plex artist items, name of a fact: how many tracks of an artist agree.",
)
PLEX_ARTISTS_CHECKED_AT = Message(
    "tools.plex_artists.checked_at",
    "Checked",
    "Plex artist items, name of a fact: when the artist was compared, such as: just now.",
)
PLEX_ARTISTS_FOUND = Message(
    "tools.plex_artists.found",
    "{n} artist to repair or merge",
    "Plex artist items, headline of a check.",
    plural="{n} artists to repair or merge",
    fields={"n": "number"},
)
PLEX_ARTISTS_NONE = Message(
    "tools.plex_artists.none",
    "Every artist agrees with its tracks",
    "Plex artist items, headline of a check that found nothing.",
)
PLEX_ARTISTS_NO_ARTIST = Message(
    "tools.plex_artists.no_artist",
    "Plex has no artist to check",
    "Plex artist items, headline of a check: the music library of Plex is empty.",
)
PLEX_ARTISTS_PARTLY = Message(
    "tools.plex_artists.partly",
    "{n} artist has tracks that could not be compared",
    "Plex artist items, headline of a check: what could not be checked. Other reasons can stand "
    "beside it: 3 can't be put right here · 1 artist has tracks that could not be compared.",
    plural="{n} artists have tracks that could not be compared",
    fields={"n": "number"},
)
PLEX_ARTISTS_SOME = Message(
    "tools.plex_artists.some",
    "Some tracks could not be compared",
    "Plex artist items, what is wrong with an artist whose other tracks agree.",
)
PLEX_ARTISTS_NOT_COMPARED = Message(
    "tools.plex_artists.not_compared",
    "Some of its files have no clear artist tag, or are in a folder that BeatNeat does not know.",
    "Plex artist items, why an artist could not be checked in full.",
)
PLEX_ARTISTS_SORTS = Message(
    "tools.plex_artists.sorts",
    "Sorts under another name",
    "Plex artist items, what is wrong with an artist: its sort title is old.",
)
PLEX_ARTISTS_TWICE = Message(
    "tools.plex_artists.twice",
    "{n} item for one artist",
    "Plex artist items, what is wrong: Plex lists the artist more than once.",
    plural="{n} items for one artist",
    fields={"n": "number"},
)
PLEX_ARTISTS_AGAIN = Message(
    "tools.plex_artists.again",
    "Listed more than once",
    "Plex artist items, what is wrong with an artist.",
)
PLEX_ARTISTS_UNKNOWN = Message(
    "tools.plex_artists.unknown",
    "BeatNeat knows none of its tracks",
    "Plex artist items, what is wrong with an artist.",
)
PLEX_ARTISTS_EMPTY = Message(
    "tools.plex_artists.empty",
    "Has no tracks",
    "Plex artist items, what is wrong with an artist.",
)
PLEX_ARTISTS_RIGHT = Message(
    "tools.plex_artists.right",
    "Matches",
    "Plex artist items, state of an artist.",
)
PLEX_ARTISTS_SORT_AS = Message(
    "tools.plex_artists.sort_as",
    "Sort as {name}",
    "Plex artist items, planned change: the new sort title.",
    fields={"name": "text"},
)
PLEX_ARTISTS_MOVE = Message(
    "tools.plex_artists.move",
    "Move {n} track to its own artist",
    "Plex artist items, planned change.",
    plural="Move {n} tracks to their own artists",
    fields={"n": "number"},
)
PLEX_ARTISTS_MOVE_TO = Message(
    "tools.plex_artists.move_to",
    "Move {n} track to {artist}",
    "Plex artist items, planned change.",
    plural="Move {n} tracks to {artist}",
    fields={"n": "number", "artist": "text"},
)
PLEX_ARTISTS_UNMATCH = Message(
    "tools.plex_artists.unmatch",
    "Remove the online match",
    "Plex artist items, planned change.",
)
PLEX_ARTISTS_THEN = Message(
    "tools.plex_artists.then",
    "{first}. Then: {second}",
    "Plex artist items, two planned changes in order. Each starts with a capital letter.",
    fields={"first": "text", "second": "text"},
)
PLEX_ARTISTS_JOIN = Message(
    "tools.plex_artists.join",
    "{n} item joins {artist}",
    "Plex artist items, planned merge.",
    plural="{n} items join {artist}",
    fields={"n": "number", "artist": "text"},
)
PLEX_ARTISTS_WHY_TITLE = Message(
    "tools.plex_artists.why_title",
    "Its {n} track names this artist {name}.",
    "Plex artist items, why an artist is listed.",
    plural="Its {n} tracks name this artist {name}.",
    fields={"n": "number", "name": "text"},
)
PLEX_ARTISTS_WHY_SORT = Message(
    "tools.plex_artists.why_sort",
    "The title is right, but Plex still sorts the artist under its old name.",
    "Plex artist items, why an artist is listed.",
)
PLEX_ARTISTS_WHY_OTHER = Message(
    "tools.plex_artists.why_other",
    "Its {n} track belongs to {name}, another act.",
    "Plex artist items, why an artist is listed.",
    plural="Its {n} tracks belong to {name}, another act.",
    fields={"n": "number", "name": "text"},
)
PLEX_ARTISTS_WHY_SEVERAL = Message(
    "tools.plex_artists.why_several",
    "It holds tracks of several artists.",
    "Plex artist items, why an artist is listed.",
)
PLEX_ARTISTS_WHY_TWICE = Message(
    "tools.plex_artists.why_twice",
    "Plex lists this artist more than once. One item keeps the tracks, and the others join it.",
    "Plex artist items, why an artist is listed.",
)
PLEX_ARTISTS_WHY_RIGHT = Message(
    "tools.plex_artists.why_right",
    "The title and the tags of its tracks agree.",
    "Plex artist items, why an artist needs no change.",
)
PLEX_ARTISTS_KEEPS = Message(
    "tools.plex_artists.keeps",
    "Keeps the tracks",
    "Plex artist items, name of the item the others join.",
)
PLEX_ARTISTS_JOINS = Message(
    "tools.plex_artists.joins",
    "Joins it",
    "Plex artist items, name of an item that is merged into another one.",
)
PLEX_ARTISTS_STAYS = Message(
    "tools.plex_artists.stays",
    "Stays apart",
    "Plex artist items, name of an item that is not merged.",
)
PLEX_ARTISTS_ITEM = Message(
    "tools.plex_artists.item",
    "{title} · {tracks} · {match}",
    "Plex artist items, one Plex item: its title, its number of tracks, its online match.",
    fields={"title": "text", "tracks": "text", "match": "text"},
)
PLEX_ARTISTS_ITEM_REASON = Message(
    "tools.plex_artists.item_reason",
    "{title}: {reason}",
    "Plex artist items, one Plex item and why it stays apart.",
    fields={"title": "text", "reason": "text"},
)
PLEX_ARTISTS_NAME = Message(
    "tools.plex_artists.name",
    "Title",
    "Plex artist items, name of a value that changes.",
)
PLEX_ARTISTS_TAGS = Message(
    "tools.plex_artists.tags",
    "Its tracks say",
    "Plex artist items, name of a fact: the artist names in the tags.",
)
PLEX_ARTISTS_TAG = Message(
    "tools.plex_artists.tag",
    "{name} ({n} track)",
    "Plex artist items, an artist name in the tags.",
    plural="{name} ({n} tracks)",
    fields={"name": "text", "n": "number"},
)
PLEX_ARTISTS_MATCH = Message(
    "tools.plex_artists.match",
    "Online match",
    "Plex artist items, name of a fact.",
)
PLEX_ARTISTS_MATCHED = Message(
    "tools.plex_artists.matched",
    "Matched online",
    "Plex artist items, Plex found the artist online.",
)
PLEX_ARTISTS_LOCAL = Message(
    "tools.plex_artists.local",
    "No online match",
    "Plex artist items, Plex did not find the artist online.",
)
PLEX_ARTISTS_TITLE_LOCK = Message(
    "tools.plex_artists.title_lock",
    "Title lock",
    "Plex artist items, title lock.",
)
PLEX_ARTISTS_SORT_LOCK = Message(
    "tools.plex_artists.sort_lock",
    "Sort title lock",
    "Plex artist items, sort lock.",
)
PLEX_ARTISTS_LOCKED = Message(
    "tools.plex_artists.locked",
    "Locked",
    "Plex artist items, locked.",
)
PLEX_ARTISTS_UNLOCKED = Message(
    "tools.plex_artists.unlocked",
    "Unlocked",
    "Plex artist items, unlocked.",
)
PLEX_ARTISTS_OPEN_NAMES = Message(
    "tools.plex_artists.open_names",
    "Open Artist names",
    "Plex artist items, open names.",
)
PLEX_ARTISTS_SORT_TITLE = Message(
    "tools.plex_artists.sort_title",
    "Sorts as",
    "Plex artist items, name of a fact: the new sort title.",
)
PLEX_ARTISTS_MOVES = Message(
    "tools.plex_artists.moves",
    "Track to move",
    "Plex artist items, name of a fact: a track that goes to its own artist.",
)
PLEX_ARTISTS_MOVES_TO = Message(
    "tools.plex_artists.moves_to",
    "{track} to {artist}",
    "Plex artist items, a track and the artist it goes to.",
    fields={"track": "text", "artist": "text"},
)
PLEX_ARTISTS_MORE = Message(
    "tools.plex_artists.more",
    "and {n} more",
    "Plex artist items, end of a shortened list.",
    plural="and {n} more",
    fields={"n": "number"},
)
PLEX_ARTISTS_NOTE_LOCK = Message(
    "tools.plex_artists.note_lock",
    "The title is locked, so Plex cannot change it back.",
    "Plex artist items, hint for a repair.",
)
PLEX_ARTISTS_NOTE_MERGE = Message(
    "tools.plex_artists.note_merge",
    "Plex cannot split merged items again. There is no Undo.",
    "Plex artist items, hint for a merge.",
)
PLEX_ARTISTS_ACCOUNT = Message(
    "tools.plex_artists.account",
    "Everything BeatNeat read",
    "Plex artist items, name of the folded technical account.",
)
PLEX_ARTISTS_NOT_SCAN = Message(
    "tools.plex_artists.not_scan",
    "BeatNeat does not know all of its tracks. Scan your library, then check again.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_VARIOUS = Message(
    "tools.plex_artists.not_various",
    "Various Artists is never renamed. Sync to Plex moves tracks that are in it by mistake.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_GENERIC = Message(
    "tools.plex_artists.not_generic",
    "The tags of its tracks name no real artist. Set their album artist first.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_ALIAS = Message(
    "tools.plex_artists.not_alias",
    "Plex and the tags use two names of one artist. Choose one in Artist names.",
    "Plex artist items, why an item is left out. Artist names is another tool.",
)
PLEX_ARTISTS_NOT_PARTIAL = Message(
    "tools.plex_artists.not_partial",
    "One name is only a part of the other. Check them in Artist names.",
    "Plex artist items, why an item is left out. Artist names is another tool.",
)
PLEX_ARTISTS_NOT_INVERTED = Message(
    "tools.plex_artists.not_inverted",
    "The tags write the name as “Last, First”. Correct the tags, Plex is right.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_ACCENTS = Message(
    "tools.plex_artists.not_accents",
    "Plex has the accents of the name, the tags do not. Correct the tags in Artist names.",
    "Plex artist items, why an item is left out. Artist names is another tool.",
)
PLEX_ARTISTS_NOT_JOINT = Message(
    "tools.plex_artists.not_joint",
    "Its tracks name several artists together, so they stay here.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_DECIDED = Message(
    "tools.plex_artists.not_decided",
    "The spelling is undecided. Choose it in Artist names.",
    "Plex artist items, why an item is left out. Artist names is another tool.",
)
PLEX_ARTISTS_NOT_LOCKED = Message(
    "tools.plex_artists.not_locked",
    "Its title was locked in Plex. Unlock it there first.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_HOME = Message(
    "tools.plex_artists.not_home",
    "Its title names none of the artists of its tracks. Sync to Plex files them by their tags.",
    "Plex artist items, why an item is left out. Sync to Plex is another tool.",
)
PLEX_ARTISTS_NOT_CREDITS = Message(
    "tools.plex_artists.not_credits",
    "The other tracks use other names of this artist. Choose one name in Artist names.",
    "Plex artist items, why an item is left out. Artist names is another tool.",
)
PLEX_ARTISTS_NOT_MOVING = Message(
    "tools.plex_artists.not_moving",
    "Moving other acts' tracks is turned off in Settings.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_ALBUM = Message(
    "tools.plex_artists.not_album",
    "A track to move has no album tag. Set it first.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_LOOKALIKE = Message(
    "tools.plex_artists.not_lookalike",
    "The spelling holds a letter that only looks right. Correct it in Artist names.",
    "Plex artist items, why an item is left out. Artist names is another tool.",
)
PLEX_ARTISTS_NOT_HERE = Message(
    "tools.plex_artists.not_here",
    "It cannot be repaired here.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_GONE = Message(
    "tools.plex_artists.not_gone",
    "Plex no longer lists it.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_READ = Message(
    "tools.plex_artists.not_read",
    "Plex did not return all of its tracks.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_OTHERS = Message(
    "tools.plex_artists.not_others",
    "The titles name different artists, so the items stay apart.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_MATCH = Message(
    "tools.plex_artists.not_match",
    "Plex matched it to another online artist.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_CLEAN = Message(
    "tools.plex_artists.not_clean",
    "It also holds another act's tracks. Repair it first.",
    "Plex artist items, why an item is left out.",
)
PLEX_ARTISTS_NOT_TAGS = Message(
    "tools.plex_artists.not_tags",
    "Some of its tracks have another spelling in their tags. Correct them in Artist names.",
    "Plex artist items, why an item is left out. Artist names is another tool.",
)
PLEX_ARTISTS_APPLY = Message(
    "tools.plex_artists.apply",
    "Repair {n} artist…",
    "Plex artist items, button. The dots say that a question follows.",
    plural="Repair {n} artists…",
    fields={"n": "number"},
)
PLEX_ARTISTS_APPLY_MERGE = Message(
    "tools.plex_artists.apply_merge",
    "Merge {n} artist…",
    "Plex artist items, button. The dots say that a question follows.",
    plural="Merge {n} artists…",
    fields={"n": "number"},
)
PLEX_ARTISTS_APPLY_BOTH = Message(
    "tools.plex_artists.apply_both",
    "Repair {repairs}, merge {merges}…",
    "Plex artist items, button, when artists to repair and artists to merge are ticked. The dots "
    "say that a question follows.",
    fields={"repairs": "number", "merges": "number"},
)
PLEX_ARTISTS_BOTH_TITLE = Message(
    "tools.plex_artists.both_title",
    "Plex artists: repair {repairs}, merge {merges}",
    "Plex artist items, title and button of the question before repairs and merges.",
    fields={"repairs": "number", "merges": "number"},
)
PLEX_ARTISTS_BOTH_UNDO = Message(
    "tools.plex_artists.both_undo",
    "Can be undone: {repairs}. No Undo: {merges}.",
    "Plex artist items, the question before repairs and merges. Names of artists.",
    fields={"repairs": "text", "merges": "text"},
)
PLEX_ARTISTS_MERGE_WAITS = Message(
    "tools.plex_artists.merge_waits",
    "Nothing was merged, because a repair before it did not end as planned.",
    "Plex artist items, after repairs and merges were chosen together.",
)
PLEX_ARTISTS_MERGE_BROKE = Message(
    "tools.plex_artists.merge_broke",
    "The merge after it broke off: {reason}",
    "Plex artist items, after a repair that is done. Example: Repaired 1 artist. The merge after "
    "it broke off: Plex did not answer.",
    fields={"reason": "text"},
)
PLEX_ARTISTS_REPAIRS = Message(
    "tools.plex_artists.repairs",
    "Titles set: {titles} · online matches removed: {matches} · tracks moved: {tracks}. "
    "Only Plex changes. BeatNeat reads Plex again to check each item.",
    "Plex artist items, the question before a repair. An online match is the artist Plex found "
    "on the internet for this item.",
    fields={"titles": "number", "matches": "number", "tracks": "number"},
)
PLEX_ARTISTS_RUNNING = Message(
    "tools.plex_artists.running",
    "Changing artists in Plex",
    "Plex artist items, while the change is written.",
)
PLEX_ARTISTS_UNDOING = Message(
    "tools.plex_artists.undoing",
    "Putting artists back in Plex",
    "Plex artist items, while an Undo runs.",
)
PLEX_ARTISTS_UNDO = Message(
    "tools.plex_artists.undo",
    "Undo repairs…",
    "Plex artist items, button: takes back the last repairs, never a merge.",
)
PLEX_ARTISTS_LEFT_OUT = Message(
    "tools.plex_artists.left_out",
    "{n} item left out. {reason}",
    "Plex artist items, in the question before a change.",
    plural="{n} items left out. {reason}",
    fields={"n": "number", "reason": "text"},
)
PLEX_ARTISTS_CHANGED = Message(
    "tools.plex_artists.changed",
    "{n} artist left out: Plex lists other items or tracks than the check showed. Check again.",
    "Plex artist items, in the question before a merge.",
    plural="{n} artists left out: Plex lists other items or tracks than the check showed. "
    "Check again.",
    fields={"n": "number"},
)
PLEX_ARTISTS_NOT_NEW = Message(
    "tools.plex_artists.not_new",
    "Plex added another item for this artist since the check. Check again.",
    "Plex artist items, why an artist is left out of a merge.",
)
PLEX_ARTISTS_ACCEPT = Message(
    "tools.plex_artists.accept",
    "I understand that a merge has no Undo",
    "Plex artist items, check box in the question before a merge.",
)
PLEX_ARTISTS_DONE = Message(
    "tools.plex_artists.done",
    "Repaired {n} artist. Plex shows the change.",
    "Plex artist items, after a repair that was read back.",
    plural="Repaired {n} artists. Plex shows the changes.",
    fields={"n": "number"},
)
PLEX_ARTISTS_DONE_MERGE = Message(
    "tools.plex_artists.done_merge",
    "Merged {n} artist. Plex shows one item for it.",
    "Plex artist items, after a merge that was read back.",
    plural="Merged {n} artists. Plex shows one item for each.",
    fields={"n": "number"},
)
PLEX_ARTISTS_DONE_UNTITLED = Message(
    "tools.plex_artists.done_untitled",
    "Merged {n} artist, but Plex refused the title.",
    "Plex artist items, after a merge: the items are one now, but still with the old spelling.",
    plural="Merged {n} artists, but Plex refused their titles.",
    fields={"n": "number"},
)
PLEX_ARTISTS_UNTITLED = Message(
    "tools.plex_artists.untitled",
    "Merged, but Plex refused the title",
    "Plex artist items, what is wrong with an artist after a merge.",
)
PLEX_ARTISTS_UNTITLED_LEFT = Message(
    "tools.plex_artists.untitled_left",
    "It stays in the list.",
    "Plex artist items, after a merge whose new title Plex refused.",
    plural="They stay in the list.",
)
PLEX_ARTISTS_DONE_KEPT = Message(
    "tools.plex_artists.done_kept",
    "Undo repairs still takes back the repairs before this merge.",
    "Plex artist items, after a merge. Undo repairs is a button.",
)
PLEX_ARTISTS_UNSEEN = Message(
    "tools.plex_artists.unseen",
    "{n} change is made, but Plex does not show it yet. Check again later.",
    "Plex artist items, after a change.",
    plural="{n} changes are made, but Plex does not show them yet. Check again later.",
    fields={"n": "number"},
)
PLEX_ARTISTS_FAILED = Message(
    "tools.plex_artists.failed",
    "{n} item was not finished. Check again to see how it is now.",
    "Plex artist items, after a change.",
    plural="{n} items were not finished. Check again to see how they are now.",
    fields={"n": "number"},
)
PLEX_ARTISTS_DONE_MOVED = Message(
    "tools.plex_artists.done_moved",
    "{n} moved track needs a sync for the date and poster of its new album.",
    "Plex artist items, after a repair that moved tracks.",
    plural="{n} moved tracks need a sync for the dates and posters of their new albums.",
    fields={"n": "number"},
)
PLEX_ARTISTS_OPEN_SYNC = Message(
    "tools.plex_artists.open_sync",
    "Open Sync to Plex",
    "Plex artist items, button that opens the tool Sync to Plex.",
)
PLEX_ARTISTS_UNDONE = Message(
    "tools.plex_artists.undone",
    "{n} artist is back as it was.",
    "Plex artist items, after an Undo.",
    plural="{n} artists are back as they were.",
    fields={"n": "number"},
)
PLEX_ARTISTS_UNDO_FAILED = Message(
    "tools.plex_artists.undo_failed",
    "{n} item changed in Plex since the repair and stays as it is.",
    "Plex artist items, after an Undo.",
    plural="{n} items changed in Plex since the repair and stay as they are.",
    fields={"n": "number"},
)
PLEX_ARTISTS_UNDO_CHECK = Message(
    "tools.plex_artists.undo_check",
    "Check {artist} ({fields}) in Plex.",
    "After Undo, the artist and the fields that differ in Plex.",
    fields={"artist": "text", "fields": "text"},
)
PLEX_ARTISTS_UNDO_GONE = Message(
    "tools.plex_artists.undo_gone",
    "{n} item has no repair left to undo, or Plex does not list it any more.",
    "Plex artist items, after an Undo.",
    plural="{n} items have no repair left to undo, or Plex does not list them any more.",
    fields={"n": "number"},
)
PLEX_ARTISTS_UNDO_AGAIN = Message(
    "tools.plex_artists.undo_again",
    "{n} item is not back yet: Plex did not answer or refused. Undo repairs tries it again.",
    "Plex artist items, after an Undo. Undo repairs is a button.",
    plural="{n} items are not back yet: Plex did not answer or refused. Undo repairs tries "
    "them again.",
    fields={"n": "number"},
)

# Duplicate albums --------------------------------------------------------------------------------

ALBUM_DUPLICATES_SUBTITLE = Message(
    "tools.album_duplicates.subtitle",
    "The same album listed more than once in Plex",
    "Duplicate albums, the line below the title.",
)
ALBUM_DUPLICATES_START = Message(
    "tools.album_duplicates.start",
    "Check reads the albums in Plex and finds those that Plex lists more than once. "
    "Nothing changes.",
    "Duplicate albums, before the first check.",
)
ALBUM_DUPLICATES_ARTISTS = Message(
    "tools.album_duplicates.artists",
    "Artists",
    "Duplicate albums, caption of the field for artist names.",
)
ALBUM_DUPLICATES_ARTISTS_HINT = Message(
    "tools.album_duplicates.artists_hint",
    "Whole library, or names with ; between them",
    "Duplicate albums, in the empty field for artist names. Keep the semicolon.",
)
ALBUM_DUPLICATES_ARTISTS_TIP = Message(
    "tools.album_duplicates.artists_tip",
    "Checks only the albums of these artists. Type each name as Plex shows it, with a "
    "semicolon between two names.",
    "Duplicate albums, tip of the field for artist names.",
)
ALBUM_DUPLICATES_LIBRARY = Message(
    "tools.album_duplicates.library",
    "The whole library",
    "Duplicate albums, the scope when no name is typed.",
)
ALBUM_DUPLICATES_SPLITS_TOO = Message(
    "tools.album_duplicates.splits_too",
    "Also find Various Artists albums that Plex splits",
    "Duplicate albums, check box.",
)
ALBUM_DUPLICATES_SPLITS_TIP = Message(
    "tools.album_duplicates.splits_tip",
    "Reads every track in Plex, so the check takes longer. It covers the whole library and "
    "does nothing when you name artists.",
    "Duplicate albums, tip of the check box.",
)
ALBUM_DUPLICATES_SHOW = Message(
    "tools.album_duplicates.show",
    "Show",
    "Duplicate albums, spoken name of the filter chips.",
)
ALBUM_DUPLICATES_MERGE = Message(
    "tools.album_duplicates.merge",
    "Can merge",
    "Duplicate albums, filter chip.",
)
ALBUM_DUPLICATES_SEPARATE = Message(
    "tools.album_duplicates.separate",
    "Keep separate",
    "Duplicate albums, filter chip and proposal for an album.",
)
ALBUM_DUPLICATES_SPLITS = Message(
    "tools.album_duplicates.splits",
    "Various Artists splits",
    "Duplicate albums, filter chip: compilations that Plex files under the artists of "
    "their tracks.",
)
ALBUM_DUPLICATES_SPLITS_NOTE = Message(
    "tools.album_duplicates.splits_note",
    "Filled when you tick “Also find Various Artists albums that Plex splits” before the check.",
    "Duplicate albums, tip of a filter chip.",
)
ALBUM_DUPLICATES_FIND = Message(
    "tools.album_duplicates.find",
    "Find an album or artist",
    "Duplicate albums, field above the results that narrows the list at once.",
)
ALBUM_DUPLICATES_COL_ALBUM = Message(
    "tools.album_duplicates.col_album",
    "Album",
    "Duplicate albums, column heading.",
)
ALBUM_DUPLICATES_COL_ARTIST = Message(
    "tools.album_duplicates.col_artist",
    "Artist",
    "Duplicate albums, column heading.",
)
ALBUM_DUPLICATES_COL_TIMES = Message(
    "tools.album_duplicates.col_times",
    "In Plex",
    "Duplicate albums, column heading: how often Plex lists the album.",
)
ALBUM_DUPLICATES_COL_WHY = Message(
    "tools.album_duplicates.col_why",
    "Why it shows twice",
    "Duplicate albums, column heading.",
)
ALBUM_DUPLICATES_COL_PROPOSAL = Message(
    "tools.album_duplicates.col_proposal",
    "Proposal",
    "Duplicate albums, column heading.",
)
ALBUM_DUPLICATES_READING = Message(
    "tools.album_duplicates.reading",
    "Reading the albums in Plex",
    "Duplicate albums, progress while a check runs.",
)
ALBUM_DUPLICATES_COMPARING = Message(
    "tools.album_duplicates.comparing",
    "Comparing the copies",
    "Duplicate albums, progress while a check runs.",
)
ALBUM_DUPLICATES_READING_TRACKS = Message(
    "tools.album_duplicates.reading_tracks",
    "Reading every track in Plex",
    "Duplicate albums, progress while a check runs.",
)
ALBUM_DUPLICATES_READ = Message(
    "tools.album_duplicates.read",
    "{n} Plex album read",
    "Duplicate albums, number of albums the check read.",
    plural="{n} Plex albums read",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_READ_SPLITS = Message(
    "tools.album_duplicates.read_splits",
    "{albums} · {tracks} under other artists",
    "Duplicate albums, what the check read, and the number of compilation tracks filed wrongly.",
    fields={"albums": "text", "tracks": "text"},
)
ALBUM_DUPLICATES_FOUND = Message(
    "tools.album_duplicates.found",
    "{n} album to put right",
    "Duplicate albums, headline of a check.",
    plural="{n} albums to put right",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_NONE = Message(
    "tools.album_duplicates.none",
    "No album to put right",
    "Duplicate albums, headline of a check that found nothing.",
)
ALBUM_DUPLICATES_NO_DUPLICATE = Message(
    "tools.album_duplicates.no_duplicate",
    "No duplicate album",
    "Duplicate albums, headline of a check that found nothing and did not look for Various "
    "Artists splits.",
)
ALBUM_DUPLICATES_NO_ALBUM = Message(
    "tools.album_duplicates.no_album",
    "Plex has no album to check",
    "Duplicate albums, headline of a check: the music library of Plex is empty.",
)
ALBUM_DUPLICATES_NO_SPLITS = Message(
    "tools.album_duplicates.no_splits",
    "Various Artists splits not looked for",
    "Duplicate albums, line under the headline: the check box “Also find Various Artists albums "
    "that Plex splits” was off, or artists were named. Follows a middle dot.",
)
ALBUM_DUPLICATES_NO_ARTIST = Message(
    "tools.album_duplicates.no_artist",
    "{n} album has no artist in Plex",
    "Duplicate albums, headline of a check: albums that could not be compared.",
    plural="{n} albums have no artist in Plex",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_UNCOMPARED = Message(
    "tools.album_duplicates.uncompared",
    "{n} track could not be compared",
    "Duplicate albums, headline of a check that also looked for Various Artists splits: tracks "
    "in Plex whose files BeatNeat does not know or could not read.",
    plural="{n} tracks could not be compared",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_FILE_UNDECIDED = Message(
    "tools.album_duplicates.file_undecided",
    "Its Various Artists tags are not decided yet. Research these tracks first.",
    "Duplicate albums, why a compilation is left out.",
)
ALBUM_DUPLICATES_ONCE = Message(
    "tools.album_duplicates.once",
    "Each album is there once",
    "Duplicate albums, with a green check mark beside a typed artist whose albums are all right.",
)
ALBUM_DUPLICATES_ONCE_EACH = Message(
    "tools.album_duplicates.once_each",
    "Plex lists the {n} album of this artist once.",
    "Duplicate albums, detail pane of an artist whose albums are all right.",
    plural="Plex lists each of the {n} albums of this artist once.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_N_ALBUMS = Message(
    "tools.album_duplicates.n_albums",
    "{n} album",
    "Duplicate albums, in the column Album beside a typed artist: how many albums Plex has.",
    plural="{n} albums",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_N_SEPARATE = Message(
    "tools.album_duplicates.n_separate",
    "{n} album stays separate",
    "Duplicate albums, part of the heading after a check of typed names. Example: 3 artists "
    "checked: 1 album to put right, 1 album stays separate, 1 is right.",
    plural="{n} albums stay separate",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_TIMES = Message(
    "tools.album_duplicates.times",
    "{n} time",
    "Duplicate albums, how often Plex lists the album.",
    plural="{n} times",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_CAUSE_ARTIST = Message(
    "tools.album_duplicates.cause_artist",
    "The album artist tags differ",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_CAUSE_TITLE = Message(
    "tools.album_duplicates.cause_title",
    "The title is spelled differently",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_CAUSE_DISC = Message(
    "tools.album_duplicates.cause_disc",
    "One folder for each disc",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_CAUSE_EDITION = Message(
    "tools.album_duplicates.cause_edition",
    "The edition names differ",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_CAUSE_YEAR = Message(
    "tools.album_duplicates.cause_year",
    "The years differ",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_CAUSE_NO_YEAR = Message(
    "tools.album_duplicates.cause_no_year",
    "Some files have no year",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_CAUSE_FOLDERS = Message(
    "tools.album_duplicates.cause_folders",
    "The same album in several folders",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_CAUSE_NONE = Message(
    "tools.album_duplicates.cause_none",
    "No difference in the tags",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_CAUSE_SPLIT = Message(
    "tools.album_duplicates.cause_split",
    "Plex files each track under its own artist",
    "Duplicate albums, why Plex lists an album more than once.",
)
ALBUM_DUPLICATES_KEEP_TITLE = Message(
    "tools.album_duplicates.keep_title",
    "The title is only a placeholder",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_RELEASE = Message(
    "tools.album_duplicates.keep_release",
    "Two different releases in Plex",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_ARTIST = Message(
    "tools.album_duplicates.keep_artist",
    "Different album artists",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_EDITION = Message(
    "tools.album_duplicates.keep_edition",
    "Different editions",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_ALBUM = Message(
    "tools.album_duplicates.keep_album",
    "Different albums on MusicBrainz",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_YEAR = Message(
    "tools.album_duplicates.keep_year",
    "Different years, no proof it is one album",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_VARIOUS = Message(
    "tools.album_duplicates.keep_various",
    "Same title, no proof it is one album",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_MANY = Message(
    "tools.album_duplicates.keep_many",
    "Too many copies to merge at once",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_UNREAD = Message(
    "tools.album_duplicates.keep_unread",
    "Plex did not return all of its tracks",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_GONE = Message(
    "tools.album_duplicates.keep_gone",
    "No longer listed more than once",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_KEEP_OTHER = Message(
    "tools.album_duplicates.keep_other",
    "No proof it is one album",
    "Duplicate albums, why the copies of an album stay apart.",
)
ALBUM_DUPLICATES_INTO = Message(
    "tools.album_duplicates.into",
    "Merge into {album}",
    "Duplicate albums, proposal. The album is named by title, year and tracks.",
    fields={"album": "text"},
)
ALBUM_DUPLICATES_BY_FOLDER = Message(
    "tools.album_duplicates.by_folder",
    "Merge within each folder, {n} copy stays",
    "Duplicate albums, proposal: only copies that share a folder are merged. The number is how "
    "often Plex lists the album after it.",
    plural="Merge within each folder, {n} copies stay",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_FILE = Message(
    "tools.album_duplicates.file",
    "File under Various Artists",
    "Duplicate albums, proposal for a compilation. Various Artists is Plex's own name.",
)
ALBUM_DUPLICATES_FILE_OFF = Message(
    "tools.album_duplicates.file_off",
    "“Plex check: Various Artists albums” in Settings lets Plex keep these as they are.",
    "Duplicate albums, why a compilation is left out. The quoted words name a setting.",
)
ALBUM_DUPLICATES_SONGS = Message(
    "tools.album_duplicates.songs",
    "Songs in each album",
    "Duplicate albums, songs.",
)
ALBUM_DUPLICATES_UNTITLED = Message(
    "tools.album_duplicates.untitled",
    "Title unavailable",
    "Duplicate albums, untitled.",
)
ALBUM_DUPLICATES_STAYS = Message(
    "tools.album_duplicates.stays",
    "Stays",
    "Duplicate albums, name of the copy the others join.",
)
ALBUM_DUPLICATES_JOINS = Message(
    "tools.album_duplicates.joins",
    "Joins it",
    "Duplicate albums, name of a copy that is merged into another one.",
)
ALBUM_DUPLICATES_APART = Message(
    "tools.album_duplicates.apart",
    "Stays, other folder",
    "Duplicate albums, name of a copy that is not merged, because no other copy is in its folder.",
)
ALBUM_DUPLICATES_COPY = Message(
    "tools.album_duplicates.copy",
    "Copy",
    "Duplicate albums, name of one copy of an album that stays apart.",
)
ALBUM_DUPLICATES_MATCHED = Message(
    "tools.album_duplicates.matched",
    "matched online",
    "Duplicate albums, Plex found the album online.",
)
ALBUM_DUPLICATES_LOCAL = Message(
    "tools.album_duplicates.local",
    "no online match",
    "Duplicate albums, Plex did not find the album online.",
)
ALBUM_DUPLICATES_NO_YEAR = Message(
    "tools.album_duplicates.no_year",
    "no year",
    "Duplicate albums, a copy without a year.",
)
ALBUM_DUPLICATES_DIFFER = Message(
    "tools.album_duplicates.differ",
    "{field} differs",
    "Duplicate albums, name of a fact: a tag that is not the same in all files.",
    fields={"field": "text"},
)
ALBUM_DUPLICATES_VALUE = Message(
    "tools.album_duplicates.value",
    "{value} on {files}",
    "Duplicate albums, a tag value and the number of files that have it.",
    fields={"value": "text", "files": "text"},
)
ALBUM_DUPLICATES_EMPTY = Message(
    "tools.album_duplicates.empty",
    "(empty)",
    "Duplicate albums, a tag without a value.",
)
ALBUM_DUPLICATES_FIELD_ARTIST = Message(
    "tools.album_duplicates.field_artist",
    "Album artist",
    "Duplicate albums, name of a tag.",
)
ALBUM_DUPLICATES_FIELD_ALBUM = Message(
    "tools.album_duplicates.field_album",
    "Album title",
    "Duplicate albums, name of a tag.",
)
ALBUM_DUPLICATES_FIELD_YEAR = Message(
    "tools.album_duplicates.field_year",
    "Year",
    "Duplicate albums, name of a tag.",
)
ALBUM_DUPLICATES_NOTE_TAGS = Message(
    "tools.album_duplicates.note_tags",
    "Correct these tags too, or Plex can split the album again.",
    "Duplicate albums, hint for a merge.",
)
ALBUM_DUPLICATES_NOTE_FOLDERS = Message(
    "tools.album_duplicates.note_folders",
    "The copies are in different folders. If they hold the same tracks, the merged album "
    "lists them twice.",
    "Duplicate albums, hint for a merge.",
)
ALBUM_DUPLICATES_NOTE_PARTS = Message(
    "tools.album_duplicates.note_parts",
    "Only copies in the same folder are merged. After that, Plex still lists the album {times}.",
    "Duplicate albums, hint for a merge. The end reads for example: 2 times.",
    fields={"times": "text"},
)
ALBUM_DUPLICATES_WHY_MERGE = Message(
    "tools.album_duplicates.why_merge",
    "The copies are one album. The tracks keep their plays, ratings and playlists.",
    "Duplicate albums, why an album is listed.",
)
ALBUM_DUPLICATES_WHY_SPLIT = Message(
    "tools.album_duplicates.why_split",
    "The files belong to Various Artists, but Plex lists the album once for each of its artists.",
    "Duplicate albums, why a compilation is listed.",
)
ALBUM_DUPLICATES_ALBUMS = Message(
    "tools.album_duplicates.albums",
    "Albums",
    "Duplicate albums, name of a fact: the albums in one folder.",
)
ALBUM_DUPLICATES_ARTISTS_NOW = Message(
    "tools.album_duplicates.artists_now",
    "Filed under",
    "Duplicate albums, name of a fact: the artists Plex uses now.",
)
ALBUM_DUPLICATES_ACCOUNT = Message(
    "tools.album_duplicates.account",
    "Everything BeatNeat read",
    "Duplicate albums, name of the folded technical account.",
)
ALBUM_DUPLICATES_OTHERS = Message(
    "tools.album_duplicates.others",
    "{names} and others",
    "Duplicate albums, a shortened list of artists.",
    fields={"names": "text"},
)
ALBUM_DUPLICATES_MORE = Message(
    "tools.album_duplicates.more",
    "and {n} more",
    "Duplicate albums, end of a shortened list.",
    plural="and {n} more",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_OTHER_ARTISTS = Message(
    "tools.album_duplicates.other_artists",
    "Other artists",
    "Duplicate albums, the question before albums are filed under Various Artists. Where Plex "
    "lists the album now: under the artists of its tracks.",
)
ALBUM_DUPLICATES_APPLY = Message(
    "tools.album_duplicates.apply",
    "Merge {n} album…",
    "Duplicate albums, button. The dots say that a question follows.",
    plural="Merge {n} albums…",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_APPLY_SPLITS = Message(
    "tools.album_duplicates.apply_splits",
    "File {n} album…",
    "Duplicate albums, button: files compilations under Various Artists. The dots say that "
    "a question follows.",
    plural="File {n} albums…",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_RUNNING = Message(
    "tools.album_duplicates.running",
    "Changing albums in Plex",
    "Duplicate albums, while the change is written.",
)
ALBUM_DUPLICATES_CONFIRM = Message(
    "tools.album_duplicates.confirm",
    "Merge {n} album in Plex",
    "Duplicate albums, title of the question before a merge.",
    plural="Merge {n} albums in Plex",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_TOO_MANY = Message(
    "tools.album_duplicates.too_many",
    "Name at most {n} artist at once.",
    "Duplicate albums, when too many names are typed.",
    plural="Name at most {n} artists at once.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_NOT_CARRIED = Message(
    "tools.album_duplicates.not_carried",
    "The ratings of the joined albums themselves are not carried over.",
    "Duplicate albums, in the question before a merge.",
)
ALBUM_DUPLICATES_LEFT_OUT = Message(
    "tools.album_duplicates.left_out",
    "{n} album left out. {reason}.",
    "Duplicate albums, in the question before a change.",
    plural="{n} albums left out. {reason}.",
    fields={"n": "number", "reason": "text"},
)
ALBUM_DUPLICATES_CHANGED = Message(
    "tools.album_duplicates.changed",
    "{n} album left out: Plex lists other copies or tracks than the check showed. Check again.",
    "Duplicate albums, in the question before a merge.",
    plural="{n} albums left out: Plex lists other copies or tracks than the check showed. "
    "Check again.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_CHANGED_FOLDERS = Message(
    "tools.album_duplicates.changed_folders",
    "{n} folder left out: Plex lists other tracks there than the check showed. Check again.",
    "Duplicate albums, in the question before compilations are filed.",
    plural="{n} folders left out: Plex lists other tracks there than the check showed. "
    "Check again.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_STILL = Message(
    "tools.album_duplicates.still",
    "{n} album has copies in other folders too. They stay, and Plex goes on listing them.",
    "Duplicate albums, in the question before a merge.",
    plural="{n} albums have copies in other folders too. They stay, and Plex goes on listing them.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_ACROSS = Message(
    "tools.album_duplicates.across",
    "Merged across folders",
    "Duplicate albums, in the question before a merge: what happens to copies that are in "
    "different folders.",
)
ALBUM_DUPLICATES_TWICE = Message(
    "tools.album_duplicates.twice",
    "Merged across folders: {names}. If the copies hold the same tracks, the album lists them "
    "twice.",
    "Duplicate albums, in the question before a merge.",
    fields={"names": "text"},
)
ALBUM_DUPLICATES_APART_NOW = Message(
    "tools.album_duplicates.apart_now",
    "The other copies are in different folders. Merging them can list tracks twice.",
    "Duplicate albums, why an album waits for the person's choice after the copies in one "
    "folder were merged.",
)
ALBUM_DUPLICATES_NO_UNDO = Message(
    "tools.album_duplicates.no_undo",
    "There is no automatic Undo, because Plex can't split a merged album reliably. BeatNeat's "
    "record keeps the old albums, so you can check the merge or split it by hand in Plex Web.",
    "Duplicate albums, the question before albums are merged in Plex. The record is BeatNeat's own "
    "list of the albums it merged.",
)
ALBUM_DUPLICATES_ACCEPT = Message(
    "tools.album_duplicates.accept",
    "I understand that this has no Undo",
    "Duplicate albums, check box in the question before a merge.",
)
ALBUM_DUPLICATES_DONE = Message(
    "tools.album_duplicates.done",
    "Merged {n} album. Plex shows it once.",
    "Duplicate albums, after a merge that was read back.",
    plural="Merged {n} albums. Plex shows each once.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_DONE_PARTS = Message(
    "tools.album_duplicates.done_parts",
    "Merged {n} album within its folder. Its copies in other folders stay.",
    "Duplicate albums, after a merge that was read back.",
    plural="Merged {n} albums within their folders. Their copies in other folders stay.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_DONE_SPLITS = Message(
    "tools.album_duplicates.done_splits",
    "Filed {n} track under Various Artists.",
    "Duplicate albums, after a change. Various Artists is Plex's own name.",
    plural="Filed {n} tracks under Various Artists.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_UNSEEN = Message(
    "tools.album_duplicates.unseen",
    "{n} change is made, but Plex does not show it yet. Check again later.",
    "Duplicate albums, after a change.",
    plural="{n} changes are made, but Plex does not show them yet. Check again later.",
    fields={"n": "number"},
)
ALBUM_DUPLICATES_FAILED = Message(
    "tools.album_duplicates.failed",
    "{n} change was not finished. Check again to see how it is now.",
    "Duplicate albums, after a change.",
    plural="{n} changes were not finished. Check again to see how they are now.",
    fields={"n": "number"},
)
PLEX_TOOLS_NONE_DONE = Message(
    "tools.album_duplicates.none_done",
    "Plex confirmed no change.",
    "Duplicate albums, Plex artist items and Plex playlist repeats: a change ended and Plex "
    "confirmed none of it. What went wrong follows.",
)
PLEX_TOOLS_AGAIN_CHANGED = Message(
    "tools.album_duplicates.again_changed",
    "Changed in Plex since the check: look again",
    "Duplicate albums and Plex artist items, why a result comes back after a change left it out.",
)
PLEX_TOOLS_AGAIN_UNFINISHED = Message(
    "tools.album_duplicates.again_unfinished",
    "Plex did not confirm the last change: look again",
    "Duplicate albums and Plex artist items, why a result comes back after a change.",
)
PLEX_TOOLS_AGAIN_ATTEMPT = Message(
    "tools.album_duplicates.again_attempt",
    "{why} · attempt {n}",
    "Duplicate albums and Plex artist items: a result came back more than once. Why starts with "
    "a capital and reads for example: Changed in Plex since the check: look again.",
    fields={"why": "text", "n": "number"},
)
PLEX_TOOLS_AGAIN_UNKNOWN = Message(
    "tools.album_duplicates.again_unknown",
    "Changed in Plex since the check: check again",
    "Duplicate albums, why a folder can't be changed before the next check.",
)
PLEX_TOOLS_CHANGED_MEANWHILE = Message(
    "tools.album_duplicates.changed_meanwhile",
    "Not merged, because Plex changed in the meantime: {names}.",
    "Duplicate albums and Plex artist items, after a change. Names of albums or artists follow.",
    fields={"names": "text"},
)
ALBUM_DUPLICATES_JOURNAL_TIP = Message(
    "tools.album_duplicates.journal_tip",
    "Lists the newest album merges.",
    "Duplicate albums, tip of an entry of the More menu.",
)

# Plex playlists ----------------------------------------------------------------------------------

PLEX_PLAYLISTS_LONG_HELP = Message(
    "tools.plex_playlists.long_help",
    "BeatNeat can create a Plex playlist with up to 1,000,000 different songs. "
    "Before editing a long playlist, it saves the old order in parts. "
    "If you stop, open Change history to undo the change. If someone else changed the "
    "playlist, check it in Plex before trying again.",
    "Help for long Plex playlists and stopping during an edit.",
)
PLEX_PLAYLISTS_FILE_LIMIT = Message(
    "tools.plex_playlists.file_limit",
    "BeatNeat can save a playlist file up to 8 MB. For a larger file, narrow the rules.",
    "Before checking or saving a playlist file.",
)
PLEX_PLAYLISTS_RECIPE_LIMIT = Message(
    "tools.plex_playlists.recipe_limit",
    "A recipe holds up to 1,000,000 songs. Make smaller playlists or narrow the rules.",
    "Before checking or saving a Plex recipe.",
)
PLEX_PLAYLISTS_SUBTITLE = Message(
    "tools.plex_playlists.subtitle",
    "Playlists from rules, a selection or an M3U file",
    "Plex playlists, the line below the title.",
)
PLEX_PLAYLISTS_BUILDER = Message(
    "tools.plex_playlists.builder",
    "Builder",
    "Plex playlists, switch: build a playlist.",
)
PLEX_PLAYLISTS_HISTORY = Message(
    "tools.plex_playlists.history",
    "History",
    "Plex playlists, switch: the earlier changes.",
)
PLEX_PLAYLISTS_HISTORY_COUNT = Message(
    "tools.plex_playlists.history_count",
    "History ({n})",
    "Plex playlists, switch: the earlier changes and how many there are.",
    plural="History ({n})",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_VIEW = Message(
    "tools.plex_playlists.view",
    "Builder or history",
    "Plex playlists, spoken name of the switch.",
)
PLEX_PLAYLISTS_UNSAVED = Message(
    "tools.plex_playlists.unsaved",
    "Unsaved edits",
    "Plex playlists, badge beside the recipe.",
)
PLEX_PLAYLISTS_NOT_SAVED = Message(
    "tools.plex_playlists.not_saved",
    "New recipe, not saved",
    "Plex playlists, badge beside the recipe.",
)
PLEX_PLAYLISTS_SOURCE = Message(
    "tools.plex_playlists.source",
    "1 · Source",
    "Plex playlists, heading of a part of the builder.",
)
PLEX_PLAYLISTS_RULES_HEADING = Message(
    "tools.plex_playlists.rules_heading",
    "2 · Rules · all must match",
    "Plex playlists, heading of a part of the builder.",
)
PLEX_PLAYLISTS_ORDER = Message(
    "tools.plex_playlists.order",
    "3 · Order",
    "Plex playlists, heading of a part of the builder.",
)
PLEX_PLAYLISTS_FIXED_ORDER = Message(
    "tools.plex_playlists.fixed_order",
    "2 · Order",
    "Plex playlists, a fixed list skips the rules.",
)
PLEX_PLAYLISTS_FIXED_SAVE_TO = Message(
    "tools.plex_playlists.fixed_save_to",
    "3 · Save to",
    "Plex playlists, destination for a fixed list.",
)
PLEX_PLAYLISTS_SAVE_TO = Message(
    "tools.plex_playlists.save_to",
    "4 · Save to",
    "Plex playlists, heading of a part of the builder: where the playlist goes.",
)
PLEX_PLAYLISTS_SOURCE_RULES = Message(
    "tools.plex_playlists.source_rules",
    "Rules",
    "Plex playlists, source of the tracks.",
)
PLEX_PLAYLISTS_SOURCE_SELECTED = Message(
    "tools.plex_playlists.source_selected",
    "Selected in Library",
    "Plex playlists, source of the tracks.",
)
PLEX_PLAYLISTS_SOURCE_SELECTED_COUNT = Message(
    "tools.plex_playlists.source_selected_count",
    "Selected in Library ({n})",
    "Plex playlists, source of the tracks, with their number.",
    plural="Selected in Library ({n})",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_SOURCE_FILE = Message(
    "tools.plex_playlists.source_file",
    "M3U file",
    "Plex playlists, source of the tracks.",
)
PLEX_PLAYLISTS_SELECT_FIRST = Message(
    "tools.plex_playlists.select_first",
    "Select tracks in Library first.",
    "Plex playlists, why a source is off.",
)
PLEX_PLAYLISTS_FIXED_LIST = Message(
    "tools.plex_playlists.fixed_list",
    "{n} track selected in Library becomes a fixed list.",
    "Plex playlists, below the source.",
    plural="{n} tracks selected in Library become a fixed list, in the order shown.",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_ADD_RULE = Message(
    "tools.plex_playlists.add_rule",
    "Add rule",
    "Plex playlists, button with a menu of the fields a rule can use.",
)
PLEX_PLAYLISTS_MORE_FIELDS = Message(
    "tools.plex_playlists.more_fields",
    "Another field",
    "Plex playlists, submenu of the Add rule button.",
)
PLEX_PLAYLISTS_RULE_LIMIT = Message(
    "tools.plex_playlists.rule_limit",
    "A recipe takes 25 rules of this kind at most.",
    "Plex playlists, why the submenu is off.",
)
PLEX_PLAYLISTS_REMOVE_RULE = Message(
    "tools.plex_playlists.remove_rule",
    "Remove rule: {rule}",
    "Plex playlists, button beside a rule.",
    fields={"rule": "text"},
)
PLEX_PLAYLISTS_RULE_IS = Message(
    "tools.plex_playlists.rule_is",
    "{field} is {value}",
    "Plex playlists, a rule as a sentence.",
    fields={"field": "text", "value": "text"},
)
PLEX_PLAYLISTS_RULE_CONTAINS = Message(
    "tools.plex_playlists.rule_contains",
    "{field} contains {value}",
    "Plex playlists, a rule as a sentence.",
    fields={"field": "text", "value": "text"},
)
PLEX_PLAYLISTS_RULE_LEAST = Message(
    "tools.plex_playlists.rule_least",
    "{field} at least {value}",
    "Plex playlists, a rule as a sentence.",
    fields={"field": "text", "value": "text"},
)
PLEX_PLAYLISTS_RULE_MOST = Message(
    "tools.plex_playlists.rule_most",
    "{field} at most {value}",
    "Plex playlists, a rule as a sentence.",
    fields={"field": "text", "value": "text"},
)
PLEX_PLAYLISTS_RULE_RANGE = Message(
    "tools.plex_playlists.rule_range",
    "{field} {low} to {high}",
    "Plex playlists, a rule as a sentence.",
    fields={"field": "text", "low": "text", "high": "text"},
)
PLEX_PLAYLISTS_RULE_FIXED = Message(
    "tools.plex_playlists.rule_fixed",
    "Fixed in the last {n} day",
    "Plex playlists, a rule as a sentence: BeatNeat repaired the file lately.",
    plural="Fixed in the last {n} days",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_RULE_OPEN = Message(
    "tools.plex_playlists.rule_open",
    "{field}: choose a value",
    "Plex playlists, a new rule without a value.",
    fields={"field": "text"},
)
PLEX_PLAYLISTS_RULE_TIP = Message(
    "tools.plex_playlists.rule_tip",
    "Click to change this rule.",
    "Plex playlists, tip of a rule.",
)
PLEX_PLAYLISTS_NO_RULES = Message(
    "tools.plex_playlists.no_rules",
    "Add a rule to see which tracks match.",
    "Plex playlists, instead of the rules, while there are none.",
)
PLEX_PLAYLISTS_ORDER_FIELD = Message(
    "tools.plex_playlists.order_field",
    "By a field…",
    "Plex playlists, one of the orders.",
)
PLEX_PLAYLISTS_ORDER_BY = Message(
    "tools.plex_playlists.order_by",
    "Order by",
    "Plex playlists, spoken name of the list of fields.",
)
PLEX_PLAYLISTS_RANDOM_NOTE = Message(
    "tools.plex_playlists.random_note",
    "Drawn once and kept with the recipe. Choose Randomize again for a new order.",
    "Plex playlists, below the order.",
)
PLEX_PLAYLISTS_TO_NEW = Message(
    "tools.plex_playlists.to_new",
    "New Plex playlist",
    "Plex playlists, where the playlist goes.",
)
PLEX_PLAYLISTS_TO_EXISTING = Message(
    "tools.plex_playlists.to_existing",
    "A playlist in Plex",
    "Plex playlists, where the playlist goes: one that exists.",
)
PLEX_PLAYLISTS_TO_FILE = Message(
    "tools.plex_playlists.to_file",
    "Playlist file for Navidrome",
    "Plex playlists, where the playlist goes.",
)
PLEX_PLAYLISTS_TO_FILE_WHY = Message(
    "tools.plex_playlists.to_file_why",
    "Map a Navidrome folder in Settings first.",
    "Plex playlists, why a playlist file can't be chosen.",
)
PLEX_PLAYLISTS_TO_EXISTING_WHY = Message(
    "tools.plex_playlists.to_existing_why",
    "To update other ordinary music playlists, allow it in Plex settings.",
    "Plex playlists, why this choice is off.",
)
PLEX_PLAYLISTS_CHOOSE_PLAYLIST = Message(
    "tools.plex_playlists.choose_playlist",
    "Choose a playlist",
    "Plex playlists, the empty list of playlists.",
)
PLEX_PLAYLISTS_MADE_BY = Message(
    "tools.plex_playlists.made_by",
    "{name} · made by this recipe",
    "Plex playlists, the playlist this recipe wrote last.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_NEW_NAME = Message(
    "tools.plex_playlists.new_name",
    "New playlist name",
    "Plex playlists, caption of the name field.",
)
PLEX_PLAYLISTS_RECIPE_NAME = Message(
    "tools.plex_playlists.recipe_name",
    "Recipe name",
    "Plex playlists, caption of the name field, when a playlist in Plex is updated.",
)
PLEX_PLAYLISTS_NAME_TAKEN = Message(
    "tools.plex_playlists.name_taken",
    "“{name}” is in Plex already. Enter another name, or choose it above to update it.",
    "Plex playlists, below the name field.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_NAME_FIRST = Message(
    "tools.plex_playlists.name_first",
    "Enter a name first.",
    "Plex playlists, beside the button that is off.",
)
PLEX_PLAYLISTS_CHECKING = Message(
    "tools.plex_playlists.checking",
    "Looking for matching tracks…",
    "Plex playlists, headline while the preview is made.",
)
PLEX_PLAYLISTS_LIVE_NOTE = Message(
    "tools.plex_playlists.live_note",
    "The preview follows your edits. Nothing is written.",
    "Plex playlists, below the headline.",
)
PLEX_PLAYLISTS_MANY_FOLDERS = Message(
    "tools.plex_playlists.many_folders",
    "Plex is asked about {n} folder, so this waits until you pause.",
    "Plex playlists, below the headline before a long preview.",
    plural="Plex is asked about {n} folders, so this waits until you pause.",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_ASKING = Message(
    "tools.plex_playlists.asking",
    "Finding the songs in Plex: {done} of {total}",
    "Plex playlists, below the headline while the preview asks Plex.",
    fields={"done": "number", "total": "number"},
)
PLEX_PLAYLISTS_NEW_RANDOM = Message(
    "tools.plex_playlists.new_random",
    "The songs already there take a new random order. After this, it stays when songs come or go.",
    "Plex playlists, below the headline of a preview.",
)
PLEX_PLAYLISTS_CHECKED = Message(
    "tools.plex_playlists.checked",
    "Checked {when} · Nothing is written before you confirm.",
    "Plex playlists, below the headline.",
    fields={"when": "text"},
)
PLEX_PLAYLISTS_MATCH = Message(
    "tools.plex_playlists.match",
    "{n} track matches",
    "Plex playlists, headline of the preview.",
    plural="{n} tracks match",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_LISTED = Message(
    "tools.plex_playlists.listed",
    "{n} track in the list",
    "Plex playlists, headline of the preview of selected tracks.",
    plural="{n} tracks in the list",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_CHANGES = Message(
    "tools.plex_playlists.changes",
    "{n} change",
    "Plex playlists, how much a playlist changes.",
    plural="{n} changes",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_CHANGES_IN_PLEX = Message(
    "tools.plex_playlists.changes_in_plex",
    "{name} · {n} change in Plex",
    "Plex playlists, left in the bar.",
    plural="{name} · {n} changes in Plex",
    fields={"name": "text", "n": "number"},
)
PLEX_PLAYLISTS_CHANGES_IN_FILE = Message(
    "tools.plex_playlists.changes_in_file",
    "{name} · {n} change in the playlist file",
    "Plex playlists, left in the bar.",
    plural="{name} · {n} changes in the playlist file",
    fields={"name": "text", "n": "number"},
)
PLEX_PLAYLISTS_NEW_IN_PLEX = Message(
    "tools.plex_playlists.new_in_plex",
    "{name} · new playlist with {n} track",
    "Plex playlists, left in the bar.",
    plural="{name} · new playlist with {n} tracks",
    fields={"name": "text", "n": "number"},
)
PLAYLIST_ONE_REPEAT = Message(
    "tools.playlist.one_repeat",
    "This playlist holds 1 song twice. Take the repeat out first.",
    "Updating a playlist would lose the repeat.",
)
PLAYLIST_REPEATS = Message(
    "tools.playlist.repeats",
    "This playlist repeats {n} song. Take the repeats out first.",
    "More than one extra entry. Count songs, not entries.",
    plural="This playlist repeats {n} songs. Take the repeats out first.",
    fields={"n": "number"},
)
PLAYLIST_OPEN_REPEATS = Message(
    "tools.playlist.open_repeats", "Open Playlist repeats", "Check this playlist in Plex."
)
PLEX_PLAYLISTS_START = Message(
    "tools.plex_playlists.start",
    "Choose a saved playlist recipe or make a new one: rules that find the songs",
    "Plex playlists, headline before anything is chosen.",
)
PLEX_PLAYLISTS_START_NOTE = Message(
    "tools.plex_playlists.start_note",
    "The preview on this page follows what you choose. Nothing is written before you confirm.",
    "Plex playlists, below that headline.",
)
PLEX_PLAYLISTS_STOPPED = Message(
    "tools.plex_playlists.stopped",
    "The preview is not complete",
    "Plex playlists, headline after a preview that failed or was refused.",
)
PLEX_PLAYLISTS_FACT_RULES = Message(
    "tools.plex_playlists.fact_rules",
    "{n} rule",
    "Plex playlists, small line in the step bar.",
    plural="{n} rules",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_FACT_TRACKS = Message(
    "tools.plex_playlists.fact_tracks",
    "{n} selected track",
    "Plex playlists, small line in the step bar.",
    plural="{n} selected tracks",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_FACT_LIVE = Message(
    "tools.plex_playlists.fact_live",
    "{n} match · live",
    "Plex playlists, small line in the step bar: the preview follows the edits.",
    plural="{n} match · live",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_FACT_UNDO = Message(
    "tools.plex_playlists.fact_undo",
    "Undo in Activity",
    "Plex playlists, small line in the step bar.",
)
PLEX_PLAYLISTS_NOW_AFTER = Message(
    "tools.plex_playlists.now_after",
    "Now in Plex → After",
    "Plex playlists, heading of the comparison.",
)
PLEX_PLAYLISTS_NOW_AFTER_FILE = Message(
    "tools.plex_playlists.now_after_file",
    "Now in the file → After",
    "Plex playlists, heading of the comparison of a playlist file.",
)
PLEX_PLAYLISTS_NEW_ORDER = Message(
    "tools.plex_playlists.new_order",
    "The new playlist",
    "Plex playlists, heading of the list of a new playlist.",
)
PLEX_PLAYLISTS_COMPARE_NONE = Message(
    "tools.plex_playlists.compare_none",
    "Now → After",
    "Plex playlists, heading of the empty comparison.",
)
PLEX_PLAYLISTS_COLUMN_NOW = Message(
    "tools.plex_playlists.column_now",
    "Now",
    "Plex playlists, column: the place in the playlist now.",
)
PLEX_PLAYLISTS_COLUMN_AFTER = Message(
    "tools.plex_playlists.column_after",
    "After",
    "Plex playlists, column: the place in the playlist afterwards.",
)
PLEX_PLAYLISTS_ALL = Message(
    "tools.plex_playlists.all",
    "All",
    "Plex playlists, filter chip.",
)
PLEX_PLAYLISTS_WHY_REMOVED = Message(
    "tools.plex_playlists.why_removed",
    "“{track}” is number {now} now. This recipe does not pick it, so it leaves "
    "the playlist. The song stays in your library.",
    "Plex playlists, about the selected track.",
    fields={"track": "text", "now": "text"},
)
PLEX_PLAYLISTS_WHY_ADDED = Message(
    "tools.plex_playlists.why_added",
    "“{track}” matches and is not in the playlist yet. It becomes number {after}.",
    "Plex playlists, about the selected track.",
    fields={"track": "text", "after": "text"},
)
PLEX_PLAYLISTS_WHY_MOVED = Message(
    "tools.plex_playlists.why_moved",
    "“{track}” moves from {now} to {after}, where the chosen order puts it.",
    "Plex playlists, about the selected track.",
    fields={"track": "text", "now": "text", "after": "text"},
)
PLEX_PLAYLISTS_WHY_KEPT = Message(
    "tools.plex_playlists.why_kept",
    "“{track}” stays, in the same order as its neighbors.",
    "Plex playlists, about the selected track.",
    fields={"track": "text"},
)
PLEX_PLAYLISTS_WHY_NEW = Message(
    "tools.plex_playlists.why_new",
    "“{track}” becomes number {after} of the new playlist.",
    "Plex playlists, about the selected track.",
    fields={"track": "text", "after": "text"},
)
PLEX_PLAYLISTS_SAVE_ONLY = Message(
    "tools.plex_playlists.save_only",
    "Save recipe only",
    "Plex playlists, button: nothing changes in Plex.",
)
PLEX_PLAYLISTS_SAVE_ONLY_TIP = Message(
    "tools.plex_playlists.save_only_tip",
    "Keeps your rules in BeatNeat. Plex and playlist files stay as they are.",
    "Plex playlists, tip of that button.",
)
PLEX_PLAYLISTS_SAVED_SAME = Message(
    "tools.plex_playlists.saved_same",
    "The recipe is saved as it is.",
    "Plex playlists, why Save is off.",
)
PLEX_PLAYLISTS_SAVE_CREATE = Message(
    "tools.plex_playlists.save_create",
    "Save and create playlist…",
    "Plex playlists, the button that writes.",
)
PLEX_PLAYLISTS_SAVE_UPDATE = Message(
    "tools.plex_playlists.save_update",
    "Save and update playlist…",
    "Plex playlists, the button that writes.",
)
PLEX_PLAYLISTS_CREATE = Message(
    "tools.plex_playlists.create",
    "Create playlist…",
    "Plex playlists, the button that writes, when the recipe is saved.",
)
PLEX_PLAYLISTS_UPDATE = Message(
    "tools.plex_playlists.update",
    "Update playlist…",
    "Plex playlists, the button that writes, when the recipe is saved.",
)
PLEX_PLAYLISTS_SAVE_FILE = Message(
    "tools.plex_playlists.save_file",
    "Save and write file…",
    "Plex playlists, the button that writes a playlist file.",
)
PLEX_PLAYLISTS_WRITE_FILE = Message(
    "tools.plex_playlists.write_file",
    "Write playlist file…",
    "Plex playlists, the button that writes a playlist file, when the recipe is saved.",
)
PLEX_PLAYLISTS_WHY_SAVE_UPDATE = Message(
    "tools.plex_playlists.why_save_update",
    "Saves the recipe with your edits, then changes the playlist after one confirmation.",
    "Plex playlists, beside the button.",
)
PLEX_PLAYLISTS_WHY_UPDATE = Message(
    "tools.plex_playlists.why_update",
    "Shows the change once more before anything is written.",
    "Plex playlists, beside the button.",
)
PLEX_PLAYLISTS_WHY_WAIT = Message(
    "tools.plex_playlists.why_wait",
    "Wait until the preview is ready.",
    "Plex playlists, beside the button that is off.",
)
PLEX_PLAYLISTS_WHY_PREVIEW = Message(
    "tools.plex_playlists.why_preview",
    "The preview must be complete first.",
    "Plex playlists, beside the button that is off.",
)
PLEX_PLAYLISTS_WHY_TAGS = Message(
    "tools.plex_playlists.why_tags",
    "Read the BPM, key and mood tags first, so that no match is missing.",
    "Plex playlists, beside the button that is off.",
)
PLEX_PLAYLISTS_WHY_CHOOSE_FILE = Message(
    "tools.plex_playlists.why_choose_file",
    "Choose a playlist file first.",
    "Plex playlists, beside the button that is off.",
)
PLEX_PLAYLISTS_CONFIRM_CREATE = Message(
    "tools.plex_playlists.confirm_create",
    "Create “{name}” in Plex",
    "Plex playlists, title of the confirmation.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_CONFIRM_UPDATE = Message(
    "tools.plex_playlists.confirm_update",
    "Update “{name}” in Plex",
    "Plex playlists, title of the confirmation.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_CONFIRM_FILE = Message(
    "tools.plex_playlists.confirm_file",
    "Write the playlist file “{name}”",
    "Plex playlists, title of the confirmation.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_SUMMARY_CHANGE = Message(
    "tools.plex_playlists.summary_change",
    "The playlist has {before} now and {after} afterwards. Your music files do not change.",
    "Plex playlists, the confirmation. Both are counted songs, for example: 43 songs.",
    fields={"before": "text", "after": "text"},
)
PLEX_PLAYLISTS_SUMMARY_NEW = Message(
    "tools.plex_playlists.summary_new",
    "A new playlist with {after}. Your music files do not change.",
    "Plex playlists, the confirmation.",
    fields={"after": "text"},
)
PLEX_PLAYLISTS_SONGS = Message(
    "tools.plex_playlists.songs",
    "{n} song",
    "Plex playlists, in a sentence of the confirmation.",
    plural="{n} songs",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_SAVES_RECIPE = Message(
    "tools.plex_playlists.saves_recipe",
    "Save the recipe “{name}” with your edits.",
    "Plex playlists, a step of the confirmation.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_LEAVES_OUT = Message(
    "tools.plex_playlists.leaves_out",
    "Songs that leave the playlist stay in your library.",
    "Plex playlists, a step of the confirmation.",
)
PLEX_PLAYLISTS_UNDO_LATER = Message(
    "tools.plex_playlists.undo_later",
    "Undo in Activity puts back the previous order.",
    "Plex playlists, the confirmation.",
)
PLEX_PLAYLISTS_UNDO_NEW = Message(
    "tools.plex_playlists.undo_new",
    "Undo in Activity removes the new playlist if it is unchanged. If you added songs, "
    "Undo keeps the playlist and removes only the entries BeatNeat confirmed it added.",
    "Plex playlists, the confirmation.",
)
PLEX_PLAYLISTS_CREATE_BUTTON = Message(
    "tools.plex_playlists.create_button",
    "Create playlist",
    "Plex playlists, button of the confirmation.",
)
PLEX_PLAYLISTS_UPDATE_BUTTON = Message(
    "tools.plex_playlists.update_button",
    "Update playlist",
    "Plex playlists, button of the confirmation.",
)
PLEX_PLAYLISTS_FILE_BUTTON = Message(
    "tools.plex_playlists.file_button",
    "Write file",
    "Plex playlists, button of the confirmation.",
)
PLEX_PLAYLISTS_WRITING = Message(
    "tools.plex_playlists.writing",
    "Changing “{name}”",
    "Plex playlists, running line.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_WRITING_NOTE = Message(
    "tools.plex_playlists.writing_note",
    "Each change is read back from Plex. Cancel is possible before the first one.",
    "Plex playlists, below the running line.",
)
PLEX_PLAYLISTS_DELETING = Message(
    "tools.plex_playlists.deleting",
    "Deleting the recipe",
    "Plex playlists, running line.",
)
PLEX_PLAYLISTS_SAVES_OVER = Message(
    "tools.plex_playlists.saves_over",
    "Your edits replace the saved recipe “{name}”. Undo puts back the playlist, not the recipe.",
    "Plex playlists, the confirmation.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_DELETE_NO_UNDO = Message(
    "tools.plex_playlists.delete_no_undo",
    "A deleted recipe has no Undo. You can create it again.",
    "Plex playlists, the confirmation before a recipe is deleted.",
)
PLEX_PLAYLISTS_RECIPE_SAVED = Message(
    "tools.plex_playlists.recipe_saved",
    "The recipe is saved.",
    "Plex playlists, result, after the reason why the playlist was not changed.",
)
PLEX_PLAYLISTS_LEFT = Message(
    "tools.plex_playlists.left",
    "You left this page before the question, so nothing was changed. Choose the button again.",
    "Plex playlists, result of a step that ended while another page was open.",
)
PLAYLIST_BPM_VARIANTS = Message(
    "tools.plex_playlists.bpm_variants",
    "Count half and double tempo too",
    "Playlists, BPM rule option.",
)
PLAYLIST_BPM_HINT = Message(
    "tools.plex_playlists.bpm_found",
    "{n} song matches with “{choice}” in the BPM rule.",
    "Playlists, no song matched the BPM rule. {choice} is the option in that rule.",
    plural="{n} songs match with “{choice}” in the BPM rule.",
    fields={"n": "number", "choice": "text"},
)

PLEX_PLAYLISTS_BPM_ORDER = Message(
    "tools.plex_playlists.bpm_order",
    "Enter a BPM minimum at or below the maximum.",
    "Plex playlists, why there is no preview.",
)
PLEX_PLAYLISTS_NAME_SIGNS = Message(
    "tools.plex_playlists.name_signs",
    "The name has a character that can't be shown. Type the name again.",
    "Plex playlists, why the recipe can't be saved.",
)
PLEX_PLAYLISTS_NOT_USABLE = Message(
    "tools.plex_playlists.not_usable",
    "BeatNeat can't use these choices together. Check the rules, the order and where to save.",
    "Plex playlists, why there is no preview.",
)
PLEX_PLAYLISTS_LEAVE = Message(
    "tools.plex_playlists.leave",
    "“{name}” has edits that are not saved.",
    "Plex playlists, question before another recipe is shown.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_LEAVE_NEW = Message(
    "tools.plex_playlists.leave_new",
    "The new recipe is not saved.",
    "Plex playlists, question before another recipe is shown.",
)
PLEX_PLAYLISTS_LEAVE_HINT = Message(
    "tools.plex_playlists.leave_hint",
    "Save it before you go on, or go on without your edits. Saving changes nothing in Plex.",
    "Plex playlists, that question.",
)
PLEX_PLAYLISTS_LEAVE_SAVE = Message(
    "tools.plex_playlists.leave_save",
    "Save recipe",
    "Plex playlists, button of that question.",
)
PLEX_PLAYLISTS_LEAVE_DROP = Message(
    "tools.plex_playlists.leave_drop",
    "Drop the edits",
    "Plex playlists, button of that question.",
)
PLEX_PLAYLISTS_LEAVE_STAY = Message(
    "tools.plex_playlists.leave_stay",
    "Keep editing",
    "Plex playlists, button of that question.",
)
PLEX_PLAYLISTS_DECLINED = Message(
    "tools.plex_playlists.declined",
    "Nothing was changed. Your edits are kept.",
    "Plex playlists, after Cancel in the confirmation.",
)
PLEX_PLAYLISTS_OUTDATED = Message(
    "tools.plex_playlists.outdated",
    "The playlist or the matching tracks changed since the preview, so nothing "
    "was written to the playlist. The recipe is saved. Look at the new preview, "
    "then choose the button again.",
    "Plex playlists, red card.",
)
PLEX_PLAYLISTS_NO_ANSWER = Message(
    "tools.plex_playlists.no_answer",
    "The background server didn't answer while it checked the playlist. Nothing was "
    "written to the playlist. The recipe is saved.",
    "Plex playlists, red card.",
)
PLEX_PLAYLISTS_SAVED = Message(
    "tools.plex_playlists.saved",
    "Saved “{name}”. Nothing changed in Plex.",
    "Plex playlists, result.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_DONE = Message(
    "tools.plex_playlists.done",
    "Plex verified “{name}”: {n} song in the new order.",
    "Plex playlists, result.",
    plural="Plex verified “{name}”: {n} songs in the new order.",
    fields={"name": "text", "n": "number"},
)
PLEX_PLAYLISTS_DONE_HINT = Message(
    "tools.plex_playlists.done_hint",
    "Puts back the playlist as it was. History lists this change too.",
    "Plex playlists, beside the Undo button after a change.",
)
PLEX_PLAYLISTS_UNDO = Message(
    "tools.plex_playlists.undo",
    "Undo this change…",
    "Plex playlists, button.",
)
PLEX_PLAYLISTS_KEEP = Message(
    "tools.plex_playlists.keep",
    "Keep it as it is…",
    "Plex playlists, button: end an unfinished change without putting the old order back.",
)
PLAYLIST_TRANSFER = Message(
    "tools.plex_playlists.transfer",
    "Move each song to its new place and keep repeated songs in order. Smart "
    "playlists and music files stay unchanged.",
    "Plex playlists, moving songs and restoring their places.",
)
PLAYLIST_INCOMPLETE_COPY = Message(
    "tools.plex_playlists.incomplete_copy",
    "The saved playlist is incomplete.",
    "Plex playlists, moving songs and restoring their places.",
)
PLAYLIST_PLACES = Message(
    "tools.plex_playlists.places",
    "Songs keep their places",
    "Plex playlists, moving songs and restoring their places.",
)
PLAYLIST_PLACES_HELP = Message(
    "tools.plex_playlists.places_help",
    "Repeated songs keep their places. If BeatNeat cannot tell what changed, open "
    "Playlists to restore the saved list or leave the current list "
    "alone.",
    "Plex playlists, moving songs and restoring their places.",
)
PLAYLIST_ENTRY_ADDED = Message(
    "tools.plex_playlists.entry_added",
    "Plex confirmed the new playlist entry.",
    "Plex playlists, the journal records a confirmed addition before moving it.",
)
PLAYLIST_KEPT_OTHER_ENTRIES = Message(
    "tools.plex_playlists.kept_other_entries",
    "BeatNeat kept the playlist because it contains songs BeatNeat didn't add.",
    "Plex playlists, Undo left entries that were not in the saved list of additions.",
)
PLAYLIST_ADD_UNCONFIRMED = Message(
    "tools.plex_playlists.add_unconfirmed",
    "BeatNeat couldn't confirm which entry it added. It won't change this playlist until "
    "you choose what to do on the Playlists page. Restoring the saved list replaces later edits.",
    "Plex playlists, an interrupted addition needs a decision in Playlists.",
)
PLAYLIST_OPEN_CHOICES = Message(
    "tools.plex_playlists.open_choices",
    "Open Playlists",
    "Undo stopped. Open the Playlists page without making another change.",
)
PLAYLIST_SHOW_CHOICES = Message(
    "tools.plex_playlists.show_choices",
    "Show choices",
    "On the Playlists page, go to the interrupted change without selecting an answer.",
)
PLAYLIST_BRING_BACK = Message(
    "tools.plex_playlists.bring_back",
    "Bring back the list as it was before",
    "Plex playlists, resolving an interrupted change.",
)
PLAYLIST_LEAVE = Message(
    "tools.plex_playlists.leave_as_is",
    "Leave it as it is",
    "Plex playlists, resolving an interrupted change.",
)
PLEX_REPEATS_STOPPED = Message(
    "tools.plex_playlists.repeats_stopped",
    "Repeat removal stopped. On the Playlists page, bring back the old list "
    "or leave it as it is before you preview again.",
    "Plex playlists, a cancelled removal needs a choice before a new removal.",
)
PLAYLIST_CARRY_INTERRUPTED = Message(
    "tools.plex_playlists.interrupted",
    "“{name}” stopped at song {position}. Choose what to do with this playlist.",
    "Plex playlists, resolving an interrupted change.",
    fields={"name": "text", "position": "text"},
)
PLAYLIST_STILL_WAITING = Message(
    "tools.plex_playlists.still_waiting",
    "“{name}” has waited more than 7 days for {n} entry. Choose what to do with this playlist.",
    "Plex playlists, a song that BeatNeat could not put back.",
    plural="“{name}” has waited more than 7 days for {n} entries. Choose what to do with this "
    "playlist.",
    fields={"name": "text", "n": "number"},
)
PLAYLIST_LEAVE_WAITING = Message(
    "tools.plex_playlists.leave_waiting",
    "Stop trying to put {n} entry back? Plex stays as it is. A nightly copy may lose this song. "
    "This choice cannot be undone.",
    "Plex playlists, giving up on overdue entries from one change.",
    plural="Stop trying to put {n} entries back? Plex stays as it is. A nightly copy may lose "
    "these songs. This choice cannot be undone.",
    fields={"n": "number"},
)
PLAYLIST_UNDO_RESTORE = Message(
    "tools.plex_playlists.undo_restore",
    "Undo the restore of “{name}”",
    "Plex playlists, resolving an interrupted change.",
    fields={"name": "text"},
)
PLAYLIST_RESTORE_WARNING = Message(
    "tools.plex_playlists.restore_warning",
    "Replace the current list of {now} songs with the saved list of {before}? "
    "Later edits will be lost. You can undo this here.",
    "Plex playlists, resolving an interrupted change.",
    fields={"now": "text", "before": "text"},
)
PLAYLIST_LEAVE_WARNING = Message(
    "tools.plex_playlists.leave_warning",
    "Close this change without editing the playlist? BeatNeat will stop trying to finish it.",
    "Plex playlists, resolving an interrupted change.",
)
PLAYLIST_CLOSED = Message(
    "tools.plex_playlists.closed",
    "The playlist change is closed.",
    "Plex playlists, resolving an interrupted change.",
)
PLAYLIST_UNDO_WARNING = Message(
    "tools.plex_playlists.undo_warning",
    "Put back the {before} songs from just before the restore?",
    "Plex playlists, resolving an interrupted change.",
    fields={"before": "text"},
)
PLEX_PLAYLISTS_UNFINISHED = Message(
    "tools.plex_playlists.unfinished",
    "A change of “{name}” did not finish. Plex may hold only a part of it. Undo "
    "it, or keep the playlist as it is.",
    "Plex playlists, card when the page opens.",
    fields={"name": "text"},
)
PLEX_PLAYLISTS_SETUP = Message(
    "tools.plex_playlists.setup",
    "Connect Plex to make Plex playlists",
    "Plex playlists, panel while Plex is not set up.",
)
PLEX_PLAYLISTS_SETUP_NOTE = Message(
    "tools.plex_playlists.setup_note",
    "BeatNeat reads your playlists from Plex and changes only the one you "
    "confirm. A playlist file for Navidrome works without Plex once its folder "
    "is mapped.",
    "Plex playlists, that panel.",
)
PLEX_PLAYLISTS_SETUP_BUTTON = Message(
    "tools.plex_playlists.setup_button",
    "Set up Plex",
    "Plex playlists, that panel.",
)
PLEX_PLAYLISTS_SETUP_FILE = Message(
    "tools.plex_playlists.setup_file",
    "Map a Navidrome folder",
    "Plex playlists, that panel.",
)
PLEX_PLAYLISTS_THIS_RECIPE = Message(
    "tools.plex_playlists.this_recipe",
    "This recipe",
    "Plex playlists, filter chip of the history.",
)
PLEX_PLAYLISTS_FROM_FILES = Message(
    "tools.plex_playlists.from_files",
    "From M3U files",
    "Plex playlists, filter chip of the history.",
)
PLEX_PLAYLISTS_ALL_CHANGES = Message(
    "tools.plex_playlists.all_changes",
    "All playlists",
    "Plex playlists, filter chip of the history.",
)
PLEX_PLAYLISTS_WHEN = Message(
    "tools.plex_playlists.when",
    "When",
    "Plex playlists, column of the history.",
)
PLEX_PLAYLISTS_STATE = Message(
    "tools.plex_playlists.state",
    "State",
    "Plex playlists, column of the history.",
)
PLEX_PLAYLISTS_STATE_UNDONE = Message(
    "tools.plex_playlists.state_undone",
    "Undone",
    "Plex playlists, state of a change.",
)
PLEX_PLAYLISTS_STATE_KEPT = Message(
    "tools.plex_playlists.state_kept",
    "Kept as it was",
    "Plex playlists, state of an unfinished change that was closed.",
)
PLEX_PLAYLISTS_STATE_OPEN = Message(
    "tools.plex_playlists.state_open",
    "Not finished",
    "Plex playlists, state of a change.",
)
PLEX_PLAYLISTS_DID_CREATE = Message(
    "tools.plex_playlists.did_create",
    "Created with {n} song",
    "Plex playlists, what a change did.",
    plural="Created with {n} songs",
    fields={"n": "number"},
)
PLEX_PLAYLISTS_DID_UPDATE = Message(
    "tools.plex_playlists.did_update",
    "{before} → {n} song",
    "Plex playlists, what a change did to the length of a playlist.",
    plural="{before} → {n} songs",
    fields={"before": "number", "n": "number"},
)
PLEX_PLAYLISTS_DID_FILE = Message(
    "tools.plex_playlists.did_file",
    "Playlist file written",
    "Plex playlists, what a change did.",
)
ACTIVITY_PLAYLIST_COPY_UNAVAILABLE = Message(
    "activity.playlist_copy_unavailable",
    "Can't undo. The recovery copy is missing, unreadable or the wrong size",
    "Activity, why a playlist file cannot be restored.",
)
ACTIVITY_PLAYLIST_LEFT = Message(
    "activity.playlist_left",
    "Saved by another program, so that version stays: {names}",
    "Activity, a change that left a playlist as another program had saved it. The names of the "
    "playlists.",
    fields={"names": "text"},
)
ACTIVITY_PLAYLIST_OLD = Message(
    "activity.playlist_old",
    "Old version: {path}",
    "Activity, where BeatNeat's copy of a playlist from before the change is. A file or a folder.",
    fields={"path": "text"},
)
PLEX_PLAYLISTS_HISTORY_EMPTY = Message(
    "tools.plex_playlists.history_empty",
    "Nothing here yet. A change you confirm is listed here with its Undo.",
    "Plex playlists, the empty history.",
)
PLEX_PLAYLISTS_HISTORY_SELECT = Message(
    "tools.plex_playlists.history_select",
    "Select a change to undo it.",
    "Plex playlists, beside Undo, which is off.",
)
PLEX_PLAYLISTS_HISTORY_UNDONE = Message(
    "tools.plex_playlists.history_undone",
    "This change was undone already.",
    "Plex playlists, beside Undo, which is off.",
)
PLEX_PLAYLISTS_HISTORY_HINT = Message(
    "tools.plex_playlists.history_hint",
    "Undo checks each entry first. Songs you added to a new playlist stay in Plex.",
    "Plex playlists, beside Undo.",
)
PLEX_PLAYLISTS_FILE_CHECK = Message(
    "tools.plex_playlists.file_check",
    "Check the file",
    "Plex playlists, button for an M3U file.",
)
PLEX_PLAYLISTS_FILE_CHECKING = Message(
    "tools.plex_playlists.file_checking",
    "Checking the playlist file",
    "Plex playlists, running line for an M3U file.",
)
PLEX_PLAYLISTS_FILE_FACT = Message(
    "tools.plex_playlists.file_fact",
    "{n} found",
    "Plex playlists, small line in the step bar.",
    plural="{n} found",
    fields={"n": "number"},
)

PLEX_PLAYLISTS_TAGS_UNREAD = Message(
    "tools.plex_playlists.tags_unread",
    "Tag read ended. The tags of {n} of {total} files could not be read. Preview the recipe again.",
    "Plex playlists, after the read of the tags that playlist recipes use.",
    plural="Tag read ended. The tags of {n} of {total} files could not be read. Preview the "
    "recipe again.",
    fields={"n": "number", "total": "number"},
)
PLEX_PLAYLISTS_TAGS_LEFT_OUT = Message(
    "tools.plex_playlists.tags_left_out",
    "{n} file was left out: the last scan did not find it or could not read it.",
    "Plex playlists, after the read of the tags that playlist recipes use.",
    plural="{n} files were left out: the last scan did not find them or could not read them.",
    fields={"n": "number"},
)

# Playlists (0.9.11) ------------------------------------------------------------------------------

PLAYLIST_FILE_REMOVE = Message(
    "tools.playlists.file_remove",
    "Remove this new playlist file?",
    "Activity. Title of the question before the Undo of a change that made a playlist file.",
)
PLAYLIST_FILE_REMOVED = Message(
    "tools.playlists.file_removed",
    "The new playlist file was removed. Your music files stay as they are.",
    "Activity. After the Undo of a change that made a playlist file.",
)
LISTS_TITLE = Message(
    "tools.playlists.title",
    "Playlists",
    "Playlists page. Name of the tool.",
)
LISTS_WHAT = Message(
    "tools.playlists.what",
    "Take out repeats, shuffle, keep songs by one artist apart, or build a playlist from rules",
    "Playlists page. What the tool is for, in the Tools list and under the page's title.",
)
LISTS_VIEW = Message(
    "tools.playlists.view",
    "What to do with playlists",
    "Playlists page. Name of the switch between Arrange, Build and History, for screen readers.",
)
LISTS_ARRANGE = Message(
    "tools.playlists.arrange",
    "Arrange",
    "Playlists page. Switch at the top: put a playlist in another order.",
)
LISTS_BUILD = Message(
    "tools.playlists.build",
    "Build",
    "Playlists page. Switch at the top: make a playlist from rules, picked songs or a file.",
)
LISTS_HISTORY = Message(
    "tools.playlists.history",
    "History",
    "Playlists page. Switch at the top: earlier changes.",
)
LISTS_HISTORY_OPEN = Message(
    "tools.playlists.history_open",
    "History ({n} not finished)",
    "Playlists page. Switch at the top, when changes stopped halfway.",
    plural="History ({n} not finished)",
    fields={"n": "number"},
)
LISTS_FILES_TIP = Message(
    "tools.playlists.files_tip",
    "BeatNeat changes the playlist file. Your music files stay as they are.",
    "Playlists page. Explains the chip Changes files on this page.",
)
LISTS_FIND = Message(
    "tools.playlists.find",
    "Find a playlist",
    "Playlists page. Search field above the list of playlists.",
)
LISTS_LIST = Message(
    "tools.playlists.list",
    "Your playlists",
    "Playlists page. Name of the list of playlists, for screen readers.",
)
LISTS_COLUMN_PICK = Message(
    "tools.playlists.column_pick",
    "Pick",
    "Playlists page. Column heading above the check boxes that pick playlists.",
)
LISTS_COLUMN_WHERE = Message(
    "tools.playlists.column_where",
    "Where",
    "Playlists page. Column heading: Plex, or the folder of a playlist file.",
)
LISTS_COLUMN_NOTE = Message(
    "tools.playlists.column_note",
    "Good to know",
    "Playlists page. Column heading: why a playlist can't be changed, if so.",
)
LISTS_FILE_IN = Message(
    "tools.playlists.file_in",
    "File in {folder}",
    "Playlists page. Where a playlist file is.",
    fields={"folder": "text"},
)
LISTS_CHIP_PLEX = Message(
    "tools.playlists.chip_plex",
    "Plex",
    "Playlists page. Filter chip: playlists in Plex.",
)
LISTS_CHIP_FILES = Message(
    "tools.playlists.chip_files",
    "Files",
    "Playlists page. Filter chip: playlist files.",
)
LISTS_CHIP_BLOCKED = Message(
    "tools.playlists.chip_blocked",
    "Can't be changed",
    "Playlists page. Filter chip: playlists BeatNeat can't change.",
)
LISTS_READING_LIST = Message(
    "tools.playlists.reading_list",
    "Reading your playlists…",
    "Playlists page. Heading while the list is read.",
)
LISTS_WAIT = Message(
    "tools.playlists.wait",
    "Wait until this is done, then try again.",
    "Playlists page. After a click while something still runs.",
)
LISTS_COUNT = Message(
    "tools.playlists.count",
    "{n} playlist",
    "Playlists page. Heading above the list.",
    plural="{n} playlists",
    fields={"n": "number"},
)
LISTS_SOME_MISSING = Message(
    "tools.playlists.some_missing",
    "Some playlists may be missing here.",
    "Playlists page. After the number of playlists, when a program could not be read.",
)
LISTS_NONE = Message(
    "tools.playlists.none",
    "No playlists yet",
    "Playlists page. Heading when nothing was found and everything was read.",
)
LISTS_NONE_NOTE = Message(
    "tools.playlists.none_note",
    "Connect Plex in Settings, or add a music folder that holds playlist files. You can "
    "also build a playlist here.",
    "Playlists page. Under the heading No playlists yet.",
)
LISTS_NOT_READ = Message(
    "tools.playlists.not_read",
    "Your playlists could not be read",
    "Playlists page. Heading when the list failed.",
)
LISTS_NO_MATCH = Message(
    "tools.playlists.no_match",
    "No playlist fits this filter.",
    "Playlists page. In the empty list.",
)
LISTS_FILES_AGE = Message(
    "tools.playlists.files_age",
    "BeatNeat last looked for playlist files {when}. Check for new playlists now is in Settings.",
    "Playlists page. Under the number of playlists. {when} is a time such as 2 h ago. Check for "
    "new playlists now is the name of a button in Settings.",
    fields={"when": "text"},
)
LISTS_READ_AGAIN = Message(
    "tools.playlists.read_again",
    "Read again",
    "Playlists page. Button: read the list or the playlist again.",
)
LISTS_OPEN_SETTINGS = Message(
    "tools.playlists.open_settings",
    "Open Settings",
    "Playlists page. Button beside a program that is not set up.",
)
LISTS_PICKED = Message(
    "tools.playlists.picked",
    "{n} playlist picked",
    "Playlists page. In the bar at the bottom.",
    plural="{n} playlists picked",
    fields={"n": "number"},
)
LISTS_PICK_NONE = Message(
    "tools.playlists.pick_none",
    "No playlist picked",
    "Playlists page. In the bar at the bottom.",
)
LISTS_PICK_HINT = Message(
    "tools.playlists.pick_hint",
    "Tick one or more. Looking changes nothing.",
    "Playlists page. In the bar, beside No playlist picked.",
)
LISTS_PICK_EACH = Message(
    "tools.playlists.pick_each",
    "Each one is arranged by itself. Songs never move between playlists.",
    "Playlists page. In the bar, when several playlists are picked.",
)
LISTS_PICK_SAFE = Message(
    "tools.playlists.pick_safe",
    "You see the new order first. Nothing changes until you confirm.",
    "Playlists page. In the bar, when one playlist is picked.",
)
LISTS_PICK_TOO_MANY = Message(
    "tools.playlists.pick_too_many",
    "Pick up to {n} playlists at a time.",
    "Playlists page. Why the button is off.",
    plural="Pick up to {n} playlists at a time.",
    fields={"n": "number"},
)
LISTS_PICK_BUTTON_ONE = Message(
    "tools.playlists.pick_button_one",
    "Arrange playlist",
    "Playlists page. Button: show the picked playlist with the switches.",
)
LISTS_PICK_BUTTON = Message(
    "tools.playlists.pick_button",
    "Arrange {n} playlist",
    "Playlists page. Button: show the picked playlist with the switches.",
    plural="Arrange {n} playlists",
    fields={"n": "number"},
)
LISTS_PLAYLIST = Message(
    "tools.playlists.playlist",
    "Playlist",
    "Playlists page. Column heading: the name of a playlist.",
)
LISTS_OTHERS = Message(
    "tools.playlists.others",
    "Choose playlists",
    "Playlists page. Button: back to the list of playlists.",
)
LISTS_BACK_TO_ALL = Message(
    "tools.playlists.back_to_all",
    "Back to all {n}",
    "Playlists page. Button: from one playlist back to all picked ones.",
    plural="Back to all {n}",
    fields={"n": "number"},
)
LISTS_READING_ONE = Message(
    "tools.playlists.reading_one",
    "Reading the playlist…",
    "Playlists page. Heading while one or more playlists are read.",
)
LISTS_READING = Message(
    "tools.playlists.reading",
    "Reading {n} playlist…",
    "Playlists page. Heading while one or more playlists are read.",
    plural="Reading {n} playlists…",
    fields={"n": "number"},
)
LISTS_REPEATS = Message(
    "tools.playlists.repeats",
    "Remove repeats",
    "Playlists page. Switch.",
)
LISTS_REPEATS_NOTE = Message(
    "tools.playlists.repeats_note",
    "The same song again leaves. The first one stays.",
    "Playlists page. Under the switch Remove repeats.",
)
LISTS_REPEATS_COUNT = Message(
    "tools.playlists.repeats_count",
    "{n} repeat",
    "Playlists page. Beside the switch Remove repeats: how many the playlist has.",
    plural="{n} repeats",
    fields={"n": "number"},
)
LISTS_REPEATS_NONE = Message(
    "tools.playlists.repeats_none",
    "No repeats",
    "Playlists page. Beside the switch Remove repeats.",
)
LISTS_REPEATS_KEPT = Message(
    "tools.playlists.repeats_kept",
    "{n} repeat kept in place",
    "Playlists page. Beside the switch Remove repeats, when every repeat has the tick Keep here.",
    plural="{n} repeats kept in place",
    fields={"n": "number"},
)
LISTS_SHUFFLE = Message(
    "tools.playlists.shuffle",
    "Shuffle",
    "Playlists page. Switch.",
)
LISTS_SHUFFLE_NOTE = Message(
    "tools.playlists.shuffle_note",
    "A random order. It stays the same until you shuffle again.",
    "Playlists page. Under the switch Shuffle.",
)
LISTS_SHUFFLE_AGAIN = Message(
    "tools.playlists.shuffle_again",
    "Shuffle again",
    "Playlists page. Button: another random order.",
)
LISTS_SPREAD = Message(
    "tools.playlists.spread",
    "Spread",
    "Playlists page. Switch: keep songs of one artist, album, genre, decade or mood apart.",
)
LISTS_SPREAD_NOTE_ARTIST = Message(
    "tools.playlists.spread_note_artist",
    "Keeps songs by the same artist apart.",
    "Playlists page. Under the switch Spread.",
)
LISTS_SPREAD_NOTE_OTHER = Message(
    "tools.playlists.spread_note_other",
    "Keeps songs of the same kind apart.",
    "Playlists page. Under the switch Spread, by album, genre, decade or mood.",
)
LISTS_SPREAD_BY = Message(
    "tools.playlists.spread_by",
    "Spread by",
    "Playlists page. Before the choice Artist, Album, Genre, Decade or Mood.",
)
LISTS_BY_ARTIST = Message(
    "tools.playlists.by_artist",
    "Artist",
    "Playlists page. Choice after Spread by.",
)
LISTS_BY_ALBUM = Message(
    "tools.playlists.by_album",
    "Album",
    "Playlists page. Choice after Spread by.",
)
LISTS_BY_GENRE = Message(
    "tools.playlists.by_genre",
    "Genre",
    "Playlists page. Choice after Spread by.",
)
LISTS_BY_DECADE = Message(
    "tools.playlists.by_decade",
    "Decade",
    "Playlists page. Choice after Spread by.",
)
LISTS_BY_MOOD = Message(
    "tools.playlists.by_mood",
    "Mood",
    "Playlists page. Choice after Spread by.",
)
LISTS_STRENGTH = Message(
    "tools.playlists.strength",
    "How far apart",
    "Playlists page. Name of the slider, for screen readers.",
)
LISTS_STRENGTH_NEAR = Message(
    "tools.playlists.strength_near",
    "Keep my order",
    "Playlists page. Left end of the slider.",
)
LISTS_STRENGTH_FAR = Message(
    "tools.playlists.strength_far",
    "As far as possible",
    "Playlists page. Right end of the slider.",
)
LISTS_STRENGTH_KEPT = Message(
    "tools.playlists.strength_kept",
    "As far apart as the locked songs allow",
    "Playlists page. Right end of the slider with locks.",
)
LISTS_GUESTS = Message(
    "tools.playlists.guests",
    "Spread tries to keep songs with the same guest apart.",
    "Playlists page. The main artists are all different.",
)
LISTS_APART_ARTIST = Message(
    "tools.playlists.apart_artist",
    "At least {n} song between two by the same artist.",
    "Playlists page. Under the slider: what the new order reaches.",
    plural="At least {n} songs between two by the same artist.",
    fields={"n": "number"},
)
LISTS_APART_OTHER = Message(
    "tools.playlists.apart_other",
    "At least {n} song between two of a kind.",
    "Playlists page. Under the slider: what the new order reaches, by album, genre, "
    "decade or mood.",
    plural="At least {n} songs between two of a kind.",
    fields={"n": "number"},
)
LISTS_BESIDE_ARTIST = Message(
    "tools.playlists.beside_artist",
    "Some songs by the same artist still stand side by side.",
    "Playlists page. Under the slider: what the new order reaches.",
)
LISTS_BESIDE_OTHER = Message(
    "tools.playlists.beside_other",
    "Some songs of a kind still stand side by side.",
    "Playlists page. Under the slider: what the new order reaches, by album, genre, "
    "decade or mood.",
)
LISTS_POSSIBLE = Message(
    "tools.playlists.possible",
    "The most possible here is {n}.",
    "Playlists page. Under the slider, after what the new order reaches.",
    plural="The most possible here is {n}.",
    fields={"n": "number"},
)
LISTS_POSSIBLE_KEPT = Message(
    "tools.playlists.possible_kept",
    "With no song kept in place, the most possible is {n}.",
    "Playlists page. Under the slider, after what the new order reaches, when the person keeps "
    "songs in their place.",
    plural="With no song kept in place, the most possible is {n}.",
    fields={"n": "number"},
)
LISTS_MAJORITY = Message(
    "tools.playlists.majority",
    "{name} has {n} of the songs, so some must stand side by side.",
    "Playlists page. Under the slider, when one artist or kind has more than half.",
    plural="{name} has {n} of the songs, so some must stand side by side.",
    fields={"name": "text", "n": "number"},
)
LISTS_ALL_DIFFERENT = Message(
    "tools.playlists.all_different",
    "No artist or kind is in twice, so there is nothing to spread.",
    "Playlists page. Under the slider.",
)
LISTS_ORDER_NOTE = Message(
    "tools.playlists.order_note",
    "Repeats leave first, then Shuffle, then Spread. Kept songs hold their number if it still "
    "exists.",
    "Playlists page. Under the switches.",
)
LISTS_UNKNOWN_ARTIST = Message(
    "tools.playlists.unknown_artist",
    "{n} song has no artist, so it is not kept apart.",
    "Playlists page. Note under the numbers.",
    plural="{n} songs have no artist, so they are not kept apart.",
    fields={"n": "number"},
)
LISTS_UNKNOWN_OTHER = Message(
    "tools.playlists.unknown_other",
    "BeatNeat does not know this about {n} song, so it is not kept apart.",
    "Playlists page. Note under the numbers, by album, genre, decade or mood.",
    plural="BeatNeat does not know this about {n} songs, so they are not kept apart.",
    fields={"n": "number"},
)
LISTS_OUTSIDE = Message(
    "tools.playlists.outside",
    "{n} song is not in your Library. BeatNeat goes by the names in the playlist.",
    "Playlists page. Note under the numbers.",
    plural="{n} songs are not in your Library. BeatNeat goes by the names in the playlist.",
    fields={"n": "number"},
)
LISTS_PICTURE = Message(
    "tools.playlists.picture",
    "The order of the songs",
    "Playlists page. Name of the picture, for screen readers.",
)
LISTS_NOW = Message(
    "tools.playlists.now",
    "Now",
    "Playlists page. Before the picture of the playlist as it is, and a column heading.",
)
LISTS_AFTER = Message(
    "tools.playlists.after",
    "After",
    "Playlists page. Before the picture of the new order, and a column heading.",
)
LISTS_PICTURE_NOW = Message(
    "tools.playlists.picture_now",
    "Now: {songs}, {beside} beside one of their own.",
    "Playlists page. What the picture says to a screen reader. {songs} is such as 60 "
    "songs, {beside} a number.",
    fields={"songs": "text", "beside": "number"},
)
LISTS_PICTURE_AFTER = Message(
    "tools.playlists.picture_after",
    "After: {songs}, {beside} beside one of their own.",
    "Playlists page. What the picture says to a screen reader.",
    fields={"songs": "text", "beside": "number"},
)
LISTS_PICTURE_BARS = Message(
    "tools.playlists.picture_bars",
    "Each bar stands for {n} song.",
    "Playlists page. Under the picture of a long playlist.",
    plural="Each bar stands for {n} songs.",
    fields={"n": "number"},
)
LISTS_LEGEND_OTHERS = Message(
    "tools.playlists.legend_others",
    "Others",
    "Playlists page. Legend of the picture: all other artists or kinds.",
)
LISTS_LEGEND_BESIDE_ARTIST = Message(
    "tools.playlists.legend_beside_artist",
    "Same artist as the song before",
    "Playlists page. Legend of the picture.",
)
LISTS_LEGEND_BESIDE_OTHER = Message(
    "tools.playlists.legend_beside_other",
    "Same kind as the song before",
    "Playlists page. Legend of the picture.",
)
LISTS_LEGEND_LEAVES = Message(
    "tools.playlists.legend_leaves",
    "Repeat, leaves",
    "Playlists page. Legend of the picture.",
)
LISTS_LEGEND_KEPT = Message(
    "tools.playlists.legend_kept",
    "Kept in place",
    "Playlists page. Legend of the picture.",
)
LISTS_FIGURE_CHANGE = Message(
    "tools.playlists.figure_change",
    "{before} → {after}",
    "Playlists page. Two numbers: now and after.",
    fields={"before": "text", "after": "text"},
)
LISTS_FIGURE_APART_ARTIST = Message(
    "tools.playlists.figure_apart_artist",
    "songs between the two closest by one artist",
    "Playlists page. Under a number.",
)
LISTS_FIGURE_APART_OTHER = Message(
    "tools.playlists.figure_apart_other",
    "songs between the two closest of a kind",
    "Playlists page. Under a number, by album, genre, decade or mood.",
)
LISTS_FIGURE_BESIDE_ARTIST = Message(
    "tools.playlists.figure_beside_artist",
    "times the same artist twice in a row",
    "Playlists page. Under a number.",
)
LISTS_FIGURE_BESIDE_OTHER = Message(
    "tools.playlists.figure_beside_other",
    "times the same kind twice in a row",
    "Playlists page. Under a number, by album, genre, decade or mood.",
)
LISTS_FIGURE_MOVES = Message(
    "tools.playlists.figure_moves",
    "songs that move",
    "Playlists page. Under a number.",
)
LISTS_FIGURE_LEAVES = Message(
    "tools.playlists.figure_leaves",
    "repeats that leave",
    "Playlists page. Under a number.",
)
LISTS_SONGS_LIST = Message(
    "tools.playlists.songs_list",
    "Songs of the playlist",
    "Playlists page. Name of the table, for screen readers.",
)
LISTS_COLUMN_SONG = Message(
    "tools.playlists.column_song",
    "Song",
    "Playlists page. Column heading.",
)
LISTS_RANGE = Message(
    "tools.playlists.range",
    "{song} · {start} to {stop} seconds",
    "Playlists page. The part of the recording that plays.",
    fields={"song": "text", "start": "text", "stop": "text"},
)
LISTS_FROM_TIME = Message(
    "tools.playlists.from_time",
    "{song} · from {start} seconds",
    "Playlists page. The song starts partway through the recording.",
    fields={"song": "text", "start": "text"},
)
LISTS_COLUMN_KEEP = Message(
    "tools.playlists.column_keep",
    "Keep here",
    "Playlists page. Column heading of the check boxes that keep a song at its place.",
)
LISTS_KEEP_TIP = Message(
    "tools.playlists.keep_tip",
    "Tick to keep this song at its number.",
    "Playlists page. Tooltip of the check box.",
)
LISTS_SHORTER = Message(
    "tools.playlists.shorter",
    "The shorter playlist has no number {before}, so {song} moves to number {after}.",
    "Playlists page. A kept song after repeats leave.",
    fields={"before": "number", "song": "text", "after": "number"},
)
LISTS_LEAVES = Message(
    "tools.playlists.leaves",
    "leaves",
    "Playlists page. In the column After: this repeat leaves the playlist.",
)
LISTS_SHOW_ALL = Message(
    "tools.playlists.show_all",
    "All",
    "Playlists page. Filter chip above the songs.",
)
LISTS_SHOW_LEAVE = Message(
    "tools.playlists.show_leave",
    "Leave",
    "Playlists page. Filter chip above the songs: repeats that leave.",
)
LISTS_SHOW_KEPT = Message(
    "tools.playlists.show_kept",
    "Kept in place",
    "Playlists page. Filter chip above the songs.",
)
LISTS_SHOW_BESIDE = Message(
    "tools.playlists.show_beside",
    "Side by side",
    "Playlists page. Filter chip above the songs: songs that follow one by the same "
    "artist, in the new order.",
)
LISTS_SHOW_NONE = Message(
    "tools.playlists.show_none",
    "No songs here.",
    "Playlists page. In the empty table.",
)
LISTS_OPEN = Message(
    "tools.playlists.open",
    "Open",
    "Playlists page. Button beside one of several playlists.",
)
LISTS_OPEN_NAMED = Message(
    "tools.playlists.open_named",
    "Open {name}",
    "Playlists page. The same button, for screen readers.",
    fields={"name": "text"},
)
LISTS_LEAVE = Message(
    "tools.playlists.leave",
    "{n} repeat leaves",
    "Playlists page. Part of a sentence, before the songs that move.",
    plural="{n} repeats leave",
    fields={"n": "number"},
)
LISTS_MOVE = Message(
    "tools.playlists.move",
    "{n} song moves",
    "Playlists page. Part of a sentence, after the repeats that leave.",
    plural="{n} songs move",
    fields={"n": "number"},
)
LISTS_STAYS = Message(
    "tools.playlists.stays",
    "Nothing changes",
    "Playlists page. When the new order is the present one.",
)
LISTS_COPY_BUTTON = Message(
    "tools.playlists.copy_button",
    "Save as a new playlist…",
    "Playlists page. Button: leave this playlist alone and make a new one.",
)
LISTS_FILE_ACTION = Message(
    "tools.playlists.file_action",
    "Save as a file…",
    "Playlists page. Menu entry: write the playlist as a file.",
)
LISTS_PROGRAM_ACTION = Message(
    "tools.playlists.program_action",
    "Copy to another program…",
    "Playlists page. Menu entry.",
)
LISTS_CHANGE_BUTTON_ONE = Message(
    "tools.playlists.change_button_one",
    "Change playlist…",
    "Playlists page. Amber button: change the playlist after a question.",
)
LISTS_CHANGE_BUTTON = Message(
    "tools.playlists.change_button",
    "Change {n} playlist…",
    "Playlists page. Amber button: change the playlist after a question.",
    plural="Change {n} playlists…",
    fields={"n": "number"},
)
LISTS_WHY_SWITCH = Message(
    "tools.playlists.why_switch",
    "Turn on a switch to see a new order.",
    "Playlists page. Why the button is off.",
)
LISTS_WHY_SAME = Message(
    "tools.playlists.why_same",
    "The playlist is in this order already.",
    "Playlists page. Why the button is off.",
)
LISTS_WHY_EMPTY = Message(
    "tools.playlists.why_empty",
    "This playlist has no songs.",
    "Playlists page. Why the button is off.",
)
LISTS_WHY_WAIT = Message(
    "tools.playlists.why_wait",
    "The new order is being worked out.",
    "Playlists page. Why the button is off.",
)
LISTS_WHY_BUSY = Message(
    "tools.playlists.why_busy",
    "Wait until this step has ended.",
    "Playlists page. Why the button is off.",
)
LISTS_WHY_NONE_CAN = Message(
    "tools.playlists.why_none_can",
    "None of these playlists can be changed.",
    "Playlists page. Why the button is off.",
)
LISTS_WHY_READY = Message(
    "tools.playlists.why_ready",
    "Your music files stay as they are. BeatNeat asks first.",
    "Playlists page. In the bar beside the button.",
)
LISTS_WHY_SOME = Message(
    "tools.playlists.why_some",
    "{n} playlist stays as it is.",
    "Playlists page. In the bar, when some of several playlists can't be changed or have "
    "nothing to change.",
    plural="{n} playlists stay as they are.",
    fields={"n": "number"},
)
LISTS_NAME_TITLE = Message(
    "tools.playlists.name_title",
    "Save as a new playlist",
    "Playlists page. Title of a small window.",
)
LISTS_NAME_LABEL = Message(
    "tools.playlists.name_label",
    "Name of the new playlist",
    "Playlists page. Label of the field.",
)
LISTS_NAME_NOTE = Message(
    "tools.playlists.name_note",
    "{name} stays as it is.",
    "Playlists page. Under the field. {name} is the playlist the copy is made from.",
    fields={"name": "text"},
)
LISTS_NAME_START = Message(
    "tools.playlists.name_start",
    "{name} (arranged)",
    "Playlists page. Suggested name of the copy.",
    fields={"name": "text"},
)
LISTS_NAME_BUTTON = Message(
    "tools.playlists.name_button",
    "Go on",
    "Playlists page. Button of the small window. A question follows.",
)
LISTS_PREVIEWING_ONE = Message(
    "tools.playlists.previewing_one",
    "Checking the playlist once more…",
    "Playlists page. Heading of the running step.",
)
LISTS_PREVIEWING = Message(
    "tools.playlists.previewing",
    "Checking {n} playlist once more…",
    "Playlists page. Heading of the running step.",
    plural="Checking {n} playlists once more…",
    fields={"n": "number"},
)
LISTS_WRITER_CHANGED = Message(
    "tools.playlists.writer_changed",
    "Another window writes now. Read the playlist again.",
    "Playlists page. Why a step did not start.",
)
LISTS_PREVIEWING_NOTE = Message(
    "tools.playlists.previewing_note",
    "Nothing changes yet.",
    "Playlists page. Under the running step.",
)
LISTS_WRITING = Message(
    "tools.playlists.writing",
    "Changing {name}…",
    "Playlists page. Heading of the running step.",
    fields={"name": "text"},
)
LISTS_WRITING_MANY = Message(
    "tools.playlists.writing_many",
    "Changing {n} playlist…",
    "Playlists page. Heading of the running step.",
    plural="Changing {n} playlists…",
    fields={"n": "number"},
)
LISTS_WRITING_NOTE = Message(
    "tools.playlists.writing_note",
    "The old order is saved. Cancel waits for the current playlist to finish.",
    "Playlists page. Under the running step.",
)
LISTS_SETTLING = Message(
    "tools.playlists.settling",
    "Working on the earlier change…",
    "Playlists page. Heading of the running step: Undo, Continue or Put the old order back.",
)
LISTS_STOPPING = Message(
    "tools.playlists.stopping",
    "Stopping after this step…",
    "Playlists page. After a click on Cancel.",
)
LISTS_CANCELLED = Message(
    "tools.playlists.cancelled",
    "Stopped. Nothing was changed.",
    "Playlists page. After Cancel, before the first write.",
)
LISTS_MOVED_ON = Message(
    "tools.playlists.moved_on",
    "BeatNeat knows more about these songs than a moment ago, so the new order is "
    "another one. Look at it, then choose the button again.",
    "Playlists page. When the order to confirm is not the one that was shown. Nothing was written.",
)
LISTS_DECLINED = Message(
    "tools.playlists.declined",
    "Nothing was changed. The new order is still here.",
    "Playlists page. After Cancel in the question.",
)
LISTS_NOT_ANY = Message(
    "tools.playlists.not_any",
    "Nothing was changed.",
    "Playlists page. First words when no playlist could be changed. The reasons follow.",
)
LISTS_ASK_CHANGE = Message(
    "tools.playlists.ask_change",
    "Change {name}",
    "Playlists page. Title of the question.",
    fields={"name": "text"},
)
LISTS_ASK_CHANGE_MANY = Message(
    "tools.playlists.ask_change_many",
    "Change {n} playlist",
    "Playlists page. Title of the question.",
    plural="Change {n} playlists",
    fields={"n": "number"},
)
LISTS_ASK_COPY = Message(
    "tools.playlists.ask_copy",
    "Make the playlist {name}",
    "Playlists page. Title of the question.",
    fields={"name": "text"},
)
LISTS_ASK_CHANGE_BUTTON_ONE = Message(
    "tools.playlists.ask_change_button_one",
    "Change playlist",
    "Playlists page. Button of the question.",
)
LISTS_ASK_CHANGE_BUTTON = Message(
    "tools.playlists.ask_change_button",
    "Change {n} playlist",
    "Playlists page. Button of the question.",
    plural="Change {n} playlists",
    fields={"n": "number"},
)
LISTS_ASK_COPY_BUTTON = Message(
    "tools.playlists.ask_copy_button",
    "Make playlist",
    "Playlists page. Button of the question.",
)
LISTS_ASK_CHANGES = Message(
    "tools.playlists.ask_changes",
    "Changes playlists",
    "Playlists page. Chip of the question, when Plex and files are among them.",
)
LISTS_ASK_NOW_AFTER = Message(
    "tools.playlists.ask_now_after",
    "{before} now, {after} after.",
    "Playlists page. First line of the question. Both are such as 60 songs.",
    fields={"before": "text", "after": "text"},
)
LISTS_ASK_SONGS = Message(
    "tools.playlists.ask_songs",
    "Songs",
    "Playlists page. Row of the question.",
)
LISTS_ASK_LEAVE = Message(
    "tools.playlists.ask_leave",
    "Repeats that leave",
    "Playlists page. Row of the question.",
)
LISTS_ASK_MOVE = Message(
    "tools.playlists.ask_move",
    "Songs that move",
    "Playlists page. Row of the question.",
)
LISTS_ASK_BESIDE = Message(
    "tools.playlists.ask_beside",
    "Side by side",
    "Playlists page. Row of the question: how often two songs by one artist, or of one "
    "kind, follow each other.",
)
LISTS_ASK_WHO_LEAVES = Message(
    "tools.playlists.ask_who_leaves",
    "The repeats that leave",
    "Playlists page. Heading of a list in the question.",
)
LISTS_ASK_SONG_AT = Message(
    "tools.playlists.ask_song_at",
    "{song} (number {place})",
    "Playlists page. A line of that list.",
    fields={"song": "text", "place": "number"},
)
LISTS_ASK_MORE = Message(
    "tools.playlists.ask_more",
    "and {n} more",
    "Playlists page. Last line of that list.",
    plural="and {n} more",
    fields={"n": "number"},
)
LISTS_ASK_STEP_CHECK = Message(
    "tools.playlists.ask_step_check",
    "BeatNeat reads the playlist once more. If it changed since, nothing is written.",
    "Playlists page. Step in the question.",
)
LISTS_ASK_STEP_COPY = Message(
    "tools.playlists.ask_step_copy",
    "{name} stays as it is.",
    "Playlists page. Step in the question. {name} is the playlist the copy is made from.",
    fields={"name": "text"},
)
LISTS_ASK_STAYS_FILES = Message(
    "tools.playlists.ask_stays_files",
    "Your music files",
    "Playlists page. Under What stays the same.",
)
LISTS_ASK_STAYS_PLAYS = Message(
    "tools.playlists.ask_stays_plays",
    "Plays and ratings",
    "Playlists page. Under What stays the same.",
)
LISTS_ASK_UNDO = Message(
    "tools.playlists.ask_undo",
    "Undo puts the old order back, here and in Activity. It works as long as nobody "
    "changes the playlist in between.",
    "Playlists page. In the question.",
)
LISTS_ASK_UNDO_COPY = Message(
    "tools.playlists.ask_undo_copy",
    "Undo removes the new playlist again, as long as nobody changed it.",
    "Playlists page. In the question.",
)
LISTS_ASK_LEFT_OUT = Message(
    "tools.playlists.ask_left_out",
    "{name} is left out: {reason}",
    "Playlists page. A problem in the question.",
    fields={"name": "text", "reason": "text"},
)
LISTS_DONE = Message(
    "tools.playlists.done",
    "{name} is in its new order.",
    "Playlists page. After the change, when the program confirmed it.",
    fields={"name": "text"},
)
LISTS_DONE_COPY = Message(
    "tools.playlists.done_copy",
    "The new playlist {name} is ready.",
    "Playlists page. After a copy was made.",
    fields={"name": "text"},
)
LISTS_DONE_MANY = Message(
    "tools.playlists.done_many",
    "{n} playlist is in its new order.",
    "Playlists page. After the change of several playlists.",
    plural="{n} playlists are in their new order.",
    fields={"n": "number"},
)
LISTS_DONE_SOME = Message(
    "tools.playlists.done_some",
    "{done} of {total} playlists are in their new order.",
    "Playlists page. After a change that did not reach every playlist. The others follow "
    "with their reasons.",
    fields={"done": "number", "total": "number"},
)
LISTS_DONE_UNDO_EACH = Message(
    "tools.playlists.done_undo_each",
    "Undo each one in Activity.",
    "Playlists page. After the change of several playlists.",
)
LISTS_DONE_OTHER = Message(
    "tools.playlists.done_other",
    "Arrange another playlist",
    "Playlists page. Button after the change.",
)
LISTS_DONE_HISTORY = Message(
    "tools.playlists.done_history",
    "Open History",
    "Playlists page. Button after the change.",
)
LISTS_LINE = Message(
    "tools.playlists.line",
    "{name}: {text}",
    "Playlists page. One playlist and what became of it.",
    fields={"name": "text", "text": "text"},
)
LISTS_UNDONE = Message(
    "tools.playlists.undone",
    "{name} is as it was before.",
    "Playlists page. After Undo.",
    fields={"name": "text"},
)
LISTS_UNDONE_COPY = Message(
    "tools.playlists.undone_copy",
    "The new playlist {name} is gone again.",
    "Playlists page. After Undo of Save as a new playlist.",
    fields={"name": "text"},
)
LISTS_KEPT = Message(
    "tools.playlists.kept",
    "{name} stays as it is now.",
    "Playlists page. After Keep it as it is.",
    fields={"name": "text"},
)
LISTS_LOST = Message(
    "tools.playlists.lost",
    "BeatNeat lost the answer about {name}. The change may have gone on. Look in Activity "
    "before you change it again.",
    "Playlists page. When the server did not answer.",
    fields={"name": "text"},
)
LISTS_DENIED = Message(
    "tools.playlists.lists_denied",
    "Plex refused access to its playlists.",
    "Playlists page.",
)
LISTS_DENIED_HELP = Message(
    "tools.playlists.lists_denied_help",
    "Check the account and token in Plex settings, then read again.",
    "Playlists page.",
)
LISTS_RECOVER = Message(
    "tools.playlists.lists_recover",
    "Finish a playlist change in Plex",
    "Playlists page.",
)
LISTS_FIND_FILES = Message(
    "tools.playlists.lists_find_files",
    "Check for new playlists in Settings",
    "Playlists page.",
)
LISTS_WAITING = Message(
    "tools.playlists.lists_waiting",
    "Waiting for an answer · {seconds} s",
    "Playlists page.",
    fields={"seconds": "text"},
)
LISTS_CHECK_FILE = Message(
    "tools.playlists.lists_check_file",
    "Checking playlist {name}",
    "Playlists page.",
    fields={"name": "text"},
)
LISTS_CHECK_FINISH = Message(
    "tools.playlists.lists_check_finish",
    "Finishing the playlist check…",
    "Playlists page.",
)
LISTS_IMPORT = Message(
    "tools.playlists.lists_import",
    "This playlist is a {kind} file. The original stays as it is.",
    "Playlists page.",
    fields={"kind": "text"},
)
LISTS_IMPORT_HELP = Message(
    "tools.playlists.lists_import_help",
    "Save the new order as M3U8.",
    "Playlists page.",
)
LISTS_SAVE_M3U8 = Message(
    "tools.playlists.lists_save_m3u8",
    "Save as M3U8…",
    "Playlists page.",
)
LISTS_UNSUPPORTED = Message(
    "tools.playlists.lists_unsupported",
    "BeatNeat can't read {kind} playlists.",
    "Playlists page.",
    fields={"kind": "text"},
)
LISTS_MISSING = Message(
    "tools.playlists.lists_missing",
    "Missing files",
    "Playlists page.",
)
LISTS_LEAVE_OUT = Message(
    "tools.playlists.lists_leave_out",
    "Leave out",
    "Playlists page.",
)
LISTS_KEEP_LINE = Message(
    "tools.playlists.lists_keep_line",
    "Keep the line",
    "Playlists page.",
)
LISTS_COPY_MISSING = Message(
    "tools.playlists.lists_copy_missing",
    "File missing or unavailable on this computer",
    "Playlists page.",
)
LISTS_REFERENCES = Message(
    "tools.playlists.lists_references",
    "{written} of {total} paths included. Playback in the other program hasn't been checked.",
    "Playlists page.",
    fields={"written": "text", "total": "text"},
)
LISTS_OTHER_HELP = Message(
    "tools.playlists.lists_other_help",
    "Save a copy as M3U8 in the program that made it.",
    "Playlists page.",
)
LISTS_USE_CURRENT = Message(
    "tools.playlists.lists_use_current",
    "Use current Library selection",
    "Playlists page.",
)
LISTS_SNAPSHOT = Message(
    "tools.playlists.lists_snapshot",
    "Selected tracks are a snapshot. Pick tracks in Library to change it.",
    "Playlists page.",
)
LISTS_NAV_SETUP = Message(
    "tools.playlists.lists_nav_setup",
    "Set up Navidrome",
    "Playlists page.",
)
LISTS_PLEX_SETUP = Message(
    "tools.playlists.lists_plex_setup",
    "Plex playlist settings",
    "Playlists page.",
)
LISTS_OMITTED = Message(
    "tools.playlists.lists_omitted",
    "Plex could not match these files. They will be left out.",
    "Playlists page.",
)
LISTS_SYNC = Message(
    "tools.playlists.lists_sync",
    "Sync to Plex",
    "Playlists page.",
)
LISTS_NONE_IN_PLEX = Message(
    "tools.playlists.lists_none_in_plex",
    "Plex could not match any of these files.",
    "Playlists page.",
)
LISTS_TEMPO = Message(
    "tools.playlists.lists_tempo",
    "BPM missing for {count} songs.",
    "Playlists page.",
    fields={"count": "text"},
)
LISTS_RELATIVE = Message(
    "tools.playlists.lists_relative",
    "Same relative order",
    "Playlists page.",
)
LISTS_SELECT_FIRST = Message(
    "tools.playlists.lists_select_first",
    "Select tracks in Library first.",
    "Playlists page.",
)
LISTS_BAD_IMPORT = Message(
    "tools.playlists.lists_bad_import",
    "This playlist needs one local file for each song.",
    "Playlists page.",
)
LISTS_UNFINISHED = Message(
    "tools.playlists.unfinished",
    "A change of {name} stopped before it was finished.",
    "Playlists page. Card when the page opens. What stands in the playlist follows.",
    fields={"name": "text"},
)
LISTS_UNFINISHED_MANY = Message(
    "tools.playlists.unfinished_many",
    "{n} change of a playlist stopped before it was finished.",
    "Playlists page. Card when the page opens.",
    plural="{n} changes of playlists stopped before they were finished.",
    fields={"n": "number"},
)
LISTS_CONTINUE = Message(
    "tools.playlists.continue",
    "Continue",
    "Playlists page. Button: finish a change that stopped.",
)
LISTS_PUT_BACK = Message(
    "tools.playlists.put_back",
    "Put the old order back…",
    "Playlists page. Button: undo a change that stopped halfway.",
)
LISTS_KEEP = Message(
    "tools.playlists.keep",
    "Keep it as it is…",
    "Playlists page. Button: close a change that stopped and leave the playlist as it is now.",
)
LISTS_UNDO = Message(
    "tools.playlists.undo",
    "Undo…",
    "Playlists page. Button: take a finished change back.",
)
LISTS_ASK_UNDO_TITLE = Message(
    "tools.playlists.ask_undo_title",
    "Undo the change of {name}",
    "Playlists page. Title of the question.",
    fields={"name": "text"},
)
LISTS_ASK_UNDO_STEP = Message(
    "tools.playlists.ask_undo_step",
    "BeatNeat reads the playlist first. If it changed since, nothing is written.",
    "Playlists page. Step in the question.",
)
LISTS_ASK_OLD_ORDER = Message(
    "tools.playlists.ask_old_order",
    "The old order, with every song it had",
    "Playlists page. In the question: what comes back.",
)
LISTS_ASK_PUT_BACK_TITLE = Message(
    "tools.playlists.ask_put_back_title",
    "Put the old order of {name} back",
    "Playlists page. Title of the question.",
    fields={"name": "text"},
)
LISTS_ASK_PUT_BACK_BUTTON = Message(
    "tools.playlists.ask_put_back_button",
    "Put it back",
    "Playlists page. Button of the question.",
)
LISTS_ASK_KEEP_TITLE = Message(
    "tools.playlists.ask_keep_title",
    "Keep {name} as it is",
    "Playlists page. Title of the question.",
    fields={"name": "text"},
)
LISTS_ASK_KEEP_NOTE = Message(
    "tools.playlists.ask_keep_note",
    "BeatNeat closes the change and writes nothing. The new order stays unfinished, and "
    "the old one can't come back.",
    "Playlists page. In the question.",
)
LISTS_ASK_KEEP_BUTTON = Message(
    "tools.playlists.ask_keep_button",
    "Keep it",
    "Playlists page. Button of the question.",
)
LISTS_ASK_REMOVE_TITLE = Message(
    "tools.playlists.ask_remove_title",
    "Remove the playlist {name}",
    "Playlists page. Title of the question: Undo of a copy.",
    fields={"name": "text"},
)
LISTS_ASK_REMOVE_BUTTON = Message(
    "tools.playlists.ask_remove_button",
    "Remove playlist",
    "Playlists page. Button of the question: Undo of a copy.",
)
LISTS_HISTORY_KIND = Message(
    "tools.playlists.history_kind",
    "Which changes",
    "Playlists page. Name of the switch under History, for screen readers.",
)
LISTS_HISTORY_ARRANGED = Message(
    "tools.playlists.history_arranged",
    "Arranged",
    "Playlists page. Switch under History: changes made under Arrange.",
)
LISTS_HISTORY_BUILT = Message(
    "tools.playlists.history_built",
    "Built",
    "Playlists page. Switch under History: changes made under Build.",
)
LISTS_HISTORY_LIST = Message(
    "tools.playlists.history_list",
    "Earlier changes",
    "Playlists page. Name of the table, for screen readers.",
)
LISTS_HISTORY_WHEN = Message(
    "tools.playlists.history_when",
    "When",
    "Playlists page. Column heading.",
)
LISTS_HISTORY_WHAT = Message(
    "tools.playlists.history_what",
    "What",
    "Playlists page. Column heading.",
)
LISTS_HISTORY_STATE = Message(
    "tools.playlists.history_state",
    "State",
    "Playlists page. Column heading.",
)
LISTS_HISTORY_NEW_ORDER = Message(
    "tools.playlists.history_new_order",
    "New order",
    "Playlists page. In the column What.",
)
LISTS_HISTORY_COPY = Message(
    "tools.playlists.history_copy",
    "New playlist {name}",
    "Playlists page. In the column What.",
    fields={"name": "text"},
)
LISTS_HISTORY_OPEN_STATE = Message(
    "tools.playlists.history_open_state",
    "Not finished",
    "Playlists page. In the column State.",
)
LISTS_HISTORY_DONE = Message(
    "tools.playlists.history_done",
    "Changed",
    "Playlists page. In the column State.",
)
LISTS_HISTORY_UNDONE = Message(
    "tools.playlists.history_undone",
    "Undone",
    "Playlists page. In the column State.",
)
LISTS_HISTORY_CLOSED = Message(
    "tools.playlists.history_closed",
    "Closed",
    "Playlists page. In the column State: nothing was changed, or the playlist was kept as it was.",
)
LISTS_HISTORY_EMPTY = Message(
    "tools.playlists.history_empty",
    "Nothing arranged yet. Each change shows here with its Undo.",
    "Playlists page. In the empty table.",
)
LISTS_HISTORY_NOT_READ = Message(
    "tools.playlists.history_not_read",
    "The earlier changes could not be read.",
    "Playlists page. In the table's place. The reason follows.",
)
LISTS_HISTORY_PICK = Message(
    "tools.playlists.history_pick",
    "Choose a change to see what you can do.",
    "Playlists page. Beside the buttons.",
)
LISTS_HISTORY_NOTHING = Message(
    "tools.playlists.history_nothing",
    "Nothing is left to do for this change.",
    "Playlists page. Beside the buttons.",
)
LISTS_UNDO_HINT = Message(
    "tools.playlists.undo_hint",
    "Undo is also in Activity.",
    "Playlists page. Beside the button Undo.",
)
LISTS_FACT_PICK = Message(
    "tools.playlists.fact_pick",
    "Pick playlists",
    "Playlists page. Small line under the step Scope.",
)
LISTS_FACT_PLAYLISTS = Message(
    "tools.playlists.fact_playlists",
    "{n} playlist",
    "Playlists page. Small line under the step Scope.",
    plural="{n} playlists",
    fields={"n": "number"},
)
LISTS_FACT_READ = Message(
    "tools.playlists.fact_read",
    "{n} song read",
    "Playlists page. Small line under the step Check.",
    plural="{n} songs read",
    fields={"n": "number"},
)
LISTS_FACT_REVIEW = Message(
    "tools.playlists.fact_review",
    "Turn on a switch",
    "Playlists page. Small line under the step Review.",
)
LISTS_FACT_UNDO = Message(
    "tools.playlists.fact_undo",
    "Undo here and in Activity",
    "Playlists page. Small line under the step Done.",
)
LISTS_BLOCK_SMART = Message(
    "tools.playlists.block_smart",
    "Plex fills this smart playlist by its own rules, so its order can't be changed here.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_SMART = Message(
    "tools.playlists.help_smart",
    "Arrange an ordinary copy. The smart playlist stays as it is.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_RULE = Message(
    "tools.playlists.block_rule",
    "The saved recipe {rule} fills this playlist. Its next update would undo a new order.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"rule": "text"},
)
LISTS_HELP_RULE = Message(
    "tools.playlists.help_rule",
    "Change the order in the recipe, or arrange an ordinary copy.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_OPEN = Message(
    "tools.playlists.block_open",
    "A change to the playlist {playlist} stopped before it was finished.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"playlist": "text"},
)
LISTS_HELP_OPEN = Message(
    "tools.playlists.help_open",
    "Finish it or put the old order back first.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_UNREADABLE = Message(
    "tools.playlists.block_unreadable",
    "BeatNeat could not read this playlist. {detail}",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"detail": "text"},
)
LISTS_HELP_UNREADABLE = Message(
    "tools.playlists.help_unreadable",
    "Check the playlist, then read it again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_FOLDER_OFF = Message(
    "tools.playlists.block_folder_off",
    "BeatNeat can't reach the folder of this playlist: {folder}",
    "Playlists page. Why a playlist file can't be read or changed.",
    fields={"folder": "text"},
)
LISTS_HELP_FOLDER_OFF = Message(
    "tools.playlists.help_folder_off",
    "Turn on the drive or the share, then try again.",
    "Playlists page. What to do about it.",
)
LISTS_BLOCK_LONG = Message(
    "tools.playlists.block_long",
    "BeatNeat could not read all {songs} songs in this playlist.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"songs": "text"},
)
LISTS_HELP_LONG = Message(
    "tools.playlists.help_long",
    "Split it into smaller playlists first.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_CHANGED = Message(
    "tools.playlists.block_changed",
    "This playlist changed after it was read.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_CHANGED = Message(
    "tools.playlists.help_changed",
    "Read it again to see its songs as they are now.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_GONE = Message(
    "tools.playlists.block_gone",
    "This playlist is no longer there.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_GONE = Message(
    "tools.playlists.help_gone",
    "Read the list of playlists again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_SETUP = Message(
    "tools.playlists.block_setup",
    "{program} isn't set up in BeatNeat.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"program": "text"},
)
LISTS_HELP_SETUP = Message(
    "tools.playlists.help_setup",
    "Set it up in Settings to see its playlists here.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_UNCHECKED = Message(
    "tools.playlists.block_unchecked",
    "BeatNeat has not finished a check for playlist files yet, so some may be missing here.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_UNCHECKED = Message(
    "tools.playlists.help_unchecked",
    "Check for new playlists in Settings, then read the list again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_OUTSIDE = Message(
    "tools.playlists.block_outside",
    "This playlist isn't in one of your music folders, so BeatNeat leaves it alone.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_OUTSIDE = Message(
    "tools.playlists.help_outside",
    "Add its folder in Settings, or move the playlist into a music folder.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_NOT_YET = Message(
    "tools.playlists.block_not_yet",
    "BeatNeat can't arrange {what} yet.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"what": "text"},
)
LISTS_HELP_NOT_YET = Message(
    "tools.playlists.help_not_yet",
    "You can look at the new order, but not apply it.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_UNREACHABLE = Message(
    "tools.playlists.block_unreachable",
    "BeatNeat could not reach {program}, so its playlists are missing here.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"program": "text"},
)
LISTS_HELP_UNREACHABLE = Message(
    "tools.playlists.help_unreachable",
    "Check that it is running, then read the list again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_NAME = Message(
    "tools.playlists.block_name",
    "There already is a playlist with the name {name}.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_HELP_NAME = Message(
    "tools.playlists.help_name",
    "Choose another name for the copy.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_WAITING = Message(
    "tools.playlists.block_waiting",
    "BeatNeat still has to put a song back into this playlist after its file moved.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_WAITING = Message(
    "tools.playlists.help_waiting",
    "Sync with Plex first. Then preview again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_HELP_SONG_WAITS = Message(
    "tools.playlists.help_song_waits",
    "Sync with Plex. BeatNeat then renews the copy. To copy the playlist as it is now, copy it "
    "again yourself.",
    "Playlists page, view Copies. What helps, after the reason that a song still has to go back "
    "into the playlist.",
)
LISTS_BLOCK_SONG_OVERDUE = Message(
    "tools.playlists.block_song_overdue",
    "BeatNeat could not put a song back into this playlist after its file moved. This needs "
    "your attention.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_SONG_OVERDUE = Message(
    "tools.playlists.help_song_overdue",
    "Sync with Plex. If that doesn't help, choose what to do with this playlist under Build on "
    "the Playlists page. BeatNeat then renews the copy again.",
    "Playlists page. What helps, after the reason. Build is the page's switch at the top.",
)
LISTS_ASK_OLDER = Message(
    "tools.playlists.ask_older",
    "An older Undo of these playlists may have to wait or stop working. How this is done "
    "says more.",
    "Playlists page. In the question, when many playlists change. How this is done is "
    "the fold below it.",
)
LISTS_ASK_ALONE = Message(
    "tools.playlists.ask_alone",
    "Don't change this playlist in Plex until BeatNeat is done.",
    "Playlists page. In the question, only when BeatNeat empties the playlist and fills "
    "it again. A song added in that moment could be lost.",
)
LISTS_ASK_ALONE_MANY = Message(
    "tools.playlists.ask_alone_many",
    "Don't change these playlists in Plex until BeatNeat is done.",
    "Playlists page. The same for several playlists.",
)
LISTS_FILE_TITLE = Message(
    "tools.playlists.file_title",
    "Save as a file",
    "Playlists page. Title of the window.",
)
LISTS_FILE_NOTE = Message(
    "tools.playlists.file_note",
    "The playlist itself stays as it is. The file does not follow later changes.",
    "Playlists page. At the top of the window Save as a file.",
)
LISTS_COPY_NOTE = Message(
    "tools.playlists.copy_note",
    "The other program gets its own playlist. It does not follow later changes.",
    "Playlists page. At the top of the window Copy to another program.",
)
LISTS_FILE_REPLACE = Message(
    "tools.playlists.file_replace",
    "This file is there already. BeatNeat replaces it and keeps the old one in the "
    "recovery folder.",
    "Playlists page. Warning in the window Save as a file.",
)
LISTS_COPY_REPLACE = Message(
    "tools.playlists.copy_replace",
    "This replaces the copy that BeatNeat wrote there before.",
    "Playlists page. Warning in the window Copy to another program.",
)
LISTS_COPY_BAD_PATH = Message(
    "tools.playlists.copy_bad_path",
    "Choose a full file name that ends in .{ending}.",
    "Playlists page. When the field holds something else.",
    fields={"ending": "text"},
)
LISTS_COPY_GOES_TO = Message(
    "tools.playlists.copy_goes_to",
    "Goes to {path}",
    "Playlists page. Where the copy will be written.",
    fields={"path": "text"},
)
LISTS_COPY_READ_BACK = Message(
    "tools.playlists.copy_read_back",
    "BeatNeat read it back and compared every song.",
    "Playlists page. After the file was written, only when the writer said so.",
)
LISTS_COPY_WRITTEN = Message(
    "tools.playlists.copy_written",
    "The copy for {program} is written.",
    "Playlists page. After the write.",
    fields={"program": "text"},
)
LISTS_COPY_SCAN = Message(
    "tools.playlists.copy_scan",
    "Navidrome shows it after its next scan.",
    "Playlists page. After the copy was written.",
)
LISTS_COPY_RESTORE = Message(
    "tools.playlists.copy_restore",
    "To bring the old file back, open History on the Playlists page and choose Undo.",
    "Playlists page. Saving a playlist as a file.",
)
LISTS_EXPORT_AGAIN = Message(
    "tools.playlists.export_again",
    "Choose a new name and preview the export again.",
    "Playlists page. Saving a playlist as a file.",
)
LISTS_EXPORT_DESTINATION = Message(
    "tools.playlists.export_destination",
    "Choose a new name outside the recovery folder.",
    "Playlists page. Saving a playlist as a file.",
)
LISTS_EXPORT_INSIDE = Message(
    "tools.playlists.export_inside",
    "BeatNeat keeps copies for Undo in this folder.",
    "Playlists page. Saving a playlist as a file.",
)
LISTS_EXPORT_UNAVAILABLE = Message(
    "tools.playlists.export_unavailable",
    "The recovery copy of the old playlist is missing or has changed. "
    "Check the recovery folder and reopen History.",
    "Playlists page. Saving a playlist as a file.",
)
LISTS_EXPORT_UNDO_LIMIT = Message(
    "tools.playlists.export_undo_limit",
    "This export is over 8 MB. BeatNeat can't record a replacement this large for Undo.",
    "Playlists page. Saving a playlist as a file.",
)
LISTS_COPY_UNDO = Message(
    "tools.playlists.copy_undo",
    "Undo is in Activity. Under Copies you can let BeatNeat renew this copy every night.",
    "Playlists page. After the copy was written. Copies is the name of a view.",
)
LISTS_COPY_LOST = Message(
    "tools.playlists.copy_lost",
    "BeatNeat lost the answer, so the copy may be there or not. Look for it before you use it.",
    "Playlists page. When the server did not answer.",
)
LISTS_COPY_NAMED = Message(
    "tools.playlists.copy_named",
    "{program}: {name}",
    "Playlists page. A choice: the program and the device or folder.",
    fields={"program": "text", "name": "text"},
)
LISTS_LEFT_NO_FILE = Message(
    "tools.playlists.left_no_file",
    "BeatNeat knows no file for this song.",
    "Playlists page. Why a song stays behind. Same words as the server's.",
)
LISTS_LEFT_OUTSIDE = Message(
    "tools.playlists.left_outside",
    "Its file is outside the folders the other program knows.",
    "Playlists page. Why a song stays behind. Same words as the server's.",
)
LISTS_LEFT_LONG = Message(
    "tools.playlists.left_long",
    "The path is too long to read back. Use a shorter folder or file name.",
    "Playlists page. Why a song stays behind.",
)
LISTS_LEFT_CHARACTERS = Message(
    "tools.playlists.left_characters",
    "Its file name holds a character this kind of playlist can't hold.",
    "Playlists page. Why a song stays behind. Same words as the server's.",
)
LISTS_LEFT_ENCODING = Message(
    "tools.playlists.left_encoding",
    "M3U can't write its file name. Choose M3U8.",
    "Playlists page. Why a song stays behind. Same words as the server's.",
)
LISTS_BLOCK_RECOVERY = Message(
    "tools.playlists.block_recovery",
    "BeatNeat needs a recovery folder before it can change a playlist file.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_RECOVERY = Message(
    "tools.playlists.help_recovery",
    "Choose one in Settings, then try again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_INSIDE = Message(
    "tools.playlists.block_inside",
    "The recovery folder and the playlist's music folder lie in one another.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_INSIDE = Message(
    "tools.playlists.help_inside",
    "Choose a recovery folder outside your music folders in Settings.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_BIG = Message(
    "tools.playlists.block_big",
    "This playlist file would be larger than 8 MB. BeatNeat can't write one that large.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_BLOCK_PASSWORD = Message(
    "tools.playlists.block_password",
    "An address in this playlist holds a user name or password, so BeatNeat never copies it.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_PASSWORD = Message(
    "tools.playlists.help_password",
    "Take the password out of the playlist first.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_BAD_NAME = Message(
    "tools.playlists.block_bad_name",
    "A file can't have the name {name}.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_BLOCK_FOLDER = Message(
    "tools.playlists.block_folder",
    "BeatNeat doesn't know where {device} keeps its playlists.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"device": "text"},
)
LISTS_HELP_FOLDER = Message(
    "tools.playlists.help_folder",
    "Set the playlist folder of this device in Settings.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_NOTHING = Message(
    "tools.playlists.block_nothing",
    "None of the songs can be written to this file.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_NOTHING = Message(
    "tools.playlists.help_nothing",
    "Look at the reason of each song, then choose another kind of file or another place.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_SAME_FILE = Message(
    "tools.playlists.block_same_file",
    "This is the playlist itself.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_SAME_FILE = Message(
    "tools.playlists.help_same_file",
    "Choose another file.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_IN_ORDER = Message(
    "tools.playlists.block_in_order",
    "The playlist file already has this order.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_IN_ORDER = Message(
    "tools.playlists.help_in_order",
    "There is nothing to write.",
    "Playlists page. What helps, after the reason.",
)
LISTS_FILE_FORMAT = Message(
    "tools.playlists.file_format",
    "Kind of file",
    "Playlists page. Label.",
)
LISTS_FORMAT_M3U8 = Message(
    "tools.playlists.format_m3u8",
    "M3U8 (recommended for most players)",
    "Playlists page. Choice.",
)
LISTS_FORMAT_M3U = Message(
    "tools.playlists.format_m3u",
    "M3U for old players (Windows-1252)",
    "Playlists page. Choice.",
)
LISTS_FORMAT_PLS = Message(
    "tools.playlists.format_pls",
    "PLS: for Winamp and internet radios",
    "Playlists page. Choice.",
)
LISTS_FORMAT_XSPF = Message(
    "tools.playlists.format_xspf",
    "XSPF: for VLC, with titles and artists",
    "Playlists page. Choice.",
)
LISTS_FORMAT_CSV = Message(
    "tools.playlists.format_csv",
    "CSV: a table for Excel",
    "Playlists page. Choice.",
)
LISTS_FILE_WHERE = Message(
    "tools.playlists.file_where",
    "Save in",
    "Playlists page. Label of the field with the file's path.",
)
LISTS_FILE_BROWSE = Message(
    "tools.playlists.file_browse",
    "Choose…",
    "Playlists page. Button beside the field.",
)
LISTS_FILE_CHOOSE = Message(
    "tools.playlists.file_choose",
    "Choose where to save the playlist",
    "Playlists page. Title of the file window.",
)
LISTS_FILE_ORDER = Message(
    "tools.playlists.file_order",
    "Which order",
    "Playlists page. Label.",
)
LISTS_FILE_ORDER_NEW = Message(
    "tools.playlists.file_order_new",
    "The new order you see",
    "Playlists page. Choice.",
)
LISTS_FILE_ORDER_NOW = Message(
    "tools.playlists.file_order_now",
    "The playlist as it is now",
    "Playlists page. Choice.",
)
LISTS_FILE_SAVE = Message(
    "tools.playlists.file_save",
    "Save file",
    "Playlists page. Button.",
)
LISTS_FILE_REPLACE_BUTTON = Message(
    "tools.playlists.file_replace_button",
    "Replace file",
    "Playlists page. The same button, when the file is there already.",
)
LISTS_COPY_TITLE = Message(
    "tools.playlists.copy_title",
    "Copy to another program",
    "Playlists page. Title of the window.",
)
LISTS_COPY_PROGRAM = Message(
    "tools.playlists.copy_program",
    "Program",
    "Playlists page. Label.",
)
LISTS_COPY_NAME = Message(
    "tools.playlists.copy_name",
    "Name there",
    "Playlists page. Label of the field with the playlist's name in the other program.",
)
LISTS_COPY_WRITE = Message(
    "tools.playlists.copy_write",
    "Copy playlist",
    "Playlists page. Amber button.",
)
LISTS_COPY_NONE = Message(
    "tools.playlists.copy_none",
    "Set up Kodi, Navidrome or JRiver in Settings first.",
    "Playlists page. When no other program is set up.",
)
LISTS_COPY_SETTINGS = Message(
    "tools.playlists.copy_settings",
    "Open Settings",
    "Playlists page. Button.",
)
LISTS_COPY_WORKING = Message(
    "tools.playlists.copy_working",
    "Looking at every song…",
    "Playlists page. While the window works.",
)
LISTS_COPY_SAVING = Message(
    "tools.playlists.copy_saving",
    "Writing the playlist…",
    "Playlists page. While the window works.",
)
LISTS_COPY_ALL_IN = Message(
    "tools.playlists.copy_all_in",
    "{n} song goes along.",
    "Playlists page. What the file or the copy holds.",
    plural="All {n} songs go along.",
    fields={"n": "number"},
)
LISTS_COPY_SOME_IN = Message(
    "tools.playlists.copy_some_in",
    "{done} of {total} songs go along. These stay behind:",
    "Playlists page. What the file or the copy holds.",
    fields={"done": "number", "total": "number"},
)
LISTS_COPY_TITLES = Message(
    "tools.playlists.copy_titles",
    "M3U can't write every letter of {n} title. M3U8 keeps them.",
    "Playlists page. Warning in the window Save as a file. Them: the letters.",
    plural="M3U can't write every letter of {n} titles. M3U8 keeps them.",
    fields={"n": "number"},
)
LISTS_COPY_CHECK = Message(
    "tools.playlists.copy_check",
    "{done} of {total} songs go along. Check the details below.",
    "Playlists page. Some songs change in this copy.",
    fields={"done": "number", "total": "number"},
)
LISTS_COPY_WAITING = Message(
    "tools.playlists.copy_waiting",
    "A song may be missing while BeatNeat puts it back in Plex. A nightly copy waits. "
    "Copying now uses the playlist as it is.",
    "Playlists page, warning before copying a playlist that Plex has yet to finish.",
)
LISTS_COPY_WHOLE_FILE = Message(
    "tools.playlists.copy_whole_file",
    "This copy plays the whole file instead of the selected part.",
    "Playlists page. The new file loses the start or stop time.",
)
LISTS_COPY_OPTIONS = Message(
    "tools.playlists.copy_options",
    "This copy leaves out other playback options. It may sound different.",
    "Playlists page. A player option cannot travel to a new file.",
)
LISTS_COPY_LETTERS = Message(
    "tools.playlists.copy_letters",
    "M3U changes letters in this title. Choose M3U8 to keep them.",
    "Playlists page. A title loses letters in Windows-1252.",
)
LISTS_COPY_LEFT = Message(
    "tools.playlists.copy_left",
    "Songs to check",
    "Playlists page. Name of the list, for screen readers.",
)
LISTS_COPY_LINE = Message(
    "tools.playlists.copy_line",
    "{place}. {song}: {reason}",
    "Playlists page. One song that stays behind.",
    fields={"place": "number", "song": "text", "reason": "text"},
)
LISTS_COPY_MADE = Message(
    "tools.playlists.copy_made",
    "Saved: {path}",
    "Playlists page. After the file was written.",
    fields={"path": "text"},
)
LISTS_COPY_CLOSE = Message(
    "tools.playlists.copy_close",
    "Close",
    "Playlists page. Button.",
)
LISTS_BLOCK_COPY_MISSING = Message(
    "tools.playlists.block_copy_missing",
    'JRiver has no playlist with the name "{name}".',
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_HELP_COPY_MISSING = Message(
    "tools.playlists.help_copy_missing",
    "Make an empty playlist with this name in JRiver, then check again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_SMART = Message(
    "tools.playlists.block_copy_smart",
    'JRiver has a Smartlist or a group with the name "{name}". BeatNeat never changes one.',
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_HELP_COPY_SMART = Message(
    "tools.playlists.help_copy_smart",
    "Choose the name of an ordinary playlist.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_SEVERAL = Message(
    "tools.playlists.block_copy_several",
    'JRiver has more than one playlist with the name "{name}".',
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_HELP_COPY_SEVERAL = Message(
    "tools.playlists.help_copy_several",
    "Choose another name, or rename one of them in JRiver.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_OTHER = Message(
    "tools.playlists.block_copy_other",
    'The playlist "{name}" in JRiver holds something else than BeatNeat put there for this '
    "playlist, so BeatNeat leaves it alone.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_HELP_COPY_OTHER = Message(
    "tools.playlists.help_copy_other",
    "Choose another name, or empty that playlist in JRiver first.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_SAME = Message(
    "tools.playlists.block_copy_same",
    'The playlist "{name}" in JRiver already has these songs in this order.',
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_BLOCK_NO_ANSWER = Message(
    "tools.playlists.block_no_answer",
    "{program} didn't answer.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"program": "text"},
)
LISTS_HELP_NO_ANSWER = Message(
    "tools.playlists.help_no_answer",
    "Check that it is running, then try again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_JRIVER = Message(
    "tools.playlists.block_jriver",
    "{detail}",
    "Playlists page. Why JRiver takes no copy: only the reason itself, a whole sentence.",
    fields={"detail": "text"},
)
LISTS_HELP_JRIVER = Message(
    "tools.playlists.help_jriver",
    "Check JRiver in Settings, then try again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_JRIVER_READ_ONLY = Message(
    "tools.playlists.jriver_read_only",
    "JRiver lets BeatNeat read only. Enter a JRiver user who may change things.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_JRIVER_NOT_TESTED = Message(
    "tools.playlists.jriver_not_tested",
    "BeatNeat's playlist copies are not tested with this version of JRiver yet.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_JRIVER_SIGN_IN = Message(
    "tools.playlists.jriver_sign_in",
    "JRiver refused the user name or the password.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_JRIVER_NO_SIGN_IN = Message(
    "tools.playlists.jriver_no_sign_in",
    "BeatNeat has no user name and password for JRiver.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_JRIVER_SAME_NAMES = Message(
    "tools.playlists.jriver_same_names",
    "JRiver has two libraries with one name, so BeatNeat can't tell them apart.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_JRIVER_OTHER_LIBRARY = Message(
    "tools.playlists.jriver_other_library",
    "JRiver has another library open now.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_JRIVER_COPIED = Message(
    "tools.playlists.jriver_copied",
    'Copied {n} song to "{name}" in JRiver.',
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
    plural='Copied {n} songs to "{name}" in JRiver.',
    fields={"n": "number", "name": "text"},
)
LISTS_JRIVER_NOTHING = Message(
    "tools.playlists.jriver_nothing",
    "Nothing was changed in JRiver.",
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
)
LISTS_JRIVER_BACK = Message(
    "tools.playlists.jriver_back",
    'The old list of "{name}" in JRiver is back.',
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_JRIVER_CHANGED = Message(
    "tools.playlists.jriver_changed",
    "This playlist was changed in JRiver since. It was left alone.",
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
)
LISTS_JRIVER_STOPPED = Message(
    "tools.playlists.jriver_stopped",
    'BeatNeat stopped while it was filling "{name}" in JRiver.',
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_JRIVER_STOPPED_IN = Message(
    "tools.playlists.jriver_stopped_in",
    'BeatNeat stopped while it was filling "{name}" in JRiver. Songs can be missing there.',
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_JRIVER_UNDO_STOPPED = Message(
    "tools.playlists.jriver_undo_stopped",
    'The Undo of "{name}" in JRiver stopped. Songs can be missing there.',
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_JRIVER_NOT_KEPT = Message(
    "tools.playlists.jriver_not_kept",
    'JRiver did not keep every song in "{name}".',
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_JRIVER_NOT_FILLED = Message(
    "tools.playlists.jriver_not_filled",
    'Stopped. "{name}" in JRiver was not changed.',
    "Playlists page. What became of a copy in JRiver. Same words as the server's.",
    fields={"name": "text"},
)
LISTS_JRIVER_GO_ON = Message(
    "tools.playlists.jriver_go_on",
    "Continue it or put the old list back under History on the Playlists page.",
    "Playlists page. After a copy to JRiver that stopped halfway. Same words as the server's.",
)
LISTS_LEFT_NOT_LISTED = Message(
    "tools.playlists.left_not_listed",
    "JRiver doesn't list this file. Import it in JRiver first.",
    "Playlists page. Why a song stays behind. Same words as the server's.",
)
LISTS_LEFT_TWICE = Message(
    "tools.playlists.left_twice",
    "JRiver lists this file twice. Remove one of the two entries in JRiver.",
    "Playlists page. Why a song stays behind. Same words as the server's.",
)
LISTS_COPY_FILLS = Message(
    "tools.playlists.copy_fills",
    "Goes into the playlist {name} in JRiver",
    "Playlists page. Where the copy goes, when the program is JRiver.",
    fields={"name": "text"},
)
LISTS_HISTORY_JRIVER = Message(
    "tools.playlists.history_jriver",
    "Copy in JRiver: {name}",
    "Playlists page. In the column What. {name} is the playlist's name in JRiver.",
    fields={"name": "text"},
)
LISTS_UNDONE_JRIVER = Message(
    "tools.playlists.undone_jriver",
    "{name} in JRiver has its old list again.",
    "Playlists page. After Undo of a copy to JRiver.",
    fields={"name": "text"},
)
LISTS_BLOCK_NOT_OURS = Message(
    "tools.playlists.block_not_ours",
    "There already is a file with this name. BeatNeat did not write it for this playlist, "
    "or it changed since then, so BeatNeat never replaces it.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_NOT_OURS = Message(
    "tools.playlists.help_not_ours",
    "Choose another name for the copy.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_SOURCE_EMPTY = Message(
    "tools.playlists.block_source_empty",
    "The playlist has no songs now, so its copy stays as it was.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_SOURCE_EMPTY = Message(
    "tools.playlists.help_source_empty",
    "BeatNeat renews the copy when the playlist has songs again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_SONGS_AWAY = Message(
    "tools.playlists.block_songs_away",
    "{folder} doesn't answer. Songs of this playlist that are there: {count}. The copy "
    "stays as it was.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"folder": "text", "count": "text"},
)
LISTS_HELP_SONGS_AWAY = Message(
    "tools.playlists.help_songs_away",
    "Turn on the drive or the share. BeatNeat then tries again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_CHANGED = Message(
    "tools.playlists.block_copy_changed",
    'Somebody changed the copy "{name}" in {program}, so BeatNeat leaves it alone.',
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text", "program": "text"},
)
LISTS_HELP_COPY_CHANGED = Message(
    "tools.playlists.help_copy_changed",
    "Copy the playlist again under another name to renew that copy instead.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_GONE = Message(
    "tools.playlists.block_copy_gone",
    'The copy "{name}" is no longer in {program}. BeatNeat does not make it again by itself.',
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"name": "text", "program": "text"},
)
LISTS_HELP_COPY_GONE = Message(
    "tools.playlists.help_copy_gone",
    "Copy the playlist again if you want it back.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_MOVED = Message(
    "tools.playlists.block_copy_moved",
    "{program} now has another playlist folder in Settings, so BeatNeat leaves this copy alone.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"program": "text"},
)
LISTS_HELP_COPY_MOVED = Message(
    "tools.playlists.help_copy_moved",
    "Copy the playlist again, then renew the new copy.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_UNDONE = Message(
    "tools.playlists.block_copy_undone",
    "You undid the last renewal. BeatNeat renews this copy again when the playlist changes.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_BLOCK_NONE_LISTED = Message(
    "tools.playlists.block_none_listed",
    "JRiver lists none of these songs.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_NONE_LISTED = Message(
    "tools.playlists.help_none_listed",
    "Import the files in JRiver first. After a Rename, send it the waiting changes.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_SONGS_MISSING = Message(
    "tools.playlists.block_songs_missing",
    "Songs of this playlist that BeatNeat can't find now: {count}. The copy stays as it was.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"count": "text"},
)
LISTS_HELP_SONGS_MISSING = Message(
    "tools.playlists.help_songs_missing",
    "Check that the files are there. After a Rename, let Plex scan its library. BeatNeat then "
    "tries again. To go without these songs, copy the playlist again yourself.",
    "Playlists page. What helps, after the reason.",
)
LISTS_HELP_FILES_MISSING = Message(
    "tools.playlists.help_files_missing",
    "Check that the files are there. BeatNeat then tries again. To go without these songs, copy "
    "the playlist again yourself.",
    "Playlists page. What helps, after the reason. For a playlist in a file.",
)
LISTS_BLOCK_SONGS_NOT_LISTED = Message(
    "tools.playlists.block_songs_not_listed",
    "Songs of this playlist that JRiver doesn't list now: {count}. The copy stays as it was.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"count": "text"},
)
LISTS_HELP_SONGS_NOT_LISTED = Message(
    "tools.playlists.help_songs_not_listed",
    "After a Rename, send JRiver the waiting changes. Import new files there. BeatNeat then "
    "tries again. To go without these songs, copy the playlist again yourself.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_OFF = Message(
    "tools.playlists.block_copy_off",
    "{program} is switched off in Settings, so BeatNeat doesn't renew this copy.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"program": "text"},
)
LISTS_HELP_COPY_OFF = Message(
    "tools.playlists.help_copy_off",
    "Turn it on in Settings. BeatNeat then renews the copy again.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_COPY_ELSEWHERE = Message(
    "tools.playlists.block_copy_elsewhere",
    "{program} now has another address in Settings. This copy is at the old one.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
    fields={"program": "text"},
)
LISTS_HELP_COPY_ELSEWHERE = Message(
    "tools.playlists.help_copy_elsewhere",
    "Enter the old address again, or copy the playlist again and renew the new copy.",
    "Playlists page. What helps, after the reason.",
)
LISTS_BLOCK_OTHER_PLAYLIST = Message(
    "tools.playlists.block_other_playlist",
    "Plex now has another playlist under this number, so BeatNeat leaves the copy alone.",
    "Playlists page. Why a playlist or a program needs you. Same words as the server's.",
)
LISTS_HELP_OTHER_PLAYLIST = Message(
    "tools.playlists.help_other_playlist",
    "This happens with another Plex server or a new library. Copy the playlist again there.",
    "Playlists page. What helps, after the reason.",
)
LISTS_HELP_REFUSED = Message(
    "tools.playlists.help_refused",
    "Nothing was written.",
    "Playlists page. What helps, after the reason.",
)
LISTS_SAYS_GONE_ENTRY = Message(
    "tools.playlists.says_gone_entry",
    "A song of the old list is gone from JRiver, so the list can't come back as it was. The "
    "playlist was left alone.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
)
LISTS_SAYS_COPY_AGAIN = Message(
    "tools.playlists.says_copy_again",
    "BeatNeat wrote this copy again since. Undo the newer change first, then this one.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
)
LISTS_SAYS_FILE_AGAIN = Message(
    "tools.playlists.says_file_again",
    "BeatNeat wrote this file again since. Undo the newer change first, then this one.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
)
LISTS_SAYS_NOTHING_DONE = Message(
    "tools.playlists.says_nothing_done",
    "Stopped. Nothing was changed in JRiver.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
)
LISTS_SAYS_DISK_FULL = Message(
    "tools.playlists.says_disk_full",
    "The disk is full.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
)
LISTS_SAYS_OLD_PREVIEW = Message(
    "tools.playlists.says_old_preview",
    "This preview was replaced, used or expired. Preview the playlist again.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
)
LISTS_SAYS_OTHER_SONGS = Message(
    "tools.playlists.says_other_songs",
    "BeatNeat read the new file and found other songs, so it can't write this kind of file. "
    "Choose M3U8.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
)
LISTS_SAYS_NO_FOLDER = Message(
    "tools.playlists.says_no_folder",
    "The folder {folder} is not there.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
    fields={"folder": "text"},
)
LISTS_SAYS_NO_FILE = Message(
    "tools.playlists.says_no_file",
    "{file} is not an ordinary file.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
    fields={"file": "text"},
)
LISTS_SAYS_TOO_LARGE = Message(
    "tools.playlists.says_too_large",
    "{file} is too large to be a playlist.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
    fields={"file": "text"},
)
LISTS_SAYS_NOT_WRITTEN = Message(
    "tools.playlists.says_not_written",
    "{file} could not be written.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
    fields={"file": "text"},
)
LISTS_SAYS_IS_THERE = Message(
    "tools.playlists.says_is_there",
    "There now is a file with the name {file}.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
    fields={"file": "text"},
)
LISTS_SAYS_FILE_CHANGED = Message(
    "tools.playlists.says_file_changed",
    "{file} changed after the preview. Preview again.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
    fields={"file": "text"},
)
LISTS_SAYS_NOT_KEPT = Message(
    "tools.playlists.says_not_kept",
    "{file} could not be kept, so it was not replaced.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
    fields={"file": "text"},
)
LISTS_SAYS_UNDO_CHANGED = Message(
    "tools.playlists.says_undo_changed",
    "{file} changed after BeatNeat wrote it. Undo left it alone.",
    "Playlists page. Why something could not be written or undone. Same words as the server's.",
    fields={"file": "text"},
)
LISTS_COPIES_SONGS = Message(
    "tools.playlists.copies_songs",
    "Songs: {names}.",
    "Playlists page, view Copies. The songs that aren't in the copy, by name.",
    fields={"names": "text"},
)
LISTS_COPIES_SONGS_MORE = Message(
    "tools.playlists.copies_songs_more",
    "Songs: {names} and more.",
    "Playlists page, view Copies. The first of the songs that aren't in the copy, by name.",
    fields={"names": "text"},
)
LISTS_COPIES_BY_APP = Message(
    "tools.playlists.copies_by_app",
    "An AI app chose the nightly renewal.",
    "Playlists page, view Copies. About the chosen copy.",
)
LISTS_COPIES = Message(
    "tools.playlists.copies",
    "Copies",
    "Playlists page, view Copies. The switch to it.",
)
LISTS_COPIES_LIST = Message(
    "tools.playlists.copies_list",
    "Copies in other programs",
    "Playlists page, view Copies. The name of the table.",
)
LISTS_COPIES_COPY = Message(
    "tools.playlists.copies_copy",
    "Copy",
    "Playlists page, view Copies. Column: a noun, the copy and its program.",
)
LISTS_COPIES_NIGHT = Message(
    "tools.playlists.copies_night",
    "Every night",
    "Playlists page, view Copies. Column: whether the copy is renewed every night.",
)
LISTS_COPIES_LAST = Message(
    "tools.playlists.copies_last",
    "Last renewal",
    "Playlists page, view Copies. Column.",
)
LISTS_COPIES_ON = Message(
    "tools.playlists.copies_on",
    "On",
    "Playlists page, view Copies. In the column Every night.",
)
LISTS_COPIES_OFF = Message(
    "tools.playlists.copies_off",
    "Off",
    "Playlists page, view Copies. In the column Every night.",
)
LISTS_COPIES_IN = Message(
    "tools.playlists.copies_in",
    "{name} in {program}",
    "Playlists page, view Copies. A copy and the program it is in.",
    fields={"name": "text", "program": "text"},
)
LISTS_COPIES_TICK = Message(
    "tools.playlists.copies_tick",
    "Renew this copy every night",
    "Playlists page, view Copies. A checkbox for the chosen copy.",
)
LISTS_COPIES_ABOUT = Message(
    "tools.playlists.copies_about",
    "Between {start} and {end} BeatNeat can renew the copies you choose, when their "
    "playlists changed. BeatNeat must be running then. It only replaces what it wrote there "
    "itself.",
    "Playlists page, view Copies. What it is about. The times are from Settings.",
    fields={"start": "text", "end": "text"},
)
LISTS_COPIES_NEXT = Message(
    "tools.playlists.copies_next",
    "Next time: {when}.",
    "Playlists page, view Copies. When BeatNeat renews copies next.",
    fields={"when": "text"},
)
LISTS_COPIES_RAN = Message(
    "tools.playlists.copies_ran",
    "Last time: {when}.",
    "Playlists page, view Copies. When BeatNeat last renewed copies.",
    fields={"when": "text"},
)
LISTS_COPIES_NO_TIME = Message(
    "tools.playlists.copies_no_time",
    "No copy was renewed yet.",
    "Playlists page, view Copies. Before the first night.",
)
LISTS_COPIES_NONE_ON = Message(
    "tools.playlists.copies_none_on",
    "No copy is renewed every night now.",
    "Playlists page, view Copies. When no copy is chosen for it.",
)
LISTS_COPIES_COUNT_RENEWED = Message(
    "tools.playlists.copies_count_renewed",
    "{n} copy renewed.",
    "Playlists page, view Copies. What the last night did.",
    plural="{n} copies renewed.",
    fields={"n": "number"},
)
LISTS_COPIES_COUNT_SAME = Message(
    "tools.playlists.copies_count_same",
    "{n} copy needed nothing.",
    "Playlists page, view Copies. What the last night did.",
    plural="{n} copies needed nothing.",
    fields={"n": "number"},
)
LISTS_COPIES_COUNT_STAYED = Message(
    "tools.playlists.copies_count_stayed",
    "{n} copy was not renewed.",
    "Playlists page, view Copies. What the last night did.",
    plural="{n} copies were not renewed.",
    fields={"n": "number"},
)
LISTS_COPIES_RENEWED = Message(
    "tools.playlists.copies_renewed",
    "Renewed",
    "Playlists page, view Copies. In the column Last renewal.",
)
LISTS_COPIES_SAME = Message(
    "tools.playlists.copies_same",
    "Nothing to do",
    "Playlists page, view Copies. In the column Last renewal: the copy already had the same songs.",
)
LISTS_COPIES_LEFT = Message(
    "tools.playlists.copies_left",
    "Left alone",
    "Playlists page, view Copies. In the column Last renewal: the copy was changed or taken away.",
)
LISTS_COPIES_KEPT = Message(
    "tools.playlists.copies_kept",
    "Not renewed",
    "Playlists page, view Copies. In the column Last renewal: the old copy stayed.",
)
LISTS_COPIES_FAILED = Message(
    "tools.playlists.copies_failed",
    "Stopped halfway",
    "Playlists page, view Copies. In the column Last renewal.",
)
LISTS_COPIES_WITH = Message(
    "tools.playlists.copies_with",
    "Renewed with {n} song.",
    "Playlists page, view Copies. About the chosen copy.",
    plural="Renewed with {n} songs.",
    fields={"n": "number"},
)
LISTS_COPIES_WITHOUT = Message(
    "tools.playlists.copies_without",
    "{n} song could not go along.",
    "Playlists page, view Copies. About the chosen copy.",
    plural="{n} songs could not go along.",
    fields={"n": "number"},
)
LISTS_COPIES_CURRENT = Message(
    "tools.playlists.copies_current",
    "The copy already has these songs in this order.",
    "Playlists page, view Copies. About the chosen copy.",
)
LISTS_COPIES_UNDO = Message(
    "tools.playlists.copies_undo",
    "You can undo it in Activity.",
    "Playlists page, view Copies. After a renewal.",
)
LISTS_COPIES_WRITTEN = Message(
    "tools.playlists.copies_written",
    "Written {when}.",
    "Playlists page, view Copies. About the chosen copy, before its first renewal.",
    fields={"when": "text"},
)
LISTS_COPIES_PICK = Message(
    "tools.playlists.copies_pick",
    "Choose a copy to see more about it.",
    "Playlists page, view Copies. When no copy is chosen.",
)
LISTS_COPIES_EMPTY = Message(
    "tools.playlists.copies_empty",
    "There are no copies yet. Open a playlist under Arrange, then choose More and Copy to "
    "another program.",
    "Playlists page, view Copies. The empty table.",
)
LISTS_COPIES_LOST = Message(
    "tools.playlists.copies_lost",
    "BeatNeat could not read for every copy whether you want it renewed every night. Those copies "
    "stay as they are. Look at the list and choose them again.",
    "Playlists page, view Copies. Above the table. Same words as the server's.",
)
LISTS_COPIES_NOT_READ = Message(
    "tools.playlists.copies_not_read",
    "The copies could not be read.",
    "Playlists page, view Copies. Instead of the table.",
)
LISTS_COPIES_READING = Message(
    "tools.playlists.copies_reading",
    "Looking at the copies",
    "Playlists page, view Copies. While it reads.",
)
LISTS_COPIES_SAVING = Message(
    "tools.playlists.copies_saving",
    "Saving your choice",
    "Playlists page, view Copies. After the checkbox was clicked.",
)

# Plex playlist repeats ---------------------------------------------------------------------------

PLAYLIST_UNREACHABLE = Message(
    "tools.playlist.unreachable",
    "BeatNeat could not read the playlists in Plex. Check your connection "
    "or choose a playlist file.",
    "Plex playlists, file available while the server is unavailable.",
)
PLAYLIST_LOOKUP = Message(
    "tools.playlist.lookup",
    "Finding songs in Plex",
    "Plex playlists, checking the music library.",
)
RECIPE_EDITOR_KEY_ORDER = Message(
    "recipe.editor.key_order",
    "Smooth transitions",
    "Playlist recipe editor text in Tools. Keep music and server names intact.",
)
RECIPE_EDITOR_PREFER = Message(
    "recipe.editor.prefer",
    "Match compatible keys and keep tempo and energy changes gradual.",
    "Playlist recipe editor text in Tools. Keep music and server names intact.",
)
PLAYLIST_ORDER_HINT = Message(
    "tools.playlist.order_hint",
    "As listed keeps the source order. Randomize draws a new order. "
    "Smooth transitions puts similar songs together.",
    "Plex playlists, order hint.",
)
PLAYLIST_CHOOSE = Message(
    "tools.playlist.choose",
    "Choose a value for {field}.",
    "Plex playlists, choose.",
    fields={"field": "text"},
)
PLAYLIST_TEST = Message(
    "tools.playlist.test",
    "Test && Discover in Plex settings",
    "Plex playlists, test.",
)
PLAYLIST_SETUP = Message(
    "tools.playlist.setup",
    "Choose your music library and its folder, then check again.",
    "Plex playlists, setup.",
)
PLAYLIST_SMART = Message(
    "tools.playlist.smart",
    "{name} · Smart playlist. Plex makes this list.",
    "Plex playlists, smart.",
    fields={"name": "text"},
)
PLAYLIST_SKIPPED = Message(
    "tools.playlist.skipped",
    "{good} songs to use · {other} left out",
    "Plex playlists, skipped.",
    fields={"good": "text", "other": "text"},
)
PLAYLIST_MISSING = Message(
    "tools.playlist.missing",
    "Not found",
    "Plex playlists, missing.",
)
PLAYLIST_AMBIGUOUS = Message(
    "tools.playlist.ambiguous",
    "Several matches",
    "Plex playlists, ambiguous.",
)
PLAYLIST_SLOW = Message(
    "tools.playlist.slow",
    "Allow {time} for Plex. A playlist this large can be slow in Plex apps.",
    "Plex playlists, slow.",
    fields={"time": "text"},
)
PLAYLIST_REORDER = Message(
    "tools.playlist.reorder",
    "The same {count} songs in a new order.",
    "Plex playlists, reorder.",
    fields={"count": "text"},
)
PLAYLIST_UNDO_ORDER = Message(
    "tools.playlist.undo_order",
    "Put the {count} songs of “{name}” back in their previous order.",
    "Plex playlists, undo order.",
    fields={"count": "text", "name": "text"},
)
PLAYLIST_RETURN = Message(
    "tools.playlist.return",
    "“{name}” is no longer in Plex. Choose another playlist or make a new one.",
    "Plex playlists, return.",
    fields={"name": "text"},
)
PLAYLIST_INTERRUPTED = Message(
    "tools.playlist.interrupted",
    "Stopped between parts. Open History and choose Undo to put the playlist back.",
    "Plex playlists, interrupted.",
)
PLAYLIST_PROGRESS = Message(
    "tools.playlist.progress",
    "{done} of {total} · {percent}% · {left}",
    "Plex playlists, progress.",
    fields={"done": "text", "total": "text", "percent": "text", "left": "text"},
)
PLAYLIST_CREATED = Message(
    "tools.playlist.created",
    "Already created. Choose another file or change the name.",
    "Plex playlists, created.",
)
PLAYLIST_GO_NAME = Message(
    "tools.playlist.go_name",
    "Go to name",
    "Plex playlists, go name.",
)
PLAYLIST_PAGES = Message(
    "tools.playlist.pages",
    "{first} to {last} of {total}",
    "Plex playlists, pages.",
    fields={"first": "text", "last": "text", "total": "text"},
)
PLAYLIST_CHOICE = Message(
    "tools.playlist.choice",
    "{label} · {count}",
    "Plex playlists, choice.",
    fields={"label": "text", "count": "text"},
)
PLAYLIST_MINUTES = Message(
    "tools.playlist.minutes",
    "about {minutes} min",
    "Plex playlists, minutes.",
    fields={"minutes": "text"},
)
PLAYLIST_SKIPPED_TITLE = Message(
    "tools.playlist.skipped_title",
    "Songs left out",
    "Plex playlists, skipped title.",
)
PLAYLIST_SMART_ONLY = Message(
    "tools.playlist.smart_only",
    "Only smart playlists are available. Plex chooses their songs.",
    "Plex playlists, smart only.",
)
PLEX_REPEATS_SUBTITLE = Message(
    "tools.plex_repeats.subtitle",
    "Tracks that appear more than once in a Plex playlist",
    "Plex playlist repeats, the line below the title.",
)
PLEX_REPEATS_START = Message(
    "tools.plex_repeats.start",
    "Check reads your Plex playlists and counts the repeated tracks. Nothing changes.",
    "Plex playlist repeats, before the first check.",
)
PLEX_REPEATS_EVERY = Message(
    "tools.plex_repeats.every",
    "Every playlist that is not a smart playlist",
    "Plex playlist repeats, the scope of the check.",
)
PLEX_REPEATS_SHOW = Message(
    "tools.plex_repeats.show",
    "Show",
    "Plex playlist repeats, spoken name of the filter chips.",
)
PLEX_REPEATS_WITH = Message(
    "tools.plex_repeats.with",
    "With repeats",
    "Plex playlist repeats, filter chip.",
)
PLEX_REPEATS_WITHOUT = Message(
    "tools.plex_repeats.without",
    "No repeats",
    "Plex playlist repeats, filter chip.",
)
PLEX_REPEATS_FIND = Message(
    "tools.plex_repeats.find",
    "Find a playlist",
    "Plex playlist repeats, field above the results that narrows the list at once.",
)
PLEX_REPEATS_COL_PLAYLIST = Message(
    "tools.plex_repeats.col_playlist",
    "Playlist",
    "Plex playlist repeats, column heading.",
)
PLEX_REPEATS_COL_TRACKS = Message(
    "tools.plex_repeats.col_tracks",
    "Tracks",
    "Plex playlist repeats, column heading: number of tracks.",
)
PLEX_REPEATS_COL_REPEATS = Message(
    "tools.plex_repeats.col_repeats",
    "Repeats",
    "Plex playlist repeats, column heading: number of repeated entries.",
)
PLEX_REPEATS_COL_CHANGE = Message(
    "tools.plex_repeats.col_change",
    "After",
    "Plex playlist repeats, column heading: what the change leaves.",
)
PLEX_REPEATS_READING = Message(
    "tools.plex_repeats.reading",
    "Reading {title}",
    "Plex playlist repeats, progress. The title is a playlist.",
    fields={"title": "text"},
)
PLEX_REPEATS_READING_LIST = Message(
    "tools.plex_repeats.reading_list",
    "Reading the list of playlists",
    "Plex playlist repeats, progress while a check runs.",
)
PLEX_REPEATS_READ = Message(
    "tools.plex_repeats.read",
    "{n} playlist read",
    "Plex playlist repeats, number of playlists the check read.",
    plural="{n} playlists read",
    fields={"n": "number"},
)
PLEX_REPEATS_READ_BLOCKED = Message(
    "tools.plex_repeats.read_blocked",
    "{read} · {reason}",
    "Plex playlist repeats, what the check read, and why repeats cannot be removed yet.",
    fields={"read": "text", "reason": "text"},
)
PLEX_REPEATS_FOUND = Message(
    "tools.plex_repeats.found",
    "{n} playlist has repeats",
    "Plex playlist repeats, headline of a check.",
    plural="{n} playlists have repeats",
    fields={"n": "number"},
)
PLEX_REPEATS_NONE = Message(
    "tools.plex_repeats.none",
    "No playlist has repeats",
    "Plex playlist repeats, headline of a check that found nothing.",
)
PLEX_REPEATS_NO_PLAYLIST = Message(
    "tools.plex_repeats.no_playlist",
    "Plex has no playlist to check",
    "Plex playlist repeats, headline of a check: Plex has only smart playlists, or none.",
)
PLEX_REPEATS_NO_REPEATS = Message(
    "tools.plex_repeats.no_repeats",
    "none",
    "Plex playlist repeats, in the column Repeats.",
)
PLEX_REPEATS_LEAVES = Message(
    "tools.plex_repeats.leaves",
    "{n} entry stays",
    "Plex playlist repeats, how many entries the playlist has after the change.",
    plural="{n} entries stay",
    fields={"n": "number"},
)
PLEX_REPEATS_RESTORABLE = Message(
    "tools.plex_repeats.restorable",
    "Can be restored",
    "Plex playlist repeats, a playlist whose removed repeats can be put back.",
)
PLEX_REPEATS_WHY = Message(
    "tools.plex_repeats.why",
    "{n} entry repeats a track that is in this playlist already.",
    "Plex playlist repeats, why a playlist is listed.",
    plural="{n} entries repeat a track that is in this playlist already.",
    fields={"n": "number"},
)
PLEX_REPEATS_WHY_NONE = Message(
    "tools.plex_repeats.why_none",
    "Every track is in this playlist once.",
    "Plex playlist repeats, why a playlist needs no change.",
)
PLEX_REPEATS_WHY_RESTORE = Message(
    "tools.plex_repeats.why_restore",
    "BeatNeat removed repeats here. Restore repeats puts them back at their places.",
    "Plex playlist repeats, why a playlist is listed. Restore repeats is a button.",
)
PLEX_REPEATS_WHY_UNREAD = Message(
    "tools.plex_repeats.why_unread",
    "Plex did not return this playlist: {reason}",
    "Plex playlist repeats, why a playlist is left out.",
    fields={"reason": "text"},
)
PLEX_REPEATS_UNREAD = Message(
    "tools.plex_repeats.unread",
    "Could not be read",
    "Plex playlist repeats, a playlist Plex did not return.",
)
PLEX_REPEATS_TEST = Message(
    "tools.plex_repeats.test",
    "Test Plex and remove repeats…",
    "Plex playlists, repeats test.",
)
PLEX_REPEATS_CHECK = Message(
    "tools.plex_repeats.check",
    "Can Plex put repeats back?",
    "Plex playlists, repeats check.",
)
PLEX_REPEATS_TEST_INFO = Message(
    "tools.plex_repeats.test_info",
    "BeatNeat makes a small test playlist in Plex, checks that repeats "
    "can be put back and deletes it again.",
    "Plex playlists, repeats test info.",
)
PLEX_REPEATS_TEST_FIRST = Message(
    "tools.plex_repeats.test_first",
    "BeatNeat removes repeats from this playlist only if the test passes.",
    "Plex playlists, repeats test first.",
)
PLEX_REPEATS_OTHER_PLACES = Message(
    "tools.plex_repeats.other_places",
    "Stays at place {kept}. Removed at places {removed}.",
    "Plex playlists, repeats other places.",
    fields={"kept": "text", "removed": "text"},
)
PLEX_REPEATS_TEST_PROGRESS = Message(
    "tools.plex_repeats.test_progress",
    "Testing whether Plex can put repeats back…",
    "Plex playlists, repeats test progress.",
)
PLEX_REPEATS_KEEPS = Message(
    "tools.plex_repeats.keeps",
    "Stays at place {kept}. Removed at place {removed}.",
    "Plex playlist repeats, positions of one track in the playlist.",
    fields={"kept": "text", "removed": "text"},
)
PLEX_REPEATS_MORE = Message(
    "tools.plex_repeats.more",
    "{n} more track",
    "Plex playlist repeats, end of a shortened list.",
    plural="{n} more tracks",
    fields={"n": "number"},
)
PLEX_REPEATS_MORE_WHERE = Message(
    "tools.plex_repeats.more_where",
    "See the question before the change",
    "Plex playlist repeats, where the rest of a shortened list is.",
)
PLEX_REPEATS_NOTE_FIRST = Message(
    "tools.plex_repeats.note_first",
    "The first entry stays. “Which occurrence to keep” in Settings changes that.",
    "Plex playlist repeats, hint. The quoted words name a setting.",
)
PLEX_REPEATS_NOTE_LAST = Message(
    "tools.plex_repeats.note_last",
    "The last entry stays. “Which occurrence to keep” in Settings changes that.",
    "Plex playlist repeats, hint. The quoted words name a setting.",
)
PLEX_REPEATS_BLOCK_SETTING = Message(
    "tools.plex_repeats.block_setting",
    "Removing is off. Turn on “Allow removing repeats from Plex playlists” in Settings.",
    "Plex playlist repeats, why repeats cannot be removed yet. The quoted words name a setting.",
)
PLEX_REPEATS_BLOCK_CHECK = Message(
    "tools.plex_repeats.block_check",
    "Choose Test Plex and remove repeats to check that Plex can put them back first.",
    "Plex playlist repeats, why repeats cannot be removed yet. Verify repeat restoration "
    "is an entry of the More menu.",
)
PLEX_REPEATS_BLOCK_SERVER = Message(
    "tools.plex_repeats.block_server",
    "Plex did not say which server and version it is. Check again.",
    "Plex playlist repeats, why repeats cannot be removed.",
)
PLEX_REPEATS_INCOMPLETE = Message(
    "tools.plex_repeats.incomplete",
    "The saved playlist order is incomplete. Check the playlist in Plex.",
    "Repeat removal or Restore stopped before changing the playlist.",
)
PLEX_REPEATS_ONE = Message(
    "tools.plex_repeats.one",
    "Tick one playlist. Each has its own question and its own Restore.",
    "Plex playlist repeats, when several playlists are ticked.",
)
PLEX_REPEATS_CHANGED = Message(
    "tools.plex_repeats.changed",
    "The playlist changed since the check. Check again to see its places now.",
    "Plex playlist repeats, when a change cannot go on.",
)
PLEX_REPEATS_DONE = Message(
    "tools.plex_repeats.done",
    "Removed {n} repeat from {title}.",
    "Plex playlist repeats, after the change.",
    plural="Removed {n} repeats from {title}.",
    fields={"n": "number", "title": "text"},
)
PLEX_REPEATS_RESTORED = Message(
    "tools.plex_repeats.restored",
    "Put {n} repeat back at its place.",
    "Plex playlist repeats, after Restore.",
    plural="Put {n} repeats back at their places.",
    fields={"n": "number"},
)

# Plex music sidecars -----------------------------------------------------------------------------

PLEX_SIDECARS_FILES_TIP = Message(
    "tools.plex_sidecars.files_tip",
    "Writes one NFO file, after one confirmation. Your music files stay as they are.",
    "Plex music sidecars, tip of the chip Changes files.",
)
PLEX_SIDECARS_UNDO_TIP = Message(
    "tools.plex_sidecars.undo_tip",
    "An NFO file that is replaced gets a verified backup first. Undo is on this page and in "
    "Activity.",
    "Plex music sidecars, tip of the chip Undo keeps backups.",
)
PLEX_SIDECARS_SUBTITLE = Message(
    "tools.plex_sidecars.subtitle",
    "A small text file beside the songs tells Plex 1.43.5 or later about the album or artist.",
    "Plex music sidecars, the line below the title.",
)
PLEX_SIDECARS_KIND = Message(
    "tools.plex_sidecars.kind",
    "Album or artist",
    "Plex music sidecars, spoken name of the switch.",
)
PLEX_SIDECARS_ALBUM = Message(
    "tools.plex_sidecars.album",
    "Album",
    "Plex music sidecars, switch: what the sidecar is about.",
)
PLEX_SIDECARS_ARTIST = Message(
    "tools.plex_sidecars.artist",
    "Artist",
    "Plex music sidecars, switch: what the sidecar is about.",
)
PLEX_SIDECARS_FOR = Message(
    "tools.plex_sidecars.for",
    "Sidecar for {track}",
    "Plex music sidecars, heading. The selected song.",
    fields={"track": "text"},
)
PLEX_SIDECARS_NEW_FILE = Message(
    "tools.plex_sidecars.new_file",
    "New file",
    "Plex music sidecars, badge.",
)
PLEX_SIDECARS_REPLACES = Message(
    "tools.plex_sidecars.replaces",
    "Replaces existing",
    "Plex music sidecars, badge.",
)
PLEX_SIDECARS_CURRENT = Message(
    "tools.plex_sidecars.current",
    "Up to date",
    "Plex music sidecars, badge.",
)
PLEX_SIDECARS_DESTINATION = Message(
    "tools.plex_sidecars.destination",
    "Destination",
    "Plex music sidecars, caption.",
)
PLEX_SIDECARS_THERE_NOW = Message(
    "tools.plex_sidecars.there_now",
    "There now",
    "Plex music sidecars, caption.",
)
PLEX_SIDECARS_NOTHING_THERE = Message(
    "tools.plex_sidecars.nothing_there",
    "No {file} yet",
    "Plex music sidecars, what is there now.",
    fields={"file": "text"},
)
PLEX_SIDECARS_EXISTING = Message(
    "tools.plex_sidecars.existing",
    "{file} · {size} · changed {when}",
    "Plex music sidecars, what is there now.",
    fields={"file": "text", "size": "text", "when": "text"},
)
PLEX_SIDECARS_REPLACE = Message(
    "tools.plex_sidecars.replace",
    "Replace the existing sidecar",
    "Plex music sidecars, check box.",
)
PLEX_SIDECARS_REPLACE_NOTE = Message(
    "tools.plex_sidecars.replace_note",
    "The original goes to recovery first, for Undo.",
    "Plex music sidecars, below the check box.",
)
PLEX_SIDECARS_VIEW = Message(
    "tools.plex_sidecars.view",
    "Fields or XML",
    "Plex music sidecars, spoken name of the switch.",
)
PLEX_SIDECARS_FIELDS = Message(
    "tools.plex_sidecars.fields",
    "Fields",
    "Plex music sidecars, switch: what the sidecar says.",
)
PLEX_SIDECARS_XML = Message(
    "tools.plex_sidecars.xml",
    "XML",
    "Plex music sidecars, switch: the exact file.",
)
PLEX_SIDECARS_COPY = Message(
    "tools.plex_sidecars.copy",
    "Copy XML",
    "Plex music sidecars, button.",
)
PLEX_SIDECARS_FIELD = Message(
    "tools.plex_sidecars.field",
    "Field",
    "Plex music sidecars, column.",
)
PLEX_SIDECARS_NOW = Message(
    "tools.plex_sidecars.now",
    "In the file now",
    "Plex music sidecars, column.",
)
PLEX_SIDECARS_AFTER = Message(
    "tools.plex_sidecars.after",
    "After",
    "Plex music sidecars, column.",
)
PLEX_SIDECARS_SAME = Message(
    "tools.plex_sidecars.same",
    "same",
    "Plex music sidecars, in the After column, when a field keeps its value.",
)
PLEX_SIDECARS_NOT_THERE = Message(
    "tools.plex_sidecars.not_there",
    "(none)",
    "Plex music sidecars, when the file has no value for a field.",
)
PLEX_SIDECARS_NOT_READ = Message(
    "tools.plex_sidecars.not_read",
    "The existing file can't be read as a sidecar, so only its new content is shown.",
    "Plex music sidecars, below the table.",
)
PLEX_SIDECARS_UNREADABLE = Message(
    "tools.plex_sidecars.unreadable",
    "The {file} in the folder can't be read as a sidecar",
    "Plex music sidecars, headline.",
    fields={"file": "text"},
)
PLEX_SIDECARS_UNREADABLE_GOES = Message(
    "tools.plex_sidecars.unreadable_goes",
    "The existing file can't be read as a sidecar, so what it holds is not listed. All of it is "
    "replaced.",
    "Plex music sidecars, the confirmation.",
)
PLEX_SIDECARS_ALSO_LEAVES = Message(
    "tools.plex_sidecars.also_leaves",
    "{n} comment, attribute or empty entry leaves the file too.",
    "Plex music sidecars, below the table and in the confirmation.",
    plural="{n} comments, attributes or empty entries leave the file too.",
    fields={"n": "number"},
)
PLEX_SIDECARS_LEFT = Message(
    "tools.plex_sidecars.left",
    "You left this page before the question, so nothing was written. Choose the button again.",
    "Plex music sidecars, result of a plan that ended while another page was open.",
)
PLEX_SIDECARS_IMPORT_NOTE = Message(
    "tools.plex_sidecars.import_note",
    "Plex may not import every field. After writing you can check what it shows.",
    "Plex music sidecars, below the table.",
)
PLEX_SIDECARS_CHECKING = Message(
    "tools.plex_sidecars.checking",
    "Reading the folder…",
    "Plex music sidecars, headline.",
)
PLEX_SIDECARS_READ_COUNT = Message(
    "tools.plex_sidecars.read_count",
    "{done} of {total} songs read",
    "Plex music sidecars, while the folder is read.",
    fields={"done": "number", "total": "number"},
)
PLEX_SIDECARS_TRACKS = Message(
    "tools.plex_sidecars.tracks",
    "{n} track in the folder",
    "Plex music sidecars, how many scanned tracks the sidecar covers.",
    plural="{n} tracks in the folder",
    fields={"n": "number"},
)
PLEX_SIDECARS_FIELD_COUNT = Message(
    "tools.plex_sidecars.field_count",
    "{n} field",
    "Plex music sidecars, how many fields the sidecar gets.",
    plural="{n} fields",
    fields={"n": "number"},
)
PLEX_SIDECARS_CHANGED_COUNT = Message(
    "tools.plex_sidecars.changed_count",
    "{n} field changes",
    "Plex music sidecars, headline.",
    plural="{n} fields change",
    fields={"n": "number"},
)
PLEX_SIDECARS_READY_NEW = Message(
    "tools.plex_sidecars.ready_new",
    "{file} can be written",
    "Plex music sidecars, headline.",
    fields={"file": "text"},
)
PLEX_SIDECARS_NOTE = Message(
    "tools.plex_sidecars.note",
    "{tracks} · Checked {when}. Nothing is written before you confirm.",
    "Plex music sidecars, below the headline.",
    fields={"tracks": "text", "when": "text"},
)
PLEX_SIDECARS_SAME_FIELDS = Message(
    "tools.plex_sidecars.same_fields",
    "{file} already holds exactly these fields",
    "Plex music sidecars, headline.",
    fields={"file": "text"},
)
PLEX_SIDECARS_NOTHING_TO_WRITE = Message(
    "tools.plex_sidecars.nothing_to_write",
    "Nothing to write.",
    "Plex music sidecars, beside the button that is off.",
)
PLEX_SIDECARS_ONE = Message(
    "tools.plex_sidecars.one",
    "1 sidecar · {file}",
    "Plex music sidecars, left in the bar.",
    fields={"file": "text"},
)
PLEX_SIDECARS_ONE_REPLACES = Message(
    "tools.plex_sidecars.one_replaces",
    "1 sidecar · replaces {file}",
    "Plex music sidecars, left in the bar.",
    fields={"file": "text"},
)
PLEX_SIDECARS_WRITE = Message(
    "tools.plex_sidecars.write",
    "Write sidecar…",
    "Plex music sidecars, button.",
)
PLEX_SIDECARS_WHY_WRITE = Message(
    "tools.plex_sidecars.why_write",
    "Shows the file once more before it is written. Your music files do not change.",
    "Plex music sidecars, beside the button.",
)
PLEX_SIDECARS_WHY_TICK = Message(
    "tools.plex_sidecars.why_tick",
    "Tick “Replace the existing sidecar” first.",
    "Plex music sidecars, beside the button that is off.",
)
PLEX_SIDECARS_WHY_CHECK = Message(
    "tools.plex_sidecars.why_check",
    "Wait until the folder is read.",
    "Plex music sidecars, beside the button that is off.",
)
PLEX_SIDECARS_CONFIRM_REPLACE = Message(
    "tools.plex_sidecars.confirm_replace",
    "Replace {file}",
    "Plex music sidecars, title of the confirmation.",
    fields={"file": "text"},
)
PLEX_SIDECARS_CONFIRM_WRITE = Message(
    "tools.plex_sidecars.confirm_write",
    "Write {file}",
    "Plex music sidecars, title of the confirmation.",
    fields={"file": "text"},
)
PLEX_SIDECARS_CHANGED_SINCE = Message(
    "tools.plex_sidecars.changed_since",
    "The folder or the file changed since the check. Nothing was written.",
    "Plex music sidecars, red card.",
)
PLEX_SIDECARS_UNSURE = Message(
    "tools.plex_sidecars.unsure",
    "This change isn't confirmed. Look at its entry in Activity before you try again.",
    "Plex music sidecars, after a write or an Undo whose result is unknown.",
)
PLEX_SIDECARS_DECLINED = Message(
    "tools.plex_sidecars.declined",
    "Nothing was written.",
    "Plex music sidecars, after Cancel in the confirmation.",
)
PLEX_SIDECARS_PLANNING = Message(
    "tools.plex_sidecars.planning",
    "Preparing the sidecar",
    "Plex music sidecars, running line.",
)
PLEX_SIDECARS_WRITING = Message(
    "tools.plex_sidecars.writing",
    "Writing {file}",
    "Plex music sidecars, running line.",
    fields={"file": "text"},
)
PLEX_SIDECARS_UNDOING = Message(
    "tools.plex_sidecars.undoing",
    "Putting back what was there",
    "Plex music sidecars, running line.",
)
PLEX_SIDECARS_ASKING_PLEX = Message(
    "tools.plex_sidecars.asking_plex",
    "Reading what Plex shows",
    "Plex music sidecars, running line.",
)
PLEX_SIDECARS_DONE = Message(
    "tools.plex_sidecars.done",
    "Wrote {file} and verified it.",
    "Plex music sidecars, result.",
    fields={"file": "text"},
)
PLEX_SIDECARS_UNDONE_REPLACED = Message(
    "tools.plex_sidecars.undone_replaced",
    "The previous {file} is back. The written one is in recovery.",
    "Plex music sidecars, result.",
    fields={"file": "text"},
)
PLEX_SIDECARS_UNDONE_NEW = Message(
    "tools.plex_sidecars.undone_new",
    "{file} is out of the folder. The written one is in recovery.",
    "Plex music sidecars, result.",
    fields={"file": "text"},
)
PLEX_SIDECARS_CHECK_PLEX = Message(
    "tools.plex_sidecars.check_plex",
    "Check what Plex shows",
    "Plex music sidecars, button.",
)
PLEX_SIDECARS_CHECK_PLEX_TIP = Message(
    "tools.plex_sidecars.check_plex_tip",
    "Refresh the item in Plex first. This only reads.",
    "Plex music sidecars, tip of that button.",
)
PLEX_SIDECARS_MAKE_ARTIST = Message(
    "tools.plex_sidecars.make_artist",
    "Make the artist sidecar",
    "Plex music sidecars, button.",
)
PLEX_SIDECARS_MAKE_ALBUM = Message(
    "tools.plex_sidecars.make_album",
    "Make the album sidecar",
    "Plex music sidecars, button.",
)
PLEX_SIDECARS_PLEX_SHOWS = Message(
    "tools.plex_sidecars.plex_shows",
    "Plex shows",
    "Plex music sidecars, column.",
)
PLEX_SIDECARS_PLEX_MATCHES = Message(
    "tools.plex_sidecars.plex_matches",
    "Matches",
    "Plex music sidecars, what Plex shows for a field.",
)
PLEX_SIDECARS_PLEX_DIFFERENT = Message(
    "tools.plex_sidecars.plex_different",
    "Different: {value}",
    "Plex music sidecars, what Plex shows for a field.",
    fields={"value": "text"},
)
PLEX_SIDECARS_PLEX_MISSING = Message(
    "tools.plex_sidecars.plex_missing",
    "Not shown by Plex",
    "Plex music sidecars, what Plex shows for a field.",
)
PLEX_SIDECARS_PLEX_COUNT = Message(
    "tools.plex_sidecars.plex_count",
    "Plex shows {matched} of {n} field as written.",
    "Plex music sidecars, result of that check.",
    plural="Plex shows {matched} of {n} fields as written.",
    fields={"matched": "number", "n": "number"},
)
PLEX_SIDECARS_PLEX_NONE = Message(
    "tools.plex_sidecars.plex_none",
    "Plex gave no answer about this item. Refresh it in Plex, then check again.",
    "Plex music sidecars, result of that check.",
)
PLEX_SIDECARS_MATCHED_FIELDS = Message(
    "tools.plex_sidecars.matched_fields",
    "Matches include {names}.",
    "Sidecars, fields Plex showed as written.",
    fields={"names": "text"},
)
PLEX_SIDECARS_PLEX_NOTE = Message(
    "tools.plex_sidecars.plex_note",
    "Plex may hide IDs. A match can also come from another source.",
    "Plex music sidecars, below that result.",
)
PLEX_SIDECARS_OFF = Message(
    "tools.plex_sidecars.off",
    "Turn on Plex music sidecars",
    "Plex music sidecars, panel while the setting is off.",
)
PLEX_SIDECARS_OFF_NOTE = Message(
    "tools.plex_sidecars.off_note",
    "Sidecars are off. They are small files beside your music that Plex can "
    "read. Writing them also needs a recovery folder, because the original of a "
    "replaced file is kept there.",
    "Plex music sidecars, that panel.",
)
PLEX_SIDECARS_OFF_BUTTON = Message(
    "tools.plex_sidecars.off_button",
    "Open the setting",
    "Plex music sidecars, that panel.",
)
PLEX_SIDECARS_OFF_HELP = Message(
    "tools.plex_sidecars.off_help",
    "What is a sidecar?",
    "Plex music sidecars, that panel.",
)
PLEX_SIDECARS_CHOOSE_ONE = Message(
    "tools.plex_sidecars.choose_one",
    "Choose one track",
    "Plex music sidecars, panel without a track.",
)
PLEX_SIDECARS_CHOOSE_NOTE = Message(
    "tools.plex_sidecars.choose_note",
    "Select one track in Library. The sidecar is written for its album or its artist.",
    "Plex music sidecars, that panel.",
)
PLEX_SIDECARS_MANY_NOTE = Message(
    "tools.plex_sidecars.many_note",
    "{n} track is selected in Library. A sidecar needs exactly one, for its album or its artist.",
    "Plex music sidecars, that panel.",
    plural="{n} tracks are selected in Library. A sidecar needs exactly one, for its "
    "album or its artist.",
    fields={"n": "number"},
)
PLEX_SIDECARS_USE_FIRST = Message(
    "tools.plex_sidecars.use_first",
    "Use {track}",
    "Plex music sidecars, button: go on with the first of the selected tracks.",
    fields={"track": "text"},
)
PLEX_SIDECARS_OPEN_LIBRARY = Message(
    "tools.plex_sidecars.open_library",
    "Open Library",
    "Plex music sidecars, button.",
)

# Media servers -----------------------------------------------------------------------------------

SERVERS_NAME = Message(
    "tools.servers.name",
    "Media servers",
    "Tool name: Jellyfin, Emby, Navidrome, Kodi, JRiver and Lidarr.",
)
SERVERS_ENTRY = Message(
    "tools.servers.entry",
    "Refresh Jellyfin and Emby, clean and repair Kodi, and repair JRiver playlists",
    "Tools list, what the Media servers tool does.",
)
SERVERS_SUBTITLE = Message(
    "tools.servers.subtitle",
    "Keep your other servers in step with the library",
    "Media servers, the line below the title.",
)
SERVERS_SET_UP = Message(
    "tools.servers.set_up",
    "Set up servers",
    "Media servers, button that opens the servers' settings.",
)
SERVERS_TABS = Message(
    "tools.servers.tabs",
    "Servers",
    "Media servers, spoken name of the row of server tabs.",
)
SERVERS_TASKS = Message(
    "tools.servers.tasks",
    "Tasks",
    "Media servers, spoken name of the row of tasks of the chosen server.",
)
SERVERS_ALL = Message(
    "tools.servers.all",
    "All servers",
    "Media servers, first tab.",
)
SERVERS_ALL_TIP = Message(
    "tools.servers.all_tip",
    "What waits for each server, and one refresh for all of them.",
    "Media servers, tip of the first tab.",
)
SERVERS_KODI_TIP = Message(
    "tools.servers.kodi_tip",
    "Album covers, playlists, cached pictures and songs whose files are gone.",
    "Media servers, tip of the Kodi tab.",
)
SERVERS_JRIVER_TIP = Message(
    "tools.servers.jriver_tip",
    "The playlist places that removed copies left in JRiver.",
    "Media servers, tip of the JRiver tab.",
)
SERVERS_OVERVIEW = Message(
    "tools.servers.overview",
    "Overview",
    "Media servers, first task of the All servers tab.",
)
SERVERS_OVERVIEW_TIP = Message(
    "tools.servers.overview_tip",
    "What each server answered last and what waits for it.",
    "Media servers, tip of the Overview task.",
)
SERVERS_REFRESH = Message(
    "tools.servers.refresh",
    "Refresh after writes",
    "Media servers, task: ask the servers to read changed files again.",
)
SERVERS_REFRESH_TIP = Message(
    "tools.servers.refresh_tip",
    "Ask your servers to read the files of a write again.",
    "Media servers, tip of the task Refresh after writes.",
)
SERVERS_OPEN_ACTIVITY = Message(
    "tools.servers.open_activity",
    "Open Activity",
    "Media servers, button after a job was started there.",
)
SERVERS_NOT_STARTED = Message(
    "tools.servers.not_started",
    "The job could not start. Nothing was sent.",
    "Media servers, result of a job that did not start.",
)
SERVERS_JOB_PAUSED = Message(
    "tools.servers.job_paused",
    "The job is paused. Continue it in Activity.",
    "Media servers, result of a job that this page started. The button Open Activity follows.",
)
SERVERS_JOB_UNFINISHED = Message(
    "tools.servers.job_unfinished",
    "The job ended before it was done. Check again to see what is left.",
    "Media servers, result of a job that this page started.",
)
SERVERS_SHOW = Message(
    "tools.servers.show",
    "Show",
    "Media servers, spoken name of the filter chips.",
)
SERVERS_CHECK_AGAIN = Message(
    "tools.servers.check_again",
    "The list changed since the check. Check again.",
    "Media servers, why nothing was sent.",
)
SERVERS_SENT = Message(
    "tools.servers.sent",
    "This list was sent already. Check again to see what is left.",
    "Media servers, why nothing was sent: the job of this check was started before.",
)
SERVERS_START = Message(
    "tools.servers.start",
    "Check asks each server for an answer and shows waiting changes. The tabs open server tasks.",
    "Media servers, Overview before the first check.",
)
SERVERS_SCOPE = Message(
    "tools.servers.scope",
    "Every server that is set up",
    "Media servers, Overview: what its check covers.",
)
SERVERS_SERVER = Message(
    "tools.servers.server",
    "Server",
    "Media servers, column.",
)
SERVERS_ANSWER = Message(
    "tools.servers.answer",
    "Last answer",
    "Media servers, column: what the server answered last and when.",
)
SERVERS_WAITS = Message(
    "tools.servers.waits",
    "Refresh or waiting changes",
    "Media servers, column: the changes that were not sent to this server yet.",
)
SERVERS_HERE = Message(
    "tools.servers.here",
    "What you can do",
    "Media servers, column: the tasks for this server.",
)
SERVERS_WAITING = Message(
    "tools.servers.waiting",
    "{n} change",
    "Media servers, how many changes wait for one server.",
    plural="{n} changes",
    fields={"n": "number"},
)
SERVERS_NO_WAITING = Message(
    "tools.servers.no_waiting",
    "Nothing",
    "Media servers, no change waits for this server.",
)
SERVERS_TOLD = Message(
    "tools.servers.told",
    "Told after each write",
    "Media servers, instead of a number of waiting changes: this server gets each change at once.",
)
SERVERS_ONLY_CHECKED = Message(
    "tools.servers.only_checked",
    "Only checked, never told",
    "Media servers, Lidarr: BeatNeat reads its settings and sends it no changes.",
)
SERVERS_ANSWERED = Message(
    "tools.servers.answered",
    "Answered",
    "Media servers, the server answered and nothing was wrong.",
)
SERVERS_HAS_WAITING = Message(
    "tools.servers.has_waiting",
    "Changes were waiting",
    "Media servers, last answer: changes for this server were not sent yet.",
)
SERVERS_NO_ANSWER_YET = Message(
    "tools.servers.no_answer_yet",
    "No answer saved yet",
    "Media servers, BeatNeat has not talked to this server yet.",
)
SERVERS_NEVER = Message(
    "tools.servers.never",
    "{n} never checked",
    "Media servers, heading of the Overview, after what waits: servers that BeatNeat has not "
    "talked to yet. Stands beside: 1 could not be reached.",
    plural="{n} never checked",
    fields={"n": "number"},
)
SERVERS_DO_KODI = Message(
    "tools.servers.do_kodi",
    "Album covers, playlists, cached pictures, Clean library",
    "Media servers, the tasks of the Kodi tab.",
)
SERVERS_DO_NAVIDROME = Message(
    "tools.servers.do_navidrome",
    "Nothing to do: it reads changes with its next scan",
    "Media servers, Navidrome.",
)
SERVERS_DO_LIDARR = Message(
    "tools.servers.do_lidarr",
    "Check Lidarr in Settings: it may rewrite tags in shared folders",
    "Media servers, Lidarr.",
)
SERVERS_DO_SEND = Message(
    "tools.servers.do_send",
    "Send waiting changes in Settings",
    "Media servers, a server with waiting changes. Settings has a button of this name.",
)
SERVERS_FOUND = Message(
    "tools.servers.found",
    "{n} change waits for your servers",
    "Media servers, heading of the Overview.",
    plural="{n} changes wait for your servers",
    fields={"n": "number"},
)
SERVERS_UNFINISHED = Message(
    "tools.servers.unfinished",
    "A change isn't finished yet",
    "Media servers, heading of the Overview, and in the list what waits for a server: a change "
    "stopped halfway or still runs.",
)
SERVERS_NOTHING = Message(
    "tools.servers.nothing",
    "Nothing waits for your servers",
    "Media servers, heading of the Overview.",
)
# What a check could not answer for (0.9.9). Never beside a heading that says all is well.
SERVERS_REST = Message(
    "tools.servers.rest",
    "Nothing to change in what was checked",
    "Media servers, heading of a result: something could not be checked. Never say here that all "
    "is well.",
)
SERVERS_NOTHING_READ = Message(
    "tools.servers.nothing_read",
    "Nothing could be checked",
    "Media servers, heading of a result. The line below says why.",
)
SERVERS_OUTSIDE = Message(
    "tools.servers.outside",
    "{n} outside the shared folders",
    "Media servers, heading of a result, after what was found: albums or songs in no folder that "
    "the server shares, so they could not be checked.",
    plural="{n} outside the shared folders",
    fields={"n": "number"},
)
SERVERS_ANSWERED_NOTHING = Message(
    "tools.servers.answered_nothing",
    "Nothing waits for the servers that answered",
    "Media servers, heading of the Overview when another server gave no clear answer.",
)
SERVERS_UNCLEAR = Message(
    "tools.servers.unclear",
    "No clear answer from {names}. The list says why.",
    "Media servers, below the heading of the Overview. The field lists servers whose last answer "
    "was a problem, or that have not answered yet.",
    fields={"names": "text"},
)
SERVERS_NOT_ASKED = Message(
    "tools.servers.not_asked",
    "BeatNeat hasn't asked {names} yet.",
    "Media servers, below the heading of the Overview, beside: 1 never checked. The field lists "
    "servers.",
    fields={"names": "text"},
)
SERVERS_READ = Message(
    "tools.servers.read",
    "Read what BeatNeat saved about {n} server. Nothing was sent.",
    "Media servers, below the heading of the Overview.",
    plural="Read what BeatNeat saved about {n} servers. Nothing was sent.",
    fields={"n": "number"},
)
SERVERS_NONE = Message(
    "tools.servers.none",
    "No other media server is set up",
    "Media servers, heading of the Overview.",
)
SERVERS_NONE_NOTE = Message(
    "tools.servers.none_note",
    "Choose Set up servers to add Jellyfin, Emby, Navidrome, Kodi, JRiver or Lidarr, with the "
    "folders each one shares.",
    "Media servers, below the heading of the Overview.",
)
SERVERS_REFRESH_START = Message(
    "tools.servers.refresh_start",
    "Check reads the writes in Activity and finds the servers that share their files. Nothing is "
    "sent.",
    "Media servers, Refresh after writes before the first check.",
)
SERVERS_TOUCHED = Message(
    "tools.servers.touched",
    "media servers",
    "Media servers, what the task changes. It stands after the word Changes.",
)
SERVERS_AFTER = Message(
    "tools.servers.after",
    "Refresh after",
    "Media servers, caption of the cards Recent writes, One write and A folder.",
)
SERVERS_RECENT = Message(
    "tools.servers.recent",
    "Recent writes",
    "Media servers, card.",
)
SERVERS_RECENT_NOTE = Message(
    "tools.servers.recent_note",
    "Everything of the past seven days",
    "Media servers, below the card Recent writes.",
)
SERVERS_ONE = Message(
    "tools.servers.one",
    "One write",
    "Media servers, card.",
)
SERVERS_ONE_NOTE = Message(
    "tools.servers.one_note",
    "The receipt you name below",
    "Media servers, below the card One write.",
)
SERVERS_FOLDER = Message(
    "tools.servers.folder",
    "A folder",
    "Media servers, card.",
)
SERVERS_FOLDER_NOTE = Message(
    "tools.servers.folder_note",
    "The recent writes in the folder you name below",
    "Media servers, below the card A folder.",
)
SERVERS_WHICH = Message(
    "tools.servers.which",
    "Receipt or folder",
    "Media servers, caption of the field for One write or A folder.",
)
SERVERS_WHICH_HINT = Message(
    "tools.servers.which_hint",
    "Only for One write or A folder",
    "Media servers, in the empty field.",
)
SERVERS_WHICH_TIP = Message(
    "tools.servers.which_tip",
    "For One write, paste its receipt ID from Activity. For A folder, choose the folder.",
    "Media servers, tip of the field.",
)
SERVERS_ID_NEEDED = Message(
    "tools.servers.id_needed",
    "Enter the exact receipt ID from Activity.",
    "Media servers, why the check of One write did not start.",
)
SERVERS_FOLDER_NEEDED = Message(
    "tools.servers.folder_needed",
    "Choose the folder first.",
    "Media servers and Kodi, why the check of a folder did not start.",
)
SERVERS_CAN = Message(
    "tools.servers.can",
    "Can be sent",
    "Media servers, filter chip with a count.",
)
SERVERS_CANNOT = Message(
    "tools.servers.cannot",
    "In no server's folders",
    "Media servers, filter chip with a count: writes outside every shared folder.",
)
SERVERS_WRITE = Message(
    "tools.servers.write",
    "Write",
    "Media servers, column: a finished change of files, by its name in Activity.",
)
SERVERS_CHANGES = Message(
    "tools.servers.changes",
    "Files",
    "Media servers, column: how many files the write changed.",
)
SERVERS_SERVERS = Message(
    "tools.servers.servers",
    "Goes to",
    "Media servers, column: the servers that share the files.",
)
SERVERS_THIS_WRITE = Message(
    "tools.servers.this_write",
    "The write you named",
    "Media servers, the write whose receipt ID was entered.",
)
SERVERS_WRITES = Message(
    "tools.servers.writes",
    "{n} write can be sent",
    "Media servers, heading of the result.",
    plural="{n} writes can be sent",
    fields={"n": "number"},
)
SERVERS_WRITES_NONE = Message(
    "tools.servers.writes_none",
    "No write is in a folder your servers share",
    "Media servers, heading of the result.",
)
SERVERS_WRITES_ELSEWHERE = Message(
    "tools.servers.writes_elsewhere",
    "No recent write changed a file in this folder",
    "Media servers, Refresh servers for one folder, heading of the result.",
)
SERVERS_WRITES_READ = Message(
    "tools.servers.writes_read",
    "Read {n} write and your servers' folders. Nothing was sent.",
    "Media servers, below the heading of the result.",
    plural="Read {n} writes and your servers' folders. Nothing was sent.",
    fields={"n": "number"},
)
SERVERS_WRITES_LIMIT = Message(
    "tools.servers.writes_limit",
    "Only the newest {n} write is read.",
    "Media servers, after the line that says how many writes were read. There may be more of them.",
    plural="Only the newest {n} writes are read.",
    fields={"n": "number"},
)
SERVERS_NO_WRITES = Message(
    "tools.servers.no_writes",
    "No writes in the past seven days",
    "Refresh after writes, heading when Activity has no recent write.",
)
SERVERS_NO_WRITES_NOTE = Message(
    "tools.servers.no_writes_note",
    "For an older one, choose One write and paste its receipt ID from Activity.",
    "Media servers, below the heading of the result.",
)
SERVERS_WHY = Message(
    "tools.servers.why",
    "{count} of the {n} changed file is in a folder your servers share.",
    "Media servers, why a write is listed.",
    plural="{count} of the {n} changed files are in folders your servers share.",
    fields={"count": "number", "n": "number"},
)
SERVERS_WHY_NOT = Message(
    "tools.servers.why_not",
    "None of the changed files is in a folder that a server shares. Set up servers has the "
    "folders.",
    "Media servers, why a write can't be sent.",
)
SERVERS_RECEIPT = Message(
    "tools.servers.receipt",
    "Receipt ID",
    "Media servers, name of a value under the technical details.",
)
SERVERS_APPLY = Message(
    "tools.servers.apply",
    "Refresh servers after {n} write",
    "Media servers, button. It sends the requests at once: a refresh changes no data.",
    plural="Refresh servers after {n} writes",
    fields={"n": "number"},
)
SERVERS_DONE = Message(
    "tools.servers.done",
    "Asked your servers to refresh after {n} write. Your music files stay as they are.",
    "Media servers, result.",
    plural="Asked your servers to refresh after {n} writes. Your music files stay as they are.",
    fields={"n": "number"},
)
SERVERS_DONE_WAITS = Message(
    "tools.servers.done_waits",
    "Changes for {servers} wait for their own preview: choose Send waiting changes in Settings.",
    "Media servers, result. The field lists JRiver, Kodi or both.",
    fields={"servers": "text"},
)
SERVERS_DONE_NONE = Message(
    "tools.servers.done_none",
    "None of these writes has a change left to refresh.",
    "Media servers, result.",
)
SERVERS_LEFT = Message(
    "tools.servers.left",
    "{n} write is left out: its files or its servers changed since the check.",
    "Media servers, Refresh after writes: writes that were not sent.",
    plural="{n} writes are left out: their files or their servers changed since the check.",
    fields={"n": "number"},
)
SERVERS_CANCELLED = Message(
    "tools.servers.cancelled",
    "The request was cancelled in Activity.",
    "Media servers, Refresh after writes, result.",
)
SERVERS_NO_UNDO = Message(
    "tools.servers.no_undo",
    "There is nothing to undo: a refresh changes no data.",
    "Media servers and Kodi, why a refresh has no Undo.",
)
SERVERS_PROBLEM = Message(
    "tools.servers.problem",
    "{server}: {answer}.",
    "Media servers, a server that did not take the request, and what it answered.",
    fields={"server": "text", "answer": "text"},
)

# Kodi --------------------------------------------------------------------------------------------

KODI_DEVICE = Message(
    "tools.servers.kodi_device",
    "Kodi device",
    "Kodi, caption of the choice and column.",
)
KODI_DEVICE_HINT = Message(
    "tools.servers.kodi_device_hint",
    "Its name in Settings",
    "Kodi, in the empty device field.",
)
KODI_DEVICE_TIP = Message(
    "tools.servers.kodi_device_tip",
    "The Kodi to check. Enter Kodi for a device without a name.",
    "Kodi, tip of the device field.",
)
KODI_DEVICE_CHOICE_TIP = Message(
    "tools.servers.kodi_device_choice_tip",
    "The Kodi to check, as Settings names it.",
    "Kodi, tip of the choice of devices.",
)
KODI_EVERY = Message(
    "tools.servers.kodi_every",
    "Every Kodi device",
    "Kodi, first choice of the devices.",
)
KODI_DEVICE_FIRST = Message(
    "tools.servers.kodi_device_first",
    "Name the Kodi device first. Set up servers lists your devices.",
    "Kodi, why the check did not start.",
)
KODI_NO_ANSWER = Message(
    "tools.servers.kodi_no_answer",
    "{reason} Check that Kodi is running and allows remote control.",
    "Kodi, a check that failed. The reason is a sentence from the connection.",
    fields={"reason": "text"},
)
KODI_PASSWORD = Message(
    "tools.servers.kodi_password",
    "{reason} Check the user name and the password of this Kodi in Settings.",
    "Kodi, a check that failed because Kodi refused the password. The reason is a sentence from "
    "the connection.",
    fields={"reason": "text"},
)
KODI_COVERS = Message(
    "tools.servers.kodi_covers",
    "Album covers",
    "Kodi, task.",
)
KODI_COVERS_TIP = Message(
    "tools.servers.kodi_covers_tip",
    "Save each album's picture as the cover file in its folder.",
    "Kodi, tip of the task Album covers.",
)
KODI_PLAYLISTS = Message(
    "tools.servers.kodi_playlists",
    "Playlists",
    "Kodi, task.",
)
KODI_PLAYLISTS_TIP = Message(
    "tools.servers.kodi_playlists_tip",
    "Repair the entries that point to a file that moved.",
    "Kodi, tip of the task Playlists.",
)
KODI_PICTURES = Message(
    "tools.servers.kodi_pictures",
    "Cached pictures",
    "Kodi, task: the copies of pictures that Kodi keeps.",
)
KODI_PICTURES_TIP = Message(
    "tools.servers.kodi_pictures_tip",
    "Have Kodi read a folder's replaced covers again.",
    "Kodi, tip of the task Cached pictures.",
)
KODI_CLEAN = Message(
    "tools.servers.kodi_clean",
    "Clean library",
    "Kodi, task: Kodi forgets the songs whose files are gone.",
)
KODI_CLEAN_TIP = Message(
    "tools.servers.kodi_clean_tip",
    "Remove the songs whose files are gone from Kodi. There is no Undo.",
    "Kodi, tip of the task Clean library.",
)
KODI_CLEAN_BAND = Message(
    "tools.servers.kodi_clean_band",
    "Clean is library-wide and has no Undo. Kodi removes every song whose file it can't find when "
    "Clean runs, and can't put them back: also songs beyond the ones listed here, and every song "
    "on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed "
    "songs only.",
    "Kodi, warning that is always in view on Clean library.",
)
KODI_CLEAN_START = Message(
    "tools.servers.kodi_clean_start",
    "Check looks for missing files and possible renames. Nothing is removed.",
    "Kodi, Clean library before the first check.",
)
KODI_SONG = Message(
    "tools.servers.kodi_song",
    "Song Kodi still lists",
    "Kodi, Clean library, column.",
)
KODI_SONG_FOLDER = Message(
    "tools.servers.kodi_song_folder",
    "Folder that had it",
    "Kodi, Clean library, column.",
)
KODI_HISTORY = Message(
    "tools.servers.kodi_history",
    "Plays and rating",
    "Kodi, Clean library, the field of the confirmation: what goes with a removed song.",
)
KODI_PLAYS = Message(
    "tools.servers.kodi_plays",
    "{n} play",
    "Kodi, Clean library, how often the song was played.",
    plural="{n} plays",
    fields={"n": "number"},
)
KODI_STARS = Message(
    "tools.servers.kodi_stars",
    "{n} star",
    "Kodi, Clean library, the song's rating.",
    plural="{n} stars",
    fields={"n": "number"},
)
KODI_NO_HISTORY = Message(
    "tools.servers.kodi_no_history",
    "No rating or plays",
    "Kodi, Clean library.",
)
KODI_LAST_PLAYED = Message(
    "tools.servers.kodi_last_played",
    "Last played",
    "Kodi, Clean library, name of a value in the detail pane.",
)
KODI_WHY_GONE = Message(
    "tools.servers.kodi_why_gone",
    "Kodi can't find this file any more, so Clean removes the song from Kodi's library.",
    "Kodi, Clean library, why a song is listed.",
)
KODI_GONE = Message(
    "tools.servers.kodi_gone",
    "{n} song whose file is gone",
    "Kodi, Clean library, heading of the result.",
    plural="{n} songs whose files are gone",
    fields={"n": "number"},
)
KODI_GONE_NONE = Message(
    "tools.servers.kodi_gone_none",
    "Nothing to clean",
    "Kodi, Clean library, heading of the result.",
)
KODI_CLEAN_READ = Message(
    "tools.servers.kodi_clean_read",
    "Read the library of {device}. Nothing was removed.",
    "Kodi, Clean library, below the heading of the result.",
    fields={"device": "text"},
)
KODI_CLEAN_HOW = Message(
    "tools.servers.kodi_clean_how",
    "Nothing is ticked for you, because there is no Undo. Clean takes all these songs or none.",
    "Kodi, Clean library, below the heading of the result, after the line that says what was read.",
)
KODI_CLEAN_REFUSED = Message(
    "tools.servers.kodi_clean_refused",
    "Clean can't run now",
    "Kodi, Clean library, heading of the result. The reasons follow below.",
)
SERVERS_HELP_OVERVIEW = Message(
    "tools.servers.help_overview",
    "In Media servers, Overview shows the connection check and the latest refresh separately "
    "for Jellyfin and Emby. Refresh after writes names the servers it asks now. Changes for "
    "JRiver and Kodi wait for a separate preview in Settings.",
    "Desktop Help, Media servers overview and refresh destinations.",
)
KODI_HELP_SCAN = Message(
    "tools.servers.kodi_help_scan",
    "A scan is never asked for while Kodi is scanning: Kodi would stop its own scan. BeatNeat "
    "waits before asking. It reports a finished folder scan only when it sees Kodi scan and "
    "return to idle.",
    "Desktop Help, Kodi folder scan confirmation.",
)
KODI_HELP_RENAMES = Message(
    "tools.servers.kodi_help_renames",
    "If the history used for playlist repair or a similar name in the same folder suggests a "
    "rename, Clean stays off. Review the possible new paths, use {update} in Kodi "
    "and check again to protect ratings and plays.",
    "Desktop Help, Kodi Clean and possible renames. The update field names the Kodi action.",
    fields={"update": "text"},
)
KODI_HELP_UPDATE = Message(
    "tools.servers.kodi_help_update",
    "Update library",
    "Desktop Help, the name of the command in Kodi.",
)
KODI_SCAN_FIRST = Message(
    "tools.servers.kodi_scan_first",
    "Possible renames: {n}. Missing files without a match: {gone}. Let Kodi scan first, then "
    "check again to protect ratings and plays.",
    "Clean stays off while these old names have possible matches.",
    fields={"n": "number", "gone": "number"},
)
KODI_POSSIBLE_MOVE = Message(
    "tools.servers.kodi_possible_move",
    "This song may have a new name. Use Update library in Kodi before you check again.",
    "Why Clean cannot remove this song.",
)
KODI_NEW_PATH = Message(
    "tools.servers.kodi_new_path",
    "Possible new path",
    "A file that may be the song Kodi still lists.",
)
KODI_CLEAN_APPLY = Message(
    "tools.servers.kodi_clean_apply",
    "Remove {n} song from Kodi…",
    "Kodi, red button that asks for the confirmation.",
    plural="Remove {n} songs from Kodi…",
    fields={"n": "number"},
)
KODI_CLEAN_ALL = Message(
    "tools.servers.kodi_clean_all",
    "Clean can't leave a song out: Kodi removes every song whose file is gone. Tick them all, or "
    "don't run it.",
    "Kodi, Clean library, why the button is off while only some songs are ticked.",
)
KODI_FOLDERS_GONE = Message(
    "tools.servers.kodi_folders_gone",
    "No files found at Kodi's paths in {n} folder. Check the folder and its drive.",
    "Kodi, Clean library: a warning above the result and in the confirmation. The folders follow.",
    plural="No files found at Kodi's paths in {n} folders. Check the folders and their drives.",
    fields={"n": "number"},
)
KODI_FOLDER_SONGS = Message(
    "tools.servers.kodi_folder_songs",
    "{folder}: {n} song",
    "Kodi, Clean library, one folder without a song on disk, below that warning.",
    plural="{folder}: {n} songs",
    fields={"folder": "text", "n": "number"},
)
KODI_FOLDERS_MORE = Message(
    "tools.servers.kodi_folders_more",
    "and {n} more folder",
    "Kodi, Clean library, last line of the list of folders without a song on disk.",
    plural="and {n} more folders",
    fields={"n": "number"},
)
KODI_FOLDERS_SMALLER = Message(
    "tools.servers.kodi_folders_smaller",
    "and {n} smaller folder ({songs})",
    "Kodi, Clean library, below the folders without a song on disk: how many more there are with "
    "only a few songs each. The second field is a number of songs.",
    plural="and {n} smaller folders ({songs})",
    fields={"n": "number", "songs": "text"},
)
KODI_FOLDERS_SMALL = Message(
    "tools.servers.kodi_folders_small",
    "No files found at Kodi's paths in {n} small folder ({songs}). Check the folder and its drive.",
    "Kodi, Clean library: a warning above the result and in the confirmation, when only folders "
    "with a few songs each are gone. The second field is a number of songs.",
    plural="No files found at Kodi's paths in {n} small folders ({songs}). Check the folders "
    "and their drives.",
    fields={"n": "number", "songs": "text"},
)
KODI_SONG_COUNT = Message(
    "tools.servers.kodi_song_count",
    "{n} song",
    "Kodi, Clean library, in brackets: how many songs some folders had.",
    plural="{n} songs",
    fields={"n": "number"},
)
KODI_FOLDERS_LIST = Message(
    "tools.servers.kodi_folders_list",
    "Folders without a song on disk",
    "Kodi, confirmation of Clean, name of the list that a link in the warning opens.",
)
KODI_FOLDERS_SHOW = Message(
    "tools.servers.kodi_folders_show",
    "Show the smaller folders",
    "Kodi, Clean library, button below the warning. It adds these folders to the warning.",
)
KODI_DRIVE_OFF = Message(
    "tools.servers.kodi_drive_off",
    "Is a drive off? Then connect it and check again: Kodi can't put these songs back.",
    "Kodi, Clean library, below the folders without a song on disk.",
)
KODI_FOLDER_DELETED = Message(
    "tools.servers.kodi_folder_deleted",
    "This folder was really deleted",
    "Kodi, Clean library, check box below one folder without a song on disk. The red button waits "
    "for it.",
)
KODI_FOLDERS_DELETED = Message(
    "tools.servers.kodi_folders_deleted",
    "These folders were really deleted",
    "Kodi, Clean library, check box below several folders without a song on disk. The red button "
    "waits for it.",
)
KODI_DELETED_FIRST = Message(
    "tools.servers.kodi_deleted_first",
    "Whole folders are gone. Tick above the list that they were really deleted, or connect their "
    "drive and check again.",
    "Kodi, Clean library, why the red button is off.",
)
KODI_CLEAN_SUMMARY = Message(
    "tools.servers.kodi_clean_summary",
    "Kodi removes {n} song from {device}, with its rating and plays. It also removes songs beyond "
    "this one if their files are gone by then, and every song on a share that Kodi can't reach "
    "then. BeatNeat saves the rating and plays of the listed song only.",
    "Kodi, first sentences of the confirmation of Clean.",
    plural=(
        "Kodi removes {n} songs from {device}, with their ratings and plays. It also removes "
        "songs beyond these if their files are gone by then, and every song on a share that "
        "Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only."
    ),
    fields={"n": "number", "device": "text"},
)
KODI_CLEAN_STEP = Message(
    "tools.servers.kodi_clean_step",
    "Ask Kodi to clean its whole library: every song whose file it can't find then, also songs "
    "that aren't listed here.",
    "Kodi, confirmation of Clean, second step of how it is done.",
)
KODI_CLEAN_NO_UNDO = Message(
    "tools.servers.kodi_clean_no_undo",
    "There is no Undo: Kodi can't put removed songs back.",
    "Kodi, confirmation of Clean, in bold.",
)
KODI_CLEAN_TICK = Message(
    "tools.servers.kodi_clean_tick",
    "I understand that Kodi's Clean has no Undo",
    "Kodi, check box that must be ticked before the red button works.",
)
KODI_CLEAN_STARTED = Message(
    "tools.servers.kodi_clean_started",
    "Kodi's Clean started. Activity shows its progress, with Pause and Cancel.",
    "Kodi, result.",
)
KODI_CLEAN_DONE = Message(
    "tools.servers.kodi_clean_done",
    "Kodi removed {n} song.",
    "Kodi, Clean library, result of the job.",
    plural="Kodi removed {n} songs.",
    fields={"n": "number"},
)
KODI_PICTURES_START = Message(
    "tools.servers.kodi_pictures_start",
    "Check lists the pictures Kodi keeps for one folder. Use this after you replaced a cover: "
    "Kodi then reads the file again.",
    "Kodi, Cached pictures before the first check.",
)
KODI_FOLDER = Message(
    "tools.servers.kodi_folder",
    "Folder",
    "Kodi, Cached pictures, caption of the folder field.",
)
KODI_FOLDER_HINT = Message(
    "tools.servers.kodi_folder_hint",
    "The album folder with the new cover",
    "Kodi, Cached pictures, in the empty folder field.",
)
KODI_FOLDER_TIP = Message(
    "tools.servers.kodi_folder_tip",
    "The folder on this computer whose cover you replaced.",
    "Kodi, Cached pictures, tip of the folder field.",
)
KODI_FILE = Message(
    "tools.servers.kodi_file",
    "File",
    "Kodi, Cached pictures, column.",
)
KODI_PICTURES_CHANGE = Message(
    "tools.servers.kodi_pictures_change",
    "What changes",
    "Kodi and JRiver, column.",
)
KODI_DROPS = Message(
    "tools.servers.kodi_drops",
    "Kodi forgets {n} picture",
    "Kodi, Cached pictures, what changes.",
    plural="Kodi forgets {n} pictures",
    fields={"n": "number"},
)
KODI_PICTURES_FOUND = Message(
    "tools.servers.kodi_pictures_found",
    "Kodi keeps pictures of {n} file",
    "Kodi, Cached pictures, heading of the result.",
    plural="Kodi keeps pictures of {n} files",
    fields={"n": "number"},
)
KODI_PICTURES_NONE = Message(
    "tools.servers.kodi_pictures_none",
    "Kodi keeps no picture of this folder",
    "Kodi, Cached pictures, heading of the result.",
)
KODI_PICTURES_REST = Message(
    "tools.servers.kodi_pictures_rest",
    "The Kodi devices that answered keep no picture of this folder",
    "Kodi, Cached pictures, heading of the result when another device didn't answer.",
)
KODI_PICTURES_SILENT = Message(
    "tools.servers.kodi_pictures_silent",
    "The pictures of {device} aren't listed: {reason}",
    "Kodi, Cached pictures, below the heading of the result, for each device that didn't answer. "
    "The reason is a sentence from the connection.",
    fields={"device": "text", "reason": "text"},
)
KODI_PICTURES_LIMIT = Message(
    "tools.servers.kodi_pictures_limit",
    "Only the first {n} song of the folder was looked at.",
    "Kodi, Cached pictures, below the heading of the result: the folder has more songs.",
    plural="Only the first {n} songs of the folder were looked at.",
    fields={"n": "number"},
)
KODI_PICTURES_FOLDER = Message(
    "tools.servers.kodi_pictures_folder",
    "The folder can't be read here, so its own pictures were not looked for.",
    "Kodi, Cached pictures, below the heading of the result.",
)
KODI_PICTURES_HOW = Message(
    "tools.servers.kodi_pictures_how",
    "The refresh takes all these files or none.",
    "Kodi, Cached pictures, below the heading of the result.",
)
KODI_PICTURES_NEW = Message(
    "tools.servers.kodi_pictures_new",
    "This is for a replaced cover. Kodi shows a new cover after it scans the folder.",
    "Kodi, Cached pictures, below the heading of the result.",
)
KODI_WHY_PICTURE = Message(
    "tools.servers.kodi_why_picture",
    "Kodi keeps its own copy of this picture. Once it forgets the copy, it reads the file again.",
    "Kodi, Cached pictures, why a file is listed.",
)
# The title and the button of the confirmation, which came in 0.9.9. The note stays as it was: with
# another one the finished translations would count as stale.
KODI_PICTURES_APPLY = Message(
    "tools.servers.kodi_pictures_apply",
    "Refresh pictures of {n} file",
    "Kodi, Cached pictures, button. It runs at once: Kodi reads the files again.",
    plural="Refresh pictures of {n} files",
    fields={"n": "number"},
)
KODI_PICTURES_ASK = Message(
    "tools.servers.kodi_pictures_ask",
    "Refresh pictures of {n} file\u2026",
    "Kodi, Cached pictures, button that asks for the confirmation.",
    plural="Refresh pictures of {n} files\u2026",
    fields={"n": "number"},
)
KODI_PICTURES_SUMMARY = Message(
    "tools.servers.kodi_pictures_summary",
    "Kodi forgets the pictures it keeps of {n} file on {device}. It reads the file again the next "
    "time it shows it.",
    "Kodi, Cached pictures, first sentences of the confirmation. The field device has one or more "
    "Kodi devices.",
    plural=(
        "Kodi forgets the pictures it keeps of {n} files on {device}. It reads the files again "
        "the next time it shows them."
    ),
    fields={"n": "number", "device": "text"},
)
KODI_PICTURES_NO_UNDO = Message(
    "tools.servers.kodi_pictures_no_undo",
    "There is no Undo: Kodi can't put a forgotten picture back.",
    "Kodi, confirmation of Cached pictures, in bold.",
)
KODI_PICTURES_DONE = Message(
    "tools.servers.kodi_pictures_done",
    "Kodi forgot {n} picture. It reads the file again the next time it shows it.",
    "Kodi, Cached pictures, result of the job.",
    plural="Kodi forgot {n} pictures. It reads the files again the next time it shows them.",
    fields={"n": "number"},
)
KODI_PICTURES_ALL = Message(
    "tools.servers.kodi_pictures_all",
    "The refresh takes every file of the check. Tick them all.",
    "Kodi, Cached pictures, why the button is off while only some files are ticked.",
)
KODI_PICTURES_STARTED = Message(
    "tools.servers.kodi_pictures_started",
    "The refresh started. Activity shows its progress, with Pause and Cancel.",
    "Kodi, Cached pictures, result.",
)
KODI_COVERS_START = Message(
    "tools.servers.kodi_covers_start",
    "Check compares each album's saved picture with the cover file in its folder. Nothing is "
    "written. For artist.jpg, choose Artist images > Kodi artist picture.",
    "Kodi, Album covers before the first check.",
)
KODI_FOLDERS = Message(
    "tools.servers.kodi_folders",
    "album folders",
    "Kodi, Album covers, what the task changes. It stands after the word Changes.",
)
KODI_ALBUM = Message(
    "tools.servers.kodi_album",
    "Album",
    "Kodi, Album covers, column.",
)
KODI_COVER_FILE = Message(
    "tools.servers.kodi_cover_file",
    "Cover file",
    "Kodi, Album covers, column and name of a value.",
)
KODI_COVERS_NEW = Message(
    "tools.servers.kodi_covers_new",
    "New",
    "Kodi, Album covers, filter chip with a count: folders without a cover file.",
)
KODI_COVERS_REPLACE = Message(
    "tools.servers.kodi_covers_replace",
    "To replace",
    "Kodi, Album covers, filter chip with a count: folders with another picture.",
)
KODI_COVERS_RIGHT = Message(
    "tools.servers.kodi_covers_right",
    "Already right",
    "Kodi, Album covers, filter chip with a count and what changes.",
)
KODI_COVERS_HELD = Message(
    "tools.servers.kodi_covers_held",
    "Can't be saved",
    "Kodi, Album covers, filter chip with a count and why a cover is left out.",
)
KODI_COVERS_HELD_TIP = Message(
    "tools.servers.kodi_covers_held_tip",
    "Select a row to see why.",
    "Kodi, tip of the filter chips Can't be saved and Can't be repaired.",
)
KODI_COVERS_CHIPS_TIP = Message(
    "tools.servers.kodi_covers_chips_tip",
    "New covers are saved together. Replace the others one at a time. Select a row to see why.",
    "Kodi, Album covers, tip of the filter chips.",
)
KODI_SAVES = Message(
    "tools.servers.kodi_saves",
    "Saves a new cover",
    "Kodi, Album covers, what changes.",
)
KODI_REPLACES = Message(
    "tools.servers.kodi_replaces",
    "Replaces the picture there",
    "Kodi, Album covers, what changes.",
)
KODI_COVERS_FOUND = Message(
    "tools.servers.kodi_covers_found",
    "{n} cover can be saved",
    "Kodi, Album covers, heading of the result.",
    plural="{n} covers can be saved",
    fields={"n": "number"},
)
KODI_COVERS_NONE = Message(
    "tools.servers.kodi_covers_none",
    "No cover to save",
    "Kodi, Album covers, heading of the result.",
)
KODI_COVERS_UNREAD = Message(
    "tools.servers.kodi_covers_unread",
    "{n} album folder could not be checked. Its row says why.",
    "Kodi, Album covers, below the heading of the result.",
    plural="{n} album folders could not be checked. Their rows say why.",
    fields={"n": "number"},
)
KODI_COVERS_OUTSIDE = Message(
    "tools.servers.kodi_covers_outside",
    "{n} more album with a saved picture is in no folder that {device} shares.",
    "Kodi, Album covers, below the heading of the result: this album was not checked.",
    plural="{n} more albums with a saved picture are in no folder that {device} shares.",
    fields={"n": "number", "device": "text"},
)
KODI_COVERS_READ = Message(
    "tools.servers.kodi_covers_read",
    "Read {n} album folder of {device}. Nothing was written.",
    "Kodi, Album covers, below the heading of the result.",
    plural="Read {n} album folders of {device}. Nothing was written.",
    fields={"n": "number", "device": "text"},
)
KODI_WHY_NEW = Message(
    "tools.servers.kodi_why_new",
    "This folder has no cover file that Kodi shows. The album's saved picture becomes its cover.",
    "Kodi, Album covers, why a folder is listed.",
)
KODI_WHY_REPLACE = Message(
    "tools.servers.kodi_why_replace",
    "This folder has another picture. The confirmation shows both before you replace it.",
    "Kodi, Album covers, why a folder is listed.",
)
KODI_WHY_RIGHT = Message(
    "tools.servers.kodi_why_right",
    "The cover file already is the album's saved picture.",
    "Kodi, Album covers, why nothing changes.",
)
KODI_PICTURE_FROM = Message(
    "tools.servers.kodi_picture_from",
    "Picture saved with",
    "Kodi, Album covers, name of a value: the song whose approval has the picture.",
)
KODI_LEFT_THERE = Message(
    "tools.servers.kodi_left_there",
    "Stays as it is",
    "Kodi, Album covers, name of a value: other pictures in the folder.",
)
KODI_COVERS_NO_FILE = Message(
    "tools.servers.kodi_covers_no_file",
    "No {file}",
    "Kodi, Album covers, confirmation, under Now: a file name that the folder doesn't have yet.",
    fields={"file": "text"},
)
KODI_COVERS_APPLY = Message(
    "tools.servers.kodi_covers_apply",
    "Save {n} cover…",
    "Kodi, Album covers, button that asks for the confirmation.",
    plural="Save {n} covers…",
    fields={"n": "number"},
)
KODI_COVERS_SAVED = Message(
    "tools.servers.kodi_covers_saved",
    "Saved and verified {n} cover.",
    "Kodi, Album covers, result.",
    plural="Saved and verified {n} covers.",
    fields={"n": "number"},
)
KODI_COVERS_PART = Message(
    "tools.servers.kodi_covers_part",
    "Saved and verified {done} of {n} cover.",
    "Kodi, Album covers, result of a save that ended early.",
    plural="Saved and verified {done} of {n} covers.",
    fields={"done": "number", "n": "number"},
)
KODI_COVERS_LEFT_OUT = Message(
    "tools.servers.kodi_covers_left_out",
    "{n} cover is left out, because its folder changed since the check: {names}.",
    "Kodi, Album covers, first line of the confirmation. The field lists album names.",
    plural="{n} covers are left out, because their folders changed since the check: {names}.",
    fields={"n": "number", "names": "text"},
)
KODI_COVERS_ALL_CHANGED = Message(
    "tools.servers.kodi_covers_all_changed",
    "Every folder you ticked changed since the check. Check again.",
    "Kodi, Album covers, why nothing was saved.",
)
KODI_COVERS_SCAN = Message(
    "tools.servers.kodi_covers_scan",
    "Kodi shows new covers after it scans their folders: choose More, then Scan saved folders in "
    "Kodi.",
    "Kodi, Album covers, after the result.",
)
KODI_COVERS_CACHED = Message(
    "tools.servers.kodi_covers_cached",
    "Kodi still shows its own copy of the old one: refresh the folder in Cached pictures.",
    "Kodi, Album covers, after the result of a replacement.",
)
KODI_COVERS_UNKNOWN = Message(
    "tools.servers.kodi_covers_unknown",
    "It is not known whether the cover was saved. Check Activity before you try again.",
    "Kodi, Album covers, the answer of a save got lost.",
)
KODI_COVERS_UNDONE = Message(
    "tools.servers.kodi_covers_undone",
    "After that, refresh the folder in Cached pictures. Kodi shows the songs' own pictures again "
    "after it scans the folder.",
    "Kodi, Album covers, step of the confirmation that takes a cover back.",
)
KODI_COVERS_FULL = Message(
    "tools.servers.kodi_covers_full",
    "Tools > Media servers > Kodi > Album covers has the full check.",
    "Settings, Kodi, after the short check of saved covers. Use the names of the menu, the tool, "
    "the tab and the task.",
)
KODI_PLAYLISTS_FULL = Message(
    "tools.servers.kodi_playlists_full",
    "Tools > Media servers > Kodi > Playlists has the full check.",
    "Settings, Kodi, after the short check of saved playlists. Use the names of the menu, the "
    "tool, the tab and the task.",
)
KODI_COVERS_IN_ACTIVITY = Message(
    "tools.servers.kodi_covers_in_activity",
    "Choose the saved covers in Activity to undo them.",
    "Kodi, Album covers, why Undo did not start here.",
)
KODI_SCAN = Message(
    "tools.servers.kodi_scan",
    "Scan saved folders in Kodi…",
    "Kodi, Album covers, entry of the More menu.",
)
KODI_SCAN_TIP = Message(
    "tools.servers.kodi_scan_tip",
    "Ask Kodi to scan the folders with new covers from the last save on this device.",
    "Kodi, Album covers, tip of the menu entry.",
)
KODI_SCAN_PLAN = Message(
    "tools.servers.kodi_scan_plan",
    "Checking the saved folders",
    "Kodi, Album covers, progress line.",
)
KODI_SCAN_STARTED = Message(
    "tools.servers.kodi_scan_started",
    "Scan requested. Waiting for Kodi. See Activity for progress, Pause and Cancel.",
    "Kodi, Album covers, result.",
)
KODI_SCAN_WAIT = Message(
    "tools.servers.kodi_scan_wait",
    "Waiting for Kodi to scan {n} folder",
    "Kodi, progress while submitting a scan.",
    plural="Waiting for Kodi to scan {n} folders",
    fields={"n": "number"},
)
KODI_SCANNING_FOLDER = Message(
    "tools.servers.kodi_scanning_folder",
    "Kodi is scanning folder {at} of {total}",
    "Progress after Kodi confirmed that the scan started.",
    fields={"at": "number", "total": "number"},
)
KODI_SCAN_FINISHED = Message(
    "tools.servers.kodi_scan_finished",
    "Kodi finished scanning {n} folder.",
    "Kodi reported scanning and then stopped scanning.",
    plural="Kodi finished scanning {n} folders.",
    fields={"n": "number"},
)
KODI_SCAN_UNCONFIRMED = Message(
    "tools.servers.kodi_scan_unconfirmed",
    "Scan requested. BeatNeat could not confirm that Kodi finished. Check the folders in Kodi.",
    "The scan request was sent, but its end was not observed.",
)
KODI_SCAN_NOT_STARTED = Message(
    "tools.servers.kodi_scan_not_started",
    "The scan could not start. The covers stay in their folders.",
    "Kodi, Album covers, result.",
)
KODI_PLAYLISTS_START = Message(
    "tools.servers.kodi_playlists_start",
    "Check reads the saved playlists of one Kodi and finds entries that point to a file that "
    "moved. Nothing is written.",
    "Kodi, Playlists before the first check.",
)
KODI_PLAYLISTS_TOUCHED = Message(
    "tools.servers.kodi_playlists_touched",
    "Kodi's playlists",
    "Kodi, Playlists, what the task changes. It stands after the word Changes.",
)
KODI_PLAYLIST = Message(
    "tools.servers.kodi_playlist",
    "Playlist",
    "Kodi and JRiver, column.",
)
KODI_LINE = Message(
    "tools.servers.kodi_line",
    "Line",
    "Kodi, Playlists, column: the line in the playlist file.",
)
KODI_ENTRY = Message(
    "tools.servers.kodi_entry",
    "Entry now and after",
    "Kodi, Playlists, column.",
)
KODI_TO_REPAIR = Message(
    "tools.servers.kodi_to_repair",
    "To repair",
    "Kodi, Playlists, filter chip with a count.",
)
KODI_CANT_REPAIR = Message(
    "tools.servers.kodi_cant_repair",
    "Can't be repaired",
    "Kodi, Playlists, filter chip with a count and why an entry is left out.",
)
KODI_ENTRIES = Message(
    "tools.servers.kodi_entries",
    "{n} entry points to a file that moved",
    "Kodi, Playlists, heading of the result.",
    plural="{n} entries point to files that moved",
    fields={"n": "number"},
)
KODI_ENTRIES_NONE = Message(
    "tools.servers.kodi_entries_none",
    "No entry to repair",
    "Kodi, Playlists, heading of the result.",
)
KODI_LISTS_UNREAD = Message(
    "tools.servers.kodi_lists_unread",
    "{n} playlist was not checked: {names}.",
    "Kodi, Playlists, below the heading of the result. The field lists the first playlists.",
    plural="{n} playlists were not checked: {names}.",
    fields={"n": "number", "names": "text"},
)
KODI_PROBLEMS_MORE = Message(
    "tools.servers.kodi_problems_more",
    "{n} more entry can't be repaired and isn't listed.",
    "Kodi, Playlists, below the heading of the result, when the list has no room for more.",
    plural="{n} more entries can't be repaired and aren't listed.",
    fields={"n": "number"},
)
KODI_ENTRIES_READ = Message(
    "tools.servers.kodi_entries_read",
    "Read the saved playlists of {device}. Nothing was written.",
    "Kodi, Playlists, below the heading of the result.",
    fields={"device": "text"},
)
KODI_ENTRIES_HOW = Message(
    "tools.servers.kodi_entries_how",
    "The repair takes all these entries or none.",
    "Kodi, Playlists, below the heading of the result, after the line that says what was read.",
)
KODI_WHY_ENTRY = Message(
    "tools.servers.kodi_why_entry",
    "This file moved. BeatNeat's history shows one place where it is now.",
    "Kodi, Playlists, why an entry is listed.",
)
KODI_WHY_ENTRY_NOTE = Message(
    "tools.servers.kodi_why_entry_note",
    "The repair changes every listed entry together. Other entries stay as they are.",
    "Kodi, Playlists, below why an entry is listed.",
)
KODI_ENTRIES_APPLY = Message(
    "tools.servers.kodi_entries_apply",
    "Repair {n} entry…",
    "Kodi, Playlists, button that asks for the confirmation.",
    plural="Repair {n} entries…",
    fields={"n": "number"},
)
KODI_ENTRIES_ALL = Message(
    "tools.servers.kodi_entries_all",
    "The repair takes every entry of the check. Tick them all.",
    "Kodi, Playlists, why the button is off while only some entries are ticked.",
)
KODI_ENTRIES_UNDO = Message(
    "tools.servers.kodi_entries_undo",
    "Undo the repair…",
    "Kodi and JRiver, button after a repair of playlists.",
)

# JRiver ------------------------------------------------------------------------------------------

JRIVER_PLACES = Message(
    "tools.servers.jriver_places",
    "Playlist places",
    "JRiver, task.",
)
JRIVER_PLACES_TIP = Message(
    "tools.servers.jriver_places_tip",
    "Give the places of removed copies to the copies you kept.",
    "JRiver, tip of the task Playlist places.",
)
JRIVER_START = Message(
    "tools.servers.jriver_start",
    "Check finds the places in JRiver's playlists that still point to a removed copy. Nothing is "
    "changed.",
    "JRiver, before the first check.",
)
JRIVER_REMOVALS = Message(
    "tools.servers.jriver_removals",
    "Removals to check",
    "JRiver, caption of the choice.",
)
JRIVER_REMOVALS_TIP = Message(
    "tools.servers.jriver_removals_tip",
    "Choose All past removals to look at older ones too. That takes longer.",
    "JRiver, tip of the choice.",
)
JRIVER_SINCE = Message(
    "tools.servers.jriver_since",
    "Since the last repair",
    "JRiver, choice.",
)
JRIVER_EVERY = Message(
    "tools.servers.jriver_every",
    "All past removals",
    "JRiver, choice.",
)
JRIVER_PLACE = Message(
    "tools.servers.jriver_place",
    "Place",
    "JRiver, column: the position in the playlist.",
)
JRIVER_CHANGE = Message(
    "tools.servers.jriver_change",
    "Copy now and after",
    "JRiver, column.",
)
JRIVER_ALL = Message(
    "tools.servers.jriver_all",
    "All",
    "JRiver, filter chip with a count.",
)
JRIVER_KEPT = Message(
    "tools.servers.jriver_kept",
    "To the kept copy",
    "JRiver, filter chip with a count: places that the kept copy takes.",
)
JRIVER_DROPPED = Message(
    "tools.servers.jriver_dropped",
    "Dropped, held already",
    "JRiver, filter chip with a count: places that go, because the playlist holds the kept copy "
    "already.",
)
JRIVER_STUCK = Message(
    "tools.servers.jriver_stuck",
    "Can't move",
    "JRiver, filter chip with a count and why a place is left out.",
)
JRIVER_FOUND = Message(
    "tools.servers.jriver_found",
    "{n} place can be repaired",
    "JRiver, heading of the result.",
    plural="{n} places can be repaired",
    fields={"n": "number"},
)
JRIVER_NONE = Message(
    "tools.servers.jriver_none",
    "No place to repair",
    "JRiver, heading of the result.",
)
JRIVER_READ = Message(
    "tools.servers.jriver_read",
    "Read JRiver's playlists. Nothing was changed.",
    "JRiver, below the heading of the result.",
)
JRIVER_HOW = Message(
    "tools.servers.jriver_how",
    "The repair takes all these places or none.",
    "JRiver, below the heading of the result, after the line that says what was read.",
)
JRIVER_SMART = Message(
    "tools.servers.jriver_smart",
    "Smartlists are never changed: {names}.",
    "JRiver, below the heading of the result.",
    fields={"names": "text"},
)
JRIVER_OUTSIDE = Message(
    "tools.servers.jriver_outside",
    "{n} removed copy was in no folder that JRiver shares, so nobody looked for its places.",
    "JRiver, below the heading of the result.",
    plural="{n} removed copies were in no folder that JRiver shares, so nobody looked for their "
    "places.",
    fields={"n": "number"},
)
JRIVER_UNFINISHED = Message(
    "tools.servers.jriver_unfinished",
    "Not checked, because an earlier change stopped halfway: {names}. Continue or undo that one "
    "first.",
    "JRiver, below the heading of the result. The field lists playlists that may miss songs.",
    fields={"names": "text"},
)
JRIVER_WHY_MANY = Message(
    "tools.servers.jriver_why_many",
    "This playlist needs more changes than one repair takes, so it stays as it is.",
    "JRiver, why a place is left out.",
)
JRIVER_SKIPPED = Message(
    "tools.servers.jriver_skipped",
    "Not repaired, because they can't be read or need too many changes: {names}.",
    "JRiver, below the heading of the result. The field lists playlists.",
    fields={"names": "text"},
)
JRIVER_WHY_KEPT = Message(
    "tools.servers.jriver_why_kept",
    "The copy at this place was removed. The copy you kept takes the same place.",
    "JRiver, why a place is listed.",
)
JRIVER_WHY_DROPPED = Message(
    "tools.servers.jriver_why_dropped",
    "The copy at this place was removed, and the playlist holds the copy you kept already. The "
    "place goes.",
    "JRiver, why a place is listed.",
)
JRIVER_WHY_MISSING = Message(
    "tools.servers.jriver_why_missing",
    "JRiver doesn't list the copy you kept. Import it in JRiver, then check All past removals.",
    "JRiver, why a place can't move.",
)
JRIVER_WHY_NO_COPY = Message(
    "tools.servers.jriver_why_no_copy",
    "BeatNeat knows no kept copy for the one that was removed here.",
    "JRiver, why a place can't move.",
)
JRIVER_REMOVED = Message(
    "tools.servers.jriver_removed",
    "Removed copy",
    "JRiver, name of a value: the path of the removed file.",
)
JRIVER_KEPT_COPY = Message(
    "tools.servers.jriver_kept_copy",
    "Kept copy",
    "JRiver, name of a value: the path of the file that stays.",
)
JRIVER_APPLY = Message(
    "tools.servers.jriver_apply",
    "Repair {n} place…",
    "JRiver, button that asks for the confirmation.",
    plural="Repair {n} places…",
    fields={"n": "number"},
)
JRIVER_TICK_ALL = Message(
    "tools.servers.jriver_tick_all",
    "The repair takes every place of the check. Choose All and tick them all.",
    "JRiver, why the button is off while only some places are ticked.",
)
JRIVER_FIRST = Message(
    "tools.servers.jriver_first",
    "The list holds the first {limit} places. The repair takes all {n}.",
    "JRiver, first line of the confirmation of a very long repair.",
    fields={"limit": "number", "n": "number"},
)
JRIVER_STARTED = Message(
    "tools.servers.jriver_started",
    "The repair started. Activity shows its progress, with Pause and Cancel. To undo it, check "
    "here again when it has ended.",
    "JRiver, result.",
)
JRIVER_REPAIRED = Message(
    "tools.servers.jriver_repaired",
    "Repaired {n} playlist.",
    "JRiver, result.",
    plural="Repaired {n} playlists.",
    fields={"n": "number"},
)
JRIVER_UNDO_WHEN = Message(
    "tools.servers.jriver_undo_when",
    "The repair of {when}",
    "JRiver, question before Undo, under its title. The field is a date with a time.",
    fields={"when": "text"},
)
JRIVER_UNDO_FIELD = Message(
    "tools.servers.jriver_undo_field",
    "Songs in their order",
    "JRiver, question before Undo: what of a playlist changes back.",
)
JRIVER_UNDO_NOW = Message(
    "tools.servers.jriver_undo_now",
    "{n} place repaired",
    "JRiver, question before Undo: a playlist as it is now.",
    plural="{n} places repaired",
    fields={"n": "number"},
)
JRIVER_UNDO_SHORT = Message(
    "tools.servers.jriver_undo_short",
    "Only a part of its songs",
    "JRiver, question before Undo: a playlist that a stopped repair emptied and didn't fill.",
)
JRIVER_UNDO_AFTER = Message(
    "tools.servers.jriver_undo_after",
    "As before the repair",
    "JRiver, question before Undo: a playlist afterwards.",
)
JRIVER_REPAIR_ADDRESS = Message(
    "tools.jriver.repair_address",
    "Check the JRiver address in Settings. This repair is not listed here.",
    "A playlist repair cannot be found for this JRiver address.",
)
JRIVER_UNDO_CANCELLED = Message(
    "tools.servers.jriver_undo_cancelled",
    "The Undo was cancelled in Activity. Check again to see what it put back.",
    "JRiver, result of an Undo that ended early.",
)
JRIVER_UNDO_DONE = Message(
    "tools.servers.jriver_undo_done",
    "This repair is undone already.",
    "JRiver, result of a second Undo.",
)
JRIVER_UNDO_OPEN = Message(
    "tools.servers.jriver_undo_open",
    "The Undo isn't finished. Undo again to finish it.",
    "JRiver, after the result of an Undo that JRiver stopped, and above the list afterwards.",
)
JRIVER_STOPPED = Message(
    "tools.servers.jriver_stopped",
    "The repair of {when} stopped before it was done.",
    "JRiver, above the list. The buttons Continue the repair and Undo the repair follow. The "
    "field is a date with a time.",
    fields={"when": "text"},
)
JRIVER_SHORT = Message(
    "tools.servers.jriver_short",
    "Songs are missing now in: {names}",
    "JRiver, above the list and after an Undo: playlists that were emptied and not filled again.",
    fields={"names": "text"},
)
JRIVER_FORMER = Message(
    "tools.servers.jriver_former",
    "JRiver had another address then. Continue and Undo make sure first that this is still the "
    "same JRiver library.",
    "JRiver, above the list, below the playlists of a repair that stopped.",
)
JRIVER_NOT_DONE = Message(
    "tools.servers.jriver_not_done",
    "{n} playlist was not repaired.",
    "JRiver, after the result of a repair that could not do them all.",
    plural="{n} playlists were not repaired.",
    fields={"n": "number"},
)
JRIVER_CONTINUE = Message(
    "tools.servers.jriver_continue",
    "Continue the repair",
    "JRiver, button.",
)
JRIVER_RESTORED = Message(
    "tools.servers.jriver_restored",
    "Rebuilt {n} playlist as it was.",
    "JRiver, result of Undo.",
    plural="Rebuilt {n} playlists as they were.",
    fields={"n": "number"},
)
JRIVER_LEFT = Message(
    "tools.servers.jriver_left",
    "{n} playlist that changed in JRiver since stays as it is.",
    "JRiver, after the result of Undo.",
    plural="{n} playlists that changed in JRiver since stay as they are.",
    fields={"n": "number"},
)

# Tools page ---------------------------------------------------------------------------------------

TOOLS_LIST_PLACEHOLDER = Message(
    "tools.list.placeholder",
    "Find a tool or a task",
    "The empty search box above the Tools list.",
)
TOOLS_LIST_KEYS = Message(
    "tools.list.keys",
    "Ctrl+K",
    "The key combination that goes to the search box; shown beside it.",
)
# The four notes of the groups: the Tools list finds them by their English words (tool_texts.py),
# so no code names them. The group Other media servers has its name in messages_tools_shared.py.
TOOLS_LIST_PLEX_NOTE = Message(
    "tools.list.plex_note",
    "Keep Plex in step with your files",
    "What the Plex group of tools is for; the number of tools follows.",
)
TOOLS_LIST_SERVERS_NOTE = Message(
    "tools.list.servers_note",
    "Jellyfin, Navidrome, Kodi, JRiver",
    "The programs of the group Other media servers; the number of tools follows.",
)
TOOLS_LIST_TAGS_NOTE = Message(
    "tools.list.tags_note",
    "Names, IDs, credits, genres, covers",
    "What the group Tags and names is about; the number of tools follows.",
)
TOOLS_LIST_AUDIO_NOTE = Message(
    "tools.list.audio_note",
    "Duplicates, damage, loudness, tempo, repairs, formats",
    "What the group Audio files is about; the number of tools follows.",
)
TOOLS_LIST_COUNT = Message(
    "tools.list.count",
    "{n} tool",
    "How many tools a group holds.",
    plural="{n} tools",
    fields={"n": "number"},
)
TOOLS_LIST_NEED_PLEX = Message(
    "tools.list.need_plex",
    "{n} needs Plex",
    "How many tools of the group work only with Plex; follows the number of tools.",
    plural="{n} need Plex",
    fields={"n": "number"},
)
TOOLS_LIST_CONNECT = Message(
    "tools.list.connect",
    "Connect Plex to use {tools}.",
    "In the Plex group while Plex is not set up; the names of its tools.",
    fields={"tools": "text"},
)
TOOLS_LIST_WITHOUT = Message(
    "tools.list.without",
    "The other tools here work without it.",
    "After the sentence that asks to connect Plex.",
)
TOOLS_LIST_FOLD = Message(
    "tools.list.fold",
    "Fold the group",
    "What the open group's heading does.",
)
TOOLS_LIST_UNFOLD = Message(
    "tools.list.unfold",
    "Show the group's tools",
    "What the folded group's heading does.",
)
TOOLS_LIST_COLLAPSE = Message(
    "tools.list.collapse",
    "Collapse all groups",
    "Button above the list: fold every group.",
)
TOOLS_LIST_EXPAND = Message(
    "tools.list.expand",
    "Expand all groups",
    "Button above the list: unfold every group.",
)
TOOLS_LIST_ALL = Message(
    "tools.list.all",
    "All",
    "Filter: every tool.",
)
TOOLS_LIST_ATTENTION = Message(
    "tools.list.attention",
    "Needs attention",
    "Filter: tools whose last check found something.",
)
TOOLS_LIST_ATTENTION_TIP = Message(
    "tools.list.attention_tip",
    "Tools whose last check found something, or whose last run failed.",
    "What the filter Needs attention shows.",
)
TOOLS_LIST_NEVER = Message(
    "tools.list.never",
    "Never run",
    "Filter: tools that never checked or changed anything.",
)
TOOLS_LIST_NEVER_TIP = Message(
    "tools.list.never_tip",
    "Tools with no saved check or run.",
    "What the filter Never run shows.",
)
TOOLS_LIST_READS = Message(
    "tools.list.reads",
    "Reads only",
    "Filter: tools that change nothing outside BeatNeat.",
)
TOOLS_LIST_READS_TIP = Message(
    "tools.list.reads_tip",
    "Tools that change nothing outside BeatNeat.",
    "What the filter Reads only shows.",
)
TOOLS_LIST_RECENT = Message(
    "tools.list.recent",
    "Recently used",
    "Filter: the tools opened last.",
)
TOOLS_LIST_RECENT_TIP = Message(
    "tools.list.recent_tip",
    "The tools you opened last.",
    "What the filter Recently used shows.",
)
TOOLS_LIST_NONE_HERE = Message(
    "tools.list.none_here",
    "No tool here right now.",
    "Shown when the chosen filter has no tool.",
)
TOOLS_LIST_NEED = Message(
    "tools.list.need",
    "{n} needs attention",
    "Badge of a group: how many of its tools need the person.",
    plural="{n} need attention",
    fields={"n": "number"},
)
TOOLS_LIST_NOTHING = Message(
    "tools.list.nothing",
    "Nothing to fix",
    "Badge of a group: the tools that were checked found nothing.",
)
TOOLS_LIST_CHECKED_OF = Message(
    "tools.list.checked_of",
    "{checked} of {total} tools have a saved check.",
    "Explains a group's badge.",
    fields={"checked": "number", "total": "number"},
)
TOOLS_LIST_COVERED = Message(
    "tools.list.covered",
    "{checked} of {total} tools up to date",
    "Badge of a group, and part of the check-up's line, while nothing was found: how many of the "
    "tools that check the whole library did so, with no file changed since.",
    fields={"checked": "number", "total": "number"},
)
TOOLS_LIST_COVERED_TIP = Message(
    "tools.list.covered_tip",
    "Not up to date: {tools}.",
    "Explains a group's badge. Names of tools whose last check is missing, partial or old.",
    fields={"tools": "text"},
)
TOOLS_LIST_CHANGED_SINCE = Message(
    "tools.list.changed_since",
    "Checked {when} · files changed since",
    "Badge of a tool: its last check is older than changes in the library. When is a short date.",
    fields={"when": "text"},
)
TOOLS_LIST_SYNCED = Message(
    "tools.list.synced",
    "Synced {when} · files changed since",
    "Badge of Sync to Plex: files changed after the last sync. When is a short date.",
    fields={"when": "text"},
)
TOOLS_LIST_TO_REVIEW = Message(
    "tools.list.to_review",
    "{n} to review",
    "Badge of a tool: how many findings wait for the person.",
    plural="{n} to review",
    fields={"n": "number"},
)
TOOLS_LIST_SELECT_ONE = Message(
    "tools.list.select_one",
    "Select one track first",
    "Badge of a tool that works on one track selected in Library.",
)
TOOLS_LIST_SELECT_ONE_TIP = Message(
    "tools.list.select_one_tip",
    "Select one track in Library, then open this tool.",
    "Explains the badge Select one track first.",
)
TOOLS_LIST_SELECT = Message(
    "tools.list.select",
    "Select tracks first",
    "Badge of a tool that works on tracks selected in Library.",
)
TOOLS_LIST_OTHER_FILES = Message(
    "tools.list.other_files",
    "Apply writes other files, not your music files.",
    "Explains Changes files for a tool that writes covers, sidecars or playlist files.",
)
TOOLS_LIST_MEDIA_SERVERS = Message(
    "tools.list.media_servers",
    "media servers",
    "The word in Changes media servers.",
)
TOOLS_LIST_DUPLICATES = Message(
    "tools.list.duplicates",
    "Duplicates",
    "The Duplicates workspace, as a row in the Tools list.",
)
TOOLS_LIST_DUPLICATES_WHAT = Message(
    "tools.list.duplicates_what",
    "Compare copies of a song and remove the ones you choose. More has Broken albums and "
    "Repair playlists",
    "What Duplicates does. More, Broken albums and Repair playlists are menu names.",
)
TOOLS_LIST_GROUPS = Message(
    "tools.list.groups",
    "{n} group to review",
    "Badge of Duplicates: groups of copies that wait.",
    plural="{n} groups to review",
    fields={"n": "number"},
)
TOOLS_LIST_REMOVALS = Message(
    "tools.list.removals",
    "{n} past removal to review",
    "Badge of Duplicates: removals another check would decide differently.",
    plural="{n} past removals to review",
    fields={"n": "number"},
)
TOOLS_LIST_CHECKING = Message(
    "tools.list.checking",
    "{name} is checking",
    "A tool's check runs. Its progress follows.",
    fields={"name": "text"},
)
TOOLS_LIST_WRITING = Message(
    "tools.list.writing",
    "{name} is writing",
    "A tool writes its changes. Its progress follows.",
    fields={"name": "text"},
)
TOOLS_LIST_RUNNING = Message(
    "tools.list.running",
    "{name} is running",
    "A tool plans a change or does another step. Its progress follows.",
    fields={"name": "text"},
)
TOOLS_LIST_ONE = Message(
    "tools.list.one",
    "One tool runs at a time.",
    "After the running tool's progress.",
)
TOOLS_LIST_SHOW = Message(
    "tools.list.show",
    "Show {name}",
    "Button: open the page of the running tool.",
    fields={"name": "text"},
)
TOOLS_LIST_WAITS = Message(
    "tools.list.waits",
    "{next} opens when {name} finishes",
    "Two tool names: the first one waits for the second.",
    fields={"next": "text", "name": "text"},
)
TOOLS_LIST_WAITS_NOTE = Message(
    "tools.list.waits_note",
    "One tool runs at a time; nothing is lost while you wait.",
    "After the line that says which tool waits.",
)
TOOLS_LIST_WRITE_ACTION = Message(
    "tools.list.write_action",
    "make changes with the tools",
    "In: To make changes with the tools, BeatNeat must write to the library.",
)
TOOLS_LIST_DONT_WAIT = Message(
    "tools.list.dont_wait",
    "Don't wait",
    "Button: the waiting tool no longer opens by itself.",
)
TOOLS_LIST_SCAN_FIRST = Message(
    "tools.list.scan_first",
    "Scan your music first",
    "Heading while the Library has no track.",
)
TOOLS_LIST_SCAN_NOTE = Message(
    "tools.list.scan_note",
    "Tools check the tracks in your library. Add the folder that holds your music and scan it.",
    "Under Scan your music first.",
)
TOOLS_LIST_ADD_FOLDER = Message(
    "tools.list.add_folder",
    "Add a music folder",
    "Button: choose the folder that holds the music.",
)
TOOLS_LIST_RESULTS = Message(
    "tools.list.results",
    "Search results",
    "Spoken name of the list of tools a search found.",
)
TOOLS_LIST_RESULT = Message(
    "tools.list.result",
    "{name}, {number} of {total}",
    "Spoken when an arrow key moves to a search result.",
    fields={"name": "text", "number": "number", "total": "number"},
)
TOOLS_LIST_SEARCH_KEYS = Message(
    "tools.list.search_keys",
    "↑ ↓ move · Enter opens · Esc clears",
    "The keys of the search, under its results.",
)
TOOLS_LIST_MATCHES = Message(
    "tools.list.matches",
    "Matches “{words}”",
    "Why a search found this tool: another word for what it does.",
    fields={"words": "text"},
)
TOOLS_LIST_TAGS_ONLY = Message(
    "tools.list.tags_only",
    "Opens Audio leveling with Tags only chosen",
    "What the search result Loudness tags does. Audio leveling is a tool, Tags only one of "
    "its choices.",
)
TOOLS_LIST_NO_MATCH = Message(
    "tools.list.no_match",
    "No tool matches “{query}”.",
    "The search found no tool.",
    fields={"query": "text"},
)
TOOLS_LIST_MATCHED = Message(
    "tools.list.matched",
    "{n} tool found",
    "Spoken while the person types in the search: how many tools match.",
    plural="{n} tools found",
    fields={"n": "number"},
)
TOOLS_LIST_CLOSEST = Message(
    "tools.list.closest",
    "Closest:",
    "Before the tools that come closest to a search without a match.",
)
TOOLS_LIST_SEARCH_HELP = Message(
    "tools.list.search_help",
    "Search Help for “{query}”",
    "Button: look the words up in Help.",
    fields={"query": "text"},
)
TOOLS_LIST_TODAY = Message(
    "tools.list.today",
    "today at {time}",
    "A moment today, inside a sentence: checked today at 06:10.",
    fields={"time": "text"},
)
TOOLS_LIST_YESTERDAY = Message(
    "tools.list.yesterday",
    "yesterday at {time}",
    "A moment yesterday, inside a sentence.",
    fields={"time": "text"},
)
TOOLS_LIST_CHECKUP = Message(
    "tools.list.checkup",
    "Library check-up · {when}",
    "Heading of the check-up's panel above the list; when it ran last.",
    fields={"when": "text"},
)
TOOLS_LIST_FOUND = Message(
    "tools.list.found",
    "{n} tool found something",
    "The check-up's result, in its panel.",
    plural="{n} tools found something",
    fields={"n": "number"},
)
TOOLS_LIST_FOUND_NOTHING = Message(
    "tools.list.found_nothing",
    "No tool found anything",
    "The check-up's result, in its panel.",
)
TOOLS_LIST_FOUND_SO_FAR = Message(
    "tools.list.found_so_far",
    "Nothing found so far",
    "The check-up's result, in its panel, while some tools did not check the whole library yet.",
)
TOOLS_LIST_FILES_CHANGED = Message(
    "tools.list.files_changed",
    "{n} file changed since",
    "Files that changed after the check-up.",
    plural="{n} files changed since",
    fields={"n": "number"},
)
TOOLS_LIST_SAVED_FACTS = Message(
    "tools.list.saved_facts",
    "reads saved facts only, changes no music",
    "What the check-up does; ends a line of facts.",
)
TOOLS_LIST_REVIEW = Message(
    "tools.list.review",
    "Review {n} finding",
    "Button: open the check-up's list.",
    plural="Review {n} findings",
    fields={"n": "number"},
)
TOOLS_LIST_SHOW_CHECKUP = Message(
    "tools.list.show_checkup",
    "Show check-up",
    "Button: open the check-up's page.",
)

# Library check-up ---------------------------------------------------------------------------------

CHECKUP_CHECKED = Message(
    "tools.checkup.checked",
    "Checked {when}",
    "When the check-up ran last: today at 06:10, or a date.",
    fields={"when": "text"},
)
CHECKUP_TRACKS = Message(
    "tools.checkup.tracks",
    "{n} track",
    "How many tracks the check-up covered.",
    plural="{n} tracks",
    fields={"n": "number"},
)
CHECKUP_NOTHING_WRITTEN = Message(
    "tools.checkup.nothing_written",
    "reads saved facts only, no music file was opened",
    "What the check-up did; ends a line of facts.",
)
CHECKUP_DEEP_BUTTON = Message(
    "tools.checkup.deep_button",
    "Deep check…",
    "Button: ask, then start the check that reads files for hours.",
)
CHECKUP_CHANGED = Message(
    "tools.checkup.changed",
    "{n} file changed since this check.",
    "Files that changed after the check-up.",
    plural="{n} files changed since this check.",
    fields={"n": "number"},
)
CHECKUP_OUTDATED_NOTE = Message(
    "tools.checkup.outdated_note",
    "Findings below may be out of date.",
    "After the number of changed files.",
)
CHECKUP_TOOK = Message(
    "tools.checkup.took",
    "The last check took {time}.",
    "How long the check-up took: 2 min.",
    fields={"time": "text"},
)
CHECKUP_NEEDS_YOU = Message(
    "tools.checkup.needs_you",
    "Needs you · {count}",
    "Heading above the list of findings.",
    fields={"count": "number"},
)
CHECKUP_FOUND = Message(
    "tools.checkup.found",
    "Found",
    "Column: how many a check found.",
)
CHECKUP_WHAT = Message(
    "tools.checkup.what",
    "What",
    "Column: what was found, and by which tool.",
)
CHECKUP_WHEN = Message(
    "tools.checkup.when",
    "Checked",
    "Column: when the tool checked.",
)
CHECKUP_AGAIN_ONE = Message(
    "tools.checkup.again_one",
    "Check this again",
    "Button in a row: run this one tool's check again.",
)
CHECKUP_OUT_OF_DATE = Message(
    "tools.checkup.out_of_date",
    "{when} · out of date",
    "A finding older than changes in the library. When is a short date.",
    fields={"when": "text"},
)
CHECKUP_SUGGESTION = Message(
    "tools.checkup.suggestion",
    "Suggestion",
    "In the column of numbers, for the suggestion to refit the confidence model.",
)
CHECKUP_MODEL = Message(
    "tools.checkup.model",
    "The confidence model fell behind",
    "A finding: how sure BeatNeat says it is no longer matches how often it is right.",
)
CHECKUP_MODEL_NOTE = Message(
    "tools.checkup.model_note",
    "A refit changes no file.",
    "After the reason for a refit.",
)
CHECKUP_REPORT = Message(
    "tools.checkup.report",
    "Accuracy report, {when}",
    "Where the suggestion comes from.",
    fields={"when": "text"},
)
CHECKUP_PREVIEW_REFIT = Message(
    "tools.checkup.preview_refit",
    "Preview refit",
    "Button: show what a refit of the confidence model would change.",
)
CHECKUP_MORE = Message(
    "tools.checkup.more",
    "Show {n} more",
    "Button under the list: show the findings left out.",
    plural="Show {n} more",
    fields={"n": "number"},
)
CHECKUP_ROW = Message(
    "tools.checkup.row",
    "{count} {what}. {tool}, {when}",
    "A finding, spoken: 312 tracks with joined or dropped credits. Credits, 2 days ago.",
    fields={"count": "number", "what": "text", "tool": "text", "when": "text"},
)
CHECKUP_REVIEW_NAME = Message(
    "tools.checkup.review_name",
    "Review {count} {what}",
    "Spoken name of a row's button.",
    fields={"count": "number", "what": "text"},
)
CHECKUP_AGAIN_NAME = Message(
    "tools.checkup.again_name",
    "Check {name} again",
    "Spoken name of the button that runs one tool's check again.",
    fields={"name": "text"},
)
CHECKUP_NO_COVER = Message(
    "tools.checkup.no_cover",
    "{n} track has no cover.",
    "Tracks without an embedded picture.",
    plural="{n} tracks have no cover.",
    fields={"n": "number"},
)
CHECKUP_UNREAD = Message(
    "tools.checkup.unread",
    "{n} track has tags not read yet.",
    "Tracks whose tags, and so their cover, are not known yet.",
    plural="{n} tracks have tags not read yet.",
    fields={"n": "number"},
)
CHECKUP_COVER_STEPS = Message(
    "tools.checkup.cover_steps",
    "Choose the tracks in Library, then Write a cover.",
    "What to do about tracks without a cover. Write a cover is a tool.",
)
CHECKUP_SHOW_IN_LIBRARY = Message(
    "tools.checkup.show_in_library",
    "Show the {n} in Library",
    "Button: open Library on the tracks without a cover.",
    plural="Show the {n} in Library",
    fields={"n": "number"},
)
CHECKUP_OLD_CLEAR = Message(
    "tools.checkup.old_clear",
    "Out of date · {count}",
    "Tools that found nothing, before files changed.",
    fields={"count": "number"},
)
CHECKUP_OLD_CLEAR_NOTE = Message(
    "tools.checkup.old_clear_note",
    "Found nothing, but files changed since. Open to check again:",
    "Before the names of tools whose clean result is out of date.",
)
CHECKUP_NEVER = Message(
    "tools.checkup.never",
    "Not every track checked · {count}",
    "Tools that found nothing, while some tracks still wait for their first check.",
    fields={"count": "number"},
)
CHECKUP_NEVER_NOTE = Message(
    "tools.checkup.never_note",
    "Found nothing so far. Open to check the rest:",
    "Before the names of tools that have not checked every track yet.",
)
CHECKUP_NOT_HERE = Message(
    "tools.checkup.not_here",
    "Not checked here · {count}",
    "Tools the check-up leaves out.",
    fields={"count": "number"},
)
CHECKUP_MEASURE = Message(
    "tools.checkup.measure",
    "{tools}: they measure audio, so they run on their own.",
    "Tool names, and why the check-up leaves them out.",
    fields={"tools": "text"},
)
CHECKUP_OFF = Message(
    "tools.checkup.off",
    "{tools}: turned off.",
    "Tool names whose setting or server is off.",
    fields={"tools": "text"},
)
CHECKUP_NOT_YET = Message(
    "tools.checkup.not_yet",
    "{tools}: no saved check yet.",
    "Tool names without a result.",
    fields={"tools": "text"},
)
CHECKUP_OPEN_TOOLS = Message(
    "tools.checkup.open_tools",
    "Open Tools list",
    "Button: go back to the list of tools.",
)
CHECKUP_DEEP_TITLE = Message(
    "tools.checkup.deep_title",
    "Deep check",
    "Heading while no weekly time is set.",
)
CHECKUP_DEEP_AT = Message(
    "tools.checkup.deep_at",
    "Deep check: Sundays at {time}",
    "Heading with the weekly time.",
    fields={"time": "text"},
)
CHECKUP_DEEP_DUE = Message(
    "tools.checkup.deep_due",
    "Deep check is due",
    "Heading when the weekly time has passed.",
)
CHECKUP_DEEP_WHAT = Message(
    "tools.checkup.deep_what",
    "Decodes tracks not verified yet, compares backup copies, reads cover facts and asks "
    "Plex. It can take hours.",
    "What the deep check does.",
)
CHECKUP_DEEP_LAST = Message(
    "tools.checkup.deep_last",
    "Last run {when}.",
    "When the last deep check ended.",
    fields={"when": "text"},
)
CHECKUP_DEEP_SETTINGS = Message(
    "tools.checkup.deep_settings",
    "Change in Settings",
    "Button: open the deep check's setting.",
)
CHECKUP_DEEP_ASK = Message(
    "tools.checkup.deep_ask",
    "Run the deep check now?",
    "Heading of the question before the deep check.",
)
CHECKUP_DEEP_COUNTING = Message(
    "tools.checkup.deep_counting",
    "Counting what there is to read…",
    "In the question before the deep check, for a moment.",
)
CHECKUP_DEEP_NO_COUNT = Message(
    "tools.checkup.deep_no_count",
    "BeatNeat could not count what there is to read.",
    "In the question before the deep check, in place of its numbers.",
)
CHECKUP_DEEP_READS = Message(
    "tools.checkup.deep_reads",
    "Reads {n} track from start to end and looks for damage.",
    "In the question before the deep check: what it does now.",
    plural="Reads {n} tracks from start to end and looks for damage.",
    fields={"n": "number"},
)
CHECKUP_DEEP_READS_NONE = Message(
    "tools.checkup.deep_reads_none",
    "No track waits to be read from start to end.",
    "In the question before the deep check: every track was read before.",
)
CHECKUP_DEEP_COVERS = Message(
    "tools.checkup.deep_covers",
    "Reads the cover of {n} track.",
    "In the question before the deep check: what it does now.",
    plural="Reads the covers of {n} tracks.",
    fields={"n": "number"},
)
CHECKUP_DEEP_BACKUP = Message(
    "tools.checkup.deep_backup",
    "Compares the library with {n} backup folder.",
    "In the question before the deep check: what it does now.",
    plural="Compares the library with {n} backup folders.",
    fields={"n": "number"},
)
CHECKUP_DEEP_TAGS = Message(
    "tools.checkup.deep_tags",
    "Checks the tags BeatNeat wrote, the file types and the folder artwork.",
    "In the question before the deep check: what it does now.",
)
CHECKUP_DEEP_PLEX = Message(
    "tools.checkup.deep_plex",
    "Asks Plex about artists and albums.",
    "In the question before the deep check: what it does now.",
)
CHECKUP_DEEP_HOURS = Message(
    "tools.checkup.deep_hours",
    "Reading the tracks takes about {n} hour at the speed of the last deep check.",
    "In the question before the deep check: how long it takes.",
    plural="Reading the tracks takes about {n} hours at the speed of the last deep check.",
    fields={"n": "number"},
)
CHECKUP_DEEP_DAYS = Message(
    "tools.checkup.deep_days",
    "Reading the tracks takes about {n} day at the speed of the last deep check.",
    "In the question before the deep check: how long it takes.",
    plural="Reading the tracks takes about {n} days at the speed of the last deep check.",
    fields={"n": "number"},
)
CHECKUP_DEEP_SHORT = Message(
    "tools.checkup.deep_short",
    "Reading the tracks takes less than an hour at the speed of the last deep check.",
    "In the question before the deep check: how long it takes.",
)
CHECKUP_DEEP_MANY = Message(
    "tools.checkup.deep_many",
    "This can take a day or more on a network drive.",
    "In the question before the deep check, when it has many tracks to read.",
)
CHECKUP_DEEP_LONG = Message(
    "tools.checkup.deep_long",
    "It can take hours.",
    "In the question before the deep check, when nothing tells how long it takes.",
)
CHECKUP_DEEP_HERE = Message(
    "tools.checkup.deep_here",
    "It runs in this window; closing the window pauses it.",
    "In the question before the deep check: where it runs.",
)
CHECKUP_DEEP_ON_SERVER = Message(
    "tools.checkup.deep_on_server",
    "It runs on the background server.",
    "In the question before the deep check: where it runs.",
)
CHECKUP_WRITE_ACTION = Message(
    "tools.checkup.write_action",
    "save what the check-up finds",
    "In: To save what the check-up finds, BeatNeat must write to the library.",
)
CHECKUP_DEEP_SAFE = Message(
    "tools.checkup.deep_safe",
    "Your music and Plex do not change. Pause and Continue are on this page and in Activity.",
    "Under the question before the deep check.",
)
CHECKUP_DEEP_START = Message(
    "tools.checkup.deep_start",
    "Start the deep check",
    "Button of the question.",
)
CHECKUP_NOT_NOW = Message(
    "tools.checkup.not_now",
    "Not now",
    "Button of the question: do nothing.",
)
CHECKUP_FIRST = Message(
    "tools.checkup.first",
    "The check-up reads what BeatNeat already knows about your {n} track and lists what the"
    " tools would fix. It opens no music file and changes nothing.",
    "Before the first check-up.",
    plural="The check-up reads what BeatNeat already knows about your {n} tracks and lists what "
    "the tools would fix. It opens no music file and changes nothing.",
    fields={"n": "number"},
)
CHECKUP_FIRST_RUN = Message(
    "tools.checkup.first_run",
    "Run the check-up",
    "Button before the first check-up.",
)
CHECKUP_BY_ITSELF = Message(
    "tools.checkup.by_itself",
    "It also runs by itself after scans, when the window is idle. Settings > Appearance can"
    " turn that off.",
    "Under Run the check-up. Settings and Appearance are names in the app.",
)
CHECKUP_CHECKING = Message(
    "tools.checkup.checking",
    "Checking {done} of {total} tools",
    "Progress of the check-up.",
    fields={"done": "number", "total": "number"},
)
CHECKUP_PAUSED = Message(
    "tools.checkup.paused",
    "Paused after {done} of {total} tools",
    "A paused check-up.",
    fields={"done": "number", "total": "number"},
)
CHECKUP_DEEP_CHECKING = Message(
    "tools.checkup.deep_checking",
    "Deep check",
    "Heading of the deep check's progress.",
)
CHECKUP_DEEP_PAUSED = Message(
    "tools.checkup.deep_paused",
    "Deep check paused",
    "Heading of a paused deep check.",
)
CHECKUP_STARTING = Message(
    "tools.checkup.starting",
    "Starting the check-up…",
    "Until its progress is known.",
)
CHECKUP_UNREADABLE = Message(
    "tools.checkup.unreadable",
    "The check-up could not read its saved results.",
    "An error above the list.",
)
CHECKUP_UNREADABLE_NOTE = Message(
    "tools.checkup.unreadable_note",
    "The library database may be busy. Nothing was lost.",
    "After the error.",
)
CHECKUP_STILL = Message(
    "tools.checkup.still",
    "The list below is from {when}.",
    "After the error, when an earlier list still shows.",
    fields={"when": "text"},
)
CHECKUP_TRY_AGAIN = Message(
    "tools.checkup.try_again",
    "Try again",
    "Button of the error.",
)
CHECKUP_READ_ONLY = Message(
    "tools.checkup.read_only",
    "The background server runs the check-up and the deep check while it writes.",
    "Under This window only reads.",
)
CHECKUP_NEEDS_WRITING = Message(
    "tools.checkup.needs_writing",
    "The saved results show here. A new check-up needs writing.",
    "Under This window only reads, when nothing else can run the check-up.",
)
CHECKUP_ASK_SERVER = Message(
    "tools.checkup.ask_server",
    "Ask the server to check now",
    "Button in a window that only reads.",
)
CHECKUP_ALL_GOOD = Message(
    "tools.checkup.all_good",
    "Nothing needs you.",
    "No tool found anything.",
)
CHECKUP_ALL_GOOD_NOTE = Message(
    "tools.checkup.all_good_note",
    "{checks} tools checked {tracks} tracks {when}.",
    "After Nothing needs you. When: today at 06:10, or a date.",
    fields={"checks": "number", "tracks": "number", "when": "text"},
)
CHECKUP_SO_FAR = Message(
    "tools.checkup.so_far",
    "Nothing found so far.",
    "No tool found anything, but not every tool checked the whole library.",
)
CHECKUP_SO_FAR_NOTE = Message(
    "tools.checkup.so_far_note",
    "{checked} of {total} tools checked the whole library as it is now.",
    "After Nothing found so far.",
    fields={"checked": "number", "total": "number"},
)

# What each check counts: the words after its number.
CHECKUP_FINDS_UNREAD = Message(
    "tools.checkup.finds_unread",
    "item not checked",
    "After its number, in the Library check-up: items a tool could not read, and nothing found "
    "in the others.",
    plural="items not checked",
)
CHECKUP_FINDS_UNSOLVED = Message(
    "tools.checkup.finds_unsolved",
    "item that can't be put right there",
    "After its number, in the Library check-up: items that are not right, and that the tool named "
    "after them can't repair.",
    plural="items that can't be put right there",
)
CHECKUP_FINDS_LOOK_ALIKES = Message(
    "tools.checkup.finds_look_alikes",
    "group of tracks that sound the same",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="groups of tracks that sound the same",
)
CHECKUP_FINDS_INTEGRITY = Message(
    "tools.checkup.finds_integrity",
    "damaged track",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="damaged tracks",
)
CHECKUP_FINDS_GENRES = Message(
    "tools.checkup.finds_genres",
    "track without a genre",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="tracks without a genre",
)
CHECKUP_FINDS_COVER_FACTS = Message(
    "tools.checkup.finds_cover_facts",
    "track whose cover was not read yet",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="tracks whose covers were not read yet",
)
CHECKUP_FINDS_ARTIST_NAMES = Message(
    "tools.checkup.finds_artist_names",
    "artist spelled more than one way",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="artists spelled more than one way",
)
CHECKUP_FINDS_RELEASE_IDS = Message(
    "tools.checkup.finds_release_ids",
    "file with the IDs of its previous album",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="files with the IDs of their previous album",
)
CHECKUP_FINDS_CREDITS = Message(
    "tools.checkup.finds_credits",
    "track with joined or dropped credits",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="tracks with joined or dropped credits",
)
CHECKUP_FINDS_COMMENT_FRAMES = Message(
    "tools.checkup.finds_comment_frames",
    "file with a comment copied from an old trailer",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="files with comments copied from an old trailer",
)
CHECKUP_FINDS_FOLDER_ART = Message(
    "tools.checkup.finds_folder_art",
    "folder whose picture needs a look",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="folders whose pictures need a look",
)
CHECKUP_FINDS_BACKUP_COMPARE = Message(
    "tools.checkup.finds_backup_compare",
    "file that differs from its backup copy",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="files that differ from their backup copies",
)
CHECKUP_FINDS_PLEX_ARTISTS = Message(
    "tools.checkup.finds_plex_artists",
    "Plex artist that disagrees with its tags",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="Plex artists that disagree with their tags",
)
CHECKUP_FINDS_ALBUM_DUPLICATES = Message(
    "tools.checkup.finds_album_duplicates",
    "album Plex lists more than once",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="albums Plex lists more than once",
)
CHECKUP_FINDS_PLEX_SIDECARS = Message(
    "tools.checkup.finds_plex_sidecars",
    "sidecar file to write",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="sidecar files to write",
)
CHECKUP_FINDS_MEDIA_SERVERS = Message(
    "tools.checkup.finds_media_servers",
    "change to send to a media server",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="changes to send to media servers",
)
# The fixed sentences that a change of Plex records or shows (application/plex_activity.py,
# tool_states.py): the Tools list and Activity find them by their English words. A sentence with
# numbers in it stays as recorded.
PLEX_UPDATE_OPEN = Message(
    "tools.plex_sync.row_open",
    "An update of Plex started, and its end is not recorded yet. Plex may have received some of "
    "the changes.",
    "Tools list, the last update of Sync to Plex: it runs, or it broke off.",
)
PLEX_UPDATE_STOPPED = Message(
    "tools.plex_sync.row_stopped",
    "Plex synchronization stopped before it finished; media files were unchanged. Plex may have "
    "received some of the changes. Compare again to see what is left.",
    "Activity and Tools list: an unexpected error ended an update of Sync to Plex.",
)
PLEX_UPDATE_UNFINISHED = Message(
    "tools.plex_sync.row_unfinished",
    "Plex synchronization did not finish, and how far it came was not recorded. Plex may have "
    "received some of the changes. Compare again to see what is left.",
    "Activity and Tools list: BeatNeat ended during an update of Sync to Plex.",
)
PLEX_CHANGE_UNFINISHED = Message(
    "tools.plex.change_unfinished",
    "This change of Plex did not finish, and how far it came was not recorded. Plex may have "
    "received some of it. Preview it again to see what is left.",
    "Activity: BeatNeat ended while another tool changed Plex, such as a repair of artist items.",
)
CHECKUP_FINDS_RESEARCH = Message(
    "tools.checkup.finds_research",
    "track that identification could not settle",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="tracks that identification could not settle",
)
CHECKUP_FINDS_LOSSLESS = Message(
    "tools.checkup.finds_lossless",
    "WAV or Shorten file you could convert",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="WAV or Shorten files you could convert",
)
CHECKUP_FINDS_COVER_ONLY = Message(
    "tools.checkup.finds_cover_only",
    "album with a small cover",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="albums with a small cover",
)
CHECKUP_FINDS_DECODE_VERIFY = Message(
    "tools.checkup.finds_decode_verify",
    "file damaged inside the audio",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="files damaged inside the audio",
)
CHECKUP_FINDS_PLEX_SYNC = Message(
    "tools.checkup.finds_plex_sync",
    "Plex sync that did not finish",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="Plex syncs that did not finish",
)
CHECKUP_FINDS_CONTENT_MISMATCH = Message(
    "tools.checkup.finds_content_mismatch",
    "file named as another format",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="files named as another format",
)
CHECKUP_FINDS_FINAL_FRAMES = Message(
    "tools.checkup.finds_final_frames",
    "MP3 with a cut-short last frame",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="MP3 files with a cut-short last frame",
)
CHECKUP_FINDS_DURATION_HEADER = Message(
    "tools.checkup.finds_duration_header",
    "MP3 with a wrong duration header",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="MP3 files with a wrong duration header",
)
CHECKUP_FINDS_FLAC_REBUILD = Message(
    "tools.checkup.finds_flac_rebuild",
    "FLAC file with a structure finding",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="FLAC files with a structure finding",
)
CHECKUP_FINDS_OTHER = Message(
    "tools.checkup.finds_other",
    "finding",
    "The words after a number in the check-up's list; the number stands before them.",
    plural="findings",
)

ACTIVITY_ARTIST_BACK = Message(
    "tools.activity.artist_back",
    "Plex will restore each artist's name, locks and match. "
    "Songs stay with the artists named in their tags.",
    "Media and Plex tools, activity artist back.",
)

ACTIVITY_ARTIST_NAME = Message(
    "tools.activity.artist_name",
    "Previous artist name",
    "Media and Plex tools, activity artist name.",
)

ACTIVITY_SYNC_ATTENTION = Message(
    "tools.activity.sync_attention",
    "Sync to Plex needs attention",
    "Media and Plex tools, activity sync attention.",
)

ACTIVITY_SYNC_NAME = Message(
    "tools.activity.sync_name",
    "Sync to Plex",
    "Media and Plex tools, activity sync name.",
)

NAVIDROME_SCAN = Message(
    "tools.navidrome.scan",
    "Scan now",
    "Media and Plex tools, navidrome scan.",
)

NAVIDROME_STOP = Message(
    "tools.navidrome.stop",
    "Stop waiting",
    "Media and Plex tools, navidrome stop.",
)

NAVIDROME_WAIT = Message(
    "tools.navidrome.wait",
    "Waiting for Navidrome to confirm the scan · {seconds} s · Last answer — {answer}",
    "Media and Plex tools, navidrome wait.",
    fields={"seconds": "number", "answer": "text"},
)

NAVIDROME_NONE = Message(
    "tools.navidrome.none",
    "No reply yet",
    "Media and Plex tools, navidrome none.",
)

NAVIDROME_STOPPED = Message(
    "tools.navidrome.stopped",
    "BeatNeat stopped waiting. A scan already accepted by Navidrome may continue.",
    "Media and Plex tools, navidrome stopped.",
)

NAVIDROME_CONFIRMED = Message(
    "tools.navidrome.confirmed",
    "Navidrome confirmed the scan.",
    "Media and Plex tools, navidrome confirmed.",
)

NAVIDROME_TIMEOUT = Message(
    "tools.navidrome.timeout",
    "Navidrome accepted the request. BeatNeat stopped waiting after 60 seconds. "
    "The scan has not been confirmed.",
    "Media and Plex tools, navidrome timeout.",
)

NAVIDROME_UNKNOWN = Message(
    "tools.navidrome.unknown",
    "Navidrome did not confirm the scan.",
    "Media and Plex tools, navidrome unknown.",
)

PLEX_DISCOVERY_MISSING = Message(
    "tools.plex.discovery_missing",
    "Store a Plex token first, then test the connection.",
    "Media and Plex tools, plex discovery missing.",
)

PLEX_DISCOVERY_REJECTED = Message(
    "tools.plex.discovery_rejected",
    "Plex rejected the token. Store a new token and try again.",
    "Media and Plex tools, plex discovery rejected.",
)

PLEX_DISCOVERY_UNAVAILABLE = Message(
    "tools.plex.discovery_unavailable",
    "Plex did not answer. Check the address and whether Plex is running.",
    "Media and Plex tools, plex discovery unavailable.",
)

PLEX_DISCOVERY_WAIT = Message(
    "tools.plex.discovery_wait",
    "{step} · {seconds} s",
    "Media and Plex tools, plex discovery wait.",
    fields={"step": "text", "seconds": "number"},
)

PLEX_DISCOVERY_CONTACT = Message(
    "tools.plex.discovery_contact",
    "Asking Plex to connect",
    "Media and Plex tools, plex discovery contact.",
)

PLEX_DISCOVERY_LIBRARIES = Message(
    "tools.plex.discovery_libraries",
    "Looking for music libraries in Plex",
    "Media and Plex tools, plex discovery libraries.",
)

PLEX_DISCOVERY_STOP = Message(
    "tools.plex.discovery_stop",
    "Stop waiting",
    "Media and Plex tools, plex discovery stop.",
)

PLEX_DISCOVERY_CANCELLED = Message(
    "tools.plex.discovery_cancelled",
    "Stopped waiting for Plex. No library was chosen.",
    "Media and Plex tools, plex discovery cancelled.",
)

PLEX_UNDO_AUTO = Message(
    "tools.plex.undo_auto",
    "BeatNeat also restores unchanged Plex fields saved for these files and removes "
    "only locks it added.",
    "Media and Plex tools, plex undo auto.",
)

PLEX_UNDO_MANUAL = Message(
    "tools.plex.undo_manual",
    "Plex may still show the later values. Choose Sync to Plex after Undo to compare these files.",
    "Media and Plex tools, plex undo manual.",
)

PLEX_UNDO_QUEUED = Message(
    "tools.plex.undo_queued",
    "BeatNeat will check the saved Plex values and locks for {files}.",
    "Media and Plex tools, plex undo queued.",
    fields={"files": "text"},
)

PLEX_UNDO_LEFT = Message(
    "tools.plex.undo_left",
    "Plex may still show the later values for {files}.",
    "Media and Plex tools, plex undo left.",
    fields={"files": "text"},
)

PLEX_UNDO_MORE = Message(
    "tools.plex.undo_more",
    "{file} and {n} more",
    "Media and Plex tools, plex undo more.",
    fields={"file": "text", "n": "number"},
)

PLEX_APPLY_LOCKS = Message(
    "tools.plex.apply_locks",
    "In Activity, Undo removes only Plex locks BeatNeat added and keeps later edits.",
    "Media and Plex tools, plex apply locks.",
)

ALBUM_NAMED_ONLY = Message(
    "tools.album.named_only",
    "Various Artists splits are checked only when the artist box is empty.",
    "Media and Plex tools, album named only.",
)


ALBUM_JOIN_ONE = Message(
    "tools.album.join_one",
    "{album} is listed {copies} times. Afterwards it is listed once with {songs} songs.",
    "Media and Plex tools, album join one.",
    fields={"album": "text", "copies": "number", "songs": "number"},
)

ALBUM_MERGED_VERIFIED = Message(
    "tools.album.merged_verified",
    "Merged and checked",
    "Media and Plex tools, album merged verified.",
)

ALBUM_CHECK_HISTORY = Message(
    "tools.album.check_history",
    "Check in Plex",
    "Media and Plex tools, album check history.",
)

ALBUM_NO_TIME = Message(
    "tools.album.no_time",
    "Time unknown",
    "Media and Plex tools, album no time.",
)

SERVERS_ASKING = Message(
    "tools.servers.asking",
    "Checking {name}",
    "Media and Plex tools, servers asking.",
    fields={"name": "text"},
)

SERVERS_CHECK_FAILED = Message(
    "tools.servers.check_failed",
    "Check failed",
    "The connection check failed. The last refresh has its own answer.",
)
SERVERS_LIVE = Message(
    "tools.servers.live",
    "Checked the connections. Jellyfin and Emby use Refresh after writes.",
    "Media and Plex tools, servers live.",
)

SERVERS_PLAN_TAGS = Message(
    "tools.servers.plan_tags",
    "Tag-writing check",
    "Lidarr refresh step.",
)
SERVERS_PLAN_SCAN = Message(
    "tools.servers.plan_scan",
    "Read with the next scan",
    "Navidrome refresh step.",
)
SERVERS_PLAN_WAIT = Message(
    "tools.servers.plan_wait",
    "Waits for its exact preview",
    "JRiver or Kodi refresh step.",
)
SERVERS_PLAN_REQUESTS = Message(
    "tools.servers.plan_requests",
    "{n} request",
    "Number of refresh requests to this server.",
    plural="{n} requests",
    fields={"n": "number"},
)
SERVERS_PLAN_CHANGES = Message(
    "tools.servers.plan_changes",
    "{n} mapped change",
    "Changes matched to this server's paths.",
    plural="{n} mapped changes",
    fields={"n": "number"},
)
SERVERS_STAGED = Message(
    "tools.servers.staged",
    "Changes for {servers} wait for a separate preview. Nothing goes to them now.",
    "Refresh after writes. These servers receive no request yet.",
    fields={"servers": "text"},
)
SERVERS_SEND_QUESTION = Message(
    "tools.servers.send_question",
    "Continue with these server updates?",
    "Media and Plex tools, servers send question.",
)

SERVERS_SEND_NOTE = Message(
    "tools.servers.send_note",
    "Your files stay as they are. You cannot recall a sent request.",
    "Media and Plex tools, servers send note.",
)

SERVERS_SEND_BUTTON = Message(
    "tools.servers.send_button",
    "Continue",
    "Media and Plex tools, servers send button.",
)

SERVERS_LATEST = Message(
    "tools.servers.latest",
    "Latest replies · {accepted} accepted · {queued} waiting · {failed} failed",
    "Media and Plex tools, servers latest.",
    fields={"accepted": "number", "queued": "number", "failed": "number"},
)

SERVERS_EARLIER = Message(
    "tools.servers.earlier",
    "Earlier check · {note}",
    "Media and Plex tools, servers earlier.",
    fields={"note": "text"},
)

SERVERS_WRITE_PART = Message(
    "tools.servers.write_part",
    "Part {n} of the same change",
    "Media and Plex tools, servers write part.",
    fields={"n": "number"},
)

SERVERS_JRIVER_PREVIEW = Message(
    "tools.servers.jriver_preview",
    "JRiver · Checking playlist places",
    "Media and Plex tools, servers jriver preview.",
)

SERVERS_JRIVER_HISTORY = Message(
    "tools.servers.jriver_history",
    "JRiver · Looking for earlier repairs",
    "Media and Plex tools, servers jriver history.",
)

SERVERS_JRIVER_JOBS = Message(
    "tools.servers.jriver_jobs",
    "JRiver · Checking for a repair in progress",
    "Media and Plex tools, servers jriver jobs.",
)

SERVERS_JRIVER_DONE = Message(
    "tools.servers.jriver_done",
    "JRiver · Checked playlists and earlier repairs",
    "Media and Plex tools, servers jriver done.",
)

SERVERS_KODI_MOVES = Message(
    "tools.servers.kodi_moves",
    "Some songs may have moved or been renamed. Check waiting changes before cleaning. "
    "Removing an old listing can lose its stars and plays.",
    "Media and Plex tools, servers kodi moves.",
)

PLEX_UNDO_RESULT = Message(
    "tools.plex.undo_result",
    "Files restored",
    "Media and Plex tools, plex undo result.",
)

LISTS_SHOW_ALL_PLAYLISTS = Message(
    "tools.playlists.show_all_playlists",
    "All",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_CHECK_NOW = Message(
    "tools.playlists.check_now",
    "Check for new playlists now",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_WHAT_PLEX = Message(
    "tools.playlists.what_plex",
    "Plex playlists",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_WHAT_FILES = Message(
    "tools.playlists.what_files",
    "playlist files",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_NO_NUMBER = Message(
    "tools.playlists.no_number",
    "Plex did not give every song a number.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_NO_REPLY = Message(
    "tools.playlists.no_reply",
    "Plex did not answer.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_PLAN_NEW = Message(
    "tools.playlists.plan_new",
    "BeatNeat makes the new playlist {copy} in Plex. {name} stays as it is.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
    fields={"copy": "text", "name": "text"},
)

LISTS_PLAN_REFILL = Message(
    "tools.playlists.plan_refill",
    "BeatNeat makes a copy in Plex, empties the playlist and fills it in the new order. Don't "
    "add songs to it in Plex meanwhile. The first time, BeatNeat tries this on a small "
    "playlist of its own. Undo of older changes to this playlist won't work after that.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_PLAN_REMOVE = Message(
    "tools.playlists.plan_remove",
    "BeatNeat takes {n} repeat out.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
    fields={"n": "number"},
    plural="BeatNeat takes {n} repeats out.",
)

LISTS_PLAN_MOVE = Message(
    "tools.playlists.plan_move",
    "BeatNeat moves {n} song one by one.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
    fields={"n": "number"},
    plural="BeatNeat moves {n} songs one by one.",
)

LISTS_STOP_COUNT = Message(
    "tools.playlists.stop_count",
    "The change stopped with {n} song in the playlist.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
    fields={"n": "number"},
    plural="The change stopped with {n} songs in the playlist.",
)

LISTS_AFTER_PREVIEW = Message(
    "tools.playlists.after_preview",
    "The playlist changed after the preview. Nothing was written.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_PREVIEW_AGAIN = Message(
    "tools.playlists.preview_again",
    "Preview it again to see the new order.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_NOT_STARTED = Message(
    "tools.playlists.not_started",
    "Stopped before this playlist. Nothing in it was changed.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_LOST_TRACK = Message(
    "tools.playlists.lost_track",
    "BeatNeat lost track of this playlist while it was being changed. Look at it before you "
    "change it again.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

LISTS_CHANGE_FAILED = Message(
    "tools.playlists.change_failed",
    "BeatNeat could not change this playlist. Nothing was written.",
    "Playlists. Wording shown when arranging playlists or reviewing an interrupted change.",
)

JRIVER_NO_CHANGE = Message(
    "tools.servers.jriver_no_change",
    "BeatNeat could not find this JRiver change in Activity.",
    "A request to undo a change that is no longer available.",
)

KODI_NO_CHANGE = Message(
    "tools.servers.kodi_no_change",
    "BeatNeat could not find this Kodi change in Activity.",
    "A request to undo a change that is no longer available.",
)

PLEX_LOCK_UNKNOWN = Message(
    "tools.plex.lock_unknown",
    "BeatNeat doesn't know whether it was locked before. That field stays as it is.",
    "Undo of Plex fields in Activity.",
)

PLEX_LOCK_LEFT = Message(
    "tools.plex.lock_left",
    "Plex fields left unchanged or unverified: {fields}.",
    "Undo of Plex fields in Activity.",
    fields={"fields": "text"},
)

PLEX_LOCK_UNCONFIRMED = Message(
    "tools.plex.lock_unconfirmed",
    "Plex did not confirm the item and its field locks.",
    "Plex did not supply a reliable field copy or confirm the change.",
)

PLEX_LOCK_DONE = Message(
    "tools.plex.lock_done",
    "Plex confirmed the previous values and locks.",
    "Undo of Plex fields in Activity.",
)

PLEX_LOCK_QUESTION = Message(
    "tools.plex.lock_question",
    "Undo restores the previous Plex values and removes only locks BeatNeat added. "
    "Later edits, covers and merges stay as they are.",
    "Undo of Plex fields in Activity.",
)

LIST_BUILD_UPDATE = Message(
    "tools_plex.list_build_update", "Build or update", "Tools, list build update."
)

LIST_CHECK_REPEATS = Message(
    "tools_plex.list_check_repeats", "Check Plex repeats", "Tools, list check repeats."
)

LIST_REPEAT_RULES = Message(
    "tools_plex.list_repeat_rules", "Plex repeat settings", "Tools, list repeat rules."
)

LIST_THEN = Message("tools_plex.list_then", "Then by", "Tools, list then.")

LIST_NO_SECOND = Message("tools_plex.list_no_second", "No second field", "Tools, list no second.")

LIST_DESTINATION = Message(
    "tools_plex.list_destination", "1 · Destination", "Tools, list destination."
)

LIST_NEW_ORDER = Message(
    "tools_plex.list_new_order", "Change default order", "Tools, list new order."
)

LIST_PICK_FIELD = Message(
    "tools_plex.list_pick_field", "Choose a field from the list.", "Tools, list pick field."
)

SYNC_EXCLUDED = Message("tools_plex.sync_excluded", "Excluded fields", "Tools, sync excluded.")

SYNC_REFRESH_WARNING = Message(
    "tools_plex.sync_refresh_warning",
    "A Plex refresh can change excluded fields. Check the comparison afterwards.",
    "Tools, sync refresh warning.",
)

SYNC_CHANGED_OUTSIDE = Message(
    "tools_plex.sync_changed_outside",
    "Excluded fields changed in Plex",
    "Tools, sync changed outside.",
)

SYNC_STILL_DIFFERENT = Message(
    "tools_plex.sync_still_different",
    "Excluded fields still differ",
    "Tools, sync still different.",
)

SYNC_LINKED_COVERS = Message(
    "tools_plex.sync_linked_covers", "Tracks sharing album covers", "Tools, sync linked covers."
)

LIST_SOURCE = Message("tools_plex.list_source", "2 · Source", "Tools, list source.")

LIST_ALL_RULES = Message(
    "tools_plex.list_all_rules", "3 · Rules · all must match", "Tools, list all rules."
)

LIST_RULE_ORDER = Message("tools_plex.list_rule_order", "4 · Order", "Tools, list rule order.")
