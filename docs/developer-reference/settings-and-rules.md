# Settings, curation rules and profiles

**[Developer reference](../developer-reference.md)** · Previous: [Library audits](library-audits.md) · Next: [Automation service and transports](automation-service.md)

`config.UserSettings` holds every setting; `ui/setting_details/` explains each one;
`application/settings_profile.py` exports and imports portable profiles;
`application/rule_conflicts.py` reports rules that contradict each other.

The desktop and terminal read effective choices through `db/unread_settings.py`. The
`settings.get` and `settings.update` operations include read-only `_unread_settings` when
a saved choice could not be read. Its four lists contain setting names only. `careful` and
`default` identify temporary choices. `partial` means only the readable parts are in use.
`kept_lists` names lists whose earlier contents remain in a separate database row.
The repository keeps those notices in `user-settings-unread-marks-v1` and the original
text in rows prefixed with `user-settings-unreadable-v1:`. Neither grants permission.
An explicit choice clears the notice even when it matches the temporary value. Other
saves preserve unread settings. A damaged MusicBrainz mirror forces lookups off. To
choose the public service in `settings.update`, send `musicbrainz_enabled` as true and
`musicbrainz_mirror_url` as null or empty in the same request. The previous address is
kept separately. A switch alone leaves MusicBrainz off and returns a warning.

[Trust tags by folder](../user-guide/scanning-and-the-library.md#trust-tags-by-folder)
uses the machine-local `trusted_tag_folders` list. The v118 profile keeps the receiving
computer's paths. `domain/folder_trust.py` matches scanned path components without disk
access. It stamps only affected songs for Deep Research. Review projects the current rule
when reading proposals, including saved research. The same approval warning protects bulk
approval and Full Auto. A manual decision keeps its existing authority. Plex comparison
binds the rule to the preview and suppresses clearing, and conflicting trusted covers
wait for a person. [Automation example](../automation/plex.md#plex-comparison-and-synchronization).

The Writes panel uses `application.settings_presets.write_safety_changes` with the validated
Settings draft. The read-only `settings.presets` operation uses the same function with saved
values. Only protective changes on its allowlist may be suggested. Keep the profile key,
permissions, credentials, pinned decisions, recovery location and unrelated edits intact.
The panel checks the draft again before staging, updates only the affected editor groups
and uses normal Save validation. A stale preview refreshes without staging.

`ui.write_safety_panel` reads the change tracker's draft and the existing recovery proposal.
It calculates active caps through `effective_recovery_limits` without measuring the disk
or reading the library. The links open the original fields, including deferred editors.
The safety preview adds no stored field to profile v118.

Profile v118 carries `write_confirmation_policy`. Earlier profiles preserve the local choice.
`ui.write_questions` handles optional desktop questions. With `current`, the three existing
switches still govern Apply and Rename, cover writes and Full Auto resumes. Other modes ask
for all three except for in-place Review edits with a retained copy and no warnings.
`significant` permits only a single song. `approved` also permits an explicit selection.
The worker compares each manual decision ID before renewal with the one on its manifest.
A changed value or a bound execution snapshot forces renewal and a new question.
Review resolves the file selection before asking. A numbered destination or low recovery
space forces the final confirmation even with immediate Apply. Cover writes show the
space warning for the chosen tracks in their confirmation.
`always` makes no exceptions. Server previews and execution authority remain mandatory.

Full Auto's recovery response (`full_auto_recovery_response`) travels with v118.
Older profiles preserve it. `secondary_recovery_directory` stays on the writing computer.
The default `current` preserves the desktop's one-run ceiling offer. The other responses use
`automation.full_auto_recovery` with the complete selection's estimate, including companions.
Only an explicit `secondary` choice can rebuild the plan under another root. Its directory
identity, path and primary location enter the confirmation. The scoped settings expire on exit.
Execution rechecks capacity and still uses the normal reservations, verified copies and journal.
The desktop retains the pending paths across a pause and opens cleanup only after worker release.
Automation callers preview the pending paths again and request any cleanup preview separately.

<details>
<summary><strong>Lossless conversion settings</strong></summary>

The lossless conversion settings are `lossless_conversion_enabled`,
`lossless_conversion_replace_originals` and `flac_compression_level` (portable) and
`ffmpeg_executable` (machine-local), on Settings > Audio and formats > Formats and conversion.

</details>

<details>
<summary><strong>Setting keys by area</strong></summary>

- Naming: `artist_name_canonical_source`, `filename_max_characters`, `filename_max_utf8_bytes`,
  `path_length_limit`.
- Safety: `journal_tag_before_state`, `rehearse_tag_writes`, `isolate_failure_class`,
  `credits_restore_genres`, `credits_restore_id3v1_comment`, `comment_frames_restore_trailer`
  (`ui/write_safety_settings.py`).
- Library: `library_statistics_retention` (`ui/library_statistics_settings.py`),
  `approve_values_without_research`, `duplicate_copies_location_priority`
  (machine-local), `duplicate_copies_quality_order`, `duplicate_copies_duration_tolerance_seconds`,
  `duplicate_copies_required_proof`, `duplicate_copies_carry_metadata`,
  `duplicate_copies_max_hashed_gb`, `duplicate_copies_album_scope`,
  `duplicate_copies_prefer_fitting_folders`, `duplicate_copies_keep_whole_albums`,
  `full_auto_reviewed_cover_on_held_tracks`.
- Automation access: `automation_token_file_enabled`, `automation_token_file` (machine-local),
  `automation_playback_token_enabled`, `automation_playback_token_file` (machine-local),
  `automation_client_retry_seconds` (`ui/automation_access_settings.py`).
- Plex (Integrations): `plex_read_retry_attempts`, `plex_read_retry_seconds`,
  `artist_unify_plex_sync_all_fields`, `plex_scan_progress_wait_seconds`,
  `plex_scan_wait_max_seconds`, `plex_artist_repair_lock_titles`,
  `plex_artist_repair_unmatch_contradicting`, `plex_artist_repair_refile_tracks`,
  `plex_artist_repair_joint_credits`, `plex_artist_merge_require_canonical_tags`,
  `plex_artist_merge_agent_match_canonical`.
- Artwork: `artwork_include_linked_discogs`, `reviewed_cover_caa_large_original`,
  `cover_retry_verification`.
- Throughput (`ui/throughput_settings.py`, informational texts in
  `ui/setting_details/throughput_0794a.py`): `tranche_gate_counts`, `tranche_pilot_auto_continue`,
  `tranche_plex_outage`, `tranche_post_write_audits`, `tranche_retry_round`,
  `full_auto_plex_tail`, `full_auto_preview_identity_reuse` (values in [Full Auto, tranches, batches
  and operation runs](full-auto-and-runs.md)), plus the two
  artwork settings above.

</details>

<details>
<summary><strong>Rules without a setting</strong></summary>

A reviewed cover (an explicit per-file `artwork_choices` entry) always wins over keeping an
album's current cover; there is no setting for it.

</details>

<details>
<summary><strong>Location priority validation</strong></summary>

`duplicate_copies_location_priority` is machine-local and validated in `config`
(`domain/duplicate_copies.validate_location_priority`; `*` stands for `OTHER_FOLDERS`).

</details>

<details>
<summary><strong>Profile schema of these settings</strong></summary>

Settings profiles exclude a new field from the portable list of the previous schema, so an older
profile imports without it. `_V25_MACHINE_LOCAL_FIELDS` is the machine-local list v19-v25 profiles
recorded as `preserved_on_import`; `_V28_PORTABLE_FIELDS` is what v28 profiles hold; v58 is
`_V57_PROFILE_SCHEMA` plus `V0794A_PROFILE_FIELDS` and `V0794B_PROFILE_FIELDS`
(`_V57_PORTABLE_FIELDS` excludes both). `tests/unit/application/test_settings_profile.py` follows
the current schema. Details in [Settings-profile
schema](../developer-guide.md#settings-profile-schema).

`lastfm_enabled` stays portable. `SettingsProfileService.comparison_settings` reads the saved
value for comparisons. `preview_document` validates the complete document and leaves Last.fm
covers off when the incoming profile would enable them. It lists this exception in `warnings`
while retaining all other valid changes. Both named and portable loads recheck under the
settings write lock. The same transition through `settings.update` refuses the whole update.
Only desktop Settings can request the [Last.fm confirmation](../user-guide/providers-and-accounts.md#lastfm-covers).
No automation client can confirm it on a person's behalf.

</details>

<details>
<summary><strong>Settings that gate code paths</strong></summary>

- Several settings switch a code path off wherever it runs: `embed_artwork` (default off; the
  apply confirmation and `_build_artwork_plan`), `plex_refresh_metadata` (artwork reconciliation
  after a sync), `reviewer_decisions_close_research` (research after a decision),
  `musicbrainz_enabled` (the artwork discovery gateways), `reduced_motion` (the desktop's effects)
  and `diagnostics_enabled` (the diagnostic log file `beatneat.jsonl` in the log folder, and
  with it every `diagnostic_event`). Each is described under its topic.

</details>

<details>
<summary><strong>Setting informationals</strong></summary>

- `src/beatneat/ui/setting_details/` holds one `SettingDetails` per `UserSettings` field
  (`model.py`: `decides`, `options` (`SettingOption(name, effect, value)`; helpers `on`, `off`,
  `choice(value, name, effect)`, `level`), `default`, `interactions`, `when_to_change`, `safety`,
  `title` for two settings sharing a row), one module per group of Settings rows (for example
  `library_general`, `library_decisions`, `library_duplicates`, `providers` (Fingerprinting and
  Providers), `naming`, `artwork`, `integrations_plex`, `integrations_artists`, `safety`,
  `appearance`, `album_choice`, `v0800`, `v0801`), merged into `SETTING_DETAILS` (a field defined
  twice raises). Texts are plain sentences; a backtick span renders as code.
- `SettingReference.details` / `.topic` (`ui/documentation_business_logic.py`) expose them;
  `governs` stays the one-line summary.
- Rendering (`ui/setting_details/render.py`): `details_html` (Qt rich text), `details_plain` (the
  search and accessible descriptions), `details_markdown` (the document); the footer names the
  location, the key and whether settings profiles carry it (from
  `application/settings_profile._MACHINE_LOCAL_FIELDS`).
- Documentation: `SETTINGS_DETAILS_SECTION` ("Settings in detail", anchors
  `settings-details/<group>`) follows the business-logic section: per Settings group a
  `DocHeading` and a `DocCollapsible`, the settings in the order the group shows them
  (`group_references`). `docs/business-logic.md` "Settings in detail" between the `settings-details`
  markers is generated by `scripts/settings_details.py` (`--write`, `--check`).
  `system.capabilities` declares the desktop-only `settings.details_info`.
- Desktop presentation: see "Setting info buttons" under [Desktop UI](desktop-ui.md).

</details>

<details>
<summary><strong>Adding a setting</strong></summary>

- In order: the field in `config.UserSettings` and its `_ref` row in
  `ui/documentation_business_logic.py` (its tab key names the form that builds the row); a
  `SettingDetails` under `ui/setting_details/` (every `Literal` value a `choice`, a switch `on`
  then `off`); its line in `ui/settings_layout.SETTINGS_SPLIT` (group section, `E` or `A`); the
  control read in `SettingsForm.settings_from_controls` and set in `_set_settings_controls`; then
  `uv run python scripts/settings_details.py --write`.
- Settings profiles carry every field that is not in `settings_profile._MACHINE_LOCAL_FIELDS`.
  New portable fields form a new schema: a `V..._PROFILE_FIELDS` set, with the previous schema's
  `_V<N>_PORTABLE_FIELDS` derived as the newer portable fields minus that set (see
  [Settings-profile schema](../developer-guide.md#settings-profile-schema)).
- A setting that changes what Review shows belongs in `REVIEW_QUEUE_SETTINGS` or
  `REVIEW_ROW_SETTINGS` (see "What a settings save refreshes" under [Desktop UI](desktop-ui.md)).
- `tests/unit/test_setting_details.py` names a field without details and checks the parts, the
  values, shared-row titles and the document; the desktop info button needs no code
  (`tests/ui/test_v0771b_setting_info.py`).

</details>

<details>
<summary><strong>A control gives back the stored value</strong></summary>

- A setting changes only when a person changes it. `ui/settings_deferred.DeferredSettingsGroup`
  keeps what its editors read back right after they were filled (`ui/exact_values.ShownValues`);
  an editor that still reads the same gives the stored value itself. A new group added with
  `_add_settings_group` needs nothing for this.
- Fill a field with decimals through `exact_values.show_number`: it shows every decimal of the
  stored value. Never round in `values()`. A size shown in whole GiB uses `show_gib` and its own
  `ShownValues` (`RecoveryLimitSettingsGroup.max_bytes`).
- A list of folders or names has one entry per line (`show_lines`, `entered_lines`). A setting that
  keeps several names in one text uses `domain/name_lists` (`split_names`, `join_names`):
  `A, B` as every version saved it, or one name per line once a name holds a comma or a semicolon.
- `tests/ui/test_v0910_settings_truth.py` opens every editor with values between two steps, saves
  one other setting and compares all of them.
- Contradicting rules are looked for in the merged document, under the settings write lock, in
  every save of the window (`SettingsForm.persist_and_activate_settings`, `save_setting_changes`).

</details>

<details>
<summary><strong>Retired settings</strong></summary>

- `config.RETIRED_SETTINGS` maps a retired field to its replacement
  (`reviewer_decision_stale_holds` -> `reviewer_decision_stale_route`).
  `UserSettings._retired_settings` (a `mode="before"` model validator) drops retired fields from
  saved documents; `update_settings` refuses them by name;
  `settings_profile._retired_profile_values` maps them for the profile schemas that named them
  (`_STALE_HOLDS_PROFILE_SCHEMAS`: v34, v35).

</details>

<details>
<summary><strong>Machine-local credential references</strong></summary>

- `github_credential_ref` (end of `config.UserSettings`, validated by
  `UserSettings._validate_github_reference`) is in `settings_profile._MACHINE_LOCAL_FIELDS`;
  `_PRE_GITHUB_MACHINE_LOCAL_FIELDS` is accepted as `preserved_on_import` for every schema, so the
  field needed no schema change. `test_settings_profile.py` pins it (`_V0772C_MACHINE_LOCAL`).

</details>

<details>
<summary><strong>Informationals and examples</strong></summary>

- `ui/setting_details/model.py` `SettingDetails.example` is rendered under `EXAMPLE_HEADING`.
  Every album-choice rule's informational has an example (`ui/setting_details/curation_rules.py`,
  `album_choice.py`, `release_rules.py`, `accuracy_engine.py`, `accuracy_evidence.py`, and
  `naming.py` for `featured_artist_policy` and `featured_artist_join_style`).
- Reference rows for each rule family are in `ui/documentation_business_logic.py`; the docs
  contract for `docs/album-choice-rules.md` is under [Deep Research and the release
  engine](deep-research.md).

</details>

<details>
<summary><strong>The settings-profile schema chain</strong></summary>

- Each schema has a `_V<N>_PROFILE_SCHEMA` constant and a `_V<N>_PORTABLE_FIELDS` tuple built by
  removing the newer field set(s) from the next newer list; for example `_V51_PORTABLE_FIELDS`
  removes both `V0788A_PROFILE_FIELDS` and `V0788B_PROFILE_FIELDS` from `_V52_PORTABLE_FIELDS`,
  because both sets arrived with v52. v42 is unused.
- Machine-local fields (`_MACHINE_LOCAL_FIELDS`) are preserved on import. Adding a machine-local
  field changes no portable field, so the schema stays; profiles recorded the then-current
  `preserved_on_import` list, which is kept (`_PRE_TAKEOVER_MACHINE_LOCAL_FIELDS` before
  `V0780_MACHINE_LOCAL_FIELDS`; `_PRE_MIRROR_MACHINE_LOCAL_FIELDS` before
  `musicbrainz_mirror_url` and `musicbrainz_mirror_requests_per_second`), and such a profile is
  accepted with either list.

</details>

<details>
<summary><strong>Settings-profile schema versions</strong></summary>

- `application/settings_profile.py` keeps one field-set constant per settings block
  (`V0799_PROFILE_FIELDS`, ...). An older profile is validated against `_V<N>_PORTABLE_FIELDS`,
  each derived from the next newer list minus the fields that version added (for example
  `_V61_PORTABLE_FIELDS` is `_V62_PORTABLE_FIELDS` without `V0798A_PROFILE_FIELDS` and
  `V0798B_PROFILE_FIELDS`). One schema version may hold several field sets.
- Machine-local fields live in `_MACHINE_LOCAL_FIELDS` and are kept on import
  (`preserved_on_import`). Each addition has a `V..._MACHINE_LOCAL_FIELDS` set and a
  `_PRE_..._MACHINE_LOCAL_FIELDS` list (the preserved list older profiles recorded), so an older
  profile's preserved list is accepted without the new field.
- `test_settings_profile.py` holds a portable list per schema that several field sets share
  (`_V0796_PORTABLE`, `_V0797_PORTABLE`, `_V0798_PORTABLE`) and a test that the one schema holds
  every setting of those sets (`test_one_v60_profile_schema_holds_every_v0796_setting`,
  `test_one_v61_profile_schema_holds_every_v0797_setting`,
  `test_one_v62_profile_schema_holds_every_v0798_setting`).

</details>

<details>
<summary><strong>Album-choice policy and the research stamp</strong></summary>

- Every album-choice rule's setting maps to an `AlbumChoicePolicy` field
  (`provider_runtime.album_choice_policy`) listed in `ALBUM_CHOICE_RESEARCH_FIELDS`, so a
  non-default value changes the research stamp.
- New settings blocks go into `config.py` in a block of their own (for example the block after
  `stale_frames_rewrite_consolidate`), with desktop rows, informationals and reference rows (see
  [Desktop UI](desktop-ui.md)).

</details>

<details>
<summary><strong>Field write policies</strong></summary>

- `domain/field_policies.py`: `FieldPolicies`, `Evidence` (certain recording and release
  bands), `decide` (kept fields, the album's date kept with it, the hold), `kept_values`.
- `application/field_policies.py`: `decision_for` (the application's comparison and junk
  genres), `write_refusal` and `manifest_refusal` (the Apply preview, `field_policy`),
  `operation_refusal` (the batch writers: Never change and Fill only if empty).
- Applied in `db/review_repository.py` (the queue projection, `_with_field_policies` for every
  approval, `FieldPolicyHold`), `AutomationService.approve` (`_field_policy_locks_for`, decided
  before the write transaction), `_predicted_write_refusal`, `_build_bulk_plan`, Full Auto's
  planned write, `automation/isolated_writes._field_policy_refusals`, and the desktop's Review
  locks and Apply preflight.

</details>

<details>
<summary><strong>Rule conflicts and precedence</strong></summary>

- `application/rule_conflicts.py`: `RULES` (each `Rule` keyed by an internal identifier that
  stays inside the code), `PRECEDENCE` (`PrecedenceTier`s per decision, earlier wins), `_PAIRS`,
  `_spelling_conflicts`, `detect`, `check_update`, `conflict_report`, `rule_conflict_evidence`.
  `detect` iterates `(*_PAIRS, *_NINTH_SET_PAIRS, *_CONTENT_PAIRS, *_V0797A_PAIRS)` (48 pairs).
- Every document and text the module returns names a rule by its name
  (`domain/curation_rule_names.RULE_NAMES`, what the desktop shows; `Rule.name`,
  `PrecedenceTier.rules`) and its setting key. `test_v0836_rule_names.py` keeps every name equal
  to the desktop's.
- `settings.conflicts` returns `AutomationService.rule_conflict_report`
  (`rule_conflicts.conflict_report`); `settings.update` runs `rule_conflicts.check_update`.
  Settings `rule_conflict_evidence`, `rule_conflict_updates`.
- A new rule that can disagree with another needs a `Rule`, a place in `PRECEDENCE` (the table in
  docs/album-choice-rules.md "Rule precedence" must equal it: `test_v0795_rule_conflicts.py`)
  and, when the settings can make two rules disagree, a `_Pair` with a real example.
- Decision-time evidence: `fifth_set_rulings.with_rule_conflict` and
  `deep_research_service._with_rule_conflict`.
- The content rules add the decisions `content_album`, `content_credit`, `content_date` and
  `genre` (`_CONTENT_PAIRS`).

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Library audits](library-audits.md) · Next: [Automation service and transports](automation-service.md)
