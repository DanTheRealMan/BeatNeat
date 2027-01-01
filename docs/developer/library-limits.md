# Large Library selections

A person can choose a whole folder even when it contains every song. Keep the set of files
separate from the size of a database read, the number of results on screen and the size of
a single verified transaction. Only report a complete check when all its work finished.

For a confirmed exception to the recovery limit, use `application/run_capacity.py`. Bind the
folder and projected totals to the reviewed plan. Restrict the allowance to its capacity
checks and recheck before writing. Desktop questions use `ui/run_capacity.py`. Shared
previews for conversion, leveling, BPM and key, Genres, batch tag edits, tag repairs, Repair
files and whole-library Rename return `raise_confirmation_id` instead of an ordinary
confirmation when they need a higher limit. Rename also has `raise_copy_confirmation_id`.
After explicit agreement send the chosen ID as `confirmation_id`. For covers, total the
album previews first and pass `raise_limits=true` only for the confirmed parts.
Review Apply includes its allowance in the run confirmation itself.

The following inventory covers the paths investigated for large selections. It is incomplete.
The notice column describes the original behavior. **Open** means a limit or a scaling risk
still needs work. **Separate** identifies areas owned by the server or transaction changes.
For automation, the shared operation also covers CLI, HTTP and MCP callers that delegate
to it. An HTTP request check can still fail before the shared operation starts.

## Refusals

| Place | What happens at the boundary | Notice | Decision |
| --- | --- | --- | --- |
| Sync to Plex, `plex_sync_form`, controller and `AutomationService._plex_folder_records` | Folder sync reads all 1,000-row pages. Local comparisons share one catalog and the selected changes have one confirmation. | No track cutoff in Sync | Separate compare and misfiled operations still have their own limits. |
| `full_auto_controller`, single Full Auto preview | A selection above 256 cannot start. A connected component can also be too big for a batch. | Error | The desktop and single-run API accept the whole selection. Both backup settings use a space check and one question. The desktop queue creates its visible cells on demand. Server Continue checks every page of the same paused segment. Activity offers one Undo for the workflow. Conversions have their own receipts. |
| `library_delete_controller`, `research_page`, `tool_common` | Some direct selections stop at 256. | Error | Deep Research keeps all chosen tracks through fingerprinting and retry. Delete previews the whole selection. Check individual limits for other actions. |
| Leveling workbench and `audio_leveling_operations` | 20,000 tracks. A named selection may reach SQLite's variable limit earlier. | Error | Measurement has no count ceiling. Freeze file identities, read metadata and retained evidence 256 at a time and close the read snapshot before checkpointing. An album with shared gain stays together. Leveling, BPM, key and Mood take every ticked row unless a pilot was chosen. Show more fetches further readings. |
| `format_conversion_operations`, tempo, key and mood previews | 10,000 explicit tracks. A single SQL membership test can also fail. | Error | The desktop hands the complete selection to Trim, Integrity, Repair, Full decode, BPM and key, Mood, leveling and conversion. Measurement queries use SQLite JSON membership. Incomplete handoffs cannot start selected work. Conversion fetches metadata 500 names at a time before planning the complete choice or an explicit pilot. Trim and Repair files preview every marked file together, check space for all ready files and keep per-file receipts. Trim Undo counts the whole journal run. Truncated frame repair checks 256 paths at a time and binds individual server repairs so Pause and Cancel work between calls. Each file has its own Undo. |
| Review actions in `api` and `service` | Reject batches of 50, bulk Apply previews of 256 and Approve as is for 10,000 targets. | Error | Approval and rejection validate the choice before saving decisions in groups of 500 within the same database transaction. Approve as is has no total limit. Review Apply groups its 256-file transactions under one confirmation and one Undo. The preview checks peak temporary space and can offer larger limits for this run. Both backup settings count and keep the tag and cover backups for each approved cover. |
| `api` direct requests for Review decisions, resolve paths, source recovery and Full Auto plan | Some path lists stop at 1,000. | Validation error | Full Auto plan accepts all choices. Other outstanding requests are named in the contract test. |
| `api` cover retries, upgrades, joint credits, unreadable files, loudness and deep research | Request limits include 10,000, 2,000 and 256. | Validation error | Selected research, fingerprinting, audio quality, decode and Integrity checks accept complete lists. Other direct requests remain open. |
| `batched_operations` Full Auto and duplicate removal plans | Refused above 100,000 paths or 10,000 batches. Artwork maps also stopped at 100,000. | Error | Removed the total limits. Keep each batch's exact paths, preview and confirmation. |
| `library_processing` and checkpoint repository | Large jobs were rejected before work or when saving progress. | Error | Removed the total limit. Process in 500-file parts within a stage. Resume still uses stage boundaries. |
| Review album comparison, `cohort_service`, `domain/cohort` | 500 selected rows, 10,000 album members or 100,000 Library records could stop a comparison. | Error or unavailable action | Removed. Read narrow rows in parts and compare the selected rows off the UI thread. |
| `exact_duplicate_service` and duplicate verification request | More than 256 named files or digest candidates could not be compared together. | Error | Removed for exact-byte analysis. Read candidates in order. Verification gives no permission to remove files. |
| `api` and shared fingerprint, quality, cover facts, integrity, decode and content mismatch runs | Rejected selections above 200,000 or explicit run sizes above one million. | Error | Removed for the affected runs. Stream inventory and split explicit database reads into groups of 500. |
| `api`, AI evidence and cover reading, folder artwork, identification repair and genre choices | Limits on named files, requested runs or choices ranged from 10,000 to 200,000. | Error | Removed the selection limits. Keep spending and provider controls. |
| Audit requests for stale frames, title repeats, track totals, credits, release IDs, comments, duplicate copies, approval discrepancies, placeholders, spelling, deferred work and content classes | A request for a small result page could refuse a large input set at 1,000, 5,000 or 100,000. | Error | Removed affected input checks. Keep the requested result page and individual rewrite limits. |
| `intake_repository`, approval divergence, album and exact-byte lookups | SQLite can reject a long list of variables even below the application's limit. | Database error | Split lookups. Review and other membership queries still need an audit. |
| Album covers | The Albums menu and mixed covers preview stopped at 500 tracks or 5,000 offers. | Disabled or refused | Explicit cover choices reach the paged picker in full. Mixed covers shares a selection ID across writes of up to 500 songs, with one confirmation and Undo. A tie stays on one page. Sync to Plex is separate. |
| Folder artwork | 256 folders or 4,096 images in a move, 500 tracks or a full picture cache in a cover write. | Partial selection | Move in journaled groups under one batch. Split cover writes between folders and require the same content-bound confirmation when loading plans again. Comparing a single folder still has a separate 256-track guard. |
| Credits, release IDs, copied comments and content mismatch | The tools planned the first 256 files. | Initial subset | Each service call keeps its own preview and journal. A larger desktop choice requires full backups. The tool undoes completed parts newest first. After closing it, use individual receipts in Activity. |
| `folder_rest_plan` | More than 1,000 files prevents a plan. | Reason shown | Open. Preserve the full folder identity when planning in parts. |
| `plex_check_operations`, Plex follow-up and regroup | 100,000 named paths, 1,000 follow-ups per request, 100,000 pending, 5,000 paths per regroup. | Error or queue bound | Regroup keeps the complete ignored and missing path lists. Request sizes and continuation for Sync remain separate. |
| Single file changes, removals and restores | Individual previews have limits. Duplicate removal has 1,024 files per transaction. Restore accepts 256 runs or 100,000 operations. | Error | Keep atomic checks. Open for orchestration. Conversion, removal and playlist Undo are separate. |

## Missing results and incomplete work

| Place | What happens at the boundary | Notice | Decision |
| --- | --- | --- | --- |
| `research_completion` | Deferred fingerprints after 200,000 could disappear. Earlier pages repeatedly rebuilt the selection. | No | Removed. Use one ordered query with evidence checks. |
| Home, `unreadable_files` | Counted every old failure but returned only 5,000 for retry. | Smaller preview count only | Removed. Fetch successive rows and pass all names to the existing preview. |
| Library to Review, `library_page` | A handoff above the 2,000-row incremental read could miss a newly proposed song. | No reliable notice | Refresh Review once in the background for a larger handoff. Keep the small update size. |
| `genre_loss`, `artist_alphabet`, approval divergence | Losses after 100,000 or artist evidence after 200,000 could disappear. Unknown-path counts checked a prefix. | No | Removed the slices. Count all requested keys in parts. |
| `folder_art` audit | Stopped walking after 200,000 folders. Submitting all futures at once also used memory proportional to folder count. | No complete result | Removed the default total. Submit groups of 256. |
| `duplicate_copies` | After 200,000 measurements other eligible pairs could stay unproven. | Reason recorded | Removed the count budget. Release prints per cluster. Keep evidence and audio byte checks. |
| `duplicate_copies` clusters | Above 128 candidates the group is unproven with a partial member list. Audio buckets and unions also have 16 and 32 member bounds. | Group reason, incomplete enumeration | Open. Never treat untested pairs as safe to remove. |
| `integrity_operations`, `backup_compare_tool` | Restore IDs are sliced at 100,000. The view reads up to 20,000 rows. | No guarantee of a complete list | Open. Keep preview and execution bound to the same IDs. |
| Duplicate albums and Various Artists splits | Group requests stopped at 256. The split repair could omit paths after 100,000 and folders after 1,000. | Partial list or refusal | Bind every selected group, folder and path. Read group tags in parts and keep the existing server write steps. A Plex merge still has no Undo. |
| Tranche receipts and duplicate user data | A receipt named only 1,000 Undo IDs. Restore took 2,000 targets and searched 5,000 recent entries. | Partial scope | Keep all IDs through bulk Undo. Page through prior carries and journal each group of frame writes before accepting cancellation. One run ID covers all targets. |
| `plex_scan_sweep_operations` | 20,000 tracks per sweep. Repair and regroup paths shown up to 5,000, ignored tags up to 500. | Counts available | Open. Verify watermark and execution across pages. |
| `plex_integration`, Plex artist tools and repairs | One million tracks, albums or artists, 200,000 memberships, 1,000,000 playlist items, 10,000 tracks per album and two pages for some folder queries. | Varies by request | Separate for artist and Sync behavior. Audit other server readers for missing continuation. |
| Kodi and JRiver providers | Song or entry reads at 100,000 can leave more on the server. JRiver playlist orders use parts of 200,000 keys for recovery. | Depends on response | Open. Page against the server while retaining response size and transport checks. |
| `recovery_copy_search`, backup retention | Search index walk stops at 400,000 or a time budget. Retention has a 100,000-file guard. | Bounded search or error | Open. Resume a search before drawing conclusions about missing copies. |
| `assistant_tools` | Paged queries bound their offset to ten million. Some answers only give examples. | Depends on answer | Keep short answers with continuation. Open for the offset ceiling and samples without a next step. |

## Paging, resources and memory

| Place | Boundary or consequence | Notice | Decision |
| --- | --- | --- | --- |
| `checkup_operations`, stale inventory, playlist catch-up, analytics | Walks in 100,000-path parts, 50,000 playlist moves or 200,000 analytics rows. | Internal progress or next position | Keep parts where the loop or saved position continues. |
| `tools_checkup`, report pages, `runs` | 50,000-track warning or bounded result pages. | Warning or offset and total | Keep warnings and pages with continuation. |
| `batched_operations`, decode, integrity | Some summaries list 500 split groups, 200 video files, 10,000 skipped files or 1,000 unchecked files. | Counts or truncation flags vary | Keep counts. Open for any detail that cannot be obtained by paging. |
| `audio_quality`, folder art, duplicate user data | 50,000 memo or listing entries and 200,000 tag frames can lead to repeat reads. | No | Open. Measure a second pass in the same order and after restart. |
| `service` Plex path identity, artwork | Eviction at 100,000 path entries can make the next pass cold. Artwork lookup data is also bounded. | No | Separate for Sync. Keep freshness checks when changing storage. |
| `batch_planning`, `reviewed_cover_store` | 50,000 remembered refusals or objects. | No per-entry warning guaranteed | Open. Verify how replay behaves after eviction. |
| Checkpoints, plans, Review refresh, retry previews and grouped evidence | Whole path sets, JSON snapshots or result lists still grow with the Library. | No | Open. Paging a query alone does not bound the size of its result. |
| Provider, media and plug-in byte budgets | Refuse oversized payloads. | Error or incomplete evidence | Keep for safety. Split requests when the protocol permits it. |

The desktop, Assistant, Full Auto and scheduled work can still be limited by the shared
operation they call. No separate global schedule cap was identified. Scheduling, CLI and
MCP were not driven end to end at these sizes.

### Why some checks stay

| Check | Reason |
|---|---|
| Provider request rate and retry delay | Respect the remote service's request budget. Wait between calls. |
| Provider page size and response bytes | Limit a single untrusted response. Follow the continuation where available. |
| Provider audio samples | Keep requests to bounded evidence. Never upload an entire song. |
| Integrity read windows and decoder timeouts | Bound the cost of checking a single damaged file. Report an incomplete check when a verdict is unavailable. |
| Trim MP3 byte budget | Trimming has to hold and verify the frames of one file. An oversized file can still be refused. |
| Shared gain for an album | The existing leveling writer requires one complete album of up to 256 tracks. This is an outstanding write limit, separate from measuring. |
| Rename whole albums | The rename journal can commit and roll back up to 256 songs together. Keep a larger album on hold. Library Rename can act on separately selected parts. |
| Playlist recipes | Check the million-song recipe limit and 8 MB file size. Long Plex orders and JRiver repairs are saved in parts. Sparse selections must still fit the saved recipe document. |
| Single repair, Apply and recovery transactions | Their single-use authority, verified copies and Undo cover the transaction. Larger work still needs orchestration where listed above. |

## Regression coverage

- `tests/unit/automation/test_v0910_limit_contract.py` checks selected HTTP list fields and
  named path, song and track constants. Its counted list of exceptions also covers literal
  SQL limits, SQLAlchemy limits and slices of 10,000 or more, named slices and large
  constants such as song ceilings. Reasons are grouped by display, incomplete walks,
  page or cache, provider, atomic transaction, Plex and individual documents. A known
  refusal on the list is still a defect. Remove its entry when fixing it. Computed values,
  indirect aliases, smaller literals and dynamically assembled SQL can escape this check.
- `tests/performance/test_v0910_library_limits.py` builds synthetic SQLite rows for one
  folder with 300,000 or 500,000 tracks. For the six inventory selectors it compares the
  whole result with selections of 8,000 names supplied in reverse order. Other cases check
  the deferred count, Home retry names, album membership, checkpoint paths and each
  confirmation ID with its original batch. The memory check uses the process high-water
  mark. Run groups separately so that a previous case does not obscure the measurement.
- These tests do not decode media, perform writes, prove Undo or measure the whole desktop.
  Use synthetic fixtures for those checks. Verify cancellation between parts, incomplete
  results after cancellation, fresh authority on resume and the exact final file.


### Audio preview identity

Leveling, conversion and measured tag previews include a fresh random value and bind the
ordered write plan with SHA-256. The writer checks the digest before using the stored
plan. Existing expiry, single-use claims, recovery space checks and per-file or album
transactions still apply. Previews from older builds need a fresh preview before more
writes, including when an old write was interrupted. The journal remains available for
recovery. The plan and some result lists still grow with the number of tracks.

### Large selection measurements

The scale tests use synthetic names. The CLI reads a local JSON file. The HTTP and MCP
clients run in memory and check the ordered paths at a stubbed service. The desktop case
builds the Full Auto queue and checks its last row offscreen. The scheduled cases count
BPM and key or Mood targets in SQLite. Seconds include setup within each timed section.

| Work measured | 300,000 tracks | 500,000 tracks |
|---|---:|---:|
| CLI input | 0.23 s | 0.23 s |
| HTTP selection | 16.81 s | 19.27 s |
| MCP selection | 10.72 s | 10.70 s |
| Full Auto queue | 13.78 s | 14.45 s |
| Scheduled BPM and key count | 0.77 s | 1.34 s |
| Scheduled Mood count | 0.88 s | 1.47 s |

The largest test process peak was 688 MB rounded up. Decode inventory cancellation
returned within 0.15 seconds in these cases. Neither number establishes a bound for
the whole app, actual media work, the other audits or a complete Apply and Undo.
Full Auto still builds the full preview in memory. Review Apply still requires one
confirmation per transaction. A restart can require a new preview and confirmation.
