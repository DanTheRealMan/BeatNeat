# Providers and network

**[Developer reference](../developer-reference.md)** · Previous: [Database, migrations and retention](database.md) · Next: [Tests and CI](tests-and-ci.md)

Gateways behind one bounded HTTPS transport, with per-provider rate limits, caches, breakers and
outage handling. The policy is in [`providers.md`](../providers.md).

## Saved keys

`providers/credential_entries.py` is the only code that reads or changes BeatNeat's entries in
the credential store. Provider keys (`providers/credentials.py`), the API tokens
(`automation/access.py`) and the plugin signing keys (`application/plugin_signing.py`) all use it.
New entries have the service `beatneat`; 0.9.0 and earlier used `mp3-cleaner`.

| Step | What happens | When it fails |
|---|---|---|
| Read | The current name, then the earlier one. A key found only there is copied, and the copy is read back. | An error is raised, never "no key". A copy that differs is removed, and the earlier entry stays in use. |
| Save | The current name first, then an existing earlier entry. | A refused save restores the previous key. An earlier entry that can't be updated is removed, or at least never read first. |
| Clear | The earlier name first, then the current one. | The error is shown and the current key stays. An old key never comes back. |

Each change holds `credentials.lock` in the data folder. The lock keeps a copy from landing on a
key that another process has just saved. It also covers the Windows backend of `keyring`, which
moves an entry when a second one is written to the same service. A read never waits for the lock.
The file is not created while the data folder is missing, because existing folders decide which
library opens.

A process that can't copy a key tries again only after a restart. Safe Mode saves nothing, so it
reads an earlier key without copying it.

**API tokens.** A server without a token stores a new one under the same lock, after looking
again, so two that start together use one token. When the store can't be read, the server makes a
token for that run only and stores nothing: the store may hold the token that other programs use.

**References.** Settings keep the reference they were saved with. `keyring_target` gives
`keyring:mp3-cleaner/plex` and `keyring:beatneat/plex` the same target, so compare targets, never
reference text.

**Names that stay.** Some identifiers keep the app's former name on purpose: the SQL functions in
database triggers, checks and indexes (`mp3_cleaner_…`), the schema names of settings profiles,
journals, manifests and other documents (such as `mp3-cleaner-library-manifest`), hash domains,
Plex's client identity, the container's paths, and the shipped migrations. So does the code that
recognizes an earlier installation: its commands, environment variables, data folder, shortcuts
and the `mp3_cleaner` import alias. Existing databases, exports, files and upgrades are matched by
these exact names, so a rename would break them. `scripts/rename_allowlist.toml` lists each one
with its reason.

## Reviewed AcoustID contributions

`automation/acoustid_contribution_operations.py` loads the current manual approval, its
completed identification run and strong direct AcoustID and MusicBrainz evidence with no competing
strong recording from that run. Preview verifies the saved fingerprint and duration with fpcalc,
captures the file SHA-256 and persists a ten-minute confirmation bound to the exact plan. Execute
rechecks the snapshot and settings and commits a single-use intent before calling AcoustID.
The two tables introduced by `0106_acoustid_contribution` hold digests, the approval and recording
identifiers, the duration and the submission outcome. Append-only triggers protect used previews
and their events. A database with submission history refuses downgrade past that revision.

The gateway uses the normal AcoustID limiter and bounded HTTPS transport. It posts the three
previewed values and the two credential-store keys to the fixed [AcoustID submission
endpoint](https://acoustid.org/webservice#submit). Replies, keys, paths, and copied fingerprints are
excluded from the network journal. The request never follows redirects or retries. A recorded
intent with an uncertain or missing outcome prevents another submission of that link. No general
operation run is offered because each confirmation covers one request.

<details>
<summary><strong>MusicBrainz classical movement evidence</strong></summary>

The recording work-credits lookup also keeps a work title, movement title and movement number
when the recording points to one performed work with a single parent relationship explicitly
marked as a movement. The number comes from the relationship's ordering key. Partial recordings,
medleys, conflicting parents and missing or malformed values supply no movement evidence.
Older cached composer credits remain readable. This uses the same recording lookup and cache.
The planners use only unexpired movement evidence keyed by the approved recording ID. Apply makes
no request for these fields. See the [MusicBrainz relationship documentation](https://musicbrainz.org/relationships/work-work).

</details>

<details>
<summary><strong>MusicBrainz performance credits</strong></summary>

When the existing work lookup fetches a recording, `providers/musicbrainz_works.py` saves its
[artist relationships](https://musicbrainz.org/relationships/artist-recording) and work links
in `performance_roles_v1` in the same `recording-work-credits:v1:` cache row. A single write
keeps both sets of credits and their expiry together. No extra request is made. Old entries still
supply composer and movement evidence, but a list of performer names cannot identify a conductor.

The recording ID must match. The reader checks relationship IDs, types, directions, linked IDs
and bounded text. It retains the six performance roles in order, with the artist's canonical
name, credited spelling, artist type when known, attributes and dates. It rejects incomplete
lists, more than 128 relationships or more than 32 attributes on a retained link. A digest
binds these values to the recording and the cache timestamps.

`cached_conductor(cache, recording_id, now=...)` reads only the cache. Its result distinguishes
four cases.

| Status | Meaning |
|---|---|
| `needs_research` | Evidence is missing, malformed, altered or out of date. |
| `unknown` | A complete response names no conductor. |
| `conflict` | More than one conductor or work, a qualified conductor, a partial credit, a medley or a partial performance needs review. |
| `ready` | One unqualified [conductor](https://musicbrainz.org/relationship/234670ce-5f22-4fd0-921b-ef1662695c5d) with an artist ID and canonical name. |

The result keeps the credited spelling separate. A recording can have a conductor without a
linked work (`has_work=False`). Calendar dates alone are allowed. A narrower span than the
performance dates, contradictory dates or a time range needs review. The caller must check
the recording approval and any preferred library spelling separately.

</details>

<details>
<summary><strong>Original-album search terms</strong></summary>

Apple's and Wikidata's `search_original_albums` return no match for a term they cannot take.

</details>

<details>
<summary><strong>Wikidata entity lookups</strong></summary>

- Entity lookups use at most 256 IDs (`_MAX_ENTITY_LOOKUP_IDS`) in serial batches of 50
  (`_MAX_ENTITY_REQUEST_IDS`, the endpoint's limit), with exact response-ID validation and the
  usual cancellation, rate and transport policy (`providers/wikidata.py`).
- Nested expansion does not follow artist/genre biographies; only consumed album credits expand
  one extra level.
- Unlabeled songs are excluded as non-evidence, so an unrelated unlabeled song cannot poison a
  search. Required artist/album labels and eligible Apple fields fail closed; an unrelated Apple
  result (for example a nonmatching title with a very long unrelated artist credit) is rejected
  without failing the search.

</details>

<details>
<summary><strong>Wikidata performer-album ownership</strong></summary>

- A song's P175 performers and P13602 source albums are never combined as a Cartesian product:
  every album must have non-deprecated P175 performer IDs wholly within the matched song's performer
  IDs, and explicit P175 relationship qualifiers must also agree.
- Missing or ambiguous ownership is not inferred from dates or album names.
- The normalized Wikidata cache (v5) persists `performer_album_verified`; older cache entries and
  automatic proposals stamped before `original-album verification v18` cannot regain authority by
  carrying a MusicBrainz group ID.
- `musicbrainz_classification_verified` is set only after an actual successful classification, not
  from the Wikidata link or a retained outage result.
- Manual and Keep Current protections apply upstream.

</details>

<details>
<summary><strong>Reviewer URL providers</strong></summary>

`reviewer_url_provider` accepts a reviewer image URL over HTTPS only for the providers in
`artwork_policy.REVIEWER_URL_PROVIDERS` (Cover Art Archive, Apple, Deezer, Discogs), each with its
existing redirect policy; a local file goes through the `reviewer_file` provider
(`ReviewerImageFileClient`). See "Reviewer image sources" under [Artwork](artwork.md).

</details>

<details>
<summary><strong>Plex reads</strong></summary>

Plex container reads retry through `PlexReadRetry`; commands and uploads never retry. See
[Plex](plex.md)
"Plex read retry".

</details>

<details>
<summary><strong>Per-provider rates and the fixed-id cache</strong></summary>

- `application/provider_runtime.musicbrainz_rate` / `deezer_rate` / `itunes_rate` /
  `acoustid_rate` read `musicbrainz_requests_per_second` (default 1.0, at most 1.0),
  `deezer_requests_per_second` (2.0, at most 2.0), `itunes_requests_per_second` (0.3, at most 2.0)
  and `acoustid_requests_per_second` (3.0, at most 3.0).
- `musicbrainz_fixed_id_cache_days` (default 180) is read by
  `provider_runtime.musicbrainz_fixed_id_cache_days`; `MusicBrainzGateway(fixed_id_cache_days=)`
  (default `SAME_AS_CACHE_DAYS`) and `FIXED_ID_CACHE_KEY_PREFIXES` mark lookups by a fixed id;
  `ProviderCacheRepository.prune_older_than(keep=)` and
  `CacheMaintenanceService.prune(fixed_id_retention_days=)` retain them longer.
- Desktop `ui/provider_rate_settings.py`.

</details>

<details>
<summary><strong>HTTP client details</strong></summary>

- `providers/http.py`: `ProviderHttpError(rate_limited=)`, set by `JsonHttpClient` from
  `_rate_limited(response)` (headers only); `JsonHttpClient.request_json_array` shares the retry
  loop `_request_uncoalesced` with a decoder.
- `ProviderDeadlineError` records when a request or download reached its time limit. It remains
  a non-retryable network failure. Credential tests and media server checks use the exception
  type to recognize it even when the message changes. User cancellation stays separate.
- `providers/credentials.py`: `delete_keyring_secret(reference)`,
  `github_reference_problem(reference)`, `looks_like_github_token(value)`.

</details>

<details>
<summary><strong>A provider that stops answering</strong></summary>

- `providers/presence.py`: `ProviderPresence.ask` counts refusals in the provider cache and raises
  `ProviderAwayError` once a provider is away. `JsonHttpClient(ask_through=…)` sends each JSON request
  through it, outside the circuit breaker and inside the coalescer.
- `provider_runtime.deezer_http_client` builds the client of all three Deezer gateways, and
  `deezer_silence` reads the record for Settings and `system.status`.
- `CombinedOriginalAlbumGateway` skips a catalog that is away. `ArtworkSourceOutcome.of_failure`
  records it as `away`, which `discovery_completeness` doesn't count.
- Test: `tests/unit/providers/test_v0910_presence.py`,
  `tests/unit/application/test_v0910_deezer_away.py`.

</details>

<details>
<summary><strong>Representative-cover providers</strong></summary>

- `providers/wikimedia.py`: `WikimediaCommonsGateway.search_images` / `file_images`,
  `license_class`, `license_allowed`, `WIKIMEDIA_IMAGE_POLICY` (the `upload` and `thumb` hosts
  under `/wikipedia/commons/`; the API's `utm_*` query is dropped).
- `providers/generated_cover.py`: `GeneratedCoverSpec` with its canonical
  `mp3gen:text-cover/v1/<base64url JSON>` address, `render_generated_cover`,
  `GeneratedCoverImageClient`.
- `providers/representative_sources.py`: `DeezerArtistGateway`, `DiscogsArtistImageGateway`,
  `MusicBrainzArtistGateway`, `artist_key`. `WikidataGateway.entity_image_files` (P18).
- Test: `tests/unit/providers/test_v0786_representative_providers.py`.

</details>

<details>
<summary><strong>Discogs releases and MusicBrainz work credits</strong></summary>

- `providers/discogs_release.py`: `DiscogsReleaseGateway.master` / `.release`, cached as
  `master-facts:v1:<id>` / `release-facts:v1:<id>` for 365 days; falls back to the older
  `master-tracklist:v1:<id>` cache entry without fetching; sends the token only as the
  Authorization header; `discogs_proof_images` for artwork.
- `providers/musicbrainz_works.py`: `MusicBrainzWorkCreditsGateway.work_credits`
  (`recording-work-credits:v1:<id>`).

</details>

<details>
<summary><strong>MusicBrainz recording disambiguation</strong></summary>

- `MusicBrainzRecording.disambiguation` is parsed leniently and kept in the normalized cache
  payload when present; the cache key does not change.

</details>

<details>
<summary><strong>Fair limiter turns</strong></summary>

- `providers/http.py`: `RateLimiter` keeps its interval but takes turns through `FairTurns` under
  a `Condition`: interactive first; stride scheduling of `research` against the shared
  `discovery` / `other` by `research_share()`; FIFO within a kind; an idle kind rejoins level. It
  counts `_CallerWaits` (`statistics()`).
- The caller is `limiter_caller_of(is_cancelled)`: an `ObservedCancellation(..., caller=)` (the
  Deep Research watchdog: `research`; `tagged_cancellation`), else the thread's
  `limiter_caller_scope`, else `other`.
- Tagged callers: `LibraryProcessingService.process` (`_ResearchCancellation`), artwork
  discovery's `source_cancelled` (discovery unless named), representative discovery, the
  desktop's `CoverArtMetadataWorker` (interactive), `discover_artwork` (interactive scope),
  `discover_artwork_many` lanes (discovery, override), `discover_representative_artwork`
  (interactive).
- `set_research_share` is called by `musicbrainz_http_client` and `AutomationService._settings`
  (setting `provider_rate_research_share`); `provider_runtime.shared_limiter_statistics()` feeds
  `system.activity` `provider_limiters`.

</details>

<details>
<summary><strong>Service-unavailable slow-down and breaker policy</strong></summary>

- `RateLimiter.record_service_unavailable` and `JsonHttpClient(slow_down_on_service_unavailable=)`
  slow a provider down after HTTP 503 (setting `musicbrainz_503_backoff`).
- `ProviderCircuitBreaker.set_policy` and `provider_runtime.configure_shared_providers` apply
  `breaker_failure_threshold` and `breaker_max_cooldown_seconds`.

</details>

<details>
<summary><strong>MusicBrainz gateways and caches</strong></summary>

- `providers/musicbrainz_artist_profile.py` (`MusicBrainzArtistProfileGateway`; cache prefixes
  `artist-profile:v1:`, `artist-catalog-titles:v1:`, `artist-credit:v1:<entity>:<id>`), built by
  `provider_runtime.create_musicbrainz_artist_profile_gateway` and reached through
  `AutomationService._musicbrainz_artist_profiles`, which tests replace.
  0.9.8: `aliases(artist_id)` reads one artist's aliases with their locales (cache
  `artist-aliases:v1:<id>`, fixed-ID cache days) for artist names in your own alphabet. The pure
  rules live in `domain/artist_alphabet.py` (alphabets, the primary alias of a language, the
  order against Plex in `ALPHABET_BEFORE_PLEX`), the cached names and the Full Auto rule in
  `application/artist_alphabet.py`, the cache reads and the lookup consent in
  `db/artist_alphabet.py`, and the counted, confirmed lookup in
  `automation/artist_alphabet_operations.py`. The library names to look up and the evidence of
  the library's names are saved in the provider cache (`artist-alphabet`, `library-names:v1`),
  the files confirmed conversions wrote in `converted:v1` (by written name: artist ID, original
  name, inventory record IDs, and the `normalize_path` keys older records hold alone; a file
  matches by its record, by its path only in an older record without IDs); no migration.
  No prune deletes `artist-aliases:v1:` answers or `artist-alphabet` records
  (`db/repositories.PRUNE_KEPT_KEYS`, `PRUNE_EXEMPT_PROVIDERS`). The evidence is per file
  (`application/artist_alphabet.name_evidence`), and with the setting off only those recorded
  files that still hold the written name are planned back (`restore_plans`, `add_restores`,
  `ArtistNameModel.restore`). A pair stands only when
  `domain/artist_alphabet.guard_pairs` allows it, and an approval narrows the pairs to its
  candidate's MusicBrainz artists (`db/artist_alphabet.candidate_artist_ids`,
  `application/artist_alphabet.for_candidate`). An aliases answer past its cache days stays in
  effect until a lookup refreshes it; an answer for a merged artist is kept with `merged_into`.
- `providers/musicbrainz_track_credits.py` (`MusicBrainzReleaseCreditsGateway`, cache
  `release-track-credits:v1:<id>`).

</details>

<details>
<summary><strong>Other gateways</strong></summary>

- `providers/wikidata.py`: film entities carry `album_kind` `film`;
  `WikidataGateway.source_first_year`.
- `DeezerArtistGateway.artists`; `provider_runtime.create_discogs_release_gateway`.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Database, migrations and retention](database.md) · Next: [Tests and CI](tests-and-ci.md)
