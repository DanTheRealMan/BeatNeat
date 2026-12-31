<a id="operations-providers-and-performance"></a>
# <img src="../../src/beatneat/assets/icons/providers.svg" width="28" alt=""> Operations, providers and performance

**[How BeatNeat works](../business-logic.md)** · Previous: [Safety gates](safety-gates.md) · Next: [Settings reference](../business-logic.md#settings-reference)

This section is for readers who run large libraries or automate BeatNeat. It explains how
lookups reach the online providers without exceeding their limits, what sets the pace of research
and writes, how long operations run on the automation server, and how Full Auto plans and writes
a reviewed group of tracks. It ends with the bundled SQLite library, the update checks and the
scheduled database restore.

| Subsection | In short |
|---|---|
| [Providers, rate limits and resilience](#providers-rate-limits-and-resilience) | Every provider with its ceiling and timeout; the cache, the circuit breaker, the mirror and the retry queue |
| [Performance and concurrency](#performance-and-concurrency) | The levers that set the pace; research lanes and budgets; several writers, clients and the desktop beside a server |
| [Operation runs and the research lane](#operation-runs-0778) | Long operations that survive the client; research beside media writes |
| [Full Auto's dry-run plan and tranche jobs](#full-auto-plan-and-tranche-jobs-0782) | What Full Auto would do, and writing a reviewed decisions document end to end |
| [Group processing at scale](#group-processing-at-scale) | Where a planned batch's time goes and how it is kept short; accuracy and a changed rule's impact |
| [Fingerprinting the library in one run](#fingerprinting-the-library-in-one-run) | `library.fingerprint.missing` |
| [The bundled SQLite and its updates](#bundled-sqlite-0795) | Which SQLite runs, and how it is monitored and updated |
| [Update checks](#update-checks-0772) | When BeatNeat asks GitHub for a newer release, and what it never does |
| [A scheduled database restore](#a-scheduled-database-restore) | Restoring the database at the next start, also on network paths |

<a id="providers-rate-limits-and-resilience"></a>

## Providers, rate limits and resilience

Every online lookup takes the same path: the provider cache, a coalescer that merges identical
requests in flight, the provider's rate limiter and its circuit breaker. A provider that keeps
failing is paused for a growing cooldown instead of being asked again at once, and its tracks wait
in a retry queue. How to set each provider up is in [providers.md](../providers.md).

```mermaid
flowchart LR
    Q["Request"] --> C{"Provider cache<br/>cache_ttl_days"}
    C -->|hit| R["Result"]
    C -->|miss| K["Coalesce identical<br/>in-flight requests"] --> L["Rate limiter<br/>the provider's own rate or<br/>min(provider_requests_per_second, ceiling)"] --> CB{"Circuit breaker"}
    CB -->|open| FF["Fail fast → Provider Retry Queued"]
    CB -->|closed / half-open probe| H["HTTPS, public-address pinned<br/>12–20 s timeout"] --> R
```

```mermaid
stateDiagram-v2
    [*] --> Closed
    Closed --> Open: breaker_failure_threshold (2) consecutive retryable failures (429, 5xx, network)
    Open --> HalfOpen: cooldown 45 s → 90 → 180 → 300 s (breaker_max_cooldown_seconds)
    HalfOpen --> Closed: probe succeeds
    HalfOpen --> Open: probe fails (cooldown doubles)
    note right of Open: persisted across restarts as provider-outage/cooldown-v1
```

![Provider request ceilings](../../src/beatneat/assets/docs/rate-limits.svg)

### The providers at a glance

"online" in the last column means
[`online_lookup_enabled`](settings/identification.md#setting-online-lookup-enabled), the consent for music-provider lookups,
which is off by default.

| Provider | Used for | Credential | Ceiling | Timeout | Enabled by |
|---|---|---|---|---|---|
| MusicBrainz | Recordings, releases, chronology | none | 1 / s (`musicbrainz_requests_per_second`); a local mirror 10 / s (`musicbrainz_mirror_requests_per_second`) | 20 s | `online_lookup_enabled` + `musicbrainz_enabled` |
| AcoustID | Fingerprint lookup | AcoustID application API key (`acoustid_credential_ref`) and AcoustID user API key | 3 / s (`acoustid_requests_per_second`) | 20 s | + `acoustid_enabled` |
| Wikidata | Performer-owned original albums, dates | none | 1 / s | 20 s | online + MusicBrainz |
| Apple iTunes | Catalog tracks; artwork | none | 2 / s (`itunes_requests_per_second`) | 20 s catalog · 12 s artwork | online |
| Deezer | Catalog tracks; artwork | none | 2 / s (`deezer_requests_per_second`) | 12 s | online + `deezer_enabled` |
| Discogs master search | Tracklist confirmation; asked only when it can add proof | token required (`discogs_credential_ref`) | 1 / s | 12 s | `discogs_search_enabled` |
| Discogs linked release | Exact linked artwork | token optional (authenticates when present) | 1 / s with a token, 0.4 / s without (Discogs allows 60 / min authenticated and 25 / min anonymous), plus the MusicBrainz limit for the link lookup | 12 s | online |
| Discogs album master | Artwork for a reviewer's album without a clean original Cover Art Archive front | token required (`discogs_credential_ref`) | 1 / s | 12 s | `discogs_search_enabled` |
| Cover Art Archive | Release and album-group covers | none | 1 / s | 12 s | online (+ `artwork_release_group_enabled`) |
| Fanart.tv · TheAudioDB · Last.fm | Optional covers | API key | 1 / s | 12 s | their `*_enabled` |
| Brave Image Search | Last-resort covers | API key | 2 / s | 12 s | `brave_image_search_enabled` |
| Image previews | Every cover preview | — | 2 / s per client (fixed) | 10 s | — |

<a id="provider-rates-0769"></a>

### Rates, retries and the circuit breaker

**Rates.** Four providers have rates of their own. `provider_requests_per_second` applies to every
other provider, each still capped by its own ceiling; it does not lower the four providers' own
rates, so Deezer runs at 2 / s, Apple iTunes at 0.3 / s and AcoustID at 3 / s even with the global
rate at 1 / s.
Every gateway of one provider at one rate shares one quota per process, so more lanes or several
operations never exceed it.

| Setting | Default | Range | Applies to |
|---|---|---|---|
| [`musicbrainz_requests_per_second`](settings/identification.md#setting-musicbrainz-requests-per-second) | 1.0 | 0.1-1.0 | MusicBrainz (1.0 is MusicBrainz's documented limit) |
| [`deezer_requests_per_second`](settings/identification.md#setting-deezer-requests-per-second) | 2.0 | 0.1-2.0 | Deezer |
| [`itunes_requests_per_second`](settings/identification.md#setting-itunes-requests-per-second) | 0.3 | 0.1-2.0 | Apple iTunes |
| [`acoustid_requests_per_second`](settings/identification.md#setting-acoustid-requests-per-second) | 3.0 | 0.1-3.0 | AcoustID |
| [`provider_requests_per_second`](settings/identification.md#setting-provider-requests-per-second) | 1.0 | 0.1-3.0 (validated) | every other provider |

**Retries inside a request.** Only identification's AcoustID and MusicBrainz clients retry an
HTTP 429 or 5xx answer: 3 attempts, 0.5 s doubling, at most 8 s, honouring `Retry-After`. Every
other client makes one attempt (`provider_runtime.py`).

**The circuit breaker.** Each provider has one breaker shared by every lane and operation.

- It opens after [`breaker_failure_threshold`](settings/identification.md#setting-breaker-failure-threshold) (2, 1-10)
  consecutive retryable failures (HTTP 429, 5xx, network errors). While it is open, requests fail
  fast and their tracks enter the retry queue (Provider Retry Queued).
- After a cooldown one probe goes through. The cooldown starts at 45 s (fixed) and doubles after
  each failed probe up to [`breaker_max_cooldown_seconds`](settings/identification.md#setting-breaker-max-cooldown-seconds)
  (300 s, 60-1,800). A changed setting reaches the breakers already built.
- An HTTP 503 from musicbrainz.org first slows the shared MusicBrainz limiter down (it halves the
  rate for 60 s, then lets it climb back) before a failure counts toward the breaker
  ([`musicbrainz_503_backoff`](settings/identification.md#setting-musicbrainz-503-backoff) `slow_down`); `breaker` counts
  every 503 at once.
- The breaker's state is persisted across restarts (`provider-outage/cooldown-v1`).

**Artwork discovery during a cooldown.** `artwork.discover` never answers "ok" with zero
candidates because a provider cools down: its `status` is `incomplete` and it lists
`sources_not_searched` (a failure, a cooldown, the search deadline), also for representative
covers. With [`artwork_discover_cooldown`](settings/covers.md#setting-artwork-discover-cooldown) `wait` it waits (at
most 90 s) for a cooling-down provider and searches once more; `report` (the default) only
reports.

**When Deezer stops answering.** A short outage is handled as above. If Deezer refuses every request
for 7 days, and at least 20 of them, BeatNeat calls it away:

- It is asked once a day at most. Every other search goes on without it.
- Its outcome in `source_outcomes` is `away`, so a cover search isn't `incomplete` because of it.
- Deep Research doesn't keep a song for another try, or wait, because of it.
- Settings says below **Ask Deezer** since when it hasn't answered, and `system.status` reports it as
  `deezer`.
- The first answer ends all this at once.

A refusal is any HTTP status but success, no connection, a timeout, an answer that can't be read, or
a Deezer error that isn't about the search itself, such as error 4 (quota). The count is kept in the
provider cache (`provider-presence`). With
[`deezer_enabled`](settings/identification.md#setting-deezer-enabled) off, nothing is sent to Deezer.
Covers and evidence that came from it stay.

### Shared provider rates: turns by caller

Each provider has one serial rate limiter shared by every caller. If the waiting threads simply
competed for its lock, the side with more threads would take more turns, and a research chunk beside
artwork discovery could take about twice as long as alone. Turns therefore go by caller:

- a search a person waits for goes first;
- batch research and the others (artwork discovery, other operations) take turns by the research
  share (stride scheduling), [`provider_rate_research_share`](settings/identification.md#setting-provider-rate-research-share)
  (50 %);
- each caller's requests and waits are counted (`system.activity` `provider_limiters`).

<a id="musicbrainz-mirror-0778"></a>

### A local MusicBrainz mirror

MusicBrainz's one request per second sets the pace of research. A self-hosted mirror lifts it.

- **What it changes.** With [`musicbrainz_mirror_url`](settings/identification.md#setting-musicbrainz-mirror-url) set
  (machine-local, empty by default), every MusicBrainz web-service request (identification, Deep
  Research, artwork discovery, linked Discogs artwork, Fanart.tv's artist lookup) goes to that
  mirror at
  [`musicbrainz_mirror_requests_per_second`](settings/identification.md#setting-musicbrainz-mirror-requests-per-second)
  (10.0, 1-50) with its own circuit breaker. musicbrainz.org keeps its 1 / s limit and is never
  accepted as a mirror.
- **Security.** Exactly the mirror's scheme, host and port may resolve to private addresses, and
  plain `http://` is accepted only on this computer (loopback). Every other destination keeps the
  HTTPS-only public-address policy, pinned addresses, refused redirects and bounded responses.
- **Cache and links.** The cache is shared (the same keys), and the links BeatNeat shows still
  open musicbrainz.org.
- **When the mirror does not answer.**
  [`musicbrainz_mirror_fallback`](settings/identification.md#setting-musicbrainz-mirror-fallback) decides: musicbrainz.org at
  its own 1 / s (the default), a wait for the mirror, or a failed lookup. Under `fail` a mirror that
  is down is not bypassed: its breaker pauses requests and the tracks wait in the retry queue.
- **Why.** A freshly researched track takes about 14 MusicBrainz requests, so at 1 / s research of
  1,000 fresh tracks takes hours, and musicbrainz.org's HTTP 503 outages trip the shared breaker
  and leave tracks without a candidate. At 10 / s MusicBrainz's floor falls about tenfold (about
  24 minutes per 1,000 fresh tracks); the other providers, the lanes and the CPU then set the pace,
  and musicbrainz.org's outages no longer stop research. The end-to-end gain has not been measured.
- **Cost.** A server you run (indexed search: about 350 GB of disk, 16 GB RAM, 16 threads) and its
  upkeep. Setup, requirements, security, upkeep and what a mirror does not cover (Cover Art
  Archive, AcoustID, the other catalogs) are in
  [Hosting MusicBrainz locally](../providers.md#musicbrainz-local-hosting).
- **More lanes.** [`processing_lanes_deep_research`](settings/identification.md#setting-processing-lanes-deep-research) goes
  above 6 only with a mirror, because more lanes only queue on musicbrainz.org.

### The MusicBrainz mirror's health and fallback

With [`musicbrainz_mirror_url`](settings/identification.md#setting-musicbrainz-mirror-url) set, every MusicBrainz request goes
to the self-hosted mirror. A request the mirror does not answer (a transport failure, its shared
cooldown, HTTP 500/502/503/504) follows
[`musicbrainz_mirror_fallback`](settings/identification.md#setting-musicbrainz-mirror-fallback):

| Choice | What a lookup does |
|---|---|
| `public_rate_limited` (default) | Goes to musicbrainz.org through the public service's own one-request-per-second limiter with the project's User-Agent |
| `wait` | Waits for the mirror, for at most [`musicbrainz_mirror_wait_seconds`](settings/identification.md#setting-musicbrainz-mirror-wait-seconds) in all, then fails |
| `fail` | Fails at once |

`system.status` reports `musicbrainz_mirror`: its state, the last success and failure, consecutive
failures, the shared cooldown, the fallback's requests, a long outage after
[`musicbrainz_mirror_alert_minutes`](settings/identification.md#setting-musicbrainz-mirror-alert-minutes), and next steps. The
mirror is probed every
[`musicbrainz_mirror_health_check_minutes`](settings/identification.md#setting-musicbrainz-mirror-health-check-minutes).

### The provider cache

The cache holds normalized, secret-free results.

| What | Expires after | Setting |
|---|---|---|
| Searches, an artist's singles and every other cached answer | `cache_ttl_days` (default 30; `None` = unlimited) | [`cache_ttl_days`](settings/library.md#setting-cache-ttl-days) |
| MusicBrainz lookups by a fixed id (a recording; a release group's editions, official first date, original and earliest tracklists, dated releases) | `musicbrainz_fixed_id_cache_days` (180); with `cache_ttl_days` unlimited they never expire either | [`musicbrainz_fixed_id_cache_days`](settings/identification.md#setting-musicbrainz-fixed-id-cache-days) |
| Discogs master tracklists, which almost never change | 365 days or `cache_ttl_days`, whichever is longer (`_MASTER_TRACKLIST_CACHE_DAYS`) | — |

- Answers fetched by a fixed id rarely change, while a 30-day retention expires a large part of a
  long-lived cache; that is why they get the longer retention. An entry keeps the expiry it was
  written with.
- A cache prune (Save after shortening the retention, or `maintenance.cache.prune`) keeps the
  fixed-id entries until they are older than their own retention. Shortening the retention prunes
  older entries after Save.
- No prune (this one or the database prune, `maintenance.database.prune`) deletes saved
  MusicBrainz artist aliases (`artist-aliases:v1:`) or the records of artist names in your own
  alphabet (`artist-alphabet`): they stay in use past their cache days, and a lookup refreshes them.
- A prune keeps the earlier Plex plays file, its journal and any damaged copies in the cache
  folder. It also keeps Plex facts for Duplicates review, the saved duplicate comparison with
  a paused one's checkpoint and the Cancels it keeps, and paused CSV exports of a saved view.
  Cache statistics exclude these files. The current [Plex plays](../automation/genres-over-time.md#plex-plays)
  file lives in the library's data folder.
- MusicBrainz recording searches are cached as `recording-search:normalized-v4`, which keeps each
  result's earliest official soundtrack album. An answer stored under an older key is not reused,
  so the first research of a track after a key change searches again.

### Fewer MusicBrainz requests

**Shared reads.** An album's original-era tracklist, its earliest editions' tracks and its release
positions read one cached browse of its official editions (25 per page). The Single/EP song
search, the original-album classification and the artwork album search share one cached
`releasegroup + artist` search answer (letter case ignored; a larger cached answer serves a
smaller limit). Each reader keeps its own parsing and paging, so results are unchanged; only the
repeated request disappears.

**One request per recording dossier** (`musicbrainz.py`). A recording lookup embeds at most 25
linked releases (MusicBrainz's linked-entity cap) and, with `inc=artist-credits`, each release's
own artist credit and release group.

- When it returns fewer than 25 releases and every one carries its credit and group, that list is
  the complete chronology and the paged release browse (`release?recording=…`, 100 per page) is
  skipped.
- A recording on 25 or more releases, or any embedded release without its credit or group, is
  browsed as well. If MusicBrainz ever rejects the include (HTTP 400), the gateway falls back to the
  plain lookup plus the browse.
- The cached dossier (`recording:normalized-v7`) is identical either way, so stored rows stay
  valid. AcoustID identification's dossiers save the same request.
- Why: the paged browse is the largest avoidable request class, and most recordings are on fewer
  than 25 releases. Embedded release lists almost always list exactly the releases a later browse
  finds, and the embedded release groups' secondary types rarely differ (after later catalog
  edits). In an offline replay of 100 tracks, MusicBrainz requests fell by about a quarter
  (−26.5 %) with identical proposals, evidence and outcomes.

### The track retry queue

A track whose lookup failed for a provider reason waits in the retry queue
(`identification_repository.py`).

- **Delay:** `min(6 h, 30 s × 2^(attempt−1))` plus 0–15 % deterministic jitter.
- **Order of due tracks:** +50 specific title/artist, +20 missing album, +10 missing date,
  +8 missing genre, +6 missing artwork.
- **A due retry researches the track once,** also in Full Auto and
  `library.provider_retries.run_due` when the track already has a settled proposal; a past
  "eligible after" time is reported as due now.
- **Superseded jobs.** `library.provider_retries.preview_prune` and `.prune` retire queued jobs
  that no current source still needs.
- **Interrupted lookups.** Startup recovery schedules no back-off for a job an interruption ended,
  so such a track is not reported blocked.

![Provider retry schedule](../../src/beatneat/assets/docs/retry-backoff.svg)

![Time budgets and timeouts](../../src/beatneat/assets/docs/time-budgets.svg)

<a id="performance-and-concurrency"></a>

## Performance and concurrency

What sets the pace is mostly the providers' rate limits and, on a network share, the number of
file reads and file-system calls. This subsection lists the levers, then explains the research
lanes and their time budget, and how several writers and clients share one database.

![Parallelism by stage](../../src/beatneat/assets/docs/parallelism.svg)

| Lever | Effect | Setting |
|---|---|---|
| Provider rate | Faster lookups up to each ceiling; respect provider terms | `provider_requests_per_second` |
| Per-provider rates | MusicBrainz at its 1 / s limit; Deezer and Apple iTunes up to 2 / s; AcoustID up to 3 / s | `musicbrainz_requests_per_second`, `deezer_requests_per_second`, `itunes_requests_per_second`, `acoustid_requests_per_second` |
| A local MusicBrainz mirror | MusicBrainz past its 1 / s (10 / s by default, 1-50) and independent of musicbrainz.org's outages; a server you run (indexed search: about 350 GB, 16 GB RAM); `musicbrainz_mirror_fallback` decides what happens while it is down ([hosting guide](../providers.md#musicbrainz-local-hosting)) | `musicbrainz_mirror_url`, `musicbrainz_mirror_requests_per_second` |
| Deep Research lanes | More tracks researched at once; above 6 only with a mirror | `processing_lanes_deep_research` |
| Cache retention | Longer avoids repeat lookups on rescans; shorter frees disk | `cache_ttl_days` |
| MusicBrainz id lookups | Recordings and release groups by id reused for 180 days | `musicbrainz_fixed_id_cache_days` |
| Artwork parallelism | Faster cover discovery at the cost of bandwidth | `artwork_max_parallel_sources` |
| Scan commits | Larger batches commit less often on big scans | `scan_batch_size` |
| Plex automatic mode | Adds verification after each write; Manual keeps writes fastest | `plex_sync_mode` |
| Backup strategy | Database history avoids backup growth but loses Undo | `backup_strategy` |
| Journal tag history | Each Apply stores its source's tags (about 1-3 KB, at most 16 KB) | `journal_tag_before_state` |
| Batch planning reads | Repair and unification plans and the write's identity capture read up to eight files at once (the audits' bound); writes stay one file at a time | — |

### Research lanes and the per-track budget

**Lanes.** Deep Research researches
[`processing_lanes_deep_research`](settings/identification.md#setting-processing-lanes-deep-research) tracks at once (6 by
default, 1-16; above 6 only with a MusicBrainz mirror) in the pipeline, in Full Auto preparation
and in the automation `library.deep_research` call. Every lane shares one rate limiter, circuit
breaker and request coalescer per provider, so more lanes keep MusicBrainz, Discogs and Deezer busy
at the same time without exceeding any provider's limit. Copies of one song share a lane.

**The per-track budget.** A track gets 180 s of active research. A request that brings no progress
for 45 s (the stall limit) ends the track, and a 540 s wall-clock ceiling (three budgets) ends any
track.

- Time queued behind the shared rate limiter, for another lane's identical in-flight request, in
  the client's retry back-off or in the MusicBrainz outage wait (up to three bounded waits per
  track, which let a shared cooldown pass) is not charged and never counts as a stall. Each granted
  slot is progress.
- Why: the lanes share MusicBrainz's one request per second, and a popular song's paged release
  browses could otherwise spend most of the budget, or more than the stall limit at a stretch,
  waiting for a slot.
- Reports: the saved run summary ends with its timing (`Timing: … s elapsed, … s active research,
  … s queued for shared provider rate limits.`), a timeout names the limit it hit, and
  `library.process` reports `deep_research_limiter_wait_seconds` and `deep_research_timeouts`.

### Several writers: the writer lease and startup recovery

Only one process writes at a time. The desktop allows one Process To Approval batch beside one
disjoint Full Auto batch, with up to eight more disjoint Process To Approval selections queued. The
HTTP API and MCP servers renew the database writer lease every 20 seconds
(`db/writer_lease.py`). A one-shot terminal change holds it for the call.

- A server takes over when the local holder exits or releases writing. The process start time
  distinguishes a reused process number. Only older rows and other computers use a 90-second
  timeout for a missing heartbeat.
- Once it holds the lease, a server runs the same startup recovery as the desktop app. For
  interrupted artwork, file and bulk transactions, a destination that already holds the promoted
  content is recorded as committed, an untouched source as not promoted, and anything else as
  requiring recovery. The desktop checks interrupted renames and their playlist changes both
  when it starts with write access and when it takes over writing later. It also checks format
  conversions, companion files, removals, Plex information files and artist folder images.
  Interrupted research is recovered too (`recover_interrupted`).
- Up to 100 artwork writes whose inventory projection is still pending are finished at each start.
  One whose file was changed later is retired as superseded when a later write of the same path or
  the current inventory explains the file's bytes; anything unproven stays in History.

<a id="desktop-takeover-0780"></a>

### The desktop beside a server

The desktop app holds the same writer lease (kind `desktop app`). Started while a live process
holds it, the window is read-only and leaves startup recovery to that process; a change made after
that process stopped takes the lease and recovers first.

**Take over writing…** (on the Read-only chip and the read-only notice) asks only an automation API
server on this computer that holds the lease, after a confirmation, and only after checking that
the published connection file and the answering server are that process:

| Step | Rule | Setting |
|---|---|---|
| Before the drain | Default Wait until idle: the drain is asked for only once no operation is in flight and none finished for this long (status read every 5 s); after 30 minutes nothing is asked (`not_idle`). Drain now asks at once | [`desktop_takeover_idle_seconds`](settings/automation.md#setting-desktop-takeover-idle-seconds) (120 s) |
| The drain | `system.drain` with `exit_when_drained`: new writes refused at once, every write in flight finishes, then the server exits and stays stopped | — |
| After the drain | The window waits for the server's exit, then takes the lease (startup recovery first). Not exited in time, or a stopped wait: the window stays read-only and the server keeps draining | [`desktop_takeover_wait_minutes`](settings/automation.md#setting-desktop-takeover-wait-minutes) (60 min) |
| Cancelling | Only on Let the server continue (cancel the drain), after the same process checks: `system.drain.cancel`; a server that has started exiting refuses (HTTP 400) and the next change takes the lease | — |

The window uses the values it loaded at its start (a read-only window cannot save settings). Both
settings are machine-local: they time this computer's server, so settings profiles neither export
nor import them.

<a id="batch-writes-on-a-share-0757"></a>

### Batch writes on a network share

On a network share every file read and file-system call is slow, so the confirmed batches
(`library.release_ids.repair`, `library.credits.repair`, `library.artist_names.unify`,
`library.comment_frames.repair`) avoid repeated work while keeping every check. The table shows the
cost per file measured on a NAS share and how BeatNeat avoids it.

| Cost per file | Cause | What BeatNeat does |
|---|---|---|
| 1.37 s | `latest_blocking_apply_for_decision` (is this decision already used by a live or committed Apply?) would parse every file Apply event's payload, a cost that grows with every write | Index `ix_file_event_apply_decision` (migration 0064) on exactly the compared expression; the query names it with literal JSON paths: under a millisecond |
| 1.30 s | The insert trigger `trg_file_apply_single_live_decision` asks the same question when the intent is recorded | The same index; the trigger is unchanged |
| about 0.08 s | The reparse-point check of every component of five paths at each Apply and before every identity read (`exists()`, `is_symlink()` and `lstat()`: 140 attribute queries a file) | One `lstat` per component with the same outcome (89 queries a file) |
| about 0.04 s | Reading the verified backup's tags again for the preservation invariant right after the journal read them | The journal's snapshot is reused |
| about 0.2 s (preview and again at execute) and 0.1 s (identity capture) | Reading each file's plan (tags, rehearsal) and SHA-256 identity strictly one file at a time | Up to eight files read at once, used in the files' order (`application/batch_reads.ordered_reads`) |

> [!NOTE]
> Unchanged on purpose: the verified backup (per the backup strategy), the staged copy and its
> verification, the journal's durable events (each a separate commit, before the step it covers),
> the source re-hash before promotion, and the verification of the promoted file and of the
> projection.

`scripts/benchmark_bulk_writes.py` counts every file-system call of a bulk write per phase and
models a share's time from them.

<a id="multi-client-0754"></a>

### Several clients of one running server

The API server answers `GET /health` (process alive), `GET /v1/status/busy` (every operation in
flight with its effect and elapsed time, whether a write runs, the writer lease, the worker threads
in use) and `GET /v1/system/status` (schema revision through a read-only connection, the last
integrity check) on its event loop, without the database writer or any lock a write holds. A
client therefore tells "busy" from "down" even when every worker thread is occupied.

What answers during a Full Auto, Apply or repair batch:

| Operation | During a write batch |
|---|---|
| `GET /health`, `/v1/status/busy`, `/v1/system/status`, `system.activity` | Answer at once (event loop, no database writer, no lock) |
| Playback (`library.play`, `.stop`, `.pause`, `.resume`, `.status`), `plex.track.links` | Answer at once while worker threads are free (own engine; read-only inventory) |
| Read-only queries (inventory, Review, History, audits) | Run beside the write (SQLite WAL readers never wait) |
| A second write | Waits for the database (60 s busy timeout) and is refused by the exact source identity checks when it touches a file another write changed; Full Auto serializes its own writes |
| A write from another process | Refused while this server holds the writer lease (read-only until it stops) |
| A research operation (`library.process`, `library.deep_research`, `library.identify`, `library.fingerprint`, `library.provider_retries.run_due`) | Runs beside a media write when their files are disjoint ([`research_lane_concurrent`](settings/identification.md#setting-research-lane-concurrent), on); files a write is working on are skipped or refused (see [the research lane](#the-research-lane)) |

The server publishes its token and connection file (`automation_token_file_enabled`,
`automation_token_file`) and a playback-only token (`automation_playback_token_enabled`,
`automation_playback_token_file`; anything else answers 403 with it). The playback bridge retries a
call for `automation_client_retry_seconds` while the server restarts.

### Opening the database

An up-to-date database opens without running the migration chain or suspending its foreign keys.
The whole-database `PRAGMA foreign_key_check` (about 30 s warm on a 12 GB database) runs once,
after a migration was applied, or on request (`automation api --foreign-key-check`,
`automation mcp --foreign-key-check`), not at every start. A violation still refuses to open the
database. A migration that changes no row and no foreign key says so
(`FOREIGN_KEY_CHECK_AFTER = False`, as 0092 does), and a start that applies only such migrations
skips the check.

### One schema for every database (0092)

Some earlier revisions were tightened after a database had run them, so a database created at 0.6.x
kept their first texts. Revision `0092_schema_converge` gives every database the definitions a new
database has, character for character, and changes no row:

- the file journal's CHECK (its payload's Review candidate, `apply_authorized` and the payload
  check `mp3_cleaner_file_payload_valid`);
- its insert guard (the payload's JSON test and a file Apply's durable Review authority);
- its Undo parent guard;
- the compressed-payload trigger that repeats the CHECK;
- the spacing of `scan_roots`;
- `review_decisions`' constraints in name order (their order was a set's in every database).

A table's text changes with SQLite's documented procedure for a change that leaves the file format
alone. `PRAGMA quick_check` then proves the newer CHECK on every journal row inside the same
transaction, and any row it refuses rolls the whole migration back.

The journal's triggers from the first changed one on are created again in their order. A definition
the migration does not know stops it before anything is written.

### Every CHECK constraint in plain SQL (0094)

The file journal's CHECK was the only definition that called an application function
(`mp3_cleaner_file_payload_valid`), so a tool without BeatNeat's functions could not check or
copy the file. Revision `0094_plain_sql_checks` (0.8.36) removes exactly that test from the CHECK
(the same text-only procedure as 0092) and runs it, unchanged, in the journal's AFTER INSERT
trigger `trg_file_event_payload_valid`, after every plain-SQL condition: a payload it refuses is
still refused, and the journal's update guard lets no UPDATE bring a payload the insert did not
check. No row is read or changed.

### The audio-quality analysis runs beside writes

`library.audio_quality.analyze` is a cache-only research operation: it only reads files and writes
its cache, keyed by size and time. It therefore runs beside any media write, and no write waits for
it, even a tranche job, whose lane scope is every file because it names no paths (without this, the
analysis would wait for the whole tranche with "Waiting for the write lane (lane_conflict:
library.tranche.execute)"). A file whose size, time or file id changed while it was read is not
stored. With [`research_lane_concurrent`](settings/identification.md#setting-research-lane-concurrent) off, the lanes take
turns.

<a id="operation-runs-0778"></a>

## Operation runs and the research lane

A long operation does not depend on the client that started it: the server keeps the run, its
items and its result. Research and media writes run side by side when they name different files.

### Operation runs

Any operation can run asynchronously on the server (`operations.runs.submit`): the call answers at
once with a run id, and the server keeps the run, its items (the paths) and the operation's own
result, so the receipt of a long write survives the client. A run is admitted exactly as the direct
call would be (the writer lease, recovery and drain refuse it the same way; an execute needs its
preview's confirmation), and the operation does exactly what it does when called directly.

| Step | Rule |
|---|---|
| Progress | Each item's state (pending, running, completed, failed, skipped), stage and outcome; Full Auto records each track's receipt (metadata, filename and artwork operation ids, target path) as the track finishes |
| Stored | In the database (`operation_runs`, `operation_run_items`), written by one flusher thread in short transactions, never from the operation's own threads; the end of a run is stored before it leaves the activity registry |
| Client gone | Nothing changes; `operations.runs.get` reads it later |
| Server gone | The run is `interrupted` (startup recovery records it; a reader on the same computer reports it at once); a finished run never changes, so it is never reported as a success later |
| Cancel, pause | At the next safe boundary: between tracks for Full Auto, `library.process`, `library.deep_research`, `library.identify` and `plex.sync.execute`; between groups for `duplicates.auto_deduplicate.execute`; other operations stop only before they start |
| Resume | A paused run runs the items it has not finished (`library.process`: all its paths, finished work reused); Full Auto and `plex.sync.execute` need the confirmation of a new preview of those paths; an interrupted run resumes as a new run |
| Drain | A run counts like a write; `stop_runs` pauses every run at its next safe boundary (`stop_reason` `drain`) |
| Retention | [`operation_run_retention_days`](settings/automation.md#setting-operation-run-retention-days) (30) after it finished; paused runs until resumed or cancelled |

Runs that pause because their storage or Plex stopped answering, and how they resume, are in
[Storage outages and failure isolation](safety-gates.md#storage-outages-and-failure-isolation).

### The research lane

Research (`library.process`, `library.deep_research`, `library.identify`, `library.fingerprint`,
`library.provider_retries.run_due`) reads files, asks the providers and stores evidence; it never
writes a file. A media write changes files.

- With [`research_lane_concurrent`](settings/identification.md#setting-research-lane-concurrent) on (the default) the server
  runs a research operation beside a media write when the files they name are different.
- A file is never researched while it is written. A research call that names files a running write
  holds runs on the other files and reports the held ones (`skipped_lane_conflict`) for a later
  call ([`research_lane_conflict`](settings/identification.md#setting-research-lane-conflict) `skip_conflicting`, the
  default); with `refuse` it is refused with HTTP 409 `lane_conflict`. Otherwise the later of a
  research and a write on the same file is refused before it starts (HTTP 409 `lane_conflict`), and
  a run waits `queued` until the other has finished.
- An operation whose arguments do not name its files (an Undo by operation id, an album-cohort
  cover) counts as every file.
- With `research_lane_concurrent` off, research and media writes take turns: a call waiting for the
  other lane is refused (`lane_busy`), and a run waits `queued`.
- Both lanes share the provider rate limits (MusicBrainz one request per second for both) and the
  database's short transactions; `system.activity` shows both lanes.

### Draining the server while a long run is in flight

A tranche job's rest run can take many hours. `automation drain --stop-runs` pauses it between two
tracks, and the restarted API server resumes the runs a drain paused once it accepts writes
([`operation_runs_resume_after_restart`](settings/automation.md#setting-operation-runs-resume-after-restart);
[deploying while runs are in flight](../automation/servers-clients-and-runs.md#deploying-with-runs-0792)).

<a id="full-auto-plan-and-tranche-jobs-0782"></a>

## Full Auto's dry-run plan and tranche jobs

The dry-run plan says what Full Auto would do to each track without writing anything; a tranche job
writes a reviewed decisions document end to end. Together they let a group of up to 1,000 tracks be
planned, reviewed and written with the tool alone: the plan replaces hand-made tier lists of Full
Auto's checks, and the job keeps the orchestration, the hash checks and the state in the database.

### The dry-run plan

`library.full_auto.plan` (read-only, up to 1,000 tracks) says for each track what Full Auto would
do, from the deployed tool's own gates: the evidence tier, the route, the expected outcome and hold
reason, the fields written and kept, the candidate and release, the album artist, the filename and
the cover. It runs the code Full Auto's execute runs for the track's decision inside a database
rehearsal that is rolled back, so the plan cannot drift from the write, and nothing is written (no
file, no Plex, no provider request, no database row).

| Tier | Meaning |
|---|---|
| strong | Full Auto approves the research proposal on its own and writes every field it supports (route `full`) |
| moderate | Review shows a proposal; Full Auto writes it with locked fields (`album`, `catalog`), keeps the release (`identity`), follows an existing or reviewer's approval, or holds the track |
| hidden | Candidates exist but Review does not show them |
| none | No candidate |

- A plan item is **provisional** when Full Auto's preparation would research the track first, when
  the file changed since it was inventoried, or when a Plex fast path may leave the track as it is.
- Covers are not fetched: a reviewed cover is resolved when the track is written, and otherwise Full
  Auto's ranked cover is known only from a discovery the server remembers for the unchanged file.

### Tranche jobs

`library.tranche.execute` writes a reviewed decisions document end to end and keeps its state in
the database, so it resumes where it stopped and its per-item results and its receipt survive the
client and the server.

```mermaid
flowchart LR
    D["Decisions document<br/>(preview, confirmation_id)"] --> F["Freeze<br/>hash every file"]
    F --> P["Pilot<br/>write and verify"]
    P --> G{"Gate"}
    G -->|failed| S["Stop: gate_failed"]
    G -->|passed| B["The rest in<br/>planned batches"]
    B --> X["Plex step<br/>check, re-sync, audits"]
    X --> N["Finish<br/>deferred albums, cover retries,<br/>retry round"]
    N --> U["Unwritten check"]
    U --> R["One receipt"]
```

| Step | Rule | Governed by |
|---|---|---|
| Submission | `operations.runs.submit` refuses a `library.tranche.execute` run without a `confirmation_id` (a preview that listed problems returns none) before creating it; a wrong confirmation names the document's `document_sha256`. The preview lists other unfinished jobs that name the same tracks (`overlaps`, a warning) | — |
| Decisions | Each item names a track by its current or former path and a decision: automatic (Full Auto decides), candidate (a MusicBrainz release, never a research run's candidate id), values, keep or hold, with an optional reviewed cover. They become durable reviewer decisions, which survive renames and new research. A candidate decision whose candidate names no MusicBrainz release (a written twin, a Discogs proof, a `discogs-release-N` id) is recorded as the candidate's own values, the candidate kept as the decision's `evidence` (`converted_from: candidate`); `lock_title`, `lock_artist`, ... name the `title`, `artist`, ... locks | the document; `reviewer_decisions_in_full_auto` |
| Freeze | Every file is hashed; a file that changed since the review (`sha256`) is skipped, unless a recorded truncated-frame repair explains the change. A skipped file names the journaled write that changed it (`changed_by`, with its tranche) | — |
| Pilot | The items marked `pilot`, else up to the pilot size taken in turn from each decision kind (0: no pilot and no gate), are recorded, written and verified first | [`tranche_pilot_size`](settings/automation.md#setting-tranche-pilot-size) (40) |
| Verification | A pilot item passes when its decision was carried out, the written file reads back the written values, the reviewed cover was embedded and no album change was deferred. A candidate or values decision the file already carried out (its outcome is a `no_changes` one, such as `no_changes_plex_synchronized` with `artwork_choice_already_embedded`) is read back too: the decided values, and the file's front cover against the pin's SHA-256 or the bytes Full Auto found embedded (`artwork_choice_payload_sha256`). It passes as `already_as_decided` instead of failing as `decision_not_written`; only a real mismatch (`read_back_<field>`, `read_back_cover`) fails | — |
| Gate | More failed pilot items than the threshold stop the job (`gate_failed`); which problems count is `tranche_gate_counts` ([pilot gates](safety-gates.md#pilot-gates-what-counts-as-a-failure)). `continue_after_gate` accepts them, `stop_after_pilot` pauses after a passing gate | [`tranche_gate_max_failures`](settings/automation.md#setting-tranche-gate-max-failures) (0) |
| Batches | The pilot and the rest are written in batches the tool plans (`library.full_auto.batches`): an album's tracks and a recording's copies are never split and standing refusals are skipped. A job pauses or cancels between tracks or batches, and an item that has its outcome is never written again | [`full_auto_batch_size`](settings/automation.md#setting-full-auto-batch-size) (128) |
| Plex | Every written file is checked in Plex ([`plex.check`](plex-synchronization.md#plex-check-and-planned-batches-0782): the exact path, a renamed file's new item, multi-part items). With `plex_sync_mode` = `automatic` the files that differ are re-synchronized in paced batches and checked again; each row publishes only its allowed fields (a preserved release: title, artist, perhaps the date; a held row: its cover). Folders Plex never listed are diagnosed. The step then runs the post-write audits over what the job wrote (spelling splits, contradicting approved copies, placeholder dates; they never write) and reports them in the receipt; its contradictions audit compares only the songs of the job's files | `plex_sync_mode`, `plex_check_resync_*`, [`tranche_plex_rechecks`](settings/automation.md#setting-tranche-plex-rechecks), [`tranche_post_write_audits`](settings/automation.md#setting-tranche-post-write-audits) (`report`; `off`) |
| Finish | An album change deferred because its cover could not be fetched is written again; pending cover-only retries run; rows that failed or were refused for a transient reason are planned once more ([retry round](safety-gates.md#retrying-failed-rows)) | [`full_auto_reviewed_cover_retry`](settings/covers.md#setting-full-auto-reviewed-cover-retry), `tranche_retry_round` |
| Unwritten check | Every file the decisions did not write is hashed and compared with its frozen hash (unchanged, changed, missing) | — |
| Receipt | One receipt: counts by decision and outcome, the gate, Plex, finish, the unwritten check and the items that need attention. A written track with Full Auto's attention lists each reason (`full_auto_release_position_review`, `full_auto_artwork_retry`, ...) with its message (`full_auto_attention`). The receipt also carries the timing per step and per written track | — |

`tranche_pilot_size` and `tranche_gate_max_failures` are bound into a job when it is created
(`tranche_gate_counts` and `tranche_pilot_auto_continue` too, when not at their defaults); a
resumed job keeps them.

### Planned batches

Planned-batch operations (`library.full_auto.batches.*`, `library.duplicates.remove.batches.*`,
`library.recovery.restore.*`) take any number of files and plan their own batches, so a large job
never splits an album and never re-runs what a previous run refused for the same reason.

| Rule | Detail | Setting |
|---|---|---|
| An album is never split | Full Auto: the tracks of one album (folder and album tag; album artist and album tag unless Various Artists) and the copies of one recording (one fingerprint) are one component. Duplicates: the look-alike clusters and every track of each whole album they touch | [`full_auto_batch_size`](settings/automation.md#setting-full-auto-batch-size) (128), [`duplicates_batch_max_groups`](settings/automation.md#setting-duplicates-batch-max-groups) (256), [`duplicates_batch_max_files`](settings/automation.md#setting-duplicates-batch-max-files) (1,024) |
| Too large | A component beyond the operation's own limit (256 tracks, 256 groups / 1,024 files) is refused `component_too_large`, never split; a duplicates plan's component is instead split along its whole albums ([oversized components](duplicate-copies.md#production-fixes-0787)) | [`duplicates_batch_oversized`](settings/automation.md#setting-duplicates-batch-oversized), [`duplicates_batch_split_groups`](settings/automation.md#setting-duplicates-batch-split-groups) |
| Bound | Each batch is previewed when the plan is made; its confirmation is bound into the plan's; a batch that changed since is skipped (`batch_changed`) and the others run | — |
| Standing refusals | An item refused for the same reason last time, unchanged since, is skipped and listed; `retry_refused` takes it in | [`batch_skip_standing_refusals`](settings/automation.md#setting-batch-skip-standing-refusals), [`batch_refusal_memory_days`](settings/automation.md#setting-batch-refusal-memory-days) |
| Failure | A batch that fails with an error stops the run, or is recorded while the next runs | [`batch_failure_policy`](settings/automation.md#setting-batch-failure-policy) |
| Bulk restore | Every removal of a run (`run_ids`: duplicates, planned or Library Delete runs) or any number of removals with their albums, batches of whole folders, then a paced Plex re-sync | [`recovery_restore_batch_size`](settings/safety.md#setting-recovery-restore-batch-size), [`recovery_restore_whole_albums`](settings/safety.md#setting-recovery-restore-whole-albums), [`recovery_restore_plex_sync`](settings/safety.md#setting-recovery-restore-plex-sync) |

<a id="group-processing-0796-part-c"></a>
<a id="group-processing-0794-part-a"></a>

## Group processing at scale

Processing a library group by group means a dry-run plan, a review, then a tranche job of planned
Full Auto batches. This subsection covers where such a job spends its time and how that time is kept
short, how research runs beside the writes, and how you measure the tool's accuracy and the impact
of a changed rule. The timing reports, the stored covers and the SQLite work change no result; every
behavior change is a setting. How outages, pilot problems and failed rows are handled is in
[Storage outages and failure isolation](safety-gates.md#storage-outages-and-failure-isolation).

### Where the time goes

Every Full Auto batch reports its phase times in `timing`: `preview`, `recovery_wait` (with
`recovery_walks`), `transaction`, `artwork_fetch`, `decision`, `plex_inline`, `plex_tail`,
`lane_wait` and the SQL time.

- A planned run sums them per track; a tranche's receipt reports them per step and per written
  track, and keeps each batch's Plex sub-phases.
- A run's progress names the phase it has been blocked in.
- The `artwork_discovery` phase and `provider_wait_seconds` time what remains of cover discovery;
  the record step reports `record_seconds`.

### The Plex tail

After a batch writes, Plex needs time to scan the renamed files and settle, and the checks that
follow (the Plex tail) are a fixed cost per batch that is mostly waiting. These settings keep it
short:

| Setting | Default | What it does |
|---|---|---|
| [`tranche_plex_rechecks`](settings/automation.md#setting-tranche-plex-rechecks) | `plex_step` | A tranche's batches leave their delayed re-checks to the job's plex step, which waits out what is left of one settle delay after the batches' Plex verdict, resolves renamed files by path and compares every written file once (posters included), re-syncing what differs. `per_run` re-checks once after the last batch of each write, `per_batch` after every batch. Full Auto outside a tranche re-checks after each batch |
| [`plex_recheck_delay_seconds`](settings/plex.md#setting-plex-recheck-delay-seconds) | 45 (15-120) | The delay of the delayed re-check; the first delay counts from the lanes' verdict |
| [`plex_artist_wait`](settings/plex.md#setting-plex-artist-wait) | `follow_activity` | The wait after a sync refreshed Artist entries ends when Plex's activity list shows no scan of the library any more; `flag` waits for the library-wide busy flag, up to 300 s |
| [`plex_retry_kept_differences`](settings/plex.md#setting-plex-retry-kept-differences) | `once_per_batch` | A difference the batch's sync already tried to repair and Plex kept exactly as it was (an agent's artist name: "Harry Nilsson" for a file tagged "Nilsson") is not synchronized again by the same batch's regroup and delayed passes; it is reported once. `every_pass` repairs it again on every pass |
| [`plex_poster_upload`](settings/plex.md#setting-plex-poster-upload) | `once_per_album` | The first pass uploads one cover per Plex album (the album's canonical cover, as the later artwork stage chooses it); `per_track` uploads one per track |
| [`full_auto_plex_tail`](settings/automation.md#setting-full-auto-plex-tail) | `overlap_next_batch` | The next batch of a planned run writes while the earlier batch's Plex tail (the renamed lane, the regroup settle, the delayed re-checks, the playlist carry) finishes, when the two batches share no folder; one tail runs at a time. `blocking` finishes each batch's Plex work before the next one starts |

Renamed tracks' Plex edits run in parallel. In a simulation of a busy Plex with a 12-track batch,
the tail falls from 147 s to 32 s, and the tail plus the plex step from 171 s to 101 s.

### Covers and the record step

- **Pinned covers come from the store.** A cover a reviewer pinned by its exact bytes (`image_url`
  and `sha256`) is written from the verified copy the plan stored (its larger rendition when one
  exists; the plan stores it once per picture), with no new discovery
  ([`full_auto_reviewed_cover_resolution`](settings/covers.md#setting-full-auto-reviewed-cover-resolution)
  `store_first`). `discover_first` searches the providers again first, which costs several seconds
  per first-use provider pin.
- **The record step reads each stored cover once.** The reviewed-cover store keeps each picture's
  fingerprint in its index (a changed object is read, checked and fingerprinted again), the parsed
  index stays in memory while its file is unchanged, and a held discovery's previews are hashed
  once. Otherwise each decision's cover reference would read the index, decode-validate the stored
  image and decode it again (Cover Art Archive originals reach 25 MB). Example: 700 references to
  60 stored 1500 x 1500 covers take 0.07 s instead of 15.5 s.

### Fewer file reads and less SQLite

- **Identity reuse.** The confirmation preview of a Full Auto batch takes each file's SHA-256 and
  its tag-write rehearsal from the plan's preview when the file's size and modification time are
  unchanged ([`full_auto_preview_identity_reuse`](settings/automation.md#setting-full-auto-preview-identity-reuse)
  `size_mtime_memo`); `rehash` reads and rehearses every file again. The transaction still verifies
  the file's hash before it promotes a write. Without the reuse each written file is read 6-8 times
  over the network.
- **SQLite.** Full scans would cost about 0.3-1 s of SQLite per written track. Indexes serve the
  per-track scans (migration `0075_portable_guards_indexes`), spelling caches are single-flight,
  settings are read once per batch, statistics are refreshed (`PRAGMA optimize`), the refusal memory
  is a table (not a document rewritten after every plan), and the Plex path cache is written at most
  once a minute.

### Research beside the writes

- **Files a write holds.** A research call runs on the files no write holds and reports the held
  ones (`skipped_lane_conflict`;
  [`research_lane_conflict`](settings/identification.md#setting-research-lane-conflict)), so research chunks beside a
  tranche are not refused.
- **Known holds.** Forced research skips a copy whose recording (fingerprint or AcoustID recording)
  another copy's active reviewer hold already holds, unless the research resolver or the evidence
  changed since that hold (`skipped_known_hold`, `held_for`: "held for &lt;group&gt;: &lt;reason&gt;").
  [`research_skip_known_holds`](settings/identification.md#setting-research-skip-known-holds) `research_again` researches such
  copies like any other file. Why: about a fifth of holds repeat an earlier hold of the same song.
- **Lanes.** [`processing_lanes_deep_research`](settings/identification.md#setting-processing-lanes-deep-research) sets the
  number of Deep Research lanes; above 6 only with a MusicBrainz mirror, because more lanes only
  queue on musicbrainz.org.

### The tool's accuracy and a changed rule's impact

- **How often the tool alone would have been right.** `library.tranche.accuracy` (read-only)
  compares a tranche job's reviewed decisions with a `library.full_auto.plan` of its tracks made
  before the review (inline, or `plan_run_id`), row by row. Beside a fixed baseline of 46.1 % (how
  often reviewers kept research's lead candidate in an earlier review sample), it reports:
  - `tool_alone_share`: the eligible written rows, cover-only rows excepted, where the plan would
    have written the reviewed release or the same album, album artist and date;
  - the disagreements by category (`no_candidate`, `date_precision`, `same_album_other_release`,
    `single_vs_album`, `compilation_as_album`, `album_spelling`, `album_artist`, ...,
    `plan_wrote_reviewer_kept`, `plan_held_reviewer_wrote`, ...);
  - note tags and bounded items.
- **What a decided row depends on.** A tranche item carries `depends_on` (settings by key, open
  questions by any other text), `question` and `decided_by`. A stored setting entry records the
  setting's value when the row was decided and may name the rule (`rule`, the rule's name);
  documents written by earlier versions keep loading.
- **The impact of a change.** `library.ruling_impact.preview` (preview only) lists the decided rows
  of every tranche job that a changed setting (with the value about to be chosen, else its saved
  value), an open question or a deciding copy affects, with a follow-up tranche document of them
  (its `depends_on` lists setting keys). Rows written under a default that is later changed are
  found without searching by hand.

## Fingerprinting the library in one run

`library.fingerprint` takes 1-256 named files. `library.fingerprint.missing` fingerprints whatever
the library still lacks as one run instead of many calls:

- **Selection:** every current Library file never fingerprinted (`include_failed`: failed and
  blocked too), or the named `paths`, or the files below `roots`, leaving out
  [`fingerprint_skip_folders`](settings/identification.md#setting-fingerprint-skip-folders), at most `limit`; `count_only`
  only counts.
- **Execution:** chunks of [`fingerprint_run_chunk_size`](settings/identification.md#setting-fingerprint-run-chunk-size) with
  [`fingerprint_run_workers`](settings/identification.md#setting-fingerprint-run-workers) fpcalc processes. The run itself is
  in no lane; each chunk is admitted to the research lane as a `library.fingerprint` of exactly its
  paths, so writes of other files run beside it and a chunk that a running write names waits
  (`lane_waits`).
- **As an operation run** it stops between files and resumes by selecting the files still missing.

| Setting | Default | Choices |
|---|---|---|
| `fingerprint_skip_folders` | empty | folder names or folder paths |
| `fingerprint_run_chunk_size` | 256 | 16-1,000 files |
| `fingerprint_run_workers` | 8 | 1-8 |

<a id="bundled-sqlite-0795"></a>

## The bundled SQLite and its updates

BeatNeat ships a current SQLite library and keeps it current: it monitors SQLite's releases and,
by default, installs a newer bundled library for the next start while no write runs. The code is in
`db/sqlite_library.py` and `application/sqlite_updates.py`; the safety reasoning is in
[data-safety.md](../data-safety.md#bundled-sqlite-0795).

| What | Behavior | Setting |
|---|---|---|
| Which SQLite | The bundled pysqlite3 (pysqlite3 0.6.2 carries SQLite 3.54.1; Python 3.12.10's own is 3.49.1), chosen once per process before the first connection from `sqlite-library.json` beside the database (the environment variable `BEATNEAT_SQLITE_LIBRARY` overrides it). A bundled library that cannot be imported or fails its self-test (version at least 3.37.2, JSON1, a WAL database, deterministic functions, backup, read-only URIs) falls back to Python's own and says why. The database file needs no migration either way; a change applies after a restart | [`sqlite_library`](settings/updates.md#setting-sqlite-library) (`bundled`; `python`; machine-local) |
| Monitoring | sqlite.org's product data and PyPI's pysqlite3 index, paced by `update_check_schedule` with the update check's backoff (`sqlite-update-state.json`). The running version, the bundled package, the latest SQLite and package, an update staged for the next start and the notice appear in `system.status`, `system.capabilities`, `system.sqlite_status`, `system.update_status`, the desktop's Maintenance area and the activity strip's SQLite notice. Check SQLite Now, `system.sqlite_update_check` and `beatneat update-check --sqlite` check on request | [`sqlite_auto_update`](settings/updates.md#setting-sqlite-auto-update) |
| Updating | A source or uv installation installs a newer wheel beside the database (`sqlite-library/pysqlite3-<version>`: PyPI's file host only, size and SHA-256 equal to PyPI's, safe extraction, a self-test in a separate Python) only while no write runs; it is used from the next start and withdrawn when it fails or never confirms its start. An installer build announces it, and the release process upgrades the package (`scripts/check_sqlite_package.py`, run by the Windows build; CI warns when `uv.lock` is behind) | `sqlite_auto_update` (`automatic`; `notify` checks and announces only; `off` never checks) |
| The oldest SQLite supported | 3.37.2. A static scan keeps every SQL text within it. Database guards write literal messages (an expression as RAISE's message needs SQLite 3.47 or later); migration `0075_portable_guards_indexes` recreates the operation-run guard trigger of migration 0067 in existing databases | — |

<a id="update-checks-0772"></a>

## Update checks

BeatNeat asks GitHub for a newer release on a schedule as well as on request, and only ever
announces what it finds. You can also check by hand: Settings > Updates and diagnostics > Updates > Check for Verified Updates, `beatneat update-check` or `system.update_check`.

> [!IMPORTANT]
> Nothing is ever downloaded or installed automatically; opening the release page is your choice
> (Open Release Page). A newer pre-release is announced only (its verified release page, status
> `prerelease_available`), never with an installer.

### When a check runs and what it reports

| Rule | Governed by |
|---|---|
| When the desktop and the automation API server check on their own: never (`on_request`), once at each start (`startup`), at start when the last completed check is older than 24 hours and then every 24 hours while running (`daily`, the default), or the same with seven days (`weekly`). The desktop's first decision waits about 10 seconds after the window opens, the server's 30 seconds after it starts | [`update_check_schedule`](settings/updates.md#setting-update-check-schedule) (`daily`) |
| Which releases a check reports: the newest non-draft release by version from GitHub's newest releases (`/releases?per_page=20`, pre-releases included; the default, which also announces test builds), or only `/releases/latest` (final releases only) | [`update_check_releases`](settings/updates.md#setting-update-check-releases) (`prerelease`; `final`) |
| The desktop runs a due check in the background. While a job or a maintenance action runs (or Safe Mode is on) it waits and tries again in 5 minutes; a failure only changes the Maintenance status (no dialog); a newer release shows a notice in the activity strip and enables Open Release Page | `update_check_schedule` |
| The API server's scheduler is a daemon thread: it never takes the database writer lease, checks nothing while the server drains, and stops before the server exits | `update_check_schedule` |
| `system.update_status` (HTTP `GET /v1/system/update-status`, MCP `system_update_status`, `beatneat update-check --status`) reads the record without contacting GitHub. It reports `authenticated` (a GitHub token is configured; never the token), the result's `authenticated` (the check sent it) and the failure's `cause` | — |

### Safety invariants

- An installer is offered only for an immutable, final release whose exact Windows installer asset
  (`beatneat-<version>-setup.exe`) has a SHA-256 digest and a build attestation from this
  repository.
- A release page is linked only when GitHub names exactly this project's release page; versions are
  strict `x.y.z`.
- Responses are size-bounded: 256 KB for one release, 1.5 MB for the list, 512 KB for attestations.

### The record and retries

- One record per release channel holds the last attempt, the last completed check (scheduled or
  explicit, from any interface) and its result, and the consecutive failures, in
  `update-check-state.json` in the application's data folder. It is written atomically and shared
  by every process of the user. Each writer reads the current file under a short lock before
  updating its channel. A missing or unreadable file with no local history means "never checked".
  BeatNeat drops a stored result whose links do not match the project's exact forms.
- A failed check is retried after 15 minutes, doubling per consecutive failure to at most 6 hours,
  never before its regular time. One process never starts two scheduled checks within a minute.

### Privacy

Network privacy ([`online_lookup_enabled`](settings/identification.md#setting-online-lookup-enabled)) does not govern update
checks: it is the consent for music-provider lookups and is off by default. The update check
contacts only GitHub's API (`api.github.com`) and sends no library data: only the application
version in its User-Agent, and the GitHub token when one is configured. `update_check_schedule` =
`on_request` stops scheduled checks.

### An optional GitHub token

A check works without a token. A token raises GitHub's API rate limit and lets a check see
releases that GitHub does not show to an anonymous client. You store it like the Discogs token: in
the Windows Credential Manager, with only its keyring reference as the setting
[`github_credential_ref`](settings/updates.md#setting-github-credential-ref) (none by default; machine-local).

- **How it is sent.** Every check (the desktop's scheduled and explicit checks, the API server's
  scheduler, `system.update_check`, `beatneat update-check`) reads the token from the Credential
  Manager when it runs and sends `Authorization: Bearer <token>` on its requests to
  `api.github.com` only (an exact HTTPS host match; the attestation lookup is on that host too).
  The transport refuses every redirect and the client accepts an answer only from the URL it asked,
  so the token never follows a redirect.
- **A changed token.** Storing or removing the token (and saving) makes a scheduled check due at the
  next decision: a completed check whose `authenticated` differs from the current configuration no
  longer counts (plan reason `token_changed`).

**Failures.** Each failure below is retried with the backoff above, quietly in the desktop (the
status line names the cause), and a configured token is never replaced by an anonymous check.

| Answer | The check reports |
|---|---|
| HTTP 401 or 403 with the token | "The GitHub token was refused …; replace it" |
| HTTP 429, or a 403 with `X-RateLimit-Remaining: 0` or `Retry-After` | "GitHub's API rate limit was reached …" (without a token, it adds that a token raises the limit) |
| A token that cannot be read (the credential store is unavailable, no token stored for the reference, a value that is not a GitHub token) | That cause |
| HTTP 404 without a token | No release is visible on GitHub (none is published yet, or GitHub does not show the releases to an anonymous client); it suggests adding a fine-grained, read-only token for `DanTheRealMan/beatneat` |
| HTTP 404 with the token | The token lacks access to the repository (Contents: read-only), or no release is published |
| A token that works on a repository without a release | "No published release is available yet (checked with the GitHub token)" |

> [!CAUTION]
> The token is never shown, logged, written to settings, settings profiles (the reference is
> machine-local), the update-check state, diagnostics or crash reports, or returned by an interface;
> only the keyring reference is a setting.

## A scheduled database restore

A database restore scheduled with `maintenance.database.restore` (the terminal's
`database-restore`) is applied at the next start of the desktop or of an automation server
(`automation api`, `automation mcp`), before the database is opened, while no other live BeatNeat process holds the writer lease. Otherwise it is postponed and reported: the desktop's
notice, the server's stderr and `system.activity`'s `database_restore`. `automation restore-apply`
applies it with nothing running.

A compaction scheduled by Make the database smaller… (or `maintenance.database.compact` with
`at_next_start`, 0.8.36) is applied at the same starts, after a scheduled restore, only while no
other connection of any process has the database open: the start writes the smaller copy while
nothing can write, checks it (quick_check, the schema revision, every table's row count) and swaps
it in, keeping the previous file unchanged as `inventory-before-compaction-<time>.sqlite3`. Another
open connection or too little space on the database's drive (one smaller copy) postpones it; a
copy that fails its check is removed and the database kept.

Database backups, compacted copies and restores work on network (UNC) and mapped-drive paths; a
compacted copy's missing folder is created.

## The library statistics history

The charts of how the Library changes over time need history, so the process that writes the
database keeps snapshots of the Library's aggregate statistics (`library.statistics.*`). They are
counts, computed with SQL aggregates in well under a second, kept in the local database only.

| Decision | Behavior | Setting |
|---|---|---|
| When a snapshot is taken | The first look of each local day by the process that holds the writer lease and accepts writes (`daily`); after a completed scan (`after_scan`); once applied changes have been quiet for five minutes and no write runs, so a burst of applies is one snapshot (`after_apply`); on request (`manual`). A read-only, recovering or draining process, and Safe Mode, take none | No setting: the snapshots are what the charts need |
| What the Library is | The rows the Library lists: under the saved roots (every row when none is saved), not marked unavailable, not hidden | — |
| What changed | Counted from the append-only journals between two snapshots' marks: tag writes, moves and renames, covers, removals to the Recycle Bin or recovery, restores and undos; cumulated as `totals` | — |
| How long they are kept | Every snapshot for 90 days, then the last of each local day up to two years, then the last of each ISO week (`standard`, default); 30 days and a year (`compact`); all (`keep_all`) | [`library_statistics_retention`](settings/library.md#setting-library-statistics-retention) |

**[How BeatNeat works](../business-logic.md)** · Previous: [Safety gates](safety-gates.md) · Next: [Settings reference](../business-logic.md#settings-reference)
