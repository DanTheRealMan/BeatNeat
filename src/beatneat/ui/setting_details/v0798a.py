"""Explanations of the duplicate-removal user-data settings.

A duplicate removal checks whether the removed copy is in a collection, was rated, played or
tagged, and gives that user data to the copy it keeps, so nothing a listener added is lost when the
lesser copy is removed: which retained copy receives it, and how ratings, play counts, Plex tags
and file rating frames merge. Rows: ``ui/v0798a_settings.py``.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

_SAFE = (
    "Nothing is ever deleted: removed copies go to the Windows Recycle Bin or verified "
    "managed recovery. Every carry is journaled (`duplicate_user_data_events`) with what the "
    "removed copy and the retained copy held, and undone by Undo duplicate removal and "
    "Restore files; a rating-frame write goes through the metadata transaction (verified "
    "backup, staged copy, verification, preservation invariant)."
)
_EXAMPLE = (
    'Panic! at the Disco "High Hopes": the copy in X:\\Audio\\Unsorted has 7 plays in Plex, '
    "the better copy in another folder none; both are local:// items, so Plex keeps the plays "
    "with the removed item and deletes them when it empties its trash."
)

DETAILS: dict[str, SettingDetails] = {
    "duplicate_copies_carry_user_data": SettingDetails(
        decides=(
            "Whether a duplicate removal (the duplicate removal preview and confirmation, the "
            "planned batches, the re-audit's swaps) reads each removed copy's user data and "
            "gives it to the copy it keeps: its Plex rating, play count and last-played time, "
            "skips, collections, labels and user-edited moods and genres, and its file rating "
            "and play-count frames (POPM, PCNT, RATING, FMPS). Plex keys ratings and plays by "
            "the item's guid: copies matched to one plex:// guid share them, local:// items "
            "and differently matched copies do not, and Plex deletes them with the removed "
            "item."
        ),
        options=(
            choice(
                "carry_or_refuse",
                "Carry it, or refuse the group · Recommended",
                "What each removed copy holds is recorded in its removal journal and carried to "
                "the retained copy before the copy is removed. A group whose user data cannot "
                "be carried is refused with the reason: Plex does not answer "
                "(`user_data_unreadable`), the retained copy is not in Plex "
                "(`user_data_target_not_in_plex`), a copy's frames cannot be read "
                "(`user_data_file_unreadable`) or the retained copy cannot be written "
                "(`user_data_write_refused`); a carry that fails during the removal keeps the "
                "group's copies (`user_data_carry_failed`).",
            ),
            choice(
                "carry_best_effort",
                "Carry what can be carried",
                "Carries what it can and removes the group anyway; what was not carried is "
                "listed in the preview and the result (the removal journal still records what "
                "the removed copy held).",
            ),
            choice(
                "off",
                "Do not carry user data",
                "Nothing is read or carried; Plex keeps a removed item's rating and plays only "
                "when the kept copy shares its guid.",
            ),
        ),
        default=(
            "Carry it, or refuse the group: a duplicate removal never loses user data; a group "
            "whose data cannot be carried is refused, as the playlist carry refuses one with "
            "`playlists_unreadable`."
        ),
        example=_EXAMPLE
        + " With this setting the 7 plays are scrobbled onto the kept copy before the removal.",
        interactions=(
            "Which retained copy receives it: Duplicate copies: user data target; how "
            "ratings, plays, tags and frames merge: Duplicate copies: ratings, Duplicate "
            "copies: play counts, Duplicate copies: Plex tags, Duplicate copies: rating "
            "frames. Plex must be enabled and mapped (Plex integration, Windows music root, "
            "Plex server root) for Plex user data; file frames need a backup folder. A "
            "frames-only write keeps its backup under Frames-only write backups. Past "
            "removals: Finding lost ratings and plays. JRiver and Kodi follow it for their own "
            "ratings and plays after a removal: their changes wait, the removal never does."
        ),
        when_to_change=(
            "Choose Carry what can be carried for a run while Plex is down when losing a few "
            "plays is acceptable; Off only when removed copies' ratings, plays and tags should "
            "not follow the kept copy."
        ),
        safety=_SAFE,
    ),
    "duplicate_copies_user_data_target": SettingDetails(
        decides=(
            "Which retained copy receives a removed copy's user data when a removal keeps two "
            "(the best lossless and the best lossy copy, Duplicate copies: formats) or keeps "
            "a whole album's copy beside a better loose copy."
        ),
        options=(
            choice(
                "playlist_target",
                "The copy the playlist entries go to · Recommended",
                "The same retained copy Duplicate copies: playlist target gives the removed "
                "copy's playlist entries (default: the best lossless copy), so the copy a "
                "playlist plays also has the stars and plays.",
            ),
            choice(
                "same_class",
                "The copy it was removed for",
                "The retained copy of the removed copy's own format class (the copy the "
                "removal named for it): an MP3's plays go to the kept MP3.",
            ),
        ),
        default=(
            "The copy the playlist entries go to: one copy holds the removed copy's playlist "
            "entries, rating and plays."
        ),
        example=(
            "A removed 128 kbps MP3 with 4 stars, kept FLAC and kept 320 kbps MP3: the "
            "playlist target (lossless) gives the stars to the FLAC; The copy it was removed "
            "for gives them to the 320 kbps MP3."
        ),
        interactions=(
            "Duplicate copies: playlist target chooses the playlist target. Between tag "
            "systems (an MP3's POPM onto a FLAC) the frames carry as FMPS frames (Duplicate "
            "copies: rating frames)."
        ),
        when_to_change="Choose The copy it was removed for to keep each format's data apart.",
        safety=_SAFE,
    ),
    "duplicate_copies_user_data_rating": SettingDetails(
        decides=(
            "Which rating the retained copy ends with when the removed copy was rated: in Plex "
            "(`userRating`, stars x 2) and in each player's file rating frame."
        ),
        options=(
            choice(
                "prefer_kept",
                "Keep the kept copy's rating · Recommended",
                "A rating the retained copy already has stays; the removed copy's rating is "
                "given only where the retained copy has none (in Plex, and per player in the "
                "file frames).",
            ),
            choice(
                "prefer_highest",
                "The higher rating",
                "The higher of the two ratings (in Plex; per player in the file frames).",
            ),
            choice(
                "prefer_removed",
                "The removed copy's rating",
                "The removed copy's rating replaces the retained copy's.",
            ),
        ),
        default=(
            "Keep the kept copy's rating: a rating the kept copy already has stays, and an "
            "unrated kept copy takes the removed copy's, so no rating is lost."
        ),
        example=(
            "A removed copy rated 4 stars (8) and a kept copy rated 3 stars (6): Keep gives 3, "
            "The higher and The removed copy's give 4; an unrated kept copy gets 4 either way."
        ),
        interactions=(
            "Read by the removal's carry and by `library.duplicates.user_data.restore.*`; undo "
            "puts the retained copy's rating back when it still has the carried one."
        ),
        when_to_change="Choose The higher when the removed copies were the ones you rated.",
        safety=_SAFE,
    ),
    "duplicate_copies_user_data_play_counts": SettingDetails(
        decides=(
            "How the removed copy's play count merges into the retained copy's: in Plex "
            "(`viewCount`) and in the file play counters (PCNT, POPM's counter, FMPS_Playcount)."
        ),
        options=(
            choice(
                "add",
                "Add the plays of both copies · Recommended",
                "The retained copy's count plus the removed copy's (the plays happened on either "
                "copy; copies that share a Plex guid count once). Plex has no setter: each play "
                "is one `/:/scrobble` (at most 1,000 per retained copy) and Plex sets the "
                "last-played time to the carry's time; the removed copy's own time stays in the "
                "journal.",
            ),
            choice(
                "highest",
                "The larger count",
                "The retained copy's count is raised to the larger of the two.",
            ),
            choice("off", "Off", "Play counts are not carried (the journal still records them)."),
        ),
        default="Add the plays of both copies: no play is lost.",
        example=_EXAMPLE + " Add gives the kept copy 7 plays (0 + 7); The larger gives 7 too.",
        interactions=(
            "Undo sets the count back: `/:/unscrobble`, then one `/:/scrobble` per play the copy "
            "had of its own (plays made after the carry are kept); its last-played time becomes "
            "the undo's time."
        ),
        when_to_change="Choose Off when Plex's last-played times matter more than the counts.",
        safety=_SAFE,
    ),
    "duplicate_copies_user_data_tags": SettingDetails(
        decides=(
            "Which Plex tags of the removed copy's item the retained copy's item receives. "
            "Collections and labels are always a listener's; moods and genres are often the "
            "agent's or the file's own, and Plex marks the ones a listener edited by locking the "
            "field."
        ),
        options=(
            choice(
                "user_added",
                "Collections, labels and user-edited moods and genres · Recommended",
                "Collections and labels always; moods and genres when Plex marks the field as "
                "user-edited (locked). A Plex database backup cannot say which mood a listener "
                "added, so from a backup only collections and labels.",
            ),
            choice("collections_labels", "Collections and labels only", "No mood or genre."),
            choice(
                "all",
                "Every collection, label, mood and genre",
                "Every such tag the retained copy lacks, agent-provided ones too.",
            ),
            choice("off", "Off", "No Plex tag is carried."),
        ),
        default="Collections, labels and user-edited moods and genres: a listener's tags only.",
        example=(
            'A removed copy in the collection "Road Trip" with the label "Party" and a locked '
            'mood "Upbeat": all three are added to the kept copy\'s item; an agent mood '
            '"Energetic" (field not locked) is not.'
        ),
        interactions=(
            "Styles live on Plex albums and artists, not tracks, and are never carried (the "
            "audit lists them). Adding a tag locks the field; undo removes the added tags and "
            "restores the lock."
        ),
        when_to_change="Choose All only when the agent's moods should follow the copy too.",
        safety=_SAFE,
    ),
    "duplicate_copies_user_data_file_frames": SettingDetails(
        decides=(
            "Whether the rating and play-count frames players store in the file (Windows Media "
            "Player and MediaMonkey POPM, PCNT, foobar2000 RATING, FMPS_Rating and "
            "FMPS_Playcount; Vorbis RATING; MP4 rate; WMA WM/SharedUserRating) are carried to the "
            "retained copy. MP4's rtng atom is the iTunes content advisory, never a rating."
        ),
        options=(
            choice(
                "same_or_fmps",
                "Same format by player; others as FMPS · Recommended",
                "Between copies of one tag system each player's frame is carried as it is (a "
                "frame the retained copy lacks is added; one it has merges by the rating and "
                "play-count settings); between tag systems (an MP3's POPM onto a FLAC) the "
                "removed copy's best rating and largest play count are written as the retained "
                "format's FMPS frames, the one cross-player standard.",
            ),
            choice(
                "same_format_only",
                "Same format only",
                "Only frames of the same tag system are carried; the others are listed.",
            ),
            choice("off", "Off", "No file frame is read or carried."),
        ),
        default="Same format by player; others as FMPS: no rating frame is lost.",
        example=(
            "A removed MP3 with POPM no@email = 255 (5 stars, 7 plays) and PCNT 7, a kept MP3 "
            "without frames: both frames are written to the kept MP3. A kept FLAC instead gets "
            "FMPS_RATING 1 and FMPS_PLAYCOUNT 7."
        ),
        interactions=(
            "The write is merged into the group's metadata carry when it writes the same "
            "copy, else it is a frames-only write whose backup is kept under Frames-only "
            "write backups set to Keep the backup for Undo (Undo restores the file). Past "
            "removals read the removed copy's frames from managed recovery."
        ),
        when_to_change="Choose Off when no player stores ratings in the files.",
        safety=_SAFE,
    ),
}

__all__ = ["DETAILS"]
