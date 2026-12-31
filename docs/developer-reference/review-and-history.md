# Review, reviewer decisions and History

**[Developer reference](../developer-reference.md)** · Previous: [Deep Research and the release engine](deep-research.md) · Next: [Full Auto, tranches, batches and operation runs](full-auto-and-runs.md)

Review reads persisted dossiers and records immutable decisions; durable reviewer decisions
(`reviewer_decisions`) carry a reviewer's standing choices into later research and Full Auto.
History is evidence, never authority.

The API, CLI and MCP share `review.queue.list` and `review.queue.page`. Each row includes
`approval_warnings`, a list of reasons to check before approving. The same list drives
the desktop warning and excludes proposals from group and automatic approval.
`application/review_warnings.py` reads the Why registry and adds file-specific checks.
`undone_at` gives the verified Undo time in ISO 8601 or null. A proposal can return to
To decide while its journal still records the original Apply and its spent approval.

An `applied` candidate in the Review queue remains closed after Undo restores the file.
The desktop reads `ReviewQueueItem.apply_undone` to label it **Applied** or **Undone** and
points to **More > Research again**. The earlier approval stays consumed in either case.

For a repeat Deep Research check, `db/proposal_continuity.py` compares the source identity,
current fields, selected candidate and latest decision under the writer lock. Only an
unused manual decision on the same recording, release and proposed values can keep
its original run current. The new result stays in the research history. An execution
snapshot prevents reuse. A different lead returns to Review with an approval warning.

The desktop's Review writer stores the request ID in `operation_runs` before dispatch.
`automation/runs.py` reserves competing confirmations for the same Apply until the first
run ends. A receipt can explain a replay refusal. Only the current writer and an exact
Review execution snapshot can authorize a write. An interrupted run can say **did not run**
only while its progress still carries `review_before_write`. The writer durably clears that
marker before proceeding, under the same lock and writer check as periodic progress.
An older run with only a queued status might already have published a file.

`application/backup_policy.py` binds the backup choice to a confirmation. The full-backup
form keeps the original ID. Database history uses a separate digest of that ID.
Review marks matching proposals separately from unavailable rows. A cover selected for the
current candidate makes that row pending in the desktop queue until the choice is withdrawn
or approved. The shared `review.approve` operation accepts the same stored picture when the
tags match. A saved cover counts as a pending write on its own.

`application/saved_cover_marks.py` records the choice for a delayed picture. Older seals
keep the backup. A stopped batch stores only the promise against the saved decision and
committed Apply ID, leaving the next write to an explicit confirmation in Activity.
Every Review writer supplies its operation ID to the metadata executor. A different operation
cannot reuse an earlier receipt to release a backup, even if both previews covered the same
decision and the same tag values.

<details>
<summary><strong>The structured why of a proposal</strong></summary>

A candidate's `query_summary` stays the engine's one technical sentence (compatibility, the
marker checks that read it, Copy as text). Beside it, `identification_candidates.why_json`
(migration 0087, nullable TEXT) holds the same account as structure: `domain/why.py`
`WhyDocument` (verdict facts and segments, the two meters, steps in order of precedence with the
deciding rule, its precedence chips and checks, the sources and their verdicts, the rules that
changed nothing, the Review reasons, plain "Other notes", the versions). The UI never shows a rule
code, a bare version or a snake_case identifier: `plain_words` strips them from anything the
mapping did not recognise, and `forbidden_display_tokens` is the guard the tests run.

- **One registry.** `application/why_rules.py` lists every fragment a sentence can carry once: a
  stable `id`, the plain `name`, the `group`, the `role` (`decides` a field, a `check` it passed, a
  `flag` that sends it to a person, a `policy` that ran but changed nothing, an `engine` version
  stamp), the Review reason (with `{file_name}` filled from the file), `listen`, the precedence
  chips and the source verdicts it implies. Texts are the marker constants themselves
  (`release_policy`, `discogs_proof`, `credit_model`, `rule_conflicts`, `embedded_identity`), plus
  the providers' phrases and fragments older engines wrote. **Adding a marker:** add its entry;
  `tests/unit/application/test_v08xw_why_rules.py` finds every `*_MARKER` constant ending in a
  version and fails for one without an entry.
- **Parsing.** `application/why_builder.parse_summary` removes the Review sentences, the
  original-album verification stamp (any version), every registry text (longest first, with a
  marker's ": detail" up to the next fragment or the end of its sentence) and the providers'
  opening sentences (`_OPENINGS`: the research cue, a twin's path, a written twin's date, the
  reviewer's fields and note); the rest becomes notes. Measured on a library copy: 292,140 of its
  292,142 candidates map with no note.
- **Building.** `build_why(WhyCandidate, WhyContext)` picks the step deciders (the lowest-ranked
  `decides` fragment of a field, else the provider kind's default rule, ids `base.*`), the checks,
  the reasons (whether Review is `required` follows the sentence; reviewer values and written twins need
  none), the meters (song match from the recording confidence; album choice from the release
  confidence or the kind) and the sources (the opening sentence, the fragments' implied verdicts and
  the stored evidence kinds, `_EVIDENCE_KINDS`; a named catalog that agrees replaces "another
  catalog").
- **Recorded and mapped.** `IdentificationReviewRepository.replace_candidates` and
  `approve_manual_values` store a record (`why_record`): the reasons as registry ids with a
  marker's detail, the opening facts, the Review flags, the notes, the versions and the file's path
  and tags as they were. It holds no display text: 365 bytes for a fingerprint match, about 1.1 KB
  for a long research proposal (a stored document was up to 5.2 KB). `why_documents(candidate_ids)`
  renders a record with today's registry and the stored evidence (`why_from_record`, `origin`
  "recorded"), or maps the sentence (`origin` "mapped") for a NULL record, one that does not read,
  or one naming an id the registry no longer has; nothing is backfilled.
- **Surfaces.** Review's Why area (`ui/review_why_panel.py`, filled by
  `review_selection_controller.show_review_why` with the queue item's duration and kept-spelling
  phrases, which `ReviewQueueItem.duration_phrase` and `spelling_phrase` carry separately).
  Review uses `ui/review_confidence.py` to show the active score and threshold consistently in
  the proposal, Why, release picker and hover card;
  `review.why.get`, `review.dossier.get` and `review.queue.list` (`include_why`); Copy as text and
  `review.why.get`'s `text` (`why_text`) keep the technical sentence and versions for support.

</details>

<details>
<summary><strong>Exact-value candidates</strong></summary>

`domain.identification.carries_exact_values` is true for manual values and written twins. Such a
candidate gets no featured-artist projection in `_candidate_record`, `renew_approved_candidates`
or the queue.

- `_default_approval_values`, `AutomationService.approve` and the desktop's
  `_effective_review_values` approve a `written-twin` candidate exactly.
- `proposal_requires_original_album_recheck` returns False for it, and the queue-wide rechecks skip
  it.

</details>

<details>
<summary><strong>Damaged sources in Review</strong></summary>

- `ReviewQueueItem` has `damaged_source`, `damage_summary` and `damage_findings`, set by
  `IdentificationReviewRepository._queue_item`.
- `list_queue(damaged_only=)` adds `db.repositories.damaged_source_expression()`.
- `PipelineFilter` has `damaged_source` and `integrity_repairable` (`PIPELINE_FILTERS`).
- `AutomationService.list_inventory(pipeline=)` (validated by `_pipeline_filter`),
  `list_review(damaged_only=)` and `list_damaged_sources(limit=, offset=)`
  (`_damaged_source_document`, one `get_queue_item` per listed row).
- `approve_all` skips damaged sources and reports `skipped_damaged_sources`.

</details>

<details>
<summary><strong>Transaction-only providers</strong></summary>

`domain/identification.TRANSACTION_ONLY_PROVIDERS` names the decision providers whose approved
decision authorizes exactly one transaction-owned write and is never a Review decision of the
file:

- `artist-names` (`ARTIST_NAMES_PROVIDER`): one artist-name unification write
  (`db/artist_name_repository.record_unify_decision`);
- `release-ids` (`RELEASE_IDS_PROVIDER`): one release-ID repair write
  (`db/release_identity_repository.record_release_ids_decision`);
- `credits` (`CREDITS_PROVIDER`): one credits repair write; only credits an earlier write dropped
  or collapsed change (`db/credits_repository.record_credits_decision`);
- `comment-frames` (`COMMENT_FRAMES_PROVIDER`): one removal of an ID3v2 comment frame an earlier
  write copied from the ID3v1 trailer (`db/comment_frames_repository`);
- `duplicate-copies` (`DUPLICATE_COPIES_PROVIDER`): one metadata carry onto the kept copy of a
  proven duplicate group (`db/duplicate_copies_repository.record_duplicate_carry_decision`).

`get_latest_decision`, Full Auto's human-decision protections and `mark_decision_applied` (which
consumes no candidate for these providers) check the set.

</details>

<details>
<summary><strong>Approving values without research</strong></summary>

`IdentificationReviewRepository.approve_manual_values(..., create_run_when_missing=)` calls
`begin_manual_values_run` when the record has no run: a completed run with
`MANUAL_VALUES_RUN_VERSION` (`manual-values-v1`) and disposition `manual_values`, plus a
`MANUAL_FINGERPRINT_ALGORITHM` (`manual`) anchor row when the inventory has no current fingerprint
(set as `current_fingerprint_id`, the fingerprint state unchanged). It exposes
`manual_run_created`. `service.approve_values` passes
`UserSettings.approve_values_without_research` (Settings > Tags and names > Values you enter). Full Auto's
`_full_auto_manually_approved_without_fingerprint` uses `_inventory_source_is_readable` and
accepts the `manual` anchor.

Tests: `tests/unit/automation/test_v0755_approve_values_without_research.py`,
`tests/unit/automation/test_v0755_manual_short_clips.py`.

</details>

<details>
<summary><strong>Interrupted Applies in History</strong></summary>

History shows interrupted Applies that recovery set aside, rechecked or superseded (see [The write
path](the-write-path.md)
"Recovery of interrupted Applies"); `tests/ui/test_v0751_interrupted_apply_history.py`.

</details>

<details>
<summary><strong>Durable reviewer decisions</strong></summary>

- Persistence (migration `0066_reviewer_decisions`): `db/reviewer_decision_repository.py` holds
  the append-only `reviewer_decisions` (kinds `KINDS`; the intent kinds `INTENT_KINDS` replace each
  other) and `reviewer_decision_events` (`TRANSITIONS` must agree with the SQL trigger
  `reviewer_decision_events_insert_guard`; a stale decision is only revoked or superseded).
- `ReviewerDecisionRepository`:
  - `record` supersedes what a new decision replaces.
  - `evaluate` returns a `DecisionFit` (fits, pending, written, stale), judged from the
    fingerprint digest, `KEPT_TAG_FIELDS`, the release among the current run's candidates and the
    written approval's values in the file.
  - `after_research` is called by `IdentificationReviewRepository.replace_candidates` for every
    completed research run (under `reviewer_decisions_close_research`) and closes the new
    proposals (`close_as_kept`: state rejected; `close_as_written`: not_ready) or records the
    decision stale.
  - `closes_research` keeps `LibraryProcessingService._decision_closes_research` from researching
    such a row again (see "Research after a decision").
  - `supersede_for_review_decision` is called by `approve_candidates`,
    `renew_approved_candidates`, `approve_manual_values` and `keep_unresolved_candidates` for every
    manual Review decision that does not materialize a reviewer decision (`reviewer_decision_id`).
  - `active_reject_exists` (the queue's preferred candidate) and `active_intent_exists`
    (`list_queue(undecided_only=True)`, both Approve Alls) are the SQL predicates.
- Both Approve Alls and Full Auto use the exact proposal provider registry in
  `application/evidence_confidence.py`. Register each emitted proposal provider there, with an
  empty tuple for a research route whose evidence comes from its individual items. The
  maintenance labels in `UNSCORED_PROVIDERS` contribute no kinds.
- Operations (`automation/reviewer_decision_operations.py`,
  `AutomationService._reviewer_decisions`): `record`, `keep`, `list_decisions`, `revoke`,
  `reconcile` / `reconcile_track`, `resolve_paths`, `full_auto_gate`, `cover_choices`,
  `queue_summaries`.
  - `reconcile` records staleness and materializes a decision through
    `AutomationService.approve(..., reviewer_decision_id=)` or `approve_values(...,
    reviewer_decision_id=, release_context=)`, which reopen the current run with
    `IdentificationReviewRepository.reopen_for_reviewer_decision` inside the approval's
    transaction and append the `approved` event via `_record_reviewer_approval`.
  - `_validated_reviewer_values` is `approve_values`'s validation, shared with the values
    decision.
  - Full Auto's use (`full_auto_gate`, `cover_choices`) is under "The reviewer-decision
    gate" under [Full Auto, tranches, batches and operation
    runs](full-auto-and-runs.md).
- Settings: `reviewer_decisions_in_full_auto` (default on), `reviewer_decision_stale_route`,
  `reviewer_decision_pending_attention`, `reviewer_decision_covers_in_full_auto` (default on),
  `reviewer_decisions_close_research` (default on); desktop `ui/reviewer_decision_settings.py`
  (the stale row is a combo box, the pending row a check box).
- Tests: `tests/unit/automation/test_v0770_reviewer_decisions.py` (UAT sandbox flows:
  re-research, any Review state, keep, hold, reject, stale, Undo, former paths, Full Auto),
  `tests/unit/automation/test_v0770_reviewer_decision_interfaces.py` (HTTP, MCP, generic call),
  `tests/unit/db/test_v0770_reviewer_decision_schema.py` (real migrations: transitions,
  append-only, shape, round trip, backfill), `tests/ui/test_v0770a_settings.py`.

</details>

<details>
<summary><strong>Research after a decision</strong></summary>

- `LibraryProcessingService._decision_closes_research` (`application/library_processing.py`):
  a Review row a reviewer decision closed (a keep, or a written decision the file still carries;
  `unresolved_reason` starting with `KEPT_AS_REVIEWED_REASON` or `DECISION_WRITTEN_REASON`) is not
  researched again while the file is unchanged, but only while `reviewer_decisions_close_research`
  is on (read through `UserSettingsRepository`). Off, the branch returns False: the row is
  researched again under the ordinary rules and its new proposals return it to Review. The keep's
  own closing (`keep_reviewed`, `close_as_kept`) is unchanged.

</details>

<details>
<summary><strong>Stale and pending decisions, the retired stale-holds setting</strong></summary>

- `ReviewerDecisionOperations.full_auto_gate` reads `reviewer_decision_stale_route` (`ordinary`
  (default), `ordinary_attention`, `hold`): the decision dict adds `stale_route`, `stale_reason`
  and `message`; the item loop adds the warning and, for `ordinary_attention`, the attention flag
  right before `items.append`. `reviewer_decision_pending_attention` (default off) flags pending
  decisions for attention.
- The retired `reviewer_decision_stale_holds`: `config.RETIRED_SETTINGS` (maps it to
  `reviewer_decision_stale_route`) and `UserSettings._retired_settings` (a `mode="before"` model
  validator) drop it from saved documents; `update_settings` refuses it by name;
  `settings_profile._retired_profile_values` maps it for v34/v35 profiles.

</details>

<details>
<summary><strong>Reviewer album artist in approvals</strong></summary>

- `AutomationService._decision_album_artist`, `_planned_album_artist`,
  `_full_auto_planned_album_artist` and `_approval_changes_tags` honour a reviewer's album artist,
  so a manual album-artist value is what an approval plans and writes.

</details>

<details>
<summary><strong>Reviewer decisions with evidence</strong></summary>

- `ReviewerDecisionOperations.record(evidence=)` stores the evidence in the decision document
  (values decisions only).
- `reviewer_decision_operations.candidate_values_decision` converts a candidate without a
  MusicBrainz release into a values decision (`converted_from`, `evidence`); tranche jobs use it
  (see [Full Auto, tranches, batches and operation
  runs](full-auto-and-runs.md)).
- The desktop's background Review and History reads are under [Desktop UI](desktop-ui.md).

</details>

<details>
<summary><strong>Reviewer positions</strong></summary>

- `domain/metadata.reviewer_positions`: `_written_positions` takes a `manual-values` candidate's
  supplied track/disc pairs with or without an album change (the others kept, or cleared with an
  album change under `release_or_clear`).
- `_full_auto_written_release_values` reports them on a kept album; `approve_values` accepts them
  (only `keep` refuses); the desktop's `_build_file_manifest` reads
  `get_candidate_release_context` and writes them.

</details>

<details>
<summary><strong>Reviewer values and approval conflicts</strong></summary>

- `manual_value_convergence` = `write_as_given`: `_decision_album_artist` writes a `manual-values`
  album artist as given (`_reviewer_album_artist`).
- `_approval_conflict` (`application/approval_conflicts.py`, setting `approval_conflict_seconds`):
  an approval that follows another approval of the same file within the window and names other
  values is reported.
- `write_display_only_spelling` = `when_decided`: a reviewer's values name exact spellings, so a
  difference only in display (case, a typographic apostrophe or quote, an ellipsis) is a write of
  its own (`_display_only_fields`, `_decided_display_spelling`).
- `ReviewerDecisionOperations._cover_reference` records the reviewed cover's reference.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Deep Research and the release engine](deep-research.md) · Next: [Full Auto, tranches, batches and operation runs](full-auto-and-runs.md)
