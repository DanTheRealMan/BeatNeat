# Privacy

BeatNeat is a local desktop application. This page explains what it keeps on your computer,
how it handles credentials, and exactly what it sends over the network and to whom. It is for
anyone deciding whether to run BeatNeat on a personal library, and for developers who change
code that stores data or talks to a service. The write-safety model is in
[Data safety](data-safety.md); the online services themselves are described in
[Providers](providers.md).

> [!NOTE]
> Online lookup is off until you enable it. With it off, scanning, inspection, fingerprinting,
> duplicate analysis, History and diagnostics never touch the network.

## Contents

- [At a glance](#at-a-glance)
- [Local data](#local-data)
- [Credentials](#credentials)
- [Network behavior](#network-behavior)
- [Related documentation](#related-documentation)

## At a glance

| What | Where it goes |
|---|---|
| Your music files | Read on your computer. The optional AudD pilot sends one excerpt of up to 10 seconds after you play and approve it. |
| Inventory, proposals, decisions and History | The local SQLite database, with absolute paths. |
| Credentials | Windows Credential Manager; settings keep only a reference. |
| Fingerprints | AcoustID receives a fingerprint and duration when you enable online lookup. It also receives the keys used to authenticate that request. |
| Title and artist cues | MusicBrainz and the catalogs you enable, only for an online lookup. |
| Update checks | `api.github.com` only, with no library data. |
| The Assistant | The AI provider you choose, only after you confirm what it may send: your questions and tag values; folder paths only if you allow them. |
| AI evidence | Off by default. The provider you choose: a hard track's tags, length and research's findings (file and folder names only if you allow them), or a cover picture. |
| Crash reports and logs | Local files; nothing is uploaded automatically. |

## Local data

The SQLite database holds inventory metadata, provider-cache records, proposals and immutable
Review decisions.

> [!WARNING]
> Inventory and History records contain absolute paths to your music files, and absolute paths can
> reveal user names, folder names and how a library is arranged. History is deliberately
> immutable, and there is no selective deletion or redaction workflow. Back up and protect the
> application data folder as private local data. On Windows it is normally
> `%LOCALAPPDATA%\DanTheRealMan\BeatNeat`.

- **Diagnostics.** Diagnostic commands report sanitized status and the supported schema revision
  only. They do not print the database path, source paths, cache payloads or credentials, and they
  open SQLite immutably, so no WAL or SHM sidecar files are created.
- **Crash reports.** An unhandled exception creates one bounded local JSON crash report with the
  version, the exception type and basename, function and line traceback frames; exception messages,
  local variables, credentials and full paths are excluded. It is never uploaded automatically;
  **Settings > Updates and diagnostics > Diagnostics and maintenance** can export or clear it.
- **Diagnostic logging.** The redacted diagnostic log (`beatneat.jsonl` in the log folder)
  records activity and the names of changed settings, with secret-looking fields redacted.
  **Health and logs > Logs** shows times and fixed summaries. **Copy** copies the
  summaries on screen. The original files in **Open folder** may contain private details.
  **Make a report** shows the full text before saving. It includes versions, available
  health checks, backup and disk reminders, and up to 500 log summaries before filters
  apply. A summary can include a known error type and number. You choose whether to
  save the report on this computer. BeatNeat sends nothing.
- **Provider caches** store validated, normalized JSON and reject sensitive keys; they keep no raw
  provider responses.
- **Library statistics history.** For the charts of how the Library changes over time, the
  database keeps periodic snapshots of the Library's aggregate statistics: counts by format, bit
  rate, length, genre and decade, identification, covers, proposals, duplicates and the changes
  applied. They hold no file path, title or artist, are never sent anywhere, and are thinned
  by **Settings > Library and scanning > Folders and scanning > Statistics history** (`library_statistics_retention`).
- **Cover facts.** For the Albums view's small and mixed covers, the database keeps, per track,
  its embedded picture's size, type, the SHA-256 of its bytes and a difference hash of the image,
  read from the file's tags on this computer. No picture is copied or sent anywhere.
- **Analytics.** Home's library health and the Analytics workspace read only this computer's
  database: no figure is sent anywhere and no provider or Plex request is made. Chart tooltips,
  tables and exports can show artist names, track titles and folder paths (the largest artists,
  the longest tracks, storage by folder); an export is written only where you save it.

## Credentials

Provider credentials are never stored as plaintext settings.

- **References, not secrets.** Settings store keyring reference strings of the form
  `keyring:beatneat/<provider>` (for example `keyring:beatneat/acoustid` or
  `keyring:beatneat/discogs`). The secret lives in Windows Credential Manager, and the secure
  resolver obtains it only for an explicit online provider operation. Portable settings profiles
  exclude the references.
- **Two entries for an earlier key.** BeatNeat 0.9.0 and earlier saved keys under the app's former
  name, `mp3-cleaner`. BeatNeat copies such a key to its own name on this computer and leaves the
  earlier entry for going back. Removing the key in BeatNeat removes both
  ([Where your keys are kept](user-guide/providers-and-accounts.md#where-your-keys-are-kept)).
- **Never in output.** `.env` files, keyring contents, tokens and secret values must never appear in
  logs, packages, Graphify output or support reports.
- **The Plex token.** Plex settings persist only an OS-keyring reference. The raw token is resolved
  for an explicit connection and sent in the `X-Plex-Token` request header. It is never placed in a
  URL, a profile, an automation payload, a History message or a status response, and raw
  `plex_token` setting updates are rejected.
- **The Assistant's keys** (`keyring:beatneat/assistant-claude` and
  `keyring:beatneat/assistant-openai-compatible`) are stored with **Store key…** in Windows
  Credential Manager and are not settings at all: no setting holds them or their reference. A key
  is read only on the background thread that sends a question, sent only to its provider (Claude's
  in the `x-api-key` header to `api.anthropic.com`, an OpenAI-compatible endpoint's as
  `Authorization: Bearer` to that endpoint), and never shown, logged, exported or returned. Ollama
  takes no key.
- **The first-run setup's Assistant step** (0.8.67) asks only two addresses on this computer whether
  Ollama (`127.0.0.1:11434`) or LM Studio (`127.0.0.1:1234`) runs there. Its test sends one fixed
  question that holds nothing about the library, and only when you choose **Test**. A key that the
  service refused is never stored. The guide checks both Ollama's list and each model's details
  before offering it as local. A remote model or an unreadable reply rules it out. Closing the
  guide discards the typed key. Test and credential errors show instructions without quoting a
  service or credential store's response.
- **The GitHub token** for update checks (`keyring:beatneat/github`) is optional: GitHub answers
  anonymous checks for a public repository, and a token is needed only when GitHub does not show
  the repository to an anonymous client. It follows the same rule:
  - settings hold only the reference, and the token lives in Windows Credential Manager;
  - every update check sends it as `Authorization: Bearer` to `api.github.com` only, never to
    another host and never on a redirect;
  - it is never shown, logged, exported in a settings profile, written to the update-check state or
    returned by an interface (`system.update_status` says only `authenticated`), and `github_token`
    setting updates are rejected.

## Network behavior

| Service | When | What it receives |
|---|---|---|
| AcoustID | Online lookup on, AcoustID enabled, both keys stored | A Chromaprint fingerprint, duration, the application API key and your user API key. |
| MusicBrainz | Online lookup on | Recording identifiers or bounded title and artist cues. Missing albums sends the artist's MusicBrainz id (the discography browse) and, when no matched file names it, the artist's name (an artist search). |
| MusicBrainz's Add Release form (`musicbrainz.org`) | Only when you press **Continue to MusicBrainz** on an album's Add to MusicBrainz page | Your browser, not BeatNeat, sends the album's title, artist, date and label, each track's title, number, length and artist, and an edit note naming BeatNeat. |
| Wikidata, Apple's public catalog, Deezer, Discogs | Research with online lookup on (Discogs with your token) | Bounded title, artist or identifier queries. |
| Cover sources | Artwork discovery | Bounded album queries; image bytes are downloaded for validated previews and for a chosen cover. |
| Plex | Plex integration on | Exact selected tracks' metadata and the configured server's paths. |
| GitHub | Update checks | Fixed release requests to `api.github.com`; no library data. |
| The Assistant's provider | A question in the Assistant, after a provider is chosen and its privacy choice confirmed | Your question, the workspace and up to 25 selected tracks, and the results of the Assistant's reads: tag values; folder paths only with **Assistant privacy** allowing them. |

### Identification and research

Online identification is opt-in and bounded by provider-specific request limits. AcoustID receives
the Chromaprint fingerprint, duration and the two authentication keys over HTTPS. Catalogs receive
bounded title and artist or identifier queries. These lookups use no audio or local paths.

The off-by-default AudD pilot requires Network privacy to allow online lookups. It sends only
the listened-to excerpt, as a metadata-free WAV of up to 10 seconds, and its prepaid key in an
HTTPS Authorization header. The external request uses
the generic name `excerpt.wav`. The app keeps the original path, file and excerpt digests,
approved price and charge outcome in its local receipt. AudD may reuse de-identified aggregate
content. Its retention period for this endpoint is unconfirmed.
[AudD terms](https://audd.io/legal/terms/) · [AudD policy](https://audd.io/privacy/)

### Artwork

Artwork metadata discovery is bounded. Image bytes are downloaded to show validated previews when
artwork is discovered for a track (in Review or by an automation client) and to embed a chosen
cover, including one Full Auto chose. Process to Approval keeps the artwork catalog results without
downloading previews.

**Representative covers** are found only on an explicit request. The search sends the track's
title, artist, album words and the act's name to Deezer, MusicBrainz, Wikidata, Wikimedia Commons
and (with the stored token) Discogs, and downloads the candidates' preview images. An enabled
show poster search sends the act, venue and show year to Wikimedia Commons. The full show date
is compared locally with the returned record. Wikimedia
requests carry a descriptive `User-Agent` and no credential. A generated text cover is drawn
locally.

### A MusicBrainz mirror of your own

With a self-hosted MusicBrainz mirror (`musicbrainz_mirror_url`), MusicBrainz queries go to that
server instead of musicbrainz.org, so they stay on your computer or your network. The other
providers still receive their own queries, and the mirror itself downloads its data and replication
changes from MetaBrainz ([Hosting MusicBrainz locally](providers.md#musicbrainz-local-hosting)).

> [!NOTE]
> While the mirror does not answer, **MusicBrainz mirror: when it is down**
> (`musicbrainz_mirror_fallback`) decides what a lookup does. Its default, *Ask musicbrainz.org at
> 1 request/s*, sends that lookup to musicbrainz.org with the app's `User-Agent` and no credential.
> Choose *Wait for the mirror* or *Fail* to keep every MusicBrainz query on the mirror.

**Add to MusicBrainz** always goes to musicbrainz.org, even with a mirror set, since a mirror
can't take edits. Nothing is sent until you press **Continue to MusicBrainz** on the album's
page, and then your browser posts the values the page shows.

### Plex

Plex synchronization is opt-in and limited to the configured server.

- **Comparison** reads track metadata and server-local media paths for exactly the selected files.
- **Execution** requests targeted library-folder scans and optional per-item refreshes. It may
  request one full scan of the configured music section only when Plex rejects the targeted form,
  or the confirmed selection remains unmatched after bounded retries.
- It does not upload audio, edit Plex's library-wide agent preferences or write Plex's database
  directly.
- **The Plex cache.** A bounded 30-day cache may keep mapped Plex paths, rating keys, album-parent
  rating keys, the expiry and a one-way digest of the non-secret saved Plex configuration. It
  stores no token and no Plex metadata, every reuse performs a fresh live rating-key read, and
  changing the Plex configuration clears it.

### The Assistant

The Assistant (see the [user guide](user-guide/the-assistant.md)) sends nothing until you have
chosen its provider (`assistant_provider`) and confirmed, once for that provider and privacy
level, what may be sent. Then each question sends, to that provider only:

- what you type, the workspace you look at and up to 25 of the tracks you selected (their tags);
- the results of the reads the Assistant makes for the answer (library searches, albums, a track's
  details and proposals, the Review queue, progress, statistics, recent changes, duplicates and
  settings).

**Assistant privacy** (`assistant_privacy`) shares tags, audio facts and states by default. The
file and folder names choice adds the track's file name and immediate folder name. Tracks also
have references such as `t12`, which only the window turns back into files. Turn on **Assistant full
folder paths** (`assistant_send_full_folder_paths`) and confirm the new permission to also send
drive or share names and the complete folder path. Machine settings, credentials, keyring
references, fingerprints and audio stay private. Claude receives the requests at
`api.anthropic.com` (Anthropic's terms
apply); an OpenAI-compatible endpoint at the address you enter (`https://`, or `http://` on this
computer); Ollama by default at `http://127.0.0.1:11434`, so nothing leaves the computer. Requests
ignore proxies, refuse redirects and are bounded in size and time.

The conversation is kept in memory until the window closes; nothing about it is stored. The
confirmation is interface state in the application database (`ui-assistant-privacy-v1`: the
provider, the privacy level and when), not a setting.

### AI evidence

The AI research report (`ai_research_report_provider`) and cover image reading
(`ai_cover_reading_provider`) send nothing while their provider is off (the default). Once chosen,
a run sends, to that provider only:

- **A research report, per track:** the artist, title, album, album artist and year tags, the
  length, the track number tag, research's three best proposals (artist, title, album, date,
  score) and up to eight evidence summaries of the lead (a summary that names a path is left
  out), with fixed instructions. With `ai_research_report_sends` = `tags_and_names`, also the file
  name without its folder and the names of its folder and the folder above.
- **A cover reading, per picture:** the embedded front cover, scaled to at most 1,024 pixels and
  sent as JPEG, with fixed instructions; nothing else about the track.

The content excludes drive letters, shares, full paths, credentials, keyring references and audio.
Cloud requests use the selected provider's stored key for authentication. Local LM Studio
requests stay on this computer. Ollama defaults to this computer. The database keeps each answer, the
exact text sent (`library.ai_research_report.list` shows it) and every request's tokens and cost.
See the [provider guide](providers.md#ai-evidence-the-research-report-and-cover-reading).

For Gemini research, **Ask Gemini** sends the same configured track facts for the current Review
selection. **View Gemini result** hands the answer and Google's Search Suggestions to your default
browser for a single request through a local page with caching disabled. BeatNeat retains only
numeric request usage and cost in the database.

### Update checks

Update checks send only fixed GitHub API requests to `api.github.com`, with no library, database or
settings data. By default the desktop and the API server check once a day; **Settings > Updates and diagnostics > Updates > Update checks > Only when I check** turns the scheduled checks off. Online lookup
governs the music-provider lookups, not this check. Nothing is ever downloaded or installed
automatically.

## Related documentation

- [Documentation index](README.md)
- [Data safety](data-safety.md): what a write reads, changes and keeps
- [Data model and data dictionary](data-model.md): every table and column, and [privacy and
  safety](data-model/privacy-and-safety.md) in terms of the stored data
- [Providers](providers.md): each online service, its limits and its credentials
- [Security policy](../SECURITY.md): reporting a vulnerability and handling secrets
