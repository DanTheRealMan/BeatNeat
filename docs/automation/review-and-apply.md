# Review and Apply

**[Automation](../automation.md)** · Previous: [Library](library.md) · Next: [Full Auto, batches and tranche jobs](full-auto.md)

The Review queue, candidates and dossiers, approvals, durable reviewer decisions, mood
confirmations, Apply and bulk Apply, renames, undo, history and recovery attention.

Enable [Fill missing sort names](../user-guide/review-and-apply.md#what-apply-writes)
with `settings.update` and `{"changes":{"fill_missing_sort_names":true}}`. It defaults to
false. Single, bulk and album previews list each role in `sort_names`, including skipped
fields and reasons. Without a release, a manual choice cannot supply a new sort name.
Request `library.identify` or `library.deep_research` for the selected paths to update
missing artist details on older pages. Only the leading proposal's recording is checked
again. If MusicBrainz is unavailable, research still uses the saved page. Check each
field's reason in the preview. Automatic processing and Full Auto skip this extra check.
The manifest's `managed_values.sort_names` binds the approved MusicBrainz IDs and exact
changes. If album cleanup removes a stale Various Artists sort, `before` and `after` show
the replacement or a `cleared` status and null `after`. The preview shows repeated copies
of Various Artists once. A separate personal sort that survives the cleanup prevents a
replacement. Full Auto adds sort names only to an otherwise required tag write.
Its preview includes `sort_names_note`.

Enable [Save each song artist separately](../user-guide/review-and-apply.md#save-each-song-artist-separately)
with `settings.update` and `{"changes":{"fill_missing_song_artists":true}}`. It defaults
to false. Check `song_artists` in the Apply preview. Each row includes `path`, ordered
`before` and `after` lists, `status` and `reason`. A `ready` row uses the recording’s
credited names. A `cleared` row has an empty `after` list. A `protected` list stays in
place. Check for the complete display credit and artist IDs before expecting a list.
With this option on, MP3 and MP2 files with ID3v2.4 keep that version on every write,
even without a list. In ID3v2.3, `single` means a solo song needs no list. For a
collaboration, `id3v23` explains why Apply cannot add a list. If the credit changes,
Apply can still remove a `TXXX:ARTISTS` list that exactly matches the names and ordered
IDs you applied earlier to this song. The row shows `cleared` and explains why no new
list takes its place.

To add the list to these files too, also send `{"changes":{"song_artists_id3v24":true}}`.
It defaults to false and does nothing without `fill_missing_song_artists`. A file with
ID3v2.3 that gets a list then changes to ID3v2.4 in the same write.

- Show the person `tag_version_count` and `tag_version_note` before confirming. Some old car
  stereos and older Windows versions show such files without title or artist.
- Each changed file has `tag_version` in its `song_artists` row, with `current` and `planned`.
  In `managed_values.song_artists` the same choice is `switch_from`.
- `id3v23_kept` means the tag holds data without an exact place in ID3v2.4. The file keeps
  its version and gets no list. An empty field does not cause this. It comes along empty.
- The original is always kept, also with **Database history only**. Undo restores its exact
  bytes.
- Files that have the list keep ID3v2.4 on every later write, also with both options off, so
  an album can hold both versions. A list of several album artists (`TXXX:ALBUMARTISTS`)
  counts as well. The options decide only what gets added or changed.
- Without a list, `song_artists_id3v24` changes nothing about a write.

The optional `managed_values.song_artists` binds the plan to the confirmation. Replacing
or removing an exact earlier list keeps the original even with **Database history only**.

With the matching option enabled, Apply can retire an old artist's sort name or a previous
disc's title. In `sort_names` and `disc_titles`, check `before` and `after`. A `cleared` row
has a null `after` when no replacement is proven. The manifest binds the exact old value
in `previous` only for these changes. Adding or removing a guest without changing the main
artist keeps the sort name. A sort without a current artist can only be replaced with a
proven value. The separate Fill command only adds missing fields.
Clearing or replacing a previous value keeps the original even with **Database history only**.
The backup count and space check include that song. For additions the usual policy applies.
Check `backup_note` before confirming. Without a retained backup you cannot undo the write.
HTTP, MCP and CLI use the same setting and confirmation.

With [Classical work tags](../user-guide/review-and-apply.md#classical-works-and-movements)
enabled, single and bulk manual Apply previews include eligible work, movement name and movement
number in each manifest's `managed_values.classical_tags`. The values come from cached
MusicBrainz relationships for the approved recording. Execute refuses a confirmation whose exact
values have changed. The same setting and manifest behavior apply to MCP, HTTP and CLI.

Enable [Fill missing conductor](../user-guide/review-and-apply.md#fill-missing-conductor)
with `settings.update` and `{"changes":{"fill_missing_conductor":true}}`. It defaults to
false and works independently of classical work tags. Check `conductors` in
`review.apply.preview`, `review.apply.bulk_preview` and their execute results. Each
planned row gives the `path`, `status` and `reason`. For a `ready` row, show the
`recording_id`, proposed `value` and any different `credited_name`. A recording
without a linked work can qualify. An existing value stays in place.
When conductor rows are present, `conductor_counts.retired` counts songs whose approved
recording MusicBrainz no longer has. Show the `retired` reason and check the identification
in Review before trying another lookup.
For a skipped `conflict` row, display its `reason`. If available, the optional
`conflict` code distinguishes a protected field, a spelling choice or ambiguous
[recording credits](tags-names-and-identifiers.md#fill-missing-disc-titles-sort-names-and-artist-lists).

[Fill missing orchestra and soloists](../user-guide/review-and-apply.md#fill-missing-orchestra-and-soloists)
work the same way with `fill_missing_orchestra` and `fill_missing_soloists`. Check
`orchestras` and `soloists` in the same previews and results, with `orchestra_counts`
and `soloist_counts`. A `ready` row lists the names in `values` (one orchestra, or each
soloist as Name (instrument or voice)) and their MusicBrainz artist IDs in `artist_ids`.
The optional `managed_values.orchestra` and `managed_values.soloists` bind them like the
conductor. A soloist row with status `id3v23` means the MP3 file's tag version has no
musician-credits field, so nothing is added. Status `not_classical` means the recording
is not classical: soloists need a conductor or orchestra credit, or a work by a classical
composer.

The optional `managed_values.conductor` binds the name, approval and recording evidence
to the manifest. A changed plan requires a fresh preview. Approving your own values
and running Full Auto both skip this addition. For an earlier applied approval,
use [Fill](tags-names-and-identifiers.md#fill-missing-disc-titles-sort-names-and-artist-lists).

A changed song needs a local [recording check](../user-guide/review-and-apply.md#what-apply-writes)
before Apply. Full Auto also checks the song before combining a cover and tags. A conflict
with another program keeps the `source_changed` refusal and asks you to close the program
and preview again. A missing fingerprint tool also returns `source_changed` with
setup instructions. After an outside edit, adding a cover or renaming the file
updates the Library and leaves a check on the approval or waiting proposal. Withdrawing an approval,
approving in bulk, replaying a standing decision and renewing authority during
Apply all leave the check pending.

Read `recording_check_pending` on a `review.queue.page` row, a `review.queue.list` item,
the result of `library.inventory.get` or a track's proposal in `review.album.inspect`.
True means the Library already knows the song needs a check. False cannot rule out a
later edit. Reading the field never opens the file or grants approval.

`review.apply.preview`, `review.apply.bulk_preview` and `review.album.apply.preview`
work on a read-only server. A preview checks the recording when necessary and uses
the current file details to plan. BeatNeat may save a match when it already holds the
writing role. A terminal or other reader leaves the check for Apply to repeat.
A difference or an uncertain result still blocks that song.

**A person must have listened to the current file** before settling this check with
`review.approve`, `review.approve_values` or an individual `review.decisions.record`
of kind `candidate` or `values`. The result then includes `recording_accepted: true`
and a `message` explaining that the approval accepts the file as it is now.
The message says when the sound differs, even for a first approval.
For a standing decision these fields also appear in `materialized.approval`.
Ordinary approvals omit these fields. CLI, HTTP and MCP share this behavior.

Full Auto emits `recording_check_started` and `recording_check_progress` with
`completed` and `total`. Pause and Stop take effect between songs. A missing
fpcalc leaves a `write_refused` item for each affected song with
`write_refusal.cause` set to `fpcalc_missing`. Only the first needs attention
across runs and planned batches until the tool returns or the affected set changes.
For other recording holds, `requires_attention` is true on the first report for
that song and false on repeats. Full Auto remembers a measured difference. An
inconclusive comparison is retried once per run when the earlier fingerprint
is available. A match lets the song continue. A repair or trim after an outside
edit requires fresh approval, including when a cover already updated the Library.

## Approve a selection

Use `review.approvals.batch.preview` with the ordered `selections`. Each contains a
`path`, `candidate_id` and `needs_approval`. Set `needs_approval` for a pending proposal.
For an already approved selection, the preview checks its existing approval. Pending entries
can carry the Keep choices accepted by `review.approve`. If the proposal supplies no album, the approval keeps the file's current album.

Review the current and approved values in `items`. Pass the same selections and the returned
`confirmation_id` to `review.approvals.batch.record`. It rechecks the candidate, current
approval and exact file identity, records the pending approvals together and returns their
durable IDs. One changed or refused row stops the approval batch.
Record hashes and inspects audio before taking the SQLite writer lock. The transaction checks
the source revisions again, uses one saved settings snapshot, and verifies the approval receipts
before committing.

| Surface | Preview | Record |
|---|---|---|
| MCP | `review_approvals_batch_preview` | `review_approvals_batch_record` |
| HTTP | `POST /v1/review/approvals/batch/preview` | `POST /v1/review/approvals/batch/record` |
| CLI | `automation call review.approvals.batch.preview` | `automation call review.approvals.batch.record` |

Open the existing single or bulk Apply preview after approval. Its manifest binds the recorded
approval and source, together with the tag updates, any companion changes and the backup.
Confirm Apply separately with its own ID and the source-removal ID when supplied.

## Wikidata release evidence

`review.release_corroboration.get` takes the `candidate_id` of a persisted Review proposal. It
checks the album title and album artist (or track artist when album artist is absent) if the
proposal lacks a MusicBrainz release and release group. A `matched` result carries `source`,
`license`, `entity_id`, `title`, `artist`, `statement_url`, `source_urls`, `retrieved_at`, and
`from_cache`. Other statuses are `disabled`, `musicbrainz`, `missing_release`, `no_match`, and
`unavailable`. An unknown candidate is refused when lookup is enabled.

| Surface | Request |
|---|---|
| MCP | `review_release_corroboration_get(candidate_id)` |
| HTTP | `GET /v1/review/release-corroboration?candidate_id=...` |
| CLI | `automation call review.release_corroboration.get` with `candidate_id` in the JSON arguments |

Both `wikidata_release_corroboration_enabled` and `online_lookup_enabled` must allow the call.
It can cache provider responses. Review decisions and Apply authority are unaffected.
[Provider bounds and provenance](../providers.md#wikidata-release-evidence).

## Album mode

Enable `review_album_mode` in Settings. Call `review.album.inspect` with a current track path.
It returns the folder's album members in disc and track order, the eligible proposals, and
the reasons a track needs individual Review. Give its `review_id` and the same path to
`review.album.approve` to record the agreeing decisions together.

After an outside tag edit, a matching recording lets the album preview use the current
tags without altering the reviewed size or modification time. A second preview can
use the same `review_id`. Confirmed Apply measures again before updating the Library.
A change to the reviewed album, proposal or confirmed source still requires a new preview.

Use the returned approved `review_id` with `review.album.apply.preview` to inspect the exact tag,
path and companion plan and its backup-space requirement. Confirm the album separately with
`review.album.apply.execute`. If the preview lists source removals, pass its
`source_removal_confirmation_id` too. The operation run reports the percentage and estimated
time left. Apply uses one album as its transaction boundary and keeps the group's verified
backups. Pass the receipt's `operation_id` to `review.bulk_undo` to restore the batch.

## Offline lyrics

Enable `local_lyrics_enabled` and configure a recovery folder. One request selects one scanned
song by `inventory_id` and exact `path`. No provider or caller-supplied lyrics are involved.

| Terminal operation after `automation call` | MCP tool | HTTP POST under `/v1/library/lyrics/local/` |
|---|---|---|
| `library.lyrics.local.preview` | `library_lyrics_local_preview` | `preview` |
| `library.lyrics.local.execute` | `library_lyrics_local_execute` | `execute` |
| `library.lyrics.local.exports` | `library_lyrics_local_exports` | `exports` |
| `library.lyrics.local.undo` | `library_lyrics_local_undo` | `undo` |
| `library.lyrics.local.interrupted` | `library_lyrics_local_interrupted` | `interrupted` |
| `library.lyrics.local.keep` | `library_lyrics_local_keep` | `keep` |

1. For `direction: import`, include the exact sibling `lyric_file` with a matching stem. The
   preview compares its UTF-8 text with `existing_lyrics`. Only an empty tag qualifies.
   For `direction: export`, omit the file. If the status is `choose`, show the languages,
   descriptions and samples. Repeat the preview with the chosen one-based `number`.
   Export checks for stable file numbers before offering a confirmation and again on execution.
2. Show the complete lyrics, both paths and backup size. An occupied destination, changed
   source or unsupported format cannot authorize a copy. Only a ready preview with one write
   can be confirmed. After approval, pass just `direction` and `confirmation_id` to execute.
3. Keep `operation_id` and `undo_operation`. An import uses `review.undo`. For an export
   the local Undo checks the exact file and its backup. To find an export again, give
   `exports` the song's current `inventory_id` and `path`. Undo still works with copying off.
   A verified earlier location in `former_files` is for display only.
4. For unresolved copies, show each file from `interrupted`. After the user chooses to keep
   the file and close the entry, call `keep` with the exact `operation_id`, `event_index` and
   `confirm` set to true. This closes just the entry. No files change and there is no Undo.

Before undoing a Rename, call `library.rename.undo.preview` with its `operation_id`.
Show `lyrics_notes` alongside the returning paths. Undo checks the files again.
If an interrupted export Undo needs review or was closed with `keep`, the notes name
the file left behind. The song can still return to its earlier name.

See [Copy local lyrics](../user-guide/review-and-apply.md#copy-local-lyrics) for the formats
and the effect of Rename.

## Reviewed lyrics

`review.lyrics.preview` takes one scanned `path` with empty lyrics and returns the proposed
text, its LRCLIB source and a `confirmation_id`. A lookup with no matching version returns
`status: no_match`. Inspect the proposed text before passing the same path and identifier
to `review.lyrics.execute`. The preview expires after 20 minutes and binds the exact source
bytes. A changed file or recovery location requires another preview.

Enable `lyrics_write_lrc` to include the exact synced text, target and SHA-256 in `sidecar`.
The paired write refuses an occupied target before changing the track.

| Surface | Preview | Confirmed write |
|---|---|---|
| MCP | `review_lyrics_preview` | `review_lyrics_execute` |
| HTTP | `POST /v1/review/lyrics/preview` | `POST /v1/review/lyrics/execute` |
| CLI | `automation call review.lyrics.preview` | `automation call review.lyrics.execute` |

Use `review.undo` with the returned `operation_id` to restore the verified audio backup and
reverse the synced lyrics file creation. The
[provider guide](../providers.md#reviewed-lyrics-from-lrclib) explains what a lookup sends.

## Mood review

Mood review records a person's choice of Energy and Feel (`valence`) bands for a track. Rule-based
playlists match these confirmed bands (see
[Rule-based Plex playlists](plex.md#rule-based-plex-playlists)). The measured values come from
the local mood measurement: `library.mood.batch.measure` for a scope, or `library.mood.preview`
for one track.

A confirmation is stored in the database only. It never writes a tag or a music file; to write a
mood tag, use `library.mood.preview` and `library.mood.execute`, or `library.mood.batch.preview`
for many tracks. `library.mood.readings` reads the readings of many tracks in larger pages. The
desktop shows them in the [Mood tool](../user-guide/tools.md#measure-and-review-mood).

| Operation | Effect | Arguments | Result |
|---|---|---|---|
| `review.mood.list` | Read-only | `after` (a track ID, default 0), `limit` (1-100, default 50), `low_confidence` (default false) | `items`, `next_after`, `low_confidence_enabled` |
| `review.mood.get` | Read-only | `track_id` | One observation with `status` `measured`, or `status` `unmeasured` |
| `review.mood.confirm` | Writes the database | `track_id`, `review_id`, and `energy`, `valence` or both | The updated observation, with a new `review_id` |

Each observation keeps what was measured apart from what a person confirmed:

- `reading`: `energy` and `valence` (Feel), each with its `raw` value, `band` and `confidence`, and the
  `mood` with its `mood_confidence`;
- `confirmed_energy` (Low or High) and `confirmed_valence` (Negative or Positive), or null;
- the track's `path`, `title` and `artist`, the `source_sha256` of the measured file, the
  measuring `profile` and the `review_id` that binds a confirmation.

**Paging.** Items come in track ID order. Pass the previous page's `next_after` as `after`; null
means there is no further page.

**The low-confidence queue.** With `low_confidence` true, the list holds the tracks with an axis
below the 0.8 confidence bar that nobody has confirmed yet. It needs **List unsure tracks
under To confirm** (`mood_review_low_confidence`) in Settings > Audio and formats > Formats and
conversion; without it the call refuses.

**Confirming.** Read the track with `review.mood.get` and pass its `review_id` with your choice:

- `energy`: `Low`, `High` or `Unknown`;
- `valence`: `Negative`, `Positive` or `Unknown`;
- at least one of the two.

`Unknown` clears that axis's confirmed band; the measured values stay. The call checks the file
again and refuses when its contents, size or modified time changed, or when the `review_id` is no
longer current: read the track again. Each confirmation issues a new `review_id`. It needs the
database writer and a track inside a library folder.

**Changing a confirmation.** A confirmation has no operation ID and no Undo. Confirm the axis
again with another band, or with `Unknown` to clear it.

| Surface | List | Read one | Confirm |
|---|---|---|---|
| MCP | `review_mood_list` | `review_mood_get` | `review_mood_confirm` |
| HTTP | `POST /v1/review/mood/list` | `POST /v1/review/mood/get` | `POST /v1/review/mood/confirm` |
| CLI | `automation call review.mood.list` | `automation call review.mood.get` | `automation call review.mood.confirm` |

Each HTTP route takes the arguments as its JSON body, for example
`{"track_id": 42, "review_id": "<review_id>", "energy": "High"}` for a confirmation.

<a id="why-this-proposal"></a>
## Why this proposal (`review.why.get`)

Every candidate explains itself in one technical sentence (`query_summary`: rule markers such as
"identity from the edit's own recording v1", capability stamps such as "album-choice policy v1",
"Human review remains required."), and gives the same account as a structured document, the one
Review's **Why this proposal** area shows. The engine records it beside the sentence when it
proposes a candidate (`identification_candidates.why_json`, migration 0087); for a candidate
proposed before migration 0087, it is mapped from the stored sentence and evidence, with one
registry of every fragment the code can produce (`application/why_rules.py`).

| Surface | Call |
|---|---|
| MCP | `review_get_why(candidate_id=…)` or `review_get_why(path=…)` |
| HTTP | `GET /v1/review/why?candidate_id=…` or `?path=…` |
| CLI | `beatneat automation call review.why.get --input '{"path": "…"}'` |

Name exactly one of `candidate_id` or `path` (that track's top candidate). The result holds
`candidate_id`, `path` (when called with a path), `versions_text` ("Original-album verification:
version 18 · Rule set: version 1") and `text` (the account in plain lines, then the engine's full
technical sentence: what Review's **Copy as text** copies), and `why`:

| Key | Holds |
|---|---|
| `schema`, `origin` | `1`; `recorded` (by the engine at proposal time) or `mapped` (from an older candidate's sentence) |
| `kind`, `provider` | The proposal's kind (`deep_research`, `catalog_original_album`, `independent_original_album`, `fingerprint_match`, `library_twin`, `library_copy`, `written_twin`, `manual_values`, `discogs_release_proof`, `filename_fallback`, `filename_duration_fallback`, `other`) and its provider |
| `facts` | What is proposed: `title`, `artist`, `album`, `album_artist`, `date`, `genre`, and the research cue when there is one |
| `verdict`, `verdict_text` | One or two plain sentences; `verdict` is a list of `{text, bold}` segments (the names are bold) |
| `meters` | `song_match` and `album_choice`, each `{label, value, percent, word}` |
| `steps` | In order of precedence: `field` (`source`, `song`, `album`, `date`, `names`, `track`, `genre`), `label`, `value`, `detail`, `detail_is_path`, `changed` (the value differs from the file), `decided_by` (`{id, name, group}`), `precedence` (`[{label, kept}]`), `overruled` (the labels not kept) and `checks` (rules it passed) |
| `sources` | `[{id, name, detail, verdict}]`; `verdict` is `agrees`, `disagrees`, `used`, `none`, `leads` or `compared` |
| `rules_checked` | The rules that ran but changed nothing: `[{group, label, rules}]` (Choosing the album, Dates, Sources, Engine) |
| `review` | `required`, `listen` and `reasons` (`[{text, listen, rule}]`) |
| `notes` | Anything the mapping did not recognise, in plain words ("Other notes"); empty when the sentence mapped fully |
| `versions` | `[{name, version}]`: the engine and rule versions |

Rule `id`s (`identity.fingerprint_over_file_name`, `album.approved_twins_lead`, `policy.album_choice`,
`base.song.fingerprint` for a provider's default) are stable identifiers for programs. Every `name`,
`label`, reason and note is plain language without rule codes, bare versions or internal
identifiers. `review.dossier.get` returns the same `why` with the candidate's evidence, and
`review.queue.list` adds each row's `why` with `include_why: true` (default false: the documents are
a few kilobytes each). Read-only everywhere.

<a id="approval-divergence"></a>
## Approvals that wrote other values than their candidate

Example: Herman's Hermits "There's a Kind of Hush" carries the Various Artists compilation
"Heartbreakers, Vol. 2" (1997), and research proposes the original album "There's a Kind of Hush All
Over the World" (1967). Full Auto's identity-only route (`full_auto_moderate_evidence` =
`apply_confident_fields`) approves that candidate with the album, date, genre, producer, publisher
and file name locked and writes the file's own values.

If Apply then marked the candidate `applied`, the album would never reach Review. So:

| Area | Behavior |
|---|---|
| `review.approve` (Full Auto) | An automatic approval with the album locked whose candidate names another album (the identity-only route, a deferred album change, the credit-model route) is a decision of provider `kept-release`: it names the candidate (its title and artist were written) and records the file's kept release; the result adds `kept_release` true. A renewal without new values keeps it. A manual Keep current stays the reviewer's own approval |
| Apply | A `kept-release` decision marks its candidate `proposed`, never `applied` (the write is still an identification) |
| `review.approval_divergence.audit` (read-only) | `paths` (default the Library), `classes`, `limit` (1-5,000, default 200), `offset`. Each current file's newest approval of a research candidate (transaction-only decisions excluded) whose written title, artist, album, album artist (the file's, while it carries the written album) or date (by year) differs from the candidate's, while the file still carries the written album. `counts`: `genuine`, `legitimate`, `punctuation_only`, `unclear`, `owner_values` (manual approvals: counted, never listed), `total`, `resolved_since`, `changed_since`, `kept_release`, `by_origin`, `by_provider`, `by_month`, `by_reason`, `owner_values_by_provider`. `items`: `path`, `record_id`, `class`, `reason`, `reason_text`, `fields` (each `punctuation` or `different`), `written`, `candidate`, `written_role`, `candidate_role` (`compilation`, `va_original`, `single`, `artist_album`), the decision (`decision_id`, `decided_at`, `origin`, `decision_provider`, `kept_release`, `keep_current_filename`) and the candidate (`candidate_id`, `candidate_provider`, `candidate_status`); `listed_total`, `next_offset`. As an operation run it reports one step |
| `review.approval_divergence.reopen.preview` / `.execute` / `.undo` | Preview (`paths` 1-500 or every genuine file up to 500, `include_unclear`): `files` (the audit items with `reopen_reason`), `refused` (`in_review`, `unavailable`, `research_running`, `candidate_missing`, `below_review_floor`, `class_<class>` for a named file of another class) and `confirmation_id`. Execute: per file a new completed identification run (`resolver_version` `approval-divergence-v1`, disposition `reopened_for_review`) on its current bytes and fingerprint (the file is fingerprinted first when Chromaprint can, else a source-bound anchor), a copy of the candidate (values, scores, research sentence ending with the reason marker, evidence) proposed, the record `required` with the reason as `unresolved_reason`; the record's former state is journaled as the copy's `approval_divergence_reopen` evidence; result `run_id`, `results`, `undo`. Undo (`run_id`): each file still waiting with that proposal gets its record back; the copy becomes rejected; a decided or researched file is `left`. Nothing writes a file; research history is never deleted |
| `library.full_auto.execute` | Result `kept_release_follow_up`: under `kept_release_follow_up` = `review` (default) the genuine ones of the batch's identity-only writes (and album changes deferred for a cover) are reopened at once (`kept_release_count`, `classes`, `reopened_count`, `reopened_paths`, `refused`, `failed`, `undo`); null under `audit_only` or when no write kept its album |
| `review.why.get` | A reopened proposal's `why.review.reasons` holds "An earlier automatic approval wrote the file's old compilation album instead of this proposal." (rule `album.reopened_kept_compilation`; `album.reopened_kept_album` for another kept album) |

Classes: `genuine` (a compilation or unproven Various Artists album against the act's album or
single, a later artist album against an earlier one, a single the single rules replace, a soundtrack
after the act's album, a reissue date on the candidate's own album), `legitimate` (the candidate is a
compilation, the file is on the earlier album or the candidate's album under its base title, a
soundtrack first or kept by `album_choice_va_original_later_album`, a single kept by
`album_choice_single_much_later_album` or `album_choice_single_later_album`, or only a doubtful title
or artist kept), `punctuation_only` (look-alike characters such as U+2236 for a colon, quotes,
dashes, capitals, diacritics, "&" for "and"), `unclear` (two compilations, missing dates, a
soundtrack against a later artist album). On a copy of a large library the audit read 1,274
divergent approvals in 2.6 s warm (3.5 s cold): 370 genuine, 159 legitimate, 300 punctuation only,
77 unclear and 368 `owner_values` (906 automatic, 368 manual); the example above is genuine.

```powershell
uv run beatneat automation call review.approval_divergence.audit --input '{"classes": ["genuine"], "limit": 50}'
```

## Jellyfin and Emby warnings

Show `media_server_warning` before asking for confirmation. Read `media_server_risks`
for the separate counts by `server`. Each row counts affected songs in `playlists`
and `play_history`. A song can count in both. Both fields are absent when no
configured server mapping is affected. Browser Review shows the same warning.

The counts use the final source paths and tag changes in Apply, bulk and album Apply,
renames, replacement conversions and tag previews. In MP2 repair,
`media_server_move_if_conversion_fails` marks a possible fallback rename.

For one song, request a fresh `review.apply.preview` with `lock_filename` set to
`true` to keep its current name. Check the resulting path and
[tag risks in Emby](../user-guide/media-servers.md#before-a-song-moves-or-its-tags-change).
Use the same lock and the new confirmation ID for `review.apply.execute`.

## When Navidrome hasn't read a move

Check `navidrome_wait_note` and the absolute paths in `navidrome_unread_moves` before
confirming Apply, an album, Bulk Apply or a tag edit. Changing song identity too soon can cost
those songs their plays, ratings and playlist entries. By default the confirmed group waits
up to 120 seconds for Navidrome. If it still hasn't read every move, no song in the group
is written and the approvals stay available.

- **Leave the waiting songs out.** If 3 of 250 songs are waiting, send just the other 247
  `selections` to `review.apply.bulk_preview`. Check the new preview. Send those same 247
  selections and its new `confirmation_id` to `review.apply.bulk_execute`. For one remaining
  song, use `review.apply.preview` and `review.apply.execute`.
- **Write now and lose those plays.** Only if the person accepts the loss, preview the full
  selection again with `"navidrome_write_now": true`. Show the warning and affected songs.
  On confirmation, send the same choice and the new `confirmation_id` with the write.
  An earlier confirmation cannot authorize this choice.

Use a JSON boolean in the HTTP body, the MCP tool arguments or the command's input file.
For example, `beatneat automation call review.apply.bulk_preview --input-file reduced.json`
uses the same `selections` as `POST /v1/review/apply/bulk-preview` or the
`review_apply_bulk_preview` tool. The separate `navidrome_unread` option concerns moving
a song **after** a tag change.

## When a Bulk Apply stops

A confirmed Bulk Apply that stops keeps completed writes when each can be undone on its own.
`stopped.kept` lists their receipt IDs and source and target paths. `stopped.set_aside` describes
the problem file, and `stopped.not_started` lists the zero-based positions that were never
started. Their approvals remain available. Use the individual receipt IDs for Undo. Plex and other
media servers still receive the completed changes when configured. If the set-aside file or its
inventory record needs recovery, look in Activity or run Reconcile inventory. A batch whose
files require a shared Undo puts its writes back from their verified backups.

<a id="approvals-put-back-by-a-failed-apply"></a>
## Give back lost approvals

Before 0.8.62, a Bulk Apply that stopped part-way put every file it had written back from its
verified backup, but left each one's approval marked as used. Review showed those files as
applied, and its Approved queue no longer offered them, though their tags were never written.
0.8.62 keeps the approvals of a batch put back. These three operations give the earlier ones
theirs back.

| Operation | Behavior |
|---|---|
| `review.rolled_back_approvals.preview` (read-only) | `record_ids` (optional, 1-5,000: only these files). A file qualifies when its approved decision's write is journaled as committed and then put back by a failed batch's compensation (or by transaction recovery after the write's projection); its candidate is still `applied`; nothing newer exists (below); and the file on disk is exactly the journal's bytes from before the write (the full SHA-256 and size, and its record's size and modification time). `items`: `record_id`, `path`, `title`, `artist`, `album`, `approved` (title, artist, album, date, genre), `decision_id`, `decided_at`, `candidate_id`, `provider`, `put_back` (`kind` `failed_batch` or `recovered`, the operations, `member_position`, `member_count`, `failed_position`, `put_back_at`, the before identity), `reason_text`, `repairs_put_back`, `run_id` and `file` (`size_bytes`, `modified_time_ns`, `sha256`, `file_id`, `state`). `left_out`: the same with `reason` (`newer_decision`, `undone_on_request`, `batch_unfinished`, `kept_by_checkpoint`, `written_since`, `researched_since`, `fingerprinted_since`, `candidate_gone`, `research_gone`, `evidence_missing`, `repair_unproved`, `fingerprint_unrestorable`, `not_readable`, `drive_away`, `not_at_scan`, `file_changed`, `moved`) and `reason_text`. `not_in_library` ("File no longer in the library": `unavailable`, `missing`, `record_gone`) is never offered. Each entry of both lists has `outcome` (0.9.9): `settled` (nothing is left to give back), `cannot` (lost, and nothing here can give it back) or `not_checked` (no answer: `drive_away`, `not_readable`, `missing`, `not_at_scan`), so "no approval needs giving back" holds only when every entry is `settled`. `counts` (with `not_checked` and `cannot`), `confirmation_id` (null when nothing qualifies) |
| `review.rolled_back_approvals.execute` | `confirmation_id` and `record_ids` as previewed: the preview is made again (files read again) and must match; one confirmation serves once. Then one unit per file: it is read again (path, size, modification time, file id, SHA-256), and one short transaction under the write lock compares the file, asks every database fact again, selects the candidate again, gives the record the approval's research run, fingerprint, identification `identified` and Review state `approved`, journals it in `approval_restore_events` (`STARTED`, `RESTORED`) and compares the file once more before it commits. A file for which anything differs stays as it was. Result: `restored`, `left_out` (`reason`, `reason_text`; also `file_changed_since_preview`, `changed_since_preview`, `database_busy`, `writer_unavailable`, `failed`, `cancelled` and `unclear`), `run_id`, `undo` (null when nothing was given back), `files_written` 0, `status` (`completed`; `partial`: some files were left out; `left_out`: none was given back). Errors: below. Another give-back, or an Undo, while it runs leaves out the rest as `changed_since_preview` |
| `review.rolled_back_approvals.undo` | `run_id`: under the same checks, each record gets back exactly the journaled values (`pipeline_updated_at` included) and its candidate is `applied` again (`UNDONE`), while nothing changed since the give-back: its whole row, its candidates, its file and every later intent. Otherwise it is `left` with the reason, unchanged: a fresh approval, a decision or an Apply is never lost. A second Undo reports `already_undone` |

**When an error comes.** What is given back keeps its run id:

- An error of one file (`failed`) leaves out that file; the next one is tried.
- A lost writer lease (`writer_unavailable`), a busy database (`database_busy`) or another database
  error (`failed`) ends the run: the rest is left out untried, with the same reason. The waits for a
  busy database share one bound of 60 s.
- Nothing given back when such an error ends the run: no result, the error itself (HTTP 503 with
  `Retry-After` for the writer lease, a non-zero exit code on the command line). There is nothing to
  undo.
- Something given back: the result, with its `run_id` and `undo`. So too when the journal could not
  be read after an error at a file's commit (`unclear`): Undo reverses it if it was given back.
- Ctrl+C on the command line leaves out the rest (`cancelled`), and the result still comes back. A
  process that is closed or killed returns nothing: the log names the run as it starts, and the
  journal `approval_restore_events` holds what it gave back.

Every unexpected error is in the log with its traceback.

**Anything newer wins.** A file is left out when the owner, or an agent, decided or did anything
about it after the approval, wherever that is kept:

- a Review decision of any kind (an approval, own values, a keep, a tag edit's approval), from the
  desktop, the browser, the HTTP API, MCP, the command line, Full Auto or a tranche;
- a standing decision (keep, hold, own values, a chosen candidate, a rejected release), or one that
  was revoked, closed or went stale, and a standing decision that governs the file now and says
  otherwise;
- research, a plugin's proposal, or another proposal selected;
- an Apply confirmed or cancelled again, in the desktop or the browser, and any write of its tags;
- a cover approved or chosen after the Apply, a planned batch's decision, a removal, a restore, a
  move or a rename.

A cover chosen between the approval and the Apply does not count: the Apply was confirmed with it.
Review's Skip is never stored, so there is nothing of it to check.

**Repairs Apply ran first.** Their bytes count only when the journals tie them to this exact Apply:
the approval was bound, at the confirmation, to the bytes from before the first repair and bound
again, after the last, to the write; and each repair was undone right after the batch ended.

A write undone on request with Undo (in Activity, Review or `review.undo`) is not a failed Apply:
it is left out with its reason, so its approval stays used. Nothing here writes a file.

Each approval given back was used by the write that was put back, and one approval authorizes
one file write (the database refuses a second Apply of the same decision). The desktop's Apply
records fresh authority for every Apply, so it writes the files as usual. An automation client,
like any client applying an approval an earlier Apply used, calls `review.approve` for each file
first, then `review.apply.preview` or `review.apply.bulk_preview`.

```powershell
uv run beatneat automation call review.rolled_back_approvals.preview --input '{}'
uv run beatneat automation call review.rolled_back_approvals.execute --input '{"confirmation_id": "<from the preview>"}'
```

## Undo an Apply that moved files after a Navidrome scan

Call `review.undo` or `review.bulk_undo` with the Apply's `operation_id`. The move check
applies when the old tags would change how Navidrome identifies a song. Restoring a genre
alone doesn't need a scan.

If Navidrome doesn't answer that check at the start, nothing changes. If the files return
to their old places and Navidrome stops answering, the new tags stay. Wait for Navidrome
to answer, then repeat the call with the same ID. It checks the return before restoring the
old tags.

Only set `navidrome_write_now` to `true` when the person confirms that this Undo may lose plays.
The dedicated HTTP routes take `navidrome_write_now=true` in the query string. The choice
applies to one call. Leave it out to keep the checks on.

## Undo everything a stopped Bulk Apply wrote

Since 0.8.65 a Bulk Apply that stops at one file keeps the files it already wrote, each with its
own Undo (`review.undo`). These two operations put all of them back in one go
(`application/stopped_batch_undo.py`); the desktop's **Undo everything this batch wrote…** on the
batch's row in Activity uses them.

The same two operations handle a row of separate Review writes. Pass the row's
`batch_undo_operation_id` from `history.activity` as `operation_id` to both calls. It identifies
the ordered group, including files the preview has to leave alone. Use the exact
`confirmation_id` returned by the preview. If the group changes or leaves Activity's recent
history, read Activity again. Each completed Undo is in its own file journal.

The preview and the result name the ordered Apply IDs in `group_members`. To go on with a
paused Undo, pass them to both operations. They find that same group even when its own Undos
and newer writes would push its oldest songs out of the Activity window. Any other list of
songs is refused. A run's Continue does this by itself.

A song written more than once in the group comes back through each of its writes, newest first.
`undone_count` counts writes and `undone_song_count` counts songs. If its newer write can't be
put back, the earlier one stays too and says so.

Since 0.9.9 they also put back a batch that moved songs and stopped before it updated the playlists
that name them (Artist names, or an older version's Apply). It is in `recovery.attention` with the
playlists' names, and its Activity row has the same `batch_undo_operation_id`. The Undo is refused
while a playlist's line already names a new place: correct the lines instead, and the entry closes.

A group has no Bulk Apply journal and its `settlement` is null. A missing song has
`refused_kind` equal to `song_missing`. An unreachable song has `song_unreachable`.

| Operation | Behavior |
|---|---|
| `review.stopped_batch_undo.preview` (read-only) | `operation_id`: the batch's. `files`: each file the batch wrote that is still written, newest first, with `member_position`, `member_operation_id`, `name`, `source` (where its Undo puts it back), `target` (where it is now), `refused_reason` and `refused_kind` when it cannot be put back as it stands (`changed`: it changed since the batch wrote it, read the way its own Undo will read it; `no_backup`: its backup is no longer kept; `backup_unreachable`: its recovery folder does not answer, so its backup could not be reached) and `repair_count` (the repairs Apply ran before the batch wrote its tags). `left_out`: a file whose write or Undo still needs recovery, with its `reason`. `put_back_count` (already put back, by the batch, by its own Undo or by an earlier run), `not_started_count`, `repair_count` in all and `repairs_note` (what stays unless the repairs are undone too), `offered`, `reason` (why nothing is offered: a batch fully written, whose own Undo applies; fully put back; that wrote nothing; that did not keep its files; whose every file left changed since, has no backup to go back to or whose backup could not be reached; or whose Undo is running), `no_backup_count`, `backup_unreachable_count` and `confirmation_id` (null when the batch offers nothing). |
| `review.stopped_batch_undo.execute` | `operation_id`, the preview's `confirmation_id` (128 hexadecimal digits for a batch, up to 314 for a Review group, binding the group and the files offered) and `with_repairs` (default false, as `review.undo`; true also undoes, after each file's tags, the repairs Apply ran before them). Each file the preview offered that is still written goes through its own Undo, newest first. A file the preview did not offer (it was waiting for recovery, or had changed) is never put back under that confirmation: it is listed in `not_offered`, or in `refused` when it still cannot be. Per file, never all or nothing: a file changed since, or without a backup, is `refused` with its reason and `kind` before anything is recorded for it, a file whose Undo fails part-way is `failed` with its reason (its own journal keeps the evidence), and the next file is tried. A file another Undo put back meanwhile is counted in `put_back_meanwhile_count`, never as changed or failed. A second run of the same batch is refused with the reason while one runs. Result: `undone`, `refused`, `failed`, `left_out`, `not_attempted` (after a Cancel), `not_offered`, `already_put_back_count`, `put_back_meanwhile_count`, `with_repairs`, `repairs_undone_count`, `repair_problems`, `cancelled`, the batch's new `settlement` ("0 written, 3 put back, 1 not started") and a plain `message`. |

Running it again puts back only what is left: a file put back has a committed Undo and is
skipped. When nothing is left it records nothing. The run is recorded on the batch's own journal
as `batch_undo`: first `running` (the batch is open again meanwhile, and the recovery list leaves
it out: it is being undone), then `finished`, `cancelled` or `interrupted` with the counts, the
`message` and each file left with its reason; Activity's row of the Bulk Apply shows them. The
batch is then counted again and closed once every file is settled. A run that stopped with the
program is marked `interrupted` at the next start, after each file's own Undo was recovered, or
by Reconcile inventory in Activity (`recovery.reconcile_inventory`) once its files are settled.
As an operation run it can pause or stop between files and continue with the same confirmation,
which keeps the files that preview offered.

```powershell
uv run beatneat automation call review.stopped_batch_undo.preview --input '{"operation_id": "<the batch>"}'
uv run beatneat automation call review.stopped_batch_undo.execute --input '{"operation_id": "<the batch>", "confirmation_id": "<from the preview>"}'
```

<a id="reviewer-decisions-0770"></a>
## Contribute to AcoustID

Enable [AcoustID contributions](../user-guide/providers-and-accounts.md#contribute-a-fingerprint-link)
and store your AcoustID user API key in the desktop first. Use the CLI's generic call with one approved track.

```powershell
beatneat automation call review.acoustid_contribution.preview '{"path":"M:/Music/Album/Track.mp3"}'
beatneat automation call review.acoustid_contribution.execute '{"path":"M:/Music/Album/Track.mp3","confirmation_id":"<id from preview>"}'
```

Read `destination` and `fields` in the preview before confirming. The preview saves a ten-minute
confirmation. The second call checks the file's SHA-256 and its current manual Review approval
against that confirmation. The same arguments go to the corresponding typed MCP tools and
`POST /v1/review/acoustid-contribution/preview` and `POST /v1/review/acoustid-contribution/execute`.

A `queued` result includes AcoustID's submission ID. A `rejected` result requires a new preview
before another attempt. An `unknown` result means AcoustID may already have received the link.
The journal blocks another attempt for that link.

## Durable reviewer decisions

A reviewer decision says what a person decided about a track, independently of one research run's
candidate ids and of the file's path (rules: [business
logic](../business-logic/reviewer-decisions.md#reviewer-decisions-0770)). It needs no approve-as-values fallbacks or skip
lists, no re-pointing of candidate ids by hand after re-research and no old-to-new path maps after
renames.

| Kind | Arguments besides `path` and `note` | Effect |
|---|---|---|
| `keep` | — | The current tags are right; the Review row is closed (*Kept as reviewed*); Full Auto `reviewer_kept` |
| `hold` | — | Never written automatically; Full Auto `reviewer_hold` |
| `values` | `values` (`title`, `artist`, `album`, `album_artist`, `date`, `genre`, `composer`, `track_number`, `track_total`, `disc_number`, `disc_total`), optional `locks` (`filename`, `title`, `artist`, `album`, `date`, `genre`, `composer`), optional `release_id` | The track's manual approval, as `review.approve_values` would record it |
| `candidate` | `release_id` (MusicBrainz release UUID), optional `recording_id`, optional `locks` (`filename`, `title`, `artist`, `album`, `date`, `genre`, `composer`, `producer`, `publisher`) | The track's manual approval of the current run's candidate of that release, whatever the Review state; refused when complete research does not offer the release |
| `reject` | `release_id` | No Review row proposes it, nothing approves it automatically; a pending approval of it is withdrawn (`review_effect` `approval_withdrawn`) |
| `cover` | `cover`: `{image_url, sha256}` (optionally `provider_key`, `image_id`, `perceptual_hash`), `{image_path}` (bound by its SHA-256 now) or `{keep_current: true}` | Full Auto's artwork choice when the batch names none |

`path` is the track's current path or any path it had (the inventory's path history follows every
rename and move; `library.paths.resolve` maps paths in bulk). `note` (1-500 characters) says why.
Recording a `keep`, `hold`, `values` or `candidate` decision supersedes the track's previous one of
these four; a `cover` supersedes the previous cover; a `candidate` supersedes a rejection of its own
release.

`POST /v1/review/decisions/record` with
`{"path": "D:/Music/Artist - Title.mp3", "kind": "candidate", "release_id": "87654321-4321-4321-8321-cba987654321", "note": "The 1974 single is the first release."}`

`review_decisions_record({"path": "D:/Music/Artist - Theme.mp3", "kind": "keep", "note": "The soundtrack original is right."})`

```sh
beatneat automation call review.keep --input '{"path": "D:/Music/a.mp3", "note": "Tags are right."}'
beatneat automation call review.decisions.list --input '{"statuses": ["stale"]}'
beatneat automation call library.paths.resolve --input '{"paths": ["D:/Music/old name.mp3"]}'
```

The result: `recorded`, `decision` (below), `path` (current), `requested_path`, `path_followed`,
`review_effect` (`review_closed` for a keep, `approval_withdrawn` for a reject, else null) and, for
`candidate` and `values`, `materialized` (the reconcile item below: `approved`, `already_approved`,
`pending`, `not_approved` with its message, ...). `media_changed` is false.

**A decision document** (`review.decisions.list` items and `decision`): `id`, `kind`, `status`
(`active`, `stale`, `superseded`, `revoked`), `inventory_record_id`, `path` (current),
`former_paths`, `decided_path`, `note`, `decided_at`, `release_id`, `recording_id`,
`supersedes_id`, the kind's `locks`, `values`, `cover` or `kept` (the kept title, artist, album,
album artist and date), `stale_reason`, `stale_message`, `events` (each `event`, `reason`,
`message`, `details`, `occurred_at`) and, for an active decision, `fit` (`fits`, `pending`,
`written`, `stale`), `fit_reason`, `fit_message`, `current_candidate_id`, `approved_now`.
`review.decisions.list` takes `paths`, `kinds`, `statuses`, `limit` (1-1000, 100) and `offset`, and
reports `total` and `unknown_paths`.

**Events.** `approved` (a `candidate` or `values` decision became the track's manual Review
approval: `review_decision_id`, `candidate_id`, `identification_run_id`, the approved `values`),
`closed` (a keep closed the Review row, or research's new proposals were closed: reason `kept` or
`written`), `stale` (reasons `audio_changed`, `tags_changed`, `release_not_in_evidence`,
`written_values_changed`), `superseded` (reasons `replaced`, `review_decision`, `chosen`,
`rejected`, `approved_in_review`, `moved`) and `revoked`. A stale decision can only be revoked or
superseded; a superseded or revoked one takes no more events (the database refuses it too).

**`review.decisions.reconcile`** (`paths`, or every track with an open decision up to `limit`,
1-1000, 500): per track `action` `approved` (with `approval`, the `review.approve` /
`review.approve_values` result), `already_approved`, `pending`, `written`, `kept`, `held`,
`recorded_stale`, `stale`, `not_approved` (with the refusal) or `none`; `actions` counts them.
Full Auto runs the same step for each track before its route.

**`review.decisions.revoke`** (`decision_id`, `reason`): an active or stale decision becomes
`revoked`; the Review row and any approval it made stay as they are (`review.reject` withdraws an
approval).

**`library.paths.resolve`** (`paths`, 1-1000): per path `requested`, `found`, and when found
`path` (current), `inventory_record_id`, `followed` (true for a former path) and `status`;
`followed_count`, `unknown_count`.

**Review.** `review.queue.list` items add `reviewer_decision` (`decision_id`, `kind`, `status`,
`rejected_release_ids`, `cover_decision_id`; null when no decision governs the track) and
`undecided_only` leaves out tracks an active keep, hold, values or candidate decision governs (a
stale one is listed); a row never proposes a candidate of a rejected release.
`review.candidates.list` items add `reviewer_rejected`. `review.approve_all` (and the desktop's
Approve All) leave decided tracks out. A manual approval, values approval or keep-unresolved that
disagrees with an active decision supersedes it (`review_decision`); `review.approve` of a rejected
release supersedes the rejection (`approved_in_review`).

**Full Auto.** Before its route each track's decision is reconciled (setting
`reviewer_decisions_in_full_auto`, on):

- `reviewer_kept`, `reviewer_hold`, `reviewer_decision_written` and `reviewer_decision_pending`
  write nothing and need no attention (a pending one does with
  `reviewer_decision_pending_attention`);
- a stale decision is never written again: the track takes the ordinary route by default and the
  item's `reviewer_decision` adds `stale_route` (`ordinary`, `ordinary_attention`), `stale_reason`
  and `message` (`reviewer_decision_stale_not_held_count`), while setting
  `reviewer_decision_stale_route` `hold` makes it `reviewer_decision_stale`, which writes nothing
  and requires attention (`recovery_classification` `reason` `reviewer_decision_stale`,
  `stale_reason`, `decision_id`);
- a fitting `candidate` or `values` decision becomes the manual approval and is written as it
  stands.

An automatic approval of a rejected release is `manual_release_review` with `reason`
`reviewer_rejected_release` (never settled as verified). Items add `reviewer_decision`
(`decision_id`, `kind`, `action`); the result adds `reviewer_kept_count`, `reviewer_hold_count`,
`reviewer_decision_written_count`, `reviewer_decision_pending_count`,
`reviewer_decision_stale_count`, `reviewer_decision_approved_count` and
`reviewer_rejected_release_count`.

**Cover decisions.** The preview takes a track's active cover decision as its `artwork_choices`
entry when the request names none (setting `reviewer_decision_covers_in_full_auto`, on); the
confirmation binds it, `artwork_choices_from_decisions` lists them and
`artwork_choice_decision_errors` the ones that could not be used (an image file changed or gone, a
stale decision).

**Research.** When research runs again for a kept track, or for one whose decision is written and
still in the file, its new proposals are closed instead of returning the track to Review, and
research is not repeated while the file is unchanged (setting `reviewer_decisions_close_research`,
on).

**Desktop.** Review's Evidence inspector shows the selected tracks' open decisions (a
stale one with its reason) and records single-track decisions through `review.decisions.record`
(**Reviewer decision > Record Decision**, also under **More**). Review's **Decisions** section
lists them through `review.decisions.list` (stale first), with **Revoke…**
(`review.decisions.revoke`), **Reconcile…** (`review.decisions.reconcile`) and **Open track**.
The desktop calls the same service in-process or through its verified local writer.
See the [user guide](../user-guide/review-and-apply.md#reviewer-decisions).

### Standing decisions for several tracks

Send a read-only `review.decisions.batch.preview` with a decision `kind` and an ordered list
of `tracks`. Each track takes its current path, inventory ID and proposal candidate ID. An
expected `approval_id` can be given as an ID or explicit null. `candidate_sha256` can bind
the exact candidate values already shown by a client.

If you already know the note and cover choice, send them with Preview. Otherwise send them in a
second Preview with the original `selection_id`. File cover choices include the SHA-256 of the
reviewed bytes. Preview returns the exact `selection_id` and seals the supplied details as
`scope_id`. Call `review.decisions.batch.record` with both IDs and the same kind, tracks,
note and cover. If a row or decision detail changed, get a fresh preview. A later failure rolls
back the whole batch. Media writes still require their own preview and confirmation.

Use the typed HTTP routes under `/v1/review/decisions/batch/`, the MCP
`review_decisions_batch_preview` and `review_decisions_batch_record` tools, or
`beatneat automation call` with either operation name and its JSON arguments.

## Covers saved with approvals

A cover chosen with an approval in the desktop's Review is saved with it. The desktop, browser,
HTTP API, MCP and `automation call` use the same cover rules for Apply. A confirmed
`review.apply.execute` or `review.apply.bulk_execute` can embed an eligible cover after the tags.
Its preview lists those covers (`saved_covers`: each
`path`, `name`, `decision_id`, `picture_sha256`, `width` and `height`), or say why none is
written now (`saved_covers_note`). The preview's `confirmation_id` covers that list. The execute
writes exactly those covers: name them as `saved_cover_decisions`, or leave it out to write the
listed ones. A cover saved after the preview stays owed, and when the listed covers changed
since, the execute is refused: preview again. `withdraw_saved_cover_decisions` (Keep this cover
at the click) withdraws listed covers with the Apply: each must be one the preview listed, and
none may also be in `saved_cover_decisions`. A withdrawn cover is never owed, and a failed Apply
leaves it as it was. Each cover still follows the Cover field write policy: with `never_change`,
or `fill_if_empty` on a file that has a cover, it stays owed with that reason.

The execute result's `saved_covers` says what happened: `status` (`written`, `nothing_owed`,
`not_confirmed`, `embedding_off`, `no_backup_folder`, `not_written` or `failed`), `embedded`
(each `path` and `operation_id`), `failed` (each `path` and `reason`) and a plain `message`. Each
cover has its own verified write and, with a retained backup, its own Undo.
`review.undo` of the Apply (and of a
batch Apply) first undoes the cover it embedded, then the tags (`saved_covers_undone`); when that
cover changed since, the Undo is refused, naming the file (up to three, and how many more), and
nothing changes. An Undo stopped after a cover's own Undo finishes when it is asked again. Once
the Apply is undone the cover is no longer owed: it stays saved for the song, but nothing writes
it. It is used only if a new approval chooses it; the result's `saved_covers_note` says so.

A client that doesn't hold writing saves the chosen cover through the server. It keeps the
picture in the reviewed-cover store beside the database, then sends what the reviewer saw with
the picture's `sha256`: as `review.approve`'s `cover`, or with `review.saved_covers.save` when
the picture arrives after the approval (saved only while that approval stands and didn't keep
the current cover). For a proposal already applied, only the picture the approval recorded as
pending is saved (`review.approve`'s `pending_cover_url`, the chosen image's URL), and it stays
owed for `review.saved_covers.execute`. A picture the store doesn't have is refused.
`review.approve`'s `keep_current_cover` withdraws a cover an earlier approval saved.

`review.approve_as_is` confirms tracks whose proposal changes nothing as they are (`selections`:
each `path` and `candidate_id`); they leave Review as Up to date and nothing is written. Several
run one at a time as a run with Pause, Continue and Cancel; a track whose proposal changes
something by then, or whose file changed since its scan, is left out (`left_out`, each `path`
and `reason`). Continue runs only the tracks not done yet, so each is listed once. HTTP: `POST /v1/review/approve-as-is`; MCP: `review_approve_as_is`.

A cover the Apply could not write stays owed. That happens when embedding was off, no backup
folder was chosen, the desktop closed first, or the file changed or is gone since its Apply.
`review.saved_covers.preview` lists the owed covers, each with the `problem` that keeps it from
being written now, and returns `backup_retained` and a `confirmation_id`.
`review.saved_covers.execute` writes the
covers that preview offered, and is refused when the owed covers changed since. The desktop's
Activity offers the same as **Write them now…**. That fresh confirmation can add a backup
to any listed cover. It preserves every earlier promise to keep a backup. Covers left by a
stopped batch always wait for this click, even after a restart.

Once writes are accepted after its recovery
check, the server runs `review.saved_covers.catch_up`, which writes only the owed covers an
Apply's confirmation listed (held back or failed at that Apply), and only into the file exactly
as that Apply left it (its size and SHA-256), stopping between files; every other owed cover
waits for the execute. HTTP: `POST /v1/review/saved-covers/preview`,
`/execute` and `/catch-up`; MCP: `review_saved_covers_preview`, `review_saved_covers_execute`
and `review_saved_covers_catch_up`.

## Duration fields

**Duration fields.** A material duration anomaly lowers recording confidence, so each
`review.queue.list` item says why. The fields are derived when the queue is read from the
proposal's first `duration_integrity` evidence and the current inventory; nothing new is stored.

| Field | Meaning |
|---|---|
| `duration_local_seconds` | The local length that was compared: the decoded (fingerprint) length when the header's disagrees with it by more than 15 % and 10 s, otherwise the header length. Older evidence that compared an unreliable header is corrected here. |
| `duration_expected_seconds` | The proposal's reference length from its duration evidence (`null` without one). |
| `duration_delta_percent` | `(local − expected) / expected × 100`, one decimal. |
| `duration_kind` | `extended` (longer beyond `max(12 s, 8 %)`), `medley` (longer, and the current title or the filename names the proposed title plus another title-like segment), `edit` (shorter), `truncated` (shorter by more than `max(30 s, 20 %)` with an audio-integrity damage finding), `header` (only the file header disagrees), or `null`. |
| `duration_header_seconds` | The header length when it was set aside, else `null`. |

The fields are `null` when the proposal has no duration evidence and the header is reliable. With a
kind, `reason` ends with, for example, *Duration anomaly (extended): local 377 s vs expected 259 s
(+46%).* or *Duration note (unreliable file header): the header claims 2693 s, the audio decodes to
478 s.* Full Auto uses the same local and expected lengths for its medley title guard: a title that
names the proposed title plus another segment on a materially longer file is kept
(`research_title_in_doubt`), even when the filename spells only the proposed title.

## Approving explicit values

**Approving explicit values (`review.approve_values`).** When research never offers the right
release — a song whose first album appearance is a hits album, a 1942 78 rpm single, a soundtrack
single — `review.approve_values` records the reviewer's own values instead of forcing a hold.
Arguments: `path` (a current inventory path), a required non-empty `evidence_note` (at most 500
characters: why these values are right), an optional `release_candidate_id` (below), and any of
`title`, `artist`, `album`, `album_artist`, `date` (`YYYY`, `YYYY-MM` or `YYYY-MM-DD`), `genre`,
`composer`, and `track_number`/`track_total`/`disc_number`/`disc_total`. At least one value is
required and a supplied value may not be empty.

A field that is not supplied keeps the current file value, exactly like a `review.approve` lock;
`lock_filename` keeps the current basename and `lock_title`, `lock_artist`, `lock_album`,
`lock_date`, `lock_genre` and `lock_composer` are accepted for parity but refused together with a
supplied value for the same field. An omitted `album_artist` follows the rule of every approval: a
kept album keeps its album artist, a changed album takes the written artist.

Track and disc numbers are written only with an album change and follow `album_change_track_numbers`
(the operation refuses them without an album change or when that setting is `keep`). Values are
recorded exactly: the featured-artist setting does not restyle a reviewer's artist credit.

The values become a durable `manual-values` candidate (selected, rank 1) of the track's current
identification run, with the evidence note as its `manual_values_note` evidence, and an approved
Review decision with `origin: "manual"`. The operation refuses unknown paths, a file whose size or
modified time changed since its last scan, a track with no identification run yet, and a track whose
research is still running. It never writes media: `review.apply.preview`/`execute`, Bulk Apply and
Full Auto write the approval through the unchanged transaction path, with backup, History and Undo.

Because the latest decision is a manual approval, Full Auto writes it as it stands, never
re-approves it and never replaces it with later research or an original-album recheck; the
queue-wide `review.original_albums.recheck` (and desktop **Recheck All Original Albums**) skips it,
since research cannot re-derive reviewer-supplied values. History shows the decision with provider
`manual-values` and the evidence note as its `reason`. The response returns `candidate_id`,
`decision_id`, `supplied_fields`, the effective `values` and `release_context`.

**Keeping the release context.** A manual-values candidate has no provider release or release-group
IDs of its own, so artwork discovery could not offer Cover Art Archive images for it.
`release_candidate_id` names a candidate of the same track and its current identification run (any
status, typically the researched candidate whose release is right but whose fields are not). The
manual candidate keeps that candidate's MusicBrainz release, release group and recording IDs and its
edition label; Apple collection and other non-MusicBrainz identifiers are never copied, and a
candidate without a MusicBrainz release or release group is refused, as is an unknown candidate or
one of another track or an earlier run. The supplied values still win for every written field (the
manual candidate's dates stay the approved date).

The response's `release_context` reports `candidate_id`, `provider`, `provider_release_id`,
`release_group_id`, `provider_recording_id` and `edition` (or `null`), and the candidate's
`query_summary` names the source candidate. Desktop: the **Approve Values** dialog offers "Keep the
release context of the selected candidate" (off by default) when the selected candidate has a
release.

`approve-values.json` (use the absolute inventory path):

```json
{
  "path": "D:\\Music\\Simple Minds - Don't You (Forget About Me).mp3",
  "album": "The Breakfast Club (Original Motion Picture Soundtrack)",
  "album_artist": "Various Artists",
  "date": "1985-02-19",
  "evidence_note": "First release: the 1985 soundtrack album (A&M SP-5045)."
}
```

```powershell
uv run beatneat automation call review.approve_values --input-file approve-values.json
```

HTTP: `POST /v1/review/approve-values` with the same fields (`ReviewApproveValuesRequest`).
MCP: `review_approve_values`. Desktop: **Review → Approve ▾ → Approve with my values…** (or `C`).

<a id="approve-values-without-research"></a>

**A track that was never identified.** Approved values are bound to the track's current
identification run, so `review.approve_values` would refuse a track without one (*Identify or
research this track first; approved values are bound to its current identification run.*). With the
setting `approve_values_without_research` (default on) it records a minimal manual identification
run first, in the same database transaction (status `completed`, disposition `manual_values`,
resolver `manual-values-v1`, no provider request, the scanned size and modified time), standing on
the track's fingerprint row or, for a track never fingerprinted, a source-bound `manual` anchor. The
result adds `identification_run_created` (`true`) and `identification_run_id`.

Every other check is unchanged (evidence note, values, a changed file is refused,
`release_candidate_id` needs a researched candidate). Library processing then neither fingerprints
nor researches the unchanged approved track, so Full Auto writes it; with the setting off the old
refusal returns.

## Clearing fields

**Clearing fields.** `review.approve_values`, `review.decisions.record` (values) and tranche values
rows take `clear`, 1-4 of `date`, `genre`, `track` and `disc` (never with a value or a lock of the
same field; `reviewer_values_clear` = `refuse` turns it off). The decision is recorded in the
append-only `review_decision_clears`; the manifest's `managed_values` carries `cleared`.

The write removes the frames (ID3 TDRC/TYER/TDAT, TCON, TRCK, TPOS and their MP4, Vorbis and ASF
fields; a cleared date removes the original-date frames of *Compilation frames on an album write*
(`album_write_original_frames`) too), journals the before-state and keeps its verified backup
whatever `backup_strategy` says, so `review.undo` restores them. `review.apply.preview` and the
receipts add `cleared`.

Renewing an approval carries its explicit removals. A new Keep or a selected date for the
same field replaces that removal. Check `managed_values.cleared` on each confirmation
manifest for the current instructions. Bulk `backup_retained` describes the batch policy.
Even when it is false, each file with a removal keeps its original and any subsequent saved
cover backup. For a mixed batch, use `review.undo` with the individual member operation ID.

## Artist credits, approvals and manifests

**Settings.** `settings.get`/`settings.update` expose `confirm_artwork_replacement`,
`apply_changes_immediately`, `featured_artist_policy`, and `featured_artist_join_style`.

- The artist policy accepts `primary_only` (the default) or `include_featured`; it controls whether
  a sourced featured performer is omitted from the proposed Artist.
- When included, the join style standardizes provider variants to `feat.` (default), `featuring`, or
  `ft.`.

**Featured artists on every interface.** The raw provider credit remains evidence.
`review.queue.list`, `review.candidates`, `review.dossier`, `review.approve`, and
`review.approve_all` project the current setting even for a candidate stored before the preference
was changed, so MCP, HTTP API, and CLI clients receive and approve the same Artist value as the
desktop.

**Full Auto's artist gate** follows the same setting:

- Under `primary_only`, a proposal that is the current credit's primary act without its
  `feat.`/`feat`/`ft.`/`featuring` guest is not a re-credit, so strong evidence keeps its tier and
  album/catalog routes write the artist instead of locking it. A U+2024 dot counts as the period,
  and the guest may be named only in an `Artist - Title` filename.
- With `include_featured` the gate is unchanged.
- A different act (`Dr. Hook & The Medicine Show` → `Dr. Hook`) is never safe.

The evidence routes and the refresh of an automatic approval use one gate.

**Apply without confirmation windows.** `apply_changes_immediately` defaults to false and suppresses
ordinary desktop Review Apply confirmation windows. Approved covers still require confirmation.
For an ordinary write, clicking the count-aware Apply control becomes
authorization for the exact approved selection. Neither preference weakens MCP, HTTP API, or CLI
preview/confirmation identifiers.

**Space for Undo.** For any selection size, check `kept_files`, `kept_bytes`, `temporary_bytes`
and `songs_fit`. If `raise_limits` is present, confirming accepts those limits for this run
only. Alternatively pass `use_history: true` at both preview and execution. Both settings
include approved covers. The count and size include the original and the tagged copy made
before each cover write. Omit `saved_cover_decisions` to write all listed covers.
The preview includes
`total`, `planned`, `refused`, `path_changes`, `folders`, `saved_covers`, `warnings` and the
number of `parts`. Check them before confirming. Supply the original ordered `selections` and
the returned confirmation IDs together. Repeat the same confirmed request after startup
recovery to continue an interrupted run. The result gives `written`, `total`, `cancelled`
and a single `operation_id` for `review.bulk_undo`. A cancelled run ends. Preview the remaining
approvals separately.

**One row or a selection.** Desktop **Apply** delegates one row to `review.apply.preview/execute`;
with two or more selected approvals the same button delegates to `review.apply.bulk_preview/bulk_execute`.
MCP, HTTP, and CLI expose those same durable plan identifiers directly, so the UI routing change
does not create a separate write implementation or safety boundary.

**The library boundary.** Apply resolves its library boundary from either an available saved scan
root or the exact available Windows library root persisted by enabled Plex setup. This allows a
temporarily narrow scan scope to coexist with current proposals elsewhere in the explicitly
configured Plex music library. Desktop, MCP, HTTP API, and CLI share the resolver; current inventory
alone never authorizes an arbitrary path.

**The recovery folder.** Apply previews and receipts retain the configured drive or network
spelling of the backup directory after making it absolute and normalizing its components. The
capacity check recognizes mapped and UNC spellings of the same recovery folder. Recovery and Undo
verify older backups at the addresses in their original journals.

**Retries.** An approved decision may retain multiple immutable pre-execution snapshots when an
earlier preview, preflight, or fully compensated Apply did not commit. Each retry is keyed by its
exact manifest ID. The database permits another attempt only after `ABORTED`, `ROLLED_BACK`, or
`RECOVERED_NOT_PROMOTED`, and still permits only one live or committed `file_apply` to consume a
decision.

This retry behavior is shared by desktop, CLI, HTTP API, and MCP. If an older client already
completed the filesystem write but stopped before inventory projection, repeating Execute returns
the verified durable receipt and resumes projection instead of attempting a second media write. A
fully committed exact replay is likewise idempotent.

**Changed inputs and recovery-required Applies.** Changed targets, backups, managed values,
candidates, or destinations require a newly refreshed approval and receive an actionable error on
every interface. Legacy `RECOVERY_REQUIRED` metadata operations may be re-evaluated on an explicit
Apply. The shared executor:

- returns to the original operative checkpoint;
- accepts Windows/SMB timestamp normalization only after size and SHA-256 still match;
- removes only a verified transaction-owned stage;
- retries only after recording `RECOVERED_NOT_PROMOTED`.

Ambiguous bytes remain blocked. Startup recovery also re-examines every recovery-required Apply (not
only on an explicit Apply) and commits one whose exact bytes prove the write ([writes a scanner
interrupted, and changed files](safety-model.md#writes-a-scanner-interrupted-and-changed-files)); every
recovery-required cover Apply too ([cover Applies](safety-model.md#artwork-roll-forward)).

**Renewed approvals.** Calling `review.approve` again for the same still-current approved candidate
records a new immutable decision (the response sets `renewed: true`). Desktop **Approve**,
**Apply**, and **Approve and apply now** support repeatable approval. Every desktop Apply records
fresh execution-time authority before it builds the exact preview. The exception is an approval just
made that is unused (no execution snapshot was bound to it), is the track's newest decision and has
exactly the same values: that approval is the authority.

An approval whose artist is a preferred spelling (`artist_name_preferred_spellings`), although your
own pick in Artist names is another one, is refused with the `write_refusal` reason
`artist_pick_reapproval`; a bulk preview lists it in `refused`. Call `review.approve` again.

CLI, HTTP API, and MCP callers:

1. renew first;
2. obtain a fresh Apply preview and confirmation ID;
3. then execute.

Renewal also materializes Album, Date, and Genre values that a legacy approval represented as
“preserve current,” keeping the decision and immutable manifest identical without weakening snapshot
validation. The old transaction and recovery evidence are never deleted or rewritten.

**Keep current on the last changed field.** When the final changed desktop field is set to **Keep
current**, the desktop immediately records the same explicit effective-value approval and durable
`no_changes` state only if its exact naming preview is unchanged. A remaining filename/path change
stays pending and requires approval. Automation clients produce the identical result by passing
current effective values and the exact previewed path to `review.approve`; no separate automation
operation or weaker confirmation boundary is introduced.

**Approve & Apply.** The desktop **Approve & Apply** orchestration locks the strongest artwork
already validated by an active discovery, cancels its remaining provider work, and revalidates the
exact selected paths and candidate IDs before continuing both operations. This is a desktop
interaction state rather than a new transaction contract: CLI callers compose `review.approve`,
`review.apply.preview`, and `review.apply.execute`; the HTTP API and MCP expose the same operations
and immutable confirmation identifiers.

Request-scoped automation clients decide when their own `artwork.discover` call has completed before
approving, so all four interfaces preserve the same artwork-before-approval ordering without a
hidden global queue. The combined desktop path persists approval in place instead of rebuilding the
complete Inventory and Review models before preflight. Its verified terminal projection remains
authoritative.

**Bundled artwork.** When artwork is bundled, metadata returns the Review UI after its exact
projection while same-album artwork work continues independently. The selected source commits first;
then up to four disjoint sibling files run concurrently with separate authorization, backup,
journal, projection, receipt, and failure isolation. If a compensated attempt retained the
deterministic verified backup, a retry reuses it only when the slot contains exactly that one file
and its size and SHA-256 match the reviewed source.

**Refusals and failure reasons.** Unexpected or mismatched recovery contents are refused. Staged ID3
and filesystem failures retain their bounded, actionable reason instead of collapsing into a generic
Apply error on every interface. Exact byte verification tolerates timestamp-only normalization by
Windows or SMB servers during projection and restart-safe Undo discovery.

**The codec guard.** All metadata and artwork execution surfaces share a codec guard in the staging
primitive. The source and staged result must contain a valid MPEG Layer III frame after any ID3v2
header. AAC/ADTS or another codec stored under an `.mp3` name fails closed before promotion with an
actionable error; MCP, HTTP, CLI, desktop, bulk, and Full Auto callers cannot bypass this check.

**Unmanaged metadata and invalid `LINK` objects.** Valid unmanaged metadata and artwork are retained
during staging. A malformed legacy tag can contain a synthetic Mutagen `LINK` recovery object whose
embedded frame identifier was never valid ID3 and cannot be serialized. Apply removes only that
invalid recovery object from the staged copy; source bytes stay untouched until promotion, and the
existing audio-payload digest plus managed-value verification still govern the transaction on
desktop, MCP, HTTP, and CLI.

**An occupied destination.** If a standardized Review Apply destination is already occupied, preview
keeps that existing file unchanged and returns an in-place metadata manifest instead of blocking
independent approved tag or artwork work.

- `skipped_occupied_destination` (or its bulk plural) names the withheld rename and `warning`
  explains the fallback.
- `filename_collision` (bulk: `filename_collisions`) says whether the occupying file is a
  byte-identical copy, the same audio with other tags or another recording, and execution reports
  the same with a warning ([reviewed covers at write time](artwork-and-covers.md#reviewed-covers-at-write-time)).

Desktop, CLI, HTTP API, and MCP rebuild the same collision-safe plan; execution still refuses any
destination that becomes occupied after preview.

**Companion files.** Apply and Bulk Apply return `companions` with the exact paths and content
identities of lyrics and images they will carry. Their backups count toward recovery capacity and
stay available for Undo. Folder images can follow the sole track in a known album folder, or
the entire album in one Bulk Apply preview when every track moves to one directory. The last
track carries the shared images after the earlier audio moves verify. For a partial move,
`copy_shared_album_images` defaults to on. With one destination for the same album, the preview
marks approved image creations with `copy: true`. The source images stay with the remaining audio.
`path_change_hold` (bulk `path_change_holds`) explains when tags will be written at the current path
after an image collision or another companion refusal. Undo reports the copied paths sent to
recovery in `recovered_companion_copy_paths`.
Changes to a confirmed companion or an occupied companion destination require a fresh preview.

**An album's other files.** With `move_folder_rest` on, scans, logs and playlists follow the album's
last song, and the empty old folder goes.

- `moving_along` lists each folder with `folder`, `target`, `count`, `bytes`, all `names` and a `message`;
  a `count` of 0 means that only the empty folder goes.
- `staying_files` names what stays, with a `reason`. `can_go` marks a folder that doesn't look like one
  album's own.
- The result's `moved_along` says how many files `moved` and which `stayed`.

`library.rename.preview` and `.execute` take `move_folder_rest` for one Rename. Give both the same value:

- omitted: as the setting says. The files of a doubtful folder stay.
- `true`: the files of doubtful folders go too. The preview names each such folder in its `message` and
  marks it with `doubtful`. Show that list to the person: only this preview's `confirmation_id` moves them.
- `"own"`: only from folders that are clearly one album's own, also when the setting is off.
- `false`: all these files stay.

**Omitted provider facts.** Approval and manifest construction preserve current Album, Date, and
Genre values whenever a provider proposal omits those optional facts. A missing provider field is
never translated into a tag-deletion instruction by the desktop, CLI, HTTP API, or MCP transport.
Inventory and Review responses also expose the inspected current Composer, Producer, Publisher, and
`metadata_inspection_version`.

**Credits and legacy sentinels.** All transports use those persisted values when deciding whether a
researched credit is an actual proposal; an equal current/proposed value is a no-op, while an older
incomplete inventory snapshot is identified for rescan rather than advertised as Ready. Legacy
track/disc sentinels such as `0`, oversized values, and impossible totals are normalized as unknown
before the shared Apply or Rename manifest is built. This compatibility rule is identical for
desktop, CLI, HTTP API, and MCP calls; strict caller-supplied manifest validation remains unchanged.

## Approve All and album rechecks

The desktop's live Pause, Rewind, Continue and Cancel controls are declared as
`library.full_auto.operator_controls` under `desktop_only_interactions`: remote clients own their
request lifetime and queue. The exact per-item undo operations above remain available through CLI,
HTTP, and MCP.

`review.approve_all.preview` captures the eligible set and returns a confirmation ID, the
count and a ten-minute lifetime. `review.approve_all.confirmed` records unchanged members of
that exact set in groups of up to 500 and returns the approved count and changed tracks.
Each transaction checks the writer and the proposals again. Stopping between groups keeps
the approvals already recorded and reports how many. Preview again for the rest. A restart
expires the preview. The writer retains up to four previews. Both operations are available
through HTTP, MCP and the shared CLI.

The artist is recorded as Review shows it (`proposed_artist`): your own pick, then a preferred
spelling. `respelled_artist` and `respelled_artist_count` of the preview name one such artist and
its tracks. When the spelling changes between showing and approving, the track isn't approved:
`left_out` lists its `path`, the `reason` `artist_pick_reapproval` and a `message`.

For a single Apply, Bulk Apply or saved covers, use the preview's `confirmation_id` exactly
as returned. It binds the scope and `backup_retained` choice. A change to the backup setting
after the preview leaves that choice in force, including for delayed pictures. With database
history only, a verified temporary backup is released after projection. Required backups,
including the originals for an album Apply and both copies for each approved cover, stay
available for Undo. In a mixed batch, `kept_sources` identifies songs that require originals
even when `backup_retained` is false. Undo rebuilds the other songs from verified history.

A desktop using the automation server as writer submits Review Apply and Undo with a request
ID. The server saves the ID before dispatch. After a lost reply or HTTP 5xx the desktop checks
the same ID. Reconnecting follows the original run. A different request for an Apply that
already has a receipt reports that the confirmation was used. A running Apply appears on
Home when another desktop opens. Bulk Apply can stop between files. Activity offers Undo
for the writes with retained backups. A shared playlist edit requires the batch to be put
back together.

`review.approve_all` records eligible metadata-changing decisions and returns
`media_changed: false`. Proposals from unrecognized sources stay in Review for individual
approval and count toward `skipped_unrecognized_providers`. `left_out` lists tracks whose artist
changed since the queue was read, as above. Full Auto also holds these
proposals with reason `unrecognized_proposal_provider`.

## Field write policies

The `field_policy_<field>` settings (title, artist, album, date, genre, composer, producer,
publisher) keep fields at the file's values: Propose changes (default), Fill only if empty, Strong
evidence only, Never change. See [Field write policies](../business-logic/field-write-policies.md).

- `review.queue.list` items carry `field_policy_kept` (the kept fields, shown with the file's
  values) and `field_policy_hold` (plain words, or null).
- Every approval keeps those fields (`review.approve`, `review.approve_all`, bulk approvals,
  reviewer decisions, Full Auto). `field_policy_reviewer_values` = `exempt` (default) leaves a value
  you type alone.
- A proposal that moves a track to another album whose date a policy keeps is held:
  `review.approve_all` skips it (`skipped_field_policy_holds`), `review.approve` refuses it until
  the album is kept (`lock_album`), and Full Auto holds it (`manual_release_review`, reason
  `field_policy_hold`, `field_policy`).
- `review.apply.preview` returns `writable: false` and `write_refusal` with reason
  `field_policy`, its `message` and `field_policy` (each kept field: `field`, `policy`,
  `current`, `proposed`, `text`) when the exact manifest would change a kept field;
  `review.apply.execute` refuses it (`write_refused`). `review.apply.bulk_preview` lists such a
  file under `refused`. Full Auto's planned write is refused the same way.
- The automatic rewrites (`library.genres.repair`, `library.artist_names.unify`,
  `library.credits.repair`, `library.release_ids.repair` and the other batch writers) leave out a
  file whose write breaks Never change or Fill only if empty (`failed_files` reason
  `field_policy`).

`review.original_albums.recheck` pages across the complete current proposed/approved Review queue
and runs the same bounded Deep Research service for each track. Collection-only results remain
unresolved; media is never changed. Use it from the CLI with
`beatneat automation call review.original_albums.recheck --input '{}'`, the authenticated HTTP
endpoint `POST /v1/review/original-albums/recheck`, or MCP tool `review_recheck_original_albums`.

For one or more exact **Album Recheck Needed** rows, use `library.deep_research` with their current
inventory paths instead of rechecking the complete queue. The HTTP equivalent is
`POST /v1/library/deep-research`, and MCP exposes `library_deep_research`. A refreshed proposal must
be reviewed and approved separately; no recheck operation authorizes or writes media.

## Filename-only renames

### Rename the whole library

Use a separate preview when you want every saved Library folder. The pattern comes
from Settings. No call accepts a selection, a replacement path or a new pattern.

1. Start `library.rename.batch.preview` with `{}`. Follow the run with `operations.runs.get`.
   Check the finished result's `songs` and `albums` counts for `move`, `unchanged`,
   `held` and `unavailable`. Review `playlist_count` and compare `recovery` with
   `copy_recovery`. The forecast reserves no space. `read_bytes` is the size of
   one read of every moving song. Preview skips full song reads. `estimate_seconds`
   is null until a recent run with the box off has measured a rate for the same
   saved folders. Continuing a stopped preview starts a fresh inventory.
2. Read `library.rename.batch.items` with the result's `preview_id`. The first page
   starts at `offset` 0. Increase the offset by the number of returned `items` until
   you reach `total`. The default `limit` is 100 and the maximum is 500. Use `kind`
   to see `all` songs, one of the four song groups, `playlists` or `warnings`.
   Group rows by `album_key` within a preview. Different folders can have albums
   with the same label. Filters change only the display. A playlist that names
   songs of several albums shows each album's own lines on the `playlists` page.
   Each album changes only those lines when it moves, and its Undo puts back only
   those lines, whatever else changed in the playlist since. A playlist that has
   none of them any more stays as it is
   (`playlists_left`) and the album goes back. Each album backs up the
   whole playlist; the recovery forecast counts that. An album that more than 64
   playlists name is held.
   Read `copy_reason` for each album that needs
   copies even with the box off. Examples include tracked lyric exports,
   a change only to the case of a folder name and moves with over 1,024 files.
   The separate limit of 256 songs per album still applies.
3. Show the plan and ask whether to keep a copy of every moving song. With the box off,
   use the result's `confirmation_id` and `keep_copies` false. This keeps copies where
   the preview requires them. With the box on, pass `copy_confirmation_id` as
   `confirmation_id` and set `keep_copies` to true. A null ID rules out that choice.
   The first accepted `library.rename.batch.execute` consumes both choices.
4. Follow the execution run. Use `operations.runs.pause`, `operations.runs.resume` or
   `operations.runs.cancel`. Cancel leaves completed albums in place. An acknowledged
   cancellation survives a restart and closes the run to Continue. Continue
   reconciles each recorded transaction before starting unfinished albums. Check
   `progress.position` for completed song bytes and `progress.eta_seconds` for
   time left once the first albums give a measured rate. Read the pages
   again for each album's `operation_id` and any reason it could not finish. The
   preview status stays fixed. Check `library.rename.undo.preview` before
   calling `library.rename.undo` for that album. Without a copy, Undo requires the
   unchanged file at its new path.

For example, use the terminal with the IDs from your own preview. Wait for the preview
to finish and check **all** relevant pages before the last command. This example
assumes the person asked to keep copies of all moving songs.

```powershell
uv run beatneat automation call library.rename.batch.preview
uv run beatneat automation call library.rename.batch.items --input '{"preview_id":"<preview id>","kind":"move","limit":100}'
uv run beatneat automation call library.rename.batch.execute --input '{"confirmation_id":"<copy confirmation id>","keep_copies":true}'
```

The authenticated HTTP routes use POST under `/v1/library/rename/batch/` with
`preview`, `items` and `execute`. MCP offers `library_rename_batch_preview`,
`library_rename_batch_items` and `library_rename_batch_execute`. An AI app allowed
only to look and prepare can preview and page. Only an app allowed to apply
changes can start the moves. Unused confirmations expire after
`operation_run_retention_days`. A later preview clears expired unclaimed pages.

### Rename selected songs

`library.rename.preview` applies the currently saved Track naming convention to 1-256 exact
inventory paths and returns every safe source/target pair plus a `preview_id`. Its `unchanged_count`
reports tracks that need no rename; `skipped_count` and `skipped` report occupied or ambiguous
destinations withheld from the plan. Safe tracks remain actionable even when another selected track
is skipped.

The `companion_changes` array lists the exact source and target of each accompanying lyrics or
image file. A single track can carry unambiguous same-stem files. Shared folder images move when
the same preview moves every audio file in a single-album folder to one new folder. A partial move
to one folder for the same album can list copies as `copy: true` in `companion_changes`. A
conflicting companion destination blocks the affected rename or folder move. Undo reports the
copied paths sent to recovery in `recovered_companion_copy_paths`.

If the last songs go to a folder holding a byte-for-byte copy, Rename, Apply and Bulk Apply
can leave both pictures in place. Each folder must have exactly one image for that role.
The confirmation binds both identities. Check `folder_image_notes` for the retained picture.

When `renamed_count` is zero there is nothing to execute. `library.rename.execute` rebuilds the
plan, rejects stale confirmation, creates verified backups, and changes paths without changing MP3
bytes, ID3 tags, fingerprints, identification evidence, or integrity results. `library.rename.undo`
accepts the committed Apply `operation_id` and restores every original path after revalidation. All
events appear in `history.list` under `filename_transactions`. This is independent of Review
approval because it does not apply metadata proposals.

The desktop Apply control prefers selected proposal rows and uses selected Library rows only when no
proposal row is selected. For selected songs, each automation transport requires the exact
`paths` array at preview and execution. Flat naming templates produce a filename in the
source file's current directory.

Folder-bearing templates produce a path relative to the saved library root. This placement rule is
shared by Review Apply, filename-only Rename, bulk Apply, CLI, HTTP API, and MCP; no transport can
reinterpret it. In standardized mode every Apply recalculates that target from the newly approved
metadata, so a Title or Artist change automatically carries its matching filename change in the same
exact manifest.

Desktop Rename shows a confirmation whenever the preview includes companion files. Other renames
honor **Apply Changes Immediately**. Full Auto can carry exact companion moves in its own
confirmed preview. When there is nothing to execute, the desktop shows the reason and automation
returns the same `unchanged_count` and `skipped` evidence.

## Local playlist problems

A preview that moves or renames a file lists what the playlist search could not check in
`playlist_problems`. Each entry has a `path`, a `reason` and a `kind`:

- `playlist`: a playlist that names the file but cannot be read or changed.
- `other`: the line that stands for problems past the list's limit.
- `folder`: a library folder the search could not look in (it no longer exists, or it could not
  be listed).

Only `playlist` and `other` ask for **Leave these playlists unchanged**. The preview's
`playlist_exception_confirmation_id` binds those entries, and the execute needs it back.

A `folder` entry asks for nothing:

- When every entry is a folder, `playlist_exception_confirmation_id` is null and the execute
  runs without it. An id an older client still sends is accepted.
- The Apply updates every playlist the search found.
- Full Auto, duplicate removal, format replacement, Rename and both Review Apply routes follow
  the same rule. Review in a browser applies such a selection and says how many folders were
  not searched.

Two cases differ:

- A saved library folder inside another saved folder that includes subfolders is not listed:
  that folder's search goes through the place.
- A saved library folder that no longer exists, with no saved folder above it, says so: "This
  saved library folder no longer exists. Remove it from the folders list on the Library page; no
  files are touched." When its drive or share does not answer, it says the drive or share isn't
  answering instead.

An Apply that repairs a file first searches again on the repaired bytes:

- A `playlist` or `other` problem must be one the confirmation showed. Otherwise nothing is
  written and the message asks for a new preview.
- A `folder` problem that appears or disappears in between never stops the write. The result's
  `playlist_folder_note` says which folders, in plain words.
- A confirmed playlist edit inside a folder that can no longer be searched is left out, and the
  rest is written. `playlist_folder_note` names the playlist. Any other difference from the
  confirmed write still stops it.

The reasons a `folder` entry gives:

- The folder doesn't exist any more (it was moved or deleted while the search ran).
- The drive or share that holds it isn't answering.
- The search through every folder (without the playlist index) stopped there at its limit of
  2,000,000 folder entries, so playlists in the folders it didn't reach weren't checked. The
  search with the index has no such total limit.
- Another error kept it from being listed.

## Check for new playlists

With **Use the playlist index** on, the setting `playlist_index_check_mode` chooses when every
library folder is checked for new and changed playlists:

- `background` (the default): once start-up has settled, after each completed scan, and every 6
  hours while nothing else runs.
- `each_apply`: every Apply checks every folder first, as before 0.8.64.
- `app_open`: once after start-up.
- `manual`: after completed scans, and when asked (`library.playlists.check.start`).

In every choice except `each_apply`, an Apply checks only the moving songs' own folders: each
song's folder and every folder above it, up to its library folder. It uses the last whole check
for the rest of the library. When that check is older than 24 hours, or there has been none,
the Apply checks every folder first.

The desktop and the automation server both follow the setting. They share one record per
database, and only one of them checks the whole library at a time. A check:

- reads as many folders at once as **Network share: files read at once** allows;
- steps aside while an Apply or another operation runs, and starts again later;
- keeps what it checked when paused.

The operations:

| Operation | What it does |
| --- | --- |
| `library.playlists.check.status` | When the playlists were last checked, the choice, the server's check and how many playlists wait to be caught up. |
| `library.playlists.check.start` | Check every folder at the next quiet moment (without the server's checks: now, before the call returns). |
| `library.playlists.check.pause` | Pause the running check and hold the scheduled ones. |
| `library.playlists.check.continue` | Go on from the pause. |
| `library.playlists.check.cancel` | End the running check; the next scheduled one is 6 hours later. |

Review's Apply previews (`review.apply.preview` and `review.apply.bulk_preview`) carry
`playlists_last_checked`, such as "Playlists last checked 2 h ago". It is null when playlists do
not follow changes, or with `each_apply`.

On the desktop, Review's progress line offers **Skip** while an Apply waits on a whole check that
has an earlier one to fall back on: "use the playlists known from 14:05". The Apply then checks
only the moving songs' folders, and its History line says so. The automation server has no Skip,
since it has no progress line: its Apply waits for the whole check to finish.

Which stamps a check trusts:

- The background checks (scheduled, after a scan, or `library.playlists.check.start`) take each
  folder's stamp from its parent folder's listing. On a network library of 25,000 folders that
  is about 4 s instead of 17-18 s.
- A parent's listing can lag a recent change. Such a change is found by a later whole check (at
  the latest the weekly listing of every folder), a folder changed in the last five minutes is
  checked again anyway, and moves are caught up as below.
- An Apply's checks never trust a listing: the moving songs' own folders, and a whole check an
  Apply waits on, ask each folder for its own stamp.

### Playlists to catch up

A playlist added or changed outside the moving songs' folders after the last whole check can still
name a moved song's old place. The next whole check finds it, and lists it as a playlist to catch
up.

- Each save of the playlist index asks History for the moves since it last asked, every page
  of them. Every entry the save adds to a playlist (a new playlist, or a new line) is compared
  with every move it keeps.
- A new playlist index, or one whose file was lost, looks up the moves of the last two weeks
  again. One of an older format starts again without the playlists it had listed.
- A move is kept until two whole checks that saw every folder have finished since (a weekly
  listing of every folder, or a check that asked each folder itself, with no folder it could not
  look in). So a playlist found late is still listed: one behind a listing that lagged, in a
  folder that couldn't be read for a while, or read by a paused check.
- A listed playlist keeps every old place it still names. One it no longer names leaves the list.
- `library.playlists.catch_up.leave`, and an Undo, keep those playlists off the list for the same
  moves. A later move of the same song lists them again, even when the playlist is unchanged.
- Entries a save couldn't compare with every page of History are compared at the next save, and
  only those the playlist still names.
- At most 50,000 moves are kept, the newest. After a larger move within two weeks, a playlist the
  index hadn't found yet that names one of the oldest old places isn't listed. Run
  `library.playlists.check.start` (**Check for new playlists now**) after a large move, so new
  playlists are found while their moves are kept.
- The record of moves is History's own list of moved files. No table was added to the library
  database.
- The list of playlists to catch up, and the kept moves, are beside the playlist index, in its
  own file.
- These edits are made later than the Apply, so they always need a preview and an apply.

| Operation | What it does |
| --- | --- |
| `library.playlists.catch_up.list` | The playlists to catch up, with the old places each still names. |
| `library.playlists.catch_up.preview` | Every entry that would change, with a `confirmation_id`. Optional `paths` limits it. |
| `library.playlists.catch_up.apply` | Changes the previewed playlists. Needs the preview's `confirmation_id`. |
| `library.playlists.catch_up.leave` | Takes the listed `paths` off the list without changing them. |
| `library.playlists.catch_up.undo` | Restores verified original bytes after a catch-up or a Kodi playlist repair. Needs that operation's `operation_id`. |

The apply reads each playlist again and refuses if any changed since the preview. Each playlist
changes only the entries of the old places it is listed for, in a preview of all of them too.
The whole preview shares one read limit (128 MiB) and one limit on playlists changed (64). Every
byte read counts against that limit, a failed read's too, even when a playlist grew since its
size was read.

For a local album picture, call `media_servers.kodi.album_covers.check` with the saved
`device` name. The result groups active Review cover choices by mapped album folder.
Use `operations.runs.submit` for progress and cancellation between folders. The result
gives the number checked (`count`), the folder count (`total`) and `cancelled`. Cancelling
while BeatNeat is still finding folders returns zero counts and an empty list. A check
uses the scanned tags while file size and modification time match. A changed song
needs a fresh scan. Only a preview produces a confirmation.

Show `reason` and the exact `target`. A new `folder.jpg` can sit beside a picture
Kodi ignores. The check lists the names left untouched in `ignored_names` for a
proposed write. Beside an ignored `FOLDER.JPG`, a free `cover.jpg` can be used.
An exact `thumb.jpg` requires the same comparison as any other replacement.

Call `media_servers.kodi.album_covers.preview` with that device and the selected track
`path`. Replacing a JPEG requires explicit `replace_existing: true`. Show the target,
sizes and both base64 PNG thumbnails before confirmation. The preview expires in 20
minutes. Send the exact `confirmation_id` once to `media_servers.kodi.album_covers.execute`.
Use the receipt's `operation_id` with `media_servers.kodi.album_covers.undo`.

To save a selection together, use the following operations under
`media_servers.kodi.album_covers`.

1. Call `group.preview` with one `device` and ordered track `paths`, one per distinct
   album folder. Show the complete selection and keep the returned `group_id`.
   Only new pictures qualify. Each child is reserved for this group.
2. After confirmation, send only the `confirmation_id` to `group.execute`. The
   result lists committed `operation_ids` in order. Only these IDs can be used
   to review a separate Kodi scan.
3. Call `group.undo.preview` with the saved `group_id`. Show the exact destinations
   in `items` and each reason in `skipped`. A changed picture stays in place.
   An empty matching set has no confirmation.
4. After reviewing that subset, send its new `confirmation_id` to `group.undo.execute`.
   The writer visits the pictures in reverse order and stops on a changed file.

Use operation runs for progress and Pause. Continue a stopped write with a fresh
confirmation of the remainder. After a lost reply, read Activity before taking
further action. A selection can be claimed once within 20 minutes. After the claim,
each saved or undone picture starts another 20 minutes for the next picture. After
a longer pause, review the remaining pictures again.

These operations use the shared CLI, typed MCP tools and HTTP POST routes under
`/v1/media-servers/kodi/album-covers/`. They work offline. A replacement interrupted after
retirement may leave the picture absent until startup recovery. Check Activity for the
album before trying again.

Kodi shows a **replacement** after a cache refresh. Use `media_servers.kodi.covers.preview`
and `media_servers.kodi.covers.refresh`. A **new picture** needs a folder scan.

1. Call `media_servers.kodi.album_covers.scan.preview` with the same `device` and
   `operation_ids` from the newly saved pictures. Show the returned `folders` and device.
2. After confirmation, pass that preview's `confirmation_id` to
   `media_servers.kodi.album_covers.scan`. Submit it as a run for progress, Pause,
   Continue and Cancel. The scan updates Kodi's library. Each picture keeps its own Undo.

The same operations are available through the CLI, typed MCP tools and HTTP POST under
`/v1/media-servers/kodi/album-covers/scan/preview` and `/v1/media-servers/kodi/album-covers/scan`.
After Undo, refresh the cached picture. Scan again in Kodi to show embedded art.

For an artist picture, call `artwork.artist_images.discover` with the track's
`path`. When `kodi_available` is true, pass the same path, a JPEG's `selection_id`
and `destination: "kodi"` to `artwork.artist_images.preview`. The target is
`artist.jpg`. Review the destination and pictures before sending the
`confirmation_id` to `artwork.artist_images.execute`. Undo uses the receipt's
`operation_id` with `artwork.artist_images.undo`.

**Interrupted folder files.** For a waiting drive, reconnect it and use
`history.file_recovery.retry` with the waiting operation's `operation_id`. A conflict
in a local album cover, artist picture or NFO file needs a person's choice instead.

1. Find the failed row in `history.activity` with `undo_operation` equal to
   `history.sidecar_settlement.preview`. Pass its `undo_operation_id` as `operation_id`
   to that preview. This records a comparison and changes no file.
2. Show the target, `current` and `earlier` states, the size and date of each file and
   exactly the returned `choices`. Show `picture` as a base64 PNG or `text` as plain
   text. Make `details` available to copy. An unverified earlier file allows only `keep`.
3. After confirmation, call `history.sidecar_settlement.execute` with the latest
   `confirmation_id` and the selected `choice` of `keep` or `restore`. Previews expire
   after 20 minutes. If the folder or evidence changes, start over.
4. A `kept` receipt closes the conflict without a file change. A `settled` receipt
   restores the earlier file or its proven absence. Use that receipt's `operation_id`
   with `history.sidecar_settlement.undo` to reverse the restore after confirmation.

For example, replace the placeholders with IDs returned for this conflict. Run the second
command only if the person chose to put the earlier file back.

```bash
beatneat automation call history.sidecar_settlement.preview --input '{"operation_id":"<receipt>"}'
beatneat automation call history.sidecar_settlement.execute --input '{"confirmation_id":"<preview>","choice":"restore"}'
```

The typed HTTP POST routes use `/v1/history/sidecar-settlement/` followed by `preview`,
`execute` or `undo`. The corresponding MCP tools are `history_sidecar_settlement_preview`,
`history_sidecar_settlement_execute` and `history_sidecar_settlement_undo`.

The Kodi saved-playlist check uses `media_servers.kodi.playlists.repair.preview` with the
saved `device` name. It reports the folder mapping, exact line replacements with a unique
current match in inventory path history, and entries that need attention. The matching
`media_servers.kodi.playlists.repair.execute` accepts that same device and the
`confirmation_id`. It rebuilds the plan under the writer lease and uses the same verified
playlist transaction and receipt. It does not update the library playlist catch-up index.
Through the CLI, run `beatneat automation call media_servers.kodi.playlists.repair.preview
--input '{"device":"Living room"}'` from the usual app profile.

A catch-up and its Undo hold the library's writer lease for their whole run: the window's or
server's own, or one a one-off `automation call` takes for the run and gives back. While another
process holds it, they change nothing and say another window or the automation server is
writing to the library. The Undo record is read again from disk before each change of it.
It keeps a verified copy of each playlist in `playlist-catch-up` under the recovery folder,
replaces it without overwriting, and records one History line. A playlist that cannot be read or
changed stays on the list and is named in `playlist_problems`.

They also keep the writer acquisition they started under: the lease's holder and the time that
claim began. They read the lease row again just before each file is moved aside or put in place
and before each write of the Undo record or `stages.json`:

- When another process took the lease over, the run stops before that file and says so. It
  touches nothing more (nothing is put back either) and leaves the Undo record for the program
  writing now.
- The rename itself can't be part of that check: a takeover in the moment between the check and
  the rename can still see that one rename happen.

The Undo record:

- History has the catch-up before any playlist changes. The Undo record in the recovery folder
  names each playlist before it is replaced (`replacing`) and again once it is, with the exact
  files of the replacement (the original, the new copy and the earlier copy, each by file, size,
  time and contents).
- Only a change the record confirms can be undone. A playlist it still names `replacing` (the
  catch-up stopped, or its record couldn't be saved, right after the change) offers no Undo, in
  Activity or here. Its line counts it as changed only when its file is the staged one (by ID,
  size and time); otherwise it says it couldn't be confirmed.
- One exception: a playlist still named `replacing` that is empty while both staged copies of
  its replacement are there (the catch-up stopped between moving it aside and putting the new
  one in place: a crash, a power loss or a takeover). Activity names it ("A.m3u8 is missing:
  the catch-up stopped while replacing it. Undo of this catch-up puts it, and the other
  playlists it changed, back.") and offers that Undo, which puts its earlier copy back, never
  over a file. Its line counts the playlists from the record even while History has only the
  catch-up's start (one still running in this process keeps "Catching up playlists"), and the
  next catch-up's message names it too.
- A catch-up that stops or is interrupted part-way can still be undone for every change it
  recorded.
- When a replacement fails, or the record can't be updated after it, the playlist is put back as
  it was from its staged copy and recorded `rolled_back`. A later Undo never makes it again.
- When the new playlist's file can't be confirmed after the rename (some shares give a renamed
  file another ID), the playlist is caught up and recorded as unconfirmed. Its Undo isn't
  available; the message says so and where its earlier copy is. Nothing is ever chosen by its
  bytes alone to be replaced.

Staged copies:

- Before any copy is staged beside a playlist, its name (new for each try) and its bytes are
  recorded beside the Undo record (`stages.json`). Its exact file (ID, size, time and contents)
  is added as soon as it is made.
- A catch-up or Undo checks leftover copies before and after the change. Cleanup checks the
  operation's random stage name against the playlist edit, then verifies the recorded size and
  SHA-256 in both the stage and the playlist. A file with the same bytes at that stage name
  can go even if its file ID changed. Different contents stay and the message names the file.
- An empty playlist keeps the stages it needs. The rule for staged copies gives no authority to
  replace a playlist or choose one for Undo.

Where the record is:

- The library database keeps where each catch-up's Undo record is (the
  `playlist-catch-up-receipts-v1` setting). Past 1,000, the oldest finished ones go: read, with
  nothing left to undo, or gone (no record while the folder that holds its catch-up's folder can
  be listed). One that can still be undone, or whose record can't be read just then, is kept.
- It never holds more than 2,000. Past that, those the recovery folder setting still finds go
  first, then the oldest. The records are read outside the database transaction.
- Activity and the Undo find the record the same way: where it was kept, then the recovery
  folder setting. Activity offers the Undo, and shows a catch-up as undone, from that record,
  not from History's wording. It keeps the Undo while only its last step is left, and offers
  none when the record is gone.

The Undo is the one History offers on the catch-up's line:

- It decides each playlist from the Undo record and the exact file there, never from its
  contents alone. A playlist still holding the catch-up's own file, its change confirmed, is put
  back: that very file is carried into the replacement and checked again just before it. One
  still as it was is left alone.
- An empty playlist is put back only while the record proves its replacement was under way: the
  catch-up's (or an Undo's) open step, and both staged copies of that replacement still there
  (the copy it was about to put in place and the earlier bytes). A finished replacement, or one
  a failure put back, used one of them. It gets its earlier copy back, never over a file that
  is there.
- Any other file there, saved after the catch-up even with the same contents, refuses the Undo.
  So does a playlist removed after it was put back (by an Undo, or after a failure), and a
  missing or changed copy. It changes nothing and names each playlist.
- It records each playlist's Undo before the change and again once done. An Undo that stops
  part-way, even when the program was closed, continues from there on the next try.
- It replaces each playlist with its copy without overwriting. A failure it handles part-way
  catches up again the playlists that try put back, the one that failed included, and records
  them `rolled_back`.
- It marks the Undo record as undone before it lets go of the copies. When the mark can't be
  saved, the playlists that try put back are caught up again and the Undo can be tried again.
- It records one History line, and the catch-up's line shows it was undone. A catch-up that
  stopped after recording a playlist's change offers the Undo too.
- When another program takes over writing during its last cleanup, a finished Undo still
  reports what it put back: the staged copies stay for the next catch-up, the list of playlists
  to catch up is left to the program writing now, and a History line the database refuses is
  skipped, never reported as an error.

## Arrange playlists

Take repeats out of a playlist, shuffle it, or spread each artist's songs evenly through it. This
works for ordinary Plex playlists and for playlist files.

1. **Find it:** `library.playlists.list` names every playlist (`plex:41`, `file:C:\Music\Drive.m3u8`)
   and says why one can't be changed.
2. **Look:** `library.playlists.read` gives its songs in order. A song that stands in the playlist
   twice has two entries, each with its own `entry` ID. The playlist changed between two pages when
   `digest` differs: read it again from `offset` 0. A playlist file must be in one of your music
   folders, or in the playlist folder of a Kodi; any other is `blocked` with the code `outside`.
3. **Preview:** `library.playlists.arrange.preview` with `remove_repeats`, `shuffle` or `spread`.
   Each playlist gets its own `confirmation_id`.
4. **Apply:** `library.playlists.arrange.execute` with the `confirmation_ids` you want.

```json
{
  "playlists": [{"playlist": "plex:41", "digest": "...", "pinned": ["1204"]}],
  "remove_repeats": true,
  "spread": true,
  "spread_by": "artist",
  "strength": 70
}
```

- **Pins** need the `digest` of their reading. A pinned entry keeps its number if the shorter
  playlist still has that number. Request `include_order` to see every new place. The `moved`
  count includes all remaining entries whose numbers change.
- **Excerpts** can have `start_time` and `stop_time` as decimal seconds in text. Different
  playback options give entries of the same file different `song` values.
- **Copies:** with `copy_name` the playlist stays as it is, and a new ordinary one is made. This is
  the way to arrange a smart playlist or one that a saved rule fills.
- **Shuffle** uses the returned `seed`. Give it again for the same shuffle. Spread can fall back
  to an earlier order when its short search around pins or guests runs out of time.
- **Unknown songs:** `unknown` counts the songs without the fact you spread by. They are not kept
  apart.
- **Paging** covers up to 100 playlists in one arrangement. Read up to 10,000 songs per
  page. Check the digest and total before joining the pages. A change requires a fresh read.
- For a PLS or XSPF with one local path per song, use `copy_name` to make a new M3U8.
  Unsupported files stay visible with the reason.
- For exports and copies, `missing` names files that could not be found locally.
  To include their paths, request a fresh preview with `keep_missing` set to true.
- **Each playlist has its own result.** One that fails or is stopped leaves the others as they are.
  `all_applied` is true only when every one was changed.
- **After a stop:** `library.playlists.arrange.changes` lists unfinished changes with their
  `choices`. Decide with `library.playlists.arrange.resolve`.
- **Undo:** `library.playlists.arrange.undo` with the `change_id`, as long as nobody changed the
  playlist since. If somebody did, arrange the playlist again as it is now.

### How a Plex playlist is changed

- **Up to 100 steps:** BeatNeat moves and removes single entries, and reads the playlist again after
  every 25.
- **More than that:** BeatNeat makes a copy in Plex and reads it back song by song. Then it empties
  the playlist, fills it in the new order and checks every page. It removes the copy only when the
  playlist holds every song.
- **A trial first:** the first time on a server and version of Plex, it empties and fills a small
  playlist of its own. If Plex can't do that or does it differently, your playlist is left alone.
  The next preview uses single steps. After an error of a server in trouble, the next change tries
  again.
- **A song that Plex takes into no other playlist:** it never leaves yours. BeatNeat names it and
  moves the songs one by one.
- **Changes by others:** BeatNeat reads the playlist right before its first command. If somebody
  changed it since the preview, nothing is written.
- **Don't add songs meanwhile:** a song that is added in Plex in the seconds of the emptying may be
  missing. The answer says so.
- **Undo of older changes:** emptying gives every entry a new number. Undo of older changes made in
  Plex playlists or Plex playlist repeats doesn't work for this playlist after that.

### When it stops in the middle

At every moment the playlist or BeatNeat's copy holds all songs. The message names the copy. Nothing
goes on by itself. Choose one with `library.playlists.arrange.resolve`:

| Choice | What it does |
|---|---|
| `continue` | Brings the playlist into the new order. Refused when somebody else changed it since. |
| `put_back` | Brings the old order back. Songs that were added since stand at its end. |
| `keep` | Leaves everything as it is, also the copy. Works without Plex. |

**When Plex did not finish the emptying,** it may still empty the playlist later. For 30 minutes:

- `continue` and `put_back` are refused, and the copy stays. The answer tells until when.
- Everything else that writes this playlist waits too: saved rules, repeats, the repair after
  removed duplicates, and every Undo. Songs of moved files go in with the first sync after that.
- After `keep`, don't delete the copy before the time in the answer.
- A change of the computer's clock makes no difference, and the time it sleeps doesn't count. After
  a restart of the computer, the 30 minutes begin again.

**When one step got no answer,** Plex may still carry it out. BeatNeat reads the playlist once more
before it answers. If the step still isn't there, the message says until when it may come:

- `continue`, `put_back` and `keep` work at once, also Undo.
- Everything else that writes this playlist waits as above, also when the change has ended.

**After the wait,** BeatNeat looks at the playlist with the next preview, change or sync with Plex.
When Plex shows the step earlier, the wait is over at once. The change then says:

- Which songs are missing, stand in another place or came in.
- Whether you can delete the copy.
- What brings the old order back. For a change that was put back or kept, `choices` has `put_back`
  again. That is a new change with a `change_id` of its own. For one that was applied, use Undo.
- When somebody changed the playlist after that look, `put_back` is refused, as Undo is. The answer
  names what is different, and the newer order stays.
- When the late step added songs a second time, `put_back` and Undo take them out again. When
  somebody else added songs too, `put_back` leaves those at the end, and Undo is refused.
- BeatNeat doesn't notice a step that reaches Plex later than 30 minutes and after that look.

More about a stop:

- **Songs that Plex no longer has or doesn't take:** the answer names all of them first. Choose the
  same again to go on without them. The other choice tries them again. A copy that still holds such
  a song stays in Plex.
- **After an update of Plex:** when the new version can't empty a playlist, single steps do it.
- **A renamed playlist:** BeatNeat finds it by its number in Plex. The new name stays.
- **A new address of the same Plex server:** makes no difference.
- **A song whose file moved:** when it still has to go back into the playlist, sync with Plex first.
- **What stays in Plex:** the message names a copy or trial playlist that BeatNeat could not remove.
  BeatNeat only removes a playlist when it is sure that it made it and that nobody changed it.

**Playlist files** (`.m3u8` and `.m3u`):

- Every line, comment and line end stays as it was. Only the order changes.
- A song that leaves takes its own lines along, such as `#EXTINF`. Lines about the whole playlist
  stay at the top.
- BeatNeat keeps the old file in the recovery folder, so set that folder first.
- It reads the new file back and compares every song.
- An Undo of an older change of that file, such as a Rename, waits until you undo the new order.
- If another program saves the file while BeatNeat changes it, that version stays. The message names
  BeatNeat's copy of the old version, and you can preview the new order again.
- A file larger than 8 MB, or one with a password in an address, can't be arranged.
- An M3U file does not say which letters it uses. When its names would then read as other files,
  BeatNeat does not write it. Save the playlist as M3U8 first.

## Export a playlist or copy it to another program

A playlist can become a file for another program. The playlist itself stays as it is.

1. **Where:** `library.playlists.export.targets` lists the kinds of file, your Kodi devices,
   Navidrome's folders and JRiver.
2. **Preview:** `library.playlists.export.preview` names the file and every song it leaves out.
3. **Write:** `library.playlists.export.execute` with the `confirmation_id`.

```json
{
  "playlist": "plex:41",
  "format": "xspf",
  "path": "D:\\Playlists\\Long drive.xspf"
}
```

- **File:** `m3u8`, `m3u`, `pls`, `xspf` or `csv`. The name must end in the format you chose.
- **Kodi:** `"program": "kodi"` and `device`. The file goes to the playlist folder of that device,
  with the paths Kodi uses.
- **Navidrome:** `"program": "navidrome"`. The file goes to the music folder, and BeatNeat asks
  Navidrome for a scan.
- **JRiver:** `"program": "jriver"` and `name`. BeatNeat writes no file. It fills the ordinary
  playlist with this name, which must be there and empty, or still hold BeatNeat's own copy.
- **Another order:** give `digest` and `order`, the entry IDs of that reading.
- **Left-out songs:** `left_out` gives the reason for each. Often the file is outside the folders
  the other program knows.
- **Warnings** name included entries by their place in the requested order. Check `warnings`
  for `whole_file` (lost times), `options` (other playback options) and `title` (changed letters)
  before writing. M3U8 and M3U file exports keep numeric VLC start and stop times.
- **M3U** declares Windows-1252. A song whose file name needs other letters is left out. In a
  title they become `?`, and `titles_changed` counts those titles. M3U8 keeps them all. Both
  formats leave out paths longer than 4,096 characters, including any added `./`.
- **A file that is there already:** the preview shows it in `replaces`. It goes only with
  `"replace": true`, and BeatNeat keeps it in the recovery folder. For the other programs, BeatNeat
  replaces only its own copy of the same playlist.
- **Undo** uses the `change_id` from a replacement or a copy for Kodi, Navidrome or JRiver.
  Call `library.playlists.arrange.undo` to restore the earlier version or remove a new copy.
  An export to an unused file name has no earlier version to restore.
- **Later changes:** a file does not follow them. Export again. A copy can be renewed every night.

## Renew playlist copies every night

BeatNeat can renew its copies in Kodi, Navidrome and JRiver in the overnight hours
(`overnight_measure_start` and `overnight_measure_end`). None is renewed until you choose it.

1. **Look:** `library.playlists.copies.list` gives each copy with its `copy_id`, `every_night` and
   how its `last` renewal ended. `next_at` is the next time and `last_run` the last one.
2. **Choose:** `library.playlists.copies.set` with `copy_id` and `every_night`.
3. **Renew now:** `library.playlists.copies.renew` does what the night does. It runs for the chosen
   copies, or for those in `copies`. It asks for no confirmation.

```json
{"copy_id": "3f0c5a0d9b7e4c1f8a62d5b0c7e91f34", "every_night": true}
```

| `last.status` | What happened |
| --- | --- |
| `renewed` | The copy has the songs of the playlist again. Undo it with `last.change_id`. |
| `current` | There was nothing to do. |
| `left` | Somebody changed the copy or took it away. BeatNeat left it alone. |
| `kept` | The playlist is empty, gone or can't be read, something doesn't answer, or songs can't be found or wait for Plex. The old copy stays. |
| `failed` | A write stopped halfway. Decide with `library.playlists.arrange.resolve`. |

- **Tries:** in one night, BeatNeat tries copies that ended as `kept` up to three times, half an hour
  apart. If you cancel the run, it is over for that night.
- **After an Undo**, the copy waits until its playlist changes. Undo the newest renewal first.
- **Songs that can't be found:** a renewal never makes a copy shorter for them. It ends as `kept` with
  the `code` `songs_missing`, `songs_not_listed` or `songs_away`. `left_out` counts them, each once,
  and `songs` names the first five. Only a song that already stayed behind when the copy was made is
  passed over.
- **Songs that wait for Plex:** after a Rename, a conversion or a removal, BeatNeat puts the song back
  into the playlists in Plex. While that is open for this playlist, a renewal doesn't read or write
  anything (`waiting_song`). After 7 days, or when the person has to choose, the `code` is
  `song_overdue`. `plex.playlists.carry.list` then has the playlist in `recoveries`. Close it with
  `settle` = `leave`. Preview one row at a time. For overdue entries recorded together, check
  `waiting` (count), `entries` (original files) and `closing` (all affected IDs and event counts).
  Leave stops those retries without Undo. Plex stays as it is, so a later copy can lose those songs.
  A manual `library.playlists.export.preview` returns a `waiting_song` warning instead of waiting.
  Show it before confirming. If the wait starts after preview, ask for a fresh preview.
- **`unreadable`** is true when BeatNeat could not read every choice. Those copies aren't renewed. It
  ends when the person chooses any copy again.
- **`blocked`** says why Settings keep BeatNeat from renewing a copy: `copy_off`, `copy_elsewhere` or
  `copy_moved`. Such a copy doesn't count for `next_at`.
- **`open`** is a change that stopped while it was writing this copy, with its `choices` for
  `library.playlists.arrange.resolve`.
- **`by_app`** is true when an AI app chose the renewal. It ends when the person no longer lets AI
  apps apply changes.
- **Two calls at once:** the second one waits for the first.
- **HTTP:** `GET /v1/library/playlists/copies/list`, `POST /v1/library/playlists/copies/set` and
  `POST /v1/library/playlists/copies/renew`.

## Proposal quality checks

`review.proposal_quality.audit` is a privacy-filtered diagnostic for current **Ready · Metadata
Changes** rows. It compares proposals with only unambiguous `Artist - Title` filename cues and also
counts missing albums, collection-like album titles, and older Deep Research proposals that lack the
current original-album proof marker. It returns aggregate agreement/conflict counts, provider
totals, and high-confidence-conflict counts; it never returns paths, artists, titles, or other
identifying values. It is also available at `GET /v1/review/proposal-quality`, through the MCP tool
`review_proposal_quality_audit`, and from a terminal with:

```powershell
uv run beatneat automation call review.proposal_quality.audit
```

`review.proposal_quality.recheck` pages across filename-conflicting or original-album-risk Ready
rows and reruns bounded Deep Research with filename identity and measured song length as strong
evidence. Independent tracks use a bounded six-worker pool while all provider rate limiters remain
shared. It updates proposal/evidence records and the Activity journal but never writes media. The
equivalent HTTP route is `POST /v1/review/proposal-quality/recheck`; the typed MCP tool is
`review_proposal_quality_recheck`.

Persisted proposals can show **File name disagrees** or **Album Recheck Needed** before any new
provider request. `review.approve_all` skips
both classes, while an exact `review.approve` remains an explicit user decision. The shared service
supplies this behavior to the generic CLI operation, loopback HTTP operation endpoint, and MCP
`operation_call`; the desktop adds only the warning row treatment and recheck guidance.

## History and recovery attention

`history.activity` returns the rows the desktop's **Activity** shows, from the same code
(`application/activity_feed.py`): one row per thing done, newest first. The journals record one
Apply as many events; the operation groups them **by transaction** (every event of an `operation_id`
is one row), **by batch** (a batch's member file writes are the batch's row), **by run**
(single-file writes of one kind and one source, Review, Full Auto or a tool named by the decision
that authorized the write, less than ten minutes apart, are one row; a Full Auto run's workflow
outcome and the writes inside it are one row) and **by decision group** (consecutive Review
decisions of one kind less than ten minutes apart are one row; decisions a tool or Full Auto
recorded for its own write are part of that write, and approvals an Apply used within two minutes
are part of that Apply). Scans, workflow outcomes that wrote nothing (a Plex sync, an identification
run, a refused Apply), FLAC conversions, final-frame repairs and Plex artist and album repairs are a
row each. An Audio leveling or Format conversion run is one row, stopped when it failed or was
interrupted. A trim of two or more songs (`audio.trim.execute`) is one row, with the key
`audio_trim:<run_id>`. The desktop's Home lists the same rows without the decisions and the scans.

Each row has a stable `key`, `kind`, the `filters` it belongs to, `title`, `detail`, `at` and
`first_at` (UTC), `outcome` (`done`, `undone`, `failed`, `stopped`, `interrupted` or `running`),
`journal`, `operation_ids`, `count`, `at_least` (true when the group has more files than were read:
`count` and the row's Undo cover only those), `undo_count` (how many files its Undo still takes back: 0 when all
are back, and for a row without an Undo),
`writes_files`, `source`, `undo_operation` and
`undo_operation_id` (the operation that reverses it and the id it takes: the journal's latest Undo,
or a tool's own Undo; `audio.lossless_repairs.undo` takes it in `repair_ids`; `audio.trim.undo`,
`library.mood.batch.undo` and `library.tempo_key.batch.undo` take it as the `run_id` of the whole
trim or Apply), `revoke_paths` (approvals not applied yet, which `review.unapprove`
withdraws), `scan_job_id` of a resumable scan, `batch_undo_operation_id` (the identifier for a group
of Review writes or a stopped Bulk Apply, used by `review.stopped_batch_undo.preview`),
`batch_undo_blocked` (why that is not offered now: nothing left, no backup to go back to, or its
Undo running; null when it is) and up to 50
`tracks`. Arguments: `limit` (1-1,000
rows, default 200), `filter` (`everything`, `file_changes`, `decisions`, `duplicates`, `plex`,
`tools`, `scans`) and `query` (words every row must contain: titles, artists, albums, folders).
`history.activity.detail` takes a row's `key` and returns the row, its `tracks` (each with
`changes`: `field`, `label`, `before` and `after` of every tag its write changed, read from the
write's journal; empty for a write whose journal did not keep the tags before), `track_count` (all of
them; `tracks` holds the newest 1,000), `recycled_files`
(each local duplicate removal's original `path`, UTC `removed_at` and `batch`), the
`verified_steps` and `steps` of its journal and `undo_items`: each file of an Audio leveling or
Format conversion run (since 0.9.9 also one that stopped in the middle; its entry in `tracks` says
where its original is), and each song of a trim, that its tool's own Undo can take, with the
`operation_id` to pass to its `undo_operation` (`library.leveling.undo` or
`library.convert_formats.undo`; for a trim `audio.lossless_repairs.undo`, in `repair_ids`). The
covers of several songs in one row have no Undo of one call: `undo_operation` is null and each song
is in `undo_items`, with `artwork.undo`. Both are read-only
(`media_changed: false`), at `POST
/v1/history/activity` and `POST /v1/history/activity/detail`, as the MCP tools `history_activity`
and `history_activity_detail`, and from a terminal:

```powershell
uv run beatneat automation call history.activity --input '{"filter":"file_changes"}'
```

`history.recent_changes` returns the recent changes the desktop's Home shows, from the same code
(`application/home_overview.py`): one row per applied batch from the undoable journals, newest
first. Single-file writes of one kind less than ten minutes apart fold into one row (a Full Auto run
reads as one change, with its count and time span), a Review batch is one row and its member files
are not repeated, and a Look-alikes removal batch stays together by its recorded batch ID.
An Undo is a row of its own that marks the Apply it reversed `undone`. Each
row carries Home's `title`, its `category`, `journal`, `count`, `moved`, `first_at` and `last_at`
(UTC), and `operation_id` when it is exactly one transaction. `latest_undo` marks the row its
journal's latest Undo would reverse (the newest committed Apply no Undo has reversed, which the
desktop also restores as its Undo after a restart) and `undo_operation` names the operation that
reverses it (`review.undo`, `review.bulk_undo`, `artwork.undo`, `library.rename.undo`), which still
takes that `operation_id` as its confirmation; the top-level `latest_undo` is the newest such row.

A duplicate removal's row names the operation id that `duplicates.restore` takes. The operation is
read-only (`media_changed: false`), takes `limit` (1-50 rows, default 6) and is available at `POST
/v1/history/recent-changes`, as the MCP tool `history_recent_changes` and from a terminal:

```powershell
uv run beatneat automation call history.recent_changes --input '{"limit":10}'
```

`history.recovery_attention` returns the same current transaction-head report displayed by the
desktop's banner after a start, Activity's interrupted-changes banner and its journal's recovery
list. Its `count`, `projection_blocked`, and `recovery_required` totals are derived from the
complete bounded current-head query rather than a recent-event page. Each item includes its area,
operation identity, stage, path/scope, event, and plain-language explanation.

It is read-only, idempotent, sets `media_changed: false`, and never retries recovery. The report is
also included under `recovery_attention` in `history.list`, available at `GET
/v1/history/recovery-attention`, exposed as the MCP tool `history_recovery_attention`, and callable
from a terminal with:

```powershell
uv run beatneat automation call history.recovery_attention --input '{"limit":1000}'
```

`history.recovery_attention.reconcile` accepts one to 256 exact operation IDs. It revalidates the
already-durable file bytes and finishes eligible Library/Review database projection. When a later
current inventory snapshot or an available parent directory proves that an old artwork/file
projection has been superseded, it appends that auditable resolution instead of leaving a permanent
startup alert.

It can also close a recovery-required file when a completed managed Library deletion proves the
retired source and current target were exact duplicates, and classify an interrupted batch as
settled partial when every member is independently committed or provably never started. It records a
recovery-required file Apply as committed when its destination holds exactly the after bytes and its
backup exactly the before bytes, then projects it ([writes a scanner interrupted, and changed
files](safety-model.md#writes-a-scanner-interrupted-and-changed-files)); a recovery-required cover Apply as well,
compared by content ([cover Applies](safety-model.md#artwork-roll-forward)). It records a file Apply interrupted at
its intent as not promoted when its files prove it (moving its own incomplete staged copy into the
recovery folder), or closes it as superseded by a later committed write of the same file
([interrupted Applies](safety-model.md#interrupted-applies)); every item names its `resolution` and the result
counts them in `resolutions`.

A finished file Apply is recorded as committed and keeps its Undo even if you took back the
approval before the Library caught up. If the write also renamed the song, its current proposal
follows it. A withdrawn approval leaves the proposal waiting for review. If you kept the song
unresolved, it stays unresolved with your reason. Recovery makes no new decision and does not
apply the proposal again. If something else changed the file afterwards and the Library already shows
that, the entry closes as superseded and `review.undo` refuses it. A folder scan
does the same for the songs it reads.

It never retries a metadata or artwork write, returns `media_changed: false`, and reports genuinely
unresolved recovery-required items as needing fresh Review authority. The equivalent HTTP route is
`POST /v1/history/recovery-attention/reconcile`; the typed MCP tool is
`history_recovery_attention_reconcile`.

It also closes an Apply that got past its intent (it prepared its copy, was about to put it in
place, or, a cover Apply, was putting the original back) when a later committed write of the same
file started from exactly its before bytes after the Apply's first recovery event. A renamed
Apply's new name must not exist, or must hold the file that later write moved there. The paths
compare as one file whether a journal spells the file by its mapped drive or its UNC path
([superseded after promotion](safety-model.md#superseded-after-promotion)).

### Leave an interrupted album where it is

For a whole-library move or Undo in `RECOVERY_REQUIRED`, pass one `operation_id` from
`history.recovery_attention` to `history.recovery_attention.keep_album_move.preview`.
Show the person every entry in `locations`, including its message, source and target.
Each file can be at the original, destination or temporary name, at both names or
at neither. The check also reports a mismatch or an unreachable drive.

Only after the person confirms, call `history.recovery_attention.keep_album_move`
with that `operation_id` and the latest single-use `confirmation_id`. An optional
`note` can contain up to 500 characters. Preview again after ten minutes, a failed
confirmation or a change of location. Both calls need the Library writer. The
decision permanently closes the entry and returns `outcome` of `kept` and
`media_changed` of `false`. It grants no permission to move or repair a file.

Use `automation call` with those operation names. The authenticated HTTP routes
are `POST /v1/history/recovery-attention/keep-album-move/preview` and
`POST /v1/history/recovery-attention/keep-album-move`. The MCP tools are
`history_recovery_attention_keep_album_move_preview` and
`history_recovery_attention_keep_album_move`. An app limited to preparation
can request only the preview.

### Check and resolve

What nothing proves, the user resolves (the desktop's **Check and resolve**):

1. `history.recovery_attention.check` (`operation_id`) is the preview. It returns every affected
   path as it is now: `exists`, `size_bytes`, `modified_at`, `integrity` (the library's
   integrity check), `library_match` (`matches`, `changed`, `unavailable`, `missing` or
   `not_in_library`) and `later_writes`, the committed writes followed from the entry's recorded
   bytes. It also returns `lines` to show, `can_mark_resolved` or a plain `refusal`,
   `can_settle_automatically` (reconcile can prove it), `can_undo` and `facts_token`.
2. `history.recovery_attention.resolve` (`operation_id`, `facts_token`) is the confirmation. It
   records the resolution `marked_resolved` and changes no file, backup or library record. It is
   refused (HTTP 400) when the facts changed since the check, when reconcile can prove the entry,
   for a cover or batch Undo that has stopped, and for one song of a batch that still waits.
3. `history.recovery_attention.resolve.undo` (`operation_id`) puts a marked entry back in the
   recovery list. A change that was waiting waits again, so `history.file_recovery.retry` can try
   it.

`history.recovery_attention` lists marked entries under `marked_resolved`; they count in no total.
HTTP: `GET /v1/history/recovery-attention/check`, `POST /v1/history/recovery-attention/resolve` and
`POST /v1/history/recovery-attention/resolve/undo`. MCP: `history_recovery_attention_check`,
`history_recovery_attention_resolve` and `history_recovery_attention_resolve_undo`. Terminal:

```powershell
uv run beatneat automation call history.recovery_attention.check --input '{"operation_id":"<id>"}'
uv run beatneat automation call history.recovery_attention.resolve --input '{"operation_id":"<id>","facts_token":"<token>"}'
```

**[Automation](../automation.md)** · Previous: [Library](library.md) · Next: [Full Auto, batches and tranche jobs](full-auto.md)
