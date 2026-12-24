"""Explanations of Settings > Library: the general rows and the Full Auto rules.

The general rows set where pickers open, scan recursion and batching, the rescan after a scan-rule
change, the coverage check and how durations are shown. The Full Auto rows switch Full Auto on,
confirm its batches and decide what it writes, holds or settles: moderate evidence, reviewed covers
of held tracks, the reviewed-cover store and retries, Various Artists originals, compilation albums
and singles.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "scan_hidden_folders": SettingDetails(
        decides="Whether scans and coverage audits enter folders whose name starts with a dot.",
        options=(
            on("Enter hidden folders beneath the selected root."),
            off("Skip hidden subfolders during recursive discovery."),
        ),
        default="Off. Hidden folders often hold items you intentionally leave out of the Library.",
        example=(
            "Turn this on to find the tracks in Music\\.live under an existing recursive root."
        ),
        interactions="A folder selected as a root can be scanned directly.",
        when_to_change="Turn it on when a hidden music folder belongs in the Library.",
        safety="Discovery still skips hidden files and interrupted staging copies.",
    ),
    "default_library_location": SettingDetails(
        decides=(
            "Add Folder, Add Files, Folder Artwork and Convert to FLAC open here when no "
            "Inventory row is selected, as does Export Library's relative-path dialog; left "
            "empty, each opens where the operating system's dialog would. The Plex Test & "
            "Discover button also tries it as a Windows music root when it looks for the path "
            "mapping (a folder that exists and is named like the last folder of a Plex library "
            "location). Only the desktop reads it; the CLI, HTTP API and MCP always name their "
            "paths."
        ),
        options=(
            level(
                "Empty",
                "The pickers open wherever the operating system's dialog starts, and Test & "
                "Discover tries only its other candidate roots.",
            ),
            level(
                "A folder path",
                "A local, mapped-drive or UNC folder (for example \\\\server\\music) where every "
                "picker above opens. It is not checked when Settings are saved, and it never adds "
                "a scan root by itself: Add Folder still asks which folder to add.",
            ),
        ),
        default=(
            "Empty: the library's location differs from computer to computer, so there is "
            "nothing sensible to preset. Settings profiles treat it as machine-local and keep "
            "this computer's value when a profile is imported."
        ),
        example=(
            "With M:\\Music\\Incoming set here, Add Files opens there so you can pick the new "
            "tracks."
        ),
        interactions=(
            "Default recursion decides whether a folder added from the picker includes its "
            "subfolders. Test & Discover tries Windows music root before it. It is not part "
            "of any preview or confirmation."
        ),
        when_to_change=(
            "Set it to the music folder or share you work in most (a mapped drive or a UNC path "
            "such as \\\\server\\music) so every picker opens there; clear it to let the dialogs "
            "choose."
        ),
        safety=(
            "It only positions dialogs: it never adds a root, starts a scan or reads or changes "
            "a file, and every folder or file is still chosen explicitly."
        ),
    ),
    "default_recursive": SettingDetails(
        decides=(
            "On presets the switch beside Add Folder, so a scan of a newly added Music folder can "
            "find 01 Dawn.mp3 in Music\\Lena Ortiz\\Daybreak; off, the switch starts cleared. That "
            "switch decides whether a folder added with Add Folder becomes a Recursive root, "
            "scanned with all its subfolders, or a Current folder only root; each root stores its "
            "own mode, shown in the scope table, and keeps it when this setting changes later. "
            "Saving Settings resets the switch to this value. Only the desktop reads it: adding a "
            "Library root and the Library scan take their own `recursive` argument (true when "
            "omitted)."
        ),
        options=(
            on(
                "Include subfolders starts checked: a folder added with Add Folder is a "
                "Recursive root, so Scan inventories the supported audio files in the folder and "
                "in every subfolder below it.",
            ),
            off(
                "Include subfolders starts cleared: an added folder is a Current folder only "
                "root, so Scan reads only the files directly inside it. Check the switch before "
                "Add Folder to add a folder with its subfolders anyway.",
            ),
        ),
        default=(
            "On: a music library is usually a tree of artist and album folders, and a root "
            "without its subfolders would find few or no tracks."
        ),
        example=(
            "With this on, a scan of a newly added Music folder can find 01 Dawn.mp3 in "
            "Music\\Lena Ortiz\\Daybreak."
        ),
        interactions=(
            "Default location is where Add Folder's picker opens. Database batch size sets "
            "how often a large recursive scan commits. Not bound into any preview or "
            "confirmation."
        ),
        when_to_change=(
            "Turn it off when you usually add single album folders whose subfolders (scans, "
            "extras, other discs) should stay out of the Library. To change an existing root, "
            "add the same folder again with the switch set as wanted: the root's mode is "
            "updated."
        ),
        safety=(
            "Scanning is read-only whatever the value: it inventories files and never changes, "
            "moves or deletes one. Roots added earlier keep their own recursion mode."
        ),
    ),
    "scan_batch_size": SettingDetails(
        decides=(
            "Scans, resumed scan jobs and Full Auto's rescans of changed files commit after this "
            "many, so a lower value repeats less work after an interruption while a higher one "
            "speeds a large scan. A commit saves the batch's inventory rows and the job's "
            "progress, so a scan that stops keeps everything committed before it. In the desktop a "
            "scan also commits each time it reports progress: every 100 files, or every batch when "
            "the batch is smaller."
        ),
        options=(
            level(
                "1-99",
                "Commits every this many files, in the desktop as on every other interface: the "
                "most frequent checkpoints and the least work repeated after an interruption "
                "(the files of an uncommitted batch are inspected again), at the cost of more "
                "commits, which slows a big scan.",
            ),
            level(
                "100-10,000",
                "the Library scan, Continue Library processing and Full Auto's rescans commit "
                "every this many files; fewer commits make a large scan faster. Desktop scans "
                "still commit at each progress report, every 100 files, so a larger value "
                "changes little there.",
            ),
        ),
        default=(
            "500, a middle value: a large scan through the automation interfaces commits in "
            "moderate steps, and an interruption repeats at most a few hundred files."
        ),
        example=(
            "Set this to 50 on a slow share. If a scan is interrupted midway through the third "
            "batch, the first 100 files stay saved."
        ),
        interactions=(
            "Default recursion and the scan scope decide how many files a scan reads. Not "
            "bound into any preview or confirmation: Full Auto reads the saved value when it "
            "rescans changed files."
        ),
        when_to_change=(
            "Raise it for a first scan of a very large library through the Library scan over "
            "a fast, reliable connection; lower it (for example to 50) when the library is on "
            "a slow or unreliable share, so an interruption loses less work."
        ),
        safety=(
            "Scanning is read-only: the value changes only how often inventory rows are "
            "committed, never what is inspected or a file's contents. Rows already committed "
            "are kept when a scan stops."
        ),
    ),
    "library_rescan_after_rule_change": SettingDetails(
        decides=(
            "What happens when an update of BeatNeat changes which files a library scan "
            "finds: a new supported format, or other discovery rules (for example hidden and "
            "staging names). Every completed scan records, for each root it walked whole, the "
            "scan rules it walked by (their signature: the supported extensions and the "
            "discovery rules version). A saved library root whose last whole scan used other "
            "rules, or that was never scanned whole under the current ones, needs a rescan: "
            "until one runs, Home's Configuration and health lists it as a need (Scan library "
            "roots) and System status reports `library_coverage` (needed, the roots to scan, "
            "the Library scan calls). Read by the desktop, System status (HTTP, MCP, CLI "
            "`automation status`) and the automation server."
        ),
        options=(
            choice(
                "propose",
                "Propose the rescan",
                "Home and the status propose the rescan; nothing starts by itself. Start it "
                "from Home's need (Scan library roots) or run the proposed Library scan.",
            ),
            choice(
                "automatic",
                "Rescan automatically when idle",
                "The rescan of the roots that need it also starts by itself at the next idle "
                "time: in the desktop when no job runs and the window may write, in an "
                "automation server when no operation or operation run is active (as a the "
                "Library scan run, at most once an hour). A read-only window or a server that "
                "does not hold the writer lease only proposes it.",
            ),
        ),
        default=(
            "Propose: a rescan of a large library on a network share reads every folder for a "
            "long time, so it starts when you choose; Home's need makes sure it is not forgotten."
        ),
        example=(
            "An update adds FLAC, WMA and APE to the supported formats, but the roots were "
            "last scanned whole before it and every later scan was targeted, so the "
            "library's FLAC, WMA and APE files never reach the Library and the duplicates "
            "planner and the Plex checks do not see them. With this rule the roots are reported "
            "as needing a rescan until a whole scan under the current rules completes."
        ),
        interactions=(
            "Uses the saved library roots (a root inside another recursive root is covered by "
            "it). An older scan that recorded no rules counts when it completed a whole root "
            "after the current formats (FLAC, WMA, APE) became supported. Coverage check "
            "proposes the coverage audit (Checking library coverage), which lists what is "
            "missing; Database batch size paces the rescan."
        ),
        when_to_change=(
            "Choose automatic on a computer that is left running (or a headless server) so the "
            "Library catches up with a new format by itself; keep propose when scans must only "
            "run when you start them."
        ),
        safety=(
            "A scan only reads files and records inventory: it never changes, moves or deletes "
            "a file. Nothing else starts automatically, and the coverage audit is read-only."
        ),
    ),
    "library_coverage_check_days": SettingDetails(
        decides=(
            "How often a library coverage check is proposed. When the oldest whole scan of a "
            "library root is older than this many days (or a root was never scanned whole), "
            "Home's Configuration and health proposes Check coverage and System status "
            "reports `coverage_check` due; the check is a read-only walk of the roots that "
            "lists the supported files missing from the Library and the "
            "Library rows whose files are gone. It is only proposed, never run by itself."
        ),
        options=(
            level("0", "Off: no coverage check is proposed."),
            level(
                "1-365 days",
                "Proposed once the oldest whole scan of a root is that old; a whole scan of the "
                "roots clears it.",
            ),
        ),
        default=(
            "0 (off): files usually reach the Library through scans you start, and the rescan "
            "after a scan-rule change (Rescan after a rule change) already covers the common "
            "cause of missing files, a newly supported format."
        ),
        example=(
            "Set to 30 for a library that also grows outside BeatNeat (files copied onto the "
            "NAS by other tools): a month after the last whole scan Home proposes Check "
            "Coverage, which lists the missing files by folder (such as the FLAC copies of "
            "Cracker's Kerosene Hat that another program added) and proposes the scan of exactly "
            "those folders."
        ),
        interactions=(
            "Measured from the whole scans that Rescan after a rule change records; the audit "
            "walks the saved library roots by the scan's own rules."
        ),
        when_to_change=(
            "Turn it on when files are added to the library folders by other programs or "
            "people; leave it off when every file arrives through a scan."
        ),
        safety=(
            "It only proposes a read-only check: nothing is walked, scanned or changed until "
            "you start it."
        ),
    ),
    "library_recent_changes_days": SettingDetails(
        decides="How many days of file changes appear in Library's Recently changed view.",
        options=(
            level("1 to 14 days", "Find changes from a recent scan or editing session."),
            level("15 to 60 days", "Include changes from several review sessions."),
            level("61 to 365 days", "Review a longer period, up to the last year."),
        ),
        default="30 days, so the Library starts with roughly one month of recent changes.",
        example="Use 7 to see the last week's changes.",
        interactions=(
            "Changes made outside BeatNeat uses the same window when enabled. "
            "The CLI, HTTP API and MCP can supply a different window for one request."
        ),
        when_to_change="Choose a period that matches how often you review your library.",
        safety="Reads the saved journal and inventory. Changing the window never writes a file.",
    ),
    "library_recent_changes_include_outside": SettingDetails(
        decides=(
            "When on, Recently changed adds a track edited in another app once a later scan sees "
            "its file identity change with no matching BeatNeat journal entry; off, only "
            "verified BeatNeat changes appear."
        ),
        options=(
            on("Show verified BeatNeat changes and changes confirmed by two scans."),
            off("Show verified BeatNeat changes."),
        ),
        default="Off, so Recently changed shows BeatNeat's verified changes.",
        example="After editing tags in another app, scan again to see the changed tracks.",
        interactions=(
            "Uses the Recently changed window. A track appears after a later scan observes "
            "a changed file identity without a matching BeatNeat journal entry."
        ),
        when_to_change="Turn it on if you want to review edits made by other tools.",
        safety="This is a read-only view. Undo uses verified BeatNeat journal entries.",
    ),
    "library_track_details_open": SettingDetails(
        decides=(
            "Collapsed, the pane leaves the track table more room until Enter opens it during the "
            "session; shown, it lists a selected track's file facts and saved evidence, or a "
            "summary of several."
        ),
        options=(on("Start open."), off("Start collapsed.")),
        default="On, so the pane is open when the Library starts.",
        example="Collapse the pane by default to give the track table more room.",
        interactions=(
            "The Library's Details button or Enter can open the pane during a session. "
            "Select a track to see its file facts and saved evidence, or select several "
            "to see the selection summary."
        ),
        when_to_change="Change it to suit your window size and how you review tracks.",
        safety="Presentation only. This preference stays on this computer.",
        row_only=True,
    ),
    "library_track_cover_thumbnails": SettingDetails(
        decides="Whether the Tracks view starts with its Cover column.",
        options=(on("Show the Cover column."), off("Hide the column at startup.")),
        default="On, so the Tracks view shows cached covers when available.",
        example="Hide the column at startup to give track names more room.",
        interactions=(
            "Use Columns in Library to change the visible columns during a session. "
            "Visible tracks with indexed artwork get a cached thumbnail when available. "
            "Reading a thumbnail runs in the background."
        ),
        when_to_change="Choose whether you want pictures beside track titles.",
        safety="Presentation only. This preference stays on this computer.",
        row_only=True,
    ),
    "analytics_chart_click": SettingDetails(
        decides=(
            "What a plain click on a bar, slice or point of an Analytics chart does: open the "
            "tracks it stands for in Library, or select it so that several marks open together."
        ),
        options=(
            choice(
                "open",
                "Opens its tracks in Library",
                "A click shows that mark's tracks in Library, as before. Ctrl+click (Cmd+click "
                "on a Mac) or Space adds a mark to the chart's selection instead.",
            ),
            choice(
                "select",
                "Selects it",
                "A click selects that mark alone and Ctrl+click (Cmd+click) adds more. Enter, "
                "a double-click, the chart's menu or its Open selected button shows their "
                "tracks.",
            ),
        ),
        default="Opens its tracks in Library, so one click still opens one bar.",
        example=(
            "Choose Selects it to click the 1950s and the 1960s columns, then press Enter to "
            "see both decades' tracks in Library."
        ),
        interactions=(
            "Either way, the selected marks of one chart open together: the Library lists the "
            "tracks of any of them, and each mark becomes a chip there that you can remove on "
            "its own. A right-click, the Menu key, Shift+F10 or a long press opens the chart's "
            "menu. In the Genre explorer a click always selects, so that its analysis shows; a "
            "double-click, Enter or Show tracks opens the Library."
        ),
        when_to_change="Choose Selects it if you often open several bars together.",
        safety="Presentation only. Analytics never changes files.",
    ),
    # Genres over time (unreleased).
    "genres_over_time_year": SettingDetails(
        decides="Which year the Genres over time charts place a track in when they open.",
        options=(
            choice(
                "original",
                "Original release year",
                "The year the song was first released, when an applied match knows it; "
                "otherwise the track's year tag.",
            ),
            choice("release", "Year tag", "The year in the track's tags, or its date tag."),
            choice(
                "added",
                "Date added to the Library",
                "The year a scan first found the file.",
            ),
        ),
        default="Original release year, so a reissue counts in the year the song came out.",
        example="Choose Date added to see how your collecting tastes changed.",
        interactions=(
            "Each chart can switch the year while it is open. Tracks without a known year are "
            "counted separately, never dropped."
        ),
        when_to_change="Choose another year if you mostly compare by it.",
        safety="Presentation only. The charts never change files.",
    ),
    "genres_over_time_counting": SettingDetails(
        decides=(
            "Whether a song tagged Rock; Blues adds half to each or a whole one to both in the "
            "Genre explorer's figures, which decides whether a year adds up to its songs."
        ),
        options=(
            choice(
                "split",
                "A share of each genre",
                "A track with two genres counts as half under each, so a year's parts add up "
                "to its tracks.",
            ),
            choice(
                "full",
                "In full under each genre",
                "A track with two genres counts once under each, so the parts can add up to "
                "more than the tracks.",
            ),
        ),
        default="A share of each genre, so a share chart adds up to 100 %.",
        example="Rock and Pop on one track: half a track each, or one track each.",
        interactions=(
            "An album or an artist counts once, under the family most of its tracks have. "
            "Show tracks lists every track behind a mark either way."
        ),
        when_to_change="Choose In full to see every genre a track names at full size.",
        safety="Presentation only. The charts never change files.",
    ),
    "genres_over_time_other": SettingDetails(
        decides=(
            "Whether classical music, soundtracks, comedy, holiday music or a descriptor such "
            "as Live Performance goes into the Genre explorer's Other bucket only for a song "
            "with no family genre beside it, or for every song that names it."
        ),
        options=(
            choice(
                "when_alone",
                "Only when the track has no other genre",
                "Christmas with Pop counts as Pop; Christmas alone counts as Other.",
            ),
            choice(
                "always",
                "Always, beside its other genres",
                "Christmas with Pop counts under Pop and under Other.",
            ),
        ),
        default="Only when the track has no other genre, so Other holds what no family takes.",
        example="A live recording tagged Rock and Live Performance counts as Rock.",
        interactions="The genre itself still shows in the genre lists, the tree and the network.",
        when_to_change="Choose Always to count holiday or live music wherever it appears.",
        safety="Presentation only. The charts never change files.",
    ),
    "genres_over_time_plays": SettingDetails(
        decides=(
            "How the Genres over time charts combine the plays of the programs that keep them: "
            "Plex, and JRiver Media Center and Kodi when they are connected."
        ),
        options=(
            choice(
                "sum",
                "Add them up",
                "A track played 3 times in Plex and twice in JRiver counts 5 plays.",
            ),
            choice(
                "highest",
                "The highest count",
                "The same track counts 3 plays: use it when the programs share their play "
                "counts, so no play counts twice.",
            ),
            choice(
                "per_source",
                "Each program beside the total",
                "The charts show each program's plays and their sum.",
            ),
        ),
        default="Add them up, so every program's plays count once each.",
        example="Choose The highest count if JRiver already copies Plex's play counts.",
        interactions=(
            "Plays come from each program's own read-only copy: the daily read of Plex's "
            "plays and the daily copy of JRiver's and Kodi's. Each chart still lists every "
            "program."
        ),
        when_to_change="Choose another way when your programs share play counts.",
        safety="Presentation only. The charts never change files or the programs.",
    ),
    "genres_over_time_plays_account": SettingDetails(
        decides=(
            "Whose Plex plays the genre charts count when they open: everyone in your Plex "
            "Home, or one account. Owned and played can show another account at any time."
        ),
        options=(
            level(
                "Empty (default)",
                "Everyone: each account's plays added up. Your own plays from before Plex "
                "started keeping history still count; other accounts count from then on.",
            ),
            level(
                "An account's name",
                "Only that account's plays, spelled as Plex names it (letter case aside).",
            ),
        ),
        default="Empty: everyone in your Plex Home, each account counted.",
        example="Type the name of one listener to see only what that person plays.",
        interactions=(
            "Plex's plays come from BeatNeat's daily read of your Plex library. JRiver's and "
            "Kodi's plays are not per account, so they are added as before. This computer "
            "keeps its own choice: it is never in a settings profile."
        ),
        when_to_change="Set a name when you want the charts to show one person's listening.",
        safety="Presentation only. The charts never change files or Plex.",
    ),
    "plex_plays_read_all_again": SettingDetails(
        decides=(
            "When BeatNeat replaces its copy of your Plex plays with a new read of the whole "
            "history: on its own between 02:00 and 06:30, every week or every month, or only "
            "when you ask. The daily read only adds new plays, so until then a play deleted in "
            "Plex still counts."
        ),
        options=(
            choice(
                "manual",
                "Only when I choose",
                "Only Read all plays again in Owned and played does it. A play you delete in "
                "Plex stays counted until you choose it.",
            ),
            choice(
                "weekly",
                "Every week",
                "A week after the last time it replaced the plays, on the first night it can.",
            ),
            choice(
                "monthly",
                "Every month",
                "A month after the last time it replaced the plays, on the first night it can.",
            ),
        ),
        default="Every month: a month after the last full re-read that replaced the plays.",
        example="Choose Every week if you often delete plays in Plex's history.",
        interactions=(
            "It reads the whole history twice and replaces the plays only when both reads were "
            "complete and agree, as Read all plays again does; otherwise it keeps them, and "
            "Owned and played says why. Only the program that writes to the library, the "
            "desktop app or the automation server, runs it. If it can't run (Plex doesn't "
            "answer or doesn't share its history), it tries again the next night."
        ),
        when_to_change=(
            "Choose Only when I choose to read Plex's history in full only when you ask."
        ),
        safety=(
            "Plex is only read. It changes BeatNeat's copy of Plex's plays, never your files "
            "or Plex."
        ),
    ),
    "genres_over_time_artist_names": SettingDetails(
        decides="How Genres over time finds an artist's tracks when you choose a band.",
        options=(
            choice(
                "variants",
                "Spellings that differ only slightly together",
                'Case, spaces, punctuation, "&" or "and" and a leading "The" are ignored: '
                "AC/DC and ACDC, The Beatles and Beatles match.",
            ),
            choice("exact", "The exact name only", "Only the same name matches (case aside)."),
        ),
        default="Spellings that differ only slightly together.",
        example="Guns N' Roses also finds tracks tagged Guns N Roses.",
        interactions="The artist and the album artist are both searched.",
        when_to_change="Choose The exact name only when two different artists' names differ "
        "only in punctuation.",
        safety="Presentation only. The charts never change files.",
    ),
    "duration_display": SettingDetails(
        decides=(
            "How the desktop shows durations in the Library's Length column, audio integrity "
            "and fingerprint tooltips, and in Review's Duration column and evidence summaries. "
            "It also applies in Library > Duplicates to group durations and keep explanations. "
            "With minutes:seconds, durations inside those texts (185.2 s, 12 seconds) are "
            "rewritten too. Only the desktop reads it; the CLI, HTTP API and MCP report "
            "durations as numbers, unaffected by it."
        ),
        options=(
            choice(
                "seconds",
                "Seconds (for example 185.2 s)",
                "Durations are shown as seconds with one decimal (185.2 s), and texts that name "
                "a duration are shown exactly as written. The most precise form, useful to "
                "compare a header duration with the decoded one.",
            ),
            choice(
                "minutes_seconds",
                "Minutes:seconds (for example 3:05)",
                "Durations are rounded to whole seconds and shown as minutes:seconds (3:05), and "
                "every duration in seconds inside those texts is rewritten the same way. Easier "
                "to read, but differences below a second disappear.",
            ),
        ),
        default=(
            "Seconds, the form the audit and evidence texts are written in: it keeps the "
            "tenths of a second that minutes:seconds rounds away."
        ),
        interactions=(
            "No decision reads it: Duplicate copies: duration tolerance and the integrity "
            "rules compare the exact durations whatever the display."
        ),
        when_to_change=(
            "Choose minutes:seconds if you think of a track as 3:05 rather than 185 seconds; "
            "keep seconds while you investigate truncated files or duplicate cuts, where "
            "tenths of a second matter."
        ),
        safety=(
            "Display only: no stored value, decision, comparison, report or file changes, and "
            "the automation interfaces are unaffected."
        ),
        example=("A 185.2-second track shows 185.2 s in Seconds and 3:05 in Minutes and seconds."),
    ),
    "full_auto_processing_enabled": SettingDetails(
        decides=(
            "The master switch of Full Auto Process, the one workflow that approves and "
            "writes without a click per track: the Full Auto preview and confirmation (CLI, "
            "HTTP API, MCP) and the desktop's orange Full Auto Process button. The preview "
            "and the execute both check it, together with Network privacy, Embedding and a "
            "Backup directory. Every interface reads the same saved value; the settings "
            "update saves it. Review, Approve and Apply, research (Identify, Deep Research, "
            "Process To Approval), Embed and Plex sync do not depend on it."
        ),
        options=(
            on(
                "Full Auto may run: a confirmed batch of 1-256 selected tracks is researched, "
                "approved by the evidence rules, given artwork and written (tags, names, "
                "covers), with Plex synchronized when its update mode is automatic. The desktop "
                "enables Full Auto confirmation, Moderate evidence and Held tracks' covers, and "
                "the button starts a batch once the other three requirements are met.",
            ),
            off(
                "Full Auto is refused: the preview and the execute fail with the message that "
                "Full Auto Process is disabled in Settings > Automation > Full Auto, so a pending "
                "confirmation "
                "ID cannot be executed either. The desktop button opens the Auto Processing "
                "Studio at the missing requirement instead of starting. Nothing is approved or "
                "written automatically; every other workflow works as usual.",
            ),
        ),
        default=(
            "Off: Full Auto is opt-in, so nothing is approved and written without a click per "
            "track until you turn it on on purpose."
        ),
        interactions=(
            "Needs Network privacy, Embedding and a Backup directory; the desktop also blocks "
            "Full Auto in Safe Mode, which turns it off for that session. The Full Auto rows "
            "of Settings (Full Auto confirmation Full Auto confirmation, Moderate evidence "
            "Moderate evidence, Held tracks' covers and the rows after it) shape what a Full "
            "Auto batch does, so they matter only while it is on; a few also serve other "
            "workflows (Reviewed covers: keep the bytes serves Embed and cover-only writes). "
            "It is not part of the preview's digest, but execute checks it again."
        ),
        when_to_change=(
            "Turn it on once the other three requirements are set and you are ready to let the "
            "evidence rules write; turn it off to make sure no automation client (an MCP agent, "
            "a script) can start an automatic write batch."
        ),
        safety=(
            "Whatever the value, every Full Auto batch needs a preview and its confirmation ID, "
            "and each file is revalidated, backed up and written in a verified transaction "
            "recorded in Activity; an explicit manual approval is never overridden."
        ),
        example="With Full Auto off, you can research a selection and apply reviewed changes.",
    ),
    "confirm_full_auto_processing": SettingDetails(
        decides=(
            "When on, Confirm Full Auto Process shows the selected track count with No "
            "preselected, and only Yes lets the batch be previewed, researched and written; when "
            "off, the selection is previewed and executed at once. The question comes each time "
            "the orange Full Auto Process button starts a batch, once the Full Auto requirements "
            "are met. Only the desktop reads it. The CLI, HTTP API and MCP never do: Full Auto "
            "always needs the `confirmation_id` of a the Full Auto preview of the same batch."
        ),
        options=(
            on(
                "Each desktop batch waits for Yes. No, or closing the question, cancels it "
                "(Full Auto Process cancelled, files unchanged): nothing is previewed, "
                "researched or written.",
            ),
            off(
                "Pressing Full Auto Process starts the batch at once: the desktop previews the "
                "selection and executes that preview immediately, with every per-file check "
                "unchanged.",
            ),
        ),
        default=(
            "On: one batch can approve and write up to 256 files, so one explicit Yes guards "
            "against a stray click on the wrong selection."
        ),
        interactions=(
            "Editable only while Full Auto Process is on. Not bound into the Full Auto "
            "preview, so changing it never invalidates a confirmation ID; it affects only the "
            "desktop's Full Auto question."
        ),
        when_to_change=(
            "Turn it off only when you run Full Auto often on selections you have just checked "
            "and the extra click adds nothing; keep it on when others use the desktop or "
            "selections are large."
        ),
        safety=(
            "The question is an extra desktop step, not the safety itself: with it off every "
            "batch is still previewed, bound to its exact files and settings, revalidated per "
            "file, backed up and recorded in Activity, and Pause and Cancel still "
            "work."
        ),
        example=(
            "Select twelve tracks and start Full Auto. When confirmation is on, the desktop "
            "shows the count and waits for Yes."
        ),
    ),
    "copy_shared_album_images": SettingDetails(
        decides=(
            "During a partial album move by Rename, Apply, Bulk Apply or Full Auto, verified "
            "copies of the front, back and disc images go beside the moved tracks while the "
            "originals stay put."
        ),
        options=(
            on("Keep the original images and put verified copies beside the tracks that move."),
            off("Leave shared images in the source folder during a partial move."),
        ),
        default="On. Both folders can show the same artwork when some tracks move.",
        interactions=(
            "Used by Rename, Apply, Bulk Apply and Full Auto. A whole album's images move "
            "with its tracks when they all go to one folder."
        ),
        when_to_change="Turn it off to keep one set of shared images after a partial move.",
        safety=(
            "Preview lists the copies. An occupied image destination is refused. Undo sends "
            "a verified copy to recovery and keeps the source image in place."
        ),
        example=(
            "You move two album tracks to a new folder for the same album. Its shared cover is "
            "copied there and remains beside the other tracks."
        ),
    ),
    "move_folder_rest": SettingDetails(
        decides=(
            "What happens to the files that came with an album, such as scans, logs, cue sheets "
            "and playlists, when all its songs get one new folder, and to the empty folder."
        ),
        options=(
            on(
                "They move along after the songs, folders such as Scans included. The empty old "
                "folder goes. In a folder that isn't clearly the album's own they stay."
            ),
            off("They stay in the old folder, and the folder stays too. Rename names them."),
        ),
        default="On. A whole album keeps what came with it.",
        interactions=(
            "Used by Rename, Apply, Bulk Apply and Full Auto. The preview of a Rename can choose "
            "otherwise for that one time. A folder is the album's own when its name is the album's "
            "title, with the artist in the name or as the folder above. Library and Intake "
            "folders, folders with everyday names such as Documents or Wedding, and folders with "
            "other songs never are. "
            "Files of any other kind, such as letters and videos, always stay. "
            "Songs that wait for Navidrome move without them. A playlist in the folder gets "
            "entries that fit the new place. A cue sheet or log is never changed."
        ),
        when_to_change="Turn it off if you sort these files yourself.",
        safety=(
            "The files move on the same drive and never replace another file. Links, files in use "
            "and names that are taken stay and are named. Undo makes the folder again and brings "
            "the files back. More than 1,000 files stay, and the preview says so."
        ),
        example=(
            "Coastlines becomes Coastlines (1969). Its rip.log and the Scans folder are in "
            "Coastlines (1969) afterwards, and the folder Coastlines is gone."
        ),
    ),
    "playlist_files_follow_changes": SettingDetails(
        decides="Whether reviewed moves, renames and removals update local M3U and M3U8 entries.",
        options=(
            on("Include matching playlist lines in the same Apply preview and Undo."),
            off("Keep existing playlist files as they are when changing track paths."),
        ),
        default=(
            "On. Reviewed moves, renames and removals keep local playlist paths current, "
            "except moves by Library > Artist names: its preview names the playlists whose "
            "lines will stop working."
        ),
        interactions=(
            "Uses saved library folders. This is separate from playlist entries stored in Plex. "
            "Apply keeps the exact audio and playlist backups for Undo. When a Recycle Bin "
            "removal would change a playlist, Preview asks which handling to use. Full Auto "
            "holds a track for Review when its path could change and a local playlist refers "
            "to it or could not be checked. A playlist that names the file but cannot be "
            "changed asks for Leave these playlists unchanged; a library folder the search "
            "cannot look in is only listed, and Apply updates every playlist it found."
        ),
        when_to_change="Turn it off if another application manages your local playlist files.",
        safety=(
            "Preview shows each matching line before a write. Changed playlists require a fresh "
            "preview. File links and folders outside the library scope are excluded."
        ),
        example="Rename Old.mp3 to New.mp3 and keep its place in a local favorites playlist.",
    ),
    # 0.8.61 (part playlist-index): how a move or rename finds the playlists that name the file.
    "playlist_index_enabled": SettingDetails(
        decides=(
            "How a reviewed move, rename or removal finds the local playlists (M3U and M3U8) "
            "that name the file before Preview shows their lines: in Review's Apply, Rename, "
            "duplicate removals, format replacement and Full Auto, in the desktop and in the "
            "automation server. On, BeatNeat keeps a playlist index: for every library "
            "folder, its subfolders, its playlists and when it last changed; for every "
            "playlist, the tracks it names. Each search asks every folder whether it changed "
            "since the last search, lists only the folders that did, reads only new or changed "
            "playlists, and then reads only the playlists that name the file. Off, every search "
            "lists every library folder and reads every playlist, and nothing is kept."
        ),
        options=(
            on(
                "Every folder is still checked at every search, but only the changed folders "
                "are listed again, several at a time. Measured on a library of 25,000 folders "
                "with a network share's delays: about 10 seconds a search instead of 3 to 8 "
                "minutes."
            ),
            off(
                "Every search lists every library folder and reads every playlist, several "
                "folders at a time. Slower on a large network library; nothing is stored."
            ),
        ),
        default=(
            "On. The index never decides a change: the folders and playlists are checked again "
            "at every search, and the lines Preview shows always come from each playlist's "
            "current contents."
        ),
        interactions=(
            "Used only while Update playlist files when BeatNeat moves or removes files is on. "
            "Network share: files read at once sets how many folders are checked at once. List "
            "every folder again after sets how often every folder is listed anyway. The index "
            "is a file beside the database that any BeatNeat window or server on this "
            "computer keeps current; deleting it only makes the next search list every folder. "
            "A long search shows how many folders it has checked, the time left, and Pause and "
            "Cancel. Playlists stored in Plex are separate and not affected."
        ),
        when_to_change=(
            "Turn it off to compare its result with a full listing, or for a library on a file "
            "system that does not record when a folder's contents change."
        ),
        safety=(
            "A playlist added or changed since the last search is found: adding, removing or "
            "renaming a file changes its folder's change time, even when a copy tool puts the "
            "folder's modified time back, and a folder or playlist that changed within the "
            "last five minutes is checked in full again. A folder that cannot be checked is "
            "listed in Preview for information and never holds the Apply."
        ),
        example=(
            "Renaming one track in a library of 25,000 folders: the search checks all 25,000 "
            "folders, lists the 12 that changed since the last search, reads the 2 playlists "
            "that name the track and shows their lines in Preview."
        ),
    ),
    "playlist_index_full_listing_days": SettingDetails(
        decides=(
            "Between full listings the search trusts each folder's own change time. Once the "
            "last full listing is older than this, the next search lists everything again, even "
            "when no folder says it changed, as a check on folders whose times were set back; "
            "the others list only the folders that changed."
        ),
        options=(
            level(
                "1-90 days",
                "Shorter: more searches list everything, which takes about a minute on a large "
                "network library. Longer: fewer full listings.",
            ),
            level(
                "7 days (default)",
                "About one search a week lists everything, as a check on folders whose change "
                "times did not change.",
            ),
        ),
        default=(
            "7 days: a full listing a week costs about a minute on a network library of 25,000 "
            "folders, and every other search stays quick."
        ),
        interactions=(
            "Used only while Use the playlist index is on. The first search with a new or "
            "deleted index always lists every folder."
        ),
        when_to_change=(
            "Lower it when tools that set folder times back change the library; raise it on a "
            "slow network share."
        ),
        safety=(
            "A full listing finds the same playlists as any other search; it only checks more."
        ),
        example=(
            "With 7 days, the first rename of the week lists all 25,000 folders and the "
            "renames after it check only what changed."
        ),
    ),
    "playlist_index_check_mode": SettingDetails(
        decides=(
            "Whether a rename or move Apply first waits while the whole library is read, or "
            "asks only each moving song's folder and those above it, up to its library folder, "
            "and relies on the last whole check for everything else. It also sets when that "
            "whole check runs."
        ),
        options=(
            choice(
                "background",
                "In the background",
                "The whole library is checked once start-up has settled, after each completed "
                "scan, and every 6 hours while BeatNeat is open and nothing else runs. The "
                "check has Pause, reads as many folders at once as Network share: files read at "
                "once allows, and steps aside while an Apply runs. It takes each folder's change "
                "time from its parent folder's listing (about 4 s instead of 17 s on a network "
                "library of 25,000 folders); a change in the last few seconds that a listing "
                "doesn't show yet is found by the next check. An Apply always asks each moving "
                "song's folder itself.",
            ),
            choice(
                "each_apply",
                "Before each Apply",
                "Every rename or move Apply checks the whole library first, as earlier versions "
                "did. Nothing runs in the background; each Apply waits for the check (about 18 "
                "seconds on a network library of 25,000 folders).",
            ),
            choice(
                "app_open",
                "Once when BeatNeat opens",
                "One check after start-up has settled, and one after each completed scan.",
            ),
            choice(
                "manual",
                "Only after scans and when asked",
                "The whole library is checked after each completed scan and when you click "
                "Check for new playlists now.",
            ),
        ),
        default=(
            "In the background: on a library of 25,000 folders, 164 of its 187 playlists name "
            "only songs in their own folder, so checking the moving songs' folders finds them at "
            "once, and the background check keeps the rest current without making each Apply "
            "wait."
        ),
        interactions=(
            "Used only while Use the playlist index is on. When the last whole check is older "
            "than 24 hours, or there has never been one, an Apply checks the whole library first "
            "as before; Review's progress line then offers Skip, which uses the playlists known "
            "from the last check (History notes it). Preview says when the playlists were last "
            "checked. The desktop and the automation server follow the same choice, and only "
            "one of them checks the whole library at a time. A whole check that finds a new or "
            "changed playlist still naming a song's old place lists it on Home as Playlists to "
            "catch up. Choose Preview… to check the entries, then Catch up or Cancel."
        ),
        when_to_change=(
            "Choose Before each Apply to have every Apply see playlists made a moment ago in "
            "any folder. Choose Only after scans and when asked on a busy network share."
        ),
        safety=(
            "The playlist lines in Preview always come from each playlist's current contents; "
            "the index only decides which playlists are read. A playlist added since the last "
            "whole check outside the moving songs' folders is not changed by that Apply; the "
            "next whole check offers its lines in Playlists to catch up."
        ),
        example=(
            "Renaming one track: the Apply asks the track's album folder, its artist folder and "
            "the library folder whether they changed, reads the album's playlist, and uses the "
            "index for the other 25,000 folders."
        ),
    ),
    "full_auto_cue_sheets": SettingDetails(
        decides=(
            "Whether Full Auto may move or rename a song when a .cue file in the same folder "
            "names it or cannot be checked."
        ),
        options=(
            choice(
                "review",
                "Hold for Review",
                "Keep the song in place. Tags can still change if they can be written there.",
            ),
            choice(
                "change_anyway",
                "Move anyway",
                "Allow the move even if the cue sheet will no longer find the song.",
            ),
        ),
        default="Hold for Review keeps the names in your cue sheets working.",
        interactions=(
            "A settings profile cannot change this choice. Manual Apply and Rename stay "
            "available. All other Full Auto checks still apply."
        ),
        when_to_change="Choose Move anyway only if you accept the risk of broken cue sheets.",
        safety=(
            "Full Auto never changes a cue sheet. It checks FILE lines by file name, ignoring "
            "case and folders. It treats a broken sheet or one over 1 MiB as uncertain."
        ),
        example=(
            "Album.cue names Part One.mp3. Full Auto keeps that name but can rename Part Two.mp3 "
            "if no sheet names it."
        ),
    ),
    "full_auto_media_server_history": SettingDetails(
        decides=(
            "Whether Full Auto may change songs when you could lose playlist entries, play "
            "counts or favourites in Jellyfin or Emby."
        ),
        options=(
            choice(
                "review",
                "Ask me in Review",
                "Leave affected songs for you to check in Review. Other songs can continue.",
            ),
            choice(
                "change_anyway",
                "Change anyway",
                "Allow these changes even when they put server history at risk.",
            ),
        ),
        default="Ask me in Review protects your server history until you decide.",
        interactions=(
            "Uses the Jellyfin and Emby folder mappings on this computer. Importing a settings "
            "profile cannot change this choice."
        ),
        when_to_change=(
            "Choose Change anyway only when you accept the possible loss of history in the "
            "affected folders."
        ),
        safety=(
            "Moving a song can remove it from playlists on both servers. Changing the title, "
            "album, album artist, track number or disc number can cost you plays and "
            "favourites in Emby, and in Jellyfin if the song also moves. Undo cannot guarantee "
            "their return. All other Full Auto checks still apply."
        ),
        example=(
            "Two songs in an Emby folder keep their file names. One gets a new album title "
            "and waits in Review. The other gets only a new genre and can go ahead."
        ),
    ),
    "full_auto_album_move_undo": SettingDetails(
        decides=(
            "When a confirmed Full Auto plan sends every track of one album folder to the same "
            "destination, History lists the whole album as a single Undo, provided this is on "
            "before the preview."
        ),
        options=(
            on("Record completed whole-album moves so you can preview and undo the album."),
            off("Use the existing per-track Undo for each move."),
        ),
        default="Off. Turn it on before the Full Auto preview to record the album group.",
        interactions=(
            "Uses the known paths in the Full Auto preview and requires full-file backups. "
            "The desktop and all automation interfaces use the same setting. Per-track Undo "
            "remains available."
        ),
        when_to_change="Turn it on if you want to undo completed album moves together.",
        safety=(
            "Undo asks for one confirmation and rechecks every file and backup. The tracks "
            "are restored in reverse move order through their original verified journals."
        ),
        example=(
            "A confirmed plan moves all eight tracks to one album folder. With this option on, "
            "History offers one Undo for the album."
        ),
    ),
    "full_auto_moderate_evidence": SettingDetails(
        decides=(
            "How Full Auto Process (the Full Auto preview and confirmation, the desktop's "
            "orange Full Auto Process) treats a track whose evidence proves some fields but "
            "not all of them: an album that is proven while its date is disputed (route "
            "`album`), an album a catalog and its tracklist support (route `catalog`), or a "
            "recording identified with confidence while its release stays unproven "
            "(identity-only). Strong evidence (every field written) and held or missing "
            "evidence (Review) are not affected, and manual approvals in Review are never "
            "read through it."
        ),
        options=(
            choice(
                "apply_confident_fields",
                "Write confident fields; keep uncertain ones · Recommended",
                "Full Auto writes what the evidence proves and keeps the rest at the file's "
                "current values: a proven album with a disputed date is written without the "
                "date (an album change writes the year a catalog corroborates, or is held); the "
                "catalog route writes album and date; the identity-only route writes title, "
                "artist (when the credit is safe) and composer and keeps album, album artist, "
                "date, genre, producer, publisher and cover.",
            ),
            choice(
                "hold_track",
                "Hold the whole track for Review",
                "Every moderate route becomes a hold: nothing of the track is written and it "
                "waits in Review for a reviewer. A file whose album is already "
                "a compilation, collection or soundtrack and whose proposal is unproven is "
                "declined as `compilation_release_unproven`.",
            ),
        ),
        default=(
            "Write confident fields: a wrong title or artist is corrected without "
            "waiting for an album question to be settled, and nothing uncertain is overwritten "
            "because the uncertain fields keep the file's own values."
        ),
        interactions=(
            "Read only while Full Auto Process is on. The value is bound into the Full Auto "
            "preview, so changing it invalidates a pending confirmation ID. Whether a "
            "featured guest makes an artist credit unsafe follows Featured-artist credit, and "
            "a track a recorded reviewer decision governs follows that decision first "
            "(Reviewer decisions)."
        ),
        when_to_change=(
            "Choose Hold when every album or date change should pass a person, for example in a "
            "curated library; keep the default to let Full Auto fix titles and artists while "
            "the release question waits in Review."
        ),
        safety=(
            "Neither value lets Full Auto write a field the evidence does not prove: uncertain "
            "release fields are kept, never cleared, and every write still needs the preview, "
            "a verified backup and the write transaction with Undo. An explicit manual approval "
            "is written as approved either way."
        ),
        example=(
            "Research proves the album but finds conflicting years. Full Auto can write the "
            "album and keep the current year, or send the whole track to Review."
        ),
    ),
    "full_auto_reviewed_cover_on_held_tracks": SettingDetails(
        decides=(
            "What Full Auto (Full Auto, the desktop's Full Auto Process) does with the "
            "reviewed cover of a track it holds instead of writing. A reviewed cover is one "
            "named for the track in `artwork_choices` or, through Cover decisions, the "
            "track's recorded cover decision. A held track ended before its cover step: held "
            "for Review (`manual_release_review`, also when a reviewer's decision stands), "
            "settled as Verified correct as is or as a kept source version, queued for a "
            "provider retry, waiting for a filename review, or unresolved with a candidate. "
            "Every interface reads the same saved setting."
        ),
        options=(
            on(
                "The reviewed cover is embedded on its own, exactly as the cover write with "
                "scope exact: this file only, with every image check and one artwork "
                "transaction (backup, verification, journal, Undo). Tags, name, album and the "
                "hold stay as they are, the item reports `artwork_embedded_on_hold`, and Plex "
                "receives only the cover. Never for a damaged or changed file, a file the "
                "writer would refuse (`write_refused`), a full recovery location "
                "(`recovery_capacity_required`), a release kept whole (`release_preserved`) "
                "or a cover that could not be fetched for an album change; those are reported "
                "as `track_held_excluded` with the exclusion.",
            ),
            off(
                "The held track's reviewed cover is not embedded: it is reported as not "
                "applied (`artwork_choice_not_applied`, reason `track_held`) and requires "
                "attention; embed it later with the cover write (scope exact) or run Full "
                "Auto again once the track is resolved.",
            ),
        ),
        default=(
            "On: a held track often has the right tags but a generic compilation sleeve (for "
            "example a track of Railroad Earth's Mighty River), and without this its reviewed "
            "cover waits for the hold or has to be embedded by hand with the cover write."
        ),
        interactions=(
            "Read only while Full Auto Process is on. A preview with `artwork_choices` binds "
            "the value, so changing it invalidates that pending confirmation ID (a preview "
            "without choices keeps its ID). A held track without a current Review candidate "
            "gets its cover only with Covers without a candidate; a reviewed web-search cover "
            "needs Web fallback policy; a recorded cover decision counts as a choice with "
            "Cover decisions."
        ),
        when_to_change=(
            "Turn it off if a held track should stay entirely untouched, cover included, until "
            "a reviewer resolves it; keep it on when your reviewed covers should replace "
            "generic sleeves right away."
        ),
        safety=(
            "Neither value changes a held track's tags, name or outcome, and a reviewed cover "
            "is never written without its image checks (allowed hosts, the reviewed SHA-256); "
            "a `keep_current` choice always keeps the current cover."
        ),
        example=(
            "A track's album still needs a decision, but you already chose its cover. With this "
            "on, an eligible Full Auto write can embed that cover on its own."
        ),
    ),
    "full_auto_reviewed_cover_store": SettingDetails(
        decides=(
            "Whether BeatNeat keeps the bytes of the reviewed covers it fetched and "
            "accepted in the reviewed-cover store (the `reviewed-covers` folder in the data "
            "folder, by SHA-256, at most 2 GB with the oldest removed first) and uses them "
            "later. Read by Full Auto's preview (the Full Auto preview), by every write that "
            "resolves a reviewed cover (Full Auto, the cover write, the cover-only write, the "
            "confirmed cover retry) and by cover embed preview, on every interface and also "
            "while Full Auto Process is off."
        ),
        options=(
            on(
                "Full Auto's preview fetches and checks each reviewed cover named by "
                "`image_url` and `sha256` now and keeps the accepted bytes (reported in "
                "`reviewed_cover_store`: stored, already stored, or failed with its reason). "
                "At the write a pin the store keeps is answered from it without a download, "
                "and a download that fails or serves other bytes falls back to the stored "
                "copy (`reviewed_cover_from_store`); covers a write or an Embed preview "
                "accepts are kept too, and the cover-only write may name a stored cover by "
                "its `sha256` alone.",
            ),
            off(
                "Nothing is fetched before the write and nothing is stored or read from the "
                "store: each reviewed cover is downloaded at the write, and one whose "
                "download fails or no longer matches has no stored copy to fall back on. the "
                "cover-only write refuses a cover named only by its `sha256`. Bytes already "
                "in the store stay on disk but are not used.",
            ),
        ),
        default=(
            "On: a reviewed cover's address can fail at the write or later serve other bytes "
            "than the reviewed SHA-256 (Cover Art Archive thumbnails are the usual case), and "
            "the kept bytes make such a cover available at the write."
        ),
        interactions=(
            "Not part of the Full Auto confirmation (the preview's store report is outside "
            "the digest), but bound into the confirmation ID of the cover retry preview. It "
            "decides whether a cover-only retry left by Reviewed covers: retry alone can use "
            "stored bytes, and whether Covers without a candidate can write a cover the store "
            "keeps."
        ),
        when_to_change=(
            "Keep it on. Turn it off only to stop BeatNeat from keeping cover images on this "
            "computer, or to make every reviewed cover be downloaded again at the write."
        ),
        safety=(
            "Every read from the store is checked against its SHA-256 and decoded again, so a "
            "damaged or replaced copy is never used; a stored cover still passes every write "
            "check (backup, verification, Undo), and the store itself never writes media."
        ),
        example=(
            "You chose a cover and the preview stored its verified bytes. If its URL later "
            "serves a changed picture, the write can reuse the approved copy."
        ),
    ),
    "full_auto_reviewed_cover_retry": SettingDetails(
        decides=(
            "What Full Auto (Full Auto) does when the reviewed cover of a track it writes "
            "still cannot be obtained at the write: the download fails (`provider_error`) or "
            "the bytes do not match the reviewed SHA-256 (the image differs from the preview) "
            "after every fallback (sibling renditions, the reviewed-cover store, the viewed "
            "image's hash). It concerns covers named in the batch's `artwork_choices` or "
            "taken from a cover decision; a reviewer image file that changed and a provider "
            "Full Auto may not use are never retried. Every interface reads the same saved "
            "setting."
        ),
        options=(
            on(
                "The approved album and tags are written anyway and the cover is left for a "
                "cover-only retry: the item reports `cover_retry_pending` and requires "
                "attention, and the file keeps its current cover until the cover retry "
                "preview and confirmation (HTTP API, MCP or the CLI's `automation call`) "
                "embeds the reviewed cover on its own, scope exact, once it can be obtained. "
                "dismissing a cover retry drops an entry without writing.",
            ),
            off(
                "An album change whose reviewed cover fails is deferred: the album and release "
                "values are not written (`album_deferred`, the approved values "
                "in `proposed.not_written`) while confident fields may be, a manual approval "
                "waits whole, and a later run writes the album once the cover can be fetched. A "
                "failed cover on a kept album is reported as not applied "
                "(`artwork_choice_not_applied`).",
            ),
        ),
        default=(
            "On: a cover pinned by URL can fail at the write, and without a retry every such "
            "album change waits until it is finished by hand; writing the album and retrying "
            "only the cover keeps album changes from piling up behind an image host."
        ),
        interactions=(
            "Read only while Full Auto Process is on. A preview with `artwork_choices` binds "
            "the value, so changing it invalidates that pending confirmation ID. Reviewed "
            "covers: keep the bytes makes failures rarer and lets a retry use stored bytes; "
            "Covers without a candidate lets a retry write a file that has no Review "
            "candidate. While a retry is pending, Compilation albums does not hold the album "
            "change for the old series sleeve."
        ),
        when_to_change=(
            "Turn it off if a new album must never be written while the file still shows its "
            "old cover (for example a compilation sleeve), even for a while; keep it on so "
            "album changes do not wait on an unreliable image host."
        ),
        safety=(
            "Either way only the reviewed cover is embedded, after its image checks, never "
            "another image in its place, and the old cover is never removed automatically; a "
            "retry is a cover-only artwork transaction that never changes tags or names."
        ),
        example=(
            "A reviewed image is temporarily unavailable. With retries on, Full Auto can write "
            "the approved album and leave the image on the cover retry list."
        ),
    ),
    "full_auto_verify_va_originals": SettingDetails(
        decides=(
            "Whether Full Auto settles a Various Artists original as Verified correct as is "
            "when its tags already name the right release. A Various Artists original is a "
            "soundtrack or compilation that was the song's first release: the file's or the "
            "candidate's album artist is Various Artists, or research marked the release as "
            "the original. The check runs when Full Auto would otherwise leave the track held "
            "for Review (`manual_release_review`), against its Review candidate first, then "
            "the rank-1 candidate. Read by Full Auto on every interface."
        ),
        options=(
            on(
                "The track is settled as `verified_as_is` when title and artist agree, the "
                "album titles agree once look-alike punctuation (U+2236 for a colon), curly "
                "quotes, case, spacing and Vol./Volume are folded, a candidate album artist "
                "agrees, and the date is within one day of the candidate's original date (the "
                "same year when either has only a year). Nothing is written; the decision is "
                "recorded with origin Full Auto.",
            ),
            off(
                "Only the exact settle applies (research proposes the current title, "
                "artist, album and year), so a Various Artists original that differs only in "
                "typography or by a day stays held for Review.",
            ),
        ),
        default=(
            "On: a Various Artists original whose tags already name its candidate's release is "
            "nearly always kept as it is by a reviewer, for example a track of the Waiting to "
            "Exhale soundtrack whose tags differ only by a look-alike colon and one day."
        ),
        interactions=(
            "Read only while Full Auto Process is on. Not bound into the preview: changing it "
            "does not invalidate a pending confirmation ID, and the saved value applies as "
            "each track is decided. A chart or promo series album is never settled this way, "
            "and a hold of Compilation albums stays a hold."
        ),
        when_to_change=(
            "Turn it off if every soundtrack or compilation original should be confirmed by a "
            "person even when its tags already match, for example while you are still checking "
            "the album dates."
        ),
        safety=(
            "Nothing is written either way: settling only records a decision, which a reviewer "
            "can reopen in Review."
        ),
        example=(
            "A song debuted on the soundtrack Harbor Lights. The file's album and date match "
            "the candidate apart from curly quotes, so Full Auto records Verified correct as "
            "is."
        ),
    ),
    "full_auto_hold_compilation_albums": SettingDetails(
        decides=(
            "Whether Full Auto's automatic routes (strong evidence, confident fields, "
            "identity-only, a replayed automatic approval, an album deferral) may write or "
            "keep a compilation as the track's album. It covers the chart, promo and DJ "
            "series BeatNeat recognizes (Promo Only, Now That's What I Call..., Billboard, "
            "Hits of..., Totally Hits, Kidz Bop, Ministry of Sound, Top of the Pops, Jukebox "
            "Hits, Dance Mix USA, DJ and continuous mixes) and a Various Artists album whose "
            "release type is a compilation, unless research proved it the song's original. "
            "Read by Full Auto on every interface."
        ),
        options=(
            on(
                "Such a track is held for Review (`manual_release_review`, requires attention, "
                "reason `compilation_album_automatic`), and so is an album change away from a "
                "series that would keep the series' generic sleeve because no new cover was "
                "embedded (`compilation_sleeve_kept`). These holds are never settled as Verified "
                "correct as is, and a track on a series album is never verified as is from its "
                "album folder either.",
            ),
            off(
                "An automatic route may write or keep a compilation album when "
                "the evidence otherwise allows it, and a held track on a series album can be "
                "settled as Verified correct as is.",
            ),
        ),
        default=(
            "On: a chart or DJ series (Promo Only, Billboard Top Hits, Jukebox Hits, Now That's "
            "What I Call..., Top of the Pops, Dance Mix USA) is rarely the album a track belongs "
            "under, and an album change away from one can leave the series sleeve on the file, "
            "for example Jerry Butler's 1972 single written as the album while the file keeps a "
            "Billboard 1972 sleeve."
        ),
        interactions=(
            "Read only while Full Auto Process is on. Not bound into the preview, so changing "
            "it does not invalidate a pending confirmation ID. With Moderate evidence the "
            "identity-only route keeps the file's album, which this rule may then hold. "
            "Singles as albums is the companion rule for singles, and a pending cover retry "
            "(Reviewed covers: retry alone) is exempt from the generic-sleeve hold."
        ),
        when_to_change=(
            "Turn it off only if your library deliberately files tracks under chart or DJ "
            "compilations and Full Auto may keep them there; otherwise keep it on and approve "
            "such albums in Review."
        ),
        safety=(
            "A reviewer's approval is written as it stands either way: the rule only adds "
            "holds, and a held track keeps its tags and name (its reviewed cover may still be "
            "embedded under Held tracks' covers)."
        ),
        example=(
            "A file on a chart compilation matches a studio album, but a proposed write would "
            "keep the compilation cover. With this on, the track waits in Review."
        ),
    ),
    "full_auto_single_album_proof": SettingDetails(
        decides=(
            "Whether Full Auto may write a single as a track's album automatically. A single "
            "is a release whose MusicBrainz release group is a Single, or a store album whose "
            "title ends in - Single or (Single); the rule applies when an automatic route "
            "would change the album to the candidate's single. Research proves that a single "
            "is the right album with its single-only marker: no album carries the song. Read "
            "by Full Auto on every interface."
        ),
        options=(
            on(
                "Without the single-only proof the track is held for Review "
                "(`manual_release_review`, requires attention, reason `single_as_album_unproven`) "
                "instead of being written; with it the single is written as the album. A file "
                "whose album already is that single is not affected.",
            ),
            off(
                "A single may be written as the album whenever the automatic evidence "
                "otherwise allows it.",
            ),
        ),
        default=(
            "On: a single is the right album only when no album carries the song, and without "
            "that proof Full Auto could write a single (for example Jerry Butler's 1972 single) "
            "as the album of a song an album also carries."
        ),
        interactions=(
            "Read only while Full Auto Process is on. Not bound into the preview, so changing "
            "it does not invalidate a pending confirmation ID. Independent of Compilation "
            "albums, which guards compilations the same way."
        ),
        when_to_change=(
            "Keep it on; turn it off only if your library files songs under their original "
            "singles by choice and research rarely finds the single-only proof for them."
        ),
        safety=(
            "A reviewer's approval of a single is written as it stands either way: the rule "
            "only adds holds, and a held track keeps its tags and name."
        ),
        example=(
            "Research finds a 1964 single but has no proof that no album carries the song. With "
            "this on, the proposed album change stays in Review."
        ),
    ),
}
