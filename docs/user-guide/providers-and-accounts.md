# Providers and accounts

**[User guide](../user-guide.md)** · Previous: [Fingerprinting](fingerprinting.md) · Next: [Identification and research](identification-and-research.md)

Online lookup is off until you enable it. MusicBrainz, AcoustID and the other catalogs each keep
their own rate limits, and every secret lives in Windows Credential Manager, never in settings.
See [Providers](../providers.md) for each service's details and [Privacy](../privacy.md) for what is
sent.

## MusicBrainz

Read-only MusicBrainz `/ws/2` lookups need no MusicBrainz username or password. BeatNeat sends a
responsible application `User-Agent`, uses the shared throttling and retry policy, and caches
non-secret responses.

<a id="musicbrainz-mirror-how-to"></a>

## Your own MusicBrainz mirror (optional)

musicbrainz.org answers one request per second, and research asks it about 14 times per new track. A
MusicBrainz server you run yourself (a mirror) answers many more and keeps research going when
musicbrainz.org is down. It is a real server: MetaBrainz's musicbrainz-docker with indexed search,
about 350 GB of disk, 16 GB of RAM and an import of several hours, plus a daily replication and a
weekly search reindex.

[Hosting MusicBrainz locally](../providers.md#musicbrainz-local-hosting) has the full guide (Windows
with Docker Desktop or a WSL distribution of its own, security, upkeep, troubleshooting). In short:

1. Set up musicbrainz-docker with its web port on this computer only, import the database, build
   or load its search indexes, and turn on replication.
2. Check it: `http://localhost:5000/ws/2/recording?query=yesterday&fmt=json` returns recordings.
3. In **Settings > Identification and research > MusicBrainz mirror**, enter
   `http://localhost:5000` (the app adds `/ws/2`) and save. **MusicBrainz mirror requests per second** (default 10) sets its pace. Both
   settings (`musicbrainz_mirror_url`, `musicbrainz_mirror_requests_per_second`) are
   machine-local, so settings profiles do not carry them.

Every MusicBrainz request then goes to the mirror. The Cover Art Archive, AcoustID, Discogs,
Deezer, Apple and Wikidata keep their own servers, and links still open musicbrainz.org. Clear the
setting to go back to musicbrainz.org; the cache stays valid either way.

When the mirror does not answer (a transport failure, its shared cooldown, or HTTP 500, 502, 503 or
504), **MusicBrainz mirror: when it is down** (`musicbrainz_mirror_fallback`) decides what a
lookup does:

| Choice | What happens |
|---|---|
| **Ask musicbrainz.org at 1 request/s** (`public_rate_limited`, default) | The lookup goes to musicbrainz.org at one request per second, with the app's `User-Agent` and no credential, through the public rate limiter and circuit breaker. |
| **Wait for the mirror** (`wait`) | The lookup waits for the mirror, at most **MusicBrainz mirror: longest wait** (`musicbrainz_mirror_wait_seconds`, 300 s, 10-3,600). |
| **Fail** (`fail`) | The lookup fails, and the track waits as **Provider Retry Queued** until the mirror answers. |

`system.status` asks the mirror in the background whether it answers
(`musicbrainz_mirror_health_check_minutes`, every 5 minutes; 0 uses only what lookups saw) and
reports a long outage once it has not answered for `musicbrainz_mirror_alert_minutes` (10).

**A busy or slow mirror.** A mirror whose search index is cold (just restarted, or its memory
reclaimed) gives each search a few seconds and then answers 503. Such a "busy" answer (503 or 504)
is asked the mirror again after 2, 4 and 8 seconds before it counts toward the mirror's cooldown
and goes to the choice above: **MusicBrainz mirror: busy retries**
(`musicbrainz_mirror_busy_retries`, 3; 0 counts the first busy answer at once). A big browse (a
release group's editions with their tracks, a recording's releases, an act's singles) may take at
most **MusicBrainz browse: time limit** (`musicbrainz_browse_time_limit_seconds`, 60 s, 10-600),
its answer included; past it the browse is a slow answer that goes to the choice above and never
counts toward a cooldown. From a mirror these browses also ask for 10 editions a page instead of
25. Without these retries, a cold mirror whose searches answered 503 for minutes opened its
cooldown four times (45, 90, 180 and 300 seconds), every lookup in those windows went to
musicbrainz.org at one request per second, and one release browse took 191 s.

## AcoustID

A fingerprint lookup uses two keys. Settings names them as AcoustID's
[web service page](https://acoustid.org/webservice) does:

| Settings row | AcoustID calls it | Where it comes from |
|---|---|---|
| **AcoustID application API key** | Application key, the application's API key | Included when the row says **Built in**. Otherwise [register your own application](https://acoustid.org/new-application). |
| **AcoustID user API key** | User key, the user's API key | Connect your account in Settings or copy your key from [AcoustID's API key page](https://acoustid.org/api-key) |

They are two different keys. The key on the API key page is your **user** API key: it does not
work as the application API key. AcoustID needs the user API key for lookups from January 1,
2027. [AcoustID's announcement](https://github.com/acoustid/acoustid-blog/blob/master/content/posts/2026-11-19-user-api-keys-required-for-lookups.md)
BeatNeat already waits for both keys before sending a new fingerprint lookup. You can still
use cached results, calculate fingerprints locally and carry on with other work.

In [first-run setup](the-desktop-app.md#first-run-setup), choose **Allow online lookups** and
**Connect account…**. AcoustID uses your free account to authorise fingerprint lookups.
The connection saves your online permission and any application key you typed immediately.
Closing setup keeps those choices. You can turn off online requests again in Settings.

Open **Settings > Identification and research > Online sources** to store the application API key
if needed and connect your account later.

1. If **AcoustID application API key** says **Built in** or **Set**, go to step 2.
   Otherwise choose **Register your own application** and then **Change…** to store its key.
   Use **Use my own key…** to override an included key. Your saved reference takes priority,
   even when its entry cannot be read. Health reports an invalid built-in key without showing it.
   Register your own application if you build BeatNeat yourself or distribute a fork.
   From an interactive terminal you can also run:

   ```powershell
   uv run keyring set beatneat acoustid
   ```

   Enter the key at the keyring prompt, then save the reference with a settings update:

   ```powershell
   beatneat automation call settings.update --input-file changes.json
   ```

   where `changes.json` holds `{"changes": {"acoustid_credential_ref": "keyring:beatneat/acoustid"}}`.
2. Turn on **Allow online identification requests** under **Network privacy** and save.
3. Beside **AcoustID user API key**, choose **Connect account…**. In your browser,
   sign in to AcoustID and approve the request. To approve on another device, choose **Copy code**
   and enter the code at [acoustid.org/link](https://acoustid.org/link). If the code expires,
   choose **Get a new code**. **Cancel** or closing the dialog ends the wait.
   If AcoustID briefly stops answering after you get a code, keep the dialog open.
   BeatNeat checks again until the code expires.
4. Enable AcoustID and MusicBrainz for fingerprint lookups and save.

Approval saves your AcoustID user API key in the operating system's credential store. It can
replace a saved user API key. Connecting sends no fingerprint or track information. To connect in the
desktop, leave Safe Mode and use the window that holds writing. If the automation server
on this computer answers, choose **Take over writing…**. If another window holds writing,
close that window when you finish there. Stop an automation helper in the app that started
it. You can keep reading here and connect your account when this window can write again.

To paste a key yourself, choose **Enter a key…**. **Open your API key page** takes you to
AcoustID, where you can sign in and copy the key. Paste it in the masked field and choose
**Save**. An existing contribution key also works. If the row says **Set**, choose **Change…**
to see both **Connect account…** and **Enter a key…**. For a terminal connection, run
`beatneat automation acoustid-link`. Use `--no-browser` to open the page yourself. Press
Ctrl+C to cancel.

Before BeatNeat stores either key, it compares it with the other stored key. The same key in
both rows is refused with: "The application API key is the same as your user API key." Neither
key is shown: the two are compared as hashes in memory.

<a id="keys-in-a-read-only-window"></a>

**Keys in a read-only window.** A window is read-only while another process, such as the
automation server, holds the database writer lease. You can still store and clear keys there,
without taking over writing:

- The key goes straight to Windows Credential Manager, and its row shows the new state at once.
- When a key also needs its reference saved in Settings (a first application API key, a Plex
  token or a Discogs token), the window saves the reference through the background server that
  holds the lease. The row then says "Its reference was saved through the background server."
- With no background server to ask, the row says so. Once this window can write, choose
  **Save** again to save the reference.
- The AcoustID user API key, the AI provider keys and the media server credentials need no
  reference, so they are ready to use at once.

When you supply an application key, Settings holds its opaque reference. The user API key
lives in the credential store under its own entry. For a terminal setup, run
`uv run keyring set beatneat acoustid-user` and enter the key at the prompt.

If the user API key is missing, BeatNeat pauses new fingerprint requests until you store it.
Cached matches are still usable. **AcoustID user API key** in Settings shows the current key
state above the lookup requirement. Point at the state for details. For the same status in a
script, run `beatneat automation status`, call `GET /v1/system/status`, or use the MCP tool
`system_status`.

<a id="rejected-provider-key"></a>

**When AcoustID rejects a key.** If AcoustID refuses a key (its errors 4, 6 and 17), the key
itself was refused, not the file. BeatNeat pauses AcoustID lookups instead of failing every
file, and says which key and why:

- **Error 4, "invalid API key"**: the application API key was refused. The banner **AcoustID
  rejected the application API key** names the most common mix-up: the key from the API key page
  is your user API key, and the application API key comes from an application you register. When
  the two stored keys are the same key, it says so: "The application API key is the same as your
  user API key."
- **Error 6, "invalid user API key"**: the banner **AcoustID rejected your user API key** points
  to the API key page and to **AcoustID user API key**.
- **Error 17, "unknown application"**: register your own application and store its API key.

**Open AcoustID settings** focuses **Change…** beside the key that was refused. System status
lists the refusal under the provider credentials with its attention line and next step. Store the
right key and the pause ends at once. A key changed another way is tried on the next lookup, and
any successful lookup ends the rejection everywhere. The files whose lookup was refused stay
retryable: the next **Process** identifies them again once the key works, also those Deep
Research researched meanwhile without a fingerprint match.

A quota or an outage leaves them retryable the same way; only a refusal of the file's own request
(an invalid fingerprint) is final. A Discogs token (HTTP 401) and a Plex token (HTTP 401) the
service refuses show the same banner and status entry for their own **Change…** button. The key is
never shown, stored or logged, only which provider refused it, when and why.

### Contribute a fingerprint link

A contribution shares one manually approved match with AcoustID. In **Settings > Identification and
research > Online sources**, enable **AcoustID contributions**. Use your existing AcoustID user
API key or [connect your account](#acoustid). Use the included application key or your own.
Keep AcoustID and Network privacy enabled, then save Settings. A contribution with
the same key in both rows is refused before anything is sent.

In **Review**, select one track with a strong fingerprint match you have manually approved and
choose **Contribute to AcoustID…** from **More** or the track's right-click menu before applying
any tag changes. BeatNeat checks the
current fingerprint again and shows the exact fingerprint, duration in seconds, and MusicBrainz
recording ID. Choose **Send contribution** to send those three values and the two authentication
keys. The audio, tags, and path stay on your machine. The remote contribution is permanent.

AcoustID queues accepted contributions for processing. BeatNeat records the receipt locally.
If the receipt cannot be verified, the app blocks another attempt for the same link to avoid
sending it twice. Full Auto never contributes. For scripted calls, see the
[automation guide](../automation/review-and-apply.md#contribute-to-acoustid).

<a id="storing-provider-credentials"></a>

## Other credentials

Every credential is stored in Windows Credential Manager; settings keep only a reference to it
([Where your keys are kept](#where-your-keys-are-kept)).

| Service | Credential reference | What it adds |
|---|---|---|
| Plex | `keyring:beatneat/plex` | The Plex token, sent only as a Plex request header (see [Plex](plex.md)). |
| Discogs | `keyring:beatneat/discogs` | A personal access token authenticates the linked-release artwork requests. Discogs master search confirms a song on the master's own tracklist. |

1. **Discogs catalog** (optional). Enable the row, choose **Change…** and paste a Discogs personal
   access token. The default reference is
   `keyring:beatneat/discogs`. Save settings. See [Discogs in Deep
   Research](identification-and-research.md#discogs-in-deep-research) for what it adds.
2. **Artwork sources** (optional). Set up fanart.tv, TheAudioDB, [Last.fm](#lastfm-covers)
   and Brave Image Search under **Settings > Covers and art > Cover sources**.

MusicBrainz, Wikidata, Apple, Deezer and the Cover Art Archive need no account.
Picture downloads pause when a service asks BeatNeat to wait or repeatedly refuses access.
Pictures already in memory remain available.

If Deezer refuses 20 requests in a row with refusals on at least 3 of the last 7 days (UTC),
BeatNeat tries it once a day and searches go on without it. A lost connection counts only
if another service answered in the last minute. BeatNeat sends no extra requests to check. You can also turn off **Ask Deezer** in **Settings > Identification and research > Request rates
and outages**.

## Where your keys are kept

Every key and token is in your computer's credential store. On Windows that is Credential
Manager, which lists them under **Generic Credentials** as `beatneat` or, for example,
`plex@beatneat`.

BeatNeat 0.9.0 and earlier used the app's former name, `mp3-cleaner`. You don't have to enter
those keys again.

- **Copied when first needed.** BeatNeat copies the key to the new name and reads the copy back.
  If it can't make the copy, it goes on using the earlier entry.
- **The earlier entry stays,** so an [earlier version](../beatneat-upgrade.md#going-back) still
  works. When you replace a key in BeatNeat, it changes in both places.
- **Removing a key in BeatNeat removes both entries.** If you remove one yourself, remove the
  `mp3-cleaner` entry first and then the `beatneat` one. Otherwise BeatNeat copies the old key
  again.

For example, to remove the Plex token from a terminal:

```powershell
uv run keyring del mp3-cleaner plex
uv run keyring del beatneat plex
```

"Not found" for one of them is fine. It means that the key was never saved under that name.

If a script of yours runs `keyring set mp3-cleaner …`, change the name to `beatneat`. BeatNeat reads
its own entry first, so a key set under the earlier name would not be used.

> [!NOTE]
> Deep Research works when online lookup and MusicBrainz are enabled, even if AcoustID is disabled
> or has no stored key; its Wikidata corroboration uses the same online-lookup consent. A current
> local fingerprint is still required, because it supplies trustworthy duration evidence.

## Last.fm covers

Last.fm covers are off by default. BeatNeat ships no Last.fm key and keeps your existing choice.
You need your own API key and an active Last.fm Pro account. The
[Last.fm API terms](https://www.last.fm/api/tos) allow small, personal, non-commercial projects
only.

> [!WARNING]
> Last.fm's API terms (sections 4.1 and 5.1.8) don't allow programs to use its images. If you
> switch this on, you do so under your own Last.fm key and account.

Only you can turn this on, under **Settings > Covers and art > Cover sources** in the desktop
app. Each time you switch from off to on, BeatNeat shows that warning once. **Cancel** leaves
covers off. Turning them off needs no confirmation. **Test** checks the saved key without
showing any Last.fm data.

With online lookups and Last.fm covers on, a cover search can send the artist and album names
to Last.fm. **Data from Last.fm** links to the source page when available.
[Powered by AudioScrobbler and Last.fm](https://www.last.fm/).
[Last.fm genre evidence](tools.md#lastfm-genre-evidence) remains unavailable until Last.fm
approves the attribution badge and its placement.

## Test a stored key

Choose **Test** beside a stored key in Settings. Navidrome uses **Check connection**. The
result appears in the same row.
Use **Cancel** to end and dismiss a running check. Test works in a read-only desktop
window.

A test follows the same network rule as the feature that uses the key. When that
feature may not go online, the row says why and sends nothing:

- **Identification and recognition services** (AcoustID, Discogs, Fanart.tv, TheAudioDB,
  Last.fm, Brave Image Search and AudD) follow **Network privacy**. It must be set to
  **Allow online identification requests**, and saved.
- **Plex** runs whenever **Test & Discover** can. **GitHub** runs whenever **Check for
  updates** can. Both run whenever Safe Mode is off.
- **Jellyfin, Emby, Navidrome and Lidarr** follow each server's **Enabled** switch.
- **The Assistant's key** follows **Offer the Assistant**. It also runs when an AI
  evidence feature uses that provider.
- **Safe Mode** sends nothing, so no test runs.

The row reports one plain result:

- **OK**: the key works. Discogs and GitHub also name the account.
- **Rejected**, **expired**, or **waiting for approval** (an AcoustID user key).
- **No permission** for the request.
- **Rate-limited**: try again later.
- **Can't reach the service**, or **timed out**.

The key is never shown, logged or returned.

A check sends read-only requests and shares no music, fingerprints, track details or Assistant
conversation. Navidrome checks the account and scan permission before reading scan status.
Other providers send at most one request. AudD checks the prepaid balance
without spending a recognition credit. Brave Image Search uses one request from its
normal search allowance. For AcoustID's user key, store the separate application key
first. Save the server address for Plex or an OpenAI-compatible endpoint before
testing its key. A compatible endpoint may grant anonymous access to its model list.
In that case the test reports that it could reach the endpoint and explains the limit
of that check.

## Request rates and the cache

**Settings > Identification and research** holds online-lookup enablement, per-provider
enablement and the credential references (**Online sources**), and the request rates (**Request
rates and outages**). The cache duration and the cache volume's thresholds are in **Settings >
Library and scanning > Disk space and cache**. Each provider has its own rate:

| Setting | Key | Default |
|---|---|---|
| **MusicBrainz requests per second** | `musicbrainz_requests_per_second` | 1.0 (MusicBrainz's limit) |
| **Ask Deezer** | `deezer_enabled` | On |
| **Deezer requests per second** | `deezer_requests_per_second` | 2.0 |
| **Apple iTunes requests per second** | `itunes_requests_per_second` | 0.3 |
| **AcoustID requests per second** | `acoustid_requests_per_second` | 3.0 |
| **Requests per second** (every other provider) | `provider_requests_per_second` | 1.0 |
| **MusicBrainz mirror requests per second** | `musicbrainz_mirror_requests_per_second` | 10 (applies only to a MusicBrainz server of your own, see [your own mirror](#musicbrainz-mirror-how-to)) |
| **Cache retention** | `cache_ttl_days` | 30 days |
| **Cache volume: warn below** (this computer only) | `cache_space_warning_percent` | 15 % free |
| **Cache volume: danger below** (this computer only) | `cache_space_danger_percent` | 5 % free |
| **MusicBrainz id lookups kept** | `musicbrainz_fixed_id_cache_days` | 180 days |

**MusicBrainz id lookups kept** keeps lookups of recordings and release groups by id longer than
searches; shortening **Cache retention** prunes them only after this many days.

- **Cache retention** is a drop-down of common durations and **Unlimited**. The page reports the
  cache's total logical bytes, the provider-record and file counts, and the free share of the
  volume that holds the cache.
- Reducing the retention prunes only older designated cache files and normalized provider-cache
  records, then reports the exact counts and logical bytes reclaimed.
- It never removes the live data kept in the cache folder, and doesn't count it as cache:
  - the copy of your Plex plays, and a damaged copy set aside;
  - the Plex facts for Duplicates review;
  - the saved duplicate comparison, and a paused comparison's progress;
  - paused CSV exports of a saved view.
- The app warns when that volume is more than 90 % used (less than 10 % free).
- A missing prerequisite is **Blocked**, never "no match". Retryable network and provider errors
  are kept apart from terminal failures.

## Retries, outages and circuit breakers

A provider that fails or slows down is waited for, never hammered.

- **Research beside discovery.** **Settings > Identification and research > Request rates and
  outages > Research share of provider rates** (`provider_rate_research_share`, 50 %) decides how MusicBrainz's one request per second is shared
  between a research run and artwork discovery; a search you are waiting for goes first.
  `system.activity` shows each one's waits under `provider_limiters`.
- **Durable retries.** A temporary catalog or provider failure is kept as a durable retry. Its
  delay starts near 30 seconds, doubles after each failed attempt up to six hours, and survives a
  restart. Full Auto reports **Provider Retry Queued** with the next eligible time instead of
  hammering the provider or calling the track complete. The due queue is available through MCP,
  the API and the CLI.
- **Retry order.** Due retries are ordered by their value: specific artist and title evidence
  first, then tracks missing an album, date, genre or artwork, with the attempt count and the
  durable due time as deterministic tie-breakers. Queue results include `priority_score` and
  `priority_reason` through every interface.
- **Outages.** A due run waits for the shared provider circuit to recover and leaves the work of an
  open provider deferred, so a large outage backlog never hides healthy work for other providers.
  When an outage produces two retryable network attempts, a shared 45-second cooldown stops the
  remaining retries and parallel workers from repeating the same timeout. The non-secret
  provider and expiry marker survives a restart of the app or a command, but stores no query,
  response or credential. Identify and Deep Research share that outage budget.
- **Shared answers.** Exact concurrent queries to the same provider share one in-flight response,
  which avoids duplicate rate-limit waits and payloads; approximate queries never share.

<details>
<summary>How the retry queue stays fair</summary>

- When an open circuit matches a durable queue provider, BeatNeat first reads the small set of
  canonical provider names without joining the inventory, then queries only the exact closed
  providers before it applies the bounded limit. This positive indexed scope keeps a large outage
  backlog from hiding healthy work without an expensive negative-provider query.
- The batch runner remembers which deferred paths it has replayed, gives every still-deferred path
  one opportunity before it repeats any path, and makes only a bounded fair sweep after the final
  primary chunk.
- Failure telemetry recognizes both the current typed markers and older network and shutdown
  texts, so circuit-breaker, network, HTTP, policy, cancellation and unknown queues stay distinct.

</details>

These settings decide how long research waits out an outage and when a breaker opens:

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Complete deferred research** | `deep_research_complete_deferred` | Research them once more | A Deep Research call researches its deferred rows once more after the provider recovers (see `library.deep_research.deferred`). |
| **Deferred research wait** | `deep_research_completion_wait_seconds` | 600 s | How long that completion pass waits for the provider's shared circuit breaker to close before it researches the deferred rows. |
| **Research outage wait** | `deep_research_outage_wait_seconds` | 180 s | How long one track's research waits out provider outages before its provider jobs are deferred. |
| **MusicBrainz HTTP 503** | `musicbrainz_503_backoff` | Slow down, then recover | MusicBrainz's "busy" answers slow requests down instead of opening the breaker. |
| **Provider breaker threshold** | `breaker_failure_threshold` | 2 | Consecutive retryable failures that open a provider's shared circuit breaker. |
| **Provider breaker cooldown limit** | `breaker_max_cooldown_seconds` | 300 s | The longest cooldown of the breaker; each opening during one outage doubles the 45 s base cooldown up to this limit. |
| **Known holds** | `research_skip_known_holds` | Skip unless something changed | Forced research skips a copy whose recording another copy's active reviewer hold already holds, unless something changed since; or it researches every copy. |
| **Artwork discovery during a cooldown** | `artwork_discover_cooldown` | Report it | A cover search that could not ask a source reports which sources it could not search; or it waits for a cooldown of at most 90 s and searches once more. |
| **Deep Research lanes** | `processing_lanes_deep_research` | 6 tracks (1-16) | Tracks Deep Research works on at once. More than 6 help only with a MusicBrainz mirror: against musicbrainz.org's one request per second, more lanes only queue. |

**See also:** [Providers](../providers.md) · [Privacy](../privacy.md) · [Providers, rate limits and resilience](../business-logic/operations-providers-and-performance.md#providers-rate-limits-and-resilience)

**[User guide](../user-guide.md)** · Previous: [Fingerprinting](fingerprinting.md) · Next: [Identification and research](identification-and-research.md)
