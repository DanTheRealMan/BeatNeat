"""Explanations of the Plex tail of a Full Auto batch (where a tranche's delayed re-checks run,
their delay, the Artist wait, differences Plex keeps, one poster per album), reviewed covers read
from the store before any discovery, and research and discovery throughput (the memory of known
holds, artwork discovery during a provider cooldown, research beside writes, the Deep Research
lanes).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

DETAILS: dict[str, SettingDetails] = {
    "tranche_plex_rechecks": SettingDetails(
        decides=(
            "Where the delayed Plex re-checks of a tranche job's Full Auto batches run "
            "(Running a reviewed tranche). After a batch's Plex lanes give their verdict, "
            "Plex can still put back a poster or re-file a renamed track (it re-analyses "
            "changed files for a while), so Full Auto waits one settle delay (Plex re-check "
            "delay) and compares the renamed tracks and the posters it changed again (the "
            "metadata rounds, the poster check, the second poster check). The job's plex step "
            "then compares every file the job wrote anyway (Plex check, posters included) and "
            "re-syncs what differs."
        ),
        options=(
            choice(
                "plex_step",
                "In the job's Plex step · Recommended",
                "The batches of the rest (the items after the pilot) skip their own delayed "
                "re-checks; the plex step starts at least one settle delay after the batches' "
                "verdict, resolves the renamed files again by their path and compares every "
                "written file once, re-syncing what differs. A pilot that is looked at before "
                "the rest (`stop_after_pilot`) is re-checked after its batch, and a plex step "
                "that compares no posters (Plex check: covers off) leaves them to the end of "
                "each write.",
            ),
            choice(
                "per_run",
                "Once after the last batch",
                "Each write's batches hand their re-checks to its planned run, which runs them "
                "once after its last batch (one settle delay from the latest verdict, earlier "
                "batches having waited longer), then the plex step checks every written file.",
            ),
            choice(
                "per_batch",
                "After every batch",
                "Every batch waits its settle delay and re-checks before the next batch's tail: "
                "two 45-second sleeps per batch that changed posters.",
            ),
        ),
        default=(
            "In the job's Plex step: per batch, the delayed re-checks are a fixed cost of "
            "minutes, much of it idle waiting, while the plex step re-checks every written path "
            "afterwards anyway."
        ),
        example=(
            "A tranche job's rest of 21 tracks runs as one batch. With After every batch the "
            "batch spends minutes on Plex after its last write, and the plex step then checks "
            "the same files again. In the job's Plex step the batch's tail ends after its lanes "
            "and the immediate regroup pass; the plex step waits out what is left of the 45 s "
            "settle delay and checks the 15 written files once (measured on a simulated busy "
            "Plex: the tail 147 s -> 32 s, tail and plex step 171 s -> 101 s)."
        ),
        interactions=(
            "Full Auto outside a tranche always re-checks after each batch. The settle delay "
            "is Plex re-check delay; the second poster check follows Check posters twice. "
            "Read when each write phase starts."
        ),
        when_to_change=(
            "Choose After every batch when Plex is watched while a long tranche writes and "
            "each batch's posters must be right before the next batch."
        ),
        safety=(
            "Every written file is still compared in Plex at least one settle delay after its "
            "Plex verdict and re-synced within its field scope (a preserved release, a held "
            "row's cover); nothing is skipped, it is checked later."
        ),
    ),
    "plex_recheck_delay_seconds": SettingDetails(
        decides=(
            "Counted from the batch's Plex verdict, this wait passes before Full Auto, a planned "
            "run or a tranche re-checks posters and metadata, re-uploading any poster Plex put "
            "back; a slower revert meets a further check."
        ),
        options=(
            level(
                "15-44 seconds",
                "The re-check comes sooner; a revert Plex makes later than that is caught by the "
                "second poster check or the tranche's plex step instead.",
            ),
            level(
                "45-120 seconds",
                "The re-check waits longer for a slow or busy Plex; each delayed re-check (and "
                "the second poster check) adds this wait.",
            ),
        ),
        default=(
            "45 seconds: Plex puts posters and metadata back within about that time after a "
            "sync's verdict. The environment variable "
            "BEATNEAT_PLEX_ARTWORK_RECHECK_DELAY_SECONDS wins over the setting when set."
        ),
        example=(
            "A tranche batch changes 39 album posters; within 45 s of the synchronized verdict "
            "Plex puts 7 of them back, and the delayed check re-uploads those 7."
        ),
        interactions=(
            "Used by Tranche Plex re-checks (every mode) and Check posters twice (the second "
            "look waits it again)."
        ),
        when_to_change=(
            "Lower it to 30 s when the receipts' reverted counts stay at zero; raise it when "
            "posters are found reverted after the plex step."
        ),
        safety="Only the timing of a re-check changes; the re-check itself always runs.",
    ),
    "plex_artist_wait": SettingDetails(
        decides=(
            "A Plex sync re-reads its tracks and checks the artist containers once Plex lists no "
            "scan activity for a few seconds, or once the library-wide busy flag clears, at most "
            "300 seconds later. The wait follows the refresh of Artist entries, which updates the "
            "online agent's biography and pictures and can rename an artist."
        ),
        options=(
            choice(
                "follow_activity",
                "Until Plex's activity ends · Recommended",
                "The wait ends once Plex lists no scan activity for the library for a few "
                "seconds (`/activities`), as the scan waits do (End the wait when Plex has "
                "scanned), and a scan wait that ends that way lets the batch's other waits "
                "end too. The re-read and the artist container check still follow.",
            ),
            choice(
                "flag",
                "Until the library's busy flag clears",
                "The wait follows Plex's library-wide refreshing flag, which a busy library keeps "
                "set for minutes, up to 300 seconds.",
            ),
        ),
        default=(
            "Until Plex's activity ends: an artist refresh runs in nearly every batch's tail and "
            "takes most of its sync time, and the library-wide flag keeps some waits at their "
            "300 s cap while Plex is already idle."
        ),
        example=(
            "A batch that corrects four tracks' artist ('Act C (old)' -> 'Act C') in a library "
            "Plex keeps busy for two minutes: with the flag the tail took 212 s, following the "
            "activity 118 s (simulated)."
        ),
        interactions=(
            "Follows the activity list only after this server has seen Plex list a scan "
            "activity (else the flag decides); End the wait when Plex has scanned governs the "
            "scan waits."
        ),
        when_to_change=(
            "Choose the flag if artists Plex renames on refresh show up wrongly after the sync."
        ),
        safety=(
            "A late agent rename is still caught by the artist container check, the delayed "
            "re-check's album-artist compare and the tranche's plex step (misfiled)."
        ),
    ),
    "plex_retry_kept_differences": SettingDetails(
        decides=(
            "Whether the regroup and delayed passes of one Full Auto batch synchronize again a "
            "Plex difference a sync of the same batch already sent and Plex kept exactly as it "
            "was (the same file value and the same Plex value)."
        ),
        options=(
            choice(
                "once_per_batch",
                "Once per batch · Recommended",
                "The difference is compared and reported (`kept_paths`), not synchronized again "
                "by that batch; the tranche's plex step re-syncs it once more. A difference "
                "whose value changed (Plex re-filed the track, the file was written again) is "
                "repaired again.",
            ),
            choice(
                "every_pass",
                "Every pass",
                "Every regroup and delayed pass synchronizes it again: a whole sync with its "
                "poll ladders and Artist wait each time.",
            ),
        ),
        default=(
            "Once per batch: a difference Plex keeps would otherwise be synchronized three times "
            "in one tail (the renamed lane, the immediate regroup pass, the delayed round) with "
            "no effect."
        ),
        example=(
            "'Without You' is tagged 'Nilsson' (the release-billing rule, Act billed shorter "
            "than Plex); Plex's agent keeps the album artist 'Harry Nilsson'. The renamed "
            "lane sends 'Nilsson' and Plex keeps 'Harry Nilsson'; the regroup and delayed "
            "passes then report it instead of sending it twice more (simulated: 5 syncs -> 3, "
            "the tail 147 s -> 123 s)."
        ),
        interactions=(
            "Shared by the batches of a tranche's run (Tranche Plex re-checks per_run). The "
            "plex step's re-sync is not limited."
        ),
        when_to_change="Choose Every pass to retry a Plex that converges slowly.",
        safety="Every difference is still compared and reported for review.",
    ),
    "plex_poster_upload": SettingDetails(
        decides=(
            "For albums whose covers differ from Plex's poster, one highest-resolution upload per "
            "album spares a batch of 12 albums and 128 tracks about 116 needless uploads; per "
            "track, the last upload wins. The first pass handles albums Plex keeps; a reparented "
            "track's cover waits for the later artwork stage, which already uploads one per album."
        ),
        options=(
            choice(
                "once_per_album",
                "Once per album · Recommended",
                "The album's canonical cover (the highest-resolution local cover, as the artwork "
                "stage chooses it) is uploaded once; its other tracks share that upload.",
            ),
            choice(
                "per_track",
                "Once per track",
                "Every track uploads its own cover to the album, the last upload winning.",
            ),
        ),
        default=(
            "Once per album: uploaded per track, a batch of 12 albums with 128 tracks sends about "
            "116 needless poster uploads of up to 10 MB each."
        ),
        example=(
            "Four tracks of 'Album C' embed the same new cover and Plex shows the album without "
            "a poster: once per album one upload, per track four (simulated)."
        ),
        interactions=("The poster checks (Check posters twice) verify the album either way."),
        when_to_change=(
            "Rarely needed; choose Once per track only when every track should upload its own "
            "cover, the last upload winning."
        ),
        safety="Each album's poster is still verified against the files' covers.",
    ),
    "full_auto_reviewed_cover_resolution": SettingDetails(
        decides=(
            "How Full Auto finds a reviewed cover pinned by its address and the SHA-256 of "
            "the picture the reviewer saw (a provider pin from the cover search)."
        ),
        options=(
            choice(
                "store_first",
                "From the stored copy · Recommended",
                "The plan fetches, checks and stores each pin (and its larger rendition, once "
                "per picture); a tranche passes the pin without its discovery position, and "
                "Full Auto writes it from the stored copy with no new discovery and no provider "
                "request. A Discogs thumbnail pin keeps its discovery route to the full image.",
            ),
            choice(
                "discover_first",
                "Search the providers again",
                "Full Auto searches the providers for the pin first (a full discovery on the "
                "shared limiters), reading the stored copy only when no search offers it.",
            ),
        ),
        default=(
            "From the stored copy: a first-use provider pin costs 12-15 s inside the decision (a "
            "fresh discovery on the shared limiters) against about 1.5-2 s for a stored copy, so "
            "searching again can take most of a tranche's decision time."
        ),
        example=(
            "A tranche job writes 383 tracks, about 140 of them with a first-use provider pin "
            "(Deezer, Cover Art Archive, Discogs, iTunes). Searching the providers again, each "
            "pin takes about 13.5 s inside the decision, a fresh discovery of the track before "
            "the stored copy the plan had checked is read. From the stored copy each takes "
            "about 2 s, the same picture embedded (its larger rendition when the provider "
            "serves one)."
        ),
        interactions=(
            "The store is kept by Reviewed covers: keep the bytes; a stored copy accepted by "
            "its picture follows Reviewed covers: re-encoded image; the size rules (Reviewed "
            "covers: preferred minimum size) apply to the stored rendition."
        ),
        when_to_change=(
            "Choose Search the providers again when a provider has published a newer rendition "
            "since the review that should be embedded."
        ),
        safety=(
            "Only bytes whose SHA-256 is the pin (or the stored larger rendition of the same "
            "picture) are written; the write still verifies its cover and the tranche's pilot "
            "check compares it with the pin."
        ),
    ),
    "research_skip_known_holds": SettingDetails(
        decides=(
            "Forced research passes over a copy matching a held one by fingerprint or strong "
            "AcoustID recording, naming the tranche job or label that held it, until the resolver "
            "changes or its fingerprint names another recording."
        ),
        options=(
            choice(
                "skip_unless_new_evidence",
                "Skip unless something changed · Recommended",
                "The copy is not researched; its item says 'held for <the tranche job or label "
                "that recorded the hold>: <reason>' (`skipped_known_hold`, `held_for`). It is "
                "researched when the research resolver changed since the hold or its "
                "fingerprint names an AcoustID recording the held copy's does not "
                "(`held_for.new_evidence`).",
            ),
            choice(
                "research_again",
                "Research it again",
                "Every copy is researched; one a hold already holds says so in its item "
                "(`held_for`).",
            ),
        ),
        default=(
            "Skip unless something changed: many new holds repeat an earlier hold of the same "
            "recording on another copy, and researching such a copy from scratch only leads to "
            "the same hold."
        ),
        example=(
            "A 78-era recording that MusicBrainz lists only from reissues is held for review in "
            "one tranche; another copy of it in a later selection would be researched and held "
            "again for the same reason. With Skip unless something changed the new copy is "
            "skipped with 'held for <the earlier tranche>: <the hold's note>' until the research "
            "resolver changes or its fingerprint names another AcoustID recording."
        ),
        interactions=(
            "Every active hold counts, whichever review, tranche or audit recorded it; a "
            "superseded, revoked or stale hold (its audio changed) does not. Full Auto's own "
            "preparation is not affected."
        ),
        when_to_change="Choose Research it again to look at every copy afresh.",
        safety="Read-only: nothing is written, decided or released by the memory.",
    ),
    "artwork_discover_cooldown": SettingDetails(
        decides=(
            "What the cover search (and Find a Representative Image) does when it could not "
            "search a source: a provider in its shared circuit-breaker cooldown, a failed "
            "one, or the search's time budget. Either way the result says `status` "
            "`incomplete` and lists `sources_not_searched` with why (cooldown, with the "
            "seconds left; failed; deadline)."
        ),
        options=(
            choice(
                "report",
                "Report it · Recommended",
                "The result is returned at once, marked incomplete, so a reviewer can tell "
                "'nothing exists' from 'not searched'.",
            ),
            choice(
                "wait",
                "Wait for the cooldown and search again",
                "When a provider was cooling down for at most 90 seconds, the search waits for "
                "it and runs once more (`cooldown_waited_seconds`, `searched_again`).",
            ),
        ),
        default=(
            "Report it: a search that could not reach a provider must not look like one that "
            "found nothing, as an answer of 'ok' with zero candidates while MusicBrainz is "
            "cooling down would."
        ),
        example=(
            "During a MusicBrainz outage, cover discovery for a review selection gets 'MusicBrainz "
            "album search unavailable' for most album keys while research runs beside it. The "
            "result says incomplete and names MusicBrainz reviewer album (cooldown, with the "
            "seconds left) among sources_not_searched, so the reviewer searches again later "
            "instead of concluding that no cover exists."
        ),
        interactions=(
            "The breaker's cooldown grows with Provider breaker cooldown limit; a wait longer "
            "than 90 seconds is not waited for."
        ),
        when_to_change="Choose Wait when discovery runs while research is busy on MusicBrainz.",
        safety="Read-only searches; a wait never retries more than once.",
    ),
    "research_lane_conflict": SettingDetails(
        decides=(
            "What a research call (Deep Research, Identifying tracks, fingerprinting, Process "
            "To Approval) does when a running write holds some of the files it names (with "
            "Research beside writes on)."
        ),
        options=(
            choice(
                "skip_conflicting",
                "Research the others · Recommended",
                "It runs on the files no write holds and lists the held ones "
                "(`skipped_lane_conflict`, each item `skipped_lane_conflict`) for a later call; "
                "a call whose every file is held is refused.",
            ),
            choice(
                "refuse",
                "Refuse the call",
                "The whole call is refused with HTTP 409 lane_conflict (an operation run "
                "queues) until the write has finished.",
            ),
        ),
        default=(
            "Research the others: a research chunk refused because a tranche holds a few of its "
            "files is refused again and again, losing many minutes while most of its files are "
            "free."
        ),
        example=(
            "A research chunk of 50 files names 3 that a running tranche or cover-retry run "
            "holds. With Refuse the call the chunk is refused and submitted again and again (a "
            "refusal a minute for over 20 minutes); with Research the others it researches its "
            "47 other files at once and reports the 3 held ones as skipped_lane_conflict for the "
            "next chunk."
        ),
        interactions=(
            "Only with Research beside writes on; a write that names no files (a tranche "
            "resumed by its id) holds every file."
        ),
        when_to_change="Choose Refuse when a client cannot re-submit skipped files.",
        safety="A file is never researched while a write holds it.",
    ),
    "processing_lanes_deep_research": SettingDetails(
        decides=(
            "In Deep Research, Process to Approval and Full Auto's preparation, six lanes already "
            "keep musicbrainz.org's one-per-second limiter busy, so values above 6 count as 6 "
            "unless a MusicBrainz mirror is set."
        ),
        options=(
            level(
                "1-6",
                "That many tracks at once. Against musicbrainz.org (one request per second) six "
                "already keep its limiter busy.",
            ),
            level(
                "7-16",
                "Only with a MusicBrainz mirror: without one the value counts as 6, since "
                "more lanes would only queue on the public limiter and run out their research "
                "budgets waiting.",
            ),
        ),
        default=(
            "6: research is limited by musicbrainz.org's one request per second (about 37 s of "
            "queueing per track), which six lanes already keep busy; keep it until a MusicBrainz "
            "mirror is switched on."
        ),
        example=(
            "With musicbrainz-docker answering at http://localhost:5000 and the mirror rate at "
            "10 per second, 12 lanes research a 1,000-track selection in about 1-2 hours instead "
            "of 3.6-7.3."
        ),
        interactions=(
            "MusicBrainz mirror and MusicBrainz mirror requests per second (machine-local) "
            "decide whether more than 6 apply; the provider rate limiters stay shared."
        ),
        when_to_change="Raise it once the MusicBrainz mirror is switched on.",
        safety="Each provider keeps its own rate limit whatever the value.",
    ),
}
