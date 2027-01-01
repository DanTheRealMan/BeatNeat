# Full Auto, tranches and operation runs

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Review and History](review-and-history.md) · Next: [The write path and recovery](the-write-path-and-recovery.md)

| Capability | Current behavior |
|---|---|
| Full Auto | Opt-in and off by default: `library.full_auto.preview` / `.execute` process the exact selection, approve the best proven proposal and apply it per file with backup, History and run Undo through `review.bulk_undo`. Individual Undo remains available (`library.full_auto.item_undo.preview` / `.execute`). Companion moves require an exact destination in the confirmed preview. |
| [Album folder choices](../user-guide/full-auto.md#how-full-auto-chooses-an-album-folder) | Completed writes count toward the next folder choice. An unresolved song holds its neighbors only in the album’s own folder. A complete album can take its cover out of intake with Full Auto enabled and the exact move confirmed. |
| Partial album move images | On by default through `copy_shared_album_images`. Rename, Apply, Bulk Apply and Full Auto can preview and copy shared images into one folder for the same album. Undo sends the copies to recovery. |
| Other files of an album | On by default through `move_folder_rest`. Scans, logs and playlists in an album's own folder follow its last track, and the empty folder goes. Undo of that track brings them back. |
| Full Auto album move Undo | Opt-in through `full_auto_album_move_undo`. A completed group matches every track of one album folder and one destination in its Full Auto preview. `library.full_auto.album_undo.preview` / `.execute` verify and restore its track and companion moves in reverse order. |
| Previously reviewed tags | Full Auto protects a manual write by default. A new proposal can be shown for Review or, by explicit choice, checked for an automatic update. A single locked field protects the whole song. |
| Confident fields | `full_auto_moderate_evidence` = `apply_confident_fields` writes the proven fields and keeps the rest (`hold_track` holds the whole track) |
| Kept albums | An automatic approval that keeps the file's album is a `kept-release` decision and Apply leaves its candidate a proposal; `kept_release_follow_up` = `review` sends the genuine ones back to Review after the identity-only write; `review.approval_divergence.audit` and `.reopen.preview` / `.execute` / `.undo` find and reopen the approvals recorded before |
| Dry-run plan | `library.full_auto.plan` decides every track with execute's own code inside an always rolled-back database rehearsal; nothing is written |
| Planned Full Auto batches | `library.full_auto.batches.preview` / `.execute` pack a large scope into planned batches (`full_auto_batch_size` 128) |
| Tranche jobs | `library.tranche.preview`, `.execute`, `.get`, `.list`, `.accuracy`: freeze, pilot, gate, planned batches, Plex step, receipt; resumable after a pause, gate, error, outage or restart |
| Bulk restore | `library.recovery.restore.preview` / `.execute` restore removals by run or operation id |
| Operation runs | `operations.runs.submit` runs any catalog operation asynchronously (`.get`, `.list`, `.cancel`, `.pause`, `.resume`) |
| Process To Approval | `library.process` runs audit, fingerprint, identification, conditional Deep Research and artwork discovery for exact paths, restart-safe (`library.process.restart_checkpoint`) |
| Provider retries | `library.provider_retries.status`, `.run_due`, `.preview_prune`, `.prune` |
| Lanes | A research lane runs beside the write lane on disjoint files (`research_lane_concurrent`, on) |

<details>
<summary>Full Auto routes, holds and gates</summary>

- **Scope and controls.** Full Auto processes the exact selection, chooses the strongest safe
  artwork, approves the best current proposal and applies verified changes with per-file isolation,
  backup and recovery checks, transaction History and Undo. For a larger local selection,
  `automation/full_auto_selection.py` checks parts before asking once. It keeps the original
  confirmation for each part, runs them under one workflow ID and uses Review's temporary
  limit allowance. Tag writes use Review's verified history when selected. Cover writes keep
  their originals and pass the run ID into the artwork writer. Conversions keep separate Undo.
  Space figures include known cover choices. Research can discover additional covers at write
  time, so the normal per-write capacity checks can still stop a run. The desktop reports
  split folders among selected songs. Moves across songs are not atomic.
  The Full Auto page shows the exact setup blocker with a Settings link, a live queue,
  proposal-style current/chosen detail, confidence, evidence and activity; pending choices are indigo
  and approved/applied green, with state words. Pause holds at a safe per-track boundary, Rewind
  navigates completed decisions, Undo selected restores one item's verified writes in reverse order
  without cancelling the paused batch, and Continue resumes. Automation needs immutable preview ids;
  `library.full_auto.operator_controls` exposes the controls.
- **Verified automation writer.** The desktop keeps the writer that supplied its Full Auto
  preview. It shows any exact audio and companion moves before submitting the run. After a
  Pause, it previews only the tracks left and asks again about those paths. The same writer
  continues the saved run with the accepted preview. A changed companion or new destination
  occupant requires a fresh preview. When research finds a new destination for lyrics or a
  picture, Full Auto shows the proposed paths and holds that song for a new confirmation.
- **Cue sheets.** Full Auto keeps paths named in a local `.cue` file and paths beside a sheet
  it cannot check. In-place tag changes can proceed. The [setting](../user-guide/full-auto.md)
  stays on this computer.
- **Preview binding.** The `preview_id` binds `truncated_frame_handling`,
  `full_auto_moderate_evidence`, `album_change_track_numbers`, `embed_artwork`, `plex_sync_mode`,
  `allow_web_artwork_in_full_auto`, `artwork_choices` (with `image_sha256` for reviewer files),
  every non-default rule setting and the lossless-conversion plan. Its `warning` says how many
  reviewed covers replace a current cover (not part of the digest).
- **Automatic gates.** Automatic release writes are gated on structured ids (recording confidence
  0.95, release 0.48), filename agreement and compilation rejection, never on prose.
- **Confident fields.** Album proven but date disputed writes everything but the date; album proven
  but artist unsafe keeps the artist (the album artist takes it); identity confirmed (recording at
  least 0.80, filename or tags agree) writes title, artist when safe, composer, and renames only
  when title or artist changes; approvals are automatic and refreshable; items list `locked_fields`.
  The album artist follows the written artist unless the album was kept.
- **Same album dated from its original release** (identity-only route, `apply_confident_fields`
  only). When research names the file's own album as the act's canonical original album and the song
  was on its first edition, the proposal's earlier year is written and album, album artist, cover,
  genre, producer and publisher stay; items report `date_reason`, batches
  `same_album_original_date_count`, and the `decision_approved` event carries `date_reason`; Plex
  receives the date with title and artist; preview, replay and execute recompute the route
  (`_full_auto_same_album_date_route`). Only the membership hold
  `original_recording_membership_unproven` is answered by this rule; edits outside the era,
  reissue-series editions, a catalog album before the recording, a postdating album, a
  version-duration conflict, a catalog-identifier title and a non-original edition status block it.
- **Catalog-album route.** When the song is on the album's own tracklist (or an exact catalog
  track), a non-MusicBrainz catalog names the album and nothing contradicts, Full Auto writes album
  and date; never for compilation, archival, edition-suffixed or live sources, a file longer than
  the album version, another act, an unconfirmed soundtrack or sampler source, or chronology,
  edition, remake, soundtrack or retained markers; it overrides only the membership, version and
  chronology holds. A strong path also accepts an exact Apple album track of matching length on an
  original-year collection together with an exact MusicBrainz artist-album classification.
- **Release rules.** Full Auto honors rule choices: rules set to `review` wait for Review
  (`_ALBUM_CHOICE_REVIEW_MARKERS`). It never auto-approves a proposal without an album, a new album
  without its date, or one that keeps an empty album (`full_auto_proposal_without_release` =
  `review`); a saved proposal the rules may change is held (`research_predates_release_rules`). An
  artist's own soundtrack album, a duet's primary artist's album and a lead single up to 1966 may be
  written like any proven album or single (`full_auto_single_only_automatic_last_year` 1966); a
  mixed-credit soundtrack, a B-side single, a hits-collection debut, a duet partner's album, a
  single and soundtrack of one date and an unverified soundtrack credit wait for Review; Various
  Artists originals stay Review. An automatic single-as-album write needs research's proof that no
  album carries the song (`full_auto_single_album_proof`, on; hold `single_as_album_unproven`). Full
  Auto never writes a much later album over a single.
- **Identity and act gates.** A proposal the file name contradicts or that names another performance
  waits for Review (`full_auto_identity_mismatch` = `review`), as does an album artist naming a
  related act otherwise than the file's Plex artist (`full_auto_album_artist_variant` = `review`).
  Holds `proposal_without_release`, `written_twin_rule_conflict`, `research_predates_release_rules`,
  `proposal_names_another_act`, `proposal_names_another_version`, `album_artist_variant`. Without
  canonical release proof, crediting another act while the fingerprint disagrees is held
  (`artist_recredit_fingerprint_disagrees`). The identity gate accepts colloquial spellings, a
  leading "The" or a trailing alternate title (version qualifiers still differ). The full and album
  routes never write the album of a recording the fingerprint does not name
  (`fingerprint_disagrees_release`); a performer credit after a title names the same song when the
  length fits; a year-only official edition does not hide a release group's promotional month.
- **Compilations and Various Artists.** No automatic chart or promo compilation albums
  (`full_auto_hold_compilation_albums`, on): the automatic, confident, proof and identity routes and
  replayed approvals hold such a track (`manual_release_review`: `compilation_album_automatic`,
  `compilation_sleeve_kept`), as they hold an unproven Various Artists compilation; such holds are
  never settled as verified, while reviewer approvals are written as they stand. A soundtrack or
  compilation original whose tags already name its Review or rank-1 candidate's release (look-alike
  punctuation, curly quotes, case and Vol./Volume folded; dates within a day, or the same year when
  either has only a year) is Verified correct as is (`full_auto_verify_va_originals`, on); a hidden
  candidate whose research is incomplete never settles one. An album folder of 3 or more files
  agreeing on one real album artist is a Plex grouping repair and a held track there is Verified
  correct as is (`full_auto_album_folder_min_tracks` 3, 2-20). `full_auto_keep_live_remix_sources`
  (on) records "Kept current: live or remix source".
- **Source-version holds** (`source_version_context_conflict` to `manual_release_review`). Alternate
  takes, versions, single or radio edits, mixes, instrumentals, clean/explicit, broadcast, live,
  concert, demo, remix, session, Redux or re-recorded material and delimited `Naked` qualifiers in
  the current title, album or an explicit artist-title filename block automatic album and title
  replacement. Plain titles ("Live and Let Die", "Take Five", "Mix It Up"), plain album names
  containing "Naked" and year or remaster suffixes alone do not trigger it; approximate duration or
  recording-name agreement cannot override it.
- **Release holds.**
  - Automatic album replacement or fill needs a usable catalog release or release-group year, else
    `manual_release_review` with `missing_original_release_chronology`; candidate dates are read,
    never a current date inherited into the decision; a year is necessary, not sufficient;
    decisions that keep the album need no chronology lookup.
  - Bare checksum-valid 12-14-digit GTIN-shaped album titles (NFKC-normalized) give
    `catalog_identifier_album_title` before any metadata, artwork or Plex publication, also for
    unchanged albums and saved decisions; short numeric titles stay allowed.
  - Web-only proposals without an explicit originating studio-album relationship are membership
    holds.
  - Full Auto rechecks release status before trusting an old automatic approval, filling artwork
    or treating an unchanged local album as canonical Plex evidence.
  - Automatic replacement is limited to missing or contextual release fields plus same-album
    confirmation: independent studio-album proof may confirm an unchanged named album when the
    album artist exactly agrees (dated evidence, recording 0.98 / release 0.50, exact provider
    namespaces, current markers), sending a media no-op to canonical Plex repair.
  - An album change never keeps the replaced album's date (a catalog-confirmed year is written, or
    the track holds); damaging research titles keep the file's title; a soundtrack source dated no
    later than the proposed artist album keeps the soundtrack.
  - The one-year regional chronology tolerance applies before every provider and fallback branch,
    and saved automatic album replacements are rechecked with an actionable Review reason; for
    reused proposals the gate checks dates directly (an album dated later than the file's own
    compilation stays in Review), while fresh proposals keep the one-year regional tolerance for
    hit compilations.
- **Source health.** Full Auto holds a file whose decoded length disagrees with its header
  (`header_duration_unreliable`), placeholder titles (`placeholder_title`) and unreadable
  fingerprints (`source_recovery_required`). Readable source (`_inventory_source_is_readable`):
  inventory status `ok` is readable; `no_id3`/`no_tags` only when the current structural audit of
  the exact snapshot is `pass` or `attention` (bytes that are not audio also scan as `no_id3`).
  Manually approved, unfingerprintable but readable tracks pass the source-health gate (also with
  the `manual` anchor); automatic approvals, stale or failed audits and other health signals stay
  blocked. Full Auto rechecks stale audit versions and source identity before processing; an
  automatic proposal with an explicit exact-album duration conflict stays in Review or in
  provider-recovery retries.
- **Write refusals.** The tag write is rehearsed (`rehearse_tag_writes`, on): the preview adds
  `write_refusals` and `write_refused_count`; execute leaves such tracks `write_refused` before
  research and rehearses each track's approved values after the naming check, before a cover
  commits. Naming is preflighted before artwork: an unproducible filename becomes
  `filename_review_required` without changing the saved naming policy, so no cover is committed
  before a failing metadata write.
- **Decline reasons.** A declined track is `manual_release_review` with a `recovery_classification`
  reason such as `identity_safeguard`, `recording_confidence_below_threshold`,
  `tags_identity_disagrees`, `filename_identity_disagrees`, `filename_tags_name_different_songs`,
  `filename_title_names_another_song`, `manual_decision_protected`, `compilation_release_unproven`,
  `nothing_confident_to_write` or `automatic_compilation_lock_deferred`; `provider_retry_queued`
  appears only while research is queued or running, a current-research retry is pending, or no
  reason is known. A web-only membership hold becomes `provider_retry_queued` only when an indexed
  read-only query binds the candidate to the current run and fingerprint and a failed retryable
  attempt has a saved retry time; items and `track_deferred` events carry `recovery_classification`
  (candidate id, run id, next retry). A retry still due is reported "due now (eligible since …)"
  with how to run it (`next_provider_retry_at`, `provider_retry_due`, `provider_retry_pending`). A
  no-change result with retained structural Attention sets `requires_attention` with an actionable
  audit message.
- **Reviewer decisions in Full Auto** (`reviewer_decisions_in_full_auto`, on). Outcomes
  `reviewer_kept`, `reviewer_hold`, `reviewer_decision_written`, `reviewer_decision_pending`,
  `reviewer_decision_stale`; a cover decision is the track's artwork choice when the batch names
  none (`reviewer_decision_covers_in_full_auto`, on; bound by the preview); research for a kept or
  written track closes its new proposals.
- **Album and numbering reports.** A committed album change that keeps track or disc numbers sets
  `release_position_review_required` (`release_position_review` with old and new album and retained
  positions; counts and paths in the result; Numbering Review in the desktop). A deferred album
  change reports `album_deferred`, `album_deferred_reason` (`cover_unavailable`),
  `album_deferred_scope` (`album_fields` or `track`), `album_deferred_fields`,
  `album_deferred_message`, `proposed.not_written`, attention, `album_change_deferred_count` and
  event `album_change_deferred`; `outcome` stays `applied` when something was written. A manual
  approval whose cover failed (`album_cover_unavailable`) is kept for Review and never settled as
  Verified correct as is. An automatic album change whose chosen cover cannot be fetched or embedded
  is re-approved identity-only; manual approvals wait.
- **Release-preserved writes.** `release_preserved` is reconstructed from current canonical evidence
  on every pass and restart; identity-only commits publish only title and artist to Plex (plus a
  blank or "[Unknown Album]" album or date, and the date for same-album-date items) at the exact
  committed path; the album artist is never published; identity-only writes on compilations do not
  rename the file. Automatic release authority is tracked across research-run candidate ids: exact
  cross-catalog original-album proof may refresh an earlier Full Auto field lock, while a latest
  manual Keep Current or reviewed decision stays review-only.
- **Track numbers.** A values row whose only change is track or disc numbers is written by Full
  Auto, its plan and tranches, and the pilot reads the numbers back.
- **Verified as is.** Full Auto records "Verified correct as is" when research proposes the current
  tags (`verified_as_is_count`) and "Kept current: live or remix source" for live or remix sources
  proposed onto another recording (`kept_source_version_count`).
- **ETA.** Unsampled work gives `eta_seconds: null` with `eta_confidence: calibrating`;
  `eta_unmeasured_mix` names unsampled categories, an unknown mix waits for an observed write cost,
  `eta_excludes` names retries and post-processing Plex work, a completed scope returns zero and the
  desktop hides null estimates. `batch_progress_metrics.filename_tracks` counts case-only renames
  committed with metadata.
- **Provider waits.** Full Auto shares one 60 s provider-recovery allowance
  (`ProviderRecoveryBudget`) across all preparation windows and runner chunks; recoveries are
  counted and let due retries drain but never replenish elapsed wait; once spent, independent
  catalogs continue and MusicBrainz work stays durable. Preparation runs in waves: fewer than 24
  eligible tracks stay one wave, larger cohorts use half rounded up (12-48) with one producer and
  serialized decisions and writes; a failed wave gets one serialized exact-path isolation pass. Due
  provider retries run in Full Auto's preparation under the batch's recovery budget.
- **Source access.** At preview capture only operating-system source-access failures are retried
  (0.25, 1, 3 and 6 s; five attempts) with `source_identity_retry_scheduled`,
  `source_identity_recovered` or `source_identity_retry_exhausted` (`failure_kind: source_access`);
  links, non-regular files and policy failures are refused at once; execute still rejects size,
  timestamp or content changes.

</details>

<details>
<summary>Tranche jobs, planned batches and bulk restore</summary>

- **Tranche steps.** Freeze and hash-check; pilot record, write and verify; gate; record; write in
  planned Full Auto batches; Plex check and re-sync; finish; unwritten check; receipt. A finished
  step or batch is never repeated. `tranche_pilot_size` 40, `tranche_gate_max_failures` 0; the gate
  counts only write failures (`tranche_gate_counts` = `write_failures`);
  `tranche_pilot_auto_continue` = `never`; a stopped job continues in place
  (`operations.runs.resume`, `continue_after_gate`); the finish step runs one retry round
  (`tranche_retry_round` = `once`). A run submitted without its confirmation is refused at
  `operations.runs.submit`.
- **Pilot verification.** `pilot_verify` passes a `no_changes*` decision read back as
  `already_as_decided`; verification counts a kept current cover (`artwork_current_cover_kept`) as
  embedded. Candidates without a MusicBrainz release are recorded as values with the candidate as
  evidence; `lock_*` aliases are accepted; the receipt names Full Auto's attention
  (`full_auto_attention`) and adds the whole job per written track.
- **Frames-only rows** (`frames_only`) are checked against their Apply preview and skipped on any
  value change (`frames_only_other_change`).
- **Naming and sources.** Repeated titles are numbered (`title_repeat_suffix` = `numbered`); taken
  names go to the duplicates lane or are numbered (`tranche_filename_collisions` =
  `report_duplicates`: same audio becomes a duplicates preview, other audio a numbered name);
  unchecked sources are audited and fingerprinted at freeze (`tranche_source_checks` =
  `run_missing`); damaged sources are reported with their twins (`tranche_damaged_source_report`,
  `needs_good_copy`).
- **Plex step.** One re-check at least one settle delay after the batches' verdict
  (`tranche_plex_rechecks` = `plex_step`, `plex_recheck_delay_seconds` 45, counted from the lanes'
  verdict); `plex_artist_wait` = `follow_activity`; `plex_retry_kept_differences` =
  `once_per_batch`; `plex_poster_upload` = `once_per_album`; renamed tracks' edits run in parallel.
  The re-sync publishes only each row's allowed fields (a preserved release: title, artist, perhaps
  the date; a held row: its cover). Plex outages pause the job (`tranche_plex_outage` =
  `pause_and_resume`). Its contradictions audit compares only the job's songs; post-write audits go
  into the receipt (`tranche_post_write_audits` = `report`).
- **Tooling.** `library.tranche.accuracy` reports tool-alone accuracy; the preview lists `overlaps`
  (unfinished jobs naming the same tracks); the freeze records `changed_by` and starts a background
  recovery-folder walk when its figures are old.
- **Timing.** F9 timing in every Full Auto batch, planned run and tranche step: `blocking_phase` in
  a run's progress, per-batch Plex sub-phases, the `provider_wait` phase and `preview_downloads`;
  the record step reports `record_seconds`.
- **Overlap and reuse.** The next Full Auto batch writes while the earlier batch's Plex tail runs
  (`full_auto_plex_tail` = `overlap_next_batch`); each batch keeps its own Plex scan watch. One hash
  per write round (`full_auto_preview_identity_reuse` = `size_mtime_memo`); the transaction still
  verifies the bytes it writes.
- **Storage outages.** Transient network errors are classified; a job waits for the volumes
  (`source_outage_wait_seconds` 120, 0-1,800), re-reads and retries, or pauses at the item boundary
  (`stop_reason` `source_unreachable`, items `recorded`) and resumes when they answer
  (`operation_runs_resume_after_outage` = `automatic`; `manual`). During outages scans and integrity
  audits record nothing for an unreachable file, Full Auto's preflight re-reads what an outage left
  unreadable, no outage refusal becomes standing, and tranche jobs accept `retry_refused`. A drain
  pauses a job between tracks and the restarted API server resumes it
  (`operation_runs_resume_after_restart` = `automatic`; `manual`).
- **Planner** (`application/batch_planning.py`). Items linked by unit keys form union-find
  components packed in key order; a component above the target but within the operation's hard
  maximum gets its own batch, beyond it `component_too_large`; a batch that finds more groups than
  planned is halved along its components.
- **Planned Full Auto batches.** Unit keys are folder plus album, album artist plus album (not
  Various Artists) and stored fingerprint; each batch has its own preview; the execute forwards
  events, sums counts and lists `written_paths` for `plex.check`.
- **Refusal memory** (table `batch_refusal_memory`). Operation, item, code and the item's state
  identity, at most 50,000 entries kept `batch_refusal_memory_days` (30); a refusal stands while the
  identity is unchanged (`batch_skip_standing_refusals`; `retry_refused` takes them in again);
  derived duplicate refusals are never remembered; a write or restore clears the entry.
- **Batch failures** (`batch_failure_policy` = `stop`; `continue`). A batch's `ValueError` is
  `batch_changed` or `batch_refused` and the run goes on; another error stops or is recorded; a lost
  writer lease always stops.
- **Recovery forecasts.** Planned duplicates and Full Auto previews forecast every batch against the
  recovery limits from one measurement (`recovery_forecast`, `recovery_need`); after a capacity
  refusal the execute attempts only the batches that still fit (`capacity_not_attempted`).
- **Bulk restore.** By `run_ids` (`duplicate_run_id`, `duplicate_batch_run_id`,
  `library_delete_run_id`) or `operation_ids` (`recovery_restore_whole_albums`); each removal is
  classified restorable, `already_restored`, `recycle_bin`, `folder_art` or refused; whole-folder
  batches, verified per removal; a carry is undone when all its copies are back; a paced Plex
  re-sync follows (`recovery_restore_plex_sync`).

</details>

<details>
<summary>Operation runs, lanes, Process To Approval and provider retries</summary>

- **Operation runs.** `operations.runs.submit` answers at once with a `run_id`; runs report per-item
  progress (Full Auto: each track's receipt as it finishes) and the operation's own result or error;
  synchronous calls are unchanged. Runs are durable (`operation_runs`, `operation_run_items`),
  written by one flusher thread in short transactions at most twice a second, retried while SQLite
  is busy and never from the operation's own threads; a run a stopped process left is `interrupted`;
  a finished run never changes; retention `operation_run_retention_days` (30). Cancel and pause stop
  Full Auto, `library.process`, `library.deep_research`, `library.identify` and `plex.sync.execute`
  between tracks and `duplicates.auto_deduplicate.execute` between groups; resume runs the items
  left (Full Auto and `plex.sync.execute` with a new preview's `confirmation_id`; `library.process`
  runs all its paths again, reusing finished work). The API server resumes runs paused by a drain, a
  restart or an outage; an MCP server resumes only runs an outage paused; a one-shot
  `automation call` never resumes runs.
- **Lanes.** `library.process`, `library.deep_research`, `library.identify`, `library.fingerprint`
  and `library.provider_retries.run_due` run beside a media write on disjoint files; the same file
  is refused with HTTP 409 `lane_conflict` or, as a run, queued; with `research_lane_concurrent` off
  the lanes take turns. Both lanes share the process-wide provider limiters and SQLite's 60 s busy
  timeout; `system.activity` reports `lanes`. An operation whose arguments name no files counts as
  every file.
- **Drain.** `system.drain` counts runs of both lanes like writes; `stop_runs`
  (`automation drain --stop-runs`) pauses every run at its next safe boundary (`paused`,
  `stop_reason` `drain`) for a resume after the restart.
- **Process To Approval.** The desktop's Process to Approval (n) snapshots the selected paths, or
  with nothing selected rescans and processes the configured scope; it runs audit, fingerprint,
  identification and research, conditional Deep Research and proposal-bound artwork discovery
  through one cancellable service, keeping normalized artwork results without preview downloads.
  Fingerprint and identify run in three-track rolling queues, conditional Deep Research and artwork
  in six-track queues, under process-wide limiters; restart checkpoints advance at contiguous batch
  boundaries and store the exact scope, stage and completed units, so a relaunch continues from that
  boundary; per-track elapsed and no-progress watchdogs apply. The Activity strip names the current
  file and provider stage with elapsed time and a moving-average ETA and offers Pause, Continue and
  Cancel (after the current file, asked first). `library.process` from automation accepts only exact
  path lists and waits through a shared provider cooldown within `provider_recovery_seconds` (300,
  0-1,800; `wait_for_provider_recovery: false` defers), one lane probing while the others park; a
  cancelled recovery wait still ends the batch.
- **Concurrent desktop work.** Review decisions, artwork research and verified Apply can run while
  Library processing continues; an exact path-aware guard protects only the track under active
  reading. One read-only Process To Approval batch may run beside one disjoint opt-in Full Auto
  batch (overlap refused before launch; shared cancellation stops both at safe track boundaries); up
  to eight more disjoint Process To Approval snapshots wait in an ordered in-memory queue
  (Active/Queued indicator). Identification may continue beside Review, artwork, duplicate, History
  and maintenance work; scan, fingerprint and integrity work that shares Library state stays
  conflict-gated.
- **Provider retries.**
  - `library.provider_retries.run_due` (optional `paths`) and Full Auto's preparation research a
    source whose current-run retry is due, under the batch's recovery budget, limits and breakers;
    a manual approval or Verified correct as is still closes research; plain `library.process` is
    unchanged.
  - A due retry forces research at most once: it is due again only while the new run holds no
    failed attempt of the job, or holds a failed one with a later back-off; it repeats the full
    Deep Research run.
  - Retry selection lists canonical provider names from retry jobs, queries open circuits only when
    one matches and scopes healthy providers with a positive `provider IN (...)` before the
    10,000-job limit; failure telemetry classifies circuit-breaker, network, HTTP, policy,
    cancellation and unknown causes, including legacy error text, without query or credential
    data.
  - Exact-path retry plans, remaining-work counts, Library back-off and Full Auto retry times use
    failed attempts of each row's current research run and fingerprint.
  - `library.provider_retries.preview_prune` / `.prune` retire queued jobs whose fingerprint is no
    longer current or whose sources completed newer research (status `superseded`, attempts kept,
    re-queued if needed; `superseded_job_count`); the global `run_due` drain skips settled paths.
  - Retryable catalog failures persist exponential next-attempt times from about 30 s to six hours.
- **Batch runner scripts.**
  - `scripts/run_various_artists_batch.py` takes an exact `--selection`, `--exclude-prefix`,
    `--max-chunks`, `--stop-after-chunk-file` and a fresh `--output-prefix` (reuse refused); fresh
    enumeration is capped at 10,000 paths (more only from an explicit selection); it reports a
    complete-batch ETA and separate processing, verification and end-to-end times.
  - Between primary chunks and after the last it runs one bounded due-retry wave (at most 32 due
    paths inside the confirmed scope) through one confirmed Full Auto pipeline from a private
    read-only plan, sweeping fairly; the pass is skipped while the shared provider circuit is
    open; a replay replaces the stale outcome instead of inflating counts.
  - JSONL is flushed at every terminal track event; results are saved as `-run-NNNN-result.json`
    and `-processing-result.json` (`verification_status: pending`) and fsynced before final Plex
    verification.
  - Result audits record retry attempts, replayed and repeated paths, maximum replays per path and
    deferred paths never reached; progress telemetry counts distinct inventory ids, failures,
    partial commits and changed fields, and unknown metrics stay null.
  - `scripts/analyze_batch_events.py` analyzes interrupted or resumed streams;
    `scripts/build_batch_resume_selection.py` builds exact resumes from each path's latest outcome
    across renames, refuses to overwrite an existing audit file, opens SQLite read-only and
    resolves a committed filename cycle (punctuation added then removed) to the current audited
    member, never to an unrelated or missing path; each resumed tranche uses a new prefix and an
    audited exact subset.
  - Historical selection keeps every risky collection proposal, classifies stale paths superseded
    by later commits and keeps manual decisions in the audit set.
- **Original-release artwork repair.** `scripts/run_original_release_artwork_repair.py` revisits
  exact inventory ids, rejects compilation-like or unstructured evidence and uses the normal
  backup-first artwork transaction and Plex sync.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Review and History](review-and-history.md) · Next: [The write path and recovery](the-write-path-and-recovery.md)
