# Plex

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Duplicates](duplicates.md) · Next: [Library audits](library-audits.md)

| Capability | Current behavior |
|---|---|
| Setup | Fail-closed until integration is enabled and the keyring token, music library and both path roots pass a live test of the exact saved configuration (`plex.libraries.list`, `plex.status`) |
| Sync | `plex.sync.preview` / `.execute` (and `plex.folder_sync.*`, `plex.sync.cancel`) compare large selections in parts, let the desktop select individual fields and split albums separately, and publish the confirmed changes with scalar locks, hierarchy reparenting, artwork upload and full verification |
| Check | `plex.check` (read-only) compares every file with Plex: `synchronized`, `different`, `not_in_plex`, `misfiled`, `album_split`, `not_in_inventory` |
| Resync and regroup | `plex.check.resync.*` re-syncs selected files in paced whole-folder batches; `plex.regroup.*` merges stray containers into the album the tags name |
| Post-scan sweep | `plex_post_scan_sweep` = `automatic` checks the tracks any Plex scan created and repairs misfiled ones (`plex.post_scan_sweep.*`) |
| Artists | `plex.artists.audit`, `.repair.*`, `.merge.*`, `.various.consolidate.*`, `.agent_mismatch.*` and `plex.artists.journal` |
| Albums | `plex.album_duplicates.audit` / `.consolidate.*` / `.journal` and the split repair inside every sync |
| Various Artists | VA-tagged albums are filed under one "Various Artists" item (`plex_various_artists_tag_authority` = `enforce`); `plex.various_artists_splits.*` repairs splits |
| Playlists | Static playlist entries follow renamed, converted, moved and removed files (`plex_playlist_carry`, on; `plex.playlists.carry.*`, `plex.playlists.snapshot`) |
| Playlist recipes | Open from Library or Review with a fixed selection or a captured filter. Add rules for indexed metadata, pick a field order or reshuffle for a new playlist, and compare the old and proposed order for an existing playlist. Mood rules support confirmed bands and measured ranges with a selectable confidence policy. Preview the editor's unsaved rules or edits before Save (never confirmable). Scans read the BPM, key and mood tags of each file they read (WAV and AIFF ID3 chunks included), and the writer reads the songs still waiting in the background at low priority, once, pausing while the Library's folder does not answer. Confirm the exact preview and restore prior order from append-only history (`plex.playlists.recipes.*`, `plex.playlists.tags.read`) |
| Posters | Missing, unfetchable or much smaller posters are differences; `plex.posters.audit`, `.misidentified.audit` and `.repair.*` |
| Misfiles | `plex.misfiled.audit`, `plex.misfiled.list` and `plex.check.folder` |
| Joint credits | `library.joint_credit_ids.*` and the credited-name check |
| Health | Long outages and failed Plex database backups appear in `system.status` and `plex.status` |
| Links | `plex.track.links` returns Plex Web and app.plex.tv links without the token |

<details>
<summary>Sync, scans and verification</summary>

- **Undo in Activity.** A sync keeps the previous value and lock for each field and checks
  the result in Plex. Undo rechecks the same item and preserves earlier locks and later changes.
  Before moving a song, BeatNeat rechecks the album and album artist Plex showed during
  comparison, even if only one differed. A change to either stops the move.
  Old syncs without a field history, covers and merges cannot be reversed this way.
- **Matching.** A visible **Plex Setup** indicator links to Integrations while blocked. Matching
  requests nested Media/Part/file data. Over 2,000 unknown paths can trigger one catalog read
  for all parts of a comparison. Up to 500,000 identities are kept. For 30 minutes a complete
  listing of new songs can settle missing paths. Smaller selections normally start with indexed
  paths. A refresh can request a new catalog. Matching canonicalizes case,
  Unicode and smart/straight filename punctuation; Plex part files and library locations are read
  exactly (repeated and trailing spaces kept; empty, blank or NUL values rejected). Plex source
  identity needs complete normalized path authority or the single supported QNAP mount-prefix alias
  when the relative path is unique; a shared directory or filename suffix never authorizes another
  copy; persistent hints revalidate both mapped and Plex part paths. A wrong Plex title or artist
  cannot hide a physical path match; ambiguous matches fail closed. Files sharing a folder are
  looked up with one folder query (one page of 2,000 tracks with the trailing `/`; only exact path
  matches count).
- **Identity cache.** Path-to-rating-key identities are cached 30 days (non-secret); every hit gets
  a fresh rating-key read (64 per request) and exact physical-path revalidation; configuration
  changes, stale entries and mismatches evict it. The cache file is written only for new or changed
  identities or a day-stale expiry.
- **New-item binding.** Batch writers read Plex's highest track rating key before writing
  (`latest_track_rating_key`: `type=10`, `sort=id:desc`, one row); every comparison binds an
  unresolved path to the one item created since that holds exactly its spelling
  (`list_tracks_added_after`, 500 per page, at most 4,000; NFC, case kept, one holder). Full Auto,
  the duplicate removals and (since 0.8.37) the desktop's Apply, Bulk Apply and renames read the
  watermark (the desktop on its own thread as the write starts), so
  `plex_scan_progress_wait_seconds` and `plex_scan_wait_max_seconds` extend their waits while Plex
  indexes; a manual `plex.sync` keeps the bound. Renamed files get no lookup in the preview when a
  targeted scan covers their folder (`pending_discovery`).
- **Automatic discovery after desktop writes.** A rename or move previews the affected folders
  and defers discovery of the renamed paths until after Plex scans those folders. A comparison
  can make one bounded catalog lookup after the scan. Unresolved files appear in Activity and
  on the retry banner.
- **Files that still need you** (0.9.7). Each such file keeps its own reason and the steps that
  can work (`plex-attention-<profile>`). An artist Plex keeps offers Open in Review and Keep
  Plex's artist, with Undo; the overnight check keeps the kept artists
  (`plex.followup.get`, `plex.followup.keep_artist`, `plex.followup.reopen`).
- **The Plex tools** (0.9.8). Sync to Plex compares only the selection, lists split-album
  merges and the artists it will check, and keeps Synchronize off when nothing differs.
  Previews state their limits (256 rows). Plex playlists and playlist repeats undo only the
  playlist shown; Plex playlists show the proposed order, preview again after Save, keep a
  history per recipe and refuse more than 500 selected tracks. With artist names in your
  alphabet on, an artist under Plex's spelling in another alphabet is the same artist.
- **The Plex tools' new pages** (0.9.9). Sync to Plex shows the value in the file, in Plex now and
  after the sync. Only split album merges start unticked. A split album is
  merged only when the confirmation named it, or inside one folder. Plex artist items also merges
  artists that Plex lists twice. A random playlist keeps its order when songs come or go.
  0.9.10: Sync to Plex tests the saved Plex settings on its own page. Activity says in plain words
  what a sync did. Its Undo came with 0.9.11. The desktop checks scan neighbors outside the
  current selection with all fields excluded for that pass. Each comparison can repeat twice.
  If the selection still changes, the result distinguishes changed songs from unconfirmed ones.
  Verification keeps the field names from `full_comparison_differences` across parts. Differences
  outside the update appear as skipped and prevent a whole-song match.
- **Former folders.** After a write moved files to other folders, Plex is asked to scan the folders
  they left (`plex_rescan_former_folders`, on; 0.8.37): the desktop's automatic sync,
  `review.apply.execute` and Full Auto (`plex_former_folder_rescan`) request the scans, not
  waiting for them, so the old items and their playlist entries go when Plex finishes.
- **Writes.**
  - Title, track artist and date use scalar locks; album artist and album use Plex's supported
    joint hierarchy reparenting, independently of **Prefer local metadata**; artwork uses an
    exact-item refresh.
  - Sync sends `title.value` and `originalTitle.value` exactly as tagged; only the reparenting
    fields (`artist.title.value`, `album.title.value`) keep the ASCII display punctuation
    translation, and the folded comparison counts an older ASCII credit as synchronized.
  - A sync's parallel pass runs one reparenting edit per album artist before the rest, so Plex
    finds the artist instead of creating it twice. Metadata updates run in parallel, the residual
    hierarchy set is retried once serially after settling, and each fresh album parent is resolved
    before artwork uploads, so an outdated compilation parent cannot receive the cover.
  - Artwork is compared by bounded perceptual content fingerprints with a headless Pillow decoder;
    uploads respect Plex's 10 MB limit with bounded safe downscaling.
  - Plex mutations share an adaptive eight-request ceiling across both Full Auto lanes; transient
    429, 5xx and timeouts halve it with a bounded cooldown and 32 consecutive successes restore
    one slot (`plex_mutation_concurrency`).
  - After artist changes converge, one artist-level metadata refresh per verified cohort enriches
    biography data without Match/Fix Match, and authoritative fields are restored if they drift.
- **Blank Plex values.** A portable blank-media policy preserves Plex values by default, can flag
  them for review, or can clear only album and date; title, artist and artwork deletion stay
  fail-closed. Settings govern their logic everywhere: `plex_refresh_metadata` off uploads no cover
  (verification retry and post-edit upload included).
- **Scans.**
  - Scans are path-scoped; when Plex rejects a valid path-scoped refresh or selected tracks stay
    unmatched after retry, the confirmed operation requests one full Music-section refresh and
    resumes strict resolution.
  - A batch requests one targeted scan per renamed folder (Plex's refresh takes one path); sibling
    folders share one scan through their parent (`plex_scan_parent_min_siblings` 3, 0 off;
    `plex_scan_parent_max_subfolders` 40; never at or above a library root or the Plex root).
  - The wait watches the asynchronous scan with cancellation and a five-minute safety bound; it
    ends on activity (`plex_scan_end_on_activity`, on: once no `library.update.section` scan of the
    library has been listed for 6 s, a requested scan not yet listed counting as starting for 20 s,
    trusted only after Plex was seen listing a scan); a wait watching new items continues while
    Plex indexed one of its files within `plex_scan_progress_wait_seconds` (120, 0-900; 0 keeps the
    bound), up to `plex_scan_wait_max_seconds` (1,800, 300-7,200).
  - A chunked rotating probe (at most 64 pending paths through the direct `file=` query, the next
    6 s after the previous ends) ends a wait once every targeted track resolves to its own item;
    one scan watch is shared by every wait of a Full Auto batch and of one `plex.sync.execute`;
    telemetry includes `scan_wait_count`, `scan_wait_shared_count`, `scan_wait_probe_count`,
    `scan_wait_activity_done_count`, `scan_folder_count` and `scan_parent_merges`.
  - Removed copies' folders are rescanned once by duplicates removal, planned batches (once after
    the last), Library Delete and recovery restore, and Plex's listing is verified
    (`plex_rescan`).
- **Reads.** Unanswered Plex reads are retried after 2, 4, 8 and at most 15 s, up to
  `plex_read_retry_attempts` (4, 1-10) sends within one `plex_read_retry_seconds` (120, 0-900; 0
  never retries) window per operation; refused requests and anything that changes Plex are never
  sent twice; errors name the cause (`no response within 10 s`, `connection refused`,
  `connection reset`, `incomplete response`, `connection failed`, HTTP 429/502/503/504). Every
  reader of an artist's albums uses the section listing filtered by artist (`type=9&artist.id=`,
  `PlexClient.list_albums_of_artist`), never `/children` (Plex reclassifies albums, so the "Albums"
  hub is not stable); a listing Plex did not filter fails closed; an unreturned artist listing is
  `albums_unreadable`.
- **Verification.** Accepted scans and writes are polled over bounded convergence windows; final
  verification covers `applied` items (filename-only too) at the committed `target_path`; different,
  missing or partial snapshots set `plex_review_required`, `plex_review_message` and attention
  (`plex_review_required_count`, `plex_review_paths`). A synchronized authorized scope whose full
  comparison differs yields `no_changes_plex_partially_synchronized` with attention; artist-only or
  partial synchronization never authorizes the remaining fields. Merge counters deduplicate
  operation ids across lanes and chunks; missing evidence yields null, never zero. The Activity
  strip streams stage, count, ETA and terminal results (calculated separately for index lookup and
  comparison; bounded retries report their remaining window; unpredictable scan work says **ETA
  calculating**); automation returns the same ordered progress events. A cancelled preview sends no
  write-like request; a started execution records Cancelled History and reports requests Plex
  already accepted. A still-current preview is reused after exact source and settings validation.
- **Lanes in Full Auto.**
  - The pre-research lane publishes only the track artist (current, readable, integrity-passing
    source with a specific artist and no pending Review decision); album artist, album,
    consolidation and artwork wait for canonical release evidence.
  - The artist-only automatic path for tracks held in Review checks every historical decision,
    needs current-run candidate agreement, rejects explicit filename artist conflicts, rechecks
    source health and forces the field scope to the artist; it fails closed on unknown Review
    states without database work.
  - The repair-first lane works in write-ordered chunks of whole albums (at most 8 tracks, 3 at a
    time); a track not found by one complete lookup is probed by exact path for 10 minutes or until
    a scan is requested; agent mismatches are unmatched only when every track expects the same
    album artist (`plex_artist_mismatch`, `plex_artist_agent_unmatched_count`); the agent near-name
    check folds case, whitespace, punctuation, look-alikes, "&"/"and", a leading "The" and number
    words, counts `mbid://`, legacy Last.fm and Plex Music guids as agent matches and reports
    `various_artists_container`.
  - Path-stable tracks sync in background waves of at least 12 finished tracks
    (`BEATNEAT_FULL_AUTO_PLEX_WAVE_TRACKS=0` restores the old order).
  - Plex's track-artist comparison accepts no provider aliases.
- **Renamed tracks.** After Full Auto, renamed tracks are regrouped (`renamed_regroup`,
  `plex_delayed_metadata_recheck`); a moved track's cover goes to its new album only. The delayed
  re-check re-resolves every renamed track (at most 1,000) by physical path and re-syncs when Plex's
  artist, album, track artist, title or date differ or the track no longer resolves, also when the
  immediate regroup failed, for at most two rounds (`renamed_reverified_count`,
  `renamed_resynchronized_count`). Review Apply scans only the new folder of a renamed file.
- **Posters.** The delayed poster re-check runs 45 s after the Plex step
  (`BEATNEAT_PLEX_ARTWORK_RECHECK_DELAY_SECONDS`), covers only posters the batch changed or that
  still differ, and is skipped when nothing needs it (`plex_poster_recheck_skipped_count`); a second
  delayed check (`plex_second_poster_recheck`, on) checks once more and re-syncs what Plex put back
  (`second_recheck`). A poster Plex no longer has (HTTP 404), none, or one under half the cover's
  size is a difference (`plex_check_unfetchable_poster` = `poster_missing`, `plex_check_poster_size`
  = `smaller_is_different`) that sync and resync upload; the poster step after writes uploads to the
  album's current item, fetches it back, retries once and then reports `poster_not_applied`.
- **Retry and failures.** Retryable catalog failures persist exponential next-attempt times from
  about 30 s to six hours. A batch's failed post-write Plex step reports `plex_album_groups`
  `unavailable`/`failed` with `reason`, `cause`, `attempts`, `files`, `retry`/`next_action`
  (`plex.album_duplicates.audit`), `plex_reads`, `elapsed_seconds` and `performance`; the
  unification's sync reports `retry` as `plex.sync.preview` then `.execute` with exactly its
  `paths`, `fields`, `scan_roots` and `scan_required`. `plex.sync.preview` / `.execute` accept
  optional `scan_roots` and `scan_required`, `.execute` also `fields`; a sync preview binds
  `merge_album_splits: false` only when not the default (`plex_merge_sync_album_splits`, on).
- **Test & Discover** tries the configured Windows root, the Default location and the saved library
  roots with their parents; the folder picker starts in the configured folder. Apply containment
  accepts a saved scan root or the exact Windows library root persisted by Plex setup.

</details>

<details>
<summary>Check, resync, regroup, albums and Various Artists</summary>

- **`plex.check`.** Paths are resolved in bulk against the inventory, former paths through the path
  history (`plex_check_follow_renames`); each file is found by its exact path (`compare_plex`;
  `rekeyed` from `rating_keys` or the identity cache) with fresh reads of parts, container and
  artist (64 rating keys per request), and a file not found by path is looked for as another item's
  extra part with one folder query per folder (at most 128 folders). The compilation flag is read
  only for files without an album-artist tag, at most 5,000 per comparison and per audit by default.
- **Misfile rule** (`misfile_verdict`). Plex's album artist must name the file's album artist or
  artist (identity folding, containment of at least three characters, or
  `plex_check_misfile_similarity` 60 %); Various Artists only for a VA album artist (a VA original
  by decision is correct, `plex_check_va_originals_correct`); a composer-credited soundtrack under
  Various Artists is misfiled; an empty album artist with the compilation flag follows the VA rule.
  `plex.misfiled.audit` covers named artists, artists added since a time or the whole catalog;
  `plex.check.folder` gathers local and Plex evidence for a folder Plex never lists, then ordered
  suggestions (targeted scan, forced refresh `refresh?force=1&path=`, scanner log, a rename round
  trip as advice; `target_missing`).
- **Album splits and resync.** One folder's album in two or more containers
  (`plex_check_album_siblings`, at most 256 folders). `plex.check.resync.*` takes selected files (at
  most `plex_check_resync_max_paths` 5,000) in whole-folder batches
  (`plex_check_resync_batch_size` 256) paced by `plex_check_resync_pause_seconds` (30) and checks
  them again (`plex_check_resync_verify`); it leaves out `credited_name` and `id_names_one_member`
  files (`left_out`).
- **Regroup** (`plex.regroup.preview`, `.execute`, `.undo`, `.journal`; after `plex.check.resync`
  and a tranche's Plex step). One-track containers merge into the album the tags name, with a
  targeted folder scan when it is missing; journaled and undoable; `not_in_plex_after_scan`;
  verification settles (`plex_regroup_verify_attempts` 4, `plex_regroup_verify_delay_seconds` 30).
  Tracks whose tags Plex ignored are moved one by one to their tags' album and containers are never
  renamed (`plex_regroup_ignored_tags`); a shared container's album tracks are moved out one by one
  (`plex_regroup_shared_containers` = `move_tracks`; `refuse`); mixed duplicate-album groups are
  partly consolidated (`plex_album_consolidation_mixed_groups` = `same_folder_parts`;
  `whole_group`). A shared container the regroup keeps (its album's tracks already in it) is merged
  into its album by a later regroup.
- **Split repair inside every sync** (`automation/plex_album_split_repair.py`, after verification
  polls, residual retries and the artist enrichment wait).
  - It repairs exact release cohorts (an empty Plex date does not drop a track; a differing one
    does) and same-folder splits of the tracks it reparented: the artist's containers with the
    same album-title identity (editions apart, placeholders such as "[Unknown Album]" never)
    holding tracks of one folder.
  - The operation's own containers merge into the container that was there before (agent match,
    then most tracks, then oldest), else into the first of its own. A container is the operation's
    own only when it is not an online agent match, holds only tracks the operation reparented, was
    not their album before and has a rating key above the library's highest album key read at the
    start (`PlexClient.latest_album_rating_key`); any other container is only reported.
  - The duplicate-album audit's keep-separate rules decide every group; own containers still merge
    among themselves when the existing one is kept apart.
  - Each merge is journaled in `plex_album_merge_events` before the request (`origin`, `cause`
    `exact_release_cohort`/`same_folder_split`, `batch_id`, `folder`, every container with its
    track keys) and verified (primary present, no duplicate left, exact union of tracks, title and
    artist unchanged); there is no automatic Undo.
  - Sync results add the `album_consolidation_*` counts and items (`_checked`, `_split_count`,
    `_verified_count`, `_unverified_count`, `_failed_count`, `_kept_separate_count`, `_remaining`,
    `_own_split_remaining_count`, `_cross_artist`, `_watermark`); Full Auto's `batch_completed`
    adds `plex_album_container_merge_count`, `plex_album_split_count`,
    `plex_album_split_remaining_count`.
  - Cross-artist splits (one album's files under two Plex artists because album-artist tags
    differ) are reported only. The split check needs the library key
    (`album_consolidation_checked` false without it).
- **Duplicate-album audit** (`plex.album_duplicates.audit`, read-only).
  - The album catalog is paged 2,000 per request and cached 10 minutes; groups by Plex artist and
    title identity (case, accents, dashes, quotes, apostrophes, look-alikes, punctuation,
    "&"/"and", leading "The" and disc suffixes folded; edition words in a qualifier kept apart).
  - One page (`limit` 1-500, `offset`) or every group streamed to `<data>/reports/*.jsonl` from one
    code path (a paginated API alone would need thousands of calls for a library-wide summary, and
    a report alone would leave the UI and MCP without browsable results).
  - Per group: container tracks, folders, formats, album tags (inventory, else at most
    `max_tag_reads` 2,000 file reads), MusicBrainz ids of up to three files per container
    (`MUSICBRAINZ_SAMPLES_PER_CONTAINER`), causes, agent identity, primary (agent match, most
    tracks, oldest key) and tag disagreements with `plan.files`.
  - Keep-separate reasons (never merged): `different_agent_releases`, `album_artist_conflict`,
    `edition_conflict`, `release_group_conflict` (majority of a container's samples),
    `year_conflict_unproven` (more than a year apart), `various_artists_unproven`,
    `placeholder_title`, `too_many_containers` (more than 256), `container_unreadable`; it also
    names album titles held by two or more Plex artists of one identity
    (`same_identity_artists`).
  - Consolidation (`.consolidate.preview` / `.execute`, all selected groups) re-reads albums and tracks
    fresh, binds containers, exact track keys and primary, recomputes and refuses any difference
    before the first request, journals each group, merges with
    `PUT /library/metadata/{primary}/merge?ids=...` and verifies
    (`verified`/`unverified`/`failed`); `album_level_user_data_not_carried_over` lists what a
    merge drops; journal items carry `origin` and `folder`.
  - A sync never merges containers an earlier sync created.
- **Various Artists.** A VA album's track (album artist VA in any language, or empty with the
  compilation flag; a composer's soundtrack stays the composer's) is filed under Various Artists by
  every sync, which merges the folder's containers and the empty ones left; `plex.check` reports
  `va_split`; `allow_track_artist` keeps the track artist instead.
  `plex.various_artists_splits.audit`, `.repair.preview` (all, folders or a pilot),
  `.repair.execute` (paced, stoppable, idempotent, journaled per track) and `.journal` (Library >
  Duplicate albums > More > Repair Various Artists splits) repair only decided albums by default
  (`plex_various_artists_split_repair_scope` = `decided_only`; others are `needs_research`, check
  `va_needs_research`) plus `plex_various_artists_convention_albums` (Comedy, Test Tones).
  `plex.artists.various.consolidate.preview` / `.execute` merge every VA item (any language, or
  MusicBrainz's VA id) into the agent-matched "Various Artists"; `plex_various_artists_after_sync`
  (on) merges items a sync created; the sort title is set to Various Artists, locked, journaled and
  verified (`retitle_sort`), also with nothing to merge.
- **Spelling splits.** `library.spelling_splits.audit` (live `plex.check` or the stored Plex view;
  kinds `spelling`, `name_form`, `credit_differs`) and its confirmed rewrite
  (`library.spelling_splits.rewrite.preview` / `.execute`) to Plex's spelling; the release title is
  checked first (`spelling_splits_authority` = `release_title`); billing forms (surname, band
  billing, initialism), shorter release billing and look-alike album titles are honored.

</details>

<details>
<summary>Artists, agent matches, joint credits, playlists, posters and health</summary>

- **Artist audit** (`plex.artists.audit`, read-only). Each Plex artist item is classified against
  the album artist `plex.sync` files its tracks under (`ok`, `title_differs`, `unrelated`, `mixed`,
  `duplicate_items`, `unknown_tracks`, `empty`) with each title relation (`exact`, `spelling`,
  `inverted`, `diacritics`, `tag_spelling`, `featured`, `alias`, `joint`, `partial`,
  `tags_inverted`, `none`); the track catalog is read once in pages of 2,000 and cached ten minutes;
  paged or a JSON Lines report.
- **Artist repair** (`plex.artists.repair.preview`, `.execute`, `.undo`, `plex.artists.journal`;
  1-256 items). Retitle (canonical title and sort title, locked, agent match kept), unmatch plus
  retitle, and re-file other acts' tracks by their tags; the confirmation binds each item's rating
  key, title, sort title, guid, locks, exact track keys, steps and settings; journaled before the
  first request; every step verified by a fresh read. It never touches Various Artists, a title
  locked in Plex Web, whole-item steps on items with non-inventory tracks, duplicates, aliases,
  partial names, "Last, First" tags, a diacritics title that is the MusicBrainz name, or joint
  credits (`plex_artist_repair_joint_credits` = `leave`); media files never change. Undo restores
  titles, sort titles, locks and agent matches. It checks all five against the recorded repair
  before writing and checks again before restoring a match. After a failed Undo, the original
  titles and locks with the repaired match also allow that last step. Settings
  `plex_artist_repair_lock_titles`, `plex_artist_repair_unmatch_contradicting`,
  `plex_artist_repair_refile_tracks` (all on). Re-files send ASCII punctuation as `plex.sync` does;
  a recorded spelling stays canonical.
- **Sort titles.** Verification accepts an absent `titleSort` only when the sort title sent equals
  the title Plex shows and its lock is as sent; a retitle sets the sort title unless the title's
  sort form already is it; Undo restores the previous title as the sort title; items left sorting by
  a former title are repairable again (class `ok`, one `retitle` step).
- **Artist merge** (`plex.artists.merge.preview` / `.execute`, Tools > Plex artist items > More >
  Merge duplicate items).
  - An artist's duplicate items merge into a primary (an agent match titled the canonical
    spelling, then the identity's own match, a local item so titled, the lowest rating key;
    retitled and locked when needed).
  - Merge spelling comes from the agent-matched item when exactly one item is agent-matched, holds
    the artist's tracks and every other item's known tracks are the artist's
    (`plex_artist_merge_agent_match_canonical`, on; `canonical_source` `agent_matched_item`).
  - With two or more agent matches, `plex_artist_merge_multi_match_spelling` = `musicbrainz` picks
    the item whose title matches the stored MusicBrainz name (look-alike-aware `folded_spelling`,
    "The" counts, no live lookup), `most_tracks` the item with the most tracks (a tie is left for
    review), `review` refuses (`identity_needs_decision` with `spelling_review`:
    `no_musicbrainz_name`, `musicbrainz_agrees_with_none`, `musicbrainz_ambiguous`,
    `several_musicbrainz_artists`, `most_tracks_tie`); never for `keep_separate` identities or
    Various Artists; the chosen item is the merge primary and every plan, refusal, result and
    journal entry reports `canonical_source`.
  - Refusals: no canonical spelling, Various Artists, a look-alike, titles of other identities; per
    duplicate another online match, other artists' or unknown tracks, or tracks tagged with another
    spelling (`plex_artist_merge_require_canonical_tags`, on; `tags_still_differ`), because Plex's
    agent could split a merged item again.
  - Merges are journaled (`kind` `merge`) before the request and are not undoable (`not_undoable`;
    the journal keeps every merged item, its albums and track keys).
  - A duplicate whose tracks point at an album the catalog does not list under it is refused
    `albums_not_in_catalog`.
- **After a unification.**
  - Its Plex sync runs, exact track credits are written where Plex shows a folded-equal spelling
    (`plex_sync.exact_credits`, reading synced tracks by cached identities, 64 per request; only
    files without one are looked up by path; `identity_reads`, `path_lookups`), and emptied
    duplicate Plex artists are merged into the canonical item (journaled, verified by track rating
    keys; distinct agent matches never; `empty_shells`). The canonical Plex item is the agent
    match with the identity's guid, else a local item titled exactly.
  - `artist_unify_plex_sync_all_fields` (on) syncs title, artist, album artist, album, date and
    artwork from the written files (off: artist, album artist, album); the preview reports
    `plex_sync_fields`, bound into the confirmation.
  - `library.artist_names.unify.execute` reads the highest album key before writing and afterwards
    checks the written files' albums (`plex_album_splits`); `merge_album_splits` (default true,
    bound) merges provably own splits, else `merge_disabled`; an own split left makes `status`
    `attention`.
  - Telemetry: `timing`; `plex_sync` with `allowed_fields`, `field_repaired_counts`,
    `stage_seconds`, `scan_wait_*`, `lookup_telemetry`, `elapsed_seconds`, `preview_seconds`,
    `preview_pending_discovery_count`.
- **Agent matches** (`plex.artists.agent_mismatch.audit`, `.preview`, `.execute`, `.undo`,
  `.journal`, `.file_ids.*`). A reviewer may override a confirmed verdict
  (`plex_agent_match_reviewer_override`); candidates are weighed against the files' folders, tags
  and years (`plex_agent_match_identity_check` = `weigh`); the files' contradicting MusicBrainz
  artist ids are rewritten (`plex_agent_match_file_ids`). Same-name acts keep their own ids: each
  contradicting file is weighed by MusicBrainz profiles and catalog titles
  (`plex_agent_match_catalog_titles` = `compare`, `plex_agent_match_same_name_acts` = `keep_apart`,
  `distinct_act_same_name`); a blind check says `identity_check: unavailable` at the top; a split
  may be offered (`plex_agent_match_split_offer` = `offer`, `split_offer`, `fill_missing_ids`).
  Agent matches without a MusicBrainz external id are `agent_ids_unknown`. Example: two bands share
  a name, and files of one carry the other's MusicBrainz id.
- **Joint credits.** A file whose stored id names one member of a joint credit is
  `id_names_one_member` (`plex_check_joint_credit_ids`); `library.joint_credit_ids.audit`,
  `.preview`, `.execute`, `.undo` repair them; a credited name of one artist is `credited_name`
  (`plex_check_credited_names` = `accept`), accepted by `plex.check` and kept out of the resync;
  non-act tails (`joint_credit_non_act_tails`) and a single-artist check
  (`joint_credit_single_artist_check`; `single_act`, `whole_credit_artist`) refine the split.
  Shorter release billing is kept in approvals, audits, the check and sync
  (`artist_name_release_billing` = `release_credit`).
- **Playlist carry.**
  - Before a file is renamed, moved, replaced by a lossless conversion or removed as a duplicate
    (Review Apply, Bulk Apply and Undo, Full Auto, `library.rename` and Undo,
    `library.convert_lossless`, `library.delete`, `duplicates.recycle`,
    `duplicates.auto_deduplicate` and desktop equivalents), static audio playlists are read once
    per operation (Full Auto at its first move; items in pages of 500) and each entry is journaled
    with position and up to 8 neighbours each side.
  - The successor (written or renamed file, FLAC, kept duplicate, restored Undo path) takes each
    entry's place once Plex knows it (at once for an indexed kept duplicate, else in the
    `plex.sync.execute` that indexes it): `already_present` (no second copy, keep the first),
    `relinked_by_plex`, `replace_in_place`, or `insert` after the nearest surviving neighbour;
    entries that moved together keep their order; every change is verified, one carry at a time
    per process.
  - `library.delete.execute` `successor_paths` and `duplicates.recycle.execute`
    `playlist_successor` (default: the group's best remaining copy) name successors;
    `plex.playlists.snapshot` writes every audio playlist to
    `<data>/reports/plex-playlists-*.json`; `plex.playlists.carry.list` / `.preview` / `.execute`
    retry, name successors or dismiss.
  - Capture never blocks or alters the file operation (a refused read is `capture_failed`); a carry
    never runs while the moved file is at its old path and never accepts the file's own old item;
    smart playlists and media files are never changed; unification moves carry under
    `operation_kind` `artist.unify`; Plex artist merges keep track rating keys, so playlists follow
    without a carry.
  - The carry changes only Plex playlists. Local M3U and M3U8 playlist files follow the same
    confirmed moves in the write's own preview ([the write path](the-write-path-and-recovery.md),
    0.8.60).
- **Restored songs.** The follower pages through restored journal entries by head sequence.
  A return records the restore and removal IDs, path, size, modification time and file and audio
  digests. The existing journals use the retryable `FAILED` state to save the intended change
  before sending it. A restored Plex rating key gets one reconciliation and one Undo receipt.
  An uncertain or capped transfer is partial. A playlist retry checks the ordered entry IDs and
  rating keys against the saved digest, follows verified replacements and reuses its added entry.
- **Ratings and plays of renamed files.** The same scope records each renamed file's
  Plex rating, plays, collections, labels and user-edited moods and genres
  (`rename_user_data_events`, migration 0088) and the `plex.sync.execute` that indexes the new path
  gives them to the new item (`plan_plex_carry`: a rating it has wins, plays added unless the guid
  is shared, tags it lacks; read back; `CARRIED`, `PARTIAL`, retried `FAILED`, `NOT_NEEDED`).
  Removals record nothing. `plex.renames.user_data.list`, `.carry.preview` / `.execute` and
  `.undo`; setting `plex_rename_user_data_carry` (`carry`, the default, or `off`).
- **Poster audit and repair.** `plex.posters.audit`, `plex.posters.misidentified.audit` and
  `plex.posters.repair.preview` / `.execute` / `.undo` / `.journal` upload the cover most tracks
  embed (journaled in `plex_poster_repair_events`; undo where Plex still lists the former poster); a
  cover over Plex's 10 MB limit goes up as a re-encoded JPEG copy.
- **Health.** `system.status` and `plex.status` report long outages and failed Plex database
  backups; `plex_database_folder` is machine-local; the fallback `plex_database_backup_fallback` =
  `plex_logs` reads Plex's log download at most once per `plex_database_backup_log_hours` (12),
  lines redacted. Every Plex request (including user-data calls, artwork fetches and poster uploads)
  feeds the health tracker. Duplicates passes headline and pause during an outage.
- **Track links** (`plex.track.links`, 1-500 paths or rating keys). `plex_web_url` (LAN Plex Web,
  primary, `.../web/index.html#!/server/<server-id>/details?key=...`), `app_plex_url` (app.plex.tv,
  secondary) and `plexamp_url` (always `null`); unresolved inputs are listed with a reason; no link
  carries the token and no streaming URL is offered (it would expose the token and be blocked as
  mixed content).
- **Runner Plex summaries.** `*_repaired_count` means an observed change to a nonblank,
  non-Various-Artists name; `plex_identity_field_counts` carries named, blank,
  still-Various-Artists, unverified and changed categories; a blank track artist is never a repair.
  Batch telemetry separates media applies from unique Plex repairs; pre-research scopes are combined
  into one Plex lookup and stay bound per physical path through updates, retries, enrichment,
  consolidation and final verification. Duplicate album-parent consolidation during sync re-checks
  complete parent membership at execution and defers when a parent holds tracks outside the audited
  cohort. An already matched selected-track sync bypasses the scanner; unmatched discovery, folder
  sync and path-changing work scan each shallow root at most once while up to eight path-stable
  direct updates proceed.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Duplicates](duplicates.md) · Next: [Library audits](library-audits.md)
