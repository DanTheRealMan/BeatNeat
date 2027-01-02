# Settings

**[User guide](../user-guide.md)** · Previous: [The Assistant](the-assistant.md) · Next: [Testing in a synthetic sandbox](../user-guide.md#testing-in-a-synthetic-sandbox)

Settings are validated and stored in the application database, and every setting explains itself in
the app. This section explains how the Settings workspace works, the starting profiles and what
each group holds, and describes the curation rules grouped by what they decide. For the complete
list of every setting with its key, default and range, see the
[settings reference](../business-logic.md#settings-reference); for each setting's full explanation,
see [Settings in detail](../business-logic.md#settings-in-detail).

## How settings work

**Category rail.** Choose one of fifteen categories on the left. Each shows how many settings
it holds. Unsaved edits are counted next to their category. A category with an invalid value or
a rejected credential shows an exclamation mark. Use Up and Down while the rail has focus. Each section
shows its essential settings and opens its own Advanced settings. On a category's first open,
its heading appears first and its sections fill in. You can switch categories while rows load,
and search for a setting or load a profile before visiting its category.

If BeatNeat can't read a setting, it shows which value it uses for now. Choose a value
and save to clear the note, even if you choose the value already shown. Saving an
unrelated change leaves your other choices alone. If BeatNeat can't read your MusicBrainz
mirror address, it turns MusicBrainz off. Enter your mirror address before turning it
back on, or leave the address empty and turn MusicBrainz on to use the public service.
A profile or **Reset** leaves it off until then. BeatNeat keeps the damaged address
separately.

- **Narrow windows** (Settings narrower than about 880 px: or below 1,040 to 1,110 px
  at larger text sizes) keep the profile in one row. Search and the **Group** choice stay above
  the settings, so the group has the workspace's whole
  width. Up and Down in the box move between the groups, and a search result or a link still
  opens its group there. There each setting's name goes above its control, and in every window
  a long check box's words wrap under it, so no group scrolls sideways.
- **Always show advanced** (beside the search, `settings_show_advanced`) keeps the Advanced settings open in every section. It is saved the moment you switch it.
- Find the setup guide, disk space and cache under **Library and scanning**. The profile export
  and import, database backups and crash report are under **Updates and diagnostics**.
- Which group and section a setting is in, and whether it is essential, is listed in the
  [settings reference](../business-logic.md#settings-reference).

**Sub-groups.** Within each section, the settings that work together sit in a framed panel
with a coloured edge, an icon, a title and a one-line description, such as **Permission to go
online** or **AcoustID fingerprint lookup** under Online sources. The Advanced fold keeps its
sub-groups too.

**The status line.** Under a category's title, at most four tiles show the switches that other
settings of the category wait for, with their state (for example **Network privacy: Off**).

- Select a tile, or press Enter on it, to go to that switch; its row is tinted for a moment.
- Tab reaches the tiles after the header and before the category's first setting.
- In a narrow window the tiles take two rows of two.

**Rows.** Each row shows a short summary under the setting's name. Hover over a choice to read its
full value.

- A choice list with a few choices shows them as bullet lines: each choice's name and what it
  does, the current one marked. When several rows of a sub-group share the same choices, the
  sub-group's heading lists them once.
- A note, such as Privacy, shows its sentences as bullet lines.
- Chips mark a setting that applies to **This computer only**, uses an online service
  (**Online**), takes effect after a restart (**Restart needed**) or can change files
  (**Changes files**, the only amber chip). A workflow that changes files shows its own preview
  and asks for confirmation.

**Two columns, and a divider between them.** Each row has the setting's name and description on
the left and its control on the right:

- The names column ends just to the right of the category's widest setting description, so each
  description fits on one line. In a window too narrow for that, the controls keep their minimum
  width and the descriptions wrap.
- Each control is only as wide as it needs to be. A choice box fits its longest choice, up to a
  limit, and a text box takes a readable width. The rest of the right column stays empty.
- Drag the thin line between the columns to give the descriptions more or less of the width.
  Every category follows, and Settings remembers the position the next time you open it.
- With the line focused (Tab reaches it just before a category's first setting), Left and Right
  move it, and Shift moves it further.
- To put it back just right of the widest description, double-click the line, press Home on it,
  or right-click it and choose **Reset column widths**.

In a narrow window each name goes above its control, so there is no divider.

**Settings that depend on another.** A setting used only while another one is on hangs from
it: it is indented under it, joined by a line, and "Used when … is …" shows above it while the
other setting is not in that state.

- Some of these settings are disabled until then. They keep their value for the next time.
- The others are only dimmed, so you can prepare a value before you switch the other setting
  on. A dimmed setting can still be reached with Tab, and its description says why it is dimmed.
- A sub-group that depends on a setting elsewhere shows a **Uses …** chip in its heading, and its
  rows dim together.

Credential rows show **Set**, **Not set** or **Rejected**. **Change…** opens a masked prompt
and saves the credential in the system credential store. Use the row's tooltip for setup
details. Settings stores the reference separately when you choose **Save**.

**Every setting explains itself.** Select the **i** beside a setting to open its editor and
explanation together. The details pane sits beside the list in a wide window and opens over it in a
smaller one. Scroll the pane to reach the examples and controls when space is tight. The same
control is shown in both places, so changes stay in the Settings draft when you close the pane.

- The details show the choices and their effects, the default, related settings and the safeguards.
  The path template shows the file name a synthetic example would get as you edit it.
- **Reset** returns the selection to its starting profile. **Copy name for scripts** copies the
  setting's name for CLI, HTTP or MCP. When a row contains several settings, choose which name to
  copy.
- Use **Open in Help** for the same topic in the Help panel and the link to the full guide.
  Shift+F1 gives What's This help. Escape closes the Settings details and returns focus to the row's
  information button.

**Search settings.** The search field above the groups (**Search all … settings**) matches group
names, setting names, choices, control help, accessible names and the words of each setting's
explanation as you type, folded settings included. A matching sentence appears under a result.
An exact setting name comes first. The count separates names containing the search phrase
from other mentions. The save confirmation disappears when you have unsaved changes.
Results appear as keyboard- and pointer-operable
links. Each names the category, section and sub-group, such as **Identification and research ›
Online sources › AcoustID fingerprint lookup → AcoustID application API key**. Choosing one opens the
category, expands its section when needed, focuses the setting and tints its row for a moment.

**See how your choices work together.** Search for an overview by name or expand it in its
group. Each one shows saved choices. Choose **Open** beside a line to reach the original setting,
including choices under **Advanced**. Edits appear in the overview after you save.

| Overview | Where to look | What it explains |
|---|---|---|
| Various Artists decisions | Albums and releases › Album choice | Select 1–24 songs in Library and choose **Explain selected songs**. Compare the saved release and album artist with the tags, Full Auto’s album checks and the Plex filing rule. This uses saved evidence only. New research and other safety checks can change the outcome. |
| Split albums in Plex | Plex and media servers › Albums and scans | Which splits a sync or batch can merge, when Plex reports a difference, and how a scan or recheck can regroup songs. |
| Playlists and listening history | Duplicates › Ratings, plays and playlists | What happens to playlist files, Plex entries, ratings and plays after a rename or removal. |
| Schedule | Automation | Home's next starts in local time, including JRiver and Kodi history copies and hourly retries. Jobs can start together or during overnight measurements. Background checks show their interval or what starts them when there is no fixed start. |
| Pause and resume | Automation | Which jobs wait for Continue after closing, a restart or lost storage, and how long research waits for a source. |
| Privacy and access | Automation | Who may receive a sample, cover, tag or path and which tools can request changes. Check JRiver and Kodi separately for mapped paths, ratings and plays, and whether Apply can send changes. Opening the summary makes no connection. |

This navigation is desktop-only. MCP, API and CLI clients receive the structured settings document
through `settings.get` and the explicit desktop-only declaration through `system.capabilities`,
instead of attempting to control a Qt widget or keyboard focus remotely.

**Nothing saves until you say so.** Changing a setting never saves it. The save bar at the bottom
of Settings collects the changes:

- It appears when there are unsaved changes or a value needs correction. It lists each change
  from its saved value to the new one, in the words Settings shows ("Theme: Midnight → Follow Windows"). With more
  than three, **Review changes** lists them all; choosing one goes to its setting.
- **Try rules** compares the changes on selected songs before you save.
- **Discard** puts every setting back to its saved value.
- **Save 3 changes** (or `Ctrl+Enter` anywhere in Settings) validates and saves them all and reports
  **Settings saved just now** beside the button. A refused save saves nothing, highlights what it refused
  (the box, with "Invalid: …" for screen readers), opens its group and names it in the save status;
  a value that cannot be saved as it is (a naming template with an unknown field) is named in the
  row and in the save bar before you press Save.
- Leaving Settings with unsaved changes asks first: **Save**, **Discard** or **Keep editing**.
  Closing the window with its close button asks the same.
- Safe Mode saves nothing, and a read-only window (see
  [Working with the automation server](automation-server.md)) cannot save settings.

### Try rules

Select 1 to 24 songs in **Library**, open **Settings** and choose **Try rules** beside the Help hint.
Pick a song in the list to see what your saved rules choose for it. Each result names the rule
behind it.

Change a rule first to compare **Saved** with **Draft**. The save bar has the same button then.
You can cancel at any time. Your draft stays open.

- The album uses the same choices as identification for the saved recording. An earlier
  single cannot take an album’s place. If no release qualifies, the album shows **Unknown**.
  With no matching lookup it shows the saved album tag. Your spelling choices take priority over the
  preferred artist spellings list. Each file name uses that column’s tags, pattern and length
  limits. BeatNeat needs a saved library folder to check how much room the name has.
- The cover check compares the embedded picture with the minimum size in Albums. It cannot
  choose a replacement. Songs with the same Plex group number in one column share a folder,
  album and album artist under those rules. Plex itself is never contacted.
- To compare duplicate rankings, select just the copies of one recording. **Copies to keep**
  shows each winner and the deciding factor, including the last tie-break if needed. A stronger
  proof requirement can leave one side **Unknown**. Missing measurements stay missing.

**Unknown** means the saved details do not support a result. BeatNeat does not open the songs,
ask online, save settings or change files. This is a trial of those rules. Full research,
whole-album decisions, file checks, locked fields and Review still govern any later change.

**Rule names.** The rule-conflict detector (`settings.conflicts`) and the automation results name
a curation rule as Settings does: by its name and its setting key.

## Starting profiles

The profile row above the groups shows your starting profile
(`settings_starting_profile`) and how many settings differ from it ("Recommended · 3 changed"). Open the row to change profile, see differences, reset, use saved profiles, export or import.
A profile gives a value to every setting it holds: its own few values below, and today's default
for every other one.

| Profile | Key | What it changes from today's defaults |
|---|---|---|
| **Recommended** | `recommended` | Nothing: it is today's defaults. BeatNeat proposes, you review, and every write asks first. |
| **Careful** | `careful` | Moderately sure matches wait for you (**Moderate evidence**: hold the whole track), replacing a cover asks first, a duplicate needs identical audio before a copy can go, Plex's blank fields are flagged for review, Plex regrouping and the post-scan sweep report instead of repairing, the stale-frames rewrite lists remaining splits for a confirmation, MPEG Layer II audio under an .mp3 name is reported instead of converted, and backups wait 90 days before cleanup offers them. |
| **Hands-off** | `hands_off` | Full Auto Process on, new files fingerprinted after each scan, covers embedded, Plex updated after each Apply, and a tranche's clean pilot goes on by itself. Each Full Auto batch still asks first, and online lookups still need your consent. |
| **Tags only** | `tags_only` | Files keep their current paths (**Advanced mode**: Keep current path), WAV and SHN files are not converted, and MPEG Layer II audio under an .mp3 name is reported instead of converted. |

- Open **Pinned settings** in the profile menu. Search for a setting, select it and choose
  **Pin**. Clear the search to see your pins. **Open setting** takes you to its editor, even
  under Advanced. **Unpin** removes the shortcut. Pins stay on this computer.
- Choose **See the changed settings** to list settings whose current values differ from the selected
  starting or saved profile. Search to narrow the list. **Saved** shows the value on disk,
  **Profile** shows the comparison value, and **Unsaved** shows any pending edit. Select a
  row and choose **Reset** to put that profile value in the draft. Save or discard as usual.

### Try just the safety settings

Open **Backups and recovery > Writes > Enforced safety policies**. Under **Safety settings
only**, choose a starting profile. The preview shows each change from the values currently
in the form. **Use these safety settings** puts those changes in the save bar. You can edit
them before you save. **Discard** returns all unsaved settings to their saved values.

All four choices suggest full file backups, at least 30 days before cleanup, a rehearsal of tag
writes, confirmation for routine Apply and for continuing Full Auto, and a pause if a planned
batch fails. **Careful** also asks before replacing a cover and suggests at least 90 days.
**Tags only** keeps current paths. **Hands-off** and **Recommended** have the same safety
suggestions. This preview never grants permission to automate work, turns off an existing
question, shortens retention or switches your main profile.

### Change the whole profile

- **Changed from profile.** Each setting whose value differs from the profile's is marked
  **Changed from profile** on a line of its own under its name; its **Reset** puts the profile's
  value back (in a narrow column Reset goes under the mark, never over the name), and the
  menu's **Reset N to the profile** does so for all of them. A reset is an unsaved change like any
  other: the save bar lists it, Save keeps it and Discard undoes it.
- **Changing the profile.** Choosing another profile in the menu sets that profile's values for
  every setting it holds as unsaved changes; the save bar lists each one before you save, and
  Discard puts everything back.
- **What a profile never holds.** Machine paths, keyring references and the speech add-on's
  machine settings (the machine-local settings below), **Network privacy**, the Assistant's own
  choices (**Assistant**, **Assistant provider**, **Claude model** and **Assistant privacy**: your
  consent, like Network privacy), the window's own
  preferences (theme, text size, row height, motion, duration display, notifications, diagnostics
  and update checks) and **Always show advanced**. A profile never changes them and never counts
  them as changed.
- `settings.presets` lists the profiles, their values and the saved settings that differ from the
  chosen one on every interface (MCP `settings_presets`, `GET /v1/settings/presets`,
  `beatneat automation call settings.presets`); choosing a profile there is a `settings.update`
  with `settings_starting_profile` and, to take its values, those values.

### Saved profiles

Use **Saved profiles** to save the current portable values under a name. Choose **Compare** to
list differences from a named profile. Paths, credentials and other machine-local preferences
compare with their defaults.

Choose **Load to draft** to see the changes in the Settings save bar. Save applies the values and
uses the profile as the baseline for future comparisons. Discard returns to the previously saved
values and baseline. The four starting profiles remain available on the card.

Neither a saved profile nor a portable import can turn on [Last.fm covers](providers-and-accounts.md#lastfm-covers).
If a profile requests that change, BeatNeat tells you it left the covers off and keeps the
other changes. **Compare** still shows the saved preference. A profile can leave Last.fm
covers on or turn them off.

## Apple cover storefront

In **Covers > Sources**, enter a two-letter country such as **JP** in **Apple cover storefront**.
Apple searches that store for candidate covers and exact collection covers. Leave it blank for
the usual search. Deezer keeps its usual search.

## Full-size originals for capped covers

In **Covers > Embedding**, **Keep the original when downsizing a cover** can create or reuse
`Folder.jpg`, `Folder.jpeg` or `Folder.png` when a manual cover write scales down the embedded
image. Scan all tracks first to verify the folder contains one album.

**Back cover file** and **Disc image files** offer additional images for a verified Cover Art
Archive release. The preview gives the exact `back` and `disc` file names. In a folder with
several discs, images with proven disc numbers get names such as `disc1.jpg` or `disc2.png`.
These options are off by default.

## Settings profiles

Open the profile menu above the Settings groups. The same actions appear as **Export…** and
**Import…** under **Updates and diagnostics > Diagnostics and maintenance > Settings file**.

- **Export portable profile…** writes a versioned UTF-8 JSON profile atomically. The version lets
  a later BeatNeat import it. The conversion worker count (`conversion_workers`) and the
  [other media server connections](media-servers.md), with any certificate you trusted for one,
  stay on the current computer.
  The field write policies for BPM and initial key travel with the profile.
- **Import profile…** validates the document and loads its preferences into the Settings save bar.
  Review the changes by their Settings names, then choose **Save** to apply them or **Discard** to
  return to the saved values. Import accepts profiles from earlier versions and is disabled in
  Safe Mode. If the file needs a newer version, your settings stay as they are. Update BeatNeat
  and open the file again.

> [!NOTE]
> Profiles never contain a credential value. They exclude, and keep on import, the machine-local
> settings: the ones that name this computer's folders, programs, credentials and Plex server, or
> time its automation server. The duplicate audio analysis worker count stays on this computer too,
> including when you import a profile that carries an older worker count.

<details>
<summary>The machine-local settings a profile neither exports nor imports</summary>

**Inbox folders** stay on this computer. A profile can carry shared limits and waiting times.
It cannot add a folder or give permission to change songs.

| Setting | Key |
|---|---|
| [Trust tags by folder](scanning-and-the-library.md#trust-tags-by-folder) | `trusted_tag_folders` |
| Inbox folders | `intake_folders` |
| Add new songs to | `intake_playlist` |
| In these programs | `intake_playlist_programs` |
| Folder for the playlist file | `intake_playlist_folder` |
| When moving a song could break a cue sheet | `full_auto_cue_sheets` |
| Recipe on new songs | `sound_new_songs` |
| Recipe for new songs | `sound_new_songs_recipe` |
| Folder for copies of new songs | `sound_new_songs_folder` |
| Jellyfin connection | `media_server_jellyfin` |
| Emby connection | `media_server_emby` |
| Navidrome connection | `media_server_navidrome` |
| Lidarr connection | `media_server_lidarr` |
| JRiver Media Center connection | `media_server_jriver` |
| Kodi devices | `media_server_kodi` |
| Trusted certificate | `media_server_trusted_certificates` |
| AcoustID application API key | `acoustid_credential_ref` |
| AudD prepaid recognition | `commercial_recognition` |
| AudD invoice price per lookup | `commercial_recognition_invoice_microunits` |
| Spending limit for paid recognition | `commercial_recognition_spending_limit_microunits` |
| Cover reading Ollama model | `ai_cover_reading_ollama_model` |
| Cover reading model | `ai_cover_reading_model` |
| Custom endpoint: input price | `ai_evidence_custom_input_price_usd` |
| Custom endpoint: output price | `ai_evidence_custom_output_price_usd` |
| Custom endpoint: free on this computer | `ai_evidence_custom_free` |
| LM Studio address | `ai_evidence_lm_studio_url` |
| Ollama address | `ai_evidence_ollama_url` |
| AI report model | `ai_research_report_model` |
| AI report Ollama model | `ai_research_report_ollama_model` |
| Assistant endpoint | `assistant_endpoint_url` |
| Assistant model | `assistant_model` |
| Assistant full folder paths | `assistant_send_full_folder_paths` |
| Playback token location | `automation_playback_token_file` |
| Token file location | `automation_token_file` |
| Recovery folder | `backup_directory` |
| Second recovery folder | `secondary_recovery_directory` |
| Days to keep saved installer downloads | `installer_download_retention_days` |
| Review in a browser | `browser_review_mode` |
| Review in a browser port | `browser_review_port` |
| Browser session length | `browser_review_session_hours` |
| Browser idle limit | `browser_review_idle_minutes` |
| Control jobs from browser Review | `browser_review_job_controls` |
| Single-key shortcuts in browser Review | `browser_review_single_key_shortcuts` |
| Show cover thumbnails (browser Review) | `browser_review_cover_thumbnails` |
| Show full paths (browser Review) | `browser_review_full_paths` |
| Apply files from browser Review | `browser_review_apply_enabled` |
| Browser Apply verification | `browser_review_apply_verification` |
| Browser Apply preview length | `browser_review_apply_preview_minutes` |
| Browser Apply verification length | `browser_review_apply_verified_minutes` |
| Last.fm genre evidence | `genre_lastfm_tags` |
| Plugins allowed | `plugins_allowed` |
| Plugin folder | `plugin_folder` |
| Plugin developer mode | `plugins_developer_mode` |
| Automation may install plugins | `plugin_automation_installs` |
| Time per plugin batch | `plugin_batch_time_limit_seconds` |
| Memory per plugin | `plugin_memory_limit_mb` |
| Processor share per plugin | `plugin_cpu_limit_percent` |
| Where removed local files go | `local_removal_destination` |
| Allow artist images without a stated licence | `artwork_allow_artist_images_without_licence` |
| Approval pace | `home_show_approval_pace` |
| Minimum individual decisions | `review_pace_min_decisions` (Advanced, 50 by default) |
| Minimum bulk actions | `review_pace_min_bulk_actions` (Advanced, 10 by default) |
| Approval pace break | `review_pace_break_seconds` (Advanced, 120 seconds by default) |
| Approval pace history | `review_pace_window_days` (Advanced, 30 days by default) |
| Show compact comparison from | `duplicate_copies_compact_threshold` |
| The K key in Review | `review_k_key` |
| Review opens on | `review_start_state` |
| Interrupted runs on Home | `home_interrupted_run_days` |
| Sounds | `notification_sounds` |
| Brave Image Search | `brave_search_credential_ref` |
| Cache volume: danger below | `cache_space_danger_percent` |
| Cache volume: warn below | `cache_space_warning_percent` |
| Default location | `default_library_location` |
| Take-over idle time | `desktop_takeover_idle_seconds` |
| Take-over exit wait | `desktop_takeover_wait_minutes` |
| Discogs catalog | `discogs_credential_ref` |
| Duplicate copies: keep first under | `duplicate_copies_location_priority` |
| Audio analysis: files at once | `duplicate_copies_analysis_workers` |
| Fanart.tv | `fanarttv_credential_ref` |
| ffmpeg executable | `ffmpeg_executable` |
| Mood Review | `mood_review_low_confidence` |
| Track details pane | `library_track_details_open` |
| Track cover thumbnails | `library_track_cover_thumbnails` |
| CLAP model folder override | `mood_model_directory` |
| fpcalc executable | `fingerprint_executable` |
| GitHub token | `github_credential_ref` |
| Last.fm | `lastfm_credential_ref` |
| MusicBrainz mirror | `musicbrainz_mirror_url` |
| MusicBrainz mirror requests per second | `musicbrainz_mirror_requests_per_second` |
| Plex token | `plex_credential_ref` |
| Plex integration | `plex_enabled` |
| Music library (Plex) | `plex_library_key` |
| Let a recipe refresh a playlist you made in Plex | `plex_playlist_refresh_existing` |
| Plex server root | `plex_server_root` |
| Server URL (Plex) | `plex_server_url` |
| Windows music root | `plex_windows_root` |
| Plex database folder | `plex_database_folder` |
| Whose Plex plays | `genres_over_time_plays_account` |
| Recovery usage check | `recovery_usage_check` |
| Recovery usage headroom | `recovery_usage_headroom_percent` |
| Recovery usage refresh | `recovery_usage_refresh_minutes` |
| SQLite library | `sqlite_library` |
| Speech recognition of untitled clips | `content_speech_recognition` |
| Speech recognition model | `content_speech_model` |
| Speech model download | `content_speech_model_download` |
| Speech recognition CPU threads | `content_speech_cpu_threads` |
| Speech recognition device | `content_speech_device` |
| Speech recognition precision | `content_speech_compute_type` |
| TheAudioDB | `theaudiodb_credential_ref` |

</details>

## What each group holds

Each table lists a group's sections in order: the essential settings shown first, how many
settings each section folds under Advanced, and where the guide explains them. The
[settings reference](../business-logic.md#settings-reference) lists every setting of every group.

### Library and scanning

Open **Chart settings** from Analytics to change chart clicks, Genres over time or whose Plex
plays to count. In **Folders and scanning > Advanced**, list folders such as Music under
**Library container folders**. The Plex album check and live show research both ignore these
names when looking for artists. Posters and Research link to the same list.

Use [Trust tags by folder](scanning-and-the-library.md#trust-tags-by-folder) under **Your music
folders** to keep local tags and covers. In **Work at once**, choose **Compare workloads** to
preview five limits together. You can change individual values before saving.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Folders and scanning | **Default location**, **Default recursion**, **Trust tags by folder**, **Track details pane** | 11 | [Scanning and the library](scanning-and-the-library.md), [The Library's statistics history](scanning-and-the-library.md#the-librarys-statistics-history) |
| Analytics | — | 8 | [Using the desktop app](the-desktop-app.md) |
| Disk space and cache | **Cache retention** | 2 | [Working with a large library](the-desktop-app.md#working-with-a-large-library) |

### Inbox

Open **Settings > Inbox** to add a folder or change when BeatNeat checks it. Each folder
starts in **Prepare only**. A daily check uses local time. After sleep or a missed check,
BeatNeat checks once when it can run again. [Review the steps you can allow](review-and-apply.md#inbox-folders).

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Inbox folders | **Your Inbox folders**, **How often to look** | 9 | [Inbox settings](../business-logic/settings/inbox.md) |

### Identification and research

How songs are recognised and which online services can help.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Online sources | **Network privacy**, **AcoustID**, **AcoustID application API key**, **MusicBrainz**, **Wikidata release evidence**, **Discogs catalog**, **Ask Deezer** | 1 | [Providers and accounts](providers-and-accounts.md), [providers.md](../providers.md) |
| Fingerprints | **fpcalc executable**, **Automatic fingerprinting** | 9 | [Fingerprinting](fingerprinting.md) |
| Research | — | 29 | [Providers and accounts](providers-and-accounts.md) |
| Recording identity | — | 18 | [When the file name, tags and fingerprint disagree](#when-the-file-name-tags-and-fingerprint-disagree) |
| Review | **Album mode in Review** | 6 | [Review an album](review-and-apply.md#review-an-album) |
| Request rates and outages | — | 9 | [providers.md](../providers.md) |
| MusicBrainz mirror | — | 8 | [providers.md](../providers.md) |
| Non-music content | — | 16 | [Non-music content](#non-music-content) |

### Albums and releases

Which release becomes each song's album.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Album choice | **Original-album policy**, **Album title source**, **Track numbers on album change** | 17 | [How the curation rules work](#how-the-curation-rules-work) |
| Singles, edits and versions | **Single later on an album** | 19 | [Singles, EPs and the artist's albums](#singles-eps-and-the-artists-albums), [Versions](#versions-edits-long-versions-remixes-and-re-recordings) |
| Soundtracks | **Soundtrack or compilation original** | 25 | [Soundtracks, scores and cast albums](#soundtracks-scores-and-cast-albums) |
| Compilations and collections | **Album that collects hits**, **Compilation albums** | 16 | [Hits collections and compilations](#hits-collections-and-compilations) |
| Editions and dates | **Release date sources** | 19 | [Editions, reissues and album titles](#editions-reissues-and-album-titles), [Release dates](#release-dates) |
| Discogs proof | — | 9 | [Accuracy evidence: Discogs release proof](#accuracy-evidence-discogs-release-proof) |
| Approved copies and twins | — | 14 | [Approved copies in your library](#approved-copies-in-your-library) |
| Full Auto album writes | — | 4 | [Full Auto and batch processing](full-auto.md) |
| Rule conflicts | — | 2 | [Compilation frames and rule conflicts](#compilation-frames-and-rule-conflicts) |

### Tags and names

What can change in tags, file and folder names, credits and genres.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Field write policies | **Field policy: Title**, **Field policy: Artist**, **Field policy: Album**, **Field policy: Date**, **Field policy: Genre** | 7 | [Review and apply](review-and-apply.md) |
| Tag editor | **Tag editor** | 2 | [Edit tags](scanning-and-the-library.md#edit-tags) |
| File and folder names | **Advanced mode**, **Copy shared album images**, **Move an album's other files**, **Path template**, **Single-disc numbering**, **Update playlist files when BeatNeat moves or removes files** | 6 | [Renaming files and the naming patterns](review-and-apply.md#renaming-files-and-the-naming-patterns) |
| Artist names | **Artist name spelling**, **Approved credit spelling** | 11 | [Spellings, titles and reviewer values](#spellings-titles-and-reviewer-values) |
| Featured artists and album artists | **Featured-artist credit**, **Featured-artist format**, **Featured artist as album artist** | 5 | [Album artists](#album-artists) |
| Joint and band credits | — | 5 | [Duets, bands and credited names](#duets-bands-and-credited-names) |
| Composers and classical | — | 8 | [Composers and classical recordings](#composers-and-classical-recordings) |
| Values you enter | — | 4 | [Spellings, titles and reviewer values](#spellings-titles-and-reviewer-values) |
| Genres | — | 15 | [Genres](tools.md#genres) |

### Covers and art

Where covers come from and when they can be written into a file.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Writing covers | **Embedding**, **Replacement prompt**, **Tracks for a cover**, **Who chooses the cover**, **Maximum dimension (px)**, **Full-size original**, **Identical covers**, **Larger covers** | 7 | [Embedding artwork](review-and-apply.md#embedding-artwork) |
| Cover checks | — | 3 | [Read cover facts](tools.md#read-cover-facts) |
| Cover sources | **Exact album source**, **Apple cover storefront**, **Local source**, **Plex source**, **Fanart.tv**, **Allow artist images without a stated licence**, **TheAudioDB**, **Last.fm**, **Brave Image Search** | 4 | [Finding cover artwork](identification-and-research.md#finding-cover-artwork) |
| Discogs singles | — | 12 | [Covers for singles and pre-LP releases](identification-and-research.md#covers-for-singles-and-pre-lp-releases) |
| Cover editions | — | 2 | [How the artwork search ranks covers](identification-and-research.md#how-the-artwork-search-ranks-covers) |
| Covers chosen in Review | — | 14 | [Reviewed covers in Full Auto](full-auto.md#reviewed-covers-in-full-auto) |
| Representative covers | — | 8 | [A cover for a release that has none](identification-and-research.md#a-cover-for-a-release-that-has-none) |
| Albums view | **Albums view: small cover** | 4 | [Albums: covers at a glance](scanning-and-the-library.md#albums-covers-at-a-glance) |

### Duplicates

How copies are compared, which copy is kept and what moves to it.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Comparing and ranking copies | **Automatic comparison**, **Step through decisions**, **Keep pairs apart**, **Groups in a removal pilot**, **Show compact comparison from**, **Duplicate copies: required proof**, **Duplicate copies: formats**, **Duplicate copies: albums**, **Duplicate copies: retain full albums**, **Duplicate copies: keep first under**, **Reviewing past removals** | 17 | [Duplicates](duplicates.md) |
| Audio quality | — | 23 | [Duplicates](duplicates.md) |
| Ratings, plays and playlists | **Duplicate copies: user data** | 11 | [Duplicates](duplicates.md) |

### Audio and formats

Pick a rule beside **Settings for this tool** to open it in Settings.
**Change default** shows the saved choice. **This run** shows what you picked on the tool
page when you can change it there. For example, a check for one particular repair can use
just that check even if you usually use all four. In Media servers, choose the server first.

Return to the tool to check the results again. BeatNeat can repeat a local check with the same
selection. If the selection changed, a check was paused or another request needs your approval,
check the songs again yourself. Review a fresh preview before applying changes.

Under **Tags and names > Artist names**, read the saved choices and recent decisions
beside the spelling rules. **Open Artist names** takes you to the tool. There, preview removing
a choice to see which preferred spelling would take over, or whether a new check is needed.
Confirming removes only the saved choice. Updating tags takes a separate preview and confirmation.

In Sound, open the step for saving in another format. **Preset** offers built-in conversions,
personal recipes and **My own recipe**. New conversion recipes remember the format, quality,
sample rate and folder layout. Choose the songs, output folder and whether to replace originals
for each run. Review the summary before checking. **Playback reference** sets the loudness tags of
a converted copy. **Audio leveling** uses **Audio target** instead, whichever method you choose.

**Repair files** starts with all four checks. Choose the checks under **Damaged and
unsupported files**. A shortcut for one problem still checks only that problem.
**Listening preview** under **Song starts and ends** sets how much you hear at either
cut (5, 10 or 20 seconds). It leaves the cut and the retained silence unchanged.

Choose external music folders and the comparison depth under **Backups and recovery >
Compare music backups**. The separate **Restores** rule can include the rest of an album.
Review the count and the full list of paths, including playlists and kept tracks.

Under **Identification and research > Research**, you can opt into Deep research for tracks
left unresolved by a normal run. Under **Covers and art > Writing covers > Folder images**,
choose one folder, subfolders (the default), or the Library setting.

Conversion, the Sound workshop, playback loudness, song starts and ends, and damaged or
unsupported files.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Formats and conversion | **Lossless conversion**, **Converted originals**, **ffmpeg executable** | 13 | [Scanning and the library](scanning-and-the-library.md) |
| Analysis | **Mood Review**, **Numeric mood ranges include low-confidence scores**, **CLAP model folder override**, **Measure mood, tempo and key overnight**, **Overnight: starts at**, **Overnight: ends at**, **Overnight: tempo and key**, **Overnight: mood** | — | [Mood, tempo and key overnight](tools.md#mood-tempo-and-key-overnight) |
| Sound workshop | **FLAC from lossy songs** | 3 | [Below](#sound-workshop-settings) |
| Playback loudness | **Allow loudness tag writes**, **Album gain and peak**, **Existing loudness tags**, **Leveling method**, **Leveling mode**, **Leveling target loudness**, **Skip tracks with loudness tags** | 5 | [Playback loudness tags](scanning-and-the-library.md#playback-loudness-tags), [Audio leveling](tools.md#audio-leveling) |
| Song starts and ends | **Shortest silence to report**, **Silence kept at a cut** | 1 | [Trim song starts and ends](tools.md#trim-song-starts-and-ends) |
| Damaged and unsupported files | — | 18 | [Scanning and the library](scanning-and-the-library.md), [Activity, Undo and recovery](activity-undo-and-recovery.md) |

**Playback loudness** controls opt-in [ReplayGain writes](scanning-and-the-library.md#playback-loudness-tags)
and the defaults for [Audio leveling](tools.md#audio-leveling). Leveling starts with **Tags only**,
**Track**, **-18 LUFS** and **Skip tracks with loudness tags**. Lossy re-encoding starts off.
**Leveling Both with audio gain** chooses whether a physical method can apply album gain and
then measure and write playback tags. **AAC files with lossless gain** chooses, in every leveling
mode, whether the lossless method gives AAC-LC files lossless gain (the default) or playback tags
only.

**Song starts and ends** holds what [Trim song starts and ends](tools.md#trim-song-starts-and-ends)
looks for:

- **Shortest silence to report** is how long a silence must be to be listed.
- **Silence kept at a cut** is the short pause a trimmed song keeps.
- **Loudest background noise** decides how quiet a stretch must be to count as silence.

A change takes effect the next time you look for songs to trim. No file is read again for it.

#### Sound workshop settings

- **FLAC from lossy songs** is the bit depth of a lossless file made from an MP3 or another lossy
  song: 16 bit, or 24 bit for files you will edit. Neither sounds better than the lossy song.
- **Recipe on new songs** runs a saved recipe on songs that are new in your Library: **No**,
  **Only copies in another folder** or **Also in the Library**.
- **Recipe for new songs** and **Folder for copies of new songs** say which recipe and where to.
  Until they are chosen, nothing runs.

**Copies made by the Sound workshop**, under **Duplicates**, says whether these copies count as
duplicates of their songs. By default they are shown and left alone.

### Plex and media servers

Connections to Plex and other media servers, and what a sync changes there.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Connection | **Plex integration**, **Server URL**, **Plex token**, **Music library**, **Windows music root**, **Plex server root** | — | [Plex](plex.md) |
| Sync | **Plex music sidecars**, **Update mode**, **Reconciliation**, **When media is blank**, **Playlists**, **Ratings and plays**, **Allow removing repeats from Plex playlists**, **Which occurrence to keep** | 10 | [Plex](plex.md) |
| Other media servers | **Jellyfin**, **Emby**, **Navidrome**, **Lidarr** | — | [Other media servers](media-servers.md) |
| Plex check | — | 18 | [Plex](plex.md) |
| Albums and scans | — | 13 | [Plex](plex.md) |
| Artists and agent matches | — | 16 | [Plex](plex.md) |
| Posters | — | 5 | [Plex](plex.md) |
| Health and database backups | — | 7 | [Plex](plex.md) |
| Waits and retries | — | 5 | [Plex](plex.md) |

### AI providers

Providers, models, privacy and budgets for the Assistant and AI evidence.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Assistant | **Assistant**, **Assistant provider**, **Assistant privacy** | 4 | [The Assistant](the-assistant.md) |
| AI evidence | **Combined monthly limit**, **AI report provider**, **Cover reading provider**, **AI report sends**, **AI report budget per month**, **Cover reading budget per month** | 18 | [AI evidence for hard tracks](identification-and-research.md#ai-evidence-for-hard-tracks) |

### Automation

In **Batches and runs**, choose **Preview a batch**. Enter a track count to compare BPM and
key, Conversion, Audio leveling, Mood, fingerprints and Full decode. The table shows how many
files each tool can read at once, the first group and the remainder. Time estimates use the
pace of the last completed run with a recorded count and time. **Not measured yet** means
there is no usable timing. File length, skipped tracks and competing work can change the pace.

For more than 1,000 tracks, **Preview the first 50** sets the starting choice for this example
and for BPM and key. In Conversion, Audio leveling and Mood you can choose a smaller group
before Apply. Each group needs its own confirmation. The example leaves Fingerprints and
Full decode on the full scope you chose. It never starts a job or saves settings.
The automation pilot under **Advanced** writes and checks the first files of a planned job.
**Overnight measurements** opens the schedule in **Audio and formats > Analysis**.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Full Auto | **Full Auto Process**, **Full Auto confirmation**, **Full Auto album move Undo**, **Previously reviewed tags**, **Moderate evidence**, **Kept album after an identity-only write** | 8 | [Full Auto and batch processing](full-auto.md), [Review and apply](review-and-apply.md) |
| Batches and runs | **Preview the first 50** | 24 | [Large writes in planned batches](full-auto.md#large-writes-in-planned-batches) |
| Automation access | — | 8 | [Working with the automation server](automation-server.md) |

### Backups and recovery

Backups, Undo, recovery space and the checks around every write.

Under **Writes > Enforced safety policies**, **Saved choices** shows the saved rules
for covers, reviewer decisions, moderate evidence and Plex. Each button opens the original
setting. **Advanced** includes cover size, decisions that no longer fit and the
research confidence threshold. To change the replacement prompt, open **Advanced write
settings** and choose **Replacement prompt**. An inactive value stays saved until you enable the
feature that uses it. Save or discard edits in Settings as usual.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Backups and Undo | **Backup strategy**, **Recovery folder**, **Where removed local files go**, **Retention (days)** | 2 | [Activity, Undo and recovery](activity-undo-and-recovery.md) |
| Recovery space | **Recovery capacity limit**, **Maximum recovery files**, **Maximum recovery space**, **Low disk warning**, **When recovery space runs out** | 6 | [Full Auto](full-auto.md#what-full-auto-needs), [Activity, Undo and recovery](activity-undo-and-recovery.md) |
| Writes | **When to ask before writing**, **Apply confirmation**, **When an approved file is damaged** | 11 | [Review and apply](review-and-apply.md) |
| Restores | — | 3 | [Activity, Undo and recovery](activity-undo-and-recovery.md) |
| Database size | — | 1 | [Database size and Make the database smaller](activity-undo-and-recovery.md#database-size-and-make-the-database-smaller) |

**Tags from names** controls `tag_names_allow_overwrite` in the Writes section. It is off by
default, so [name patterns](scanning-and-the-library.md#tags-from-names) fill empty tags.

### Appearance

How the window looks, what shows on Home and which notifications appear.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Appearance | **Theme**, **Startup screen**, **Library check-up**, **Scheduled deep check-up**, **Main menu**, **Show Duplicates in the menu**, **Text size**, **Row height**, **Documentation width**, **Accessibility**, **Duration display** | — | [Theme, text size, row height and motion](the-desktop-app.md#theme-text-size-row-height-and-motion) |
| Home | **Home sections**, **Approval pace** | 6 | [Home](the-desktop-app.md#home) |
| Notifications | **Windows notifications**, **Sounds** | — | [Windows notifications](the-desktop-app.md#windows-notifications) |

### Updates and diagnostics

New versions, the SQLite engine and the responsiveness monitor.

| Section | Essential settings | Under Advanced | Explained in |
|---|---|---:|---|
| Updates | **Update checks** | 5 | [Update checks](diagnostics-and-maintenance.md#update-checks), [The bundled SQLite library](diagnostics-and-maintenance.md#the-bundled-sqlite-library) |
| Diagnostics and maintenance | — | 3 | [Diagnostics and maintenance](diagnostics-and-maintenance.md), [Settings profiles](#settings-profiles) |

Use **Add or remove add-ons** in Diagnostics and maintenance to choose packages for tempo and
key, speech recognition, and mood. If setup finds a saved Mood model download, it shows saved
and remaining bytes. **Discard saved download** shows how many staged bytes it clears.
In the terminal, `beatneat-setup modify --discard-saved-download` opens that review directly.
**Updates > Advanced > Days to keep saved installer downloads** defaults to 30 days on this
computer. The packaged Windows app opens the
[guided installer instructions](../user-guide.md#install-with-the-guided-installer).

## The curation rules

**Albums and releases** and **Tags and names** hold the file-name patterns, the album and credit policies,
and the curation rules.

- **File names.** The path mode, the naming pattern or custom template, **Single-disc numbering**
  and the file-name limits: see [Renaming files and the naming
  patterns](review-and-apply.md#renaming-files-and-the-naming-patterns).
- **Original-album policy** (`original_album_policy`, *Original artist album*): the earliest artist
  album, or the earliest dated album-like edition; a typed single never leads (Deep Research
  proposes the original single only when no album qualifies).
- **Featured-artist credit** (`featured_artist_policy`) controls the proposed Artist field:
  - **Primary artist only (remove featured artist)** is the default and converts provider credits
    such as `Primary featuring Guest` to `Primary`. With it, Full Auto treats dropping a featured
    guest as this setting's decision rather than a re-credit, so it writes the primary artist
    instead of keeping the current credit.
  - **Include and standardize featured artist** keeps the guest; choose `feat.` (the recommended
    default), `featuring` or `ft.` under **Featured-artist format** (`featured_artist_join_style`).
    Provider variants are normalized to that exact spelling.
  - The current setting also reprojects proposals already in Review, so saving **Primary artist
    only** immediately removes a stored `feat.`, `featuring` or `ft.` guest from the proposed
    Artist; no repeat identification or research is needed. Single, bulk, automated, MCP, API and
    CLI approvals all freeze that same displayed value, and the unmodified provider credit stays in
    the evidence whichever policy is selected.
  - A checked **Keep current** Artist field still keeps the file's existing Artist tag, except that
    filename-safe look-alike punctuation (such as a one-dot leader standing for `.` in "Jr.") is
    written with the real character when the file is written for another change.

### How the curation rules work

The rules decide how research chooses a song's album, album
artist, date and title in the cases where the evidence alone does not settle it:

- Each default is the recommended choice. Each row's info button (or Shift+F1) explains the rule,
  every choice and a real example, and [album-choice-rules.md](../album-choice-rules.md) explains every
  rule in depth.
- A choice that says *for Review* proposes its result but leaves the track for Review; Full Auto
  writes it only where the row says so.
- Changing a rule makes the next processing pass research again the tracks whose research is not
  settled under the new value (see [Research again after a rule
  change](identification-and-research.md#research-again-after-a-rule-change)). Your own approvals are always written as you made
  them.

The tables below group the rules by what they decide. Where a rule has alternatives, the last
column names them after "or".

### Singles, EPs and the artist's albums

Which release a song belongs to when it came out on a single, an EP, a debut or a demo before (or
instead of) a regular album.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Single later on an album** | `album_choice_single_later_album` | The artist's later album | A single later collected on the artist's album takes that album. |
| **Much later album** | `album_choice_much_later_album_years` | 5 years | A later album more than this many years after the single needs a catalog's proof before Full Auto writes it. |
| **Album years after the single** | `album_choice_single_much_later_album` | Keep the single | The act's album that carries the single's own recording more than **Much later album** years after it keeps the single (Bobby Helms "Jingle Bell Rock": the 1957 single, not the 1970 album); or the song takes that album, for Review. |
| **Album before the single** | `album_choice_album_before_single` | The album | The album (James Brown's "Night Train" LP of 1961); or the single; or both for Review. |
| **EP after a single** | `album_choice_ep_later_album` | Counts as the album | The act's EP after a single counts as the single's later album (for Review); or only full albums do. |
| **Single named like an album** | `album_choice_single_title_clash` | "&lt;title&gt; (single)" | A single written as the album and titled like one of the act's albums is tagged "&lt;title&gt; (single)", so Plex does not merge the two. |
| **Single-only song, automatic until** | `full_auto_single_only_automatic_last_year` | 1966 | Full Auto writes a single as the album (no album carries the song) only for singles up to this year; later ones wait in Review. |
| **Debut LP of collected singles** | `album_choice_debut_singles_collection` | The act's album | An act's debut LP that collects its singles is its album (Kitty Wells' Country Hit Parade), for Review; or the single. |
| **Debut LP titled as a best-of** | `album_choice_debut_best_of_album` | The act's album | An act's first LP issued as "The Best of ..." (MusicBrainz types it a compilation) is its album when its songs are new (The Best of the Sir Douglas Quintet, 1965), for Review; or it stays a compilation. |
| **Act's own demo album** | `album_choice_demo_album` | Its album unless a later album replaces it | An act's demo album counts as its album unless a later regular album of the act carries the same songs; or always; or never. |
| **Independent debut replaced later** | `album_choice_independent_debut` | The independent debut | An independent debut is the original album over the major-label album that replaced it with the same recordings (Vanilla Ice: Hooked); or the major-label album. |
| **Album of the act's earlier themes** | `album_choice_themes_collection` | The act's album | A themed album collecting the act's earlier themes is the act's album, so the single goes to it (Frankie Laine "Rawhide": Hell Bent for Leather, 1961); or a compilation. |
| **EP or budget LP of earlier releases** | `album_choice_repackage_release` | A compilation, not the album | Such an EP or LP (Mercury's Wing, RCA Camden ...) is a compilation and never the song's album; an EP with new recordings still counts. Or it counts as an album. |
| **Promotional releases** | `album_choice_promo_release` | Never the first release | A promotional pressing never counts as the song's first release; or a Discogs promo counts like any release. |

</details>

### Hits collections and compilations

When a hits collection, a label compilation or a Various Artists set counts as a song's album, and
who its album artist is.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **New song on a hits collection** | `album_choice_hits_collection_debut` | The hits collection | A brand-new song first released on the artist's hits collection takes it (for Review). |
| **Album that collects hits** | `album_choice_hits_collection_album` | Not the song's album | An album that only collects earlier recordings is not the song's album. |
| **Single before a hits collection** | `album_choice_single_before_hits_collection` | The single | A new song released as a single shortly before the act's hits collection, and never on a regular album, takes the single. |
| **Single and hits collection, unorderable** | `album_choice_unordered_single_hits_collection` | The single | When the dates cannot order a single and a hits collection (both "1980"), the single (Kenny Rogers "Lady"); or the hits collection; or both for Review. |
| **New recording on a collection** | `album_choice_collection_new_recording` | That collection | A new recording the fingerprint names, first released on the act's hits, re-recordings or box-set collection, takes that collection (for Review); or the next regular album; or both for Review. |
| **Remix on a hits collection** | `album_choice_collection_remix` | That collection | The collection the remix first came out on; or the original song's album. |
| **Hits collection's bonus disc** | `album_choice_hits_bonus_disc` | That edition and disc | A take released only on a hits collection's bonus disc takes that edition with its disc number (Crowded House live "Don't Dream It's Over": Recurring Dream, UK edition, disc 2); or research's order; or Review. |
| **Compilation credited to an artist** | `album_choice_artist_credited_compilation` | The artist | A label compilation MusicBrainz credits to one artist ("Eminem Presents: The Re-Up") is that artist's album for their own songs, and a duet's primary artist's too; the other artists' songs stay Various Artists. |
| **Label showcase album** | `album_choice_showcase_group_album` | The group's album | A label showcase credited to a group is the group's album ("QB's Finest"); or Various Artists. |
| **Soundtrack or compilation original** | `album_choice_va_original_later_album` | The first artist album | A song first on a soundtrack or multi-artist compilation takes the first artist album that later carried it; or keeps the original. |
| **Single and VA compilation, unorderable** | `album_choice_unordered_single_compilation` | The single | When the dates cannot order a single and a Various Artists compilation, the single ("Santa Baby": "Stickwitu"); or the compilation; or both for Review. |
| **Approved copy on a VA compilation** | `album_choice_va_library_copy_evidence` | Research the artist's original | An approved copy on a Various Artists compilation is no evidence for another copy: research looks for the act's original, and the copy is listed for reopening; or the copy's compilation stands. |
| **Classical excerpt on a VA copy** | `album_choice_classical_va_copy` | Hold until the original is matched | A classical excerpt kept only by an approved copy on a Various Artists set waits until its original recording is matched (the Hallelujah Chorus); or it keeps the copy's set. |
| **Charity ensembles** | `album_choice_charity_ensemble` | Various Artists | USA for Africa, Band Aid and the other charity ensembles keep album artist Various Artists ("We Are the World"); or take the ensemble's name. **Charity ensembles, more names** (`album_choice_charity_ensemble_names`, empty) adds names to the built-in list. |
| **Concept albums** | `album_choice_concept_album` | Various Artists, like a cast album | A concept album credited to its writers (Chess, Jesus Christ Superstar 1970) is kept like a cast album under Various Artists; or under its own credit; or not counted. |

</details>

### Soundtracks, scores and cast albums

Who a soundtrack belongs to, and when a song first released on one takes the soundtrack or the
act's own single or album.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **B-side before a soundtrack** and **Lead single before its soundtrack** | `album_choice_b_side_before_soundtrack`, `album_choice_lead_single_before_soundtrack` | The artist's single | A song the artist first released on a single before a soundtrack, never on an album, takes that single (Weezer "Susanne"; Taylor Swift "Crazier"); when the dates cannot be ordered, the track goes to Review. |
| **Soundtrack credited to the artist** | `album_choice_artist_soundtrack` | The artist's album | Magnolia is Aimee Mann's album. |
| **Soundtrack credited to an artist and Various Artists** | `album_choice_mixed_credit_soundtrack` | The lead artist's album | The Bodyguard is Whitney Houston's album for her songs; the other singers' songs stay Various Artists. |
| **Soundtrack credited to composers** | `album_choice_composer_soundtrack_artist` | Various Artists | Cast albums credited to composers (South Pacific) stay Various Artists. |
| **Soundtrack credited to several names** | `album_choice_several_name_soundtrack_artist` | Various Artists | The Last Emperor stays Various Artists. |
| **Film soundtrack by one composer** | `album_choice_film_composer_soundtrack_artist` | The composer | A film soundtrack credited to one composer or one music-director act takes the composer as album artist (for Review); cast albums and soundtracks credited to several names stay Various Artists, and an uncertain credit goes to Review. |
| **Archival score album** and **Archival score after** | `album_choice_archival_score`, `album_choice_archival_score_years` | Keep the original soundtrack; 10 years | A score album issued decades later (the 2024 Top Gun score) does not replace the original soundtrack. |
| **Single and soundtrack the same day** | `album_choice_same_day_single_soundtrack` | The artist's single | The artist's single counts first (Ice-T "Colors"); or the soundtrack; or both wait for Review. A single or soundtrack dated only to the month or year always waits for Review. |
| **Single and soundtrack the day cannot order** | `album_choice_unordered_single_soundtrack` | The soundtrack | A single and a soundtrack of the same month go to the soundtrack (Michael McDonald "Sweet Freedom": Running Scared); or both wait for Review. |
| **Single in a composer soundtrack's month** | `album_choice_same_month_composer_soundtrack` | The single | A single released the same month as its composer-credited soundtrack takes the single (Blondie "Call Me"); or the soundtrack; or Review. |
| **Soundtrack of a singer and a composer** | `album_choice_split_soundtrack` | Each track's own act | Each track's own act is album artist (The Electric Horseman: Willie Nelson for his songs, Dave Grusin for the score); or Various Artists. |
| **Various Artists soundtrack's lead act** | `album_choice_va_soundtrack_lead_act` | The lead act's album | A soundtrack MusicBrainz credits only to Various Artists is its lead act's album for that act's songs (La Bamba: Los Lobos; Buster: Phil Collins), for Review; or Various Artists for every song. |
| **Album edition after a soundtrack** | `album_choice_va_original_album_edition` | The album edition | The act's album edition that added a song after its soundtrack debut, with that edition's title and date (Good Morning Beautiful: Steve Holy's 2002 "Blue Moon"); or original editions only (the soundtrack stays). |
| **Title song on a composer's soundtrack** | `album_choice_title_song_soundtrack` | Various Artists | A pop act's title song on a film soundtrack credited to the score's composer is the soundtrack's, with album artist Various Artists (Shirley Bassey's "Goldfinger"); or the composer, as **Film soundtrack by one composer** gives. |
| **Single before a soundtrack of edits** | `album_choice_soundtrack_edit_single` | The single | The full version takes the act's single when the soundtrack of the same month carried only edits (Melanie B "Word Up"); or the soundtrack. |
| **Studio-cast album** | `album_choice_studio_cast_album` | Various Artists | A studio-cast recording is credited to Various Artists ("Bali Ha'i"); or its own credit. |
| **Soundtrack edit of a B-side** | `album_choice_edit_b_side_parent` | The B-side single | A soundtrack edit whose full take was first released as a B-side takes that single, for Review (Roxy Music "Lover"); or the soundtrack. |
| **Soundtrack mix close to the album version** | `album_choice_near_match_mix` | The album it is closest to | A soundtrack copy whose fingerprint is close to, but no match of, a Library copy of the act's album version takes the album it is closest to (Guns N' Roses "Knockin' on Heaven's Door": Use Your Illusion II, not Days of Thunder); or its own release; or both for Review. An album only an approved copy names waits for Review. |
| **Closest album version titled a remix** | `album_choice_near_match_remix_title` | The closest album version | A soundtrack mix takes the album version it is closest to even when the album titles it a remix (Fuel "Won't Back Down": Natural Selection); or such albums are passed over. |
| **Soundtrack original and its re-recording** | `album_choice_soundtrack_rerecording` | Each recording its own album | The original stays on the soundtrack and the act's later acoustic or live re-recording takes its own album, told apart by the fingerprint and the length, and held when neither tells (Black Lab "Keep Myself Awake": the Buffy soundtrack; Unplugged, 2011); or the soundtrack for both; or Review. |
| **Score cue on a song soundtrack** | `album_choice_score_cue_soundtrack` | The Various Artists soundtrack | A composer's score cue first on a Various Artists song soundtrack keeps that soundtrack; or the composer's later score album. |
| **BBC recording first on a soundtrack** | `album_choice_bbc_session_soundtrack` | The BBC album within a year, else the soundtrack | An archival BBC session take first on a Various Artists soundtrack takes the act's BBC Sessions album when it came out within a year, else the soundtrack; or always the soundtrack; or the BBC album however late. |
| **Soundtrack song added on a reissue** | `album_choice_reissue_soundtrack_song` | The soundtrack | A soundtrack song the act's album added only on a reissue keeps the soundtrack (Boyz II Men "End of the Road": Boomerang), unless the act's own single came months later; or the reissued album. |
| **Film premiere dates** | `album_date_film_premiere` | Ignore a premiere | A film's premiere dates no soundtrack. |

</details>

### Editions, reissues and album titles

Which edition of an album a song takes, with which title, date and track number.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Bonus-track album** | `album_choice_bonus_track_album` | Does not count | An album that carries the song only as a bonus track of some editions does not count (Aaliyah "Try Again" keeps Romeo Must Die). |
| **Later edition** | `album_choice_late_edition_years` | 1 year | An album whose every edition with the recording came more than this many years after its first release (a later or regional edition) does not carry the song. |
| **Song only on an edition** | `album_choice_edition_only_release` | That edition, with its own date | A song whose only original release is a bonus, deluxe, special or later edition of an album (or of the act's own collection) takes that edition, with its own title and date when it came later than the album (The Lion King "The Morning Report": the 2003 Special Edition); or keeps the album's date as a bonus track. Either way Review confirms it: MusicBrainz may not know a single or B-side that came first, so Full Auto leaves it alone. |
| **Song added on a later main edition** | `album_choice_later_main_edition_date` | The original album's date | The original album's date ("*NSYNC" 1997-05-30 for a song the US edition of 1998 added); or that edition's date. |
| **Song only on a foreign edition** | `album_choice_foreign_edition_album` | That foreign edition | A soundtrack or compilation song whose later artist album carries it only on another country's edition takes that edition (Jet "Hey Kids": the US edition of Shine On); or the Various Artists original. |
| **Ruled edition with another recording** | `album_choice_edition_recording` | The recording's own first release | An edition another rule names (a foreign edition, a special edition's bonus disc) that carries another recording than the file yields to the file recording's own first release (Jet "Hey Kids": the 2003 B-side single, not Shine On's US edition with the 2006 re-recording); or the ruled edition, whatever it carries. |
| **B-side first on a bonus disc** | `album_choice_bonus_disc_b_side` | The special edition | A B-side first sold on a special edition's bonus disc takes that edition, disc and track (Moby "Whispering Wind"); or the B-sides collection. |
| **Albums of two countries** | `album_choice_debut_edition_country` | The act's original country | The act's own country's edition (Herman's Hermits: the UK album); or the earliest date; or both for Review. |
| **Another region's title** | `album_choice_regional_title` | Keep the written title | A file already written under another region's title of the album keeps it; or it is rewritten to the original. |
| **Retitled reissue** | `album_choice_retitled_reissue` | The title it is issued under | The title most of the album's editions are issued under ("Highway Songs"); the original edition's title; or MusicBrainz's group title. |
| **Album title source** | `album_title_source` | The release's own title | A proposal's album title is its release's own title ("Rated R"), not the release group's ("R"); or the release group's. |
| **Album title from the original edition** | `album_title_original_edition` | The printed original edition | Album titles as printed on the decided original edition (Ministry's Greek-letter title is written "Psalm 69"; T'Pau's US edition takes the UK original's "Bridge of Spies"); or the chosen release's title. |
| **Track position of an original** | `album_choice_track_position_edition` | The original edition | The original edition's track number (Ladies' Night 1/6); or the proposed release's. |
| **Editions that number the song differently** | `album_choice_track_position_ambiguous` | No track number | When the editions number the song differently, no track number is written. |
| **Re-recordings against the tag year** | `album_choice_tag_year_original` | The original first | When the file's tag year or a chart folder's year dates the original, the original leads over a later acoustic or re-recorded take or a later reissue of the same album; or research's order. |
| **Re-release with a new mix** | `album_choice_new_mix_rerelease` | Its own date | The mix's own date; or the original single's. |
| **Only a later CD catalogued** | `album_choice_reissue_only_catalog_date` | The original LP's year | The original LP's year ("Christmas With Marty Robbins": 1967); or the catalog's date. |
| **Outtake on a remaster** | `album_choice_remaster_outtake_date` | The original album's date | An outtake first released on an album's remaster takes the album with its original date (Robin Trower "Day of the Eagle (outtake 2)": Bridge of Sighs, 1974); or the remaster's date. |

</details>

### Versions: edits, long versions, remixes and re-recordings

How the version of a recording decides its album: an edit, a longer take, a remix or a
re-recording is not the original.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Edit's album** | `album_choice_edit_album` | The song's original album | A radio or single edit takes its song's original album. |
| **Version identity** and **Same performance within** | `album_choice_version_identity`, `album_choice_version_tolerance_seconds` | The file's own recording; 12 s | The recording your file's fingerprint and length name decides its version, so a live take, a remix, a re-recording or a recording more than 12 seconds longer or shorter does not take the original's album, nor the original theirs (an edit still takes its parent album). |
| **Longer take** | `album_choice_longer_take` | Its own first release | A longer or unedited take first released later takes its own first release (Marvin Gaye's 5:02 "I Heard It Through the Grapevine": "The Big Chill"); or the song's original album. |
| **Long version** | `album_choice_long_version` | Its first release | A long version takes the single that carried it, else the compilation it first appeared on, for Review (Der Kommissar); or research's order. |
| **Long version on an LP and a 12-inch** | `album_choice_long_version_lp` | The LP | A long version on the act's LP of the 12-inch's year takes the LP (After the Fire "Der Kommissar (Long Version)": ATF); or the 12-inch single. |
| **Remix album after a remix single** | `album_choice_remix_album` | The remix album | A remix first released on the act's single takes the act's later remix album, confirmed by a Library copy's fingerprint (without one it waits for Review; a copy of another mix keeps the single); or the single. |
| **Radio edit on a collection** | `album_choice_radio_edit_recording` | The edit's own first release | A radio edit is a recording of its own, so the act's collection takes it only when it carries the same edit; or a collection with any take. |
| **Radio edit of a collection's later track** | `album_choice_radio_edit_collection` | The collection | A single's radio edit of a track the act's own collection added only in a later edition takes the collection (Baz Luhrmann "Everybody's Free (To Wear Sunscreen)": Something for Everybody); or the single. |
| **Stereo re-recordings** and **First stereo year** | `stereo_rerecording_signal`, `stereo_era_first_year` | Hold for Review; 1958 | A stereo copy of a hit from before the first stereo year is held for Review. |

</details>

### Release dates

Which date is written when the sources disagree or one of them is imprecise.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Release date sources** | `album_choice_date_source_order` | `musicbrainz, catalog_consensus` | When sources disagree on an album's date, the first source in this order that dates it wins: MusicBrainz first, then the catalogs agreeing (Tejas: 1976-11-29, not Wikipedia's 1977); otherwise Review. Names: `musicbrainz`, `catalog_consensus`, `discogs`, `wikidata`, `apple`, `deezer`; `catalog_consensus` alone lets the agreeing catalogs decide. |
| **Fuller date no source contradicts** | `album_choice_uncontradicted_precise_date` | Keep the more precise date | When MusicBrainz dates an album only to the year and another source gives a full date of that year that nothing contradicts, the full date is written (Earth, Wind & Fire "September": 1978-11-18); or MusicBrainz's year. |
| **MusicBrainz date that looks wrong** | `album_choice_implausible_musicbrainz_date` | The best reasonable date | MusicBrainz's date wins only when it looks right; a promotional or placeholder date, or a lone early edition another source contradicts, gives way (Kelly Clarkson's Breakaway: 2004-11-30); or MusicBrainz always. |
| **Twin's precise date** | `album_choice_twin_precise_date` | Fill a year-only date | A fingerprint twin's decision of the same release gives its precise date to a proposal dated by the year only; or the year stays. |

</details>

The dates of editions, reissues and remasters are decided by the rows in
*Editions, reissues and album titles* above; **Film premiere dates** is with the soundtrack rules.

### Duets, bands and credited names

Whose album a duet takes, and when a band, a soloist or a release's own credit names the artist.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Duet** | `album_choice_duet_album` | The primary artist's album | A duet takes the credited primary artist's first album. |
| **Duet without the primary artist's album** | `album_choice_duet_without_primary_album` | The second artist's album | The other singer's album, with that singer as album artist (Elton John's "Duets"); or the duet's single; or Review decides. |
| **Credited artists' albums** | `album_choice_duet_credited_artist_album` | Any credited artist, in credit order | A song whose primary artist has no album carrying it takes the next credited artist's album, in credit order ("Shake Ya Tailfeather": Murphy Lee's "Murphy's Law"); or only the second artist's, as **Duet without the primary artist's album** gives. |
| **Duet credit order** | `album_choice_duet_credit_order` | The release's order | The release's order of the artists ("Elton John & George Michael"); or the tags' order. |
| **Duet on both albums the same day** | `album_choice_same_day_duet_albums` | The single's first credited artist | A duet both singers released on their own albums the same day takes the album of the artist its single credits first ("When You Believe": Mariah Carey's "#1's", credited "Mariah Carey & Whitney Houston"); or the recording's own first credited artist; or both albums for Review. |
| **Band's release, singer in the file** | `album_choice_band_credit` | Credit the band, its album | A song the singer's band released (MusicBrainz "member of band") is credited to the band on its album (Corey Taylor's "Bother": Stone Sour); or filed on the band's album under the singer's name; or the band's releases do not count. Review either way. |
| **Solo single tagged as the band** | `album_choice_solo_single_band_tag` | The soloist | A member's solo single tagged as the band is credited to the soloist (Greg Lake's "I Believe in Father Christmas", not Emerson, Lake & Palmer), for Review; or the band in the tags stays. |
| **Credited name or performer** | `album_choice_credited_name` | The credited name | The name the release credits ("Bill Parsons" on "The All American Boy"); or the performer's own name (Bobby Bare). |
| **Act billed shorter than Plex** | `artist_name_release_billing` | The release's own billing | An act a release bills by a shorter name than its Plex artist keeps that billing ("Nilsson" on Nilsson Schmilsson; Plex: "Harry Nilsson") in approvals, the spelling audits, the Plex check and Plex sync; or the Plex name. |

</details>

### Album artists

What the album artist field holds for guests, orchestras, joint credits and split singles.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Featured artist as album artist** | `album_artist_featured_credit` | The primary artist only | A featured or "with" guest is never written into the album artist; your own album-artist value stands. |
| **Album artist of a related act** | `full_auto_album_artist_variant` | Leave it for Review | Full Auto leaves for Review an album artist that names a related act otherwise than the file's Plex artist (a group name with or without its leader). |
| **Orchestra in the album artist** | `album_artist_accompaniment_credit` | The plain Plex name | The act's plain name ("Neil Sedaka"); or as credited. |
| **Single split between two acts** | `album_artist_split_single` | Each track's own act | Each side keeps its own act as album artist (Victor Young's "Around the World"); or the A-side act; or Various Artists. |
| **Album artist of a joint track credit** | `album_artist_joint_track_credit` | The release's credit | "Under Pressure" by Queen & David Bowie on Hot Space gets album artist Queen. |
| **Joint album's album artist** | `album_artist_joint_album` | The whole joint credit | An album two or more acts made together keeps the whole joint credit ("Ella Fitzgerald & Louis Armstrong"); or the track's own act. |
| **Artist album left as Various Artists** | `album_artist_various_on_artist_album` | The release's credit | Approving the act's own album writes the release's credit over a "Various Artists" album artist a compilation rip left; or keep it. |

</details>

### Composers and classical recordings

When the artist tag names the song's composer (the composer tag, MusicBrainz's work relationships or
a classical composer say so) and the fingerprint's recording names one performer, research proposes
that performer as the artist and moves the composer to the composer field (Frank Churchill's "Baby
Mine" becomes Betty Noyes's). A proposal that still credits the composer as the performer waits for
Review.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Composer as the artist** | `credit_model_composer_artist` | Propose the performer the fingerprint names | Whether research proposes the performer. |
| **Composer field** | `credit_model_composer_field` | The tagged composer joins it | The tagged composer joins the file's composers; or the file's composer field stays. |
| **Work relationships** | `credit_model_work_lookups` | When cached | MusicBrainz's work relationships (composer, lyricist, writer) name the song's composer when cached; or also when requested (at most two per track); or never. |
| **Classical work tags** | `classical_work_tags` | Off | Include cached MusicBrainz work and numbered movement values in [manual Apply](review-and-apply.md#classical-works-and-movements). |
| **Fill missing orchestra** | `fill_missing_orchestra` | Off | [Manual Apply and Fill](review-and-apply.md#fill-missing-orchestra-and-soloists) can add one confirmed orchestra from the approved MusicBrainz recording. Existing values stay. Full Auto skips this field. |
| **Fill missing soloists** | `fill_missing_soloists` | Off | [Manual Apply and Fill](review-and-apply.md#fill-missing-orchestra-and-soloists) can add the confirmed soloists of a classical recording, each with an instrument or voice. Existing credits stay. MP3 files with ID3v2.3 tags get none. Full Auto skips this field. |
| **Fill missing conductor** | `fill_missing_conductor` | Off | [Manual Apply and Fill](review-and-apply.md#fill-missing-conductor) can add one confirmed conductor from the approved MusicBrainz recording. Existing values stay. A numbered movement is optional. Full Auto skips this field. |
| **Performer length tolerance** | `credit_model_length_tolerance_seconds` | 3 s (1-15 s) | How many seconds the performer's recording may be from the file's length. |
| **More composers** | `credit_model_composer_names` | Empty | Extra composer names, one per line, read like the built-in classical composers (at most 64). |
| **Classical artist** | `credit_model_classical_artist` | The performer | A classical recording's artist and album artist are its performer or orchestra as released, with the composer in the composer tag; or its composer; or "composer; performer". |
| **Performer proposals** | `credit_model_full_auto` | Leave them for Review | Full Auto leaves credit-model proposals for Review; or writes the performer and the composer field while keeping the album, date and the other release fields. |

</details>

### When the file name, tags and fingerprint disagree

Which evidence names the song when the file name, the tags, the folder and the audio fingerprint
point at different songs or acts.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Another act's recording** | `album_choice_other_act_recording` | For Review only | A title-only match of another act's or song's recording that neither the file nor its fingerprint names is dropped when the fingerprint names the file's recording, and otherwise kept for Review below the file's own act. |
| **Fingerprint against the file name** | `album_choice_fingerprint_identity` | The fingerprint and tags, for Review | When the fingerprint and the tags agree on a recording while the file name names another song or act, the fingerprint and tags decide, for Review. |
| **Tagger's identity against the file name** | `research_embedded_identity_conflict` | Hold them for Review | A proposal that only repeats the ids an automatic tagger wrote into the file, while the file name and folders name another song and act, gets at most 0.70 recording confidence and waits for Review. |
| **File name and tags name two acts** | `album_choice_name_tag_artist_conflict` | Decide from the evidence | Without a fingerprint match, the file's length against each act's recordings of the title decides ("The Race Is On": George Jones's is 2:05, Jack Jones's 2:31); undecided, Review. Or always Review; or follow the tags. Full Auto still waits for the fingerprint. |
| **Machine-renamed file name** | `album_choice_machine_renamed_file_name` | The tags and the folder | A name a renaming tool gave the file ("Taylor Hicks - The Distance.mp3" in a chart folder) gives way to the tags and folder, for Review; or the file name. |
| **Instrumental in the file name** | `album_choice_instrumental_file_name` | Hold for a listen | A file name saying "instrumental" or "a cappella" while the tags name the vocal song waits for a listen; or the tags. |
| **Length and fingerprint over tags** | `album_choice_length_fingerprint_identity` | The length and fingerprint | A file whose length and fingerprint both match a song takes that song over its tags, folder and file name (Taylor Hicks: "The Distance", not the folder's "Do I Make You Proud"); or the tags and folder. |
| **Library copy's fingerprint as identity** | `album_choice_library_fingerprint_identity` | Accept it as evidence | When a file's name and tags name different acts, an approved copy in your library with the same audio fingerprint tells which act it is; or it is ignored. |
| **Another act or version** | `full_auto_identity_mismatch` | Leave it for Review | Full Auto leaves for Review another act's, song's or performance's recording. |

</details>

### Research checks its own answer

These rows decide how research checks its answer against the song's other MusicBrainz recordings
and how flagged releases rank.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Earliest qualifying release** | `album_choice_earliest_release` | The earliest qualifying release | When research's first proposal is later than the earliest release the album-choice rules accept for the file's own recording (or research found none), that release leads, for Review, with the recordings it was found on. |
| **Recordings the resolver may read** | `album_choice_earliest_release_lookups` | 4 | How many recordings research may request from MusicBrainz for this check, per track (cached ones are free; 0 reads only the cache). |
| **Release the resolver moved up** | `album_choice_earliest_release_lead` | Waits for Review | Whether such a release waits for Review, or Full Auto's usual proof decides it. |
| **Flagged proposals** | `album_choice_negative_marker_routing` | Never lead while a clean release is known | A proposal marked as postdating the file's own compilation, collecting the single much later, catalog-only, a bonus track, a hits collection or a remake never leads while a cleaner release of the song is known; it follows that release. |
| **Flagged releases** | `album_choice_flagged_release_rank` | Below an original research found | A bonus or later edition, a hits collection, a later compilation, a remake, a reissue or an undated release does not lead while research found an original; the original leads, for Review. |
| **Proposal without a release** | `full_auto_proposal_without_release` | Leave it for Review | Full Auto leaves for Review a proposal without an album: a new album without its date, or an approval that would leave a file without an album. |
| **Byte-identical twin's values** | `written_twin_checks` | Only those today's rules accept | A byte-identical twin's written values (a reviewer's too) are carried only with an album, no compilation title, no unproven Various Artists album and no holding research marker, so Full Auto leaves for Review the values today's rules refuse; or a reviewer's twin is carried as it stands. |

</details>

### Accuracy evidence: Discogs release proof

With the Discogs catalog on (Settings > Identification and research, with its token), Deep Research reads the Discogs
masters and main releases of the act's song and proposes the pre-1965 single, LP or 78 that
MusicBrainz lacks: its two sides as the album ("A side / B side"), its date, label and catalog
number. Unofficial releases, reissues, EPs, undated releases and sides at another length prove
nothing; an LP counts only after the act's proven single. These proposals go to Review unless you
allow Full Auto to write them.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Discogs release proof** | `discogs_release_proof` | Propose the release for Review | Propose the Discogs release; or **Corroborate only** just adds the Discogs evidence to MusicBrainz's own proposals. |
| **Discogs proof until** | `discogs_release_proof_last_year` | 1964 | The latest year a Discogs single or LP counts as proof of the song's original release. |
| **Discogs 78s** | `discogs_release_proof_78s_any_year` | On | A 78 counts as proof whatever its year; off, only up to the proof year. |
| **Discogs LPs** | `discogs_release_proof_albums` | After the act's proven single | An LP whose Discogs tracklist lists the song is its album only after the act's proven single; or also without a single; or never. |
| **Discogs lookups per track** | `discogs_release_proof_requests` | 2 | How many Discogs lookups a track may cost (cached for a year). |
| **Discogs length tolerance** | `discogs_release_proof_length_tolerance_seconds` | 3 s | How close a side's length must be. |
| **Discogs alternatives** | `discogs_release_proof_alternatives` | 3 | How many Discogs proposals are offered together. |
| **Discogs proposal cover** | `discogs_release_proof_cover` | Its Discogs release's images | Whether the proposal's cover comes from that Discogs release's own images. |
| **Discogs-only proposals** | `discogs_release_proof_full_auto` | Leave them for Review | Full Auto leaves them for Review; or writes a single whose Discogs proof is complete (format, label and catalog number, date, side and length) like any single written as the album. |

</details>

### Approved copies in your library

Approved copies are files in your library whose values a reviewer or Full Auto already decided.
Research uses them as evidence, and audits find the ones a later decision contradicts.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Approved twins' decision** | `album_choice_twin_decision_lead` | Lead when it agrees with research | Research proposes what approved copies with the same fingerprint were decided, leading when it agrees with research, else offered for Review. |
| **Library twin's album title** | `album_choice_regional_twin_title` | Only when confirmed as the same song | A file under a regional album title ("Breakdance") takes the title its library twin was written under ("Breakin'") only when the same recording or the same fingerprint confirms the same song; or whenever the names agree; or never. |
| **Unresolved rows against library copies** | `album_choice_library_fingerprint_holds` | Settle what the copies prove | An approved copy with the same fingerprint settles a row research corroborates; or it is only reported; or not checked. |
| **Approved copies a later decision contradicts** | `approved_copy_contradictions` | Rewrite them in a follow-up | Listed by `library.approved_contradictions.audit` and rewritten after your confirmation; or listed only. |
| **Contradiction audit evidence** and **Contradiction audit recordings** | `approved_contradictions_evidence`, `approved_contradictions_identity` | MusicBrainz release facts; a direct fingerprint match | The audit reads MusicBrainz's release facts (album types, the original edition's tracks, plausible dates, printed titles) and pairs two copies only by a direct fingerprint match; or the tags and links. |
| **Contradiction audit spellings** | `approved_contradictions_spelling` | The name authority and the release's title | The audit spells artists by your own pick, the preferred spellings and the artist-name authority, and album titles by the release's own title (the Library's majority only breaks ties); or by the Library's majority. |
| **Contradiction audit Various Artists copies** | `approved_contradictions_va_authority` | Only a proven original | A Various Artists copy decides the other approved copies' album only as a proven original; or whenever no artist copy is dated before it. |
| **Approved copies in album rips** | `approved_copy_album_rips` | Leave them intact | An approved copy inside a complete album rip is listed for review and left intact; or rewritten like other copies. |
| **Longer tape rips** | `approved_longer_copy_no_fingerprint` | Writeable | A copy 4-6 s longer without a fingerprint match is written like its twin. |
| **Approved regional twins** | `approved_regional_twins` | Keep differing editions | Approved twins under two countries' titles: differing editions are both kept and the same edition follows the original; or every written title is kept; or every twin follows the original edition. |
| **Approved album spelling** | `approved_album_spelling` | The Library's majority | The album title and album artist most of the Library's copies of that album use; or as researched. |
| **Spelling split proposals** | `spelling_splits_authority` | The release's title first | The spelling-splits audit keeps an album already in the release's own title, proposes at most one spelling per album and spells artists by the name authority; or proposes Plex's spelling of each field. |

</details>

Approved copies that carry placeholder values ("[Standalone Recordings]", an empty album,
1970-01-01) are listed by `library.approved_placeholders.audit` and never count as agreement. A
second approval of one file with other values seconds after the first is flagged (see **Two
approvals seconds apart** in [Plan a tranche, then run it](full-auto.md#plan-a-tranche-then-run-it)).

### Spellings, titles and reviewer values

Which spelling of an act or a title is written, and how a reviewer's own values are written.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Artist name spelling** | `artist_name_canonical_source` | Plex, then MusicBrainz | Where an artist's one exact spelling comes from unless you chose it: Plex's matched artist or MusicBrainz first, then the spelling most files use. |
| **Band's preferred spellings** | `artist_name_preferred_spellings` | `98 Degrees = 98°` | One `variant = preferred` pair per line. The preferred spelling wins every other spelling rule except a spelling you picked yourself for that artist, so **Library > More > Tags and names > Artist name spellings…** offers to unify "98 Degrees" as "98°" library-wide, and approvals and Full Auto write "98°". Empty the box to turn it off. |
| **Approved credit spelling** | `approved_credit_spelling` | The Library's spelling | An approved artist and album artist are written in the spelling the Library already uses for that act, so one act does not become two Plex artists; or the candidate's spelling. |
| **Fill missing sort names** | `fill_missing_sort_names` | Off | [Apply and Full Auto](review-and-apply.md#what-apply-writes) fill empty artist and album artist sort names from the approved release when each artist ID and main name match. |
| **Save each song artist separately** | `fill_missing_song_artists` | Off | [Keep a list of the artists on a collaboration](review-and-apply.md#save-each-song-artist-separately) alongside the Artist tag when all the MusicBrainz artist IDs match in order. |
| **Change older MP3 tags for the list** | `song_artists_id3v24` | Off | [Change an ID3v2.3 tag to ID3v2.4](review-and-apply.md#change-older-mp3-tags-for-the-list) when it gets that list. Some old car stereos and older Windows versions show such files without title or artist. |
| **Artist names in your alphabet** | `artist_names_alphabet` | Off | [Write an artist named in another alphabet](review-and-apply.md#artist-names-in-your-own-alphabet) by its main MusicBrainz name in your language. Sort names stay as they are. |
| **Language of the names** | `artist_names_alphabet_languages` | `en` | Language codes, your first choice first. Only the artist's main name in one of these languages counts. |
| **Alphabets you read** | `artist_names_alphabet_scripts` | Latin | A name written only in these alphabets never changes. |
| **Display-only spellings** | `write_display_only_spelling` | Write them when decided | A decided change of only case, an apostrophe or an ellipsis is written; or treated as no change. |
| **Repeated titles** | `title_repeat_suffix` | Number the later copies | A title repeated inside one album or show gets (2), (3) on its later copies ("Saint Stephen (2)" for the second performance in one show), so every file gets the standard name; or titles stay as decided. |
| **Album artist convergence: scope** | `album_artist_convergence_scope` | Only the same act | An album artist converges only to copies of the same act (the same spelling, or a related name tied by the release group or the MusicBrainz artist); or to any related name on an album of the same title. |
| **Album artist convergence: spelling** | `album_artist_convergence_spelling` | The spelling order | The act's spelling comes from your own pick in Artist names, the preferred spelling, the name in your alphabet (while that setting is on), the release's billing or the recorded Plex name, in that order; or the spelling most copies use. Your own pick for an artist comes first with either choice. |
| **Reviewer values** | `manual_value_convergence` | Write them as given | A reviewer's own album artist (values rows included) is written as given; or it converges like a research value and the item records that its value was replaced. |
| **Clearing fields in values rows** | `reviewer_values_clear` | Allow clearing | A reviewer's values may clear a stale date, genre, track or disc number (journaled, with the backup kept for Undo); or values can only set fields. |

</details>

### Compilation frames and rule conflicts

The tag frames a compilation rip leaves behind, and what happens when two rules disagree.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Compilation frames on an album write** | `album_write_original_frames` | Align with the album | An album write sets the original-date frames to the album's date and removes the compilation flag and a "Various Artists" album-artist sort a compilation rip left (except on a Various Artists album), so Plex keeps the album together (Santana's Abraxas no longer shows 1990); or preserves them. |
| **Compilation frames without a date** | `album_frames_without_date` | Clear the compilation frames | An album write to a file without a date clears the compilation flag and the Various Artists sort (its original-date frames stay); or makes no frame plan. |
| **Rules without a winner** | `rule_conflict_updates` | Refuse rules without a winner | Save refuses settings that leave two rules without a winner (for example a preferred spelling sent back and forth). |
| **Rule conflict evidence** | `rule_conflict_evidence` | Record the conflict | Decisions two rules disagreed on record both rules and the winner. |

</details>

The **Rule conflicts** row lists every pair of rules the current settings let disagree and which one
wins (`settings.conflicts`). For files written before the frames were aligned, see
[Regrouping albums after a write](plex.md#regrouping-albums-after-a-write).

### Non-music content

Comedy clips, sound bites, commercials, station carts, TV themes, test tones, sound-effects CDs and
personal recordings are grouped as non-music content instead of being researched as songs.

<details>
<summary>Show the rules</summary>

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Non-music content** | `content_class_detection` | Names and the audio | Recognized by folder and file names, tags, lengths and the audio (speech; a pure tone or sweep); or by their names only; or not at all. |
| **Non-music grouping shape** and **Clips for a source's own album** | `content_grouping_shape`, `content_grouping_min_clips` | By the source's clip count; 3 | A show or film with three or more clips gets its own album, "The Simpsons – Clips", credited to the show; smaller sources share Comedy, Sound Bites or TV Themes under Various Artists. Or always shared; or always an album per source. |
| **Non-music grouping date** | `content_grouping_date` | The source's first year | A one-source grouping takes the year its source first appeared (The Simpsons: 1989), a mixed one no date; a stale date is cleared. |
| **Comedy genre** | `content_comedy_genre` | Comedy | The genre written for comedy. |
| **Unidentified sound bites** | `content_unidentified_artist` | [unknown] | The artist of an unidentified sound bite. |
| **[no artist] sound-effects releases** | `content_no_artist_credit` | The series or label | A "[no artist]" sound-effects release is credited to its series or label (LaserLight Digital). |
| **Personal recordings** | `content_personal_recordings` | Private grouping | Personal recordings go to the private "Personal Recordings" grouping and are kept out of research. |
| **Personal words in names** | `content_personal_name_words` | Only for files without tags | Words such as "family", "my son" or "home recordings" in a name mark a file as a personal recording only when it has no readable artist and no album ("Family Affair" by Sly & the Family Stone is researched; an untagged "Family video 2004" is personal); or wherever they appear; or never. |
| **Film and TV clip credit** | `content_clip_credit` | The show or film | A clip is credited to the show or film, not the actor. |

</details>

**Speech recognition of untitled clips** is an optional add-on that transcribes untitled clips with
a cached model:

1. Install it on a computer with `uv sync --frozen --extra speech` in the BeatNeat folder, and
   keep `--extra speech` on every later `uv sync` there.
2. Choose **Settings > Identification and research > Non-music content > Speech recognition of untitled clips** = *Local faster-whisper*
   (`content_speech_recognition`, off by default).
3. The rows below it (this computer only) set the **model** (`content_speech_model`, large-v3),
   where it runs (**device**, `content_speech_device`, CPU), its **precision**
   (`content_speech_compute_type`, 8-bit integers), its **CPU threads**
   (`content_speech_cpu_threads`, 0: the library's default) and whether a missing model may be
   **downloaded** (`content_speech_model_download`). By default nothing is downloaded: only a model
   already in the Hugging Face cache is used.
4. `library.content_speech.status` says whether it is ready and what is missing.

## Covers

The rows of **Settings > Covers and art**:

| Rows | Explained in |
|---|---|
| **Exact album source**, **Local source**, **Plex source**, **Parallel source limit** (6), **Maximum dimension (px)** (3,000) | [Identification and research](identification-and-research.md) |
| **Linked Discogs releases**, **Linked Discogs for singles**, **Discogs single releases** and the single-search rows | [Covers for singles and pre-LP releases](identification-and-research.md#covers-for-singles-and-pre-lp-releases) |
| **Cover editions**, **Cover country**, **Discogs: Various Artists masters**, the **Representative covers** rows | [How the artwork search ranks covers](identification-and-research.md#how-the-artwork-search-ranks-covers) |
| **Store graphics of pre-1970 singles**, **Old cover after an album change**, **Web fallback policy** | [Full Auto and batch processing](full-auto.md) |
| fanart.tv, TheAudioDB, Last.fm, Brave Image Search | [Other credentials](providers-and-accounts.md#storing-provider-credentials) |

- **Embedding** (`embed_artwork`, off by default) lets writes embed covers; Full Auto needs it.
- **Replacement prompt** (**Confirm before replacing embedded artwork**,
  `confirm_artwork_replacement`, off by default) adds a final replacement dialog. Turning it off
  never turns off exact source validation, selected-candidate authority, verified backup and
  staging, Activity journal, recovery or Undo.
- **Replace a kept row's cover** (`reviewed_cover_replace_on`, *Only when wrong or missing*): on a
  row whose tags are kept, a reviewed cover replaces the file's cover only when that cover is wrong
  or missing, not when the new one is just a larger copy of the same picture or the pin's
  `replace_reason` says `small` or `foreign_edition`; or in every case.

## Plex and automation access

Use **Other media servers** in **Settings > Plex and media servers** to configure Jellyfin, Emby, Navidrome and
Lidarr. [Other media servers](media-servers.md)

The rows of **Settings > Plex and media servers**, and the automation rows of other groups:

| Rows | Explained in |
|---|---|
| Plex connection (**Plex integration**, **Server URL**, **Plex token**, **Music library**, **Windows music root**, **Plex server root**), **Update mode**, **When media is blank**, **Playlists**, **Ratings and plays**, the Plex check and Plex artist rows, **Various Artists items** | [Plex](plex.md) |
| The Plex wait, re-check, regroup, agent-match and Plex database rows | [Plex](plex.md) |
| **Automation > Automation access** (token files, **Bridge retry window**, the take-over times), **Identification and research > Research > Research beside writes**, **Automation > Batches and runs > Run retention** and **Runs a drain paused** | [Working with the automation server](automation-server.md) |
| The **Tranche** rows (**Automation > Batches and runs**), **Taken file names** (**Tags and names > File and folder names**), **Two approvals seconds apart** (**Backups and recovery > Writes**), **Album containers a sync split** (**Plex and media servers > Sync**) | [Full Auto and batch processing](full-auto.md) |

The Plex server URL is your own server's address, for example `http://plex.local:32400`.

## Backups and recovery

Open **Writes** and choose **Show the five checks** to read what protects your files.
The buttons below the checks take you to the original settings. Backup and confirmation
values follow your edits. **Saved choices** shows the last values you saved. A full backup keeps the original file. With database history, Review and Full Auto
can restore tags from history and keep copies when needed. Some tools require full backups
for Undo. Retention only decides when a backup can appear in the cleanup preview.
**Go to cleanup preview** takes you to **Review eligible backups**. You decide what to remove.

Under **Advanced write settings**, check the recovery limits, album moves, names, planned
batches and confirmation choices. With **Follow the proposal**, the limits reflect the
latest measurement when available. A disabled limit has no active cap. Grouping a completed
Full Auto album move for Undo requires full backups before the preview. Restoring removed
albums is a separate choice. A changed file still needs a fresh check before you can write.

| Setting | Key | Default | Explained in |
|---|---|---|---|
| **Backup strategy** | `backup_strategy` | Full file backup | [What Full Auto needs](full-auto.md#what-full-auto-needs) |
| **Frames-only write backups** | `frames_only_backup` | Keep the backup for Undo | [Activity, Undo and recovery](activity-undo-and-recovery.md) |
| **Tag history** | `journal_tag_before_state` | On | [Review and apply](review-and-apply.md) |
| **Rehearse tag writes**, **Isolate a refused class** | `rehearse_tag_writes`, `isolate_failure_class` | On, On | [Rehearsal and failure isolation](full-auto.md#rehearsal-and-failure-isolation) |
| **Restore joined genres**, **Restore ID3v1 comments**, **Restore the comment with a copied frame** | `credits_restore_genres`, `credits_restore_id3v1_comment`, `comment_frames_restore_trailer` | On | [Review and apply](review-and-apply.md) |
| **Truncated final MP3 frame** | `truncated_frame_handling` | Repair, then write | [Scanning and the library](scanning-and-the-library.md) |
| **Recovery folder** | `backup_directory` | None. Choose a folder outside the library before writing. | [What Full Auto needs](full-auto.md#what-full-auto-needs) |
| **When recovery space runs out** | `full_auto_recovery_response` | Keep the usual checks or stop, review cleanup or use a checked second folder. Only a preview naming that folder can use it. Other tools need room in the usual folder. Preview again after making room. | [What Full Auto needs](full-auto.md#what-full-auto-needs) |
| **Second recovery folder** | `secondary_recovery_directory` | Empty. Choose a separate folder under Advanced on this computer. | [What Full Auto needs](full-auto.md#what-full-auto-needs) |
| **Recovery capacity limit**, **Maximum recovery files**, **Maximum recovery space**, **Low disk warning**, **Proposal share of free space**, **Recovery limit sizing** | `recovery_limit_mode`, `recovery_max_file_count`, `recovery_max_bytes`, `recovery_min_free_percent`, `recovery_limit_proposal_share_percent`, `recovery_limit_sizing` | Files and disk space; 3,000; 5 GiB; 5 %; 50 %; Manual | [The recovery limit](full-auto.md#the-recovery-limit) |
| **Recovery usage check**, **Recovery usage refresh**, **Recovery usage headroom** | `recovery_usage_check`, `recovery_usage_refresh_minutes`, `recovery_usage_headroom_percent` | Refresh in the background; 15 min; 10 % | [Activity, Undo and recovery](activity-undo-and-recovery.md) |
| **Retention (days)** | `backup_retention_days` | 30 | [Activity, Undo and recovery](activity-undo-and-recovery.md) |
| **When to ask before writing** | `write_confirmation_policy` | Keep individual settings | Choose when Apply can count as confirmation. See below. |
| **Apply confirmation** | `apply_changes_immediately` | Off | Under individual settings, let Apply confirm routine changes. Every safety check still runs. |

Under **Writes**, **Keep individual settings** keeps your choices for Apply and Rename,
covers and continuing Full Auto. You can switch back to them at any time.

- **Always ask** shows the question even for one approved tag edit.
- **Significant changes only** lets Apply confirm an ordinary tag edit on one approved song.
  Changing several songs together still counts as significant.
- **Do not ask again for an unchanged approval** also lets Apply confirm a group you selected
  if every song still has the same unused approval.

These three choices ask about moves, removals, extra files, cover changes and continuing Full Auto.
A low space warning appears in the final question after you choose the files.
Skipping a question requires a retained copy for Undo and no warnings. If a file was left out,
or the approval changed or was used, expect a fresh question. Server writes always require
confirmation. You can change this preference with `settings.update` in the command line,
HTTP API or MCP using `current`, `always`, `significant` or `approved`.

**Backups and Undo** also shows current usage above **Backups for Undo**, **Free recovery space…**, **Clear
interrupted-stage copies…**, **Review Eligible Backups…** and **Clear all backups…** (see [Working with a large library](the-desktop-app.md#working-with-a-large-library)
and [Backup retention and cleanup](activity-undo-and-recovery.md#backup-retention-and-cleanup)).

## Review

In **Settings > Identification and research > Review**, turn on **Album mode in Review** to
compare and approve one folder's album proposals together. The **Advanced** section also controls
the evidence drawer, the Why pane at startup, the row hover card and the queue reread delay.
[Review an album](review-and-apply.md#review-an-album).

## Appearance, updates and diagnostics

| Setting | Key | Default |
|---|---|---|
| **Theme** | `theme` | Follow Windows |
| **Text size** | `font_size` | Medium |
| **Row height** | `table_row_height_mode` | Standard |
| **Accessibility** (reduce non-essential motion) | `reduced_motion` | Off |
| **Diagnostics** (redacted) | `diagnostics_enabled` | On |
| **Size per log file** (256–8192 KiB) | `diagnostics_file_kib` | 1024 KiB |
| **Update checks**, **Releases to check**, **GitHub token** | `update_check_schedule`, `update_check_releases`, `github_credential_ref` | Daily; Pre-releases too; none (see [Diagnostics and maintenance](diagnostics-and-maintenance.md)) |
| **SQLite library**, **SQLite updates** | `sqlite_library`, `sqlite_auto_update` | Bundled current SQLite; Check and update automatically (see [The bundled SQLite library](diagnostics-and-maintenance.md#the-bundled-sqlite-library)) |

**Export portable profile…** and **Import profile…** are also available as **Export…** and **Import…** in the **Settings file** row under **Diagnostics and maintenance** (see
[Settings profiles](#settings-profiles)).

**See also:** [Settings reference](../business-logic.md#settings-reference) · [Album choice rules](../album-choice-rules.md) · [Glossary](../glossary.md)

**[User guide](../user-guide.md)** · Previous: [The Assistant](the-assistant.md) · Next: [Testing in a synthetic sandbox](../user-guide.md#testing-in-a-synthetic-sandbox)
