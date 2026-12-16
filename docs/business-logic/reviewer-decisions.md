# Reviewer decisions

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Rule conflicts and precedence](rule-conflicts-and-precedence.md)

A reviewer's decision is authoritative: Full Auto writes it as it stands and never researches it
again. Two tools let a reviewer decide what research cannot: approving explicit values, and
recording a durable decision that survives new research, renames and moves.

## Approve explicit values when research cannot offer the release

The release policy can leave a track with no acceptable candidate even when the reviewer knows the
answer: a song whose first album appearance *is* a hits album, a 1942 78 rpm single, a soundtrack
single. **Approve with my values…** (Review → Approve ▾, or `C`) and `review.approve_values` let the reviewer
supply the values instead.

| Rule | Behaviour |
|---|---|
| Inputs | Any of title, artist, album, album artist, date (`YYYY`, `YYYY-MM`, `YYYY-MM-DD`), genre, composer, and (API/MCP/CLI) track/disc numbers; at least one value; a required **evidence note** (≤ 500 characters) |
| Omitted fields | Keep the current file value (like a Keep current lock). An omitted album artist follows the usual rule: kept album → kept album artist, changed album → the written artist. Track/disc numbers need an album change and follow `album_change_track_numbers` |
| Clearing fields | A values row may clear the date, genre, track or disc it names in `clear` ([`reviewer_values_clear`](settings/names.md#setting-reviewer-values-clear)). The clear is journaled with the before-state, and the write keeps its verified backup whatever `backup_strategy` says, so Undo restores it |
| Storage | A `manual-values` candidate (selected, rank 1, confidence 1.0) of the track's **current identification run**, the note as its `manual_values_note` evidence, and an approved decision with `origin = manual`. No schema change |
| Binding | Refused for an unknown path, a file whose size/modified time changed since its scan, or one whose research is still running; a track never identified is refused only with `approve_values_without_research` off |
| Never identified | With [`approve_values_without_research`](settings/names.md#setting-approve-values-without-research) (default on) a track without an identification run gets a **minimal manual identification run** in the same database transaction as the candidate and the decision: status `completed`, disposition `manual_values`, resolver and scoring policy `manual-values-v1`, no provider attempt, the exact scanned size and modified time, a summary naming the evidence note. It stands on the track's current fingerprint row (Chromaprint, or the *unavailable* stand-in row of a file fpcalc cannot decode); a track never fingerprinted gets a source-bound `manual` anchor row (`manual:v1:<record>:<size>:<mtime>`; never an audio cohort, duplicate group or provider lookup) and keeps its fingerprint state. Library processing does not fingerprint an unchanged track whose manual approval closes its research (a fingerprint would reset the run and the approval); fingerprinting it explicitly starts identification over. The result names it (`identification_run_created`, `identification_run_id`). A `release_candidate_id` needs a researched candidate, so it is refused for such a track and nothing is recorded (`IdentificationReviewRepository.begin_manual_values_run`) |
| Release context | Optional `release_candidate_id` (desktop: *Keep the release context of the selected candidate*): a candidate of the same track and current run lends its MusicBrainz release, release group, recording and edition label, so artwork discovery still offers that release's Cover Art Archive covers. Only MusicBrainz IDs are copied; a candidate without a MusicBrainz release or release group, of another track or of an earlier run is refused. The supplied values still win for every written field |
| Cover without release context | Without `release_candidate_id`, artwork discovery searches the catalogs by the supplied artist and album. A store album of that title credited to another act is marked `another_act`, ranked last and never recommended, so Full Auto keeps the current cover unless the act's own album is found; the MusicBrainz album match then looks for it. See [Artwork](artwork-and-covers.md#another-acts-album) |
| Cover for the reviewer's album | Without `release_candidate_id`, discovery searches the supplied album itself by album artist, title and year: its MusicBrainz album group and the fronts of its earliest official editions first, Apple and Deezer without a song-title fallback, then the group's representative cover and a Discogs album master. Another act's album of the title is not offered. See [The reviewer's album](artwork-and-covers.md#reviewer-album-0730) |
| Writing | Nothing is written by the approval. Apply, Bulk Apply and Full Auto write it through the normal verified transaction (backup, History, Undo) |
| Authority | A manual decision: Full Auto writes it as it stands and never re-approves it; no album recheck is recommended for it, and the queue-wide original-album recheck skips it |
| History | Decision **Approved values**, provider `manual-values`, the evidence note as its reason |

<a id="reviewer-decisions-0770"></a>

## Durable reviewer decisions

A Review approval alone would be tied to one research run's candidate id and to the file's path:
new research mints new candidate ids, a rename makes the old path unknown, and rows the reviewer
already decided come back to Review. A recorded reviewer decision avoids that. It is recorded per
track (`review.decisions.record`, `review.keep`) and stands until the reviewer replaces or revokes
it. Operations: [automation](../automation/review-and-apply.md#reviewer-decisions-0770).

| Kind | Meaning | What it does |
|---|---|---|
| `keep` | The current tags are right (an API "keep") | Closes the Review row now (a manual keep-unresolved, reason *Kept as reviewed*; a pending approval is withdrawn); research's new proposals are closed again while the kept title, album and year fit; Full Auto writes nothing (`reviewer_kept`) |
| `hold` | Never write it automatically | Full Auto writes nothing (`reviewer_hold`); the Review row stays visible, marked |
| `values` | The reviewer's own values (`review.approve_values`'s fields and locks), optionally a MusicBrainz `release_id` whose context they keep | Becomes the track's manual approval (a `manual-values` candidate of the current research run) |
| `candidate` | Research's candidate of a MusicBrainz release: `release_id` (and optionally `recording_id`), never a candidate id, plus field `locks` | Becomes the track's manual approval of the current run's candidate of that release, whatever the Review state (required, not ready, approved for another candidate, kept); refused when complete research does not offer the release (record `values` instead) |
| `reject` | A release that is wrong for the track | No Review row proposes a candidate of it; Full Auto and Approve All never approve it (`reviewer_rejected_release`); a pending approval of it is withdrawn |
| `cover` | The track's reviewed cover: `image_url` and `sha256` (optionally `provider_key`, `image_id`, `perceptual_hash`), `image_path`, or `keep_current` | Full Auto's artwork choice for the track when the batch names none (bound by the confirmation) |

| Rule | Behaviour |
|---|---|
| One intent per track | `keep`, `hold`, `values` and `candidate` are intents: a new one supersedes the previous one. `reject` decisions accumulate (one per release; choosing the release later supersedes its rejection); a new `cover` supersedes the previous cover |
| The track, not the path | A decision belongs to the inventory record, which follows the file through every rename and move (the record's id stays). Each path a record leaves is kept in `inventory_path_history` (backfilled from the committed file transactions), so a former path names the same track in every decision operation, and `library.paths.resolve` maps old paths to current ones |
| Surviving new research | A `candidate` or `values` decision is made the track's approval again on whatever research run is current (`review.decisions.reconcile`, or Full Auto before its route). Research that runs again for a kept track, or for a track whose decision is written and still in the file, closes its new proposals instead of returning the track to Review, and Library processing does not repeat it while the file is unchanged (`reviewer_decisions_close_research`). With the setting off, both stop: such a row is researched again under the ordinary rules and its new proposals return it to Review. Recording a keep closes the track's Review row whatever the setting |
| Written decisions | A `candidate` or `values` decision whose approval a write consumed is *written*: while the file carries its title, album and year, Full Auto writes nothing more (`reviewer_decision_written`) |
| Stale | A decision no longer fits when the file's audio fingerprint changed, the kept title, album or year changed, complete research no longer offers the chosen release, or the written values are gone (an Undo or a later write). It is recorded stale and never written again. By default (`reviewer_decision_stale_route` = `ordinary`) the track then takes Full Auto's ordinary route and the item reports the decision stale (`reviewer_decision.stale_route`, `stale_reason`, a warning; `reviewer_decision_stale_not_held_count`); `ordinary_attention` also flags the track; `hold` holds it for the reviewer (`reviewer_decision_stale`, requires attention) until the decision is revoked or replaced. A decision is never re-applied after an Undo, and an undone write is not written again by the ordinary route either (the undone approval's manual decision keeps protecting the track) |
| Pending | A `candidate` decision whose release research has not offered yet (research incomplete) leaves the track alone (`reviewer_decision_pending`); it may be an attention item (`reviewer_decision_pending_attention`, off) |
| Your own Review decisions win | A manual approval, values approval or keep-unresolved in Review (desktop or API) that disagrees with an active decision supersedes it; one that agrees (renewing the same approval at Apply time) keeps it. Approve All leaves out tracks a decision governs |
| No media | Recording, revoking and reconciling never write media; Apply and Full Auto write an approval through their own previews, confirmations and transactions (backup, verification, History, Undo), exactly as for any manual approval |
| Audit | Decisions and their events (`approved`, `closed`, `stale`, `superseded`, `revoked`) are append-only (migration `0066_reviewer_decisions`; triggers refuse updates, deletes and illegal transitions) |

| Setting | Default | What it does |
|---|---|---|
| [`reviewer_decisions_in_full_auto`](settings/automation.md#setting-reviewer-decisions-in-full-auto) | on | Full Auto follows recorded decisions. Stale, pending and cover decisions take effect only while it is on |
| [`reviewer_decision_covers_in_full_auto`](settings/automation.md#setting-reviewer-decision-covers-in-full-auto) | on | Full Auto uses a decision's cover |
| [`reviewer_decisions_close_research`](settings/automation.md#setting-reviewer-decisions-close-research) | on | New research of a decided track closes its proposals |
| [`reviewer_decision_stale_route`](settings/automation.md#setting-reviewer-decision-stale-route) | `ordinary` | What happens to a track whose decision went stale; it replaces the earlier `reviewer_decision_stale_holds`, which held such tracks |
| [`reviewer_decision_pending_attention`](settings/automation.md#setting-reviewer-decision-pending-attention) | off | A pending decision is an attention item |

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Rule conflicts and precedence](rule-conflicts-and-precedence.md)
