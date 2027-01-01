# Tags, names and identifiers

**[Automation](../automation.md)** · Previous: [Duplicates](duplicates.md) · Next: [Plex](plex.md)

CSV tag import, tags from name patterns, artist names and their unification, credits, MusicBrainz
release IDs, comment and album frames, spelling decisions and audits of written files.

## Custom text tags

`library.tags.inspect` reads existing custom text under `custom_fields`, keyed by stored
name with ordered text values. The same result is available on `POST /v1/library/tags/inspect`,
MCP `library_tags_inspect` and `automation call`.

`library.tags.custom.index` starts a run for Library files with no current custom text
projection. Use `POST /v1/library/tags/custom/index`, MCP `library_tags_custom_index`,
or `automation call library.tags.custom.index`. There are no arguments. The operation run
reports progress and time left. Pause keeps completed batches, and Continue goes on with the
same run and the remaining files; Cancel discards that progress. It reads native text tags and
updates the index only.

A Set action can name `custom:ShelfCode` and supply text, multiple text values, or null
to clear the selected field. The shared `tag_editor_custom_fields` setting lists the
names allowed for writes. The editor, CSV import and automation compare names without
regard to case. A setting change that removes write permission also invalidates a pending
write for that field.

| Format | Storage |
|---|---|
| ID3 | TXXX description and text |
| Vorbis comments | Native comment key |
| MP4 | Freeform text in the `com.apple.iTunes` namespace |
| APEv2 | Native text item |

The existing Apply and Undo operations use the same exact preview and file backup checks.
These fields are outside automatic proposals, Full Auto and identification.

## Import tags from CSV

`library.tags.import.preview` accepts these arguments on `POST /v1/library/tags/import/preview`,
MCP `library_tags_import_preview` and `automation call`.

| Argument | Value |
|---|---|
| `csv_base64` | The bytes of a comma-separated CSV, in standard base64. |
| `encoding` | `utf-8-sig` for UTF-8 with or without a byte-order mark, `cp1252` for Windows-1252, or `utf-16` with a byte-order mark. |
| `identity_column` | The exact header of the column that identifies each track. |
| `identity_kind` | `path` for recorded absolute Library paths or `id` for numeric track IDs from the same Library. |
| `field_columns` | An object mapping CSV headers to tag field names, such as `{"New title": "title"}`. |

On the CLI, use `--csv-file` to read the local spreadsheet without a base64 argument. For
example, save `{"encoding":"utf-8-sig","identity_column":"path","identity_kind":"path","field_columns":{"New title":"title"}}`
as `mapping.json` and run:

```powershell
beatneat automation call library.tags.import.preview --csv-file changes.csv --input-file mapping.json
```

The preview accepts up to 256 data rows and 4 MiB of CSV data. A custom mapping can name
a field such as `custom:ShelfCode`. A row mapped to an unlisted custom field is refused with
its spreadsheet row number and the field name. The preview lists exact `items` and
their source `line` numbers, field write-policy `refusals`, other `csv_refusals`, unchanged
rows and `write_count`. `tag_import_blank_cells` defaults to `keep`, so an empty mapped cell
keeps the current tag. The `clear` choice asks to remove the mapped value where allowed.

For a `ready` preview, review every before and after value, then send its `confirmation_id`
to `library.tags.apply` (HTTP `POST /v1/library/tags/apply`, MCP `library_tags_apply` or
`automation call`). Apply returns the transaction ID, backed-up paths and the Undo operation
(`review.undo` or `review.bulk_undo`). CSV preview calls run directly. The operation stores
the exact write plan for confirmation and raw CSV contents stay in the request.

### The import summary

The preview and the apply both return `import_summary`, the same data the desktop shows at the
end of an import:

| Field | Value |
|---|---|
| `status` | `ready` (a preview with changes), `imported`, `nothing_imported` or `not_imported` (the write did not finish). |
| `rows` | The spreadsheet's data rows. |
| `ready`, `imported` | Rows with changes ready to write, and rows written (after apply). |
| `unchanged` | Rows that matched a track but had nothing to change. |
| `skipped` | Rows that are not usable track rows. |
| `refused` | Rows whose change was refused. |
| `problems` | Each skipped or refused row: `row` (the spreadsheet row number), `column` (or null for the whole row), `problem`, `problem_label`, `outcome` (`skipped` or `refused`) and `reason`. |

The problems are `malformed_row`, `invalid_value`, `unmatched`, `unavailable`, `duplicate`,
`refused` (a field policy, a tag the format cannot hold or a changed file) and `not_written`.
Each problem is logged when it is found. The finished import is recorded in Activity
(`history.activity`, filter `tools`) with the summary and each problem row; the result names it
as `activity_operation_id`.

## Tags from file and folder names

`library.tags.names.preview` accepts up to 256 exact `tracks` (each with an `inventory_id` and
`path`). The `file_pattern` defaults to `{artist} - {title}` and matches the file name without
its extension. The optional `folder_pattern` uses `/` between the nearest parent folders
below the track's saved Library scan root.
Patterns use the editor's standard field names in braces with literal separators.
`{albumartist}` and `{tracknumber}` are accepted aliases for `{album_artist}` and `{track_number}`.

Use the typed HTTP route `POST /v1/library/tags/names/preview`, the MCP tool
`library_tags_names_preview`, or the generic CLI:

```powershell
beatneat automation call library.tags.names.preview --input-file name-pattern.json
```

Each matched row gives parsed `values` and its `sources` with `kind`, `name`, and `levels_up`
(0 for the file, 1 for the nearest folder). Unmatched or ambiguous rows are listed in
`unmatched`. `match_only: true` reads the indexed names for a draft without reading media or
issuing a confirmation. For an exact `ready` preview, review before and after values, then pass
its `confirmation_id` to `library.tags.apply`. Overwrites require `tag_names_allow_overwrite`
and the current field write policy. A changed overwrite setting requires a new preview.

## Albums that no database knows

Two operations tag an album that no provider knows. Both use the tag editor's preview, field
policies, backups and Undo, and both need `tag_editor_enabled`. One refused song refuses the
whole preview, as in the tag editor.

### Paste a track list

`library.tags.track_list.preview` takes up to 256 exact `tracks` (the songs of one album) and
the list in one of two forms:

- `text`: the pasted list, one track per line. `artist_first` says whether lines start with the
  artist; leave it out to read **Artist - Title** when every line has a spaced dash.
- `entries`: the parsed list. Each entry has a `title` and an optional `number`, `disc`,
  `artist` and `length_seconds`.

The text form reads a disc and track from `1-03`, `d1t03`, three-digit numbers (`103`, when
every number of the list has three digits) and `Disc 2` or `CD 2` headings. A four-digit number
from 1000 up (`1999 - Opening`) looks like a year and stays in the title. Automatic
**Artist - Title** reading is off when a part before a dash is only a number.

`matches` pairs songs yourself: each item has an `inventory_id` and a `line` (from 1), or
`null` to leave the song out. Other songs are paired by title, track number, a number in the
file name, length (within two seconds) and then path order. Each step pairs only where one
song and one line agree, and never across discs. The number steps use only the numbers the
lines give. A song's disc is its disc number, else a `CD 2` or `Disc 2` folder, else a
`2-03` or `d2t03` file name. A song on disc 2 or later pairs by number only with a line that
names its disc: a list numbered through the whole album would otherwise give it another disc's
line. Left without a line, such a song has `why_unpaired: "numbers_not_by_disc"`.

`fields` chooses what each line writes: `title`, `track_number`, `track_total`, `disc_number`
(only for a line with a disc) and `artist` (default all five). The track total is the highest
track number on the line's disc. `album_fields` sets `album`, `album_artist`, `date`,
`disc_number` and `disc_total` on every paired song; its disc wins over a line's. With
`fields` empty, only `album_fields` are written.

The result lists `entries` (with each `line`, `position` and `track_total`), `pairs` (each
song's `line`, `how`, `disc`, `length_differs` and `why_unpaired`), `unpaired_lines`,
`skipped_lines`
(headings) and `track_total` (`null` when the list has several discs), next to the usual tag
preview with old and new values. Pass a `ready` preview's `confirmation_id` to
`library.tags.apply`; `library.tags.undo` reverses it.

```json
{
  "tracks": [{"inventory_id": 12, "path": "M:\\Music\\Pier Tapes\\gd01t01.mp3"}],
  "text": "1. Early Light 3:45",
  "album_fields": {"album": "Live at the Pier", "date": "1977"}
}
```

### Copy album details

`library.tags.album_details.preview` copies the ticked `fields` from one `source` song to the
other `tracks`: `album`, `album_artist`, `date`, `genre`, `publisher` (the label),
`disc_number`, `disc_total`, `track_total` and `cover` (default all but `disc_number`). The
values are read from the source file. A field that is empty there is listed in
`skipped_fields` and never cleared on the other songs.

The cover is the source's front picture. `cover` in the result gives its size and SHA-256 and,
for each song, the current picture (`before`, or `null`) and the one the write embeds (`after`,
after the reduction to `artwork_max_dimension` and any conversion the format needs). A song
that already carries that picture is `unchanged`. A cover needs `embed_artwork` and follows
`field_policy_cover`. A song the write would refuse is a refusal of the preview: a format
without covers (WebM), a picture that cannot be decoded, or a last frame that needs a repair.

`library.tags.album_details.execute` takes the preview's `confirmation_id` once. It checks the
source still holds the picture, writes the tags (one tag Undo, `library.tags.undo`) and then the
cover (`artwork.undo` for each operation in `cover.undo`). `undo_order` lists the Undo calls in
the order they work: the covers first, then the tags. `status` `partly_written` means a cover
was not written: `cover.written` and `cover.planned` count the covers and `cover.reason` says
why.

## Large tag edits

A tag edit of more than 256 tracks, up to Unlimited (`tag_editor_batch_size`), runs as two
operation runs with one confirmation and one Undo:

1. `library.tags.batch.preview` with `tracks` (each `inventory_id` and exact `path`) and
   either shared `actions` or a `file_pattern` with optional `folder_pattern` returns a run.
   Follow it with `operations.runs.get`; Pause, Continue and Cancel work between chunks of 256. On
   Continue, the percentage includes saved chunks. The ETA appears once newly planned tracks
   establish a pace. The finished run's result has the counts, the changed fields, a sample of
   changes and of tracks left out, and the `confirmation_id`.
2. `library.tags.batch.items` pages through the plan. Use `kind` `changes`, `left_out` or
   `unchanged`, with `offset` and `limit` (up to 500). For a name preview with no writes, pass its
   `preview_id` in the paging call's `confirmation_id` field.
3. `library.tags.batch.apply` with the `confirmation_id` returns a run that writes each chunk
   as one verified bulk transaction. A track that changed since the preview is left out with its
   reason. Continue writes the chunks not written yet.
4. `library.tags.undo` with the result's `operation_id` restores every chunk, newest first. It
   also undoes a small tag edit.

The confirmation lasts as long as `operation_run_retention_days` keeps the preview run.

<a id="artist-names-0746"></a>
## Research conductors

One lookup per recording saves all its performance credits: the conductor, the
orchestra and the soloists. Call `library.conductor_research.run` with
`{"whole_library":true}` or the same
`tracks` as the Fill preview. Add `"conductor_only_manual":true` to exclude automatic
approvals. This counts approved recordings in the database, including pending manual
approvals. No file opens or provider requests are needed. The HTTP route is
`POST /v1/library/conductor-research/run`. The MCP tool is `library_conductor_research_run`.
For the terminal, save the scope in `scope.json` and run
`uv run beatneat automation call library.conductor_research.run --input-file scope.json`.

Show the person the returned `message` and `missing` count. Only with their consent,
repeat the same call with the returned `confirmation_id`. If it is absent, stop.
Only the latest count for the same selection and manual-only choice is valid. Its ID
expires in one hour and is spent when the run starts, even if no lookup succeeds.
The separate `retired` count covers recording IDs that returned HTTP 404 or 410.
BeatNeat skips these IDs while the answer is cached. Check their identification in Review.
The lookup sends the missing recording IDs to MusicBrainz, using the configured mirror
and fallback. It respects disabled lookups. Explicit consent works with **When cached**
and leaves automatic research unchanged.

For a large lookup, submit the confirmed arguments with `operations.runs.submit` and
use `operations.runs.cancel` to stop. Check `refreshed` and `remaining` on completion.
After a stop or outage, count again and ask about the remaining recordings. The saved
answers can now inform a separate Apply or Fill preview. Research never changes tags.

<a id="fill-missing-disc-titles-sort-names-and-artist-lists"></a>
## Fill missing disc titles, sort names, artist lists and conductors

For finished songs, enable any combination of `fill_missing_disc_titles`,
`fill_missing_sort_names`, `fill_missing_song_artists`, `fill_missing_conductor`,
`fill_missing_orchestra` and `fill_missing_soloists`. Each starts off. The Tag editor
setting and its selection limit are independent. Check each `song_artists` preview for
the ordered names or a reason. Fill can add a list only when the saved recording credit
matches the Artist and ordered artist IDs in the file. It never changes those IDs.
On unchanged rows, `guest_title` means the guest setting kept the guest out of Artist,
`missing_id` means a credited artist lacks a MusicBrainz ID, and `changed` means a
credit conflicts with the approval. On MP3 and MP2 files with ID3v2.3, a solo artist
gets `single`. That leaves the row unchanged if no other field needs attention. Only
collaborations get the `id3v23` reason. Servers cannot reliably read a list in that tag
version. These reasons alone do not raise `needs_research_count`.

With `song_artists_id3v24` on and full backups, Fill changes these files to ID3v2.4 when it
adds the list. Each one has a `tag_version` entry in `changes`, from `ID3v2.3` to `ID3v2.4`.
`fields_changed.tag_version` and `tag_version_count` count them, and `tag_version_note` names
the players that may not read them. With **Database history only** the list stays out with
the `id3v23_backup` reason, because Undo could not restore the older tag.

Use `library.tags.release.preview` with `{"whole_library":true}` or send `tracks` with the
exact Library IDs and paths as in a large tag edit. The dedicated HTTP route is
`POST /v1/library/tags/release/preview` and the MCP tool is `library_tags_release_preview`.
From the terminal, save the chosen scope in `scope.json` and run
`uv run beatneat automation call library.tags.release.preview --input-file scope.json`.

Follow the run with `operations.runs.get`. The preview uses saved research from the last
applied approval for the album. It only proposes additions to empty fields. Check
`needs_research_count`, `fields_changed` and `backup_note`. Use `library.tags.batch.items`
to inspect each page of changes, songs left out and unchanged songs. Use the `preview_id` as
the paging ID if there are no changes. Rows include the song path, reasons and any field notes.

**Conductors.** The optional boolean `conductor_only_manual` defaults to false. With
`fill_missing_conductor` enabled, send `{"whole_library":true,"conductor_only_manual":true}`
to restrict conductor additions to songs you approved yourself. Other fields keep their
usual scope. The confirmation includes this choice. Check each row’s `conductor` and
`notes.conductor` where present. Only a `ready` conductor can add a `changes` entry,
with `field` set to `conductor`, an empty `before` list and one name in `after`.

When `status` is `conflict`, the optional `conflict` code can explain why.
`conductors`, `spellings`, `qualified`, `partial`, `medley` and `works` distinguish
multiple conductors, competing spellings, a special role, a partial credit, a medley
and multiple linked works. The last two both need Review. For a conductor in a
different field, the `reason` names the field, such as `TXXX:CONDUCTOR`, `PERFORMER`
or `APEv2`. The existing credit stays in place. `duplicate_conductor` means the same
person was credited twice. An `exact_values` approval specifies the tags directly.

Read the preview’s `conductor_counts` as follows.

| Keys | What they count |
|---|---|
| `ready`, `without_work` | Proposed additions. The second count is the subset without a linked work, which can include songs with an orchestra. |
| `needs_research`, `unknown` | Missing or out-of-date evidence, or a current recording with no known conductor, respectively. |
| `retired` | Songs whose approved recording is no longer at MusicBrainz. Research counts distinct recordings instead. |
| `present`, `conflict`, `unsupported`, `excluded` | A name already present, a case for Review, an unsupported format or a proven automatic approval skipped by the manual-only choice. |
| `manual`, `full_auto`, `unproven` | The first two count approvals and can overlap the status counts. An uncertain automatic match counts only as `unproven`, even though its row keeps the `conflict` status. |

**Orchestras and soloists.** With `fill_missing_orchestra` or `fill_missing_soloists`
enabled, each row can carry `orchestra` and `soloists` with `notes.orchestra` and
`notes.soloists`. They use the conductor’s statuses, `proof` and `conductor_only_manual`
choice. A `ready` row adds a `changes` entry for `orchestra` (one name) or `soloists`
(each value “Name (instrument or voice)”, in MusicBrainz order). The preview counts them in
`orchestra_counts` and `soloist_counts` with the conductor’s keys; `soloist_counts.id3v23`
counts MP3 and MP2 files whose ID3v2.3 tags have no musician-credits field, and
`soloist_counts.not_classical` counts recordings that are not classical: the saved answer
names no conductor or orchestra and no work by a classical composer (the built-in list or
`credit_model_composer_names`). Neither status raises `needs_research_count`. Their
`conflict` codes are `orchestras` (two orchestras), `duplicate` (one orchestra credited
twice), `qualified` (a guest orchestra), `roles` (an instrument that cannot follow a name),
`many` (more than 32 soloists), and `spellings`, `partial`, `medley`, `works` and
`exact_values` as for the conductor. A credit in another field, such as `ENSEMBLE`,
`TMCL` or `PERFORMER`, keeps its value, and the `reason` names the field. An `alias_`
code, such as `alias_soloists`, names a known alias field as its format writes it, for
example `TXXX:SOLOISTS` or the Vorbis comment `SOLOISTS`.

BeatNeat writes the orchestra to `TXXX:ORCHESTRA` (ID3), `ORCHESTRA` (Vorbis comments) or
`----:com.apple.iTunes:ORCHESTRA` (MP4). Soloists go to `TMCL` (ID3v2.4 only), `PERFORMER`
(Vorbis comments) or `----:com.apple.iTunes:PERFORMER` (MP4), as MusicBrainz Picard writes
performer credits.

For a Full Auto approval, the row’s `proof` shows how the exact recording was confirmed.
It can be `fingerprint` for an unambiguous strong AcoustID match or `position` for the
recording at the approved disc and track. Position uses the album and track before
Apply and requires the release year or release ID to match. A missing disc number
requires a one-disc edition. A conflicting MusicBrainz ID rules out position proof.

Show the backup choice and obtain confirmation before sending the preview's `confirmation_id`
to `library.tags.batch.apply`. Both runs support Stop and Continue. After an interruption,
follow the new run returned by `operations.runs.resume`. It keeps the original selection
and confirmation. For an interrupted Fill, `operations.runs.list` and `operations.runs.get`
include committed songs even if the last progress update was earlier. This count grants
no permission to repeat a write. A later change to a song or its approval leaves that song out.
To read all such songs, page through
`library.tags.batch.items` using the result's `report_id` as `confirmation_id` and
`"kind":"left_out"`. With full backups, one `library.tags.undo` call using the
returned `operation_id` restores available originals. Before Undo, explain that restoring a
song clears any Review approvals given after Fill. A changed or held song or an unavailable backup
appears in `left_out`. Submit the Undo through `operations.runs.submit` to follow progress and
cancel between transactions. A later Undo skips `already_undone` receipts. Each Tag editor
transaction stays atomic even when one missing original prevents its entire group from returning.

If a file or byte limit ends a preview early, show `limit_note` and link to `limit_setting`.
Only the proposed songs are covered by the confirmation. After Apply, page through the
`deferred_count` remaining songs with `deferred_id` as the paging ID and `"kind":"left_out"`.
Use their inventory IDs and paths for a fresh preview. A deferred list grants no write.
Database history reserves space for the largest temporary original and saves tags for Undo.
A storage pause includes `written` and `message`. Resolve the issue before resuming the same run.
A space refusal before the first claim keeps the confirmation available. Continue checks the
remaining space and tries a small temporary write in the recovery folder before spending the
next approval. A read-only, open or newly saved song goes into `left_out` once its transaction
has safely stopped. An unsettled transaction pauses the run for recovery.

## Artist names

Many artists are listed several times with different spellings, and the library should name each
artist one way. Plex compares album-artist strings exactly, so "AC/DC" and "AC⁄DC" (a U+2044
fraction slash an older tagger wrote for "/") are two Plex artists, while research compares artist
names folded, so a file spelled "Bachman Turner Overdrive" would keep that spelling even after a
full write. The artist-name operations find every identity's spellings, choose one canonical
spelling and unify the files and Plex to it.

**Identity.** One artist identity is one `artist_spelling_key`
(`domain/artist_names`): look-alike stand-ins (U+2024, U+2236, U+2044, U+2215, U+2217, U+29F5, a
fullwidth colon or question mark outside CJK text, U+01C0 standing for "|") read as their real
characters, typographic and ASCII dashes, apostrophes and quotes are one, case does not count, a
leading "The" or a trailing ", The" is dropped, "&"/"+"/"and" are one, and spaces, dots and hyphens
(spaced or dotted initials) are not part of the key. Every letter with its diacritics and every
digit must still agree ("Dan O'Day" is not "Alan O'Day"; "Beyoncé" and "Beyonce" are a review
relation). Evidence refines it: the MusicBrainz artist research gave the files (the current run's
applied, selected or best MusicBrainz recording, when its credited or canonical name is the file's
spelling), the local alias graph (`provider_artist_aliases`: a name that belongs to exactly one
artist id), and Plex's agent guids (`plex://artist/...`).

**Canonical spelling** (`decision.canonical`, with `canonical_source` and `alternatives`):

1. a user override (`source: user_override`; for example Bachman–Turner Overdrive with an en
   dash U+2013);
2. with `artist_name_canonical_source: "plex"` (default), the title of the identity's one Plex
   agent-matched artist, look-alikes written as the real characters (`plex`), even when
   MusicBrainz styles it differently ("blink‐182" over "Blink‐182" here, since Plex says
   "blink‐182"); MusicBrainz's spelling is listed under `alternatives`;
3. MusicBrainz's name when it is a spelling of the identity (`musicbrainz`);
4. the spelling most files use without a look-alike (`majority`).

`"musicbrainz"` swaps 2 and 3. A spelling with a look-alike stand-in is never canonical.

**Artist names in your own alphabet (0.9.8).** With `artist_names_alphabet: true` (off by
default), an artist written in an alphabet outside `artist_names_alphabet_scripts` (default
`Latin`) takes its MusicBrainz primary alias for the first language of
`artist_names_alphabet_languages` (default `en`) that has one (`source: alphabet`, with
`alternatives.original`). It comes after a user override and the band's preferred spellings and
before Plex (step 2); the order lives in `domain/artist_alphabet.ALPHABET_BEFORE_PLEX`. The rule
converts every spelling of the identity at once (variant `kinds: ["alphabet"]`, class `auto`).
A pair converts one MusicBrainz artist only, and stands only when the library's evidence allows
it: research naming the original for another artist too (`two_artists`), or the name in your
alphabet taken (`name_taken`: research proves a file of that name is another artist, another
pair's artist takes it, a file of that name is one nothing proves, or Plex's agent matched the
two names to two different artists) keeps the name. The evidence is per file and is checked on
every read, so another artist proven for the name after a conversion stops the pair. Without
such an alias the name stays: nothing is derived from the sort name. The converted spelling is
never recorded in the authority; a confirmed conversion records the files it wrote (provider
cache `artist-alphabet`/`converted:v1`, by inventory record, which a later Rename or move keeps)
as proof of who exactly those files are. Pruning the database keeps saved aliases, and a lookup
counts a converted artist whose aliases are gone as `missing`. With the setting
off, only those files, while they still hold the written name, are offered their original name
back (`canonical_source: musicbrainz`, the converted name as `alternatives.alphabet`, variant kind
`alphabet`, class `auto`); no other file of that name is offered anything. Approvals convert a name only when the pair's
artist is one of the candidate's MusicBrainz artists; in Full Auto the album artist follows the
artist. A saved answer stays in effect after its cache days. A file whose separate list of
artists is in another alphabet is refused (`reason: separate_artists_list`). A
recorded spelling (a confirmed unification) stays canonical while the sources still name the same
identity (`alternatives.computed` shows the current choice when it differs).

**Classes** (per variant; an identity lists `classes` and its `class`):

| Class | Meaning | Unified |
|---|---|---|
| `auto` | Look-alikes, case, typography, "The", "&"/"and", spacing within one identity; no research needed. `kinds` names what differs (`lookalike`, `typography`, `case`, `article`, `conjunction`, `punctuation`). | yes |
| `featured` | "X feat. Y", "X ft. Y", "X featuring Y", "X (feat. Y)", "X with Y": album artist -> X (Plex files the album under one artist); track artist per `featured_artist_policy` (`primary_only`: X; `include_featured`: X, the join style, Y). | yes |
| `review` | An alias or a typo MusicBrainz proves (`kinds: ["alias"]`, `proof`: research or the alias graph and the artist id), diacritics (`diacritics`), or an accompaniment credit ("X & His Orchestra") nothing proves to be the leader. | only for identities named in `identity_ids` with `classes` including `review` |
| `needs_decision` | Two or more Plex agent matches share the identity, or there is no Plex match and MusicBrainz's name differs beyond styling (Kanye West / Ye). An override resolves it. | after an override |
| `keep_separate` | Distinct artists: research links the spelling to another MusicBrainz artist (The Spinners, US and UK), or Plex or MusicBrainz knows a featured or accompaniment credit as an artist of its own (Bob Wills & His Texas Playboys, Roy Acuff and His Smoky Mountain Boys). Distinct MusicBrainz artists and distinct `plex://artist` guids are never merged. | never |

Duets and joint credits ("Betty Everett & Jerry Butler") are their own identity; only their own
spelling variants unify. A tag with several values ("A; B") is never unified.

**Audit (read-only).** `library.artist_names.audit` arguments:

- `classes` (any of the five);
- `query` (a substring of any spelling, case-insensitive);
- `identity_ids` (`"k:<key>"`, 1-100);
- `limit` (1-500, default 100), `offset` and `report`;
- `refresh` (rebuild the model instead of the 10-minute cache).

`classes: ["alphabet"]` (0.9.8) lists the artists written in another alphabet, also those with
nothing to change yet. Each such item has `alphabet` (`status`: `in_your_alphabet`,
`needs_lookup`, `no_name`, `two_artists`, `name_taken`, `no_artist_id`, `kept` or `restore`;
`original`, `name`, `artist_id`, `musicbrainz_url`, `message`; a `two_artists` or `name_taken`
item also has `blocking`: `files`, how many files keep the name, and `paths`, the first ten), and
the response's `alphabet` counts them and lists
up to 100 artists without a name in your languages, each with its MusicBrainz page.

**Look up names in your alphabet (0.9.8).** `library.artist_names.alphabet_lookup.run` without
arguments counts the artists in another alphabet whose MusicBrainz aliases are not saved yet
(`artists`, `missing`, `refresh`: saved answers past their cache days, also of the artists
behind converted names, `cached`, `names_in_your_alphabet`, `without_name`) and returns a
single-use `confirmation_id` (one hour). Sending it back runs the lookup: one
`GET /ws/2/artist/{id}?inc=aliases` per artist at MusicBrainz's rate, saved in the provider cache
(fixed-ID cache days) and in the alias graph. It needs online lookups and the setting on, writes
no file, and stops at an outage (the next run goes on). An artist is looked up only when research
or the alias graph ties the library name to one MusicBrainz artist (research naming two artists
proves nothing). Both steps save the evidence of the library's names approvals check pairs
against. An answer for another artist (MusicBrainz merged the two) is kept for the asked ID.

The model reads current inventory rows once, skipping tracks in the configured intake folders
and their subfolders. It also reads the Plex artist catalog
(`GET /library/sections/{key}/all?type=8`, 2,000 a page), the research evidence (one read of the
current MusicBrainz candidates, then only the chosen recordings, by index) and the alias graph.
On a large library a first check can read for minutes. Submit it with `operations.runs.submit`: the
run counts the library's songs over the whole check, says which step it is in, and ends within a
moment of `operations.runs.cancel`.

Each item:

- `identity_id`, `key`, `name`, `canonical`, `canonical_source`, `status`, `reasons` with
  `status_messages`, `alternatives`, `plex_guid`, `musicbrainz_id`, `class` and `classes`.
  `name` is the canonical spelling; an identity without one (it needs a decision) is named by its
  most common spelling, and equally common spellings by the names themselves (ignoring case and a
  leading "The", "A" or "An", then the exact text), so the name is the same on every computer
  whatever order its disk lists the files in;
- for an artist of `artist_name_preferred_spellings`: `preferred_spelling`, `own_pick` (you chose a
  spelling yourself, which wins) and `one_artist` (the identities the list names as this artist);
- `files` and `files_to_change` (distinct files; `files_to_change_by_class`);
- `tag_values` and `tag_values_to_change` (artist plus album-artist values);
- `spellings` (with `artist_files`, `album_artist_files`, `canonical`, `lookalike`);
- `variants` (field, value, files, target, class, kinds, reasons, proof);
- `plex_artists` (rating key, title, guid, `role`: `canonical`, `duplicate` to merge after a
  unification, `distinct` never merged);
- `musicbrainz_evidence` (most files first, then by artist id).

The response has `summary` (library-wide counts by class: identities, spellings, files, tag values;
canonical sources; Plex duplicate artist items), `filtered_summary`, `sources` (rows, manual-lane
rows, Plex status, research rows, alias names, overrides), `performance`, `order_note` and `undo`.
`sources.out_of_reach_count` songs are in no other number: the last scan could not reach them. Say so.
`sources.gone_count` files are no longer there (0.9.10).
With `report: true` every selected identity is written to
`<data>/reports/artist-names-<UTC>-<id>.jsonl` (a `header`, one `identity` line each, a `summary`).

Artist-spelling counts exclude configured Intake folders and their subfolders. While the list
is empty, nothing is excluded.

**Overrides.** `library.artist_names.overrides.set` takes `canonical` and optionally `identity_id`
(else the spelling's own identity) and `note`. The spelling must be one of the identity (an alias
is unified from the review list instead) and carry no look-alike stand-in. It can also be another
name of the same artist in `artist_name_preferred_spellings`: the artist then has that name's
`identity_id` (returned), and an earlier choice for the artist is replaced (`replaced` in the
event). `overrides.remove` takes `identity_id`, and the preferred spelling applies again. The audit
and a unification accept any identity in `one_artist`. Both append `override` events (`SET`, `REMOVED`) to the journal.
`authority.list` (`limit` 1-10,000, `offset`) lists every recorded spelling with its source,
MusicBrainz id, Plex guid, note and the unification that recorded it.

**Unification.** `library.artist_names.unify.preview` takes `paths` (1-256) or `identity_ids`
(1-100; the identities' files, 256 per batch, sorted by path, `remaining_files` says how many
follow), `classes` (`auto`, `featured`, and `review` only with `identity_ids`; default auto and
featured), `synchronize_plex`, `merge_plex_artists` and `merge_album_splits` (all default true). It
needs a backup directory and, when Plex is enabled, a readable Plex. For each file it reads the tags
again, plans the artist and album-artist values (`changes` per field with class and kinds; `album`
names the file's album) and keeps every other managed value as the file holds it (title, album, track
and disc, date, genre, composer, producer, publisher); a file without a title or whose current values cannot be written back exactly
is refused (`refused`).

The target path is rendered by the saved filename template and path update mode exactly as every
metadata write renders it (a standardized name that another file holds keeps the current name). The
confirmation binds every file's path, size, modification time, current and written values and
target, the classes, the naming settings, the backup root, the canonical decisions, the Plex
flags and the exact Plex artist merges (see **Plex artist merges** below).

With `review`, a spelling that a named identity lists as its alias takes that identity's spelling.
When only the spelling's own identity is named, its files take the canonical spelling of that one.

**Local playlists.** The lines of M3U and M3U8 playlists that name a moved file change with it,
in saved library folders and in the playlist folders of your Kodi devices (setting
`playlist_files_follow_changes`). When files move, the preview has:

- `playlist_changes`: each playlist's `path`, `line_count` and `lines` (`line`, `before`,
  `after`; at most 2,000 lines in all), with `playlist_count` and `playlist_line_count`. A
  playlist whose `line_count` is higher than its listed lines changes in more lines than shown;
- `playlists_checked` and `playlists_checked_at`: whether the library's playlists were looked at,
  and when the playlist check that found them began. The preview reads only the playlists that
  check found. It never lists a library folder;
- `playlists_not_updated` (the first 100) and `playlist_problems`: playlists that can't be
  changed, for example one with file links or an encoding that can't hold the new name. It also
  has the playlists of a library folder that isn't available now, and those the last check found
  that are no longer there;
- `playlist_warning`: what won't follow. It names those playlists, or says that the index is off,
  no check has run yet, or one is running. The songs can still be written.

The confirmation binds each playlist's exact bytes and lines, so an edited playlist refuses with
"Preview again". A song in more playlists than one change can keep right gets its tags and keeps its
file name. Its file then has `name_kept_for_playlists` (how many playlists name it), and
`playlist_warning` says so. The limit is 64 playlists, and about 17 with paths of ordinary length,
because the lines must fit the change's journal entry. Such a song is `refused`
(`too_many_playlist_lines`) only when its present path is too long to keep. A playlist added since the last check isn't known yet. The next check
lists it under **Playlists to catch up**. When a playlist check is running, the preview doesn't
wait for it. The confirmed call waits up to 30 seconds and then refuses without writing.

`library.artist_names.unify.execute` with the same arguments and `confirmation_id` re-plans and
refuses on any difference. It then:

1. appends `unify STARTED` to `artist_name_events` (migration `0063_artist_name_authority`);
2. captures each file's identity (size, modification time, SHA-256);
3. records one approved Review decision of provider `artist-names` per file with exactly the values
   the manifest writes and binds its immutable execution snapshot (the authority every metadata
   write needs; no research candidate is selected or rejected and the file's Review state is
   unchanged);
4. writes one file through `MetadataMutationExecutor` or 2-256 through
   `BulkMetadataMutationExecutor` (all or compensated): intent, verified backup, staged copy,
   verification of every managed value and the audio payload, promotion, projection.

The same transaction changes the moved files' playlist lines, from the playlist's current bytes.
Only lines of files it really moves change, so a stopped run leaves every playlist right. A file
whose playlist changed during the run is left out (`playlist_changed`). When a playlist can't be
written, only the files it names are left out (`playlist_not_updated`), and the message names the
playlist. The result's `playlists_updated`
lists the playlists it changed. Each transaction holds at most 64 files in a run, and fewer when
many playlist lines change. A direct call also writes in several transactions then.

**The playlist carry.** Every committed move passes `AutomationService._artist_unify_move_scope`,
which opens one playlist carry scope per batch (`operation_kind` `artist.unify`) for the files whose
path changes:

- the static playlists are read once, just before the write;
- every entry of a renamed file is journaled (`CAPTURED`);
- the committed move names the renamed file its successor (`RETARGETED`).

The result's `playlist_carry` summarizes it (usually `waiting_for_plex_count`, since Plex has not
indexed the renamed file yet).

An in-place write opens no scope and reads no playlist. Then it records the canonical spellings
(`authority_recorded`; overrides stay), appends `WRITTEN` with the file operation ids and every
rename, synchronizes Plex for the written files (`plex.sync` preview and execute; fields artist,
album artist and album; a scan of the renamed files' folders; its `apply_after_sync` carries each
recorded entry to the renamed file's new Plex item at the entry's old place,
`plex_sync.playlist_carry`), then writes the exact track credit where Plex shows a written file's
`originalTitle` in another spelling of the same identity (`plex_sync.exact_credits`: Plex sync
compares credits folded and would leave them; no track is reparented), merges the duplicate Plex
artists and appends `COMPLETED`.

Every Plex edit sends Title and the track Artist exactly as the tag spells them; only the
reparenting fields (`artist.title.value`, `album.title.value`) keep the ASCII display punctuation of
the reparenting route. The result has `files` (each with `changes`, `source`, `target`,
`operation_id`, `path_change`), `renamed_paths` (`from`/`to`), `file_operation_ids`,
`bulk_operation_id`, `plex_sync`, `plex_artist_merges`, `plex_rating_key_changes` (`artist_merged`
from the duplicate's rating key to the canonical one), `plex_album_splits`, `refused`,
`remaining_files` and `undo.operation_id`.

**Album splits.** `plex_sync` carries the sync's `album_consolidation_*` fields (so no split stays
hidden) and its `failed_items`. After the sync and the artist merges, `execute` reads the written
files' Plex tracks and checks their albums with the sync's own code (see [Album splits after a Plex
sync](plex.md#album-splits-after-a-plex-sync)): `plex_album_splits` has `status` (`checked`, `skipped`,
`failed`), `merge_requested`, `track_count` and the same `album_consolidation_*` fields. A container
is the unification's own only when its rating key is above the library's highest album key read
before the first write (no read: nothing is its own), it is not an online agent match and every
track it holds is a written file. `merge_album_splits` (preview and execute, default true, bound
into the confirmation) merges such a split, journaled (`origin` `library.artist_names.unify`) and
verified; otherwise the split is reported with `reason` `merge_disabled`.

A split of the unification's own that is left, or a merge that failed or was not verified, makes the
`status` `attention`. The `COMPLETED` journal event keeps the check's counts and merge operation
ids.

**Unwritable files.** The preview checks every file it would bind with the shared read-only
write-readiness check (see [Write readiness and failure
isolation](safety-model.md#write-readiness-and-failure-isolation)): a damaged source by its stored audit, or a file
its format writer would refuse (an `.mp3` without a verified MPEG Layer III stream in the first MiB
after its tag, MP4 bytes under an `.mp3` name, a damaged container), is listed in `refused` with
`reason` `damaged_source`, `not_writable_codec_mismatch`, `not_writable_structure`,
`not_writable_unsupported_format` or `unavailable` and a precise `message` (a codec mismatch also
names `format`, `detected` and, when MPEG frames start beyond the writer's window,
`mpeg_frame_offset`; a damaged source names `damage_codes`). It never enters the confirmation and
does not count toward the 256 files. `refused_by_reason` counts every refusal. If a file still fails
while it is written, `execute` isolates it: the bulk transaction restores every file of the batch,
the failing file is left out and the rest of the confirmed files are written again, at most three
more times (each round leaves out the file that just failed and re-verifies every file: the first
round's size and SHA-256).

The result then has `status` `partial` (some files written) or `failed` (none), `failed_files`
(`path`, `reason` such as `not_writable_codec_mismatch`, `not_writable_staging`, `filesystem_error`
or `source_changed`, `message`, `round`, `recovery_required`), `isolated_failures` (one per failed
round: the failing `path`, `reason`, `files_in_round`, `files_restored`, `bulk_operation_id`, `isolated`, that round's
`playlist_carry`), `isolation_rounds`, `not_written` (files left unwritten when isolation stopped:
`isolation_limit` or `recovery_required`) and `recovery_required` (a restore failed: no further
round runs; run recovery).

A file that was already written and could not be put back is in `failed_files` with the reason
`recovery_required`. It is a changed file, so it is never in `not_written`.

The journal is `STARTED` → `WRITTEN` (with the failures) → `COMPLETED`, or `STARTED` → `FAILED` when nothing was written; the playlist carry, the Plex sync, the Plex artist
merges and Undo cover only the files written. `execute` never raises for a file's write failure:
HTTP returns the result with 200, MCP as the tool result, the CLI prints it and exits 0.

**Plex artist merges.** Plex can't undo an artist merge, so the confirmation covers exactly the
merges the preview names:

- `plex_artist_merges_planned` lists each one: `canonical_item` (the artist Plex keeps) and
  `duplicate_items` (the artists that join it), each with its `rating_key`, `title` and
  `track_count`. The confirmation binds these artists and every song they hold.
- `plex_artist_merges_left_out` lists what isn't merged, with `reason` and `message`: Plex has no
  artist of the chosen spelling yet (`no_canonical_plex_artist`), it couldn't list an artist's songs
  (`unreadable`), or the run already has its 64 merges (`merge_limit`).

Right before each merge, `execute` reads that merge's artists and songs from Plex and compares them
with what was confirmed. So a change that came during an earlier merge counts too. A merge that
differs is left out and the files are written all the same. The result's `plex_artist_merges` says
why, for the whole artist (`reason`) or for one duplicate (`refused`). When no artist joined, the
merge's `outcome` is `changed`, and the run's `status` is `attention`:

- `not_confirmed`: the preview didn't name this artist, for example because Plex added it later;
- `kept_artist_changed`: the artist to keep is another one, has another name or online match, or
  holds a song that came after the preview;
- `changed_since_preview`: the same for an artist that would join it.

Two more outcomes have no difference to report:

- `failed`: Plex didn't list the artist's items just before the merge, so nothing was merged.
- `already_gone` lists an artist Plex no longer has, for example because its last song moved to the
  artist to keep. Nothing was left to merge, and `outcome` is null when that holds for all.

Songs that left an artist, and songs whose files this run wrote, never count as a difference. When
another process than the preview's executes, Plex is read again first, and any difference refuses
the whole call before a file is written.

For each unified identity the artist catalog is read again. The canonical
item is the agent match with the identity's guid, else the local item titled exactly the canonical
spelling. A duplicate is a local item (or one with the same guid) of the identity, or a local
featured-credit item of its primary act ("Missy Elliott feat.

Da Brat"). A duplicate is merged only when every one of its tracks is a file whose album artist is
now the canonical spelling (a file this batch renamed counts under its new path), so Plex will not
split it again; otherwise it is refused (`tags_still_differ`). Distinct agent matches are never
merged (`distinct_agent_match`).

A duplicate's albums are the library catalog's albums of it (the section listing filtered by the
artist, `type=9&artist.id=`,) and are journaled with it. A duplicate without tracks or albums is a
shell Plex's empty trash would remove eventually; the merge removes it now and names it in
`empty_shells`. A duplicate whose tracks point at an album the catalog does not list under it is
refused (`albums_not_in_catalog`, with those `albums`): the catalog lists every album of an artist,
so Plex changed the item between the two reads, and an artist merge has no automatic Undo; a later
unification of the identity reads it again.

The albums never come from the artist's `/children`, which Plex limits to its "Albums" hub and which
leaves out albums whose Subformat is "Compilation": an item whose albums are all compilations would
look like a shell with tracks and no album. Each merge appends `plex_artist_merge STARTED` (the
canonical item and every duplicate with its albums and track rating keys), sends `PUT
/library/metadata/{canonical}/merge?ids=...`, appends `MERGED` or `FAILED`, then verifies (0, 0.5,
1, 2, 4, 8 s): the duplicates are gone, the canonical item keeps its guid and holds every duplicate
track with its rating key (`VERIFIED`, else `UNVERIFIED`). Tracks keep their items and so their play
counts, ratings, history and playlist entries.

**Undo.** `library.artist_names.unify.undo` takes the unification's `operation_id`: the bulk (or
single-file) metadata Undo restores every file's bytes and path from its verified backup and puts
back the playlist lines it changed, the
spellings the unification recorded are forgotten, and Plex is synchronized for the restored files
(with the files' own track credits written exactly again, `plex_sync.exact_credits`).

A run in several transactions goes back newest first. If one refuses, for example because you edited
a playlist, the Undo stops there: `status` is `partial`, `refusal` says why, and
`files_not_undone` (the first of them, `files_not_undone_count` in all) and `chunks_not_undone` say
what is left. The recorded spellings stay until every file is back. Call it again to go on; it skips
what is already undone.

A file moved since (by a Rename, for example) is refused ("the file is gone"): undo that move
first. A Plex artist merge has no automatic Undo: Plex documents Split Apart for artists in Plex Web,
which creates new items rather than restoring the merged one; the journal keeps every merged item's
rating key, title, guid, albums and track rating keys.

**Normal writes converge.** An approval (Review or Full Auto) writes an unlocked artist that is
a spelling of an identity with a recorded canonical spelling as that spelling, and an Apply writes
the album artist that way unless the artist or album is locked. Full Auto's artist gate accepts
research that only restyles the file's artist when the identity has a recorded spelling (the
canonical spelling is written, not research's). A locked artist stays exactly as it is.

**Order with duplicate albums.** Run artist unification before duplicate-album consolidation:
once the album artists agree, Plex files "Eagles" and "The Eagles" albums under one artist and the
duplicate-album audit groups them. `plex.album_duplicates.audit` names the album titles held by two
or more Plex artists of one identity (`same_identity_artists`, per group and as a summary).

| Interface | Audit | Overrides and authority | Unify | Journal |
|---|---|---|---|---|
| HTTP | `POST /v1/library/artist-names/audit` | `GET`/`POST /v1/library/artist-names/overrides`, `POST .../overrides/remove`, `POST .../authority` | `POST /v1/library/artist-names/unify/preview`, `.../execute`, `.../undo` | `POST /v1/library/artist-names/journal` |
| MCP | `library_artist_names_audit` | `library_artist_names_overrides_list`, `_set`, `_remove`, `library_artist_names_authority_list` | `library_artist_names_unify_preview`, `_execute`, `_undo` | `library_artist_names_journal` |
| CLI | `automation call library.artist_names.audit` | `automation call library.artist_names.overrides.set` (and `.list`, `.remove`, `authority.list`) | `automation call library.artist_names.unify.preview` / `.execute` / `.undo` | `automation call library.artist_names.journal` |

```powershell
uv run beatneat automation call library.artist_names.audit --input '{"classes": ["auto"], "limit": 50}'
uv run beatneat automation call library.artist_names.audit --input '{"query": "blink"}'
uv run beatneat automation call library.artist_names.audit --input '{"report": true}'
uv run beatneat automation call library.artist_names.overrides.set --input '{"identity_id": "k:kingsmen", "canonical": "The Kingsmen"}'
uv run beatneat automation call library.artist_names.unify.preview --input '{"identity_ids": ["k:acdc", "k:bachmanturneroverdrive"]}'
uv run beatneat automation call library.artist_names.unify.execute --input-file unify-execute.json
uv run beatneat automation call library.artist_names.unify.undo --input '{"operation_id": "<operation_id>"}'
uv run beatneat automation call library.artist_names.journal --input '{"kinds": ["unify", "plex_artist_merge"]}'
```

## Artist-name unification and Plex

A unification batch's own Plex sync finds the files it renamed as Plex's new items, waits while
Plex indexes them, and repairs every Plex field of the written files in one pass.
([How it works](../business-logic/plex-synchronization.md#batch-plex-lookups-0759).)

**`library.artist_names.unify.preview`** adds `plex_sync_fields`: the Plex fields the sync will
change (`["album", "album_artist", "artist", "artwork", "date", "title"]` with the new setting
`artist_unify_plex_sync_all_fields` on, the default; `["album", "album_artist", "artist"]` off).
It is part of the confirmation: changing the setting after the preview refuses the execute
("Preview again").

**`library.artist_names.unify.execute`** adds `timing` (seconds; also in the journal's
`COMPLETED` event details):

```json
"timing": {"plan_seconds": 6.8, "write_seconds": 128.6, "record_seconds": 5.1,
           "plex_sync_seconds": 340.2, "exact_credits_seconds": 0.9,
           "artist_merges_seconds": 4.2, "album_splits_seconds": 3.1, "total_seconds": 489.0}
```

and its `plex_sync` adds the sync's own breakdown:

```json
"plex_sync": {"status": "accepted", "allowed_fields": ["album", "album_artist", "artist", "artwork", "date", "title"],
  "targeted_scan_count": 91, "library_scan_fallback_count": 0, "metadata_update_count": 184,
  "item_refresh_count": 97, "field_repaired_counts": {"date": 183, "artwork": 97, "...": 0},
  "scan_wait_seconds": 327.0, "scan_wait_count": 1, "scan_wait_converged_early_count": 1,
  "scan_wait_extended_count": 1, "scan_wait_probe_count": 49, "scan_wait_probed_track_count": 6398,
  "lookup_telemetry": {"compare_calls": 2, "cached_identity_hits": 184, "new_item_identity_hits": 184,
                       "new_item_listing_pages": 52, "indexed_path_lookups": 0,
                       "catalog_path_lookups": 0, "pending_discovery_skips": 0, "lookup_seconds": 2.1},
  "stage_seconds": {"scanning": 329.7, "resolving": 6.0, "updating_artwork": 1.1, "verifying": 9.8},
  "elapsed_seconds": 338.1, "preview_seconds": 1.0, "preview_pending_discovery_count": 184,
  "exact_credits": {"status": "completed", "update_count": 26, "identity_reads": 184, "path_lookups": 0}}
```

(values illustrative). `scanning` is the time until Plex had indexed every renamed file;
`scan_wait_extended_count` 1 means the wait went on past its five-minute bound while Plex was
still indexing (`plex_scan_progress_wait_seconds`, `plex_scan_wait_max_seconds`). A failed sync's
`retry` carries the same `fields`; it runs without the lookup hints below, which only save Plex
queries. **`library.artist_names.unify.undo`**'s `plex_sync` is the same sync for the files it
restored.

**`plex.sync.execute`** results (every caller) add `lookup_telemetry`, `stage_seconds`,
`elapsed_seconds` and `scan_wait_extended_count`; `plex.compare` and every comparison's
`lookup_performance` add `new_item_identity_hits`, `new_item_listing_pages`,
`new_item_listing_complete` and `pending_discovery_paths`. A preview's comparison of a file the
batch renamed and Plex has not scanned yet is `not_in_plex` with `lookup` `pending_discovery`.

**Interfaces.** No operation, argument or confirmation of `plex.sync.*` carries these: the track
watermark (`new_items_after`) and the renamed files (`pending_discovery`) are internal arguments of
the service's `preview_plex_sync` / `execute_plex_sync`, passed only by the unification and its
Undo (a caller of the HTTP API, MCP or CLI has no watermark from before its files changed; its sync
looks every file up by path). The settings above are in `settings.get` / `settings.update` (HTTP,
MCP, CLI) and Settings > Plex and media servers.

<a id="musicbrainz-release-ids-of-written-files-0750"></a>
## MusicBrainz release ids of written files

Taggers such as MusicBrainz Picard write the release a file came from into the file. A metadata
write that did not manage these identifiers would leave a track moved from a compilation to the
artist's original album with the compilation's release, release group, release track and
album-artist ids (and its type, status, country, barcode, catalog number and ASIN). Plex, Picard
and the duplicate-album keep-separate rules trust them, so a single such file can keep an album
split across several Plex containers (`keep_separate`).

**Fields** (`domain/release_identity.FIELDS`; keys as Picard writes them, read and written by
`audio/release_identity`, symmetrical: a write removes every alias the reader maps to a field
before it sets the canonical key):

| Field | Scope | ID3 (MP3, MP2) | Vorbis (FLAC, Ogg) | MP4 freeform | APEv2 | ASF (WMA) |
|---|---|---|---|---|---|---|
| `album_id` | release | TXXX `MusicBrainz Album Id` | `MUSICBRAINZ_ALBUMID` | `MusicBrainz Album Id` | `MUSICBRAINZ_ALBUMID` | `MusicBrainz/Album Id` |
| `release_group_id` | release | TXXX `MusicBrainz Release Group Id` | `MUSICBRAINZ_RELEASEGROUPID` | `MusicBrainz Release Group Id` | `MUSICBRAINZ_RELEASEGROUPID` | `MusicBrainz/Release Group Id` |
| `release_track_id` | release (edition) | TXXX `MusicBrainz Release Track Id` | `MUSICBRAINZ_RELEASETRACKID` | `MusicBrainz Release Track Id` | `MUSICBRAINZ_RELEASETRACKID` | `MusicBrainz/Release Track Id` |
| `album_artist_ids` | release | TXXX `MusicBrainz Album Artist Id` | `MUSICBRAINZ_ALBUMARTISTID` | `MusicBrainz Album Artist Id` | `MUSICBRAINZ_ALBUMARTISTID` | `MusicBrainz/Album Artist Id` |
| `artist_ids` | artist credit | TXXX `MusicBrainz Artist Id` | `MUSICBRAINZ_ARTISTID` | `MusicBrainz Artist Id` | `MUSICBRAINZ_ARTISTID` | `MusicBrainz/Artist Id` |
| `recording_id` | recording | UFID `http://musicbrainz.org` | `MUSICBRAINZ_TRACKID` | `MusicBrainz Track Id` | `MUSICBRAINZ_TRACKID` | `MusicBrainz/Track Id` |
| `disc_id` | release (edition) | TXXX `MusicBrainz Disc Id` | `MUSICBRAINZ_DISCID` | `MusicBrainz Disc Id` | `MUSICBRAINZ_DISCID` | `MusicBrainz/Disc Id` |
| `album_type` | release | TXXX `MusicBrainz Album Type` | `RELEASETYPE` | `MusicBrainz Album Type` | `MUSICBRAINZ_ALBUMTYPE` | `MusicBrainz/Album Type` |
| `album_status` | release | TXXX `MusicBrainz Album Status` | `RELEASESTATUS` | `MusicBrainz Album Status` | `MUSICBRAINZ_ALBUMSTATUS` | `MusicBrainz/Album Status` |
| `release_country` | release | TXXX `MusicBrainz Album Release Country` | `RELEASECOUNTRY` | `MusicBrainz Album Release Country` | `RELEASECOUNTRY` | `MusicBrainz/Album Release Country` |
| `barcode`, `catalog_number`, `asin` | release (edition) | TXXX `BARCODE`, `CATALOGNUMBER`, `ASIN` | `BARCODE`, `CATALOGNUMBER`, `ASIN` | same names | same names | `WM/Barcode`, `WM/CatalogNo`, `ASIN` |

AcoustID ids, MusicIP/TRM ids, AccurateRip or other taggers' disc ids, the label (the tool's
`publisher`) and the original date are never touched. Multi-valued fields (artist ids, album-artist
ids, the release type) are written as several values (ID3v2.3 joins them with "/", as Picard does)
and read split on "/", ";" and NUL.

**Writes** (`ManagedID3Values.musicbrainz`, planned by `application/release_identity.
plan_write_release_identity` for the service's and the desktop's Apply, Bulk Apply, Full Auto and
its single rewrite; the rules are `domain/release_identity.plan_release_identity`):

1. *The approved candidate carries a MusicBrainz release context and the written album is that
   release* (a researched MusicBrainz or Deep Research candidate, reviewer values with a
   `release_candidate_id`, a written twin of such a write; the approval did not keep the current
   album): the release, release group and recording ids are written, the artist ids when the
   written artist is the recording's credit, the album-artist id when the written album artist is
   the recording's single credited artist (or Various Artists), and the release type, status and
   country of exactly that release from the research payload. When the release changes, the
   edition fields (release track, disc id, barcode, catalog number, ASIN) and every companion the
   context does not know are removed; when the file already names that release, its edition fields
   stay.
2. *The album changes (title, or album-artist identity) without a MusicBrainz release* (reviewer
   values without `release_candidate_id`, Apple, Deezer, Discogs, Wikidata or catalog candidates):
   every release-scoped field is removed. The recording id and AcoustID are kept; artist ids are
   kept while the artist credit is unchanged; album-artist ids while the album-artist identity is
   unchanged, except the Various Artists id of a former compilation.
3. *The album does not change* (an identity-only route: title, artist, composer; a Review lock or
   an approval that kept the current album): release-scoped fields are left alone (missing ones
   are filled in when the context names the very release the file carries); a recording id the
   candidate names replaces another.

Only fields whose value changes are managed, so a write that changes nothing keeps a manifest
without them (and its identity); journaled manifests deserialize unchanged. The managed
values are part of the manifest (`managed_values.musicbrainz`, bound by the confirmation and the
execution snapshot), written into the staged copy and verified there with the reader before
promotion; Undo restores the backup's bytes, old identifiers included. `review.apply.preview` and
`.execute` return `release_identity` (`rule`, `reason`, `current`, `written`, `changes`,
`managed`, `release_context`); `review.apply.bulk_preview` returns `release_identity_changes`. An
artist-name unification and a lossless conversion manage no identifier.

**Audit (read-only).** `library.release_ids.audit` arguments: `paths`, `folder`,
`statuses` (default `set_release`, `remove_stale`, `unverified`), `limit` (1-1,000, default 200) and
`offset` over the written files sorted by path, and `report` (every written file streamed to
`<data>/reports/release-ids-<UTC>-<id>.jsonl`: a header, one `file` line each, every
`conflict_group`, a `summary`). A file is audited when its current inventory path is the target of a
committed `file_apply` of the tool that was not undone; when that write was transaction-only
(`artist-names`, `release-ids`), the write before it in the file's lineage set its album.

The album and the album artist are read from the file together with its identifiers (0.9.9), never
taken from the last scan:

- They differ from the last scan: another program changed the file, and it is `changed_since_scan`
  until a scan reads it. Two spellings of one album or artist are not a difference.
- They are as scanned, but the album is not the one that write wrote, or the album artist is none
  the tool wrote for it: the file is of another album by now, `changed_since_write`.

Neither is repaired.

The context of the write is its decision's candidate (`provider_release_id`, `release_group_id`,
`provider_recording_id` when they are MusicBrainz UUIDs) and the research payload of its recording
(`provider_results`, MusicBrainz `recording`: artist identities and the release's type, status and
country). Statuses:

| `status` | Meaning | Repair |
|---|---|---|
| `set_release` | (a) The write chose a MusicBrainz release and the written album is it; the file names another release or none (`ids_missing`), `release_group_conflict` when it names another release group. | writes the context's ids, removes the former release's edition fields |
| `remove_stale` | (b) No MusicBrainz release backed the written album (or the approval kept the album), and the file's release, by the research payloads of the file's recordings (each lists every release with its title), another write that chose that release, or the write's research run, is another album. | removes the release-scoped ids |
| `unverified` | As `remove_stale`, but nothing names the file's release. | only with `include_unverified` |
| `ok` | The identifiers describe what was written (the same release, or a release whose title is the written album), the approval kept the file's album (a lock or a confident-field approval: the candidate's album is not the written one, so the write left the release alone), or there are none. | — |
| `changed_since_scan`, `changed_since_write` | The file names another album or album artist than the last scan read; than the write wrote. | — |
| `unreadable`, `not_album_write` | The file could not be read; the tool only unified its artist spelling. | — |

Each item: `path`, `record_id`, `format`, `status`, `reason`, `album`, `album_artist`, `artist`,
`write` (operation, time, decision provider and origin, candidate, written album,
`managed_musicbrainz` of a write that managed them), `latest_write`, `current`, `release_context`,
`evidence` (`release_title`, `release_group_title`, `source`), `release_group_conflict`,
`ids_missing`, `conflict_group` and `planned` (the plan's `changes` and `written`). The response has
`summary` (`by_status`, `case_a_*`, `case_b_*`, `case_c_conflict_groups` and `_files`, `repairable`,
`by_format`; `summary_scope` `page`, `paths` or `library`), `conflict_groups` (case c: one release
id on written files with two or more album titles; complete only with `report` or `paths`),
`journal` and `format_keys`.

**Repair.** `library.release_ids.repair.preview` takes `paths` (1-256), `include_unverified` and
`check_plex_albums` (default true). Each file is audited again, read again (a file that changes
while it is read is refused `changing`) and checked with the shared write readiness. The execute
looks into each file once more right before its write, after its checksum was taken: a file whose
album, album artist or identifiers are no longer the plan's is left out (`changed_since_preview`),
also when its size and time are unchanged.

- The title, artist, album artist, album, positions, date and genre are written back as the file
  holds them (the values the tool wrote before).
- The composer, producer and publisher are not managed (their frames stay byte for byte).
- Only `musicbrainz` is new.
- The path is kept (a hidden name is refused).

`refused` names `not_written_by_the_tool`, `unverified`, `changed_since_scan`,
`changed_since_write`, `unreadable` and the
write-readiness reasons; `skipped` the files that are `ok`. The confirmation binds every file's
path, size, modification time, status, values and managed identifiers, the backup root and both
flags.

**Execute.** `.execute` re-plans and refuses on any difference, then writes through the shared
isolating writer (`automation/isolated_writes`, the machinery of the artist-name unification):

1. per file, one approved Review decision of provider `release-ids` (candidate `release-ids:<uuid>`,
   a transaction-only decision like `artist-names`: no research candidate is consumed and the file's
   Review state and latest decision are unchanged) and its execution snapshot;
2. then the single or bulk metadata transaction.

The result has `status` (`completed`, `partial`, `failed`), `files` (each with its `changes`),
`file_operation_ids`, `bulk_operation_id`, the isolation fields (`failed_files`,
`isolated_failures`, `isolation_rounds`, `not_written`, `recovery_required`), `plex_album_groups`
and `undo` (`operation_id`, `kind` `bulk` or `single`; available with the *Full file backup*
strategy). `.undo` takes that `operation_id`, checks that every file of the operation was a
`release-ids` write and runs `review.bulk_undo` / `review.undo`.

**Plex.** The repaired files' titles, artists and albums do not change, so no Plex sync runs;
Plex reads the changed files at its next scan. The duplicate-album audit reads the files'
identifiers on every call (`audio/release_identity.read_release_identifiers`, no cache), and so
does the split check inside every sync. The containers the old ids kept apart were created
by earlier syncs, which a later sync never merges (they are not its own); with
`check_plex_albums` the repair reads the repaired files' Plex tracks by exact path, audits their
artists' duplicate-album groups (GET only) and returns `plex_album_groups` (`groups` holding a
repaired file's album with their `status` and `keep_separate_reasons`, `mergeable_group_ids`,
`next_action` `plex.album_duplicates.consolidate.preview`). Merging stays a separate confirmed
step.

| Interface | Audit | Repair | Undo |
|---|---|---|---|
| HTTP | `POST /v1/library/release-ids/audit` | `POST /v1/library/release-ids/repair/preview`, `.../execute` | `POST /v1/library/release-ids/repair/undo` |
| MCP | `library_release_ids_audit` | `library_release_ids_repair_preview`, `_execute` | `library_release_ids_repair_undo` |
| CLI | `automation call library.release_ids.audit` | `automation call library.release_ids.repair.preview` / `.execute` | `automation call library.release_ids.repair.undo` |
| Desktop | Library > More > Release IDs: Audit, Load more | Preview Repair… (Include unverified files) | Undo last repair |

```powershell
uv run beatneat automation call library.release_ids.audit --input '{"limit": 200}'
uv run beatneat automation call library.release_ids.audit --input '{"folder": "D:\\Music\\Collections\\Assorted", "statuses": ["set_release"]}'
uv run beatneat automation call library.release_ids.audit --input '{"report": true}'
uv run beatneat automation call library.release_ids.repair.preview --input-file repair.json
uv run beatneat automation call library.release_ids.repair.execute --input-file repair-execute.json
uv run beatneat automation call library.release_ids.repair.undo --input '{"operation_id": "<undo.operation_id>"}'
```

## Approved copies that contradict a decision

Approved copies on the wrong album, edition or spelling are rewritten in a follow-up batch when a
later decision of the same recording shows them wrong (*Approved copies a later decision
contradicts*, `approved_copy_contradictions`). The behavior by area:

| Area | Behavior |
|---|---|
| `library.approved_contradictions.audit` (read-only) | Arguments `paths`, `limit` (1-5,000, default 500), `offset`. Approved copies: an applied proposal BeatNeat wrote, or tags a reviewer kept as Verified correct as is. Copies of the same song and act are one recording when they share the MusicBrainz recording id or their stored Chromaprint fingerprints match; the copy decided last is the decision. Result: `items` (each `path`, `kind` `written`/`verified`, `reasons` among `album`, `edition`, `album_artist`, `album_artist_spelling`, `album_spelling`, `reopen`; `current`, `proposed` album, album artist and date, `decided_by`, `basis` `recording_id`/`fingerprint`, `reopen_flagged_by`), `count`, `counts` per reason, `truncated`, `setting`, `next_step`. As an operation run it stops between recordings |
| `library.approved_contradictions.rewrite.preview` (read-only) | Arguments `paths`, `limit`. The rewritable items bound to each file's size and modification time; `confirmation_id` (null when nothing), `executable` (false under `approved_copy_contradictions` = `report_only`), `unavailable` |
| `library.approved_contradictions.rewrite.execute` | Arguments `confirmation_id`, `paths`, `limit`, `synchronize_plex`. The preview again (any change refuses), then per file `review.approve_values` (album, album artist, date; an evidence note naming the deciding copy) and `review.apply.preview` / `.execute` with the file name and folder kept. Result: `written` (path, values, `candidate_id`, `operation_id`, `target_path`), `skipped` (path, reason), `counts`. Undo per file (`review.undo`) |
| Full Auto | Holds the moderate markers of Debut LP of collected singles (`album_choice_debut_singles_collection`) and the review choices of Single and hits collection, unorderable (`album_choice_unordered_single_hits_collection`), Albums of two countries (`album_choice_debut_edition_country`), Single and VA compilation, unorderable (`album_choice_unordered_single_compilation`) and Album before the single (`album_choice_album_before_single`); holds the whole track (every route) for `instrumental_file_name`, `machine_renamed_file_name` and `library_copies_disagree`; an identity hold reports `library_fingerprint_check` (`matches`, `verdict`, `next_step` `library.deep_research`). Binds `album_artist_accompaniment_credit`, `album_choice_credited_name` and `approved_album_spelling` into the preview only when not the default |
| Approval and Apply (`review.approve`, `review.apply.*`, Full Auto, the desktop) | The album artist without an orchestra or accompaniment credit (Orchestra in the album artist); the album title and album artist the Library's other copies of the same album use (`approved_album_spelling`: the approval records the title, so Apply writes exactly the approved values the transaction's durable authority checks; the album artist converges when Apply writes); a MusicBrainz alias of another name never replaces a credited name (Credited name or performer). A "YYYY-01-01" catalog placeholder is the year in Deep Research's proposals; an approval recorded before keeps its date |
| `library.tranche.*` | Item details carry `artwork_current_cover_kept` (so a kept same picture never fails `reviewed_cover_not_embedded`) and `library_fingerprint_check`; the verification accepts the decided picture already embedded at another size |
| Deep Research and Identification | The rules' markers ([reason codes](../album-choice-rules.md#reason-codes)); approved copies' fingerprints compared for unresolved rows; the original edition's track position; "making of" and commentary tracks never proposed; a proposal's album title is its release's own title (`album_title_source`), a catalog-only album gives way to a MusicBrainz release of it, and the original the tag year or a chart folder dates leads over a later re-recording or reissue (`album_choice_tag_year_original`); research version `36-owner-rulings-1031` |

## Audits of release facts and track totals

The release-fact rules are settings every interface reads and writes through `settings.get` /
`settings.update` (Settings; the remaster quality evidence under **Settings > Duplicates > Audio quality**):

- *Length and fingerprint over tags* (`album_choice_length_fingerprint_identity`);
- *Long version on an LP and a 12-inch* (`album_choice_long_version_lp`);
- *Closest album version titled a remix* (`album_choice_near_match_remix_title`);
- *Approved copies in album rips* (`approved_copy_album_rips`);
- *Longer tape rips* (`approved_longer_copy_no_fingerprint`);
- *Independent debut replaced later* (`album_choice_independent_debut`);
- *Soundtrack song added on a reissue* (`album_choice_reissue_soundtrack_song`);
- *Outtake on a remaster* (`album_choice_remaster_outtake_date`) with *Duplicate quality: remasters*
  (`duplicate_copies_quality_remaster`);
- *Approved regional twins* (`approved_regional_twins`);
- *Album title from the original edition* (`album_title_original_edition`);
- *MusicBrainz date that looks wrong* (`album_choice_implausible_musicbrainz_date`);
- *Single in a composer soundtrack's month* (`album_choice_same_month_composer_soundtrack`).

`settings.conflicts` lists their conflicts with the rules they refine (the decisions `title`,
`copies` and `duplicates`). Research marks each rule's decision in the proposal's summary.

`library.approved_contradictions.audit` (unchanged arguments) reads MusicBrainz's stored release
facts under `approved_contradictions_evidence` = `release_facts`: each copy's album role from the
release group's types, credit and tracklist (`bonus_edition` for a track a later edition added),
albums keyed by release group and ordered by the group's first plausible date, dates never cut to a
year, album titles by the printed original edition.

Under `approved_contradictions_identity` = `aligned_pair` each proposal needs a direct aligned
fingerprint match with its deciding copy; clearly different copies are counted
(`different_recordings`), doubtful ones are listed for review (`recording_unconfirmed`).

- *Approved copies in album rips* lists copies inside complete album rips for review (`album_rip`).
- *Longer tape rips* pairs 4-6 s longer tape rips (`tape_rip_fingerprint`, `tape_rip_length` or,
  held, `longer_copy_unconfirmed`).
- *Approved regional twins* keeps regional twins (`regional_twins_kept`).

An item may carry `identity` (the pair's class and bit error) and `release_facts` (the copy's and
the deciding copy's).

`library.track_totals.audit` (read-only; HTTP `POST /v1/library/track-totals/audit`, MCP
`library_track_totals_audit`, terminal `beatneat automation call library.track_totals.audit`;
`paths` or `limit`/`offset`): files whose track total or number exceeds their album's
track count, with `reasons` (`track_total_exceeds_album`, `track_number_exceeds_album`), `source`
(`own_release`, `album_release`), `proposed` numbers or `needs_review`, `summary`, and
`tranche_items` (reviewer values decisions) with `next_step` `library.tranche.preview`; under
`album_change_track_numbers` = `keep` the step is withheld (`next_action` says why). Such a
track-only values row is written: Full Auto counts written track and disc numbers as a change (a
row that only moves a track from 5 to 6 of 10 never ends `no_changes_plex_synchronized`), and the
tranche's pilot reads the numbers back.

```bash
beatneat automation call library.track_totals.audit --input '{"limit": 100}'
```

A reviewed Discogs cover pinned to a self-titled album (the album's title is its act's name) must
come from a release or master of the album's own year, a year later (another country's first
pressing) or the decided release's own year: Duran Duran's 1981 "Duran Duran" refuses the 1993
"Duran Duran" front (Discogs release 486950). A Full Auto or tranche write of such a pin embeds no
cover (`artwork_stale_reason` `reviewed_choice_unavailable`) and `artwork_choice_checks` names
`{"discovery": "self_titled_edition", "result": "year_mismatch", "discogs": "release/486950",
"discogs_year": 1993, "album_years": [1981]}`; the year is read through the cached Discogs release
lookup, and a pin whose year cannot be read is kept.

## Spelling splits between written files and Plex

After writes, Plex can merge a track into an existing album or artist whose name differs from the
tags only by spelling ("The Chicago Transit Authority" / "Chicago Transit Authority", "Sérgio
Mendes" / "Sergio Mendes", album artist "Nilsson" / "Harry Nilsson", artist "Thirty Eight Special" /
"38 Special", a typographic ellipsis and curly quotes against straight ones). By default an artist
is spelled as Plex names it, and album titles converge to the Library's and Plex's spelling. The
release's own title and the name authority come first (`spelling_splits_authority`; see [the
contradictions audit's second
fix](#spelling-authority-of-the-contradictions-audit-and-spelling-splits)).

| Operation | Arguments and result |
|---|---|
| `library.spelling_splits.audit` | `paths`, `source` (`auto` default: `live` with paths and Plex enabled, else `stored`; `live`: a `plex.check` of the paths, its track fields and its album container's title and artist; `stored`: the latest Plex check a tranche job kept per written file, a field whose file value is no longer the file's tag left out, a renamed file followed), `limit` (1-5,000, default 500), `offset`. Result: `items` (each `path`, `status` (the Plex check's), `source`, `tranche_id` and `checked_at` for a stored one, `fields` per field `album` / `album_artist` / `artist` with `file`, `plex`, `kind` and `differences` (`case`, `diacritics`, `quotes`, `ellipsis`, `colon`, `width`, `leading_the`, `and`, `numerals`, `spacing`, `punctuation`), `kinds`, `proposed` (Plex's value per rewritable field, or null), `credit_differs`), `count`, `counts` per kind, `counts_by_field`, `rewritable_count`, `source`, `truncated`, `cancelled`, `next_step`, `media_changed` false. As an operation run it stops between its Plex check's chunks |
| `library.spelling_splits.rewrite.preview` | `paths`, `source`, `limit`. The rewritable items bound to each file's size and modification time; `confirmation_id` (null when nothing), `executable`, `unavailable` |
| `library.spelling_splits.rewrite.execute` | `confirmation_id`, `paths`, `source`, `limit`, `synchronize_plex` (default true). The preview again (any change refuses), then per file `review.approve_values` (the Plex values; an evidence note naming both spellings) and `review.apply.preview` / `.execute` with the file name and folder kept. A file whose write-time spelling convergence (the Library's album-artist spelling) would write another value is skipped (`write_converges_elsewhere`; its approval stays recorded). Result: `written`, `skipped` (path, reason), `counts`. Undo per file (`review.undo`) |

Kinds: `spelling` (the same name once case, diacritics, quote, ellipsis and colon styles
including U+2236 and the fullwidth colon, compatibility forms, a leading "The", "&"/"+"/"and",
numerals against number words and the remaining punctuation and spacing are folded),
`name_form` (artists only: the shorter name is the longer one's last words and the longer one is
no joint credit, "Nilsson" / "Harry Nilsson"; not proposed when Plex's check says `misfiled`)
and `credit_differs` (a joint credit against one of its acts: "Jimmy Gilmer & The Fireballs" /
"The Fireballs"; reported, never rewritten). Any other difference is no spelling split.

Terminal example:

```text
beatneat automation call library.spelling_splits.audit --input "{\"source\": \"stored\", \"limit\": 100}"
```

## Spelling authority of the contradictions audit and spelling splits

Spellings must follow an authority, not the Library's raw majority (which would turn The Go-Go's
into "Go-Go's" or "Beauty and the Beat" into "Beauty And The Beat", or add an orchestra credit the
plain-name rule removes), a copy must not be proposed onto a Various Artists compilation without
proof, and a file already carrying the release's own spelling must keep it. Three settings choose
the behavior (each alternative keeps the simpler earlier rule):

| Area | Behavior |
|---|---|
| `library.approved_contradictions.audit` and `.rewrite.preview`, `approved_contradictions_spelling` = `authority` (default; `library_majority`: the Library's majority spelling) | An album artist's spelling: the plain-name rule names the act first (`album_artist_accompaniment_credit` = `plain_name`), then a user override of the artist-name authority, the preferred spelling (`artist_name_preferred_spellings`; Band's preferred spellings puts it ahead of Plex), the name in your alphabet (`artist_names_alphabet`), the authority's recorded canonical spelling (a Plex name when Plex decided it), else the plain name of Orchestra in the album artist. An album title's spelling: the release's own title, the album of the applied MusicBrainz research candidates (providers `musicbrainz`, `acoustid+musicbrainz`, `musicbrainz-deep-research`; a reviewer's `manual-values` never) of the album's copies, by the album-title rule `album_title_source`; the Library's majority only breaks a tie between two such titles, so a case-only majority never outranks one. The Library's majority is no authority: a spelling-only difference without one is not proposed (result `spelling_without_authority`: such copies, not listed). An item moving a copy to another album carries the authoritative title and album artist; where no authority spells the album artist the copy keeps its own (spelled by its own authority or Orchestra in the album artist) and lists no `album_artist_spelling`. New item field `spelling_basis` (field -> `name_authority`, `preferred_spelling`, `plain_name`, `release_title`, `library_majority_tie_break`; under `library_majority` `library_majority` or `name_authority`); the deciding copy listed for its own spelling has `basis` `spelling_authority` (`library_spelling` under `library_majority`). Result adds `spelling_authority`, `va_authority`. The rewrite's evidence note names the spelling authority |
| `library.approved_contradictions.audit`, `approved_contradictions_va_authority` = `proven_original` (default; `dated_original`: dated no later than the act's copies) | A Various Artists copy is a `va_original` only with research's VA-original marker or when it is dated no later than every dated copy of the recording on the act's own album or single and at least one such copy exists (a copy of the same album under the act's name proves nothing, unless it is the act's single titled as the song); any other is a `compilation`, which never decides. No item is proposed onto a Various Artists album without a proven original ("Relax" on "Maximum Joy" and a later compilation, no artist copy: nothing proposed) |
| `library.spelling_splits.audit` and `.rewrite.preview` / `.execute`, `spelling_splits_authority` = `release_title` (default; `plex_spelling`: Plex's spelling) | Each rewritable field adds `authoritative` (the spelling it takes) and `basis`. An album title: the release's own title as above (`release_title`, `library_majority_tie_break`; `release_title_tie` proposes nothing), else Plex's spelling (`plex_spelling`); one album (its spelling key and album artist) gets at most one spelling: the release's, else the Plex spelling most Library copies use, else none (`split_undecided`). An artist or album artist: the contradictions audit's authority order (Orchestra in the album artist for an album artist only), Plex's name looked up first, then the file's, else Plex's spelling. A field whose file value already is the authoritative spelling is kept (`release_title_kept`, `name_authority_kept`, `preferred_spelling_kept`, `plain_name_kept`, `library_majority_tie_break_kept`) and named in the item's new `kept` list; only the others are proposed, with the authoritative spelling (which may be neither the file's nor Plex's). Result adds `counts_by_basis` and `authority`. The rewrite's evidence note names each field's basis |
| `settings.get` / `settings.update` | `approved_contradictions_spelling` (`authority` · `library_majority`), `approved_contradictions_va_authority` (`proven_original` · `dated_original`), `spelling_splits_authority` (`release_title` · `plex_spelling`); portable |

Terminal example:

```text
beatneat automation call library.approved_contradictions.audit --input "{\"limit\": 100}"
```

<a id="copied-comment-frames-0757"></a>
## Copied ID3v1 comment frames

Older writes loaded the ID3v2 tag with the ID3v1 trailer merged in (Mutagen's `load_v1`) and saved
the trailer's comment as a real frame `COMM:ID3v1 Comment:eng`; current writes never do. The audit
proves, per file, whether a tool write added it ([the rule](../business-logic/tags-and-names-a-write-produces.md#comment-frames-0757)).

**`library.comment_frames.audit`** takes `paths` or `limit`/`offset` pages (or
`report: true` for every written file, streamed to
`<data>/reports/comment-frames-<UTC>-<id>.jsonl`) and `statuses` (default `copied`, `unproven`,
`changed_since_write`; also `already_present`, `unreadable`). Items:

```json
{"path": "D:\\Music\\...\\01 Song.mp3", "format": "mp3", "status": "copied",
 "reason": null, "frame": {"key": "COMM:ID3v1 Comment:eng", "value": "Ripped by EAC"},
 "trailer": {"present": true, "comment": "Ripped by EAC"},
 "writes": [{"operation_id": "...", "kind": "metadata", "occurred_at": "...",
             "credit_fields": [], "journaled_before_state": true}],
 "evidence": {"kind": "journal_before_state", "path": null, "operation_id": "...",
              "occurred_at": "...", "frame_present": false,
              "trailer_merged_capture": true, "trailer_comment": "Ripped by EAC"},
 "planned": {"remove_frame": "COMM:ID3v1 Comment:eng", "value": "Ripped by EAC",
             "restore_trailer_comment": null},
 "not_repaired": [], "reasons": [], "repairable": true}
```

`reason` (an `unproven` file) and `not_repaired` (a `copied` frame that is kept) are codes, each
explained in `reasons` (`[{"code", "message"}]`) and in the result's `reason_messages`:
`no_evidence`, `ambiguous_evidence`, `different_comment`, `not_a_copied_comment`,
`trailer_comment_emptied` (setting off), `id3v1_trailer_missing`, `id3v1_comment_not_writable`.
`summary`: `files_audited`, `files_not_id3`, `files_without_frame`, `files_with_frame`,
`by_status`, `by_reason`, `by_evidence`, `not_repaired`, `repairable`,
`trailer_comments_restored`, `audit_version` `comment-frames-audit-v1`.

**`library.comment_frames.repair.preview` / `.execute`** take `paths` (1-256; execute adds the
preview's `confirmation_id`). The preview adds `frames_removed` and `trailer_comments_restored`;
`files[].changes` lists `COMM:ID3v1 Comment:eng` (before the value, after none) and, when the
trailer comment is restored, `ID3v1:comment`. `refused` names `not_written_by_the_tool`, the
audit's codes and status (`changed_since_write` ...), the write-readiness and rehearsal refusals
(`not_writable_staging` with `field` `copied_id3v1_comment_frame` and `cause`), `skipped` the files
without such a frame or whose frame was already present. The execute result has the credits
repair's shape (`status`, `files`, `failed_files`, `isolated_failures`, `not_written`, `undo`);
`.undo` takes the result's `undo.operation_id` and refuses any other kind of write. A write the
staged copy refuses names `copied_id3v1_comment_frame` with reason
`copied_comment_frame_changed` (the frame no longer holds the planned value),
`copied_comment_not_in_trailer` (the trailer would not hold the comment) or
`copied_comment_frame_kept`.

| Interface | Audit | Preview / execute / undo |
|---|---|---|
| HTTP | `POST /v1/library/comment-frames/audit` | `POST /v1/library/comment-frames/repair/preview`, `/execute`, `/undo` |
| MCP | `library_comment_frames_audit` | `library_comment_frames_repair_preview`, `_execute`, `_undo` |
| CLI | `automation call library.comment_frames.audit` | `automation call library.comment_frames.repair.preview` (etc.) |

```bash
uv run beatneat automation call library.comment_frames.audit --input '{"report": true}'
```

## Album frames and stale compilation frames

**Album writes and stale compilation frames.** Except for a Various Artists album, an album write
under *Compilation frames on an album write* (`album_write_original_frames`) = `align`:

- sets the original-date frames a file has (ID3 TDOR, TORY, TXXX `originalyear` / `ORIGINALDATE`;
  MP4 `----:com.apple.iTunes:ORIGINALDATE` / `originalyear`; Vorbis `ORIGINALDATE` / `ORIGINALYEAR`)
  to the album date (the year for a year frame);
- removes the compilation flag (TCMP, TXXX `compilation`, `cpil`, `COMPILATION`);
- removes an album-artist sort naming Various Artists (TSO2, TXXX `ALBUMARTISTSORT`, `soaa`,
  `ALBUMARTISTSORT`).

`review.apply.preview` and `review.apply.execute` add `album_frames` (`setting`, `plan`:
`original_date`, `clear_compilation`, `clear_various_artists_sort`; `before`: the file's frames as
`KEY=value` texts per kind) and the manifest's `managed_values` carry the plan; Undo restores the
recovery backup.

**The audit.** `library.stale_frames.audit` (read-only; HTTP `POST /v1/library/stale-frames/audit`,
MCP `library_stale_frames_audit`, terminal `beatneat automation call library.stale_frames.audit`;
`paths` or `limit`/`offset`, `statuses` default `stale` and `unreadable`) returns `items`
(`path`, `album`, `album_artist`, `date`, `status`, `stale`, `stale_kinds`, `frames`,
`album_write_operation_id`), `summary` (`by_status`, `stale_by_kind`), `album_written_files_total`,
`scanned`, `next_offset`, `status_messages`, `kind_messages`, `setting` and `next_action`.

## Selecting album-written files

**`paths` selects real album-written files.** `library.stale_frames.audit`, On Windows
`Path.resolve` of a mapped drive's path is its UNC path, which would match no Library path, so a
selection by `paths` would find nothing while `limit` / `offset` pages work. The selection therefore
matches the inventory's spelling (`filesystem/path_identity.selection_keys`: absolute, normalized, a
UNC spelling under a mapped drive turned into the drive's), and the write index keys its targets the
same way.

## Rewriting stale album frames

**The stale-frames rewrite.** `library.stale_frames.rewrite.preview` (read-only; HTTP `POST
/v1/library/stale-frames/rewrite/preview`, MCP `library_stale_frames_rewrite_preview`; `paths`
1-1,000, or the audit's page `limit` / `offset` over the album-written files) binds the stale files
to their current bytes, values and stale frames. It returns:

- `items` (`path`, `values`, `stale`, `stale_kinds`);
- `skipped` (`unreadable`, `missing_values`);
- `page_statuses` (the audit statuses of the page: `aligned`, `various_artists`, `unreadable`,
  `unsupported_format`, ...);
- `next_offset` and `confirmation_id`;
- `tranche_rows` (the same files as `decision: frames_only` rows) for a large run.

`library.stale_frames.rewrite.execute` (`paths` or the page, `confirmation_id`, `synchronize_plex`
default true; HTTP, MCP, terminal; an operation run that stops between files) checks the preview
again, then per file:

1. still stale (else `already_aligned`);
2. its own values approved (`review.approve_values`, with an evidence note on the frames of
   *Compilation frames on an album write* (`album_write_original_frames`) that begins
   "Album frames:"; the file name kept);
3. the Apply preview checked to change nothing but those frames (else `other_change`);
4. written through `review.apply` with its backup kept;
5. read back.

The result has `written` (`operation_id`, `aligned`, `verified`, `frames_before`,
`backup_retained`), `skipped`, `counts`, `undo` and `plex` (`resync`, `remaining_splits`,
`consolidate_setting`, and under `stale_frames_rewrite_consolidate` = `after_verify` `consolidated`,
else the `consolidate` preview call). `library.stale_frames.rewrite.undo` (`operation_ids`) runs
`review.undo` for each.

**Tens of thousands of files.** For tens of thousands of files the tranche is the job: a row
`{"path": ..., "decision": "frames_only"}` approves the file's own values with the file name locked
and its read-back checks the frames are no longer stale. Batches, the pilot gate, outage pause and
resume, drain safety, receipts and the Plex step (with the regroup) apply. Full Auto's plan items
and `review.apply.preview` count stale frames as a write (`frames_only_write`).

## Look-alike punctuation

**Look-alike punctuation.** An older tagger wrote filename-safe look-alikes that Plex shows and
splits literally: U+2024 ONE DOT LEADER for `.`, U+2236 RATIO for `:`, U+2044 FRACTION SLASH and
U+2215 DIVISION SLASH for `/`, U+2217 ASTERISK OPERATOR for `*` ("∗NSYNC"), U+FF1F FULLWIDTH
QUESTION MARK for `?` (outside Chinese, Japanese or Korean text), U+01C0 for `|` (only where no
letter touches it) and U+29F5 for a backslash. Identity comparisons treat each as its real
character, so a colon fix is not an album change. Writes spell them with the real character:

- A proposal that differs from the file only by spelling a look-alike with the real character
  ("Sammy Davis Jr" with U+2024 → "Sammy Davis Jr.") is a metadata change that Full Auto, Approve
  All and Apply write, never "no change".
- An approval that writes the file records the title, artist and album it keeps (a Review lock, a
  Full Auto route's lock, a field `review.approve_values` omits) with real punctuation; Apply writes
  the album artist the same way, and an Apply-time lock keeps the approval's spelling. An approval
  that changes nothing records the file's own values, so a file that is not written is never
  touched.
- The ellipsis `…`, typographic apostrophes and dashes (U+2019, U+2010, U+2013) are real characters
  and never change.

`review.apply.preview`/`execute` and `review.apply.bulk_preview`/`bulk_execute` return
`lookalike_punctuation_repaired`: how many title, artist, album-artist and album tags the write
spells with the real character. Full Auto reports it on each written item and as the batch total
(the activity summary and the desktop Full Auto panel name it too). With a folder-bearing naming
template a repaired album or album artist renders its folder from the repaired value (`:` becomes
`_`), so the written file can leave a look-alike-named folder while unwritten tracks of the album
stay until they are written.

**[Automation](../automation.md)** · Previous: [Duplicates](duplicates.md) · Next: [Plex](plex.md)
