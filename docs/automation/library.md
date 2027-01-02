# Library

**[Automation](../automation.md)** · Previous: [Error handling](../automation.md#error-handling) · Next: [Review and Apply](review-and-apply.md)

Roots, scanning and inventory, coverage, fingerprints and audio quality, identification and Deep
Research, the accuracy report and refit, checking matched tracks against MusicBrainz, provider
retries, integrity and content audits, damaged and unsupported sources, conversions, manifests,
deletion and the library statistics history.

## Large audio selections

You can select more than 10,000 tracks in Library for an audio check or conversion.
Leveling can measure more than 20,000 tracks. Use Show more to review further results.
Apply takes the changes you ticked. If you choose a pilot, only the pilot goes ahead.
After upgrading, preview any unfinished audio changes again before writing more files.

For a long list of paths, use `--input-file` with `automation call` or `automation runs submit`.
Give it a regular UTF-8 JSON file. The CLI reads the entire document into memory.
The former 1 MiB limit on that local file no longer applies.

## Rescans and integrity

`library.scan` is also the rescan operation: repeated calls detect new, changed, and missing files.
A successful current-version metadata inspection durably clears `Rescan Needed`; Review refreshes do
not infer an older inspection version or rewrite that state merely because a row is selected. It
does not prove audio integrity.

Use `library.integrity_audit` for separate bounded structural, parser, technical-quality, and
duration checks; persisted results are `Pass`, `Attention`, or `Fail`. Use `library.process` after
the rescan to prepare exact paths for Review, then `review.approve_all` if the user explicitly
chooses mass decision recording. Approval is not Apply authorization.

## Inbox

Call `library.intake.run` with an optional `folder`. The response gives the run ID
(`run_id`) and `status`. Follow the run with `operations.runs.get`. On completion,
read `result.count`, `result.folders` and `result.cancelled`. Checks can use the
configured providers and change songs if the person has allowed it in the desktop app.
A script can preview or withdraw permission. It cannot grant or widen that permission.

Use `library.intake.status` for the folder cards in Review and `library.intake.arrivals.list`
for the songs on the [Inbox page](../user-guide/review-and-apply.md#inbox-folders).
Read the saved comparisons across folders with `library.intake.list` (`limit`, `offset`).
Each item includes the path, Review state, comparison and matching Library path if known. Results
include `new`, `duplicate`, `better_copy` and `uncertain`. The comparison gives no authority
to write or remove media.

The CLI uses `automation call library.intake.list`. The typed HTTP routes are
`POST /v1/library/intake/run` and `GET /v1/library/intake/list`. MCP exposes
`library_intake_run` and `library_intake_list`. Submit a run for large intakes.

## Audio origin

Submit `library.lossy_origin.audit` through `operations.runs.submit` for Pause, Continue, Cancel,
percentage and time left. With no paths, the audit covers available audio in the inventory.
It uses ffmpeg locally and stores measurements by path, size and modification time. Continue
reuses completed snapshots. The existing transcode sensitivity setting governs lossy-source
findings. Changing it allows a new run to reassess the cached measurements.

`library.lossy_origin.list` returns the verdict, confidence, measured cutoff and evidence for
current snapshots. Use `flagged_only` for suspected lossy sources, upsampling and padded depth.
`csv_output` returns that page as CSV. `library.lossy_origin.spectrogram` renders a PNG of the first
90 seconds at most of a current inventory path and returns it as base64.

The same operations are available through `automation call` and the typed HTTP and MCP
interfaces. The audit writes its measurements to the inventory database. It reads audio
locally and leaves media as it is.

## Library coverage

**`library.coverage.audit`** (read-only). Arguments: `roots` (1-256 folders; default the saved
library roots, a root inside a recursive root dropped), `recursive` (for named roots, default
true), `sample_limit` (1-1,000, default 50), `folder_limit` (1-5,000, default 200). One walk by
the scan's discovery rules (supported extensions; hidden and staging names neither listed nor
entered; links never followed), bounded at 2,000,000 listed entries, stopping between folders
when cancelled. As an operation run it pauses between folders and keeps its place: Pause (or an
interruption) saves the walk's position, and Continue lists only the folders left and gives the
result an uninterrupted walk gives (a walk of other roots starts over; Cancel discards the
position). Result:

| Field | Meaning |
|---|---|
| `status`, `complete` | `completed`, `paused` (as a run: Continue goes on), `cancelled` or `bound` |
| `roots`, `unavailable_roots`, `folders_walked`, `entries_listed`, `supported_files` | The walk |
| `missing_count` | Supported files never inventoried plus those inventoried but marked unavailable |
| `missing`, `marked_unavailable` | Each: `count`, `by_extension`, `folder_count`, `folders` (most first, `folder_limit`), `folders_truncated`, `samples` |
| `gone` | Library rows still marked available whose files are not in their folder's listing (no per-file probe; only after a complete walk, never under a folder the walk could not list or an offline root); `hidden_or_staging` and `not_checked` counts |
| `unreadable_folders` | Folders the walk could not list (`count`, `samples`) |
| `scan_folders`, `next_steps` | The folders holding missing files or gone rows, and the `library.scan` that adds them: those folders (`recursive` false) up to 200, else the library roots (each scanned folder becomes a saved scan root, as every `library.scan` root does) |
| `summary`, `rescan`, `elapsed_seconds` | A sentence; the rescan status below |

**Rescans after a scan-rule change.** Every completed scan records, per root it walked whole, the
scan rules' signature (the supported extensions and the discovery rules version; `app_settings`
`library-scan-coverage-v1`, newest 2,000 roots). A saved root (a root inside a recursive root is
covered by it) needs a rescan when its last whole scan used other rules (a release added a format)
or none ran under the current rules (for releases that recorded no rules: a completed whole scan,
when the current formats arrived). `system.status` reports `library_coverage`: `checked`, `needed`,
`policy`, `message`, `roots_to_scan` (up to 20), `next_steps` (one `library.scan` per recursion
flag), `coverage_check` (`every_days`, `due`, `oldest_whole_scan`, `message`) and `rules`. With
`library_rescan_after_rule_change` `automatic`, an automation server that holds the writer lease and
accepts writes submits those calls as operation runs (`transport` `automatic_rescan`) when no
operation and no run is active, at most once an hour.

## A music folder that moved

A library folder is on another drive, has another letter or another name. These operations keep
what BeatNeat knows of its songs. They never write a music file.

1. **Find:** `library.moved_folder.find` names the library folders without their songs, and places
   that may have them.
2. **Compare:** `library.moved_folder.compare` with `old_folder` and `new_folder`. For a large
   library submit it with `operations.runs.submit`. Pause and Cancel keep what was compared.
   `library.moved_folder.songs` lists the songs that are not the same.
3. **Preview:** `library.moved_folder.takeover.preview` with the `move_id`. Show the person
   `left_out`, `saved_folders`, `settings`, `elsewhere` and `notes`. Also show `undos_lost` (how
   many earlier changes can't be undone any more afterwards), `seconds` (about how long it takes)
   and `backup` (where the copy of the database goes, its size and the free space). `blockers` say
   what has to happen first.
4. **Take over:** `library.moved_folder.takeover.execute` with the `confirmation_id`.
5. **Undo:** `library.moved_folder.undo.preview`, then `library.moved_folder.undo.execute`.

| Operation | HTTP | MCP tool |
|---|---|---|
| `library.moved_folder.find` | `GET /v1/library/moved-folder/find` | `library_moved_folder_find` |
| `library.moved_folder.compare` | `POST /v1/library/moved-folder/compare` | `library_moved_folder_compare` |
| `library.moved_folder.status` | `GET /v1/library/moved-folder/status` | `library_moved_folder_status` |
| `library.moved_folder.songs` | `POST /v1/library/moved-folder/songs` | `library_moved_folder_songs` |
| `library.moved_folder.forget` | `POST /v1/library/moved-folder/forget` | `library_moved_folder_forget` |
| `library.moved_folder.takeover.preview` | `POST /v1/library/moved-folder/takeover/preview` | `library_moved_folder_takeover_preview` |
| `library.moved_folder.takeover.execute` | `POST /v1/library/moved-folder/takeover/execute` | `library_moved_folder_takeover_execute` |
| `library.moved_folder.undo.preview` | `POST /v1/library/moved-folder/undo/preview` | `library_moved_folder_undo_preview` |
| `library.moved_folder.undo.execute` | `POST /v1/library/moved-folder/undo/execute` | `library_moved_folder_undo_execute` |

- **`old_folder_is_gone`** is the person's word that the old folder is gone for good. BeatNeat
  checks again and stops if it finds songs there. Connected AI apps must leave this false on
  preview and takeover, even with permission to apply changes. The person can confirm in
  **Music folder moved**, or with their own access over HTTP or the command line.
- **A quick look:** `depth` `names` or `sample` answers sooner. The takeover needs `full`.
- **A lost answer:** send the same `takeover.execute` again. It says what was done.
- **While it runs,** submit it as a run and read its progress. Every other write answers
  `writer_busy` (HTTP 503 with `Retry-After`) until the one long change is done. The message says
  why and for how long. Reads go on.
- **After it,** an Undo of a change from before the move is refused and says why, and
  `history.activity` names the reason in `undo_unavailable_reason`. A removed song can be restored,
  and comes back at the new place.
- **The copy of the database** stays until the person removes it in the desktop's settings. The
  Undo of the takeover makes no second one while the first is there.

## Saved views and ordered reports

Call `library.saved_views.list` with `source` set to `tracks`, `albums` or `review`. The result
includes saved layouts and the column keys, labels and groups for Tracks and Albums. A saved
layout is a preference that can be reapplied to the current library. New Tracks layouts use
`sort_key`, such as `artist`. Older numeric `sort_column` values still open. The
`columns_message` indicates when Plex ratings, plays and playlists are reserved for a later version.

- `library.saved_views.save` accepts a `view` with `name` and `layout`. For example,
  `{"name":"Tagged albums","layout":{"source":"albums","columns":["album","tracks"]}}`.
  Supply both `view_id` and `expected_revision` from the last list or save result when changing a
  view. Names are unique within a source. `library.saved_views.delete` also needs the ID and
  current revision.
- `library.saved_views.read` takes one `view_id` or a draft `layout`, plus optional `limit` and
  `offset`. Every Tracks or Albums row is an array in the exact order of the returned columns.
  An absent fact is blank. Selecting an embedded-only tag reads that tag for the requested page.
- `library.saved_views.export` accepts the same view ID or layout and a new `target` CSV file.
  It exports all matching rows and preserves the selected column order. The destination is
  outside the music library, managed recovery and application folders. Formula-like strings
  are escaped for spreadsheet readers. This call returns an operation run, including its
  `run_id`. Follow its percentage and estimated time remaining with `operations.runs.get`.
  Use the run operations to Pause, Continue or Cancel. Continue uses the original ordered
  rows, columns and destination. A completed run publishes the file and returns `target`
  and `record_count` in `result`. If a change affects the selected rows, their order or their
  values, the run stops and explains where it kept the finished portion.

A Tracks layout can include `custom:ShelfCode` in its ordered column keys. The suffix
names the stored custom text field. Matching is case-insensitive. Reads and exports use a
bounded projection of the track's current indexed identity. A missing or stale custom
value is blank. The same CSV formula protection applies to custom headings and values.

A Review layout stores `state`, search `text` and `facets` such as `issue:low` and `change:album`.
Its list, save and delete operations manage only the preference. Reopen the preset in Review to
apply it to the current queue.

Use `beatneat automation call` for all five operations. A one-shot CLI export returns the
run when it finishes. To follow and control an export from the terminal while it runs,
submit it to the running API server with `beatneat automation runs submit`.
The HTTP routes are under `POST /v1/library/saved-views/`. MCP has typed list, save, read and
delete tools. Call export through MCP's `operation_call` with a destination on the server host.

## Inventory paging and recoverable deletion

Use `library.selection.summary` to compare songs without opening files. For example,
`beatneat automation call library.selection.summary --input '{"ids":[7,12]}'` reads the two
current rows. The HTTP route is `POST /v1/library/selection/summary` and the MCP tool is
`library_selection_summary`. For Select all, pass `{"filter":{"genre":"Folk"},"excluded_ids":[7]}`.
The filter accepts the search text, pipeline, formats, view, quality, genre, year, need, Plex
and recent changes options of `library.inventory.list`. An empty filter means all current songs.
An empty list of IDs means none. Repeated IDs count once. Check `missing` and
`unknown_lengths` before treating a total as complete. Artist and album counts use distinct
nonempty names. A partly filled tag counts as different.

`library.inventory.list` is scoped to current saved scan roots and current files by default. Pass
`active_roots_only: false` only for an explicit historical database audit. Its `text` argument is
the Library's search (title, artist, album, file name and path, without case; HTTP query `text`).
Set `view`, `quality`, `genre`, `year`, `need` or `plex` to narrow the same database-paged
query. The Plex facet uses the daily read of the Plex library (`plex.plays.read`), matched by
path.
`recent_changes_days` overrides the saved window for one request. Recently changed orders file
changes from newest to oldest. It lists verified BeatNeat changes by default.
`recent_changes_include_outside` overrides the saved choice for one request. Enabled reads also
include changes that a later scan proved against an earlier snapshot. Those results have
`recent_change: "outside"`. `include_needs` and `include_view_counts` ask for indexed issues and
view counts. Each view counts within the request's scope, search and filters. The `similar_audio` issue counts current, exact Chromaprint matches
in the requested Library scope as `similar_tracks`. The `incomplete_album` issue requires
consistent single-disc track positions and totals.
`library.albums.list` groups the same Library into albums (album title and album artist, else the
track artist) with their track count, tracks with an embedded cover, first and last year, most
common genre and formats; `covers` `missing` or `partial` finds albums without covers, and
`tagged_completeness` gives present and expected positions when the single-disc tags agree.
`include_paths` adds each album's track paths (HTTP `POST /v1/library/albums/list`, MCP
`library_albums_list`).

`library.albums.completeness.audit` finds missing tracks and discs using cached MusicBrainz
tracklists for exact editions that were approved or applied. The default `status` is
`incomplete`; choose `complete`, `unknown` or `all` to see other results. Each album with a
usable tracklist includes the number of matched and expected positions, the titles of the
missing tracks, extra files and whether the tracks span folders. Request a page with `limit`
and `offset`. Set `csv_output` to include that page as CSV. The audit reads the local database
without network access. HTTP uses `POST /v1/library/albums/completeness/audit`. MCP uses
`library_albums_completeness_audit`.

`library.albums.add_to_musicbrainz.prepare` helps add an album research found no MusicBrainz
release for. Give it an album's `key` from `library.albums.list` as `album_key`.

- It fills in MusicBrainz's Add Release form from the album's reviewed tags and measured track
  lengths: the title, the album artist, the date, the label, each disc as a medium, and each track's
  title, number, length and its own artist when it differs.
- It writes a local page that shows exactly what will be sent (`page_path`, and `fields` with
  each name and value). The page posts them to `https://musicbrainz.org/release/add` only when
  the person presses its button.
- The person then checks the release, signs in with their own MusicBrainz account and submits
  it on the website. BeatNeat handles no credentials and submits nothing (`sent` is always
  false).
- Only an album whose every track research looked for and found nothing for (`unresolved`) is
  prepared. The others are refused with the next step:
  - an album with an identified or ambiguous track is already on MusicBrainz: open its release;
  - an album with a track research hasn't finished (not started, queued, failed or blocked):
    identify it first, since research may find it on MusicBrainz, and adding it then would make
    a duplicate release.
- A date seeds its month and day only when they form a real date, else the year alone. A
  featured credit ("A feat. B", "A (feat. B)") is seeded as two artists joined by the tag's own
  phrase; any other credit is one name.
- The release is seeded as an official album. The barcode and catalog number aren't kept for
  files, and the medium format is seeded as Digital Media. The page's notes say to change or
  complete those on the website.
- Each album has one page in the cache folder (`musicbrainz-add-release`), written over each time.
  The folder can be emptied at any time, and the cache retention prune removes its old pages
  with the other cache files.

HTTP uses `POST /v1/library/albums/add-to-musicbrainz/prepare`. MCP uses
`library_albums_add_to_musicbrainz_prepare`. In the desktop, it's **Add to MusicBrainz** in the
Albums details panel's More menu.

The desktop's Assistant reads albums and searches through these two. It lists exactly what the
desktop's Albums view lists, from the same index (`application/album_index.py`): `filter`
(`needs_attention`, `no_cover`, `some_missing`, `check_cover`, `small_cover`, `mixed_covers`,
`not_identified`, `all`), `sort` with `descending`, and `one_track` (`show`, `hide`, `singles`);
each album carries its `cover_state` (one badge by precedence), every state, `check_cover`,
`live_show` and a plain `why` sentence, and the result carries each filter's count and the cover
facts' coverage. Picture sizes are not part of it: they are the cover facts' own operations.
`library.delete.preview` accepts one or more exact inventory paths and returns their count, total bytes,
destination for every path in `removal_destinations`, recovery capacity, and exact
`confirmation_id`. `library.delete.execute` rebuilds that plan and uses managed recovery by
default. Set `local_removal_destination` through `settings.update` to `windows_recycle_bin` to send
local files there. Network removals always use managed recovery. Set `backup_directory` to an
explicit recovery folder before any managed removal.

The `companions` array lists lyrics and images this removal would leave without an audio file.
Each listed file gets a verified backup before it moves. The result lists completed and failed companion
moves in `companion_completed` and `companion_failed`. Use the removal's `run_id` with
`library.recovery.restore.preview` to inspect the original locations and backups before Undo.

Typed routes are `POST /v1/library/delete/preview` and `POST /v1/library/delete/execute`; MCP tools
are `library_delete_preview` and `library_delete_execute`. The generic CLI flow is:

```powershell
uv run beatneat automation call library.delete.preview --input-file delete-preview.json
uv run beatneat automation call library.delete.execute --input-file delete-execute.json
```

## Missing albums of an artist

`library.missing_albums.report` lists the release groups MusicBrainz knows for one artist that
the Library lacks. It is read-only: it never downloads music and never writes a file, a tag or a
Library record. The discography comes from the MusicBrainz mirror when one is configured, else
from musicbrainz.org at its rate limit, 100 release groups per page. Each page is kept in the
provider cache, so a resumed run or another filter reads no page again until the cache expires.
While the database is read-only (another process holds the writer lease), the pages are kept in
the process's memory instead. Various Artists is refused: it is not one artist.

**Which artist.** `artist` is the artist as the Library names it. The MusicBrainz artist is:

- `artist_id`, when you give it;
- else the artist research gave the artist's matched files;
- else the one artist search result whose name (or else alias) is the artist's.

Several artists of that name, or none, give `status` `choose_artist` with `candidates`: pass the
chosen one's `musicbrainz_id` back as `artist_id`.

**What "the Library has it" means.**

- **By release group.** A matched file of the Library belongs to the release group: its applied
  MusicBrainz candidate, or the approved selection of its current research, names that release
  group id.
- **By title.** While `title_match` is on (setting `missing_albums_title_match`, on by
  default), an album of the artist whose files are not matched counts as one release group of
  the same normalized title. Case, accents, spacing, punctuation, "&" for "and", a leading "The"
  and a trailing qualifier such as "(Remastered)" are ignored.
  - The album counts as the release group of the kind its track count suggests (1-3 tracks a
    single, 4-6 an EP, more an album), then the one first released nearest the album's year.
  - The other release groups of that title stay missing; `same_title_albums` names the album.
  - So a Library holding only the single "Thriller" keeps the album "Thriller" missing.
- The artist's albums are the Library's albums (as the Albums view groups them) whose album
  artist, or track artist without one, is the artist.

**Release types and filters.**

- An interview, spoken word, an audiobook or audio drama, a demo, a DJ-mix, a mixtape, a
  remix or a field recording is `other`.
- An album MusicBrainz marks Live or Compilation is `live` or `compilation`; a live EP stays an
  `ep` and a live single a `single`.
- Else `album`, `ep` or `single` by the main type (a soundtrack album is an `album`), and
  `other` for anything else. The result's `groups` count the missing and owned release groups
  per type, in that order.
- `types` chooses the types (default from `missing_albums_types`: albums and EPs).
- `year_from` and `year_to` bound the first release year; a release group without a date is
  left out once a bound is set. `undated` counts those of the chosen types: nobody can say whether
  they belong to the years, so nothing missing is not proven for them.
- `official_only` (default from `missing_albums_official_only`, on) reads MusicBrainz's
  default discography: a release group whose releases are all bootlegs, promotions or
  pseudo-releases is left out.
- `include_owned` lists the release groups the Library has too, with `matched_by` and the
  Library's `library_albums`.

**Paging, Pause and the CSV.** Submit the report as an operation run (`automation runs submit
library.missing_albums.report`) for its progress, Pause, Continue and Cancel between pages. A
resumed run reads again from the first page, the pages already read coming from the cache. When a
page gives another number of release groups than the pages before it, the discography changed:
every page is then read again from MusicBrainz, once.

- A stopped run says where it stopped (`next_offset`, below 5,000); `offset` reads on from
  there, with the rows of the pages it reads.
- When MusicBrainz does not answer, or sends a page that cannot be read, the run stops the same
  way with what it read and a plain `stop_reason`; Continue tries again.
- A run reads at most 5,000 release groups: past them `limited` is true and `csv_note` says the
  CSV lists those only.
- `csv_output` adds `csv` only when the run read the whole discography from its first page, so a
  stopped run never exports part of a report.

The CSV is UTF-8 text (the terminal writes it with a byte-order mark). Its columns are `artist`,
`release_type`, `title`,
`first_release_date`, `primary_type`, `secondary_types`, `release_group_id`, `musicbrainz_url`,
`in_library`, `matched_by` and `library_albums`. HTTP uses `POST
/v1/library/missing-albums/report`, MCP `library_missing_albums_report`, and the terminal saves
the CSV with `--csv-output`:

```powershell
uv run beatneat automation call library.missing_albums.report --input-file artist.json --csv-output missing.csv
```

## Paging inventory, Review and duplicate groups

Library inventory pagination and Review queue retrieval have no 500-row operating ceiling. The
desktop loads Inventory in 500-row pages and materializes every filtered page only for explicit
Select All; Review consumes the complete queue in bounded pages. MCP, HTTP, and CLI retain explicit
`limit` and `offset` paging so callers can stream tens of thousands of records.
`duplicates.groups.list` includes each member's current identified Title, Artist, Album, confidence,
provider, identification state, and candidate state so automation clients can detect
filename/identity conflicts before choosing a keeper. Members are unique by their absolute,
case-normalized path (built from the path's text: no file-system lookup, and a mapped drive keeps its
name); a stale repeated inventory path is never reported as an acoustic duplicate of itself.

<a id="rejected-provider-keys"></a>

## Rejected provider keys

When a stored key is wrong (for example overwritten), AcoustID answers every lookup with HTTP 400
`{"code": 4, "message": "invalid API key"}`; without a record, each file would fail on its own and
nothing would say why. A key a provider refuses itself is therefore recorded
(`providers/credential_health.py`) for AcoustID (its error 4, 6 or 17, HTTP 401 or 403), Discogs
(HTTP 401, or 403 without rate-limit headers) and Plex (HTTP 401):

- **The pause.** While the key in use is the one refused, that provider is asked nothing: an
  AcoustID lookup is recorded `blocked` with the reason, a Discogs request fails at once. A
  changed key is tried at once; another process, or the next start, tries the stored rejection
  once. Plex requests already fail at once and are not paused.
- **Recovery.** Any successful request with the provider's key, or storing a new key through
  Settings (Store Key Securely…, Store Key, Store Token Securely…), ends the rejection in every
  process.
- **`system.status`** reports `provider_credentials`: `rejected` (each such provider with
  `provider`, `label`, `state` `rejected`, `since`, `reason`, `http_status`, `provider_code`,
  `paused_here`, the `setting` that fixes it and a `message`), `attention` and `next_steps`. The
  desktop shows a banner per provider with a button to that setting.
- **Never the key.** The record holds the provider, the time, the provider's short reason, the
  status and its error code; the pause compares a keyed hash of the key held in memory only.

## Processing a selection

`library.process` runs the same Audit → Fingerprint → Identify/Research → conditional Deep Research
→ Artwork pipeline as desktop **Process selected (n)** for only the exact requested,
already-inventoried paths. After research, the pipeline reconciles immutable current candidate
evidence against every managed tag field.

**Artwork results.** Artwork provider results are retained in the provider cache without downloading
preview bytes. Review reuses those exact proposal-bound results and loads previews without repeating
catalog research.

**Reopened "no change" dossiers.** A dossier originally stored as “no change” is reopened in Review
if later tag drift makes Title, Artist, Album, Date, Genre, Composer, Producer, or Publisher/Label
differ. The result reports `reconciled_review_candidates`. Applied/selected decisions are never
reopened by this check, preserving their immutable Keep Current choices. A retryable provider outage
therefore cannot hide a supported retained difference, while low-confidence release fields still
remain subject to the normal Review and Full Auto safeguards.

**Reused integrity results.** An integrity result is reused only when:

- the current file still has the inventoried size and modified time;
- its result is terminal;
- its `audio_integrity_version` equals the current audit version.

Otherwise the file is audited again. The terminal result distinguishes `audited` from
`audit_reused`, so desktop, CLI, HTTP API, and MCP clients can account for both without treating
reuse as new work. The result also reports:

- `deep_research_limiter_wait_seconds`: total seconds the batch's Deep Research tracks spent queued
  for shared provider rate limits, which do not count against a track's budget;
- `deep_research_timeouts`: tracks a per-track safety limit ended; they remain retryable.

**Retryable AcoustID lookups.** A missing user API key pauses new requests and leaves the lookup
due even if other research runs. The provider can also delay a lookup for any of these reasons:

- its key: "invalid API key", error 4, 6 or 17;
- a quota: error 14 or HTTP 429;
- an outage: error 5 or 13, HTTP 5xx or a transport failure.

The next `library.process` identifies it again
(`IdentificationWorkRepository.fingerprint_lookup_owed`) once AcoustID can be asked, unless a
reviewer's decision closes its research. Both AcoustID keys must be stored, their combination must
be eligible for a retry, and the shared cooldown must be closed.

- A missing user API key or a refused key records the job `blocked` with `[credential]` and sets
  the record's `identification_state` to `blocked`.
- A refusal of the file's own request (an invalid fingerprint, error 3) stays `failed_terminal` with
  `[request]`.
- Rows that older versions recorded as a terminal HTTP 400, 401 or 403 are asked once more.

**Upload labels.** File names are compared without their upload labels ("(Official Video)",
"[Official Visualiser]", "_H264_AAC_360p": `domain/upload_labels`), so a video rip does not conflict
with its correct fingerprint match.

**Edits on their parent album.** Setting `album_choice_fingerprint_edit` (default `parent_album`):
research accepts a song onto its parent album when the file is an edit of the album track. This
holds on every surface: `library.deep_research`, `library.process`, Full Auto's preparation. The
file is such an edit when:

- an AcoustID match of 0.90 or more names a recording of the song whose length is the file's;
- two catalogs (MusicBrainz and Apple Music, Deezer, Wikidata or Discogs) name the album for the
  act;
- the album track's length differs by no more than an edit does (the file at least half as long, or
  at most two minutes and 60 % longer).

The proposal then:

- leads without the length and era holds (`original-album reference duration differs`, `edit not
  released in the album's era`, `proposal is not a recording the fingerprint names`);
- takes the fingerprint's score as `recording_confidence_score`;
- adds the marker `fingerprint-confirmed edit on its parent album v1` and the edit-identity marker;
- adds an evidence item of kind `fingerprint_edit_parent_album` naming the score, the catalogs and
  both lengths.

The run's summary says so. `review` keeps the hold. Deep Research resolver 42 re-researches a
settled resolver-41 run only when its file name carries upload labels or its lead is held for its
length or era.

**A busy MusicBrainz mirror.** MusicBrainz mirror requests answered busy (HTTP 503 or 504) are asked
again after 2, 4, 8 ... seconds (`musicbrainz_mirror_busy_retries`, 3) before they count toward the
cooldown. Browses are bounded by `musicbrainz_browse_time_limit_seconds` (60) and, from a mirror,
ask for 10 editions a page.

**MP3s `fpcalc` cannot decode.** An MP3 that `fpcalc` cannot decode is fingerprinted from a
temporary complete-frame copy. If that also fails, the item:

- keeps `fingerprint_state: failed` with its reason but a non-null `current_fingerprint_id` (a
  source-bound "unavailable" row);
- is not fingerprinted again by `library.process`;
- skips AcoustID and goes straight to Deep Research from tags, filename and duration;
- still counts in `blocked_or_failed`.

**Queues.** Fingerprint and Identify/Research use bounded three-track queues; conditional Deep
Research and retained Artwork use six-track queues. Provider rate limiters are process-wide, so
concurrent workers overlap independent CPU, disk, cache, and network waiting without multiplying a
provider's configured request-start rate.

**The restart boundary.** The durable restart boundary advances only after a contiguous batch
completes; an interruption may safely repeat that small batch but cannot skip an unfinished track.
The desktop snapshots selected Inventory rows before starting. With no Inventory selection, desktop
**Scan & process all** first rescans the configured scope and then processes the complete Library.
Call `library.scan` first from automation when the filesystem scope may have changed.

**Time estimates.** The desktop derives a live elapsed-time display and approximate time-remaining
countdown from progress callbacks, deducting time already spent on active work. Deep Research uses
its own completed-batch history rather than averaging in the much cheaper local stages. MCP, HTTP,
and CLI calls are currently synchronous and return the terminal processing result, so they
intentionally do not advertise or fabricate a live ETA; this transport distinction appears in the
capability catalog.

Desktop Scan/Rescan uses the same presentation rule: a recent-scan median seeds its estimate before
the first file, live progress recalibrates it, and folder totals remain explicitly approximate
because a rescan can discover files. Synchronous `library.scan` callers receive the terminal scan
result rather than a misleading transport-level ETA; the underlying scan operation and scope
contract are unchanged.

**Live rows.** Desktop lists additionally consume the service's per-file active/completed callbacks
to refresh visible rows in real time. This is a presentation enhancement, not a new automation
operation or authorization contract, so MCP/API/CLI capability names and response schemas are
unchanged. Removing or changing a Library filter reapplies all currently active path/stage
projections immediately; the next coalesced durable refresh therefore does not depend on the former
filter state.

**Work beside `library.process`.** The desktop may run Review decisions, artwork research, and
verified Apply transactions beside `library.process`. A path-aware guard blocks only a media write
for the exact track currently being read; immutable source checks and durable transaction services
remain unchanged. Headless MCP, HTTP, and CLI calls are independent synchronous requests and
therefore require callers to coordinate their own concurrent invocations; no new operation name or
payload is introduced.

The desktop also admits one `library.process` batch beside one disjoint Full Auto batch. Both exact
path snapshots are compared before launch, overlapping paths fail closed, and desktop Cancel stops
each at a safe track boundary. Headless callers already own independent request lifetimes and must
apply the same disjoint-path rule; the shared operation names and confirmation contracts are
unchanged.

**The desktop queue and restart checkpoint.** The desktop can retain up to eight additional disjoint
`library.process` selections in its in-memory queue. That queue is declared in
`desktop_only_interactions`; MCP, HTTP, and CLI clients own their own durable or in-memory
schedulers rather than mutating a desktop window's queue. The desktop persists the exact active
Process To Approval path scope, pipeline stage, and completed-unit boundary in the application
database.

A later desktop launch continues `library.process` at that boundary over the same scope; durable
fingerprint/identification/research projections and provider caches protect completed work. This
behavior is declared as `library.process.restart_checkpoint` in `desktop_only_interactions`. MCP,
HTTP, and CLI `library.process` requests remain caller-scoped and synchronous: an interrupted caller
resubmits the same exact paths and receives idempotent durable-stage behavior without controlling
desktop state.

**Full Auto.** `library.full_auto.preview` and `library.full_auto.execute` expose the opt-in
automatic write workflow. Full Auto is disabled by default in **Settings > Automation > Full Auto**.
Preview accepts one or more exact inventory paths, captures each immutable source identity plus the
relevant saved policy, and returns a `preview_id`. Execute accepts only that unchanged ID, then:

1. processes each track to Review;
2. chooses the highest-ranked safe artwork when artwork is missing or the album changes (a reviewed
   `artwork_choices` cover instead, also on a kept album);
3. records/renews approval;
4. applies verified metadata/path changes.

**Filenames.** Filename policy is evaluated for every safe terminal track, including a true
metadata/artwork no-op, so Full Auto does not bypass the saved naming convention. Filename-only
changes use their own verified, byte-preserving transaction and operation ID. Existing approved
**Keep current filename** choices remain locked.

**The source-health preflight.** Known unreadable sources are quarantined by a source-health
preflight before Integrity, network research, and repair-first Plex work. A readable track whose
only health failure is the stand-in fingerprint (fpcalc cannot decode it; algorithm `unavailable`,
`fingerprint_state` stays `failed`) passes this gate when:

- its latest Review decision is a manual approval (origin `manual`, decision `approved`);
- media inspection succeeded with a positive duration and an `ok` inventory status.

Each of these keeps `source_recovery_required`:

- any other integrity failure (only the handled truncated final frame is tolerated);
- a plain fingerprint failure without the stand-in;
- an automatic/Full Auto approval.

The preflight first rescans a row whose file changed since inventory, so a stale row is never
quarantined as unreadable ([writes a scanner interrupted, and changed
files](safety-model.md#writes-a-scanner-interrupted-and-changed-files)). It loads the selected inventory and
bounded application-backup history once per confirmed execution, caches both successful and
unsuccessful exact-backup lookups, and bulk-rechecks each completed preparation window so a source
first proved unreadable by Integrity never reaches Review or Apply.

**Preparation windows.** Exact tracks are prepared in 48-track windows. This is eight complete Deep
Research lane rotations and sixteen identification lane rotations, preserving provider saturation
while reducing the startup and long-tail barrier measured with 96-track windows. Fingerprint and
identification use three rolling workers, while independent Deep Research and retained artwork
stages use six workers.

Process-wide provider start-rate limits remain authoritative. Completed provider evidence is
persisted immediately, while transient window-local completed/total counters are coalesced to the
two-second UI heartbeat. Desktop, API, CLI, and MCP clients retain a live ETA without serializing or
console-flushing every fast lane completion.

**Artwork and rolling work.** Full Auto defers artwork discovery until a proposal is safe to
approve. Process To Approval retains its artwork stage. The next queued track starts immediately
when one worker finishes instead of waiting for the slowest member of a fixed three-track wave; the
next preparation window starts on one producer while the current window drains through the
selection-ordered decision/write lane.

**Serialized writes and album cohorts.** Metadata and filename writes and every SQLite commit remain
serialized. A single album cohort may reuse one validated artwork payload across up to four
independent media-file staging/promotions; its transaction-event records and inventory projections
are committed one at a time. If cohort preparation fails unexpectedly, the efficient wave is
attempted only once and then each exact path receives at most one serialized isolation pass.

This prevents recursive fingerprint/identification replay while keeping SQLite projection commits
non-contending. The cohort and exact safe exception classes are emitted in the audit stream. Each
track fails closed independently.

**The provider circuit breaker.** Metadata providers share a process-wide circuit breaker in
addition to their rate limiter. Two retryable network attempts open a 45-second cooldown. A failed
half-open probe doubles the current outage cooldown up to five minutes; its non-secret expiry
persists across app/CLI/API/MCP process restarts, so the pipeline then defers both Identify and Deep
Research for each affected track instead of spending two stage budgets against the same outage.

Full Auto waits cooperatively through a known MusicBrainz cooldown, publishes its remaining delay,
and honors pause/cancel before resuming the exact preparation window. A failed recovery probe
remains durably retryable. If the circuit opens after a window has started, newly scheduled
identification and Deep Research lanes park behind one serialized recovery track; a successful
complete-track probe releases normal bounded rolling work, while another outage restarts the bounded
wait.

Subsequent attempts and parallel workers return a retryable deferred result without opening another
socket, and one half-open probe closes the circuit after recovery. Active identification, Deep
Research, and artwork waits emit a heartbeat every two seconds through the Full Auto event stream;
desktop, API, MCP, and CLI result consumers receive the same terminal evidence. Exact concurrent
requests with identical method, URL, headers, and body share one in-flight JSON result per provider;
each consumer receives an independent copy.

**Timing in the result.** The result includes these, so all transports can identify the slow phase
from the same evidence:

- sanitized `provider_circuit_breakers` and `provider_query_coalescing` counters;
- `timing.total_seconds`, `preparation_seconds`, `preparation_wait_seconds`,
  `preparation_overlap_seconds`, `decision_and_apply_seconds` and `plex_seconds`;
- `plex_repair_first_elapsed_seconds`, `plex_repair_first_wait_seconds`,
  `plex_repair_first_wait_count`, `plex_repair_first_chunk_count` and `plex_repair_first_workers`;
- `plex_post_apply_seconds`, `plex_delayed_recheck_seconds` and `plex_scan_wait_seconds` (see
  [post-apply waits](full-auto.md#full-auto-plex-post-apply-waits));
- `plex_scan_wait_count`, `plex_scan_wait_probe_count`, `plex_scan_wait_shared_count` and
  `plex_settle_wait_seconds` (see [scan waits](full-auto.md#full-auto-plex-scan-waits));
- `plex_path_stable_wave_elapsed_seconds`, `plex_path_stable_wave_wait_seconds` and
  `source_recovery_preflight_seconds`;
- bounded per-window preparation durations.

**Provider retry follow-up.** Durable provider retry work is reported under
`provider_retry_followup`; it is independent of the confirmed file-write transaction and can be
drained through the existing due-retry operation without replaying completed writes. The terminal
follow-up summary uses indexed set-based path counts and never materializes the 10,000-row retry
listing during Full Auto finalization. The detailed queue remains available through its explicit
status operation.

**Confirmation and interfaces.** The confirmation dialog defaults on; API, MCP, and CLI callers
always supply the preview ID.

- Typed HTTP routes: `POST /v1/library/full-auto/preview` and `/v1/library/full-auto/execute`.
- MCP tools: `library_full_auto_preview` and `library_full_auto_execute`.
- The generic CLI: `beatneat automation call
  library.full_auto.preview|library.full_auto.execute`.

All three remote interfaces default to the saved `naming_template` and `path_update_mode`. A caller
may explicitly supply either or both fields to preview and must repeat the same values at execute;
the effective values and `naming_source` are bound into the confirmation ID. For example:

```powershell
beatneat automation call library.full_auto.preview --input `
  '{"paths":["D:\\Music\\track.mp3"],"naming_template":"{artist} - {title}.mp3","path_update_mode":"standardized"}'
```

## Parallel processing and bounded discovery

Committed writes whose inventory projection must resume expose `projection_pending_paths` instead of
being reported as absent. During `library.process`, fingerprinting and normal identification handle
up to three independent tracks; conditional Deep Research and retained artwork handle up to six
through shared provider rate limiters and short SQLite WAL transactions. This parallelism is
read-only; all file mutations remain ordered.

Deep Research fully enriches at most eight ranked recording candidates per track and has a
180-second elapsed budget plus a 45-second no-progress watchdog. A timeout is a visible retryable
failure and keeps already persisted evidence instead of leaving a run indefinitely active. When the
exact Cover Art Archive entry and filtered Apple catalog have no image, the same operation used by
MCP, HTTP API, CLI, and desktop performs a bounded deep search of other releases in the proposal's
MusicBrainz original-album group.

If the exact artist/album cue lacks a group identity, every transport uses a bounded MusicBrainz
search that accepts only the exact artist, exact album, and a non-collection release group before
checking its editions. If those are also empty, it follows only exact MusicBrainz `discogs` release
relationships and reads the public linked cover record. No new authorization or credential is needed
because discovery is read-only, and every transport receives the same candidates.

Incremental preview rendering and the graphical stage/duration display are desktop presentation
features; automation continues to receive the complete final ranked discovery in one deterministic
response. All four transports also share the 55-second discovery-service budget, bounded parallel
first wave, one-attempt interactive metadata policy, and 10-second preview-image ceiling.

If that budget is reached, the operation returns the safe candidates already validated and a
sanitized budget outcome rather than waiting for the desktop's outer timeout. Transport request
cancellation remains independently available.

## Missing fingerprints

**The missing fingerprints** (`library.fingerprint.missing`, writes the database). Arguments:
`paths` (only these files), `roots` (1-256 folders), `skip_folders` (overrides
`fingerprint_skip_folders`; `[]` skips nothing), `include_failed`, `limit` (one or more),
`count_only`. Result: `selected`, `skipped_by_folder`, `not_current_inventory`, `processed`,
`not_processed`, `by_state` (`ready`, `failed`, `blocked`, `error`), `fingerprinted`, `failures`
(up to 200, with the reason), `lane_waits`, `lane_wait_seconds`, `files_per_second`, `status`
(`completed` or `stopped`, `stop_reason`), `next_step`. Submit it as an operation run:

```json
{"operation": "library.fingerprint.missing", "arguments": {"skip_folders": ["Audio Books"]}}
```

The run reports its position (files done of the selection), stops between files on cancel, pause or
a drain, and a resume selects the files still missing. Each chunk is registered in the research lane
as `library.fingerprint` with its exact paths while it runs; a write of other files is admitted
beside it, a write of a chunk's file waits for that chunk, and a chunk a running write names (or an
unbounded write such as a resumed tranche job) waits for the lane. `library.fingerprint` itself
accepts all the named files.

**Older failures.** Every attempt records the fingerprint chain's version
(`FINGERPRINT_ENGINE_VERSION`, currently 2; `inventory_records.fingerprint_engine_version`,
migration 0090); a failure recorded before 0090 counts as older. `retry_outdated` (default: the
setting `fingerprint_retry_outdated_failures`, which retries under `automatic` and not under `ask`
or `off`) adds the `failed` files an older version failed, so each is retried once on the current
version; a failure on the current version is retried only with `include_failed` or by naming the
file. The result adds `retry_outdated`, `outdated_failures` (selected for that reason),
`engine_version`, `failure_kinds` (counts) and each failure's `failure_kind`. `library.identify`
and `library.deep_research` fingerprint such a file first (`refingerprinted_outdated`: `count`,
`fingerprinted`, `items`), and `library.process` fingerprints it again even when an
"unavailable" anchor made it researchable from its tags.

```json
{"operation": "library.fingerprint.missing", "arguments": {"retry_outdated": true, "count_only": true}}
```

## Batched writes and Plex albums

`library.genres.repair.execute` cuts its batches at folder boundaries (a folder
larger than `batch_size` gets batches of its own) and re-synchronizes a folder with Plex only once
every file of it in the run is written or left out; a batch reports `plex_deferred` (files held for
a later batch of their folder). The result's `plex_after` holds `held` (the files a stopped run
held, re-synchronized then) and `split_albums`: the written folders checked for same-folder splits
(`plex.check`'s `album_splits` whose next step is `plex.album_duplicates.consolidate.preview`) and,
under `plex_merge_split_albums_after_writes` = `automatic` (default), merged with scope
`same_folder` (`status` `merged`, `consolidated`); under `ask` listed (`status` `listed`, `groups`,
`next_step`; kept in `plex-split-albums.json` in the data folder for Home until merged); under
`off` not checked. Splits whose containers carry other artists or titles are counted
(`left_for_regroup`) and never merged.

## Files BeatNeat can't read

A failed fingerprint records why the audio cannot be read (`fingerprint_failure_kind`, with
`fingerprint_decoded_share`, the share of the expected length an error-tolerant decode covered):

| Kind | Meaning |
|---|---|
| `drm_protected` | Windows Media DRM (an ASF Content Encryption or Extended Content Encryption Object) or an MP4 with FairPlay-protected sample entries (`drms`, `sinf`, any `.m4p`). |
| `audio_all_zero` | The decoded audio is digital silence throughout, the frames' audio bytes are zero or one other byte value (a CRC and a leading Xing, Info or VBRI frame aside), or zero bytes (or one other value) fill an MPEG file from a first block of at most 64 KiB or 1 % of its audio bytes to its end. |
| `not_audio` | No audio stream, or text, a Windows program (`MZ`), a database or unknown bytes behind the tags. |
| `mostly_undecodable` | The error-tolerant decode covers less than half of the expected length. |
| `damaged_frames` | Anything else the fingerprint tool cannot read. |

The integrity audit (v9) reports the first four as fail findings with the same codes, so
`review.damaged_sources.list` lists them; the desktop shows plain words only.

- **`library.unreadable.list`** (read-only): `paths` (1-256), `kinds`, `limit` (1-1,000, default
  100), `offset`, `check_backups`. Each item: `path`, `kind`, `label`, `message`,
  `decoded_share`, `artist`, `title`, `album`, `duration_seconds`, `name_title`, `name_agrees`
  (False when the file name names another song than the title tag; such a file has no confirmed
  copy), `copies` (up to five: current files with the same artist and title and a ready
  fingerprint, the closest length first), `copy` (the confirmed one), `status` (`removable`,
  `no_readable_copy`, `name_tags_disagree`, `only_changed_copy`, `backup_better`) and, with
  `check_backups`, `backup`
  (`status`: `no_mirror_folders`, `no_better_backup`, `backup_better` with `copy` and `replace`,
  or `check_unavailable`). The result adds `by_kind`, `removable_count`, `outdated_failures` and
  `next_step` (`library.fingerprint.missing` with `retry_outdated` while older failures wait).
- **`library.unreadable.recycle.preview`**: `paths` (1-256), `copies` (a file's path mapped to one
  of its listed copies). Each file is `ready` or `refused` with `reason`: `not_unreadable`,
  `file_missing`, `no_readable_copy`, `name_tags_disagree`, `only_changed_copy` (the Sound
  workshop changed the sound of every readable copy: name one in `copies` if it may take the
  song's place), `copy_unavailable`, `copy_not_listed`, `backup_decodes_better`, `backup_check_unavailable`, `user_data_unreadable`,
  `user_data_target_not_in_plex`. The backup check uses `audio.replace_from_backup.preview`'s
  comparison for MP3 and FLAC; another format, or a file that decodes nothing, is compared by
  SHA-256 and an error-tolerant decode. The Plex user-data carry follows
  `duplicate_copies_carry_user_data` and the `duplicate_copies_user_data_*` settings. The
  `confirmation_id` binds the ready files, their copies (size and time), the carries, the
  settings and exact `companions` for recovery. Affected audio files list `companion_paths`.
- **`library.unreadable.recycle.execute`**: `paths`, `confirmation_id`, `copies`. The preview is
  planned again; each file's Plex rating, plays, collections and labels go to its copy
  (`duplicate_user_data_events`); then `library.delete` moves the files (Windows Recycle Bin, or
  verified managed recovery for network files) with their copies as playlist successors, each
  journal event naming `unreadable_run_id`, `unreadable_kind`, `unreadable_copy_path` and
  `duplicate_user_data_carry_id`. A file whose carry failed under `carry_or_refuse` is `kept`.
  Result: `run_id` (for `library.recovery.restore` with `run_ids`, which undoes the carries),
  `removed`, `failed`, `kept`, `not_ready`, `user_data_carries`, `playlist_carry`, `plex_rescan`,
  `restore`, `stopped`, `remaining`, `companion_completed` and `companion_failed`. The same
  run ID restores verified companion backups. Use the Windows Recycle Bin to restore local
  audio. An operation run stops between files.

```json
{"operation": "library.unreadable.list", "arguments": {"check_backups": true}}
```

`library.unreadable.list` also names `decode_failures`: the files the full-decode verification
could not decode at all, excluding files already listed here and files whose current
fingerprint succeeded. The full findings are available at
`library.decode_verify.findings`. `measurement_failures` includes current decoder failures
from tempo and key or mood when the scan could not inspect the file, the file is empty, or
the decoder explicitly found no audio. The same check applies to saved runs from 0.8.64.
Other measurement errors remain in their run results.

## Full-decode verification

The integrity audit is structural and bounded. Damage inside the audio frames (bit errors,
dropouts, a FLAC whose samples no longer match its MD5) shows only when every frame is decoded.
The full-decode verification decodes each file from its first frame to its last with ffmpeg, the
decoder of the duplicate quality analysis.

What a decode measures:

- the decoder errors (with CRC checks) and errors a minute; non-conformant frames are counted
  apart and are never damage;
- for a FLAC whose STREAMINFO carries an MD5 signature, whether the decoded samples match it;
- dropouts, and runs of exact digital silence of 10 ms to 1.5 s inside the music;
- the decoded length against the header's. `decoded_short` gives the missing seconds when
  the gap exceeds one second, including for an incomplete WavPack, Matroska or WebM file
  whose header still gives a length. The check uses the file's header each time.

`decode_verify_sensitivity` (`strict`, `standard`, `lenient`) judges each file `verified`,
`attention`, `damaged` or `undecodable` (ffmpeg decoded no audio). Each finding is said in plain
words. A check that was not completed (no ffmpeg, a crash, a read error) is no result and is never
stored.

- **`library.decode_verify.check`** (writes the database): `paths` (one or more Library files),
  `reverify`. Each result: `path`, `status`, `summary`, `findings` (`code`, `severity`, `text`),
  `measurement`, `source` (`stored` or `decoded`) and, for a damaged MP3 or FLAC, `next_step`
  (`audio.replace_from_backup.preview`). `not_stored` says why a file has no new result: its
  `status` is then the earlier result's, or null. A file changed since the Library scanned it
  gets no result and a `next_step` of `library.scan` with `roots` (empty) and `selected_files`,
  callable as given over MCP and HTTP: scan it, then check it. A file named more than once,
  however its path is spelled, is checked once. `measurement` is the one saved (a whole stream
  check another read made is joined to it). A named file outside the Library is checked; one that
  joins the Library while it is read is saved only when that row's header finding is the one it
  was judged with (else `rescanned`: check it again). A saved result judged with another header
  finding than today's integrity audit's is measured again, not served (review T1008t), as the
  full check does. A cache-only research operation: it runs beside any media write.
- **`library.decode_verify.audit`** (writes the database; best as an operation run): `mode`
  `missing` (default), `not_verified_since` with `since` (an ISO date) or `all`; `paths`, `roots`,
  `include_failed`, `limit`, `count_only`. Result: `in_scope`, `selected`, `already_current`,
  `failed_before`, `processed`, `stored`, `by_status`, `damaged_paths`, `failures`,
  `seconds_per_file_measured`, `share_pause_seconds`, `rejudged`, `header_recheck` (a changed
  integrity finding or a header an earlier check could not read),
  `next_step`. A header finding counts only while today's integrity audit stands behind it
  (review T1008s): one of an older audit version is no hint when a decode is judged, compared
  at a save or checked for a header recheck. Only `stored` files
  have a result. The others are counted apart: `not_completed`, `kept_earlier` (an earlier result
  stays), `unavailable` (not there) and `changed` (while it was read); in `by_status` also
  `needs_scan` (the file changed since the Library scanned it), `superseded` (the Library row
  changed or left while the file was read, or a read of the same bytes that overlapped found
  more) and `not_saved` (the sensitivity kept changing). `unsaved` counts the measured files not
  saved, by reason: `needs_scan`, `rescanned`, `left_library`, `kept_more_cautious`,
  `newer_result`, `not_current` or `not_saved`. `by_status` and `damaged_paths` count the
  verdicts saved. Chunks of 64 files are each admitted to the research lane as a
  `library.decode_verify.check` of their paths; results are saved every 8 files.
- What counts as done (`processed`):
  - A file whose result is saved, whose decode failed, or of which a newer result came first.
  - Not a file left unsaved for a cause of its own: not there, changed, needing a scan, scanned
    again or gone from the Library meanwhile. Continue checks it again, in up to 3 runs
    (`unread`: the tries of each); then it counts as done. Only the tries of files the part can
    still choose are carried: a file made current meanwhile, or out of scope, frees its slot.
    At most 10,000 files are tracked,
    and a count short of its tries never gives way to a new file: at that limit the run stops
    taking new files and pauses (`read_again`), and Continue settles the tracked files first.
  - While such files are left (`read_again` counts them), the run ends `paused` with
    `stop_reason` `read_again` instead of completed, and `next_step` says to Continue (and to
    scan the Library first for the files that changed since it was scanned).
  - Not a decode Cancel cut short.
  - `skipped` lists the files Continue leaves out: a failed decode (also one that keeps its
    earlier result) and a file tried 3 times (the latest 10,000).
- Each saved result carries the run's key (`run`) and the keys of the runs that counted the
  same bytes (`runs`). Every later save of the same bytes keeps them (a named Verify, another
  run, the glitch check alone), and a file a run counts because a more cautious or newer result
  came first is credited to it too. A save of other bytes starts again. Past 4 keys only those
  of finished operation runs (completed, failed or cancelled) give way; a run that is paused or
  can still go on keeps its key, up to 16 keys in all. The run's position (`checkpoint`: `run`,
  `started_at`, `processed`, `skipped`, `unread`) is saved in the operation run's result in the
  same transaction as each batch and its credits (a credited file is counted in it), so a run
  interrupted by a crash or a restart goes on from what it saved.
- Continue uses the paused run's original arguments, chooses again from the saved results and
  leaves out the files the run counted (by its key, whatever the clock says) and the `skipped`
  files. A file counts for the run only while the Library has the bytes it counted: one whose
  bytes changed during the pause is checked again (review T1008o). Before a credit spares a
  file, Continue checks the file on disk: one changed since, even before a rescan, or one that
  cannot be found stays to do and is read (review T1008p). Every credit that would make a file
  count as current is checked, also one the mode's filter left out, so in every mode a changed
  file is read and needs a scan (review T1008q). The check takes one file at a time on one
  helper thread, sees Pause and Cancel within a quarter second and reports its numeric progress
  (review T1008r). A file that does not answer within 10 seconds pauses the run with
  `share_unavailable` (and `share_not_answering`), for Continue only; no file is read in that
  part. Only the run's own check pauses it (review T1008s): while the helper is still blocked
  on another check (another run's, or an earlier file's), no second helper starts, and a file
  it cannot check is read normally instead (the read checks it). `CREDITS_ACROSS_PARTS` is for
  testing only: without credits, "Every file again" reads
  its first files again after each pause. Only a position without a
  run key (an earlier release's run, or one interrupted before it saved) leaves out the current
  results stored since its start instead; those files are then counted for the run that goes
  on.
- The run's totals count distinct files (review T1008p). The position's `processed` counts the
  credits that still apply and the `skipped` files, never more than `in_scope`.
- A part after Continue gives `run_totals` (review T1008q): the run's totals per file over all
  its parts, `files`, `by_status`, `not_fully_checked` and `glitches` (in mode `stream_only`,
  `by_status` gives the walks' states). Each file counts once, by the result it has now, so a
  file checked again with new bytes replaces its earlier verdict. Both desktop paths show these
  totals ("Verified N files" never exceeds the scope); the part's own fields stay the part's.
- Review T1008r: `run_totals` also gives `in_run`, the files of the run over all its parts (its
  own denominator; `in_scope` stays the part's), and `changed`, the files it counted whose file
  on disk changed since (left out of the rest). Review T1008s: `in_run` counts every path that
  entered the run: each file a saved result names it for, whatever its bytes now, and the
  part's selection and `skipped` files. Both windows show the run's totals also when
  the last part had nothing left; "nothing to do" means the run as a whole checked nothing.
- Review T1008t: `run_totals` also gives `unchecked` (only when there are any): files the run
  counted before that this part could not check on disk (the check met a busy helper) and then
  did not read or walk again (the limit, a Cancel or a failed read came first). They are still
  to do, apart from `changed`, and never counted in `files`. A file counts as checked again only
  after this part read or walked it, or confirmed it on disk. `next_step` says so ("not counted
  as checked yet"), and both desktop summaries never count such a file.
- A run that ends with files changed since the Library scanned them says to scan them in
  `next_step` (also once their tries are used up).
- `not_found` (0.9.9) counts the audio files of the chosen scope the last scan did not find because
  their drive, share or folder did not answer, and `scan_errors` those it could not read. No check
  opens either, so "every file has a result" holds only when both are 0.
- `gone` (0.9.9) counts the files somebody deleted or moved: a complete scan could look into their
  folder and they were not there. Nothing is left to check, so they stand against no "every file".
  A file BeatNeat itself removed or renamed is in none of the three.
- The limit is per part (0.8.64, review T1008n): each Continue checks up to `limit` more files,
  the run's original limit (`limit` in the result; `next_step` says "Continue checks up to N
  more files"). What the run counted, `skipped` and `unread` only spare work: a file counted
  before a pause may be read once more, which costs time, not correctness. "Every file again"
  (`all`) keeps its credit too, so Continue does not start again from the top. A run stopped at
  its limit's boundary, with files left past it, says how to Continue too.
- `mode` `stream_only` (0.8.64) is the glitch check alone: it walks the frames of each MP3 whose
  current result is a whole decode without a stream check, and decodes nothing. `workers` (1-8,
  default 2, at most `nas_read_lanes`) is how many files it reads at once; it is accepted only with
  this mode. The decode's verdict and findings stay as saved; the walk can add only the glitch
  finding or the note that it covered part of the stream, and studies no checksums. No result is
  judged again, and `count_only` writes nothing (in every mode). MP3s due for the checksum check
  are left to the other modes, and so are those whose decode has findings judged under another
  `decode_verify_sensitivity` than the chosen one (`waiting_for_full_check` counts them: the next
  decode run judges them again). A result with nothing found is saved under the chosen
  sensitivity. Result: `in_scope`, `selected` (with `count_only` also `also_due_for_decode`: of
  them, those the default mode decodes again), `waiting_for_full_check`, `processed`, `stored`,
  `by_status` (the states of the walks saved; `unavailable`, `unreadable`,
  `not_a_plain_file`, `changed_since_scan`, `changed_during_check` for files that got nothing;
  `waiting_for_full_check`, `not_saved` and `superseded` for walks not saved, with the reason in
  `failures`), `glitches` (as saved), `bytes_read`, `failures`, `worker_processes`, `status`,
  `stop_reason`, `paused`, `retry_on_continue`, `read_again`, `attempted_through`, `skipped`,
  `unread`, `unsaved`, `run` and `deferred` (the files left waiting, up to 5,000, for
  information).
- Saving a walk (`stream_only`): a walk is saved only while the file's Library row is still the
  walked bytes', and only beside a decode judged with the Library row's header finding. An MP3
  whose header finding changed since its decode is left to the full check, which decodes it
  again (`waiting_for_full_check` counts it). A file counts as done once its walk is saved, or
  once a full check walked it meanwhile. A walk refused because a newer decode of the same bytes
  without a stream check came first (`newer_decode`) settles nothing: the file is walked again.
  A walk with no result of its bytes left (the file changed while it was walked, and a check of
  its new bytes saved first) is not counted either: `changed_during_check` in `by_status`.
- Continue and retries (`stream_only`): Continue chooses again from the saved results, so it
  takes every file left waiting once a decode run judged it, however many. It leaves out the
  files this run saved and the `skipped` files; a Verify during the walk is joined, not waited
  for. One that could not be read, or that changed or left the Library meanwhile, is read again
  by Continue in up to 3 runs (`unread`), then counts as done and is `skipped`. While such files
  are left, the run ends `paused` with `stop_reason` `read_again`. One left waiting or not saved
  is counted once, when it is saved.
- Walks checked on disk (`stream_only`, review T1008r): Continue first checks on disk each walk
  this run saved, as the full audit checks its credits (with the credits on or off). A walk
  whose file changed since is never counted as current: it is walked again first (it then
  needs a scan, and the run pauses with `read_again`), and `run_totals` leaves it out
  (`changed`). A run that ends with such a walk says to scan in `next_step`. A walk of bytes the
  Library no longer has (scanned again since) is left out of `run_totals` too, and `next_step`
  says that the MP3 needs a Full decode check first (review T1008s). Both desktop summaries
  show the service's `next_step` (a scan first, a Full decode check), never "nothing to do"
  for a run with such files.
- The share (`stream_only`): when the share cannot be reached the result is `paused` with
  `stop_reason` `source_unreachable` and `unreachable` (`roots`). An operation run is stored
  paused and resumed when the share answers, and the files the outage left unread
  (`retry_on_continue`) are read first. 8 unreadable files in a row on a share that answers
  pause it with `share_unavailable`, for Continue only, which reads them again.
- The weekly deep check-up runs the glitch check alone after the decode and counts an MP3 both
  take once; one whose decode failed counts as done once it is walked, in the progress and the
  checkpoint. Its count includes the MP3s waiting for a decode run: its own runs first and
  judges them again, also when no file is due for a decode. It counts a file once its result is
  saved. The stage is not complete while files it took are left unsaved, and its files stay to
  do. Its item is then `unavailable`, with `saved` (the results it saved), a `summary` and a
  `reason`:
  - `needs_scan`: a file changed since the Library scanned it. The summary says to scan the
    Library again.
  - `waiting_for_full_check`: walks wait because the sensitivity changed while it ran, or
    results were not saved because it kept changing.
  - `not_read`: a file not there, not readable, or changed, scanned again or gone from the
    Library while it was read.
  - `superseded`: a file that kept a result another check saved while it was read (the stage
    saved none of its own). This includes a walk refused because a full check walked the file
    first (`not_current`) or a newer decode without a walk came first (`newer_decode`).
  - `not_completed`: a decode that was not completed (also one that keeps an earlier result),
    unless the walk that follows saved that same file. A saved walk clears only its own file's
    reason, for every file (not only those the result lists in `failures`), and only when the
    stage saved that walk itself.
  - `checked_elsewhere`: files it counted were checked by another run (or left the Library)
    before it reached them. The stage counts only its own saves, so it is not complete
    (review T1008o). Each file counts once across the decode and its walk.
  - The check-up keeps each file-reading stage's count with the Library's generation
    (`checkpoint` `generations`). When files joined, left or changed since, the stage is
    counted again before it runs and judged on the new count; its item says "The library
    changed since this check-up counted, so it counted again." (`recounted`, kept in the
    checkpoint so it survives another pause).
  - The Full decode check's stage also counts again when Continue finds more due than the rest
    of its count (a file it counted is due again, for example after a finding about its
    header). It completes only when the generation held while it ran and nothing is due at its
    end; otherwise it stays incomplete (`library_changed`) and Continue counts it again.
  - Review T1008r: the stage is judged against the generation its count holds for, so a change
    just before it starts counts too. A stage that ends `library_changed` pauses the check-up
    (`paused`, `stop_reason` `library_changed`, Continue only). The third such end in a row
    completes it instead (`reason` `library_kept_changing`): its summary says the library kept
    changing, and `not_read` lists up to 20 of the files it did not read. Review T1008s: the
    generation is compared before an incomplete stage ends, so a Library that shrank while the
    stage ran pauses it too; `not_read` leaves out a file the check-up read that became due
    again (its result is saved after the check-up's start, `checkpoint` `started_at`).
  - A stage that completed is reused within the same check-up: a file that joins the Library
    after that waits for the next check-up.
  - The item says only what the stage saved, never other files' current results. It is marked
    `incomplete`, and the check-up's Continue runs that stage again (it reuses completed stages
    only).
- **`library.decode_verify.findings`**: `statuses` (default `damaged`, `undecodable`), `limit`
  (1-1,000), `offset`. Result: `items`, `total`, `summary` (`in_scope`, `current_results` (the
  files with a result about their current bytes), `verified_current` (those decoded to their end
  and checked whole), `not_fully_checked`, `by_status`, `damaged`, `undecodable` (of the damaged,
  those that can't be decoded), `changed_since_verified`, `never_verified`, `scan_errors` and
  `not_found` (files outside the scope: the last scan could not read them, or could not reach their
  folder), `gone` (files that are no longer there; nothing to check),
  `oldest_verified_at`, `newest_verified_at`) and `labels`. An item due for another header check has
  `header_recheck` (true) and `header_recheck_note`. The next check measures it again.
  The desktop marks it "(awaits a header recheck)". Before
  0.8.64 `verified_current` was every current result,
  also of a file that can't be decoded. `decoder_missing` is still accepted in `statuses` and lists
  nothing: it was a file earlier releases checked without ffmpeg.

Results are kept by file identity (`decode_verifications`, migration 0101): a result is current
while the Library row's size and modification time are the ones it measured. A repeat check
also takes [files due for another measurement](../business-logic/full-decode-verification.md#which-files-are-checked-again).
These include Verified WavPack, Matroska and WebM results from `decode-verify-v1` or
`decode-verify-v2` missing both `codec` and `header_seconds`. A targeted recheck changes
`verified` to `undecodable` only after two matching decodes on a readable file at the
Library size and modification time. Otherwise the earlier result stays due and
`not_stored` or `failures` gives the reason.

A changed sensitivity judges the stored measurements again without a
decode, when a run of `library.decode_verify.audit` starts (not with `count_only`).
`library.decode_verify.findings` writes nothing: it shows those results judged under the chosen
sensitivity in memory (`rejudged` says how many), so no read changes a verdict or a hold. It
reads its page, total and summary from one snapshot. Each item's `sensitivity` is the one of its
verdict and `saved_sensitivity` the one it is saved under. A run saves a result judged again
only while it is exactly the row it read; only the glitch check alone's addition is merged.

A saved verdict is always judged under the sensitivity chosen when it is saved (0.8.64). Each
save of `library.decode_verify.check` and `library.decode_verify.audit` reads the chosen
sensitivity in its own transaction, under SQLite's write lock (the settings are in the same
database). A run that started under another sensitivity saves nothing judged under it: its
judgement made again stops, its decodes are judged again under the chosen one before they are
saved, and the run goes on under it; its result's `sensitivity` names the one it saved under. Two
runs that overlap under different sensitivities therefore cannot save a verdict of rules no
longer chosen, or clear a hold the chosen rules keep, whatever order they save in. A save is
tried again at most 5 times, and after Cancel or Pause once; then its files stay to be checked.

Each decode result is saved against what its check saw of the file immediately before it read
it: the Library row (size and modification time) and the saved result (a fingerprint of the
row). No clock orders two checks. In the save's transaction:

- The Library row must still be the one seen (else `superseded`: scanned again, or left the
  Library) and about the measured bytes (else `needs_scan`). The header finding judged with the
  result is that row's. A file an audit chose from the Library is saved only while it is still
  there; a named file outside the Library is still measured, and one that joined the Library
  meanwhile is saved only with that row's header finding (else `rescanned`).
- A saved result unchanged since the read began is replaced.
- A result of the same bytes saved meanwhile means the two reads overlapped. Each is first
  joined with what the other learned (a whole stream check, and the study of its checksums),
  then judged. The more cautious verdict stays (damage, then worth a look, then verified), so a
  healthy result never clears damage or its hold, and a read that could not walk the stream
  never erases a checksum study the other completed. Damage found apart from the checksums
  always stays.
- The same file twice in one save is settled against its first entry, as it was joined (a whole
  stream check the first entry gave it stays).
- A result's fingerprint leaves out the runs that counted it, so a credit alone never makes a
  read look overlapped, and a judgement made again across a credit is saved.

`decode_verify_workers` (machine-local) decodes that many files at once in the shared worker
pool. `decode_verify_share_pause_ms` (machine-local) pauses after each file on a network share.

Where the findings go:

- `review.damaged_sources.list` adds `decode_damaged` (the files the decode found damaged that the
  integrity audit does not list); Review's **Damaged files** list (the filters rail's Other
  lists) shows them with "Full decode:" lines.
- Under `decode_verify_damaged_files` = `hold` (default) `review.approve_all` skips them
  (`skipped_damaged_sources`) and Full Auto leaves them (`source_recovery_required`, classification
  `decode_verify`).
- Home's health shows "12 files failed the full decode check" with Show files; Analytics' Health
  tab has the "Full decode check" figure.
- `audio.replace_from_backup.preview` accepts a copy of a FLAC with an MD5 mismatch that matches
  its own signature (`library_md5`, `md5`, `plan.md5_before`), even when neither decodes with an
  error.

`audio.replace_from_backup.preview` decodes each file and its copies whole. Submit it as an
operation run (`operations.runs.submit`) for more than a few files: it counts the files and stops
between two of them. A stopped comparison has no `confirmation_id`. `audio.lossless_repairs.undo` can
run the same way; Continue leaves the files already put back alone.

`audio.replace_from_backup.execute` compares the copies again before the first write. That counts the
files, too. Cancelled there, the result has `cancelled` and every file is `not_started`; the
confirmation stays good while the files, the copies and the settings stay the same.

```json
{"operation": "operations.runs.submit", "arguments": {"operation": "library.decode_verify.audit", "arguments": {}}}
```

## Deep Research

`library.deep_research` researches the requested tracks in six parallel lanes under the unchanged
process-wide provider rate limits (one track at a time before). Copies of one song and exact
duplicate audio share a lane and run back to back, so later copies reuse the first copy's lookups.
Results keep the request order.

**The per-track budget.** Each Deep Research track's 180 s budget charges only active research. Time
queued for any of these is excluded and is never a stall:

- a shared provider rate-limiter slot;
- another lane's identical in-flight request;
- the client's retry back-off;
- the MusicBrainz outage wait.

A request that stops responding still ends the track after 45 s, and a 540 s wall-clock ceiling ends
any track.

**Waits and timeouts in the result.** Every Deep Research item adds:

- `limiter_wait_seconds`: seconds queued for shared rate limits;
- `timed_out`: a per-track safety limit ended it; the track stays `failed_retryable`.

The `library.deep_research` result totals them as `deep_research_limiter_wait_seconds` and
`deep_research_timeouts`, the same fields `library.process` reports. The saved run summary ends with
`Timing: … s elapsed, … s active research, … s queued for shared provider rate limits.`, and a
timeout summary names the limit it hit.

**Discogs and repeated MusicBrainz reads.** Deep Research asks Discogs only when it can still add
proof and shares repeated MusicBrainz reads; proposals, markers and lookup jobs are otherwise
unchanged. This holds on every surface: `library.deep_research`, `library.process`, Full Auto
preparation and the proposal rechecks. A catalog-only proposal whose Discogs album master lists the
song within 3 s of the file carries:

- *Discogs master tracklist confirms the song and length v1* in `query_summary`;
- the edition *Catalog-only album · Discogs tracklist confirms · Review required* in
  `review.candidates.list`;
- a `discogs_master_tracklist` evidence item in `review.dossier.get`.

It remains review-only. No request or response schema changes.

**Original-album chronology.** Deep Research exhausts bounded artist-constrained and title-only
recording cues until it proves a non-compilation original-album chronology or exhausts all
alternatives. Older limited MusicBrainz chronology caches are invalidated by cache generation.
Collection-titled structured web results are never proposals.

**Catalog cross-checks.** The operation cross-checks structured Wikidata and Apple track-catalog
relationships, so an exact independent album match can replace an opaque compilation context. A
web/catalog-only album must also pass an exact online MusicBrainz artist/title classification as a
primary Album with no Compilation, Soundtrack, Live, Remix, DJ-mix, or Mixtape/Street secondary
type; unknown or ambiguous classifications remain unresolved. Both positive and negative
classifications are cached by normalized album cohort.

**Ambiguous names and release credits.** Short ambiguous catalogue names such as `Gold` require this
structured proof, while allowing a genuinely primary artist album with that title to pass once the
exact release group confirms it. The operation also retains MusicBrainz release-level artist credit
and rejects Various Artists albums even when an incomplete release group omitted its Compilation
type. A release credited to an unrelated artist is also rejected, preventing songwriter,
cover-artist, and unrelated-album contexts from becoming the recording artist's original album.

**Singles and EPs.** When no artist album can be proven, an official non-compilation artist
Single/EP may provide the truthful original-release context and exact artwork identifiers rather
than falling through to a retrospective. If MusicBrainz has fragmented the original single away from
the best duration-matched recording, Deep Research performs a bounded exact artist/song
release-group search, rejects compilation groups, and ranks eligible Single/EP groups by
first-release date. That group identity flows through desktop, HTTP, MCP, and CLI and gives artwork
discovery an exact Cover Art Archive target.

**Search order and stale proposals.** The indexed recording-search response's release-group types
prioritize likely artist-album dossiers before compilation-only alternatives; the complete dossier
remains mandatory before selection, so this request-order optimization does not lower the evidence
threshold. Chronology/proof version changes invalidate stale proposals before they can remain ready
or be approved through desktop, CLI, HTTP, or MCP. It includes a sourced original album release date
when available.

**Dates.** `review.queue.list` exposes current and proposed dates, and `review.apply.preview`
includes the approved effective date in the exact manifest. MCP, HTTP, and CLI all use the same
durable date authority as the desktop UI.

**Sourced genres and credits.** The same dossier, queue, and Apply preview documents carry sourced
genre, composer, producer, and publisher values, with identical durable authority across all
transports. MusicBrainz and structured album genres are normalized into stable display spelling and
resolved with release evidence ahead of recording evidence.

- A directly sourced subgenre can refine its broad parent.
- Strong same-album proposal consensus can fill a missing value.
- Artist consensus can only refine a compatible broad parent and never overwrite an unrelated
  release style.

This keeps an artist's catalog consistent without pretending that every album has one genre. Each
choice carries an evidence summary; genre is never guessed from the filename.

**Artwork renditions.** Artwork discovery exposes the decoded pixel size of each safe rendition. If
an original exceeds the decoder's safe dimension/pixel envelope, fetch and Embed use the already
validated provider rendition; a candidate without a safely decoded rendition fails closed. Desktop,
MCP, API, and CLI share this selection behavior.

**The filename fallback.** After every bounded recording query and enrichment path is exhausted, an
explicit `Artist - Title` filename may produce a review-only fallback. Its provider label
distinguishes **Filename only** from **Filename + duration**, its confidence remains conservative,
and its Evidence reports local/reference duration agreement or the absence of a usable reference.
Retryable provider outages remain unresolved so a temporary network failure is never converted into
filename confidence.

**Field locks.** `review.approve` accepts `lock_filename`, `lock_title`, `lock_artist`,
`lock_album`, `lock_date`, `lock_genre`, `lock_composer`, `lock_producer`, and `lock_publisher`. A
true value snapshots the current ID3 field; otherwise the sourced proposal is used and a missing
optional proposal preserves the current frame. `lock_filename` independently preserves the current
basename while still permitting a configured album-folder move.

**Approvals that call for an album recheck.** An explicit approval of a missing, collection-like, or
obsolete album proposal is accepted and returns `album_recheck_recommended: true`; the caller
selected the exact candidate and field-lock values. `review.approve_all` remains conservative and
skips those rows plus explicit filename-identity conflicts. Desktop exposes the same optional
recheck as **More > Recheck Selected Albums**, while API, CLI, and MCP clients can use
`library.deep_research` for exact paths or `review.original_albums.recheck` for the current queue.

**Frozen values.** These exact effective values—not merely checkbox state—are frozen into the
approval consumed by Apply. When all changed fields are locked, the resulting `review.queue.list`
item projects those durable current values and reports `effective_change_state: "no_changes"`.

After Apply, the immutable approval remains the authoritative proposal projection even if its
provider candidate held older metadata; callers see the values actually written rather than a
superseded candidate. The state survives process restarts and is identical through MCP, HTTP API,
CLI, and desktop clients.

<a id="research-completion-0794b"></a>
## Research completion pass

Groups 32-39 of the Various Artists processing left 1,058 rows (12.4%) without a candidate for
transient reasons:

- a provider temporarily unavailable with its deferred provider jobs left queued (MusicBrainz HTTP
  503 answers opened the shared circuit breaker, which then blocked 4,859 lookups);
- the per-track safety budget;
- a network failure (IncompleteRead);
- a stale fingerprint ("requires a current fingerprint for duration proof").

Nothing came back to those rows, and reviewers found the evidence for 687 of them by hand. The
behavior by area follows.

**`library.deep_research` (and its operation runs).** After the lanes:

1. Each new Deep Research outcome carries a `summary_kind`. The pass uses it together with
   the disposition and candidate count. The summary itself is for display.
   - `answer` requires no retry.
   - `provider_unavailable` means a temporary outage left no candidate.
   - `budget_timeout` means the track reached its time limit (`timed_out`).
   - `network_failure` includes an incomplete read, dropped connection or transport failure.
   - `stale_fingerprint` means a current fingerprint is needed. The pass reports
     `missing_fingerprint` when the row was never researched.
   - `fingerprint_refresh` asks for a fresh fingerprint. With `provider_unavailable_refresh`
     the pass checks the fingerprint and also retries the deferred provider lookup.
2. Stale and missing fingerprints are generated first with the fingerprint service
   (`library.fingerprint`'s fpcalc). A flagged fingerprint is generated again and, when the fresh
   one equals the stored one, only its time is recorded and the row is not researched again
   (`fingerprint_unchanged`).
3. The pass then waits until the shared circuit breakers of the providers research asks (MusicBrainz
   or its mirror, Wikidata, Apple, Deezer, Discogs) are closed, at most
   `deep_research_completion_wait_seconds` (600), stopping when the run is cancelled or paused.
4. It researches every deferred row once more through the same lanes. When the wait ends with a
   breaker still open, nothing is researched into it: the rows are `still_deferred` with the open
   breakers named.

**Arguments.** `complete_deferred` (true / false) overrides `deep_research_complete_deferred`
(`retry_once` default, `off`) for the call.

**Result.** `completion` holds:

- `deferred` (path, first reason);
- `completed_after_deferral` (paths now with an answer);
- `still_deferred` (each `path`, `reason`, `first_reason`, `retried`, `detail`);
- `fingerprinted`, `fingerprint_unchanged`, `waited_seconds`, `open_breakers`, `cancelled`;
- `counts` (`deferred`, `retried`, `completed_after_deferral`, `still_deferred`, `fingerprinted`,
  `fingerprint_unchanged`, `by_reason`).

A retried item is replaced by its new outcome and keeps the first one in `deferred_first` (`reason`,
`disposition`, `run_id`, `candidate_count`, `summary`, `limiter_wait_seconds`, `timed_out`);
`deep_research_limiter_wait_seconds` counts both passes. With `off` there is no completion pass (no
`completion`). A stop during the pass (`operations.runs.cancel` / `.pause`) leaves the rows not yet
retried with their first outcome; the call's own `cancelled` still says whether a track was left out
of the first pass.

**`library.deep_research.deferred` (read-only).** It lists:

- the rows whose current Deep Research run is incomplete for one of those reasons
  (the run of the file's current size, modification time and fingerprint). The audit uses
  the saved kind alongside the status and final disposition. Only older rows without a
  kind still depend on the wording of the summary.
- the rows whose fingerprint went stale after research (`stale_fingerprint`: no current fingerprint,
  the latest run named);
- for named `paths`, also their rows without any fingerprint (`missing_fingerprint`).

A flagged fingerprint confirmed after its run is no longer listed. Rows a reviewer approved and gone
files are left out.

- Arguments: `paths`, `limit` (1-5,000, default 500), `offset`.
- Result: `items` (each `path`, `reason`, `run_id`, `finished_at`, `status`, `disposition`,
  `resolver_version`, `summary`), `count`, `counts`, `truncated`, `cancelled`, `next_step`
  (`library.deep_research` with all the page's paths), `media_changed` false.

**AI evidence for hard tracks (`library.ai_research_report.*`, `library.cover_reading.*`).**
Both are off until their provider is chosen (`ai_research_report_provider`,
`ai_cover_reading_provider`), and both are evidence only: they write their own tables (answers and
spend), never a file, a tag, a cover, a Review decision or Plex.

- `library.ai_research_report.run`: a cited research report on each hard track (a current research
  run that did not fail, waiting in Review with a lead under `research_hard_track_threshold` as
  `research_confidence_routing` compares it, the lowest scores first; with `ai_evidence_tracks` =
  `in_review_and_unresolved` also every track research proposed nothing for), or on the named
  `paths`. Claude searches the web
  (`web_search_20260209`, or the basic search on Claude Haiku 5.5) at most
  `ai_research_report_searches_per_track` times; Ollama has no web access. A source counts only when
  the provider's own search returned it and it is eligible. Deezer URLs are excluded. A report
  that cites only Deezer is uncited.
- `library.cover_reading.run`: what each hard track's (or named track's) embedded front cover says,
  read by an Ollama vision model or Claude. Readings are stored by the picture's SHA-256.
- `library.ai_research_report.list` and `library.cover_reading.list` (read-only): the stored answers
  of named tracks, with the exact text that was sent. Reports include `citation_exclusions` with
  each excluded URL and its reason.
- `library.ai_evidence.spend` (read-only): this month's requests, tokens, searches and cost per
  feature against the caps.

Gemini grounded research is available only for the selected proposal in desktop Review. The
one-time result is excluded from `library.ai_research_report.list`. Its request usage and cost
are included in `library.ai_evidence.spend`.

Runs: as operation runs (`operations.runs.submit`) they stop between tracks (Pause, Cancel) and
Continue runs them again; an answered track or picture is skipped without sending anything, and
`refresh` asks again. A paid request starts only while this month's and this run's remaining
budgets each cover the per-item cap; otherwise the run ends with `stop_reason` `budget_month` or
`budget_run`. A refused key, an unknown model or an address that is not allowed ends the run at
once (`provider_key_refused`, `provider_model`, `provider_endpoint`); another failure is recorded
and asked again by the next run.

- Arguments (runs): `paths`, `limit`, `refresh`, `count_only` (counts and gives
  `estimated_cost_ceiling_usd`; sends nothing).
- Result (runs): `selected`, `asked`, `cached`, `answered`, `unreadable`, `refused`, `failed`,
  `skipped` (covers), `over_item_cap`, `cost_usd`, `tokens`, `budget`, `stop_reason`, `message`,
  `cancelled`, `items`.

Terminal example:

```text
beatneat automation runs submit library.ai_research_report.run --input "{\"limit\": 20}"
```

**MusicBrainz HTTP 503 (`musicbrainz_503_backoff`).**

- `slow_down` (default): a 503 from musicbrainz.org or the configured mirror halves the shared
  MusicBrainz limiter's rate for 60 s (a 503 inside that window halves it again, down to an eighth
  of the configured rate). Then the rate climbs back by a tenth of `musicbrainz_requests_per_second`
  every 10 s, never above it (nor above 1/s on musicbrainz.org). The request is retried per its
  retry policy (Deep Research's own outage waits included), and the 503 counts toward the shared
  circuit breaker only when it arrives inside a slowed window.
- `breaker`: every 503 counts at once, as before.

Other statuses, network errors and other providers keep the breaker rules. `system.activity`
`provider_limiters[].slow_down` shows the state.

**Circuit breakers (`breaker_failure_threshold`, `breaker_max_cooldown_seconds`).** Every provider's
shared breaker opens after this many consecutive retryable failures (2) and cools down 45 s,
doubling per further opening up to the maximum (300 s). A change reaches the breakers already built
whenever a provider client is built with the current settings or the automation service loads them;
a running cooldown longer than a new maximum is shortened to it.

**Deep Research outage wait (`deep_research_outage_wait_seconds`).** One track waits out provider
outages for at most this long in all (180; at most three waits) before its provider jobs are
deferred; 0 defers at the first outage. One wait lasts the shared breaker's cooldown plus a second,
at most 150 s or a third of a longer total.

Terminal example:

```text
beatneat automation call library.deep_research.deferred --input "{\"limit\": 200}"
```

## The accuracy report and refit

The accuracy report measures the evidence confidence against the decisions people made in
Review: how often the proposals it called confident were right. The refit fits a new confidence
model on those decisions. A refit is applied only when you confirm it, and Undo brings back the
model from before.

Neither reads or writes a music file; both work on the database only. The desktop shows the same
report and refit on Analytics' **Accuracy** tab (see
[The accuracy report](../user-guide/the-desktop-app.md#the-accuracy-report)).

| Operation | Effect | Arguments | Main result fields |
|---|---|---|---|
| `library.accuracy_report.run` | Stores one report | none | `stored`, `stopped`, `report` |
| `library.accuracy_report.latest` | Read-only | none | `report`, `reports`, `refit`, `last_refit`, `model`, `schedule`, `settings` |
| `library.accuracy_report.history` | Read-only | `limit` (1-120, default 24) | `items`, `count`, `limit` |
| `library.evidence_confidence.refit.preview` | Stores a waiting preview | none | `confirmation_id`, `model`, `current_model`, `model_facts`, `current_model_facts`, `examples`, `before`, `after`, `improves`, `expires_at` |
| `library.evidence_confidence.refit.execute` | Makes the new model active | `confirmation_id` | `operation_id`, `model`, `previous_model`, `model_facts`, `refresh`, `undo` |
| `library.evidence_confidence.refit.undo` | Makes the model from before active | `operation_id` | `undone`, `undone_model`, `model`, `model_facts`, `refresh` |

A model's name is an internal identifier. To show a model to a person, use its facts instead:
`model_facts` and `current_model_facts` give `decisions` (how many it was fitted on),
`fitted_at` (empty for the shipped model) and `shipped`. `last_refit` in
`library.accuracy_report.latest` gives `fitted_on` and `fitted_at` the same way.

### Run and read a report

Submit `library.accuracy_report.run` as an [operation run](servers-clients-and-runs.md#operation-runs)
for Pause, Continue and Cancel. A Continue reads the decisions again from the start, then goes
on after the last batch it counted; a Cancel discards that position. Nothing is stored before the
report finishes.

What a report measures:

- **The window.** The decisions of the last `accuracy_report_window_days` (30 by default). Each
  decision counts against the research proposal that was current when it was made. Full Auto's
  own approvals do not count.
- **The decisions.** Accepted, kept as they were, corrected and held.
- **The bands.** The confident and the other bands of the whole proposal, then by field (title,
  artist, album, date, genre) and by kind of evidence.
- **Each line.** Its count, accuracy, 95 % Wilson interval and status: `too_few` under 30
  decisions, else `behind`, `near` or `on_target`.
- **The target.** The confidence threshold (`research_confidence_threshold_percent`) under the
  evidence confidence routing, else 95 %.
- **The suggestion.** `falls_behind` and `refit` say whether the report suggests a refit, and why.
  A report never refits.

`library.accuracy_report.latest` returns the newest report and how many are stored. It adds the
standing refit suggestion (while the model it measured is still active), the last applied refit,
the active model, when the next report runs and the report settings.
`library.accuracy_report.history` lists the stored reports, newest first, each with its confident
band, for a trend.

### The monthly schedule

The automation server makes a report once a month while `accuracy_report_schedule` is `monthly`
(the default; `off` makes reports only on request). It runs on `accuracy_report_day` (1-28, the
1st by default) at `accuracy_report_time` (local time, 04:00 by default). A time the server missed
runs soon after it next starts.

The scheduled report is an operation run like any other. It never starts while the server drains
or while another report runs, and it never refits.

`accuracy_report_refit_rule` decides when a report suggests a refit:

- `interval_below` (default): the whole 95 % interval of the confident band is below the target;
- `estimate_below`: the confident band's measured share is below the target;
- `never`: the report measures without suggesting a refit.

These settings are in Settings > Identification and research > Research, under **Advanced**.

### Preview, apply and undo a refit

1. Submit `library.evidence_confidence.refit.preview` as an operation run. It fits a new model on
   every decided proposal with a known answer, and needs at least 500 of them.
2. Read the comparison. `before` and `after` give, per field (song, album, date), how well each
   model ranks right above wrong (`auc`), its `calibration_error` and its confident share with its
   precision and 95 % interval. The new model's measures are held out: each proposal is scored by
   a model fitted without it. `improves` says whether the confident precision is higher, or as
   high with more proposals called confident.
3. Pass the preview's `confirmation_id` to `library.evidence_confidence.refit.execute`. Research
   then uses the new model for new proposals.
4. Call the operation the result's `refresh` names (`library.evidence_confidence.refresh`). It
   brings the stored confidence of the current candidates to the new model; `refresh.selected`
   says how many it selects.
5. To go back, pass the apply's `operation_id` to `library.evidence_confidence.refit.undo`. The
   model active before it (the shipped model when there was none) is used again. Run the refresh
   once more.

What each step refuses or keeps:

- One preview waits at a time: a new preview replaces one that was not applied.
- Apply refuses a preview older than 7 days, or one made while another model was active. Preview
  again.
- Undo refuses a refit that a later refit replaced: undo the later one first.
- Under the evidence confidence routing (`research_confidence_routing` = `calibrated`), the active
  model decides which fields Full Auto treats as confident. That is why a refit is applied only on
  this explicit confirmation, never by a report or a schedule.

### Interfaces

The report run and the three refit steps store their result, so they need the database writer.
In a client without the writer, such as a read-only window, run them through the automation
server.

| Operation | MCP tool | HTTP route |
|---|---|---|
| `library.accuracy_report.run` | `library_accuracy_report_run` | `POST /v1/library/accuracy-report/run` |
| `library.accuracy_report.latest` | `library_accuracy_report_latest` | `GET /v1/library/accuracy-report/latest` |
| `library.accuracy_report.history` | `library_accuracy_report_history` | `GET /v1/library/accuracy-report/history?limit=24` |
| `library.evidence_confidence.refit.preview` | `library_evidence_confidence_refit_preview` | `POST /v1/library/evidence-confidence/refit/preview` |
| `library.evidence_confidence.refit.execute` | `library_evidence_confidence_refit_execute` | `POST /v1/library/evidence-confidence/refit/execute` with `{"confirmation_id": "..."}` |
| `library.evidence_confidence.refit.undo` | `library_evidence_confidence_refit_undo` | `POST /v1/library/evidence-confidence/refit/undo` with `{"operation_id": "..."}` |

In the terminal, use `automation call <operation>`, or `automation runs submit <operation>` for an
operation run:

```text
beatneat automation runs submit library.accuracy_report.run --wait 600
beatneat automation call library.accuracy_report.latest
beatneat automation runs submit library.evidence_confidence.refit.preview --wait 1800
beatneat automation call library.evidence_confidence.refit.execute --input "{\"confirmation_id\": \"<confirmation_id>\"}"
beatneat automation call library.evidence_confidence.refresh
beatneat automation call library.evidence_confidence.refit.undo --input "{\"operation_id\": \"<operation_id>\"}"
```

The [operation reference](reference/processing-and-research-operations.md#op-library-accuracy_report-run)
lists every result field.

## Checking matched tracks against MusicBrainz

MusicBrainz's editors keep correcting titles, artist credits, albums and release dates. This
on-request check brings those corrections to tracks that were matched and written earlier. Each
difference becomes a normal Review proposal, so nothing changes until you approve and apply it.

**Which tracks.** A track is matched when its newest approval names a candidate that was applied
and carries a MusicBrainz recording ID. The check looks only at matches at least as old as
`musicbrainz_recheck_age` (default 90 days; `every_match` checks them all). A match counts from
its approval, or from its last check when that is newer. A track that waits in Review, is being
researched, or is unavailable is skipped.

**What it compares.** For each track it reads the recording from MusicBrainz as it is today. It
compares that with MusicBrainz's own data of before and with the file's current tags. The data of
before is, in this order (`compared_with` in the status):

- `last_check`: what the track's last check recorded;
- `match_run`: the recording data research stored with the match (a re-check proposal's run
  stores the recording it read, so an applied re-check proposal has it too);
- `earlier_research`: the newest recording data research stored for that recording no later
  than the approval.

It is never a proposal's own values. A track with none of these gets `no_match_data`: nothing is
proposed, and the check records MusicBrainz's data now for the next check.

- Only the title, the artist credit, the album and the release date are compared.
- Both sides pass through research's value rules first: the album title rule
  (`album_title_source`, a trailing edition qualifier removed) and the featured-artist policy
  (`featured_artist_policy`). A proposal carries the value research would propose.
- A field is proposed only when the file still carries MusicBrainz's old value (spacing and
  capitals aside) and MusicBrainz now says something else (spacing aside: a correction of
  capitals counts). A value you typed in Review or with the tag editor is never proposed over:
  the fields the approval wrote other than its proposal (and every field of your own values,
  `manual-values`) are left out, even for a correction of capitals.
- A value offered before (its proposal waits or was rejected) is not offered again
  (`offered_before`); only a new change of MusicBrainz is.
- The album follows research's album title, the release title or the release group's title,
  whichever the file carries. The date keeps the file's precision: a year stays a year.
- A recording MusicBrainz merged into another (`recording_merged`) or removed (`not_found`) is
  listed, never proposed; research of the track finds its current recording.

**The proposal.** Each changed track gets a new research run with one proposal: the matched
recording and release, the file's current values with only the changed fields replaced, and the
match's scores and evidence. One evidence row per changed field names the old and the new
value, and the Why area flags "MusicBrainz changed since this track was matched". A track
without a difference gets no proposal. A match whose release confidence is below what Review
shows is reported as `below_review_floor` instead.

**Where requests go.** The check uses research's own MusicBrainz client. With
`musicbrainz_mirror_url` set it asks the mirror at its own rate, and `musicbrainz_mirror_fallback`
applies. Otherwise it asks musicbrainz.org at `musicbrainz_requests_per_second`, never faster than
one request per second, on the limiter every MusicBrainz lookup shares. Every recording is read
fresh, never from the cache, and what it reads refreshes the cache.

**Pause, Continue and Cancel.** `library.musicbrainz_recheck.start` is an operation run:

- The run freezes the matched and due tracks when it starts, then checks them in chunks of ten.
  Each chunk's outcomes, proposals and check times are stored together.
- `operations.runs.pause` ends it before the next track, and `operations.runs.resume` goes
  on with the tracks not checked yet; `operations.runs.cancel` ends it and discards its place.
  A paused check
  keeps its tracks and match age.
- If online lookups are off, the run pauses with `stop_reason` set to `lookups_off`.
  To resume, turn lookups on in Settings and choose **Continue**.
- If BeatNeat can't read the saved settings, it pauses with `settings_unreadable`.
  Restore access to the settings and check your lookup choices before continuing.
  Both pauses keep earlier results and prevent further requests.
- When MusicBrainz does not answer, the run pauses itself (`stop_reason`
  `musicbrainz_unavailable`); continue it later.
- When its process may no longer write (a closing window, or the writer moved to another
  process), the run pauses itself before the next chunk is stored (`stop_reason`
  `writer_unavailable`); Continue goes on where the writer is now.

**Status.** `library.musicbrainz_recheck.status` reads the latest check (or `run_id`): its status,
progress, controls, the counts per outcome and a page of tracks with the fields that changed
(`proposed_only` lists the proposals). A track's `path` is where the file is now, and a
proposal's `waiting` says whether it still waits in Review. It also says how many Library tracks
are matched and due now, the match age and where requests go.

`library` counts the matched tracks:

- `matched_count`, `due_count`: the ones a check can reach;
- `unavailable_count`, and `unavailable_due_count` of those that are due: their drive, share or
  folder could not be reached, or the record does not say why the file was not found;
- `gone_count`: the last scan looked into the folder and the file was not there. Somebody deleted
  or moved it, so nothing is left to check.

A file that BeatNeat itself removed is not counted.

Four more parts sum up the check:

- `gone_since`: the tracks the check did not compare whose file is gone since, by outcome
  (`remaining`: the check did not reach them). They are not due any more;
- `waiting_count`: how many of its proposals still wait in Review: not decided, not replaced by
  later research, and their file is available;
- `changed_fields`: what those proposals change, one entry a field, with its number of tracks and
  one example (the file's value and the proposed one);
- `replaced_recordings`: how many tracks have a recording MusicBrainz merged or removed and were
  not researched since, and the paths of the first 256.

`include_library` false leaves out the Library's counts and these four parts, for a client that
follows a running check.

**Check times.** Each compared match's check is kept in the provider cache under
`musicbrainz-recheck`, with MusicBrainz's data for the next check and the values offered so far.
They are records, not cached answers: no cache prune removes them, neither
`maintenance.cache.prune`, nor the prune after a shorter Cache retention (`cache_ttl_days`), nor
the database prune. So pruning the cache never makes every match due again or brings back a
rejected change.

| Operation | MCP tool | HTTP route |
|---|---|---|
| `library.musicbrainz_recheck.start` | `library_musicbrainz_recheck_start` | `POST /v1/library/musicbrainz-recheck/start` with `{"scope": {"library": true}}` |
| `library.musicbrainz_recheck.status` | `library_musicbrainz_recheck_status` | `POST /v1/library/musicbrainz-recheck/status` with `{"proposed_only": true}` |

In the terminal:

```text
beatneat automation call library.musicbrainz_recheck.start --input "{\"scope\": {\"library\": true}}"
beatneat automation call library.musicbrainz_recheck.status --input "{\"proposed_only\": true}"
beatneat automation call operations.runs.pause --input "{\"run_id\": \"<run_id>\"}"
beatneat automation call operations.runs.resume --input "{\"run_id\": \"<run_id>\"}"
```

In the desktop, open **Tools > Tags and names > Check matched tracks against MusicBrainz**. It
checks the whole Library; selected tracks, a folder or an album go through the operation's
`scope`. The check keeps running when its window closes, and Home lists it with Pause,
Continue and Cancel. Closing BeatNeat pauses a check running in the desktop before the next track and
waits a few seconds for it; nothing it reads after that is stored, and the next start lists the
paused (or interrupted) check for Continue. Pause, Continue and Cancel go to wherever the database
writer is now, so a check paused by Take over writing continues in the desktop.

## Provider retries

Retryable provider failures use a durable exponential schedule rather than an immediate fixed-delay
loop. The first retry is due after roughly 30 seconds, later attempts double up to a six-hour
ceiling, and deterministic per-job jitter prevents a restart from creating a request burst. The
due-run operation is a priority recovery drain: it orders high-value evidence first, skips providers
whose shared circuit is still open, and reports the deferred count instead of opening another
socket.

Open-circuit filtering uses a positive exact-provider predicate over canonical durable provider
names; the provider-name probe does not join Inventory, and no second prioritized query runs unless
an open circuit actually matches queued work. This keeps healthy-provider recovery bounded even with
a dominant outage backlog.

Current typed failure markers and retained legacy network/shutdown text are projected into distinct
circuit-breaker, network, HTTP, policy, cancellation, and unknown telemetry. Inspect or run only
currently due paths through every transport:

```powershell
uv run beatneat automation call library.provider_retries.status --input '{"limit":1000}'
uv run beatneat automation call library.provider_retries.run_due --input '{"limit":256}'
uv run beatneat automation call library.provider_retries.run_due --input '{"limit":256,"paths":["D:\\Music\\Artist\\song.mp3"]}'
```

The optional `paths` (1-256 files) limit the drain to those files' due retries, so a reviewed batch
can run its own due retries before its write and be re-checked; the typed HTTP route takes them as a
`{"paths": [...]}` body and the MCP tool as `paths`.

Typed HTTP routes are `GET /v1/library/provider-retries` and
`POST /v1/library/provider-retries/run-due`; typed MCP tools are
`library_provider_retries_status` and `library_provider_retries_run_due`. CLI, generic API, desktop
processing, and Full Auto all honor the same persisted `next_attempt_at` boundary.

**Superseded retries.** Retry jobs are shared per fingerprint and lookup, so a job can stay
queued after the track's research moved on: a later research run used different lookups and
completed, or the file got a new fingerprint. Such a job stays "due" for ever and inflates the queue
counts Full Auto reports. The global `run_due` drain skips a path whose current research settled
without the job (a read-only filter; exact-path drains use only current-run failures), because
processing it again would retry nothing.
`library.provider_retries.status` and the Full Auto `provider_retry_followup` report these jobs as
`superseded_job_count`. A queued job is superseded when either

- no Inventory source currently has its fingerprint (`fingerprint_not_current`), or
- every source with that fingerprint has a current research run of its exact current file (same
  fingerprint, size and modified time) that was created after the job last failed, completed with
  a final disposition other than `failed_retryable`, and did not leave this job failed
  (`superseded_by_completed_research`).

Retries of sources that are still researching, whose last run failed or left this lookup failed,
whose file changed, or that have no research run are kept. Retirement is explicit and confirmed; no
listing changes the queue:

```powershell
uv run beatneat automation call library.provider_retries.preview_prune
uv run beatneat automation call library.provider_retries.prune --input '{"confirmation_id":"<preview_id>"}'
```

The preview returns `superseded_job_count`, counts by reason, failure kind and provider, the queued
and remaining job and path counts, up to 20 examples and a `preview_id` that binds the exact set of
superseded jobs and their last failure times; prune refuses a changed set. Prune re-checks every job
inside the update, so a job that research re-queued or failed again since the preview is left queued
(`skipped_job_count`). Retired jobs get the status `superseded` and no next attempt; their attempts,
results and last error stay in the research history, and a later run that needs the same lookup
re-queues the job as usual.

Typed HTTP routes are `POST /v1/library/provider-retries/prune/preview` and `POST
/v1/library/provider-retries/prune/execute` (body `{"confirmation_id": ...}`); typed MCP tools are
`library_provider_retries_preview_prune` and `library_provider_retries_prune`. The desktop app has
no prune button yet; use any automation interface.

## Source recovery review

`library.source_recovery.review` accepts 1-1,000 exact current inventory paths and performs the same
bounded source-health and immutable transaction-backup checks used by Full Auto. Each item is
reported as `healthy`, `exact_verified_application_backup_available`, or
`external_known_good_source_required`, with a safe recommended next step. A source whose file
changed since inventory is `inventory_stale` (`rescan_source`) or, while a transaction for it needs
recovery attention, `transaction_recovery_pending` (`resolve_recovery_attention`), with the signal
`file changed since inventory` ([writes a scanner interrupted, and changed
files](safety-model.md#writes-a-scanner-interrupted-and-changed-files)).

The operation is read-only: it never restores, rewrites, renames, or guesses media bytes. The typed
HTTP route is `POST /v1/library/source-recovery/review`, the MCP tool is
`library_source_recovery_review`, and the generic CLI form is:

```powershell
uv run beatneat automation call library.source_recovery.review --input-file recovery-review.json
```

## Damaged sources

**Damaged sources retained for manual review.** 93 Plex "Various Artists" files failed the
integrity audit with real damage; 90 had never been researched, so Review never showed them, and
Library's *Integrity failed* filter mixed them with about 4,500 files whose only failure is a
repairable truncated final frame. One rule (`domain/source_damage.py`) classifies a stored audit
for every surface (HTTP, MCP, CLI `automation call ...`, Full Auto and the desktop):

- A source is **damaged** (`integrity_class` `damaged`, `damaged_source` true) when its audit is
  `fail` and has a fail-severity finding other than `truncated_final_frame` and other than the
  audit-incomplete codes `stale_inventory`, `changed_during_audit`, `unavailable`, `indirect_path`
  and `not_regular`. A failed audit whose only fail finding is `truncated_final_frame` is
  `repairable`; one with only audit-incomplete fail findings stays `fail` (rescan and audit again).
  Attention findings never make a source damaged; the other classes are `not_checked`, `pass` and
  `attention`. An unknown future fail code counts as damage. A findings document that is not a JSON
  array of objects counts as no findings, in Python and in SQL alike.
- `damage_summary` (one paragraph, only for a damaged source) and `damage_findings` (one line per
  finding: damage first, then other fail findings, then attention notes) are plain language built
  from the stored finding codes with the numbers of the stored summaries: *No MPEG audio header
  found near the start of the file.*, *Bit rate 32 kb/s is below the 96 kb/s minimum.*, *The MP4
  container is truncated: its media-data ('mdat') box declares 9,692,164 bytes but only 3,521,104
  are present (36%); the file is an incomplete copy or download.* Stored codes and summaries are
  unchanged; the fields are derived when an item is read.
- `library.inventory.list` `pipeline` (default `all`; also `not_fingerprinted`,
  `ready_to_identify`, `review_required`, `unresolved`, `failures`, `integrity_attention`,
  `integrity_fail`, `damaged_source`, `integrity_repairable`, `fingerprinted`
  and `identified`, the desktop Library header's counts) filters in SQL with the same rule; an
  unknown value is an HTTP 400 or an error. `formats` (up to 16 file
  extensions, such as `["flac", "mp3"]`, the Library's Format filter) keeps only those files, and
  `sort_column` 15, 16 and 17 sort by year, length and format; each item also says `applied` (a
  candidate of the track was applied). `review.queue.list` `damaged_only` (default false) keeps the
  proposals whose file is damaged.
- `review.damaged_sources.list` (`limit` 1-1000, default 100; `offset`; HTTP
  `GET /v1/review/damaged-sources`, MCP `review_list_damaged_sources`) returns every available,
  non-hidden damaged source ordered by path, with `total`, `guidance` and `media_changed` false.
  Each item has `path`, `filename`, `title`, `artist`, `album`, `album_artist`, `integrity_class`,
  `damaged_source`, `damage_summary`, `damage_findings`, `damage_codes` (the damage findings'
  codes), `audio_integrity_state`, `audio_integrity_checked_at`, `audio_integrity_version`,
  `review_state`, `candidate_count`, `has_proposal`, `proposal` (`candidate_id`, `review_state`,
  `candidate_status`, `proposed_title`, `proposed_artist`, `proposed_album`, `provider`,
  `confidence_score`, or null), `guidance` and `automatic_write_allowed` (always false).
- Never written automatically: `review.approve_all` skips a damaged source
  (`skipped_damaged_sources`; the message says how many were left), the desktop's Approve All and
  multi-row Approve skip it, a multi-row Approve & Apply that includes one stops without a change,
  and Full Auto keeps refusing it as `source_recovery_required`, whose classification (also behind
  `library.source_recovery.review`) adds `damaged_source` and, when true, `damage_summary`.
  `review.approve` of one track stays the reviewer's explicit decision.
- The MP4/M4A audit walks box headers only (no media data; at most 2,048 boxes and 64 tracks): an
  `mp4_structure_invalid` caused by a top-level box running past the end of the file says so with
  the declared and present byte counts, and a `vide` track adds `mp4_contains_video` (Attention,
  *Not an audio-only file: an MP4 video track (H.264) was found.*; the codec comes from the first
  sample description: H.264, H.265/HEVC, MPEG-4 Visual, VP9, AV1 ...). The audit version stays
  `media-structural-v4`; stored results change when a file is audited again.

## Lost and unsupported audio

**Lost and unsupported audio.** Every 0-byte file gets the integrity finding `zero_length` (fail;
older audits named it `empty_file`). With `zero_length_audio_report` = `at_scan` a scan records it
for each 0-byte Library file (also one it could not read), so `review.damaged_sources.list` lists it
with `lost_audio` true and restore guidance. With `scan_unsupported_audio` = `list` the scan records
the audio files of formats BeatNeat does not read (`unsupported_media_files`, migration 0080:
path, suffix, size, modification time, `content` from at most 4 KiB, `present` / `gone`) and
`library.unsupported_audio.list` (`statuses`, `suffixes`, `zero_length_only`, `limit`, `offset`)
returns `items` (`path`, `suffix`, `format`, `lossless`, `size_bytes`, `zero_length`, `lost_audio`,
`content`, `content_label`, `status`, `first_seen_at`, `last_seen_at`, `next_step`), `total`,
`by_suffix`, `zero_length`, `bytes`. With `damaged_source_container` = `read_container` each damaged
source names its `container` (A Whiter Shade of Pale 23322: `wav`, "a RIFF WAVE file").

## Content that does not match its extension, and related behavior

The behavior by area:

| Area | Behavior |
|---|---|
| `library.content_mismatch.audit` (read-only) | Arguments `paths` (all selected paths) or `roots` (1-256), else the whole Library; `limit` (1-5,000, default 200), `offset`, `workers` (1-16, default 8). Result: `counts` (`files`, `checked`, `mismatched`, `unreadable` (missing, or held open by another program), `unrecognized` (read, but no known format), `left_out` (`count` and `by_reason`: `not_found` (their folder did not answer) and `scan_failed`, the files of the scope the last scan left out, not part of `files`; `gone`: the files that are no longer there, not part of `count`), `not_current_inventory`, `to_rename` (the listed files a rename can be previewed for), `by_pair` such as `{"mp3->mp4": 6}`), `items` (each `path`, `extension_format`, `content`, `content_label`, `readable_as`, `suggested_suffix`, `suggested_path`, `suggested_path_exists`, `writable` false, `message`, and a `next_step`: `library.content_mismatch.rename.preview` for a renamable content, `library.mp2_in_mp3.preview` for MPEG Layer II), `not_checked` (the first 1,000 files nothing is known of: `path`, `reason`), `paths`, `truncated`, `guidance`. "Every name is right" needs `mismatched`, `unreadable`, `unrecognized` and `left_out.count` all 0. As an operation run (0.8.62, the shared controls) Pause (`operations.runs.pause`; `stop` is its deprecated alias) holds it between two chunks of files and keeps its position in the run; Continue (`operations.runs.resume`) reads on after the last file read, after a restart too, never reading a file twice; Cancel discards the position, so the next run reads every file. No argument carries the position |
| `library.content_mismatch.rename.preview` / `.execute` / `.undo` | `paths` (1-256). Each item: `status` `ready` (with `target_path`: the same folder, the content's extension, `.m4a` for MP4/AAC), `skipped` (`not_mismatched`; `mpeg_layer_2` with `next_step` `library.mp2_in_mp3.preview`, the MPEG Layer II under .mp3 rule; `content_not_in_library_formats`: WAV, raw AAC) or `refused` (`target_exists`: never renamed over a file or a current record; `content_mismatch_files_leave`; `no_backup_directory`; `unavailable`; `not_in_library`: renamed or moved since, and the others go on). Execute (`paths`, `confirmation_id`) renames every ready file in one filename-only transaction (naming template `content-extension:v1`: verified backups under `<backup>/filename-renames/<operation>`, `filename_rename_events`, the inventory's path history, recovery), inside the Plex playlist carry's scope (playlist entries and, under `plex_rename_user_data_carry`, stars, plays, collections and labels follow to the new Plex item), writes the local M3U and M3U8 lines the preview listed (`playlist_edits`, while `playlist_files_follow_changes` is on; a playlist that cannot be checked holds the rename: `playlist_problems`, `playlist_refusal`; a library folder the search could not look in is listed in `playlist_problems` with `kind` `folder` and holds nothing), scans and audits the renamed files again (`registration`) and synchronizes Plex when automatic (`plex_sync`). Undo (`operation_id`) restores the playlists too and refuses another kind of rename (`library.rename.undo` undoes those). Setting `content_mismatch_files` (`rename` default, `leave`) |
| `library.scan`, `library.integrity_audit` | A file whose bytes are MP4/AAC, FLAC, Ogg, WMA or APE under an `.mp3`/`.mp2` name is read with that container's reader (its own tags and length); the integrity audit audits it as that container and adds the finding `extension_content_mismatch` (attention: never a damaged source) |
| Writes | The MP3 writer's refusal of such a file names the rename: "Rename it to .m4a (the extension of its content) and rescan it" (write readiness `not_writable_codec_mismatch` the same); under `content_mismatch_files` = `rename` it also names `library.content_mismatch.rename` and carries `next_step` (the rename preview of the file) |
| `library.full_auto.execute` | Under `content_mismatch_files` = `rename` a track the preview's rehearsal refused as `not_writable_codec_mismatch` (a renamable content) is renamed first: its item keeps `outcome` `write_refused` and adds `content_mismatch_rename` (`status`, `target_path`, `operation_id`, `undo`) and `target_path`; its tags are written by the next pass |
| `artwork.discover_representative` | Argument `generated_text` (`album_and_artist`, `artist_only`, `album_only`; default `representative_generated_cover_text`); result `generated_text`. The generated text cover draws the texts the reviewer passed before the file's tags, and letters Pillow's bundled font lacks with an installed font |
| `system.activity` | `provider_limiters`: one entry per shared provider rate limiter (`provider`, `requests_per_second`, `research_share`, `callers` with `requests`, `wait_seconds`, `average_wait_seconds`, `longest_wait_seconds`, `waiting_now` for `interactive`, `research`, `discovery`, `other`). `lanes.cache_only_operations`: `library.audio_quality.analyze` runs beside any media write (with `research_lane_concurrent` on) |
| `library.audio_quality.missing` / `.analyze` | Do not wait for the write lane (a tranche job included): `lane_waits` stays 0 unless the lanes take turns; a file replaced while it is read (size, time or file id) is `changed_during_analysis` and not stored |
| `review.approve_values` | `track_number`, `track_total`, `disc_number`, `disc_total` are accepted without an album change (each supplied pair is written; `album_change_track_numbers=keep` still refuses them); Apply, Full Auto and the desktop write them |
| `plex.check`, `plex.misfiled.audit` | Under Plex's Various Artists a file with an empty album artist and the compilation flag is reason `various_artists_tags` (not misfiled); the audit reads the flags of every file without an album artist (`counts.compilation_flags_read`) |
| Deep Research, Full Auto | A proposal that only repeats a tagger's identity (the file carries AcoustID or MusicBrainz ids) the file name and folders contradict: recording confidence at most 0.70, marker "embedded tagger identity conflicts with the file and folder names v1", evidence `embedded_identity_conflict`; Full Auto: outcome `manual_release_review`, classification reason `embedded_identity_conflict` (`research_embedded_identity_conflict`) |
| Deep Research | The accuracy engine never moves a hits, budget, reissue or series compilation over research's artist album or single, and adds one only for a file on it |
| Approvals, Apply | Credits are written in the Library's spelling of the act (`approved_credit_spelling`) |

Settings: `representative_generated_cover_text`,
`provider_rate_research_share`, `research_embedded_identity_conflict`, `approved_credit_spelling`.

```powershell
'{"roots": ["D:\\Music\\Incoming"], "limit": 50}' | Set-Content -Encoding utf8 mismatch.json
uv run beatneat automation call library.content_mismatch.audit --input-file mismatch.json
```

## Content classes

**Content classes.** The rules for content that is not music:

- *Non-music content* (`content_class_detection`);
- *Non-music grouping shape* (`content_grouping_shape`);
- *Non-music grouping date* (`content_grouping_date`);
- *Comedy genre* (`content_comedy_genre`);
- *Unidentified sound bites* (`content_unidentified_artist`);
- *[no artist] sound-effects releases* (`content_no_artist_credit`);
- *Personal recordings* (`content_personal_recordings`);
- *Film and TV clip credit* (`content_clip_credit`).

**The audit.** `library.content_classes.audit` (read-only; HTTP `POST
/v1/library/content-classes/audit`, MCP `library_content_classes_audit`, terminal `beatneat
automation call library.content_classes.audit`; `paths` or `folders`, `classes`, `include_music`,
`limit` 1-1,000, `offset`, `signal_limit` (files whose audio is decoded, 0-500, default 50),
`transcribe`) classifies files by their folder and file names, tags, durations, release types and,
under `content_class_detection` = `names_and_signal`, their decoded audio (speech share; a pure
tone, sweep, flat noise or silence is a test signal). It returns:

- `items` (`path`, `content_class`, `reasons`, `too_short_to_fingerprint`, `real_release`, `source`,
  `title`, `signal`, `transcript`; a personal recording's tags, source, title and transcript are
  left out);
- `counts`, `personal_recordings`, `too_short_to_fingerprint`, `real_releases` and the settings.

`transcribe` uses the machine-local `content_speech_recognition` = `local_whisper` only when
faster-whisper is installed and the model (`content_speech_model`) is already cached; nothing is
downloaded.

**The groupings.** `library.content_classes.groupings` (read-only, network for
`lookup_source_years`; `paths` and/or reviewer `rows` (`path`, `content_class`, `source`, `title`,
`clip_key`, `release_series`, `release_label`, `duration_seconds`, `real_release`), `source_years`,
`lookup_source_years`, `signal_limit`) returns the values rows the grouping rules give (every rule
above but *Non-music content*):

- `rows` (`path`, `values`: title, artist, album, album artist, date, genre; `clear`, `hold_reason`,
  which cites the setting, such as `content_personal_recordings = hold`; `rules`: the names of the
  rules that gave the row);
- `albums`, `held`, `clears`, `missing_paths`, `source_years`;
- the `next_step` (`library.tranche.preview` with `decision: values` after review).

Personal recordings are kept out of research and provider lookups: `library.process` and
`library.identify` count them as `skipped_personal_recordings`.

## Short clips

**Short clips.** A clip under 3 s whose fingerprint Chromaprint cannot make ("Empty fingerprint") is
fingerprint state `too_short`, not `failed`, and its writes are not gated as an unverified identity
(`fingerprint_too_short` = `failed` gates it as before); a fingerprint Chromaprint does make is
kept. Under `fingerprint_short_clip_containment` = `contain` a clip under 30 s matches a longer copy
whose fingerprint contains it over 80 % of its length (duplicate copies, identity checks and
research's copy lookups).

## Speech recognition add-on

Speech recognition is an optional add-on. The pyproject extra `speech` pins faster-whisper 1.2.1
(and PyAV below 19, whose removal of `metadata_errors` breaks faster-whisper 1.2.1). Install it on a
computer with `uv sync --frozen --extra speech` (keep the `--extra speech` on every later `uv sync`
there, or uv removes the add-on again), then set the machine-local `content_speech_recognition` =
`local_whisper` (`settings.update`, or Settings).

The model (`content_speech_model`, default `large-v3`) must be a local folder or in the Hugging Face
cache; it is opened with local files only unless `content_speech_model_download` = `allow`. It runs
on `content_speech_device` (`cpu`) with `content_speech_compute_type` (`int8`) and
`content_speech_cpu_threads` (0: the library's default); all machine-local.
`library.content_speech.status` (read-only; HTTP `GET /v1/library/content-speech/status`, MCP
`library_content_speech_status`, terminal `beatneat automation call
library.content_speech.status`) returns `installed`, `versions`, `model` (`name`, `cached_folder`,
`cache`, `download_allowed`), `availability`, `settings`, `enabled`, `ready` and `next_step`.
`library.content_classes.audit` with `transcribe` uses it.

## Lossless conversion of WAV and SHN files

In the original WAV and Shorten preset, sources are left unmodified and by default they
can be converted losslessly to FLAC (`lossless_conversion_enabled`, on), with the originals moved to
the recovery folder (`lossless_conversion_replace_originals`, on).
`application/lossless_conversion.py` converts them for every interface, Full Auto and the desktop's
Library > Convert to FLAC.

For the general converter, send a `request` with a `scope` object to
`library.convert_formats.plan` or `library.convert_formats.preview`. For example:

```json
{"request":{"scope":{"library":true,"suffixes":["wav","shn"]},"target":"flac","location":"beside"}}
```

The plan's `extensions` count the files of each extension, such as `{".flac": 1202, ".wav": 9}`. For a
whole Library these are the numbers of the last scan. `out_of_reach_count` and `gone_count` then tell
how many files that scan could not reach or no longer found. The preview reads every file it lists, so submit
it as a run (`operations.runs.submit`) for a large scope: it then shows progress and can be cancelled.

A scope can also name `paths`, one `album` with an optional `album_artist`, or a `folder`. For a
mirror or an export, supply `output_root`. Check `unmapped_fields` before confirming. The converter
leaves out the separate artist list. A row with an unmapped `ARTISTS` tag includes
`song_artists_note` to flag the omission. Send the preview's `confirmation_id` to
`library.convert_formats.execute` to start a run. `library.convert_formats.runs` lists conversion
runs. The standard Pause, Continue and Cancel controls apply. Use `library.convert_formats.undo`
with the receipt's `operation_id` to recover a conversion. It also takes a conversion that stopped
in the middle (`STAGED`, `RECOVERY_REQUIRED`). A result `FAILED` then means that the conversion was
taken back. Its `message` says that the original is at its place, or, when the conversion stopped
before its new file was checked, that BeatNeat did not change it. The `message` of an unfinished
file names its original with the full path. When an Undo is refused because the new version is there
and stays, `outcome` has `new_version_stays`, and `new_version_now_at` when it was renamed or moved
since. `song_away` means that neither file is at its place, and `original_gone` that the recovery
folder has no whole copy of the original.

An Undo puts back only its own lines of a playlist, whatever else changed there since. When another
program saved the playlist, `playlists_left` (`path`, `code`, `message`) names it with
`playlist_own_lines`, and `history.activity` has a row whose Undo brings back the version before. A
playlist that has none of these lines any more stays as it is and is named, too.

A new file that BeatNeat converted, removed or renamed since: undo the newer change first. If another
program renamed or moved the new file, the original comes back and that file stays, so the song is
there twice. The answer then has `new_file_missed`, and `new_file` with the path if the file is still
in its folder. A deleted new file gives `new_file_missed`, too.

A file that fails [its checks](../data-safety/audio-repairs-and-conversions.md#how-a-new-file-is-checked-against-its-song)
is `FAILED`, and its `message` says why: the source is damaged, or the new file has a gap, noise or a
wrong level.

A conversion from a lossy source to a lossless format journals its source (`made_from`), and
[Duplicates](duplicates.md) counts the new file as that source (0.9.9).

**A run that was interrupted** goes on with `operations.runs.resume`: the new run takes over the
confirmation, finishes or takes back the file the first one had in hand, and converts only the files
that are left. A file you undid meanwhile stays as it is. No other run can use a confirmation twice.

- `operations.runs.resume` is refused with the reason while a drive doesn't answer, when the recovery
  folder, a source folder or the playlist setting changed, or without room in the recovery folder. No
  new run is stored then, so you can continue the same run later.
- An Undo of its own puts lines of a playlist back. That is no change by somebody else: the other songs
  of the playlist are converted. A playlist that changed otherwise is refused, song by song.

The [conversion operation reference](reference/audio-repair-and-conversion-operations.md#op-library-convert_formats-plan)
lists the HTTP routes and MCP tools. CLI clients use the same arguments with `automation call`.

- `library.convert_lossless.candidates` (`roots` 1-16 folders, default the saved scan roots;
  `limit` 1-10,000, default 1,000; `recursive`, default true; HTTP
  `POST /v1/library/convert-lossless/candidates`, MCP `library_convert_lossless_candidates`) walks
  the folders without following links or entering hidden folders and returns `items` (`path`,
  `format` `wav`/`shn`, `size_bytes`, `modified_time_ns`, `target_path`, `target_exists`), `count`,
  `wav_count`, `shn_count`, `total_bytes`, `truncated`, `directories_scanned` and `media_changed`
  false. On a network share the walk of a large library (about 25,000 folders) takes about 100 s.
- `library.convert_lossless.preview` (`paths` 1-256; HTTP `POST
  /v1/library/convert-lossless/preview`, MCP `library_convert_lossless_preview`) returns
  `confirmation_id` (= `preview_id`), `items`, `ready_count`, `status_counts`, `total_bytes`,
  `ready_bytes`, `estimated_seconds` (a rough 15 MB/s planning figure), `conversion_enabled`,
  `replace_originals`, `compression_level`, `recovery_root`, `ffmpeg` (`available`, `ffmpeg`,
  `ffprobe`, `reason`), `recovery_capacity` (when replacing) and `media_changed` false. Item
  `status`:
  - `ready`;
  - `collision` (the FLAC name is taken, with `filename_collision` `path`, `compared_with`,
    `in_library`, `size_bytes`, `same_size`; or another selected file converts to the same name);
  - `damaged` (empty, or ffprobe cannot read the audio);
  - `unsupported` (floating-point or 32-bit PCM, ADPCM or other compressed audio in a RIFF
    container);
  - `unreadable`, `not_a_source`, `conversion_disabled` or `ffmpeg_unavailable`.

  A ready item adds `codec`, `sample_format`, `sample_rate`, `channels`, `bits_per_sample`,
  `sample_bits`, `flac_bits` (8-bit audio becomes exact 16-bit FLAC), `info_tags` (WAV `LIST/INFO`),
  `vorbis_comments` (selected scalar title, artist, album, date, genre, track number and total),
  `tags_to_copy` (including the front cover when present), `tags_not_copied`, `tag_note`,
  `tag_plan_sha256`, `unmapped_info_tags` and `sidecars`. The preview shows both values when
  WAV ID3 takes precedence over INFO. A separate `.tag` file is listed and left in place.

  The `confirmation_id` binds each path, status, size, modified time, target, tag plan and the
  settings (`lossless_conversion_enabled`, `lossless_conversion_replace_originals`,
  `flac_compression_level`, the recovery folder, the resolved ffmpeg). With replacement on and no
  recovery folder the preview is refused.
- `library.convert_lossless.execute` (`paths`, `confirmation_id`; HTTP `POST
  /v1/library/convert-lossless/execute`, a missing ID is HTTP 400; MCP
  `library_convert_lossless_execute`) recomputes the preview and refuses any difference, refuses
  when the recovery capacity limits would be exceeded, then converts the ready files one at a time.
  Item `outcome`: `converted`, `damaged_source` (ffmpeg could not decode it), `verification_failed`,
  `collision` (`filename_collision` adds `audio_identical` from the decoded samples), `changed`,
  `failed`, `cancelled` or `skipped` (with the preview `status`). A converted item has
  `operation_id`, `target_path`, `flac_size_bytes`, `flac_sha256`, `source_size_bytes`,
  `size_ratio`, `seconds`, `original_replaced`, `original_recovery_path`, `pcm_md5`,
  `sample_count`, `registration` (`status` `registered`, `not_inventoried` or `failed`, `message`,
  `inventory_record_id`), `sidecars` and `undo_available`. The result adds `converted_count`,
  `replaced_count`, `damaged_count`, `verification_failed_count`, `collision_count`,
  `failed_count`, `skipped_count`, `cancelled`, `source_bytes`, `flac_bytes`, `elapsed_seconds`
  and `registered_paths`. The desktop and Full Auto receive per-file progress with
  `eta_seconds`.
- **Verification.** One ffmpeg process decodes the source once, feeds the FLAC encoder (bit-exact
  muxing, no tags, `-n` never overwrites) and streams the decoded PCM. BeatNeat then writes the
  chosen tags and front cover and reads them back. The staged FLAC is kept only when it
  decodes to the same MD5 and byte length, its STREAMINFO MD5,
  sample rate, channels, bit depth and samples per channel equal the source's, the comments are
  present and the source did not change (8-bit sources are also compared narrowed back to 8 bits).
  A decode error is `damaged_source`; any mismatch is `verification_failed`; either removes the
  staging copy and leaves the original untouched.
- **Promotion and originals.** The verified copy is renamed to `<stem>.flac` without replacing
  anything and checked by SHA-256 at its final path, then handed to the registration hook (a Library
  scan of that one file, which inventories it with its tags; `not_inventoried` only when the FLAC is
  not a Library format). With `lossless_conversion_replace_originals` the original moves to
  `<backup_directory>/lossless-conversion-recovery/<id>/<name>` (verified copy, then removal: the
  managed recovery of `library.delete`), for local and network files alike; a refused move keeps the
  original. Nothing is ever deleted permanently.
- **Journal.** `lossless_conversion_events` (migration `0058_lossless_conversion_events`) records
  `STARTED` (intent: target, staging path, source identity, format, settings, INFO tags, sidecars)
  → `VERIFIED` → `PROMOTED` → [`ORIGINAL_RECOVERY_INTENT` → `ORIGINAL_RECOVERED`] → `COMPLETED`,
  or `FAILED` / `BLOCKED`; Undo appends `UNDO_STARTED` → [`ORIGINAL_RESTORED`] → `FLAC_RECOVERED`
  → `UNDONE` (or `UNDO_FAILED`, which can be retried). A trigger enforces the same transitions as
  the repository; the table is append-only. Startup recovery (desktop, API and MCP servers)
  closes an interrupted operation from the journal and the files (`TransactionRecoverySummary`
  `lossless_conversions_examined`, `lossless_conversions_recovery_required`).
- `library.convert_lossless.undo` (`operation_id`; HTTP `POST /v1/library/convert-lossless/undo`,
  MCP `library_convert_lossless_undo`) needs a recovery folder, refuses a FLAC whose SHA-256 changed
  since the conversion and an original path that now holds other content, refuses while a drive
  doesn't answer or the original is nowhere to be found, restores the original
  (verified; its recovery copy is then released), moves the FLAC to recovery and marks its Library
  row unavailable. `restored_playlist_paths` and `playlists_left` say which playlists got their
  lines back and which have none of them any more. `library.convert_lossless.history` (`limit` 1-1000; HTTP `GET
  /v1/library/convert-lossless/history`, MCP `library_convert_lossless_history`) lists operations
  with `operation_id`, `path`, `target_path`, `state`, `outcome`, `message`, `original_replaced`,
  `original_recovery_path`, `flac_recovery_path`, `undo_available`, `started_at` and `updated_at`.
- **Full Auto and processing.** `library.full_auto.preview` with WAV/SHN paths returns
  `preview.full_auto` (the Library tracks' usual preview, or null), `preview.full_auto_preview_id`,
  `preview.lossless_conversion` (`paths`, `confirmation_id`) and `preview.conversion_pending`,
  plus the full `lossless_conversion` preview and `conversion_pending` items; its `preview_id`
  binds both. `library.full_auto.execute` converts first (events `lossless_conversion_started`,
  `lossless_conversion_progress`, `lossless_conversion_finished`), then runs the Library tracks
  unchanged; the result adds `lossless_conversion`, `conversion_pending` and
  `conversion_followup_paths` (registered FLAC files a following run processes). With the
  conversion off or ffmpeg missing the WAV/SHN paths are only listed as `conversion_pending` with
  the reason. `library.process` never converts: WAV/SHN paths come back in `conversion_pending`
  (`path`, `target_path`, `status`, `reason`) with `conversion_pending_count`, and `requested`
  counts every path.

## MPEG Layer II under an .mp3 name

**MPEG Layer II under an `.mp3` name.** `library.content_mismatch.audit` lists such a file
(`by_pair` `mp3->mpeg_layer_2`, `next_step`), and `library.integrity_audit` reports it as
`extension_content_mismatch` and audits it as MP2.

**The preview.** `library.mp2_in_mp3.preview` (HTTP `POST /v1/library/mp2-in-mp3/preview`, MCP
`library_mp2_in_mp3_preview`; `paths` 1-256) returns `items`, `encoder`, `recovery_folder`,
`recovery_capacity` and `confirmation_id`. Each item has:

- `status` `ready` / `skipped` (`not_an_mp3_name`, `no_mpeg_frames`, `not_layer_2`) / `refused`
  (`no_backup_directory`, `rename_target_exists`, `unreadable`, `write_protected`) / `report`;
- `action` `convert` / `rename` / `report`;
- `fallback_reason` `no_encoder`;
- `stream`, `layer3`, `tags`, `sha256` and `rename_target`.

**The conversion.** `library.mp2_in_mp3.execute` (`paths`, `confirmation_id`; an operation run)
converts:

1. the Layer III copy is encoded with libmp3lame at `mp2_conversion_bitrate` (`cbr_320` default: at
   least every Layer II bitrate up to 320 kbps; `match_source`; `vbr_v0`) under a hidden staging
   name;
2. the ID3v2 tag is copied frame for frame (the cover is an APIC frame);
3. the copy is verified (`layer3`, `decodes_cleanly`, `duration_within_tolerance` 50 ms,
   `same_level`, `tags_equal`);
4. the original moves to `<recovery folder>/mp2-conversion-recovery/<id>/` (byte-verified; never
   deleted);
5. the copy takes the name and is verified by SHA-256;
6. the file is scanned, audited and fingerprinted again (`registration`).

When it cannot be converted (no libmp3lame, the audio does not decode, a failed check) or *MPEG
Layer II under .mp3* (`mp2_in_mp3_container`) = `rename_to_mp2`, the file is renamed to `.mp2`
through the filename-only transaction (verified backup, playlist carry, `library.rename.undo`).
Results: `CONVERTED`, `RENAMED` (`fallback_reason`), `FAILED` (nothing changed or the original
restored).

**Undo.** `library.mp2_in_mp3.undo` (`conversion_ids` or `run_id`) restores the original MP2 bytes
from recovery (the MP3 goes to recovery; refused when the MP3 changed since, e.g. a later tag write:
undo that first) or the `.mp3` name; `library.mp2_in_mp3.journal` lists the journal. Afterwards
`plex.check.resync` lets Plex read the new file and the decided tags can be written.

## Finding songs to trim

Three operations find long silence, and the previous or next song on radio recordings, at the start
and end of songs. They change no audio file. The trim itself is a separate, confirmed step.

**`audio.trim.find`** looks. Submit it as a run (`operations.runs.submit`) for a whole library: the
run has progress, the time left, Pause, Continue and Cancel. Without `paths` it takes every
available MP3, FLAC, WAV and AIFF file.

- Copies of a song are compared by their stored fingerprints first, so most files are read only at
  their two ends.
- What was measured is kept until the file changes. A run after a changed setting reads nothing
  again.
- What was read is kept at the end of each folder, and at least every 30 seconds. A run that stopped or
  was killed goes on from there.
- `unreachable` counts the files that could not be reached, such as a folder that went away during the
  look. The next run reads them.
- A read that failed for a passing reason, such as a share that was away, is not kept: the next run
  tries it again, and what was found before stands.
- `again` reads the files in `paths` although they were read before. `only_unreadable` takes the files
  the last look could not read. A Continue of such a run starts with the files that are left to read
  for `only_unreadable`, and from the beginning for `again`.
- `left_alone` counts the songs that have something at an end but are not proposed, with the reason.
- `radio_check` is `needs_addon` without the `audio-analysis` add-on. Then only silence is found.
- A file that can't be read, or a song whose details are damaged, never stops the run. `problems` names
  the first 50 with the reason; `unreadable` and `not_checked` count them all.

**`audio.trim.findings`** lists what was found, with filters for `state` (`new`, `dismissed`,
`trimmed`), `reasons` (`silence`, `previous_song`, `next_song`, `compare`) and
`confidences` (`sure`, `likely`, `check`). The fields that matter most:

| Field | Meaning |
|---|---|
| `offer` | `trim`; `compare` when there is another copy and nothing tells which of the two is complete, or when nothing may be cut |
| `confidence` | `sure` for exact silence and `likely` for near silence; `check` is for a person to judge. **Another song is always `check`** |
| `reasons` | The evidence in plain words |
| `other_copy` | With `compare`, the path of the other copy in the library |
| `overlap_start_seconds`, `overlap_end_seconds` | How much of the song's own sound lies under the other song |
| `request` | The document `audio.trim.preview` takes. Null when nothing is cut, or the file has changed |
| `problem` | Why a stored finding can't be read; null for every other one |

With `compare`, show both files and let the person decide which one is complete. Use the `request` only
when the person asks to trim the file all the same. Never trim another song without asking.

A `compare` without a `request` has nothing to cut. The file starts with something that the other copy
does not have and ends about as much earlier (or the other way round), at least 5 seconds each. What
plays there can belong to a song, such as speech. The first of its `reasons` says what was measured, and
whether the other copy is as long as the recording, and so complete.

`measured_files` counts the files that have been read and `unreadable_files` those that could not be.

Two numbers in both answers count files that no look opens (0.9.10):

- `out_of_reach_count` files are in no other number: the last scan could not reach them. Say so, and
  don't call the Library checked.
- `gone_count` files are no longer there. They need nothing.

```bash
beatneat automation runs submit audio.trim.find
beatneat automation call audio.trim.findings --input "{\"confidences\": [\"sure\"], \"limit\": 50}"
```

**`audio.trim.dismiss`** puts findings aside by `ids`; `restore` brings them back. A dismissal belongs
to the sound: another name, other tags or another file time do not end it.

In the desktop this is [Trim song starts and ends](../user-guide/tools.md#trim-song-starts-and-ends).
[Every argument and result](reference/audio-repair-and-conversion-operations.md#op-audio-trim-find)
Next: [Trimming the start and end of songs](#trimming-the-start-and-end-of-songs).

## Derived bit rates

`library.inventory.*` `bitrate` and the integrity audit (`library.integrity_audit`) take a rate the
header leaves 0 from the audio itself: an MP4's sample sizes (fragmented files: every fragment)
over its playing time, an MP3's bytes between the first frame and the trailing tags over its length,
a WMA's Data Object. `bitrate_missing` (fail) means neither gives one; its summary is *Audio
bitrate is unavailable: neither the stream header nor the audio data gives one.* A stored audit
changes when the file is audited again (`library.integrity_audit` with the paths of
`review.damaged_sources.list`); a scan reads a row without a rate again.

## The Library manifest

**The Library manifest.** `library.manifest.export` (`roots`, default the saved roots;
`output_path`, default `<data folder>/manifests/library-manifest-<UTC>.jsonl`, never inside a
Library root and never over a file; `reuse_from`; `scope`, `decoded_md5` overriding
`library_manifest_scope` / `library_manifest_decoded_md5`) writes JSON Lines: a header
(`kind` `mp3-cleaner-library-manifest`, `version` 1, `roots`, `scope`, `decoded_md5`), one `file`
entry per file (`root`, `relative` with `/`, `size`, `mtime_ns`, `sha256`, `decoded_md5` /
`decode_error` for lossless files) and a `summary` (`complete`, `files`, `bytes`, `zero_length`,
`decoded_md5`, `reused_entries`, `errors`). It runs as an operation run that stops between files;
a stopped export leaves `<output>.partial` and the next export of the same output continues from
it. `library.manifest.verify` (`manifest_path`, `against_root`, `depth` `full` or `sizes`) returns
`counts` and `problems` (`missing`, `zero_length`, `size_mismatch`, `sha256_mismatch`,
`decoded_md5_mismatch`, `tags_differ_audio_same`, `unreadable`), `ok`, `bytes_checked`.

## The Library manifest check

`library.manifest.check` writes an incremental Library manifest under
`<data folder>/manifests/checks/check-<UTC>.jsonl` and compares it with the previous check's:

- **What it reads.** Each new or changed file's SHA-256 under `library_manifest_check_depth`
  `hashes` (the previous check's entries of unchanged files are reused), or sizes and times only
  (`sizes`). The files follow `library_manifest_scope`; lossless files get their decoded MD5
  under `library_manifest_decoded_md5`.
- **Findings.** `zero_length` (any file that is empty now; `since_previous` when it had bytes
  then), `missing` and `changed` (audio files gone or changed without a recorded move, removal or
  write). What the app recorded is counted (`moved_by_app`, `removed_by_app_<reason>`,
  `written_by_app`). The first check is the baseline (`baseline` true).
- **The report.** `check-<UTC>.report.json` beside the manifest (the three newest manifests and
  twenty newest reports are kept). The result holds the first 500 findings, `finding_count`,
  `counts`, `manifest`, `report` and `schedule`.
- **Stops.** The check runs as an operation run that stops between files; a stopped check leaves
  its `.partial` manifest and the next check goes on from it. A library root that does not answer
  refuses the check.
- **The schedule.** The API server runs it as an operation run (transport `schedule`) on
  `library_manifest_check_schedule` (`weekly`), `library_manifest_check_day` (`sunday`) and
  `library_manifest_check_time` (`03:00`); a time missed for two hours waits for the next one
  unless `library_manifest_check_missed` is `after_start`. The state is
  `<data folder>/manifest-check-state.json`. `status_only` returns the schedule and the latest
  check without reading anything.

## Trimming the start and end of songs

`audio.trim.preview`, `audio.trim.execute` and `audio.trim.undo` cut silence, or another song's audio
on a radio recording, off the start and end of the selected songs. Nothing runs them by itself.

**A request** names the file as it was when the cut was planned, and the samples to keep:

```json
{
  "requests": [
    {
      "path": "D:\\Music\\Artist\\Song.mp3",
      "size_bytes": 8400123,
      "modified_time_ns": 1797572963674980300,
      "sample_rate": 44100,
      "total_samples": 9261000,
      "keep_from": 220500,
      "keep_to": 9129400,
      "start_reason": "previous_song",
      "end_reason": "silence"
    }
  ]
}
```

- Positions are samples per channel of the audio as a gapless decoder plays it. `keep_to` is one past
  the last kept sample.
- A reason (`silence`, `previous_song`, `next_song`) is given exactly where something is cut.
- A file with another size or time, or whose audio has another length, is refused.

**The preview** gives each song a `status`:

- `ready`: `removed` (seconds at each end), `length_before_seconds`, `length_after_seconds`,
  `plan.tag_changes` (each `removed`, `set`, or `moved` for chapter marks), `plan.notes`, and for an MP3 `header_ignored`: how many milliseconds more a
  player without gapless playback plays. `library_note` says what goes in Review: a waiting proposal,
  because it was made from the old audio, or an approval the file has changed after. The execute's
  result repeats it.
- `not_needed`: `nothing_to_trim`, or `already_trimmed` by this very request.
- `refused`: a `reason` and an `error` in plain words. One file's problem never stops the others.

The main reasons:

| `reason` | Meaning |
|---|---|
| `unsupported_format` | Not MP3, FLAC, WAV or AIFF |
| `changed_since_plan`, `plan_mismatch` | Another file, or audio of another length or rate, than the request's |
| `chapters`, `cue_sheet`, `cue_points`, `times_in_tag`, `timed_lyrics`, `timed_sidecar`, `positions_in_audio` | Times the cut would move, in the file or beside it. `cue_points` are a DJ program's. Chapter marks move with the cut; `chapters` means that they can't be read |
| `starts_mid_stream` | The MP3's first frames cannot be kept exactly; the message gives the shortest start cut that works |
| `header_limit`, `header_mismatch` | The MP3's length header cannot describe the cut, or describes another stream |
| `damaged`, `truncated_final_frame`, `leading_junk`, `changing_stream` | Repair or replace the file first |
| `tags_unreadable`, `tags_damaged`, `picture_damaged`, `unreadable` | The tags, a picture or the file cannot be read or kept safely |
| `open_operation` | An interrupted change of this file is still open |
| `write_protected` | Remove the write protection first; BeatNeat never does that |
| `too_short` | Less than a second would be left |
| `no_space`, `no_backup_directory`, `ffmpeg_unavailable` | What the trim needs is missing |

**The execute** takes the same `requests` and the preview's `confirmation_id`, which is good for one
execution, also after an Undo. An attempt that failed and changed nothing does not use it up. Each
song is finished before the next begins. Submit it as a run
(`operations.runs.submit`) for more than a few songs:

- Pause and Cancel take effect between songs.
- Continue needs a new preview of the same requests. A song that is already trimmed is
  `not_needed` there, and stays as it is.
- The run's items say how each song ended: `completed`, `failed`, or `skipped` with the reason when it
  was refused.

**Many songs at once** take a while: the preview decodes each song whole, and the Undo copies and
checks each original. Submit either as a run (`operations.runs.submit`) for progress and Cancel. A
cancelled Undo leaves the songs it has put back as they are.

**The Undo** takes `repair_ids`, a `run_id` or one `operation_id`. `audio.lossless_repairs.undo` and
`audio.lossless_repairs.journal` cover trims too. A trim entry has `started.kind` set to `edge_trim`.
If the journal returns `next_before`, pass it as `before` with the same `run_id` and `limit`
until a page has no `next_before`. Only the first page includes the latest runs. Each
result has a `state`:

- `UNDONE`: the original is back at `restored_path`, the song's present place. `already_undone` says
  that it was undone before, and this call changed nothing.
- `UNDO_FAILED`: the original is not back yet. The `error` gives the reason, such as a song moved without
  BeatNeat, and the original's place in the recovery folder. Try again once the reason is gone.
- Any other state with an `error`: a BeatNeat program is still working on this song.

Submit the Undo of more than a few songs as a run too: it counts the songs and stops between two of
them. Continue, or the same call again, leaves the songs already put back alone.

A trim that stopped in the middle stays `STAGED` or `ORIGINAL_RECOVERED` while BeatNeat cannot see the
original or the trimmed song at its place. The `error` gives the reason and the place of the backup
copy, and `kept_in_recovery_count` counts such songs. Each start looks again, and so does this Undo.
[What it does then](../data-safety/audio-repairs-and-conversions.md#one-repair-from-start-to-undo)

When another program kept the library locked, the result is `REPAIRED` (or `UNDONE`) and its
`registration` has the `error`. The journal's entry then stays open with `library_behind` until the next
start has updated the Library.

The result's `next_step` is `plex.check.resync` for the trimmed files, so Plex reads their new length.
[Every argument and result](reference/audio-repair-and-conversion-operations.md#op-audio-trim-preview)

## Repair files in one step

`audio.repair_files.preview`, `.execute` and `.undo` cover the four audio repairs: a cut-short last
frame (`final_frames`) and a wrong playing-time header (`duration_header`) of an MP3, a damaged FLAC
(`flac_rebuild`) and a wrong size field in an MP4 (`mp4_container`). The operations of each single
repair stay available. `audio.rebuild_flac` keeps the same rule for a FLAC that may lose audio: it
says `needs_choice` and takes `accept_possible_loss`.

```powershell
uv run beatneat automation call audio.repair_files.preview --input '{"paths": ["D:/Music/Example/01 Song.mp3"]}'
```

For **Hidden songs** send `"repairs": ["hidden_songs"]` with the paths. This works through
`automation call`, HTTP `/v1/audio/repair-files/preview` and MCP `audio_repair_files_preview`.
A matching journal gives the step a local `changed_on` date. Null means that nothing is known, not
that BeatNeat never changed the song. Ask which songs to show and preview just those paths before
executing. A hidden file gets only the mark repair in a mixed request. Omit this check to use the
original audio defaults. The desktop preference `tool_check_hidden_songs` never adds it to an
automation request.

**The preview** takes the selected `paths`. `repairs` limits it to the chosen checks. Each song has a
`status` and its `repairs`, in the order they run:

- `ready`: at least one repair can run. A second repair is planned for the file as the first one
  leaves it (`after_repair`).
- `needs_choice`: a repair may lose audio or hide that it is damaged: a gap in an MP3 may once have
  been audio, or a FLAC that must be encoded again does not match its own checksum, or has none. The
  song is left out whole. Ask the person about each such song, then preview again with only the
  accepted paths in `accept_possible_loss`.
- `not_needed`, `refused` with a `reason`, or `skipped` for a format without a repair.

**The execute** takes the same arguments and the `confirmation_id`, which works once. Submit it as a
run for more than a few songs. Pause and Cancel take effect between songs, and between two repairs of
one song. Each song ends in one state:

| `state` | Meaning |
|---|---|
| `repaired` | Every planned repair is done |
| `partly_repaired` | The first repair is done, the second one is not; `error` says why |
| `stopped` | Paused or cancelled between its two repairs; the next preview offers the rest |
| `failed` | Nothing of this song changed; `error` says why |
| `unfinished` | A repair stopped half way, or could not be recorded as done; the file may have changed. The next start, or Undo, settles it |
| `not_started` | Paused or cancelled before this song |

To continue a paused run, preview the same songs again and pass the new `confirmation_id`. When the
Library could not follow a trim of the first run, the next one lets it catch up before it repairs the
song's header. Until that works, the header repair is refused with the reason.

**The Undo** takes `operation_ids`. The result's `undo` holds them already, newest first; a run that
was continued has one list for each part. Receipts of the single repairs work, too. Each result has a
`state`: `undone`, `already_undone`, `failed` with the reason, or `not_started`. When a newer repair of
a song cannot be undone, its older ones stay.
[How the repairs keep your files safe](../data-safety/audio-repairs-and-conversions.md#repair-files-several-repairs-behind-one-confirmation)
· [Every argument and result](reference/audio-repair-and-conversion-operations.md#op-audio-repair_files-preview)

## Compare with backup copies

`library.backup_compare.audit` (read-only) compares the Library with its mirror folders
(`mirror_roots`, else `backup_compare_mirror_roots`, else `genre_restore_mirror_roots`; each line
`<library root>=<mirror folder>`):

- **Matching.** Every audio file of a mirror is looked for at its relative path in the Library,
  by size (`backup_compare_depth` `sizes`) or size and SHA-256 (`hashes`).
- **Classes.** `unexpected`, `removed_by_app`, `poorer_duplicate` and `before_first_scan` for each
  missing, changed or emptied file (`kind` `missing`, `changed` or `zero_length`); `unchanged`,
  `moved_by_app` and `written_by_app` are counted. A moved or written file is counted only while it
  is still as BeatNeat left it, and while the recorded writes lead back to the mirror copy or the
  sound is still the same.
- **Removed songs.** `removed_by_app` says what became of a song, not that it is there. A removed
  duplicate is `poorer_duplicate` only while its kept copy is proven now: by the recorded size and
  date (`hashes`: the bytes too), or else by the sound of the whole file. Without a proof the row is
  `not_compared` with `problem` `kept_unproven`. A kept copy that lost its end or has another song
  is `unexpected`.
- **Damaged before BeatNeat changed it.** Repairs and conversions lead back to the file they began
  with. Was that one not the mirror copy's song, or not whole, the row is `unexpected` and
  `size_before` gives its size.
- **The song, not the path.** A song is followed through its own record. When it was renamed and
  another song has its old or new name now, that other file never stands for it.
- **Every kind of audio.** Formats BeatNeat does not read are compared too. A missing one is
  `unexpected`.
- **What was not compared.** `not_compared` (`kind` `unreadable`) names each backup folder, file or
  link that could not be looked into, with `unread_path` and `problem`. A repaired, converted or
  removed song that nothing shows to be whole has `problem` `no_original`. A pair whose folder does
  not answer is left out (`mirrors[].skipped`: `mirror_unreachable` or `library_unreachable`). A
  Library folder without a mirror folder is in `mirrors` with `skipped` `no_backup`.
  `system_folders` names the recycle bins at the top of a mirror drive that were not looked into.
- **Complete.** `clear` is true only when every song of the mirrors is in the Library: the
  comparison ended, `listed` is more than 0, no mirror is `skipped`, empty or probably the wrong
  folder, and no row has another class than `poorer_duplicate`.
- **Removed in BeatNeat.** `removed_in_app` counts the `removed_by_app` rows. With one of them
  `clear` is false: nothing else may be missing, but these songs are.
- **Restores.** A removal whose managed-recovery copy is present and whose path is free names it
  (`restore_operation_id`; all of them in `restore_operation_ids`): pass them to
  `library.recovery.restore.preview`, then `.execute` with its `confirmation_id`. The result's
  `undo` starts [the Undo of the restore](full-auto.md#planned-batches).
- **One row for each song.** A song missing in two mirrors is one row: `copies` names each
  `mirror_path` with its `mirror_size`, and the counts count it once.
- **The right folder.** `mirrors[].matched` says how many of the `files` of a mirror have a place in
  the Library now or in its records. Almost none: the mirror folder is probably a level too high or
  too low.
- **Reports.** The report is kept under `<data folder>/backup-compare/` (the six newest);
  `report_id` pages through it again with `classes`, `kinds`, `limit` and `offset`. A stopped
  comparison is kept per mirror set and the next run goes on from `next_offset` (`fresh` starts
  over, and so does a run that finds other files in the mirrors than the stopped one listed). The latest manifest check's findings join the report (`source` `manifest_check`);
  `manifest_check` true runs a check first.

## Genres an older write lost

`library.genres.loss_audit` (read-only) lists the files whose earliest FLAC, Ogg, MP4, WMA or APE
write left fewer genres than its before-image held: `current_genres`, `before_genres`,
`lost_genres`, `restored_genres`, `kind` (`collapsed` or `replaced`), `origin` (`journal` or
`backup_file`) and the write (`operation_id`, `occurred_at`, `tag_system`). `read_backups` false
keeps it to the database (`counts.backup_not_read`). The genre repair plans the same files with
reason `lost` under `genre_loss_restore`.

## Measuring mood, tempo and key overnight

Five settings set a nightly window for the batch measurements:

| Setting | Values | Default |
|---|---|---|
| `overnight_measure` | `off` or `nightly` | `off` |
| `overnight_measure_start` | local `HH:MM` on the hour or half hour | `02:00` |
| `overnight_measure_end` | local `HH:MM` on the hour or half hour; at or before the start ends the next day | `06:30` |
| `overnight_measure_tempo_key` | `true` or `false` | `true` |
| `overnight_measure_mood` | `true` or `false` (used only with the mood add-on) | `true` |

The process that holds the writer lease acts: the automation server, or the desktop while it
writes. It looks once a minute.

- **At the window's start** it continues the paused or interrupted runs of
  `library.tempo_key.batch.measure` and `library.mood.batch.measure` that the schedule started.
  Without one, it starts a run with `{"scope": {"library": true, "unmeasured_only": true}}`.
  Tempo and key and mood run side by side. The nightly tempo and key scope includes supported
  tracks with protected tags and tracks measured under an earlier rule. The field policies
  govern tag suggestions. A failed read keeps any earlier measurement in place.
- **At the window's end** it asks the running ones to pause. They stop at the next track
  boundary and keep their checkpoints (`stop_reason` `schedule_window`). A Pause that is refused
  (the writer handing over, for example) is asked again at the next look, until one is accepted.
- **A kind turned off inside the window** (`overnight_measure_tempo_key` or
  `overnight_measure_mood` set to `false`) pauses that kind's run the same way (`stop_reason`
  `schedule_disabled`); the other goes on. Turning off both does not end the window. Turned on
  again in the same window, it continues. Continued with `operations.runs.resume` while it is
  off, it is yours: the window's end leaves it running, night after night while it stays off.
- **Unavailable folders** are checked again each time a run continues. If none of the run's
  folders answers, the run stops with the reason and can be continued. A partially available
  night finishes the other folders. `missing_folders` names the unavailable folders and
  `waiting_count` counts the songs still waiting. They have no recorded result and remain
  eligible for the next night. A fixed list started by a person pauses for Continue instead.
  A folder lost during measurement gets one more try at the end. A night with zero measured
  songs leaves the previous night's suggestions on Home.
- **A missed window** (the computer asleep, the program closed) is not made up; the next window
  starts.
- **A change of writer inside the window** (a drain, Take over writing, the desktop closing)
  hands over: the new writer continues the runs the old one paused on its way out
  (`stop_reason` `drain` or `closing`). Outside the window they wait for the next one.
- **A restart in the day** never continues them. The runs carry `"_scheduled_by":
  "overnight_measure"` in their arguments, so the restarted server's pass leaves them paused
  (`runs.restart_resume.left_paused`, `reason` `scheduled`).
- **Your controls win.** The schedule continues only its own pauses (`schedule_window`,
  `schedule_disabled`, kept on the run: `pause_origin` while asked, then the `stop_reason`), a
  writer's way out and ended programs, never yours. A run paused with `operations.runs.pause`
  (`stop_reason` `paused`) waits for your own `operations.runs.resume`, whenever you paused it:
  no window continues it, this one or a later one, whichever writer sees it. If you continue a
  failed overnight measurement and then pause the new run, it also waits for you. A run that
  ended before reaching your Pause (interrupted, `pause_origin` `user`) waits as well. Home and
  Activity say "Paused by you; Continue to let the nightly window carry on". Your Pause replaces
  the schedule's if the run has not stopped yet, never the reverse; a Pause of yours on a run the
  schedule already paused makes that pause yours (`outcome` `paused_by_you`). A run continued
  outside the window keeps running, and `operations.runs.resume` works at any time (its
  arguments cannot name a schedule).
- **Moved on.** Each Pause and Continue of the schedule names the segment it saw, and a
  Continue the stop reason: a run you paused and continued meanwhile is refused (`moved on`) and
  left as it is. A kind turned off whose Pause was refused is yours once its run is on a later
  segment, and the window's end leaves a run you continued after its kind's pause running.
- **Only the writer acts.** A look changes nothing unless this process holds the writer lease,
  in the database as well as in its own flag; each change it makes (marking a run interrupted,
  a Pause, a Continue, a start, saving its state file) checks that again inside its own
  transaction, after taking the write lock, against the lease it was admitted under (its holder
  and acquisition time, not the computer and process number). A desktop that lost the lease
  changes nothing: once a change is refused the look ends without saving its state, and a start
  that was refused is not counted as tonight's, so the next look asks again.
- **Measurements follow the lease too.** A measurement's segment takes a writer permit when it
  starts. Each checkpoint commit (its tracks, their current measurements, mood observations) and
  the run's own progress and end first check that the lease row still names that permit, in the
  same transaction. Once another program holds the lease, nothing more of the segment is saved
  (a chunk still being read is measured again by the writer), and the run is left to the
  writer. A closing window or a drain does not stop these writes: the last checkpoint and the
  Pause are still saved while the lease is this program's. Before the permit is taken, the run's
  start, progress and end follow the lease the run recorded (`progress.writer`) the same way.
- **When the lease came back.** A segment the lease stopped ends `interrupted`
  (`writer_lease_lost`) rather than failed, also when the lease moved just before it started;
  its unsaved tracks are measured again. Once this program writes that end, a Pause of yours
  asked meanwhile is kept with it, and a Cancel ends it `cancelled`. The end is written as soon
  as this program holds the lease the run was started under again and may write: at once when
  it took the lease back during the segment, else within about a second of getting it back
  (after a writer's own start-up recovery, for instance), and at the latest when the program
  closes while it still holds the lease. A refused attempt is tried again every few seconds.
  Until then Continue says the run's end is still being saved; try again in a moment. The next
  look after the end is written continues it. While another program holds the lease, the run
  is that writer's to recover.
- **Ended programs.** Each look first marks interrupted a tracked run its owner no longer owns,
  once its work has settled. Each segment records the writer lease it runs under
  (`progress.writer`), so ownership follows the lease, not the process number: a run is its
  owner's while it is one of this process's, or while its recorded lease is the current one. A
  run whose owner lost it is settled when its process here has ended or its number belongs to
  another program now (0.9.10: the owner says when its process started), or when it has not been written for longer than a lease lasts (90 seconds),
  or, for a program on this computer, not since the current lease was acquired. A program on
  another computer always needs the 90 seconds, since the two clocks may differ. A former writer
  that still runs but no longer holds the lease is not the owner, and its commits are refused
  (above). The share's reads count a run by the same rule. An interrupted run you continued is
  followed to the run that continues it.
- **Its state** is `overnight-measure-state.json` in the data folder.
  If the writer stops after starting a run but before saving this file, the next look
  in an enabled window checks the latest run started by that schedule for each kind.
  It follows the run's continuation and respects a Pause from you. A run you started
  independently stays under your control. A cancelled or completed start counts for
  its original window. A refusal before any work allows a new attempt.
- **Tempo and key are left out** while neither `field_policy_bpm` nor
  `field_policy_initial_key` can suggest a tag (both `never_change` or `strong_evidence_only`):
  the batch would have no candidates, and Home does not count them.

**Reading the share.** The measurements share one budget of `file_read_processes` files at
once (the smaller of `worker_processes` and `nas_read_lanes`). While a tempo and key run and a
mood run both run, mood can use half (rounded down) and tempo and key the rest. If the model
memory limit leaves some of mood's share unused, tempo and key can use those lanes. A run holds
what it was given until its next checkpoint or its end, so a run that starts while another still
reads with every lane waits until that one's next checkpoint gives half back. Runs of the same
kind take turns in the order they asked: a second one gets nothing while the first holds lanes.
With one lane, mood waits until tempo and key end. A run takes every lane again at its next
checkpoint once the others ended. A run whose process ended (a crash) holds nothing back. When a
tempo and key run is asked to stop, no further read goes to a worker (it looks at the request
before each read and every 0.2 seconds while it waits for one), the reads already out are told
to stop at once and waited for up to 35 seconds, and its lanes are let go only once those reads
are over, even after the run itself paused. A Continue of the run waits for them too, and
says so in its `progress.waiting_for` (`reason` `reads_finishing`, `count`, `message` "2 reads
still finishing"), which Home shows beside it. A read still out after those 35 seconds (one that
never looks at its stop request) keeps its lanes until it ends or the program exits: its worker
is not ended by force, which could leave its decoder running. A run counts as running for the
share only while its program still runs it: one of this process's run managers, or the process
whose writer lease the run was started under (the lease holder recorded in its
`progress.writer`), while that lease is current. A reused process number does not count.

**Mood in worker processes.** Mood measures several tracks at once, each worker process with its
own CLAP and Essentia models (one processor thread each, about 1.5 GB). The count is chosen when
the run starts or continues: at most the read lanes above, at most 8, and only as many as leave
8 GB of memory free. One measures in the server's own process. The workers end with the run.
On Pause, Cancel or the window's end no new track goes to a worker, and the tracks being measured
are told to stop (their FFmpeg ends within a second; the request stays until each of them is
over, even one still loading its models). Two mood runs at once each have their own workers.

`unmeasured_only` is a `scope` argument of `library.tempo_key.batch.plan`, `.measure`,
`library.mood.batch.plan` and `.measure`. It keeps only the Library tracks without a current
measurement of that kind. Measurements belong to the path, size and modification time that
were read. Tempo and key results from before the vote are eligible for a new nightly pass.
A manual measurement can retry every failed or inconclusive track. Only unattended runs
defer stable decoder failures, missing audio and abstentions. They try again after a file or
decoder-rule change. Interruptions, timeouts, locks and missing files stay open. Each attempt
keeps its own outcome. A suspect read is retried once unless the decoder found no audio stream
or already retried a verified ID3-before-RIFF file with the MP3 reader. If a folder remains
unreachable, the run keeps its saved progress for Continue.
MusicBrainz's check of matched tracks refuses the argument.

**Continue after an outage scan.** A later segment uses the saved paths and checks them against
the currently registered folders, including folders the last scan marked unavailable.
The saved scope and source identity checks still apply to each remaining track.
When the last scan marked a path missing, Continue can keep a reading for the returned
file after rechecking its revision. A rescan must make the track available again before
the Library can show it or accept a mood confirmation. Hidden, staging and retired paths
stay excluded.
If the decoder could not start, correct `ffmpeg_executable` before calling
`operations.runs.resume`. The later segment uses that executable with the saved tempo and key
policies or the original mood model and profile.

The measurements write nothing to the files. Tempo and key measure up to three non-overlapping
windows. Songs from 45 seconds use three 15-second windows. Songs from 30 seconds use two.
A place needs at least 90% of the requested samples, shortened at a known song end.
A few milliseconds too many, as Ogg Vorbis files can give, are cut off. A much longer answer
fails that place.
One 15-second place permits one error line. More than three lines across all places reject the
song. With no known duration a single 45-second opening allows three lines for tempo. Its
12-second key opening allows one, counting every unassigned line against the key.
Other places can vote when one fails. The original key majority still applies.
`decoder_windows` records counts and shares before padding. `decoder_note` reports a skipped
faulty spot. `failure_kind: no_audio` identifies a missing audio stream.

Each run records the file revision, decoded-window hashes and vote counts. The current
measurements and decoder observations survive run pruning. After an abstention,
`retained_bpm` and `retained_initial_key` identify earlier values that are still useful for
filters and smart playlists. They are unconfirmed and never enter the proposed tags.
`retained_count` counts affected tracks. A later positive vote replaces only the field it
confirmed. The nightly pass revisits older tempo measurements regardless of fingerprint.
`library.tempo_key.batch.results` (`suggestions_only: true`) reads the suggestions.
`library.tempo_key.batch.preview` verifies the
revision and records the full file digest before offering a confirmation. Optional `tags`
(`bpm`, `initial_key`) chooses the tags to write, and `existing` (`settings`, `keep` or
`replace`) what happens to a tag that has a value. Neither needs a new measurement, and a tag
that Settings protects stays protected. For many tracks submit the preview with
`operations.runs.submit`: it reports progress and can be cancelled.
`library.tempo_key.batch.execute` rechecks that digest and uses the normal verified write and
Undo. Earlier results with a recorded whole-file digest can still be previewed.

**Songs that no measurement opens.** The count before the start (`library.tempo_key.batch.plan`,
`library.mood.batch.plan` and `library.leveling.plan`) and the result of the measurement have two
numbers for them. Neither is part of `total`, and no drive is asked for them:

- `out_of_reach_count`: the last scan could not reach these songs of the scope, because their drive
  or folder did not answer. Nothing is known of them. Never report the scope as done or as "nothing
  found" while there are any: connect the drive and scan.
- `gone_count`: somebody deleted or moved these files. There is nothing to do.

A measurement of tempo and key or mood keeps the numbers of the moment its songs were chosen, also
after Continue. A result from a version before 0.9.10 has neither number.

**Which songs have no reading.** With chosen `paths`, `library.mood.batch.plan` and the result of
`library.mood.batch.measure` name each file that is not measured in `not_measured`, with its `status`:
`not_in_library`, `unavailable` (out of reach at the last scan), `gone`, `unsupported_format` or
`measured_already`. `library.mood.readings` counts them in `left_open`:

- `read` is the number of songs that were measured.
- `unread` has the songs without a reading by reason. For the whole Library `not_measured`,
  `unavailable` (the last scan could not reach them) and `unsupported_format` count too.
- `without_mood` has the songs that were read, have no mood tag, and got no clear mood.

**Mood tags for many songs** work the same way:

- `library.mood.batch.preview` takes the `run_id` of a mood measurement and the exact
  `paths`. It lists the mood to write per song, and each song it leaves out with the reason: it has
  a mood tag, it changed since it was measured, or the measurement gave no clear mood.
- `library.mood.batch.execute` takes the `confirmation_id`. It works once, for 20 minutes. The
  write is a run: Pause and Cancel take effect between songs, and Continue never writes a song
  twice.
- `library.mood.batch.writes` lists the last writes, newest first: `run_id`, `status`, `written_at`,
  `written_count`, `undone_count`, `standing_count` and `first_track` (the first song that stands,
  or null when none does).
  The numbers come from the journal, so a write that ended early counts, and so does an Undo in
  Activity. `standing` (true) leaves out the writes
  that are undone whole. With a `run_id` it returns that write and its files (`items`).
- `library.mood.batch.undo` takes the `run_id` of that write and undoes everything it wrote, newest
  first. Pass `operation_ids` instead to undo single songs. It is a run, too: the songs are in its
  `result`. A song that changed since, or that fails, is listed in `left_out` with its reason. Songs
  that were undone before are in `already_undone`. The others are still undone. `library_behind` lists restored songs the Library could not follow yet;
  the next Undo or start settles them.
- A song whose write was interrupted, such as by a drive that went away, is finished first and then
  undone. If that isn't possible yet, it is in `left_out`, and the same Undo takes it later.
- While one Undo of a write goes on, a second is refused with "This run is already being undone."

A BPM and key write and a mood write have this in common:

- `library.tempo_key.batch.writes` and `library.tempo_key.batch.undo` do the same for BPM and key.
- `history.activity` shows one write as one row with its full `count`. Its `undo_operation_id` is
  the `run_id`.
- A song undone while the write is paused stays undone after Continue. The result says so.
- When the recovery folder can't be reached or has no room left, the write pauses by itself. The
  songs written so far are in its result, and `message` says what to check. Then choose Continue.
- A write that ended with the program can be continued with `operations.runs.resume` like a paused
  one, also when the continued write ended, too.

Mood needs a known duration of at least ten seconds. It requests up to 10.5 seconds from
the middle and takes the first ten seconds received. It pads only a short tail of at most one
second and accepts at most one decoder error line. Review keeps the exact full-file digest.
A mood batch hashes the file once, then checks its size, modification time, filesystem change
time and file ID again after analysis. Both kinds recheck each worker's file revision
before saving the batch page. These checks can detect only changes the filesystem
reports. The full-file checks before a confirmed write still apply.

Example, in the terminal:

```powershell
uv run beatneat automation call library.tempo_key.batch.plan --input '{"scope": {"library": true, "unmeasured_only": true}}'
```

## Library statistics

BeatNeat keeps a history of the Library's statistics, so charts can show how the Library changes
over time (Home's trends and the Analytics workspace read it). The history stays in the local
database: nothing is sent anywhere.

- **Snapshots.** The process that holds the [writer lease](servers-clients-and-runs.md#writer-readiness-drain-and-restart)
  (the API server, the MCP server or the desktop) takes a snapshot the first time it looks each
  local day (`daily`, within a minute of its start), after a completed scan (`after_scan`), once a
  burst of applied changes has been quiet for five minutes and no write runs (`after_apply`: a
  Full Auto batch yields one snapshot when it ends), and on request (`manual`,
  `library.statistics.snapshots.take`). Only a ready writer takes a snapshot.
  [Terminal calls](servers-clients-and-runs.md#terminal-calls) send this request to the local
  API server when it holds writing.
- **What one holds.** Scalar figures (`track_count`, `album_count`, `artist_count`,
  `total_bytes`, `total_duration_seconds`) and the metric groups: `formats` (counts, bytes and
  playing time by extension), `bitrate_bands`, `lengths`, `identification` (fingerprinted,
  identified, unidentified and every state), `covers` (embedded, a reviewer's cover, either, none,
  and `unread` for files whose tags could not be read), `genres` (tracks, by their first genre that
  is not junk, and albums by their most common genre; the 50 most common, the rest in `*_other`,
  tracks without one in `tracks_none` and unread files in `tracks_unread`), `years` and `decades`
  (tracks, artists and albums), `proposals` (Review states and the Library's pipeline partition),
  `duplicates` (copies sharing one stored audio fingerprint, which `library.duplicates.audit` then
  proves), `integrity`, `tag_status` and `unsupported_audio`. The Library is what the desktop lists: rows under the saved roots, not
  marked unavailable, not hidden ([What counts as your
  library](../business-logic.md#what-counts-as-your-library)). Albums and artists compare without
  letter case and spacing.
- **Changes.** `changes` counts what was applied since the snapshot before it, by kind: `tags`
  (committed file Applies, single or in a batch), `moves_renames`, `covers`, `removals` (to the
  Recycle Bin or the managed recovery folder), `restores` and `undos`; `totals` cumulates them
  since the first snapshot, so the changes between any two snapshots are the difference of their
  totals (also after retention removed the ones between). The first snapshot, and one after a
  database restore moved a journal back (`marks_reset`), has `changes` null.
- **Times.** `taken_at` is UTC; `taken_at_local` is the reading process's local time;
  `local_date` and `utc_offset_minutes` are the taking process's, so a day is the user's day.
  `since` and `until` take ISO 8601 date-times or local dates (a whole day).
- **Selecting metrics.** `metrics` names groups or paths below them (`formats.counts`,
  `genres.albums`); `["all"]` returns every metric. A list without `metrics` returns the scalar
  figures, `changes` and `totals` only, which is what a chart of a few series needs.
- **Trend.** `library.statistics.trend` compares the latest snapshot with the latest one taken at
  least `days` before it (else the oldest, `baseline_complete` false): each count's `latest`,
  `baseline`, `change` and `percent`, and `applied` (the changes in between, by kind).
- **Retention** (`library_statistics_retention`, after each snapshot): `standard` (default) keeps
  every snapshot for 90 days, then the last of each local day up to two years, then the last of
  each ISO week; `compact` 30 days and a year; `keep_all` keeps all. A snapshot is about 5 KB for
  an 18,000-track library and takes well under a second.

Examples: `POST /v1/library/statistics/snapshots/list` with
`{"since": "2026-11-01", "metrics": ["formats.counts", "covers"]}`;
`library_statistics_trend({"days": 7})`; and in the terminal:

```powershell
uv run beatneat automation call library.statistics.trend --input '{"days": 30}'
uv run beatneat automation call library.statistics.snapshots.take
```

## Analytics

The Genre explorer's figures (families over time, decade flows, the genre network, artists over
time) have their own page: [Genres over time](genres-over-time.md).

The figures the desktop's Analytics workspace shows are read-only operations: bounded SQL over the
local database, never a media file, a Plex request or a provider request.

- **Figures.** `analytics.metrics` returns the metrics of one `tab` (`overview`, `collection`,
  `formats`, `lengths`, `time`, `genres`, `artists`, `health`, `changes`, `plex`, `providers`;
  `overview` when nothing is named) and of the named `metrics` (`["all"]` for every one). Each
  metric has a `title`, a chart `form` (`stats`, `bars`, `columns`, `stacked_columns`,
  `stacked_bars`, `line`, `area`, `segmented`), a `unit` (`tracks`, `albums`, `artists`, `bytes`,
  `seconds`, `percent`, `changes` and others), its `source` (`library`, `snapshots`, `journals`,
  `plex`, `providers`), whether the `filters` applied (`filtered`), its `series` and its `rows`:
  each row's `key`, `label`, `values` (one per series), `share` of the `total` for a
  single-series part-to-whole chart, `other` (the rest, unknown or missing data) and `drill`.
  A group of names that differ only in ASCII case (genres, artists, folders) is labelled with its
  most common spelling, the same in every figure of a call. A junk genre (the `junk_genres`
  setting, `["BadMusic"]` by default) counts as no genre (`key` `""`, label "No genre") in every
  figure, filter and drill-down; the "No genre" row's `detail` says how many of its tracks have
  one.
- **Filters.** `filters` takes `folders` (absolute folders: the tracks below any of them),
  `genres` (compared without regard to ASCII case, as the charts group them; `""` is "no genre",
  junk genres included) and inclusive bounds `year_from` and `year_to`. Either bound can be
  omitted. These filters scope every `library` figure. Snapshot, journal, Plex and provider
  figures cover the whole library.
- **Which year counts.** Set `filters.year_by` to `release` (the default, the release you own),
  `original` (the earliest valid original year of an applied match, falling back to release)
  or `added` (when the app first found the file). A range leaves out tracks missing that year.
  For a 2011 remaster of a 1973 recording, `{"year_by":"original","year_to":1973}` includes
  the remaster if its applied match gives 1973. Pass the same filters to `analytics.tracks`.
  The year a song was played is available in [Genre explorer](genres-over-time.md#played-in).
- **Drill-downs.** A row's `drill` says where the desktop goes when the bar is clicked:
  `{"kind": "library", "facet": {"dimension": ..., "value": ...}, "level": ...}` (the tracks;
  list them with `analytics.tracks`, passing the same `facet` and `filters`),
  `{"kind": "history", "tab": ...}`,
  `{"kind": "workspace", "workspace": "duplicates" | "review"}` or
  `{"kind": "library_pipeline", "pipeline": "failures"}`. The figure and the listing use the same
  SQL expressions, so `analytics.tracks` returns exactly the bar's count of tracks.
  - `level` says what the figure counted: `tracks`, `albums` or `artists`. Pass it to
    `analytics.tracks` and an album or artist figure's listing adds `albums` or `artists`: how
    many of them the listed tracks are, which is the bar's value.
  - `analytics.tracks` also takes `facets`: several rows' facets, as the desktop's chart
    multi-selection opens them (Ctrl+click, Cmd+click on a Mac). It lists the tracks of any of
    them: facets of one dimension combine with OR (the 1950s or the 1960s), facets of different
    dimensions with AND. Up to 256 facets.
  - A track's year (the `decade` and `year` facets, the `year_from` and `year_to` filters) is
    its year tag from 1800 to next year, else the first or last four digits of its date tag
    when they are such a year (`1957-06-01`, `8/6/1957`).
  - Storage by folder's bars use the `top_folder` facet (the tracks whose folder directly below
    their innermost root is that one); the `folder` facet and the Folders filter keep every
    track below a folder. The average and median length tiles use `timed` (`yes`: the tracks
    with a known length).
- **Catalog.** `analytics.catalog` lists the eleven pages served by `analytics.metrics`.
  Every entry in `tabs` keeps its `tab` ID and includes its desktop `group` ID
  (`overview`, `collection`, `quality` or `changes_and_services`). For example,
  `collection` still requests Growth and storage. Genre explorer and Accuracy use separate
  operations. Each metric lists the pages that show it. The `left_out` list explains which
  figures the library cannot provide and why.
  `filter_options: true` adds the filter row's choices: the roots and the folders directly below
  them with their track counts, the genres (each once, in its most common spelling; junk genres
  left out) with theirs, `no_genre` (the tracks with no genre or a junk one) and the year range.
- **Time.** One read of the Library's tracks per call: a tab of a 190,000-track library reads in
  about 1 to 2 s, a filtered one faster. Provider requests and errors cover this month and the
  two before.

Examples: `POST /v1/analytics/metrics` with
`{"tab": "genres", "filters": {"year_from": 1970, "year_to": 1979}}`;
`analytics_tracks({"facet": {"dimension": "format", "value": "flac"}, "limit": 50})`;
`analytics_tracks({"facets": [{"dimension": "decade", "value": "1950"},
{"dimension": "decade", "value": "1960"}]})` for two decades at once; and in the terminal:

```powershell
uv run beatneat automation call analytics.metrics --input '{"metrics": ["tracks_by_format"]}'
uv run beatneat automation call analytics.catalog --input '{"filter_options": true}'
```

**[Automation](../automation.md)** · Previous: [Error handling](../automation.md#error-handling) · Next: [Review and Apply](review-and-apply.md)
