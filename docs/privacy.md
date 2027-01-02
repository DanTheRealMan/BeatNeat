# Privacy
<!-- help:privacy.intro -->

BeatNeat is a local desktop application. This page explains what it keeps on your computer,
how it handles credentials and what each service receives. See [Data safety](data-safety.md)
for file changes and [Providers](providers.md) for more about individual services.

> [!NOTE]
> BeatNeat reads tags and calculates fingerprints on your computer. Scanning your files
> does not send them to a music service. Online lookup is off by default and controls music
> providers only. Servers you set up, update checks and downloads you choose have their own controls.

## Contents
<!-- help:privacy.contents -->

- [At a glance](#at-a-glance)
- [Local data](#local-data)
- [Credentials](#credentials)
- [Network behavior](#network-behavior)
  - [Updates on a new installation](#updates-on-a-new-installation)
  - [Servers you set up](#servers-you-set-up)
  - [Online music lookup](#online-music-lookup)
  - [Downloads you choose](#downloads-you-choose)
  - [AI, plugins and connection tests](#ai-plugins-and-connection-tests)
  - [Links you open in a browser](#links-you-open-in-a-browser)
- [Related documentation](#related-documentation)

## At a glance
<!-- help:privacy.at-a-glance -->

| What | Where it goes |
|---|---|
| Your music files | Read on your computer. The optional AudD pilot sends one excerpt of up to 10 seconds after you play and approve it. |
| Inventory, proposals, decisions and History | The local SQLite database, with absolute paths. |
| Credentials | Windows Credential Manager; settings keep only a reference. |
| Fingerprints | AcoustID receives a fingerprint and duration when you enable online lookup and AcoustID. It also receives the keys used to authenticate that request. |
| Title and artist cues | MusicBrainz and the catalogs you enable, only for an online lookup. |
| Update checks | GitHub for BeatNeat, PyPI and SQLite.org for SQLite. A source installation can download a SQLite update automatically. [What is sent and how to change this](#update-checks). |
| The Assistant | The AI provider you choose receives your questions and tag values after you confirm what it may send. Folder paths require your permission. |
| AI evidence | Off by default. The provider you choose: a hard track's tags, length and research's findings (file and folder names only if you allow them), or a cover picture. |
| Media servers | Off until you set them up. They can exchange paths, ratings, play history and pictures. |
| Crash reports and logs | Local files; nothing is uploaded automatically. |

## Local data
<!-- help:privacy.local-data -->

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
<!-- help:privacy.credentials -->

Provider credentials are never stored as plaintext settings.

- **References, not secrets.** Settings store keyring reference strings of the form
  `keyring:beatneat/<provider>` (for example `keyring:beatneat/acoustid` or
  `keyring:beatneat/discogs`). The secret lives in Windows Credential Manager, and the secure
  resolver obtains it for requests to that service, including scheduled ones. Portable settings
  profiles exclude the references.
- **Two entries for an earlier key.** BeatNeat 0.9.0 and earlier saved keys under the app's former
  name, `mp3-cleaner`. BeatNeat copies such a key to its own name on this computer and leaves the
  earlier entry for going back. Removing the key in BeatNeat removes both
  ([Where your keys are kept](user-guide/providers-and-accounts.md#where-your-keys-are-kept)).
- **Never in output.** `.env` files, keyring contents, tokens and secret values must never appear in
  logs, packages, Graphify output or support reports.
- **The Plex token.** Plex settings persist only an OS-keyring reference. The raw token is resolved
  for connections to the configured server, including regular reads, and sent in the
  `X-Plex-Token` request header. It is never placed in a URL, a profile, an automation
  payload, a History message or a status response, and raw
  `plex_token` setting updates are rejected.
- **The Assistant's keys.** Claude, OpenAI, Grok, Gemini and an OpenAI-compatible service
  each have a separate entry in Windows Credential Manager. BeatNeat uses a key to contact
  that provider, including when you test the connection. It does not display, log or export
  the key. Local Ollama and LM Studio need no key.
- **The first-run setup's Assistant step** (0.8.67) asks only two addresses on this computer whether
  Ollama (`127.0.0.1:11434`) or LM Studio (`127.0.0.1:1234`) runs there. Its test sends one fixed
  question that holds nothing about the library, and only when you choose **Test**. A key that the
  service refused is never stored. The guide checks both Ollama's list and each model's details
  before offering it as local. A remote model or an unreadable reply rules it out. Closing the
  guide discards the typed key. Test and credential errors show instructions without quoting a
  service or credential store's response.
- **The GitHub token** for update checks (`keyring:beatneat/github`) is optional: GitHub answers
  anonymous checks for a public repository, and a token is needed only when GitHub does not show
  the repository to an anonymous client. These safeguards apply.
  - settings hold only the reference, and the token lives in Windows Credential Manager;
  - BeatNeat release checks send it as `Authorization: Bearer` to `api.github.com` only, never to
    another host and never on a redirect;
  - it is never shown, logged, exported in a settings profile, written to the update-check state or
    returned by an interface (`system.update_status` says only `authenticated`), and `github_token`
    setting updates are rejected.

## Network behavior
<!-- help:privacy.network-behavior -->

**On a fresh installation, the only scheduled Internet requests are the two update checks.**
They run daily by default. If you installed from source, the SQLite check can also fetch
an update. Neither check sends anything about your library.

These tables show what starts a request, what the other end receives and how to stop it.
A service also sees the address you connect from and may see the app name and version.
Where a service requires a key, BeatNeat sends it to that service. See [Credentials](#credentials).

### Updates on a new installation
<!-- help:privacy.updates-on-a-new-installation -->

| Service | When | What it receives | To turn it off |
|---|---|---|---|
| GitHub (`api.github.com`) | Daily and on request | A request for BeatNeat releases. No automatic install. | **Update checks > Only when I check** stops both schedules. |
| PyPI and SQLite (`pypi.org`, `sqlite.org`) | Daily and on request | Requests for version information. From source, `files.pythonhosted.org` can also receive a package request. | **SQLite updates > Never check** stops this schedule. **Check and notify only** stops automatic downloads. |

See [Update checks](#update-checks) for manual checks, pending downloads and the difference
between the Windows installer and a source installation.

### Servers you set up
<!-- help:privacy.servers-you-set-up -->

Each service below starts off or has no address. **Plex and media servers** lists the
media servers. Each receives requests at the address you give it, which can be on another
computer. A server may see file and folder names even with online lookup off.

| Service | When | What it receives | To turn it off |
|---|---|---|---|
| MusicBrainz mirror | Once configured, on lookup and when status is checked | MusicBrainz queries. The five-minute health check uses a fixed artist ID. | Clear **MusicBrainz mirror**. Set **MusicBrainz mirror: health check** to 0 to stop just the checks. |
| Plex | Once enabled, including regular reads even with manual sync | Requests for accounts, ratings and plays across the music library. Sync can send paths, changes and pictures. | Turn off **Plex integration**. See [Plex](#plex) for health and backup checks. |
| Jellyfin and Emby | After changes to mapped files | Paths and kinds of change, such as a move or removal. | Disable **Jellyfin** or **Emby**. |
| Navidrome | After writes | A request to scan the server's library. | Disable **Navidrome**. |
| Lidarr | When BeatNeat checks the mapped library | Requests for root folders and tag settings. | Disable **Lidarr**. |
| JRiver Media Center and Kodi | Regular reads once enabled. Updates on request unless you choose automatic updates. | Requests for ratings and plays. Updates can send paths, ratings, play history and cover changes. | Disable **JRiver Media Center** or remove the **Kodi** device. |

**Keep a copy of ratings and plays** runs on the API server for enabled JRiver and Kodi
connections. It defaults to daily at 03:00. Choose weekly or off to change just that copy.
With automatic updates, the server can retry waiting changes hourly.

Opening the desktop can also connect to BeatNeat's API server on the same computer.
The optional browser Review page uses a local connection. Reading a folder on a network
share contacts the file server that holds it. In setup, **Find on this network** sends a
local discovery request for Plex only when you choose it.

### Online music lookup
<!-- help:privacy.online-music-lookup -->

**Network privacy** under **Identification and research > Online sources** starts off.
Leave online lookups off to prevent all the music requests below. Turning them, or one
service, off holds at once: a job that is running sends that service nothing more. It keeps what
it found and says that lookups are off.

Before a lookup is sent, BeatNeat leaves out every text that looks like a file path, a folder of
your own or an e-mail address, even if a tag holds one. It can't recognize every unusual form, such
as a lone server name. A file name is used only in the form *Artist - Title*, or as the title beside
an artist tag.

With online lookups on, identification, research and cover searches can start while you work.
If you set up intake folders, the API server can also run these searches when preparing
proposals. To stop that schedule, turn off **Intake check schedule**. It defaults to daily at
03:00 with no folders.

| Service | When | What it receives | To turn it off |
|---|---|---|---|
| AcoustID (`api.acoustid.org`) | When you link an account or enable fingerprint lookup | Linking requests and approval checks, or a fingerprint, duration and both keys for lookup. | Skip linking and turn off **AcoustID**. |
| AcoustID contributions | Only after you enable and confirm a submission | The fingerprint, duration, MusicBrainz recording ID and both keys at the same service. | Turn off **AcoustID contributions**. |
| MusicBrainz (`musicbrainz.org` or your mirror) | Identification, research and missing albums. Enabled with online lookup by default. | Recording, release or artist IDs, artist names and title searches. | Turn off **MusicBrainz**. Check the [mirror settings](#a-musicbrainz-mirror-of-your-own) separately. |
| Wikidata (`www.wikidata.org`), Apple (`itunes.apple.com`) and Deezer (`api.deezer.com`) | Catalog, date or picture searches | Names, titles, album details or IDs. | Turn off online lookups. |
| Discogs (`api.discogs.com`) | Catalog searches with your token. A linked release can supply pictures without one. | Artist, title, album or release ID. | Disable **Discogs catalog** for searches. Turn off online lookups to stop linked requests too. |
| Internet Archive (`archive.org`) | Optional live recording research | Artist, show date and requests for matching show IDs. | Turn off **Live Music Archive**. |
| LRCLIB (`lrclib.net`) | Optional lyrics lookup or comparison during research | Title, artist, duration and, for lyrics lookup, album. Recognized words are compared locally. | Turn off **Lyrics lookup** and **Sung words as evidence**. |
| AudD (`api.audd.io`) | Only after you enable it, listen and approve | Up to 10 seconds of audio and your prepaid key. | Turn off **AudD prepaid recognition**. |
| Cover Art Archive (`coverartarchive.org`) and Wikimedia Commons (`commons.wikimedia.org`) | Cover and artist searches | Release IDs or search terms such as an artist, venue and year. [Picture hosts](#artwork) receive image requests. | Turn off online lookups. |
| Fanart.tv (`webservice.fanart.tv`), TheAudioDB (`www.theaudiodb.com`) and Last.fm (`ws.audioscrobbler.com`) | Optional artwork sources | Artist or release IDs, or artist and album names. | Disable the source under **Covers and art > Cover sources**. |
| Brave (`api.search.brave.com`) | Optional image search when other sources have no picture | Artist and album or title. | Turn off **Brave Image Search**. |

### Downloads you choose
<!-- help:privacy.downloads-you-choose -->

| Download | When | What the service receives | To avoid it |
|---|---|---|---|
| Mood models | When you select Mood in setup and files are missing | Model requests at `huggingface.co`, `us.aws.cdn.hf.co` and `essentia.upf.edu`. | Leave Mood out of setup. |
| Speech model | When selected in setup, or if recognition needs a missing model and you allow a download | Model requests through Hugging Face. Its download client chooses the file hosts. | Skip the setup download and keep **Speech model download > Never download**. |
| FFmpeg and fpcalc | Setup can check available versions and install missing tools. A desktop download asks first. | The package manager chooses its sources. Direct archives use `www.gyan.dev` or `github.com` and `release-assets.githubusercontent.com`. | Use installed tools or skip them in setup. Decline the desktop download. |
| Setup from source | During installation or repair if files are missing, or when you choose a GitHub release | Requests for tools, packages and release files at the sources below. | Use the packaged Windows installer to avoid source setup. |

These downloads request software or model files. They do not send songs for analysis.
Source setup can obtain uv from `astral.sh` and Python through uv. Package tools choose
their download hosts. The supplied package list uses `pypi.org`, `files.pythonhosted.org`,
`download.pytorch.org` and `download-r2.pytorch.org`. Guided setup can check a selected
release at `api.github.com` and fetch its archive from `github.com` and
`release-assets.githubusercontent.com`.

### AI, plugins and connection tests
<!-- help:privacy.ai-plugins-and-connection-tests -->

| Service | When | What it receives | To turn it off |
|---|---|---|---|
| [Assistant](#the-assistant) | No provider chosen by default. You confirm the privacy choice before asking. | Your question, workspace, selected tracks and results of library reads. Names and paths depend on your choices. | Turn off the Assistant or leave **Assistant provider** at **Not chosen**. |
| [AI evidence](#ai-evidence) | When you select a provider and run a report or cover reading | Track facts and research results, or a scaled cover image. A report can use the provider's web search. | Set **AI report provider** and **Cover reading provider** to off. |
| Plugins | When you run an enabled plugin with network permission | Requests to hosts the plugin declares and you allow. A request can include library data and identifies the plugin and version. | Leave **Plugins allowed** off or withhold network access. |
| Claude playback extension | After you install the extension, when Claude or a page in the Claude app calls it | Playback runs on this computer. The caller can receive song details, file paths, playback status and Plex links. | Remove the extension in the Claude app under **Settings > Extensions**. |
| Local AI discovery | Opening the Assistant step in setup | Requests on this computer for available Ollama and LM Studio models. | Close setup before opening that step. |
| Connection tests | When you choose **Test** for a service or model. A music service's key can be tested while that service is off, but not while online lookups are off. | A sign-in check, account or model request, or fixed test question. No library data. | Skip the test. |

AI requests go to the provider you choose. The fixed cloud addresses are `api.anthropic.com`
(Claude), `api.openai.com` (OpenAI), `api.x.ai` (Grok) and `generativelanguage.googleapis.com`
(Gemini). See [the Assistant](#the-assistant) for local and custom addresses. A test uses
the chosen service's address. An AudD balance test goes to `dashboard-api.audd.io`.

**Play from the Claude app** saves [an extension](automation/servers-clients-and-runs.md#the-extension-for-the-claude-app)
for this computer. It contains the full path to the program it starts and no token.
Each time it runs a command it reads the playback-only token on this computer.
It can play a song by its BeatNeat ID, path or Plex track ID. A Plex request
can look up the item on your server. The extension sends no song audio to Claude and
cannot change your library. See [Playback and track links](automation/playback-and-track-links.md).
A plugin that can read audio excerpts also needs **Send what it hears** to use the network.

### Links you open in a browser
<!-- help:privacy.links-you-open-in-a-browser -->

Your browser decides which further pages and resources to load. Skip the link or button
to avoid the visit.

| Destination | When | What the browser receives or sends |
|---|---|---|
| MusicBrainz and Discogs | You open a Review search | Artist and title go to `musicbrainz.org` or `www.discogs.com`. |
| MusicBrainz Add Release | You press **Continue to MusicBrainz** | The browser sends album title, artist, date and label, track titles, numbers, lengths and artists, and an edit note naming BeatNeat to `musicbrainz.org`. |
| AcoustID and Plex | You follow an account or playback link | A linking code at `acoustid.org`, or a link to the Plex item at `app.plex.tv` or your server. |
| Gemini | You open a result or follow a suggestion | The result opens on this computer. Following a suggestion can take you to Google. |
| A service's own pages | You open a link to a help, download, key or result page | An ordinary visit. The address of a result page can name the album or artist. |

### Identification and research
<!-- help:privacy.identification-and-research -->

You can calculate a fingerprint without sending it anywhere. For a lookup, AcoustID receives
the Chromaprint fingerprint, duration and two keys over HTTPS. The application key can be
built in. Linking your account does not send track details. Contributing a fingerprint is a
separate decision. Catalog and fingerprint searches send no audio or full file paths.

The off-by-default AudD pilot requires Network privacy to allow online lookups. It sends only
the listened-to excerpt, as a metadata-free WAV of up to 10 seconds, and its prepaid key in an
HTTPS Authorization header. The external request uses
the generic name `excerpt.wav`. The app keeps the original path, file and excerpt digests,
approved price and charge outcome in its local receipt. AudD may reuse de-identified aggregate
content. Its retention period for this endpoint is unconfirmed.
[AudD terms](https://audd.io/legal/terms/) · [AudD policy](https://audd.io/privacy/)

### Artwork
<!-- help:privacy.artwork -->

With online lookups on, selecting a song in Review can start a search if a cover is missing
or the album changed. Opening a research proposal can also start one. BeatNeat downloads
pictures to show previews and to embed a chosen cover. Process to Approval keeps catalog
results without downloading previews.

Picture requests can go to `coverartarchive.org`, `archive.org` and its subdomains,
subdomains of `mzstatic.com`, `cdn-images.dzcdn.net`, `i.discogs.com`, `assets.fanart.tv`,
`theaudiodb.com`, `www.theaudiodb.com`, `lastfm.freetls.fastly.net`, `lastfm-img2.akamaized.net`,
`imgs.search.brave.com`, `upload.wikimedia.org` and `thumb.wikimedia.org`.

**Representative covers** normally need your choice. If you change **Representative covers
in Full Auto** to allow an automatic choice when no original is offered, Full Auto can
search and choose one. It leaves out show posters. An online search sends the track's
title, artist, album words and the act's name to Deezer, MusicBrainz, Wikidata, Wikimedia Commons
and (with the stored token) Discogs, and downloads the candidates' preview images. An enabled
show poster search sends the act, venue and show year to Wikimedia Commons. The full show date
is compared locally with the returned record. Wikimedia
requests carry a descriptive `User-Agent` and no credential. A generated text cover is drawn
locally.

### A MusicBrainz mirror of your own
<!-- help:privacy.a-musicbrainz-mirror-of-your-own -->

With a self-hosted MusicBrainz mirror (`musicbrainz_mirror_url`), MusicBrainz queries go to that
server. A status check can also ask the mirror for a fixed artist, even with online lookup off.
This check sends no library data and never falls back to the public service. The other
providers still receive their own queries, and the mirror itself downloads its data and replication
changes from MetaBrainz ([Hosting MusicBrainz locally](providers.md#musicbrainz-local-hosting)).

> [!NOTE]
> While the mirror does not answer, **MusicBrainz mirror: when it is down**
> (`musicbrainz_mirror_fallback`) decides what a lookup does. Its default, *Ask musicbrainz.org at
> 1 request/s*, sends that lookup to musicbrainz.org with the app's `User-Agent` and no credential.
> Choose *Wait for the mirror* or *Fail* to keep these lookups on the mirror.

**Add to MusicBrainz** uses musicbrainz.org even with a mirror, since a mirror cannot take
edits. The form stays on this computer until you press **Continue to MusicBrainz** on the album's
page, and then your browser posts the values the page shows.

### Plex
<!-- help:privacy.plex -->

**Plex integration** is off by default. Once you set it up, choosing manual sync still allows
regular reads from the configured server.

- **Listening history.** The desktop and API server check hourly whether a read is due.
  They read the configured music library if the data is missing or more than a day old.
  A full reread runs monthly by default. A separate local cache keeps file paths, Plex item
  IDs, account names and IDs, ratings and play times across accounts.
- **Health and backups.** When you check status, BeatNeat can check Plex every five minutes.
  Set **Plex health check** to 0 to stop the probe. If BeatNeat cannot check a backup folder,
  it can download Plex's own diagnostic logs and task list from the server. The result is
  reused for 12 hours by default. Turn off **Plex database backups: from Plex's logs** to
  stop that download.
- **Changes.** Depending on your settings, BeatNeat can send album covers and artist pictures
  to Plex and carry playlist entries, ratings and plays to a moved track.
- **Comparison** looks up track metadata and paths on the server for the files you selected.
  If BeatNeat needs the catalog to find a track, it reads up to 1,000 tracks at a time.
- **Execution** requests targeted library-folder scans and optional per-item refreshes. It may
  request one full scan of the configured music section only when Plex rejects the targeted form,
  or the confirmed selection remains unmatched after bounded retries.
- It does not upload audio, edit Plex's library-wide agent preferences or write Plex's database
  directly.
- **Path cache.** A bounded 30-day cache may keep mapped Plex paths, rating keys, album-parent
  rating keys, the expiry and a one-way digest of the non-secret saved Plex configuration. It
  stores no token and no Plex metadata, every reuse performs a fresh live rating-key read, and
  changing the Plex configuration clears it.

### The Assistant
<!-- help:privacy.the-assistant -->

Before the [Assistant](user-guide/the-assistant.md) sends a question, you choose a provider
and confirm what it may receive. Changing the provider, its address or the privacy level
requires a new confirmation. Your chosen provider receives these details with each question.

- what you type, the workspace you look at and up to 25 of the tracks you selected (their tags);
- the results of the reads the Assistant makes for the answer (library searches, albums, a track's
  details and proposals, the Review queue, progress, statistics, recent changes, duplicates and
  settings).

**Assistant privacy** (`assistant_privacy`) shares tags, audio facts and states by default. The
file and folder names choice adds the track's file name and immediate folder name. Tracks also
have references such as `t12`, which only the window turns back into files. Turn on **Assistant full
folder paths** (`assistant_send_full_folder_paths`) and confirm the new permission to also send
drive or share names and the complete folder path. Machine settings, credentials, keyring
references, fingerprints and audio stay private.
See the [cloud addresses](#ai-plugins-and-connection-tests).
An OpenAI-compatible service uses the address you enter. LM Studio runs on this computer,
normally on port 1234. Ollama defaults to `http://127.0.0.1:11434`. A local model at a local
address keeps the request on this computer. If you choose a remote Ollama server, it receives
the request over HTTPS.

BeatNeat keeps the conversation in memory until the window closes. It records the provider,
address, privacy level and time of your confirmation in the application database.

### AI evidence
<!-- help:privacy.ai-evidence -->

The AI research report (`ai_research_report_provider`) and cover image reading
(`ai_cover_reading_provider`) send nothing while their provider is off (the default). Once chosen,
the provider receives the details below when you run the tool.

- **A research report, per track:** the artist, title, album, album artist and year tags, the
  length, the track number tag, research's three best proposals (artist, title, album, date,
  score) and up to eight evidence summaries of the lead (a summary that names a path is left
  out), with fixed instructions. With `ai_research_report_sends` = `tags_and_names`, also the file
  name without its folder and the names of its folder and the folder above.
- **A cover reading, per picture:** the embedded front cover, scaled to at most 1,024 pixels and
  sent as JPEG, with fixed instructions; nothing else about the track.

The content excludes drive letters, shares, full paths, credentials, keyring references and audio.
Cloud requests use the selected provider's stored key for authentication. Reports can also
ask the provider to search the web. Local LM Studio
requests stay on this computer. Ollama defaults to this computer. The database keeps each answer, the
exact text sent (`library.ai_research_report.list` shows it) and every request's tokens and cost.
See the [provider guide](providers.md#ai-evidence-the-research-report-and-cover-reading).

For Gemini research, **Ask Gemini** sends the same configured track facts for the current Review
selection. **View Gemini result** hands the answer and Google's Search Suggestions to your default
browser for a single request through a local page with caching disabled. BeatNeat retains only
numeric request usage and cost in the database.

### Update checks
<!-- help:privacy.update-checks -->

**BeatNeat** checks `api.github.com` for releases. It announces new versions without
downloading or installing them automatically.

**SQLite** is the database engine BeatNeat uses. Both the Windows installer version and
installations from source check the `pysqlite3` package index at `pypi.org` and the release
page at `sqlite.org`. Neither check sends music, library records, paths or settings.

- The **packaged Windows installer version** only announces SQLite updates. A later installer
  supplies the updated engine.
- **From source**, including with uv, the default is **Check and update automatically · Recommended**.
  When a newer compatible package is available, BeatNeat downloads it from
  `files.pythonhosted.org`, checks its size and SHA-256 against PyPI, and runs a self-test.
  A verified update takes effect at the next start. A download delayed by a file write can
  start when the write finishes.

By default, the desktop and API server check daily. Online lookup settings do not control
these checks. You can change both settings under **Settings > Updates and diagnostics > Updates**.

- **Update checks > Only when I check** stops scheduled checks for both BeatNeat and SQLite.
  It does not cancel a pending SQLite update.
- **SQLite updates > Check and notify only** allows checks without downloading the package.
  **Never check** turns off scheduled SQLite checks. You can still choose **Check now** in the **SQLite** row.
  With automatic updates enabled, a manual check can also download an update.

## Related documentation
<!-- help:privacy.related-documentation -->

- [Documentation index](README.md)
- [Data safety](data-safety.md): what a write reads, changes and keeps
- [Data model and data dictionary](data-model.md): every table and column, and [privacy and
  safety](data-model/privacy-and-safety.md) in terms of the stored data
- [Providers](providers.md): each online service, its limits and its credentials
- [Security policy](../SECURITY.md): reporting a vulnerability and handling secrets
