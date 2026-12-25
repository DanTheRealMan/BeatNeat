# Identification and the MusicBrainz mirror

**[Developer reference](../developer-reference.md)** · Previous: [Audio formats, conversions and repairs](audio-formats-conversions-and-repairs.md) · Next: [Deep Research and the release engine](deep-research.md)

`application/fingerprint_service.py` and `application/identification_service.py` turn a Chromaprint
fingerprint into persisted candidates and evidence through AcoustID and MusicBrainz (or a
self-hosted mirror). Written twins, artist-name authority and credit identity live here too.

<details>
<summary><strong>AcoustID account linking</strong></summary>

`application/acoustid_link.py` keeps one pending approval per AutomationService in memory.
`providers/acoustid_link.py` requests the approval and polls its status over the pinned HTTPS
provider transport. Before writing the approved user key to the operating-system keyring, the
service checks the pending session, deadline, current key identities, writer readiness and
Network privacy. Closing the session discards the pending secret. The shared service returns
only the verification page, short code, local session ID, expiry and status. HTTP and MCP use
the same start, poll and cancel operations across requests. The desktop and terminal drive
the session for the user. Link creation makes one request. When a status request times
out, loses its connection, hits a quota or receives an HTTP 5xx response, the next
interval doubles up to 60 seconds within the original expiry. A pending response
restores the three-second interval. A refused or malformed reply ends the wait.
[AcoustID web service](https://acoustid.org/webservice)

</details>

<details>
<summary><strong>The identification state and what keeps it</strong></summary>

`inventory_records.identification_state` (`domain.pipeline.IdentificationState`) is what the
Library header's "N identified", the State filter, Analytics and the Albums view read. The
definition (`db/identification_carry.py`):

| State | Set by |
|---|---|
| `identified` | Research that kept exactly one candidate (Review required) or matched the current tags (`IdentificationReviewRepository.replace_candidates`); Review's approve and approve-values (`approve_candidates`, `approve_manual_values`, origin `manual` or `full_auto`); a reviewer decision closing research as written (`close_as_written`); and the committed Apply of an approval |
| `ambiguous` | Research that kept several candidates for Review |
| `unresolved` | Research with no acceptable candidate; Review's keep unresolved (including "Verified correct as is"); a reviewer's keep decision (`close_as_kept`) |
| `not_started`, `queued`, `querying` | No identification of the current bytes yet, or one running |
| `blocked`, `failed` | The last identification could not run or failed |

Every write's projection (`FileProjectionService` → `InventoryRepository.project_committed_file` →
`_reset_current_identification`) resets the fingerprint, the current research run and the Review
row for the new size and modification time. It does not reset the state to `not_started`: that
would make every Applied track (Review Apply, Bulk Apply, Full Auto, a tranche) read "not
identified", and `library.fingerprint.missing` would later make it "ready to identify". Instead:

- the projection keeps a **carried** state (`InventoryRepository.carry_identification`):
  `identified` when the Apply consumed a candidate or reviewer values
  (`mark_decision_applied` returns True), the state before the write otherwise (a transaction-only
  write such as an artist-name unification or a release-identity repair, an Undo);
- a carried state has no current research run and no candidates (`is_carried`;
  `InventoryRecord.carried_identification`). `IdentificationWorkRepository.attach_fingerprint`,
  `attach_unavailable_fingerprint` and `recover_interrupted` keep it unless the record's newest
  research run stood on another Chromaprint fingerprint (`carried_state_survives`);
- `library_processing._needs_identification` treats a carried state as not started, so processing
  researches the written bytes exactly as it did before, and research replaces the state;
- a scan that finds a file changed outside BeatNeat still resets the state
  (`upsert_discovered_file`).

`library.identification.repair.preview` / `.execute` (`application/identification_repair.py`)
derive the state of the rows the old reset left `not_started` from durable evidence: the latest
identifying `review_decisions` row (transaction-only providers excluded), the newest completed
`identification_runs` row (its candidate count for `review_required`) and the newest
`reviewer_decision_events` `closed` row. The newest decides when its research ran on the row's
current fingerprint (`classify`; a reviewer decision by its fingerprint digest); reviewer values
approved on a manual anchor count as they are. Unclassified rows keep `not_started`
(`no_evidence`, `not_fingerprinted`, `audio_changed`, `audio_unverified`). The confirmation id is
a SHA-256 of the exact changes, scope and reasons; the execute plans again inside one write
transaction, updates only rows still `not_started` with the planned fingerprint, and adds a
`workflow_activity_events` STARTED/COMPLETED pair (kind `research`) in the same transaction.

</details>

<details>
<summary><strong>Provider lookup identities and attempts</strong></summary>

- `identification_repository.provider_lookup_identity(*parts)` names a lookup identity longer than
  128 characters by its SHA-256. Every Deep Research `enqueue_provider_lookup` uses it; never cut
  an identity by hand.
- `finish_provider_lookup` and `mark_provider_lookup_running` let an open attempt whose job another
  attempt already closed record its own outcome, while the job keeps its terminal one. Calls
  without an attempt on a closed job still raise.
- `identification_repository.INTERRUPTED_RESEARCH_SUMMARY` is the reason `recover_interrupted`
  records. An interrupted job is due at once without an attempt count, and
  `_current_inventory_retry_attempt` ignores an attempt with that reason.

</details>

<details>
<summary><strong>Failed identification runs</strong></summary>

- `release_failed_identification_run(run_id, reason=, now=)` closes a run that raised: open
  attempts and jobs become `failed_terminal`, the source `failed` / `failed_terminal`.
- Both processors' `identify` wrap their body (`_research_track`, `_identify_track`), remember the
  begun run per thread (`_track_state.run_id`) and call
  `identification_service.release_failed_research_run` before re-raising.
- Batch surfaces turn the error into the track's outcome: `library_processing`'s
  `isolated_provider_job` (`LibraryTrackFailure`, results `failed_tracks`, `track_failures`) and
  `service._identify_isolated` (`failed_research_outcome`).
- `transaction_recovery.recover_interrupted_jobs` marks scan jobs and identification research
  abandoned by a previous process resumable (each queued or running run fails retryably with its
  open attempts). The desktop runs it at startup (`ui/app.py`); the servers run it in
  `cli._start_writer_lease` once they hold the writer lease.

</details>

<details>
<summary><strong>Retry state bound to the current run</strong></summary>

Two indexed, read-only correlated queries keep historical jobs from overriding current state:

- Fingerprint retry backoff: the query binds the Inventory ID, the current run, the current
  fingerprint and a failed, retryable job/attempt. Library processing and the generic Full Auto
  messages use it, and exact-path retry plans and remaining-work checks filter by the same
  predicate, so a stale historical fingerprint job never overrides the current backoff. Explicit
  unscoped historical operator/audit views keep their behavior.
- Web-only membership holds: the query binds the exact candidate to Inventory's current
  run/fingerprint and a failed, retryable MusicBrainz or original-album-catalog attempt with a
  durable retry time (see "Retry routing for membership holds" under Full Auto).

</details>

<details>
<summary><strong>Album-title identity</strong></summary>

`domain/album_title.py` holds album-title identity, shared by the artwork ranking and the
providers: `album_title_key`, `base_album_title`, `main_album_title`, `album_titles_match`,
`ascii_quotes`.

</details>

<details>
<summary><strong>Fingerprint album witnesses</strong></summary>

`identification_service.fingerprint_album_witness(recording, title=, artist=, local_seconds=)`
returns a `FingerprintAlbumWitness` or None. A witness needs the song's exact title (by
`_song_title_key`), the same act (by `tags_name_another_act`), a known agreeing length, and the
earliest album release with `original_album_rank_bonus` >= 0.10 that passes
`is_chronologically_plausible_original_album`.

- AcoustID identification: `_fingerprint_earlier_album` in `_proposals`, over the opened recordings
  and `_cached_fingerprint_recordings`, read through `MusicBrainzGateway.cached_recording` (never a
  request). A proposal marked by a witness sorts below every unmarked one.
- Deep Research: `_add_fingerprint_album_witnesses` runs after `_add_sibling_recording_leads`;
  `_add_fingerprint_leads(..., looked_up=)` hands over the recordings it read. Agreeing witnesses
  become fingerprint leads, and every witness reaches `_with_earlier_original_policy(...,
  fingerprint_witnesses=)` through `_resolve_proposals` / `_ranked_proposals`.
- No saved-run signal exists for the witness rule, so no resolver id records it: saved runs change
  only when research or identification runs again.
- Full Auto needs no extra gate: `EARLIER_ALBUM_SAME_SONG_MARKER` already fails
  `_full_auto_candidate_has_canonical_original_release` and `_catalog_album_evidence_is_sufficient`.

</details>

<details>
<summary><strong>Written twins</strong></summary>

A file byte-identical to the original of another file whose reviewed metadata was written proposes
exactly the values written to that twin.

- `db/written_twin_repository.py` (`WrittenTwinRepository`) reads committed, not undone byte
  events (`ByteEvent`) by the size and SHA-256 they started from:
  - metadata writes: `file_transaction_events` `file_apply` `COMMITTED`;
  - artwork writes: `artwork_transaction_events` `artwork_apply` `COMMITTED`;
  - truncated-frame repairs: `audio_repair_receipts`.

  It binds each event to its inventory record (its Review decision, else its candidate) and drops
  no-op events. Its SQL uses literal kinds so SQLite can prove the partial indexes of
  `0056_written_twin_lookup_indexes`.
- `application/written_twin.py`:
  - `find_written_twin(session_factory, record)`: a size pre-filter, then `source_sha256` with a
    process cache keyed by path, size and mtime, which Full Auto's preview seeds through
    `remember_source_sha256`.
  - `written_twin_in_history(history, copy, (size, sha))`: the lineage walk over a `TwinHistory`,
    testable without a database.
  - Both return a `WrittenTwin`: path, record, operation, date, decision and origin,
    `WrittenTwinValues`, the twin candidate's research stamp, its release facts when the written
    album is the researched one, and a `WrittenTwinCover` or a `cover_note`.
  - `CandidateFacts` carries `release_date` and `original_release_date`. When the latest twin's
    candidate is itself a written-twin carry, `written_twin_in_history` replaces the latest twin's
    `release` by another twin's researched release of the same album.
  - `carry_written_twin(session_factory, path, now=)` records a completed run (resolver
    `written-twin-v1`; the twin's research stamp is the scoring stamp when it is a valid token)
    with `written_twin_proposal(...)` as its only candidate. `IdentificationService.identify` and
    `DeepResearchService.identify` call it before anything else.
- `LibraryProcessingService(written_twins=...)` defaults to `find_written_twin` (none for a
  session-factory double without `begin`). `_written_twin_state(record)` returns "follows",
  "stale", "due" or None and is consulted first by `_needs_deep_research`. Retained artwork
  discovery is skipped for a `written-twin` candidate; the result reports `written_twin_carried`.
- `domain.identification`: `WRITTEN_TWIN_PROVIDER`, `WRITTEN_TWIN_EVIDENCE_KIND`,
  `WRITTEN_TWIN_COVER_EVIDENCE_KIND`, and `carries_exact_values` (manual values and written twins;
  see "Exact-value candidates" under Review).

</details>

<details>
<summary><strong>Written-twin value doubts</strong></summary>

A written value that looks like a placeholder, code or path is a doubt, so a non-manual twin is not
copied automatically.

- `release_policy.title_is_number_code(title, minimum_digits=8)`: a value that is only a number
  code (digits grouped by spaces or dashes, or bare), at least the minimum digit count; an
  eight-digit calendar date (1900-2099) is excluded. It is the wider form of
  `title_is_catalog_identifier` for values already written.
- `proposal_quality.doubtful_written_value(field, value, title=, paths=)`: the GTIN rule
  `title_is_catalog_identifier`, number codes, the placeholder sets (`_GENERIC_ARTIST_TAGS` minus
  the various-artists forms for album artists, `_PLACEHOLDER_ALBUMS`, `_PLACEHOLDER_TITLE`),
  path-like values, and composite file names (`explicit_filename_identity`,
  `_LEADING_TRACK_NUMBER`).
- `written_twin.written_value_doubts(values, paths=, release=, source_date=)` returns
  `WrittenValueDoubt`s. It adds a `date` doubt (`_kept_later_date`): the written date equals the
  copy's date and the written year is later than the year of
  `release.original_release_date or release.release_date` of a researched release of the written
  album.

</details>

<details>
<summary><strong>Written-twin version changes</strong></summary>

`written_twin.written_version_changes(values, title=, album=, path=, research_versions=)` returns a
`WrittenVersionChange` (`version`; `evidence` one of `album`, `title`, `file name`, `research`;
`value`) for each version family that the copy shows and the written values drop.

- Evidence sources:
  - the copy's album: `source_version_words`, `looks_like_live_album_title`;
  - its title or its file name's title: `qualifier_version_words` of
    `explicit_filename_identity(path, preserve_variant=True)`;
  - research: `written_twin_research_versions`, from `WrittenTwinRepository.research_summaries` of
    the copy's runs of its size and the twin's runs of that size before its write
    (`LIVE_SOURCE_MARKER` -> `live`, `REMIX_SOURCE_MARKER` -> `mix`).
- "Dropped" is judged on the written album's words and live/remix title, and on the written
  title's qualifier words.
- The word list and the qualifier/naked patterns live in `proposal_quality`
  (`album_names_source_version`, `title_qualifier_names_source_version`), shared with
  `_full_auto_source_version_conflict`.
- `AutomationService._written_twin_checks(record, twin, path)` runs both the version changes and
  the value doubts, for `_full_auto_written_twin_selection` and for `lookup_written_twins`.

</details>

<details>
<summary><strong>Artist spelling identity</strong></summary>

`domain/artist_names.py` holds the pure rules:

- `artist_spelling_key`: the identity that is safe for automatic unification;
- `loose_spelling_key`: also folds diacritics; review only;
- `repair_lookalikes` / `has_lookalikes`, `split_featured_credit`, `split_accompaniment`,
  `variant_kinds`, `featured_target`;
- `choose_canonical`: chooses in the order override, Plex agent-matched title, MusicBrainz,
  majority, and reports `needs_decision` and `keep_separate`.

The canonical-source setting is `artist_name_canonical_source` (Settings).

</details>

<details>
<summary><strong>The artist-name model</strong></summary>

`application/artist_names.py` reads the inventory once (`read_library_spellings`, the manual lane
excluded), the research evidence (`read_research_evidence`: one read of the current MusicBrainz
candidates, then the chosen recordings' first artist identity extracted in SQL) and the alias graph
(`read_alias_graph`). `build_model` returns an `ArtistNameModel`: identities (`IdentityAnalysis`
with the decision, spellings, variants, Plex items and distinct file counts), executable targets
and review targets. `plan_file` gives one file's artist-field plan for the chosen classes. The Plex
side comes from `PlexClient.list_artists_page` / `list_artists` (`PlexArtist.album_count`).

Tests: `tests/unit/domain/test_v0746_artist_name_rules.py`,
`tests/unit/application/test_v0746_artist_name_model.py`.

</details>

<details>
<summary><strong>Artist-name authority</strong></summary>

`db/artist_name_repository.py` holds `ArtistNameAuthorityStore` (overrides and recorded
spellings; `canonical_for_key` is what writes read), `ArtistNameEventStore` (the append-only
journal, see "Append-only journals" under [Database, migrations and
retention](database.md)) and `record_unify_decision` (the approved
`artist-names` decision that authorizes one unification write; see "Transaction-only
providers" under [Review, reviewer decisions and History](review-and-history.md)).
Tests: `tests/unit/db/test_v0746_artist_name_authority_schema.py`.

</details>

<details>
<summary><strong>Fingerprints after a closing decision</strong></summary>

`LibraryProcessingService` skips the fingerprint stage for a record whose decision closes research
(`_decision_closes_research`), because `attach_fingerprint` resets the current run.

</details>

<details>
<summary><strong>MusicBrainz ids on identity references</strong></summary>

- `IdentityRef.musicbrainz_ids` comes from `IdentityAnalysis.musicbrainz_ids` and the decision's
  id (`IdentityResolver._resolve`); the tracks' `artist_ids` (the alias graph) count too. The Plex
  artist merge's spelling choice reads them (see "Merge spelling for several agent
  matches" under [Plex](plex.md)).
- Tests: `tests/unit/application/test_v0768_identity_musicbrainz_ids.py`.

</details>

<details>
<summary><strong>Credited names</strong></summary>

- One artist credited under a joint-looking name is not a joint credit. Example: MusicBrainz
  credits a War release to War alone, under the credited name "Eric Burdon & War"; the file's
  MusicBrainz id is right, the album artist keeps the credited name and Plex shows the artist's
  own name.
- `domain/joint_credit_ids.credited_name(album_artist, stored_ids, credits, plex_artist=)` returns
  a `CreditedNameDiagnosis` (code `credited_name`; `album_artist`, `artist_id`, `credited_name`,
  `artist_name`, `source`, `plex_artist`) when one of the credits names a stored id with the whole
  album artist as its credited name, else None. A credit that names every member separately
  ("Eric Burdon" + " & " + "War") is a joint credit (`full_credit_ids`), never this.
- `automation/joint_credit_ids.JointCreditIdsOperations(service, max_lookups=)`: a `_credit` memo
  (each entity's credit once per call; None: not answered), `credited_name_of`, `CREDIT_ENTITIES`
  (`release`, `release-group`, `recording`, read in that order after the research store's
  recording payload) and `classification`. Past `max_lookups` online lookups only cached answers
  are used. `MusicBrainzArtistProfileGateway.artist_credit` accepts `release-group`.
- `plex.check`: `plex_check_operations._joint_credit_diagnoses` is an instance method returning
  `(reads, credit_lookups)`, bounded by `MAX_CREDIT_LOOKUPS` (500). Setting
  `plex_check_credited_names`: `accept` (default; the album-artist difference counts as accepted,
  synchronized when nothing else differs) or `report` (a difference with `id_diagnosis`
  `credited_name`). Either way the file is left out of the resync, which cannot hold:
  `left_out_reason` / `LEFT_OUT_MESSAGES` fill the resync preview's `left_out`.
- Tests: `tests/unit/automation/test_v0800_credited_names.py`.

</details>

<details>
<summary><strong>Non-act tails and the single-artist check</strong></summary>

- `domain/joint_credit_ids.is_non_act_tail(part)` and `joint_acts(name, non_act_tails=True)`: a
  possessive or generic tail ("His Orchestra", "Her Orchestra", "Family", "Friends", "The Gang")
  names no act of its own, so "Percy Faith and His Orchestra" is one act. Setting
  `joint_credit_non_act_tails`: `not_acts` (default) or `split` (the tail counts as an act).
- `MusicBrainzArtistProfileGateway.search_artists`: before a credit is called joint, a MusicBrainz
  artist whose name or alias is the whole credit is looked up (cached; "Neil Young & Crazy Horse"
  is one artist). When the stored id is that artist the file is single-act, with or without a
  release or recording id. Setting `joint_credit_single_artist_check`: `artist_search` (default)
  or `off`; online lookups follow `joint_credit_ids_lookups`.
- `automation/joint_credit_ids.CreditRules` (`non_act_tails`, `single_artist_check`; built by
  `CreditRules.of(settings)`) is what `library.joint_credit_ids.audit`, `.preview` and
  `plex.check` apply. `SINGLE_ACT_REASONS` words why a joint-looking credit is one act
  (`NON_ACT_TAIL`, `ARTIST_NAME`: the stored id's artist is named the whole credit,
  `ARTIST_ALIAS`: it carries the whole credit as an alias); `SINGLE_ARTIST_CHECKS` lists what the
  whole-credit search found (`single_artist`, `other_artist`, `no_single_artist`, `not_cached`,
  `unavailable`, `off`).
- Tests: `tests/unit/automation/test_v0801_joint_credit_names.py`.

</details>

<details>
<summary><strong>Missing-fingerprint runs</strong></summary>

- `automation/fingerprint_runs.py` `MissingFingerprints.run`:
  - selection: `InventoryRecordModel` rows by `fingerprint_state`; `paths` by
    `normalized_path IN` chunks of 500; `roots` by prefix; `skip_folder_entries` /
    `skipped_by_folder` apply `fingerprint_skip_folders`;
  - the fpcalc check;
  - per chunk, `_admit` (`service.activity.begin("library.fingerprint", transport=OPERATION,
    arguments={"paths": chunk})`; a `LaneUnavailableError` waits
    `wait_for_change(LANE_WAIT_SECONDS)`; the write gate stops the run), then a
    `ThreadPoolExecutor` over `FingerprintService.fingerprint_file`.
- Run spec `library.fingerprint.missing`: hooks `items`, no item list, stops between items,
  resumes `all`. The operation itself is in no lane (not in `RESEARCH_OPERATIONS`; its effect
  writes the database).
- Settings `fingerprint_skip_folders`, `fingerprint_run_chunk_size` (16-1000, default 256),
  `fingerprint_run_workers` (1-8, default 8 since 0.8.36; 3 before); desktop `ui/fingerprint_run_settings.py`;
  informationals in `ui/setting_details/providers.py`.
- Test: `tests/unit/automation/test_v0787_fingerprint_missing.py`.

</details>

<details>
<summary><strong>Identification's album-choice policy</strong></summary>

- `release_policy.IDENTIFICATION_ALBUM_CHOICE_POLICY` is
  `AlbumChoicePolicy(single_much_later_album="later_album")`: Identification's fingerprint album
  witnesses (the AcoustID path) still count a much later album of a single's recording, unlike
  research's default single-over-much-later-album rule.

</details>

<details>
<summary><strong>The MusicBrainz mirror</strong></summary>

- `providers/http.py`: `LocalMirrorOrigin` (with the pinned plain-HTTP handler),
  `UrllibTransport(mirror=)`, `JsonHttpClient(mirror=)`. `MusicBrainzGateway(base_url=)` applies
  the one-request-per-second rule only to musicbrainz.org.
- `provider_runtime.musicbrainz_web_service` / `musicbrainz_http_client` build every MusicBrainz
  client; the linked Discogs and Fanart.tv lookups take the same base.
- Settings `musicbrainz_mirror_url`, `musicbrainz_mirror_requests_per_second` (both
  machine-local); rows in `ui/provider_rate_settings.py`.
- Test: `tests/unit/providers/test_v0778_musicbrainz_mirror.py`.

</details>

<details>
<summary><strong>Mirror fallback and mirror health</strong></summary>

- `providers/musicbrainz_mirror.MirrorFallbackClient`: the mirror's JSON client with the public
  service or a bounded wait behind it. It is a `JsonHttpClient` subclass for the gateways that
  take one; every public member is its own (requests go through the wrapped clients), so it never
  calls `JsonHttpClient.__init__`. `mirror_unavailable` classifies a failed mirror request.
- `provider_runtime.musicbrainz_http_client` wraps the mirror's client;
  `musicbrainz_mirror_client` is the status probe's client; `_MIRROR_FALLS_BACK` covers the
  research breakers.
- `application/musicbrainz_mirror_health.TRACKER` (one `MirrorHealthTracker` per process) hears
  every mirror request's outcome and the status probe's: answered (anything but a transport
  failure, the breaker's cooldown or HTTP 500/502/503/504) or not; each request the public service
  answered instead (`musicbrainz_mirror_fallback` = `public_rate_limited`) and each wait (`wait`).
  Its state is saved to `musicbrainz-mirror-health.json` in the data folder on each change of
  state, so an outage that outlives a restart keeps its start. `snapshot` says `ok`,
  `unavailable` (`long_outage` after `musicbrainz_mirror_alert_minutes`) or `unknown`, with the
  shared breaker's cooldown and next steps, for `system.status`.
- Settings: `musicbrainz_mirror_fallback`, `musicbrainz_mirror_wait_seconds`,
  `musicbrainz_mirror_health_check_minutes`, `musicbrainz_mirror_alert_minutes`.

</details>

<details>
<summary><strong>Fingerprint decode fallback</strong></summary>

- `audio/fingerprint.py` `ChromaprintAdapter.fingerprint_decoded` decodes with ffmpeg
  `-err_detect ignore_err` when fpcalc stops early.
- `application/fingerprint_service.py`: `fingerprint_is_short`, `_decoded`,
  `configure_decode_fallback` (called at every adapter construction site; the test seams are
  kept). Setting `fingerprint_decode_fallback`.

</details>

<details>
<summary><strong>Fingerprint engine version, unreadable audio and its removal</strong></summary>

- `application/fingerprint_service.FINGERPRINT_ENGINE_VERSION` (2) is recorded with every attempt
  (`InventoryRepository.mark_fingerprint_failed_if_current`,
  `IdentificationWorkRepository.attach_unavailable_fingerprint` / `attach_fingerprint`'s
  `engine_version`; migration `0090_fingerprint_failures`); `is_outdated_failure` (failed, older
  or no version) drives `fingerprint_retry_outdated_failures` in `automation/fingerprint_runs`
  (`retry_outdated`), `AutomationService._refingerprint_outdated` (identify and deep research) and
  `LibraryProcessingService._fingerprint_due`. Bump the constant whenever the fallback chain
  improves.
- `audio/unreadable_audio.py`: `sniff_unreadable` / `sniff_bytes` (ASF encryption objects, MP4
  protected sample entries, zero-bodied MPEG frames, text, `MZ`, Jet databases or unknown bytes
  behind an ID3 tag), `decode_facts` (ffmpeg's error-tolerant decode streamed: seconds and digital
  silence) and `classify_failure`; `FingerprintService` classifies an audio failure through an
  injectable `classifier` (`default_failure_classifier`). `domain/unreadable_audio.py` holds the
  kinds, labels and plain sentences (`kind_text`); `domain/source_damage` renders the findings.
- `application/audio_integrity.py` (v9): `_unreadable_sample_findings`,
  `_unreadable_structure_findings`, `_recorded_failure_finding`; `audit_version_current` takes the
  record's `fingerprint_failure_kind`.
- `automation/unreadable_operations.UnreadableOperations`: `list_files`, `preview`, `execute`;
  `name_agreement` (a file name's title against the title tag); the backup check reuses
  `AudioRepairOperations.backup_preview`; the carries reuse `DuplicateUserDataOperations`
  (`_plan_plex`, `apply`, `undo_entries`) and the removal `execute_library_delete`
  (`successor_paths`, `event_details`).
- Desktop: `application/unreadable_files.health_fingerprint_failures` (Home's two lines; since 0.9.9
  also `unread` and `never`, the files whose audio nobody read),
  `ui/unreadable_files_dialog.py`, `ui/unreadable_flow.py`, `ui/v08xy_settings.py`,
  `ui/about_dialog.py` (Help > About: the GPL-3.0-or-later notice, `beatneat.LICENSE_NOTICE`).
- `domain/content_class.personal_markers(..., name_words=)` and `untagged`
  (`content_personal_name_words`).

</details>

<details>
<summary><strong>Clips too short to fingerprint and containment</strong></summary>

- `FingerprintState.TOO_SHORT` and `fingerprint_service.is_too_short_to_fingerprint`
  (`domain/content_class.TOO_SHORT_TO_FINGERPRINT_SECONDS`): Chromaprint cannot fingerprint a clip
  under 3 seconds, which is no failure. Migration `0077_cleared_fields_regroup` turns such rows
  recorded `failed` (with the source-bound `unavailable` anchor) into `too_short`.
- Containment: `domain/chromaprint.contained_bit_error_rate` and
  `FingerprintComparison.min_overlap` / `containment` find the longer copy a short clip lies in;
  threaded through `library_copies` and its callers (`AlbumChoicePolicy.short_clip_containment`).
  Without containment a comparison needs 30 s of overlap, so a clip under
  `library_copies.SHORT_CLIP_SECONDS` (30 s) could not be compared with a longer copy.
- Settings: `fingerprint_too_short`, `fingerprint_short_clip_containment`.

</details>

<details>
<summary><strong>Fingerprint comparison: alignment, segments and windows</strong></summary>

- `domain/chromaprint.aligned_bit_error_rate`: exact up to `MAX_ALIGNMENT_ITEMS` (81 items, about
  10 s), then every offset on a 1-in-8 sub-sample with the best three refined; `offsets_scored`.
  `FingerprintComparison.raw_bit_error_rate` keeps the unaligned rate.
- `library_copies.fingerprint_comparison(alignment_seconds=)` uses a digest-keyed LRU cache; the
  copies' length window widens with the alignment. Setting `fingerprint_alignment_max_seconds`.
- `domain/chromaprint.segmented_bit_error_rate` serves `approved_longer_copy_no_fingerprint` (an
  approved copy 4-6 s longer than its twin with no fingerprint match is a radio or tape rip and
  writeable).
- `domain/chromaprint.window_compare`: the first fingerprint in windows of `window_items` (about
  15 s), each aligned at its best offset anywhere in the second; returns the `WindowComparison`
  class, or None with fewer than `min_windows` windows. Used by
  `contradiction_evidence.pair_identity(window=)`, `hold_memory.HoldMemory(window_compare=)` and
  research's near-match checks. Setting `fingerprint_window_compare`.

</details>

<details>
<summary><strong>Fingerprint runs for deferred stale rows</strong></summary>

- `automation/fingerprint_runs.py`: `deferred_stale` selects the rows
  `library.deep_research.deferred` lists because their fingerprint went stale or is missing (it
  takes no `paths`); `va_first` orders the Various Artists rows (album artist Various Artists, or a
  "Various Artists" folder) first. The result's `next_step` names `library.deep_research` with
  `complete_deferred`.

</details>

<details>
<summary><strong>Non-music content classes</strong></summary>

- Pure rules in `domain/content_class.py` (`classify`, `plan_groupings`, `GroupingPolicy`,
  `keywords_for`, `TOO_SHORT_TO_FINGERPRINT_SECONDS`); the audio's speech share and test-signal
  shape in `audio/content_signal.py`.
- The auditor `application/content_classes.py` (`ContentClassAuditor.audit` / `groupings`;
  `library.content_classes.audit` / `.groupings`); `personal_recording_reasons` serves library
  processing and identify (personal recordings stay out of research).
- Source years come from `WikidataGateway.source_first_year`.
- Settings:
  - `content_class_detection` (*Non-music content*);
  - `content_grouping_shape` (*Non-music grouping shape*), `content_grouping_min_clips`;
  - `content_grouping_date` (*Non-music grouping date*);
  - `content_comedy_genre` (*Comedy genre*);
  - `content_unidentified_artist` (*Unidentified sound bites*);
  - `content_no_artist_credit` (*[no artist] sound-effects releases*);
  - `content_personal_recordings` (*Personal recordings*);
  - `content_clip_credit` (*Film and TV clip credit*).
- Rule-conflict decisions `content_album`, `content_credit`, `content_date`, `genre` and
  `_CONTENT_PAIRS` live in `application/rule_conflicts.py`.

</details>

<details>
<summary><strong>The speech add-on</strong></summary>

- `application/content_speech.py`: the hook `SpeechTranscriber`; `SpeechSettings.of(settings)`;
  `LocalWhisperTranscriber(settings, loader=...)` (tests pass a fake engine factory) opens models
  with `local_files_only`, so nothing is downloaded unless the machine-local
  `content_speech_model_download` is `allow`. One loaded model per (model, device, compute type,
  threads) is kept in `_ENGINES`; `speech_status` backs `library.content_speech.status` (a GET
  route).
- The pyproject extra `speech` = faster-whisper 1.2.1 and `av>=11,<19` (PyAV 19 removed
  `metadata_errors`, which faster-whisper 1.2.1's `decode_audio` passes). The extra's packages live
  in `uv.lock`; an install that wants speech runs `uv sync --frozen --extra speech`.
- Machine-local settings: `content_speech_recognition`, `content_speech_model`,
  `content_speech_device`, `content_speech_compute_type`, `content_speech_cpu_threads`,
  `content_speech_model_download`.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Audio formats, conversions and repairs](audio-formats-conversions-and-repairs.md) · Next: [Deep Research and the release engine](deep-research.md)
