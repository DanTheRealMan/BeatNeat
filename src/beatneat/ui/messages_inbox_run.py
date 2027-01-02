"""Inbox check and progress messages."""

from beatneat.messages import Message

INBOX_RUN_ALBUM = Message(
    "inbox.run.album",
    "Check the album before filing these songs.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_ALBUM_WAIT = Message(
    "inbox.run.album_wait",
    "Waiting for the rest of the album.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_AWAY = Message(
    "inbox.run.away", "The folder is not reachable.", "Inbox. Why a song or folder is waiting."
)
INBOX_RUN_CHANGED = Message(
    "inbox.run.changed",
    "The song changed. Check it again.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_COPY = Message(
    "inbox.run.copy", "Check which copy to keep.", "Inbox. Why a song or folder is waiting."
)
INBOX_RUN_COPY_RECOVERY = Message(
    "inbox.run.copy_recovery",
    "BeatNeat could not finish the replacement or put the song back. "
    "Check {song}, {copy} and the recovery folder.",
    "Inbox. Why a song or folder is waiting.",
    fields={"song": "text", "copy": "text"},
)
INBOX_RUN_COVER = Message(
    "inbox.run.cover", "Check the cover for this song.", "Inbox. Why a song or folder is waiting."
)
INBOX_RUN_DAILY_LIMIT = Message(
    "inbox.run.daily_limit",
    "This folder has more songs than you allowed for one day.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_DESTINATION = Message(
    "inbox.run.destination",
    "Check the new name and folder.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_FAILED = Message(
    "inbox.run.failed",
    "BeatNeat could not finish this song.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_FAILURES = Message(
    "inbox.run.failures",
    "Several songs failed. Check them before you continue.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_WRITE_INTERRUPTED = Message(
    "inbox.run.write_interrupted",
    "Saving stopped. Check the song and its recovery copy before continuing.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_INTERRUPTED = Message(
    "inbox.run.interrupted",
    "Check what was saved before continuing.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_LARGE = Message(
    "inbox.run.large",
    "This album is too large for one run.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_PERMISSION = Message(
    "inbox.run.permission",
    "Check the permission for this folder.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_PERSON = Message(
    "inbox.run.person", "You paused this folder.", "Inbox. Why a song or folder is waiting."
)
INBOX_RUN_PLAYLIST = Message(
    "inbox.run.playlist",
    "Check the playlist in the other program.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_PLAYLIST_PROGRAM = Message(
    "inbox.run.playlist_program",
    "Choose a program for the playlist.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_PLAYLIST_AWAY = Message(
    "inbox.run.playlist_away",
    "BeatNeat leaves entries it couldn't check in the playlist.",
    "Inbox. Undo when the server is unavailable.",
)
INBOX_RUN_PLAYLIST_FOLDER = Message(
    "inbox.run.playlist_folder",
    "Choose a folder for the playlist file.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_PLAYLIST_STAYS = Message(
    "inbox.run.playlist_stays",
    "The playlist changed. BeatNeat left any entries it could not identify.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_PLAYLIST_RETRY = Message(
    "inbox.run.playlist_retry",
    "Waiting for the program to find this song.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_PREPARED = Message(
    "inbox.run.prepared",
    "The songs are ready for review.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_REPAIR = Message(
    "inbox.run.repair", "Check the repair for this song.", "Inbox. Why a song or folder is waiting."
)
INBOX_RUN_REVIEW = Message(
    "inbox.run.review",
    "Check the choices for this song.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_SCREEN = Message(
    "inbox.run.screen", "Waiting for full screen to end.", "Inbox. Why a song or folder is waiting."
)
INBOX_RUN_SOURCE = Message(
    "inbox.run.source",
    "The music source did not answer. Check the song.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_SOURCE_RETRY = Message(
    "inbox.run.source_retry",
    "Waiting for a reply from the music source.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_SPACE = Message(
    "inbox.run.space",
    "Check the space in the recovery folder.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_UNKNOWN = Message(
    "inbox.run.unknown",
    "This folder can only prepare songs. BeatNeat does not know one of its steps.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_DAMAGED = Message(
    "inbox.run.damaged",
    "This file is damaged. BeatNeat left it as it is.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_OFFLINE = Message(
    "inbox.run.offline",
    "Online lookup is off. BeatNeat only prepares these songs.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_ARRIVING = Message(
    "inbox.run.arriving",
    "The song is still arriving.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_IN_USE = Message(
    "inbox.run.in_use",
    "Another program has this file open.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_EMPTY = Message(
    "inbox.run.empty",
    "The file is empty. Copy it again.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_UNFINISHED = Message(
    "inbox.run.unfinished",
    "The download is not finished.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_ARCHIVE = Message(
    "inbox.run.archive",
    "Unpack this file to add its songs.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_VIDEO = Message(
    "inbox.run.video",
    "BeatNeat leaves videos where they are.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_OTHER = Message(
    "inbox.run.other",
    "BeatNeat leaves this file where it is.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_TOGETHER = Message(
    "inbox.run.together",
    "These songs went into a playlist together. Undo the whole run.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_UNDO = Message(
    "inbox.run.undo",
    "BeatNeat could not put this song back. Check it in Activity.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_MOVED = Message(
    "inbox.run.moved",
    "The music folder moved after this. BeatNeat can't undo changes from before it moved.",
    "Inbox. Why a song can't be undone any more.",
)

INBOX_RUN_NO_MATCH = Message(
    "inbox.run.no_match", "No source knows this song.", "Inbox. Why a song or folder is waiting."
)
INBOX_RUN_UNCERTAIN = Message(
    "inbox.run.uncertain",
    "The sources could not confirm this song.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_TWO_ARTISTS = Message(
    "inbox.run.two_artists",
    "Two artists have a song with this name.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_TWO_VERSIONS = Message(
    "inbox.run.two_versions",
    "Two versions of this song fit.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_VERSION = Message(
    "inbox.run.version",
    "The proposed version differs from the one in the file.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_ARTIST = Message(
    "inbox.run.artist",
    "The proposed artist differs from the artist in the file.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_RELEASE = Message(
    "inbox.run.release",
    "The sources could not confirm the album.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_DATE = Message(
    "inbox.run.date",
    "The sources disagree about the release date.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_BETTER = Message(
    "inbox.run.better",
    "You already have this song. The new one sounds better.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_OLD_BETTER = Message(
    "inbox.run.old_better",
    "You already have this song. Your copy sounds better.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_EQUAL = Message(
    "inbox.run.equal",
    "You already have this song. Both are equally good.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_UNCLEAR = Message(
    "inbox.run.unclear",
    "BeatNeat could not tell which copy sounds better.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_SEVERAL_COPIES = Message(
    "inbox.run.several_copies",
    "There are several copies of this song in your library.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_OTHER_LENGTH = Message(
    "inbox.run.other_length",
    "The two copies have different lengths.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_LENGTH_UNKNOWN = Message(
    "inbox.run.length_unknown",
    "BeatNeat could not compare the lengths of the two copies.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_WHOLE_ALBUM = Message(
    "inbox.run.whole_album",
    "BeatNeat needs your help to keep the album together.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_RECYCLE_BIN = Message(
    "inbox.run.recycle_bin",
    "BeatNeat cannot undo a move to the Windows Recycle Bin.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_COPY_CHECK = Message(
    "inbox.run.copy_check",
    "BeatNeat could not check whether you already have this song.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_SAME_DELIVERY = Message(
    "inbox.run.same_delivery",
    "Another copy of this song arrived in the same Inbox.",
    "Inbox. Why a song or folder is waiting.",
)

INBOX_RUN_LOSSLESS_FOR_LOSSY = Message(
    "inbox.run.lossless_for_lossy",
    "The other copy would replace a lossless recording.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_NOT_CHECKED = Message(
    "inbox.run.not_checked",
    "The new copy still needs a sound check.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_SOUND_CHANGED = Message(
    "inbox.run.sound_changed",
    "The sound of one copy has been changed.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_DAMAGED_COPY = Message(
    "inbox.run.damaged_copy",
    "One of the copies is damaged.",
    "Inbox. Why a song or folder is waiting.",
)
INBOX_RUN_WEAK_PROOF = Message(
    "inbox.run.weak_proof",
    "BeatNeat could not confirm that these are the same recording.",
    "Inbox. Why a song or folder is waiting.",
)

INBOX_RUN_CONVERT = Message(
    "inbox.run.convert",
    "Convert this song to FLAC first.",
    "Inbox. A song that cannot hold the tags in its current format.",
)

REVIEW_QUESTIONS = {
    "lossless_conversion": INBOX_RUN_CONVERT,
    "no_match": INBOX_RUN_NO_MATCH,
    "uncertain": INBOX_RUN_UNCERTAIN,
    "two_artists": INBOX_RUN_TWO_ARTISTS,
    "two_versions": INBOX_RUN_TWO_VERSIONS,
    "version": INBOX_RUN_VERSION,
    "artist": INBOX_RUN_ARTIST,
    "release": INBOX_RUN_RELEASE,
    "date": INBOX_RUN_DATE,
    "proposal_names_another_version": INBOX_RUN_VERSION,
    "source_version_context_conflict": INBOX_RUN_VERSION,
    "proposal_names_another_act": INBOX_RUN_ARTIST,
    "identity_conflict_fingerprint": INBOX_RUN_ARTIST,
    "proposal_without_release": INBOX_RUN_RELEASE,
    "date_choice_required": INBOX_RUN_DATE,
    "duration_mismatch": INBOX_RUN_DAMAGED,
    "library_copies_disagree": INBOX_RUN_SEVERAL_COPIES,
    "moderate_evidence_skipped": INBOX_RUN_UNCERTAIN,
}

ANSWER_CONTINUE = Message(
    "inbox.answer.continue",
    'Choose "Decide later", then "Continue" in the Inbox folder.',
    "Inbox. How to resume a stopped folder from Compare.",
)
ANSWER_LIBRARY_SHORT = Message(
    "inbox.answer.library_short",
    'Then "{album}" in your library would be one song short. '
    'Choose "The old ones" for the tags, or keep both.',
    "Inbox. Answering a question about a copy.",
    fields={"album": "text"},
)
ANSWER_DELIVERY_SHORT = Message(
    "inbox.answer.delivery_short",
    "Then the new album would be one song short. Keep both, or decide about the album first.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_ALBUM_FOLDER = Message(
    "inbox.answer.album_folder",
    "The new song would go into another folder and split the album. Keep both.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_ALBUM_UNCERTAIN = Message(
    "inbox.answer.album_uncertain",
    "BeatNeat cannot check every song on this album. Check the files or keep both.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_REPLACE = Message(
    "inbox.answer.replace",
    "{new} goes to {folder} as {target}.",
    "Inbox. Answering a question about a copy.",
    fields={"new": "text", "folder": "text", "target": "text"},
)
ANSWER_RECOVERY = Message(
    "inbox.answer.recovery",
    "{file} goes to the recovery folder.",
    "Inbox. Answering a question about a copy.",
    fields={"file": "text"},
)
ANSWER_LEAVE = Message(
    "inbox.answer.leave",
    "{old} keeps its tags and cover.",
    "Inbox. Answering a question about a copy.",
    fields={"old": "text"},
)
ANSWER_BOTH = Message(
    "inbox.answer.both",
    "Each copy keeps its own tags and cover. "
    "Library copies keep their playlists, rating and plays.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_OLD_TAGS = Message(
    "inbox.answer.old_tags",
    "Use the library tags. Fill gaps from the new file.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_NEW_TAGS = Message(
    "inbox.answer.new_tags",
    "Use the new tags.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_GAPS = Message(
    "inbox.answer.gaps",
    "Use the new tags. Fill gaps from the library copy.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_OLD_ART = Message(
    "inbox.answer.old_art",
    "Use the library cover.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_NEW_ART = Message(
    "inbox.answer.new_art",
    "Keep the cover from the new file.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_NO_ART = Message(
    "inbox.answer.no_art",
    "Neither file has a cover.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_CARRY = Message(
    "inbox.answer.carry",
    "Playlist places, rating and plays follow the kept recording. Lyrics files follow their song.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_STARS_GO = Message(
    "inbox.answer.stars_go",
    "Playlist places follow the kept recording. The rating and plays that a player saved in the "
    "other file go to the recovery folder with it.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_OLD_STARS = Message(
    "inbox.answer.old_stars",
    "A player saved a rating or plays in the library copy. BeatNeat cannot move them to the new "
    "file here. Keep that copy or keep both.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_NEW_STARS = Message(
    "inbox.answer.new_stars",
    "A player saved a rating or plays in the new file. The library copy does not have them. "
    "Choose what to keep.",
    "Inbox. A waiting song.",
)
ANSWER_BACKUP = Message(
    "inbox.answer.backup",
    "BeatNeat checks the backup first. Undo in Activity restores the files.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_OTHER = Message(
    "inbox.answer.other",
    "These may be different recordings. Keep both or check them in the library.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_LOCKED = Message(
    "inbox.answer.locked",
    "A copy is protected. Check it in Duplicates.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_SERVER = Message(
    "inbox.answer.server",
    "BeatNeat cannot verify this change with the media server. "
    "Check automatic updates or keep both.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_NAME = Message(
    "inbox.answer.name",
    "BeatNeat could not verify that the library copy can give up this name. "
    "Keep that copy or keep both.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_STALE = Message(
    "inbox.answer.stale",
    "The comparison changed or expired. Open Compare again.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_APPLY = Message(
    "inbox.answer.apply",
    'This folder has no permission to continue. Choose "Permission…" in the folder, or open '
    "the proposal in Review and use Apply.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_TROUBLE = Message(
    "inbox.answer.trouble",
    "BeatNeat cannot safely move the files, lyrics or playlist places. "
    "Check the files and try again.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_MORE = Message(
    "inbox.answer.more",
    "Several copies matched. Keep them all or check them in Duplicates.",
    "Inbox. Answering a question about a copy.",
)
ANSWER_ONE_MATCH = Message(
    "inbox.answer.one_match",
    "This choice needs just one match.",
    "Inbox. Why an answer is unavailable when several copies match.",
)

ANSWER_COUNT = Message(
    "inbox.answer.count",
    "Waiting for this choice in this folder · {count}",
    "Inbox. Answering a question about a copy.",
    fields={"count": "text"},
)
ANSWER_OPEN = Message("inbox.answer.open", "Open proposal", "Inbox. A song in Review.")
ANSWER_SETTINGS = Message("inbox.answer.settings", "Folder settings", "Inbox. A waiting song.")
ANSWER_LIBRARY = Message("inbox.answer.library", "Show in Library", "Inbox. A waiting song.")

COPY_QUESTIONS = {
    "delivery_short": ANSWER_DELIVERY_SHORT,
    "album_folder": ANSWER_ALBUM_FOLDER,
    "album_uncertain": ANSWER_ALBUM_UNCERTAIN,
    "locked": ANSWER_LOCKED,
    "other_song": ANSWER_OTHER,
    "other_album": ANSWER_OTHER,
    "same_name": ANSWER_NAME,
    "old_stars": ANSWER_OLD_STARS,
    "new_stars": ANSWER_NEW_STARS,
    "better": INBOX_RUN_BETTER,
    "old_better": INBOX_RUN_OLD_BETTER,
    "equal": INBOX_RUN_EQUAL,
    "unclear": INBOX_RUN_UNCLEAR,
    "several_copies": INBOX_RUN_SEVERAL_COPIES,
    "other_length": INBOX_RUN_OTHER_LENGTH,
    "length_unknown": INBOX_RUN_LENGTH_UNKNOWN,
    "whole_album": INBOX_RUN_WHOLE_ALBUM,
    "recycle_bin": INBOX_RUN_RECYCLE_BIN,
    "copy_check": INBOX_RUN_COPY_CHECK,
    "same_delivery": INBOX_RUN_SAME_DELIVERY,
    "lossless_for_lossy": INBOX_RUN_LOSSLESS_FOR_LOSSY,
    "weak_proof": INBOX_RUN_WEAK_PROOF,
    "not_checked": INBOX_RUN_NOT_CHECKED,
    "damaged": INBOX_RUN_DAMAGED_COPY,
    "sound_changed": INBOX_RUN_SOUND_CHANGED,
}

REASONS = {
    "album": INBOX_RUN_ALBUM,
    "album_wait": INBOX_RUN_ALBUM_WAIT,
    "away": INBOX_RUN_AWAY,
    "changed": INBOX_RUN_CHANGED,
    "copy": INBOX_RUN_COPY,
    "copy_recovery": INBOX_RUN_INTERRUPTED,
    "cover": INBOX_RUN_COVER,
    "daily_limit": INBOX_RUN_DAILY_LIMIT,
    "destination": INBOX_RUN_DESTINATION,
    "failed": INBOX_RUN_FAILED,
    "failures": INBOX_RUN_FAILURES,
    "interrupted": INBOX_RUN_INTERRUPTED,
    "write_interrupted": INBOX_RUN_WRITE_INTERRUPTED,
    "large": INBOX_RUN_LARGE,
    "moved": INBOX_RUN_MOVED,
    "permission": INBOX_RUN_PERMISSION,
    "person": INBOX_RUN_PERSON,
    "playlist": INBOX_RUN_PLAYLIST,
    "playlist_folder": INBOX_RUN_PLAYLIST_FOLDER,
    "playlist_program": INBOX_RUN_PLAYLIST_PROGRAM,
    "playlist_retry": INBOX_RUN_PLAYLIST_RETRY,
    "playlist_stays": INBOX_RUN_PLAYLIST_STAYS,
    "prepared": INBOX_RUN_PREPARED,
    "repair": INBOX_RUN_REPAIR,
    "review": INBOX_RUN_REVIEW,
    "screen": INBOX_RUN_SCREEN,
    "source": INBOX_RUN_SOURCE,
    "source_retry": INBOX_RUN_SOURCE_RETRY,
    "space": INBOX_RUN_SPACE,
    "unknown": INBOX_RUN_UNKNOWN,
    "damaged": INBOX_RUN_DAMAGED,
    "offline": INBOX_RUN_OFFLINE,
    "arriving": INBOX_RUN_ARRIVING,
    "in_use": INBOX_RUN_IN_USE,
    "empty": INBOX_RUN_EMPTY,
    "unfinished": INBOX_RUN_UNFINISHED,
    "archive": INBOX_RUN_ARCHIVE,
    "video": INBOX_RUN_VIDEO,
    "other": INBOX_RUN_OTHER,
    "together": INBOX_RUN_TOGETHER,
    "undo": INBOX_RUN_UNDO,
}
