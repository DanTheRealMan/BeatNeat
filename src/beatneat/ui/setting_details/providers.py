"""Explanations of Settings > Fingerprinting and Settings > Providers.

The fpcalc program and automatic fingerprinting, the consent switch for online lookups, the
AcoustID, MusicBrainz and Discogs providers and their credentials, the request rates, the
optional MusicBrainz mirror, the provider cache and the run that fingerprints every missing file.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, level, off, on

DETAILS: dict[str, SettingDetails] = {
    # Settings > Fingerprinting --------------------------------------------------------------
    "fingerprint_executable": SettingDetails(
        decides=(
            "A plain name such as fpcalc is looked up on PATH, an absolute path runs exactly that "
            "fpcalc.exe, and a value that cannot be found leaves every fingerprint attempt, and so "
            "identification, Blocked. Every fingerprinting path reads it: the desktop's "
            "Fingerprint action and automatic post-scan batches, Process To Approval and Scan & "
            "process all, Full Auto's evidence preparation, and fingerprinting and Process To "
            "Approval through the CLI, HTTP API and MCP, which read the same saved settings (the "
            "settings update saves it). The value is resolved like a command (an absolute path, or "
            "a name looked up on `PATH`) and run without a shell as `fpcalc -json -algorithm 2 "
            "<file>`, at most 120 seconds per file. The Current status row below it shows whether "
            "it resolves."
        ),
        options=(
            level(
                "fpcalc (a program name)",
                "Looked up on `PATH`; the official Winget package (`winget install --exact --id "
                "AcoustID.Chromaprint`) provides such an alias. On Windows the program is "
                "started from the file the alias (a symbolic link) points to, as are ffmpeg and "
                "ffprobe, because Windows keeps kernel memory for every program started through "
                "a link until it restarts. An empty field is saved as `fpcalc`.",
            ),
            level(
                "An absolute path to fpcalc.exe",
                "Exactly that program is run, whatever `PATH` holds.",
            ),
            level(
                "A name or path that cannot be found",
                "Current status shows Blocked and nothing is run: each fingerprint attempt is "
                'recorded Blocked with the reason "Chromaprint executable ... is not '
                'available." Identify needs a ready fingerprint, so identification of those '
                "files stays Blocked rather than reporting no match.",
            ),
        ),
        default=(
            "`fpcalc`: the official Chromaprint package puts `fpcalc` on `PATH`, so the plain "
            "name works without a path that only exists on one computer."
        ),
        interactions=(
            "Automatic fingerprinting runs this program after each desktop scan, and AcoustID "
            "looks up the fingerprints it makes. A file fpcalc cannot decode is fingerprinted "
            "from a temporary copy of its complete frames, else researched from its tags, "
            "filename and duration."
        ),
        when_to_change=(
            "On supported Windows PCs, Get Chromaprint confirms the download, checks its "
            "size and SHA-256 and tests fpcalc. Save records the path in the data folder. "
            "Set an absolute path when Current status shows Blocked, when fpcalc is a "
            "portable copy outside `PATH`, or to pin one specific Chromaprint installation. "
            "System status checks its version once per session and recommends an upgrade "
            "below 1.6.2. Fingerprinting remains available."
        ),
        safety=(
            "Fingerprinting is local and read-only: the program is started with an argument list "
            "(no shell), its output is size-bounded and validated, the file is never changed, a "
            "temporary repair copy is always deleted, and nothing is sent anywhere at this step."
        ),
        example=(
            "For a portable installation, enter a tool path such as "
            "C:/Tools/Chromaprint/fpcalc.exe."
        ),
    ),
    "automatic_fingerprinting": SettingDetails(
        decides=(
            "When on, the fingerprint batches hold the Library job slot until done or cancelled, "
            "so Scan and Identify wait, and start-up resumes interrupted items; when off, a scan "
            "only inventories files and reads tags. When a desktop Scan completes (not cancelled "
            "or failed), it runs fpcalc on batches of at most 500 inventoried files whose tags "
            "were read and that were never fingerprinted (fingerprint state Not started), one "
            "batch after another until none remain; hidden file names (starting with a dot) are "
            "skipped. Only the desktop reads it: the Library scan through the CLI, HTTP API and "
            "MCP never fingerprints by itself."
        ),
        options=(
            on(
                "After every completed desktop Scan (not Scan & process all, whose pipeline "
                "fingerprints anyway) the desktop drains the files waiting for a first "
                "fingerprint in cancellable 500-file batches, and at start-up it resumes this "
                "local work for interrupted items it recovered. The batches hold the Library job "
                "slot: Scan and Identify wait until they finish or Cancel ends the cycle. A file "
                "already Blocked or Failed is not retried, and no provider is asked."
            ),
            off(
                "A scan only inventories files and reads their tags. Files are fingerprinted "
                "when asked: the Fingerprint action on selected rows, Process To Approval, "
                "Scan & process all, Full Auto, fingerprinting or Process To Approval. "
                "Recovered interrupted items stay queued for an explicit retry."
            ),
        ),
        default=(
            "Off: post-scan fingerprinting is opt-in, so a scan of a large library never starts "
            "a long fpcalc run by itself, and the pipelines that need fingerprints (Process To "
            "Approval, Full Auto) make them anyway."
        ),
        interactions=(
            "Runs the program in fpcalc executable; when it cannot be found every file of the "
            "batch is recorded Blocked. The 500-file batches are fixed and unrelated to "
            "Database batch size, which sets how often a scan commits. The desktop's Safe "
            "Mode turns this off for its session."
        ),
        when_to_change=(
            "Turn it on when you scan regularly and want every new file ready for Identify and "
            "for fingerprint-based duplicate proof without a separate step; keep it off when you "
            "scan only to refresh the inventory or run Scan & process all anyway."
        ),
        safety=(
            "Fingerprinting never changes a file and sends nothing: a fingerprint leaves the "
            "computer only when identification runs with AcoustID and Network privacy on. A "
            "hidden or staging file is never fingerprinted as a track."
        ),
        example=(
            "When a desktop scan finishes successfully, this option starts fingerprinting the "
            "newly inventoried tracks."
        ),
    ),
    # Settings > Providers -------------------------------------------------------------------
    "online_lookup_enabled": SettingDetails(
        decides=(
            "While off, no request reaches MusicBrainz, AcoustID, Wikidata, Apple iTunes, Deezer, "
            "Discogs, the Cover Art Archive, Fanart.tv, TheAudioDB, Last.fm or Brave Search, so "
            "Identify, Deep Research, artwork discovery and Full Auto are refused. Each operation "
            "that asks a provider checks it when it builds its provider clients: Identify "
            "(Identifying tracks), Deep Research (Deep Research, Review original albums recheck), "
            "Process To Approval (Process To Approval), provider retries (provider retries run "
            "due), artwork discovery (the cover search, Find cover artwork), a reviewer's image "
            "URL, and Full Auto. The desktop, CLI, HTTP API and MCP read the same saved value; the "
            "settings update saves it."
        ),
        options=(
            on(
                "Provider requests are allowed, each still gated by its own switch and "
                "credential (AcoustID, MusicBrainz, Discogs catalog, the cover sources) "
                "and sent through the provider cache, the provider's rate limiter and its "
                "circuit breaker."
            ),
            off(
                "No provider request is sent. Identify, Deep Research, the research of "
                'Process To Approval and artwork discovery cannot run ("Online provider '
                'lookups are disabled in Settings."), Find cover artwork is unavailable, an '
                "image URL is refused (an image file still works), and Full Auto is refused "
                '("Full Auto Process requires Online Lookup in Settings > Identification and '
                'research > Online sources."). Local work still runs: Scan, fingerprinting, '
                "the integrity check, Review of stored results, tag writes and Undo. Configured "
                "servers and update checks have their own controls. The BeatNeat version check "
                "contacts only GitHub's API. SQLite has a separate check. Neither sends library "
                "data. The default schedule is daily. Only when I check stops both scheduled "
                "checks."
            ),
        ),
        default=(
            "Off: a new installation asks no music provider until you consent; Identification "
            "and research states that no provider request is sent unless online lookup is "
            "enabled. The desktop's Safe Mode turns it off for its session as well. (The "
            "update check to GitHub is a separate consent, Update checks.)"
        ),
        interactions=(
            "Gates AcoustID, MusicBrainz, Discogs catalog and the cover sources (Covers): "
            "none of them sends anything while this is off. Full Auto Process needs it "
            "together with Embedding and a Recovery folder. The request rates and Cache "
            "retention apply to whatever it allows."
        ),
        when_to_change=(
            "Turn it on once you accept that fingerprints, titles, artists and album names "
            "are sent to the providers you enable; Identify, Deep Research, artwork search "
            "and Full Auto need it. Turn it off to ask no music provider and work on stored "
            "results; for no update check either, set Update checks to Only when I check, and "
            "Plex sync talks only to your own server."
        ),
        safety=(
            "No audio is uploaded except the excerpt of up to 10 seconds you approve for AudD "
            "(AcoustID receives only a fingerprint and its duration), secrets are never stored in "
            "settings, every provider request is "
            "HTTPS-only to a validated public address and fails closed, and no provider answer "
            "is written to a file without Review approval or Full Auto's gates."
        ),
        example=(
            "Turn this on before using MusicBrainz for release details or AcoustID for a "
            "fingerprint lookup."
        ),
    ),
    "acoustid_enabled": SettingDetails(
        decides=(
            "Whether ordinary identification may send a track's Chromaprint fingerprint to "
            "AcoustID to find the MusicBrainz recordings it matches. Identify (the desktop's "
            "Identify selected, and identification through the CLI, HTTP API and MCP), the "
            "identification stage of Process To Approval, provider retries and Full Auto's "
            "evidence preparation build their identification service only when this, Network "
            "privacy, MusicBrainz and the AcoustID application API key are all set. Deep "
            "Research does not need it. The desktop, CLI, HTTP API and MCP read the same saved "
            "value, and a settings update through any of them saves it."
        ),
        options=(
            on(
                "Identification posts each new fingerprint, its rounded duration and both keys "
                "(the application API key and your user API key) to AcoustID (one lookup per "
                "fingerprint, cached for Cache retention), opens the matched recordings at "
                "MusicBrainz and scores candidates behind the filename and duration guards. A "
                "missing user API key pauses new requests. Choose Connect account… on Home "
                "or in Settings. Cached matches remain usable. A refused key pauses lookups "
                "with AcoustID's reason: error 4 (invalid API key) names the most common mix-up, "
                "and says so when the two rows hold the same key; error 6 (invalid user API "
                "key) points to AcoustID user API key."
            ),
            off(
                'Identify is refused ("AcoustID and MusicBrainz must both be enabled for '
                'identification."; the desktop says "Configure online providers before '
                "identification\"), the desktop's Scan & process all is refused, and Process To "
                "Approval and Full Auto cannot identify a track that still needs it. Deep "
                "Research still researches from tags, filename and duration and reads AcoustID "
                "matches stored earlier."
            ),
        ),
        default=(
            "Off. On a fresh setup, allowing online lookups selects AcoustID and MusicBrainz. "
            "You can change either choice before finishing."
        ),
        interactions=(
            "Needs Network privacy, MusicBrainz and an AcoustID application API key that "
            "resolves, plus your AcoustID user API key. The fingerprints come from fpcalc "
            "executable. Lookups are spaced by AcoustID requests per second and their answers "
            "kept for Cache retention. The desktop's Safe Mode turns it off for its session."
        ),
        when_to_change=(
            "Turn it on to identify recordings by sound. Built in means the application key "
            "is included. If it is missing, use Register your own application and Change… "
            "to store one. For your user API key, choose Connect account… or choose Enter "
            "a key… and paste your key from https://acoustid.org/api-key. They are two "
            "different keys. The AcoustID user API key row and System status show whether "
            "your user API key is set."
        ),
        safety=(
            "A lookup sends the fingerprint, its duration and both keys over HTTPS. Audio, "
            "file names and tags stay local. A candidate that contradicts an "
            "explicit `Artist - Title` filename or the song's length is not promoted, and "
            "nothing is written without Review approval or Full Auto's gates. Neither key is "
            "ever shown: the two stored keys are compared as hashes in memory."
        ),
        example=(
            "With online lookup allowed, this option lets Identify submit a local fingerprint "
            "and its duration to look for a recording match."
        ),
    ),
    "acoustid_contributions_enabled": SettingDetails(
        decides=(
            "Whether you can contribute a strong, manually approved fingerprint link to AcoustID "
            "through Review or the automation interfaces."
        ),
        options=(
            on("Review can preview and submit one eligible track after a separate confirmation."),
            off("Review keeps the track's fingerprint and approval local to this workflow."),
        ),
        default="Off. Turning it on allows you to choose and confirm individual contributions.",
        interactions=(
            "Network privacy and AcoustID must be on. Contributions use the same AcoustID "
            "application API key and AcoustID user API key as fingerprint lookups, and the same "
            "key in both rows is refused before anything is sent. Choose Connect account… or "
            "Enter a key… beside AcoustID user API key. If a key is set, choose Change… first."
        ),
        when_to_change=(
            "Turn it on if you want to share, for example, the proven MusicBrainz recording "
            "link for one song you have just approved in Review."
        ),
        safety=(
            "The exact preview shows the fingerprint, playing time and MusicBrainz recording ID. "
            "Confirmation sends those three values to AcoustID with both keys for authentication. "
            "This external contribution is permanent. Local audio files stay untouched."
        ),
        example=(
            "For a verified fingerprint and approved recording, this option can offer a "
            "contribution preview in Review."
        ),
    ),
    "acoustid_credential_ref": SettingDetails(
        decides=(
            "Built in means BeatNeat includes the application key. Use my own key… stores "
            "an override in Windows Credential Manager. A saved reference takes precedence "
            "even if the entry cannot be read. To get your own application key, "
            "register at acoustid.org (Register your own application, "
            "https://acoustid.org/new-application), which AcoustID's web service calls the "
            "application's API key. Settings keep a keyring reference `keyring:service/account` "
            "naming an entry in the Windows credential store, never the key itself. "
            "Identification resolves it whenever it looks up a fingerprint, and the desktop's "
            "Credential status row and setup guide check it. The "
            "desktop, CLI, HTTP API and MCP read the same saved reference; a settings update "
            "through any of them saves it and refuses secret values. Choose Test beside the stored "
            "key to check it when Network privacy allows online requests."
        ),
        options=(
            level(
                "Empty",
                "Use the included application key if available. Without one, fingerprint "
                "lookups wait for a key. Health flags an invalid included key. "
                "Deep Research is not affected.",
            ),
            level(
                "A keyring reference",
                "Change… stores the application API key and uses "
                "`keyring:beatneat/acoustid` if a keyring reference is absent; it refuses a "
                "key that is already your AcoustID user API key. A lookup reads the key from the "
                "credential store. The row shows Set, Not set or Rejected, and Register your own "
                "application opens acoustid.org's page for a new application.",
            ),
            level(
                "Anything else",
                'Refused when the settings are saved: "Provider credentials must use a '
                'keyring reference."',
            ),
        ),
        default=("No override. Where available, BeatNeat uses the built-in application key."),
        interactions=(
            "Used only while AcoustID, MusicBrainz and Network privacy are on. AcoustID also "
            "needs your user API key for new requests: store it separately in AcoustID user API "
            "key. The key on acoustid.org's API key page is that user API key, not this one: "
            "AcoustID refuses it here as an invalid API key (error 4)."
        ),
        when_to_change=(
            "If the row shows Built in, connect your account without registering an "
            "application. To supply an override, choose Use my own key…. If you already have "
            "an override or no key is included, choose Change… and save Settings."
        ),
        safety=(
            "The key never enters settings or settings profiles; settings hold only the "
            "reference, and the key is sent only to AcoustID with each lookup. The two stored "
            "AcoustID keys are compared as hashes in memory, so neither is shown or logged."
        ),
        example=(
            "You copied the API key from acoustid.org's API key page into this row, and "
            "AcoustID answers invalid API key (error 4): that key belongs in AcoustID user API "
            "key. Register your own application at acoustid.org and store its API key here."
        ),
    ),
    "musicbrainz_enabled": SettingDetails(
        decides=(
            "When off, Identify and Deep Research are refused and artwork discovery asks only its "
            "other sources, such as the Cover Art Archive; when on, MusicBrainz is asked "
            "anonymously at MusicBrainz requests per second. Identification needs it (AcoustID "
            "returns recording ids that MusicBrainz details), and Deep Research is built on its "
            "searches, so Identify, Deep Research, Process To Approval and Full Auto read it, and "
            "artwork discovery's own MusicBrainz lookups follow it too. The desktop, CLI, HTTP API "
            "and MCP read the same saved value; the settings update saves it."
        ),
        options=(
            on(
                "MusicBrainz is asked anonymously (no account) at MusicBrainz requests per "
                "second; lookups of recordings and release groups by id are cached for "
                "MusicBrainz id lookups kept, searches for Cache retention."
            ),
            off(
                'Identify is refused ("AcoustID and MusicBrainz must both be enabled for '
                'identification.") and so is Deep Research ("MusicBrainz must be enabled for '
                'Deep Research."), so Process To Approval and Full Auto cannot research. '
                "Artwork discovery still runs but asks MusicBrainz nothing: no other "
                "editions of the album group, no album search, no linked Discogs release and no "
                "Fanart.tv (which reads the group's artist from MusicBrainz); the Cover Art "
                "Archive, Apple, Deezer, the Discogs catalog searches and the other sources are "
                "still asked."
            ),
        ),
        default=(
            "On: MusicBrainz needs no credential and is the evidence every proposal is built "
            "on; nothing is sent anyway while Network privacy is off (its default)."
        ),
        interactions=(
            "Needs Network privacy; identification also needs AcoustID. Its pace is "
            "MusicBrainz requests per second, its cache MusicBrainz id lookups kept and Cache "
            "retention. Deep Research's other catalogs (Wikidata, Apple, Deezer, Discogs "
            "catalog) are asked only inside Deep Research, so they stop with it. The "
            "desktop's Safe Mode turns it off for its session."
        ),
        when_to_change=(
            "Leave it on. Turn it off only to stop every MusicBrainz request (identification, "
            "research and artwork discovery's lookups) while keeping other online work, such as "
            "the artwork catalogs, available."
        ),
        safety=(
            "Read-only: nothing is submitted to MusicBrainz and no credential is sent, its "
            "answers are evidence that still pass Review or Full Auto's gates, and its "
            "documented limit of one request per second is never exceeded."
        ),
        example=(
            "A fingerprint points to a MusicBrainz recording ID. With this on, Identify can "
            "request the recording's release details."
        ),
    ),
    "wikidata_release_corroboration_enabled": SettingDetails(
        decides=(
            "While Network privacy allows online requests, Review lists Check Wikidata release, "
            "which runs only when asked; Off hides it and disables the release-evidence operation "
            "on every interface. Use it when a proposal has an album title and performer but no "
            "attached MusicBrainz release identity. An exact match shows a Wikidata statement and "
            "its cited sources alongside the proposal."
        ),
        options=(
            on("Show the lookup in Review while Network privacy allows online requests."),
            off("Hide the lookup and disable the release-evidence operation on all interfaces."),
        ),
        default="On. The lookup runs only when you ask for release evidence.",
        interactions=(
            "Under Settings > Identification and research > Online sources, turn off Network "
            "privacy to stop every Wikidata use. Turn off MusicBrainz there to stop Deep "
            "Research's Wikidata lookup. In Settings > Albums and releases > Editions and dates, "
            "open Release date sources. Omit Wikidata and the option for agreeing catalogs "
            "to exclude Wikidata from date-source priority. In Artist images, clear Include "
            "Wikimedia Commons for that search. In Settings > Covers and art > Representative "
            "covers > Advanced, remove A photo of the act from Representative covers: kinds "
            "for this cover search. Turning off MusicBrainz also skips that Wikidata image. "
            "When requesting a Content Classes report, leave the source-year lookup off "
            "to skip Wikidata's film, TV and radio dates."
        ),
        when_to_change="Turn it off to hide the Wikidata release check in Review.",
        safety=(
            "Sends the proposed album title and Wikidata item IDs. It compares the performer "
            "on your computer. The result uses CC0 structured facts and cannot change proposals, "
            "ranking, approval, or files. "
            "Cited pages open only when you activate a link."
        ),
        example=(
            "A Review proposal for Example Record has no MusicBrainz release attached. Check "
            "Wikidata release can show a sourced performer statement for that exact title."
        ),
    ),
    "discogs_search_enabled": SettingDetails(
        title="Discogs catalog",
        decides=(
            "Whether BeatNeat may search the Discogs database with your personal access "
            "token. Deep Research then asks Discogs masters for the artist's original album "
            "and checks the song on a master's own tracklist, but only when Wikidata, Apple "
            "and Deezer left the top proposal unproven. Artwork discovery also uses it to "
            "search Discogs album masters for the cover of a reviewer-supplied album without "
            "a clean original Cover Art Archive front, and a single's or EP's 7-inch, "
            "10-inch, 45 and 78 rpm releases. The desktop, CLI, HTTP API and MCP read the "
            "same saved value; the settings update saves it."
        ),
        options=(
            on(
                "With a token that resolves from the Discogs catalog credential reference, Deep "
                "Research searches Discogs masters (15 results, compilation formats skipped), "
                "opens at most two and counts a master only when its tracklist lists the song; "
                'a catalog-only proposal whose master lists it within 3 s shows "Discogs master '
                'tracklist confirms the song and length v1" and stays review-only. Without a '
                "resolvable token nothing is searched, as when off."
            ),
            off(
                "No Discogs database search: Deep Research uses MusicBrainz, Wikidata, Apple and "
                "Deezer, and artwork discovery skips Discogs album masters and single releases. "
                "Exact linked-release artwork (the Discogs release a MusicBrainz release links "
                "to) is not governed by this switch and still runs while Network privacy and "
                "MusicBrainz are on."
            ),
        ),
        default=(
            "Off: Discogs search needs a personal access token you create on Discogs, and the "
            "free catalogs prove most albums without it, so Discogs is an opt-in extra catalog."
        ),
        interactions=(
            "Needs Network privacy and a token at the Discogs catalog credential reference. "
            "Deep Research also needs MusicBrainz. Discogs single releases works only with "
            "this on. Requests run at Requests per second, at most 1 per second; master "
            "tracklists are cached at least 365 days, or Cache retention when longer, and "
            "empty searches 12 hours."
        ),
        when_to_change=(
            "Turn it on, with a token stored, when many tracks end catalog-only or unresolved: "
            "Discogs tracklists add proof for obscure albums, and its masters supply covers for "
            "reviewer-approved albums and old singles."
        ),
        safety=(
            "Discogs answers stay evidence: a catalog-only proposal it confirms is still "
            "review-only, and nothing is written without Review approval or Full Auto's gates. "
            "Discogs' limit of 60 authenticated requests per minute is never exceeded."
        ),
        example=(
            "Research a single with a missing tracklist. With Discogs enabled and configured, a "
            "Discogs master can supply matching release evidence."
        ),
    ),
    "discogs_credential_ref": SettingDetails(
        title="Discogs catalog credential reference",
        decides=(
            "Where BeatNeat finds your Discogs personal access token: a keyring reference "
            "such as `keyring:beatneat/discogs`, never the token itself. It is resolved "
            "when Deep Research or artwork discovery builds its Discogs clients: the master "
            "search and the artwork's album-master and single-release searches need it (with "
            "Discogs catalog on), and exact linked-release artwork sends it whenever it "
            "resolves, even with Discogs catalog off. The desktop, CLI, HTTP API and MCP read "
            "the same saved reference; the settings update saves it."
            " Choose Test beside the stored key to check it when Network privacy allows "
            "online requests."
        ),
        options=(
            level(
                "Empty",
                "No Discogs database search runs, even with Discogs catalog on, and "
                "linked-release artwork is requested anonymously at no more than 0.4 requests "
                "per second (Discogs' 25 per minute).",
            ),
            level(
                "A keyring reference",
                "The token is read from the credential store and sent in the Authorization "
                "header: Discogs search can run, and linked-release artwork is authenticated at "
                "up to 1 request per second (60 per minute). Change… on the row saves the "
                "token and fills in `keyring:beatneat/discogs` when the field is empty. A "
                "reference whose entry is missing, or whose store is unavailable, counts as no "
                "token.",
            ),
            level(
                "Anything else",
                'Refused when the settings are saved: "Provider credentials must use a '
                'keyring reference."',
            ),
        ),
        default=(
            "None: the token belongs to your Discogs account, so there is nothing to reference "
            "until you store one."
        ),
        interactions=(
            "Read with Discogs catalog and Network privacy. Linked-release artwork is asked "
            "as Linked Discogs releases and Linked Discogs for singles decide. The Discogs "
            "rate is Requests per second, capped at 1 with a token and 0.4 without."
        ),
        when_to_change=(
            "Set it when you turn on Discogs catalog, or to authenticate and speed up "
            "linked-release artwork even without Discogs search."
        ),
        safety=(
            "The token never enters settings or settings profiles and is never logged; "
            "it is sent only to Discogs, over HTTPS."
        ),
        example=(
            "If the store cannot resolve the saved Discogs reference, discovery can still offer "
            "images from other available sources."
        ),
    ),
    "provider_requests_per_second": SettingDetails(
        decides=(
            "How many requests per second may start to the providers without a rate of their "
            "own: Cover Art Archive, Wikidata, Discogs, Fanart.tv, TheAudioDB, Last.fm and "
            "Brave Search. Each stays capped by its own ceiling whatever the value: 1 per "
            "second for all of them except Brave Search (2), and 0.4 for Discogs "
            "linked-release artwork without a token. It does not limit MusicBrainz, Deezer, "
            "Apple iTunes or AcoustID, which have rows of their own. Deep Research, artwork "
            "discovery, Process To Approval and Full Auto read it through every interface; "
            "the settings update saves it."
        ),
        options=(
            level(
                "0.1-0.9",
                "Slower than the ceilings: each of these providers starts at most this many "
                "requests per second, so Deep Research's Wikidata and Discogs steps and artwork "
                "discovery wait longer.",
            ),
            level(
                "1.0",
                "Every one of these providers runs at its ceiling of 1 per second (Brave Search "
                "at 1 as well).",
            ),
            level(
                "1.1-3.0",
                "Only Brave Search, whose ceiling is 2, goes faster (up to 2 per second); every "
                "other provider stays at its ceiling, so values above 2.0 change nothing.",
            ),
        ),
        default=(
            "1.0: the limit most of these providers allow, so the default already runs them at "
            "full permitted speed. Values outside the range 0.1-3.0 are refused."
        ),
        interactions=(
            "MusicBrainz requests per second, Deezer requests per second, Apple iTunes "
            "requests per second and AcoustID requests per second govern those four instead. "
            "Cover image previews have a fixed, separate limit of 2 per second. Fanart.tv, "
            "TheAudioDB, Last.fm and Brave Search are asked only when enabled under Covers, "
            "Discogs search only with Discogs catalog."
        ),
        when_to_change=(
            "Lower it if one of these providers starts refusing requests (its circuit breaker "
            "opens) or the connection is shared; raising it above 1.0 helps only Brave Image "
            "Search."
        ),
        safety=(
            "No provider's own ceiling is ever exceeded, one limit per provider is shared by "
            "every research lane of a process, and a provider that keeps failing is paused by "
            "its circuit breaker (45 s, doubling up to 300 s) instead of being asked faster."
        ),
        example=(
            "At one request per second, lookups to a provider using this limit start at least "
            "one second apart."
        ),
    ),
    "musicbrainz_requests_per_second": SettingDetails(
        decides=(
            "How many MusicBrainz requests may start per second, shared by every lane of one "
            "process: identification, Deep Research, artwork discovery's edition and album "
            "searches, and the MusicBrainz lookup behind linked Discogs artwork. MusicBrainz "
            "is the most used provider (about 11 requests per researched track), so this rate "
            "sets the pace of Identify, Deep Research, Process To Approval and Full Auto's "
            "preparation. Every interface reads it; the settings update saves it."
        ),
        options=(
            level(
                "0.1-0.9",
                "Slower than MusicBrainz allows: research lanes wait longer for each slot. Time "
                "queued for a slot is not charged to Deep Research's 180-second budget, but the "
                "540-second ceiling per track includes it, so very low values can end a track's "
                "research at that ceiling.",
            ),
            level(
                "1.0",
                "MusicBrainz's documented limit of one request per second per client, the "
                "fastest allowed.",
            ),
        ),
        default=(
            "1.0: MusicBrainz documents a limit of one request per second per client, and its "
            "client refuses any faster limiter."
        ),
        interactions=(
            "Independent of Requests per second. Applies while MusicBrainz and Network "
            "privacy allow requests, artwork discovery's lookups included. Cached answers "
            "cost no request: MusicBrainz id lookups kept and Cache retention decide how "
            "often they are asked again."
        ),
        when_to_change=(
            "Keep 1.0. Lower it if MusicBrainz starts refusing requests (its circuit breaker "
            "opens and tracks wait as Provider Retry Queued), for example when another program "
            "on the same connection also uses MusicBrainz."
        ),
        safety=(
            "The value can never exceed 1.0 (validated, and the MusicBrainz client refuses a "
            "faster limiter); MusicBrainz outages are handled by the shared circuit breaker and "
            "the retry queue, never by asking faster."
        ),
        example="Set 0.5 to start at most one public MusicBrainz request every two seconds.",
    ),
    # 0.7.78: an optional self-hosted MusicBrainz mirror.
    "musicbrainz_mirror_url": SettingDetails(
        decides=(
            "Where MusicBrainz requests go: empty is the public musicbrainz.org; a URL is a "
            "self-hosted MusicBrainz server that mirrors the public database (for example "
            "musicbrainz-docker, http://localhost:5000; the tool adds `/ws/2`). Then every "
            "MusicBrainz web-service request of identification, Deep Research, artwork "
            "discovery, linked Discogs artwork and Fanart.tv's artist lookup goes to the "
            "mirror at MusicBrainz mirror requests per second instead of one request per "
            "second. Every interface reads it; the settings update saves it."
        ),
        options=(
            level(
                "Empty",
                "musicbrainz.org at MusicBrainz requests per second (at most 1).",
            ),
            level(
                "http://localhost:5000 (this computer)",
                "A mirror on this computer: plain http:// is accepted only for localhost, "
                "127.0.0.1 and ::1, and the addresses it resolves to must all be loopback.",
            ),
            level(
                "https://… (the network)",
                "A mirror elsewhere on the network: https:// with a certificate this computer "
                "trusts; private addresses are allowed for this host only.",
            ),
        ),
        default=(
            "Empty (musicbrainz.org): a mirror is an optional server you run yourself "
            "(musicbrainz-docker with indexed search: about 350 GB of disk, 16 GB of RAM). "
            "Hosting MusicBrainz locally in docs/providers.md covers setting it up, securing it "
            "and keeping it current."
        ),
        interactions=(
            "Needs MusicBrainz and Network privacy. Its rate is MusicBrainz mirror requests "
            "per second; MusicBrainz requests per second then applies to nothing. The mirror "
            "has its own circuit breaker. The cache is shared with musicbrainz.org's answers "
            "(a mirror replicates the same data), so switching either way keeps it. The links "
            "the tool shows still open musicbrainz.org. The Cover Art Archive, AcoustID, "
            "Discogs, Deezer, Apple iTunes and Wikidata keep their own servers. "
            "Machine-local: not in settings profiles."
        ),
        when_to_change=(
            "Set it after your mirror has imported the database, built its search indexes and "
            "answers `<url>/ws/2/recording?query=test&fmt=json` with recordings: research "
            "searches recordings and release groups, so a mirror without search is not enough. "
            "Clear it when the mirror is down: requests to an unreachable mirror fail and wait "
            "in the retry queue; there is no automatic fall back to musicbrainz.org."
        ),
        safety=(
            "Requests to exactly this scheme, host and port may use private addresses, and "
            "plain HTTP only on this computer; everything else keeps the HTTPS-only, "
            "public-address policy. The addresses are still pinned per request, redirects "
            "refused and responses bounded. musicbrainz.org itself is never accepted as a "
            "mirror, so its one request per second cannot be lifted."
        ),
        example=(
            "For a mirror on this computer listening on port 5600, enter http://localhost:5600 "
            "as its address."
        ),
    ),
    "musicbrainz_mirror_requests_per_second": SettingDetails(
        decides=(
            "At the default 10, fresh research waits about a tenth as long for MusicBrainz as at "
            "musicbrainz.org's 1 per second, and each process, the desktop or a background "
            "server, keeps its own limiter. Used only while a mirror is set."
        ),
        options=(
            level("1-9", "Gentler on a small mirror (a laptop, a busy NAS)."),
            level(
                "10",
                "A local musicbrainz-docker answers this comfortably; fresh research then waits "
                "about a tenth as long for MusicBrainz as at musicbrainz.org's 1 per second.",
            ),
            level("11-50", "For a mirror on fast hardware; research lanes rarely need more."),
        ),
        default=(
            "10.0: about ten times musicbrainz.org's limit, well within a local mirror's capacity."
        ),
        interactions=(
            "Ignored without MusicBrainz mirror. Independent of MusicBrainz requests per "
            "second, which governs musicbrainz.org only. Each process (the desktop app, a "
            "background server) has its own limiter, so two researching at once can send "
            "twice the rate. Machine-local: not in settings profiles."
        ),
        when_to_change=(
            "Lower it if the mirror reports errors or slows down under research, and while it "
            "rebuilds its search index; raise it for a mirror with spare capacity when "
            "Activity shows research waiting for the musicbrainz mirror limiter "
            "(`provider_limiters`)."
        ),
        safety=(
            "Bounded 1-50 (validated). The mirror's circuit breaker pauses requests after "
            "repeated failures, as for musicbrainz.org."
        ),
        example=(
            "With a mirror configured, a rate of five allows up to five requests to start per "
            "second across the research lanes."
        ),
    ),
    "deezer_enabled": SettingDetails(
        decides=(
            "Whether BeatNeat sends anything to Deezer when it searches for a cover or researches "
            "a song. Every interface reads it, and the settings update saves it. "
            "If Deezer refuses 20 requests in a row on at least 3 of the last 7 days, BeatNeat "
            "tries it once a day. Searches can finish without it until it answers again."
        ),
        options=(
            on("Deezer is one of the sources of covers, artist pictures and original albums."),
            off(
                "Nothing is sent to Deezer. Searches use the other sources and are complete "
                "without it."
            ),
        ),
        default="On: Deezer is asked for covers, artist pictures and original albums.",
        interactions=(
            "Needs Network privacy. Deezer requests per second sets how fast it is asked. Songs "
            "are never identified with Deezer."
        ),
        when_to_change=(
            "Turn it off if you don't want to use Deezer, or if the line below the switch says "
            "that it hasn't answered for a long time."
        ),
        safety=(
            "Covers and evidence that came from Deezer stay as they are. A Deezer cover that you "
            "chose but that isn't in the file yet can't be downloaded while this is off."
        ),
        example=(
            "With this off, a cover search asks the Cover Art Archive, Apple and your other "
            "sources."
        ),
    ),
    "deezer_requests_per_second": SettingDetails(
        decides=(
            "Below the default 2.0, Deezer's own ceiling, artwork discovery and Deep Research's "
            "original-album step wait longer for Deezer, since every Deezer request in one process "
            "draws from this single limit. Artwork discovery (the cover search, Find cover "
            "artwork), Deep Research, Process To Approval and Full Auto read it through every "
            "interface; the settings update saves it."
        ),
        options=(
            level(
                "0.1-1.9",
                "Fewer Deezer searches per second: artwork discovery and Deep Research's catalog "
                "step wait longer for Deezer.",
            ),
            level(
                "2.0",
                "Deezer's ceiling of 2 per second, the fastest allowed.",
            ),
        ),
        default=(
            "2.0, Deezer's limit: artwork discovery and Deep Research ask Deezer as fast as it "
            "allows, independent of the global Requests per second (1.0)."
        ),
        interactions=(
            "Independent of Requests per second; needs Network privacy and Ask Deezer. Deep "
            "Research also needs MusicBrainz. Empty Deezer searches are "
            "cached 6 hours, others for Cache retention."
        ),
        when_to_change=(
            "Keep 2.0; lower it only if Deezer starts refusing requests (its circuit breaker "
            "opens)."
        ),
        safety=(
            "Never above 2 per second (validated, and the Deezer client refuses a faster "
            "limiter). Cover previews use their own fixed limit of 2 per second, and a Deezer "
            "cover is still checked and chosen through Review or Full Auto's gates."
        ),
        example=(
            "If a cover lookup and an album lookup run together, both draw from the same Deezer "
            "request limit."
        ),
    ),
    "itunes_requests_per_second": SettingDetails(
        decides=(
            "At the default 0.3, searches start about three seconds apart, 18 a minute within the "
            "roughly 20 a minute Apple documents; from 0.4 Apple may refuse them for a while and "
            "its circuit breaker opens. One limit per process serves both artwork discovery's "
            "Apple cover searches and Deep Research's Apple original-album catalog. Artwork "
            "discovery (the cover search, Find cover artwork), Deep Research, Process To Approval "
            "and Full Auto read it through every interface; the settings update saves it."
        ),
        options=(
            level(
                "0.1-0.2",
                "Fewer Apple searches: artwork discovery and Deep Research's catalog step wait "
                "longer for Apple.",
            ),
            level(
                "0.3 (default)",
                "18 searches a minute, within the about 20 a minute Apple documents for its "
                "public catalog.",
            ),
            level(
                "0.4-2.0",
                "Faster than Apple documents: Apple may refuse searches for a while (its circuit "
                "breaker then opens and the searches wait).",
            ),
        ),
        default=(
            "0.3 (2.0 earlier): Apple documents about 20 searches a minute for its public "
            "catalog, so artwork discovery and Deep Research ask Apple at 18 a minute, "
            "independent of the global Requests per second (1.0)."
        ),
        interactions=(
            "Independent of Requests per second; needs Network privacy. Apple has no switch "
            "of its own: its public catalog is a credential-free source of artwork discovery "
            "and of Deep Research (which needs MusicBrainz, MusicBrainz), where it supplies "
            "much of the independent album proof. Empty Apple searches are cached 6 hours, "
            "others for Cache retention."
        ),
        when_to_change=(
            "Keep 0.3. Settings saved with the earlier default keep the 2.0 they stored (saved "
            "settings hold every value): set 0.3 here to follow Apple's limit."
        ),
        safety=(
            "Never above 2 per second (validated, and the Apple clients refuse a faster "
            "limiter). Only the public catalog is asked, with no credential, and its answers "
            "remain evidence for Review or Full Auto's gates."
        ),
        example=(
            "At 0.3 requests per second, Apple cover and album searches start roughly three "
            "seconds apart when work is waiting."
        ),
    ),
    "acoustid_requests_per_second": SettingDetails(
        decides=(
            "Identify, the identification stage of Process To Approval, provider retries and Full "
            "Auto's preparation share this limit within one process, and below the default 3.0 "
            "identification waits longer before opening matched recordings. Every interface reads "
            "it, and a settings update through any of them saves it."
        ),
        options=(
            level(
                "0.1-2.9",
                "Fewer fingerprint lookups per second: identification waits longer for "
                "AcoustID before it opens the matched recordings.",
            ),
            level(
                "3.0",
                "AcoustID's ceiling of 3 per second, the fastest allowed.",
            ),
        ),
        default=(
            "3.0, AcoustID's limit: identification looks up fingerprints as fast as AcoustID "
            "allows, independent of the global Requests per second (1.0)."
        ),
        interactions=(
            "Applies only while AcoustID and Network privacy are on with an AcoustID "
            "application API key that resolves and your AcoustID user API key stored. Each "
            "fingerprint needs one lookup, cached for Cache retention; the MusicBrainz details "
            "that follow are paced by MusicBrainz requests per second, which allows only 1 per "
            "second."
        ),
        when_to_change=(
            "Keep 3.0; lower it only if AcoustID starts refusing requests (its circuit breaker "
            "opens)."
        ),
        safety=(
            "Never above 3 per second (validated and capped in code); a refused request (HTTP "
            "429 or 5xx) is tried at most three times in all, honouring Retry-After. Only the "
            "fingerprint, its duration and the two AcoustID keys are sent."
        ),
        example=(
            "If multiple tracks need identification at once, their AcoustID fingerprint lookups "
            "share the same three-per-second default."
        ),
    ),
    "cache_ttl_days": SettingDetails(
        decides=(
            "How long a provider's normalized answer is reused before the provider is asked "
            "again: AcoustID matches, MusicBrainz searches, Wikidata, Apple iTunes, Deezer, "
            "Discogs, Cover Art Archive and the optional artwork sources. Identify, Deep "
            "Research, artwork discovery, Process To Approval and Full Auto read it through "
            "every interface; the settings update saves it. Each answer is stamped with its "
            "expiry when it is stored, so a new value applies to answers fetched from then "
            "on."
        ),
        options=(
            level(
                "1, 7 or 14 days",
                "Answers expire soon: rescans and repeated research ask the providers again "
                "more often (more requests, slower) and the cache stays small.",
            ),
            level(
                "30 days · Recommended",
                "The default balance between fresh catalog data and repeat requests.",
            ),
            level(
                "60, 90 or 180 days, or 1 year",
                "Fewer repeat requests when tracks are researched again; the cache grows and "
                "catalog corrections reach you later.",
            ),
            level(
                "Unlimited (no automatic expiry)",
                "Answers stored from then on never expire, MusicBrainz id lookups included, and "
                "nothing is pruned on Save. Empty Apple, Deezer and Discogs searches still "
                "expire after 6 to 12 hours, so a missing result is asked again.",
            ),
            level(
                "Another number of days",
                "changing Settings accepts any whole number of days from 1 to 3650, or null "
                "for Unlimited; the desktop lists such a value as an extra entry.",
            ),
        ),
        default=(
            "30 days, marked recommended in Settings: research repeated within a month reuses "
            "the answers instead of spending provider rate limits, and catalog corrections are "
            "picked up within a month."
        ),
        example=(
            "With 7 days selected, a saved Deezer album match can be reused on day 3. After "
            "a week, a new search asks Deezer again."
        ),
        interactions=(
            "MusicBrainz lookups by a fixed id keep MusicBrainz id lookups kept instead, and "
            "never expire when this is Unlimited; Discogs master tracklists keep at least 365 "
            "days. Saving a shorter value in the desktop (or importing a profile with one) "
            "prunes older provider-cache records and cache files, keeping fixed-id "
            "MusicBrainz lookups until they are older than their own retention. changing "
            "Settings does not prune: the API, CLI and MCP use cache preview prune and cache "
            "prune with a retention in days."
        ),
        when_to_change=(
            "Shorten it when the Disk free indicator warns (less than 10% free) or Cache space "
            "grows too large; lengthen it when you research the same library often and want "
            "fewer provider requests."
        ),
        safety=(
            "The cache holds only normalized, secret-free provider answers; a prune never "
            "touches audio files, tags, backups or history and asks no provider. A cached "
            "answer is evidence like a fresh one and still passes Review or Full Auto's gates."
        ),
    ),
    "musicbrainz_fixed_id_cache_days": SettingDetails(
        decides=(
            "Within this many days, research that reads a recording by its MBID or a release "
            "group's editions, official first-release date, original and earliest tracklists and "
            "dated releases again sends no MusicBrainz request; a change applies to lookups made "
            "from then on. Searches and listings that grow (an artist's singles) keep Cache "
            "retention. Identify, Deep Research and artwork discovery read it through every "
            "interface, and a cache prune keeps these lookups until they are older than this; the "
            "settings update saves it."
        ),
        options=(
            level(
                "1-179 days",
                "These lookups are asked again sooner. At or below Cache retention they live no "
                "longer than searches (below it they even expire first), and a prune treats "
                "them like any other answer.",
            ),
            level(
                "180 days",
                "A recording or release group rarely changes once entered, so research that "
                "reads one again within half a year costs no MusicBrainz request.",
            ),
            level(
                "181-3650 days",
                "Kept longer still: fewer MusicBrainz requests, with edition and date data that "
                "may be older.",
            ),
        ),
        default=(
            "180 days: with only Cache retention's 30 days a large part of the cache expires "
            "between research passes, while most repeat research reads these lookups again "
            "and a recording or release group rarely changes once entered."
        ),
        interactions=(
            "Ignored while Cache retention is Unlimited: these lookups never expire either. "
            "The desktop's prune after a shorter Cache retention and cache prune keep them "
            "for this many days (the prune preview binds the value). Each lookup keeps the "
            "expiry it was stored with, so a change applies to lookups made from then on. New "
            "lookups need MusicBrainz and Network privacy."
        ),
        when_to_change=(
            "Keep 180 days; shorten it if you depend on recent MusicBrainz edits to recordings "
            "or release groups, lengthen it to spare MusicBrainz requests on a stable library."
        ),
        safety=(
            "Only normalized, secret-free MusicBrainz answers are kept; the value changes when "
            "MusicBrainz is asked again, never what research may conclude or write, and every "
            "lookup that does go out keeps the one-request-per-second limit."
        ),
        example=(
            "With 180 days selected, a fresh lookup for the same release-group ID can reuse its "
            "saved edition facts during that period."
        ),
    ),
    # 0.7.87: library.fingerprint.missing.
    "fingerprint_skip_folders": SettingDetails(
        decides=(
            "Which folders Fingerprint missing files leaves out when it fingerprints every "
            "Library file never fingerprinted: every file below a folder named here is "
            "skipped (`skipped_by_folder`). An entry is a folder name, matched as any folder "
            "of a path ignoring case (Audio Books matches X:\\Audio\\Audio Books\\Dune\\01.mp3), "
            "or a folder path, matched as a prefix. A call's `skip_folders` overrides it."
        ),
        options=(
            level("Empty", "Every file never fingerprinted is selected."),
            level(
                "Names or paths, one per line",
                "Their files are left out; they stay unfingerprinted until the entry is removed "
                "or a call names them (`paths`, or `skip_folders` []).",
            ),
        ),
        default=(
            "Empty: the tool fingerprints every file unless told otherwise; add the folders of "
            "audiobooks or other long spoken-word files that need no fingerprint."
        ),
        example=(
            "Audio Books and Podcasts leave out X:\\Audio\\Audio Books\\Dune (hours-long chapters "
            "with no duplicate copies to prove) and every Podcasts folder, and fingerprints "
            "every other file never fingerprinted."
        ),
        interactions=(
            "Only Fingerprint missing files reads it; fingerprinting of named files and "
            "Automatic fingerprinting fingerprint whatever they are given."
        ),
        when_to_change=(
            "Add folders of long spoken-word or non-music files whose fingerprints nothing uses."
        ),
        safety=(
            "Skipping only leaves files unfingerprinted; nothing is written to a media file by "
            "any fingerprinting, and the duplicates rules then simply have fewer proofs."
        ),
    ),
    "fingerprint_run_chunk_size": SettingDetails(
        decides=(
            "How many files one chunk of Fingerprint missing files holds. Each chunk is "
            "admitted to the research lane as a fingerprinting of exactly its files, so a "
            "write of other files runs beside the run and a write of a chunk's file waits "
            "only for that chunk (a chunk a running write names waits for the lane, "
            "`lane_waits`)."
        ),
        options=(
            level("16-1,000 files", "The chunk size."),
            level(
                "256 files (default)",
                "About 50 seconds of fingerprinting per chunk on a network share.",
            ),
        ),
        default=(
            "256 files: about 50 s per chunk on a network share, short enough that a write of "
            "a chunk's file never waits long."
        ),
        example=(
            "A tranche writes 100 files while the run fingerprints more than 100,000 files: "
            "only the chunk that holds one of them waits (about a minute); every other chunk "
            "runs beside the "
            "tranche. An unbounded write (a resumed tranche job) makes each chunk wait until it "
            "ends."
        ),
        interactions=(
            "fpcalc processes at once (Missing fingerprints: fpcalc processes) works through "
            "each chunk; research and writes in parallel (Research beside writes) off makes "
            "every chunk wait for the write lane to be idle."
        ),
        when_to_change="Lower it when writes must start sooner; raise it for fewer admissions.",
        safety=(
            "A file is never fingerprinted while a write of it runs, and a file that changed "
            "since its scan is never fingerprinted as its old bytes."
        ),
    ),
    "fingerprint_run_workers": SettingDetails(
        decides=(
            "How many files Fingerprint missing files fingerprints at once (one fpcalc "
            "process each)."
        ),
        options=(
            level("1-8 processes", "The files fingerprinted at once within a chunk."),
            level(
                "8 processes (default)",
                "The most a gigabit network share serves faster; more would only wait on it.",
            ),
        ),
        default=(
            "8: measured on a gigabit network share, fpcalc fingerprinted 12.4 files a second "
            "with 3 processes, 20.2 with 8, and fewer again with 12 or 16 (the share's link was "
            "full)."
        ),
        example=(
            "On a network share one fpcalc process fingerprints about 5 files a second in "
            "sequential calls; eight processes overlap the share's reads and the decoding until "
            "the link is full, about 1.6 times as fast as three."
        ),
        interactions=(
            "Works through each chunk of Missing fingerprints: files per chunk files. fpcalc "
            "reads the files beside any other reads of the share (Network share: files read "
            "at once does not bound it)."
        ),
        when_to_change=(
            "Lower it (3 was the earlier default) to leave the share's link free for Plex or "
            "other computers while the run goes on, or on a computer with few cores."
        ),
        safety=(
            "Each file is fingerprinted by the same service as fingerprinting, its source "
            "identity checked before the fingerprint is stored."
        ),
    ),
    "cache_space_warning_percent": SettingDetails(
        decides=(
            "When the desktop warns that the volume holding the application cache is nearly "
            "full: a warning banner (red edge) below the shell's top bar, with Open cache "
            "settings and Show disk space. The free share is checked when the window starts and "
            "every 10 minutes while it is open (one volume query, no cache walk). Dismissed, the "
            "banner stays away until free space falls past the next step below this share (15, "
            "10, 5, 2 and 1 %); above it the banner goes."
        ),
        options=(
            level("1-14 %", "The banner waits until the volume is fuller."),
            level("15 % (default)", "The banner warns when less than 15 % of the volume is free."),
            level("16-50 %", "An earlier warning, for a small cache volume."),
        ),
        default=(
            "15 %: on a 500 GB system drive that leaves about 75 GB, room to prune the cache or "
            "move files before provider and artwork work fails for lack of space."
        ),
        example=(
            "With the warning at 15% and danger at 5%, a 200 GB drive with 25 GB free shows "
            "the warning banner."
        ),
        interactions=(
            "Cache volume: danger below turns the banner into a danger banner; it never "
            "counts above this share. Cache retention is what Open cache settings opens. "
            "Home's Configuration and health uses the same share for the library's and the "
            "data folder's drives: below it, Disk space is listed as a need."
        ),
        when_to_change=(
            "Lower it on a large drive that is often full on purpose; raise it on a small one."
        ),
        safety=(
            "It only decides when a banner shows; nothing is deleted or pruned by it. This "
            "computer's own setting: settings profiles do not carry it."
        ),
    ),
    "cache_space_danger_percent": SettingDetails(
        decides=(
            "When the cache-space banner becomes a danger banner: below this free share of the "
            "cache volume (and never above Cache volume: warn below)."
        ),
        options=(
            level("1-4 %", "The banner turns red only when the volume is almost full."),
            level("5 % (default)", "The banner turns red below 5 % free."),
            level(
                "6-50 %",
                "An earlier red banner; a value at or above the warning share makes every "
                "cache-space banner a danger banner.",
            ),
        ),
        default=(
            "5 %: below it a scan's database growth or an artwork download can run out of room."
        ),
        example=(
            "With the warning at 15% and danger at 5%, a 200 GB drive with 8 GB free shows "
            "the danger banner."
        ),
        interactions=(
            "Cache volume: warn below decides when any banner shows; the steps it shows again "
            "at are 15, 10, 5, 2 and 1 % below that share."
        ),
        when_to_change="Raise it when the cache shares a small drive with other programs.",
        safety=(
            "It only changes the banner's tone. This computer's own setting: settings profiles "
            "do not carry it."
        ),
    ),
    "musicbrainz_mirror_busy_retries": SettingDetails(
        decides=(
            'How often a request to the MusicBrainz mirror that answered "busy" (HTTP 503 or '
            "504) is asked the mirror again before it counts toward the mirror's shared "
            "cooldown and goes to its fallback (MusicBrainz mirror: when it is down). A "
            "mirror whose search index is cold gives each search a few seconds, then answers "
            "503; asked again a few seconds later, the warmed index answers. The waits double "
            "from 2 seconds (2, 4, 8 ...), or follow the mirror's own Retry-After, at most 30 "
            "seconds each."
        ),
        options=(
            level("0", "No retry: the first busy answer counts toward the cooldown, as before."),
            level("3 (default)", "Up to three more tries, after 2, 4 and 8 seconds."),
            level("1-8", "That many more tries."),
        ),
        default="3: enough for a cold index to warm, short enough not to stall research.",
        example=(
            "A mirror whose caches had been dropped answered its searches with 503 after "
            "5 seconds; the cooldown opened four times and lookups went to musicbrainz.org at one "
            "request per second. With 3 retries the same searches are asked again and answered "
            "by the mirror once its index is warm."
        ),
        interactions=(
            "Only with MusicBrainz mirror set; musicbrainz.org itself is never asked again "
            "this way. The 503 slow-down (MusicBrainz HTTP 503) still halves the mirror's "
            "rate while it is busy; a request still busy after its retries counts toward the "
            "cooldown (Provider breaker threshold)."
        ),
        when_to_change=(
            "Lower it to send lookups to the fallback sooner; raise it for a mirror whose index "
            "warms slowly."
        ),
        safety="Read-only lookups; a waiting request can be cancelled.",
    ),
    "musicbrainz_browse_time_limit_seconds": SettingDetails(
        decides=(
            "The longest one MusicBrainz browse may take in all, its answer included: a "
            "release group's editions with their tracks, a recording's releases, an act's "
            "singles. A request's own timeout only bounds each wait for data, so a slowly "
            "streamed answer could take minutes; past this limit the browse is a slow answer: "
            "from the mirror it goes to the fallback (MusicBrainz mirror: when it is down), "
            "and it never counts toward a cooldown. From the mirror these browses also ask "
            "for 10 editions a page instead of 25."
        ),
        options=(
            level("10-59", "Give up on a slow browse sooner."),
            level("60 (default)", "One minute per browse."),
            level("61-600", "Wait longer."),
        ),
        default="60 seconds: far longer than a warm answer, far shorter than a stalled one.",
        example=(
            "One release browse with recordings can take 191 s on a cold mirror. "
            "With the default it stops after 60 s and musicbrainz.org answers it."
        ),
        interactions=(
            "The mirror's busy retries (MusicBrainz mirror: busy retries) are separate: a "
            "busy answer is asked again, a slow one is not."
        ),
        when_to_change="Raise it when a slow network makes big browses take longer.",
        safety="Read-only lookups; a browse past the limit is asked elsewhere, never written.",
    ),
}
