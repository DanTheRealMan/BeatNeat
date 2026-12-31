# Providers

This page describes every online service BeatNeat can ask for music metadata and cover art:
what each one receives, whether it needs a key, how fast it may be asked, and how its answers are
checked before they reach Review. Read the overview to see what leaves your computer and what you
need to set up; the provider sections are the reference for each service; the last part,
[Hosting MusicBrainz locally](#hosting-musicbrainz-locally), is a step-by-step guide for advanced
users who want to run their own MusicBrainz mirror.

> [!IMPORTANT]
> Music lookups require **Settings > Identification and research > Online sources > Network privacy**
> (off by default). A configured mirror's health check, media servers, AI services and updates
> have [separate controls](privacy.md#network-behavior). A failed provider never discards another
> provider's valid results, and no provider result bypasses Review confirmation.

## Contents

- [Overview](#overview)
  - [Providers at a glance](#providers-at-a-glance)
  - [Rates, cache and circuit breakers](#rates-cache-and-circuit-breakers)
  - [Credentials](#credentials)
  - [The update check is not a provider](#the-update-check-is-not-a-provider)
  - [The Assistant's AI providers](#the-assistants-ai-providers)
  - [AI evidence: the research report and cover reading](#ai-evidence-the-research-report-and-cover-reading)
- [AcoustID](#acoustid)
- [MusicBrainz](#musicbrainz)
- [Structured original-album research](#structured-original-album-research)
- [Cover Art Archive](#cover-art-archive)
- [Additional album-art sources](#additional-album-art-sources)
- [Representative covers](#representative-covers)
- [Discogs](#discogs)
- [Apple public catalog](#apple-public-catalog)
- [Evidence for hard tracks](#evidence-for-hard-tracks)
- [Image transport and validation](#image-transport-and-validation)
- [External search links](#external-search-links)
- [Hosting MusicBrainz locally](#hosting-musicbrainz-locally)
- [Related documentation](#related-documentation)

## Overview

Every provider request passes a normalized cache, request coalescing, a per-provider rate limiter
capped at the provider's ceiling, and a shared circuit breaker. The complete table of hosts,
credentials, ceilings, timeouts and governing settings is in
[How BeatNeat works](business-logic/operations-providers-and-performance.md#providers-rate-limits-and-resilience).

### Providers at a glance

| Provider | Used for | Credential | Ceiling (requests/s) | Rate setting (default) |
|---|---|---|---|---|
| [AcoustID](#acoustid) | fingerprint lookup and optional reviewed contribution | AcoustID application API key and AcoustID user API key | 3 | AcoustID requests per second (`acoustid_requests_per_second`, 3.0) |
| [MusicBrainz](#musicbrainz) | recordings, releases, release groups, dates, credits, genres; editions and links for artwork | none | 1 (a mirror: 1-50) | MusicBrainz requests per second (`musicbrainz_requests_per_second`, 1.0); a mirror: `musicbrainz_mirror_requests_per_second` (10) |
| Wikidata ([original-album research](#structured-original-album-research)) | structured original-album statements; representative cover images | none | 1 | Requests per second (`provider_requests_per_second`, 1.0) |
| Wikidata ([Review release evidence](#wikidata-release-evidence)) | structured release type, title and sourced performer statements | none | 1 shared | Requests per second (`provider_requests_per_second`, 1.0) |
| [Apple public catalog](#apple-public-catalog) (iTunes) | original-album search, album artwork | none | 2 | Apple requests per second (`itunes_requests_per_second`, 0.3) |
| Deezer ([album-art sources](#additional-album-art-sources)) | album artwork, representative covers | none | 2 | Deezer requests per second (`deezer_requests_per_second`, 2.0) |
| [Cover Art Archive](#cover-art-archive) | release and release-group covers | none | 1 | Requests per second (`provider_requests_per_second`, 1.0) |
| [Discogs](#discogs) | exact linked-release artwork (no token); keyword artwork searches, master search and release proof (token) | personal access token for the searches | 1 with a token, 0.4 without | Requests per second (`provider_requests_per_second`, 1.0) |
| Wikimedia Commons ([representative covers](#representative-covers)) | freely licensed artist images | none | 1 | none |
| [Last.fm](#optional-keyed-sources) | optional album artwork, off by default | your own API key and active Last.fm Pro account | 1 | Requests per second (`provider_requests_per_second`, 1.0) |
| Fanart.tv, TheAudioDB ([optional sources](#optional-keyed-sources)) | optional album artwork, off by default | an API key each | 1 | Requests per second (`provider_requests_per_second`, 1.0) |
| Brave Image Search ([optional sources](#optional-keyed-sources)) | optional broad artwork fallback, off by default | Brave API key | 2 | Requests per second (`provider_requests_per_second`, 1.0) |
| Artwork image previews | downloading candidate images | none | 2 per client (fixed) | none |
| Store song searches, Live Music Archive, LRCLIB ([hard tracks](#evidence-for-hard-tracks)) | evidence for low-confidence proposals, each off by default | none | Apple 0.34, archive 1, LRCLIB 0.75 | none (fixed) |

### Rates, cache and circuit breakers

- **Per-provider rates.** MusicBrainz, Apple, Deezer and AcoustID each have their own rate setting,
  bounded by their ceiling. Every other provider runs at **Requests per second**
  (`provider_requests_per_second`, default 1.0, 0.1-3.0) capped by its own ceiling, so a value
  above 1.0 speeds up only Brave Image Search.
- **One limiter per process.** Each limiter is shared by every lane and caller in the process, so
  parallel research does not raise the configured request-start rate. **Research share of provider
  rates** (`provider_rate_research_share`, 50 %, 10-90) decides how much of a provider's rate batch
  research gets while other callers (artwork discovery, representative and cover searches, other
  operations) wait for the same provider: 50 lets them take turns, 80 gives research four of every
  five requests, 20 gives the others four of every five. A request a person waits for (a single
  interactive search) goes first. `system.activity` reports each caller's wait
  (`provider_limiters`).
- **Cache.** Normalized answers are cached for **Cache retention** (`cache_ttl_days`, 30 days,
  1-3,650, or Unlimited). A MusicBrainz lookup by a fixed id (a recording, a release group's
  editions, dates, tracklists) is kept for **MusicBrainz id lookups kept**
  (`musicbrainz_fixed_id_cache_days`, 180 days), because such an entity rarely changes; searches
  keep the cache retention. With Unlimited retention neither expires.
- **Circuit breakers.** Each provider has a shared circuit breaker. **Provider breaker threshold**
  (`breaker_failure_threshold`, 2, 1-10) consecutive retryable failures (HTTP 429, 5xx, network)
  open it; its cooldown starts at 45 s and doubles up to **Provider breaker cooldown limit**
  (`breaker_max_cooldown_seconds`, 300 s, 60-1,800); a probe closes it, and its state survives
  restarts.
- **MusicBrainz HTTP 503.** With **MusicBrainz HTTP 503** (`musicbrainz_503_backoff`) on
  `slow_down` (the default), a 503 from musicbrainz.org halves the MusicBrainz request rate for
  60 s, after which the rate climbs back, before a failure counts toward the breaker; `breaker`
  counts every 503 toward the breaker at once.
- **A busy mirror.** A self-hosted mirror's answer of HTTP 503 or 504 (its
  search index ran out of time on cold caches) is asked the mirror again after 2, 4, 8 ...
  seconds, or its Retry-After, at most 30 s each, before it counts toward the breaker
  (`musicbrainz_mirror_busy_retries`, 3, 0-8). musicbrainz.org itself is never asked again this
  way.
- **Bounded browses.** One MusicBrainz browse (a release group's editions
  with their tracks, a recording's releases, an act's singles) may take at most
  `musicbrainz_browse_time_limit_seconds` (60 s, 10-600) in all, its answer included; past it the
  browse is a slow answer: not retried, never counted toward a breaker, and from a mirror it goes
  to the mirror's fallback. From a mirror, a release group's editions are browsed 10 a page
  instead of 25.
- **Retry queue.** A track whose provider work failed temporarily is shown as **Provider Retry
  Queued** with its next eligible time, retried after 30 s and then at doubling intervals up to
  6 hours, instead of being reported as "no match".

### Credentials

Keys and tokens are never stored in the settings. Each one lives in the operating system's
credential store (Windows Credential Manager) behind a keyring reference such as
`keyring:beatneat/acoustid`, and the settings hold only that reference
(`acoustid_credential_ref`, `discogs_credential_ref`, `fanarttv_credential_ref`,
`theaudiodb_credential_ref`, `lastfm_credential_ref`, `brave_search_credential_ref`,
`github_credential_ref`). The references are machine-local: settings profiles neither export nor
import them. See [Privacy](privacy.md) for how credentials are handled.

**A rejected key.** When a provider refuses the key itself (AcoustID's
"invalid API key", error 4, 6 or 17, or HTTP 401/403; Discogs HTTP 401, or 403 without rate-limit
headers; Plex HTTP 401), BeatNeat records which provider refused it, when and why (never the
key: the pause compares a keyed hash held in memory only), pauses that provider's requests
until the key changes, and reports it in `system.status` (`provider_credentials`) and as a desktop
banner with a button to the key's setting. Storing a new key through Settings, or any successful
request, ends the rejection. AcoustID lookups it refused stay retryable: the next
`library.process` asks again once the key works.

### The update check is not a provider

The check for a new BeatNeat version contacts only GitHub's API (`api.github.com`), sends no library
data and follows its own setting (**Settings > Updates and diagnostics > Updates > Update checks**, daily by default; see
[How BeatNeat works](business-logic.md)), not Network privacy. GitHub answers anonymous checks
for a public repository. An optional GitHub token (**Settings > Updates and diagnostics > Updates > GitHub token**, `github_credential_ref`, a fine-grained read-only token for `DanTheRealMan/beatneat`
kept in the Windows Credential Manager like the Discogs token) is needed only when GitHub does not
show the repository to an anonymous client, for example while it is private; it is sent to
`api.github.com` only.

### The Assistant's AI providers

The Assistant side panel (see the [user guide](user-guide/the-assistant.md)) is not a music
provider either: it follows its own settings (Settings > AI providers > Assistant), not Network
privacy. It sends your question only after you choose a provider and confirm the privacy choice.
Setup can also check for local models, and **Test** sends a fixed question. Its
clients (`providers/assistant_clients.py`) use the same bounded transport as the providers
(proxies ignored, addresses resolved and pinned, redirects refused, responses bounded), never
retry, wait at most 60 seconds without data and 180 seconds in all, and stop at once when the user
stops an answer.

| Provider | Endpoint | Key | Notes |
|---|---|---|---|
| Claude (Anthropic) | `https://api.anthropic.com/v1/messages` (public HTTPS only), `anthropic-version: 2026-10-21` | Required: **Store key…**, sent as `x-api-key` | Claude Sonnet 5.5 (default), Opus 5.5 or Haiku 5.5; streamed answers, adaptive thinking (the models' default) at effort `medium`, at most 16,000 output tokens per call, prompt caching; Sonnet and Opus requests opt into Anthropic's server-side refusal fallback (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`). Anthropic's terms and usage policies apply. |
| OpenAI-compatible endpoint | `<endpoint>/chat/completions`; `https://`, or `http://` on this computer | Optional: **Store key…**, sent as `Authorization: Bearer` | Any server that speaks OpenAI's chat completions with streaming and tool calls; usage is read from `stream_options.include_usage` when the server reports it. |
| Ollama | `<endpoint>/api/chat`, by default `http://127.0.0.1:11434` | None | A model on this computer (or an `https://` server); at most 8,192 output tokens per call. |
| OpenAI | `https://api.openai.com/v1/chat/completions` | [OpenAI platform](https://platform.openai.com/api-keys) | Assistant, cited research and cover reading. Default `gpt-5.4-mini`. |
| Grok | `https://api.x.ai/v1/responses` | [xAI console](https://console.x.ai/) | Assistant and cover reading. Default `grok-4.7`. |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` | [Google AI Studio](https://aistudio.google.com/apikey) | Assistant and cover reading. Default `gemini-3.5-flash-lite`. |
| LM Studio | `http://localhost:1234/v1/chat/completions` by default | None | Start the developer server and load a model. The default `google/gemma-4-e4b` supports tool calls and vision. Local report answers are hints. |

Choose a cloud provider in **Settings > AI providers > Assistant** and select
**Store key…**. Evidence runs use the same key even when the Assistant is off. Get a Claude
key in the [Claude Console](https://platform.claude.com/). For a local model, copy the ID
shown by the server if it differs from the default. Ollama's [model library](https://ollama.com/library)
lists vision and tool-calling support.

What each question sends is in [Privacy](privacy.md#the-assistant); what the Assistant may do with
the answers (read, and offer proposals the user starts, nothing more) is in
[Data safety](data-safety.md#the-assistant).

### AI evidence: the research report and cover reading

The AI research report (`ai_research_report_provider`) and cover image reading
(`ai_cover_reading_provider`) reuse the Assistant's clients and transport
(`providers/ai_evidence_clients.py` on `providers/assistant_clients.py`): the same bounded
transport, no automatic retry and one stored key for each cloud provider. Both are off by default and both are
evidence only.

| Provider | Request | Notes |
|---|---|---|
| Claude, research report | `POST https://api.anthropic.com/v1/messages`, `anthropic-version: 2026-10-21`, the Assistant's stored key | Anthropic's server-side web search: `web_search_20260209` (dynamic filtering) on Claude Opus 5.5 and Sonnet 5.5, `web_search_20250305` on Claude Haiku 5.5, `max_uses` = `ai_research_report_searches_per_track`. Adaptive thinking (the models' default; never a thinking budget) at effort `medium`, at most 16,000 output tokens, streamed; a `pause_turn` is continued with the paused answer sent back unchanged, at most three times. Opus and Sonnet opt into the server-side refusal fallback. At most 420 seconds in all. |
| Claude, cover reading | the same endpoint | The picture as a base64 image block (JPEG, at most 1,024 pixels), structured outputs (`output_config.format`, a JSON Schema), effort `low`, at most 8,000 output tokens, 240 seconds in all. |
| Ollama, both | `<ai_evidence_ollama_url>/api/chat`, by default `http://127.0.0.1:11434` | `format` set to the answer's JSON Schema; a cover goes in the message's `images`. No web access: a report's sources are dropped, so Review shows its answer as a hint and research never counts it. |
| OpenAI, both | `POST https://api.openai.com/v1/responses` | Research uses `web_search` and the configured call limit. Verified citations appear in Review. Cover reading uses inline JPEG and a JSON schema. |
| Grok, both | `POST https://api.x.ai/v1/responses` | Research uses hosted web search and provider-returned citations. Cover reading uses inline JPEG and a JSON schema. |
| Gemini, cover reading | `POST .../v1beta/models/{model}:generateContent` | Inline JPEG and a JSON schema. |
| Gemini, one-time research in Review | Same Gemini endpoint | `googleSearch` returns the grounded answer, source links and Search Suggestions. |
| LM Studio, both | `<ai_evidence_lm_studio_url>/chat/completions` | Loopback only. Load a vision model for cover reading. Reports provide uncited hints. |
| Custom OpenAI-compatible endpoint, both | `<assistant_endpoint_url>/chat/completions` | Choose an evidence model. Reports provide uncited hints. Cover reading needs a vision model. |

The price table was checked November 22, 2026. Figures are USD per million input and output tokens.

Review labels citations from `deezer.com`, its subdomains and `dzr.page.link` as **not used
(Deezer)**. A report that only cites those addresses is an uncited hint. Other verified citations
in a mixed report can still count as evidence.

| Model | Input | Output | Search calls |
|---|---:|---:|---:|
| [Claude Sonnet 5.5](https://platform.claude.com/docs/en/about-claude/pricing) | $2.00 | $10.00 | $0.01 each |
| Claude Opus 5.5 | $4.00 | $20.00 | $0.01 each |
| Claude Haiku 5.5 | $0.10 | $0.50 | $0.01 each |
| [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini) | $0.75 | $4.50 | $0.01 each |
| [Grok 4.7](https://docs.x.ai/developers/models/grok-4.7) | $2.00 | $6.00 | $0.005 each |
| [Gemini 3.5 Flash-Lite](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) | $0.30 | $2.50 | $0.014 per query above the shared allowance |

Haiku rates above 100,000 input tokens are $0.50 and $2.50. The app uses discounted cached
token rates when the API reports them. It refuses an unpriced model for a named cloud provider.

Before a Grok research request, BeatNeat estimates the cost of input, output, reasoning and
searches and checks the remaining track, run and monthly budgets. Grok reports the actual charge
after the request, so a limit can be passed by part of one request. The run records the charge and
stops as soon as a limit is reached. [xAI pricing](https://docs.x.ai/developers/pricing) ·
[xAI cost reporting](https://docs.x.ai/developers/cost-tracking)

Gemini research is opt-in through **AI report provider**. An explicit **Ask Gemini** action in
Review sends the selected track's configured facts. **View Gemini result** opens a one-time page
with the answer, source links and Google's original Search Suggestions. BeatNeat discards the
result when the selection changes and uses only numeric request usage to track budgets. It
reserves ten searches at the marginal price before sending. Google controls the actual query count.
[Google Search grounding terms](https://ai.google.dev/gemini-api/terms#grounding-with-google-search)

For a custom endpoint, enter its address under **Settings > AI providers > Assistant**. In **AI evidence**,
enter the operator's input and output prices in US dollars per million tokens. For a free server
on this computer, choose **Custom endpoint: free on this computer**. The address and prices stay
on this computer. Assistant chat can use the endpoint without either price. See
[what is sent](privacy.md#ai-evidence) and [how to run the operations](automation/library.md).

## AcoustID

[Reviewed contributions](user-guide/providers-and-accounts.md#contribute-a-fingerprint-link) send
a fingerprint, duration and recording ID over one separately confirmed HTTPS request. Two keys from
the local credential store authenticate the request. Contributions share the lookup rate limit.
See [AcoustID's web service terms](https://acoustid.org/webservice).

AcoustID turns a fingerprint into recording IDs. The HTTPS form body includes the bounded
algorithm-2 Chromaprint fingerprint, its duration, the AcoustID application API key as `client`
and the AcoustID user API key as `user`. The user key comes from the local credential store.
An explicit application key reference always wins. With no reference the app can use the
application key included in the build. A missing or invalid application key blocks lookups.

- **Credentials.** AcoustID names two keys: the application key (the API key of an application
  you [register](https://acoustid.org/new-application)) and the user key (your own key on the
  [API key page](https://acoustid.org/api-key)). Settings calls them **AcoustID application API
  key** and **AcoustID user API key**. AcoustID announced that applications registered through
  acoustid.org will need user keys for lookups from January 1, 2027. BeatNeat uses the same
  user API key for lookup and contributions. A missing user API key pauses new requests, and cached matches
  remain usable. [AcoustID's announcement](https://github.com/acoustid/acoustid-blog/blob/master/content/posts/2026-11-19-user-api-keys-required-for-lookups.md)
- **Settings.** If **AcoustID application API key** says **Built in**, no entry is needed.
  Otherwise store the application API key with **Change…**. **Use my own key…** overrides an
  included key. Turn on Network privacy and save. Beside **AcoustID user API key**, choose
  **Connect account…** to approve in your browser or **Enter a key…** to paste a key.
  Choose **Change…** for the same options if a key is already set. Enable AcoustID and MusicBrainz.
  [AcoustID setup](user-guide/providers-and-accounts.md#acoustid)
- **Rate.** At most three requests per second (`acoustid_requests_per_second`).
- **Errors.** AcoustID's error code alone is read from its error answer: a
  refused key (4, 6, 17) pauses lookups (see [Credentials](#credentials)), a quota (14) or the
  service failing (5, 13) leaves the file retryable with the job's back-off, and a refusal of the
  file's own request (an invalid fingerprint, 3; an invalid duration, 8) is final for that
  fingerprint.
- **Validation.** Results and nested recording ids are strictly bounded and validated before they
  are persisted in the normalized cache.
- **Authority.** A match is recording evidence, not final metadata authority. Ordinary
  identification cannot promote it to Ready when it contradicts an explicit `Artist - Title`
  filename, or when the expected song length materially differs from the scan or fingerprint
  duration without a declared version label.

## MusicBrainz

MusicBrainz enriches bounded recording ids with canonical recording, artist-credit, release,
release-group, date, medium, track, country and status evidence. Read-only `/ws/2` lookups need no
MusicBrainz account; BeatNeat sends a responsible application User-Agent and caches non-secret
responses.

- **On or off.** **Settings > Identification and research > Online sources > MusicBrainz** (`musicbrainz_enabled`, on by default)
  governs every MusicBrainz request. When it is off, identification and Deep Research are refused,
  and artwork discovery asks MusicBrainz nothing either: no other editions of the album group, no
  album search, no linked Discogs release, no Fanart.tv.
- **Rate.** Requests to musicbrainz.org are limited to one per second. A mirror you run yourself
  can answer many more ([Hosting MusicBrainz locally](#hosting-musicbrainz-locally)).
- **Validation.** Redirects and returned collections are validated before persistence.

### Evidence research takes from MusicBrainz

- **Genre.** A recording may supply a bounded, count-ranked genre allowlist. The highest normalized
  genre can fill a missing Review Genre with explicit MusicBrainz evidence, but cannot override a
  stronger structured album-catalog genre.
- **Compilations are not original albums.** A high-confidence recording linked only to a
  compilation cannot end enrichment: bounded alternatives continue until a non-compilation
  artist-album context is found or the lookup budget is exhausted. Compilation contexts are
  excluded from ordinary album proposals.
- **Release-level credit.** The release-level artist credit is kept alongside the release-group
  type, so a Various Artists release is rejected even when a parallel or incomplete release group
  omits its Compilation secondary type.
- **Unresolved rather than wrong.** If research cannot prove an artist-owned original album, the
  result stays unresolved rather than presenting the collection as original.

### Identity guards

- **Filename hints.** Parenthesized year suffixes are relaxed as unreliable filename hints.
- **No performer substitution.** When a title-only, duration-checked recording contradicts the
  filename artist, original-album enrichment follows the resolved MusicBrainz artist only as a
  research cue; a shared title and a close duration do not authorize a performer substitution. If
  structured research independently resolves the explicit filename artist and title to an original
  album, that conservative filename-backed identity wins. Otherwise the cross-artist result is
  discarded and the track stays unresolved.
- **The one non-acoustic exception** is a generic project or self-titled identity bridge: the
  resolved performer must contain the recording title, structured evidence must independently bind
  that performer to an original album, and both the provider confidence and the duration confidence
  must be strong.
- **Aliases.** Artist aliases treat `+`, `&` and `and` credits as agreement. A generic shared word
  is not an alias by itself, so an unrelated performer cannot inherit a filename artist merely
  because both credits contain words such as `Band`, `Orchestra` or `Artist`.
- **Conflicting titles** are discarded.

### How research keeps MusicBrainz requests down

- **One request for most recordings.** A recording costs one request when its lookup lists fewer
  than 25 releases (the linked-entity cap), each with its own artist credit and release group: that
  list is complete, so the paged release browse is skipped. Recordings on 25 or more releases are
  browsed, and the cached dossier is the same either way.
- **The official first release date.** A release group's first release date counts every release
  of the group, so a promotional sampler, bootleg or pseudo-release can set it. When MusicBrainz
  dates a group research could propose earlier than every edition of the recording that is not
  such a release, research asks `release_group_official_first_release_date` (at most two groups per
  recording, each once per run): the earliest dated official release, read from the
  official-editions pages (`status=official`, 25 per page, at most 100). The tracklist and
  release-position readers share and cache those pages, so a group whose editions research reads
  anyway costs no request; the answer is cached under `release-group-official-first-date:v1`. A
  group with more than 100 official releases, or none dated, keeps MusicBrainz's date. In a measured
  library, 86 % of the recordings behind current proposals needed no such read and 13 % needed one.
- **Other recordings of the same take.** Research opens at most two more recordings when search
  returned the act's recordings of the song with exactly the same title and a length within 2 s of
  the one it opened (cached lookups), because MusicBrainz often files one take as several
  recordings.
- **At most one album search per track.** Research asks `search_album_release_groups` (the file's
  own album title and act, limit 5) only when no opened recording carries the file's album and an
  opened recording of the act is not one the fingerprint names; a group of that title typed Live
  makes the file a live source. The answer is the shared, cached release-group search answer
  (`release-group-search-answer:v1`) that the proposed-album classification reads, so the files of
  one album share one request. About 5 % of Deep Research runs ask (in one measured library, 211
  distinct albums for 6,250 runs).
- **The fingerprint's own recordings.** Research reads the recordings the file's fingerprint names
  that it did not open (the stored AcoustID matches on the file's fingerprint, at most 12) until two
  carry the song on an album of the act. Those the fingerprint step read and those the MusicBrainz
  cache holds cost nothing; at most four are requested per track. AcoustID identification reads the
  fingerprint's next ten unopened recordings from the cache only
  (`MusicBrainzGateway.cached_recording`, never a request), so its early stop at a high-confidence
  album costs no extra lookup.
- **Live albums from the cache.** Research also looks among the fingerprint's recordings (at most
  12: those it opened or read and those the cache holds, never a request) for one on the file's own
  album typed Live; it then needs no album search for that album.

<a id="musicbrainz-requests-0778"></a>

### Requests per researched track

A replay of 120 freshly researched tracks (recorded MusicBrainz responses, an empty cache shared
across the tracks as in one research lane) costs **14.1 MusicBrainz requests per track**:

| Request kind | Per track |
|---|---|
| Recording lookups | 7.3 |
| Recording searches | 2.8 |
| Release-group searches | 2.4 |
| Official-editions pages | 1.0 |
| Release browses (recordings on 25 or more releases) | 0.6 |

- **Nothing is fetched twice.** 287 distinct release-group queries took 291 requests (the extra
  four answered 404, which is not cached), and every lookup by id is shared through the provider
  cache by every lane and process.
- **Searches cannot replace lookups.** MusicBrainz searches accept no `inc=` parameter, and a search
  result's releases carry no release-group first release date (the dossier's chronology), no genres
  and no release-level credit for every release, so research would decide differently. Lookups
  already embed releases, release groups and credits
  (`inc=artists+artist-credits+releases+release-groups+genres`).
- **The rate is what limits fresh research.** musicbrainz.org allows one request per second; a
  mirror many more ([Hosting MusicBrainz locally](#hosting-musicbrainz-locally)).

## Structured original-album research

Deep Research uses structured catalogs, never scraped pages, to find the album a recording first
appeared on.

### Wikidata

- **Query.** Deep Research can query Wikidata by a bounded canonical recording title and artist
  cue. It accepts an original-album result only when the returned entities contain structured
  performer (`P175`) and single-source album/EP (`P13602`) statements matching the requested artist
  and title.
- **MusicBrainz agreement.** When the album entity exposes a MusicBrainz release-group id (`P436`),
  that identity must agree with a MusicBrainz release candidate before the strongest
  cross-catalogue ranking boost applies.
- **Bounds.** Entity resolution is bounded to 256 ids per lookup, with at most 50 distinct ids per
  request and exact request and response identity validation. Only the album genre, producer and
  publisher references the result consumes are expanded, not unrelated artist or genre
  biographies. An unlabeled song cannot establish identity and is excluded; missing required artist
  or album labels still fail closed.
- **Rate, cache, evidence.** Requests are limited to one per second, normalized results are cached,
  and the exact Wikidata entity page is kept as visible Review evidence. No page HTML, search-result
  snippet or free-form prose is scraped or treated as metadata authority.

#### Wikidata release evidence

**Check Wikidata release** is a separate Review action. It needs **Wikidata release evidence**
(on by default) and **Network privacy** (off by default), both in **Settings > Identification and
research > Online sources**. It sends the proposed album title and Wikidata
item IDs to the Wikidata Action API with the app's User-Agent. The app compares the performer
locally. Each uncached lookup asks for at most eight search results and needs at most three
requests. It shares the one-request-per-second Wikidata research limit and uses the provider cache.

The lookup requires an exact title, an exact performer, an album, EP, single or music-release
type, and a cited performer statement (`P175`). It accepts studio, live, compilation, soundtrack,
remix and greatest-hits albums in **instance of** (`P31`) or **form of creative work** (`P7937`).
It uses structured CC0 data only.
The result links directly to the statement and up to four source items (`P248`) or HTTPS
references (`P854`). BeatNeat does not fetch cited pages. Evidence is available for the
selected proposal and has no role in ranking, Full Auto or media writes.
[Wikidata data access and licensing](https://www.wikidata.org/wiki/Wikidata:Data_access/en).

The search checks Wikidata's first eight results. A common title can return no match when
the right release is beyond those results. The evidence confirms that Wikidata lists the
release. The track's place on that release remains unverified.

Turn off **Network privacy** in **Settings > Identification and research > Online sources**
to stop every Wikidata lookup. Turn off **MusicBrainz** there to stop Wikidata in Deep Research.
In **Settings > Albums and releases > Editions and dates > Release date sources**, omit
Wikidata and the option for agreeing catalogs to exclude Wikidata from date-source priority.
For an **Artist images** search, clear
**Include Wikimedia Commons** to skip the Wikidata and Wikimedia Commons path.

In **Settings > Covers and art > Representative covers > Advanced**, remove **A photo of the act**
from **Representative covers: kinds** to skip the Wikidata artist image. Turning off
**MusicBrainz** also skips that lookup. When requesting a **Content Classes** report, leave the
source-year lookup off to skip Wikidata's original film, TV and radio years.

### Apple's track catalog

When MusicBrainz models the same performance as many recording entities tied only to compilations
and Wikidata has no originating-album statement, Deep Research also queries Apple's public track
catalog ([Apple public catalog](#apple-public-catalog)).

- **Strict match.** It accepts only a tightly matching track and artist, rejects single-sized
  collections and various-artists albums, and then applies the same compilation-title policy.
  Apple's search rejects a clearly nonmatching title before examining unrelated credit fields, while
  every eligible match keeps its strict size, identity, URL, duration and collection checks.
- **Structure beats an opaque collection.** A direct structured track-to-album relationship can
  outrank an opaque MusicBrainz collection whose secondary type is missing.
- **Chronology decides.** When several valid relationships remain, sourced release chronology (not
  provider response order) selects the earliest album; an unrelated MusicBrainz collection cannot
  outrank it by carrying the same or an earlier inherited recording date.

### Matching album titles

- Trailing remaster, deluxe, expanded, anniversary and special-edition labels are ignored only for
  the bounded album-identity comparison. When that comparison links a catalog result to a
  MusicBrainz release group, the canonical original album title, date and ids stay authoritative.
  This avoids a redundant release-group fallback without treating arbitrary similar album names as
  equal.
- Original-album cache revisions are revalidated against the requested title, artist and
  compilation policy. The exact Apple album URL stays visible as Evidence, and the result still
  requires Review.

These bounds govern catalog acquisition only; they do not loosen original-album or Review
authority, and the normalized proof semantics and cache keys are shared by every interface.

## Cover Art Archive

The Cover Art Archive gateway accepts only canonical MusicBrainz release UUIDs and retrieves
validated metadata for at most 64 images. It records image ids, types, front, back and approval
flags, comments, provider provenance, and bounded thumbnail and full-image URLs. Legacy HTTP
MusicBrainz release provenance in trusted Cover Art Archive JSON may be normalized as metadata, but
it never authorizes an HTTP fetch.

### Editions of the same album

Artwork discovery first checks the selected edition. If the standard exact-release and Apple
searches find no image, it asks MusicBrainz for at most eight other editions sharing the selected
proposal's release-group identity and checks their Cover Art Archive entries. This bounded deep
fallback covers reissues whose exact release has no archived image, while keeping every precise
source release URL.

### The first wave and its deadlines

| Limit | Value |
|---|---|
| Network attempts per metadata source (interactive discovery) | 1 |
| Parallel first-wave workers | 1-8, 6 by default (`artwork_max_parallel_sources`) |
| "Sparse" result (fallbacks may add alternatives) | fewer than 3 structured choices |
| New provider work ends after | 55 s (safe previews already validated are kept) |
| Artwork metadata request ceiling | 12 s per request |
| Preview image transport ceiling | 10 s per request |
| Preview image rate (CDN) | 2 requests per second, independent of the metadata API rate |
| Decoded-image memory cache | 48 MB LRU, for the current application process |

- The exact-release and release-group Cover Art Archive requests, the enabled structured catalogs,
  the local and Plex context, and independent public-catalog requests run together in a bounded
  parallel first wave.
- Fewer than three structured choices count as sparse, so the known-edition and exact-linked
  fallbacks may add better alternatives instead of stopping on one low-quality cover.
- The shared deadline is forwarded through dependent edition, linked-release and preview work.
  Independent preview renditions are validated concurrently under the same worker and total-byte
  limits; none can begin after the shared deadline.
- Already decoded safe images stay in a thread-safe in-memory LRU, so repeated searches and
  same-album batch work do not download the same rendition again.
- This policy applies equally through the desktop, the HTTP API, the MCP server and the CLI.

### Full Auto and artwork

- Full Auto does not run the artwork network phase during broad evidence preparation. It discovers
  and validates the highest-ranked cover only after a proposal clears the automatic approval gates,
  and an already committed exact album cohort is reused for later selected siblings.
- Process to Approval keeps artwork research, because its purpose is an informed Review queue.
- The audited `scripts/run_original_release_artwork_repair.py` maintenance utility can revisit
  exact Inventory ids from earlier batch summaries. It rejects compilation-like or unstructured
  release evidence, skips perceptually equivalent covers, narrows writes to the historical verified
  cohort, and uses the same backup-first artwork transaction and Plex synchronization services as
  every public interface.

### Concurrency

- Fingerprinting and identification may handle three independent tracks at once.
- Conditional Deep Research and retained artwork in Process to Approval use six independent track
  lanes by default (`processing_lanes_deep_research`, 1-16; above 6 only with a MusicBrainz mirror,
  because against musicbrainz.org's one request per second more lanes only queue).
- All lanes share the same thread-safe, process-wide provider rate limiters, so parallel network
  waiting does not raise the configured request-start rate. Independent original-album catalogs
  within a track also start together and merge deterministically.
- Deep Research enriches no more than eight ranked recording dossiers and ends retryably after a
  180-second total or 45-second no-progress budget.
- All file writes stay ordered.

## Additional album-art sources

Beyond the Cover Art Archive and Apple, artwork discovery has credential-free local and catalog
sources and four optional keyed sources.

### Local files and Plex

The credential-free first wave can check:

- the Cover Art Archive release-group endpoint directly (`artwork_release_group_enabled`, on by
  default);
- common same-folder image names (`cover`, `folder`, `front` or `album` in JPEG or PNG) and the
  embedded front covers of at most 32 exact-artist, exact-album sibling MP3s
  (`artwork_local_sources_enabled`, on by default);
- the current artwork of the exact path-mapped Plex track (`artwork_plex_source_enabled`, off by
  default), only when the Plex server, token, library and root mapping are configured.

Local discovery never walks outside the selected track's directory and refuses links. The Plex
poster is offered only when the track's Plex album has the candidate's album title and an album
artist that is not another act. No folder, sibling or Plex image that is the file's own embedded
cover is offered (Plex takes an album's poster from its files); the check reads the source's tag
and adds no request.

### Deezer

The credential-free first wave also queries Deezer.

- Exact album results must match both the normalized artist and the album.
- If the proposed album has no Deezer entry, the recording fallback accepts only an exact artist and
  title result on an album-sized, non-compilation release, and shows that release name in the
  candidate label.
- Image bytes are restricted to Deezer's cover CDN and keep the same download, decode, dimension
  and immutable-selection safeguards as every other source.
- **Ask Deezer** (`deezer_enabled`, on by default) turns every Deezer request off, images included.
- If Deezer refuses everything for 7 days, searches [go on without
  it](business-logic/operations-providers-and-performance.md#provider-rates-0769).

### Optional keyed sources

Four optional network sources are off by default and store their API keys only through keyring
references:

| Source | Setting | Match rule |
|---|---|---|
| **Fanart.tv** | `fanarttv_enabled` | only the matching MusicBrainz album group, whose artist it reads from MusicBrainz first; asked only while MusicBrainz is on |
| **TheAudioDB** | `theaudiodb_enabled` | tightly matching normalized artist and album names |
| **Last.fm** | `lastfm_enabled` | tightly matching normalized artist and album names, after desktop confirmation |
| **Brave Image Search** | `brave_image_search_enabled` | the broad fallback: strict SafeSearch, a quoted artist and album query, square and minimum-size filtering, Brave's privacy proxy, and visible source-page provenance |

[Last.fm covers](user-guide/providers-and-accounts.md#lastfm-covers) require the person's own
API key and active Last.fm Pro account for small, personal, non-commercial projects only.
BeatNeat ships no Last.fm key. Last.fm's API terms (sections 4.1 and 5.1.8) don't allow programs
to use its images. If you switch this on, you do so under your own Last.fm key and account.
[Read the terms](https://www.last.fm/api/tos).

The desktop asks for confirmation only on a switch from off to on. Existing choices stay
unchanged. A preview links **Data from Last.fm** to a checked catalog page where available
and [Powered by AudioScrobbler and Last.fm](https://www.last.fm/) to the homepage. Opening
a credit is a separate user action. Neither link adds a provider request.

> [!NOTE]
> Brave Image Search candidates require manual review by default. Full Auto may use web artwork
> only with a separate opt-in that is off by default (`allow_web_artwork_in_full_auto`).

### Shared safeguards

- All sources share per-source quotas, total candidate and preview-byte budgets, signature, MIME
  and full-decode validation, deterministic ranking, cancellation, and the immutable Embed preview.
- A failed source does not discard validated candidates from another.
- Cancellation never waits for a provider or image transport that ignored the cooperative token:
  queued work is cancelled, an already-running bounded request is detached, and its late result is
  discarded.

### A reviewer-chosen cover

A cover you choose yourself adds no provider.

- **An image file** (`image_path`) is read locally and validated like a provider image.
- **An image URL** (`image_url`) is accepted only on the Cover Art Archive, Apple, Deezer and
  Discogs image hosts above, Wikimedia Commons, and a generated text cover's `mp3gen:` address
  (the [representative covers'](#representative-covers) sources). It is fetched by that provider's
  existing image client: the same allow-list on the request, every redirect and the final address,
  the same two-requests-per-second image limit, 25 MB ceiling and decode. It needs online lookups,
  carries no credential and sends nothing but that GET.

## Representative covers

`artwork.discover_representative` (**Write Cover Only > Find a Representative Image**) finds a
stand-in image for a release that has no cover of its own. It asks only sources BeatNeat already
uses, plus two keyless Wikimedia APIs, each through its own shared rate limiter, circuit breaker and
the provider cache (no new key):

| Source | Requests | Limit | Cache |
|---|---|---|---|
| Deezer | `search/artist`, `artist/{id}/albums`, the track search | Deezer's rate, at most 2 per second | 30 days (an empty answer 6 hours) |
| MusicBrainz | artist search, `artist/{id}?inc=url-rels` (the Wikidata link), `release-group?artist=&type=album\|ep` | 1 per second (or the mirror's rate) | 30 days |
| Cover Art Archive | the release group's front (`release-group/{id}`, at most three groups) | 1 per second | 30 days |
| Wikidata | `wbgetentities` of the linked item (its image, P18) | 1 per second | 30 days |
| Wikimedia Commons | `api.php` File-namespace search (`filetype:bitmap`) with each file's licence metadata, and named files' image information | 1 per second | 30 days (an empty answer 6 hours) |
| Discogs | `database/search?type=artist`, `artists/{id}` (the stored token) | 1 per second | 30 days |

- **User-Agent.** Wikimedia requests send `BeatNeat/<version>
  (https://github.com/DanTheRealMan/beatneat; representative cover search)`.
- **Commons images only.** Images are fetched only from `upload.wikimedia.org` and
  `thumb.wikimedia.org` under `/wikipedia/commons/` (never a Wikipedia's local upload, which may be
  non-free), at one request per second, with the analytics query the API appends dropped; a
  rendition is at most 1,280 pixels wide.
- **Licences.** Each image's licence (`LicenseShortName`, `License`, `AttributionRequired`,
  `Restrictions`, `Artist`) is read from Commons and filtered by `representative_cover_license`
  (`free` by default; `free_no_share_alike` or `public_domain` are stricter). An unknown or non-free
  licence is never offered.
- **Deezer artist pictures** come from `cdn-images.dzcdn.net/images/artist/`.
- **A generated text cover** is drawn locally (Pillow) and sends nothing.

## Discogs

Discogs is used in three ways: an exact linked release that needs no token, and keyword searches
and master tracklists that need a Discogs personal access token.

| Use | Needs | Rate and cache |
|---|---|---|
| [Exact linked-release artwork](#exact-linked-release-fallback) | MusicBrainz on; no token (a stored token authenticates it) | 1 per second with a token, 0.4 without; MusicBrainz's `url-rels` lookup on MusicBrainz's limiter |
| [Keyword searches for artwork](#keyword-searches-for-artwork-token) | **Discogs catalog** on and a resolvable token | 1 per second; 30 days (an empty answer 12 hours) |
| [Master search in Deep Research](#master-search-in-deep-research) | **Discogs catalog** on and a resolvable token | 1 per second; master tracklists at least 365 days |

The token is stored under the keyring reference `keyring:beatneat/discogs` (**Settings > Identification and research > Online sources > Discogs catalog**, `discogs_search_enabled`, off by default, and
`discogs_credential_ref`). The same catalog and token also let research use Discogs release data as
proof of a pre-1965 single, LP or 78 that MusicBrainz lacks (`discogs_release_proof` and the
related `discogs_release_proof_*` settings; see [How BeatNeat works](business-logic.md)).

### Exact linked-release fallback

- **When.** When the Cover Art Archive, Apple and the bounded same-album edition search stay sparse,
  artwork discovery may follow an explicit `discogs` URL relationship attached to the exact
  MusicBrainz release. It does so always with `artwork_include_linked_discogs` (off by default), and
  for singles, EPs and releases before 1970 with `artwork_linked_discogs_for_singles` (on by
  default).
- **What it reads.** Only that public Discogs release record, and it accepts images only from
  `i.discogs.com`. It is not a keyword search or page scraping: no unrelated release can enter the
  result, no credential is required, at most three exact MusicBrainz release identities are
  followed, and it needs MusicBrainz on.
- **Why.** It recovers obscure covers such as The Blend's *Anytime Delight* and Blue Cheer's
  MusicBrainz-linked *From The Megavault*.
- **Authentication and rate.** With a Discogs personal access token stored, the release request is
  authenticated (`Authorization: Discogs token=…`). The MusicBrainz `url-rels` lookup that finds the
  link runs on MusicBrainz's own shared limiter and circuit breaker. The Discogs request itself is
  limited to one per second (60 per minute, Discogs' authenticated allowance) with a token, and to
  0.4 per second (Discogs' anonymous allowance of 25 per minute) without one, never above
  **Requests per second**.

### Keyword searches for artwork (token)

With **Settings > Identification and research > Online sources > Discogs catalog** on and a resolvable token, artwork discovery also
searches the Discogs database by keyword (artist and title):

- for a reviewer-supplied album without a clean original Cover Art Archive front, the artist's
  album masters;
- for a single or an EP, the song's own 7-inch, 10-inch, 45 and 78 rpm releases
  (`artwork_discogs_single_search`, on by default). The query plan, the release filters and the
  country order follow the `artwork_discogs_single_*` settings.

Each search is one request at one per second, cached for 30 days (an empty answer 12 hours). Only
Discogs' image host serves the images, which are candidates like any other.
`artwork_candidate_discogs_sources` decides when a discovery for a researched candidate also asks
these Discogs sources (`review_discovery` by default).

### Master search in Deep Research

With **Settings > Identification and research > Online sources > Discogs catalog** on and a resolvable token, Deep Research also
searches Discogs masters (`type=master`, 15 results, compilation formats skipped) for the artist's
original album.

- **Tracklist proof.** At most two album masters are opened, and the song must appear on the
  master's own main-release tracklist (a normalized title match that ignores remaster, version, mono
  and stereo parentheticals); the matched track carries its duration.
- **Evidence markers.** A listed track counts toward the exact-catalog-track evidence marker when
  its year matches the candidate, and toward the exact-catalog-version marker when its duration does
  not conflict (tolerance `max(12 s, 8 %)`). When a catalog-only proposal's album master lists the
  song within 3 s of the file, the proposal shows *Discogs master tracklist confirms the song and
  length v1* (review-only).
- **Search-only.** Discogs, like Deezer, is a search-only catalog: it never stops the established
  queries early and earns no web ranking bonus.
- **Asked last, only when useful.** Discogs is asked after Wikidata, Apple and Deezer, and only when
  it can still add proof. It is skipped when the top proposal is a MusicBrainz release of the
  artist's album that Apple lists as an exact original-year track of the file's length (or the
  Wikidata plus Apple independent studio-album proof) with no date, debut, single, version or
  edition question left. Otherwise the same album queries go to Discogs and the track is resolved
  again with its answers.
- **Cache.** Master tracklists are cached for at least 365 days (or the provider-cache retention,
  when longer), searches for the retention, and empty searches for 12 hours.

## Apple public catalog

Apple artwork and original-album searches use the public iTunes JSON catalog, without credentials
or HTML scraping, at up to two requests per second (`itunes_requests_per_second`).

- **At most four bounded searches:**
  1. a combined artist and album query;
  2. an exact song-title lookup when the first result is empty;
  3. an exact album or project-only query when credited-artist differences hide the same album (for
     example, a session project credited as Various Artists);
  4. one exact album-title query against the GB storefront, for independent or tribute projects
     missing from the US catalog.
- **Matching.** Album and project fallback results must exactly match the normalized album or EP
  title; the normal and title searches still require the normalized artist and album. Artist
  matching treats `+`, `&` and `and` as equivalent credits, and album matching ignores an optional
  leading `The`. Cache generations include these rules, so older empty searches cannot suppress a
  corrected lookup.
- **Edition qualifiers.** A catalog album may append only a governed edition qualifier such as
  `Remastered`, `Deluxe`, `Expanded` or `Anniversary`; unrelated suffixes are rejected.
- **The early song fallback** validates the exact recording title, the normalized artist credit,
  the collection artist, an album-sized track count and a non-compilation collection before using
  that recording's album artwork. This permits spelling variants such as `and` and `&`, and recovers
  original-album covers even when the album title was not known before the search. Running it
  before the broad album and storefront fallbacks keeps a stale compilation value from using up
  the artwork time budget first.
- **Full-size images.** After strict structural validation, the artwork-size slot of Apple's
  catalog URL is changed from the returned 100-pixel preview to 3000 pixels for the selected
  original image request. The resulting bytes and dimensions are still independently bounded and
  validated; BeatNeat never fabricates or upscales pixels.

## Evidence for hard tracks

0.8.37 part AC. Deep Research's proposals under `research_hard_track_threshold` (below 0.85 by
default; `research_confidence_routing` may compare the score calibrated on reviewers'
decisions instead) gather evidence from the sources below. Each is a setting that defaults to
off. Evidence is only added to the candidates (Review shows it with a plain sentence naming the
suggested alternative); it never changes a proposal, its rank or its score, and never writes. A
suggestion counts as corroborated only when two independent sources agree on it.

| Source | Setting | What leaves the computer | Limit | What it adds |
|---|---|---|---|---|
| Apple's song search (`providers/store_songs.py`) | `research_catalog_identity_evidence` | artist and title | about 20 a minute | a same-length take's earliest artist album |
| A store's first-edition year, or a Discogs master's (0.8.37 part AC2) | `research_catalog_first_edition_date` | artist and title | Apple as above; Discogs 60 a minute, only with `discogs_search_enabled` and its token, and only for a proposal without a year | an earlier year for the proposal's own album, as evidence and as a Review proposal (never written automatically); Deezer is not asked |
| MusicBrainz release tracklists (`providers/musicbrainz_tracklists.py`) | `research_album_sequence_evidence` | release ids, album title, artist, track count | MusicBrainz's rate (the mirror when set) | the release whose track lengths match the folder's, and the file's position and title on it |
| Internet Archive's Live Music Archive (`providers/internet_archive.py`) | `research_live_music_archive` | artist and show date | 1/s, cached | the show (date, venue) and the matching track |
| Every fingerprint match's releases (stored AcoustID results, MusicBrainz lookups) | `research_fingerprint_release_evidence` | recording ids (to MusicBrainz or the mirror) | MusicBrainz's rate | the earliest official album among them |
| A backup copy's tags | `research_backup_tags` | nothing (read from `genre_restore_mirror_roots`) | none | the copy's title, artist, album and year |
| LRCLIB lyrics (`providers/lrclib.py`) with the speech add-on | `research_lyrics_evidence` | the candidate's artist, title and length; the words are compared on this computer | 0.75/s | candidates whose lyrics match the words sung |
| Stored AI answers (0.8.37 part AI; [AI evidence](#ai-evidence-the-research-report-and-cover-reading)) | `ai_evidence_in_research` | nothing (read from the database) | none | the AI research report's lead when it cites a source its search returned (an uncited one is never added), and the album and artist the cover reading found |

Deezer is never asked to identify a song, because of Deezer's terms:

- 0.8.59 removed Deezer's song search and the Apple and Deezer choice.
- A saved setting or a settings profile that still holds that choice opens as Apple, and
  Activity notes the change once.
- Deezer still offers covers.

The store song search asks with plain words. The measurements, the options that need a key,
payment or a download (Discogs search inside research, commercial recognition, OCR, image
understanding, an AI web dossier) and their expected gains are in the part AC research report.

## AudD prepaid recognition

The AudD pilot is off by default and requires Network privacy to allow online lookups. It
applies to indexed tracks whose existing sources left them unidentified. The desktop shows
the price and plays the exact approved clip. AudD
receives a metadata-free WAV of up to 10 seconds and a bearer key for its fixed prepaid endpoint.
The app uses the separately funded account and commits a one-attempt receipt before sending.
Library details and Review show the saved result as unconfirmed AudD evidence. A no-match
can also use one credit.

The published quote checked November 27, 2026 was US$5 before tax for 1,000 credits. Enter your
invoice's per-credit amount when it differs. Confirm the pilot, quote and limit in desktop
Settings. Explicitly uncharged outcomes release budget. The source digest still uses its one
attempt. Unknown charges count toward the total. See the
[preview and spending instructions](user-guide/identification-and-research.md#review-a-paid-recognition-excerpt)
and [AudD prepaid protocol](https://audd.io/auth.md).

## Reviewed lyrics from LRCLIB

With [Lyrics lookup](business-logic/settings/identification.md#setting-lyrics-lookup) enabled,
Review can ask LRCLIB for a track, and Library can look up an album or the whole library in
resumable batches. The keyless HTTPS request sends the artist, title, album and track duration.
The application checks the returned names and accepts a duration within two seconds.
The reviewed lookups and sung-word research share a limit of 0.75 requests per second and the
same cooldown. A rate-limit response pauses new requests until the time specified by LRCLIB.
[LRCLIB API reference](https://lrclib.net/docs).

The lyrics dialog shows the text and its source before writing. A separate **Sung words as
evidence** setting lets Deep Research compare a hard track's locally transcribed words with
candidate lyrics. [How to review and write lyrics](user-guide/review-and-apply.md#look-up-lyrics).

## Exact source edition evidence

The optional `research_exact_edition` setting sends edition keys to the configured MusicBrainz
service during Deep Research. The release must return the same barcode, catalogue number, release
ID or disc ID. A search that reports more than four releases is skipped. The matching release track
must link to a current AcoustID recording match of at least 90 % and be within two seconds of the
decoded audio. A disc ID limits corroboration to that disc, and a CUE or rip-log lookup also binds
the file's track position on that disc. Conflicting editions and track positions are withheld.

An embedded Discogs release ID or HTTPS release link is reduced to its numeric ID. The shared
Discogs release gateway uses the configured token, cache and existing request limits. The response
must return the same release ID, one credited artist and one matching track title and length.
Discogs search and release data must both be enabled. [Discogs release API](https://www.discogs.com/developers#page:database,header:database-release).

Why shows the matching key, edition and track position. Stored evidence includes a canonical
catalog link and carries zero weight in original-album scoring. MusicBrainz and Discogs receive
edition keys and release IDs. CUE sheets, rip logs, local paths and audio stay on the machine.

## Evidence confidence

0.8.37 part AC2. Every research proposal gets an **evidence confidence** per field (song, album,
date), stored beside it (`identification_candidates.evidence_confidence` and
`evidence_confidence_json`, migration 0098; `application/evidence_confidence.py`).

- **Kinds of evidence.** Each evidence item, the proposal's own provider and the file's tags when it
  was proposed are sorted into independent kinds: the audio fingerprint, MusicBrainz, Discogs, a
  store (Apple), Wikidata, the file's length, the file's own tags and name, the sung words, the
  Live Music Archive, a backup copy's tags, the folder's track lengths and earlier decisions. Two
  stores agreeing are one kind; Deezer counts as none.
- **The model.** A logistic model per field over those kinds, research's scores and the proposal's
  shape, then an isotonic map, fitted on reviewers' decisions with
  `scripts/accuracy_eval.py fit-evidence` (the numbers are in `evidence_confidence_model.py`;
  refit as decisions accumulate).
- **Confident** means 0.95 or more from at least two independent kinds. Under
  `research_confidence_routing` = `calibrated`, Review shows the whole proposal's value, Full Auto
  writes only confident fields and the hard-track threshold compares it.
- **Older candidates** are worked out by `library.evidence_confidence.refresh` (Full Auto and the
  Why area work theirs out on the fly).

Measured on a copy of a 190,000-track library (22,630 decided proposals, five-fold
cross-validated): 28.4 % of the decided proposals are confident at 96.9 % precision; today's
score reaches 90.9 % at best (0.99 or more, 34.4 %). AUC 0.83 against 0.68 for the whole proposal.

## Image transport and validation

Every image, from every source, passes the same transport and validation rules.

- **Quotas.** Each source receives a bounded candidate quota and cannot monopolize the combined
  ranking.
- **Transport.** Image requests are HTTPS-only, with provider-specific hostname, path and query
  rules, bounded redirects, streaming byte ceilings, canonical single-decoding path checks, and
  fail-closed public-address DNS classification. The TLS connection dials only the numeric
  addresses from that classification while keeping the original hostname for SNI and certificate
  verification; provider requests do not inherit an ambient HTTP proxy that could perform a second
  destination lookup.
- **Response identity.** Every successful JSON or image response is checked against its exact
  request or provider-specific redirect policy before parsing or cache persistence.
- **Decoding.** Encoded bytes, MIME type, signature, decoder format, dimensions and total pixels
  must agree before preview or embedding. The displayed ranking uses decoded dimensions rather than
  provider claims.
- **Immutable selection.** The request context includes the Review proposal, provider, image id,
  original URL and selected candidate; stale worker callbacks are ignored. Refreshing the same
  Review row keeps its active search; changing rows reports **Selection Changed**, while only the
  explicit Cancel control reports **Cancelled**.
- **Cancellation.** It interrupts cancellable rate-limit and retry waits and is observed around
  bounded DNS, connection-open and response-read work. Already-running synchronous helper work is
  tracked until its bounded completion and never abandoned; any response returned after
  cancellation is closed and discarded before the cancellation outcome is persisted.

## External search links

- MusicBrainz and broad Discogs search links are built locally as prevalidated HTTPS URLs and open
  only after an explicit click.
- Without a Discogs token, automated Discogs access is limited to exact linked-release artwork. The
  keyword artwork searches and the master search need the Discogs catalog setting and a token
  ([Discogs](#discogs)); none of them scrapes pages.
- Provider failures are source-specific bounded outcomes. A failed source does not discard valid
  candidates from another source, and no provider result bypasses Review confirmation.

<a id="musicbrainz-local-hosting"></a>
<a id="musicbrainz-mirror-0778"></a>

## Hosting MusicBrainz locally

MusicBrainz is the provider BeatNeat asks most (14.1 requests per freshly researched track,
[above](#musicbrainz-requests-0778)), and musicbrainz.org allows one request per second. A
MusicBrainz mirror you run yourself answers the same web service (`/ws/2`) from a copy of the same
database. BeatNeat can then ask it many times a second, keeps researching through
musicbrainz.org's outages, and sends no MusicBrainz query off the computer while the mirror answers.

The price is a server: about 350 GB of disk, 16 GB of RAM and 16 CPU threads, an import that takes
hours, and upkeep (replication and a weekly search reindex). In BeatNeat the mirror is set under
**Settings > Identification and research > MusicBrainz mirror**.

| | |
|---|---|
| Software | MetaBrainz's official [musicbrainz-docker](https://github.com/metabrainz/musicbrainz-docker): Postgres, the Solr search server, the MusicBrainz server, the search indexer and Valkey, in Docker Compose |
| Needs | indexed search (BeatNeat searches recordings and release groups); 16 CPU threads, 16 GB RAM, 350 GB disk recommended; x86-64 |
| Settings | **MusicBrainz mirror** (`musicbrainz_mirror_url`, empty) and **MusicBrainz mirror requests per second** (`musicbrainz_mirror_requests_per_second`, 10, 1-50), both machine-local; **MusicBrainz mirror: when it is down** (`musicbrainz_mirror_fallback`) and its companions |
| Gains | MusicBrainz no longer holds research to one request per second; musicbrainz.org's outages no longer stop research; MusicBrainz queries stay on the computer while the mirror answers |
| Unchanged | Cover Art Archive images, AcoustID, Discogs, Deezer, Apple, Wikidata and Fanart.tv's own requests keep their servers ([below](#musicbrainz-mirror-not-covered)) |
| When it is down | by default a lookup goes to musicbrainz.org at its one request per second; it can wait for the mirror or fail instead ([below](#musicbrainz-mirror-down)) |

The facts about musicbrainz-docker below come from its README at commit `7536deb` (MusicBrainz
Server `v-2026-09-21.0`, Postgres 18, MB Solr 4.1.0, Search Index Rebuilder 4.0.1). Its commands
change between releases: read the README of the version you clone before you start. MetaBrainz does
not document Windows; the Windows notes come from running both setups described below: Docker
Desktop 4.90 with the WSL2 engine (WSL 2.6.3), and a separate WSL distribution with its own Docker
Engine on a data drive.

### Guide contents

- [Is it worth it?](#is-it-worth-it)
- [What a mirror does not cover](#what-a-mirror-does-not-cover)
- [Requirements](#requirements)
- [Plan the disk](#plan-the-disk)
- [Set it up on Windows](#set-it-up-on-windows): [A. Docker Desktop](#a-docker-desktop),
  [B. A WSL distribution of its own](#b-a-wsl-distribution-of-its-own-with-docker-engine)
- [Linux and macOS](#linux-and-macos)
- [Security](#security)
- [Keeping it current](#keeping-it-current)
- [Connecting BeatNeat](#connecting-beatneat) and
  [choosing the request rate](#choosing-the-request-rate)
- [Verifying](#verifying)
- [When the mirror is down](#when-the-mirror-is-down)
- [Maintenance and upgrades](#maintenance-and-upgrades)
- [Troubleshooting](#troubleshooting)
- [Privacy and licensing](#privacy-and-licensing)

<a id="musicbrainz-mirror-worth-it"></a>

### Is it worth it?

- **musicbrainz.org sets the pace.** At one request per second, 14.1 requests per freshly
  researched track are at least 14 seconds of MusicBrainz time per track, however many lanes run:
  about 3.9 hours per 1,000 fresh tracks. Measured on a large library, research took 3.6-7.3 hours
  per 1,000-track group. Cached answers cost nothing (lookups by id are kept 180 days, searches 30),
  so researching a track again is cheaper.
- **Its outages stop research.** HTTP 503 outages of musicbrainz.org trip the shared MusicBrainz
  circuit breaker. In one large run they blocked 4,859 lookups and left 724 tracks without a
  candidate until their retries ran. A mirror has a circuit breaker of its own that opens only on
  the mirror's own failures.
- **What a mirror changes.** At the default 10 requests per second, MusicBrainz's floor falls to
  about 1.4 seconds per fresh track (about 24 minutes per 1,000), at 20 per second to about
  12 minutes. The limits are then the other providers (Wikidata, the Cover Art Archive, Discogs and
  the optional cover sources at one request per second, Apple and Deezer at two, AcoustID at
  three), Deep Research's lanes (six by default; more only with a mirror,
  `processing_lanes_deep_research`) and per-track budgets, and the CPU, which the mirror itself
  shares when it runs on the same computer. The end-to-end gain has not been measured yet.

A mirror pays off when you research thousands of tracks, when MusicBrainz outages keep tracks
waiting, or when MusicBrainz queries should stay on your computer. For a few hundred tracks,
waiting at one request per second costs less than 350 GB of disk and the upkeep. A computer without
the memory and disk for indexed search should not try: a mirror without search cannot answer BeatNeat's searches.

<a id="musicbrainz-mirror-not-covered"></a>

### What a mirror does not cover

A mirror replaces musicbrainz.org's web service only. Every other integration keeps its own server,
rate and failure modes:

| Integration | With a mirror | Notes |
|---|---|---|
| Cover Art Archive | Unchanged: `coverartarchive.org`, its images on `archive.org`, one request per second | The MusicBrainz database holds no cover images. The archive's own failures stay (HTTP 500 for a single rendition, very large originals). The editions and album groups discovery asks MusicBrainz about come from the mirror |
| AcoustID | `api.acoustid.org` with the application API key and the user API key, three per second | The recordings a fingerprint names are then looked up on the mirror. Self-hosting AcoustID (acoustid-server) is a separate project |
| Discogs | Unchanged: `api.discogs.com`, images from `i.discogs.com` | The MusicBrainz `url-rels` lookup that finds an exact release's Discogs link goes to the mirror |
| Fanart.tv | Its API and images unchanged | Its artist lookup (which artist an album group belongs to) is a MusicBrainz request, so the mirror answers it |
| Representative covers | MusicBrainz's artist search, `url-rels` and release-group browse go to the mirror | Deezer, Wikidata, Wikimedia Commons and Discogs unchanged |
| Deezer, Apple iTunes, Wikidata, TheAudioDB, Last.fm, Brave | Unchanged | — |
| Links the app shows | Still open musicbrainz.org | The mirror's own website (`http://localhost:5000`) can be browsed too |

<a id="musicbrainz-mirror-requirements"></a>

### Requirements

The README's recommended hardware:

| | With indexed search (what BeatNeat needs) | Without search |
|---|---|---|
| CPU | 16 threads, x86-64 | 2 threads, x86-64 |
| Memory | 16 GB | 4 GB |
| Disk | 350 GB | 100 GB |

- **Indexed search is required.** Identification and Deep Research search recordings
  (`recording?query=`), the album checks search release groups, and artwork discovery searches
  albums. Lookups by id alone are not enough.
- **Software.** Docker Compose 2 or later, Git, and GNU Bash 4 or later (for the `admin/` helper
  scripts only). The README documents Linux and macOS; Windows "is not documented yet", and the
  README suggests Ubuntu in a virtual machine instead. The
  [Windows setups](#musicbrainz-mirror-windows) below (Docker Desktop, or a WSL distribution of its
  own) are known to work, but they are not MetaBrainz-supported setups.
- **An account for replication.** Keeping the mirror current needs a MetaBrainz account with a
  verified email address and its access token. Personal, non-commercial use is free; companies with
  revenue need a commercial MetaBrainz account ([licensing](#musicbrainz-mirror-licensing)).

<a id="musicbrainz-mirror-disk"></a>

### Plan the disk

What fills the README's 350 GB: the downloaded data dumps (kept in the `dbdump` volume after the
import), the Postgres database (`pgdata`), the Solr indexes (`solrdata`), the optional materialized
tables (several more GB), the images, and growth through replication. Downloading the pre-built
search indexes instead of building them adds 60 GB of archives (`solrdump`), which need room beside
the loaded indexes until `remove-backup-archives` deletes them. Each image rebuild (an upgrade, a
configuration change) keeps the previous images until a cleanup
([maintenance](#musicbrainz-mirror-maintenance)).

Prefer an SSD. A spinning disk works, but the Postgres import and Solr indexing are slower on it.

<a id="musicbrainz-mirror-windows-disk"></a>

#### Windows: Docker Desktop's disk image grows and never shrinks

> [!WARNING]
> Docker Desktop keeps the whole mirror in one virtual disk on the system drive by default, and
> that file only grows. Move it, or use [option B](#musicbrainz-mirror-wsl-distro), before you
> import.

- **One virtual disk holds everything.** Docker Desktop (WSL2 engine) keeps every image, container
  and volume, so the whole mirror, in one virtual disk:
  `%LOCALAPPDATA%\Docker\wsl\disk\docker_data.vhdx` by default, on the system drive.
- **It only grows.** The file is a dynamically expanding VHDX. It grows as data is written, never
  shrinks by itself, and is not sparse by default (`fsutil sparse queryflag <file>` says so). Space
  freed inside (deleted images, removed archives) is reused only partly, so an import can still
  grow the file into the system drive's free space. In one setup the file had grown to 441.5 GB on
  the system drive while holding 122.9 GB of data (`wsl -d docker-desktop -- df -h
  /mnt/docker-desktop-disk` shows the usage inside).
- **Plan before importing.** Move the disk image to a large drive first (Docker Desktop > Settings
  > Resources > Advanced > Disk image location), make sure the system drive has the 350 GB plus a
  generous margin free, or give the mirror a WSL distribution of its own on a data drive
  ([option B](#musicbrainz-mirror-wsl-distro)), which leaves Docker Desktop untouched.
- **Watch free space during the import.** A small guard script helps: every 5 minutes it logs the
  drive's free space, the VHDX file's size and Docker's usage inside, forecasts from the recent
  growth how long until free space reaches a stop level, and pauses the mirror's containers
  (`docker pause`) when free space falls below 25 GB, before Windows and other programs run out.
  Resume them (`docker unpause`) once space is freed.

<details>
<summary>Reclaiming space from the disk image (three steps, and the risks of compaction)</summary>

1. Optionally remove what Docker no longer uses: `docker system prune` (stopped containers, unused
   networks, dangling images, build cache of every project on this Docker). `--all` also removes
   every unused image of other projects; do not add `--volumes`.
2. Tell the virtual disk which blocks are free, without administrator rights:
   `wsl -d docker-desktop -- fstrim -v /mnt/docker-desktop-disk` (in the setup above it marked
   72.4 GiB).
3. Compact the file: quit Docker Desktop, run `wsl --shutdown`, then from an elevated PowerShell
   `Optimize-VHD -Path "$env:LOCALAPPDATA\Docker\wsl\disk\docker_data.vhdx" -Mode Full` (the
   Hyper-V PowerShell module), or in `diskpart`: `select vdisk file="<path>"`,
   `attach vdisk readonly`, `compact vdisk`, `detach vdisk`.

Quitting Docker Desktop stops every container on it (CI runners and other stacks too), so plan the
compaction. Compaction reads and rewrites the whole file, which is hard on the drive: in the setup
above `Optimize-VHD` failed with error 0x80070017 (a CRC data error), and the System log recorded
bad blocks on the system drive (source disk, Event ID 7). Check the drive's health before
compacting a large disk image, and keep the mirror off a drive that reports errors, for example by
moving it to its own WSL distribution on a data drive ([option B](#musicbrainz-mirror-wsl-distro)).

</details>

<a id="musicbrainz-mirror-windows"></a>

### Set it up on Windows

Two setups work:

- **A. Docker Desktop** (WSL2 engine), the simplest when you already use it. Its disk image lives on
  the system drive unless you move it, and it is shared with every other container you run.
- **B. A WSL distribution of its own with Docker Engine** ([below](#musicbrainz-mirror-wsl-distro)).
  The mirror's hundreds of GB live in that distribution's virtual disk on a drive of your choice,
  and Docker Desktop and its containers are not touched. Prefer it when the system drive is small,
  shared, or reports errors.

Either way, two things matter:

- **`docker compose run` needs `-T` when nothing is attached to it** (a script, a scheduled task, a
  background shell): without it the container exits at once and prints nothing. For example
  `docker compose run --rm -T musicbrainz createdb.sh -fetch`.
- **The data-use question.** Before its first download, `createdb.sh -fetch` asks "Are you planning
  to use this data for commercial or business purposes? (y/n)". It is MetaBrainz's licensing
  question: answer it yourself, honestly ([licensing](#musicbrainz-mirror-licensing)). The answer is
  kept as a marker file in the `dbdump` volume (`/media/dbdump/.for-non-commercial-use` or
  `/media/dbdump/.for-commercial-use`) and not asked again. An unattended run stops silently at the
  prompt: answer it once interactively first, or create the marker of your honest answer inside the
  musicbrainz container, for example
  `docker compose run --rm -T musicbrainz touch /media/dbdump/.for-non-commercial-use`.

<a id="musicbrainz-mirror-docker-desktop"></a>

#### A. Docker Desktop

Run the commands in PowerShell from the clone's folder unless a step says Git Bash (installed with
Git for Windows), which the `admin/` scripts need.

1. **Docker Desktop.** Install it with the WSL2 engine. Before the import, move its disk image to a
   large drive ([above](#musicbrainz-mirror-windows-disk)). The WSL2 virtual machine gets half of
   the computer's memory by default (`%UserProfile%\.wslconfig`, `[wsl2]` `memory=`); it has to hold
   Postgres's shared buffers, Solr's heap and the rest. Turn on **Start Docker Desktop when you sign
   in**: the containers restart with Docker (`restart: unless-stopped`), and the mirror answers only
   while Docker Desktop runs.
2. **Clone with LF line endings** on a drive with room:

   ```powershell
   git clone -c core.autocrlf=false https://github.com/metabrainz/musicbrainz-docker.git
   cd musicbrainz-docker
   git ls-files --eol | Select-String "w/crlf"    # should print nothing
   ```

   Git for Windows' default `core.autocrlf=true` checks out with CRLF every file the repository's
   `.gitattributes` does not pin to LF (it pins `*.sh`, `*.pl`, `*.pm` and `configure`). Among them
   are `default/replication.cron` (the crontab the container's cron reads), the shell snippet the
   image appends to its `.bashrc`, `default/postgres.env` and the other `admin/` scripts; a clone
   made with the default setting has them all with CRLF. Git Bash tolerates CRLF, but cron and bash
   inside the Linux containers, and bash in WSL, may not. To fix a clone without local changes to
   tracked files: `git config core.autocrlf false`, `git rm --cached -r -q .`, `git reset --hard`
   (the ignored `.env` and `local/` stay), then rebuild the images (`docker compose build`).
3. **`.env`** in the clone (git ignores it):

   ```ini
   MUSICBRAINZ_DOCKER_HOST_IPADDRCOL=127.0.0.1:
   COMPOSE_PATH_SEPARATOR=:
   COMPOSE_FILE=docker-compose.yml:local/compose/memory-settings.yml
   ```

   The first line publishes the web port on this computer only (`127.0.0.1:5000`) instead of every
   network interface ([security](#musicbrainz-mirror-security)). Compose separates `COMPOSE_FILE`
   entries with `;` on Windows, while the repository's `admin/configure` writes them with `:`, so
   the separator is set explicitly; `admin/configure add …` later appends to the list.
4. **Memory.** Postgres and Solr get about 2 GB each by default, which makes the import and the
   searches slow. Create `local/compose/memory-settings.yml`:

   ```yaml
   # Description: Customize memory settings
   services:
     db:
       command: postgres -c "shared_buffers=8GB"
     search:
       environment:
         - SOLR_HEAP=8g
   ```

   For example, give each 8 GB on a computer with 64 GB of RAM (and add the Postgres parameters
   `effective_cache_size` and `maintenance_work_mem` the same way). `docker compose config` checks
   the merged configuration; the `musicbrainz` service's port should show `host_ip: 127.0.0.1`.
5. **Build the images:** `docker compose build`.
6. **Import the database:** `docker compose run --rm musicbrainz createdb.sh -fetch` downloads the
   latest full data dumps and creates the database. It asks the data-use question first
   ([above](#musicbrainz-mirror-windows)); started from a script or in the background, add `-T`. It
   takes hours; watch the free space.
7. **Optional materialized tables** (several more GB; certain pages and features are faster):
   `docker compose run --rm musicbrainz bash -c 'carton exec -- ./admin/BuildMaterializedTables --database=MAINTENANCE all'`.
8. **Start it:** `docker compose up -d`. The website and web service answer on
   `http://localhost:5000`; the first start may take a few minutes while the server compiles its
   resources.
9. **Search indexes** (required for BeatNeat), either:
   - build them from the database: `docker compose exec indexer python -m sir reindex` (about
     4.5 hours with 16 CPU threads and 16 GB; `--entity-type <core>` indexes one core at a time), or
   - load the pre-built indexes of the latest dump (a 60 GB download):

     ```powershell
     docker compose up -d musicbrainz search
     docker compose exec search fetch-backup-archives
     docker compose exec search load-backup-archives
     docker compose exec search remove-backup-archives   # once searches answer well
     ```

10. **Replication** (in Git Bash). Copy your MetaBrainz access token, then:

    ```bash
    admin/set-replication-token          # paste the token; kept in local/secrets/
    admin/configure add replication-token
    docker compose up -d
    # Catch up once; watch the log until the run ends, then Ctrl+C:
    bash -c 'docker compose exec -T musicbrainz replication.sh &' && \
    docker compose exec musicbrainz /usr/bin/tail -f mirror.log
    # Then schedule it:
    admin/configure add replication-cron
    docker compose up -d
    ```

    The container's own cron then replicates every day at 03:00 UTC (`default/replication.cron`; a
    crontab of your own under `local/`, named by `MUSICBRAINZ_CRONTAB_PATH`, changes the time). The
    token file is a secret: never commit or share it.
11. **Skip live indexing.** The README calls it experimental and not stable; a scheduled reindex
    keeps search current instead ([keeping it current](#musicbrainz-mirror-freshness)).
12. **Check it and connect BeatNeat** ([verifying](#musicbrainz-mirror-verification),
    [connecting](#musicbrainz-mirror-settings)).

<a id="musicbrainz-mirror-wsl-distro"></a>

#### B. A WSL distribution of its own with Docker Engine

The mirror gets its own Linux distribution, imported into a folder on a large drive, with Docker
Engine installed from Docker's repository. Docker Desktop, if you have it, stays as it is.

1. **Download Ubuntu 24.04's official WSL image and check it** (PowerShell, in an empty folder):

   ```powershell
   $base = "https://cloud-images.ubuntu.com/wsl/releases/24.04/current"
   Invoke-WebRequest "$base/ubuntu-noble-wsl-amd64-wsl.rootfs.tar.gz" -OutFile ubuntu-noble-wsl-amd64-wsl.rootfs.tar.gz
   Invoke-WebRequest "$base/SHA256SUMS" -OutFile SHA256SUMS
   (Get-FileHash .\ubuntu-noble-wsl-amd64-wsl.rootfs.tar.gz -Algorithm SHA256).Hash
   Select-String "ubuntu-noble-wsl-amd64-wsl.rootfs.tar.gz" .\SHA256SUMS   # the same hash, in lower case
   ```

2. **Import it as a distribution** whose virtual disk lives on the large drive, for example
   `wsl --import mbmirror D:\WSL\mbmirror .\ubuntu-noble-wsl-amd64-wsl.rootfs.tar.gz`, then open it
   with `wsl -d mbmirror` (you are root in it).
3. **Turn on systemd**, so Docker starts as a service: write

   ```ini
   [boot]
   systemd=true
   ```

   to `/etc/wsl.conf`, leave the distribution, run `wsl --terminate mbmirror` and open it again.
4. **Install Docker Engine** from Docker's apt repository, following Docker's "Install Docker Engine
   on Ubuntu" page (the `docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-buildx-plugin` and
   `docker-compose-plugin` packages), then `systemctl enable --now docker`. Install `git` too.
5. **Clone inside the distribution's own file system**, for example
   `cd /root && git clone https://github.com/metabrainz/musicbrainz-docker.git`, not under
   `/mnt/d/…`: the Windows drives are slow from WSL, and a clone made by Git for Windows brings the
   CRLF risk of [step A2](#musicbrainz-mirror-docker-desktop). Linux git checks out LF.
6. **Then follow steps A3 to A12 inside the distribution**, with these differences:
   - `.env` needs no `COMPOSE_PATH_SEPARATOR` (`:` is the default on Linux):
     `MUSICBRAINZ_DOCKER_HOST_IPADDRCOL=127.0.0.1:` and
     `COMPOSE_FILE=docker-compose.yml:local/compose/memory-settings.yml`.
   - The `admin/` scripts run in the distribution's own bash; no Git Bash.
   - The memory override's sizes come out of WSL's memory: every WSL distribution, Docker
     Desktop's included, runs in the same WSL virtual machine, so `.wslconfig`'s limit covers them
     together.
7. **Reach it from Windows.** Ports bound to `127.0.0.1` inside WSL are reachable from Windows at
   `http://localhost:5000` through WSL's localhost forwarding, so BeatNeat's setting is the same
   as with Docker Desktop.
8. **Keep it running (optional).** WSL stops a distribution that no Windows process is attached to,
   even when systemd services run in it, and the mirror stops with it. For a permanent mirror, keep
   one process attached, for example a task at sign-in that runs
   `wsl -d mbmirror -- sleep infinity`, or adjust WSL's own idle settings (`.wslconfig`). Starting
   the distribution starts Docker, which restarts the containers (`restart: unless-stopped`).

The distribution's virtual disk (`ext4.vhdx` in the import folder) is dynamically expanding too and
does not shrink by itself; on a large data drive that matters much less. A spinning data drive
works, but the import and indexing take longer than on an SSD.

<details>
<summary>An example Windows setup, measured</summary>

| | |
|---|---|
| Placement | First Docker Desktop with its disk image on the system drive (an SSD). That drive logged bad blocks during the disk image's compaction, so the mirror moved to option B: a distribution `mbmirror` (Ubuntu 24.04) with its own Docker Engine on a large spinning data drive; Docker Desktop untouched |
| Docker | Docker Engine (`docker-ce`, the compose plugin) in the distribution; before, Docker Desktop 4.90 (WSL2 engine, WSL 2.6.3) |
| Clone | Inside the distribution's file system; `.env` and the memory override as above, validated with `docker compose config`. An earlier clone made on Windows with `core.autocrlf=true` had CRLF files until renormalized |
| Memory | 64 GB computer; Postgres `shared_buffers` 8 GB, Solr heap 8 GB |
| Image build | 8 minutes (`docker compose build`) |
| Docker Desktop's disk image | 441.5 GB on the system drive holding 122.9 GB before reclaiming; `fstrim` marked 72.4 GiB; `Optimize-VHD` then failed on the drive's CRC errors |
| Data-use question | Answered non-commercial (`/media/dbdump/.for-non-commercial-use`) |

</details>

<a id="musicbrainz-mirror-linux-macos"></a>

### Linux and macOS

Follow the README; it is written for these systems. On Ubuntu 24.04 or later it installs the
prerequisites with `sudo apt-get install docker.io docker-compose-v2 git`. The same advice applies:

- Publish the web port on loopback only (`MUSICBRAINZ_DOCKER_HOST_IPADDRCOL=127.0.0.1:` in `.env`);
  no `COMPOSE_PATH_SEPARATOR` is needed (`:` is the default there).
- With UFW, Docker's published ports bypass the firewall rules; the README points to
  [ufw-docker](https://github.com/chaifeng/ufw-docker). Binding to `127.0.0.1` avoids the exposure.
- Docker Desktop on macOS may give containers only 2 GB; the README says to raise it (Preferences >
  Resources > Memory) before the import. Its requirements name x86-64.
- Schedule the weekly reindex with cron, as the README shows (in `/etc/crontab`):

  ```text
  0 1 * * 7 YOUR_USER_NAME cd ~/musicbrainz-docker && /usr/bin/docker compose exec -T indexer python -m sir reindex
  ```

A mirror on another computer tha BeatNeat is a network mirror: it needs HTTPS
([security](#musicbrainz-mirror-security)).

<a id="musicbrainz-mirror-security"></a>

### Security

> [!CAUTION]
> Never publish the mirror's other services. Its Solr runs in a mode with a known
> privilege-escalation vulnerability, and its Postgres password is a public default.

- **Publish the web port on loopback.** Without `MUSICBRAINZ_DOCKER_HOST_IPADDRCOL=127.0.0.1:`
  Docker publishes port 5000 on every network interface, and anyone who reaches the computer reaches
  the mirror's website and web service.
- **Never publish the other services.** Leave out `admin/configure add publishing-all-ports` and
  `publishing-db-port`. The search service runs Solr 7 in standalone mode, which is vulnerable to
  privilege escalation
  ([CVE-2025-24814](https://lists.apache.org/thread/gl291pn8x9f9n52ys5l0pc0b6qtf0qw1); MetaBrainz is
  moving to Solr 9, SEARCH-685). Postgres (whose password is the public default in
  `default/postgres.env`) and Valkey are not configured for outside access either. By default they
  are reachable only on Docker's internal network.
- **A mirror on another computer** goes behind an HTTPS reverse proxy with a certificate this
  computer trusts (a public certificate, or your own certificate authority in the Windows
  certificate store's Trusted Root Certification Authorities), reachable from your network only. BeatNeat refuses plain `http://` to any host but this computer.
- **The access token** in `local/secrets/` is a credential: never commit, share or print it
  (`local/` is ignored by git).
- **What BeatNeat enforces** for the mirror: plain `http://` only for `localhost`, `127.0.0.1`
  and `::1`, with every address the name resolves to on loopback; otherwise `https://` with a
  verified certificate. Only that exact scheme, host and port is exempt from the public-address rule
  (its host may resolve to private addresses); addresses are still pinned per request, redirects
  refused, responses bounded and proxies ignored. musicbrainz.org itself is refused as a mirror, so
  its one request per second cannot be lifted
  ([data safety](data-safety.md#a-self-hosted-musicbrainz-mirror-0778)).
- **Keep it updated.** Security fixes arrive with musicbrainz-docker releases
  ([maintenance](#musicbrainz-mirror-maintenance)).

<a id="musicbrainz-mirror-freshness"></a>

### Keeping it current

- **The database: replication.** The container's cron applies the changes MusicBrainz published
  since the last run, every day at 03:00 UTC by default, so the database trails musicbrainz.org by
  up to about a day. A run skipped while the computer slept or Docker was not running is caught up
  by the next. Its log: `docker compose exec musicbrainz tail --follow mirror.log` (sometimes
  renamed `mirror.log.1` after a run).
- **Search: not replicated.** The search indexes change only when you rebuild them; the README
  suggests a weekly cron job. Until the next reindex, an entity added or renamed since the last one
  is found by a lookup by id but not by a search: a new release appears later in search than in
  lookups by id.
- **What that means for research.** Identification from a fingerprint starts from AcoustID's
  recording ids (lookups by id, current to the last replication); Deep Research and the album checks
  start from searches (current to the last reindex). A library of older music hardly notices. A
  release from the last few days may be missed until the next reindex; research it with the setting
  cleared (musicbrainz.org) if it matters.
- **Reindex on Windows** with Task Scheduler, while you are signed in (Docker Desktop runs only
  then). With Docker Desktop the working folder must be the clone, so Compose reads its `.env`:

  ```powershell
  $action  = New-ScheduledTaskAction -Execute "docker.exe" `
      -Argument "compose exec -T indexer python -m sir reindex" `
      -WorkingDirectory "D:\musicbrainz-docker"
  $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 1am
  Register-ScheduledTask -TaskName "MusicBrainz search reindex" -Action $action -Trigger $trigger
  ```

  With a distribution of its own (option B), the task's program is `wsl.exe` with the arguments
  `-d mbmirror -- docker compose --project-directory /root/musicbrainz-docker exec -T indexer python -m sir reindex`,
  or a cron job inside the distribution as on Linux (it runs systemd), as long as the distribution
  is kept running.

  A reindex keeps every CPU thread and Solr's heap busy for hours (about 4.5 hours with 16 threads
  and 16 GB). Schedule it when no research runs, and lower the mirror's request rate if research
  overlaps it.
- **Replication on Windows** needs no task: the container's own cron runs it (step A10 above),
  provided Docker Desktop, or the mirror's distribution, runs at that hour.

<a id="musicbrainz-mirror-settings"></a>

### Connecting BeatNeat

1. Check that the mirror answers searches ([verifying](#musicbrainz-mirror-verification)).
2. **Settings > Identification and research > MusicBrainz mirror**: `http://localhost:5000` (or
   `http://127.0.0.1:5000`, matching the loopback binding). The tool adds `/ws/2`; a URL that
   already ends in `/ws/2` is accepted too. Save. From any interface: `settings.update` (HTTP
   `PATCH /v1/settings`, MCP `settings_update`), for example `beatneat automation call
   settings.update --input '{"changes": {"musicbrainz_mirror_url": "http://localhost:5000"}}'`; an
   invalid URL is refused (HTTP 400).
3. Optionally set **MusicBrainz mirror requests per second**
   ([choosing the rate](#musicbrainz-mirror-rate)) and **MusicBrainz mirror: when it is down**
   ([when the mirror is down](#musicbrainz-mirror-down)).

> [!NOTE]
> The mirror URL and its rate are machine-local: settings profiles neither export nor import them,
> so each computer names its own mirror. **MusicBrainz** (`musicbrainz_enabled`) and **Network
> privacy** (`online_lookup_enabled`) must still be on.

| | With a mirror set |
|---|---|
| What goes to it | Every MusicBrainz web-service request: identification (the recordings AcoustID names), Deep Research, artwork discovery (other editions, the album search, the lookup behind linked Discogs artwork), Fanart.tv's artist lookup and representative covers' MusicBrainz requests |
| Rate | `musicbrainz_mirror_requests_per_second` (10, 1-50), one limiter per process shared by every lane and caller, with **Research share of provider rates** applying as for every provider; **MusicBrainz requests per second** then governs only fallback requests to musicbrainz.org |
| Circuit breaker | Its own (`MusicBrainz mirror`), with the rules every provider has: two consecutive retryable failures (429, 5xx, network) open it by default, the cooldown runs 45 s, 90, 180, then 300 s, a probe closes it, and its state survives restarts. musicbrainz.org's breaker is separate |
| Retries and timeouts | As for musicbrainz.org: 20 s per request; identification's MusicBrainz client retries 429 and 5xx up to three attempts |
| Cache | Shared with musicbrainz.org's answers (the same keys; the cache does not record which server answered), with the same retention (lookups by id 180 days, searches `cache_ttl_days`). Switching either way keeps it |
| Links | Still open musicbrainz.org |
| Mirror down | By default a lookup the mirror does not answer goes to musicbrainz.org at its one request per second; it can wait or fail instead ([below](#musicbrainz-mirror-down)) |

<a id="musicbrainz-mirror-rate"></a>

#### Choosing the request rate

- **10 per second (the default)** is ten times musicbrainz.org's limit, which a local
  musicbrainz-docker answers comfortably.
- **The limit is per process.** The desktop app and an automation server each have their own
  limiter: two processes researching at 10 per second can send 20.
- **The mirror's capacity.** Its MusicBrainz server runs 10 worker processes by default
  (`MUSICBRAINZ_SERVER_PROCESSES`), and searches go to Solr, whose speed depends on its heap.
- **Raise it** (20-25, say) when `system.activity` shows research waiting long for the
  `musicbrainz mirror` limiter (`provider_limiters`) while the mirror's containers have CPU to spare
  (`docker stats`).
- **Lower it** when the mirror answers slowly or with errors (its breaker opens, tracks show
  Provider Retry Queued), and during a reindex.

Within the research budgets, the rate changes how long research waits, not what it decides.

<a id="musicbrainz-mirror-verification"></a>

### Verifying

1. **The web service answers searches.**
   `http://localhost:5000/ws/2/recording?query=yesterday&fmt=json` returns recordings, for example
   in PowerShell
   `(Invoke-RestMethod "http://localhost:5000/ws/2/recording?query=yesterday&fmt=json").count`
   prints a number above zero. An error or nothing means the search indexes are missing or the
   search service is down. A lookup by id (`/ws/2/recording/<mbid>?fmt=json`) should match the same
   URL on `https://musicbrainz.org`, apart from changes since the last replication.
2. **BeatNeat uses it.** `settings.get` (HTTP `GET /v1/settings`, MCP `settings_get`, or
   `beatneat automation call settings.get`) shows `musicbrainz_mirror_url` and
   `musicbrainz_mirror_requests_per_second`. After some research, `system.activity`'s
   `provider_limiters` lists a `musicbrainz mirror` limiter at the configured rate, Full Auto's and
   the retry runs' `provider_circuit_breakers` list a `MusicBrainz mirror` breaker, and
   `system.status` reports `musicbrainz_mirror`.
3. **Results agree.** Because the cache is shared, researching tracks again mostly reuses
   musicbrainz.org's cached answers. To exercise the mirror, pick 10-20 tracks never researched (or
   whose cached answers have expired), run Deep Research on them (the desktop, or
   `library.deep_research` with their paths), and check each proposal against musicbrainz.org (the
   Evidence links open it). Differences should be explained by freshness (replication, the search
   index's age). The run summary's `Timing:` line should show far less time queued for shared
   provider rate limits.

<a id="musicbrainz-mirror-down"></a>
<a id="musicbrainz-mirror-fallback"></a>

### When the mirror is down

What a lookup does while the mirror does not answer is a setting, **MusicBrainz mirror: when it is
down** (`musicbrainz_mirror_fallback`, Settings > Identification and research):

| Choice | Value | What a lookup does |
|---|---|---|
| Ask musicbrainz.org at 1 request/s (default, recommended) | `public_rate_limited` | The same request (the same path and query under `https://musicbrainz.org/ws/2`, with the project's User-Agent) goes to musicbrainz.org through the public service's own client: its shared one-request-per-second limiter, breaker and coalescer. The fallback never exceeds MusicBrainz's published rate, whatever the mirror's rate was |
| Wait for the mirror | `wait` | The request waits for the mirror's shared cooldown to end (in short steps that honour cancellation) and asks the mirror again, for at most **MusicBrainz mirror: longest wait** (`musicbrainz_mirror_wait_seconds`, 300 s, 10-3,600) in all; then it fails |
| Fail | `fail` | The request fails at once |

- **"Does not answer"** means a transport failure (refused, reset, timed out, unresolvable), the
  mirror's breaker cooldown, or HTTP 500/502/503/504 (Solr answers 503 for minutes after a
  restart). Any other answer (a 404 for an unknown id, a 400) is the mirror's own answer and is used
  as it is.
- **When lookups fail** (`wait` or `fail`): the requests count toward the mirror's circuit breaker;
  after two consecutive failures (by default) it pauses them, and the tracks wait in the provider
  retry queue (Provider Retry Queued, retried after 30 s, doubling to 6 hours). Full Auto's result
  and the provider retry runs report the open breaker (`provider_circuit_breakers`; the retry runs
  also name it in `deferred_open_circuit_providers`). While lookups fall back to musicbrainz.org
  (the default), the mirror's open breaker does not hold up the research completion pass.
- **Health.** `system.status` reports `musicbrainz_mirror`: its state, last success and failure,
  consecutive failures, the shared cooldown, and the fallback's requests. **MusicBrainz mirror:
  health check** (`musicbrainz_mirror_health_check_minutes`, 5 minutes, 0-120; 0 reports only what
  lookups saw) asks the mirror in the background whether it answers, and **MusicBrainz mirror:
  outage alert** (`musicbrainz_mirror_alert_minutes`, 10 minutes, 1-1,440) is how long it must not
  answer before a long outage is reported.

> [!TIP]
> With the default, MusicBrainz queries go to musicbrainz.org while the mirror is down, so the
> outage costs speed rather than research. Choose **Wait for the mirror** or **Fail** if
> MusicBrainz queries must never leave your computer or network: a silent switch would otherwise
> send musicbrainz.org traffic you chose not to send.

- **Usual causes:** Docker Desktop not running (not signed in yet, or closed), the mirror's WSL
  distribution stopped (nothing kept it running), the containers stopped or paused (a disk guard, a
  compaction), the search service still starting or out of memory, an upgrade or reindex in
  progress, a changed port.
- **Bring it back:** start Docker Desktop (or the distribution: `wsl -d mbmirror`),
  `docker compose up -d` in the clone, and check it
  ([verifying](#musicbrainz-mirror-verification)); due retries run with the next Full Auto or
  processing pass, or `library.provider_retries.run_due`.
- **Switch back to musicbrainz.org:** clear **Settings > Identification and research > MusicBrainz mirror** and Save
  (or `settings.update` with `{"changes": {"musicbrainz_mirror_url": null}}`). Research continues at
  one request per second. The cache stays valid, and musicbrainz.org's breaker never saw the
  mirror's failures.

<a id="musicbrainz-mirror-maintenance"></a>

### Maintenance and upgrades

- **No backups needed.** Everything in the mirror can be imported again from MetaBrainz's dumps, and
  BeatNeat keeps nothing in it. Leave its volumes (or Docker Desktop's disk image) out of your
  backups.
- **Disk growth.** Replication adds every day's changes, rebuilt images keep their predecessors, and
  on Windows the disk image never shrinks by itself. Check from time to time: `docker system df`,
  and on Windows the VHDX's size against the usage inside
  ([reclaiming](#musicbrainz-mirror-windows-disk)).
- **Cleanup.** The README's `docker system prune --all` also removes every unused image of other
  projects on the same Docker (CI runners, other stacks), and plain `docker system prune` removes
  their stopped containers. On a shared Docker, prefer removing the mirror's old images by name.
- **Upgrades.** Keep the clone's tracked files unchanged (`git status`), check the version
  (`git describe --dirty`), and follow the update instructions of the
  [musicbrainz-docker releases](https://github.com/metabrainz/musicbrainz-docker/releases).
  MusicBrainz schema changes are announced by MetaBrainz; after one, replication cannot continue
  until the mirror is upgraded the documented way. Check the mirror again after an upgrade.
- **Removal.** From the clone: `docker compose down --remove-orphans --rmi all --volumes`, then
  delete the folder. On Windows, compact the disk image afterwards to get the space back.

<a id="musicbrainz-mirror-troubleshooting"></a>

### Troubleshooting

<details>
<summary>Symptoms, likely causes and what to do</summary>

| Symptom | Likely cause | What to do |
|---|---|---|
| Saving the setting fails: "Plain http:// is accepted only for this computer" | An `http://` URL naming another host | Use `https://` behind a reverse proxy, or run the mirror on this computer |
| "musicbrainz.org is the public service, not a mirror." | The URL names musicbrainz.org | Clear the setting instead |
| "A mirror URL must not carry a query or fragment." or "… credentials." | More than a base URL | Scheme, host, port (and optionally `/ws/2`) only |
| Tracks wait as Provider Retry Queued; the `MusicBrainz mirror` breaker is open | The mirror is unreachable or failing, and lookups wait or fail (`musicbrainz_mirror_fallback`) | `docker compose ps`, `docker compose logs --tail 100 musicbrainz search`; start Docker Desktop, `docker compose up -d` ([down](#musicbrainz-mirror-down)) |
| Research slows to one MusicBrainz request per second; `system.status` shows the fallback's requests | The mirror does not answer and lookups fall back to musicbrainz.org (the default) | Bring the mirror back ([down](#musicbrainz-mirror-down)) |
| Lookups by id work, searches fail or return nothing | No search indexes yet, or Solr out of memory | Build or load the indexes (step A9); raise `SOLR_HEAP` |
| Nothing answers on port 5000 although the containers run | First start still compiling resources, or another port (`MUSICBRAINZ_WEB_SERVER_PORT`) | Wait a few minutes; `docker compose ps` shows the published port |
| Requests refused as a redirect | The reverse proxy redirects (to HTTPS, another host name, a trailing slash) | Set the setting to the final `https://` address |
| Certificate error with a network mirror | Its certificate is not trusted by this computer | Install your certificate authority in Trusted Root Certification Authorities, or use a public certificate |
| Results differ from musicbrainz.org | Replication behind, or the search index older than the database | Check `mirror.log`; reindex |
| Scheduled replication never runs (`mirror.log` unchanged) | Docker (Desktop, or the mirror's distribution) not running at 03:00 UTC, or `default/replication.cron` checked out with CRLF | Keep it running ([step B8](#musicbrainz-mirror-wsl-distro)); restore LF line endings (step A2) |
| `$'\r': command not found` from an admin script (WSL bash) | A CRLF checkout | Restore LF line endings (step A2), or clone inside WSL (step B5) |
| `docker compose run` exits at once and prints nothing | Started without a terminal (a script, a scheduled task, a background shell) | Add `-T` ([setup](#musicbrainz-mirror-windows)) |
| `createdb.sh -fetch` never downloads and prints nothing | It waits for the data-use question | Answer it interactively, or create the marker of your honest answer in `/media/dbdump` ([setup](#musicbrainz-mirror-windows)) |
| The mirror stops answering some time after its WSL window closed | WSL stopped the distribution: no Windows process was attached | Keep one attached ([step B8](#musicbrainz-mirror-wsl-distro)) |
| `Optimize-VHD` fails with 0x80070017 | A CRC data error reading the drive | Check the drive (System log: disk, Event ID 7); move the mirror off it ([option B](#musicbrainz-mirror-wsl-distro)) |
| Compose cannot find the files `COMPOSE_FILE` names, on Windows | Compose's separator there is `;` | `COMPOSE_PATH_SEPARATOR=:` in `.env` |
| The system drive fills during the import | Docker Desktop's disk image grows there | Pause the containers, free space, move the disk image or use option B ([disk](#musicbrainz-mirror-windows-disk)) |
| The import or indexing is very slow, or `CreateIndexes.sql` loses its connection | Postgres and Solr at their 2 GB defaults, containers short of memory, a spinning disk, a clone under `/mnt/…` | The memory override (step A4), more memory for WSL or Docker Desktop, an SSD, a clone inside the distribution |

</details>

<a id="musicbrainz-mirror-licensing"></a>

### Privacy and licensing

**Privacy.** With a mirror set, MusicBrainz queries (the titles, artists and MusicBrainz ids of your
files' research) stay on this computer, or your network for a network mirror, while the mirror
answers; musicbrainz.org receives none of them unless the mirror is down and lookups fall back to it
(the default, [above](#musicbrainz-mirror-down)). The mirror itself contacts MetaBrainz to download
the dumps, the replication changes (with your access token) and, if you choose, the search
archives. The other providers receive their queries as before
([not covered](#musicbrainz-mirror-not-covered), [privacy](privacy.md#network-behavior)).

**Licensing** (see musicbrainz.org's [data licence](https://musicbrainz.org/doc/About/Data_License)
and [database](https://musicbrainz.org/doc/MusicBrainz_Database) pages for the current terms):

- **Core data**, CC0 (effectively public domain, no restrictions): artists, recordings, releases,
  release groups, labels, works, areas, events, places, series, instruments, genres, mediums,
  relationships and URLs, CD stubs.
- **Supplementary data**, CC BY-NC-SA 3.0 (non-commercial, with attribution, share-alike):
  annotations, ratings, derived statistics, search indexes, edit history and non-personal user data.
  This includes genre tags on particular artists, releases and other entities. The genre list and
  genre relationships are CC0 core data. BeatNeat reads the supplementary tags for missing genres
  and uses the CC0 list and relationships for the bundled genre hierarchy.
  The Live Data Feed (the replication changes) is under the supplementary licence.
- **Access.** MetaBrainz asks for an account with a verified email address to use its datasets and
  the Live Data Feed, and replication needs the account's access token. Personal, non-commercial use
  is free; companies with current or expected revenue need a commercial account
  ([account types](https://metabrainz.org/supporters/account-type)). musicbrainz-docker asks the
  same question before its first download ([the data-use question](#musicbrainz-mirror-windows));
  only you can answer it.
- **Cover images** are not MusicBrainz data: the Cover Art Archive provides them, and a mirror does
  not hold them.

## Mood model sources

BeatNeat uses Essentia for non-commercial purposes. The optional Mood setup
downloads and verifies the original Essentia ONNX weights from the Music Technology Group,
Universitat Pompeu Fabra. Essentia models: Creative Commons Attribution-NonCommercial (the model
page says BY-NC-SA 4.0; the licence file names BY-NC-ND 4.0). Downloaded unmodified from upstream;
not redistributed by BeatNeat. The installer also downloads the pinned Apache-2.0 LAION CLAP
checkpoint. Track audio stays on your computer after installation.
[Essentia model page](https://essentia.upf.edu/models.html)
[Essentia licence file](https://essentia.upf.edu/models/LICENSE)
[LAION CLAP checkpoint](https://huggingface.co/laion/clap-htsat-unfused/tree/79b58ed25fc00386262a2bea4b19fd21dc4310a0)

## Related documentation

- [Documentation index](README.md)
- [User guide: providers and accounts](user-guide/providers-and-accounts.md)
- [How BeatNeat works](business-logic.md): provider limits, rate settings and every rule research
  applies
- [Privacy](privacy.md): what leaves your computer and how credentials are stored
- [Data safety](data-safety.md): what BeatNeat reads and writes, and the mirror's safety rules
- [Automation](automation.md): `settings.update`, `system.status`, `system.activity` and the other
  operations named here
