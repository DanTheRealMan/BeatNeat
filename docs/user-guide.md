# User guide
<!-- help:start.intro -->

Updating to a newer version? Read [Upgrading BeatNeat](beatneat-upgrade.md) first.

Start with [one album](#quick-start). Scan the folder, compare the suggestions in
Review and decide which changes to write. Each chapter below covers a different
part of the desktop app.

In **Tools**, choose **Show findings** for saved results. Search by an old name or filter
by what a tool can change. Open
**Settings for this tool** to see the saved choices. **This run** shows what
you are using now. **Change default** sets the starting choice for future checks.
After changing a setting, check the new preview. If a check needs a service
or you paused it, start it again when you are ready.

To update artwork in **Sync to Plex**, choose **Covers only**. Check which
albums share a picture before you confirm. If Plex also changed a field you
left out, BeatNeat reports it when it can verify both values.

See [How it works](business-logic.md) for the research and Full Auto rules,
[Data safety](data-safety.md) for file checks and [Automation](automation.md)
for the CLI, HTTP API and MCP server.

> [!TIP]
> The same documentation is built into the app: press `F1` or `?` in any workspace to open
> [Help](user-guide/the-desktop-app.md#help-f1-or-) beside it, and **Open the full guide** there opens **Documentation**, whose
> **How it works** section has a chip for each setting that opens the exact control it describes.

## Contents
<!-- help:start.contents -->

- [Quick start](#quick-start)
- [Home](user-guide/the-desktop-app.md#home)
- [Library](user-guide/scanning-and-the-library.md) · [Full Auto Process](user-guide/full-auto.md)
- [Review](user-guide/review-and-apply.md) · [Inbox](user-guide/review-and-apply.md#inbox-folders)
- [Duplicates](user-guide/duplicates.md)
- [Tools](user-guide/tools.md)
  - [Covers, names and genres](user-guide/tools.md#folder-artwork) · [Genres](user-guide/tools.md#genres)
  - [Files and sound](user-guide/tools.md#integrity-check) · [Sound workshop](user-guide/tools.md#sound-workshop)
  - [Songs and albums](user-guide/identification-and-research.md) · [Split albums into songs](user-guide/tools.md#split-albums-into-songs)
  - [Plex and players](user-guide/plex.md) · [Media servers](user-guide/media-servers.md)
- [Activity](user-guide/activity-undo-and-recovery.md)
- [Analytics](user-guide/the-desktop-app.md#analytics) · [The Genre explorer](user-guide/genre-explorer.md)
- [Settings](user-guide/settings.md)
- [Documentation](user-guide/the-desktop-app.md#in-app-documentation-and-hover-help)

**Reference**

- [The desktop app](user-guide/the-desktop-app.md)
- [Fingerprinting](user-guide/fingerprinting.md)
- [Providers and accounts](user-guide/providers-and-accounts.md)
- [Diagnostics and maintenance](user-guide/diagnostics-and-maintenance.md)
- [Working with the automation server](user-guide/automation-server.md)
- [The Assistant](user-guide/the-assistant.md)
- [Testing in a synthetic sandbox](#testing-in-a-synthetic-sandbox)
- [Current limitations](#current-limitations)

<details>
<summary>Every topic in this guide</summary>

- [Upgrading BeatNeat](beatneat-upgrade.md)
  - [Before you update](beatneat-upgrade.md#before-you-update)
  - [Going back](beatneat-upgrade.md#going-back)
- [Quick start](#quick-start)
  - [Requirements](#requirements)
  - [Install with the guided installer](#install-with-the-guided-installer)
  - [Update, modify, repair, roll back and uninstall](#update-modify-repair-roll-back-and-uninstall)
  - [Install by hand](#install-by-hand)
  - [Your first run](#your-first-run)
- [The desktop app](user-guide/the-desktop-app.md)
  - [Workspaces](user-guide/the-desktop-app.md#workspaces)
  - [Navigation](user-guide/the-desktop-app.md#navigation)
  - [Home](user-guide/the-desktop-app.md#home)
  - [Analytics](user-guide/the-desktop-app.md#analytics)
  - [Completion messages](user-guide/the-desktop-app.md#completion-messages)
  - [Needs you and notices](user-guide/the-desktop-app.md#needs-you-and-notices)
  - [Windows notifications](user-guide/the-desktop-app.md#windows-notifications)
  - [The activity strip](user-guide/the-desktop-app.md#the-activity-strip)
  - [Long jobs: start, pause, continue and cancel](user-guide/the-desktop-app.md#long-jobs-start-pause-continue-and-cancel)
  - [Colours, states and the Legend](user-guide/the-desktop-app.md#colours-states-and-the-legend)
  - [The pipeline steps](user-guide/the-desktop-app.md#the-pipeline-steps)
  - [Help (F1 or ?)](user-guide/the-desktop-app.md#help-f1-or-)
  - [The guided tour](user-guide/the-desktop-app.md#the-guided-tour)
  - [First-run setup](user-guide/the-desktop-app.md#first-run-setup)
  - [In-app documentation and hover help](user-guide/the-desktop-app.md#in-app-documentation-and-hover-help)
  - [Right-click menus](user-guide/the-desktop-app.md#right-click-menus)
  - [Theme, text size, row height and motion](user-guide/the-desktop-app.md#theme-text-size-row-height-and-motion)
  - [Working with a large library](user-guide/the-desktop-app.md#working-with-a-large-library)
- [Scanning and the library](user-guide/scanning-and-the-library.md)
  - [Add folders and scan](user-guide/scanning-and-the-library.md#add-folders-and-scan)
  - [What a scan reads](user-guide/scanning-and-the-library.md#what-a-scan-reads)
  - [Browse and select tracks](user-guide/scanning-and-the-library.md#browse-and-select-tracks)
  - [Play a track](user-guide/scanning-and-the-library.md#play-a-track)
  - [Delete files](user-guide/scanning-and-the-library.md#delete-files)
  - [Export a report or playlist](user-guide/scanning-and-the-library.md#export-a-report-or-playlist)
  - [Supported formats](user-guide/scanning-and-the-library.md#supported-formats)
  - [When the music folder moved](user-guide/scanning-and-the-library.md#when-the-music-folder-moved)
  - [The integrity check](user-guide/scanning-and-the-library.md#the-integrity-check)
  - [Repairing a truncated final frame](user-guide/scanning-and-the-library.md#repairing-a-truncated-final-frame)
  - [Files whose content does not match their name](user-guide/scanning-and-the-library.md#files-whose-content-does-not-match-their-name)
  - [Audio files the library does not read](user-guide/scanning-and-the-library.md#audio-files-the-library-does-not-read)
  - [Files missing from the Library](user-guide/scanning-and-the-library.md#files-missing-from-the-library)
  - [The Library's statistics history](user-guide/scanning-and-the-library.md#the-librarys-statistics-history)
- [Fingerprinting](user-guide/fingerprinting.md)
  - [Install fpcalc](user-guide/fingerprinting.md#install-fpcalc)
  - [When fpcalc is missing or cannot read a file](user-guide/fingerprinting.md#when-fpcalc-is-missing-or-cannot-read-a-file)
  - [Fingerprint the whole library](user-guide/fingerprinting.md#fingerprint-the-whole-library)
  - [Automatic fingerprinting after a scan](user-guide/fingerprinting.md#automatic-fingerprinting-after-a-scan)
  - [Short clips, decode failures and windowed comparison](user-guide/fingerprinting.md#short-clips-decode-failures-and-windowed-comparison)
  - [When the fingerprint names another act](user-guide/fingerprinting.md#when-the-fingerprint-names-another-act)
- [Providers and accounts](user-guide/providers-and-accounts.md)
  - [MusicBrainz](user-guide/providers-and-accounts.md#musicbrainz)
  - [Your own MusicBrainz mirror (optional)](user-guide/providers-and-accounts.md#your-own-musicbrainz-mirror-optional)
  - [AcoustID](user-guide/providers-and-accounts.md#acoustid)
  - [Other credentials](user-guide/providers-and-accounts.md#other-credentials)
  - [Where your keys are kept](user-guide/providers-and-accounts.md#where-your-keys-are-kept)
  - [Request rates and the cache](user-guide/providers-and-accounts.md#request-rates-and-the-cache)
  - [Retries, outages and circuit breakers](user-guide/providers-and-accounts.md#retries-outages-and-circuit-breakers)
- [Identification and research](user-guide/identification-and-research.md)
  - [Run identification](user-guide/identification-and-research.md#run-identification)
  - [How identification works](user-guide/identification-and-research.md#how-identification-works)
  - [Duration integrity](user-guide/identification-and-research.md#duration-integrity)
  - [How the original album is chosen](user-guide/identification-and-research.md#how-the-original-album-is-chosen)
  - [When original-album research is incomplete](user-guide/identification-and-research.md#when-original-album-research-is-incomplete)
  - [Research selected tracks](user-guide/identification-and-research.md#research-selected-tracks)
  - [Deep Research](user-guide/identification-and-research.md#deep-research)
  - [Discogs in Deep Research](user-guide/identification-and-research.md#discogs-in-deep-research)
  - [Research commands in Review](user-guide/identification-and-research.md#research-commands-in-review)
  - [Research again after a rule change](user-guide/identification-and-research.md#research-again-after-a-rule-change)
  - [File tags a tagger guessed](user-guide/identification-and-research.md#file-tags-a-tagger-guessed)
  - [AI evidence for hard tracks](user-guide/identification-and-research.md#ai-evidence-for-hard-tracks)
  - [Finding cover artwork](user-guide/identification-and-research.md#finding-cover-artwork)
  - [How the artwork search ranks covers](user-guide/identification-and-research.md#how-the-artwork-search-ranks-covers)
  - [Covers for singles and pre-LP releases](user-guide/identification-and-research.md#covers-for-singles-and-pre-lp-releases)
  - [Your own cover: an image file or an image URL](user-guide/identification-and-research.md#your-own-cover-an-image-file-or-an-image-url)
  - [Covers for the album you supply](user-guide/identification-and-research.md#covers-for-the-album-you-supply)
  - [A cover for a release that has none](user-guide/identification-and-research.md#a-cover-for-a-release-that-has-none)
  - [Text on generated covers](user-guide/identification-and-research.md#text-on-generated-covers)
  - [Small covers and the preferred minimum size](user-guide/identification-and-research.md#small-covers-and-the-preferred-minimum-size)
- [Review and apply](user-guide/review-and-apply.md)
  - [Reading a proposal](user-guide/review-and-apply.md#reading-a-proposal)
  - [The Review queue](user-guide/review-and-apply.md#the-review-queue)
  - [Review an album](user-guide/review-and-apply.md#review-an-album)
  - [Working in Review while a batch runs](user-guide/review-and-apply.md#working-in-review-while-a-batch-runs)
  - [Keep current choices](user-guide/review-and-apply.md#keep-current-choices)
  - [Why this proposal](user-guide/review-and-apply.md#why-this-proposal)
  - [Deciding and applying](user-guide/review-and-apply.md#deciding-and-applying)
  - [Approve Values: your own values](user-guide/review-and-apply.md#approve-values-your-own-values)
  - [Disc and track numbers in Approve Values](user-guide/review-and-apply.md#disc-and-track-numbers-in-approve-values)
  - [Approving values without research](user-guide/review-and-apply.md#approving-values-without-research)
  - [Reviewer decisions](user-guide/review-and-apply.md#reviewer-decisions)
  - [What Apply writes](user-guide/review-and-apply.md#what-apply-writes)
  - [Applying many files at once](user-guide/review-and-apply.md#applying-many-files-at-once)
  - [Embedding artwork](user-guide/review-and-apply.md#embedding-artwork)
  - [Write a cover](user-guide/review-and-apply.md#write-a-cover-only)
  - [Renaming files and the naming patterns](user-guide/review-and-apply.md#renaming-files-and-the-naming-patterns)
  - [Long file names and unreadable tag frames](user-guide/review-and-apply.md#long-file-names-and-unreadable-tag-frames)
  - [Tag history and writes that would lose data](user-guide/review-and-apply.md#tag-history-and-writes-that-would-lose-data)
  - [Credits and comment frames that earlier writes changed](user-guide/review-and-apply.md#credits-and-comment-frames-that-earlier-writes-changed)
  - [MusicBrainz release ids in written files](user-guide/review-and-apply.md#musicbrainz-release-ids-in-written-files)
  - [Damaged sources (manual review)](user-guide/review-and-apply.md#damaged-sources-manual-review)
  - [Review in a browser](user-guide/review-and-apply.md#review-in-a-browser)
    - [Apply approved tracks from the browser](user-guide/review-and-apply.md#apply-approved-tracks-from-the-browser)
  - [Format conversion](user-guide/review-and-apply.md#format-conversion)
    - [Make FLAC copies of two WAV tracks](user-guide/review-and-apply.md#make-flac-copies-of-two-wav-tracks)
  - [Convert WAV and SHN files to FLAC](user-guide/review-and-apply.md#convert-wav-and-shn-files-to-flac)
- [Full Auto and batch processing](user-guide/full-auto.md)
  - [Process selected tracks or the whole library](user-guide/full-auto.md#process-selected-tracks-or-the-whole-library)
  - [The Library processing controls](user-guide/full-auto.md#the-library-processing-controls)
  - [What Full Auto needs](user-guide/full-auto.md#what-full-auto-needs)
  - [Full Auto Process](user-guide/full-auto.md#full-auto-process)
  - [How Full Auto writes partial evidence](user-guide/full-auto.md#how-full-auto-writes-partial-evidence)
  - [Tracks Full Auto leaves for Review](user-guide/full-auto.md#tracks-full-auto-leaves-for-review)
  - [Reviewed covers in Full Auto](user-guide/full-auto.md#reviewed-covers-in-full-auto)
  - [When a reviewed cover cannot be embedded](user-guide/full-auto.md#when-a-reviewed-cover-cannot-be-embedded)
  - [Store graphics and old covers](user-guide/full-auto.md#store-graphics-and-old-covers)
  - [Source recovery review](user-guide/full-auto.md#source-recovery-review)
  - [Rehearsal and failure isolation](user-guide/full-auto.md#rehearsal-and-failure-isolation)
  - [Running two batches and the queue](user-guide/full-auto.md#running-two-batches-and-the-queue)
  - [Large writes in planned batches](user-guide/full-auto.md#large-writes-in-planned-batches)
  - [More files than one batch holds](user-guide/full-auto.md#more-files-than-one-batch-holds)
  - [The recovery limit](user-guide/full-auto.md#the-recovery-limit)
  - [Plan a tranche, then run it](user-guide/full-auto.md#plan-a-tranche-then-run-it)
- [Duplicates](user-guide/duplicates.md)
  - [Duplicate copies of one recording](user-guide/duplicates.md#duplicate-copies-of-one-recording)
  - [Which copy is kept](user-guide/duplicates.md#which-copy-is-kept)
  - [Analyse the audio](user-guide/duplicates.md#analyse-the-audio)
  - [Remove and restore](user-guide/duplicates.md#remove-and-restore)
  - [Audit reports, refusals and receipts](user-guide/duplicates.md#audit-reports-refusals-and-receipts)
  - [Broken albums](user-guide/duplicates.md#broken-albums)
  - [Re-audit past removals](user-guide/duplicates.md#re-audit-past-removals)
  - [Duplicate copies settings](user-guide/duplicates.md#duplicate-copies-settings)
  - [Remasters, numbered titles and replacement copies](user-guide/duplicates.md#remasters-numbered-titles-and-replacement-copies)
  - [Playlists of removed copies](user-guide/duplicates.md#playlists-of-removed-copies)
  - [Ratings, plays and collections of removed copies](user-guide/duplicates.md#ratings-plays-and-collections-of-removed-copies)
  - [A removed duplicate's user data](user-guide/duplicates.md#a-removed-duplicates-user-data)
  - [The Duplicates workspace](user-guide/duplicates.md#the-duplicates-workspace)
  - [Fingerprint look-alikes](user-guide/duplicates.md#fingerprint-look-alikes)
  - [Verifying bytes](user-guide/duplicates.md#verifying-bytes)
  - [Keep guidance](user-guide/duplicates.md#keep-guidance)
  - [Playing and removing a copy](user-guide/duplicates.md#playing-and-removing-a-copy)
  - [Auto Deduplicate](user-guide/duplicates.md#auto-deduplicate)
  - [Byte-identical copies follow their written twin](user-guide/duplicates.md#byte-identical-copies-follow-their-written-twin)
- [Activity, Undo and recovery](user-guide/activity-undo-and-recovery.md)
  - [When a drive is unavailable](user-guide/activity-undo-and-recovery.md#when-a-drive-is-unavailable)
  - [Settle a folder file](user-guide/activity-undo-and-recovery.md#settle-a-folder-file)
  - [Activity](user-guide/activity-undo-and-recovery.md#activity)
    - [Undo album pictures](user-guide/activity-undo-and-recovery.md#undo-album-pictures)
  - [All journal entries](user-guide/activity-undo-and-recovery.md#all-journal-entries)
  - [Recovery attention](user-guide/activity-undo-and-recovery.md#recovery-attention)
  - [Interrupted writes](user-guide/activity-undo-and-recovery.md#interrupted-writes)
  - [Backup retention and cleanup](user-guide/activity-undo-and-recovery.md#backup-retention-and-cleanup)
  - [Current backup usage](user-guide/activity-undo-and-recovery.md#current-backup-usage)
  - [Checking a backup with a library manifest](user-guide/activity-undo-and-recovery.md#checking-a-backup-with-a-library-manifest)
  - [Undo after a frames-only write](user-guide/activity-undo-and-recovery.md#undo-after-a-frames-only-write)
- [Tools](user-guide/tools.md)
  - [Library check-up](user-guide/tools.md#library-check-up)
  - [The tool list](user-guide/tools.md#the-tool-list)
  - [The new tool page](user-guide/tools.md#the-new-tool-page)
  - [Which steps each tool uses](user-guide/tools.md#which-steps-each-tool-uses)
  - [Tempo and initial key estimates](user-guide/tools.md#tempo-and-initial-key-estimates)
    - [Fill the BPM and key tags for one track](user-guide/tools.md#fill-the-bpm-and-key-tags-for-one-track)
  - [Mood](user-guide/tools.md#mood)
  - [Mood, tempo and key overnight](user-guide/tools.md#mood-tempo-and-key-overnight)
  - [Audio leveling](user-guide/tools.md#audio-leveling)
    - [Level two tracks with playback tags](user-guide/tools.md#level-two-tracks-with-playback-tags)
- [The Genre explorer](user-guide/genre-explorer.md)
  - [Selecting tracks](user-guide/genre-explorer.md#selecting-tracks)
  - [Moving or backing up the plays](user-guide/genre-explorer.md#moving-or-backing-up-the-plays)
  - [Tables and export](user-guide/genre-explorer.md#tables-and-export)
- [Plex](user-guide/plex.md)
  - [The Playlists page](user-guide/plex.md#the-playlists-page)
  - [Repeated tracks in Plex playlists](user-guide/plex.md#repeated-tracks-in-plex-playlists)
  - [Rule-based Plex playlists](user-guide/plex.md#rule-based-plex-playlists)
  - [Plex music sidecars](user-guide/plex.md#plex-music-sidecars)
  - [Connect to Plex](user-guide/plex.md#connect-to-plex)
  - [Sync modes and blank values](user-guide/plex.md#sync-modes-and-blank-values)
  - [What a sync compares and writes](user-guide/plex.md#what-a-sync-compares-and-writes)
  - [How a sync chooses the artist and the cover](user-guide/plex.md#how-a-sync-chooses-the-artist-and-the-cover)
  - [When Plex is slow, busy or cancelled](user-guide/plex.md#when-plex-is-slow-busy-or-cancelled)
  - [Waiting for Plex after a batch](user-guide/plex.md#waiting-for-plex-after-a-batch)
  - [Progress and parallel requests](user-guide/plex.md#progress-and-parallel-requests)
  - [Plex work in planned batches](user-guide/plex.md#plex-work-in-planned-batches)
  - [Checking written files in Plex](user-guide/plex.md#checking-written-files-in-plex)
  - [Album posters](user-guide/plex.md#album-posters)
  - [Tracks Plex lists under the wrong artist](user-guide/plex.md#tracks-plex-lists-under-the-wrong-artist)
  - [Regrouping albums after a write](user-guide/plex.md#regrouping-albums-after-a-write)
  - [Folder artwork in mixed-album folders](user-guide/plex.md#folder-artwork-in-mixed-album-folders)
  - [Duplicate albums under one artist](user-guide/plex.md#duplicate-albums-under-one-artist)
  - [Albums a Plex sync split](user-guide/plex.md#albums-a-plex-sync-split)
  - [Playlists when files move](user-guide/plex.md#playlists-when-files-move)
  - [Removed files and Plex's trash](user-guide/plex.md#removed-files-and-plexs-trash)
  - [One spelling per artist](user-guide/plex.md#one-spelling-per-artist)
  - [Various Artists](user-guide/plex.md#various-artists)
  - [Joint credits and credited names](user-guide/plex.md#joint-credits-and-credited-names)
  - [Plex artist items](user-guide/plex.md#plex-artist-items)
  - [Plex agent matches of same-named acts](user-guide/plex.md#plex-agent-matches-of-same-named-acts)
  - [Plex health and database backups](user-guide/plex.md#plex-health-and-database-backups)
- [Other media servers](user-guide/media-servers.md)
  - [Set up a connection](user-guide/media-servers.md#set-up-a-connection)
  - [Connect Navidrome](user-guide/media-servers.md#connect-navidrome)
  - [Map a folder for Jellyfin](user-guide/media-servers.md#map-a-folder-for-jellyfin)
  - [What the servers refresh](user-guide/media-servers.md#what-the-servers-refresh)
    - [New tags first, then the move](user-guide/media-servers.md#new-tags-first-then-the-move)
  - [Check for Lidarr retagging](user-guide/media-servers.md#check-for-lidarr-retagging)
  - [JRiver Media Center](user-guide/media-servers.md#jriver-media-center)
  - [Kodi](user-guide/media-servers.md#kodi)
- [Diagnostics and maintenance](user-guide/diagnostics-and-maintenance.md)
  - [Health checks from the command line](user-guide/diagnostics-and-maintenance.md#health-checks-from-the-command-line)
  - [Crash reports and Safe Mode](user-guide/diagnostics-and-maintenance.md#crash-reports-and-safe-mode)
  - [Diagnostic logging](user-guide/diagnostics-and-maintenance.md#diagnostic-logging)
  - [Responsiveness monitor](user-guide/diagnostics-and-maintenance.md#responsiveness-monitor)
  - [Database backup and restore](user-guide/diagnostics-and-maintenance.md#database-backup-and-restore)
  - [Checking a network share](user-guide/diagnostics-and-maintenance.md#checking-a-network-share)
  - [Update checks](user-guide/diagnostics-and-maintenance.md#update-checks)
  - [The GitHub token (optional)](user-guide/diagnostics-and-maintenance.md#the-github-token-optional)
  - [The bundled SQLite library](user-guide/diagnostics-and-maintenance.md#the-bundled-sqlite-library)
- [Working with the automation server](user-guide/automation-server.md)
  - [See what is running](user-guide/automation-server.md#see-what-is-running)
    - [Stop or restart safely](user-guide/automation-server.md#stop-or-restart-safely)
    - [Choose what starts when you sign in](user-guide/automation-server.md#choose-what-starts-when-you-sign-in)
  - [One writer at a time](user-guide/automation-server.md#one-writer-at-a-time)
  - [While the app is being updated](user-guide/automation-server.md#while-the-app-is-being-updated)
  - [When the window opens read-only](user-guide/automation-server.md#when-the-window-opens-read-only)
  - [Taking over writing from the server](user-guide/automation-server.md#taking-over-writing-from-the-server)
    - [Keep the automation server stopped](user-guide/automation-server.md#keep-the-automation-server-stopped)
  - [Closing the window during a server job](user-guide/automation-server.md#closing-the-window-during-a-server-job)
  - [Handing writing to the server](user-guide/automation-server.md#handing-writing-to-the-server)
  - [Restarting and draining the server](user-guide/automation-server.md#restarting-and-draining-the-server)
  - [Automation access: tokens and the playback bridge](user-guide/automation-server.md#automation-access-tokens-and-the-playback-bridge)
  - [Research beside writes and background jobs](user-guide/automation-server.md#research-beside-writes-and-background-jobs)
- [The Assistant](user-guide/the-assistant.md)
  - [Open the Assistant](user-guide/the-assistant.md#open-the-assistant)
  - [Set it up: provider, key and privacy](user-guide/the-assistant.md#set-it-up-provider-key-and-privacy)
  - [Ask a question](user-guide/the-assistant.md#ask-a-question)
  - [What the Assistant can and cannot do](user-guide/the-assistant.md#what-the-assistant-can-and-cannot-do)
  - [Preview file changes](user-guide/the-assistant.md#preview-file-changes)
  - [What is sent, and to whom](user-guide/the-assistant.md#what-is-sent-and-to-whom)
  - [Errors, stopping and tokens](user-guide/the-assistant.md#errors-stopping-and-tokens)
- [What a connected AI app may do](ai-and-cli-examples.md#what-a-connected-app-may-do)
- [Settings](user-guide/settings.md)
  - [How settings work](user-guide/settings.md#how-settings-work)
  - [Starting profiles](user-guide/settings.md#starting-profiles)
  - [Settings profiles](user-guide/settings.md#settings-profiles)
  - [What each group holds](user-guide/settings.md#what-each-group-holds)
  - [The curation rules](user-guide/settings.md#the-curation-rules)
  - [Covers](user-guide/settings.md#covers)
  - [Plex and automation access](user-guide/settings.md#plex-and-automation-access)
  - [Backups and recovery](user-guide/settings.md#backups-and-recovery)
  - [Appearance, updates and diagnostics](user-guide/settings.md#appearance-updates-and-diagnostics)
- [Testing in a synthetic sandbox](#testing-in-a-synthetic-sandbox)
- [Current limitations](#current-limitations)

</details>

## Quick start
<!-- help:start.quick-start -->

BeatNeat runs from source on Windows. This section takes you from a clone to your first
reviewed, verified write; the sections after it explain each step in depth.

### Requirements
<!-- help:start.requirements -->

| Requirement | Notes |
|---|---|
| Windows | The only validated platform. |
| Python 3.12 and [`uv`](https://docs.astral.sh/uv/) | `uv` installs the locked dependencies. The guided installer gets both for you. |
| Chromaprint `fpcalc` | Computes acoustic fingerprints. Choose **Get Chromaprint** during first run or in Settings on Windows, use the guided installer or see [Fingerprinting](user-guide/fingerprinting.md). |
| For online identification | Internet access and your permission. Fingerprint lookup needs a free AcoustID account and an application key, which may be included. [Providers and accounts](user-guide/providers-and-accounts.md#acoustid) |
| Optional | A Plex Media Server (see [Plex](user-guide/plex.md)); ffmpeg (the guided installer installs it for you). |

### Install with the guided installer
<!-- help:start.install-with-the-guided-installer -->

The guided installer asks a few questions and shows a summary before it makes changes. If a step
fails, setup checks the database files it created, rolls back its changes and reports any remaining
work. If setup needs to reverse a migration, it checks the backup copy's SHA-256 and schema
before moving the current database and its companion files aside. If another file takes
the database name during the restore, setup keeps that file and tells you where it saved
the originals. Close any other copy of the app and check those files before trying again.

Setup prepares the new copy's Python bytecode on install and update. The desktop shortcut opens
that copy after setup validates and activates it.

```powershell
git clone https://github.com/DanTheRealMan/beatneat.git
cd beatneat
.\install.ps1
```

Double-clicking `install.cmd` does the same. On Linux and macOS run `./install.sh`.

The window and the interactive terminal use five steps:

1. **Your music** selects folders and the recovery location.
2. **Programs** selects external tools.
3. **Extras** covers shortcuts, automation, add-ons and optional online services.
4. **AI apps** lists the AI apps on this computer, such as Claude Code or Codex. Tick one to ask it
   about your library. You can skip this step. See
   [what a connected app may do](ai-and-cli-examples.md#what-a-connected-app-may-do).
5. **Review and install** shows the settings and files setup will change before it asks you to
   confirm.

Use `--text` to open the terminal. It also opens when a setup window is unavailable. Arrows move
between choices, Space selects items and Esc goes back. Use `--no-color` or `NO_COLOR` for output
without colour. `--quiet` and redirected output use plain lines.

While setup works, the checklist shows the current step, percent complete, and estimated time left
once enough work is measured. Downloads carried out by setup report their transfer rate. **Pause**
waits for a safe point, **Continue** carries on and **Stop and put back** reverses setup's changes.
Press `p` to pause or continue and `s` to stop in the terminal. Your music and recovery contents
stay as they are.

Linux uses your XDG applications folder for its `.desktop` menu entry. The macOS menu-shortcut
option creates `~/Applications/BeatNeat.command`. If you enable server start at sign-in,
the installer writes a Linux autostart entry or a macOS LaunchAgent for your account. The macOS
`.command` shortcut and the Linux and macOS setup launchers accept paths with spaces and
apostrophes.

The plain prompts cover the same choices:

1. **uv and Python.** The script looks for `uv`. When it is missing it says what it is and where
   it comes from (Astral's official installer) and asks before installing it. It then finds Python
   3.12, or asks before `uv` downloads it into its own folder. Nothing else on the computer changes.
2. **Welcome.** What will be installed takes about 900 MB, mostly for the Qt toolkit.
   Guided setup puts a new program in `%LOCALAPPDATA%\Programs\beatneat-app` on Windows,
   `~/.local/share/beatneat-app` on Linux or `~/Library/Application Support/beatneat-app`
   on macOS. An update keeps your existing program folder. Your library and settings live
   separately. Use the uninstaller to remove the program and keep your library.
3. **Checks.** The operating system, Python, `uv`, free disk space, write access, an existing
   installation, a running BeatNeat, your existing library data, and whether `fpcalc` and ffmpeg
   are already here (with their versions).
4. **Choices,** each explained in one line, the recommended ones already ticked; type a number to
   switch one on or off:

   | Choice | What it installs | Recommended |
   |---|---|---|
   | Desktop app | The BeatNeat window (Qt) | Yes |
   | Command line and, separately, Use BeatNeat with AI apps, scripts or the browser Review. | The first option gives you `beatneat` commands. The second enables the background server for automation. | Yes for the command line, no for the server |
   | Put `beatneat` on your PATH | Your user PATH (Windows) or a small launcher in `~/.local/bin` | Yes |
   | Start Menu shortcuts | **BeatNeat** and **BeatNeat setup** in a Start Menu folder (an applications-menu entry on Linux) | Yes |
   | Desktop shortcut | A BeatNeat icon | Yes |
   | Start the server when I sign in (if you chose the server) | A per-user sign-in entry (the Startup folder, `~/.config/autostart`, a launch agent on macOS); never a system service | No |

5. **Optional add-ons.** Choose Tempo and key analysis (`audio-analysis`), Speech recognition
   (`speech`), or Mood analysis (`mood`). Setup lists each download and disk size,
   its licences, and CPU or GPU requirements. Fresh installs start with all add-ons off.
   Speech recognition offers to cache the chosen Whisper model during setup. Desktop and
   terminal setup show downloaded model bytes and an estimated time remaining. Stop discards
   the unfinished Whisper download and keeps existing models. The optional Mood
   installer downloads and verifies the [pinned models](user-guide/tools.md#set-up-local-mood-analysis).
   During a Mood model download, **Pause download** saves the bytes setup can check.
   **Continue download** shows bytes and percentage, with a time estimate once new bytes
   arrive. **Stop and put back** rolls back setup and keeps a checked download prefix when
   the source supports resuming. Open setup again with Mood selected to continue or discard
   the saved download. Setup verifies every model's full size and SHA-256 before installing it.
   **Mood Review** and **CLAP model folder override** stay with this computer.
6. **AI apps.** Tick the ones to connect, then choose whether they may apply changes or only look
   and prepare them. Only apps that are already connected are ticked at first.
7. **External programs.** For Chromaprint `fpcalc` 1.6.2 or newer (fingerprints and
   identification) and ffmpeg
   with ffprobe (audio-quality analysis, lossless repairs and conversions, APE playback, the
   error-tolerant decode): use the copy found, install it for you (winget on Windows; apt, dnf or
   pacman on Linux; Homebrew on macOS), point at a copy you have, or skip it. The installer records
   the program's real path in BeatNeat's settings, never a winget `Links` shortcut (starting
   programs through such links slowly leaks Windows kernel memory), and remembers which programs it
   installed itself.
8. **Your music library and Online services and accounts.** Your music folders; the recovery
   folder, where BeatNeat keeps removed songs and, with **Full file backup** (the default),
   the originals of the files it changes, so that both can be undone (put it on the same
   drive as your music: a move there is then instant and needs no extra space); whether online lookups are
   allowed; a MusicBrainz mirror address (advanced, see [Providers](providers.md)); a Plex server;
   and optional keys. **Find on this network** sends one local discovery query when chosen.
   Enter personal keys in the app's Settings. If entering a credential in the plain prompts, it
   is typed hidden and stored in the system's credential store.
9. **Summary,** then the installation with a progress bar, then the validation checklist.

   The bar shows the whole installation, with the time left. Each step moves its own share of
   it, so the bar never jumps back when a step starts.

   - **The Mood models' download** (about 640 MB) shows its own line from the download itself:
     the bytes received, the percentage and the time left, for example "Mood models: 307.3 MiB
     of 614.6 MiB (50 %), about 2 min left". The pinned files and their checks are unchanged:
     nothing is used until every file has its exact size and SHA-256.
   - **Pause download** and **Stop and put back** wait for a download checkpoint. Ctrl+C
     ends the download at once. Stopping rolls back setup and removes the temporary
     installation copy. Saved download data is kept separately.
   - Run setup again with Mood selected to continue or discard a saved download. If the source
     cannot confirm the saved part, setup starts the download again. An earlier version's
     verified copy is reused when there is one.

   | Check | What it proves |
   |---|---|
   | Version | The installed version answers |
   | Launchers | `current.txt` names it and the launcher starts it |
   | Health check (doctor) | The database is healthy |
   | Database | It opens (or is created) at the newest schema |
   | Settings | The tool paths and the recovery folder are recorded |
   | Desktop (Qt platform plugin) | The window can open |
   | Chromaprint fpcalc, ffmpeg | Each runs from its recorded real path |
   | Speech add-on | It loads (and its model is cached when you fetched it) |
   | Background server | One starts on a free port, answers `/health` and stops |
   | Shortcuts and sign-in start | They start the launcher, which exists |
   | Command line on PATH | The `bin` folder is on your PATH |

   The first start of a new version (its version, the Qt check, the speech add-on) can take a
   few minutes on a busy computer or while antivirus software reads the new files; the screen
   says so, and each of these checks waits up to 10 minutes.

   A failed check undoes the installation and says what to fix. When everything passes the
   installer offers to start the desktop app or the background server.

**Programs route.** Automatic prefers a supported version from the package manager. If the manager
only offers an older version, interactive setup recommends a verified archive when available. Review
the archive choice before confirming setup. Package manager only uses the manager or a copy already
on the computer. Link only lets you use an existing copy or open the official download page, and
keeps tool updates off. Manage BeatNeat and About BeatNeat show the saved route. Ollama, Plex, Claude Code and the
MusicBrainz mirror have their own setup links.

Setup leaves an unusable existing copy in place. If an optional package cannot be installed and
setup puts its changes back, the app installation continues and shows where to get a working copy.

An archive is an explicit choice. Setup shows its distributor, version, licence and size before
downloading, and discards it if the size or SHA-256 differs. AcoustID provides the Chromaprint
archives. Gyan.dev (Windows x64) and FFmpeg-Builds (Linux x64 and ARM64) provide third-party GPL
builds linked from [FFmpeg's download page](https://ffmpeg.org/download.html). On macOS, use
Homebrew for FFmpeg, point at a copy or open the download page.

Every operation writes a log in the install folder's `logs` (an uninstall's goes to your temporary
folder), without any key or token in it. For a scripted install use `--yes` (the recommended
choices) and `--answers FILE` (a JSON file of choices: `{"addons": ["audio-analysis", "speech"],
"tools": {"ffmpeg":
"skip"}, "library_folders": ["D:\\Music"]}`); a key for a scripted install is named by the
environment variable that holds it (`"credentials_from_env": {"acoustid": "MY_KEY"}`), never
written in the file.

Use `install --program-route auto`, `package-manager-only` or `link-only` to set that preference.
The `--archive-program ffmpeg` or `--archive-program fpcalc` install option selects the pinned
archive. The answers file equivalents are `program_route` and `"tools": {"ffmpeg": "archive"}`.
Check the distributor and size in Programs before selecting an archive in a script.

**Switching from the Windows packaged app.** In **Settings > Updates and diagnostics > Diagnostics and maintenance**, choose **Add or remove add-ons…** to open this guide. Close that copy of BeatNeat and stop its
background server, then run the guided installer above as the same Windows user. Setup uses
the existing per-user settings, library folders and database, backs up the database before
opening it with the new version, and installs the guided app in its own program folder.
Accept **Keep the existing setting** to retain your configured external programs. Start the
guided copy after validation.

### Update, modify, repair, roll back and uninstall
<!-- help:start.update-modify-repair-roll-back-and-uninstall -->

Start **BeatNeat setup** from the Start Menu, or run `beatneat-setup` from the install
folder's `bin` (`beatneat-setup status` shows the installed version, its options, the tools'
paths and who installed them, the shortcuts and the kept database backups).

Before updating, changing add-ons, repairing, rolling back or uninstalling, close the desktop
app and the status icon, stop the server, close any AI app using BeatNeat's helper and let any
BeatNeat command finish. If setup cannot check which programs are running, it stops even with
`--yes`. Try again. If the check keeps failing, save your work, sign out and sign in again.

- **Update** (`beatneat-setup update --source github`, or a folder, a `.tar.gz`/`.zip` archive,
  or `git:REPOSITORY#REF`). A GitHub release is installed only when it is final, immutable and
  attested and its download matches GitHub's digest (the rules of
  `beatneat update-check`). For the archive alone, setup can follow one HTTPS redirect
  to GitHub's download host, `release-assets.githubusercontent.com`. Setup sends no
  GitHub token with the download. The update asks BeatNeat's windows to close, drains the
  automation server (its runs pause and resume afterwards), backs up the database, installs the new
  version beside the current one with its own packages, checks it, switches to it, lets it upgrade
  the database, and validates. If anything fails, the previous version becomes active again and
  the database backup is put back, and the report says what was restored. `--update-tools` also
  updates the programs the installer installed. The add-on step keeps the current selection
  until you change it.
- **Add or remove add-ons…** opens the same step from **Settings > Updates and diagnostics > Diagnostics and maintenance**,
  the setup menu, or `beatneat-setup modify`. Setup installs the selected packages into
  a separate environment with `uv sync --frozen`. It reports progress and estimated time
  left. A failed download names the add-on and keeps your previous environment. The installer
  accepts comma-separated extra names after `--with` and `--without` on install, update
  and modify. For example, `beatneat-setup --yes modify --with speech,mood` adds both
  packages and `beatneat-setup --yes modify --without mood` removes mood from the
  active environment. Restart BeatNeat from the guided installation after it switches.
  Capabilities and `system.status` show the optional packages available to their process.
- **Repair** checks for running programs without starting BeatNeat. If one is running, Repair
  names it and asks you to close it yourself. Once BeatNeat is closed, Repair checks and fixes
  the launchers, the version pointer, the shortcuts, the sign-in start, the PATH entry,
  the AI apps connected to it, the recorded tool
  paths (a moved or upgraded program is found again), and the packages (`--reinstall-packages`).
- **Programs** changes the saved route for future setup runs (`beatneat-setup programs`).
  **Shortcuts and sign-in start** reviews changes to the application's shortcuts, PATH entries and
  sign-in start (`beatneat-setup shortcuts`). AI apps are in BeatNeat's
  **Settings > AI providers > AI apps**.
- **Roll back** returns to the previous version, kept until the next successful update. When the
  database was upgraded for the newer version, the backup taken before the update is restored
  (after the current database is backed up); changes made since then are lost, so it asks first.
- **Uninstall** removes the program, every version and its packages, the shortcuts, the sign-in
  start, the PATH entry and its own entry in the connected AI apps. Your data (the database,
  settings, logs and backups) is kept unless you choose to remove it; then it goes to the Recycle Bin or Trash,
  never deleted outright. Programs the installer installed are kept unless you choose to remove
  them, and programs you installed yourself are never removed. Your music files and the recovery
  folder's contents are never touched. The uninstall checks that everything it listed is gone and
  reports anything left.

Under the hood each version lives in its own folder (`versions/<version>-<time>`, with its own
`.venv`), and the small launchers in `bin` start the one `current.txt` names: switching versions
replaces that one file, so a version's environment never moves and no link or junction is used.
Every operation runs as a transaction with a journal: if the computer or the installer stops
mid-way, the next start of the setup rolls the unfinished operation back. The setup starts the
installed version with a clean environment (no Qt settings meant for another Qt installation,
no MSYS or MinGW folders such as Git Bash's on its PATH), so running it from Git Bash or
beside another Qt program is safe.

### Install by hand
<!-- help:start.install-by-hand -->

```powershell
git clone https://github.com/DanTheRealMan/beatneat.git
cd beatneat
uv sync --frozen
uv run beatneat
```

You can also start the app with `python -m beatneat`. Run from source for the current version:
the wheel on the GitHub releases page predates most features.

On every start BeatNeat, before it enables any control that can write:

1. creates its versioned application data, cache and log directories;
2. upgrades its SQLite database to the current schema;
3. marks scan and identification work that a previous session abandoned as interrupted;
4. recovers incomplete filesystem transactions; and
5. completes the durable inventory and Review projection of every operation whose filesystem part
   already finished.

### Your first run
<!-- help:start.your-first-run -->

```mermaid
flowchart LR
  scan[Scan folders] --> prepare[Audit and fingerprint]
  prepare --> identify[Identify and research]
  identify --> review[Review and approve]
  review --> apply[Verified Apply]
  apply --> plex["Plex sync, optional"]
```

[First-run setup](user-guide/the-desktop-app.md#first-run-setup) opens once startup checks
finish and the window can save settings. It helps you choose music folders, find `fpcalc`
and set up identification. You can skip Plex and the Assistant. To return, choose
**Help > More > Set up BeatNeat**.

1. Choose **Add folder** and select a small music folder. On the next page choose
   **Get Chromaprint** if `fpcalc` is missing, or **Choose fpcalc…** to use your copy.
2. For sound matches, allow online lookups with AcoustID and MusicBrainz. Enter an
   [application key](user-guide/providers-and-accounts.md#acoustid) if asked. Choose
   **Connect account…** and approve with your free AcoustID account. You can also scan offline.
3. Choose **Review setup**, **Scan the music folders now** and **Finish**.
4. Select tracks and choose **More > Process to approval (N)**. It audits, fingerprints, identifies and
   researches the selection and finds artwork, without writing any file.
5. **Review**: compare each proposal with the current values and its evidence, then approve the
   ones you agree with. Approving records a decision; it writes nothing.
6. Check the files and the space needed before **Apply**. Open
   [Activity](user-guide/activity-undo-and-recovery.md#activity) to undo the whole run.
   **Full file backup** keeps the originals. **Database history** saves the old tags and keeps
   copies for approved covers and any file it cannot rebuild exactly.

> [!TIP]
> Try BeatNeat on a backed-up copy of your library first. Enable **Full Auto Process** (see
> [Full Auto and batch processing](user-guide/full-auto.md)) only once you trust the
> results.

## Testing in a synthetic sandbox
<!-- help:start.testing-in-a-synthetic-sandbox -->

Developers and release testers can create a completely isolated sandbox for writable tests,
without changing normal application state or copying real media.

```powershell
$UatRoot = Join-Path $env:TEMP ("beatneat-uat-" + [guid]::NewGuid())
uv run beatneat seed-uat --root $UatRoot
uv run beatneat launch-uat --root $UatRoot
```

- The root must be absolute, must not exist yet, and its name must start with `beatneat-uat-`.
- Seeding creates one synthetic, tag-bearing MP3 that the sandbox owns (or, with `--format flac`,
  `ogg`, `ape`, `mp2` or `wma`, a synthetic file of that format), isolated application data, an
  external backup directory, and a provider-backed Review proposal made through the same public
  services the desktop uses. The provider evidence is deterministic and offline.
- The evidence marker records the exact original path, size, nanosecond modification time,
  SHA-256, identification run and candidate.
- Seeding creates no Review approval, execution snapshot or transaction event. In Review,
  choose the cover, approve the proposal and choose Apply. Confirm if asked.
- Run `launch-uat` again to test restart recovery and restart-safe Undo.

> [!CAUTION]
> Keep the sandbox while any recovery or Undo evidence is needed, and never substitute a real
> library or your normal application database for it.

## Working with a large selection
<!-- help:start.working-with-a-large-selection -->

Albums reads the selected track paths in the background. Copy paths, Research and Deep Research
use the full list. If a track disappears from the inventory during the read, refresh Albums
and select the tracks again. Show in Library keeps the entire list.

When you rename more than 256 songs, the preview lists albums and keeps backup copies.
Songs from partly selected albums stay in place. Check the held and unavailable rows before
confirming. Use Undo in Activity to restore the selected albums together.

A single Write a cover confirmation stays together in Activity and Home. Cancel leaves the
finished files available for Undo and stops the next group from starting. Activity also keeps
completed lossless repairs from one selection together. Repairs that still need attention
keep their individual recovery actions.

## Current limitations
<!-- help:start.current-limitations -->

See [Known limitations](project-status/known-limitations.md) for details and the
[roadmap](project-status.md#roadmap-and-backlog) for planned work.

- **Interrupted changes.** Reconnect the drive or close the program using the file.
  Choose [Try again now](user-guide/activity-undo-and-recovery.md#when-a-drive-is-unavailable)
  on Home. An interrupted removal, restore, conversion or companion file waits for a
  restart.

- **Formats.** Native formats include AIFF, MP3, M4A/audio MP4, FLAC, Ogg Vorbis, Ogg Opus, Monkey's
  Audio, MP2, WMA, WAV, WavPack, Musepack, DSF, DSDIFF, and Matroska and WebM audio.
  - Rescan to add AIFF, WavPack, Musepack, DSF, DSDIFF and Matroska files previously listed as
    unsupported.
  - Matroska and WebM files with a video track are read and never written. WebM never holds a
    cover.
  - Rescan to discover `.opus` files. Review reads and writes OpusTags and front covers through
    the verified metadata and artwork transactions. Opus playback gain and existing R128 comments
    stay intact.
  - A recording with Opus audio under an `.ogg` filename is flagged for a rename to `.opus`.
    WAV and SHN can be converted to FLAC.
  - An Ogg file with stray bytes between its header pages takes only tag writes that keep its header
    page count (a new cover is refused with nothing changed).
  - The audit checks FLAC frame CRCs and the sample count, but does not decode the audio to compare
    STREAMINFO's MD5.
  - A DRM-protected WMA cannot be fingerprinted.
- **Live identification** requires explicit online permission, your user API key in the OS keyring
  and either the included AcoustID application key or your own stored one.
- **Automatic post-scan fingerprinting** is off by default. Turn it on in
  **Settings > Identification and research > Fingerprints** or choose **Fingerprint** for
  selected files.
- **Tests.** Deterministic tests use offline provider doubles; release acceptance testing separately
  exercises the approved live Cover Art Archive and Apple endpoints.
- **Apply and Undo stay Review-driven.** Bulk Apply works in groups of up to 256 files. If it
  stops, Activity names the problem file and shows which writes stayed in place. Undo can recover tags from history at any size.
  Either backup setting keeps the copies needed to undo approved covers and tags together.
  A shared playlist can require the batch to put all the files back. Files it
  never started keep their approvals.
- **Duplicate removal** is explicitly confirmed and recoverable only (the Recycle Bin or a verified
  recovery copy). One removal in Fingerprint look-alikes moves up to 256 copies.
- **Network destinations.** Host, path and resolved-address classification fails closed. Validated
  public addresses are pinned to the connection while hostname and TLS/SNI verification remain
  intact.

## Related documentation
<!-- help:start.related-documentation -->

- [Documentation index](README.md): every guide, grouped by audience.
- [Glossary](glossary.md): the words the app uses, and where each is explained.
- [How it works](business-logic.md): the decision rules and every setting in detail.
- [Data safety](data-safety.md): what a write does, preserves and can undo.
- [Automation](automation.md): the CLI, HTTP API and MCP server.
- [Providers](providers.md): the online services, their limits, and hosting MusicBrainz locally.
- [Privacy](privacy.md) and [metadata policy](metadata-policy.md).
- [Changelog](../CHANGELOG.md): the version history.

[Back to the documentation index](README.md)
