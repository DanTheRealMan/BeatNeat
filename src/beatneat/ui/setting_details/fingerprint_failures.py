"""Explanations of personal words in names and of retried fingerprint failures.

0.8.x (unreleased; part Y, fingerprint failures, unreadable files and personal names): when the
personal words of a file name or title mark the file as a personal recording
(``content_personal_name_words``), and whether a fingerprint failure an older fingerprint engine
made is retried on the current one (``fingerprint_retry_outdated_failures``).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

DETAILS: dict[str, SettingDetails] = {
    "content_personal_name_words": SettingDetails(
        decides=(
            'Words such as "family", "home video" or "voice memo" mark a file as personal, '
            "by default only when it has no readable artist and no album, so a tagged 'Family "
            'Affair\' is still researched. The other personal words are "my son", "my '
            'daughter", "my kids", "home recordings", "voicemail from", "birthday '
            'message" and "school report". A personal recording is kept out of research and '
            "provider lookups and goes to the private grouping Personal Recordings, as Personal "
            "recordings says. A personal folder, the private grouping's own tags and a "
            "voice-recorder file name without readable tags mark a file whatever this says."
        ),
        options=(
            choice(
                "untagged_only",
                "Only for files without tags · Recommended",
                "The words count only for a file with no readable artist and no album (the test "
                "the voice-recorder name rule uses): an untagged 'Family video 2004' or "
                "'Voicemail from Mom' is personal; Sly & the Family Stone's 'Family Affair' or "
                "'In My Daughter's Eyes' with their artist and album tags is music and is "
                "researched.",
            ),
            choice(
                "always",
                "Wherever they appear",
                "The words mark any file whose name or title holds them, tagged or not (the rule "
                "before this setting): 'Running in the Family' and 'Keep It in the Family' are "
                "kept out of research.",
            ),
            choice(
                "off",
                "Never",
                "The words never mark a file; only personal folders, the private grouping's tags "
                "and voice-recorder names do.",
            ),
        ),
        default=(
            "Only for files without tags: on one library the words alone kept 199 commercial "
            "tracks out of research (Sly & the Family Stone, 'Family Affair', 'My Son Calls "
            "Another Man Daddy', The Samples' 'Home Recordings'), while the one real personal "
            "recording there was found by its own tags anyway."
        ),
        example=(
            "'Sly & the Family Stone - Family Affair.mp3' tagged with its artist and album: "
            "researched under the default, skipped as personal under Wherever they appear. "
            "'Family video 2004.mp3' without tags: personal under the default and Wherever they "
            "appear, music under Never."
        ),
        interactions=(
            "Only while Personal recordings detects personal recordings (Private grouping or "
            "Hold); Off detects none whatever this says. The same test decides the research "
            "and identification skip, the content-class audit and the private grouping."
        ),
        when_to_change=(
            "Choose Wherever they appear when your own recordings are tagged with an artist or "
            "album and named with these words; choose Never when no file of yours is a personal "
            "recording."
        ),
        safety=(
            "Nothing is written by this setting: it decides only whether a file is researched "
            "and how the content-class audit groups it; every grouping still goes through Review."
        ),
    ),
    "fingerprint_retry_outdated_failures": SettingDetails(
        decides=(
            "Whether a file whose fingerprint failed under an older version of BeatNeat's "
            "fingerprint chain is fingerprinted again once on the current one. Each attempt "
            "records the chain's version; a failure recorded before versions were kept counts as "
            "older. On one library 210 of 241 such files fingerprinted at once when retried: "
            "their failures predated the error-tolerant decode, and nothing had retried them."
        ),
        options=(
            choice(
                "automatic",
                "Retry automatically · Recommended",
                "Fingerprint missing files (Fingerprint missing files) includes them, and "
                "Identify, Deep Research and Process fingerprint such a file again before "
                'they give up on it, instead of failing "Identification requires a current '
                "fingerprint\". Home's Library health counts them and offers Retry.",
            ),
            choice(
                "ask",
                "Only when asked",
                "Nothing retries them by itself: Library health's Retry, or Fingerprint "
                "missing files with `retry_outdated`, does.",
            ),
            choice(
                "off",
                "Never",
                "Older failures stay failed until you fingerprint those files by name or with "
                "Include failed; Library health does not offer Retry.",
            ),
        ),
        default=(
            "Retry automatically: a retry costs one fingerprint per file, once, and most such "
            "files come back fingerprinted and identifiable."
        ),
        example=(
            "An MP3 whose last frame was cut short behind the tag BeatNeat appended failed on "
            "an older version; retried on the current one, its error-tolerant decode "
            "fingerprints it and research identifies it."
        ),
        interactions=(
            "A failure on the current version is never retried by this setting (only "
            "`include_failed` or naming the file retries it). The retry uses the fingerprint "
            "tool (fpcalc executable) and the decode fallback (Fingerprint decode fallback); "
            "files below Missing fingerprints: skip folders are left out of Fingerprint "
            "missing files."
        ),
        when_to_change=(
            "Choose Only when asked to decide when the retries run (for example on a slow network "
            "share); choose Never to keep old failures as they are."
        ),
        safety=(
            "A fingerprint only reads the file: nothing is written to the audio or tags; each "
            "failure records why the audio cannot be read."
        ),
    ),
    "plex_merge_split_albums_after_writes": SettingDetails(
        decides=(
            "What happens when Plex splits one folder's album into several albums after "
            "BeatNeat's batched writes (the genre repair, tranche writes and the like). Each batch "
            "now keeps a folder whole and its Plex re-sync waits until the whole folder is "
            "written; after the run, the written folders are checked for one folder whose tracks "
            "sit in two or more Plex albums of the same artist and title with agreeing tags."
        ),
        options=(
            choice(
                "automatic",
                "Merge them automatically · Recommended",
                "Such albums are merged into one through Duplicate albums' merge (only that "
                "folder's albums; each merge recorded and verified: one album remains, holding "
                "every track, with its artist and title unchanged).",
            ),
            choice(
                "ask",
                "List them for me to merge",
                "Nothing is merged by itself: the run's result and Home's Library health list "
                "them; Duplicate albums (Tools > Plex and players) merges them when you choose.",
            ),
            choice(
                "off",
                "Leave them",
                "The written folders are not checked; Duplicate albums still finds the splits.",
            ),
        ),
        default=(
            "Merge them automatically: on one library 304 folders were split into 2-4 albums "
            "(48 of them since late October, right after batched writes), and merging one "
            "folder's albums of one artist and title only undoes Plex's mistake."
        ),
        example=(
            "Kitaro 'Dream': ten files with the same album tags, written by the genre repair; "
            "three minutes later Plex listed three new, unmatched albums for that folder. Merged, "
            "it is one album again with every track."
        ),
        interactions=(
            "Only with Plex set up and the write's Plex synchronization on. Albums in "
            "different folders are never merged here (the duplicates pass decides them), nor "
            "a group Duplicate albums would keep separate, nor containers that carry other "
            "artists or titles (the regroup handles those). The stale-frames rewrite keeps "
            "its own setting (Stale-frames rewrite: remaining splits)."
        ),
        when_to_change=(
            "Choose List them for me to merge to look at each split first; choose Leave them when "
            "another tool manages your Plex albums."
        ),
        safety=(
            "Plex has no automatic Undo for a merge: undoing one means splitting the album again "
            "in Plex. Track plays, ratings and playlists are kept, because the tracks stay the "
            "same Plex items; no file is changed."
        ),
    ),
}

__all__ = ["DETAILS"]
