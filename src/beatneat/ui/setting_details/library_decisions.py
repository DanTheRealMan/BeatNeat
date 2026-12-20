"""Explanations of Settings > Library: reviewer decisions, covers, settling held tracks, track
numbers, reviewer values and lossless conversion.

The reviewer-decision rows decide how Full Auto and research follow durable reviewer decisions
(stale, pending and cover decisions included). The other rows cover candidate-free cover writes,
compilation folder art, live and remix sources, album folders, track numbers on an album change,
values approved without research and the WAV and SHN conversion to FLAC.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "reviewer_decisions_in_full_auto": SettingDetails(
        decides=(
            "When on, a keep settles the track with nothing written, a hold leaves it alone, and a "
            "fitting release or values decision becomes its manual approval on the current "
            "research run, written like any other. The desktop neither records nor shows these "
            "decisions. Before any route, the track's decision is reconciled with its current "
            "research and file, and it decides what Full Auto may do with the track. The desktop, "
            "CLI, HTTP API and MCP read the same saved setting; the settings update saves it."
        ),
        options=(
            on(
                "A `keep` settles the track as reviewed (`reviewer_kept`) and a `hold` leaves it "
                "alone (`reviewer_hold`), both with nothing written and no attention needed. A "
                "`candidate` decision (a MusicBrainz release) or a `values` decision that still "
                "fits becomes the track's manual approval on the current research run and is "
                "written as it stands, like any manual approval. A decision already written that "
                "the file still carries is not written again (`reviewer_decision_written`); a "
                "release research has not offered yet waits (`reviewer_decision_pending`); a "
                "decision that cannot become the approval is `manual_release_review` "
                "(`reviewer_decision_not_approved`), and one that no longer fits follows Stale "
                "decisions. Items add `reviewer_decision` and the result counts each outcome "
                "(`reviewer_kept_count`, `reviewer_decision_approved_count`, ...)."
            ),
            off(
                "Full Auto does not read the decisions: research's proposals and Full Auto's "
                "own rules decide, and cover decisions are not used either. The decisions "
                "stay recorded and listed (the Review decisions list, the Review queue), and "
                "the Review decisions check can still make a candidate or values decision the "
                "track's approval, which Full Auto then writes like any manual approval."
            ),
        ),
        default=(
            "On: a decision belongs to the track, not to one research run's candidate id or to "
            "the file's path, so new research and renames do not lose it, and Full Auto follows "
            "it instead of overriding a track a person decided."
        ),
        interactions=(
            "Read only while Full Auto Process is on. Stale decisions, Pending decisions and "
            "Cover decisions take effect only while this is on. The value itself is not bound "
            "into the Full Auto preview (the run reads it as it reaches each track), but "
            "cover decisions become the preview's artwork choices, so turning it off for a "
            "batch with a cover decision invalidates a pending confirmation ID. Research "
            "after a decision governs research separately, and an approval a decision makes "
            "is a manual one, so Moderate evidence does not reduce it."
        ),
        when_to_change=(
            "Keep it on when decisions are recorded through the API or MCP (a review script, an "
            "agent). Turn it off only to let Full Auto's own evidence handle decided tracks "
            "again, for example while auditing the decisions; nothing recorded is lost."
        ),
        safety=(
            "A rejected release is never approved automatically either way "
            "(`reviewer_rejected_release`), and Approve All leaves decided tracks out. A "
            "decision's approval is written only through Full Auto's preview, confirmation and "
            "write transaction with a verified backup and Undo; recording, revoking and "
            "reconciling decisions never write media."
        ),
        example=(
            "If a reviewer chose Keep for a track and the file still matches that decision, "
            "Full Auto settles the track without a write."
        ),
    ),
    "reviewer_decision_stale_route": SettingDetails(
        decides=(
            "When a track's audio fingerprint changes, a kept title, album or year changes, or "
            "complete research no longer offers the chosen release, the default lets normal "
            "evidence rules decide and reports a warning. A written decision also no longer fits "
            "when the values it put in the file are gone after an Undo or a later write, and the "
            "artist a keep accepted is not compared. The decision is recorded stale and never "
            "written again whatever this value. Every interface reads the same saved setting; the "
            "settings update saves it."
        ),
        options=(
            choice(
                "ordinary",
                "Take the ordinary route",
                "Full Auto treats the track as if it had no decision and its normal evidence "
                "rules decide; the item reports `reviewer_decision` with `stale_route`, "
                "`stale_reason` and a warning, and the batch counts "
                "`reviewer_decision_stale_not_held_count`.",
            ),
            choice(
                "ordinary_attention",
                "Take the ordinary route and flag it",
                "The same, and the track requires attention.",
            ),
            choice(
                "hold",
                "Hold the track",
                "Full Auto writes nothing for the track and reports `reviewer_decision_stale` "
                "(requires attention) until you revoke the decision (withdrawing a Review "
                "decision) or record a new one.",
            ),
        ),
        default=(
            "Take the ordinary route: a decision that no longer fits should not stop the "
            "library's processing; it is reported so you can revoke or replace it."
        ),
        interactions=(
            "Replaces the older switch `reviewer_decision_stale_holds`: a saved settings "
            "document that still carries it (it stored true whatever anyone chose) takes this "
            "default, a v34 or v35 settings profile maps false to the ordinary route and "
            "keeps the current value for true, and Settings refuses the old name. Read only "
            "while Reviewer decisions and Full Auto Process are on; Research after a decision "
            "also records decisions stale. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Choose Hold the track when your decisions are authoritative and a changed file "
            "should wait for you; choose the flagged route to keep processing but list them."
        ),
        safety=(
            "No value re-applies a stale decision, so an Undo stands (an undone write stays "
            "undone on the ordinary route too: the undone approval's manual decision protects "
            "the track). The ordinary route keeps every Full Auto safeguard (evidence gates, "
            "preview, verified backup, write transaction with Undo); a rejected release is "
            "never approved automatically."
        ),
        example=(
            "A track's audio changes after someone chose Keep. Choose Hold the track to send it "
            "back for a decision."
        ),
    ),
    "reviewer_decision_pending_attention": SettingDetails(
        decides=(
            "When on, a track whose decision waits on incomplete research, such as after a "
            "provider outage, is listed among the attention items; off, it waits quietly until "
            "research offers the release. Every interface reads the same saved setting."
        ),
        options=(
            on("The track requires attention, so it appears among the attention items."),
            off(
                "Full Auto writes nothing for it and leaves it quietly until research offers "
                "the release, when the decision becomes the track's approval."
            ),
        ),
        default=(
            "Off: a pending decision resolves itself once research completes, so it is not an "
            "attention item by default."
        ),
        interactions=(
            "Read only while Reviewer decisions and Full Auto Process are on; the Review "
            "decisions check makes a pending decision the approval as soon as research offers "
            "its release. Not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it on when provider outages leave decisions pending for long and you want "
            "them in the attention list."
        ),
        safety=(
            "Either way nothing is written for a pending decision, and the decision itself never "
            "changes; a later approval goes through Full Auto's preview, verified backup and "
            "write transaction with Undo."
        ),
        example=(
            "A provider outage leaves a chosen release out of the results. Turn this on to list "
            "the waiting track among items that need attention."
        ),
    ),
    "reviewer_decision_covers_in_full_auto": SettingDetails(
        decides=(
            "When on, a track's recorded cover decision joins the bound preview, and Full Auto "
            "embeds its image over the current cover, even on a kept album, or keeps that cover "
            "for Keep current. Read by the Full Auto preview (execute recomputes the same "
            "preview), whichever interface starts the batch; every interface reads the same saved "
            "setting and the settings update saves it."
        ),
        options=(
            on(
                "The cover decision joins the preview's `artwork_choices` (a choice the request "
                "names for the path wins) and is bound by the confirmation like any reviewed "
                "cover. `artwork_choices_from_decisions` lists the decisions used and "
                "`artwork_choice_decision_errors` the ones that could not be (an image file that "
                "changed or is gone, a decision that no longer fits), without failing the "
                "preview. Full Auto then embeds that cover in place of the current one, also on "
                "a kept album, or keeps the cover for `keep_current`."
            ),
            off(
                "Only the batch's own `artwork_choices` count. Cover decisions stay recorded and "
                "listed, but Full Auto chooses artwork as it does for a track without a choice."
            ),
        ),
        default=(
            "On: a cover a reviewer chose once stays the track's "
            "cover choice for every later batch, without repeating it in each request."
        ),
        interactions=(
            "Needs Reviewer decisions on as well; with that off, cover decisions are ignored "
            "whatever this value. The decided covers are part of the Full Auto preview, so "
            "changing this setting while a track of the batch has a cover decision "
            "invalidates a pending confirmation ID. A held track's decided cover follows Held "
            "tracks' covers and, without a Review candidate, Covers without a candidate; a "
            "cover named by URL and SHA-256 is fetched and kept like any reviewed cover "
            "(Reviewed covers: keep the bytes)."
        ),
        when_to_change=(
            "Keep it on when covers are reviewed through the API or MCP. Turn it off to let a "
            "batch use Full Auto's own artwork ranking, or explicit `artwork_choices`, for "
            "tracks that carry an older cover decision."
        ),
        safety=(
            "Every image check still applies (allowed image hosts, the bound SHA-256, "
            "decoded-image validation) and each embed is an artwork transaction with a verified "
            "backup and Undo. A cover decision that no longer fits, or whose image file "
            "changed, is skipped and reported, never written."
        ),
        example=(
            "You recorded Keep current cover. Full Auto uses that choice when its preview has "
            "no other cover selected for the track."
        ),
    ),
    "reviewer_decisions_close_research": SettingDetails(
        decides=(
            "What a research run that completes (Identify, Deep Research, Library processing "
            "with Process To Approval, the research Full Auto runs before its decisions) does "
            "with its new proposals for a track whose reviewer decision is a keep that still "
            "fits, or a candidate or values decision that is written and still in the file, "
            "and whether Library processing (Process To Approval, Process To Approval, Full "
            "Auto's evidence preparation) researches such a closed row again. It is read "
            "wherever research stores its results and wherever Library processing picks its "
            "tracks, so every interface follows the same saved setting; the settings update "
            "saves it. Recording a keep closes the track's row by itself, whatever this "
            "value."
        ),
        options=(
            on(
                "The new proposals are closed instead of sending the track back to Review: a "
                "kept track's row stays closed as 'Kept as reviewed', and a written decision's "
                "row is closed as 'A reviewer's decision is written'. Library processing then "
                "does not research such a row again while the file is unchanged. A decision "
                "research finds no longer fits (the audio, the kept tags or the written values "
                "changed) is recorded stale."
            ),
            off(
                "Library processing researches a closed row again under its ordinary rules, "
                "the new proposals return the track to Review, and research records no "
                "decision stale (Full Auto and the Review decisions check still check the "
                "fit). Recording a keep still closes the track's current Review row: that is "
                "the keep itself, not research."
            ),
        ),
        default=(
            "On: without it, every research pass sends decided tracks back to Review with "
            "proposals a reviewer has already answered, so settled rows keep returning to the "
            "queue."
        ),
        interactions=(
            "Stands apart from Full Auto: research reads it whether or not Full Auto Process "
            "is on, and it is not part of the Full Auto preview. What a stale decision means "
            "for a write is decided by Reviewer decisions and Stale decisions."
        ),
        when_to_change=(
            "Keep it on so decided tracks stay out of the Review queue. Turn it off to see what "
            "new research proposes for decided tracks, for example after a provider or policy "
            "change, and review those proposals again."
        ),
        safety=(
            "Closing proposals writes nothing to media; the decision, the research run and the "
            "closed candidates stay in the database. A decision that no longer fits never "
            "closes research."
        ),
        example=(
            "If research runs again on a track you kept and the decision still fits, the new "
            "proposals stay closed."
        ),
    ),
    "full_auto_cover_only_without_candidate": SettingDetails(
        decides=(
            "When on, a reviewed cover reaches a track research found nothing for, or whose tags "
            "were already right, as a cover-only write to that file alone; the track stays held "
            "with tags and name unchanged. Two operations read it: Full Auto's held-track cover "
            "step (the Full Auto preview and confirmation, for a track it holds that has an "
            "`artwork_choices` cover) and the cover retries (the cover retry preview and "
            "confirmation). The explicit the cover-only write preview and confirmation operations "
            "are not governed by it. Every interface reads the same saved setting; the settings "
            "update saves it."
        ),
        options=(
            on(
                "The cover is written as a candidate-free cover-only write (the cover-only "
                "write path, scope exact: only this file). The image is resolved from the "
                "reviewer's image file, the reviewed-cover store by SHA-256, a remembered "
                "discovery of the file or of the reviewer's values, a batch sibling of the "
                "same album, or the reviewed URL and SHA-256; one that cannot be found is "
                "reported `reviewed_choice_unavailable`. The track stays held with its tags "
                "and name unchanged; Full Auto items add `artwork_embedded_on_hold` and "
                "`artwork_cover_only_without_candidate`, retry results `cover_only`."
            ),
            off(
                "Such a cover is excluded as `no_review_candidate` and nothing is written; a "
                "cover retry stays on the list."
            ),
        ),
        default=(
            "On: a track without a Review candidate, for example one whose tags were already "
            "right, would otherwise get its reviewed cover only through tools outside "
            "BeatNeat, and a kept track's cover decision needs the same write."
        ),
        interactions=(
            "In Full Auto it is reached only while Held tracks' covers is on; the cover comes "
            "from the batch's `artwork_choices` or a track's cover decision (Cover decisions, "
            "Cover decisions), and retries come from Reviewed covers: retry alone. A Full "
            "Auto preview with `artwork_choices` binds the value, and so does the cover-retry "
            "preview, so changing it invalidates those pending confirmation IDs. A Backup "
            "directory is required for every write."
        ),
        when_to_change=(
            "Keep it on so reviewed covers reach every track they were chosen for. Turn it off "
            "if a cover should only ever be written together with an approved Review candidate."
        ),
        safety=(
            "Every image check applies (allowed hosts, the reviewed SHA-256 with its uncached "
            "refetch, decoded-image validation), and the write is an artwork transaction with "
            "a verified backup, journal and Undo cover write. Damaged, changed or refused "
            "files, a full recovery location and a release kept whole are still excluded, and "
            "tags and filenames never change."
        ),
        example=(
            "A track has the right tags and no Review candidate. With this on, an eligible "
            "held-track write can use a cover you chose for that exact file."
        ),
    ),
    "full_auto_quarantine_compilation_folder_art": SettingDetails(
        decides=(
            "What Full Auto Process (Full Auto) does after its writes with the folder images "
            "of a folder whose written tracks it moved off a compilation (a chart, promo or "
            "DJ series, or a Various Artists album) that no track of the folder still names: "
            "a Folder.jpg or AlbumArt image left there is the compilation's sleeve, which "
            "Plex shows as every album's poster. The step runs after the post-apply Plex sync "
            "and before the delayed poster checks, with or without Plex. Every interface "
            "reads the same saved setting; the settings update saves it."
        ),
        options=(
            on(
                "In each such mixed-album folder outside the configured intake folders and "
                "their subfolders, the folder images whose perceptual hash is within 8 bits "
                "of no track's embedded front cover (at most 64 tracks read) move to verified "
                "managed recovery in the backup folder, one journaled operation per folder "
                "(`origin` `full_auto_compilation_sleeve`). The result adds "
                "`folder_art_quarantine` (its `undo` is folder art restore with the batch id; "
                "Library > Folder Artwork restores them) and the event "
                "`folder_art_quarantined`, and the written tracks of those folders join the "
                "delayed poster check."
            ),
            off(
                "The folders are only reported (`folder_art_attention`); folder art "
                "quarantine preview and confirmation remain for moving the images yourself."
            ),
        ),
        default=(
            "On: a compilation's sleeve left as the folder image is the usual reason a Plex "
            "poster still differs after the writes and the delayed poster check, and once the "
            "sleeve is moved away one re-sync fixes the poster."
        ),
        interactions=(
            "Bound into every Full Auto preview, so changing it invalidates a pending "
            "confirmation ID. Needs a Backup directory (Backup directory; without one nothing "
            "moves, `no_backup_directory`) and room under the recovery limits, Maximum "
            "recovery files and Maximum recovery space; a folder over them is skipped "
            "(`recovery_capacity_required`). Check posters twice adds the second delayed "
            "poster check those albums join."
        ),
        when_to_change=(
            "Keep it on for libraries whose compilations Full Auto splits into their own "
            "albums. Turn it off if folder images are curated by hand or managed by another "
            "program, and review the reported folders yourself."
        ),
        safety=(
            "Images are never deleted or sent to the Recycle Bin: each is a verified copy in "
            "managed recovery that folder art restore puts back. An image an album of the "
            "folder still embeds, an unreadable image and the configured intake folders are "
            "never touched, and the track writes are already committed: a failure here is "
            "reported and undoes nothing."
        ),
        example=(
            "After the last track in an eligible mixed folder moves off a chart set, Full Auto "
            "can put its old sleeve in managed recovery. Undo can restore it."
        ),
    ),
    "full_auto_keep_live_remix_sources": SettingDetails(
        decides=(
            "When on, Full Auto keeps the current tags of a live or remix album's track that "
            "research matched to a studio version and closes its Review row, which a reviewer can "
            "reopen. The proposal may be the song's studio or album version, and the row is "
            "closed as Kept current: live or remix source. Every interface that starts Full Auto "
            "reads it."
        ),
        options=(
            on(
                "The current tags are kept and the Review row is closed with origin full_auto; "
                "a reviewer can reopen it in Review."
            ),
            off("Such tracks stay in Review for a reviewer, on every Full Auto pass."),
        ),
        default=(
            "On: research often proposes the studio recording for a file from a live or remix "
            "album, and without this such a track goes back to Review on every Full Auto pass."
        ),
        interactions=(
            "Compilation albums still keeps a chart or promo series from being settled; Album "
            "folder size and Various Artists originals settle other held tracks. Not bound "
            "into the Full Auto preview."
        ),
        when_to_change=(
            "Turn it off when live and remix files should be reviewed by hand, for example "
            "while cleaning up a library of bootleg live recordings."
        ),
        safety=(
            "Settling writes nothing to the file: it records a Review decision a reviewer can "
            "reopen; any later write needs the usual preview, verified backup and write "
            "transaction with Undo."
        ),
        example=(
            "A live track is held after research suggests the studio version. With this on, "
            "Full Auto keeps the current live tags and closes the Review row."
        ),
    ),
    "full_auto_album_folder_min_tracks": SettingDetails(
        decides=(
            "A held track whose folder agrees with its tags, though research proposed another "
            "release, is settled as Verified correct as is once the folder holds this many tracks "
            "of its album under one album artist. The album must not be a compilation title or a "
            "chart series, and its artist must match the album artist. Every interface that "
            "starts Full Auto reads it."
        ),
        options=(
            level("2", "Two-track folders of one album are settled too."),
            level(
                "3-20",
                "Only folders with at least this many tracks of the album are settled; the "
                "rest stay in Review.",
            ),
        ),
        default=(
            "3: three tracks of one album with one album artist in a folder rarely agree by "
            "chance, while two matching tracks are often a pair of singles or a partial copy; "
            "three is the smallest number that still shows an album folder."
        ),
        interactions=(
            "Compilation albums still keeps a chart or promo series from being settled; Live "
            "and remix sources settles live and remix sources. Not bound into the Full Auto "
            "preview."
        ),
        when_to_change=(
            "Raise it to settle only fuller album folders when partial folders hold wrong "
            "albums; lower it to 2 for a library of two-track singles folders."
        ),
        safety=(
            "Settling writes nothing to the file: it records a Review decision a reviewer can "
            "reopen; any later write needs the usual preview, verified backup and write "
            "transaction with Undo."
        ),
        example=(
            "At a minimum of three, two otherwise consistent tracks in the same album folder "
            "are too few for Full Auto to settle that held album."
        ),
    ),
    "album_change_track_numbers": SettingDetails(
        decides=(
            "By default a write gives the track its position on the new release when research "
            "recorded it and clears track and disc numbers and totals otherwise, so compilation "
            "numbers never survive the move. Without an album change the file always keeps its "
            "numbers. Read by Review Apply (the Apply preview and confirmation, Bulk Apply), Full "
            "Auto (the Full Auto preview and confirmation) and Approve with my values (explicit "
            "numbers). Every interface reads the same saved setting; the settings update saves it."
        ),
        options=(
            choice(
                "release_or_clear",
                "Use the new release's numbers, otherwise clear them · Recommended",
                "When research recorded the track's position on the new release, its track "
                "number and total and disc number and total are written; when it did not, all "
                "four are cleared rather than left wrong.",
            ),
            choice(
                "release_or_keep",
                "Use the new release's numbers, otherwise keep the old ones",
                "The new release's positions when research found them; otherwise the file's old "
                "numbers stay. Full Auto then marks the track as needing attention "
                "(`release_positions_unverified`), because the kept numbers were not verified "
                "for the new album.",
            ),
            choice(
                "keep",
                "Always keep the file's track and disc numbers",
                "No write changes track or disc numbers, even when research knows the new "
                "release's positions. A Full Auto album change that keeps numbers is reported "
                "`release_positions_unverified`, and Approve with my values refuses explicit "
                "numbers until the setting changes.",
            ),
        ),
        default=(
            "Use the new release's numbers, otherwise clear them: numbers carried over from a "
            "compilation are wrong on the new album, and an empty number is better than a wrong "
            "one."
        ),
        interactions=(
            "Bound into the Full Auto preview, so changing it invalidates a pending "
            "confirmation ID. Only an album change counts: a locked or kept album, including "
            "a Moderate evidence route that keeps the album, never changes the numbers. "
            "Numbers a reviewer supplies with Approve with my values need an album change too "
            "and follow this setting."
        ),
        when_to_change=(
            "Keep the default for libraries where tracks come off compilations. Choose keep the "
            "old ones if your files' numbers are curated and you prefer them to an empty field; "
            "choose Always keep only when no album change should ever touch numbering."
        ),
        safety=(
            "No value invents a number: a written number is the new release's own position or "
            "the file's own. Each write still goes through its preview, a verified backup and "
            "the write transaction with Undo."
        ),
        example=(
            "A song moves from track 18 on a compilation to track 4 on the artist's album. With "
            "the recommended choice, the preview uses track 4 when research found that "
            "position."
        ),
    ),
    "approve_values_without_research": SettingDetails(
        decides=(
            "Whether approving values you supply yourself (Review > Approve > Approve with my "
            "values..., Approve with my values on the HTTP API, MCP or `automation call`) is "
            "accepted for a track that was never identified, that is a track without any "
            "identification run. A `values` reviewer decision becomes its approval through "
            "the same operation, so it follows this setting too. Every interface reads the "
            "same saved setting; the settings update saves it."
        ),
        options=(
            on(
                "A minimal manual identification run is recorded first, in the same database "
                "transaction as the approval: status completed, disposition `manual_values`, no "
                "research and no provider request, bound to the file's exact scanned size and "
                "modified time, standing on its fingerprint row or, for a track never "
                "fingerprinted, a source-bound `manual` anchor. The result adds "
                "`identification_run_created` and `identification_run_id`; Library processing "
                "then neither fingerprints nor researches the unchanged approved track, and "
                "Apply or Full Auto write the values as they stand."
            ),
            off(
                "The approval is refused for such a track ('Identify or research this track "
                "first'): identify or research it, then approve the values."
            ),
        ),
        default=(
            "On: live shows, test tones and comedy that research cannot identify would "
            "otherwise get a reviewer's values only after a research pass that has nothing to "
            "find. "
            "Full Auto writes such an approval even when fpcalc cannot fingerprint the audio, "
            "as long as the file is readable."
        ),
        interactions=(
            "Independent of Full Auto Process and not part of any preview: the approval is "
            "recorded before a write, and Full Auto writes the resulting manual approval as "
            "it stands. A `release_candidate_id` (keep the release context of the selected "
            "candidate) needs a researched candidate, so it is refused for a never-identified "
            "track. Track numbers you supply need an album change and follow Track numbers on "
            "album change."
        ),
        when_to_change=(
            "Keep it on. Turn it off only if every approval must stand on a research run, so "
            "that values are never approved for a track the providers were never asked about."
        ),
        safety=(
            "Approving never writes media: the values are written only through Apply or Full "
            "Auto, with their preview, verified backup and write transaction with Undo. Every "
            "other check stays: an evidence note is required, and a file that changed since "
            "its scan or a track whose research is still running is refused."
        ),
        example=(
            "A new track has no identification yet. With this on, you can approve the title you "
            "entered and preview Apply immediately."
        ),
    ),
    "review_garbled_letters": SettingDetails(
        decides=(
            "Names like “CafÃ©” for “Café” can appear when another program reads UTF-8 "
            "with the wrong alphabet. BeatNeat checks only this kind of mistake. "
            "Choose Garbled letters under Issues in Review to see the matching songs."
        ),
        options=(
            on("Choose up to 256 songs. Open Fix garbled letters and untick any changes to skip."),
            off("Hide the command and refuse repairs through the automation tools."),
        ),
        default="Off. Even an unusual spelling can be right.",
        example=(
            "A correction must work exactly both ways and match the saved MusicBrainz spelling. "
            "Supported files are MP3, MP2, M4A, MP4, FLAC, Ogg Vorbis and Opus."
        ),
        interactions=(
            "Checks the title, artist, album and album artist. Keep current and your field "
            "policies still apply. Older ID3v1 tags stay as they are. The Tag editor can stay off."
        ),
        when_to_change="Turn this on if names look garbled after moving music between programs.",
        safety=(
            "One confirmation and one Undo. BeatNeat keeps the originals even with "
            "Database history only. Full Auto and bulk approvals never run this repair."
        ),
    ),
    "tag_import_blank_cells": SettingDetails(
        decides="What an empty cell does to the tag from a mapped CSV column.",
        options=(
            choice("keep", "Keep current tags", "A blank cell leaves that tag as it is."),
            choice("clear", "Clear mapped tags", "A blank cell requests removal of that tag."),
        ),
        default="Keep current tags, so a blank cell leaves a value you already have.",
        example=(
            "A track has 2004 as its date and the mapped date cell is empty. Keep current "
            "tags retains 2004. Clear mapped tags previews removal of that date."
        ),
        interactions=(
            "Only mapped columns affect the track. The same field write policies apply to "
            "tag editing and CSV import."
        ),
        when_to_change=(
            "Choose Clear mapped tags when the spreadsheet's blank cells are deliberate removals."
        ),
        safety="Preview lists each removal. Apply requires confirmation and a verified backup.",
    ),
    "lossless_conversion_enabled": SettingDetails(
        decides=(
            "Whether BeatNeat converts WAV and SHN files to FLAC. Full Auto and Process To "
            "Approval never research SHN files, nor WAV files unless WAV files in Full Auto and "
            "processing is Tag in place. Read by Library > Convert to FLAC (convert lossless "
            "preview and confirmation), by Full Auto for the WAV and SHN paths of its batch, "
            "and by Process To Approval, which never converts and lists them as "
            "`conversion_pending`. Every interface reads the same saved setting; the settings "
            "update saves it."
        ),
        options=(
            on(
                "Each file becomes a FLAC in the same folder under the same name: ffmpeg decodes "
                "it once and encodes a hidden staging FLAC, which is kept only when it decodes "
                "to exactly the same samples (MD5 and length) and its STREAMINFO matches (MD5, "
                "sample rate, channels, bit depth, sample count). The preview lists copied tags, "
                "the front cover and any omitted values. WAV ID3 takes precedence over INFO. "
                "BeatNeat reads attached SHN tags and leaves separate tag files in place. "
                "The FLAC joins the Library through a scan of that file, and Full "
                "Auto converts its WAV and SHN paths first (a following run processes the new "
                "FLAC files, `conversion_followup_paths`)."
            ),
            off(
                "WAV and SHN files are left exactly as they are: a conversion preview marks "
                "them `conversion_disabled`, execute is refused, and Full Auto and Process To "
                "Approval list them as `conversion_pending` with the reason. Undo of an "
                "earlier conversion still works."
            ),
        ),
        default=(
            "On: Full Auto does not research SHN files (which hold no tags), nor WAV files "
            "unless WAV files in Full Auto and processing is Tag in place, and a verified "
            "lossless conversion brings them into the researched library without losing a "
            "sample."
        ),
        interactions=(
            "Converted originals and FLAC compression level apply only while this is on, and "
            "the desktop greys them out when it is off; ffmpeg executable must resolve, or "
            "conversion is disabled. The conversion preview binds this value, and a Full Auto "
            "preview of a batch with WAV or SHN files binds the conversion, so changing it "
            "invalidates those pending confirmation IDs. Full Auto converts only while Full "
            "Auto Process is on. WAV files in Full Auto and processing decides whether Full "
            "Auto converts WAV files at all; under Tag in place this setting applies to SHN "
            "files and to Library > Convert to FLAC only."
        ),
        when_to_change=(
            "Keep it on to bring WAV and SHN files into the researched library. Turn it off if "
            "those files must stay as they are, for example an archive whose checksum sidecars "
            "(.md5, .ffp) name the original bytes. A WAV that stays can still have its tags and "
            "cover edited in place (the tag editor, Write a cover)."
        ),
        safety=(
            "A FLAC is never written over an existing file and no numbered name is invented; "
            "any mismatch discards the staging copy and leaves the source untouched. Every step "
            "is journaled and an interrupted conversion is resolved at the next start, sidecar "
            "files are never touched, and nothing converts without a preview and its "
            "confirmation."
        ),
        example=(
            "With this on, you can preview converting 01 Low Tide.wav to 01 Low Tide.flac in "
            "the same folder. The copy must decode to the same samples."
        ),
    ),
    "wav_riff_info_tags": SettingDetails(
        decides=(
            "Whether a WAV tag write also writes the file's RIFF INFO list. A WAV holds its tags "
            "in two places: the ID3 chunk, which holds every field, the cover and the "
            "identifiers, and the RIFF INFO list, which holds plain texts only (title, artist, "
            "album, date, genre and track). Windows File Explorer, Windows Media Player, many "
            "audio editors and older players read only the INFO list. Read by every WAV write: "
            "the tag editor, the spreadsheet import, Review's Apply, Full Auto's writes and the "
            "automatic rewrites. The tag editor and the spreadsheet import bind the value when "
            "their preview is made; the other writes use the value saved when they run."
        ),
        options=(
            on(
                "The write sets the ID3 chunk and gives the INFO list the new value of each "
                "title, artist, album, date, genre and track it changes (the changes its preview "
                "lists); an INFO text whose field the write leaves as it is stays as it is. A "
                "field it clears is removed from both, a new entry goes at the end of the list, "
                "and a list is added when the file has none. Every other INFO entry (software, "
                "comment, copyright, engineer) is kept byte for byte. RIFF INFO text "
                "decides how the texts are stored."
            ),
            off(
                "The write sets the ID3 chunk only and keeps the INFO list byte for byte. A "
                "write that would clear a field the INFO list still holds is refused with its "
                "reason, because the INFO value would still be read."
            ),
        ),
        default=(
            "On: both places then hold the same tags, so every player reads what the review "
            "approved."
        ),
        example=(
            "A WAV rip of 01 Low Tide.wav has the INFO title 'Track 01'. With this on, writing "
            "the title Low Tide sets it in the ID3 chunk and replaces 'Track 01' in the INFO "
            "list; with it off, File Explorer still shows 'Track 01'."
        ),
        interactions=(
            "RIFF INFO text decides how the written texts are stored. "
            "Covers always go in the ID3 chunk; the INFO list has no field for them. The "
            "Library and the tag editor read the INFO value of a field the ID3 chunk lacks, "
            "whatever this setting says. WAV files in Full Auto and processing "
            "decides whether Full Auto writes WAV files at all. The field "
            "write policies apply to both places alike."
        ),
        when_to_change=(
            "Turn it off when the INFO list must stay as another program wrote it, for example "
            "a broadcast or archive file whose INFO texts are part of its record."
        ),
        safety=(
            "The audio data and every other chunk never change. Each write reads back the ID3 "
            "chunk and, when on, the INFO entries it wrote before the file is replaced, and it "
            "keeps a verified backup with Undo. A WAV whose INFO list is damaged, repeated or "
            "over 256 KB is refused whatever the setting."
        ),
    ),
    "wav_riff_info_text": SettingDetails(
        decides=(
            "How a WAV write stores the RIFF INFO texts it writes (title, artist, album, date, "
            "genre and track) while WAV: also write RIFF INFO is on. "
            "The INFO list has no field that names its text encoding: Windows File Explorer "
            "and Windows Media Player read its texts in the Windows code page (Windows-1252 for "
            "Western languages), newer players and taggers often as UTF-8. Read by every WAV "
            "write, as WAV: also write RIFF INFO is."
        ),
        options=(
            choice(
                "windows_compatible",
                "Windows-compatible",
                "A text is stored in Windows-1252 when every character fits (Latin letters with "
                "accents, the euro sign, curly quotes), so File Explorer shows it as written. A "
                "text with a character Windows-1252 cannot hold (Greek, Cyrillic, Japanese) is "
                "stored in UTF-8, as is the rare text whose Windows-1252 bytes would read as "
                "other UTF-8 text.",
            ),
            choice(
                "utf8",
                "UTF-8",
                "Every text is stored in UTF-8. Players that read INFO as UTF-8 show every "
                "language; File Explorer and older Windows tools show accented letters wrongly "
                "(Café as CafÃ©).",
            ),
        ),
        default=(
            "Windows-compatible: the INFO list is written so that Windows shows the tags, the "
            "reason to write it at all; any text still reads back exactly."
        ),
        example=(
            "Writing the title Café: Windows-compatible stores the bytes 43 61 66 E9 and File "
            "Explorer shows Café; UTF-8 stores 43 61 66 C3 A9, which File Explorer shows as "
            "CafÃ©."
        ),
        interactions=(
            "Has no effect while WAV: also write RIFF INFO is off. "
            "BeatNeat reads an INFO text as UTF-8 when its bytes are UTF-8, else as "
            "Windows-1252, so both choices read back the same text. The ID3 chunk is not "
            "affected. Only the texts a write changes are stored anew; every other INFO entry "
            "keeps its bytes."
        ),
        when_to_change=(
            "Choose UTF-8 when the files are played on a player or system that reads INFO texts "
            "as UTF-8, or when Windows File Explorer does not matter."
        ),
        safety=(
            "Each write reads the INFO texts back and refuses the file when one differs from "
            "what was written; the audio data never changes, and the write keeps a verified "
            "backup with Undo."
        ),
    ),
    "wav_processing": SettingDetails(
        decides=(
            "What Full Auto (its preview and confirmation, tool plans included) and Process To "
            "Approval do with the WAV files (`.wav` and `.wave`) of a batch. Every interface "
            "reads the same saved setting; the settings update saves it."
        ),
        options=(
            choice(
                "convert_to_flac",
                "Convert to FLAC first",
                "WAV files follow the lossless conversion rules: while Lossless conversion is "
                "on, Full Auto converts them to verified FLAC and a following run researches "
                "the new FLAC files; Process To Approval lists them as `conversion_pending`. "
                "While it is off they are left as they are.",
            ),
            choice(
                "tag_in_place",
                "Tag in place",
                "WAV files are researched like any other Library track: fingerprinted, "
                "identified and, when approved, written in the WAV itself (the ID3 chunk and, "
                "with WAV: also write RIFF INFO, the INFO list) with a backup and Undo. Full "
                "Auto never converts them. SHN files are still converted.",
            ),
        ),
        default=(
            "Convert to FLAC first: WAV files are converted as before WAV tags could be "
            "written. A `.wave` file is converted too; before, it was researched and its writes "
            "were refused."
        ),
        example=(
            "A batch holds 01 Low Tide.wav. Convert to FLAC first writes 01 Low Tide.flac "
            "beside it, and the next Full Auto run tags the FLAC. Tag in place writes the "
            "approved tags and cover into 01 Low Tide.wav and keeps its name and format."
        ),
        interactions=(
            "Convert to FLAC first follows Lossless conversion, Converted originals and FLAC "
            "compression level. Tag in place follows WAV: also write RIFF INFO, the field "
            "write policies and the naming rules. A Full Auto "
            "preview binds the result, so changing this invalidates a pending confirmation ID. "
            "The tag editor, the spreadsheet import and Write a cover write WAV files whatever "
            "this says."
        ),
        when_to_change=(
            "Choose Tag in place to keep WAV files as WAV, for example for a player or editor "
            "that needs uncompressed files."
        ),
        safety=(
            "Neither choice writes without a preview and its confirmation, every write keeps a "
            "verified backup with Undo, a conversion keeps the original in managed recovery, and "
            "the audio data of a WAV that is tagged in place never changes."
        ),
    ),
    "matroska_ffmpeg_names": SettingDetails(
        decides=(
            "Whether a Matroska (.mka, .mkv) or WebM (.webm) tag write also writes the tag names "
            "FFmpeg-based players read. A Matroska file names its tags by level: the album's "
            "title and artist are TITLE and ARTIST in an album tag (level 50), the track's are "
            "TITLE, ARTIST and PART_NUMBER in a track tag (level 30). FFmpeg reads every name "
            "without its level, so FFmpeg-based players (Jellyfin, Emby, mpv, ffprobe) show the "
            "track's title and artist but find no album, album artist, date or disc. Read by "
            "every Matroska and WebM write: the tag editor, the spreadsheet import, Review's "
            "Apply, Full Auto's writes and the automatic rewrites. The tag editor and the "
            "spreadsheet import bind the value when their preview is made; the other writes use "
            "the value saved when they run."
        ),
        options=(
            on(
                'The album tag also holds ALBUM, ALBUM_ARTIST, DATE and DISC ("1/2"), the names '
                "FFmpeg writes and reads. The disc number is written as DISC only, because "
                "FFmpeg reads a level-50 PART_NUMBER as the track number; a file that already "
                "has one keeps it in step. A tag the write changes loses its TargetType label "
                '("ALBUM", "TRACK"), which makes FFmpeg read its names as "ALBUM/TITLE"; its '
                "level stays."
            ),
            off(
                "Only the Matroska names are written: the disc number as PART_NUMBER and the "
                "disc total as TOTAL_PARTS at their levels. A write removes the ALBUM, "
                "ALBUM_ARTIST, DATE and DISC names of the fields it writes, so none goes stale."
            ),
        ),
        default=(
            "On: FFmpeg-based players and the Matroska specification's readers (MKVToolNix, "
            "foobar2000, VLC, MediaInfo) then both show the album. Plex Media Server (checked "
            "with 1.43.5's Plex Music scanner) needs it on: off, Plex shows no album or year, "
            "takes the track artist as the album artist and misnumbers tracks and discs."
        ),
        example=(
            "Writing the album Low Tide to 01 Song.mka: on, the album tag holds TITLE Low Tide "
            "and ALBUM Low Tide, and Jellyfin shows the album; off, it holds TITLE Low Tide "
            "only, and Jellyfin shows no album."
        ),
        interactions=(
            "Applies to files in the Matroska tag layout. A file tagged the way FFmpeg tags it "
            "(every tag in one tag without a level, with FFmpeg's names) keeps that layout "
            "whatever this says. BeatNeat reads both sets of names either way. Covers are "
            "attachments and are not affected; WebM never holds one. The field write policies "
            "apply to every name alike."
        ),
        when_to_change=(
            "Turn it off when the files are played by players that read the Matroska names "
            "only, for example players built on TagLib (Kid3, Kodi), which read the disc number "
            "from PART_NUMBER and may show the extra names as fields of their own."
        ),
        safety=(
            "The audio data, the chapters, the other tracks and every attachment and tag the "
            "write does not manage never change. Each write reads its tags, the audio digest "
            "and the seek index back before the file is replaced, and keeps a verified backup "
            "with Undo."
        ),
    ),
    "matroska_rename_to_mka": SettingDetails(
        decides=(
            "Whether each .webm file and each audio-only .mkv file in the Library is proposed "
            "the .mka name in its folder (same name, .mka extension). Plex, Jellyfin, Emby and "
            "Navidrome were checked with test files: none of them adds a .webm file or an "
            "audio-only .mkv file to a music library, and each adds the same file named .mka "
            "with every tag. Lidarr takes no Matroska file at all, under any name. WebM is "
            "Matroska, so the new name is enough: no byte of the file changes. Tools > Audio "
            "files > Files named as another format lists the proposals, also for automation, "
            "and renames the files you choose after a preview of every old and new path. This "
            "setting covers only .webm and .mkv names: a Matroska file named .mp3 (or another "
            "format's name) holds the wrong container for its name, so it is renamed to .mka by "
            "Files named as another format, whatever this setting says, and only when every "
            "track is audio."
        ),
        options=(
            on(
                "Every .webm and .mkv file whose every track is audio is proposed its .mka name. "
                "A file with a video track or a subtitle track (a music video, a concert film), "
                "or whose tracks cannot be read, is never proposed. Neither is a file whose .mka "
                "name is taken: by a file in the folder (in any letter case on Windows), by "
                "another Library track, or by another proposed rename (song.webm and song.mkv "
                "in one folder both want song.mka, so neither is proposed)."
            ),
            off(
                "No .webm or .mkv file is proposed a new name, and the rename refuses them. "
                "Their tags are written under their own names as before."
            ),
        ),
        default=(
            "Off: web players and browsers play .webm files and not .mka files, and a media "
            "server may list a renamed file as a new item, so the names stay until you choose "
            "to change them."
        ),
        example=(
            "'Low Tide.webm' (Opus audio) and 'Live at Home.mkv' (FLAC audio only) are proposed "
            "'Low Tide.mka' and 'Live at Home.mka'; after the rename Plex and Jellyfin add both. "
            "'Concert.mkv' has a video track and keeps its name."
        ),
        interactions=(
            "A media server may treat the renamed file as a new item. In Plex its static "
            "playlist entries follow it (Playlists), and its stars, plays, collections and "
            "labels are given to the new item once Plex indexes it (Ratings and plays); Plex is "
            "synchronized when its synchronization is automatic. Jellyfin, Emby and Navidrome "
            "are told the old and new paths after the rename. Local M3U and M3U8 playlists "
            "follow the new name while Update playlist files when BeatNeat moves or removes "
            "files is on. A renamed WebM file is still WebM inside, so it still takes no cover. "
            "A file with a video track stays out of Duplicates either way. Backups go to the "
            "Backup directory."
        ),
        when_to_change=(
            "Turn it on when Plex, Jellyfin, Emby or Navidrome serves the music and leaves "
            "these files out. Keep it off when a web browser or a web player plays your files "
            "directly from the folder, because browsers play .webm files and not .mka files."
        ),
        safety=(
            "The setting renames nothing by itself: each rename is confirmed after its preview, "
            "never replaces a file, keeps the audio and tags byte for byte, keeps a verified "
            "backup and is undone from Activity. The renamed files are scanned again."
        ),
    ),
    "lossless_conversion_replace_originals": SettingDetails(
        decides=(
            "What happens to a WAV or SHN original after its FLAC is verified and in place, "
            "in Library > Convert to FLAC (convert lossless confirmation) and in Full Auto's "
            "conversions. Every interface reads the same saved setting; the settings update "
            "saves it."
        ),
        options=(
            on(
                "The original moves to verified managed recovery in the backup folder "
                "(`lossless-conversion-recovery/<id>/<name>` there): a byte-verified copy "
                "first, then the source is removed, and its Plex playlist entries follow it "
                "to the FLAC. Undo (convert lossless undo) restores the original and moves "
                "the FLAC to recovery. A move that is refused keeps the original next to the "
                "FLAC. The preview is refused without a backup folder, and the batch is "
                "checked against the recovery limits before any file changes."
            ),
            off(
                "The FLAC is written next to the original and the original stays where it is; a "
                "later preview of that file reports its FLAC name as taken (`collision`), so it "
                "is not converted twice."
            ),
        ),
        default=(
            "On (move to the recovery folder): the FLAC takes the original's place in the "
            "folder, while managed recovery keeps the original restorable."
        ),
        interactions=(
            "Read only while Lossless conversion is on. Needs a Backup directory and room "
            "under the recovery limits (Recovery capacity limit, Recovery capacity limit). "
            "The conversion preview binds the value, as does a Full Auto preview with WAV or "
            "SHN files, so changing it invalidates those pending confirmation IDs."
        ),
        when_to_change=(
            "Keep it on so each folder ends with one copy of each recording. Turn it off to "
            "keep the WAV or SHN beside its FLAC, for example while another program still "
            "reads the originals."
        ),
        safety=(
            "An original is never deleted: it moves only after its FLAC is verified, as a "
            "verified copy in managed recovery that Undo brings back. Sidecar files (.txt, "
            ".md5, .ffp, .cue ...) are never touched."
        ),
        example=(
            "Once a new FLAC is verified, this option moves the WAV to managed recovery. Undo "
            "can restore its exact bytes."
        ),
    ),
    "conversion_workers": SettingDetails(
        decides=(
            "At 1 each file is encoded and verified in preview order before the next one starts; "
            "2 to 32 let several encode and verify together, while publication still follows "
            "preview order. The limit includes stages that read from a network share."
        ),
        options=(
            level("1", "Stage each file in preview order and finish it before starting the next."),
            level("2 to 32", "Allow several files to encode and verify together."),
        ),
        default="Eight stages balance encoding throughput with other work on this computer.",
        interactions=(
            "Local files and network shares use separate worker pools. Publication and "
            "journal checkpoints follow preview order."
        ),
        when_to_change=(
            "Lower the limit when a conversion competes with other work for the same drive, "
            "or raise it when the computer and drive have capacity."
        ),
        safety="Every stage must pass the same verification before publication at any limit.",
        example=(
            "Choose two workers to stage two conversions at once while each output still gets "
            "its own verification."
        ),
    ),
    "conversion_location": SettingDetails(
        decides="Which location Format conversion selects for a new run.",
        options=(
            choice(
                "beside",
                "Beside the original",
                "Keep the original and use its folder for the new extension.",
            ),
            choice(
                "mirror_tree",
                "Mirror tree",
                "Keep the Library folder layout under a folder you choose.",
            ),
            choice(
                "replace", "Replace the original", "Keep exact original bytes in managed recovery."
            ),
            choice(
                "export_only",
                "Export only",
                "Write outside the Library for a device or another application.",
            ),
        ),
        default="Beside the original keeps the source and puts a new extension in the same folder.",
        interactions=(
            "Choose another location before previewing a run. Mirror tree and Export only "
            "ask for an output folder. Export only can group copies by artist and album."
        ),
        when_to_change="Set the location you use most often. You can change it for each run.",
        safety=(
            "The preview names every destination. Existing destinations are kept. An "
            "in-place replacement stores the exact original in managed recovery first."
        ),
        example=(
            "Choose Mirror tree to make converted copies in a separate folder while preserving "
            "the Library's folder structure below it."
        ),
    ),
    "conversion_export_by_album": SettingDetails(
        decides=(
            "When on, Export only places each converted track under artist and album folders "
            "built from its tags, such as Alder/Coastlines/01 Low Tide.flac, and the location "
            "step can override it for one run."
        ),
        options=(
            on("Group converted files by artist and album using available tags."),
            off("Put each converted file directly in the chosen export folder."),
        ),
        default="Off. A flat export is convenient when the device groups tracks from their tags.",
        interactions=(
            "Applies only to Export only. The location step can override the setting for a "
            "single run. A mirror uses the source's Library folder structure."
        ),
        when_to_change="Turn it on when you want to browse by artist and album on a device.",
        safety="The preview shows the proposed paths and skips any occupied or duplicate target.",
        example=(
            "With this on, the selected export folder can contain Alder/Coastlines/01 Low "
            "Tide.flac instead of a flat list of tracks."
        ),
    ),
    "conversion_cover_max_dimension": SettingDetails(
        decides=(
            "During conversion, a front cover whose longer side exceeds the limit is shrunk in "
            "the new file, so a 1,000-pixel limit turns a 2,000 by 1,500 cover into 1,000 by 750; "
            "zero keeps the existing size. The original file retains its artwork."
        ),
        options=(
            level("0", "Keep the dimensions of an existing embedded cover."),
            level("1 to 10,000", "Shrink an image whose longer side exceeds this pixel limit."),
        ),
        default="Zero keeps the original dimensions so the converted file retains image detail.",
        interactions=(
            "Choose a different cap in the quality step for a single run. Separate album "
            "image copies keep their original bytes."
        ),
        when_to_change="Use a cap for a device with limited storage or restricted image support.",
        safety="The converted file and its decoded audio are verified after the cover is written.",
        example=(
            "Set the limit to 1,000 pixels to scale a 2,000 by 1,500 cover to 1,000 by 750 in "
            "the new audio file."
        ),
    ),
    "flac_compression_level": SettingDetails(
        decides=(
            "The FLAC compression level ffmpeg uses when it converts a WAV or SHN file "
            "(Library > Convert to FLAC, convert lossless preview and confirmation, and Full "
            "Auto's conversions). It changes only file size and encoding time: every level is "
            "lossless and verified the same way. Every interface reads the same saved "
            "setting; the settings update saves it and refuses a value outside 0-8."
        ),
        options=(
            level("0 (minimum)", "Fastest encoding and the largest files; still bit-exact."),
            level(
                "1-7",
                "Steps between speed and size; each is lossless and plays everywhere.",
            ),
            level(
                "8 (maximum, default)",
                "Smallest files and slowest encoding. Measured on typical music files, level 5 "
                "was 0.2-5.5 % larger on WAV (median 2.8 %) and 0.1-1 % on SHN, and level 8 "
                "about 18 % slower.",
            ),
        ),
        default=(
            "8: a conversion runs once per file, so a few percent of disk space is worth about "
            "18 % more encoding time."
        ),
        interactions=(
            "Read only while Lossless conversion is on; the desktop greys it out otherwise. "
            "The conversion preview binds the level, as does a Full Auto preview with WAV or "
            "SHN files, so changing it invalidates those pending confirmation IDs. A FLAC "
            "that already exists is never encoded again."
        ),
        when_to_change=(
            "Lower it only when encoding time on a large batch matters more than a few percent "
            "of disk space; SHN files gain little at any level because Shorten already "
            "compresses."
        ),
        safety=(
            "Every level is lossless: each FLAC must decode to the source's exact samples, "
            "with matching STREAMINFO, before it is kept, whatever the level."
        ),
        example=(
            "Choose level 5 to spend less time encoding. The converted FLAC still has to decode "
            "to the same audio as the source."
        ),
    ),
    "ffmpeg_executable": SettingDetails(
        decides=(
            "Which ffmpeg BeatNeat runs to decode WAV and SHN files and encode FLAC "
            "(Library > Convert to FLAC, convert lossless preview and confirmation, Full "
            "Auto's conversions); ffprobe must be in the same folder or on PATH. The built-in "
            "player (play, the desktop's Play buttons) uses the same ffmpeg to decode APE "
            "files first. A machine path: kept in this computer's settings, never in settings "
            "profiles; the settings update saves it on every interface."
        ),
        options=(
            level(
                "ffmpeg (default)",
                "The ffmpeg found on PATH, with ffprobe beside it or on PATH. The desktop's "
                "ffmpeg status line shows the file it resolves to (Available) or why it cannot "
                "(Blocked); it never runs ffmpeg to find out. On Windows a symbolic link or "
                "junction (a Winget alias) resolves to the file it points to, which is the one "
                "started.",
            ),
            level(
                "An absolute path",
                "That executable, for example a portable ffmpeg outside PATH; ffprobe is looked "
                "for next to it first.",
            ),
            level(
                "Not found",
                "Conversion is disabled: previews mark files `ffmpeg_unavailable`, Full Auto "
                "and Process To Approval list WAV and SHN paths as `conversion_pending`, and "
                "the built-in player refuses APE files (use `player=default_app`). Nothing "
                "else is affected.",
            ),
            level(
                "Empty",
                "The desktop saves `ffmpeg` instead; Settings refuses an empty value (1-4,096 "
                "characters).",
            ),
        ),
        default=(
            "`ffmpeg`: an ffmpeg on PATH needs no setting, and a missing one only "
            "disables conversion (and APE playback) instead of stopping anything else."
        ),
        interactions=(
            "Conversion also needs Lossless conversion. The conversion preview binds the "
            "ffmpeg path it resolves to, as does a Full Auto preview with WAV or SHN files, "
            "so pointing it at another ffmpeg invalidates those pending confirmation IDs. "
            "fpcalc executable is a separate program used for fingerprints."
        ),
        when_to_change=(
            "On supported Windows PCs you can get ffmpeg from Settings. Review the source, "
            "size and licence before confirming. Save records the verified program path. "
            "Set an absolute path when ffmpeg is not on PATH or a specific build should be "
            "used, then check the ffmpeg status line."
        ),
        safety=(
            "ffmpeg always runs with an argument list, never through a shell, and never "
            "overwrites an existing output; whichever ffmpeg is named, each FLAC is still "
            "verified sample for sample and put in place without replacing anything."
        ),
        example=(
            "For a portable install, enter a path such as C:/Tools/ffmpeg/bin/ffmpeg.exe and "
            "place ffprobe beside it."
        ),
    ),
}
