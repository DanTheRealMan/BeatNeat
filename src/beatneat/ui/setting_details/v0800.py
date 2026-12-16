"""Explanations of the credited-name, duplicates report, refusal memory, receipt and split rows.

One artist's credited name in ``plex.check``; the duplicates audit's album scope; standing refusals
checked with every member; transient standing refusals expired when read; the removal receipts'
user-data carry; the stale-report headline; the same-name split offer.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

DETAILS: dict[str, SettingDetails] = {
    "plex_check_credited_names": SettingDetails(
        decides=(
            "Whether to accept different names for the same MusicBrainz artist in Plex. The "
            "check can use a shared artist ID or a MusicBrainz name or alias. What Plex check "
            "does with a file whose album artist looks like a joint credit while MusicBrainz "
            "credits its release (its release group, or its recording) to the one artist the "
            "file's id names, under the album artist's name as the credited name. Before a "
            "joint credit is diagnosed (`id_names_one_member`), the stored id's credit is "
            "read (cached; online under Joint credits: members' ids, at most 500 lookups per "
            "check)."
        ),
        options=(
            choice(
                "accept",
                "Accept the credited name · Recommended",
                "The album-artist difference is an accepted one: the item lists `credited_name` "
                "and `accepted_differences` and is `synchronized` when nothing else differs.",
            ),
            choice(
                "report",
                "Report it as a difference",
                "The item stays `different`, with `id_diagnosis` `credited_name`.",
            ),
        ),
        default=(
            "Accept: the file's id is right and Plex shows the artist entity's own name; the "
            "credited name stays in the tags (the credited-name rule, Credited name or "
            "performer), so there is nothing to fix."
        ),
        example=(
            "'Eric Burdon & War - Spill the Wine.m4a' carries War's MusicBrainz id. It looks like "
            "a joint credit missing Eric Burdon's id, but MusicBrainz credits the release Eric "
            "Burdon Declares 'War' to War alone, credited as 'Eric Burdon & War'. Plex lists the "
            "album under 'War'; the check reports `credited_name`, and Accept accepts the "
            "difference."
        ),
        interactions=(
            "Read only while Plex check: joint credits' ids is not `off`; lookups follow "
            "Joint credits: members' ids. Either value leaves the file out of `resync_paths` "
            "and of the Plex resync preview (`left_out`); joint credit IDs check reports such "
            "files `credited_name` and the rewrite skips them."
        ),
        when_to_change="Choose Report to list every credited name among the differences.",
        safety="Read-only; nothing is rewritten or resynced for a credited name.",
    ),
    "duplicates_audit_album_scope": SettingDetails(
        decides=(
            "How the duplicate comparison (a page or the report) shows a group of proven "
            "copies on different albums while Duplicate copies: albums limits removals to "
            "copies of one album."
        ),
        options=(
            choice(
                "kept_by_album_scope",
                "As kept by the album scope · Recommended",
                "The group has the status `kept_by_album_scope`: its `albums` (album, album "
                "artist, folders, copies), no `remove_paths` (what the scope keeps is "
                "`album_scope_paths`), counted apart in the summary.",
            ),
            choice(
                "copies",
                "As copies",
                "The group is `copies` with `not_removable` `different_albums` and its "
                "`remove_paths`.",
            ),
        ),
        default=(
            "Kept by the album scope: the report's copies groups are then what a removal pass "
            "can remove."
        ),
        example=(
            "Reported as copies, groups of proven copies on different albums carry "
            "`remove_paths`, and a removal pass over them refuses nearly every group "
            "`different_albums`; reported as kept by the album scope, the copies groups are the "
            "ones a pass can remove."
        ),
        interactions=(
            "Only under Duplicate copies: albums set to Copies of one album only; the "
            "removal's own plan is unchanged."
        ),
        when_to_change=(
            "Choose As copies to see every group of proven copies with its `remove_paths`, "
            "whatever the album scope keeps."
        ),
        safety="Read-only; it changes what the audit reports, never what is removed.",
    ),
    "duplicates_standing_refusal_members": SettingDetails(
        decides=(
            "How Planning duplicate removal checks that a remembered group refusal still "
            "stands: every member must be unchanged (size, modification time)."
        ),
        options=(
            choice(
                "all_members",
                "Every member · Recommended",
                "Members the call did not name are read from the Library database (no file is "
                "read); a group that stands is skipped without being previewed and counted in "
                "`standing_refusal_summary`.",
            ),
            choice(
                "named_only",
                "Named members only",
                "The refusal stands only when the call names every member; otherwise the group is "
                "previewed (and refused) again.",
            ),
        ),
        default=(
            "Every member: a group whose copies another plan's album expansion added still "
            "stands, so a pass does not spend its time refusing it again."
        ),
        example=(
            "A pass's album expansion adds copies to a group an earlier pass refused. Checked "
            "with every member, the refusal still stands and the group is skipped; checked with "
            "the named members only, the group is previewed and refused again."
        ),
        interactions=(
            "Only while Skip standing refusals is on; `retry_refused` takes them in again; "
            "Refusal memory is their age."
        ),
        when_to_change="Choose Named members only to preview remembered groups again.",
        safety="A standing refusal skips a group; it never removes anything.",
    ),
    "duplicates_transient_refusals": SettingDetails(
        decides=(
            "What a batches preview does with a remembered (standing) refusal whose code is "
            "transient: `playlists_unreadable` or `user_data_unreadable` (Plex did not answer)."
        ),
        options=(
            choice(
                "expire_on_read",
                "Expire them when read · Recommended",
                "The record is removed from the refusal memory as it is read and the group is "
                "planned again (`expired_transient_refusals`).",
            ),
            choice(
                "keep",
                "Keep them",
                "They stand until their age passes, keeping their groups out of every plan.",
            ),
        ),
        default=(
            "Expire: an outage's refusal says nothing about the group; transient refusals are not "
            "recorded as standing ones, and records written earlier are expired when read."
        ),
        example=(
            "A `playlists_unreadable` record left by a Plex outage would keep its group out of "
            "every plan until its age passes; expired when read, the group is planned and checked "
            "again."
        ),
        interactions="Read by Planning duplicate removal; no migration needed.",
        when_to_change=(
            "Keep them only when groups refused during an outage should stay out of the plans "
            "until their age passes."
        ),
        safety="Expiring a record only lets its group be planned (and checked) again.",
    ),
    "duplicates_receipt_user_data": SettingDetails(
        decides=(
            "By default each group of a removal receipt names the ratings, plays, playlists, "
            "collections, labels and file frames carried, with the journal's run id; Carry ids "
            "only gives just the carry ids."
        ),
        options=(
            choice(
                "per_group",
                "Per group · Recommended",
                "Each group lists `user_data_carry`: ratings, plays, playlists (with their "
                "target), collections, labels, other Plex tags, file frames, the carries' states, "
                "or 'nothing to carry', a one-line summary and the journal's run id; each batch "
                "names `user_data_journal_run_id`.",
            ),
            choice(
                "ids_only",
                "Carry ids only",
                "Each group lists only its `user_data_carry_ids`.",
            ),
        ),
        default="Per group: a receipt should say what was kept from the removed copy.",
        example=(
            "A planned run's carries are journaled under its batch's run id. Per group, each "
            "group of the receipt lists the ratings, plays and playlists carried, and each batch "
            "names its `user_data_journal_run_id`; with Carry ids only the receipt lists only the "
            "ids."
        ),
        interactions=(
            "duplicates user data journal takes `duplicates_run_id` (a removal's or a planned "
            "run's id) whatever this says; the carry itself follows Duplicate copies: user "
            "data."
        ),
        when_to_change="Choose Carry ids only for shorter receipts.",
        safety="It changes the receipt only; the carry and its journal are the same.",
    ),
    "duplicates_report_stale_percent": SettingDetails(
        decides=(
            "At the default 50, a batch preview whose named paths are half or more gone opens with "
            "a stale-report headline naming the report's age and a new duplicates audit as the "
            "next step. A path counts as gone when it is no longer a Library file, removed, moved "
            "or renamed since the report."
        ),
        options=(
            level("0", "Never."),
            level("50 (default)", "Half or more of the named paths are gone."),
            level("1-100", "That percentage or more."),
        ),
        default="50: when most named paths are gone, the report the plan came from is stale.",
        example=(
            "A preview over 50 groups of a day-old report finds no current group and lists 147 "
            "paths in not_current_inventory; at 50 it starts with `report_stale` and names a new "
            "duplicates audit as the next step."
        ),
        interactions=(
            "The headline names the newest duplicates report's age and the duplicate "
            "comparison (report: true) as the next step."
        ),
        when_to_change="Lower it to be told sooner; 0 turns the headline off.",
        safety="Read-only; what is still current is planned as usual.",
    ),
    "plex_agent_match_split_offer": SettingDetails(
        decides=(
            "Whether Plex artists agent mismatch preview offers a reviewer the split of "
            "same-name acts when it finds a minority act's files (`distinct_act_same_name`)."
        ),
        options=(
            choice(
                "offer",
                "Offer the split · Recommended",
                "a proposed split (never the next step) names the artist's files without a "
                "MusicBrainz artist id that the chosen match fits better and the Plex artists "
                "agent mismatch file IDs preview with `fill_missing_ids` that writes its id "
                "to them; offered only when the check is not blind and the majority "
                "outnumbers the minority.",
            ),
            choice("off", "Off", "Only the split note."),
        ),
        default=(
            "Offer: giving the majority's files their act's id lets every file name its act; "
            "the minority keeps its own id."
        ),
        example=(
            "The Plex artist 'The Other Ones' holds the offshoot's tracks, most without an id, "
            "and the Australian-German band's 'Holiday' with its own id. The offer writes the "
            "offshoot's MusicBrainz id to the offshoot's files without one; 'Holiday' keeps its "
            "own id."
        ),
        interactions=(
            "Needs Plex agent match: files' MusicBrainz ids set to List and offer the rewrite "
            "and a same-name check (Plex agent match: same-name acts set to Keep same-name "
            "acts apart). Plex groups artists by name and may use the ids at its next match: "
            "expected, not guaranteed; a distinguishing album artist stays the reviewer's "
            "choice."
        ),
        when_to_change="Turn it off to see only the split note, without the offer.",
        safety=(
            "Never automatic: the write is a preview, a confirmation and a journaled metadata "
            "transaction with a verified backup and Undo."
        ),
    ),
}

__all__ = ["DETAILS"]
