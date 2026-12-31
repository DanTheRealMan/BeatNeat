"""Explanations of the same-name act, dateless frames, mirror, joint-credit and user-data rows.

Same-name acts in one Plex artist and their catalog titles; a dateless album write's compilation
frames; the MusicBrainz mirror's fallback, wait, health check and alert; joint credits whose
MusicBrainz ids name one member; the duplicates' user-data audit and restore without repeated
work (backup cache, plan reuse, live Plex lookup, parallel reads).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

DETAILS: dict[str, SettingDetails] = {
    "plex_agent_match_same_name_acts": SettingDetails(
        decides=(
            "What happens to the files whose MusicBrainz artist id contradicts a Plex "
            "artist's chosen agent match (Plex artists agent mismatch preview's `file_ids`, "
            "and Plex artists agent mismatch file IDs preview). Each such file is weighed on "
            "its own: the act its own id names against the chosen match, by what MusicBrainz "
            "says about each (disambiguation words, areas, active years) and their catalogs "
            "(Plex agent match: catalog titles) against the file's folders, title, album, "
            "album artist, genre and date."
        ),
        options=(
            choice(
                "keep_apart",
                "Keep same-name acts apart · Recommended",
                "Only files the chosen match fits better are offered for the id rewrite; a file "
                "its own id fits better is reported `distinct_act_same_name` (never offered), even "
                "evidence `identity_unknown`. The rewrite skips both unless a reviewer names them "
                "in `include_paths`; when MusicBrainz does not answer nothing is offered.",
            ),
            choice(
                "rewrite_all",
                "Offer every contradicting file",
                "Every file whose id contradicts the chosen match is offered for the rewrite.",
            ),
        ),
        default=(
            "Keep apart: a Plex artist groups files by name, so another act of the same name can "
            "sit under it with its own correct id; rewriting it would make its tags wrong."
        ),
        example=(
            "The Plex artist 'The Other Ones' holds tracks of the Grateful Dead offshoot and "
            "'Collections\\Assorted\\The Other Ones - Holiday.mp3' by the Australian-German band, "
            "which carries that band's id (disambiguation 'Australian-German band, hit single "
            '"Holiday"\', active 1983-1993). After the reviewer chooses the offshoot, that '
            "file's title, its catalog's 'Holiday' and its 1987 date fit its own id: it is "
            "reported `distinct_act_same_name`, and only the offshoot's files with the wrong id "
            "are offered."
        ),
        interactions=(
            "Needs Plex agent match: files' MusicBrainz ids on (`offer_rewrite` or "
            "`flag_only`); weighs with the lookups of Plex agent match: identity check; Plex "
            "agent match: catalog titles adds the catalog check."
        ),
        when_to_change=(
            "Choose Offer every contradicting file only for an artist known to hold one act."
        ),
        safety=(
            "The rewrite is always a preview, a confirmation and a journaled metadata transaction "
            "with a verified backup; a reviewer can include any skipped file explicitly."
        ),
    ),
    "plex_agent_match_catalog_titles": SettingDetails(
        decides=(
            "Whether the same-name check (Plex agent match: same-name acts) also compares "
            "each act's catalog with the file: the titles of its release groups and "
            "recordings (the first page of each MusicBrainz browse, cached) against the "
            "file's title and album. A match adds 3 points to that act."
        ),
        options=(
            choice(
                "compare",
                "Compare catalog titles · Recommended",
                "One cached browse of each act's release groups and recordings; a file whose "
                "title or album is one of an act's titles counts for that act.",
            ),
            choice("off", "Profiles only", "Only the acts' profiles (descriptions, years) count."),
        ),
        default=(
            "Compare: a title is the strongest sign which of two same-named acts a song is by."
        ),
        example=(
            "The Australian-German band's catalog lists the single and recording 'Holiday', the "
            "title of the file in Collections\\Assorted; the offshoot's lists 'The Strange "
            "Remain', the album of its own files."
        ),
        interactions="Read by Plex agent match: same-name acts set to Keep same-name acts "
        "apart only.",
        when_to_change="Choose Profiles only to save the two lookups per act.",
        safety="Read-only lookups (cached); nothing is written by the check itself.",
    ),
    "album_frames_without_date": SettingDetails(
        decides=(
            "What an album write (Apply, Full Auto, a tranche, rewriting stale album frames) "
            "does to the compilation frames of a file that has no date, under Compilation "
            "frames on an album write set to Align with the album."
        ),
        options=(
            choice(
                "clear_compilation_frames",
                "Clear the compilation frames · Recommended",
                "The compilation flag (TCMP, `cpil`, COMPILATION) and a 'Various Artists' "
                "album-artist sort go as for a dated write; the original-date frames are left "
                "exactly as they are (there is no date to give them).",
            ),
            choice(
                "skip",
                "Leave them",
                "No album-frame plan without a date: the stale-frames rewrite skips such a file "
                "with `no_album_frame_plan`.",
            ),
        ),
        default=(
            "Clear: the compilation-frames rule (Compilation frames on an album write) clears "
            "the compilation flag and the Various Artists sort where possible, and neither "
            "needs a date."
        ),
        example=(
            "A dateless 'Steely Dan & Donald Fagan - What A Beautiful World.mp3' whose TCMP / "
            "TSO2 the audit calls stale: with Leave them the stale-frames rewrite skips it with "
            "`no_album_frame_plan` on every run; with Clear both frames go and its original-date "
            "frames stay as they are."
        ),
        interactions=(
            "Only under Compilation frames on an album write set to Align with the album; a "
            "Various Artists original keeps its frames whatever the value."
        ),
        when_to_change="Choose Leave them to keep dateless files' frames untouched.",
        safety=(
            "The write is the usual metadata transaction (journal, verified backup, Undo); the "
            "original-date frames of a dateless file are never changed."
        ),
    ),
    "musicbrainz_mirror_fallback": SettingDetails(
        decides=(
            "On a refused, reset or timed-out request or an HTTP 500, 502, 503 or 504, the default "
            "asks musicbrainz.org at one request per second, Wait retries the mirror, and Fail "
            "fails at once. A 404 or 400 is the mirror's answer and stands."
        ),
        options=(
            choice(
                "public_rate_limited",
                "Ask musicbrainz.org at 1 request/s · Recommended",
                "The same request goes to musicbrainz.org with the project's User-Agent through "
                "the public service's own shared limiter (at most one request per second), "
                "breaker and coalescer; the mirror is asked again after its cooldown.",
            ),
            choice(
                "wait",
                "Wait for the mirror",
                "The lookup waits for the mirror's cooldown and asks it again, for at most "
                "MusicBrainz mirror: longest wait in all, then fails.",
            ),
            choice("fail", "Fail", "The lookup fails at once."),
        ),
        default=(
            "Ask musicbrainz.org: research and identity checks go on (slowly) instead of failing "
            "while the mirror is down."
        ),
        example=(
            "A mirror in a WSL distribution hangs (port 5000 refused). With Fail every lookup "
            "fails with 'Provider transport failed' or 'MusicBrainz mirror is in a shared "
            "temporary cooldown', and the agent-match check weighs every candidate 'neutral'; "
            "with the default the lookups go on at musicbrainz.org."
        ),
        interactions=(
            "Only with MusicBrainz mirror set; System status (`musicbrainz_mirror`) counts "
            "the fallback's requests. While lookups fall back, the mirror's open breaker does "
            "not hold up the research completion pass."
        ),
        when_to_change=(
            "Choose Wait to keep every lookup on the mirror, Fail to see an outage at once."
        ),
        safety=("musicbrainz.org is never asked faster than its published one request per second."),
    ),
    "musicbrainz_mirror_wait_seconds": SettingDetails(
        decides=(
            "After a restart the mirror's search index answers 503 for 2-5 minutes, so the default "
            "300 seconds in all lets a lookup get its answer rather than fail."
        ),
        options=(
            level("10-299", "Give up sooner."),
            level("300 (default)", "Five minutes: a restarted mirror's search index is back."),
            level("301-3600", "Wait longer."),
        ),
        default="300 seconds: a mirror's search index answers 503 for 2-5 minutes after a restart.",
        example=(
            "After a restart the mirror's search index answers 503 for about three minutes; a "
            "lookup under 'Wait for the mirror' waits and then gets its answer, within the "
            "default 300 seconds."
        ),
        interactions="Read only under MusicBrainz mirror: when it is down set to Wait for the "
        "mirror.",
        when_to_change="Raise it for a mirror that restarts slowly.",
        safety="A waiting lookup can be cancelled; nothing is written while it waits.",
    ),
    "musicbrainz_mirror_health_check_minutes": SettingDetails(
        decides=(
            "How often System status asks the mirror whether it answers (one lookup of the "
            "Various Artists entry on the mirror itself), in the background."
        ),
        options=(
            level("0", "Never in the background: only what lookups saw."),
            level("5 (default)", "Every five minutes at most."),
            level("1-120", "That many minutes."),
        ),
        default="5 minutes: an outage is seen even while nothing looks anything up.",
        example=(
            "The mirror hangs while no research runs; with the check, System status shows it "
            "unavailable within five minutes instead of at the next lookup."
        ),
        interactions=(
            "Only with MusicBrainz mirror set; every lookup also tells the health tracker."
        ),
        when_to_change="Set 0 to keep the status check from touching the mirror.",
        safety="Read-only; the probe never asks musicbrainz.org.",
    ),
    "musicbrainz_mirror_alert_minutes": SettingDetails(
        decides=(
            "After this many minutes without an answer, the system status lists a long outage "
            "under attention with every next step; the default 10 outlasts a restarted mirror's "
            "index warm-up."
        ),
        options=(
            level("1-9", "Report sooner."),
            level("10 (default)", "Longer than a mirror restart's index warm-up."),
            level("11-1440", "Report later."),
        ),
        default="10 minutes: longer than a restarted mirror's warm-up.",
        example=(
            "The mirror's port refuses connections for over an hour; ten minutes in, System "
            "status lists the outage under attention with the next steps, among them the "
            "checks for a mirror that runs in WSL."
        ),
        interactions="MusicBrainz mirror: health check probes it when nothing else does.",
        when_to_change=(
            "Lower it to hear of outages sooner; raise it when the mirror restarts often."
        ),
        safety="Read-only: only when an outage is reported changes; no lookup is stopped by it.",
    ),
    "plex_check_joint_credit_ids": SettingDetails(
        decides=(
            "By default the Plex check keeps a file such as Queen & David Bowie - Under Pressure, "
            "carrying Queen's id alone, out of its resync paths and offers the id rewrite to add "
            "Bowie's. A joint credit joins act names with '&', 'and', 'with', '+', '/' or 'x', and "
            "the check looks for files whose MusicBrainz ids name fewer acts, one of them Plex's "
            "artist."
        ),
        options=(
            choice(
                "diagnose_and_offer",
                "Diagnose and offer the id rewrite · Recommended",
                "Such files are left out of `resync_paths` (a resync cannot hold) and "
                "`joint_credit_ids` names the rewrite's preview; nothing is written without its "
                "confirmation.",
            ),
            choice(
                "diagnose_only",
                "Diagnose only",
                "The diagnosis and the resync exclusion, no offer (the operations still answer).",
            ),
            choice("off", "Off", "No diagnosis; the rewrite operations refuse."),
        ),
        default=(
            "Diagnose and offer: the joint-album rule (Joint album's album artist) keeps the "
            "joint credit as the album artist, so the ids must name every member or Plex "
            "files the album under one."
        ),
        example=(
            "'Queen & David Bowie - Under Pressure.mp3' carries Queen's MusicBrainz id alone, "
            "so Plex files the album under 'Queen' after every resync; the rewrite gives it "
            "Queen's and David Bowie's ids in the credit's order. 'Eric Burdon & War' is not "
            "such a case: MusicBrainz credits that release to War alone under the credited "
            "name, so Plex check: credited names decides it."
        ),
        interactions=(
            "Joint credits: members' ids decides where the members' ids come from; joint "
            "credit IDs check finds the pattern library-wide."
        ),
        when_to_change="Choose Diagnose only to keep Plex check's results without the offer.",
        safety=(
            "Offered, never automatic: the rewrite is a preview, a confirmation and a journaled "
            "metadata transaction with a verified backup and Undo."
        ),
    ),
    "joint_credit_ids_lookups": SettingDetails(
        decides=(
            "The joint-credit id rewrite tries stored and cached answers, then by default one "
            "MusicBrainz lookup of the file's release and recording; Cached answers only refuses "
            "a file they miss until a reviewer names its members. The members a reviewer named "
            "come first, then the recording data stored by research, then the MusicBrainz artist "
            "credit of the file's release or recording."
        ),
        options=(
            choice(
                "cached_then_lookup",
                "Cached, then a lookup · Recommended",
                "The stored and cached answers first, then one MusicBrainz lookup of the file's "
                "release and recording (cached afterwards).",
            ),
            choice(
                "cached_only",
                "Cached answers only",
                "No lookup: a file whose members no cached answer names is refused "
                "`member_ids_unresolved` until a reviewer names them.",
            ),
        ),
        default="Cached, then a lookup: most files carry their release and recording ids.",
        example=(
            "'Queen & David Bowie - Under Pressure.mp3' carries its release's MusicBrainz id: "
            "that release's artist credit names Queen and David Bowie with their ids, so the "
            "rewrite writes both."
        ),
        interactions="Read by joint credit IDs check and preview.",
        when_to_change="Choose Cached answers only to keep the rewrite offline.",
        safety=("A credit is used only when it names every act and includes the file's stored id."),
    ),
    "duplicate_user_data_backup_cache": SettingDetails(
        decides=(
            "By default the audit's read of a backup also answers the later restore preview and "
            "execute from memory for the server's lifetime, sparing minutes of rereading a 1 GB "
            "file on a hard disk. A read is kept per backup identity: its path, size, modification "
            "time, account and folder mapping."
        ),
        options=(
            choice(
                "server_lifetime",
                "Keep each backup's read · Recommended",
                "A later call for the same or fewer files is answered from memory.",
            ),
            choice("off", "Read it every time", "Every call reads the backup again."),
        ),
        default=(
            "Keep: a backup never changes once Plex wrote it, and a 1 GB file on a hard disk "
            "takes minutes to read."
        ),
        example=(
            "Read every time, the audit, the restore preview and the restore execute each read "
            "the same 1 GB Plex database backup again; kept, the preview and the execute answer "
            "from memory."
        ),
        interactions="A changed file (another size or time) is read again.",
        when_to_change="Choose Read it every time to save memory on a small computer.",
        safety="Read-only; the backup is opened immutable and never written.",
    ),
    "duplicate_user_data_restore_plan": SettingDetails(
        decides=(
            "Whether Restoring ratings and plays reuses the preview's bound plan when the "
            "backups, the account, the runs, the settings and the removal and carry journals' "
            "high-water marks are unchanged."
        ),
        options=(
            choice(
                "reuse_preview",
                "Reuse the preview's plan · Recommended",
                "No second planning pass; every target's current Plex data is read (100 per "
                "request) and must still be what the plan saw, and a frames write still checks "
                "its file, before anything is written.",
            ),
            choice("replan", "Plan again", "The execute plans everything again first."),
        ),
        default=(
            "Reuse: the plan is bound by the confirmation id; planning again only repeats the "
            "preview's minutes of work."
        ),
        example=(
            "A restore preview plans for many minutes over a large library. Plan again makes the "
            "execute repeat those minutes before it writes; Reuse goes straight to reading each "
            "target's current Plex data and writing."
        ),
        interactions=(
            "A target whose rating, plays or tags changed since the preview is skipped "
            "(`target_changed_since_preview`)."
        ),
        when_to_change="Choose Plan again to have the execute repeat the whole check.",
        safety=(
            "The confirmation, the per-target checks, the verified backups and the journal stay."
        ),
    ),
    "duplicate_user_data_live_lookup": SettingDetails(
        decides=("How the audit and the restore read the retained copies' current Plex user data."),
        options=(
            choice(
                "backup_keys_first",
                "By the backup's rating keys · Recommended",
                "Each copy the backup names is read by that rating key, 100 per request, and kept "
                "only when its media part is still the copy's file; the others get the path "
                "lookup.",
            ),
            choice(
                "paths",
                "One path lookup per copy",
                "Each copy is looked up by its path (a `file=` query costs Plex a pass over every "
                "media part).",
            ),
        ),
        default="By the backup's keys: one request per 100 copies instead of one scan per copy.",
        example=(
            "One path lookup per copy turns 3,000 retained copies into 3,000 passes over every "
            "media part Plex holds; by the backup's rating keys they take 30 requests of 100."
        ),
        interactions="A copy Plex re-added under a new key is still found by its path.",
        when_to_change="Choose One path lookup per copy if the backup is very old.",
        safety=(
            "Read-only lookups; a rating key is used only when Plex still holds the copy's file."
        ),
    ),
    "duplicate_user_data_read_workers": SettingDetails(
        decides=(
            "The default of eight at once overlaps the latency waits of a large audit's tens of "
            "thousands of existence checks on retained copies and rating-frame reads of removed "
            "copies in the recovery folder. Each recovery file's frames are kept for the server's "
            "lifetime."
        ),
        options=(
            level("1", "One file at a time."),
            level("8 (default)", "Eight at once."),
            level("2-32", "That many at once."),
        ),
        default="8: the share's latency, not its bandwidth, limits these small reads.",
        example=(
            "An audit of a large library makes tens of thousands of existence checks and as many "
            "frame reads on the share; one file at a time, the share's latency makes up most of "
            "the audit's run time, while eight at once overlap those waits."
        ),
        interactions=("Read by Finding lost ratings and plays, restore preview and confirmation."),
        when_to_change="Lower it if the NAS struggles with parallel reads.",
        safety="Read-only; the results are the same at any value.",
    ),
}
