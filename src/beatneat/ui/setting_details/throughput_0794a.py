"""Explanations of the tranche and planned Full Auto throughput settings and two cover settings.

What a tranche job's pilot gate counts and whether a clean pilot goes on, Plex outages and the
post-write audits of a tranche, its retry round, the overlapped Plex tail and the preview's
identity reuse of a planned Full Auto run, Cover Art Archive originals too large to decode, and
the check of each cover retry.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

DETAILS: dict[str, SettingDetails] = {
    "tranche_gate_counts": SettingDetails(
        decides=(
            "What a tranche job's pilot gate (Running a reviewed tranche) counts toward "
            "Tranche gate failures. After the pilot is written the tool verifies each pilot "
            "item and classes every problem: a `write_failure` (the write failed, the file "
            "reads back other values than the decision, the decided cover is not embedded, "
            "the file is missing), an `attention` item (a reviewed cover a cover-only retry "
            "can still fix while the tags are verified: `reviewed_cover_retry_pending`, "
            "`reviewed_cover_not_applied: provider_error` or `reviewed_choice_unavailable`; "
            "an album change deferred for its cover, which the finish step writes again; a "
            "file changed since its review, skipped safely) or `transient` (storage or Plex "
            "did not answer). The gate's summary lists each class (`problem_classes`, "
            "`attention`, `transient`)."
        ),
        options=(
            choice(
                "write_failures",
                "Only write failures · Recommended",
                "Only write failures count; attention and transient items are listed and the "
                "rest is written. A failed gate still stops the job (and pauses its run).",
            ),
            choice(
                "all_problems",
                "Every problem",
                "Every pilot problem counts: one cover the provider could not serve stops the "
                "job at its gate.",
            ),
        ),
        default=(
            "Only write failures: a gate that stops on a cover the provider could not serve, "
            "while every tag write is right, costs a manual check and a second tranche for the "
            "rest; such a problem is listed and left to the cover retry instead."
        ),
        example=(
            "A tranche's pilot writes 40 tracks; one track's reviewed Cover Art Archive cover "
            "answers HTTP 500, so its tags are written and verified and a cover-only retry is "
            "queued (`reviewed_cover_not_applied: provider_error`). With Only write failures the "
            "gate passes (`failure_count` 0, `attention` 1) and the rest follows; with Every "
            "problem it stops at the gate."
        ),
        interactions=(
            "Tranche gate failures is the threshold; Tranche pilot after the gate decides "
            "whether a clean pilot pauses for the visual check. Bound into a job when it is "
            "created (only when not the default)."
        ),
        when_to_change=(
            "Choose Every problem for a first run of a new kind of decisions document, when "
            "every cover miss should stop the job for a look."
        ),
        safety=(
            "A write failure always counts; an attention item is never called written: the "
            "cover retry and the finish step's album write still run and report their outcome."
        ),
    ),
    "tranche_pilot_auto_continue": SettingDetails(
        decides=(
            "Whether a tranche job run with `stop_after_pilot` pauses for a visual check of "
            "the pilot after a passing gate. The pause (`pilot_review`) is a paused operation "
            "run: Continue continues the same job in place, with no new tranche or preview."
        ),
        options=(
            choice(
                "never",
                "Always pause for the visual check · Recommended",
                "After a passing gate the job pauses (`pilot_review`); resume it when the pilot "
                "looked right.",
            ),
            choice(
                "when_clean",
                "Go on when the pilot is clean",
                "After a passing gate without any attention or transient item the job goes on "
                "to the rest by itself (`auto_continued` in the gate's summary); a pilot with an "
                "attention item still pauses.",
            ),
        ),
        default=(
            "Always pause: a person looks at the pilot before the rest is written. The wait "
            "between pilot and rest (minutes or hours, until someone looks) is worth closing "
            "only once the gate's classes are trusted."
        ),
        example=(
            "A pilot of 40 tracks passes the gate with no attention item shortly after midnight. "
            "With Go on when the pilot is clean the job records and writes the rest at once "
            "instead of pausing until the morning; had one track's cover needed a retry, it "
            "would have paused for the look."
        ),
        interactions=(
            "Only with `stop_after_pilot` (otherwise the job never pauses after its pilot). "
            "What counts as clean follows Tranche gate counts. Bound into a job when it is "
            "created (only when not the default)."
        ),
        when_to_change="Choose Go on when the pilot is clean for routine groups run overnight.",
        safety=(
            "A failed gate always stops; the rest is written through the same planned batches, "
            "previews, backups and verifications."
        ),
    ),
    "tranche_plex_outage": SettingDetails(
        decides=(
            "What a tranche job does when Plex does not answer at its plex step (a timeout, a "
            "refused or reset connection, HTTP 429, 502, 503 or 504 after the client's own read "
            "retries). Its items are already written; the step checks them in Plex and re-syncs "
            "the ones that differ."
        ),
        options=(
            choice(
                "pause_and_resume",
                "Pause and resume when Plex answers · Recommended",
                "The job pauses at the plex step (`stop_reason` `plex_unreachable`, every "
                "item kept) and the server resumes its run once Plex answers (checked every "
                "30 seconds, Runs paused by an outage).",
            ),
            choice(
                "fail",
                "Fail the step",
                "The plex step fails and the job stops with the error; it is resumed by hand.",
            ),
        ),
        default=(
            "Pause and resume: the items are already written, so a Plex outage should only "
            "delay the check and re-sync; a failed step waits for someone to resume it by hand, "
            "possibly hours later."
        ),
        example=(
            "A tranche's rest has written 773 tracks when Plex Media Server restarts and answers "
            "HTTP 503 for three hours. With Pause and resume the job pauses at its plex step "
            "(`plex_unreachable`); when Plex answers again the server resumes it and the check "
            "and re-sync run; nothing is failed."
        ),
        interactions=(
            "Runs paused by an outage decides whether the server resumes the run (manual: it "
            "waits for Continue). The finish step's retry round pauses the same way when Plex "
            "does not answer."
        ),
        when_to_change="Choose Fail when a Plex outage should end the job for a look.",
        safety=(
            "A pause writes nothing; the resumed step checks every written file again before it "
            "re-syncs, publishing only each row's allowed fields."
        ),
    ),
    "tranche_post_write_audits": SettingDetails(
        decides=(
            "Whether a tranche job's plex step runs, over what the job wrote, the audits "
            "otherwise run by hand after a tranche: Finding spelling splits (from the step's "
            "own observations of Plex), the approved copies that contradict a decision of the "
            "job's tracks (Finding contradicting approvals) and the placeholder dates and "
            "albums of its files (Finding placeholder values). The receipt's `audits` gives "
            "each one's count, a list and, when it proposes rewrites, the follow-up preview's "
            "confirmation."
        ),
        options=(
            choice(
                "report",
                "Report them in the receipt · Recommended",
                "The three audits run after the re-sync and are reported; nothing is written "
                "(a rewrite needs its own execute with the reported confirmation).",
            ),
            choice("off", "Off", "No audit runs; they stay manual steps."),
        ),
        default=(
            "Report: the spelling splits, Plex misfiles and contradicting approved copies a "
            "tranche leaves are otherwise found by hand, often hours later; the receipt names "
            "them while nothing is written."
        ),
        example=(
            "A tranche's receipt reports 7 spelling splits (Sugar Shack, Nilsson, Thirty "
            "Eight Special ...) with a Rewriting spellings confirmation, 3 approved copies "
            "contradicting the tranche's decisions and no placeholder, so the follow-up batch "
            "is found the same day."
        ),
        interactions=(
            "The contradictions audit follows its own settings (Contradiction audit "
            "spellings, Contradiction audit Various Artists copies); the spelling splits use "
            "the plex step's stored observations, so without Plex they find nothing."
        ),
        when_to_change="Choose Off when a job's receipt should stay small and fast.",
        safety="Report only: an audit never writes, and one that fails is reported, not raised.",
    ),
    "tranche_retry_round": SettingDetails(
        decides=(
            "Whether a tranche job's finish step plans once more the rows that failed or were "
            "refused for a transient reason: left out of the plan (`not_planned`), a batch "
            "preview that failed (`batch_preview_failed`), a batch that changed twice "
            "(`batch_changed`), an error naming storage or Plex not answering, and a standing "
            "refusal an outage explains (its message names a transient error, or it was last "
            "seen while the run waited for its storage), taken in again (`retry_refused`). "
            "Before the round the rows' files are read again and Plex is checked."
        ),
        options=(
            choice(
                "once",
                "Retry them once · Recommended",
                "One retry round in the finish step; the receipt's `retry_round` reports "
                "retried, written and still_failed.",
            ),
            choice("off", "Off", "Failed rows wait for a retry tranche built by hand."),
        ),
        default=(
            "Retry them once: a storage or Plex outage during a tranche leaves failed rows that "
            "would otherwise need a retry tranche built by hand, and one round after the outage "
            "writes most of them."
        ),
        example=(
            "A tranche's rest leaves 3 rows `not_planned` and 2 failed with `[WinError 64] The "
            "specified network name is no longer available`. The finish step reads the five "
            "files again and writes four; one changed since its freeze and is skipped "
            "(`source_changed_since_review`). A row refused for a frame the writer cannot keep "
            "is not retried."
        ),
        interactions=(
            "Plex outage (Tranche Plex outage) pauses the round when Plex does not answer. A "
            "row is retried at most once per job."
        ),
        when_to_change="Choose Off to review every failed row before anything is written again.",
        safety=(
            "A file whose hash is no longer its frozen hash is skipped, never written; every "
            "retried write goes through its own plan, preview, backup and verification."
        ),
    ),
    "full_auto_plex_tail": SettingDetails(
        decides=(
            "A 128-track batch can spend about 7 of 18 minutes on Plex after its last write; "
            "overlapping that tail saves 5-10 minutes, except where the next batch shares a folder "
            "with its scan roots. The overlap applies to a planned Full Auto run or a tranche "
            "job's writes; the tail is the renamed lane with its folder scans, the regroup settle, "
            "the delayed re-checks and the playlist carry, run on the batch's own worker thread."
        ),
        options=(
            choice(
                "overlap_next_batch",
                "Write the next batch meanwhile · Recommended",
                "The next batch writes while the tail runs, when it shares no folder with the "
                "earlier batch's scan roots (else it waits); one tail at a time; the run "
                "returns once every tail has finished. Each batch reports `plex_tail`.",
            ),
            choice(
                "blocking",
                "One batch after the other",
                "Each batch finishes its Plex work before the next one starts.",
            ),
        ),
        default=(
            "Write the next batch meanwhile: a 128-track batch can spend about 7 of its 18 "
            "minutes on Plex after its last write, and overlapping that tail with the next "
            "batch's writes saves about 5-10 minutes per batch."
        ),
        example=(
            "A rest of 9 batches: batch 1's tail (regroup settle, 45-second re-checks) runs "
            "while batch 2 writes the next album folders; batch 3 holds a file in a folder "
            "batch 2's renamed tracks went to, so it waits for batch 2's tail "
            "(`next_batch_waited_seconds`)."
        ),
        interactions=(
            "A drain, a pause or a cancel waits for the running tail as for a batch. A batch "
            "that stopped at the recovery limit or was cancelled is waited for."
        ),
        when_to_change="Choose One batch after the other when Plex itself is slow or busy.",
        safety=(
            "Every track's Plex verification still runs, only later; batches never share a "
            "folder while one is in its tail, and each keeps its own scan watch."
        ),
    ),
    "full_auto_preview_identity_reuse": SettingDetails(
        decides=(
            "Whether a Full Auto preview reads each file again. A batch's confirmation preview "
            "repeats the plan's preview: the SHA-256 of every source (a full read over the "
            "share) and the tag-write rehearsal. With reuse a file whose size and modification "
            "time are exactly those an earlier preview of the write round hashed takes that "
            "SHA-256 and that rehearsal."
        ),
        options=(
            choice(
                "size_mtime_memo",
                "Reuse the plan's hashes · Recommended",
                "An unchanged file (same size and modification time) is not read again "
                "(`identity_reuses`, `rehearsal_reuses` in the batch timing).",
            ),
            choice(
                "rehash",
                "Read every file again",
                "Every preview reads and rehearses every file.",
            ),
        ),
        default=(
            "Reuse the plan's hashes: without it each written file is read 6-8 times over a "
            "network share, and each preview costs about a minute per 128 files."
        ),
        example=(
            "A 128-track batch is previewed when its rest is planned at 06:12 and again when "
            "its turn comes at 07:40. With reuse the second preview reads none of the 128 files "
            "whose size and modification time are unchanged; one a tagger touched is read "
            "again."
        ),
        interactions=(
            "Only previews: the write's transaction always hashes and verifies the bytes it "
            "reads. A change that keeps both the size and the modification time is no longer "
            "seen by the confirmation preview."
        ),
        when_to_change=(
            "Choose Read every file again when other programs edit files while keeping their "
            "timestamps."
        ),
        safety=(
            "The transaction still verifies the source bytes before it promotes a write, and "
            "the backup keeps the bytes it read."
        ),
    ),
    "reviewed_cover_caa_large_original": SettingDetails(
        decides=(
            "How a reviewed Cover Art Archive cover is fetched when the image's original is too "
            "large or unsafe to decode. The pin (its SHA-256) names the rendition the reviewer "
            "viewed, usually the 1200-pixel one; a remembered discovery names the original, "
            "which can be tens of megabytes and beyond the safe decoder envelope."
        ),
        options=(
            choice(
                "pinned_rendition",
                "Use the pinned rendition · Recommended",
                "The original is asked for first (the larger cover whenever it decodes); one "
                "too large or unsafe to decode falls back to the image's renditions in turn, "
                "the one whose SHA-256 is the pin, every time. The failed original is "
                "remembered for six hours: later rows pinned to it ask for the pinned rendition "
                "first, and the larger-rendition step does not download it again.",
            ),
            choice(
                "drop",
                "The preview or nothing",
                "One too large to decode is replaced by the discovery's preview when it holds "
                "one, else the candidate is dropped; each row downloads the original again.",
            ),
        ),
        default=(
            "Use the pinned rendition: the reviewer viewed and pinned that rendition, so it is "
            "the cover meant, while an original too large to decode (Journey's Escape, image "
            "33390286058, has one of about 26 MB) would fail every row pinned to it, "
            "intermittently."
        ),
        example=(
            "A row pins https://coverartarchive.org/release/19005574-.../33390286058-1200.jpg. "
            "The original behind it is 26.6 MB; with Use the pinned rendition the first row's "
            "original is refused, the 1200-pixel bytes whose SHA-256 is the pin are embedded, "
            "and the next row pinned to the image asks for those bytes first; with The preview "
            "or nothing a row whose discovery held no preview fails with 'no safely decoded "
            "rendition'."
        ),
        interactions=(
            "Cover Art Archive rendition (Reviewed covers: Cover Art Archive rendition) "
            "pinned_url_only turns every rendition fallback off, this one included. The size "
            "rule (Reviewed covers: preferred minimum size, the larger-rendition step) still "
            "takes a larger rendition that decodes."
        ),
        when_to_change=(
            "Choose The preview or nothing only to compare with a fetch that never falls back "
            "to the pinned rendition."
        ),
        safety=(
            "Only bytes whose SHA-256 is the pin, or the same picture as the usual pin checks "
            "accept it, are embedded."
        ),
    ),
    "cover_retry_verification": SettingDetails(
        decides=(
            "After a retry or a tranche's finish step, the file's embedded front is compared by "
            "SHA-256 or perceptual hash with the pinned picture, and a mismatch keeps the retry "
            "pending and reported. The pin's SHA-256 is compared first, else the pinned picture's "
            "perceptual hash from a held preview, the reviewed-cover store's copy or the "
            "reviewer's viewed hash."
        ),
        options=(
            choice(
                "perceptual_check",
                "Check each retried cover · Recommended",
                "A front that is another picture keeps the retry pending with the reason and "
                "is reported (`verification_mismatch_count`; a tranche's `cover_retry_mismatch`).",
            ),
            choice("off", "Off", "No check; an embedded retry leaves the list."),
        ),
        default=(
            "Check each retried cover: a retry can embed the reviewed cover's address and still "
            "leave a file carrying another album's front, which only a check of the embedded "
            "picture finds."
        ),
        example=(
            "A retry embeds the reviewed cover's address, but the file's front still shows "
            "the compilation's sleeve (difference 31 against the pin's picture). With Check the "
            "retry stays pending as `the retried file's front cover is not the pinned picture` "
            "and the receipt names the row."
        ),
        interactions="Unverifiable rows (no reference of the pinned picture) are reported as such.",
        when_to_change="Choose Off only when every pin's picture is unknown to this computer.",
        safety="The check only reads the file; it never writes or removes a cover.",
    ),
}

__all__ = ["DETAILS"]
