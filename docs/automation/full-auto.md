# Full Auto, batches and tranche jobs

**[Automation](../automation.md)** · Previous: [Review and Apply](review-and-apply.md) · Next: [Artwork and covers](artwork-and-covers.md)

Full Auto prepares, decides, approves and writes a batch on its own, within the rules below; planned
batches and tranche jobs run it at library scale.

With `fill_missing_song_artists` enabled, check `song_artists_note` in the preview
and `song_artists` on applied results. The [artist list](review-and-apply.md)
can change only alongside an existing tag write. A different or unclear list stays
as it is without adding a Review hold. Replacements and removals keep the original for Undo.

With `song_artists_id3v24` on as well, a file with ID3v2.3 that gets a list changes to ID3v2.4.

- `library.full_auto.plan` counts these files in `tag_version_count` and shows
  `fields.write.tag_version` for each one.
- `library.full_auto.preview` has a `tag_version_note`. Some old car stereos and older Windows
  versions show such files without title or artist, so show the note before confirming.
- The original of each changed file is always kept for Undo.

Full Auto never adds a conductor, an orchestra or soloists. Use a separate
[Fill preview](tags-names-and-identifiers.md#fill-missing-disc-titles-sort-names-and-artist-lists)
for earlier approvals. It checks the exact recording and needs a new confirmation.

## Large selections

Choose a recovery folder. Both backup settings work with the entire selection.
The preview checks space for temporary copies, retained originals and approved covers.
Check companion moves and any increase in recovery limits before confirming the run.
Activity offers one Undo for completed writes. Conversions have separate receipts.
A paused run asks again about the remaining files.

## Results and Undo

For each local execution, `song_results` counts `written`, `unchanged`, `left_out` and `failed`.
A file can have a successful write and a note about its unchanged name in `path_kept`.
The preview's `keep_album_paths` lists protected names, including local playlist references.
Use `review.bulk_undo` with the Full Auto workflow's `operation_id` from Activity to undo
the recorded file, rename and artwork transactions newest first. Inspect `left_out` on a
partial result. Individual item and album Undo remain available. Separate executions
and conversions have separate receipts.

## Jellyfin and Emby history

`library.full_auto.preview` includes [the per-server counts](review-and-apply.md#jellyfin-and-emby-warnings)
in `preview` for mapped changes. They describe possible changes because research
can change the proposal. For mixed batches, check the replacement conversions in
`preview` and the other tracks in `preview.full_auto`. Planned batches also show
the combined counts.

The local setting `full_auto_media_server_history` defaults to `review`.
`media_server_review_holds` lists possible moves left for Review before research.
`media_server_tag_checks` lists Emby sources checked after research. A changed
title, album, album artist, track number or disc number stops approval. The run
reports `media_server_review_count` and `media_server_summary` when songs wait.
Use `change_anyway` only to accept the risk on this computer. After changing the
setting, get a fresh preview and confirmation ID.

## Running a Full Auto batch

**What each item reports.** Every executed item reports its current/chosen values, confidence,
provider reasoning, and exact `metadata_operation_id`, `filename_operation_id`, and
`artwork_operation_ids`, matching the desktop Studio's live decisions.

`preview.companion_moves` lists the exact source identity and destination for companion moves
available from current tags, approvals and saved proposals. Full Auto rehearses the
approval of a proposal without saving it. A move must match one of the confirmed
plans to run. Its receipt lists the moved files in `companions`, with verified backups available
for Undo. Planned batches include the same plans and count companion backups in recovery forecasts.

The plan counts waiting approvals and previously applied choices when naming the
album, even when only the path changes. Read `album_years` in the plan, preview and
result. Show each `message`
with its `album`. Rows with `folder_notice` explain the
[album folder choice](../user-guide/full-auto.md#how-full-auto-chooses-an-album-folder).

| `folder_notice` | Meaning |
|---|---|
| `minority` | A song points to a different release from the majority. Check that song in Review. |
| `tie` | No strict majority. Check the disputed songs in Review. Unresolved songs keep `unresolved_after_complete_research`. |
| `unresolved` | An unresolved song keeps its neighbors in the album’s own folder. Songs in intake and other unrelated folders can still be filed. |
| `split` | The album already occupies several folders. Full Auto can bring songs together without splitting them further. |
| `settled` | Only release details would change the established folder name. The suggested Rename needs a separate preview and confirmation. |

The confirmation lists disagreements in `preview.album_review_holds`, indexed by source
path. Each entry gives the expected `manual_release_review` outcome, its message and
the classification reason `album_release_disagreement`.

Use the song’s own outcome to decide whether it needs Review. A folder notice
alone does not mean that the song was held. Keep `release_note` and
`deferred_folder` messages as well.

Check the item’s `warnings` in the plan and result when a song has no research
of its own. Full Auto keeps the current path if another song’s release labels
would move it under a year, edition or release type its tags cannot confirm.

When a companion has no saved research, `preview.pending_album_folders`
maps the song to its expected path. If only the year, edition or release type
changes during research, Full Auto writes the new tags and keeps the whole album
in the confirmed folder. Check `deferred_folder` in the result’s `album_years`
for the suggested destination.

When a cover cannot move because its destination has a different one or the source
has two covers of the same role, the departing album and any dependent arrivals
appear in `preview.folder_image_holds`. The
plan and result show `companion_review_required` for songs blocked by the cover.
A single arrival whose cover conflicts can still have its tags written in place.
Check `filename.reason`, `folder_image_notes` and the song’s warnings.
With `intake_full_auto` enabled, a confirmed `companion_moves` entry marked
`intake_album` binds the cover to the complete album leaving one intake folder.
Without a single proven owner, the plan shows the last song’s path hold.
Songs that only need verification or remain unresolved keep their own outcomes.
`preview.folder_departure_order` gives the order when departures must run
first. `folder_image_notes` can warn about an existing cover without holding
a move. A warning first seen after the move appears in the result.

If a companion or its destination changes during processing, other songs can continue. See
`path_change_hold` and `companion_review` on the item for the reason, proposed `target_path`
and `companions`. Keep any operation ID for tags already committed before a delayed rename.

1. Preview `companion_review_paths` again with the same naming options. For example, put the
   selected paths in `paths.json` under `paths` and run
   `beatneat automation call library.full_auto.preview --input-file paths.json`.
2. Review `preview.companion_moves` with the person making the decision. Check both song and
   companion paths, including any proposed copies.
3. After approval, pass the same arguments and the new `confirmation_id` to
   `library.full_auto.execute`. A saved result or an old confirmation cannot authorize new paths.

The local setting `full_auto_cue_sheets` defaults to `review`. In `settings.update` use
`{"changes":{"full_auto_cue_sheets":"review"}}` to restore it. Use `change_anyway` only to accept
broken cue sheet references on this computer. Preview again after changing the setting.
`preview.cue_sheet_holds` explains which paths must stay in place. In mixed conversion batches,
also check `preview.full_auto.cue_sheet_holds`. Results include `cue_sheet_hold_paths` and
`cue_sheet_hold_count`. Affected songs can still receive tags in place. No sheet is modified.

Shared album images can follow a completely confirmed album folder to one directory. The preview
binds each earlier audio identity and destination in the last track's `folder_departures`. That
track carries the images after checking those earlier moves against their committed receipts and
the current audio bytes. Each track has its own Undo. Undo the track with the shared images last
to put them back with the album. Its Activity receipt identifies that track.

With `move_folder_rest` on, `preview.folder_rests` lists what else moves along after an album's last
track: `path` and `target_path` of that track, `folder`, `target`, `count`, `bytes`, all `names` and a
`message`. `staying_files` beside `preview` lists what stays and why; it isn't part of what you confirm.
The result's `moved_along` says how many files `moved` and which `stayed`, with the reasons.
A count of zero can still confirm removal of an album's own folder after its last song
moves. The folder stays if anything remains in it. Undo recreates a removed folder.

For a confirmed partial move to one destination of the same album, `preview.companion_moves`
marks the copied front, back and disc images with `copy: true` when `copy_shared_album_images`
is on. The source images stay in place. A destination collision is listed as a path hold. The
copying track's Undo sends those verified copies to recovery.

When the last songs follow an identical copy, `matching_pictures` in the confirmed
companion plan binds both file identities. Each folder must have exactly one
picture for that role. `folder_image_notes` explains which picture stays behind.
Neither picture moves or needs to be restored by Undo.

**A cover and tags in one write.** An MP3 that receives both a new cover and managed tags or a
standardized filename is written by one verified metadata transaction whose manifest binds the
cover. The item and its `artwork_applied` / `metadata_applied` events report:

- `artwork_committed_with_metadata: true`;
- `artwork_embedded: true`;
- an empty `artwork_operation_ids`;
- the `metadata_operation_id` that also Undoes the cover.

When that single rewrite stops before changing the file, the item reports `single_rewrite_fallback`
and uses the earlier separate artwork and metadata transactions. Review Apply previews now include
`manifest.artwork` (`null` unless a cover is bound).

**Repairs just before the write.**

- With `truncated_frame_handling = repair`, Full Auto trims a truncated final frame only on a file
  it writes, immediately before that write; the item then reports
  `truncated_frame_repair_operation_id`, the `audio.repair.undo` operation of that trim.
- With `duration_header_handling = repair` it rewrites a wrong MP3 duration header the same way,
  after any trim (`duration_header_repair_id`, undone by `audio.lossless_repairs.undo`).

Held, settled, unresolved and unchanged items never carry it and their files are not modified.

**Fields.** The current/chosen payload and desktop Studio expose Title, Artist, Album Artist, Album,
Date, Genre, Composer, Producer, Publisher/Label, and Artwork; automation payloads additionally
retain the exact unchanged track/disc positions used by the verified writer. A normal
high-confidence approval fills every non-empty candidate field and preserves an existing tag when
the provider has no supported value.

**Existing approvals and Plex fields.** Full Auto never renews an existing exact approval, so user
Keep Current choices and the field-level release-preservation safeguard cannot be overwritten by the
raw candidate. Media Apply writes the complete managed tag set, while direct Plex synchronization is
intentionally limited to Title, Artist, Album, Date, and Artwork because those are the supported
Plex music-item mutations.

**Outcomes.** Expected non-write results are not exceptions: each item reports one of these, plus
`requires_attention`:

- `applied`
- `no_changes`
- `no_changes_plex_synchronized`
- `no_changes_plex_partially_synchronized`
- `provider_retry_queued`
- `manual_release_review`
- `unresolved_after_complete_research`
- `source_recovery_required`
- `recovery_capacity_required`

**Capacity stops.** The first capacity stop emits one prominent `recovery_capacity_blocked` alert
with the measured recovery assessment and remediation, then stops the batch at that verified track
boundary. The exact stopped item and unstarted remainder remain auditable and can be retried after
reviewed recovery files are cleared or the configured ceiling is raised. Capacity exhaustion is an
expected safe stop, not an unexpected failure.

**Unreadable sources.** Unreadable sources include a bounded `recovery_classification`: an exact
transaction backup is named only after its size and SHA-256 still match immutable history; otherwise
the result explicitly requires an external known-good source. Full Auto never auto-restores or
guesses metadata.

**Provider failures.** Temporary provider failures are persisted to the durable due-retry queue
after their bounded preparation pass; Full Auto does not immediately repeat the same failed provider
request per track. A continued outage retains a retryable outcome rather than inflating
`failed_count`, and all desktop, HTTP, MCP, and CLI callers can drain the same due-retry queue
independently.

**Field-level approval of a recording.** A recording candidate with at least 0.80 recording
confidence may be approved at field level—even for an otherwise manual normal Review row—only when
it agrees with an explicit filename or the current title/artist at high similarity; album, date,
genre, composer, producer, and publisher stay current when release confidence is insufficient. A
candidate whose evidence explicitly says Human Review is mandatory for filename, performer, title,
or other recording-identity evidence is never approved by Full Auto, even when fuzzy similarity
would otherwise allow release-field preservation.

**Persisted evidence, not generic prose.** Generic provider prose that says Review remains required
is not itself an identity conflict. Full Auto evaluates the persisted evidence instead:

- an explicit filename assumption or conflict remains manual;
- an independently supported recording may retain current release fields;
- a release is selected only when:
  - recording confidence is at least 0.95;
  - release confidence is at least 0.48;
  - the album is not a collection;
  - filename/current identity agrees;
  - canonical recording plus release-group identity is present.

AcoustID candidates additionally require an exact MusicBrainz release ID. Deep Research candidates
require the current original-album verification marker and either a canonical release ID or
independent structured-catalog corroboration. Thus generic wording cannot suppress safe work or
weaken the evidence boundary.

**Artwork authority.** Artwork ranking treats the identified original release as authoritative.
Cover Art Archive and other structured original-album results outrank contextual folder/Plex
artwork. Full Auto will not embed folder, Plex, broad-web, or otherwise contextual artwork without
structured original-release authority, so a compilation poster currently stored nearby cannot become
the automatic proposal merely because it has more pixels. Those images remain visible for manual
Review, except one that is the file's own embedded cover or a Plex poster of another album ([covers
of the target album](#contextual-artwork)).

**Reviewed covers (`artwork_choices`).** A caller that reviewed the covers first passes
`artwork_choices` to `library.full_auto.preview` and `.execute`:

- a path maps to `{"provider_key": ..., "image_id": ...}` or `{"keep_current": true}`;
- the choices are bound into the `preview_id`;
- execution embeds exactly the reviewed image or leaves the cover untouched.

A reviewed cover survives a flaky or failed fresh discovery and a replaced candidate (a
`review.approve_values` candidate created after the pre-review). When this candidate's discovery
does not offer the reviewed image, Full Auto takes it from:

- a still-remembered discovery (one hour, same unchanged file) of an earlier candidate of the same
  path (`artwork_choice_source: "remembered_discovery"`);
- what this track's pre-review offered, after the remembered discovery is gone
  (`pre_review_discovery`);
- the pre-review of a same-album track of the batch (`album_sibling_discovery`).

A refused cover lists every discovery checked (`artwork_choice_checks`; see
[reviewed covers at write time](artwork-and-covers.md#reviewed-covers-at-write-time)).

**A reviewed rendition's URL.** A reviewed cover may also carry the reviewed rendition's `image_url`
and its `sha256` (`{"provider_key", "image_id", "image_url", "sha256"}`; both or neither, bound into
the `preview_id`). The URL must be HTTPS on that provider's allowed artwork host list (the same list
that governs every artwork download). It is used only when no fresh or remembered discovery offers
the image (`artwork_choice_source: "reviewed_url"`), and the download must then match in one of two
ways:

- the SHA-256 of the downloaded rendition or of the embedded payload (the embed preview's
  `payload_sha256`) equals `sha256`;
- a preview with exactly those bytes that the process still holds is pixel-equivalent to the
  download (difference-hash distance ≤ 8, the Plex artwork verification tolerance).

Otherwise nothing is embedded and the item reports why. The discovery document's
`thumbnail.final_url` and `thumbnail.data.sha256` (or `image.image_url` with the embed preview's
`payload_sha256`) are suitable values.

**Web-search covers.** A reviewed Brave web-search cover is embedded only while **Settings > Covers and art > Writing covers > Web fallback policy** (`allow_web_artwork_in_full_auto`, bound into the `preview_id`) is
on; otherwise the item keeps its cover and reports why. The desktop Full Auto action passes no
`artwork_choices`, so there the setting changes nothing.

**Reviewer-chosen images and kept albums.** A path may also map to a reviewer-chosen image no
discovery offers (see [reviewer-chosen covers](artwork-and-covers.md#reviewer-chosen-covers)):

- `{"image_path"}`: a local or UNC JPEG/PNG file, whose SHA-256 the preview binds;
- `{"image_url"}`: a trusted provider's image host.

A reviewed cover is embedded when the album is unchanged and the file already has a cover (before,
it was then ignored without a word). A reviewed cover that is not embedded is reported per item
(`artwork_choice_not_applied`) and counted; see
[reviewed covers on a kept album](artwork-and-covers.md#reviewed-covers-on-a-kept-album).

**The trusted-local Plex fast path.** With automatic Plex synchronization, Full Auto first
recognizes a deliberately narrow trusted-local population:

- complete Title, Artist, non-compilation Album, Date, Genre, Publisher, artwork, and duration must
  agree with an explicit Artist–Title filename;
- any Album Artist must agree with the track artist;
- its current source-bound Integrity audit must pass;
- no Review decision may be pending.

Provider preparation is skipped only when the current Review projection also contains a structured,
canonical original-release candidate whose identity and album agree with the local tags, and the
repair-first Plex lane then verifies the exact physical path as synchronized. Folder structure and
Plex agreement alone grant no album authority.

Any missing structured release proof, incomplete field, compilation risk, filename conflict, or Plex
mismatch falls back to the complete evidence pipeline. Multiple failed trusted-local verifications
are collected into the same bounded 48-track preparation cohorts; they do not start one provider
scheduler per track. The result reports `trusted_local_plex_fast_path_count`, and each such item
reports `preparation_mode=trusted_local_plex_fast_path`.

**Plex outcomes of unchanged tracks.** Automatic Plex mode receives every successfully processed
selected path, not only paths whose media bytes changed. `no_changes_plex_synchronized` is assigned
only from that exact track's final Plex verification row and full-comparison status; batch
acceptance or Artist-only success never claims whole-track convergence. A synchronized authorized
scope with a different or unknown full comparison yields `no_changes_plex_partially_synchronized`
and `requires_attention`.

Items expose `plex_verification_field_scope` and `plex_full_comparison_status`; verification rows
preserve `full_comparison_status` and `full_comparison_differences` before scope filtering.
Previously scoped legacy rows without a full snapshot remain unknown. Unscoped legacy comparison
rows retain their whole-comparison contract.

This reporting never authorizes the remaining fields. The desktop reconciles final item outcomes
after the earlier per-track events and shows partial Plex repairs as Attention.

**Album container counts.** Combined `plex_sync.album_container_merge_count` counts explicit
duplicate containers merged, not repaired Album Artist fields or distinct albums. The combined
result also sums every lane's `album_consolidation_*` counts and lists their
`album_consolidation_items`, `_remaining` and `_cross_artist`; the `batch_completed` event adds
`plex_album_container_merge_count`, `plex_album_split_count` and `plex_album_split_remaining_count`.
It deduplicates immutable operation IDs across lanes and retry/chunk results; missing, invalid,
unbound or contradictory counters yield null.

The batch summary exposes this as `plex_automatic_repair_counts.album_container_merges`. It does not
measure autonomous Plex coalescence. Unconverged no-change items retain `no_changes`, set
`requires_attention`, and expose `plex_sync_status`.

Aggregate counters expose no-change, provider-retry, manual-review, unresolved, source-recovery,
capacity-stop, attention, and unexpected-failure totals identically through desktop, HTTP, MCP, and
CLI.

**The repair-first Plex lane.** Full Auto starts a `repair_first` Plex lane concurrently with
read-only proposal preparation and sends only changed or unconverged paths to the later
`path_stable` and `renamed` scopes. Each `plex_progress` event carries `plex_lane`, `completed`,
`total`, and `message`; the combined verification deduplicates by exact path and retains the
post-Apply result when a track changed after repair-first.

**Repair-first chunks.** The write loop never waits for the whole `repair_first` lane before its
first decision (on a 250-track batch that wait could take about 20 minutes).

- The lane is split into chunks in write order: whole album cohorts (tracks with the same current
  album title) are packed into chunks of at most 8 tracks and a cohort is never split, so album
  consolidation keeps its cohort.
- Chunks run on 3 workers; each chunk is its own exact Plex sync with its own stateless Plex client,
  and every Plex write still passes the shared mutation ceiling.
- Chunks are queued in write order, so the chunks needed next finish first.

Before a track is decided the loop waits only for that track's own chunk; a track outside every
chunk never waits, and no track is decided or written while its own repair runs. A trusted-local
track whose chunk is still running is not yet added to a provider fallback batch, because its repair
may still converge.

**Chunk events and timing.**

- Each chunk is a lane in `plex_sync.lanes` (`repair_first`, `repair_first_2`, ...).
- Chunk progress is `plex_progress` with `background: true`, `chunk` and `chunk_count`.
- A finished chunk emits `plex_repair_first_chunk_completed` (`plex_lane`, `chunk`, `chunk_count`,
  `track_count`, `status`, `tracks_repaired_count`).
- A track that has to wait for its chunk emits a foreground `plex_progress` with `waiting: true`.
- `plex_repair_first_planned` adds `chunk_count` and `workers`.
- `timing.plex_repair_first_wait_seconds` is the time the batch was blocked on repair-first
  (per-track waits plus the final join).
- `plex_repair_first_wait_count` counts the tracks that waited for their chunk.
- `plex_repair_first_elapsed_seconds` is the lane's wall time until its last chunk finished.

**Path-stable waves.** Path-stable tracks do not wait for the last write. Once at least 12 finished
tracks kept their path (`BEATNEAT_FULL_AUTO_PLEX_WAVE_TRACKS`, 0 disables it) and no wave is
running, Full Auto hands them to a background `path_stable_wave_N` lane (no scan) while later tracks
are still written. Each path goes to exactly one wave, in write order; the remainder, and any wave
track whose file changed later (for example an item undone while paused), go to the final
`path_stable` lane.

Wave events are `plex_wave_started` and `plex_wave_completed` (with `plex_lane`, `track_count`,
`status`); a wave's own `plex_progress` events carry `background: true`, and the desktop keeps
showing track progress for them. Renamed tracks still wait for the last write so that each folder is
scanned once. The result adds `plex_path_stable_waves` (`wave_size`, `wave_count`, `track_count`,
`resynchronized_after_change_count`); `timing.plex_seconds` includes the time spent waiting for the
last wave.

**The regroup pass after the renamed lane.** After the `renamed` lane, Full Auto waits for Plex's
scan to settle (at most 120 s) and compares these tracks with their tags: the renamed tracks, plus
the path-stable tracks in the folders it re-scanned (all of them after a full-library fallback
scan). Tracks that Plex filed into another album are repaired with the same preview and execute as
`plex.sync`. That repair is the `renamed_regroup` lane (marked `reverification: true`, so it adds no
tracks to `track_count`) and is summarized in `plex_sync.renamed_regroup`:

- `status` = `converged`, `repaired`, `attention`, `failed`, `cancelled` or `skipped`;
- `checked_paths`, `candidate_paths`, `repaired_paths`, `album_identity_repaired_count`,
  `withheld_paths`, `scan_settled`, `operation_id`.

**The delayed metadata re-check.** After the 45 s poster re-check delay the same tracks are compared
once more, before the poster re-check, with at most one further delayed round. Its repairs are
`delayed_metadata_recheck_N` lanes and its summary is `plex_delayed_metadata_recheck`:

- `status` = `converged`, `resynchronized`, `attention`, `failed` or `cancelled`;
- `round_count`, `regrouped_paths`, `repaired_paths`, `withheld_paths`, `rounds`.

A release-preserved track keeps its Title/Artist scope; a different Plex Album is listed under
`withheld_paths` and never fully synchronized. Items repaired by either re-check report
`plex_regroup_repaired: true`, and `batch_completed` reports `plex_regroup_repaired_count`.
`plex_delayed_artwork_recheck.regroup_pending_paths` lists tracks whose poster was not re-uploaded
because the track sits in another album. A renamed track's differences when Plex first finds it
count as its starting state, so `plex.sync`, `plex.folder_sync` and Full Auto count repairs of newly
found tracks.

**The second verification of renamed tracks.** The delayed metadata re-check is also the second
verification of every renamed track, even when the immediate `renamed_regroup` pass failed or did
not run. Right after Full Auto renames files, Plex can re-add some of them as new items under
unrelated artists and albums with no track artist, while the cached Plex path identity still names
the item the renamed lane verified, so a re-check by the cache would count them synchronized. In
each delayed round:

- the renamed tracks (at most 1,000 per batch; the rest keep the cached lookup and are counted in
  `renamed_reverify_skipped_count`) drop their cached identity and are resolved again through Plex's
  physical-path index;
- a renamed track whose Title, Artist, Album Artist, Album or Date differs is re-synchronized;
- one that Plex no longer resolves to a unique item is re-synchronized and reported instead of
  counted as converged.

`plex_delayed_metadata_recheck` adds:

- `renamed_reverified_count` (renamed tracks compared again);
- `renamed_resynchronized_count` and `renamed_resynchronized_paths` (renamed tracks sent to the
  repair);
- `renamed_reverify_skipped_count`.

Each entry of `rounds` carries the first three of these fields, and `batch_completed` adds
`plex_renamed_resynchronized_count`. The re-check keeps its bounds: the
`BEATNEAT_PLEX_ARTWORK_RECHECK_DELAY_SECONDS` settle delay (45 s; 0 disables it), at most 120 s
waiting for a running scan, and at most two rounds.

<a id="full-auto-plex-post-apply-waits"></a>
**Post-apply waits follow the work.** Waiting for Plex's library-wide scan flag (up to 300 s after
the renamed lane's folder scans), the regroup settle (up to 120 s) and the 45 s poster re-check
delay would dominate a small batch's time, so the waits end as soon as the work is done:

- **Scan waits.** A scan wait for at most 64 selected tracks that Plex had not indexed (the renamed
  lane of `plex.sync.execute`, `plex.folder_sync.execute` and Full Auto) checks them through the
  path index every 6 s while Plex reports a scan and ends as soon as all are indexed. The
  Artist-refresh wait always runs, because the agent refresh can rename an artist.
- **The regroup settle.** The immediate `renamed_regroup` settle (scopes of at most 64 tracks)
  likewise ends as soon as a comparison finds nothing to repair; the delayed re-check that follows
  still waits for the scan to settle (at most 120 s).
- **The poster re-check.** The delayed poster re-check covers only written covers whose Plex poster
  a lane of this batch changed (`artwork` in `field_repaired_paths`), whose artwork still differs,
  or that no lane verified. A cover Plex already showed is not re-checked
  (`plex_poster_recheck_skipped_count`), and with no poster and no renamed track to re-check the 45
  s delay is skipped entirely.
- **Results.** `plex.sync.execute` results add `scan_wait_seconds` (time waiting for scans and the
  Artist refresh) and `scan_wait_converged_early_count`; Full Auto's `plex_sync` sums them over its
  lanes. `timing` adds `plex_delayed_recheck_seconds` and `plex_scan_wait_seconds`, and each regroup
  summary (`renamed_regroup`, the rounds of `plex_delayed_metadata_recheck`) adds `settle_seconds`
  and `settled_early`.

<a id="full-auto-plex-scan-waits"></a>
**Scan waits for lanes of any size, one wait per scan.** Without these rules a lane of more than 64
tracks would wait until Plex's library-wide `refreshing` flag cleared or the five-minute bound, and
every other wait of the batch would wait for the same flag again (in a large write, scan waits could
take a quarter of the whole time).

**Any lane size.**

- A scan wait for tracks Plex has not indexed checks one chunk of at most 64 still-pending tracks
  per probe (one batch of the client's direct `file=` path queries, no title or catalog pass) every
  6 s, measured from the end of the previous probe, and rotates through the chunks.
- A track that resolves to its own Plex item leaves the rotation. The wait ends once every targeted
  track has resolved; checking all 192 tracks of a lane once takes three probes (about 18 s), and
  later probes check only the tracks still pending.
- A track that never resolves is never counted: the wait keeps its five-minute bound, and the
  full-library fallback scan and its wait follow.
- The immediate `renamed_regroup` settle likewise compares one chunk per probe and ends once no
  chunk needs a repair (then compares the whole scope once more); the delayed re-check's settle has
  no probe.

**One wait per scan.**

- Every Plex wait of a Full Auto batch (repair-first chunks, background waves, the final lanes, the
  regroup pass, the delayed re-checks) shares one scan watch; a single `plex.sync.execute` shares
  one between its own waits.
- A scan period starts when a wait first sees the flag set and ends when a wait sees it clear or the
  batch requests a new scan (the renamed lane's folder scans, the full-library fallback).
- Every wait ends once its period has been waited for five minutes in total, however many lanes wait
  for it.
- Once a wait ended because all its tracks were indexed, a wait with no tracks of its own (the
  Artist-refresh wait) ends too instead of waiting for the flag; the re-read, restoration and
  container check after the Artist refresh still run.
- A wait with its own probe (the regroup settle) keeps checking its own tracks, and the delayed
  re-check's settle still waits for a running scan (at most 120 s) unless the period is five minutes
  old.

**Counters.**

- `plex.sync.execute` results (and every Full Auto lane) add `scan_wait_count` (waits),
  `scan_wait_shared_count` (waits ended by the shared watch), `scan_wait_probe_count` and
  `scan_wait_probed_track_count` (convergence probes and the tracks they checked); `plex_sync` sums
  them over its lanes.
- Regroup summaries add `settle_shared` and `settle_probe_count`.
- `timing` adds `plex_scan_wait_count`, `plex_scan_wait_probe_count`, `plex_scan_wait_shared_count`
  and `plex_settle_wait_seconds` (the immediate regroup settle plus every delayed round's settle,
  which `plex_scan_wait_seconds` does not include).
- Summed values add concurrent lanes' waits.

**One provider-recovery budget.** One mutable provider-recovery budget is shared across all
preparation windows in a Full Auto execution. A batch utility that runs independently confirmed
chunks shares it across them too, so a provider outage consumes one bounded recovery allowance for
the whole selected run instead of once per chunk. Repeated recovery-wait/exhaustion and passive
lane-queue events are coalesced, and the utility buffers JSONL telemetry in bounded batches;
terminal media and Plex evidence remains durable in the database and summary artifacts.

**Scan roots of tracks Plex has not indexed.** When a selected track is not yet indexed in Plex and
no explicit folder-sync scope was supplied, `plex.sync.preview` derives scan roots from only those
unmatched tracks' parent directories. It no longer widens an ordinary selected-track or post-rename
synchronization to an entire saved library root. Explicit `plex.folder_sync.*` roots remain
unchanged and authoritative.

**Undoing one item.** To restore one completed item:

1. Call `library.full_auto.item_undo.preview` with those operation IDs.
2. Pass its immutable `confirmation_id` to `library.full_auto.item_undo.execute`.

Restoration runs filename Undo, metadata Undo, and artwork Undos in reverse write order as
applicable; for an item with `artwork_committed_with_metadata` the metadata Undo alone restores the
original tags, filename and cover. An item Undo restores the file as it was just before the write,
that is after any truncated-frame trim; `audio.repair.undo` with the item's
`truncated_frame_repair_operation_id` then restores the original bytes (full-file backups only).

- Typed HTTP routes: `POST /v1/library/full-auto/item-undo/preview` and
  `/v1/library/full-auto/item-undo/execute`.
- MCP tools: `library_full_auto_item_undo_preview` and `library_full_auto_item_undo_execute`.
- The generic CLI uses the same dotted operation names through `beatneat automation call`.

## Decision rules

**Same album dated from its original release.** When Full Auto's identity-only route keeps a release
it cannot prove, but research names exactly the file's own album as the act's original album with an
earlier original date (Thin Lizzy *Jailbreak* tagged 1990, released 1976), it writes that date and
keeps the album, album artist, cover, genre, producer and publisher. The rule and its blockers
(bonus tracks, uncorroborated dates, fingerprint disagreement, remakes, live, remix, compilation or
edition albums, …) are in [business logic](../business-logic/safety-gates.md#same-album-original-date). The
`library.full_auto.execute` result reports it on every surface — HTTP
`POST /v1/library/full-auto/execute` and `POST /v1/operations/library.full_auto.execute`, the MCP
tool `library_full_auto_execute`, and
`beatneat automation call library.full_auto.execute --input-file full-auto-execute.json`:

- each such item has `release_preserved: true`, `date_reason: "same album dated from its original
  release"` and a warning naming it; the `decision_approved` progress event carries the same
  `date_reason`;
- `same_album_original_date_count` counts the written ones, and the activity summary names them;
- automatic Plex synchronization publishes the written date together with the title and artist; the
  kept album, album artist and cover are never published.

Every other release-preserved item keeps its date and has no `date_reason`. The route follows
`full_auto_moderate_evidence = apply_confident_fields`; `hold_track` never writes the date.

In the CLI, API and MCP, use `settings.update` with `full_auto_moderate_evidence` set to
`skip` to leave a partially verified song alone. Plan and execution both report
`moderate_evidence_skipped` with the reason. Execution counts these songs in
`moderate_evidence_skipped_count`. This skips automatic partial approvals, including
replays, and the separate cover step on held songs. A human approval still stands.
Changing this choice requires a fresh preview.

**Sequel titles.** A proposal whose title is the file's title (or the title its filename spells)
plus only a sequel suffix — a bare number 2-9 or II-IV, "Again", "Revisited", "Redux", "Reloaded",
"Returns", "(Re-recorded)" or "2.0" ("88 Lines About 44 Women 2", "Stone Free Again") — is a later
recording: Full Auto keeps the file's title and writes none of the proposal's release fields. With
nothing else confident to write the item is `manual_release_review` with `recovery_classification`
`{"reason": "sequel_title_recording"}`. A filename that spells the sequel title makes it a
correction; part designations ("Another Brick in the Wall, Part 2") are unaffected.

<a id="full-auto-identity-gates"></a>
**Identity gates and earlier albums.** - A title-only filename ("05 Cowboy Up.mp3") whose title
shares little with the tags' title, where research agrees with the tags, is not automatic unless the
fingerprint confirms the proposal: the item is `manual_release_review` ("... conflicts with the
filename"), as for an "Artist - Title" filename naming another song.
- An identity-only (or catalog-route) correction that would credit another act (not a restyle,
  alias, featured guest or accompaniment) while the fingerprint names other recordings is
  `manual_release_review` with `recovery_classification` `{"reason":
  "artist_recredit_fingerprint_disagrees"}`; nothing is written.
- Deep Research proposals may carry three new review markers in `query_summary` (Review queue
  `reason`, `review.queue.list`, candidate dossiers): *the act's earlier album carries the same song
  v1*, *album is materially later than the song's first release v1* and *release tracklist gives the
  recording another song's title v1*. Full Auto never writes an album with one of them, nor a
  two-act release title ("Fifth Dimension & The Mamas & The Papas"). Proposals are stamped
  *earlier-album guards policy v1*.

See [business logic](../business-logic/earlier-and-later-albums.md).

<a id="artwork-another-act"></a>
**Another act's album and standard-edition bonus tracks.** - Each candidate has `another_act`. It is
`true` only for a discovery without a MusicBrainz release and album group, for a cover from a
catalog searched by album title (Apple, Deezer, Last.fm, TheAudioDB) whose album artist (the
candidate `image.comment`, "artist · album") is another act than the Review candidate's artist and
album artist: not a spelling variant, featured guest, accompaniment, duet credit keeping the act or
MusicBrainz alias; never for a Cover Art Archive, Discogs, Fanart.tv, folder, Plex or web cover, a
generic candidate artist, a soundtrack or compilation album, or an exact Apple collection.
- Such a candidate ranks after the act's own front covers and is never `recommended_candidate`;
  `recommendation_basis` says so. It does not count toward the three structured covers, so the
  MusicBrainz album match and linked Discogs releases are asked. Full Auto embeds only the
  recommendation or a reviewed `artwork_choices` cover, so without the act's own album it keeps
  the current cover (the item reports that no safe cover was discovered, as before).
- `review.approve_values` without `release_candidate_id` therefore gets the act's own album cover or
  none. With release context nothing changes.
- Deep Research proposals carry *song is a bonus track on some first-year editions v1* only when the
  album's standard edition lacks the song (see
  [business logic](../business-logic/editions.md#bonus-tracks-standard-edition)); proposals are stamped
  *standard-edition bonus policy v1*. Full Auto's
  hold for the marker is unchanged.

<a id="file-spelling"></a>
**The file's spelling and albums dated before the song's single.** - A researched title, artist or
album that differs from the file's value only by removing diacritics (combining marks, or an ASCII
fold of ø, ł, đ, ħ, ŧ, ı, ð, þ, æ, œ; case, look-alike and typographic punctuation do not count)
keeps the file's spelling in the approval `review.approve` and `review.approve_all` record and in
every Full Auto route; a researched album artist written with an album change does too. Adding
missing diacritics ("Celine Dion" -> "Céline Dion") is still written, and `review.approve_values`
writes exactly the values supplied.
- `review.queue.list` items suggest the file's spelling in `proposed_title`, `proposed_artist` and
  `proposed_album`, and their `reason` ends with *Keeps the file's spelling of album "Yael Naïm"
  (research drops its diacritics).* A row whose only difference is that spelling reports
  `effective_change_state` `no_changes`.
- `library.full_auto.execute` items add `spelling_kept_fields` (list of `title`, `artist`, `album`;
  present only when non-empty) and a warning naming the kept and the researched spelling. A kept
  spelling is not in `locked_fields`.
- Deep Research proposals may carry *album dated years before the song's own single v1* in
  `query_summary`: the album release is the recording's earliest and its group's only link to the
  recording, dated 4 to 12 years before the act's own single of it. Full Auto never writes that
  album, and it ranks below the song's other albums. Proposals are stamped *album-before-single
  policy v1*; `library.process` re-researches the
  affected saved proposals once (see
  [business logic](../business-logic/singles-and-their-later-albums.md#album-before-single)).
- A track Full Auto declines for a reason of its own is `manual_release_review` with
  `requires_attention` and `recovery_classification` `{"reason": ...}`, one of `identity_safeguard`,
  `recording_confidence_below_threshold`, `tags_identity_disagrees`, `filename_identity_disagrees`,
  `filename_tags_name_different_songs`, `filename_title_names_another_song`,
  `filename_names_another_act_and_song`, `filename_names_another_act_than_tags`,
  `tags_title_names_another_song`, `manual_decision_protected`, `compilation_release_unproven`,
  `nothing_confident_to_write`, `automatic_compilation_lock_deferred`; the message says why.
  `provider_retry_queued` is reported only while research is queued or running, while a provider
  retry of the track's current research is pending, or when no decline reason is known, so a
  declined track whose research was only "partial" (a catalog fallback, a failed web search) is not
  `provider_retry_queued`.

<a id="hits-collections"></a>
**Hits collections, numbered filenames and a credit's punctuation.** - Deep Research proposals may
carry *album collects the act's earlier recordings v1* in `query_summary`: the album's standard
tracklist is mostly recordings the act released two or more years before it, or spans recordings of
many years (a third or more of its tracks from three or more years, the oldest eight or more back).
Full Auto never writes that album, and it ranks below an earlier release of the song (an earlier
album or its single). Proposals are stamped *hits-collection policy v1*; `library.process`
re-researches the affected saved proposals once (see [business
logic](../business-logic/hits-and-career-collections.md)). Research reads MusicBrainz's release-group editions
under new cache keys (each album group is browsed once more) and, for an album dated 1966 or
earlier, the act's Single release groups (one cached browse per act).
- A track Full Auto declines because its "NN Artist - Title" filename (a bare track number, so no
  filename identity) names another act and another song than the tags, which the proposal agrees
  with, and the fingerprint does not confirm the proposal, reports `recovery_classification`
  `{"reason": "filename_names_another_act_and_song"}` ("04 Jack Ely - Louie, Louie.mp3" tagged The
  Drifters "Please Stay").
- A researched artist or album artist equal to the file's credit without some of its leading or
  trailing punctuation or its look-alike dots keeps the file's credit, look-alikes repaired
  (".38 Special"), in `review.approve`, `review.approve_all`, every Full Auto route and the Review
  queue's `proposed_artist`; the `reason` ends with *Keeps the file's spelling of artist ".38
  Special" (research drops its punctuation).*, `spelling_kept_fields` lists `artist` and the
  warning says research only drops its punctuation. A proposal that adds punctuation is written
  as before; titles and albums keep only the diacritics rule.

<a id="hidden-names"></a>
**Hidden names, due provider retries, subtitles and "image/jpg" covers.** - No rendered path
component starts with "." (a hidden name on the NAS and to Plex): each leading dot of a rendered
file or folder name, of a locked or Keep Current filename, and of the file name Keep Current paths
or an occupied destination's fallback keep, is written as U+2024 ONE DOT LEADER, which filename
identity reads back as ".". `review.apply.preview` therefore reports a `rename` for a file whose
current name is hidden, even with a locked filename or Keep Current paths; a manifest never targets
a hidden file name. To repair files an older version hid (such as ".38 Special - Hold On
Loosely.mp3"), preview and execute a filename-only update with the saved format; the next preview
reports the file unchanged:

  ```powershell
  uv run beatneat automation call library.rename.preview --input '{"paths":["D:\\Music\\Collections\\Assorted\\.38 Special - Hold On Loosely.mp3"]}'
  uv run beatneat automation call library.rename.execute --input '{"paths":["D:\\Music\\Collections\\Assorted\\.38 Special - Hold On Loosely.mp3"],"confirmation_id":"<preview_id>"}'
  ```

  The HTTP routes are `POST /v1/library/rename/preview` and `/execute`; the MCP tools
  `library_rename_preview` and `library_rename_execute`. `library.rename.undo` restores the hidden
  name if needed. Plex sees the renamed file on its next scan of the folder (`plex.sync`).
- `library.full_auto.execute` researches a track again in its preparation pass when a provider
  retry of its current research is due (a failed-retryable lookup of the current research run
  whose `next_attempt_at` has passed), before the decision, under the batch's recovery budget and
  the shared provider rate limits and circuit breakers. `library.provider_retries.run_due` does the
  same for the paths it selects; before, both retried nothing on a settled proposal. A manual
  approval or "Verified correct as is" still closes research. `library.process` is unchanged.
- A `provider_retry_queued` item whose retry is still due says "the provider retry is due now
  (eligible since ...) and has not run successfully yet; library.provider_retries.run_due or the
  next Full Auto pass runs it" instead of "eligible after" a past time. Its
  `recovery_classification` carries `next_provider_retry_at` and `provider_retry_due`; a track
  Full Auto's selection did not reach also carries the reason `provider_retry_due` or
  `provider_retry_pending`.
- A title-only or "NN A - B" filename that spells the tags' bracketed subtitle ("The Train.mp3"
  tagged "C'mon 'N' Ride It (The Train)"), or the reverse, does not decline as
  `filename_title_names_another_song` or `filename_names_another_act_and_song`.
- An embedded cover typed "image/jpg" or "image/pjpeg" over JPEG bytes reads as image/jpeg in
  every read of a file's own cover (current art, sibling and local covers, Plex artwork
  comparison), and is re-embedded as image/jpeg.
- A tag Undo (`review.undo`, `review.bulk_undo`, `library.full_auto.item_undo.execute`) that
  fails removes its hidden staged copy; one it still cannot remove is named in the error, and the
  Apply can still be undone.

<a id="filename-tags"></a>
**Filename against tags: another act, and titles that share words.** - A track whose explicit
"Artist - Title" filename agrees with the proposal while its artist tag names another act than the
proposal and the filename, and whose fingerprint does not confirm the proposal's recording, is
`manual_release_review` with `requires_attention` and `recovery_classification`
`{"reason": "filename_names_another_act_than_tags"}`; the message names both acts, for example *The
filename names the proposal's act ("Dan Hill") but the tags name another act ("Missy Elliott Feat.
Ciara & Fatman Scoop"), and the fingerprint does not confirm the proposal's recording.* Blank,
"Various Artists" or "Unknown Artist" tags, credit styles (feat., "&"/"and", "The", accents,
look-alike punctuation), accompaniment and duet credits, one credit's words inside the other's, an
act's initials ("JD" for Jermaine Dupri), two joint credits led by the same act, a tag title that
credits the act in brackets and a MusicBrainz alias of the act are not another act.
- `filename_tags_name_different_songs` also fires for a tag title that replaces a word of
  the proposal's title ("We Are The World" / "Heal the World", "King of Pain" / "A Kind of Magic"),
  and, when the Review row reports a material edit, extended or medley duration anomaly
  (`duration_kind`), for a tag title below 0.90 lenient similarity that is neither inside the
  proposal's title nor its bracketed subtitle; the message then adds *the file's length also fits
  the proposal badly*. Spellings of one word, spacing, numbers alone, censored spellings
  ("D\*\*\*head") and bracketed parts are the same song, and the 0.60 rule is unchanged.
- The song rule is checked before the act rule, and both before the re-credit hold (a file of
  one act tagged with another act's name declines as `filename_names_another_act_than_tags`).

<a id="failing-track"></a>
**One failing track, a closed lookup job, hidden staging copies.** One track must never fail a whole
call. Example: a `library.process` of 40 paths could otherwise answer HTTP 400
`{"detail":"Provider lookup job is already terminal."}` twice because of one track, Prince of Egypt
"04 Humanity" (29 performers): two of its album-catalog searches shared one lookup job, and closing
the job twice raised (see [business logic](../business-logic/how-deep-research-works.md#failing-track-0729)).

- `library.process` (`POST /v1/library/process`, MCP `library_process`, CLI
  `automation call library.process`): a track whose Identify or Deep Research raises unexpectedly is
  listed in `track_failures`, for example
  `{"path": "D:\\Music\\...\\04 Humanity.mp3", "stage": "Deep Research", "reason": "Deep Research stopped on an unexpected error (ValueError: Provider lookup job is already terminal.); the track was released and the next pass researches it again."}`,
  and counted in `failed_tracks`; the other tracks finish, and the track counts in
  `blocked_or_failed`. A cancelled provider-recovery wait still ends the batch.
  `skipped_hidden_or_staging` counts requested paths named like a hidden file or a staging copy,
  which are not processed.
- `library.identify` and `library.deep_research` (`POST /v1/library/identify`,
  `POST /v1/library/deep-research`, MCP `library_identify` / `library_deep_research`): the track's
  item is `{"disposition": "failed", "candidate_count": 0, "run_id": "", "summary": <reason>, ...}`
  and the result adds `failed_tracks`; the call itself does not fail.
  `review.original_albums.recheck` returns the same item.
- The track's run is closed (its open lookups `failed_terminal`), and the inventory record shows
  `identification_state` `failed`, `provider_lookup_state` `failed_terminal` and the reason in
  `unresolved_reason`; the next pass researches it again, and no provider retry is queued.
- `automation api` and `automation mcp` release scan jobs and identification runs a previous process
  left running once they hold the writer lease, as the desktop does, and print *released N
  interrupted scan job(s) and research run(s)*.
- `library.scan` (and the desktop's scans) skip a file or folder whose name starts with "." and the
  tool's staging copies (`.stage.mp3`, `.undo-stage.mp3`, `.rename-stage.mp3`, `.case-rename.mp3`,
  `.frame-repair.mp3`, `.frame-restore.mp3`, also without the dot); a completed rescan of the root
  retires an existing row for one (`reconciled_unavailable`; `error_message` *Hidden or BeatNeat
  staging file ...*), and `library.inventory.list` and `library.pipeline.summary` (active roots)
  never count a hidden file name. The file is not touched.

<a id="reviewer-album"></a>
**The reviewer's album and interrupted research.** A track written with `review.approve_values`
can carry an album no research proposed (for example The Kings *The Kings Are Here*); discovery must
then search that album itself, not only offer the file's folder or Plex image or another edition's
cover (see [business logic](../business-logic/artwork-and-covers.md#reviewer-album-0730)).

- The candidate's `album_artist` (else its `artist`), `album` and date's year are searched; a
  candidate with a release or album group (`release_candidate_id`) and a researched candidate are
  discovered as before.
- `source_outcomes` gain "MusicBrainz reviewer album" (for example *MusicBrainz album "The Kings Are
  Here" (1980): the Cover Art Archive fronts of its earliest official editions were found.*), and,
  without a clean original front of an Album group, "Cover Art Archive album" (the group's
  representative) and "Discogs album master" (with `discogs_search_enabled` and a Discogs token).
- Candidates from the original editions carry the release's Cover Art Archive `provider_url`; a
  Discogs master's `image.provider_url` is `https://www.discogs.com/master/<id>` and its `image_id`
  is the master number times 100 plus 99. Another act's album of the title is not among the
  candidates; `another_act` still marks any such cover from other paths.
- `recommendation_basis` names the rule; `recommended_candidate` is the original edition's front
  when there is one (for The Kings: the Cover Art Archive front of the 1980 LP instead of a later
  "and More" CD).
- `library.process` (`POST /v1/library/process`, MCP `library_process`, CLI `automation call
  library.process`): a track whose identification run startup recovery released ("Identification
  was interrupted by application shutdown and can be retried.") is researched in the same call; its
  lookups carry no provider back-off. `library.provider_retries.status` lists a newly interrupted
  lookup as due at once; a genuine provider failure keeps its time.

<a id="same-year-albums"></a>
**Same-year albums, a bracketed cover credit and two artwork guards** (see
[business logic](../business-logic/dates-and-date-precision.md#same-year-albums)):

- `library.process`, `library.deep_research` and Full Auto's research: a year-only album date never
  outranks a precise date of the same year (Kelly Clarkson "Miss Independent" is proposed
  for *Thankful*, 2003-04-15, not *Breakaway* "2003"), and a proposal for a part of the act's
  same-year album carries *album is a part of the act's same-year album v1* in its
  `query_summary` and ranks below that album (Cream "Politician": *Wheels of Fire* above *Wheels of
  Fire: In the Studio*).
- Full Auto (`library.full_auto.preview` / `execute`) holds a track whose artist tag names a real
  act while its title credits the proposal's act in brackets ("Forever In Love (Kenny G)" by Todd
  Nystrom & Spectrum): `recovery_classification` `{"reason":
  "filename_names_another_act_than_tags"}`, unless the fingerprint confirms the proposal. An artist
  tag that is an upload or download label ("DJ Upload", a web address) names no act.
- `artwork.discover`, `artwork.discover_many`, `artwork.embed.preview` and Full Auto's cover choice:
  for a candidate with a MusicBrainz release or album group, an Apple or Deezer album credited to
  another act is not among `candidates` (Toni Basil's *Word of Mouth* is never offered Cowboy
  Mouth's). `artwork.embed.execute` and Full Auto embed a Cover Art Archive image whose original is
  gone (HTTP 404, 410) or not an image from its largest thumbnail, as for an HTTP 5xx original; the
  embed preview's `final_url` names the thumbnail.

<a id="official-first-release"></a>
**Official first-release dates, same-length recordings and lossy title restyles** (see
[business logic](../business-logic/dates-and-date-precision.md#official-first-release)):

- `library.process`, `library.identify`, `library.deep_research` and Full Auto's research: an
  album's `original_release_date` comes from its earliest official release when MusicBrainz dates
  the release group by a promotion, bootleg or pseudo-release (Ne-Yo's *In My Own Words*: 2006, not
  "2005"); such a proposal's `query_summary` carries *original date from the album's earliest
  official release v1*. Deep Research also opens the act's recordings of the song with the same
  title and a length within 2 s (Dwight Twilley Band "I'm On Fire": *Sincerely*, 1976, above the
  1993 outtakes album, which is marked *the act's earlier album carries the same song v1*).
- `review.queue`, `review.approve`, `review.approve_all`, bulk approvals, Full Auto
  (`library.full_auto.preview` / `execute`) and the desktop Review: a researched title that only
  lowercases the file's title or drops its spaces or punctuation is not written; `proposed_title`
  is the file's title, the Review `reason` ends with *Keeps the file's spelling of title "..."
  (research drops its capitals, spaces or punctuation).* and the Full Auto item lists `title` in
  `spelling_kept_fields` with a warning. `review.approve_values` still writes exactly what the
  reviewer supplies.

<a id="tagged-live-album"></a>
**Live albums, titles that differ by words, act renames on the identity route** (see
[business logic](../business-logic/live-albums.md#tagged-live-album)):

- `library.process`, `library.deep_research` and Full Auto's research: when no opened recording
  carries the file's own album and the album is the act's own, research asks one cached MusicBrainz
  album search; a release group of that title by the act typed Live marks every proposal of another
  album, except one the fingerprint names, with *file comes from a live album; proposal is a studio
  release v1* in its `query_summary` (The Band "It Makes No Difference" tagged *The Last Waltz*).
  Such a proposal is never strong; Full Auto keeps the release and may record *Kept current: live or
  remix source*. Proposals carry the stamp *tagged live-album policy v1*.
- `library.full_auto.preview` / `execute`: a proposal whose title differs from the file's tag title
  by words (not by case, punctuation, diacritics, a respelling, a featured credit, a version label,
  a part designation or numbers) is declined with `requires_attention` and
  `recovery_classification` `{"reason": "tags_title_names_another_song"}` unless the fingerprint
  confirms the proposed recording; nothing is written (Eric Clapton "Blue Eyes Blue" for "Pretty
  Blue Eyes"). The older filename-against-tags reasons are reported first.
- `library.full_auto.preview` / `execute`, identity route (`release_preserved`): a researched credit
  that names the act of the file's credit by another name ("The Supremes" -> "Diana Ross and The
  Supremes", "P!Nk" -> "Pink", "Matchbox 20" -> "Matchbox Twenty") is not written unless the file's
  album artist tag carries it or research proposes the file's own album; the item's `locked_fields`
  names `artist` and the decision keeps the file's credit. A dropped featured credit under
  `featured_artist_policy` "primary_only" and another act entirely keep their rules. Review,
  `review.approve`, Approve All and `review.approve_values` do not apply this rule.

<a id="much-longer-file"></a>
**Much longer files and the fingerprint's own recordings** (see
[business logic](../business-logic/much-longer-files.md#much-longer-file)):

- `library.full_auto.preview` / `execute`: when the Review row's file is more than 1.5 times as long
  as the proposed recording (`duration_local_seconds` against `duration_expected_seconds`, a
  material anomaly) and the fingerprint does not name that recording, no route writes its album,
  date or cover: confident title, artist and composer fixes are written with `release_preserved`,
  and with nothing else to write the item is `manual_release_review` with `recovery_classification`
  `{"reason": "file_much_longer_than_recording"}` (Lou Rawls "World of Trouble", 441.6 s, for the
  191.5 s take on *Black and Blue*). A saved automatic approval of such a proposal is replayed with
  its release kept. Since 0.9.10 a length that Review warns about holds the whole song instead
  (`manual_release_review`, for a file that is longer or shorter than the recording): Full Auto
  writes nothing until a person approves it. That includes many radio edits and longer album versions.
- `library.process`, `library.deep_research` and Full Auto's research: a proposal the file is that
  much longer than does not carry *identity from the edit's own recording v1*. The recordings the
  file's fingerprint names that research did not open are read (at most 12; cached or already read
  ones are free, at most four requests) for one that carries the song on an album of the act (also
  under another credit, "The Jimi Hendrix Experience" for "Jimi Hendrix") with the file's length;
  one that agrees with the file is proposed (*AcoustID fingerprint recording lead*), and a later
  album is marked *the act's earlier album carries the same song v1* in its `query_summary`, never
  strong.
- AcoustID identification (`library.process`): the same mark across the recordings it opened and the
  fingerprint's unopened recordings the MusicBrainz cache holds (never requested); a marked proposal
  ranks below every unmarked one.
- Saved runs change when research or identification runs again. Review, `review.approve`, Approve
  All and `review.approve_values` do not apply these rules.

<a id="contextual-artwork"></a>
**Covers of the target album and a live album the fingerprint names** (see
[business logic](../business-logic/artwork-and-covers.md#contextual-artwork-0735) and
[the live album](../business-logic/live-albums.md#fingerprint-live-album)):

- `artwork.discover`, `artwork.discover_many`, `artwork.embed.preview` (which rediscovers when its
  remembered discovery is gone) and Full Auto's cover step: a `plex` or `local` candidate whose
  preview is the file's own embedded front cover (the same bytes, or a difference hash within 8) is
  not in `candidates` and cannot be `recommended_candidate`; `source_outcomes` then holds
  `{"source": "<source> own cover", "state": "no_match", ...}` (for example "Plex own cover",
  "Local sibling track own cover"). Choosing that image in `artwork.embed.preview` fails with
  *Artwork selection is not present in the current discovery result.* (Perry Como "O Holy Night":
  the new album's Plex poster was the compilation cover still in the file).
- The `plex` candidate also needs the Plex album the file is in to have the candidate's album title
  (a trailing qualifier aside) and an album artist that is not another act than the candidate's
  artist and album artist. A candidate without an album is unchanged.
- Full Auto never embeds `plex` or `local` covers unattended (as before): a written album change
  without a cover of the new album still reports `artwork_stale` with `artwork_stale_reason`
  `no_safe_candidate`; the warning reads *No safe album artwork candidate was discovered.* when only
  the file's own cover was found.
- `library.process`, `library.deep_research` and Full Auto's research: when a recording the file's
  fingerprint names (read from research or the cache, never requested) agrees with the file and sits
  on the file's own album typed Live, a proposal of another album gets *file comes from a live
  album; proposal is a studio release v1* unless the fingerprint names its recording at least as
  strongly (The Moody Blues "The Voice" tagged *A Night At Red Rocks*: concert recording 1.0, studio
  0.974). Saved runs change when research runs again.

## Release holds

Full Auto reports `manual_release_review` with recovery reason `catalog_identifier_album_title` when
the proposed/current candidate album is a bare, checksum-valid 12–14-digit GTIN-shaped identifier.
This is an ambiguity hold, not an assertion that every numeric album is invalid. Short numeric
titles remain allowed.

The check precedes metadata/artwork/Plex release publication even for an unchanged album or a saved
automatic approval; explicit manual Review decisions still govern. Cached proposal rechecks and
candidate-bound sibling artwork reject the same ambiguous authority.

Resolve the real release title and exact recording membership, or explicitly approve the intended
title; no replacement title is guessed. Independently authorized Artist-only Plex repairs remain
available; they do not publish the album.

Release-policy fixed weights are summed in hundredth units before one final
conversion, preventing an intended 0.45 from becoming 0.44999999999999996. Continuous similarity is
not rounded. The independently corroborated MusicBrainz 0.45 branch accepts that exact legacy float
only; two steps below, materially lower scores and missing evidence remain ineligible. It does not
alter recording thresholds, other confidence branches, manual protection or source/version checks.

Independently corroborated studio-album proof can also confirm the same named media Album and Album
Artist. Such a track can enter canonical Plex repair even when no managed media field needs a write.
This path requires exact normalized album and album-artist agreement, dated catalog evidence and the
independent provider IDs, proof markers and confidence thresholds.

Different named releases or editions, album-artist conflicts and unsupported local tags remain
ineligible. Manual decisions, source and version checks and the exact automatic artwork scope apply
as always.

Full Auto holds MusicBrainz-derived proposals whose matched edition is more than one calendar year
later than the album group's first year. The terminal outcome is `manual_release_review`, with
classification reason `original_recording_membership_unproven`. An old group date does not prove a
recording appeared on the original tracklist rather than as a later bonus/live/mixed addition.

Saved automatic approvals and unchanged-Album proposals are rechecked before publication; explicit
manual approvals remain authoritative. This automatic-only guard uses the dossier's dates and makes
no network request. It is not complete original-tracklist verification.

## A store-graphic hold holds the whole track

A store-graphic hold holds the whole track, and an album change that keeps an old compilation cover
is flagged. Business rules: [the whole-track hold and the
flag](../business-logic/artwork-and-covers.md#store-graphic-hold-0772). Both settings are read and written with
`settings.get` / `settings.update` (HTTP `GET`/`PATCH /v1/settings`, MCP `settings_get` /
`settings_update`), and `library.full_auto.execute` reports the outcome.

| Setting | Values (default first) | Where it shows |
|---|---|---|
| `full_auto_store_graphic_cover` | `keep_current`, `never_embed`, `embed`, `hold`, `hold_cover` | `hold`: outcome `store_graphic_cover_held` (requires attention; never settled as `verified_as_is` or kept), nothing written (no `metadata_operation_id`, `filename_operation_id`, `artwork_operation_ids`, no Plex lane), `artwork_store_graphic` `held`, `proposed.not_written`, `recovery_classification.approval` (`not_made`: Full Auto approved nothing; `kept`: an approval that existed before the pass, or a reviewer's, stands), `artwork_retry_paths`; result `store_graphic_cover_held_count` / `_paths`. `hold_cover`: the tags are written and only the cover is held (`artwork_store_graphic` `cover_held`). A current cover a reviewer wrote: `kept_reviewed` (not with `embed`). The preview binds every value but `keep_current` |
| `full_auto_store_graphic_album_change` | `flag`, `report` | `flag`: an item with `artwork_store_graphic` `kept_current` or `cover_held` whose album change was written reports `artwork_stale`, `artwork_stale_reason` `store_graphic_kept_current` / `store_graphic_cover_held`, `requires_attention`, `artwork_retry_paths` and the stale-cover warning, counted in `artwork_stale_count`; `report`: the store-graphic warning only. Not bound into the preview |

**Answering a hold.** Choose a cover for the track and run Full Auto again: `artwork_choices` in
the preview and execute, a cover decision (`review.decisions.record` with `kind` `cover`, taken as
the track's artwork choice under `reviewer_decision_covers_in_full_auto`) or a cover-only write
(`artwork.cover_only.preview` / `.execute`; the next pass keeps it, `kept_reviewed`). A reviewer
can also approve and apply the track in Review.

> [!NOTE]
> `artwork_store_graphic` `held` means the whole track was held; `cover_held` means the tags were
> written and only the cover is held.

## Byte-identical copies follow their written twin

A copy byte-identical to a file whose reviewed metadata was written should take exactly those
values, not whatever fresh research proposes for it (fresh research can propose other values or no
candidate at all; see [business logic](../business-logic/tags-and-names-a-write-produces.md#written-twin)). The rules:

- `library.identify`, `library.deep_research`, `library.process`, Full Auto's research,
  `review.original_albums.recheck` and `review.proposal_quality.recheck` first look up the file's
  *written twin*: another inventory file whose committed, apply-authorized metadata write started
  from exactly the file's current bytes (size and whole-file SHA-256), directly or after that file's
  truncated-frame repair or cover write, followed through that file's later committed writes to the
  latest one still in effect. Undone writes (any Undo that did not fail) and writes that left the
  bytes unchanged do not count; the write must execute an approved Review decision and change at
  least one managed tag of the original bytes visibly (case alone is no change). Several twins: the
  most recent write. The file is hashed only when a committed write started from a file of exactly
  its size (Full Auto reuses the SHA-256 its preview computed).
- With a twin, research records a completed run whose only candidate
  is exactly the values written to the twin: `provider` `written-twin`, title, artist, album, album
  artist, date, genre, composer, producer, publisher and track/disc numbers as written, confidence
  1.0, the twin's MusicBrainz release identifiers when it wrote that release's album, and
  `query_summary` (the Review reason) *Byte-identical to "<twin path>", whose reviewed metadata was
  written on <date> (approved in Review | approved by Full Auto); this proposal is the values
  written to it. written-twin v1.* `review.dossier.get` lists evidence `byte_identical_twin_write`
  (the twin, its file transaction and Review decision, the carried values) and
  `byte_identical_twin_cover` (the twin's cover, or why it is not carried). No provider request is
  made, and no retained artwork discovery is run for it.
- `library.process` researches such a file even when its research was settled or a provider retry
  is not due, until its proposal follows the twin; it does not research a proposal that follows its
  twin, and researches again one whose twin's write was undone or rewritten since. A file whose own
  latest decision is manual or a keep (Verified correct as is, Kept current) is never researched for
  its twin. The result adds `written_twin_carried` (tracks this pass carried).
- `review.approve`, Approve All, the bulk and desktop approvals and Full Auto approve a
  `written-twin` candidate exactly as written: no file-spelling or featured-artist projection, and
  no original-album recheck recommendation; queue-wide rechecks skip it like reviewer values.
  `artwork.discover` of a `written-twin` candidate without release identifiers searches the written
  album itself, as for reviewer values.
- `library.full_auto.execute`: such a track is approved (`decision_origin` `full_auto`) and written
  with exactly those values.
  - When the twin's front cover was replaced by a catalog image with a recorded URL and SHA-256,
    that image is the track's reviewed artwork choice (taken from discovery or downloaded from its
    URL and verified, `artwork_choice` `written_twin`; an explicit `artwork_choices` entry still
    wins).
  - Otherwise the track keeps its cover as the twin did (`artwork_stale_reason`
    `written_twin_cover_kept`, or `written_twin_cover_not_carried` for a Plex, folder or
    unverifiable twin cover, with the reason in `warnings`).

  Items add `written_twin` (`path`, `inventory_record_id`, `operation_id`, `written_at`,
  `decision_id`, `decision_origin`, `source_sha256`, `values`, `research_policy`, `cover_replaced`,
  `cover`, `cover_note`, `summary`) and the result adds `written_twin_count`. The twin is looked up
  again first.

  Holds (`manual_release_review`, never closed as Verified correct as is):

  - `written_twin_changed` (the twin's write was undone or rewritten since research, or the file
    changed);
  - `written_twin_policy_changed` (Full Auto approved the twin under other original-album or
    featured-artist settings than today's, read from the research stamp of the twin's approved
    candidate; a reviewer's approval of the twin is followed whatever the settings);
  - `written_twin_kept_current` (the file's own keep decision);
  - `manual_decision_protected`.

  A manual approval of the file is applied as it stands. Also:

  - `written_twin_values_doubtful`: Full Auto approved the twin itself and a written title, artist,
    album or album artist fails today's value checks (see below); the `recovery_classification` adds
    `written_twin_path` and `doubtful_values` (`field`, `value`, `why`);
  - `written_twin_version_changed` (Full Auto approved the twin itself and the copy is another
    version than the written title and album describe; `version_changes`: `version`, `evidence`,
    `value`), reported before value doubts, and a `date` among `doubtful_values` (see below).
- `library.written_twins.lookup` (`paths`, 1-256; HTTP `POST /v1/library/written-twins/lookup`, MCP
  `library_written_twins_lookup`, CLI `beatneat automation call library.written_twins.lookup
  --input-file paths.json`) returns per path `written_twin` (the document above, or `null`),
  `candidate_id`, `candidate_provider` and `proposal_follows_twin`, plus `written_twin_count`. It
  never writes or researches. Each item adds `value_doubts` (the doubted values, as
  above, for any twin) and `held_for_value_doubts` (doubts on a twin Full Auto approved itself).
  It adds `version_changes` (for any twin) and `held_for_version_change` (on a twin
  Full Auto approved itself), and `value_doubts` may name the `date`.
- **Value checks of a written twin.** A twin's write may itself be wrong, for example an album
  title that is a barcode such as "884501289993", and its copy would follow it. A twin Full Auto
  approved is followed only when none of its title, artist, album or album artist is
  a barcode-like catalog identifier (`title_is_catalog_identifier`, the check Full Auto applies to
  every researched album), only a number code (digits grouped by spaces or dashes: 8 digits for an
  album, 12 for a title or credit; an eight-digit date and short names such as "1985", "90125",
  "311" or "1-800-273-8255" are not), a placeholder ("Unknown Album", "[Unknown Album]", "Unknown
  Artist", "Track 05", "Untitled"; "Various Artists" as a track artist but not as an album artist),
  a path or file name (a drive, a backslash, an audio extension), or the copy's or twin's own
  composite file name ("Artist - Title" or numbered, unless it is the title). A twin a reviewer
  approved is followed as it stands.
<a id="written-twin-version"></a>
- **The copy's version and a kept date.** A twin's write may move a live recording to a studio album
  (a file named "Centerfield [live]-Copy(1).mp3" on a live album, written to the studio album
  "Centerfield"), or keep a compilation's later year as the date. A twin Full Auto approved is
  followed only when its written title and album keep the version the copy shows, by the rules every
  other Full Auto route applies to the file (source-version safety). The rules:
  - a version word in the copy's album (live, concert, demo, remix, mix, edit, version, acoustic,
    instrumental, extended, session, karaoke, mono, stereo, clean, explicit, outtake, alternate,
    re-recorded, take N, long/short cut, "... Naked") or a concert album title ("MTV Unplugged",
    "Live at ...") when the written album is another;
  - a delimited qualifier of the copy's title or its file name's title ("Centerfield [live]",
    "Soulshine (Radio Edit)"; not "Live and Let Die") when the written title or album is another;
  - research of these bytes (the copy's runs of its size, the twin's runs before its write) that
    marked a proposal as from a live or remix album, when the written album is another.

  The same word in the written album or a title qualifier, or a live or remix album title, keeps it.
  Otherwise `written_twin_version_changed` with `version_changes` (`evidence` `album`, `title`,
  `file name` or `research`).

  And a date the twin's write kept from the file (equal to the copy's current date) whose year is
  later than the written album's first release research gave (the twin's approved candidate of that
  album, or for a twin that followed a twin, the researched twin's) is a value doubt:
  `{"field": "date", "value": "2007", "why": "kept the file's own date, later than the first release of \"Learning to Crawl\" (1983) that research gave for it"}`.

## The dry-run plan

`library.full_auto.plan` answers, before any write, exactly what `library.full_auto.execute` would
do with each of up to 1,000 tracks. It takes the preview's arguments (`paths`, *`naming_template`*,
*`path_update_mode`*, *`artwork_choices`*; a track's cover decision is its choice, as in the
preview) and refuses what the preview refuses (Full Auto off, unknown paths). Instead of a separate
copy of Full Auto's checks, the plan calls the code execute runs (`_full_auto_decide_track`: the
route selection, Full Auto's approval with its locks, a reviewer decision becoming the approval, the
album artist, the naming preflight and the rehearsed tag write; then the shared hold helpers: the
compilation sleeve, the held-cover precheck, "Verified correct as is" and the other settled holds),
so it cannot drift from a write.

**No write.** Those steps write the database on their way (an approval, a reopened research run, a
settled hold). The plan decides each track in a **database rehearsal**: one transaction on its own
connection that every session of the decision joins (savepoints) and that is always rolled back; a
write that bypasses it is refused before it runs. No media, Plex or provider request, and no
database row is kept (`media_changed` and `database_changed` are false).

SQLite's write lock is held from a track's first rehearsed write to its rollback (milliseconds); a
track refused the lock by a concurrent writer is decided again. Covers are never fetched.

Each item:

| Field | Meaning |
|---|---|
| `tier` | `strong` (Full Auto approves the proposal on its own, every field), `moderate` (a Review proposal another route or a hold takes), `hidden` (candidates Review does not show), `none` (no candidate) |
| `route` | `full`, `album` (locked fields: a disputed date, an unsafe artist, a doubtful title), `catalog`, `identity` (the release kept; title, artist, composer written), `replay` / `refresh` (an existing automatic approval), `manual` (a reviewer's Review approval), `reviewer` (a durable reviewer decision), `written_twin`, `discogs_proof`, `credit_model`; or `hold`, `settle`, `source_health`, `write_refused`, `lossless_conversion`, `error`; `decision_route` keeps the route a later hold overrode |
| `expected_outcome` | execute's outcome: `applied`, `no_changes`, `manual_release_review`, `verified_as_is`, `reviewer_kept`, ... |
| `hold` | `reason` (the hold's reason code), `message`, `classification` |
| `fields` | `write` (each field with its `current` and `planned` value), `lock` (fields kept although research proposed another value), `kept_spelling` |
| `candidate` | the approved proposal: `id`, `provider`, values, `researched` values, `release` (`provider_release_id`, `release_group_id`, `provider_recording_id`, `edition`) |
| `approval` | `origin` (`full_auto`, `existing_full_auto`, `manual`, `reviewer_decision`), `release_preserved`, `date_reason` |
| `album_artist`, `filename` | the album artist Apply writes; `rename` and `target_path` |
| `cover` | `action` `embed` (a reviewed choice: `source` `reviewed`, `reviewer_image` or `written_twin`, `resolved_at_write`; or a discovery the server remembers for the unchanged file: `remembered_discovery`), `discover` (Full Auto discovers and ranks the covers when it writes), `keep` (with `reason`), `keep_by_review`, `none` |
| `hold_cover` | a held track's reviewed cover: `embed` (`cover_only` without a Review candidate) or `excluded` with its reason |
| `provisional`, `research_due`, `inventory_stale`, `plex_fast_path`, `notes` | what may still change the decision: preparation would research the track first, the file changed since it was inventoried, or a Plex fast path may leave it as it is |

`counts` sums tiers, routes, outcomes, hold reasons, writes, covers and provisional items. Each
track is planned from the library as it is now (a decision that depends on a write earlier in the
same batch, such as a byte-identical twin written first, is planned without it), and a cover that
cannot be fetched at write time can still defer an album change or leave a cover-only retry, as
execute reports. Submitted as an operation run, the plan stops between tracks.

`POST /v1/library/full-auto/plan` with `{"paths": ["D:/Music/Artist - Title.mp3"]}`

`library_full_auto_plan({"paths": ["D:/Music/Artist - Title.mp3"]})`

## Planned batches

**Planned batches.** Three operation pairs take any number of files and plan their own batches:

- `library.duplicates.remove.batches.preview` (two or more `paths`): the named files' look-alike
  clusters (database facts only) and every track of each whole album they touch (read from the
  database: the split-expansion loop in one step, `added_album_files`) form components that are
  never split, packed under `duplicates_batch_max_groups` and `duplicates_batch_max_files`; each
  batch is previewed now (`library.duplicates.remove.preview`; a batch that finds more groups than
  planned is halved along its components) and its `confirmation_id` bound into the plan's.
- `library.full_auto.batches.preview` (one or more `paths`, the naming override and
  `artwork_choices`): the tracks of one album (folder and album tag; album artist and album tag
  when the album artist is not Various Artists) and the copies of one recording (one stored
  fingerprint: one identity decision) are one component; batches of `full_auto_batch_size`
  (default 128; an album of up to 256 tracks gets a batch of its own, a larger one is refused
  `component_too_large`); each batch's `library.full_auto.preview` binds its sources and settings.
- `library.recovery.restore.preview` (`run_ids`, `operation_ids` or both): every
  completed removal of the runs (a duplicates removal's `run_id`, a planned removal's
  `batch_run_id`, a Library Delete's `run_id`) or the named removals (with
  `recovery_restore_whole_albums`, the other removals of the same album in the same run:
  `album_companion_count`); each is restorable, `already_restored`, `recycle_bin`, `folder_art` or
  refused (`target_occupied`, `recovery_missing`, `recovery_changed`); restorable ones are batched
  by folder (`recovery_restore_batch_size`). A refused one keeps no other one back.
  `recovery_away` on a `recovery_missing` item means that the recovery folder can't be reached now.
  `playlists_left` names the playlists that stay as they are, as in
  [the restore of duplicates](duplicates.md#duplicate-copies-0761).
  `playlists_waiting` (`path`, `code`, `message`) names playlists that can't be opened now
  (`playlist_busy`, `playlist_folder_away`, `playlist_unfinished`). Then nothing is restorable and
  there is no `confirmation_id`. It is not kept as a refusal: preview again later.

The executes take the preview's `batches` back with the plan's `confirmation_id` (the plan digest
proves they are the previewed batches, in any order of their paths) and run them one after another
through the unchanged single operations: each batch re-plans and refuses on any change, so a batch
that changed since the preview is skipped (`batch_changed`, nothing of it written) while the others
run. In CLI, HTTP and MCP, use `settings.update` before previewing. The existing
`batch_failure_policy` values `stop` (default) and `continue` decide at batch boundaries.
Choose `stop_file` for the first failed file, `skip` to keep going or `pause` to pause
after `batch_failure_limit` failures (1 to 10,000, initially 3). The limit spans batches.
The same setting controls Plex re-sync and Various Artists repair. Each result reports
`file_counts` with `failed`, `skipped` and `not_started` for this segment. A lost writer,
an unsafe backup or a full disk always stops work. Use `operations.runs.resume` after
`failure_threshold` to continue with a new allowance. Direct calls need a fresh preview
of remaining files. A changed batch also needs a new preview. The bulk
restore re-plans before it starts (any change: preview again), restores each removal through the
verified `duplicates.restore` path, undoes each metadata carry whose copies are all back
(`undo_metadata_carry`) and re-synchronizes the restored files with Plex in paced batches
(`synchronize_plex`, default `recovery_restore_plex_sync`).

**Undo of a restore.** The result's `undo` names the `restore_run_id` and says whether an Undo is
`available`:

1. `library.recovery.restore.undo.preview` (`restore_run_id`; without it, the newest restore that
   has one) lists the songs that can go back (`undoable`), the ones that stay with a reason
   (`refused`), the playlist changes and what each kept copy gets back (`gives_back`).
2. `library.recovery.restore.undo.execute` takes the `restore_run_id` and the `confirmation_id`.
   A playlist BeatNeat can't change exactly needs the preview's
   `playlist_exception_confirmation_id` too.

Songs that share a rating or a tag write go back together or stay together. The songs move to the
managed recovery folder; the result's `operation_ids` (songs and companion files) restore them
again. A confirmation works once. Restores made before 0.9.10 have no Undo and are refused.

The result's `status`:

| `status` | Meaning |
|---|---|
| `completed` | Every song of the plan moved |
| `partial` | Some moved; `failed` names the ones that stayed |
| `failed` | None moved, and the kept copies are as they were |
| `stopped` | A Stop between songs or while the files were read; `remaining_count` are left |

`unfinished` (`unfinished_count`) lists songs that left the Library without a finished record, each
with its `recovery_path`:

- The next start of BeatNeat finishes them, or of its server when the server does the writing. The
  kept copy keeps what it got.
- The Undo stops there (`remaining_count` songs wait). Preview it again after the restart.
- A finished song is then refused as `already_undone`. The message names each playlist that
  another program saved in the meantime; BeatNeat leaves it as it is.
- A song still refused as `move_unfinished` names its recovery copy.

`gives_back.ratings[].since_restore` names the rating, plays and Plex tags a song got after the
restore. They go to the kept copy with the rest. When they can't, `duplicate_copies_carry_user_data`
decides: `carry_or_refuse` refuses the song (`plex_data_stays`, or `plex_not_checked` when Plex
doesn't answer); `carry_best_effort` leaves them behind and names them in `notes`.

```powershell
uv run beatneat automation call library.duplicates.remove.batches.preview --input-file named.json
uv run beatneat automation runs submit library.duplicates.remove.batches.execute --input-file plan.json --wait 7200
uv run beatneat automation call library.recovery.restore.preview --input '{"run_ids": ["0f0e0d0c0b0a09080706050403020100"]}'
```

HTTP `POST /v1/library/full-auto/batches/preview` with
`{"paths": ["D:\\Music\\Incoming\\a.mp3", "D:\\Music\\Incoming\\b.mp3"]}`, MCP
`library_full_auto_batches_preview`, `library_duplicates_remove_batches_execute`,
`library_recovery_restore_execute`.

**Standing refusals.** An item a planned run refused (a Full Auto file the writer refuses,
`write_refused` or `source_recovery_required`; a duplicate group refused for its own reason; a
restore whose target is occupied or whose recovery copy changed) is remembered with its state (the
inventory row's size and modification time, a group's members, the target's file) in one bounded
settings document of the database (at most 50,000 refusals, `batch_refusal_memory_days`). While the
state is unchanged the next plan skips it (`standing_refusals`, `standing_refusal_count`) instead
of filling a batch with it again (`batch_skip_standing_refusals`); `retry_refused` takes such items
in once. A refusal that follows from another group's (`album_split_selection`,
`album_removal_blocked`) is never remembered, and a write or restore of the item clears its entry.

**As runs.** Submitted through `operations.runs.submit`, the planned executes report progress per
batch (Full Auto: per track, with each track's receipt as an item) and stop between batches at a
cancel or pause (Full Auto between tracks); a resumed planned run runs its own batches again, and
the ones that already ran are skipped as changed. `plex.check`, the re-sync and the planned
previews report progress and stop between files or batches.

## Tranche jobs

Writing a reviewed group of tracks by hand takes many operator steps (record the decisions, write
in batches, verify, check Plex, finish the deferred covers, compare what was not written) with
scripts and notes as the state. `library.tranche.execute` runs a decisions document as one job
the server keeps (tables `tranche_jobs` and `tranche_job_items`):

| Step | What it does |
|---|---|
| `freeze` | resolves each item's file (a current or former path, through the path history) and hashes it; a file whose hash is not the `sha256` the review saw is skipped (`source_changed_since_review`), unless a recorded truncated-frame repair explains it |
| `pilot_record` | records the pilot's decisions as durable reviewer decisions (`review.decisions.record`): `candidate` by MusicBrainz `release_id` (a `candidate_id` is bound as its release, never as the research run's candidate), `values`, `keep`, `hold`; a stable cover pin as a `cover` decision |
| `pilot_write` | writes the pilot with Full Auto in batches the tool plans (`library.full_auto.batches`: an album's tracks and a recording's copies are never split, standing refusals are skipped, batches of `full_auto_batch_size`), each item's cover passed as `artwork_choices` |
| `pilot_verify` | checks each pilot item: the decision carried out, the written file reading back the written values, the reviewed cover embedded, no deferred album change |
| `gate` | stops the job (`gate_failed`) when more pilot items failed than `tranche_gate_max_failures`; `continue_after_gate` accepts them; `stop_after_pilot` pauses after a passing gate |
| `record`, `write` | the rest, the same way; a batch whose files changed since the plan is planned again once |
| `plex` | the Plex check (`plex.check`) finds every written file in Plex by its exact path (a renamed file's new item, multi-part items, Various Artists originals); with automatic Plex sync the files that differ go through the paced re-sync engine and are checked again; folders Plex never listed are diagnosed (`plex.check.folder`) |
| `finish` | writes again an album change Full Auto deferred because its cover could not be fetched, and runs the pending cover-only retries (`artwork.cover_retries`) |
| `unwritten` | hashes every file the decisions did not write and compares it with its frozen hash: `unchanged`, `changed`, `missing` |
| `receipt` | one receipt: counts by decision and outcome, the pilot and gate, Plex, finish, the unwritten check, operations, the items needing attention, each step's times |

**The document.** `items`: `[{path, decision, ...}]` with `decision` one of `automatic` (Full Auto
decides), `candidate` (`release_id` or `candidate_id`, optional `recording_id`, `locks`), `values`
(`values`, `locks`, optional `release_id`), `keep`, `hold`; and optionally `note` (the decision's
note; a default names the job), `cover` (a reviewed cover pin as `artwork_choices` takes it),
`sha256` (the file's hash when it was reviewed), `pilot` (`true` puts the item in the pilot,
`false` keeps it out) and `label`. The pilot is the items marked `pilot`, else up to
`tranche_pilot_size` items taken in turn from each decision kind. `library.tranche.preview`
validates and resolves the document and returns its `confirmation_id` (none while a problem
remains); `library.tranche.execute` with `items` and that `confirmation_id` creates the job (the
same document again continues its job, or reports it `already_completed`), with `tranche_id` it
resumes one.

**Confirmations and candidate decisions.** `operations.runs.submit` refuses a
`library.tranche.execute` run with `items` and no `confirmation_id` (HTTP 400, the reason in
words) before it creates a run, so a job never starts from a preview receipt whose
`confirmation_id` is null. A confirmation that does not match
names the document's `document_sha256` and the job's name. A `candidate` decision whose candidate
names no MusicBrainz release (a written twin, a Discogs proof, or its `discogs-release-N` id) is
recorded as the candidate's own values (`title`, `artist`, `album`, `album_artist`, `date`,
`genre`, `composer`, the positions; locked fields left out), the candidate kept as the decision's
`evidence`; the preview's item shows `converted_from: candidate`. `lock_title`, `lock_artist`,
... name the `title`, `artist`, ... locks. A written track with Full Auto's attention lists each
reason in the receipt (`full_auto_release_position_review`, `full_auto_filename_collision`,
`full_auto_artwork_retry`, ...), and the item's `full_auto_attention` gives each with its message.

**Resumable.** A finished step is never run again, an item that has its outcome is never written
again (a file an interrupted attempt already wrote is told apart by its frozen hash), and the job
stops between tracks or batches: `operations.runs.pause` / `cancel` (a stopped job is `paused`,
`stop_reason` `stopped`), a drain with `stop_runs`, the gate, or an error (`failed` with
`error.step`; resumable). The record steps stop between items too, and a drain's pause is resumed by
the restarted API server ([deploying while runs are in
flight](servers-clients-and-runs.md#deploying-while-runs-are-in-flight)). Submit it as an operation run so the client stays
free:

`POST /v1/operations/runs/submit` with
`{"operation": "library.tranche.execute", "arguments": {"items": [{"path": "D:/Music/A.mp3", "decision": "keep", "note": "Right as is."}], "confirmation_id": "<from the preview>"}}`

`library.tranche.get` (`tranche_id`, *`items_offset`*, *`items_limit`*, *`state`*) returns the job,
its `steps` with their summaries, `counts`, a page of items (each with its `decided` document,
`state`, Full Auto `outcome` and receipt in `detail.full_auto`, `verification`, `detail.plex` and
`unwritten_check`) and the `receipt`; `library.tranche.list` (*`status`*, *`limit`*, *`offset`*)
lists the jobs. A completed job and its items never change (the migration's guards).

`POST /v1/library/tranche/preview` with
`{"items": [{"path": "D:/Music/A.mp3", "decision": "candidate", "release_id": "87654321-4321-4321-8321-cba987654321"}], "name": "pilot-1"}`

`library_tranche_get({"tranche_id": "0123456789abcdef0123456789abcdef"})`

With the plan, a 1,000-track group is about five operator steps: select the group, research it
(`library.deep_research` as a run), plan it (`library.full_auto.plan`) and review it into a
decisions document, preview the tranche, and run it (`library.tranche.execute` as a run).

## Tranche jobs: decisions already carried out

**Already as decided** (`library.tranche.execute`, step `pilot_verify`). A candidate or values
decision whose Full Auto outcome is `no_changes`, `no_changes_plex_synchronized` or
`no_changes_plex_partially_synchronized` is read back (the decided values; the file's front cover
against the pin's `sha256`, `image_sha256` or Full Auto's `artwork_choice_payload_sha256`) and
passes as `verification` `already_as_decided` (counted under that name in the step's summary and
the receipt); a mismatch fails (`read_back_<field>`, `read_back_cover`).

## Timing of each tranche step

**Timing for every step.** Each tranche step's state has `timing` (`step_seconds`; freeze
and unwritten add `hash_seconds` and `hash_count`); the receipt's `timing.steps.<write step>`
keeps `batches` (each batch's Plex sub-phases, provider waits and discoveries). Batch timings add
the phase `provider_wait_seconds` (waits for a shared provider limiter or a retry delay; not part
of `decision_seconds`), `provider_wait_all_callers_seconds` (every caller's waits together) and the
counter `preview_downloads`; a planned run's `timing` adds `batches`.

## Write-path result details

The behavior by area; the rules and settings are in [How BeatNeat
works](../business-logic/tags-and-names-a-write-produces.md#write-path-0797a):

| Area | Behavior |
|---|---|
| `library.tranche.execute` / `.get` | A `frames_only` row whose write would change a value (title, artist, album, album artist, date, genre, track, disc, path: the Apply preview of its approval) is `not_written` with outcome `frames_only_other_change` and `detail.other_change` (`reason`, `field`, `current`, `written`, `rule`); its pilot verification is an attention problem, never a write failure. Under `tranche_source_checks` `run_missing` the freeze audits never-audited files and fingerprints those without a fingerprint (`detail.source_checks`: `audited`, `fingerprinted`, `decoded_fingerprint`; the freeze summary's `source_audited`, `source_fingerprinted`, `source_fingerprint_decoded`; its timing `source_checks_seconds`), and the retry round retries `source_recovery_required` rows whose audit or fingerprint was missing (class `audit_missing`) |
| tranche receipt | `undo` (`count`, `per_item` `review.undo`, `operation_ids`, `bulk` `library.stale_frames.rewrite.undo`), `frames_only_skipped`, `filename_collisions` (`numbered`, `same_audio`, `duplicates_follow_up`, `title_rows`), `needs_good_copy` (each damaged source: `damage`, `candidates` with `proof` `fingerprint_twin` / `same_title_and_length`, `lossless`, `bitrate_kbps`, `integrity`; `follow_up` `library.duplicates.remove.preview`) and `needs_good_copy_count`, `display_equal_written`, `display_equal_skipped`; attention entries may carry `other_change` |
| `library.tranche.preview` | Values rows of one album or show whose titles repeat take the numbered titles (Repeated titles, `title_repeat_suffix`): `title_repeats` (`index`, `path`, `given`, `numbered`), `title_repeat_count`, items `title_repeat` (`given`, `numbered`, `setting` `title_repeat_suffix`, `rule` `Repeated titles`) |
| Full Auto items (`library.full_auto.execute`, tranche details) | `backup_retained` and `undo` (a frames-only write keeps its backup: `frames_only_backup`), `value_substituted` (`field`, `given`, `written`, `rule`; `manual_value_convergence` `record_substitution`), `reviewer_values_not_written.rule`, `filename_numbered` (`occupied`, `written`, `class` `repeated_title` / `other_audio`, `title_row`), `display_equal_written` / `display_equal_skipped` |
| `review.apply.preview` / `.execute` | The preview adds `value_convergence` (`album_artist`: `approved`, `written`, `rule`, `steps`, `substituted`; a rule that names a setting carries it in parentheses: `preferred_spelling (artist_name_preferred_spellings)`, `name_authority (artist_name_canonical_source)`, `release_billing (artist_name_release_billing)`, `plain_name (album_artist_accompaniment_credit)`; `reviewer_values_not_written.rule` and `other_change.rule` use the same names); the result adds `filename_numbered`; a `filename_collision` of the same audio adds `class` `same_audio` and `follow_up` |
| `review.approve`, `review.approve_values` | `approval_conflict` (`previous_decision_id`, `seconds_apart`, `previous`, `current`, `note`) when another approval of the file with other values was recorded within `approval_conflict_seconds` |
| `library.approved_contradictions.audit` | `superseded_approvals` (`path`, `written_decision_id`, `later_decision_id`, `seconds_apart`, `written`, `later`) and `superseded_approval_count`; `linked_recording_ids` (`recording_ids`, `paths`, `basis`); a pair's `identity` may carry `window_class` (`fingerprint_window_compare`) |
| `library.stale_frames.rewrite.execute` | `skipped` entries add `other_change` (`field`, `current`, `written`, `rule`); the reason names the values (`other_change: album_artist ('The Go-Go's' -> 'Go-Go's')`) |
| `library.title_repeats.audit` (read-only) | `paths` or `limit` (1-1,000 albums) / `offset`: `albums` (`folder`, `album`, `album_artist`, `repeated`: `title`, `tracks` with `path`, `title`, `disc`, `track`, `proposed_title`), `count`, `albums_total`, `next_offset`, `title_repeat_suffix`, `tranche_items`, `tranche_item_count`, `setting` (`title_repeat_suffix`) and `rule` (`Repeated titles`) |
| `library.fingerprint.missing` | `deferred_stale` (the rows `library.deep_research.deferred` lists for a stale or missing fingerprint; no `paths`) and `va_first` (Various Artists rows first); the result adds `deferred_stale`, `va_first`, `decode_fallback`; after a complete `deferred_stale` run `next_step` names `library.deep_research` with `paths` and `complete_deferred` |
| `library.fingerprint` and every fingerprinting path | A file fpcalc cannot read to its end (an error, or a fingerprint under 80 % of min(length, 120 s)) is fingerprinted from ffmpeg's error-tolerant decode (`fingerprint_decode_fallback`) |
| Deep Research | Research version `41-recording-signals-0797`: the near match of Soundtrack mix close to the album version (`album_choice_near_match_mix`) must be another mix of the same take by the 15-second windows; a stereo file whose lead predates `stereo_era_first_year` carries the stereo re-recording marker (an identity hold under `hold`, reason `stereo_rerecording`); a Wikidata film or TV entity linked as the album dates nothing |
| `settings.get` / `settings.update` / `settings.conflicts` | The fifteen settings above; the rule-conflict detector adds the rules Repeated titles; Reviewer values; Album artist convergence: spelling; Taken file names; Stereo re-recordings; Film premiere dates; and five pairs |

## Plex tail, stored covers and lane conflicts

The behavior by area; the rules and settings are in [How BeatNeat
works](../business-logic/operations-providers-and-performance.md#group-processing-0796-part-c):

| Area | Behavior |
|---|---|
| `library.tranche.execute` / `.get` | `tranche_plex_rechecks` `plex_step` (default): the rest's batches leave their delayed Plex re-checks to the plex step; its summary adds `delayed_recheck` (`deferred_to`, `deferred_count`, `waited_seconds`, `renamed_count`, `renamed_reverified`) and its state `timing` (`deferred_wait_seconds`, `check_and_resync_seconds`, `audits_seconds`); items' Full Auto details add `plex_delayed_recheck_deferred` (`to`, `verdict_at`); the receipt's `timing` adds `per_written_track_all_steps` (`elapsed_seconds`, `plex_step_seconds`); the record steps' `timing` adds `record_seconds` and `recorded_count`, the freeze's `recovery_warmup_walks` (a background walk of old recovery figures started); a frozen file skipped as changed adds `detail.changed_by` (`operation_id`, `kind` metadata / artwork / repair, `occurred_at`, `tranche`, `message`) |
| `library.tranche.preview` | Items may carry `depends_on` (setting keys, or open questions by any other text), `question` and `decided_by` (a path); the result adds `overlaps` (other jobs not finished naming the same tracks: `tranche_id`, `name`, `status`, `count`, `to_write_count`, `paths`), `overlap_count` and `overlap_warning` (a warning, never a problem) |
| `library.tranche.accuracy` (read-only) | `tranche_id` with `plan` (a `library.full_auto.plan` result) or `plan_run_id` (its operation run), `limit`: `tool_alone_share`, `eligible_count`, `tool_alone_right_count`, `categories`, `note_tags`, `by_decision`, `items`, `baseline` |
| `library.ruling_impact.preview` (read-only) | One of `setting` (with `value`, else its saved value), `question`, `decided_by`; `limit`: `rows` (each with `reasons`), `count`, `follow_up` (`name`, `items` for `library.tranche.preview`), `next_step` |
| `library.full_auto.execute` | Delayed re-check results may be `{status: deferred, deferred_to, deferred_count}`; the first delay counts from the lanes' verdict; `plex_sync` adds `poster_upload_shared_count`, `artist_wait_seconds`; regroup summaries add `kept_count`, `kept_paths`; `timing` adds `plex_lanes_seconds`, `plex_artist_wait_seconds`, `provider_wait_seconds` and the `artwork_discovery` phase |
| `library.full_auto.batches.execute` | With `tranche_plex_rechecks` `per_run` inside a tranche: `plex_delayed_recheck` (the run's one delayed re-check) and `timing.plex_run_delayed_recheck_seconds`; each batch's `timing` keeps its Plex sub-phases |
| `artwork.discover`, `artwork.discover_representative` | `status` `complete` / `incomplete` and `sources_not_searched` (`source`, `reason` `cooldown` / `failed` / `deadline`, `summary`, `cooldown_remaining_seconds`); with `artwork_discover_cooldown` `wait`: `cooldown_waited_seconds`, `searched_again`; `artwork.discover_many` `incomplete_count` |
| `library.deep_research` | An item may be `{disposition: skipped_known_hold, held_for}` or carry `held_for` (`decision_id`, `path`, `group`, `reason`, `matched_by`, `message`, `new_evidence`) |
| `library.deep_research`, `library.identify`, `library.fingerprint`, `library.process` | Admitted beside a write that holds some of their files (`research_lane_conflict` `skip_conflicting`): they research the others and add `skipped_lane_conflict`, `skipped_lane_conflict_count`, `lane_conflicts` (items `skipped_lane_conflict`); a call whose every file is held is refused with HTTP 409 `lane_conflict` as before |
| `settings.get` / `settings.update` | The ten settings of the table in the [changelog](../../CHANGELOG.md) |

## Group processing: timing, gates and outages

Timing, gates, outages and planner statistics of group processing. The behavior by area; the
rules and settings are in [How BeatNeat works](../business-logic/operations-providers-and-performance.md#group-processing-0794-part-a):

| Area | Behavior |
|---|---|
| `library.full_auto.execute` | `timing` adds `preview_seconds`, `recovery_wait_seconds`, `recovery_walks`, `recovery_walk_waits`, `transaction_seconds`, `transactions`, `artwork_fetch_seconds`, `artwork_fetches`, `decision_seconds`, `plex_inline_seconds`, `plex_tail_seconds`, `lane_wait_seconds`, `sqlite_seconds`, `sqlite_statements`, `sqlite_busy_wait_seconds` (null), `identity_reuses`, `rehearsal_reuses` and `recovery_usage` (the capacity checks' figures). A phase's time is exclusive on its thread; phases of overlapping threads may add up to more than the wall time |
| `library.full_auto.batches.execute` | `timing` (`batch_count`, the batches' phase times summed, `track_count`, `per_track`); each batch document its `timing` and, with `full_auto_plex_tail` `overlap_next_batch`, `plex_tail` (`mode`, `tail_seconds`, `overlapped_with_batch`, `next_batch_waited_seconds`). The run returns once every batch's Plex tail has finished; with a stop the batches not started are `not_run` |
| `library.tranche.execute` / `.get` | Each write step's state keeps `timing` (`plan_seconds`, `plan_count`, the batches' phase times, `per_track`); the receipt adds `timing` (`steps`, `writes`, `written_count`, `per_written_track`), `audits` (`spelling_splits`, `approved_contradictions`, `placeholders`: `count`, `paths`, `proposed_count`, `follow_up` with the operation, arguments and `confirmation_id`; or `error`), `retry_round` (`retried`, `classes`, `written`, `counts`, `still_failed`, `still_failed_count`, `skipped_stale`) and `database_statistics`. The gate summary adds `counts`, `problem_classes`, `attention`, `transient` and, with `tranche_pilot_auto_continue` `when_clean`, `auto_continued`. A Plex outage at the plex step: result `paused` true, `stop_reason` `plex_unreachable`, `plex_unreachable` (`since`, `step`, `error`). A failed gate or a pilot review: result `paused` true (the job's `stop_reason` stays `gate` / `pilot_review`). The finish step's `cover_retry_mismatch`; attention reason `cover_retry_mismatch` |
| `operations.runs.*` | A tranche run stopped at its gate is stored `paused` with `stop_reason` `gate_failed`, one paused for the pilot review `pilot_review`, one a Plex outage paused `plex_unreachable`. `operations.runs.resume` of a `gate_failed` run needs `{"continue_after_gate": true}` (refused without it); the same job continues, no new preview. The server resumes `plex_unreachable` runs once Plex answers (`operation_runs_resume_after_outage`; `system.activity` `runs.outage_resume` entries with `plex` true, reason `plex_unreachable`). `operations.runs.get` progress `blocking_phase` (`phase`, `label`, `seconds`) |
| `artwork.cover_retries.execute` | Each embedded item adds `verification` (`status` `matches` with `by` `sha256` / `perceptual_hash`, `mismatch` with `reason`, `distance`, `reference`, or `unverified`); a mismatch is kept pending (`requires_attention`); the result adds `verification_mismatch_count` and `verification_mismatch_paths` |
| Reviewed covers (Full Auto, cover retries) | A Cover Art Archive original too large or unsafe to decode falls back to the rendition whose SHA-256 is the pin, every time (rendition report `failure` `larger than the image size limit`); the original is remembered, so the next row asks for the pinned rendition first and the larger-rendition step skips it |
| `system.activity` | `database_statistics` (`reason`, `at`, `status`, `action` `analyze` / `optimize`, `seconds`, or `error`) |
| `settings.get` / `settings.update` | The nine settings of the table in the [changelog](../../CHANGELOG.md) |

**[Automation](../automation.md)** · Previous: [Review and Apply](review-and-apply.md) · Next: [Artwork and covers](artwork-and-covers.md)
