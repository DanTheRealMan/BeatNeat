# Genres: junk genres, the genre rules and the genre repair

**[Developer reference](../developer-reference.md)** · Previous: [Artwork](artwork.md) · Next: [Remembered reads and their invalidation](remembered-reads.md)

- **The rules** (`domain/genre_text.py`, `domain/genre_vocabulary.py`, `domain/genre_policy.py`):
  `GenrePolicy` holds the junk keys (`junk_genres`; "(garbled text)" turns on
  `genre_vocabulary.looks_garbled`), the canonical spellings, the merges (`GenreMerges`: exact
  rules, then the "General *" prefix and "* Music" suffix patterns; a pattern never applies to a
  list value as a whole; chains of up to four hops), the descriptor and content-label keys and the
  two choices (`genre_values`, `genre_descriptors`). `written(value)` is what a write carries (junk
  removed, merged, spelled), `carried(source, target)` what a carry between copies writes (never a
  junk or missing value over a real one), `shown(value)` what Review shows, `parts(value)` the
  genres a value names, and `classify(value, album=, title=)` the one classifier
  (`GenreClassification`: category, target, values, needs_several). Pure; Analytics can import it.
  0.8.36 part LM: `classify_genres(genres, ...)` classifies a file's several genres together (a
  junk second genre counts; a descriptor beside a style is kept), `written_genres(genres)` is
  what a write carries for each, and `genre_write_fields(policy, metadata, several_format=)` the
  genre fields a tool's `ManagedID3Values` takes so it keeps every genre.
- **Several genres per file** (0.8.36 part LM, `domain/genre_values.py`): every reader fills
  `ID3Metadata.genres` (the container's values split at ";" and NUL, never at "/"; `genre` stays
  the first stored value); `ManagedID3Values.genres` (2-64 names, the first being `genre`) and
  `genre_format` (`genre_multi_value_format`) make a writer store several values in the
  container's form (`value_form`, `stored_genre_values`; a joined value never starts with a
  digit), and every verification compares what a reader reads back (`read_back_genres`). An
  unchanged first genre keeps every genre in every format. The inventory keeps them in
  `inventory_records.genres` (migration 0093, a JSON array; NULL until read, which
  `application/genre_reading.py`, `library.genres.read`, does in the background); Analytics
  (`analytics_expressions.genre_list`, `has_genre`, `lacks_genre`), the Albums view
  (`album_index`, a 14th column) and the spelling counts count each genre. A manifest names
  `genres` and `genre_format` only when set, so every other manifest keeps its identity.
- **The library's spellings** (`application/genre_policy.py`): `genre_policy(session, settings)`
  counts the current files' genres once per engine for 120 s (`WeakKeyDictionary`), after the
  merges, and builds the canonical map; `forget_spellings()` drops the counts (the repair does
  after each batch); `classify_document` is `library.genres.classify`.
- **Where the guard sits:** `IdentificationReviewRepository` (proposals, approvals, queue items,
  `list_current_genres`), `AutomationService` (`_genre_policy()`: candidate approvals, reviewers'
  values, Apply's `written_genre`), the duplicates carry (`_carried_values` then `carried`), the
  tool planners (`written(metadata.genre)`), the credits repair (`junk_genre` refusal) and
  `stale_frames_operations.planned_other_change(genres=)`.
- **The plan** (`application/genre_repair.py`): `select_targets` (the classifier over the current
  inventory), `_MusicBrainzSource` (candidates by priority: applied, the approved decision's, the
  current run's by rank, never rejected ones or tool providers; then the cached recording dossiers
  `recording:normalized-v7:<id>`; then `MirrorLookup` when the mirror is set), `JournalIndex` (one
  pass of the PREPARED and INTENT_RECORDED events: each source's earliest before-state genre and
  backup, and target -> source to follow moves) with `inventory_path_history`, and the mirror
  reader (`default_genre_reader`: the tag only). Rows run in a thread pool (8 lanes by default in
  the measurement); `compare_sources` asks every source.
- **The operations** (`automation/genre_repair_operations.py`, `GenreRepairOperations`): plans and
  previews are kept as gzip JSON under `<data>/genre-repair/` (six of each); the confirmation id is
  the SHA-256 of the bound rows and settings; `execute` re-reads each file (`_plan_file`, the
  release-id repair's pattern with `genre=proposed`), writes through `IsolatedMetadataWriter`
  (`GenreWritePlan.kind == "genre_only"` keeps the backup under `frames_only_backup` `retain`) and
  re-synchronizes each batch with Plex (`resync_paths`). `RUN_SPECS`: plan, preview and execute stop
  between items and resume `all`. Measure with a private script in the shape of
  `scripts/measure_library.py` (read-only factory; the mirror reads need the guard off).

## Canonical genre ordering

`GenreHierarchy.specific_first` compares canonical names through strict MusicBrainz ancestry.
It moves a descendant before a present ancestor within the slots the related genres already
occupy. Unmatched and ambiguous values keep their original slots. The ordering preserves the
original stored strings and the order of eligible genres when ancestry leaves a choice. The
helper is read-only and has no effect on existing repair runs.

`application/genre_hierarchy_audit.py` counts and checks one scoped inventory snapshot in
batches. It uses only complete stored genre lists and keeps policy holds for existing genre
rules and content labels. Its findings carry the original and proposed lists for a later
preview. The audit reads no media or provider data and grants no write authority.

`application/genre_taxonomy.py` loads the packaged graph on demand and validates its schema,
source, identifiers and relationships. The audit records the upstream snapshot and the
SHA-256 of the exact graph bytes used.

## The Genres page

`ui/genres_page.py` (`GenresPage`) is a `ToolShell` with its own body (0.9.9):

- `ui/genre_groups.py`: the cards. `read_groups` turns the plan's `groups` into `GenreGroup`s, in
  the order of the cards. The last one (`left_alone`) has no tick.
- `ui/genre_group_view.py`: `GroupTracks` (one page of a group) and `GenrePane` (why, and the
  genres in order). The page keeps a choice by record ID and sends it as `genre_choices`.
- `ui/genre_repair_text.py`: what a check, a track and a result say. No widget, no state.

`plan_genre_repair` has two arguments for this page only. The API, MCP and the command line do not
have them:

- `groups=True` adds what each group holds: files, their bytes, sources, reasons to leave tracks
  alone and the three commonest changes (`application/genre_repair.groups`).
- `group="junk"` reads one page of that group from a kept plan. It does not measure the recovery
  folder again. `group_of` uses the same test as the preview, so a card never counts a track that
  the preview leaves out.

`preview_genre_repair(every_row=True)` is for this page only too. Its `samples` then hold every
track, so the question can name them all when no backup is kept.

For individual exclusions, the desktop reads each selected group from the retained plan
and passes the remaining paths to the same preview. An incomplete selection stops before
confirmation. Each successful batch reports its first three songs, the write time and
`written_genres` by record ID. The page displays these values over the original plan
until the batch is undone or a new check replaces the plan.

**The all-clear.** The page says "Every genre already follows the rules" only when
`genre_repair_text.all_clear(plan)` holds: tracks were looked at and `left_open(plan)` has none.
The two numbers are those of the shared tool page, from the plan's `stats` and `groups`:

- not checked: `files_unread` (`unread_files`), `read_required` (only the first genre is known),
  `out_of_reach_count` (the last scan could not reach them), `not_reached` after Cancel, and 1 when
  MusicBrainz did not answer (`mirror_lookup_failures`);
- can't be put right here: `missing_left_out` (left out by a setting), `unwritable` (the genre
  order) and the group `left_alone`.

`unchecked_lines(plan)` words each with its reason under the heading.

**A repair that broke off.** `genre_repair_writes_since` counts what the journal has since the
repair began. Until it answers, the card sends the person to Activity.

Tests: `tests/ui/test_v099i_honest_end.py`, `tests/unit/automation/test_v099i_unchecked_counts.py`.

**Repair** previews the ticked reasons, asks once (`confirm_preview`) and executes. The Assistant
calls `confirm_preview` with a preview of its own. Pages of a group are read by a second
`TaskRunner`, so they also open while a repair writes. The page asks its window for
`tools_wiring` when it is first shown (`tools_open_tags.connect_genres_page`): the write blocker,
Settings and Activity.

## Genre order on the page

**Fix > The order of several genres** calls the genre planning worker with `compare_hierarchy`.
Kept plans use the original plan ID and paging. The result shows the number of tracks checked and
how many need **Read every genre**. A check that was cancelled can't be repaired, because its list
is only a part.

Genre order previews recheck the scoped inventory and each selected file, bind the exact source
identity and graph digest, and require retained backups. Execute uses the existing isolated
metadata writer with those identities and keeps the current paths. Undo uses the normal batch
receipt.

## Reading Discogs style evidence

Fresh Discogs Release API responses can carry an optional `styles` array.
`DiscogsReleaseFacts.styles` contains the usable strings in provider order.
The release cache continues to hold the established facts, with an empty
`styles` tuple when it serves a cached record. The publisher distinguishes
a release's styles from its broader genres. A consumer must relate styles to
a verified edition and keep the evidence attributable to that release.
`application/genre_style_evidence.py` finds supporting exact-edition proofs from the
current inventory and Review context. It returns competing release IDs so a later
consumer can hold an ambiguous match.

`library.genres.styles.review` runs only for an explicitly requested current track. It resolves
one exact release and rechecks the title, artist and duration against fresh release facts. Each
style is linked to that release. The app checks possible additions against its bundled graph,
its genre vocabulary and the saved field policy.

The chosen bundled name goes to `library.genres.repair.preview` as `discogs_style` for one
path. Preview fetches fresh evidence, checks exact file bytes and keeps the existing genres and
pathname. Its stored confirmation carries the selected MusicBrainz name, proof identifiers,
graph digest and retrieval time. Raw style labels stay in the live review response. Execute
rechecks the saved proof and six-hour freshness window before using the existing writer and Undo.
[Discogs genres and styles](https://support.discogs.com/hc/en-us/articles/360005055213-Database-Guidelines-9-Genres-Styles),
[Discogs API terms](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use).

Review opens `ui/review_discogs_styles_dialog.py` for one selected track. Opening the dialog
is passive, and `genre_discogs_styles` controls whether lookup is available. The lookup button
reads linked release styles through the shared service. Attribution beside each style links
to the exact release. An Add action for a mapped style opens the ordinary genre repair Preview
and write confirmation through `TaskRunner`. The dialog drops a pending Preview when closed
and rechecks the Review selection after confirmation. Activity owns the committed operation’s Undo.

## Last.fm community tags in Review

The private candidate exposes `library.genres.lastfm.review` for one current track in a saved
library root. Settings and the shared operation both hold live access until Last.fm supplies
the attribution badge and approves its placement. The disabled Settings control preserves the
saved local choice. After approval, its local opt-in and
**Online lookups** must both be enabled. Album lookups use the
stored album artist when present and fall back to the track artist. Artist lookups use the track
artist. The shared genre mapper applies the bundled MusicBrainz graph and saved policies to make
read-only evidence. The response links **Data from Last.fm** (`credit`) to the artist or album
URL and [Powered by AudioScrobbler and Last.fm](https://www.last.fm/) (`attribution`) to Last.fm.
This requires the user's own API key and active Last.fm Pro account for small, personal,
non-commercial use only. The result does not enter a stored proposal or the write pipeline.

The gateway resolves the key through the existing Last.fm credential reference and uses the
same pinned HTTPS transport, process request pace and rate-limit pause as Last.fm artwork
lookups. The one-request-per-second ceiling is a local safeguard. HTTP 429 and API error 29
pause requests until `Retry-After` or the local fallback. The bounded top-tag cache keeps only
parsed, explicitly fresh results in memory per credential and query. The HTTP endpoints mark
their responses `no-store`. Public use requires the owner's decision and Last.fm's prior
written approval. The [public artifact check](../testing-ci-release.md#build-from-an-exact-tree)
refuses an enabled candidate until both approvals are in the candidate tree.
[Last.fm API terms](https://www.last.fm/api/tos)

## Discogs styles as genre proposals

`genre_discogs_style_proposals` (0.8.58, off by default, machine-local) lets research offer
matching styles as normal Review genre proposals. `application/discogs_style_genres.py` holds
the logic. `create_deep_research_service` builds its `DiscogsStyleGenres` hook only when the
setting is on and the Discogs release gateway exists (a token and `discogs_release_proof` on).

- `DeepResearchService` calls the hook right after the exact-edition evidence, so only a track
  whose proposals carry one `Discogs exact edition` proof is considered. Proofs that name
  different releases ask Discogs nothing.
- The hook reads that release once with `release_with_styles` (never the cache). It requires a
  verified tracklist and the proposal's title, artist and decoded length on it.
- `review_style_names`, the explicit offer's check, maps each style through the bundled graph and
  the genre rules. A matched name is added after the proposal's genres, or after the file's
  complete genres when the proposal has none. A file whose genres were not all read gets nothing.
- Each addition is one `discogs_style_genre` evidence item (source `Discogs styles`, weight 0)
  with the release link and "Data provided by Discogs". The raw style label is not stored.
- The Why panel lists it under Discogs. Review's genre chips, approval, field policies and Apply
  treat the genre like any other. A failed or ambiguous lookup leaves the proposals unchanged.

## Genre explorer figures

Use `domain.genre_marks.figure_mark` to make or refine a mark that contains stored genre
names. It checks both the full keys and the encoded facet, including any year or artist
added by the desktop. If a name or the complete facet exceeds the limit, the figure keeps
the count and returns `None` for that mark. The desktop shortens labels with `short_name`
and keeps full keys for lookups. Incoming selectors still use the strict `GenreMark` readers.

`application/genre_history/mood_map.py` keeps the newest read's tempo, brightness and intensity
in numeric arrays in track order, with shared mood labels. An unchanged SQLite connection
can reuse them. On another connection or after a write, bounded batches of observation IDs
check whether they still match. A mood box uses grid cell numbers, so resizing preserves
its exact tracks. The inclusive Library predicate uses the preceding representable number
below each excluded upper edge. The tempo axis covers `domain/usual_tempo`'s range with five BPM
to spare at each end, so a measured tempo never falls in an outer column. An energy box has no
tempo limit and its Library predicate asks for none.

`ui/genres_mood_map.py` draws the map and `ui/genres_mood_view.py` holds its key, the style to
mark and the card of the selected box. The card reads only the figure and the selected keys. The
figure carries every style's centre for the desktop (`_styles`), so marking one reads nothing.

`boards._library_spokes` ranks styles by distinct track count across the unfiltered Library,
folds case, spaces and dashes, and skips Other. The 21 most common styles stay ordered by
family and name until the Library is read again. `domain/genre_fingerprints.py` compares
proportions by cosine similarity. A comparison needs at least three styles and two nonempty
vectors. The key wheel groups equivalent spellings for each tempo band and validates the
raw spellings before opening their tracks.

## Owned and played

The [Genre explorer](../user-guide/genre-explorer.md#owned--played) uses
`analytics.genres.owned_played` through the same read service as HTTP, MCP and the CLI.
The release-year figures count ownership by original release year. They report weighted
ownership and plays along with the exact number of distinct tracks played in each family.

The Last 12 months option applies a local-calendar cutoff when reading the published Plex
history cache. The recent figures show the undated all-time count separately. Their cache
key includes the period cutoff and the versions of both the recent and all-time sources.
The shared read keeps each period's dated index with the complete track set. A year range
slices it in memory. Year fields keep the original year and the separate range basis, so
selecting a remaster opens the same songs under either year choice. The worker prepares
one target per field in row and year units. The chart places only visible fields in pixels.

`scripts/measure_genres.py` measures the cold, switched and warm reads on a read-only
database. Compare both the existing figures and the added period-specific reads on
synthetic inventories. Supply `--synthetic-plays <folder>` for an offline play history
copy with configuration `synthetic-genre-history`. At least one track must match. Check the
reported `played_tracks` and `plays` before comparing timings. The script measures both
periods, years played and the next series of plays after the shorter period.

Leaving an explorer extra discards queued reads and late answers. Minimizing retains the
current read so restoring the window can display it. A shared
worker read already in progress can finish before the next request uses that worker.

## Preparing the MusicBrainz genre data

The bundled source uses an export of the MusicBrainz core genre tables at schema 31,
replication sequence `190741` and `2026-11-24T04:00:49.986948Z`. It contains 2,227
canonical genre names and 1,606 direct Subgenre relationships. It keeps multiple parents
and disconnected genres. The export excludes comments, fusion and influence links, and
recording or release votes. The asset SHA-256 is
`33ae6934f951e10cf3330ccdd76fc933959de37daa1b2624a8b76d59ed7db224`.
The asset's source manifest records the SHA-256 of each original input.
[MusicBrainz core data](https://musicbrainz.org/doc/MusicBrainz_Database),
[Subgenre relationship](https://musicbrainz.org/relationship/9d61bc67-fa39-4719-8025-ea056a5bd7e6).

To recreate this extract, provide a directory with `mb-genres.tsv` (MBID, name, comment),
`mb-genre-relationships.tsv` (type, parent MBID, parent name, child MBID, child name) and
`mb-provenance.txt` (one line with schema, replication sequence and timestamp separated
by `|`). Pass a new output file in an existing directory on a filesystem with hard-link
support. Review the input hashes and the resulting membership and relationships before
replacing a bundled snapshot.

```text
uv run --offline python scripts/musicbrainz_genre_snapshot.py export-directory musicbrainz.json --table-export
```

An independent refresh from a dated MusicBrainz core archive takes its verified SHA-256.
Verify the checksum source against MetaBrainz's signed checksum manifest. The maintainer
tool reads both formats offline.
[MusicBrainz export instructions and licensing](https://musicbrainz.org/doc/MusicBrainz_Database/Download),
[official snapshot directory](https://data.metabrainz.org/pub/musicbrainz/data/fullexport/).

```text
uv run --offline python scripts/musicbrainz_genre_snapshot.py mbdump.tar.bz2 musicbrainz.json --snapshot YYYYMMDD-HHMMSS --sha256 VERIFIED_HEX_DIGEST
```

The tool emits canonical names by MBID and direct parent-to-child edges in stable order.
It rejects bad references, duplicate edges and cycles. MusicBrainz contributors and the
MetaBrainz Foundation provide this core data under CC0 1.0 Universal. The license text
ships with the graph under `src/beatneat/assets/genre_hierarchy/`.
[MusicBrainz data license](https://musicbrainz.org/doc/About/Data_License),
[CC0 1.0 legal text](https://creativecommons.org/publicdomain/zero/1.0/legalcode).

**[Developer reference](../developer-reference.md)** · Previous: [Artwork](artwork.md) · Next: [Remembered reads and their invalidation](remembered-reads.md)
