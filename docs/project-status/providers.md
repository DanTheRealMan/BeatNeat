# Providers

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Database](database.md) · Next: [Packaging and CI](packaging-and-ci.md)

| Capability | Current behavior |
|---|---|
| Metadata providers | AcoustID and MusicBrainz (with an optional self-hosted mirror); Wikidata, Apple's public catalog, Deezer and Discogs (token) as original-album catalogs |
| AcoustID lookups | Uses the AcoustID user API key already stored for contributions with the AcoustID application API key. A missing user API key pauses new requests. Settings and automation status show whether the key is set. A refused application API key names the most common mix-up, or says when both rows hold the same key. |
| Chromaprint version | System status caches the selected executable's version and recommends an upgrade below 1.6.2. Local fingerprinting stays available. |
| AcoustID contributions | Opt-in, one strong manually approved fingerprint link per exact preview and confirmation. Uses your AcoustID user API key, records an append-only attempt and receipt, and leaves audio files untouched. |
| Artwork providers | Cover Art Archive, Apple, Deezer (`deezer_enabled`), Discogs, Wikimedia Commons (representative covers), local folder and sibling art, optional Plex posters, optional keyed fanart.tv, TheAudioDB, Last.fm and Brave Image Search |
| Rates and fairness | Per-provider limiters with fair caller turns, circuit breakers and coalescing |
| Credentials | OS-keyring references only; credentials never reach caches or logs |
| Privacy | Network privacy (`online_lookup_enabled`, off) governs normal lookup. The separately enabled AudD pilot sends only an individually approved excerpt of up to 10 seconds. |

<details>
<summary>Providers: finer rules</summary>

- **Rates.** `musicbrainz_requests_per_second` (1.0, at most 1.0), `deezer_requests_per_second` (2.0),
  `itunes_requests_per_second` (0.3), `acoustid_requests_per_second` (3.0),
  `provider_requests_per_second` (1.0, 0.1-3.0) for the others; Requests per second above 1.0 speeds
  only Brave Search; Discogs runs 60 requests per minute with a token and 25 anonymous, its limiter
  dropping to 0.4/s without a token. Shared limiters schedule by caller, interactive first and
  research and others by `provider_rate_research_share` (50 %), and count each caller's waits
  (`system.activity` `provider_limiters`).
- **MusicBrainz.**
  - Every lookup by id is shared through the cache and nothing is fetched twice; search answers
    cannot replace recording lookups (searches accept no `inc=` and carry no release-group first
    date, genres or each release's credit).
  - Lookups by fixed id are cached `musicbrainz_fixed_id_cache_days` (180) and a cache prune keeps
    them that long. 503 answers slow requests down (`musicbrainz_503_backoff` = `slow_down`);
    breakers use `breaker_failure_threshold` 2 and `breaker_max_cooldown_seconds` 300.
  - Shared caches: the official-editions browse (`release-group-official-editions-page:v2`) and
    `release-group-editions:v2` keep each track recording's first release date; one release-group
    search answer (`release-group-search-answer:v1`, case ignored; larger answers serve smaller
    limits); the act's singles browse (`artist-single-release-groups:v1`, at most two pages of 100
    per act, 30 days); the official first date (`release-group-official-first-date:v1`); the
    edition browse reads one page per 25 editions for at most three groups per track, cached 30
    days; the recording-search cache is `normalized-v4`.
  - Fanart.tv's MusicBrainz release-group lookup runs on the MusicBrainz client (its rate, breaker
    or the mirror).
- **Discogs.** The token reference `keyring:beatneat/discogs` (Settings > Identification and research > Online sources > Discogs catalog) also authenticates linked-release artwork; its MusicBrainz lookup uses MusicBrainz's
  quota and breaker; master tracklists are cached for at least 365 days; Discogs keyword search
  otherwise stays a user-opened aid.
- **Apple and Wikidata.** Apple evidence keeps a validated duration and a separate collection
  verification (versioned cache); Apple rejects clearly unrelated titles before parsing credits, and
  is not asked (no match, no request) for a blank title or artist, a term over 300 characters or a
  control character. Wikidata entity lookups use at most 256 ids per lookup in serial batches of 50
  with exact response-id validation, expand only consumed album-credit references and exclude
  unlabeled song hits; Wikidata keeps the explicit studio-album type (Q208569 via P7937/P31) and is
  not asked for a blank term or one over 500 characters. Independent providers keep each other's
  corroboration during deduplication, and an empty answer from one catalog cannot hide another's
  outage. A catalog that cannot be asked has no match and costs no request.
- **Lookup jobs.** Lookup identities over 128 characters are `sha256:<hex>` of the whole request
  (`provider_lookup_identity`); an open attempt whose job another attempt closed records its own
  outcome while the job keeps its terminal outcome; `enqueue_provider_lookup` re-queues a job with a
  new attempt whatever its last outcome; two concurrent attempts on one job (identical audio
  researched at once) leave the job with the first attempt's outcome.
- **Network bounds.** Body, header, DNS, retry, redirect and time limits are finite and fail closed;
  DNS-classified public addresses are pinned to the connection while hostname, TLS and SNI
  validation remain; unsafe or private-network destinations are refused; credentials are recursively
  excluded from caches and logs. The provider contract is in [providers.md](../providers.md).

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Database](database.md) · Next: [Packaging and CI](packaging-and-ci.md)
