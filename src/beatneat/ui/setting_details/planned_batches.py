"""Explanations of Settings > Library: tool-planned batches.

The rows size the batches of a planned Full Auto run, a planned duplicates removal and a bulk
restore; decide whether a bulk restore brings whole albums back and re-syncs Plex; set how standing
refusals are remembered and what a run does after a failed batch; and decide how a planned
duplicates removal handles a component larger than one batch.
"""

from __future__ import annotations

from beatneat.ui import messages_write_safety as safety
from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_BINDING = (
    "Every batch keeps its own preview and confirmation: a batch whose files, groups or settings "
    "changed since the plan's preview is skipped (`batch_changed`), never written as planned, "
    "and the source checks, backups, journals, recovery and Undo of each write are unchanged."
)

DETAILS: dict[str, SettingDetails] = {
    "full_auto_batch_size": SettingDetails(
        decides=(
            "How many tracks one batch of a planned Full Auto run holds (Planning Full Auto "
            "batches preview and confirmation). The tracks of one album (its folder and album "
            "tag, or its album artist and album tag) and the copies of one recording (one "
            "stored fingerprint) are one component and are never split."
        ),
        options=(
            level(
                "1-256 tracks",
                "The batch size; an album larger than it but at most 256 tracks gets a batch "
                "of its own, a larger album is refused (`component_too_large`).",
            ),
            level(
                "128 tracks (default)",
                "Plan 128 tracks per batch, keeping albums together when possible.",
            ),
        ),
        default=(
            "128 tracks: a batch of that size is small enough to review after it is written "
            "and leaves room to keep larger albums together."
        ),
        interactions=(
            "A planned batch holds up to 256 tracks. Standing refusals are "
            "skipped (Skip standing refusals); a failed batch follows Failed batch."
        ),
        when_to_change=("Lower it for smaller pilots; raise it to 256 for fewer, longer batches."),
        safety=_BINDING,
        example="With a limit of 64, a 70-track album is planned as a batch of its own.",
    ),
    "duplicates_batch_max_groups": SettingDetails(
        decides=(
            "How many duplicate groups one batch of a planned duplicates removal holds "
            "(`library.duplicates.remove.batches.*`). The named files' look-alike clusters and "
            "every track of each whole album they touch are one component, never split."
        ),
        options=(
            level("1-256 groups", "Smaller batches preview and remove less at once."),
            level("256 groups (default)", "The removal preview's own limit."),
        ),
        default="256 groups: the limit of the duplicate removal preview.",
        interactions=(
            "Together with Duplicates batch files; the album rules (Retain full albums, "
            "Duplicate copies: retain full albums) decide what each batch removes."
        ),
        when_to_change=(
            "Lower it for a pilot of a few groups, or when one batch's audit takes too long."
        ),
        safety=_BINDING,
        example=(
            "Select 90 separate duplicate groups with a limit of 50. The plan makes two batches "
            "if the groups have no album links."
        ),
    ),
    "duplicates_batch_max_files": SettingDetails(
        decides=(
            "Every track of each whole album the named duplicates touch counts, so at 100 a small "
            "group can fill most of a batch, and the default 1,024 is the removal preview's own "
            "limit."
        ),
        options=(
            level("2-1,024 files", "The batch's file limit."),
            level("1,024 files (default)", "The removal preview's own limit."),
        ),
        default="1,024 files: the limit of the duplicate removal preview.",
        interactions="Together with Duplicates batch groups.",
        when_to_change="Lower it when one batch's audit reads too much audio over the network.",
        safety=_BINDING,
        example=(
            "A limit of 100 counts both the duplicate files and the other tracks in each "
            "affected album. A small group can therefore take up most of a batch."
        ),
    ),
    "recovery_restore_batch_size": SettingDetails(
        decides=(
            "With 20, a folder of 24 restorable tracks still forms one batch of 24, and the "
            "default 256 is a size proven for the Plex re-sync that follows a large restore. The "
            "batches are those of a bulk restore of removals, and an album's restored copies come "
            "back together."
        ),
        options=(
            level("1-1,000 files", "The batch size; a larger folder is a batch of its own."),
            level("256 files (default)", "A size proven for the Plex re-sync of a restore."),
        ),
        default=(
            "256 files: a batch size proven in practice for the Plex re-sync that follows a "
            "large restore."
        ),
        example=(
            "With a 20-file batch size, a folder containing 24 restorable tracks forms one "
            "batch of 24."
        ),
        interactions=(
            "Cancel and pause stop between files; Failed batch decides after a batch with a "
            "failed restore."
        ),
        when_to_change="Lower it to restore in smaller steps on a slow share.",
        safety=(
            "Each restore is the verified duplicates restore path: it never overwrites a file "
            "at the original path and checks the recovery copy's SHA-256 before and after."
        ),
    ),
    "recovery_restore_whole_albums": SettingDetails(
        decides=(
            "Whether a bulk restore that names single removals (`operation_ids`) also restores "
            "the other removals of the same album in the same run (the album unit a duplicates "
            "removal journaled)."
        ),
        options=(
            on("The album comes back whole (`album_companion_count`)."),
            off("Exactly the named removals are restored."),
        ),
        default=(
            "On: whole albums stay together, as in a duplicates removal (Retain full albums, "
            "Duplicate copies: retain full albums); restoring part of an album leaves it "
            "broken."
        ),
        example=(
            "If six tracks from one album are eligible to restore from the same removal run, "
            "selecting one adds the other five to the restore preview."
        ),
        interactions="Restores by `run_ids` take every removal of the run whatever the value.",
        when_to_change=(
            "Turn it off to restore one copy only, for example a single wrongly removed track."
        ),
        safety=(
            "A companion is restored only when its recovery copy is present and its original "
            "path is free, through the same verified restore."
        ),
    ),
    "recovery_restore_plex_sync": SettingDetails(
        decides=(
            "Whether a bulk restore re-synchronizes the restored files with Plex afterwards, "
            "when the request does not say (`synchronize_plex`)."
        ),
        options=(
            on(
                "The restored files go through the Plex check's paced re-sync (Plex re-sync "
                "batch, Plex re-sync pause).",
            ),
            off(
                "No scan and no re-sync; run the Plex resync preview later. The restore can "
                "still take back ratings, plays and tags that the kept copy got in Plex.",
            ),
        ),
        default=(
            "On: Plex should show the restored files with their tags and artwork, so each "
            "restore is re-synchronized unless the request says otherwise."
        ),
        example=(
            "With Plex enabled and this on, restoring two tracks also re-syncs them in Plex "
            "unless the restore request sets a different choice."
        ),
        interactions="Needs Plex enabled (Plex integration).",
        when_to_change="Turn it off when Plex is down or a large Plex sync follows anyway.",
        safety="A failed Plex re-sync leaves the restores in place and names its retry.",
    ),
    "batch_skip_standing_refusals": SettingDetails(
        decides=(
            "Whether a planned run skips items refused for the same reason last time while "
            "they are unchanged: a Full Auto file the writer refuses (`write_refused`, "
            "`source_recovery_required`), a duplicate group refused for its own reason (proof, "
            "a damaged kept copy, no recovery folder ...), a restore whose target is "
            "occupied. The refusal is remembered with the item's state (size and modification "
            "time, a group's members, the target's file)."
        ),
        options=(
            on(
                "A standing refusal is skipped and listed (`standing_refusals`); it does not "
                "fill a batch or fail one. `retry_refused` takes such items in once.",
            ),
            off("Every named item is planned again and refused again."),
        ),
        default=(
            "On: without it, items refused for a lasting reason fill every batch again; for "
            "example, a bulk rename whose targets collide can be left with only a couple of "
            "writable files per 256-file preview."
        ),
        interactions=(
            "Refusals that follow from another group's (`album_split_selection`, "
            "`album_removal_blocked`) are never remembered; Refusal memory bounds the memory; "
            "a write or restore of the item clears it."
        ),
        when_to_change="Turn it off to re-evaluate every refusal on each plan.",
        safety=_BINDING,
        example=(
            "An identical planned removal previously refused because the kept copy was damaged "
            "stays listed as skipped until the files change or you retry refusals."
        ),
    ),
    "batch_refusal_memory_days": SettingDetails(
        decides=(
            "At the default 30 days, an item whose refusal was last seen 31 days ago is planned "
            "and checked again, and at most 50,000 refusals are kept in one database settings "
            "document."
        ),
        options=(
            level("1-365 days", "Older refusals are forgotten and their items planned again."),
            level("30 days (default)", "About a month of tranches."),
        ),
        default=(
            "30 days: long enough for a tranche cycle, short enough that an item fixed "
            "outside the tool comes back on its own."
        ),
        interactions="Only read while Skip standing refusals is on.",
        when_to_change="Lower it when items are fixed outside the tool and should come back soon.",
        safety="Forgetting a refusal only means the item is planned (and checked) again.",
        example="With 30 days of memory, a refusal last seen 31 days ago is planned again.",
    ),
    "batch_failure_policy": SettingDetails(
        decides="What happens after an error in planned Full Auto, duplicate removal, "
        "restore, Plex re-sync or Various Artists repair.",
        options=(
            choice(
                "stop", safety.STOP.text, "Finish the current batch and stop if the batch failed."
            ),
            choice(
                "continue",
                safety.WRITES_CONTINUE.text,
                "Record a failed batch and try the next one.",
            ),
            choice("stop_file", safety.FILE_STOP.text, "Leave the rest of the files untouched."),
            choice("skip", safety.FILE_SKIP.text, "Record the failure and try the next file."),
            choice("pause", safety.FILE_PAUSE.text, safety.FILE_RULE.text),
        ),
        default="Pause the run after a failed batch, as before.",
        interactions="The failure limit applies only to the last choice.",
        when_to_change="Choose a file limit to catch repeated errors across folders.",
        safety=safety.FILE_SAFETY.text,
        example="If the first file fails, stopping at once leaves the second file for another run.",
    ),
    "batch_failure_limit": SettingDetails(
        decides="How many errors a run can meet before waiting for you to check the files.",
        options=(
            level("1", "Pause at the first failed file if work remains."),
            level("2-10,000", "Pause when the number of failures reaches this limit."),
        ),
        default="3 failed files, so a single bad file does not pause the run.",
        interactions="Only used with Pause at the failure limit. Skipped files do not count.",
        when_to_change="Choose one to check each failure before continuing.",
        safety=safety.FILE_SAFETY.text,
        example="Two failures in one batch and one in the next reach a limit of three.",
    ),
    # 0.7.87: a component larger than one batch.
    "duplicates_batch_oversized": SettingDetails(
        decides=(
            "What a planned duplicates removal (Planning duplicate removal) does with a "
            "component larger than one batch: the named files' look-alike clusters and the "
            "whole albums they touch, connected through shared albums and groups, that hold "
            "more than 1,024 files or 256 duplicate groups (the removal preview's own "
            "limits). Mixed folders and chart collections (a year's chart hits in two "
            "folders, each track also on its artist's albums) link many albums into one such "
            "component. A call's `oversized_components` overrides it for one plan."
        ),
        options=(
            choice(
                "split_by_album",
                "Split it along whole albums",
                "The component is split into batches of its own along its whole albums: no "
                "album is ever split; one album's copies in other folders (a sorted album and "
                "its device backup) and its loose copies are joined first, then each batch "
                "grows from an album to the albums sharing the most duplicate groups with it. "
                "A group whose albums land in different batches follows Duplicates: groups "
                "across batches. An album larger than one batch by itself is reported "
                "(`album_too_large`) and not planned.",
            ),
            choice(
                "refuse",
                "Leave it out (report it as oversized)",
                "The component is listed in `oversized` (`component_too_large`) and not "
                "planned, and the preview's summary counts it (`oversized_summary`, "
                "`attention`).",
            ),
        ),
        default=(
            "Split it along whole albums: in a library with mixed folders and chart "
            "collections one component can hold most of the named files, and leaving it out "
            "leaves most duplicates unplanned; splitting along whole albums plans them without "
            "ever splitting an album."
        ),
        example=(
            "Juniper Vale's live album Glasshouse Live is in the sorted albums and in a device "
            "backup; its song Paper Lanterns is also on a 1994 chart-hits collection, which has "
            "its own two copies, and each of the collection's other 99 tracks is on another "
            "act's album. Split: the two Glasshouse Live copies (and a mixed folder's loose "
            "copies of its songs) land in one batch, the two collection copies in another, and "
            "only the Paper Lanterns group spans both. Leave it out: none of it is planned and "
            "the summary says so."
        ),
        interactions=(
            "Duplicates batch files and groups (Duplicates batch files, Duplicates batch "
            "groups) size the split batches. Duplicates: groups across batches decides the "
            "groups a split cuts. The album rules (Retain full albums, Duplicate copies: "
            "retain full albums, and the format classes) decide what each batch removes, as "
            "for any batch. The run's result repeats the plan's counts (`oversized_summary`)."
        ),
        when_to_change=(
            "Choose Leave it out to plan only the components that fit one batch, for example to "
            "pilot a few albums first or to split a large scope by folders yourself."
        ),
        safety=_BINDING
        + " No album is ever split across batches; a split batch's preview and execute are "
        "the same the duplicate removal preview and confirmation as any batch's.",
    ),
    "duplicates_batch_split_groups": SettingDetails(
        decides=(
            "A group whose albums land in different batches either has its files held, so their "
            "albums are not removed whole that run, or is planned in parts, each batch keeping its "
            "best copy per format. A call's `split_groups` overrides it for one plan."
        ),
        options=(
            choice(
                "refuse",
                "Refuse it and hold its files",
                "The group is refused: its files are named in their batches (so their albums "
                "stay whole) but held, never grouped, kept or removed in this run, and an album "
                "holding one is never removed whole in it. The plan lists the groups "
                "(`groups_spanning_batches`) and counts them and the held files.",
            ),
            choice(
                "plan_parts",
                "Let each batch decide the copies it holds",
                "Each batch plans the part of the group it holds, with the album rules of that "
                "batch: it keeps the best copy of each format among them and removes a copy "
                "only for a copy kept in the same batch, which no other batch can remove; "
                "another batch's copies of the group are decided there. More copies may stay "
                "than one plan of the whole group would keep, never fewer.",
            ),
        ),
        default=(
            "Refuse it and hold its files: every duplicate group is decided whole in "
            "one batch or not at all; plan_parts is the choice that "
            "removes more where chart collections link most albums."
        ),
        example=(
            "Paper Lanterns has copies on Glasshouse Live (the sorted album and the device "
            "backup) and on a 1994 chart-hits collection (two copies), and the split put the two "
            "albums in different batches. Refuse: the four copies are held, so neither the "
            "backup's Glasshouse Live nor the second collection copy can be removed whole in "
            "this run. Plan in parts: the Glasshouse Live batch removes the backup's album whole "
            "for the sorted one, the collection batch keeps the better collection copy and "
            "removes the other."
        ),
        interactions=(
            "Only read when Duplicates: larger than a batch splits a component. The album "
            "rules and the format classes decide inside each batch. A preview again after the "
            "run sees fewer files: the albums removed whole no longer link the rest."
        ),
        when_to_change=(
            "Choose Let each batch decide when most of a large component is held (the summary's "
            "`held_files`), typically chart collections and mixed folders linking hundreds of "
            "albums; keep Refuse when every group must be decided with all its copies at once."
        ),
        safety=_BINDING
        + " A copy is only ever removed for a copy kept in its own batch, an album only whole, "
        "and every removal goes to the recovery folder or the Recycle Bin, restorable by the run's "
        "`batch_run_id`.",
    ),
}
