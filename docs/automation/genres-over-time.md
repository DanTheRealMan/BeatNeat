# Genres over time

The Genre explorer's figures are available to automation clients as read-only operations.
Every operation reads only the local database and the local copies of plays: it never reads a
media file, never writes and never makes a network request. Plex's plays are read by
`plex.plays.read` (see [Plex plays](#plex-plays)).

- Reference: [Library and inventory operations](reference/library-and-inventory-operations.md).
- The user guide: [Genres over time](../user-guide/the-desktop-app.md#genres-over-time).

## The operations

| Operation | What it returns |
|---|---|
| `analytics.genres.series` | Families or genres per year or decade: values, shares and the tracks of an unknown year |
| `analytics.genres.overview` | Every genre with its family and depth, the top ten, coverage, and every stored spelling (the names board) |
| `analytics.genres.flows` | How artists' main family moves from one decade to the next (a sankey) |
| `analytics.genres.flow_members` | Every member of one flow |
| `analytics.genres.graph` | The genre network: shared tracks with a lift, plus MusicBrainz relationships |
| `analytics.genres.taxonomy` | Family, then genre, then top artists |
| `analytics.genres.artists` | Artists found by name, with their spellings, and albums and songs by title |
| `analytics.genres.evolution` | One or more artists' albums in release order. With `compare`, two artists side by side |
| `analytics.genres.owned_played` | Each family's share of the tracks and of the plays |
| `analytics.genres.grid` | Mood by tempo, or key by tempo |
| `analytics.genres.fingerprints` | The family and genre mix of the artists with the most tracks |
| `analytics.genres.lifecycles` | Each genre's first, peak and last year |
| `analytics.genres.select` | The tracks of one or more marks, as Library lists them |

Each has a route at `POST /v1/` plus its name, with dots as slashes and `_` as `-`. For example,
`analytics.genres.owned_played` is at `POST /v1/analytics/genres/owned-played`. Each also has an
MCP tool named after it (`analytics_genres_series`) and runs from the terminal:

```console
uv run beatneat automation call analytics.genres.series --input '{"grain": "year", "measure": "albums"}'
```

Every operation takes the [Analytics filters](library.md#analytics) in `filters`. For a
track range, new clients should use `filters.year_from`, `filters.year_to` and
`filters.year_by` (`release` by default, `original` or `added`). Pass those same filters
when opening a mark.

## Mood, keys and artist fingerprints

- Pass `mood_axis` set to `brightness` or `intensity` to `analytics.genres.grid`. The density
  map uses a steady axis span in `extent`. Its two outer columns include tempos below 70 BPM
  and at least 170 BPM. The outer rows include values below `mood_min` and at least
  `mood_max`. Raw 0 is not the middle of a mood axis: calm meets intense at about 0.051, and
  dark meets bright at about −0.198.
  - For a selection, pass `mood_box` as four inclusive numbers in order, minimum and maximum BPM
    followed by minimum and maximum mood. Keep the returned `selection.box` limits at full
    precision. Use `selection.mark` to open the same tracks.
  - `selection.family_tracks` counts the tracks of each of `selection.families`, in the same
    order. Add a `family` to `selection.mark` to open only those. `selection.styles` lists the
    most common styles (family, name, tracks), at most five of each family.
  - Set `mood_across` to `energy` to put the energy reading across the `brightness` map instead
    of the tempo. `mood_box` then starts with minimum and maximum energy, and `extent` and `box`
    have `energy_min` and `energy_max`. This map also holds tracks without a tempo.
  - `style` asks for the centre of one genre by name, returned in `style`. It is null when none
    of its tracks are on the map. Its `mark` is null when the name is too long to open; its
    tracks still count.
  - `family` keeps the map to the tracks of one family. Every mark then names it in `within`, so a
    style's mark, or a box mark you add a second `family` to, opens the tracks with both. Return
    the whole mark.
- Use `rows_by` set to `key` and `columns_by` set to `tempo` for `key_wheel`. A group mark
  can include equivalent spellings in `keys`, such as Am and 8A. Return the whole mark when
  opening its tracks. Each key's `tempos` counts its tracks in steps of `tempo_step` BPM from
  `tempo_from`. The first and last count also hold the tempos beyond them.
- `analytics.genres.fingerprints` lists seven families in `wheel_families` and up to three styles
  for each in `spokes`. Both stay the same across filters and year ranges.
  - Each artist has matching `spoke_shares` and `family_shares`. `outside_share` is the share of
    tracks in none of those families.
  - Set `similar_to` to an artist or album key for `likeness_pct`, and `sort` to `similarity` to
    order by it. Likeness is half the families and half the `styles` two artists share. A score
    needs three spokes and a fifth of each artist's tracks on the wheel.
  - `pins` asks for fingerprints by name, returned in `pinned` in the same order. Each pin is an
    object with one `artist` name, `album` key or `song` track id. A song returns its artist, with
    the song's own spokes in `song_spokes`.
- Set `albums_and_songs` in `analytics.genres.artists` to find albums and songs by title too. Their
  `key` and `track_id` are what `pins` takes.

## A range of years

Older clients can keep sending top-level `year_from` and `year_to` (both or neither) with
`basis`. These fields describe a separate chart range. The top-level `year_by` is an
alias for `basis`. If you include both names, they must agree. Omitting the alias preserves
the previous defaults even for a call with two ranges.

- Only the tracks whose year by `basis` is in the range count, both years included.
- `basis` is `original`, `release` or `added`. The default is the year setting. `played` is
  the years played (see [Played in](#played-in)).
- A series has one period per year (or decade touched) of the range. It still reports the tracks
  of an unknown year apart; the other figures leave them out.
- Every mark keeps to the range, so `analytics.genres.select` opens exactly its tracks. A decade
  only partly inside counts, and names, only its years in the range.
- The Analytics filter's years apply first; the two ranges combine.
- `year_from` and `year_to` are whole numbers (JSON integers) from 1800 to 2100. The typed
  routes and tools refuse a string such as `"1980"` or a number such as `1980.0`, as the
  generic call does.
- A ranged figure's `version.key` names the range, and its `version.tracks` counts the range's
  tracks, so two ranges never share a key.

```console
uv run beatneat automation call analytics.genres.series --input '{"grain": "year", "basis": "release", "year_from": 1975, "year_to": 1994}'
```

## Played in

`basis` `played` places each play at the year it was played (Plex's play history), as the
desktop's **Played in** does.

- **Where.** `analytics.genres.series` and `analytics.genres.owned_played` take it. The other
  eight figures with `basis` count each track by its own year: they refuse `played` with a
  sentence saying so.
- **The series.** The measure is `plays` (the default with `played`; another is refused). A
  cell is a family's (or genre's) plays of the period; its `tracks` are those played then. The
  plays without a date are the `unknown` period's cells, never drawn. `key_tracks` counts each
  key's tracks once, however many years they were played in.
- **A range.** `year_from` and `year_to` keep the plays of those years. The series' `total`
  is those years' plays only; the plays without a date stay in the `unknown` cells.
  `owned_played` counts every track you own and its `by_year` comparison includes only those years,
  with no `undated` plays.
- **Whose plays.** `account` (on `series` too): empty for everyone in the Plex Home, else one
  account's name; default the Whose Plex plays setting.
- **Marks.** Every mark of a series by the year played has `basis` `played`, with `account` and
  `plays` (how the programs combined). A series of one program's plays (`plays_source`) gives
  its marks that program too. `analytics.genres.select` and `analytics.tracks` count a mark's
  tracks again from those plays: the tracks of its family (or genre) played in its years. The
  mark's compact JSON may come in any equal spelling (other spacing or key order).
- **Period marks** of one family's genres keep to that family's tracks.
- **No dates.** Only Plex keeps dates. Without a Plex read, or after a read where Plex didn't
  share its play history, no play has a date and the figures say so in their note.
- **Plays that can't be read just now.** The source says so (`unreadable` true in `sources[]`,
  or in `plays_sources[]` of a series), and the note says the plays could not be read. It never
  says that a year has no plays. `analytics.genres.select` and `analytics.tracks` refuse such a
  mark with a sentence saying so, rather than an empty list.

```console
uv run beatneat automation call analytics.genres.series --input '{"basis": "played", "grain": "year", "year_from": 2020, "year_to": 2024}'
```

## Families and genres

- There are ten families: Rock, Metal, Pop, Electronic, Hip hop, Soul & R&B, Jazz & blues,
  Folk & country, Classical, and Latin & world.
- Anything outside them is Other. Tracks without a real genre are No genre.
- Each genre keeps its own name below its family, so a figure can show a family's genres.
- How names are placed:
  - The app's own vocabulary comes first.
  - Then the bundled MusicBrainz genre tree (subgenre of, fusion of).
  - Then the Discogs style names.
  - Then keywords.
- On the production copy, 94.8 % of the tracks with a genre are in a family.

## Counting

- **Years.** `basis` is `original` (the original release year when an applied match knows it,
  else the year tag), `release` (the year tag) or `added`. The default is the year setting.
- **Several genres.** By default a track's genres share it, so a year adds up to its tracks. The
  setting can count each genre in full instead.
- **Albums and artists** count once per period, under the family most of their tracks have there.
- **Plays** come from the last read of Plex's plays and the daily copy of JRiver's and Kodi's
  plays. Plex counts when it is set up in Settings (see [Plex plays](#plex-plays)). JRiver and
  each Kodi device count when their connection is on in Settings, with an address and mapped
  folders: the newest completed copy of each, for the Library's files in those folders only and
  named by the program under the folder's current server folder (a file outside them, a copy made
  under another server folder, or a copy of a connection no longer in Settings, never counts). A
  new daily copy or a changed connection is read again at the next figure. When the saved settings
  cannot be read, no program's plays count and the figure's note says why. Each figure lists every source
  (`plays_sources`). The setting decides how they
  combine: add them up (the default), take the highest, or show each beside the total.
  `plays_source` reads one source.

## Plex plays

- **Where the plays live.** The desktop, CLI, HTTP API and MCP server use
  `plex-plays-v1.sqlite3` beside the selected library's `inventory.sqlite3`. The first start
  that can write copies the earlier file from that library's cache folder. BeatNeat checks
  the bytes and SQLite integrity before publishing the copy and leaves the original in place.
  A missing or damaged file does not prevent startup. Diagnostics and database backups skip
  this copy.
- **The read.** `plex.plays.read` reads the configured Plex music library in the background:
  every track's play count, last played time and rating for the token's account, Plex's play
  history of every account in the Plex Home, and the accounts. Pages of 1,000, one at a time;
  Plex is only read.
- **Later reads.** They read the plays of the last 30 days again, and the newer ones. After a
  longer gap a read lists from the newest stored play, to fill the gap.
- **A read only adds plays.** Plex's paged history can't prove a play is gone, so no read drops
  one for being left out. An account with no play listed gives `in_last_read` false in
  `plex.plays.status`.
- **Read all plays again.** `plex.plays.read` with `again: true` lists the whole history twice,
  back to back. It replaces the stored plays, dropping the ones both lists left out, only when
  both were complete and named the same plays. Otherwise nothing changes, and `last_attempt`
  has `status` `kept` and a `message` saying why. Over HTTP the body is `{"again": true}`.
- **Pause and continue.** `plex.plays.pause` pauses the full read running in that program
  after its current page and preserves the published plays. `plex.plays.continue` starts the
  paused read from the first page and verifies both lists. The pause is stored across restarts
  as `read_all_again.paused`. The overnight schedule waits for Continue or Cancel.
- **Cancel.** `plex.plays.cancel` cancels a full read running in that program or a paused full
  read for the current Plex configuration. It leaves the published plays and daily reads alone.
  The desktop asks first. An automation call cancels immediately.
- **What makes a list complete.** Every page names its `totalSize` and holds the rows its
  `size` says; a page without `Metadata` counts as empty only with a size or total of 0.
  Every entry has its history id: an entry with its id but without its item, account or
  time is listed, so its stored play stays, but it isn't stored or counted. Otherwise the
  plays are kept, with the reason, also as a code (`reason`): no `totalSize` (`no_total`), a
  page that didn't hold the rows it named (`page_mismatch`), an entry without its id
  (`unreadable_entry`), Plex refused its history (`refused`) or refused the second list after
  sharing the first (`refused_again`), Plex kept changing while it was read, three tries
  (`busy`), or the two lists differed (`changed`).
- **Whose plays may go.** Unless the server says the token is its admin's, only plays of
  the accounts the lists named are dropped: a history narrowed to the token's own plays
  keeps everyone else's. A play both lists name takes the item, account and time they
  gave it.
- **Read all plays again on its own.** The `plex_plays_read_all_again` setting (`manual`,
  `weekly`, or `monthly`, the default) has the hourly check read all plays again between
  02:00 and 06:30 local time, a week or a calendar month after it last replaced the plays.
  Only the program that holds the writer lease runs it, at most once a night: one that
  could not run, or kept the plays because Plex was busy or changing, tries again the next
  night. One that kept them for a reason it would meet again on this server (`no_total`,
  `unreadable_entry` or `refused`) waits a week or a month, counted from when it ended
  (`cannot_finish` true). Only the stored `reason` decides, never the `message`; a record
  without one tries again the next night. `plex.plays.status` gives `read_all_again`: the
  `schedule`, the `last` one (chosen or automatic: `result` `replaced`, `kept`, `failed`,
  `stopped` or `cancelled`, with its `message`, `reason` and `cannot_finish`), `replaced_at`,
  `next_night`, `paused` and `record_unreadable`.
- **An incomplete read.** A history row that may be a track but can't be read (a missing
  account, play time or item, or a type that isn't text) makes the read incomplete
  (`history_complete` false), so the plays don't name the token's account: that row could
  be the play that contradicts it. Its other plays are still added. A daily read's page
  without its rows (no `Metadata` and no size of 0, or a `size` other than its rows) fails
  the read, and the last complete read stays.
- **A changing history.** A history that changes while it is read (a page repeats part of an
  earlier one, or the total moves) is read again, up to three times; then the read fails and
  the last complete read stays.
- **The token's account.** It is account 1 only when the server answers its admin check (`GET
  /myplex/account`) and its root reports it is signed in to Plex. The answer is not read or
  kept. A refusal (401, 403), a missing route (404) or an error says nothing either way, and
  never marks the token as refused. Otherwise a complete history names the account, only when
  nothing contradicts the plays: its latest plays fall on the listing's last played times on at
  least three tracks, no other account's do on any track, and none of its plays from before the
  listing was read is later than a track's last played time or on a track the listing shows
  unplayed. An incomplete history names none. Otherwise it stays unknown: `plex.plays.status`
  gives `your_account_found` false and no account `yours`.
- **Its status.** `plex.plays.status` gives `read_at`, `read_key` and `read_ago`, whether a read
  runs now
  (here or in the other process), the tracks read, played and rated, the tracks outside the
  folder mapping, the plays the last read dropped (`plays_dropped`; only Read all plays again
  drops any), and each account's plays in
  the history and whether the last read listed any (`in_last_read`). `history_total_named` says
  whether every page of the last read's history named Plex's `totalSize` (null when the history
  was not read); only that flag is kept of the answer.
- **A cache that can't be read.** When the plays cache file can't be read just now (another
  program holds it past the timeout, say), `plex.plays.status` gives `cache_unreadable` true,
  with no read and `read_ago` and `due` null, and `read_all_again` has `record_unreadable`
  true: not a first read. A read then ends `failed` with "The Plex plays cache couldn't be
  read."; the hourly check still tries the daily read, at most once a check, never a full
  re-read. That `last_attempt` clears once a status read finds the cache readable again.
  `library.inventory.list` with `plex` refuses in words ("Plex's plays couldn't be read just
  now") instead of counting 0, and so does the desktop's Library Export.
- **A damaged cache.** A read that finds the cache file damaged (SQLite's "file is not a
  database" or "malformed"; never a lock or a busy file) renames it beside itself as
  `plex-plays-v1.sqlite3.damaged-<UTC stamp>`, with its journal, and never deletes it. The read
  ends `failed` with "The Plex plays cache was damaged, so it was set aside. Plex's plays will
  be read again at the next read." (`last_attempt` names the file as `set_aside`), and the next
  read builds a new cache. Until a read is published again, `plex.plays.status` gives
  `cache_set_aside`: the `file` and `set_aside_at`. A file that can't be moved (another program
  holds it) stays, with its journal moved back beside it, and the read ends "The Plex plays
  cache couldn't be read.". A status read, a Library list or an export never moves it. The file
  is read again (read-only, its schema and SQLite's quick check) just before it is moved: a
  healthy cache another program built meanwhile, a lock or a hot journal only a writer can roll
  back moves nothing. The cache prune (`maintenance.cache.prune`) never removes the plays
  cache, its journal or a damaged copy.
- **The Library uses it too.** The Library's Plex filter (`plex` on `library.inventory.list`)
  and a track's details read the same cache. One `library.inventory.list` call counts and pages
  one published read.
- **Matching.** A Plex file counts for the Library track at the same normalised path through the
  Plex folder mapping, whatever its size or modification time. An item with several files counts
  once, on its first file; several items on one file add up there. The figures, the Library's
  Plex filter and a track's details count the same way.
- **Freshness.** The desktop and the API server check every hour and read again when the last
  read is over a day old; one process reads at a time.
- **Whose plays.** `account` on `analytics.genres.owned_played` is empty for everyone in the
  Plex Home or one account's
  name; without it the `genres_over_time_plays_account` setting decides. Your own plays of a track
  are the larger of its play count and its plays in the history; other accounts have the history
  only, so plays from before Plex kept history count only for you. While the token's account is
  unknown, everyone counts the larger of a track's play count and its plays in the history, and
  one account its history only.
- **Tracks and plays.** In `analytics.genres.owned_played`, `track_count` and `played_tracks`
  count distinct tracks in each row and across all rows, including calls without `period`.
  Set `period` to `all_time` or `last_12_months` for `release_years`. These fields use the
  original release year, in order, with missing years last. `release_years_limit` is 1,000
  and `release_years_total` gives the complete field count. Narrow the year range or family
  for a smaller response.
- **Most played artists.** `most_played` names up to three artists with their plays, in each
  row and each field of `release_years`.
- **Songs played at least once.** Each row's `played_mark` opens them, dated or not. It is a mark
  of kind `played` with the `period` `any`. Without a play the row has none.
- **A range of release years.** Add `released` to a whole family's or genre's mark, or to a
  `played_mark`, to keep the songs first released in those years. Write two years in order
  (`"1965-1975"`), or `unknown` for the songs without a release year. It also works inside a
  range by another year. For the counts of the same songs, call `analytics.genres.owned_played`
  with `basis` `original`, `year_from` and `year_to`.
- **Last 12 months.** Only dated plays since local midnight a year ago count toward plays.
  The period keeps all owned songs in scope and reports undated plays separately. Its
  played marks carry the first day in `plays_since` as Unix seconds. Pass these marks back
  unchanged to preserve a partial first year.
- **Played in.** Call `analytics.genres.owned_played` with `basis` set to `played`. The
  response includes `by_year` alongside the comparison totals. Each dated Plex play counts
  in the local year it was played. For all time, JRiver and Kodi plays and Plex plays from before the
  history count in `by_year.undated`. The totals and years come from the same published read.
- **Its year range.** `year_from` and `year_to` with `basis` `played` keep the years played
  in the range (no `undated` plays then); with another `basis`, the tracks of those years, with
  all their plays.
- **Its marks.** Each cell, and each row's `undated` plays, has a mark of kind `played` (with
  `account` and `plays`, the combine rule). It opens the tracks that bar counted.
  `analytics.genres.select` and `analytics.tracks` count those tracks again from the plays
  copies, because the plays are not in the database.
- **Complete reads only.** A read follows Plex's page window and fails when a page is missing
  or the listing passes its bound. Only a refusal of the history (HTTP 401 or 403) publishes a
  read without it; then the history kept from earlier reads is not counted. Any other failure
  publishes nothing.
- **One reader.** A reader's claim has an id of its own. Starting a read, staging and publishing
  check it, so a reader that lost its claim can't remove another's staged rows or publish.

## Opening a mark's tracks

- A `mark` gives the fields and Library `facet` for opening exactly the tracks counted.
  A stored genre can be longer than the 1,024 characters a facet can hold. The names in
  a pair, or a name together with a year or artist, can also exceed that limit. The figure
  keeps the full names and counts and returns `mark: null` for that opening. Skip null marks.
- Pass marks to `analytics.genres.select` to get the drill-down, the `total` and a page of the
  Library's rows.
- The `facet` also works with `analytics.tracks`. Several marks open the tracks of any of them.
- A series' **Other genres** cell counts only the folded genres, each track once. Its `rest`
  mark lists the named genres it leaves out in `keys`. With many named genres (about 35 or
  more of ordinary length), the list can be too long and Other genres has no mark. Ask again
  with a smaller `top` to open it. The new Other genres cell includes the extra genres folded
  into it. Counting each genre in full, its value also counts each track once.

```json
{"marks": [{"kind": "cell", "family": "rock", "grain": "decade", "period": "1970"}], "limit": 50}
```

## Speed

- The first figure of a Library reads its tracks once, in about 1 s for 150,000 tracks. The
  original years add 0.3 s.
- Two covering indexes (migration 0160) answer those reads, even when the database file is not
  in the operating system's cache.
- That read is kept in the app's cache folder (`genre-history`) and used after a restart while
  nothing in the Library has changed. Loading it takes about 0.4 s.
- The first comparison of plays also reads the local copies. Its duration depends on the size
  of the histories. Later year ranges reuse the same copy until it changes. All time and
  Last 12 months keep separate counts.
- Opening a mark counts its tracks with the Library's own query. That takes 0.2 to 1 s; a
  decade flow takes up to 4 s.

## What a figure reflects

- **One state of the database.** Each figure's `version.generations` names the state its counts
  come from. A write in the middle of a read makes it read again, every column at once, so a
  figure never mixes tags from before a write with moods or years from after it. A view that
  keeps answers can compare `version.generations` with the database's current ones and drop an
  older answer.
- **Its measurements.** A mood, tempo or key measurement writes no tag, so it moves no
  generation. `analytics.genres.grid` and `analytics.genres.evolution` name the measurements they
  counted in `version.measured`, which changes with them. `version.key` holds both: compare it to
  tell whether a newer answer to the same request differs.
- **This database.** What is remembered is kept under the database's identity: the file's own
  and the identifier migration 0160 stores in it. Another database at the same path is read
  again, even one copied over the file.
- **The newest copies.** A new read of Plex's plays, JRiver or Kodi daily copy or mood measurement shows
  at the next figure, with its own time (`plays_sources[].read_at`). A copy that could not be
  read is read again next time.
