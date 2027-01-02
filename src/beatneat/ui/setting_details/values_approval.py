"""Explanations of the kept album's follow-up and of files named as another format.

0.8.x (unreleased; part C, values that match their approval): what Full Auto does with a
proposal's album it kept while writing only the title and artist (``kept_release_follow_up``),
and whether a file whose content is another format than its extension is renamed
(``content_mismatch_files``).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

DETAILS: dict[str, SettingDetails] = {
    "kept_release_follow_up": SettingDetails(
        decides=(
            "What happens after Full Auto writes only a track's title, artist and composer and "
            "keeps its album, album artist, date, genre, producer and publisher, because the "
            "evidence proved the recording but not the album research proposed (Moderate "
            "evidence: write confident fields). Such an approval is recorded as keeping the "
            "file's album, and research's proposal stays a proposal; this setting says whether "
            "that proposal goes back to Review at once."
        ),
        options=(
            choice(
                "review",
                "Send its proposal back to Review · Recommended",
                "Right after the write, a proposal whose album the album-choice rules choose over "
                "the kept one (the file sits on a compilation, a later album or a single the "
                "rules replace) appears in Review with the reason in its Why area. Nothing is "
                "written until it is approved; Full Auto may then take it under its usual rules. "
                "A kept album the rules keep (an original soundtrack, the earlier album) stays.",
            ),
            choice(
                "audit_only",
                "List it in the audit only",
                "Nothing goes back to Review by itself; Checking approvals against writes "
                "lists the kept albums and `review.approval_divergence.reopen` sends the ones "
                "you choose back to Review.",
            ),
        ),
        default=(
            "Send its proposal back to Review: an album Full Auto could not prove should be "
            "decided, not forgotten, and Review only queues a proposal."
        ),
        example=(
            "Herman's Hermits 'There's a Kind of Hush' sat on the Various Artists compilation "
            "'Heartbreakers, Vol. 2'; Full Auto wrote the title and artist and kept the "
            "compilation, and research's original album 'There's a Kind of Hush All Over the "
            "World' (1967) goes back to Review."
        ),
        interactions=(
            "Only with Moderate evidence = write confident fields (Hold leaves the whole "
            "track for Review). Which album wins follows the album-choice rules "
            "(`album_choice_*`). A manual approval is the reviewer's own and is never sent "
            "back."
        ),
        when_to_change=(
            "Choose List it in the audit only to decide the kept albums in batches with the "
            "audit and its reopen instead of one by one in Review."
        ),
        safety=(
            "Nothing is written by either choice: a proposal sent back to Review waits for an "
            "approval, and the reopen can be undone while it waits."
        ),
    ),
    "content_mismatch_files": SettingDetails(
        decides=(
            "Whether a file whose bytes are another format than its extension names (MP4/AAC "
            "under an .mp3 name, FLAC, Ogg, WMA or APE likewise) is renamed to its content's "
            "extension in the same folder. No writer writes such a file under its wrong name, "
            "so its tags cannot be written until it is renamed. Finding files named as "
            "another format lists them; rename to match the format and Tools > Files and sound > "
            "Files named as another format rename them. A Matroska file named .mp3 is renamed "
            "to .mka here, whatever Matroska: rename audio-only WebM and MKV to .mka says, and "
            "only when every track is audio: a Matroska video keeps its name."
        ),
        options=(
            choice(
                "rename",
                "Rename to its content's extension · Recommended",
                "The rename tool renames such a file (never over an existing file): a verified "
                "backup, the journal and Undo; its Plex playlist entries, stars, plays, "
                "collections and labels follow it to its new Plex item; it is scanned again as "
                "its real format. A writer that refuses it names the tool; Full Auto renames it "
                "when it meets it and writes its tags on its next pass.",
            ),
            choice(
                "leave",
                "Leave it as it is",
                "Nothing renames such a file; writers keep refusing it with the extension it "
                "needs, and the rename tool refuses it too.",
            ),
        ),
        default=(
            "Rename to its content's extension: its tags cannot be written otherwise, and only "
            "the name changes."
        ),
        example=(
            "Conway Twitty 'Don't Cry Joni' is AAC audio in an MP4 container under an .mp3 name; "
            "renamed to '27 Don't Cry Joni.m4a' it is read and written as MP4."
        ),
        interactions=(
            "MPEG Layer II audio under an .mp3 name follows MPEG Layer II under .mp3 "
            "(converted to a real MP3) and is never renamed here. The Plex carry follows "
            "Playlists and Ratings and plays. Backups go to Backup directory."
        ),
        when_to_change=(
            "Choose Leave it as it is when another program needs these files under their "
            "current names."
        ),
        safety=(
            "Only the name changes: the audio and tags are byte-identical, a verified backup is "
            "kept and Undo restores the former name."
        ),
    ),
}

__all__ = ["DETAILS"]
