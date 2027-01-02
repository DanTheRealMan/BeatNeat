"""Explanations of Settings > Safety.

Backups and Tag history, the write rehearsal and failure isolation, the credits and
comment-frame restorations, truncated final frames, the recovery location and its capacity
limits, backup cleanup and the desktop's write confirmations.
"""

from __future__ import annotations

from beatneat.ui import messages_write_safety as words
from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on


def question_details(*, display: bool = False) -> SettingDetails:
    from beatneat.messages import Message

    def text(message: Message) -> str:
        return message() if display else message.text

    return SettingDetails(
        title=words.QUESTIONS() if display else "",
        decides=text(words.QUESTIONS_SCOPE),
        options=tuple(
            choice(key, text(label), text(explanation))
            for (key, label), explanation in zip(
                words.QUESTION_CHOICES.items(),
                (
                    words.INDIVIDUAL_INFO,
                    words.ALWAYS_INFO,
                    words.SIGNIFICANT_INFO,
                    words.APPROVED_INFO,
                ),
                strict=True,
            )
        ),
        default=text(words.INDIVIDUAL_INFO),
        example=text(words.QUESTIONS_EXAMPLE),
        interactions="",
        when_to_change=text(words.QUESTIONS_WHEN),
        safety=text(words.QUESTIONS_RULE),
    )


def recovery_details(field: str, *, display: bool = False) -> SettingDetails:
    from beatneat.messages import Message

    def text(message: Message) -> str:
        return message() if display else message.text

    if field == "secondary_recovery_directory":
        return SettingDetails(
            decides=text(words.FOLDER_RULE),
            options=(
                level(text(words.WRITES_EMPTY), text(words.EMPTY_INFO)),
                level(text(words.SECOND_FOLDER), text(words.FOLDER_HELP)),
            ),
            default=text(words.EMPTY_INFO),
            example=text(words.EXAMPLE_FOLDER),
            interactions=text(words.SECOND_INFO),
            when_to_change=text(words.PICK_INFO),
            safety=text(words.SAFETY_INFO),
        )
    return SettingDetails(
        decides=text(words.SPACE_HELP),
        options=(
            choice("current", text(words.WRITES_CURRENT), text(words.DEFAULT_INFO)),
            choice("pause", text(words.PAUSE_SPACE), text(words.PAUSE_INFO)),
            choice("cleanup", text(words.OPEN_CLEANUP), text(words.CLEANUP_INFO)),
            choice("secondary", text(words.USE_SECOND), text(words.SECOND_INFO)),
        ),
        default=text(words.DEFAULT_INFO),
        example=text(words.EXAMPLE_INFO),
        interactions=text(words.PICK_INFO),
        when_to_change=text(words.WHEN_INFO),
        safety=text(words.SAFETY_INFO),
    )


def external_edit_details(*, translated: bool) -> SettingDetails:
    from beatneat.messages import Message

    def label(message: Message) -> str:
        return message() if translated else message.text

    return SettingDetails(
        decides=label(words.EDIT_DECIDES),
        example=label(words.EDIT_EXAMPLE),
        options=tuple(
            choice(key, label(name), label(words.EDIT_EFFECTS[key]))
            for key, name in words.EDIT_CHOICES.items()
        ),
        default=label(words.EDIT_DEFAULT),
        interactions=label(words.EDIT_GROUP),
        when_to_change=label(words.EDIT_WHEN),
        safety=label(words.EDIT_SAFE),
    )


DETAILS: dict[str, SettingDetails] = {
    "write_confirmation_policy": question_details(),
    "full_auto_recovery_response": recovery_details("full_auto_recovery_response"),
    "secondary_recovery_directory": recovery_details("secondary_recovery_directory"),
    "external_edit_response": external_edit_details(translated=False),
    "backup_strategy": SettingDetails(
        decides=(
            "Whether BeatNeat normally keeps a verified backup after the write and the library "
            "update succeed. Full file backup keeps the original for Undo. Database history only "
            "can save space by rebuilding songs from the old tags and covers during Undo. "
            "Some changes still need full copies for Undo."
        ),
        options=(
            choice(
                "full_file",
                "Full file backup · Recommended",
                "The verified backup stays in its operation folder under the Recovery folder "
                "after the commit. File Undo stays available and restart-safe (Undo, Bulk "
                "Undo, Undo cover write, each repair's Undo), a truncated-frame repair can be "
                "reverted with audio repair undo, and Library > Credits and Library > Comment "
                "Frames can use the kept backup as exact evidence of the file before the "
                "write. The folder grows with every write until you clean it up by hand "
                "(Retention, Clear all backups).",
            ),
            choice(
                "database_history",
                "Database history only",
                "BeatNeat still makes and verifies the backup for crash recovery. It normally "
                "releases the copy after the write and the library update succeed. The copy stays "
                "if another program has saved over the song by then. Activity "
                "can undo changes using the saved tags and covers. BeatNeat keeps the whole "
                "original if it cannot rebuild the exact file, if you clear a field or if the "
                "sound changes, including repairs to the last frame.",
            ),
        ),
        default=(
            "Full file backup keeps the original for Undo. When a backup has been released, "
            "the Credits audit can still look for a missing producer credit in Tag history or "
            "a byte-identical copy in the library."
        ),
        example=(
            "After you fix the title on 01 Dawn.mp3, Full file backup keeps the verified "
            "original for Undo."
        ),
        interactions=(
            "Backups go to Recovery folder and are counted by Recovery capacity limit under "
            "both values, because the temporary copy needs the room during the write. "
            "Tag history can keep a limited record of earlier values. Retention and Clear all "
            "backups apply to kept backups. Changing this setting never deletes a backup already "
            "kept or brings back one already released."
        ),
        when_to_change=(
            "Keep Full file backup while you are still checking what the tool writes and while "
            "the backup disk has room. Choose Database history only for large unattended runs "
            "on a disk that cannot hold a copy of every song. Check the space estimate "
            "and any changes that need their own Undo before you start."
        ),
        safety=(
            "Neither value skips the backup: every write copies and verifies the original before "
            "it stages, verifies the staged copy and promotes it without replacing another "
            "file, and a backup is released only after the media commit and the inventory "
            "projection both succeeded. Filename-only renames (`filename-renames`) and the "
            "recovery "
            "folder copies (Library Delete, duplicate removals, converted originals) are kept "
            "either way."
        ),
    ),
    "journal_tag_before_state": SettingDetails(
        decides=(
            "Whether BeatNeat records old tags it can read from the verified backup in the "
            "metadata write's journal. Credits and fields with several values come first. "
            "Pictures and values longer than 2,048 characters have only a SHA-256 fingerprint. "
            "Entries that do not fit the 16,384-character limit are left out. This applies to "
            "metadata writes from the desktop, CLI, HTTP API and MCP. Cover-only writes do not "
            "record these tags."
        ),
        options=(
            on(
                "Credits and Copied comments can use earlier values recorded in full as evidence, "
                "even after a backup is released. The record cannot replace a file backup."
            ),
            off(
                "The journal still holds the hashes and the values the write managed. It omits "
                "the separate record of earlier tags. Audits can still use a kept backup or a "
                "byte-identical copy of the original."
            ),
        ),
        default=(
            "On by default. Recording the earlier values can help explain a change. The record "
            "typically adds 1 to 3 KB per write."
        ),
        example=(
            "After a title edit, a Credits audit can read the original producer credit for "
            "Mia Chen from the journal when Database history only has released the backup."
        ),
        interactions=(
            "With Database history only, this may be the only record of earlier values. Full "
            "file backup keeps the original for Undo. This setting does not change the preview "
            "or confirmation ID."
        ),
        when_to_change=(
            "Leave it on if you want to check earlier values. With Full file backup, retained "
            "backups also provide evidence."
        ),
        safety=(
            "Neither value changes what a write may change: every write still compares each tag "
            "value it does not manage with the original before promotion and refuses any "
            "difference (the tag preservation invariant). When the tags cannot be read for "
            "the journal, nothing is recorded and the write is not stopped."
        ),
    ),
    "tag_editor_enabled": SettingDetails(
        decides=(
            "When on, four selected tracks can get one exact write that replaces 'Vol.' with "
            "'Volume' in their album tag, within Maximum tracks per tag edit; when off, Library "
            "explains how to turn the editor on. It covers direct values and ordered actions such "
            "as replacing text or changing case."
        ),
        options=(
            on("Library can preview edits and confirm an exact tag write."),
            off("Library shows how to enable the tag editor."),
        ),
        default="Off. Turn it on when you want to edit tags from Library.",
        example=(
            "With the editor on, select four tracks in Library and preview replacing "
            "'Vol.' with 'Volume' in the album tag."
        ),
        interactions=(
            "Edit tags groups fields under Song, Release and Credits. Release date accepts "
            "a year, a year and month or a full date. "
            "Maximum tracks per tag edit bounds one selection. Field write policies still "
            "apply, and writes need a recovery folder."
        ),
        when_to_change="Enable it when you want to correct selected tags in one reviewed batch.",
        safety="Enabling the setting changes no files. Preview and Apply are separate actions.",
    ),
    "tag_editor_batch_size": SettingDetails(
        decides=(
            "The most selected tracks one tag edit can preview. An edit of up to 256 tracks is "
            "one batch. A larger edit is previewed and written in chunks of 256 on the job "
            "runner, with a percentage, an estimated time left, and Pause, Continue and Cancel. "
            "It still has one preview, one confirmation and one Undo for the whole edit. "
            "Library details shows this limit and a link to change it for larger selections."
        ),
        options=(
            level(
                "50 tracks · Recommended",
                "A selection you can read through before applying it, in one batch.",
            ),
            level("100 or 256 tracks", "A larger known edit, still in one batch."),
            level(
                "500 or 1,000 tracks",
                "Larger edits, previewed and written in chunks. The preview shows its changes "
                "a page at a time.",
            ),
            level(
                "Unlimited",
                "Any selection, the whole Library included. A very large edit can take hours "
                "to preview and write; pause it and continue later.",
            ),
            level(
                "Another number",
                "changing Settings accepts any whole number from 1 to 1,000,000, or null for "
                "Unlimited; Settings lists such a value as an extra choice.",
            ),
        ),
        default="50 tracks. Start with a selection you can review before applying the edits.",
        example=(
            "With the limit at 50, Edit tags asks you to narrow a selection of 62 tracks. With "
            "Unlimited, a selection of 300,000 tracks previews in chunks; you page through the "
            "changes, confirm once, and Activity shows one row with one Undo."
        ),
        interactions=(
            "Tag editor must be on to edit selected tracks. In a chunked edit a track a check "
            "refuses is left out with its reason and the rest go ahead. The confirmation of a "
            "chunked edit lasts as long as Run retention keeps its run. CSV import follows "
            "its own limit of 256 rows."
        ),
        when_to_change=(
            "Use a smaller limit while you learn an edit, or a larger one, up to Unlimited, for "
            "edits you know."
        ),
        safety=(
            "Apply checks the current limit again. Every track is checked again right before "
            "its chunk is written, and every changed file gets a verified backup first."
        ),
    ),
    "tag_editor_custom_fields": SettingDetails(
        decides=(
            "Each listed name, compared without regard to case, becomes a Set and Clear choice in "
            "the Tag editor, and a CSV row that maps a value to an unlisted name is refused."
        ),
        options=(
            level("Empty list", "Read existing custom text tags without writing them."),
            level(
                "Comma-separated names",
                "Offer those fields for explicit edits. Compare names without regard to case.",
            ),
        ),
        default="Empty. No custom field is writable until you list it.",
        example="Enter ShelfCode, CollectionNote to allow edits to two named fields.",
        interactions=(
            "Enable Tag editor to offer these names for Set and Clear. CSV import "
            "refuses a row that maps a value to an unlisted field. Built-in field policies still "
            "apply to built-in tags in the same edit."
        ),
        when_to_change="Add a field when you want to manage it in your own music tags.",
        safety=(
            "Reserved tag names and non-text values cannot be changed through this setting. "
            "Each custom write needs an exact preview, confirmation and verified recovery copy. "
            "Identification and Full Auto do not use these fields."
        ),
    ),
    "tag_names_allow_overwrite": SettingDetails(
        decides=(
            "Whether Tags from names may replace a filled tag with a value matched in the "
            "file or folder name."
        ),
        options=(
            on("Include replacements of filled tags in the preview when field policies allow."),
            off("Fill empty tags and keep filled tags."),
        ),
        default="Off. Keep existing tags and use the matched values to fill empty tags.",
        example=(
            "River Band - Early Light.mp3 has an artist tag and an empty title. With this off, "
            "only the title is proposed. With it on, the artist can also be proposed."
        ),
        interactions=("The Tag editor, selection limit and field write policies still apply."),
        when_to_change="Turn it on when your file and folder names should correct filled tags.",
        safety=(
            "Preview shows the exact old and new values. A change to this setting requires a "
            "new preview. Apply backs up every changed file and records one Undo for the edit."
        ),
    ),
    "rehearse_tag_writes": SettingDetails(
        decides=(
            "Whether a write's tag changes are tried in memory before the write is bound or "
            "started. For an MP3/MP2 file the writer's own frame changes are applied to its "
            "ID3v2 tag in memory, saved as the writer would save them (same version and "
            "encodings, several values kept), parsed back and put through the staged copy's "
            "tag checks: exact credit values, the involved-people list and the tag "
            "preservation invariant. It is read by the previews of the credits, comment-frame "
            "and release-ID repairs, the artist-name unification and the duplicate-copy tag "
            "carry, by a single Apply (its preview and its execute, before any backup; the "
            "desktop before its confirmation) and by Full Auto (its preview, then each track "
            "before its first write), from every interface; the settings update saves it."
        ),
        options=(
            on(
                "A file the staged copy would refuse is refused before anything is written: a "
                "preview names it `not_writable_staging` with `predicted: true`, the `field` "
                "and the `cause`; a single Apply is refused with `write_refused` (HTTP 409) "
                "before its backup; a Full Auto track ends as `write_refused` (Write Refused) "
                "with no cover, tag or name changed. It costs one extra tag read per file. "
                "Other formats and tags over 64 MiB are not rehearsed."
            ),
            off(
                "No rehearsal: such a file is found only when its staged copy "
                "fails during the write. A single Apply then stops with the file unchanged; in a "
                "confirmed batch the round is restored and the file left out, which uses one of "
                "the three isolation rounds."
            ),
        ),
        default=(
            "On: a failure that the tags alone predict belongs in the preview, not in the "
            "write. Example: in a 100-file credits repair, four files whose iTunes comment "
            "cannot be verified exactly would otherwise fail only at execute."
        ),
        example=(
            "If a credits repair cannot save an exact iTunes Sound Check comment, the "
            "rehearsal can flag the track in the preview before any backup is made."
        ),
        interactions=(
            "Every path the write would create is checked whatever the value (Full path "
            "limit, Full path limit). With Isolate a refused class it forms the two defences "
            "against one bad pattern: the rehearsal refuses predictable failures in the "
            "preview, the isolation limits the cost of those only the real write finds. Full "
            "Auto's rehearsal is derived from the bound files and settings and is not part of "
            "its confirmation ID, so changing this value does not invalidate a pending Full "
            "Auto confirmation."
        ),
        when_to_change=(
            "Leave it on. Turning it off saves one tag read per file and nothing else; failures "
            "the rehearsal would have predicted then surface during the write."
        ),
        safety=(
            "The rehearsal writes nothing and never makes a file look safer: whatever the value, "
            "the real staged copy is still verified (audio payload, managed values, the ID3v1 "
            "trailer, the preservation invariant) before it may replace the file, and a file "
            "that fails there is restored and left out."
        ),
    ),
    "isolate_failure_class": SettingDetails(
        decides=(
            "When a field such as iTunes Sound Check is refused, On sets aside every file due to "
            "write it, so four such files among 100 cost one round and the 96 others still get "
            "written. A field is refused when a confirmed credits repair (Library > Credits) "
            "cannot write its exact value or read it back. A batch writes in rounds: the failing "
            "file's round is restored from its verified backups, that file is left out and the "
            "rest are written again, at most three more times. This setting decides whether the "
            "other files whose plan writes the same field are left out in the same round. The "
            "release-ID and comment-frame repairs, the artist-name unification and the "
            "duplicate-copy tag carry supply no such class and always leave out one file per "
            "round. Read from every interface; the settings update saves it."
        ),
        options=(
            on(
                "Every remaining file whose plan writes the refused field is left out with the "
                "failing one (`same_failure_class`, recorded in `failed_files` with its "
                "`failure_class`) before the next round, so one refused pattern costs one "
                "isolation round and the other files are still written."
            ),
            off(
                "Only the failing file is left out per round. Once three "
                "failing files have been isolated, the next failure stops the batch: the "
                "remaining files are reported `not_written` (reason `isolation_limit`) and need "
                "a new preview."
            ),
        ),
        default=(
            "On: without it, a credits repair of 100 files can lose its three isolation rounds "
            "to four files with the same refused iTunes sound-check comment and write none of "
            "its 96 good files."
        ),
        example=(
            "Six tracks in a ten-track credits repair plan write the same iTunes Sound Check "
            "field. If that field is refused, all six are set aside in one round and the "
            "other four can continue."
        ),
        interactions=(
            "Rehearse tag writes normally refuses such files in the preview already, so this "
            "rule catches what only the real staged copy reveals. Restore joined genres adds "
            "exact genre values to the same repair plans. It does not take part in any "
            "preview or confirmation ID."
        ),
        when_to_change=(
            "Leave it on. Off leaves out one file per round, so one refused pattern spread over "
            "a few files can stop the whole batch."
        ),
        safety=(
            "A left-out file is never written and is named with its reason. Every file of a "
            "failed round is restored from its verified backup before the next round, each "
            "round accepts a file only with the first round's size and SHA-256, and a restore "
            "that fails stops the batch for recovery."
        ),
    ),
    "credits_restore_genres": SettingDetails(
        decides=(
            "Whether Library > Credits (the credits check, repair preview, confirmation) also "
            "writes back genres that an ID3v2.3 save of an earlier BeatNeat version joined "
            'into one value with "/" (for example "Art Pop/Art Rock"), when a retained backup '
            "or a byte-identical copy of the original proves the separate genres. It applies "
            "to MP3/MP2 (ID3) files and is read by the audit and by each repair plan, from "
            "every interface; the settings update saves it."
        ),
        options=(
            on(
                "The joined genre frame (`TCON`) is written back exactly as the evidence's "
                "separate genres, through the exact-frame path, and verified; the first becomes "
                "the file's managed genre, as the reader read it before that save. Only 2-64 "
                "plain genre names qualify (non-blank, no surrounding spaces or NUL, at most "
                '1,024 characters, no "(17)" references) that round-trip in ID3v2.3 and v2.4; '
                "otherwise the audit names `genre_values_not_writable`, "
                "`genre_values_translated` or `genre_values_not_representable`."
            ),
            off(
                "The genres stay joined; the audit lists the loss as `not_repaired` with "
                "`genre_values_joined`."
            ),
        ),
        default=(
            "On: a genre frame joined this way is otherwise never restored, and the repair "
            "writes back only the separate genres the evidence proves."
        ),
        example=(
            "A track shows Art Pop/Art Rock in a single genre field. If a backup proves Art "
            "Pop and Art Rock were separate values, the credits repair restores both."
        ),
        interactions=(
            "Part of the same repair as the credits: the write is rehearsed with Rehearse tag "
            "writes, isolated with Isolate a refused class, and undone per Backup strategy. "
            "The execute plans every file again with the saved value and refuses a "
            "confirmation whose plan changed, so preview again after changing it. Ordinary "
            "writes are not affected: they keep every genre of a file whose first genre stays "
            "the genre."
        ),
        when_to_change=(
            "Turn it off if Library > Credits should repair credits only and leave joined genres "
            "as they are; leave it on to get the original separate genres back."
        ),
        safety=(
            "Only a genre list the evidence proves exactly is written, through the verified "
            "metadata transaction (backup, staged copy, verification of the exact values and of "
            "every tag it does not manage, Undo per the backup strategy); a file that changed "
            "since the tool's last write (`changed_since_write`) is left alone."
        ),
    ),
    "credits_restore_id3v1_comment": SettingDetails(
        decides=(
            "Whether Library > Credits (the credits check and its repair) also writes back "
            "the comment of an MP3's ID3v1 trailer that a save of an earlier BeatNeat "
            "version emptied (the save rebuilt the trailer from the ID3v2 tag and left its "
            "comment empty), when evidence of the file before the tool's writes proves the "
            "original comment. Read by the audit and by each repair plan, from every "
            "interface; the settings update saves it."
        ),
        options=(
            on(
                "The evidence's comment is written exactly into the trailer the file still has, "
                "when it is 1-30 Latin-1 characters without NUL, and the staged copy verifies "
                "it. A file without a trailer is not given one (`id3v1_trailer_missing`); a "
                "comment outside those limits is named `id3v1_comment_not_writable`."
            ),
            off(
                "The trailer comment stays empty; the audit lists the loss as `not_repaired` "
                "with `id3v1_comment`."
            ),
        ),
        default=(
            "On: an emptied ID3v1 comment is otherwise lost to players that read only the "
            "trailer, and the repair puts back exactly what each file held."
        ),
        example=(
            "If the original held Recorded at Harbor Hall and the current ID3v1 trailer "
            "still exists with a blank comment, the credits repair can put the proven text "
            "back."
        ),
        interactions=(
            "In Activity > Repair earlier changes, Copied comments has its own switch, Restore "
            "the comment with a copied frame, used when a copied `COMM:ID3v1 Comment:eng` "
            "frame is the comment's only copy; the two are independent. The repair is "
            "rehearsed (Rehearse tag writes, Rehearse tag writes, checks that the trailer "
            "exists), isolated (Isolate a refused class) and undone per Backup strategy; the "
            "execute plans again with the saved value, so preview again after changing it."
        ),
        when_to_change=(
            "Turn it off if Library > Credits should leave ID3v1 trailers alone; leave it on to "
            "get the original comment back where older players read it."
        ),
        safety=(
            "A repair never adds an ID3v1 trailer and writes only a comment the evidence proves, "
            "through the verified metadata transaction with Undo per the backup strategy; every "
            "value the repair does not plan stays exactly as it is. No write copies the ID3v1 "
            "comment into the ID3v2 tag."
        ),
    ),
    "comment_frames_restore_trailer": SettingDetails(
        decides=(
            "How Copied comments in Activity > Repair earlier changes (its check, repair "
            "plan and confirmation) handles a `COMM:ID3v1 Comment:eng` frame that a write of an "
            "earlier BeatNeat version copied from the ID3v1 trailer, when an earlier save "
            "also emptied the trailer's comment, so the frame is the comment's only copy. The "
            "repair normally removes a copied frame only while the trailer still holds the "
            "same comment; this setting decides the case where it does not. Read by the audit "
            "and by each repair plan, from every interface; the settings update saves it."
        ),
        options=(
            on(
                "The same write first puts the evidence's comment back into the trailer exactly "
                "(the credits restoration: 1-30 Latin-1 characters, into a trailer the file "
                "still has) and removes the frame, so the comment is kept once, where it was."
            ),
            off(
                "Such files keep the frame and are named `trailer_comment_emptied`; nothing is "
                "written to them."
            ),
        ),
        default=(
            "On: removing the frame alone would lose the comment, and keeping a frame "
            "the tool added leaves the tag unlike the original; writing the comment back first "
            "restores it where the original held it."
        ),
        example=(
            "If Recorded at Harbor Hall survives only in a copied comment frame and the "
            "original proves it belonged in the ID3v1 trailer, repair returns it to the "
            "trailer before removing the copy."
        ),
        interactions=(
            "Library > Credits restores the same emptied comment with Restore ID3v1 comments; "
            "the two switches are independent. Without a trailer the frame is always kept "
            "(`id3v1_trailer_missing`). The repair is rehearsed (Rehearse tag writes) and "
            "undone per Backup strategy; the execute plans again and refuses on any change, "
            "so preview again after changing it."
        ),
        when_to_change=(
            "Turn it off when Copied comments should only touch files whose trailer "
            "still holds the comment and leave the others for a separate decision."
        ),
        safety=(
            "A frame is removed only with exactly its proven value, only where evidence of the "
            "file before the tool's writes shows it absent, and through the verified metadata "
            "transaction (backup, staged copy, verification of the frame's absence and of the "
            "trailer comment, Undo per the backup strategy); a frame present before the tool's "
            "writes (`already_present`) or unproven is always kept."
        ),
    ),
    "truncated_frame_handling": SettingDetails(
        decides=(
            "Under Repair, then write, the partial frame, at most 8,192 bytes, is trimmed in its "
            "own verified transaction just before the file's first Full Auto write, so a track "
            "left alone keeps its exact bytes. The setting covers an MP3 whose integrity check "
            "fails only because its last frame header declares more bytes than the file holds, at "
            "most about 26 ms that no decoder can play. Only Full Auto reads it. Manual Apply, "
            "Bulk Apply and Approve with my values never trim and write tags around the untouched "
            "audio; Library > Repair Frames and audio repair truncated frames preview and "
            "confirmation always repair after their own confirmation. A file with any other Fail "
            "finding is not written by Full Auto whatever the value."
        ),
        options=(
            choice(
                "repair",
                "Repair, then write · Recommended",
                "The source-health gate only checks, read-only, that the partial frame can be "
                "trimmed and that a Recovery folder is set. The trim runs only once Full Auto "
                "has decided to write that file and the write's preview and recovery capacity "
                "check passed, immediately before its first write (single rewrite, cover "
                "embed, metadata Apply or filename-only rename): its own verified transaction "
                "removes the one partial frame (hard cap 8,192 bytes), keeps every complete "
                "frame, the tags and any APEv2/ID3v1 trailer, re-audits the file and records a "
                "receipt; the write is then bound to the repaired bytes. A track that is held, "
                "settled, unresolved or unchanged keeps its exact bytes. A trim that fails "
                "stops the track as Source Recovery Required with nothing written.",
            ),
            choice(
                "write_as_is",
                "Write tags without repairing",
                "Full Auto accepts the file when the truncated frame is its only Fail finding "
                "and writes it like any other track, around the untouched audio; the partial "
                "frame stays.",
            ),
            choice(
                "skip",
                "Skip the file",
                "Full Auto does not write such a file: it is reported as Source Recovery "
                "Required and needs attention. Repair it with Library > "
                "Repair Frames, then run Full Auto again.",
            ),
        ),
        default=(
            "Repair, then write: the cut-short frame cannot be decoded, so trimming it loses no "
            "playable audio, while such files would "
            "otherwise never be cleaned automatically. Because the trim waits for an actual "
            "write, a track Full Auto leaves alone keeps its exact bytes, size and modified "
            "time."
        ),
        example=(
            "With Skip the file selected, a track whose only audio audit failure is a "
            "cut-short final frame appears in Full Auto as Source Recovery Required."
        ),
        interactions=(
            "Read only while Full Auto Process is on. The value is bound into the Full Auto "
            "preview, so changing it invalidates a pending confirmation ID. Repair needs "
            "Recovery folder and is checked against Recovery capacity limit before the trim, "
            "so a track stopped there is unchanged. A trim keeps the whole original for Undo "
            "with either backup setting."
        ),
        when_to_change=(
            "Choose Write tags without repairing if Full Auto should never change audio bytes, "
            "or Skip the file to look at every such file yourself and repair it with Library > "
            "Repair Frames."
        ),
        safety=(
            "A trim changes nothing but the partial final frame; it is verified, re-audited, "
            "recorded with a receipt and promoted only while the source is still exactly the "
            "bytes that were read. audio repair undo restores the original only when the file "
            "still holds exactly the repair's result and the backup exactly the original. No "
            "value lets Full Auto write a file with any other Fail finding."
        ),
    ),
    # 0.8.x (part D): an MP3 whose header gives a wrong playing time.
    "duration_header_handling": SettingDetails(
        decides=(
            "Under Repair, then write, a correct header with the counted frames is added just "
            "before Full Auto's first write of the file, the decoded audio proven identical and "
            "the original kept in the recovery folder. The setting covers an MP3 whose integrity "
            "audit fails only because its header gives players a wrong playing time, bit rate or "
            "sample rate while every audio frame is there (`duration_header_wrong`): a variable "
            "bit rate stream without a "
            "VBR header, a VBR header without a frame or byte count, a frame LAME reserved but "
            "never filled, or bytes before the first frame that look like a frame. Only Full Auto "
            "reads it. Manual Apply, Bulk Apply and the tools write tags around the untouched "
            "audio; Library > More > Repair duration header and audio repair duration header "
            "preview and confirmation always repair after their own "
            "confirmation. Correcting MPEG frame checksums is available only in that manual "
            "repair. A file with any other Fail finding is not written by Full Auto whatever the "
            "value."
        ),
        options=(
            choice(
                "repair",
                "Repair, then write · Recommended",
                "The source-health gate only checks that a Recovery folder is set and ffmpeg "
                "is available. The repair runs only once Full Auto has decided to write that "
                "file, immediately before its first write and after any truncated-frame trim: "
                "a correct Xing/Info or VBRI header with the counted frames (every audio frame "
                "kept byte for byte, a TLEN frame set to the decoded length, every other tag "
                "kept), both "
                "files decoded and the audio required to be identical, the original moved to "
                "the recovery folder and journaled; the write is then bound to the repaired bytes. "
                "A track that is held, settled, unresolved or unchanged keeps its exact bytes. "
                "A repair that is refused (for example a header that describes a longer stream, "
                "so the file may be cut short) stops the track as Source Recovery Required with "
                "nothing written.",
            ),
            choice(
                "write_as_is",
                "Write tags without repairing",
                "Full Auto accepts the file when the wrong header is its only Fail finding and "
                "writes it like any other track, around the untouched audio; players keep "
                "showing the wrong length.",
            ),
            choice(
                "skip",
                "Skip the file",
                "Full Auto does not write such a file: it is reported as Source Recovery "
                "Required and needs attention. Repair it with Library > More > Repair duration "
                "header, then run Full Auto again.",
            ),
        ),
        default=(
            "Repair, then write, by analogy with the rule for a truncated final "
            "frame: the repair changes no audio (the decoded samples are proven "
            "identical), Plex and players then show the right length, and such files would "
            "otherwise never be written automatically. Because it waits for an actual write, a "
            "track Full Auto leaves alone keeps its exact bytes."
        ),
        example=(
            "A complete variable-bit-rate MP3 has no duration header. With Repair, then "
            "write, Full Auto can add the header before writing an approved change to the "
            "track."
        ),
        interactions=(
            "Read only while Full Auto Process is on. The value is bound into the Full Auto "
            "preview, so changing it invalidates a pending confirmation ID. Repair needs "
            "Recovery folder, ffmpeg (ffmpeg executable) and room under Recovery capacity "
            "limit. A repaired file is undone with audio lossless repairs undo (the original "
            "is kept in the recovery folder whatever Backup strategy says). Truncated final MP3 "
            "frame decides the other repairable finding; a file with both is written only "
            "when both allow it."
        ),
        when_to_change=(
            "Choose Write tags without repairing if Full Auto should never change audio files, "
            "or Skip the file to look at every such file yourself and repair it from Library > "
            "More > Repair duration header."
        ),
        safety=(
            "The repair keeps every audio frame byte for byte, checks that the decoded PCM is "
            "identical (SHA-256) and that the file decodes with no more errors, keeps every tag "
            "but TLEN, and moves the original to the recovery folder before the repaired file "
            "takes "
            "its name. No value lets Full Auto write a file with any other Fail finding, and a "
            "header that claims a longer or shorter stream than the file holds is never "
            "rewritten."
        ),
    ),
    # 0.8.61: what Review's Apply does with an approved file whose integrity check found damage.
    "approved_damage_handling": SettingDetails(
        decides=(
            "What Apply does with an approved change to a file whose integrity check found "
            "damage. It covers every way Review writes: Apply of one track, Bulk Apply and the "
            "Apply bar's batch, Album mode, Apply sent to the background server while this "
            "window is read-only, and the same Apply through the HTTP API, MCP and the command "
            "line. Three of the app's lossless repairs can fix damage. Repair final frames trims "
            "an MP3's cut-short last frame. Repair duration header gives an MP3 a correct "
            "playing-time header. FLAC repair fixes a FLAC file whose frames or metadata blocks "
            "fail their checks, here only when no sample is lost. Attention notes, such as a low "
            "bit rate, never count as damage. One note is handled the same way: an MP4 whose "
            "container size still counts a video track that was taken out is not damaged, but "
            "the MP4 writer refuses it, so MP4 container repair corrects that size first. A "
            "verdict saved by an older audit is checked again before Apply decides."
        ),
        options=(
            choice(
                "repair_first",
                "Repair it first, then apply · Recommended",
                "When the repairs can fix every problem the audit found, the Apply preview lists "
                'each repair as its own step before the tag changes, for example "Repair: trim '
                '1 truncated final frame (412 bytes)", and one confirmation covers both. Apply '
                "then runs the repair through its own verified transaction, with a backup, a "
                "read-back and its own Undo in Activity. It audits the repaired file again and "
                "writes the tags only when the audit passes. If a repair fails or the audit "
                "still finds damage, the repair is put back, the file is skipped with the reason "
                "and nothing about it changes. Damage no repair can fix, such as an MP4 download "
                "that stops early, is skipped with its reason.",
            ),
            choice(
                "skip",
                "Skip it",
                "Apply leaves every damaged file out, also one a repair could fix, and says why "
                "in the preview and the result. The other files are written as usual. Repair "
                "such files yourself from Tools, then apply them again.",
            ),
        ),
        default=(
            "Repair it first, then apply: these repairs keep every playable sample, so a file "
            "you approved gets both its repair and its tags, and you see each step before you "
            "confirm."
        ),
        example=(
            "You approve new tags for an MP3 whose last frame is cut short. The Apply preview "
            'shows "Repair: trim 1 truncated final frame (412 bytes)" and then the tag changes. '
            "After you confirm, the frame is trimmed, the file passes its audit again and the "
            "tags are written. Activity shows the trim and the tag change, each with its Undo."
        ),
        interactions=(
            "A repair needs a Recovery folder and room "
            "under the recovery limits; the duration header and FLAC repairs also need ffmpeg. "
            "Without them the file is skipped with that reason. In a batch the repairs run one "
            "file at a time inside the same Apply, with progress, Pause, Continue and Cancel. "
            "Pause holds at the next file; Cancel writes no tags, puts back a file whose repair "
            "was under way and keeps the files repaired before it, each with its Undo. Continue "
            "goes on with the "
            "files you confirmed and never confirms anything new. A file whose repair fails is "
            "left out and the rest are written. Album mode needs every track, so one failure "
            "stops the album with nothing changed. Undo in Activity can undo the tag change "
            "alone or the change and its repair together, tags first. A repair's own Undo "
            "works once no later change sits on the file. Full Auto keeps its own choices, "
            "Truncated final MP3 frame and Wrong duration header. Approve All and approvals of "
            "several rows still leave damaged sources for a one-row decision."
        ),
        when_to_change=(
            "Choose Skip it if Apply should never change a file's audio bytes, and you prefer to "
            "repair damaged files yourself from Tools before you apply their tags."
        ),
        safety=(
            "A repair never runs without its step in a preview you confirmed, and never on a "
            "file that changed since that preview. Every repair keeps its original: the trim "
            "keeps the trimmed bytes and a verified backup, and the other repairs move the "
            "original to the recovery folder. The tags are never written to a file that still "
            "fails its audit, and a repair whose file is then skipped is put back."
        ),
    ),
    # 0.8.63.
    "approved_layer_ii_handling": SettingDetails(
        decides=(
            "What Apply does with an approved change to a file that holds MPEG Layer II audio "
            "under an .mp3 name. Its audio is not damaged, but tags under an .mp3 name are "
            "written only to MPEG Layer III audio, so the file needs converting to a real MP3 "
            "before its tags can be written. It covers every way Review writes: Apply of one "
            "track, Bulk Apply and the Apply bar's batch, Album mode, Apply sent to the "
            "background server, and the same Apply through the HTTP API, MCP and the command line."
        ),
        options=(
            choice(
                "leave_out",
                "Leave it out and name the conversion · Recommended",
                "Apply leaves the file out and says why, naming the MPEG Layer II conversion. You "
                "run the conversion yourself, see its result, then apply the file again. Album "
                "mode keeps the track out of the album with the same words.",
            ),
            choice(
                "convert_first",
                "Convert it first, then apply",
                'The Apply preview shows a "Convert first (lossy)" row before the tag changes, '
                'for example "MPEG Layer II 160 kbps to MP3 320 kbps CBR", and one confirmation '
                "covers both. Apply converts the file through the MPEG Layer II conversion's own "
                "verified transaction: the tags and cover are copied, the length and a clean "
                "decode are checked, and the original goes to the recovery folder. The file is "
                "audited again, then its tags are written. If the conversion fails, the file "
                "stays as it was and is left out with the reason.",
            ),
        ),
        default=(
            "Leave it out and name the conversion: the conversion is a lossy re-encode, and "
            "Apply makes only lossless repairs on its own unless you choose otherwise."
        ),
        example=(
            "You approve new tags for a song whose file is MPEG Layer II at 160 kbps under an .mp3 "
            "name. With Convert it first, the preview shows the conversion to MP3 at 320 kbps, "
            "then the tag changes. After you confirm, the file becomes a real MP3 and gets its "
            "tags. Activity shows the conversion and the tag change, each with its Undo."
        ),
        interactions=(
            "Convert it first converts only while Formats and conversion > MPEG Layer II under "
            ".mp3 is set to Convert to a real MP3, ffmpeg has the MP3 encoder (libmp3lame) and a "
            "Recovery folder is set; otherwise Apply leaves the file out and says which one is "
            "missing. The MP3's bit rate follows MP2 conversion bitrate. Undo in Activity can "
            "undo the tag change alone, or the change and its conversion together, tags first. "
            "The conversion's own Undo puts the original MPEG Layer II file back."
        ),
        when_to_change=(
            "Choose Convert it first when you have decided to convert such files anyway and want "
            "one Apply to convert and tag them, instead of converting them first yourself."
        ),
        safety=(
            "A conversion never runs without its step in a preview you confirmed, and never on a "
            "file that changed since that preview. The original is kept in the recovery folder, "
            "never deleted. Apply never renames the file to .mp2 on its own: a conversion that "
            "cannot be made leaves the file as it was."
        ),
    ),
    "backup_directory": SettingDetails(
        decides=(
            "Before staging any change, each write copies the original into its own operation "
            "folder here and checks its size and SHA-256; while the field is empty, no file write "
            "can run. The folder also receives the copies of other operations and everything "
            "BeatNeat moves into the recovery folder, in folders such as `filename-renames`, "
            "`duplicate-recovery`, `lossless-conversion-recovery` and `interrupted-stage`. The "
            "transaction journal itself is kept in the application database. Every interface reads "
            "the same saved value: Apply, Bulk Apply, Full Auto, cover embeds, Rename, the batch "
            "repairs and the unification, truncated-frame repairs, conversions that replace "
            "originals, deletions and folder-image moves into the recovery folder, the backup "
            "usage status, Retention and Clear all backups; the settings update saves it."
        ),
        options=(
            level(
                "Empty",
                "Choose a Recovery folder before writing files or starting Full Auto. "
                "Scanning, research and Review still work.",
            ),
            level(
                "A folder path",
                "Each write creates its own operation folder there, copies the original into "
                "it and verifies its size and SHA-256 before it stages anything. A metadata "
                "write or a Rename refuses a folder that lies inside the file's library root or "
                "contains it, and a cover write refuses the file's own folder. The folder must "
                "hold only real folders and regular files: a link or reparse point in it stops "
                "the capacity measurement and the cleanup.",
            ),
        ),
        default=(
            "Empty: BeatNeat cannot guess a place outside your library with room for "
            "backups, so nothing is written until you choose one. The value is machine-local: "
            "settings profiles do not export it."
        ),
        example=(
            "With music under M:\\Music and D:\\MP3-Recovery selected here, Apply copies the "
            "original to a new operation folder under D:\\MP3-Recovery before staging its "
            "changes."
        ),
        interactions=(
            "Backup strategy decides whether backups stay there; Recovery capacity limit, "
            "Maximum recovery files, Maximum recovery space and Low disk warning measure this "
            "folder and its disk; Retention (Retention (days)) and Clear all backups clean "
            "it. Full Auto needs it as it needs Full Auto Process, Network privacy and "
            "Embedding. It is bound into every Apply manifest (the backup path is part of its "
            "ID), the Full Auto preview, the cover-retry preview (the cover retry preview) "
            "and the deletion and folder-image previews that use the recovery folder, so "
            "changing it invalidates those pending confirmation IDs."
        ),
        when_to_change=(
            "Choose it once, on a disk with room for a copy of every file you expect to write. "
            "Changing it later leaves existing backups where they are: the Undo of an older "
            "write still uses the backup path its journal recorded, but backup usage, Retention "
            "and Clear all backups only look at the new folder."
        ),
        safety=(
            "No write starts without it, and a write's backup is verified before any change. "
            "Nothing there is pruned on a timer or by age: Retention and Clear all backups "
            "remove backups only after a dry run and an explicit confirmation, and neither "
            "touches an active or recovery-required transaction."
        ),
    ),
    "local_removal_destination": SettingDetails(
        decides=(
            "Where confirmed removals from local drives go. This covers Library and Albums, "
            "Look-alikes, Duplicates, Unreadable files, their companions and folder artwork."
        ),
        options=(
            choice(
                "managed_recovery",
                "Recovery folder",
                "Keep a verified copy in the recovery folder. Undo a batch in Activity, "
                "including after reopening BeatNeat.",
            ),
            choice(
                "windows_recycle_bin",
                "Windows Recycle Bin",
                "Send local originals to the Windows Recycle Bin. Use Windows to restore "
                "those originals. App Undo is unavailable for them.",
            ),
        ),
        default="Recovery folder. This preference is saved on this computer.",
        example=(
            "With Windows Recycle Bin selected, you can restore a confirmed removal of a "
            "duplicate on your local drive from the Recycle Bin."
        ),
        interactions=(
            "Choose a Recovery folder outside the Library. Recovery capacity and retention "
            "also apply to these copies. Network files always use the recovery folder."
        ),
        when_to_change=(
            "Use the Recycle Bin for local files if you prefer Windows to handle their restore."
        ),
        safety=(
            "A removal still needs a confirmed preview. Previous Recycle Bin items stay "
            "where Windows put them."
        ),
    ),
    "recovery_limit_mode": SettingDetails(
        decides=(
            "Under the default both Maximum recovery files and Maximum recovery space can stop an "
            "action before the disk fills, while Disabled only measures usage and keeps the Low "
            "disk warning. Before each write, and in each preview, BeatNeat walks the Backup "
            "directory, counts its regular files and bytes, adds the backups the action would "
            "create (one per file, its size) and compares the projection with the limits. Read by "
            "every action that creates a backup or a managed-recovery copy: Apply and Bulk Apply, "
            "Full Auto, cover embeds, Rename, the batch repairs and the unification, deletions and "
            "duplicate removals into the recovery folder, conversions that replace originals and "
            "truncated-frame repairs, in the desktop, CLI, HTTP API and MCP; the settings update "
            "saves it. A blocked action changes nothing: the desktop shows the limit reached, "
            "automation refuses with the projected and allowed values, the action's own need and, "
            "when it is higher, the limit proposed from the recovery volume, and Full Auto ends "
            "the track as `recovery_capacity_required` (needs attention). The planned batches' "
            "previews forecast which batches the limits would refuse."
        ),
        options=(
            choice(
                "disabled",
                "Disabled",
                "No limit blocks a write. The usage is still measured and reported in previews "
                "and in Settings, and the Low disk warning still applies. The desktop's checks "
                "before a write then read only the disk's free space, without a walk.",
            ),
            choice(
                "file_count",
                "Limit by file count",
                "A write is blocked when the projected number of regular files in the recovery "
                "location would exceed Maximum recovery files; the space is not limited.",
            ),
            choice(
                "disk_space",
                "Limit by disk space",
                "A write is blocked when the projected bytes in the recovery location would "
                "exceed Maximum recovery space; the file count is not limited.",
            ),
            choice(
                "both",
                "Limit by files and disk space",
                "A write is blocked when either limit would be exceeded (the file count is "
                "checked first).",
            ),
        ),
        default=(
            "Limit by files and disk space: with Full file backup the folder grows with every "
            "write, and the limits turn that growth into a clear stop you decide about (clean "
            "up, or raise a limit) before the recovery disk fills."
        ),
        example=(
            "With Limit by disk space selected, a batch projected to bring recovery to 3,001 "
            "files and 4 GiB passes a 5 GiB capacity limit."
        ),
        interactions=(
            "Measures Recovery folder against Maximum recovery files and Maximum recovery "
            "space; the desktop enables only the controls the mode uses. Under Database "
            "history only (Backup strategy) the temporary backup is counted too. Retention "
            "(Retention (days)) and Clear all backups free room. Not bound into a preview: "
            "each write measures again with the saved values. The automation service reuses a "
            "walk of the folder for up to 120 seconds (Full Auto checks several times per "
            "file); free space is always measured live. Recovery limit sizing decides whether "
            "those limits are the saved values or the limit proposed from the volume "
            "(Proposal share of free space)."
        ),
        when_to_change=(
            "Raise a limit rather than disabling the guard when the backup disk has room; clean "
            "up with Retention or Clear all backups when it has not. Disable it only when the "
            "Recovery folder has a disk of its own and you watch its usage yourself."
        ),
        safety=(
            "The guard only blocks; it never deletes recovery evidence to make room. Whatever "
            "the mode, a recovery location holding a link, a reparse point or anything other "
            "than folders and regular files cannot be measured and the write stops, and every "
            "write still makes its verified backup."
        ),
    ),
    "recovery_max_file_count": SettingDetails(
        decides=(
            "The most regular files the recovery location (Recovery folder) may hold after a "
            "write. Every file under it counts: kept backups, managed-recovery copies "
            "(removed duplicates, converted originals, folder images), rename copies and "
            "interrupted-stage copies. Enforced, by every interface, when Recovery capacity "
            "limit is Limit by file count or Limit by files and disk space; the settings "
            "update saves it."
        ),
        options=(
            level(
                "1-1,000,000",
                "A write whose projected count (the files there now plus one per file it backs "
                "up) would exceed the value is blocked before any change; reaching the value "
                "exactly is still allowed.",
            ),
            level(
                "Any value, with Disabled or Limit by disk space",
                "Not enforced; the desktop control is disabled.",
            ),
        ),
        default=(
            "3,000 files: room for long review sessions before a cleanup is due, while the "
            "folder stays small enough to review and to measure quickly; every write walks it, "
            "and a recovery tree of about 8,000 files on a network share takes about 11 seconds "
            "to walk."
        ),
        example=(
            "With a 3,000-file limit and 2,999 files in recovery, a write that needs two "
            "backups is refused."
        ),
        interactions=(
            "Only enforced with Recovery capacity limit set to Limit by file count or Limit "
            "by files and disk space; it counts the files under Recovery folder, which "
            "Settings > Backups and recovery > Backups and Undo shows above Backups for Undo. "
            "Retention (Retention (days)) and Clear all backups lower the count."
        ),
        when_to_change=(
            "Raise it when Full file backup has filled it with backups you want to keep for "
            "Undo and the disk has room; lower it to be stopped earlier on a small backup disk."
        ),
        safety=(
            "Reaching it never deletes anything and never weakens a write: the action is "
            "refused before its backup, staging or any file change, and existing backups and "
            "their Undo stay as they are."
        ),
    ),
    "recovery_max_bytes": SettingDetails(
        decides=(
            "The most bytes the regular files in the recovery location (Recovery folder) may "
            "hold after a write. It is stored in bytes (1-1,125,899,906,842,624, that is up "
            "to 1 PiB), while the desktop shows and edits it in whole GiB (1-1,048,576 GiB). "
            "Enforced, by every interface, when Recovery capacity limit is Limit by disk "
            "space or Limit by files and disk space; the settings update saves it, in bytes."
        ),
        options=(
            level(
                "1-1,125,899,906,842,624 bytes",
                "A write whose projected bytes (the bytes there now plus the size of every file "
                "it backs up) would exceed the value is blocked before any change.",
            ),
            level(
                "Not a whole number of GiB",
                "A value set through changing Settings (for example 500 MiB) is enforced "
                "exactly; the desktop shows it rounded to the nearest whole GiB (at least 1) "
                "and keeps the exact value when Settings is saved without changing this "
                "control (changing it stores the whole GiB shown).",
            ),
            level(
                "Above the proposed limit",
                "Allowed, with a warning: Settings > Backups and recovery shows the limit "
                "proposed from the recovery volume (Proposed: N GiB, based on the free space "
                "on the volume, keeping the low-disk reserve free) and saving a larger value "
                "asks you to confirm it; changing Settings and a profile import save it and "
                "return the warning in `warnings` (the CLI prints it). Above what the volume "
                "could hold at all (the folder's usage plus the free space minus the reserve) "
                "the warning is stronger: the recovery folder could then fill the disk before "
                "the limit stops a write.",
            ),
            level(
                "Any value, with Disabled or Limit by file count",
                "Not enforced; the desktop control is disabled.",
            ),
            level(
                "Any value, with Recovery limit sizing Follow the proposal",
                "Not enforced: each capacity check enforces the limit proposed from its own "
                "measurement instead; the saved value applies again when the volume cannot be "
                "measured or the sizing is Manual.",
            ),
        ),
        default=(
            "5 GiB (5,368,709,120 bytes): room for many sessions of full-file backups while "
            "still stopping well before an ordinary backup disk fills; with both limits on, "
            "whichever is reached first stops the write. Settings > Backups and recovery "
            "proposes a "
            "limit "
            "sized to the recovery volume, and Use proposed sets it."
        ),
        example=(
            "A recovery folder on M: holds about 256 GiB, the limit is 256 GiB and the volume "
            "has more than 10 TB free, so most planned duplicates batches are refused (256.4 "
            "GiB projected; 256.0 GiB allowed). With 9.1 TiB free of 14.6 TiB and the 5% "
            "reserve (745 GiB), the headroom is 8.4 TiB and the proposal at the default 50% "
            "share is about 4,500 GiB; a limit of 1 TiB is below it (no warning); 20 TiB is "
            "beyond what M: could hold (strong warning)."
        ),
        interactions=(
            "Only enforced with Recovery capacity limit set to Limit by disk space or Limit "
            "by files and disk space, and Recovery limit sizing Manual; it measures Backup "
            "directory. The proposal it is compared with uses Proposal share of free space "
            "and Low disk warning as the reserve. Low disk warning looks at the whole disk's "
            "free space instead of this folder's size. Retention (Retention (days)) and Clear "
            "all backups free room. A refusal names the projected need, this limit and, when "
            "higher, the proposal."
        ),
        when_to_change=(
            "Raise it when the backup disk has room and you keep backups for Undo (Use proposed "
            "gives a value that leaves the reserve and part of the free space untouched); keep "
            "it below what the volume can hold so that the limit, not a full disk, stops a "
            "write."
        ),
        safety=(
            "Reaching it never deletes anything and never weakens a write: the action is "
            "refused before its backup, staging or any file change, and existing backups and "
            "their Undo stay as they are."
        ),
    ),
    "recovery_min_free_percent": SettingDetails(
        decides=(
            "When BeatNeat warns that an action would leave the disk holding the Backup "
            "directory short of space. Each capacity check measures the disk's free space "
            "live, subtracts the bytes the action's backups would take and compares the "
            "projected free space, as a percentage of the disk's size, with this value. Read "
            "by the same actions as the recovery limits, in every interface; the settings "
            "update saves it."
        ),
        options=(
            level("0", "No warning."),
            level(
                "1-50",
                "When the projected free space falls below the value, the desktop asks Low "
                "Backup Disk Space (Continue with this operation?, No by default) before an "
                "Apply, Bulk Apply, cover embed, Rename or duplicate removal, and the credits "
                "and comment-frame confirmations include the warning; automation previews "
                "report `low_disk_warning` and the message in `recovery_capacity` and never "
                "stop for it. The Settings usage status shows it too.",
            ),
        ),
        default=(
            "5 %: below that a disk is close to full for the next backups, and the warning "
            "comes early enough to clean up or move backups first."
        ),
        example=(
            "A 200 GB backup drive has 12 GB free. With a 5% warning threshold, an operation "
            "that needs 3 GB for backups triggers the warning."
        ),
        interactions=(
            "Applies whatever Recovery capacity limit says, including Disabled. Unlike "
            "Maximum recovery space, which limits the Recovery folder, it looks at the whole "
            "disk of Recovery folder. Not bound into a preview."
        ),
        when_to_change=(
            "Raise it when the backup disk also holds data that must not run out of room; set "
            "0 when the disk is dedicated to backups and you rely on the recovery limits alone."
        ),
        safety=(
            "It only warns: it never blocks an automation write, deletes anything or changes a "
            "backup, and declining the desktop question leaves every file unchanged. It is also "
            "the reserve a proposed recovery limit always leaves free."
        ),
    ),
    "recovery_limit_proposal_share_percent": SettingDetails(
        decides=(
            "How large the recovery limit proposed from the recovery volume is. The proposal "
            "is the recovery folder's current usage plus this share of the volume's free "
            "space beyond the low-disk reserve (Low disk warning percent of the volume's "
            "size), rounded down to a tidy number (two significant figures of GiB, such as "
            "4,500 GiB). Because the share is at most 90%, a proposal can never use all "
            "available space: it always leaves the reserve and the rest of the headroom free. "
            "With no headroom beyond the reserve the proposal is the current usage (no "
            "growth), and the explanation says why. A file-count proposal follows from the "
            "space proposal at the folder's average file size. Read by Settings > Backups and "
            "recovery (Proposed: ...), the warnings of changing Settings and profile imports, "
            "the recovery-space proposal, backups status, every refusal at the recovery "
            "limit, the planned batches' recovery forecast and, with Recovery limit sizing "
            "Follow the proposal, every capacity check."
        ),
        options=(
            level(
                "1-49 %",
                "A cautious proposal: the recovery folder may grow into less than half of the "
                "headroom (free space minus the reserve), leaving most of the volume's free "
                "space to other data.",
            ),
            level(
                "50-90 %",
                "A larger proposal, for a volume used mostly for recovery copies. Even at 90% "
                "the reserve and a tenth of the headroom stay free; 100% cannot be chosen.",
            ),
        ),
        default=(
            "50 %: the recovery folder may take half of what is free beyond the reserve, so a "
            "proposal leaves the volume plenty of room for everything else on it, while a "
            "large recovery volume still gets a limit of terabytes rather than gigabytes."
        ),
        example=(
            "A recovery folder on M: holds 255.9 GiB in about 31,000 files; M: has 9.1 TiB "
            "free of 14.6 TiB. The 5% reserve is 745 GiB, the headroom 8.4 TiB; at 50% the "
            "proposal is 255.9 GiB + 4.2 TiB = 4,540 GiB, rounded down to 4,500 GiB, and the "
            "file-count proposal at 8.4 MiB per file is 540,000 files. At 25% it would be "
            "about 2,400 GiB; on a nearly full volume (free space at or below the reserve) it "
            "is the 255.9 GiB already there."
        ),
        interactions=(
            "Uses Low disk warning as the reserve and Recovery folder for the volume. "
            "Compared with Maximum recovery space and Maximum recovery files for the "
            "warnings; with Recovery limit sizing Follow the proposal it sizes the enforced "
            "limit. A network volume (a mapped drive or a UNC share) is proposed from the "
            "sizes its server reports; a volume whose size cannot be read gives no proposal, "
            "with the reason."
        ),
        when_to_change=(
            "Lower it when the recovery volume holds other data that must keep room to grow; "
            "raise it when the volume is dedicated to recovery copies."
        ),
        safety=(
            "It never deletes or moves anything and never lets a write past a limit by "
            "itself: with Manual sizing it only changes the proposal shown and the warnings, and "
            "a write is still checked against the saved limits."
        ),
    ),
    "recovery_limit_sizing": SettingDetails(
        decides=(
            "Whether the recovery limits are the values you save or the limit proposed from "
            "the recovery volume. Read by every capacity check (each write and its preview, "
            "in the desktop, CLI, HTTP API and MCP), the planned batches' recovery forecast, "
            "the recovery-space proposal and the warnings of changing Settings."
        ),
        options=(
            choice(
                "manual",
                "Manual (my values are the limits)",
                "Maximum recovery space and Maximum recovery files are enforced as saved. The "
                "proposal is shown beside them (Proposed: N GiB, with Use proposed), a refusal "
                "names it when it is higher, and a saved value above it is allowed with a "
                "warning (a stronger one beyond what the volume could hold).",
            ),
            choice(
                "follow_proposal",
                "Follow the proposal",
                "Each capacity check computes the proposal from its own measurement (the "
                "folder's usage, the volume's free space, the reserve and the share) and "
                "enforces it, never more: the space limit, and the file count when one is "
                "proposed (an empty folder has no average file size, so the saved count "
                "applies). As the folder grows the proposal grows with it, but each check only "
                "allows the share of what is then free beyond the reserve, so the reserve is "
                "never taken. When the volume cannot be measured the saved limits apply.",
            ),
        ),
        default=(
            "Manual: the limits stay the values you chose; the proposal and its warnings help "
            "you choose them."
        ),
        example=(
            "A 13-batch duplicates run with a 256 GiB limit and about 74 GiB of copies to "
            "move: Manual refuses the batches beyond 256 GiB (the preview says so first: N "
            "batches would exceed the recovery limit, need 74.0 GiB more, proposed "
            "limit 4,400 GiB); Follow the proposal enforces about 4,400 GiB at the first batch "
            "and a little more at each later one, so every batch runs while the volume keeps "
            "its 5% reserve and half of the remaining headroom free."
        ),
        interactions=(
            "Only matters when Recovery capacity limit enforces a limit. Follow the proposal "
            "sizes the limit with Proposal share of free space and Low disk warning and "
            "ignores Maximum recovery space and, when a count is proposed, Maximum recovery "
            "files; it is bound into an auto-deduplicate preview's recovery policy with them."
        ),
        when_to_change=(
            "Follow the proposal when you would rather the limit grow with the volume than "
            "adjust it by hand; keep Manual when the recovery folder must stay within a size "
            "you decide."
        ),
        safety=(
            "Neither choice deletes recovery copies or weakens a write: a write beyond the "
            "enforced limit is refused before its backup, staging or any file change."
        ),
    ),
    "backup_retention_days": SettingDetails(
        decides=(
            "The age the desktop's Review eligible backups (Settings > Backups and recovery > "
            "Backups and Undo > Backup cleanup) uses to choose transaction backups that may "
            "be pruned. Only the desktop reads it, and it uses the number in the box when you "
            "press the button, saved or not; the automation operations backups preview / "
            "pruning take their own `retention_days` (30 when omitted) and ignore this "
            "setting."
        ),
        options=(
            level(
                "1-3,650",
                "A backup is eligible when its metadata or cover Apply ended without changing "
                "the file (aborted, rolled back, not promoted), or committed and was then "
                "undone successfully, and the latest event of that Apply or its Undo is older "
                "than this many days. A committed write that was never undone stays "
                "Undo-eligible and is never eligible, however old. The dry run shows the exact "
                "transactions, files and bytes; pruning needs a second confirmation and deletes "
                "those files permanently.",
            ),
            level(
                "Lower or higher",
                "A lower value offers more backups in the next dry run, down to those of failed "
                "or undone writes that ended a day ago (1); a higher value keeps them out of the "
                "dry run longer, up to ten years (3,650). The value changes only what is offered: "
                "a committed write that was never undone is not offered at any value.",
            ),
        ),
        default=(
            "30 days. The value only sets what the manual dry run offers; nothing is ever "
            "deleted because of it alone."
        ),
        example=(
            "With 30 days selected, a tag write undone 45 days ago can appear in the next "
            "cleanup preview."
        ),
        interactions=(
            "Checks full copies kept in the Recovery folder with either setting. Clear all "
            "backups is separate and ignores this age: it retires the backup of every "
            "terminal transaction (and with it their Undo), to the Recycle Bin or "
            "permanently. Neither touches interrupted-stage copies, truncated-frame repair "
            "backups or managed-recovery folders."
        ),
        when_to_change=(
            "Lower it before a cleanup to include more recent failed or undone writes; raise it "
            "to keep those backups longer. To free space taken by committed writes, use Clear "
            "All Backups, knowing that it ends their Undo."
        ),
        safety=(
            "Backups are never deleted automatically or as a side effect of saving Settings, "
            "and pruning is unavailable in Safe Mode. The dry run is read-only; at confirmation "
            "the whole plan is checked again (every file's identity, no links or reparse "
            "points) and nothing is removed if anything changed. Active, recovery-required and "
            "Undo-eligible transactions are always protected, and Activity keeps every "
            "transaction."
        ),
    ),
    "apply_changes_immediately": SettingDetails(
        decides=(
            "Whether ordinary desktop Apply, Bulk Apply, Approve and apply now and filename-only "
            "Rename ask before writing. The same choice covers moves. BeatNeat always asks "
            "before removing a date, genre, track or disc and keeps a verified backup of that "
            "file. It also asks when companion files move, playlists change or a choice is "
            "needed. Only the desktop reads this setting. The CLI, HTTP API and MCP still need "
            "the preview's exact confirmation ID and separate authorization to remove a move's "
            "source."
        ),
        options=(
            on(
                "Clicking Apply or Rename is the authorization to write the exact reviewed "
                "tags, cover, filename and destination at once. While one write runs, another "
                "approved single-file Apply can be queued; writes still run one at a time."
            ),
            off(
                "Apply and Rename show the planned changes and wait for confirmation. The same "
                "question covers any move or rename in that plan."
            ),
        ),
        default=(
            "Off: a write is a deliberate act, and the confirmation is the last look at exactly "
            "what will change, renames and moves included."
        ),
        example=(
            "With this on, clicking Apply confirms the write after you approve a track's new title."
        ),
        interactions=(
            "Full Auto has its own Full Auto confirmation and a cover replacement its "
            "Replacement prompt; neither follows this setting. Low disk warning still asks, a "
            "Recovery capacity limit block still stops the write, and whether the write can "
            "be undone follows Backup strategy."
        ),
        when_to_change=(
            "Turn it on for long Review sessions in which you check each proposal before "
            "approving it and want no second window per file; leave it off while you are still "
            "learning what Apply changes."
        ),
        safety=(
            "BeatNeat still checks the source and available space, rehearses the write, verifies "
            "the backup and result, refuses collisions and records the change in Activity. File "
            "Undo depends on the backup kept under Backup strategy."
        ),
    ),
    # 0.8.61: the guard of the checks before an Apply (an Apply prepared for 12 minutes).
    "apply_checks_stall_minutes": SettingDetails(
        decides=(
            "At the default 5 minutes, a file read or folder search that has not moved for that "
            "time ends the desktop's work before a single Apply, Approve & Apply or Bulk Apply, "
            "with nothing written and the approval kept. The checks read the file (its "
            "identity, its tags, the write rehearsed in memory) and the library (the playlists "
            "that name the file, the recovery "
            "folder's usage) and change nothing. While they run, Review's progress line names "
            "the step, how long it has run and, for a search through folders, how many folders "
            "it has looked at. A step that makes no progress for this long is cancelled: "
            "nothing is written, the approval stays, and the message names the step that stalled. "
            "Only the desktop reads this setting: the background server's previews (CLI, HTTP "
            "API and MCP) answer each request on their own."
        ),
        options=(
            level(
                "1-60 minutes",
                "Shorter: a stalled step (a file that cannot be read, a network folder that "
                "stopped answering) is reported sooner. Longer: a very slow network share gets "
                "more time between two answers.",
            ),
            level(
                "5 minutes (default)",
                "Every check of a healthy file answers in seconds, and a search through folders "
                "reports progress after each folder, so only a step that has really stopped "
                "reaches five minutes.",
            ),
        ),
        default=(
            "5 minutes: long enough for a slow network share to answer, short enough that a "
            "stuck Apply never keeps the window busy for long."
        ),
        example=(
            "A rename makes the checks look through 25,000 library folders for playlists that "
            "name the file. The progress line shows the folders counted so far, so the search "
            "keeps going. If the share stops answering, the count stops too, and five minutes "
            "later the checks are cancelled with a message that the playlist search made no "
            "progress for 5 minutes and nothing was changed."
        ),
        interactions=(
            "Cancel on Review's progress line ends the checks at any time; a step that does not "
            "answer within a few seconds is left behind and its late result is ignored, so the "
            "window is free at once. The write itself, once it starts, is never cut off part-way "
            "(its verified backup, journal and Undo finish). Recovery usage check and Recovery "
            "usage refresh decide how often the recovery folder is counted."
        ),
        when_to_change=(
            "Raise it when the recovery folder or the library is on a share that sometimes "
            "pauses for minutes; lower it to hear sooner about a file that cannot be read."
        ),
        safety=(
            "Stopping the checks never changes a file or the approval: nothing before the "
            "confirmation writes the file, and an Apply whose checks were stopped is not started."
        ),
    ),
}
