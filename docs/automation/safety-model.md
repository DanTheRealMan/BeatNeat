# Safety model

**[Automation](../automation.md)** · Previous: [Authentication and the API token](../automation.md#authentication-and-the-api-token) · Next: [Servers, clients and runs](servers-clients-and-runs.md)

Automation can change media files, so every change follows the same guarded path, whichever
interface asks for it.

> [!IMPORTANT]
> Every change to a music file is confirmed by the identifier of its own preview (a
> `confirmation_id`, a manifest or a plan id; an Undo by the identifier of what it reverses), and an
> execute refuses one that no longer matches the files, the settings or the selection.
> `settings.update` has no preview: an authorized call saves at once. Reads never authorize a
> write, and nothing falls back to permanent deletion.

## Previews, confirmations and execution

- **Reads never authorize a change.** A read-only operation never writes, and its result is not a
  permission to write.
- **Preview, then execute.** Metadata and path Apply, artwork embedding, bulk Apply, recoverable
  duplicate removal, retention pruning, recoverable Library and Review deletion, settings import,
  database restore and every repair use a preview that changes nothing and returns a confirmation
  identifier.
- **The execute rebuilds the plan.** An execute recomputes the current plan and refuses a
  confirmation identifier that no longer matches it (a file changed, a setting changed, the
  selection changed). Pass the identifier unchanged; never construct or reuse one.
- **Moves need a second confirmation.** A metadata write that renames or moves a file also needs
  the source-removal confirmation identifier. The preview reports `path_change_kind` (`none`,
  `rename` or `move`); a bulk preview lists every affected source, target and kind in
  `path_changes`.
- **Undo is confirmed by what it undoes.** Most undo operations take the `operation_id` of the write
  they reverse. Some take a list or a run: Repair files takes `operation_ids`, a duplicate removal
  its `run_id`. The operation reference names the field.

| Confirmation | What it is | Used by |
|---|---|---|
| `preview_id` | the identifier of a preview's exact plan (returned as `confirmation_id`) | most executes |
| `manifest_id` | an Apply manifest | `review.apply.execute` |
| `bulk_plan_id` | an all-or-restored bulk Apply plan | `review.apply.bulk_execute` |
| `artwork_plan_id` | an artwork plan | `artwork.embed.execute`, `artwork.cover_only.execute` |
| `operation_id` | the committed write being undone | every `*.undo`, `duplicates.restore` and similar |

<a id="connected-ai-apps"></a>

## Connected AI apps look and prepare

The MCP server lets a connected app apply changes only when the person turned on **Let them apply
changes too** ([what a connected app may do](../ai-and-cli-examples.md#what-a-connected-app-may-do)).

- **A closed list.** While the choice is off, an app may call the read-only operations and those
  that write only BeatNeat's own records: scans, measurements, research and stored previews. Every
  other operation is refused, and so is a new one until someone adds it to the list
  (`automation/ai_app_limits.py`).
- **Review previews.** A connected app can prepare `review.apply.preview`,
  `review.apply.bulk_preview` and `review.album.apply.preview` with the choice off.
  The catalogue gives all three `mutates_database=false` and their MCP tools
  have `read_only_hint=true`. A read-only server can preview. BeatNeat may keep a
  match in the Library when it holds the writing role. Otherwise Apply checks again.
  A different or uncertain recording still needs the listener's decision.
  A confirmation ID cannot give an app permission to apply the change.
- **Whichever way it asks.** The limit stands before typed tools, `operation_call` and
  `operations.runs.submit`. A refused call answers with `status` 403, `error`
  `ai_apps_look_and_prepare` and one sentence that says where the person changes it.
- **Runs.** An app pauses, continues or cancels only runs that came in through MCP. The choice is
  checked again, with the run's arguments, right before a run starts: after it waited, and when the
  server or a schedule continues it. A run that the person continues in BeatNeat goes on. A run that
  is working when the choice is turned off ends as it would; Pause and Cancel stop it between songs.
- **Where it is stored.** In a record of its own (`ai_app_access`), not in the settings document, so
  `settings.update`, profiles and imports can't reach it. `system.capabilities` reports it as
  `ai_apps.may_apply`.
- **Older libraries.** For a library already in use, migration 0182 checks once for a verified
  BeatNeat entry in an AI app on this computer or an earlier job through MCP. Either starts the
  choice turned on. Setup writes a new permission only when the person chooses one. A saved
  `register_mcp` answer requests a connection and leaves the library's permission in place.

`beatneat automation call`, the HTTP API with its token and the playback server are not limited by
it: they are for your own scripts.

## Recovery, backups and undo

- **Verified transactions only.** Writes use the verified backup, staging, projection, transaction
  history, recovery and Undo services. No interface writes tags or deletes files directly.
- **Recoverable removal.** Removals default to verified managed recovery. The local destination
  setting can select the Windows Recycle Bin. Network removals always use managed recovery.
- **Recovery capacity.** Write previews report `recovery_capacity` where the operation uses the
  recovery location: the current and projected file count and bytes, `allowed`, the disk's current
  and projected free bytes and percentage, and an actionable message. The execute measures again
  and refuses a write that would exceed an enabled limit. Both limits are enabled by default (3,000
  files and 5 GiB) and a warning appears below the free-space threshold (5 % by default); the
  settings are `recovery_limit_mode`, `recovery_max_file_count`, `recovery_max_bytes` and
  `recovery_min_free_percent`.
- **Tag preservation.** Every tag and cover write refuses (HTTP 409, `detail.preservation`) to
  change a tag value it does not manage.

> [!WARNING]
> Approval is not Apply authorization. `review.approve` and `review.approve_all` only record
> decisions; files change only through an Apply, Full Auto or a repair execute with its
> confirmation.

## Recovery capacity and the proposed limit

**The proposal.** The recovery folder's usage plus `recovery_limit_proposal_share_percent` (default
50, 1-90) of the volume's free space beyond the low-disk reserve (`recovery_min_free_percent` of the
volume's size), rounded down to two significant figures of GiB (whole GiB below 10 GiB, MiB below 1
GiB). It never proposes a value that could use all available space: with headroom `H = free -
reserve > 0` the proposal `P` satisfies `usage <= P <= usage + share * H < usage + H`. Without
headroom it is the current usage (`code` `no_headroom`).

No proposal (`available` false) for `no_backup_directory`, `volume_unreadable` (the volume's size
could not be read, as a disconnected share), `volume_implausible` or `usage_unreadable` (the folder
holds a link or could not be listed). A network volume (a UNC share or a mapped drive) is proposed
from the sizes its server reports. A file-count proposal is the space proposal at the folder's
average file size (none for an empty folder), at most 1,000,000.

**`settings.recovery_limit`** (read-only). Arguments: `changes` (only `backup_directory` and the
`recovery_*` limit settings, judged as if saved; nothing is saved) and `refresh` (walk the folder
again instead of reusing a capacity check's walk up to ten minutes old; a report's own walk is
never cached, so it cannot change what a write's check reuses). Result:

| Field | Meaning |
|---|---|
| `measured`, `reused_walk`, `walk_age_seconds` | Whether the folder and the volume were measured, and whether a recent walk was reused |
| `current_file_count`, `current_bytes`, `disk_total_bytes`, `disk_free_bytes` | The measurement (plus what writes were allowed since the walk began) |
| `mode`, `sizing`, `share_percent`, `minimum_free_percent`, `maximum_bytes`, `maximum_file_count` | The settings judged |
| `effective_maximum_bytes`, `effective_maximum_file_count`, `limit_source` | What a capacity check enforces now (`setting`, or `proposal` with `follow_proposal`) |
| `proposal` | `code`, `available`, `proposed_bytes`, `proposed_file_count`, `volume`, `volume_kind`, `reserve_bytes`, `headroom_bytes`, `volume_capacity_bytes` (usage + free - reserve), `capped`, `summary` ("Proposed: 4,500 GiB (based on 9.1 TiB free on Y:, keeping 5% free)"), `explanation`, `file_count_explanation` |
| `warnings` | Each `code` (`above_proposal`, `beyond_volume`, `proposal_unavailable`), `level` (`warning`, `strong`), `setting`, `message` |
| `changes`, `saved`, `read_only` | The unsaved values judged, and whether these are the saved settings |

**Warnings, never refusals.** `settings.update`, `settings.profile.preview_import` and
`settings.profile.apply_import` add `warnings` (the messages) and `recovery_limit` (the report)
when they change a recovery-limit setting: a Maximum recovery space above the proposal
(`above_proposal`), above what the volume could hold while keeping its reserve (`beyond_volume`,
strong: the folder could fill the disk), or a Maximum recovery files above the file-count
proposal; with `follow_proposal`, a volume that cannot be measured (`proposal_unavailable`). The
value is saved either way. `beatneat automation call` prints each as `automation call:
warning: ...` on stderr after the JSON.

**`recovery_limit_sizing`.** `manual` (default): the saved limits apply. `follow_proposal`: each
capacity check computes the proposal from its own measurement and enforces it (space, and the
file count when one is proposed); without a measurement of the volume the saved limits apply.

**Refusals.** A refused assessment's `message` names the projected usage, the enforced limit, the
action's need and the folder's usage, and then the proposal: "Proposed limit for this volume:
4,500 GiB (based on 9.1 TiB free on Y:, keeping 5% free); raise Maximum recovery space
(`recovery_max_bytes`) in Settings > Backups and recovery > Recovery space, or let the limit follow the proposal
(`recovery_limit_sizing`)", or that the proposal is not higher, or (following it) how to make room.

**The planned batches' forecast.** `library.duplicates.remove.batches.preview` (each batch's removed
copies and the kept copies a metadata carry backs up) and `library.full_auto.batches.preview` (one
full-file backup per track, an upper bound) add each batch's `recovery_need` (`files`, `bytes`;
informational, not bound into the plan) and `recovery_forecast` (`fits` or `exceeds`), and the
plan's `recovery_forecast`:

| Field | Meaning |
|---|---|
| `status` | `fits`, `exceeds`, `not_limited` (limits disabled), or `unavailable` (the folder could not be measured) |
| `headline` | "All 13 batches fit the recovery limit: ..." or "8 batches would exceed the recovery limit (need 74.0 GiB more; proposed limit 4,400 GiB)." (also in the duplicates preview's `attention`) |
| `batches` | Per batch: `need_files`, `need_bytes`, `status`, `projected_files`, `projected_bytes`, `limit_file_count`, `limit_bytes`, `limit_source`, `proposed_bytes`, `exceeded`, `over_files`, `over_bytes`, `low_disk_warning` |
| `batches_exceeding`, `first_exceeding`, `need_files`, `need_bytes`, `need_more_bytes`, `need_more_files` | The totals |
| `current_files`, `current_bytes`, `limit_*`, `proposal`, `mode`, `sizing`, `low_disk_warning`, `measured` | The measurement and the limits judged |

Each batch is judged against the usage after the batches before it that fit, as its own check
judges it at execute (the copies are assumed to take free space on the recovery volume). The
duplicates batches' own previews do not check capacity (one measurement for the plan, nothing
reserved).

**At execute.** A batch refused at the recovery limit is `batch_refused` with `refusal`
`recovery_capacity`; a later batch is attempted only when its `recovery_need` fits the room the
refusal measured (an attempted batch still checks the folder itself), else it is
`capacity_not_attempted` (nothing written, the folder not walked again). A Full Auto batch whose
tracks stopped at the limit (`recovery_capacity_required_count`) does the same for the batches
after it. The result adds `recovery_capacity` (`refused_batch`, `message`, `assessment`,
`room_files`, `room_bytes`, `batches_not_attempted`, `next_step`) and the counts. Capacity
refusals are never standing refusals: after raising the limit (or freeing space) the next preview
of the same files plans them again without `retry_refused`.

<a id="tag-preservation-and-credits-0754"></a>
## Tag preservation and credits

**Fail closed.** Before a staged copy is promoted, every writer compares every tag value it does
not manage with the source (`audio/tag_preservation.py`; the rules and normalizations are in
[How it works](../business-logic/tags-and-names-a-write-produces.md#tag-preservation-0754) and [data safety](../data-safety.md)). Any
other difference refuses the write; the metadata routes answer 409 with the reason:

```json
{"detail": {"error": "metadata_mutation_failed",
  "message": "Managed ID3 staging failed safely ...",
  "cause": "The staged MP3 copy would change tag data this metadata write does not manage: COMM::eng (ID3) (removed: 1 value(s) before, 0 after). Nothing was written; the source is unchanged.",
  "preservation": {"reason": "unmanaged_tag_changed", "policy": "tag-preservation-v1",
    "write_kind": "metadata", "managed_fields": ["album", "artist", "..."],
    "differences": [{"field": "COMM::eng (ID3)", "key": "ID3:COMM::eng", "change": "removed",
      "before_count": 1, "after_count": 0, "before": ["{\"desc\":\"\",...}"], "after": []}]}}}
```

Bulk Apply, Full Auto and the repairs report the same cause per file (isolated, the batch
restored). Cover writes replace only front-cover pictures (type 3 and 0) and keep every other
picture after the new cover (MP4 `covr` has no picture types).

**The journal's before-state.** With `journal_tag_before_state` (default on) the PREPARED event of
every Apply carries `tag_before_state`: `version`, `policy`, `tag_system`, `snapshot_sha256` (of
every value), `item_count`, `items` (`[key, value, field]`, credits and multi-valued keys first,
pictures and values over 2,048 characters by SHA-256, at most 16 KB), `omitted`, `unreadable`.
`history.list` shows the events as before; the credits audit reads it as evidence.

**`library.credits.audit`** takes `paths` or `limit`/`offset` pages (or `report: true` for
every written file, streamed to `<data>/reports/credits-<UTC>-<id>.jsonl`) and `statuses` (default
`lost`, `unverifiable`, `changed_since_scan`, `changed_since_write`). Items:

- `path`, `format`, `status`, `reason` and `writes` (the lineage);
- `evidence` (`kind` `journal_before_state` / `retained_backup` / `byte_identical_copy`, `path`, the
  write and its credits);
- `current`;
- `comparison` (`lost_roles`, `producer_collapsed`, `composer_lost`, `publisher_lost`,
  `producer_changed_by_an_approved_write`, `joined_frames`, `id3v1_comment_lost`);
- `probable_collapse`, `not_repaired` and `not_repaired_reasons` (`[{"code", "message"}]`: what each
  code means and what to do);
- `planned` (`involved_people`, `exact_credits`, `changes`) and `repairable`.

`left_out` (0.9.9; `library.release_ids.audit` and `library.comment_frames.audit` have it too) counts
the written files of the scope the last scan left out: `count` and `by_reason` (`not_found`: their
drive, share or folder did not answer; `scan_failed`). They are not part of `written_files_total`, so
an audit without findings proves nothing about them. `left_out.gone` counts the files that are no
longer there, although a complete scan could look into their folder: they are not part of `count`,
and nothing is left to check.

A file that is not what the last write produced is one of two (0.9.9, also in
`library.comment_frames.audit`):

- `changed_since_scan`: it differs from the last scan too, so nobody knows it. Scan its folder.
- `changed_since_write`: the last scan has seen it as it is. Somebody changed it, and it is left
  alone.

`summary` counts, including `genres_restored` and `id3v1_comments_restored`. `not_repaired` codes:

- `joined_frame_not_writable` (more than 64 values, a value over 32,768 characters or 65,536 for the
  frame, a NUL, a description over 200 characters, past the 64th frame);
- `joined_frame_not_representable` (no ID3 encoding stores the values so they read back exactly);
- `genre_values_not_writable`, `genre_values_translated` (a blank, padded or "(17)"-style genre the
  reader would read as another name) and `genre_values_not_representable`;
- `id3v1_comment_not_writable` and `id3v1_trailer_missing`;
- `genre_values_joined` and `id3v1_comment` mean that the restoration is turned off (settings
  `credits_restore_genres`, `credits_restore_id3v1_comment`).

<a id="credits-restores"></a>

**What the repair restores.** These losses are planned, rehearsed and verified on staged copies:

| Loss | Restored | Shared rule |
|---|---|---|
| Joined genres | The evidence's TCON values exactly, as several genres; the first becomes the managed genre (`changes` field `TCON`) | `id3_writer.genre_values_refusal`: 2-64 plain names (non-blank, no surrounding spaces, no NUL, at most 1,024 characters, unchanged by the reader's genre parsing), round-tripping in ID3v2.3 and v2.4 |
| Long joined comments | `COMM::eng` texts such as MusicMatch biographies (values of thousands of characters) | `exact_frame_refusal`: values up to 32,768 characters, 65,536 a frame |
| Emptied ID3v1 comment | The evidence's comment written into the trailer the file still has (`changes` field `ID3v1:comment`; `exact_credits.id3v1_comment`) | `id3v1_comment_refusal`: 1-30 Latin-1 characters without NUL; no trailer is added |

Every write keeps a genre frame whose first genre is the managed genre with its other genres, and
never stores the ID3v1 comment as an ID3v2 `COMM:ID3v1 Comment:eng` frame.

**`library.credits.repair.preview` / `.execute`** take `paths` (1-256; execute adds the preview's
`confirmation_id`); `.undo` takes the result's `undo.operation_id`.

<a id="credits-exact-frames"></a>

**What the writer can write.** A value must read back exactly after the write. Example: iTunes'
sound-check comment stored in an ID3v2.4 tag as one Latin-1 string followed by two NUL bytes reads
as the value and an empty second value (`[" 00000317 ... 00011187", ""]`); written back into the
ID3v2.3 tag the writer saves, the same bytes read back as one value (Mutagen's ID3v2.3 reader takes
trailing NUL bytes for padding), so the staged copy would fail its exact verification. Therefore:

- The planner and the writer share `id3_writer.exact_frame_refusal(key, values)`: a frame is
  planned only when, in ID3v2.3 and ID3v2.4, some encoding stores the values so Mutagen reads
  exactly them back. The writer keeps a frame's encoding when it round-trips, else writes UTF-16
  (an empty last value keeps its byte-order mark). A refused frame stays joined and is named in
  `not_repaired`.
- The preview rehearses each MP3/MP2 write in memory (setting `rehearse_tag_writes`): the writer's
  frame changes and save on the file's ID3v2 tag, parsed back, then the exact values, the
  involved-people list and the preservation invariant. A file that would fail is refused:

  ```json
  {"path": "D:\\Music\\...\\06 Example Track.mp3", "reason": "not_writable_staging",
   "predicted": true, "field": "COMM:iTunNORM:eng", "cause": "exact_verification_failed",
   "format": "mp3", "message": "Managed ID3 staging would fail: The staged ID3 copy failed exact
   COMM:iTunNORM:eng verification. Found by rehearsing the write in memory; nothing was written."}
  ```

  `cause` is `exact_verification_failed`, `joined_frame_not_representable`,
  `joined_frame_not_writable`, `frame_missing`, `unmanaged_tag_changed` (with `preservation`, the
  409 document) or `staging_failed`. The same refusal is in `library.release_ids.repair.preview`
  and `library.artist_names.unify.preview`.
- When a write is refused for an exact value at execute (`ExactValueError`: the field and its
  reason), every remaining file whose plan writes the same field is left out in the same round
  (setting `isolate_failure_class`): `failed_files` entries with `reason` `same_failure_class`,
  `failure_class` (`exact:<field>`) and a message naming the first file; the result's
  `same_class_excluded_count` counts them, and they do not use an isolation round.

| Interface | Audit | Preview / execute / undo |
|---|---|---|
| HTTP | `POST /v1/library/credits/audit` | `POST /v1/library/credits/repair/preview`, `/execute`, `/undo` |
| MCP | `library_credits_audit` | `library_credits_repair_preview`, `_execute`, `_undo` |
| CLI | `automation call library.credits.audit` | `automation call library.credits.repair.preview` (etc.) |

## Write readiness and failure isolation

A batch must never fail as a whole, or answer an unhandled error, because one file's writer
refuses it (for example "not a verified MPEG Layer III stream"); the bulk transaction restores every
file it wrote, so nothing is half-written. Three mechanisms make sure of that.

**Write readiness (read-only, shared).** `application/write_readiness.py` answers, without writing
a byte, whether a file's format writer will accept it, in a planner's `refused` vocabulary:

| `reason` | When | No I/O? |
|---|---|---|
| `damaged_source` | The stored integrity audit classifies the file as damaged (the damaged-source rule of `domain/source_damage`; `damage_codes` lists the findings). A repairable truncated final frame or wrong duration header (`duration_header_wrong`), or an audit that only could not judge the bytes, is not damaged. | yes |
| `not_writable_codec_mismatch` | The bytes are not the codec the extension names: an `.mp3`/`.mp2` without an MPEG frame of its layers in the first MiB after the ID3 tag (exactly the writer's check), MP4 bytes under an `.mp3` name, an `.m4a` without an `ftyp` box or with neither AAC nor ALAC, a `.flac` without `fLaC`, an `.ogg` that is no Ogg page or holds Opus/FLAC, an `.ape` without `MAC `, a `.wma` that is no ASF file or has no audio stream. `detected` names what the bytes are (`aac_adts`, `mp4`, `flac`, `mpeg_layer_2`, ...; `zero_filled` when the audio is all zero bytes at its start, middle and end, data the share lost; `empty` when there are no audio bytes; `mpeg_audio_after_non_audio_bytes` with `mpeg_frame_offset` when MPEG frames start only beyond the writer's window). | bounded |
| `not_writable_structure` | The container is damaged where its writer needs it (a malformed ID3 header, unknown legacy ID3 frames that cannot be saved, MP4 box bounds or no media data, the FLAC block chain or first frame, the APE layout, the ASF header objects). | bounded |
| `not_writable_unsupported_format`, `unavailable` | Not a supported extension; the file cannot be read. | — |
| `not_writable_path` | A path the write would create (the target, its new folders, the staged copy, the backup, the rollback and Undo copies) exceeds a name limit (255 UTF-8 bytes, 255 UTF-16 units) or, where the platform has one, the full-path limit; `path_limits` names each ([paths](plex.md#plex-artist-merges-and-sort-titles)). | names only (folder existence) |

The MP3/MP2 check is `id3_writer.require_id3_writable` (what `stage_id3_copy` requires before it
copies a byte); every other format's is its backend's `require_writable`. They read at most the
tag, 64 KiB to 1 MiB of audio and the container headers; the full payload digests and the staged
verification still run at write time. `library.artist_names.unify.preview` uses it for every file
it would bind; other bulk planners can call `write_refusal(path, integrity_state=...,
integrity_findings=...)` with `stored_integrity(session_factory, record_ids)`. The tag-only ID3
writer refuses MP4 bytes under an `.mp3` name, as the cover writer does.

**Isolation.** A unification whose file fails at write time is written again without that file
(at most three more rounds; see [Artist names](tags-names-and-identifiers.md#artist-names)). `BulkMetadataMutationError`
names the failing member (`failed_member_index`, `failed_member_operation_id`), the batch
(`operation_id`), `completed_members` and `compensated` (`True`: every completed file restored;
`False`: recovery required; `None`: a refusal before any file was touched).

**HTTP errors.** A media write the transaction refused or rolled back is a structured **409** on
every route, never a 500: `MetadataMutationError` returns
`{"detail": {"error": "metadata_mutation_failed", "message": ..., "cause": ...}}` and
`BulkMetadataMutationError` returns `{"detail": {"error": "bulk_metadata_mutation_failed",
"message": ..., "recovery_required": false, "files_restored": true, "failed_member_index": 3,
"operation_id": "...", "cause": "Managed ID3 staging failed safely: ..."}}`. A cover write, a
duplicate removal, a lossless conversion or a folder-art move the transaction refused or rolled
back is a 409 too (since 0.8.37), with its own code: `artwork_write_failed`,
`duplicate_removal_refused`, `lossless_conversion_refused` or `folder_art_refused`, and the
`message` and `cause`. A refusal (`ValueError`) is a 400 on the generic
`POST /v1/operations/{operation}` route and on the artist-name unify routes; a malformed body or an
[unknown argument](../automation.md#unknown-arguments) is a 422. MCP returns the same failures as typed tool errors (a JSON object with the HTTP `status`, the
`error` code and the `message`), an operation run records them, and `automation call` prints them
to stderr and exits 2.

## Writes a scanner interrupted, and changed files

A scanner such as Plex reads a changed file on a share at once, so the flush that reopens a promoted
file can hit a sharing violation, and the rollback may not be able to rename its `.<name>.rollback`
copy over the file either. Without the rules below, such an item would fail with *Apply could not
access the source, backup, staging, or destination file*, the transaction would stay
`RECOVERY_REQUIRED` with the approved bytes in place, and the next Full Auto would refuse the stale
row as *not safely readable*. The rules:

- Every Apply (`review.apply.execute`, `review.apply.bulk_execute`, Full Auto, the single rewrite)
  retries the flush and read-back of a promoted file five times (0.05-0.8 s) after an access denial.
  When a filesystem step still fails after an in-place promotion, a file holding exactly the
  approved bytes (size and SHA-256), with the exact original in the backup, is committed: the
  journal reads `PROMOTION_INTENT` → `RECOVERY_INTENT` → `FILESYSTEM_COMMITTED`, the receipt is
  returned and projected as usual, and Undo stays available. A failed byte verification, any other
  bytes and a moved Apply are compensated as before. Artwork Applies (`artwork.embed.execute` and
  Full Auto covers) retry the same way and commit a cover whose file holds exactly the staged
  bytes (`PROMOTION_INTENT` → `FILESYSTEM_COMMITTED`).
- Startup recovery (desktop, `automation api` and `automation mcp` once they hold the writer lease)
  and `history.recovery_attention.reconcile` roll a recovery-required file Apply forward when its
  last operative checkpoint is a promotion (`PROMOTION_INTENT`, `TARGET_PROMOTED`,
  `SOURCE_REMOVAL_INTENT`), the destination holds exactly the recorded after bytes, the backup
  exactly the before bytes, a moved Apply's original path is gone and any staged copy left holds the
  after bytes. They append `RECOVERY_INTENT` and `FILESYSTEM_COMMITTED` (with the promotion
  checkpoint's payload and `filesystem_committed_at`) and the usual projection follows. Anything
  else (bytes that match neither side, a missing destination or backup, a changed backup, an
  unknown staged copy, an append-only superseded resolution, an Undo) stays `RECOVERY_REQUIRED`
  without a new event. The servers print *recorded N recovery-required Apply(s) as committed from
  their exact bytes*.
- `history.recovery_attention` reports such an Apply with stage *Committed write not recorded*,
  severity `attention`, an explanation that names both checks and `resolution_options`
  `["reconcile_inventory", "open_in_review"]`; `history.recovery_attention.reconcile` rolls it
  forward and projects it (`reconciled`, or `blocked` when only the projection is still blocked).
<a id="artwork-roll-forward"></a>
- **Cover Applies.** A renamed file on a share gets another file ID and time, so a cover Apply that
  compared the whole file identity would close `RECOVERY_REQUIRED` within half a second of
  `PROMOTION_INTENT` with exactly the staged bytes in place. Cover writes (`artwork.embed.execute`,
  Full Auto covers), artwork recovery and artwork projection compare files by content (size and
  SHA-256).

  Startup recovery and `history.recovery_attention.reconcile` commit a recovery-required cover Apply
  (category `artwork`) whose last operative checkpoint is `PROMOTION_INTENT`, whose file holds
  exactly the after bytes, whose backup holds exactly the before bytes and whose staged copy, if
  any, holds the after bytes. The commit:

  1. `RECOVERY_CLEANUP_INTENT` (allowed since migration `0057_artwork_recovery_roll_forward`; never
     after a superseded resolution or for an Undo);
  2. the evidence read again;
  3. `FILESYSTEM_COMMITTED` with the promotion's payload;
  4. then the projection (`PROJECTION_INTENT` → `PROJECTION_UPDATED` → `COMMITTED`).

  Undo stays available. Such a head is listed with stage *Committed write not recorded* and
  `reconcile_inventory`; the reconcile item's `detail` says whether its staged copy was removed. A
  rollback or pre-promotion checkpoint, other bytes, a missing or changed backup or an unknown
  staged copy stay as they are without a new event. The servers print *recorded N recovery-required
  artwork Apply(s) as committed from their exact bytes*.
- The hidden `.<name>.rollback` copy beside the file is removed when the Apply rolls forward or
  commits, and when a rollback's final rename fails, only while it holds exactly the original
  bytes (which the verified backup keeps), through the re-verified file handle as staged copies
  are. A copy with other bytes is kept; reconcile names it in its `detail`, and startup counts it.
- `library.process` and Full Auto (before its source-health preflight) rescan each row whose file is
  present with another size or modification time, exactly as `library.scan` with `selected_files`
  (current tags; fingerprint, identification, Review state and integrity audit reset and produced
  again). A missing or indirect path is not rescanned, and a file the rescan cannot read records
  its error, which the source-health gate still refuses (`external_known_good_source_required` or
  `exact_verified_application_backup_available`). A changed file whose transaction still needs
  recovery attention and could record it (a pending projection, a provable Apply as above, an
  interrupted transaction) is not rescanned: its classification is `transaction_recovery_pending`
  and the message points at Activity > All journal entries > Recovery attention. A stale row reached otherwise reports
  `inventory_stale`. Full Auto emits `stale_inventory_rescanned` (`rescanned_count`,
  `held_for_recovery_count`, `held_for_recovery_paths`).

## Interrupted Applies

A server stopped in the middle of an Apply can leave a journal that holds only
`INTENT_RECORDED` and a half-written staged copy. Without the rules below, startup recovery would
close it `RECOVERY_REQUIRED`, every later Apply of the decision would answer *A previous Apply for
this proposal still requires transaction recovery*, and `history.recovery_attention.reconcile` would
answer `review_required`, even after a renewed approval had written the file. Startup recovery (of
the desktop, `automation api` and `automation mcp`), `history.recovery_attention`, `.reconcile` and
a retry of the decision apply these rules:

- **Not promoted.** An Apply whose journal stops at its intent, whose source holds exactly the
  recorded bytes, whose target (for a move) does not exist and whose backup holds exactly the
  source's bytes or does not exist, is recorded `RECOVERED_NOT_PROMOTED`, and its decision can be
  applied again. A staged copy left by it is moved first when it is provably the operation's own
  incomplete copy: the exact staging path of its manifest, a regular file that is none of source,
  target and backup, not larger than the source or not a complete verified result. The copy goes
  to `<recovery folder>/interrupted-stage/<operation id>/` (without its leading dot) with a
  `receipt.json`; it is copied, verified by SHA-256 and removed from the library folder only then,
  through its re-verified handle, never deleted by recovery. Since 0.8.37 the copies are cleared on
  request only: `maintenance.interrupted_stage.preview` and `.clear` (or Settings > Backups and recovery > Backups and Undo > Clear interrupted-stage copies…), after a preview, to the Recycle Bin. The run stops
  between folders, and Continue binds a fresh confirmation to the remaining scope. A copy whose
  operation still needs recovery attention is kept. The outcome's payload records it
  (`interrupted_stage`: `staged`, `recovery_path`, `receipt_path`, `size_bytes`, `sha256_hex`,
  `reason` `not_larger_than_source`, `not_a_verified_result` or `finished_but_not_recorded`,
  `set_aside_at`). A larger staged copy that verifies completely is left for attention.
- **Not promoted, with playlist lines.** Such an Apply never touched a playlist, even if you edited
  one since. Recovery removes the playlist copies it had prepared beside the playlists, but only
  when each has the operation's own name and holds the bytes that change writes, made again from the
  verified playlist backup (or the start of them, when the write was cut off). Any other file at
  such a name stays, and the record keeps needing attention. A finished staged copy of the song is
  set aside too (`finished_but_not_recorded`): the playlist lines have to change in the same step,
  so the decision is applied again. The Undo of one song follows the same rule. So do a removal and
  its restore (recorded as failed) and a Rename (recorded as rolled back): each can be done again.
- **A playlist saved since the interruption.** An Apply or an Undo changes its playlists only after
  the journal's `SOURCE_REMOVAL_INTENT`. If it ended before that, a playlist that you saved or
  removed since doesn't hold the song back: the song returns to where it was and the playlist stays
  as you left it. After that step, the playlist must hold exactly one of the two versions.
- **Songs moved, playlists not updated.** A batch updates its playlists with its last song. When it
  stopped before that, the next start puts its songs back to where the playlists' lines name them,
  if every song can go back. If one can't, or a line was changed since, no song moves. The batch
  keeps its entry in the recovery list, with the reason, and `review.stopped_batch_undo.*` puts back
  what can go back. The entry closes once no playlist names an old place. With Plex or Navidrome
  connected, the start leaves the songs to that Undo: the server may know them by their new names by
  now, the Undo takes their plays, ratings and playlist places along, and a start never waits for a
  server.
- **Superseded.** A recovery-required Apply that never got past its intent and whose staged copy is
  gone is closed with the append-only `superseded` resolution when a later committed, not undone
  metadata write of the same file started from its recorded bytes on its path, or from bytes the
  journal reaches from them through committed cover writes and truncated-frame repairs made after
  its intent. The payload names `superseded_by_file_operation_id` and `superseded_by_chain`; the
  record leaves `history.recovery_attention`.
- `history.recovery_attention` lists such an Apply, before it is closed, with stage *Interrupted
  before promotion* (`interrupted_stage_path`: the staged copy reconcile moves, or `null`) or
  *Superseded by a later write* (`superseded_by_operation_id`), severity `failure` (it holds no
  file from a rescan: nothing is left to finish on it) and
  `resolution_options` `["reconcile_inventory", "open_in_review"]`.
- `history.recovery_attention.reconcile` items add `resolution` (`rolled_forward`, `not_promoted`,
  `superseded`, `managed_duplicate`, `settled_partial`, `projected`, or `null`),
  `superseded_by_operation_id` and `interrupted_stage_recovery_path`; the result adds `resolutions`
  (count per kind):

  ```json
  {"items": [{"operation_id": "e480763a58b4458791e36269cecf1314", "category": "file",
    "outcome": "reconciled", "resolution": "superseded",
    "superseded_by_operation_id": "07a1dce412aa4c46b69485e9d07940f6",
    "interrupted_stage_recovery_path": null, "detail": "..."}],
   "reconciled": 1, "blocked": 0, "review_required": 0,
   "resolutions": {"superseded": 1}, "media_changed": false}
  ```

- The servers print *recorded N recovery-required Apply(s) interrupted at their intent as not
  promoted and M as superseded by a later committed write* and *moved N incomplete staged copy(ies)
  of interrupted Applies into the recovery folder (interrupted-stage)*.

<a id="interrupted-covers"></a>

**Cover Applies, Undo and partial backups.** The same rules close:

- **A cover (artwork) Apply interrupted at its intent.** Not promoted when the file holds exactly
  its recorded before bytes and its backup the same bytes, nothing, or a strict prefix of them; its
  own staged copy (`.<name>.<operation>.stage`, not larger than the source) or partial backup is
  set aside into `interrupted-stage/<operation>/` first (`interrupted_stage` in the payload). A
  record already closed `RECOVERY_REQUIRED` is rechecked with `RECOVERY_CLEANUP_INTENT` →
  `RECOVERED_NOT_PROMOTED`. Superseded when a later committed, not undone write (metadata, cover or
  repair) started from exactly its before bytes on its source path after its intent; a staged copy
  still left is set aside first; the payload adds `recovery_resolution` `superseded`,
  `superseded_by_operation_id`, `superseded_by_kind`. The paths of one file journaled as `D:\...`
  (metadata) and `\\server\share\...` (covers) are compared as one file, in the file rule too.
- **An Undo interrupted at its intent.** The staged copy must match the beginning or all of the
  verified backup (`not_larger_than_backup`). A partial safety copy must match the beginning of
  the changed file (`partial_undo_safety_prefix_of_file`). Recovery sets the copy aside, records
  that Undo stopped before promotion and leaves the Apply available for another Undo. A different
  file at either name stays in place for inspection.
- <a id="interrupted-cover-undo"></a>**A cover Undo interrupted at its intent.** The
  file holds exactly the Undo's before bytes (the Apply's after bytes); its safety copy
  (`<Apply recovery folder>/undo-<id>/`) is exact and its staged copy `.<name>.<id>.undo.stage` a
  prefix of, or equal to, the Apply's retained backup, which holds exactly the Apply's before
  bytes (`undo_stage_prefix_of_backup`), or, with no staged copy, the safety copy is a strict
  prefix of the file (`partial_undo_safety_prefix_of_file`): that copy is set aside into
  `interrupted-stage/<id>/`, the Undo is recorded `RECOVERED_NOT_PROMOTED` (payload
  `interrupted_stage`) and the cover can be undone again. A changed file or backup, or a copy that
  is not a prefix, stays `RECOVERY_REQUIRED`. Applied at the first classification; an Undo
  already closed `RECOVERY_REQUIRED` is not re-checked.
- **An Apply interrupted while copying its backup** (`partial_backup_prefix_of_source`): set aside,
  recorded not promoted, and the decision applies again (its manifest's backup slot is free).
- `history.recovery_attention` lists such cover items with stage *Interrupted before promotion*
  (`interrupted_stage_path`) or *Superseded by a later write* (`superseded_by_operation_id`) and
  `reconcile_inventory`; Undo items with *Interrupted before promotion*. The servers print *recorded
  N recovery-required cover Apply(s) interrupted at their intent as not promoted and M as
  superseded by a later committed write*.

## Superseded after promotion

The superseded rules above close only an Apply that never got past its intent. Since 0.8.61
(`application/superseded_after_promotion`), startup recovery and
`history.recovery_attention.reconcile` also close an Apply that got further, without writing
media, when all of this holds:

- Its journal is one `INTENT_RECORDED`, then `PREPARED` and perhaps `PROMOTION_INTENT` (a cover
  Apply also `ROLLBACK_INTENT`), then only recovery events, the latest `RECOVERY_REQUIRED` and
  unresolved.
- A renamed Apply's new name does not exist, or holds the file the later write moved there. Its
  staged copy is absent or holds exactly its after bytes (then it is set aside into
  `interrupted-stage/<id>/` with a receipt; never deleted).
- A later committed, not undone write of the same file (tags, a cover or a truncated-frame repair)
  started from exactly its before bytes on its source path, after its first recovery event. Paths
  compare through `filesystem/path_identity.path_key`: a mapped drive's path and its UNC path are
  one file.

The resolution is `superseded` with `superseded_by_kind` (`metadata`, `artwork` or `repair`), and
`superseded_by_file_operation_id` (a file Apply) or `superseded_by_operation_id` (a cover Apply).
The module is one of the recovery memo's rule modules, and the memo's rules version is 2, so every
entry an older build judged and left as it was is judged again at the next start.

A recovery-required entry nothing proves can be **marked as resolved** by the user
(`history.recovery_attention.resolve`, after `.check`): `recovery_resolution` `marked_resolved`
with `resolution_facts`, the SHA-256 of the facts the check showed and the journal head. File
entries record `RECOVERY_INTENT` first, cover Applies `RECOVERY_CLEANUP_INTENT`, and the facts
are read again in between. Batches of tag Applies close in one step. No migration: the journals
already allow these transitions. `.resolve.undo` appends the payload without those keys.

A change that still **waits** (0.8.67) keeps its journal as it is. Its mark and the Undo of the mark
are rows of `waiting_change_marks` ([database](../developer-reference/database.md)), so it can go on
from where it stopped.

## Paths, failure detail and unreadable frames

Every path a write creates (the target, its new folders, the staged copy, the backup, the rollback
and Undo copies) must fit the file system's limits; otherwise a batch would roll back on one file
and record only `error_kind: OSError`. Example: a staged copy's name of 262 UTF-8 bytes on a NAS
that allows 255. ([How it works](../business-logic/tags-and-names-a-write-produces.md#derived-names-and-failure-detail-0760).)

**Refusal `not_writable_path`.** Every preview that binds files
(`library.artist_names.unify.preview`, `library.release_ids.repair.preview`,
`library.credits.repair.preview`, `library.comment_frames.repair.preview`),
`review.apply.preview` (`write_refusal`) and Full Auto (`write_refused`) refuse a file a path of
whose write could not be created:

```json
{"path": "D:\\Music\\Rock\\Song.mp3", "reason": "not_writable_path", "predicted": true,
 "cause": "path_too_long",
 "message": "A path this write would create is too long for the file system: backup: 262 characters in its full path (at most 259). Nothing was written. Move the file to a shorter folder, or use a shorter recovery folder.",
 "path_limits": [{"role": "backup", "path": "...", "limit": "path_length", "actual": 262, "maximum": 259}]}
```

`role` is one of `target`, `target_folder`, `staged_copy`, `backup_folder`, `backup`,
`rollback_copy`, `undo_staged_copy`, `undo_safety_copy`, `undo_rollback_copy` (and each
`_temporary` copy); `limit` one of `name_utf8_bytes`, `name_utf16_units`, `path_length`,
`directory_path_length`. `refused_by_reason` counts it. `review.apply.execute` refuses it with 409
`write_refused` (`detail.write_refusal`) before any backup. A batch's execute leaves such a file
out before its round (a `failed_files` entry with the refusal's fields, round 0) and writes the
rest; nothing is rolled back for it.

**Failure detail.** A write that fails reports what failed:

```json
"failed_files": [{"path": "...", "reason": "filesystem_error", "round": 0,
  "message": "A filesystem operation failed safely before Apply could be completed. The file system refused the staged copy (Errno 22: Invalid argument); its name is 262 UTF-8 bytes and its path 278 characters.",
  "recovery_required": false,
  "detail": {"error_kind": "MetadataMutationError", "step": "write_staged_copy",
    "os_error": {"kind": "OSError", "errno": 22, "errno_name": "EINVAL", "winerror": null,
      "strerror": "Invalid argument", "path_role": "staged_copy", "path": "...",
      "name_utf8_bytes": 262, "name_utf16_units": 248, "path_utf16_units": 278}}}]
```

`recovery_required` is true for each file that may have changed and could not be put back: the file
that failed, or one that the same batch had written before it (`reason` `recovery_required`).

`isolated_failures[]` carries the same `detail`. The HTTP 409 body of a refused or rolled-back
write adds `failure` (the same document) and, for a batch refused before it started,
`refused_member_indexes`. `step` is the write step that was running (`create_verified_backup`,
`write_staged_copy`, `verify_staged_copy`, `promote_staged_copy`, `verify_promoted_copy`,
`remove_source`, ...); `path_role` the write's own path that failed (`source`, `target`,
`staged_copy`, `backup`, `backup_folder`, `target_folder`), or `null` when the error named another
file (its name is not recorded). A URL error records no `os_error`. The journal records the same
document: the file transaction's `RECOVERY_INTENT` and outcome events (`failure`), the batch's
`COMPENSATION_INTENT` and outcome events (`error_detail`, with `failed_member_index`).

**Unreadable frames.** A tag write or cover write keeps a frame no reader can parse byte for byte
(see [business logic](../business-logic/tags-and-names-a-write-produces.md#tag-preservation-0754));
such a file is not refused `not_writable_staging` by the preview's rehearsal.

**Settings.** `filename_max_characters`, `filename_max_utf8_bytes` and `path_length_limit` are in
`settings.get` / `settings.update` (HTTP, MCP, CLI) and Settings; profiles move to
schema v25. **Unchanged interfaces.** No operation, argument or migration changes; the new fields
are additive.

## Paths too long to write

Setting `over_long_paths`. Judging every kept path like a new one would stop a run with
`ValueError: Target must be a safe Windows path.` on kept names with doubled underscores
(`09 F__k That.mp3`) and on files whose path below the library root is 242 or 246 characters, and
`library.rename.preview` would refuse them too ("A planned path exceeds the safe Windows length
limit") if it checked the *current* path's length before placing the new name. So:

- **A current path is judged on its structure, a new one on its fit.** Every rename
  (`library.rename`, Full Auto's filename step, Review, the artist-name unification) accepts a
  current path over the limit; only the new path must fit (240 UTF-16 units below the library root,
  or the stricter limit of `path_length_limit`).
- **A kept path is judged on safety.** A write that keeps a path refuses it only for a forbidden
  character, a reserved name, a trailing dot or space, a part over 255 units, a hidden file name
  or the length, never because the renderer would spell it differently. New names stay in the
  renderer's spelling.
- **`over_long_paths`.** A write that would keep a path that is too long:
  - renames the file in the same transaction to its standard name (Path template, in the current
    folder for a file-name template), shortened at a word break, its folders shortened only when the
    name alone cannot fit and a taken name numbered (`shorten`, the default);
  - or refuses that file with `path_too_long` ("Skipped: the path is too long (setting).", `skip`).

  It applies to the genre repair, Review approvals and Full Auto under Keep current path or a kept
  file name, and the credits, release-id, comment-frame and Plex file-id tools and the artist-name
  unification. Previews show `renamed_to_fit` (`from`, `to`, `length`, `new_length`), its count and
  a `plex_note`: Plex indexes the renamed file as a new item, so its playlist entries are carried
  (the playlist carry scope), its new path synchronized and its Plex stars, plays, collections and
  labels given to the new item by that synchronization (`plex_rename_user_data_carry`, see
  [Plex ratings and plays follow renamed files](plex.md#plex-ratings-and-plays-follow-renamed-files); the
  file's own rating and play-count frames stay in the file).

  The duplicates removal and the duplicates user-data restore never rename the copy they keep (the
  removed copies' successors are bound to its path): such a group is refused `carry_refused`
  (`write_reason` `path_too_long`) with the advice to shorten the name first.
- **One file never stops a run.** The isolating bulk writer leaves out a file whose manifest
  refuses its path (`failed_files` reason `unsafe_path`) instead of failing the batch; the genre
  repair flags every such path in its preview, reports refusals per file, does not retry them on a
  resume unless the file changed (`refused_previously`), and records one Activity row per run that
  left files out (`activity_operation_id`, workflow kind `tool_run`, migration
  `0086_tool_run_workflow_history`); the credits, release-id, comment-frame and Plex file-id tools
  and the artist-name unification record the same row. Bulk Review Apply leaves such a file out
  (`refused`) and plans the rest. A whole-run refusal (recovery capacity, the writer lease, Plex
  down) still stops a run.
- **Find them.** `library.paths.check` (read-only; MCP `library_paths_check`, HTTP
  `POST /v1/library/paths/check`, terminal `automation call library.paths.check`) lists every
  current file a write could not keep (`path_too_long`, `unsafe_name`, `unsafe_folder`,
  `hidden_name`) with its `length` and `limit`, under either setting, with Library health's `line`
  ("2 files have paths too long to write") and `shorten`: `library.rename.preview` with
  `over_long_only: true` renames exactly those files to fit (also under Keep current path), and
  `library.rename.execute` with the same flag writes it (journaled, Undo, playlist carry, and a
  Plex synchronization of the new paths when it is automatic). Measured read-only on a library of
  147,624 current files: checked in about 1.5 s; 2 too long (242 and 246); 20 doubled-underscore
  names are not refused.

## Batch writes on a network share

The confirmed batch writes (`library.release_ids.repair`, `library.credits.repair`,
`library.artist_names.unify`, `library.comment_frames.repair`) stay fast on a network share: the
decision check before each intent and the insert trigger that enforces one live Apply per decision
use an index (`0064_file_apply_decision_index`) instead of reading every file Apply payload, and the
previews, the execute re-plans and the source-identity capture read up to eight files at once.
Results are used in the files' order, so `confirmation_id`, `refused` and the manifests are exactly
what a serial read gives. Details and the measured per-file costs:
[how it works](../business-logic/operations-providers-and-performance.md#batch-writes-on-a-share-0757).

**[Automation](../automation.md)** · Previous: [Authentication and the API token](../automation.md#authentication-and-the-api-token) · Next: [Servers, clients and runs](servers-clients-and-runs.md)
