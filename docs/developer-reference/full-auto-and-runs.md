# Full Auto, tranches, batches and operation runs

**[Developer reference](../developer-reference.md)** · Previous: [Review, reviewer decisions and History](review-and-history.md) · Next: [The write path](the-write-path.md)

Full Auto (`AutomationService` preview and execute) approves and writes only what its evidence gates
allow. Tranche jobs, tool-planned batches and operation runs make long passes resumable, observable
and safe to interrupt.

<details>
<summary><strong>Due provider retries in preparation</strong></summary>

- `LibraryProcessingService.process(..., retry_due_provider_work=True)` (Full Auto preparation and
  `run_due_provider_retries`) researches a source whose current-run provider retry is due
  (`_needs_due_retry_research`).
- Manual approvals and "Verified correct as is" stay closed (`_decision_closes_research`).
- For new proposals after manual Apply, `full_auto_reviewed_metadata` is shared by
  `settings.get` and `settings.update` on the CLI, HTTP API and MCP. The v118 profile,
  plan and confirmation include the choice. `protect` retains manual authority. `suggest`
  reports changed fields under `hold.classification.suggestion` in the plan and
  `recovery_classification.suggestion` in the result. `automatic` allows a new proposal
  through the existing checks only after an unlocked, committed acceptance. The indexed
  lookup uses the exact decision ID. Missing choices, a standing intent, personal values
  or a possible Undo keep the song out of automatic updates.
  With Protect or Suggest only, plan and execution also check committed Undos before
  preparation. They trace tag writes through their decisions to the inventory record,
  including automatic updates and other tag tools, and check cover and rename journals.
  Only a later personal Review approval clears this hold.
- Full Auto reports word a passed retry time as due now (`service._provider_retry_eligibility`).

</details>

<details>
<summary><strong>Filename-against-tags gates</strong></summary>

The evidence path's filename-against-tags gates are one module function:
`service._full_auto_filename_tags_decline(path, tag_title=, tag_artist=, candidate=,
duration_kind=, credits_another_act=)`, returning the decline (reason, message) or None.

- The evidence path passes the Review row's `duration_kind` and
  `self._full_auto_credits_another_act` (the provider alias graph); an external estimate of Full
  Auto's tier can call it without either.
- It first runs the filename rules (`_full_auto_filename_tags_conflict`), then declines
  `tags_title_names_another_song` (see below).
- `proposal_quality` tests:
  - `filename_tags_name_different_songs`: an explicit "Artist - Title" filename agrees with the
    proposal but the tags' title names another song: lenient similarity below
    `FILENAME_TAG_TITLE_CONFLICT_THRESHOLD` (0.60), or `titles_name_different_songs`, or, with an
    edit/extended/medley duration anomaly, a title below 0.90 that does not nest.
  - `filename_names_another_act_than_tags` / `tags_name_another_act`: decline reason
    `filename_names_another_act_than_tags`. `tags_name_another_act` does not read `tag_title`: a
    bracketed credit of the proposed act exempts nothing when the artist tag names a real act.
  - `tag_artist_names_no_act`: the shared no-act test (a blank tag, generic tags such as "Various
    Artists" or "Unknown Artist", a tag wholly in brackets, a tag without Latin letters, or an
    upload/download source label), used by `filename_names_another_act_than_tags` and so by
    `_full_auto_filename_tags_decline` and the Review tier estimate.
  - `filename_title_names_another_song` (title-only filenames) keeps the 0.60 similarity test,
    because the word rule would hold cut-short filenames.
  - `title_is_the_others_subtitle` feeds both filename-song rules.
- `tags_title_names_another_song`: declined when
  `proposal_quality.title_words_differ(tag_title, candidate.title)` holds (word lists after
  `_title_content_forms`: labels, featured credits, part designations and brackets handled, with
  `_TITLE_WORD_EQUIVALENTS` and number words; one side's extra content word is enough), unless
  `_candidate_fingerprint_confirms`.
- An external estimate of Full Auto's tier should treat every reason
  `_full_auto_filename_tags_decline` returns as not strong; Full Auto itself demotes only the
  reasons that start with `filename`.

</details>

<details>
<summary><strong>Identity-route credit renames</strong></summary>

The evidence path's identity route sets `artist_is_safe` False when
`_full_auto_identity_credit_rename_unproven(current_artist, candidate, current_album=,
current_album_artist=, credits_another_act=)` holds: `credit_renames_act` (primary acts compared
after case, punctuation, diacritics, "&"/"+"/"and" and a leading "The") for the same act
(`credits_name_same_act_or_restyle`, or the alias graph) that neither the album artist tag nor a
proposal of the file's own album carries.

An external estimate of Full Auto's tier should, on the identity route, treat the artist as
locked, not written, when `_full_auto_identity_credit_rename_unproven(record.artist, candidate,
current_album=record.album, current_album_artist=record.album_artist)` holds.

</details>

<details>
<summary><strong>Files much longer than the recording</strong></summary>

- `service._full_auto_file_much_longer_than_recording(item, candidate)` compares the Review row of
  that candidate (`duration_local_seconds` against `duration_expected_seconds`) and never holds
  with `_candidate_fingerprint_confirms`.
- It is a release hold `file_much_longer_than_recording` in the evidence path (after the sequel
  hold; not catalog-overridable), sends such a row past the fast path to the evidence path, and
  makes the replay of an automatic approval keep the release (`proof = None`, like the sequel
  rule).
- An external estimate of Full Auto's tier should treat a row for which
  `_full_auto_file_much_longer_than_recording(queue, candidate)` holds as not strong; its route is
  the identity route (release kept; at most title, artist and composer written), or a hold when
  nothing on that route would be written.

</details>

<details>
<summary><strong>Written-twin selection</strong></summary>

- `_full_auto_review_selection` sends a `written-twin` Review row to
  `_full_auto_written_twin_selection`: protections, a fresh `find_written_twin` that must still
  match the candidate, the research-policy check, `_written_twin_checks` (reason
  `written_twin_version_changed`, details `version_changes`, before `written_twin_values_doubtful`
  for a non-manual twin with doubts), then `approve(..., decision_origin="full_auto")`.
- It leaves the twin in `_full_auto_written_twins()` for `execute_full_auto`: item route
  `written_twin`, the twin cover as the reviewed artwork choice, result `written_twin_count`.
- A hold whose reason starts with `written_twin_` skips `_full_auto_verify_as_is` and
  `_full_auto_settle_hold`.
- `_full_auto_decline(..., details=)` carries facts into the item's `recovery_classification`.
- An external estimate of Full Auto's tier should treat a row whose provider is `written-twin` as
  strong (route `written_twin`, every carried field written, the twin's cover) unless
  `find_written_twin` no longer returns a twin the candidate follows (`candidate_follows_twin`),
  the copy's latest decision blocks it (`decision_blocks_written_twin`), or the twin's
  `decision_origin` is `full_auto` and `research_policy_matches` fails for the current settings;
  none of the other gates applies to it. A row held for value doubts is held.

</details>

<details>
<summary><strong>Source-version guard</strong></summary>

Before an automatic Album/title replacement, the source Album, Title and parsed filename are
checked for a different version of the song.

- Alternate takes, single/radio edits, mixes and explicit performance/version qualifiers in either
  the current tags or an explicit artist-title filename are protected. Bare song-title words and
  year/remaster suffixes are not proof of a different performance.
- A narrowly delimited `Naked` qualifier (after an ellipsis, in parentheses or brackets, or after a
  spaced dash), including one followed by a remaster label, is a version: `Let It Be... Naked` is
  not `Let It Be`. A plain `Naked` album title is not treated as a mix.
- Source Redux/re-recording markers require exact-version review.
- The patterns live in `proposal_quality` (`album_names_source_version`,
  `title_qualifier_names_source_version`); `_full_auto_source_version_conflict` uses them and
  reports the actionable version-conflict outcome.
- Saved automatic approvals, including refreshed album locks, recheck the guard; manual approvals
  keep explicit authority.
- Limits: exact local mix identification, general disambiguation retention and original tracklist
  proof are not implemented; the guard cannot recover source tags already overwritten.

</details>

<details>
<summary><strong>Original-recording membership and chronology holds</strong></summary>

- An automatic MusicBrainz-derived candidate whose matched edition is more than one calendar year
  later than the original group date yields `manual_release_review` with reason
  `original_recording_membership_unproven` (an album group's first year is not exact recording
  membership on its original tracklist). Both canonical approval selection and effective saved
  automatic decisions are checked, including an unchanged Album, before artwork/metadata/Plex
  publication. Explicit manual approval bypasses this automatic-only hold. No provider request is
  added.
- The hold deliberately also catches potentially legitimate remasters without direct membership
  proof; missing chronology and nearby editions keep their existing checks. Releasing those holds
  safely needs recording disambiguation and original-tracklist verification.
- Saved automatic Album changes return `original_album_postdates_source_context` Review holds when
  the album is more than one year later than the known source context. Unknown dates stay unknown,
  never inferred proof.

</details>

<details>
<summary><strong>Saved automatic approvals</strong></summary>

Full Auto reconstructs the uncertain-release boundary of saved automatic approvals from current
canonical evidence on every replay or restart; persisted locked values alone are not release
authority. Existing manual decisions and the automatic canonical-lock refresh are kept. The same
bound follows identity-only commits into Plex (see "Identity-only Plex scopes"). This prevents
stale publication; it does not prove more original-album assignments.

</details>

<details>
<summary><strong>Known limits of automatic release decisions</strong></summary>

- Complete original-tracklist verification is not implemented; no release rule proves that a
  recording is on the original tracklist.
- Optional-field stability (date/genre churn between runs) is not implemented.
- Grouped automatic artwork is not implemented; Full Auto artwork is single-source scoped.
- Exact local mix identification and general retention of recording/version disambiguation are not
  implemented.
- No rule retroactively repairs media written earlier (for example old track positions or
  overwritten source tags); historical media is never undone by a guard.

</details>

<details>
<summary><strong>Catalog-number album titles</strong></summary>

An NFKC-normalized bare 12-14-digit title with a valid GS1 check digit
(`release_policy.title_is_catalog_identifier`; check digits weight payload digits 3/1 from the
right, modulo ten) requires manual release review, including saved automatic projections and
unchanged albums, before media/artwork/Plex release publication.

- The shape is suspicious, not proof that the title is illegitimate; short numeric names and
  date-like eight-digit names stay outside the guard.
- Current proposal rechecks and candidate-bound sibling artwork share the rule.
- Explicit manual approvals keep their authority; no automatic correction is guessed for media
  already affected.
- The Artist-only repair lane keeps its independently source-verified field authority.

</details>

<details>
<summary><strong>Unchanged named albums with independent studio proof</strong></summary>

Independent studio-album proof confirms an unchanged named Album when its Album Artist also exactly
agrees with the candidate artist under shared metadata normalization. Without this branch a
two-catalog proposal that already matches the media sets `release_preserved` and suppresses the
post-research Plex repair of a true media no-op.

- Required: dated catalog evidence, recording confidence 0.98, release confidence 0.50, exact
  provider track/collection namespaces and current independent-proof markers.
- Different named releases/editions and conflicting release artists are not admitted.
- The shared caller checks source-version and manual decisions.
- Verified media no-ops reach the Plex lane; unchanged but unproven media do not, and neither
  writes tags, artwork or filenames.

</details>

<details>
<summary><strong>Retry routing for membership holds</strong></summary>

Only when the bound retry query (see "Retry state bound to the current run") finds a failed,
retryable MusicBrainz or original-album-catalog attempt with a durable retry time does the web-only
membership guard emit `provider_retry_queued`, which the exact-scope batch runner drains between
chunks under its limits.

- No speculative release write, immediate extra request, global retry drain or bypass of manual
  Review.
- Protected: completed research, unrelated AcoustID jobs, stale runs, recovered/terminal jobs,
  missing schedules, barcodes, bootlegs and actual later-edition membership.
- Classification adds candidate/run/retry-time evidence to returned items and deferred events.
- Original-album proof is not relaxed, so the marker and provider cache keys are unaffected.

</details>

<details>
<summary><strong>Release-position review</strong></summary>

`_full_auto_release_position_review` is a non-mutating reporting helper: after a committed Full
Auto Album change, retained track/disc numbering is reported as unverified, because the candidate
and Review models contain no release-bound position proposals.

- Events, result counts with exact target paths, batch aggregation and the desktop Attention state
  share the additive contract documented in `docs/automation.md`.
- Applied counts and all write/manual protections are unaffected; a failure before commit never
  creates a position-review success record.
- The count is kept in workflow history; detailed per-execution artifacts must be kept separately.
  The review is not persisted as a Review task across restarts.

</details>

<details>
<summary><strong>Cohort waves</strong></summary>

A cohort below 24 eligible tracks runs in one wave; a larger cohort uses half its size rounded up,
with a floor of 12 and a maximum of 48. Small cohorts consume only their exact members. One
producer and serialized decisions/writes remain; there is no extra database writer.

</details>

<details>
<summary><strong>Batch runner checkpoints and ETA</strong></summary>

- The batch runner saves immutable returned-run checkpoints and a pending-verification processing
  checkpoint before its final external comparison, so a failure there (for example a Plex HTTP 503)
  does not lose the run's reports. Never rerun committed media to recreate missing reports.
- Checkpoints do not provide mid-transaction replay or full verification resume; transaction
  journals remain the authority.
- Shared ETA calibration withholds unsampled work, uses observed write costs for an unknown mix and
  publishes its confidence and exclusions.
- Runner-only files are not capabilities.

</details>

<details>
<summary><strong>Committed filename-change counter</strong></summary>

`application/batch_progress_metrics.py` `BatchProgressMetrics` uses case-insensitive Windows keys
for Inventory identity but case-preserving normalized strings for committed source/target
comparisons, so a case-only rename counts as a filename change. Tests cover basename/extension
casing, unchanged paths, slash normalization, missing commit evidence and repeat/retry
deduplication.

</details>

<details>
<summary><strong>Source-health outcomes</strong></summary>

- `_full_auto_source_health_outcome` reports classification `damaged_source` with
  `damage_summary` for a damaged source; the classification is reporting only and does not change
  which sources the gate stops.
- For a stale row it returns `_stale_source_health_outcome` (see "Stale inventory rows").

</details>

<details>
<summary><strong>Companion paths and cue sheets</strong></summary>

Each Full Auto plan, confirmation and execution has its own `album_names_plan`.
Within that phase, `full_auto_selection` lets the tag writer and the filename-only
step share the album's folder choice. A waiting approval can supply release labels
even when no tags change. Standalone Rename continues to use applied evidence.

Only folder patterns with a year, edition or release type use the following rules.
Other patterns keep per-song paths, even when another song is unresolved or the
current folder ends in a year. Group the selected songs by album and album artist
before choosing a destination.
Only researched values for the parts in the naming pattern count, including
approved choices. A carried identification votes with the projected date and
the release labels of its last committed Apply that has not been undone.
Missing values abstain. A strict majority can proceed while contradictory
songs wait for Review. A tie holds the disputed songs and leaves each
unresolved song’s outcome intact. Use the same decision for the dry run, the
confirmed destinations and execution, independent of song order.

Before a path-only move, compare the destination’s release labels with the
tags of a song that has no research of its own. Its year can confirm a folder
year. Edition and release type need research. On a mismatch, keep the original
path and explain it in the song’s warnings in both the plan and the result.

Only an unresolved neighbor in a matching album folder can hold other songs
there. Intake folders and unrelated names do not qualify. For an album already in
several places, permit consolidation into the majority folder or the one common
target, never a further split. A settled album has its own folder recognized by
the naming pattern outside `intake_folders`. It keeps that folder when only the
year, edition or release type differs, even on a tag write. A new album title or
album artist can still move the album together.
The [folder notices](../automation/full-auto.md#running-a-full-auto-batch)
in `album_years` explain these choices. The desktop shows the server’s message
in the path confirmation and Activity, including in draft languages.

`_full_auto_companion_previews` binds moves from current tags and saved approvals.
For a saved proposal with companions, `planned_companion_move` rehearses Full Auto's
decision in a rolled-back transaction. Only the expected destination and companion
identities enter the confirmation. The run needs its own current approval.
For a companion with no saved research, `pending_album_folders` records the
provisional name. When only the year or release labels change during research,
the album keeps its confirmed folder and `album_years` names the next Rename
destination. This hint gives no permission to move a companion.
Full Auto supplies a mapping of confirmed plans, even when empty. If lyrics or pictures
need a new destination, `CompanionReviewRequired` carries the proposed paths back to the
caller. The next preview still verifies the sources, destinations and shared ownership.
See [the confirmation flow](../automation/full-auto.md#running-a-full-auto-batch).

`FullAutoFolders` collects one expected destination per song. The dry run and
confirmation check shared images with `plan_shared_album_companions`. An occupied
cover role holds a departing album and dependent arrivals. A single independent
arrival can still write its tags in place with a path warning. The confirmation
withdraws the conflicting move. Preserve the original outcomes for verification
and unresolved songs.

With `intake_full_auto`, only a complete intake album moving to one destination
can carry its cover. The confirmed `intake_album` entry binds the image and the
exact earlier departures. The metadata and filename transactions verify those
departures, current intake policy, source identities and destination again.
Ordinary Apply and Rename keep their intake protections. For mixed intake folders
the plan shows the last song staying with the shared image.

`folder_image_holds` links dependent
arrivals, while `handover_order` places departures before arrivals when the move
is possible. The confirmation binds any changed order and holds. Execution
uses the normal per-song preflight and companion checks. A folder whose image
has no proven owner may get a `folder_image_notes` warning without a hold.

`application/cue_sheets.py` checks immediate `.cue` neighbours for possible path changes.
`CueSheetPlan` reads each regular sheet up to 1 MiB once per plan. It accepts UTF-8,
UTF-16 with a byte order mark and Windows-1252. It compares only the last name in a
`FILE` line, ignoring case. An unreadable or ambiguous sheet holds the folder's paths.
Names, file identities, sizes and timestamps are checked again before a move. Changes
trigger another read. An in-place edit preserving all these attributes can escape detection.
A hold from the confirmed preview remains in force even if the sheet disappears.

</details>

<details>
<summary><strong>Predicted write refusals</strong></summary>

Full Auto predicts the writer's refusals before it writes: `_full_auto_planned_write_refusal` runs
after Full Auto's naming check (it includes the path limits); `preview_full_auto` reports
`write_refusals`, which `_full_auto_write_refusal_outcomes` turns into outcomes
(`_FullAutoExpectedOutcome.write_refusal`). The desktop `full_auto_panel` labels them
`write_refused`. The checks themselves are in "Write readiness" under [The write
path](the-write-path.md).

</details>

<details>
<summary><strong>Reviewer images as cover choices</strong></summary>

`_normalized_full_auto_artwork_choices` delegates `{"image_path"}` / `{"image_url"}` choices to
`_normalized_reviewer_image_choice` (a file is read and its SHA-256 bound as `image_sha256`). The
write stage recognizes them with `_is_reviewer_image_choice`, builds
`_full_auto_reviewer_image(choice)`, re-reads the file before `cover_chosen`, passes `reviewer=`
to `_preview_artwork_embed`, and maps a `ReviewerArtworkError` to `reviewed_choice_unavailable`
without deferring the album. `_full_auto_artwork_provider_allowed` admits `reviewer_file` only
when reviewed. `_require_reviewer_artwork_unchanged(plan)` also runs inside
`_execute_full_auto_single_rewrite`'s pre-intent block.

</details>

<details>
<summary><strong>Reviewed covers on a kept album</strong></summary>

In `_execute_full_auto_in_scope`, `should_embed_artwork` also runs for `reviewed_cover_choice`
(`_full_auto_reviewed_cover_choice`: an `artwork_choices` entry that is not `keep_current`), so a
reviewed cover is embedded on a kept album that already has a cover; `release_preserved` still
keeps it. An explicit per-file choice always wins, so there is no setting (see
business-logic.md).

- Per item: `reviewed_cover_failure` (set where the cover step fails: `provider_refused`,
  `cover_chosen`, `_ReviewedArtworkMismatch` raised by `_verify_reviewed_artwork`,
  `ReviewerArtworkError`), `reviewed_cover_step_reached`, `replaces_kept_album_cover`.
- After the item's last write (beside `_flag_full_auto_stale_cover`): either
  `artwork_choice_replaced_current`, or `_flag_full_auto_artwork_choice_not_applied` (reason table
  `_ARTWORK_CHOICE_NOT_APPLIED_REASONS`, `_artwork_choice_label`) and the
  `artwork_choice_not_applied` event.
- Result fields: `artwork_choice_not_applied_count` / `artwork_choice_not_applied_paths`,
  `artwork_choice_replaced_current_count`; also in `batch_completed` and the activity message.
- Trusted-local fast path: `reviewed_cover_keys` keeps tracks with a reviewed cover out of
  `trusted_local_metadata`, because the fast path writes no cover.
- Labels: `proposed.artwork.label` / `artwork_selected.reason` are "Reviewed cover" or "Written
  twin's cover".
- Interfaces: the capability text of `library.full_auto.preview` / `.execute`, the MCP tool
  docstrings, `FullAutoRequest` and the HTTP execute route; desktop
  `FullAutoDecisionPanel.set_finished` counts `artwork_choice_not_applied_count`.
- Tests: `tests/unit/automation/test_v0764_reviewed_cover_kept_album.py` (fake discovery service
  `_Artwork`, a fake image transport for reviewer URLs, synthetic UAT sandbox),
  `tests/ui/test_v0764_full_auto_choice_summary.py`.

</details>

<details>
<summary><strong>Cover choices already embedded</strong></summary>

After the Full Auto embed preview, when `_current_front_cover_sha256(source)` equals the plan's
`payload_sha256`, the plan is discarded (`_discard_confirmed_artwork_plan`) and
`_ArtworkChoiceAlreadyEmbedded` is raised (`artwork_choice_already_embedded`). The
artwork-choice-not-applied report and `_flag_full_auto_stale_cover` treat it as applied.

Full Auto passes `explicit_choice=` to `_build_artwork_plan` for an `artwork_choices` entry (see
"Explicit choices and the Apple collection" under [Artwork](artwork.md)).

</details>

<details>
<summary><strong>Deferred album changes</strong></summary>

When Full Auto defers an album change, the deferral branch keeps the approved proposal
(`approved_values`), computes `_full_auto_values_not_written` against the deferred proposal (whose
album artist follows `_approved_album_artist` with the album lock) and calls
`_flag_full_auto_album_deferred` (fields `album_deferred`, `album_deferred_reason`,
`album_deferred_scope`, `album_deferred_fields`, `album_deferred_message`) and the
`album_change_deferred` event; `proposed["not_written"]` lists what was not written.

- A manual approval's `_FullAutoExpectedOutcome` (`album_cover_unavailable`) carries `not_written`
  in its classification; the outer handler flags it (scope `track`) and keeps it out of
  `_full_auto_verify_as_is` / `_full_auto_settle_hold` (`kept_for_review`, as written-twin holds
  are).
- Result fields: `album_change_deferred_count` / `album_change_deferred_paths`; also in
  `batch_completed`, `track_completed`, the activity message and `FullAutoDecisionPanel` ("Album
  Deferred").
- Tests: `tests/unit/automation/test_v0765_reviewed_cover_repair.py`,
  `tests/ui/test_v0765_full_auto_deferred_album.py`.

</details>

<details>
<summary><strong>Reviewed covers on held tracks</strong></summary>

`_full_auto_embed_reviewed_cover_on_hold` runs in the `_FullAutoExpectedOutcome` handler before
`_full_auto_verify_as_is` / `_full_auto_settle_hold`, because their keep decision rejects the
candidates and the artwork plan needs a current one. It:

1. resolves the choice as the cover step does (`_resolve_reviewed_artwork`, reviewer images);
2. checks `_full_auto_hold_cover_exclusion` and the file (inventory size and mtime,
   `_full_auto_source_health_outcome`);
3. runs `_preview_artwork_embed(scope_paths=(source,), explicit_choice=True)` and
   `execute_artwork_embed(scope="exact", synchronize_plex=False)`.

After the handlers the item is flagged (`artwork_embedded_on_hold`), counted, added to
`plex_stable_paths` with the `{"artwork"}` field scope (`release_preserved_scopes`) and added to
the poster re-check. `effective_reviewed_cover_on_hold` comes from the preview's settings (bound
only with `artwork_choices`); the setting is `full_auto_reviewed_cover_on_held_tracks` (desktop
row `full_auto_reviewed_cover_on_hold_setting`, Library tab). The not-applied reason for an
excluded hold is `track_held_excluded` (`_HOLD_COVER_EXCLUSIONS`).

Tests: `tests/unit/automation/test_v0765_held_track_covers.py`,
`tests/ui/test_v0765_held_track_covers_ui.py`.

</details>

<details>
<summary><strong>Phase timing</strong></summary>

`application/phase_timing.py`: `PhaseTiming` (exclusive per-thread phases, counters, `blocking`),
`timing_scope`, `run_scope`, `phase`, `enter` / `leave`, `timed`, `bound`.

- Hooks: `recovery_capacity.assess_recovery_capacity` (`_timed_check`, `recovery_walks`), the
  `apply` of the metadata and artwork executors, `artwork_service._fetch_image`, statement timing
  in `db/engine`, and Full Auto's phases (`preview`, `decision`, `plex_inline` / `plex_tail`, and
  `lane_wait` through `_permitted`).
- Reports: `service._attach_phase_timing` adds the timing to a result;
  `batched_operations.batch_timing_document` / `run_timing_document` summarize batches and runs;
  `tranche_operations._Context.note_timing`, `_merge_step_timing` and `receipt_timing` carry it
  into tranche steps and receipts; operation runs (`runs`) report `progress.blocking_phase`.
- Tests: `tests/unit/application/test_v0794_phase_timing.py`.

</details>

<details>
<summary><strong>Tranche pilot gates and self-pauses</strong></summary>

`tranche_operations.gate_problem_class(item)` classifies an item's problem; `_step_gate` reports
`counts` and `problem_classes`; `DEFAULT_GATE_COUNTS` is `"write_failures"`.

- `tranche_gate_counts`: what the pilot gate counts toward `tranche_gate_max_failures`.
  `write_failures` (default) counts only a write that failed or reads back wrong; a reviewed cover
  a retry can still fix with the tags verified, an album change deferred for its cover, a file
  changed since the review and skipped, and storage or Plex outages are listed apart.
  `all_problems` counts every problem.
- `tranche_pilot_auto_continue`: `never` (default) always pauses for a visual check
  (`pilot_review`); `when_clean`, with `stop_after_pilot`, goes on to the rest after a passing
  gate without any attention item.
- Both are bound into a job when it is created, only when not the default.
- `runs.self_paused(result)` names a run's self-pause reason (`gate_failed`, `pilot_review`,
  `plex_unreachable`); `resume` refuses a `gate_failed` run without `continue_after_gate`.

</details>

<details>
<summary><strong>Plex outages and post-write audits in tranches</strong></summary>

`tranche_operations.plex_outage(error)` recognizes a Plex outage; `_plex_check_and_resync` and
`_pause_for_plex` handle it; `service.plex_answers` is the probe and runs report `plex_probe`.

- `tranche_plex_outage`: `pause_and_resume` (default) pauses the job at the plex step (stop reason
  `plex_unreachable`, items kept) and the server resumes it once Plex answers; `fail` fails the
  step.
- `_post_write_audits` runs after the plex step over what the tranche wrote (spelling splits,
  contradicting approved copies, placeholder dates) and reports them in its receipt.
  `tranche_post_write_audits`: `report` (default; the audits never write) or `off`.

</details>

<details>
<summary><strong>The retry round</strong></summary>

`tranche_operations._retry_round`, `_retryable` and `_RETRY_OUTCOMES` (`not_planned`,
`batch_preview_failed`, `batch_changed`). `tranche_retry_round`: `once` (default) makes the
finish step plan its rows that failed or were refused for a transient reason once more, after a
storage and Plex re-check, taking in again the standing refusals an outage explains; `off` leaves
them for a retry tranche.

</details>

<details>
<summary><strong>Overlapped Plex tails</strong></summary>

`service._WRITES_DONE_HOOK` (a `ContextVar`) is called after the write loop with a snapshot of
the batch's folders. `batched_operations._run_overlapped` and `_OverlappedBatch` (two worker
threads, a tail slot lock, results in order) let the next batch of a planned run write while the
earlier batch's Plex work (the renamed lane, the regroup settle, the delayed re-checks, the
playlist carry) finishes on a worker. `full_auto_plex_tail`: `overlap_next_batch` (default; only
when the two batches share no folder) or `blocking` (each batch finishes its Plex work before the
next starts).

</details>

<details>
<summary><strong>Preview identity reuse</strong></summary>

`service._full_auto_preview_identity`, `_rehearsed_write_refusal(source, reuse=)`,
`written_twin.remembered_source_sha256(path, size_bytes=, modified_time_ns=)` and
`metadata_mutation.checked_source_status`. `full_auto_preview_identity_reuse`: `size_mtime_memo`
(default) lets the confirmation preview of a batch take each file's SHA-256 and its tag-write
rehearsal from the plan's preview when the file's size and modification time are unchanged;
`rehash` reads and rehearses every file again. The transaction still verifies the file's hash
before it promotes a write.

</details>

<details>
<summary><strong>Batch settings and shared caches</strong></summary>

- `service._batch_settings` is a context manager that reads the saved settings once for a Full
  Auto batch; the confirmation binds the settings that matter, so a batch never sees a change in
  its middle.
- `application/single_flight.SingleFlightCache` backs both spelling caches (the Library's credit
  and album spellings): a fresh value returns at once; the first read is done by one caller while
  the others wait; an expired or invalidated value is returned while one background refresh reads
  the new one (at most every `minimum_refresh_seconds`); `invalidate` marks the value stale after a
  write changes what it counts; a failed refresh keeps the old value.
- `album_spelling.release_group_memo` memoizes the album spelling by release group within a scope.
- The Plex path identities are persisted coalesced (`flush_plex_path_identity_cache`).
- The batch refusal memory is a table (see "Per-track scan indexes and the refusal memory" under
  [Database, migrations and retention](database.md)).

Tests: `tests/unit/automation/test_v0794_*.py`.

</details>

<details>
<summary><strong>The reviewer-decision gate</strong></summary>

- `full_auto_gate` is called by `_full_auto_reviewer_gate` first in `_full_auto_review_selection`;
  the item loop attaches `_full_auto_reviewer_items`. Stale routes and pending attention are
  described under [Review, reviewer decisions and History](review-and-history.md).
- `cover_choices` are merged into `preview_full_auto`'s `artwork_choices` before normalization, so
  the confirmation binds them.
- An automatic approval of a rejected release raises `_FullAutoExpectedOutcome` in `approve`
  (`_full_auto_refuse_rejected_release`) and `ValueError` in the repository
  (`REJECTED_RELEASE_MESSAGE`).

</details>

<details>
<summary><strong>Store graphics and the whole-track hold</strong></summary>

- Setting `full_auto_store_graphic_cover`: `keep_current` (default; the file's current cover is
  kept, a file without one gets the graphic), `never_embed`, `embed`, `hold` (the whole track is
  held for a reviewer's cover with nothing written) and `hold_cover` (the tags are written and
  only the cover is held). A saved document or profile that stores `hold` means the whole-track
  hold. A reviewed cover (`artwork_choices`, a cover decision) and a reviewer's cover-only write
  count as the reviewer's.
- In `_execute_full_auto_in_scope`'s artwork block a recommended candidate with
  `non_original == "store_graphic"` goes through `_store_graphic_action` (`STORE_GRAPHIC_ACTIONS`)
  and `_ArtworkStoreGraphicNotEmbedded`; `effective_store_graphic_cover` is bound by the preview
  only when it is not `keep_current`. Result `store_graphic_cover_counts`.
- The gate (`automation/service.py`): `_StoreGraphicGate` and the `ContextVar`
  `_FULL_AUTO_STORE_GRAPHIC_GATE`. `_execute_full_auto_in_scope` arms one per track (set right
  before the item's `try`, reset in its `finally`) when `effective_store_graphic_cover == "hold"`
  and the path has no `artwork_choices` entry (a cover decision is one).
  - `approve(..., decision_origin="full_auto")` calls `_full_auto_store_graphic_gate` after
    `_full_auto_refuse_rejected_release`, so every automatic approval (the pass's own at the cover
    route and the selection's proof/refresh routes) is consulted before it is recorded.
  - The gate decides once (`decided`): `lock_album` (identity-only), a written twin, or a kept
    album with a cover returns at once; otherwise it computes the approval's values
    (`_approval_values`, the helper `approve` uses too), runs the discovery (remembered first) and
    keeps it (`discovery`, or `discovery_error`).
  - A store graphic, unless `_current_cover_is_reviewers`, raises
    `_FullAutoExpectedOutcome(STORE_GRAPHIC_HOLD_OUTCOME)` (`"store_graphic_cover_held"`) with
    `approval` `not_made` (`kept` when the row was already approved) and `not_written`, and stores
    the would-be `current`/`proposed` values in `held_values` for the item.
- The cover step reuses `store_graphic_gate.discovery_for(candidate_id)` (re-raising a stored
  failure) and otherwise discovers as usual. `_store_graphic_action(choice, has_current_cover=,
  current_cover_reviewed=)` returns, besides the plain actions, `kept_reviewed` and `cover_held`;
  `held` at the cover step (an approval that predates the pass, or a reviewer's) raises the same
  outcome with `approval` `kept`.
- The expected-outcome handler adds the reason to `kept_for_review`, fills `current`/`proposed`
  from the gate, sets `proposed.not_written`, `artwork_store_graphic` `held`,
  `store_graphic_hold_approval`, the artwork retry list and emits `artwork_store_graphic`
  (`store_graphic_hold_message` for the desktop queue). Result `store_graphic_cover_held_count` /
  `store_graphic_cover_held_paths`, `batch_completed`, the activity message.
- The stale-cover flag: the `_ArtworkStoreGraphicNotEmbedded` handler sets `stale_cover_reason =
  f"store_graphic_{action}"`; `_flag_full_auto_stale_cover(store_graphic_album_change=)` always
  skips `kept_reviewed` (and `held`), and skips `kept_current` / `cover_held` only under `report`
  (`_STALE_COVER_REASON_TEXT` words the warning). Setting `full_auto_store_graphic_album_change`:
  `flag` (default; a written album change whose file keeps its previous album's cover because of
  the store-graphic setting is flagged `artwork_stale`, attention, the artwork retry list, as every
  other route that keeps an old cover is) or `report` (only the store-graphic warning).
- Desktop: `ui/logic_settings.StoreGraphicSettingsGroup` (`album_change` combo,
  `STORE_GRAPHIC_ALBUM_CHANGE_ROW`, `V0772B_SETTING_DETAILS` for its tooltip),
  `ui/full_auto_panel.py` (`_STORE_GRAPHIC_WORDS`, Cover Held, the summary), `SettingDetails` in
  `ui/setting_details/artwork.py`, `_ref` rows and bullets in `ui/documentation_business_logic.py`.
- Tests: `tests/unit/automation/test_v0772b_store_graphic_hold.py` (UAT sandbox; Full Auto's own
  approval through a selection stand-in, both routes),
  `tests/ui/test_v0772b_store_graphic_settings.py`,
  `tests/unit/automation/test_v0771_logic_settings.py` (store graphics; two of its tests pin
  `report` and `hold_cover`).

</details>

<details>
<summary><strong>Settling held tracks</strong></summary>

- `_full_auto_local_grouping_paths` reads `full_auto_album_folder_min_tracks` (default 3, 2-20);
  `_full_auto_settle_hold` reads `full_auto_keep_live_remix_sources` (default on). Desktop
  `ui/logic_settings.FullAutoSettleSettingsGroup`.

</details>

<details>
<summary><strong>Operation runs</strong></summary>

- `automation/runs.py`: `OperationRunManager` on `AutomationService.operation_runs`. In the API and
  MCP servers `serve()` starts the background threads, the flusher and retention; elsewhere a run
  executes in front.
- `RUN_SPECS` names, per operation, the hook kind its handler takes (passed through
  `AutomationService.invoke(..., controls=)` and `_run_hooks`: `full_auto`, `process`,
  `research`, `plex_sync`, `progress`, also `items` and `tranche`), the item list, whether it
  stops between items and what a resume runs (`all`, `remaining`, `all_new_confirmation`).
  `items="batches"` flattens the batches' paths, and a resume keeps the batches.
- `_RunState` is the in-memory, authoritative state; the flusher writes dirty progress and items
  (a `write_lock` per run, so writes never cross); `_finish` stores the end before the activity
  ends.
- `identify(progress=, is_cancelled=)`: deep research lanes skip the tracks not started.
- Persistence: tables `operation_runs` and `operation_run_items` (migration `0067_operation_runs`,
  guard triggers); `db/operation_run_repository.py` (`TRANSITIONS`, `retry_when_busy`,
  `mark_interrupted`, `prune_finished`). Startup recovery (`cli._run_startup_recovery`) marks
  the queued and running runs of other processes interrupted.
- Continue and Cancel claim an interrupted run with a single conditional insert. A matching
  operation and `resumed_from` ID identify a prior claim even if the system clock went back.
  The overnight measurement schedule recovers a missed start by insertion order within its
  own operation and schedule. The submission time still determines which window it belongs to.
- Interfaces: `operations.runs.*` (group `operations`); `interface_map.ROUTE_OPERATIONS` (five
  routes); `GET /v1/operations/runs[/{run_id}]`; MCP `operations_runs_get` /
  `operations_runs_list`; `system.drain` `stop_runs`; CLI `automation runs`
  (`automation/runs_client.py`, a `DrainClient` subclass) and `automation drain --stop-runs`.
  `runs_client.progress_line` (`automation runs wait`) adds the position and the phase for a run
  without items.
- Run specs of the mechanisms below:
  - `library.full_auto.plan` (hooks `items`, stops between items, resumes `all`);
  - `library.tranche.execute` (hooks `tranche`, `items=None`, stops between items, resumes `all`);
  - `plex.check`, `plex.check.resync.preview`, `plex.check.resync.execute` (hooks `plex_sync`);
  - `library.duplicates.remove.batches.preview` / `.execute`,
    `library.full_auto.batches.preview` / `.execute`, `library.recovery.restore.execute`,
    `library.recovery.restore.undo.execute`;
  - `library.changed_files.undo.execute` (hooks `items`, resumes `all` with the same confirmation);
  - `library.ai_research_report.run`, `library.cover_reading.run` (0.8.37 part AI; hooks
    `items`, `items=None`, stop between tracks, resume `all`: answered tracks are skipped);
  - `library.fingerprint.missing`, `library.coverage.audit` (hooks `items`),
    `library.audio_quality.missing` (resumes `all`), `library.duplicates.reaudit.execute`
    (resumes `all_new_confirmation`);
  - `plex.various_artists_splits.audit`, `.repair.preview`, `.repair.execute`,
    `plex.playlists.duplicate_removals.audit`, `.repair.preview`, `.repair.execute`;
  - `plex.artists.various.consolidate.execute` (hooks `progress`, `items=None`);
  - `library.folder_art.quarantine.preview` / `.execute`, `library.folder_art.restore`,
    `plex.folder_art.repair.preview` / `.execute`, `artwork.cover_only.preview` (0.9.9; hooks
    `progress`, `items=None`, no stop part-way). Folder artwork and Write a cover start them as runs
    when a server writes; a cover plan only above 20 tracks (`cover_only_run.ONE_REQUEST_TRACKS`);
  - `maintenance.database.prune` (hooks `progress`, `items=None`, stops only before it starts).
- Setting `operation_run_retention_days` (1-3650, default 30); desktop
  `ui/operation_run_settings.py` (below Automation access); informationals
  `ui/setting_details/operation_runs.py`.

</details>

<details>
<summary><strong>The research lane</strong></summary>

- `automation/lanes.py`: `lane_of(operation, effect)`, `scope_of(operation, arguments)`,
  `LanePolicy` (caches `research_lane_concurrent`, refreshed outside the registry lock),
  `LaneUnavailableError` (`lane_conflict` / `lane_busy`). `RESEARCH_OPERATIONS` lists the laned
  operations.
- `ActivityRegistry.begin(arguments=, run_id=)` admits under the same lock as the write gate. HTTP
  `authorize` reads a laned request's body (`_lane_arguments`); MCP's `_track_tool_calls` and
  `automation call` pass the arguments.
- Setting `research_lane_concurrent` (default true).
- Measurement: `scripts/benchmark_research_lane.py` (tests
  `tests/unit/test_benchmark_research_lane.py`).

</details>

<details>
<summary><strong>The batch planner</strong></summary>

- `application/batch_planning.py`: `PlanItem` (key, unit keys, weight, groups), `components`,
  `plan_batches` (a target and a hard maximum per dimension; `OversizedComponent`), `split_batch`,
  `plan_digest`, `state_identity`.
- `RefusalMemory` (`app_settings` key `batch-refusal-memory-v1`; `remembered`, `standing`,
  `record`, `summary`), governed by `batch_skip_standing_refusals` and
  `batch_refusal_memory_days`.
- Planning is deterministic (items sorted by key); 13,700 synthetic items plan in about 0.14 s.

</details>

<details>
<summary><strong>Splitting oversized components</strong></summary>

- `plan_batches(split=SplitPolicy(...))` sends a component beyond the hard maximum to
  `split_component(items, max_weight=, hard_max_weight=, max_groups=, hard_max_groups=,
  policy=)`:
  - atoms by the policy's `atomic` units (union-find over `album:` units; a loose file is an
    atom); nodes are the atoms of one `affinity` (the duplicates planner's
    `albums.album_unit_key` joined with "|") that share a link, joined while within the target
    limits;
  - `_BatchBuilder.fill` grows a batch from the first unplanned node by a lazy max-heap of scores
    (1 per shared link; `_COMPLETION_BONUS` 4 when the node is the last one a link misses and the
    link is not dead) within `max_weight` and the links touching the batch (`max_groups`), then
    fills with the next nodes in path order (at most `_FILL_SCAN` examined; a node that does not
    fit is rejected for that batch; a batch only grows);
  - links spanning batches become `CutLink`s: `group_spans_batches`, or
    `group_albums_exceed_batch` when the link's nodes alone exceed the limits or it touches an
    atom beyond the hard maximum (`OversizedComponent(code="album_too_large")`). With
    `cut="hold"` their items become each part's `held`.
- `PlannedBatch` has `held` and `split_component`; `BatchPlan` has `split` (`SplitComponent`) and
  `cut`. `resplit_batch` re-splits one split batch with a lower group limit (its held items keep
  only their atomic units).
- Settings `duplicates_batch_oversized` (`split_by_album` default, `refuse`) and
  `duplicates_batch_split_groups` (`refuse` default, `plan_parts`); desktop
  `PlannedBatchSettingsGroup` (two combos); informationals in
  `ui/setting_details/planned_batches.py`.
- Tests: `tests/unit/application/test_v0787_batch_split.py` (several thousand files linked through
  a mixed folder: batches, no album split, every group planned once or reported),
  `tests/unit/automation/test_v0787_duplicates_split.py` (real files, both modes, the summary in
  preview and run).

</details>

<details>
<summary><strong>Planned operations</strong></summary>

- `automation/batched_operations.py` `BatchedOperations`, behind `AutomationService._batched()`:
  - `preview_duplicates` / `execute_duplicates`: clusters from
    `duplicate_copies.candidate_clusters`, album expansion through `AlbumIndex.for_rows`, batches
    previewed through `DuplicateCopyOperations.preview` and executed with `batch_run_id`;
  - `preview_full_auto` / `execute_full_auto`: units folder+album, album artist+album (unless
    Various Artists) and fingerprint; `AutomationService.preview_full_auto` / `execute_full_auto`
    per batch;
  - `preview_restore` / `execute_restore`: `_removals` by the journal's `duplicate_run_id`,
    `duplicate_batch_run_id`, `library_delete_run_id` or operation ids; `_album_companions`,
    `_restored`, `_restore_state`; `restore_duplicate` per removal; `_undo_carries`;
  - `bound_batches` validates the executes' `batches`.
- Journal keys: `library.delete.execute` journals `library_delete_run_id` and returns `run_id`;
  `DuplicateCopyOperations.execute(batch_run_id=)` journals `duplicate_batch_run_id`, matched by
  `_run_events_query` (`library.duplicates.restore`).
- Oversized components: `preview_duplicates(..., oversized_components=, split_groups=)`
  (`_split_settings`; `OVERSIZED_MODES`, `SPLIT_GROUP_MODES`) builds the affinity map, calls
  `plan_batches(split=policy)`, previews each batch with `held_paths`, re-splits a split batch's
  "groups" refusal with `resplit_batch`, and binds `oversized_summary()` (counts and `attention`;
  `items_by_key` for the album counts) into the first batch (`plan_oversized`).
- `BoundBatch` has `held_paths`, `split_component` and `plan_oversized`, each in `authority()`
  only when present, so every other plan's digest is unchanged; `bound_batches` checks that held
  paths are paths of the batch. `execute_duplicates` passes `held_paths` and reports
  `oversized_summary`, `batches_from_split_components`, `held_files`.
- `DuplicateCopyOperations._plan` / `preview` / `execute(held_paths=)`: held rows are left out of
  `candidate_clusters` but stay named (album completeness); the inner authority binds
  `held_paths` only when present.
- `library.recovery.restore.preview` includes `whole_album_unit_id` on each restorable file when
  album expansion is on. Compare with backup copies counts each album once per removal run.
  It reads this scope on the worker and requests a fresh plan before asking for confirmation.
- Settings `full_auto_batch_size`, `duplicates_batch_max_groups`, `duplicates_batch_max_files`,
  `recovery_restore_batch_size`, `recovery_restore_whole_albums`, `recovery_restore_plex_sync`,
  `batch_skip_standing_refusals`, `batch_refusal_memory_days`, `batch_failure_policy` and
  `batch_failure_limit`. The shared `automation/batch_failures.py` counts decisions in a
  segment. Only the pause policy binds the limit to a plan. Full Auto saves remaining
  paths by batch and the original preview for an unfinished batch. Continue checks
  the plan and batch digests, hashes the remaining sources again and narrows the
  confirmed preview to those songs. The ordinary execution check still binds settings,
  cover choices and shared moves. A changed song stays in `unchecked_paths` and
  the run reports failure with the receipts for the songs it finished.
  File policies serialize Plex edits and
  Full Auto batches. The desktop controls live in `ui/planned_batch_settings.py` under
  Automation → Batches and runs. See the informationals in
  `ui/setting_details/planned_batches.py`; reference rows in `ui/documentation_business_logic.py`.

</details>

<details>
<summary><strong>Recovery capacity in planned duplicates batches</strong></summary>

- The duplicates batches' previews pass `recovery_capacity=False` to
  `DuplicateCopyOperations.preview`; the document's `recovery_need` comes from `_recovery_need`,
  the same count the execute checks.
- The plan carries `recovery_forecast`, and each batch `recovery_need` and `recovery_forecast`
  (`_attach_forecast`). `BoundBatch.recovery_need` is `compare=False` and not in `authority()`.
- During the execute, `_CapacityRoom.from_assessment` is built after a refusal whose exception
  carries an `assessment` (or from a Full Auto result's `recovery_capacity_block`); `fits` /
  `take` decide the remaining batches, and a batch that cannot fit gets status
  `capacity_not_attempted`.
- Test: `tests/unit/automation/test_v0788_capacity_forecast.py` (real MPEG files: forecast,
  refusal, not attempted, re-preview).

</details>

<details>
<summary><strong>Full Auto's dry-run plan</strong></summary>

- `automation/full_auto_plan.py`, `AutomationService.plan_full_auto` (`library.full_auto.plan`):
  per track, `_full_auto_decide_track` (the same per-track decision execute runs) and the shared
  hold helpers (`_full_auto_hold_kept_for_review`, `_full_auto_compilation_sleeve_hold`,
  `_full_auto_hold_cover_precheck`, `_full_auto_verify_as_is`, `_full_auto_settle_hold`) run
  inside `db/rehearsal.rehearse(engine)` (see [Database, migrations and
  retention](database.md)).
- The batch memory Full Auto keeps on the service (declines, reviewer items, written twins)
  belongs to the plan while it runs (`_FULL_AUTO_PLAN_SCOPE`); `_note_full_auto_route` names the
  route a selection took.
- The store-graphic gate is disarmed (its discovery is a provider request); covers come from the
  reviewed choice or a remembered discovery. `LibraryProcessingService.research_due` reports
  read-only when preparation would research again.
- A track refused SQLite's write lock is decided again (the last attempt with
  `BEGIN IMMEDIATE`).

</details>

<details>
<summary><strong>Tranche jobs</strong></summary>

- `automation/tranche_operations.py`, `db/tranche_repository.py`; tables `tranche_jobs` and
  `tranche_job_items` (migration `0071_tranche_jobs`). Operations `library.tranche.preview`,
  `.execute`, `.get`, `.list`, `.accuracy`.
- `STEPS` run in order (`freeze`, `pilot_record`, `pilot_write`, `pilot_verify`, `gate`,
  `record`, `write`, `plex`, `finish`, `unwritten`, `receipt`), each persisted in
  `steps_document`; items carry their state, outcome, verification, unwritten check and the
  per-item receipt (`detail`).
- A job runs once per process (`_RUNNING`); the run spec `library.tranche.execute` re-invokes it
  with the same arguments and the job continues where it stopped.
- The write steps use the planned Full Auto batches (`preview_full_auto_batches` /
  `execute_full_auto_batches(keep_item_details=True)`); the Plex step uses the Plex check, its
  re-sync engine (`_plex_check().resync_paths`) and `diagnose_plex_folders`.
- Submission: `tranche_submit_problem` (called by `runs._submit_problem` before a run is created)
  refuses a new job's items without a `confirmation_id` (`MISSING_CONFIRMATION`).
- `_normalize_decision` resolves a non-UUID `release_id` through `_candidate_by_release` and
  converts a candidate without a MusicBrainz release with
  `reviewer_decision_operations.candidate_values_decision` (`converted_from`, `evidence`);
  `lock_name` maps the `lock_*` fields; `full_auto_attention(entry)` gives the receipt reasons
  `full_auto_<code>`.
- Already as decided: `_nothing_to_write(item)` (a candidate or values decision, `not_written`,
  outcome `no_changes*`). `_verify` reads such an item back (`_read_back`) and checks the cover
  with `_cover_read_back`: the file's front-cover SHA-256 against the pin's `sha256` /
  `image_sha256` and Full Auto's `artwork_choice_payload_sha256` (in `_FULL_AUTO_DETAIL`). Full
  Auto's own `artwork_choice_already_embedded` without a recorded payload hash is trusted.
  `_step_pilot_verify` records `already_as_decided`.
- Settings `tranche_pilot_size` (0-256, default 40) and `tranche_gate_max_failures` (0-256,
  default 0); desktop `ui/tranche_settings.py`; informationals `ui/setting_details/tranche_jobs.py`.
- Tests: `tests/unit/automation/test_v0785_tranche_fixes.py`,
  `tests/unit/automation/test_v0787_tranche_already_as_decided.py`.

</details>

<details>
<summary><strong>Full Auto's release-rules gate</strong></summary>

- `_full_auto_release_rules_gate` (`automation/service.py`) runs from `approve()` for Full Auto
  approvals after `_full_auto_refuse_rejected_release`, and for replayed automatic decisions. It
  holds an approval whose proposal carries one of `_ALBUM_CHOICE_REVIEW_MARKERS` (five
  release-rule markers among them, plus the accuracy-engine and edition/band/duet markers).
- `_FULL_AUTO_RELEASE_RULE_DEFAULTS` are bound into the preview. Helpers:
  `album_artist_names_related_act`, `_numbered_filename_names_another_act`,
  `_other_performance_version`.
- `_decision_album_artist(featured_credit=)` strips a featured guest from the album artist
  (`primary_artist_credit`; `album_artist_featured_credit`) except from a reviewer's own value.
- Settings `full_auto_proposal_without_release`, `full_auto_album_artist_variant`,
  `full_auto_identity_mismatch`.

</details>

<details>
<summary><strong>Written twins under the release rules</strong></summary>

- `application/written_twin.py`: `written_twin_rule_conflicts` and `carry_written_twin(checks=)`
  (setting `written_twin_checks`); `CandidateFacts.query_summary`. Full Auto declines with
  `written_twin_rule_conflict`. `CandidateReleaseContext.provider` names the candidate's
  provider.

</details>

<details>
<summary><strong>Full Auto's evidence gate</strong></summary>

- `_full_auto_evidence_gate`, called by `_full_auto_release_rules_gate` except for written twins,
  holds:
  - `fingerprint_disagrees_release`, checked before the header check
    (`full_auto_fingerprint_disagrees_release`: `review` default, `allow`);
  - `placeholder_title` (`proposal_quality.title_is_placeholder`; `full_auto_placeholder_title`:
    `review` default, `allow`);
  - `header_duration_unreliable` (`domain.duration.header_duration_is_unreliable`, only when the
    album is written; `full_auto_unreliable_header_duration`: `review` default, `decoded`).
- `proposal_quality.filename_segments_name_another_act_and_song` joins the gate's identity
  conflicts (`filename_act and song`).
- The catalog route's `_full_auto_catalog_album_proven` refuses
  `_full_auto_catalog_fingerprint_disagrees` (the fingerprint-disagrees marker without the
  edit-identity marker).
- Desktop rows `ui/rereview_settings.py`; informationals `ui/setting_details/rereview.py`.
- Tests: `tests/unit/automation/test_v0783_held_rereview_findings.py`,
  `tests/unit/automation/test_v0785_group31_findings.py`.

</details>

<details>
<summary><strong>Frames-only rows</strong></summary>

- A tranche row whose only change is managed frames is a `frames_only` row
  (`tranche_operations._frames_only_values`, `_stale_frame_problems`).
- `_frames_only_refusal` uses the Apply preview's `stale_frames_operations.planned_other_change`:
  when Apply would change something else, the outcome is `FRAMES_ONLY_OTHER_CHANGE` (an attention
  problem for the gate; the receipt's attention entry carries `other_change`).
- Full Auto passes `retain_backup` for frames-only writes (setting `frames_only_backup`) and
  records `undo`.

</details>

<details>
<summary><strong>Source checks at freeze</strong></summary>

- `tranche_source_checks` = `run_missing`: `_freeze_source_checks` / `_run_source_checks` check
  the frozen files of writing items that were never integrity-audited or have no usable
  fingerprint (the integrity audit journaled as always; the fingerprint with ffmpeg's
  error-tolerant decode as fallback) instead of refusing them at write time. Each checked item
  records `source_checks` and is taken in again if a standing refusal named it.
  `_source_checks_missing` gives the retry class `audit_missing`. `refuse` keeps the refusal
  (tranche test fixtures set it through `test_v0782_full_auto_plan.enable()`).
- `_step_freeze` starts with `warm_recovery_figures` (see "Recovery usage figures") and runs the
  source checks (timed as `source_checks_seconds`), `_read_hash` (with its hash timing) and
  `_ensure_step_timing`.

</details>

<details>
<summary><strong>Normalized rows and rule dependencies</strong></summary>

- `TrancheOperations._normalized` returns the numbered rows of
  `application/title_repeats.number_rows` (`title_repeat_suffix` = `numbered`: a title repeated
  inside one album or show gets "(2)", "(3)" on its later copies) and calls
  `automation/ruling_dependencies.normalize`.
- `automation/ruling_dependencies.py`: a tranche item may say what its decision rests on:
  `depends_on` (settings by key, or open questions by any other text), `question` and
  `decided_by` (the deciding copy's path). A setting dependency records the setting's value at
  decision time; a stored entry may also name the rule (`rule`, the rule's name) next to
  `setting`, and `library.tranche.get` items show an entry an earlier version stored the same
  way (`domain/curation_rule_names.named_decision`). Older documents and reviewer notes keep
  loading: a rule they cite resolves to its governing setting through `rule_conflicts.RULES`.
  `impact` (`library.ruling_impact.preview`, read-only) lists the written rows (and decided rows
  nothing wrote: keeps and holds) that depend on a changed setting, a question or a deciding copy,
  and builds a follow-up tranche document of them (its `depends_on` lists setting keys), each row
  with its original decision and a note saying why it is to be decided again.

</details>

<details>
<summary><strong>Tranche receipts and read-back</strong></summary>

- The receipt carries `undo`, `filename_collisions`, `needs_good_copy` and
  `display_equal_written` / `display_equal_skipped`. `needs_good_copy`
  (`application/replacement_copies.replacement_candidates`, setting
  `tranche_damaged_source_report`) lists each damaged source with its fingerprint twins and
  same-song copies ranked by quality, and a follow-up duplicates preview (never automatic).
- `_FULL_AUTO_DETAIL` carries `artwork_current_cover_kept` and `library_fingerprint_check`;
  `_verify` uses `_same_picture_embedded` (the embedded front cover is the decided cover: the
  pin's SHA-256, or the same picture by the pin's `perceptual_hash` or the reviewed-cover store's
  bytes, within the reviewed-cover tolerance).
- `tranche_operations._read_back` checks positions (`_positions_read_back`), cleared fields and
  frames-only rows.
- `_scoped_contradictions` runs `library.approved_contradictions.audit` over only the songs
  (title and act) of the job's paths, which gives the same items for those paths as the whole
  Library's audit (the audit pairs copies within one song). `receipt_timing` reports
  `per_written_track_all_steps`.

</details>

<details>
<summary><strong>Step timing and batch details</strong></summary>

- `phase_timing.PHASES` includes `provider_wait` (bracketed in
  `providers/http._queued_for_provider_slot`, which imports `application.phase_timing` lazily)
  and `artwork_discovery`; `COUNTERS` includes `preview_downloads` (`artwork_service` counts at
  submission).
- `batched_operations.BATCH_DETAIL_KEYS` / `batch_details` give a run's timing its `batches`;
  `_BATCH_TIMING_KEYS` holds the Plex-tail timing keys.
- `tranche_operations._ensure_step_timing`, `_merge_step_batches`, `_Context.note_batches`, hash
  timing in `_read_hash`; `TrancheOperations._record` notes `record_seconds`; the freeze step's
  timing includes `recovery_warmup_walks`.

</details>

<details>
<summary><strong>Storage outages</strong></summary>

- `batched_operations._transient_refusal` treats a passing storage outage as transient.
- `tranche_operations`: `_await_storage`, `_recheck_sources`, `_storage_suspect`,
  `_retry_after_storage`, `_read_hash`, `_outage_guard`, `_record_item`, outcome
  `SOURCE_UNREACHABLE`, `retry_refused`, `_standing_refusals`.
- `runs.py`: `self_paused`, `unreachable_roots`, `resume_unreachable_runs`,
  `_start_outage_resume`, `resume(after_outage=)`.
- Settings: `source_outage_wait_seconds`, `operation_runs_resume_after_outage`.

</details>

<details>
<summary><strong>Runs after a restart</strong></summary>

- `OperationRunManager.serve(resume_after_restart=)` and `request_restart_resume()` (from
  `cli._run_startup_recovery`; only `automation api` resumes);
  `_start_restart_resume_when_ready()` on the flusher is gated by `writes_accepted`
  (`AutomationService._writes_accepted_for_runs`); `resume_drained_runs()`.
- `resume(..., automatic=)` claims the segment with `OperationRunRepository.claim_paused()`;
  `stop_all_for_drain` keeps a pending control.
- Drain stop points: `TrancheOperations._record` stops between items, freeze and the unwritten
  check between files, `finish` before the cover retries.
- Setting `operation_runs_resume_after_restart` (desktop row in `ui/operation_run_settings.py`).

</details>

<details>
<summary><strong>Recovery usage figures</strong></summary>

- `recovery_capacity`: `_CachedUsage.walk_finished` / `age()`,
  `_measured_recovery_usage(stale_seconds=)`, `_reused`, `start_background_walk` (one walk in
  flight per root), `recovery_usage_state`,
  `assess_recovery_capacity(usage_check=, refresh_seconds=, headroom_percent=)`
  (`within_headroom`).
- `service._recovery_capacity` passes the three machine-local settings `recovery_usage_check`
  (`background_refresh` / `walk_when_stale`), `recovery_usage_refresh_minutes` and
  `recovery_usage_headroom_percent`; `system.activity` reports `recovery_usage`; desktop rows in
  `ui/recovery_usage_settings.py`.
- Warm-up: `recovery_capacity.warm_recovery_usage(root, refresh_seconds=)` starts a background
  walk when the figures are missing or old (never for a missing folder or a link);
  `AutomationService.warm_recovery_figures` calls it at the start of `_step_freeze`, so a job's
  first write reads the walk's figures instead of waiting for a whole walk.

</details>

<details>
<summary><strong>Tranche overlaps</strong></summary>

- `automation/tranche_overlap.py` (read-only, bounded SQL): `open_overlaps` lists, for
  `library.tranche.preview`, the unfinished jobs whose items name the same tracks (by inventory
  record, so a renamed file is the same track); a warning, never a block. `changed_by` names, for
  the freeze step, the journaled write whose result is a skipped file's current bytes (by
  whole-file SHA-256 and size) and the tranche job that wrote it.

</details>

<details>
<summary><strong>Tool accuracy</strong></summary>

- `application/tool_accuracy.py` (pure) and `TrancheOperations.accuracy`
  (`library.tranche.accuracy`): compares the `library.full_auto.plan` rehearsal made before review
  with the tranche's reviewed decisions, row by row, in fixed override categories.

</details>

<details>
<summary><strong>Full Auto gates and preview bindings</strong></summary>

- `_IDENTITY_HOLD_MARKERS` hold the whole track (including the three identity holds and the
  duration mismatch); `_library_fingerprint_report` adds `library_fingerprint_check` to an
  identity hold.
- `_FULL_AUTO_CURATION_RULE_0790_DEFAULTS`, `_FULL_AUTO_CURATION_RULE_0791_DEFAULTS` (three
  write-time settings) and `_FULL_AUTO_0794B_DEFAULTS` bind write-time settings into the Full
  Auto preview only when they differ from the default.
- `_full_auto_artist_is_safe` honours `album_choice_duet_credit_order`.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Review, reviewer decisions and History](review-and-history.md) · Next: [The write path](the-write-path.md)
