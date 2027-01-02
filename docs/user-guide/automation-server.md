# Working with the automation server

**[User guide](../user-guide.md)** · Previous: [Diagnostics and maintenance](diagnostics-and-maintenance.md) · Next: [The Assistant](the-assistant.md)

If the desktop says **Read-only**, a server may be saving changes to the same library.
You can keep looking through the library while it works. To make changes in the window,
let the server finish its current work and take over writing. You can hand writing back
to the server later.

The desktop and the [automation servers](../automation.md) share one database. Only one
can write at a time. This applies to the server for other programs (HTTP API), which the
window calls the **background server**, and the one for assistants (MCP). This chapter explains how to switch, restart a server safely and
let its current work finish while it stops taking new work. That last step is called
draining.

To connect an assistant such as Claude and see what you can ask it, read
[Using BeatNeat with AI](../ai-and-cli-examples.md) or search for *AI* in Help.

## See what is running

Run `beatneat tray` in a terminal to open **BeatNeat status**. You can also
[show the icon at sign-in](#choose-what-starts-when-you-sign-in). Windows can hide new icons.
Click the taskbar arrow and drag the BeatNeat icon next to the clock.

Click the icon for a panel showing the local server, who can change files, the current
job and how many jobs are waiting or paused. When the total is known, the bar shows
how much is done. The time left is an estimate. **Stop…** asks whether to pause work
and stop the server, wait for the job or keep running. Look under **More for the
background server** for Restart. On a Mac choose **Show status panel** from the menu.
The **Then** line names up to two waiting jobs and includes their counts when known.
The line shortens to fit. A screen reader can read both names in full.

Use **Pause** beside a job to pause it at a safe point. **Continue** uses the saved
position when the job supports it. **Cancel…** asks first and explains what stays.
Cancelling discards the saved position. A new start begins again. These buttons
control only the job you see. Stopping the server is a separate choice.

The buttons appear only when the local server can identify one job and accept
that choice. If the job needs a new preview or confirmation, open BeatNeat.
The icon and server must run the same version. If you cannot reach the server after an
update, choose **Close this icon…** and reopen it. If the server still runs the earlier
version, restart it using the program that started it.

Opening the panel or choosing **Check again** under **More status options** reads
the last recorded database backup, database size and space left on its disk.
The date tells you when BeatNeat recorded the backup. It cannot tell you whether
the backup is still there. **Open
backups** takes you to the backup controls in BeatNeat. You decide when to start one.
The panel also shows a waiting update and any local MusicBrainz copy you selected. **Only
watching** means BeatNeat has no permission to start or stop the copy.
Open **More for the MusicBrainz copy** and choose **Allow BeatNeat to start and
stop it…** to review that setting. You decide whether to allow it.
**Ready** means both lookup and search work. **Starting** means lookup works but
search has yet to answer. **Off** means lookup did not answer. You can stop a copy
you let BeatNeat control once the background server is stopped.

Choose **Health and logs** to open the **Health** tab. It puts problems first and
shows when it last checked the server. You can see who may change files, whether
startup checks need attention, how much disk space is free and when BeatNeat last
recorded a backup. If the server cannot answer, the window explains what to try.
An answer from Plex appears only when one is already on record, with its age.

Opening the window checks the data drive. **Check now** also tries the recovery
folder and saved music folders and can wake a sleeping drive. The window counts
the music folders it could reach and shows how many were still unchecked when
time ran out. It shows the music drive with the lowest percentage of space free
among those it could measure. A shared drive appears once. Checking does not
start a scan, change a file or mark a folder as missing.

**Getting low** is a reminder. By default it appears below 15 % free. Below 5 %,
the icon asks for attention. Make room before changing files. These levels follow
your cache warning and recovery free space settings. If the data drive has too
little room for another database backup, Health shows how much space the backup
needs, even if the percentage looks fine. Press `Esc` to close.

Choose **Logs** to see up to 500 recent diagnostic summaries, newest first. BeatNeat
reads them on this computer only when you open the tab. An exclamation mark
beside **Error** helps you spot failures. The summary names the job when BeatNeat
recognizes it. Search the summaries or filter by local day, kind or topic.
**Copy** copies just the summaries on screen.
Choose **Refresh** to read again, or **Follow new lines** to check every five seconds
until you leave the tab. **Open folder** shows the original files. Keep those private.

For help, choose **Make a report…** on the **Logs** tab. Read the full text before
you save it. It lists the BeatNeat and system versions, available health checks
and up to 500 recent summaries. It leaves out setting values.
The report includes summaries hidden by your filters. BeatNeat leaves out original
log lines, names of music and folders, keys and accounts.

Choose **Save the report…** and give the text file a new name in a local folder.
BeatNeat never replaces an existing file or sends the report. Choose **Cancel**
to close the preview without saving.

Run `beatneat tray` again to open the panel from the keyboard. Use `Tab` to move,
`Space` to choose and `Esc` to dismiss a question or close the panel. The server keeps
running. Without a tray the command opens a status window with the same server controls.

Right-click the icon for the menu shown below. Use the Up and Down arrow keys to
move, `Enter` to choose and `Esc` to close it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/status-icon-midnight.png">
  <img src="../images/status-icon-daylight.png" alt="BeatNeat status shows 3,600 of 6,000 files verified, 60% complete, with Stop server selected and Restart server directly below it." width="340">
</picture>

<sub>The server is verifying a manifest. It estimates two minutes left, with one job waiting.</sub>

The menu shows the current job and its progress. If the desktop or another program
controls changes to the library, the menu tells you. Choose **Check again** to refresh.
**Open BeatNeat** opens the desktop. **Open Review in the browser** appears when
browser Review is on. **Quiet until I close this icon** silences the icon's notifications.

The icon follows your taskbar colours on Windows. An open ring means the server is
starting, an open square means it is stopping and a filled square means it stopped.
The bar under the mark fills in eight steps as work progresses. An exclamation mark
asks you to check BeatNeat. A cross means the server stopped unexpectedly. An up
arrow means an update is waiting. Hover over the icon to read the current status.

### Stop or restart safely

Choose **Start server** when the server is stopped. Stop and Restart are available
only when BeatNeat can verify the local server for this account and installation.
They disappear while the server starts, stops or waits for an update.

| How the server started | How to stop or restart it |
|---|---|
| From the icon, `beatneat start` or a verified sign-in entry | Choose **Stop server** or **Restart server**. Leave the icon open until the restart finishes. |
| From the desktop | Choose **Stop server**. Use **Start server** once it stops. |
| With `beatneat automation api` in a terminal | Choose **Stop server**. Run the original command to start it again. |
| From Task Scheduler | Use Task Scheduler to control it. |

An idle server stops or restarts without asking. When a file is being written or a
job is running or waiting, **Stop server…** and **Restart server…** ask when to act.
The server finishes the file in progress before stopping.

- **Pause work and stop** or **Pause work and restart** pauses jobs at the next safe
  point. Jobs that cannot pause finish first. On startup the server continues eligible
  jobs it paused. Jobs you paused yourself stay paused.
- **Stop after this job** or **Restart after this job** lets the work finish.
- **Keep running** is selected by default. Press `Esc` to leave the server running.
  If you already asked to stop, **Keep running** remains in the menu while the server
  can still cancel that request.

To close the icon and leave the server running, choose **Close this icon…** and then
**Close status**. If the server changes while **Stop server and close** is open,
check its status and choose again.

Before you update, repair or roll back BeatNeat, stop the server and wait for
**Server stopped**. Then choose **Close this icon…**. Once setup finishes, open
status from the active version.

### Choose what starts when you sign in

Open **Settings > Updates and diagnostics > Diagnostics and maintenance > BeatNeat at
sign-in** in an installed copy. Guided setup also offers **Shortcuts and sign-in start**.
Choose **Use BeatNeat with AI apps, scripts or the browser Review** to see the two choices.

| Show the icon | Start the server | At the next sign-in |
|---|---|---|
| Off | Off | Neither starts. |
| Off | On | The server runs in the background. |
| On | Off | The icon shows status. You can start the server from its menu. |
| On | On | The icon checks for a running server before starting one. |

New installations leave the first question unchecked. When you opt in, the icon starts
checked and the server stays unchecked. Updates leave existing choices alone. On a shared
Windows computer these choices belong to your account. If setup already starts the server
for everyone, you can choose the icon and an administrator manages the shared start.
Each person can turn off their choices before an all-users uninstall.

If the icon asks you to open BeatNeat first after an update, open the desktop app and answer
the backup question before starting the server. When you uninstall a personal copy with
administrator rights, BeatNeat leaves sign-in choices alone. If BeatNeat finds an entry or
cannot check it, the uninstaller tells you it was kept. Check Startup apps in Windows.

For scripts, see [Local server controls](../automation/servers-clients-and-runs.md#local-server-controls).

### Watch a local MusicBrainz copy

First set up your [MusicBrainz mirror](providers-and-accounts.md#musicbrainz-mirror-how-to).
In **Settings > Updates and diagnostics > Diagnostics and maintenance**, open
**MusicBrainz in BeatNeat status**. Enter a loopback address such as `http://localhost:5000`.
This choice is personal. It leaves the research address and public fallback settings alone.

Choose **Check again** in BeatNeat status. Once you select a local copy,
**MusicBrainz on this computer** appears in the menu and status window. Use
**MusicBrainz settings** there to change or remove the selection.

**Address only** checks lookup and search without starting anything. The menu shows
when it last checked. Search can still be warming up for the first ten minutes after
lookup answers. Choose **Check MusicBrainz again** to retry. The checks never go to
the public service. A working lookup cannot tell you the age of the copied database.

To let the icon start and stop an existing copy, choose how it runs.

- For **WSL service**, enter the distribution and one systemd unit ending in
  `.service`. Stopping the unit leaves the distribution running.
- For **Docker Compose**, enter the local project name, service names in start order
  separated by commas, and the absolute path to the local Compose file. Each named
  service needs one existing container. BeatNeat never builds or pulls an image,
  creates a container or removes a volume.

Select **Allow BeatNeat status to start and stop this copy** and review the target.
Once you approve, the icon can start the copy before starting the server and stop it
after confirming the server has exited. Restarting the server leaves the copy running.
Changing the target requires fresh approval. Use **Forget permission** to return to
watching, or clear the address under **Address only** to stop watching.

<!-- diagram:writer-lease:begin (generated by scripts/docs_diagrams.py) -->

```mermaid
stateDiagram-v2
  state "Read-only" as ReadOnly
  state "Taking over" as TakingOver
  [*] --> Writable: nothing else holds the lease
  [*] --> ReadOnly: a server or another window holds it
  ReadOnly --> TakingOver: Take over writing…
  TakingOver --> ReadOnly: Stop, or the server cannot be drained
  TakingOver --> Recovering: the server has exited
  ReadOnly --> Recovering: holder stopped, then your next change
  Recovering --> Writable: startup recovery finished
  Writable --> [*]: window closed (a server takes over about 20 s later)
  Writable --> ReadOnly: Hand writing to the server…
```

<!-- diagram:writer-lease:end -->

## One writer at a time

- The desktop takes the database writer lease that the automation API and MCP servers use. When
  nothing else holds it, the desktop takes it at start, runs its startup recovery and keeps it until
  you close the window.
- An automation server started meanwhile is read-only: its writes answer HTTP 503
  `writer_lease_unavailable`, naming the desktop app. It takes over about 20 seconds after you close
  the desktop, or at once when you hand writing to it
  (see [Handing writing to the server](#handing-writing-to-the-server)).
- A scheduled database restore is not applied while another process holds the lease (it would
  replace the database under that process); it stays scheduled for a start when nothing else
  writes.

## While the app is being updated

When the automation server is draining or restarting for an update, the desktop waits on the
startup screen and leaves the database alone. It continues when the server is ready. If the
installed files changed while the desktop was starting or already open, it asks you to close
and reopen BeatNeat. Closing lets any active work finish or stop at its safe point.

During the wait, the guided installer can check the database and make a rollback backup.
It opens the source database read-only for these checks. The installer publishes the package
identity after it syncs the environment. For a server
deployed from an editable checkout, publish the identity after the checkout has reached its
intended commit and the frozen sync succeeds. Run these commands in the checkout while the
server is drained, before starting its replacement:

```bash
commit="$(git rev-parse --verify HEAD)" &&
uv sync --frozen &&
uv run --no-sync --no-env-file python -I -m beatneat.installation_stamp --commit "$commit"
```

Use the same extras that the server already has when running the sync.

## When the window opens read-only

When a server (or another desktop window) writes, the window opens read-only:

- A notice names the process (see [Needs you and notices](the-desktop-app.md#needs-you-and-notices)):
  Home lists it, and the **Needs you** button in the other workspaces' title rows opens it. The
  title ends with "— Read-only" and the top bar shows a **Read-only** chip whose tooltip names
  the holder. Dismiss the notice if you only want to browse: the chip and the title stay.
- You can browse, search, play and read everything. When the local background server holds
  the lease and publishes a full-access connection, **Check again**, track and folder **Plex Sync**,
  and the shared five-step tools can use it for their previews, confirmed Apply and Undo. The
  status and banner say **Running on the background server**. The desktop leaves the lease with
  the server.
- Plex Sync shows the server run's progress. If you pause it, **Continue** compares the tracks
  again and asks you to confirm the new preview. No request that Plex already accepted is recalled.
- **Full Auto Process** shows the exact track and companion paths the verified server can move
  or copy. The server starts only after that preview is accepted. Pause holds the operation
  at a safe boundary and keeps its progress; Cancel (it asks first) ends it there. Continue previews
  what remains in the same run and asks again about any companion moves. A changed writer requires a
  fresh start from Activity or Library.
- **Identify, Deep research and Process to approval** from Library's track menu run on the
  verified server. Every paused one is kept with its run, so it survives a restart, also when you
  start another track job meanwhile:
  - the track menu lists each, newest first, as Home's Running and next does: **Continue
    identifying tracks (1 of 4 tracks)…** and **Cancel identifying tracks (1 of 4 tracks)…**;
    the activity strip shows them paused;
  - **Continue** goes on with that same run; starting the same job on the same tracks again asks
    **Continue from N of M** or **Start over** (which cancels that paused run first); the same
    job on other tracks starts fresh and leaves the paused one paused;
  - **Cancel…** asks first, then cancels the run on the server;
  - a run that is no longer paused there (continued from Home, cancelled, finished, or a server
    that no longer holds the writer) is forgotten, and the status line says why.
  - Cancel and Start over end only the pause the menu knows. If another window or Home
    continued the run meanwhile, nothing is cancelled and Start over starts nothing. If it
    paused again further on, the entry shows the new count; choose again.
  - A Cancel counts only once the server confirms it. Without the writer, when the server can't
    be reached, or while another Cancel is on its way, the job stays paused and the status line
    says so. A Cancel asked while a Pause is on its way still reaches the paused run.
- **Sound workshop**, also for Format conversion, checks, writes and undoes on the same verified
  server. The page shows how far it is, with Pause and Cancel.
- **Repair truncated frames** in Library, its track menu or Tools shows the exact selected files
  that can be repaired and asks before sending the change to the same verified server. Use the
  repair's **Undo** in Activity to restore the original bytes.
- **Full decode check** reads findings and saves new verification results through the verified
  server. **Pause**, **Continue** and **Cancel** control the same saved run. If the writer changes,
  check Activity before starting again.
- **Take audio from a backup copy** in Full decode check and Unreadable files compares the copies
  on the verified server. Confirmed replacement stays with that writer. Both count their files, and
  **Cancel** ends either. Use the repair's **Undo** in Activity to restore the original file.
- **Undo** in Activity is a job on the verified server, however long it takes. **Cancel** ends it
  between two songs or pictures. The Undo of one change can be cancelled only while it waits for its
  turn. If the server stops answering, look in Activity before you try again.
- **Playlists** in Tools reads, checks and changes playlists on the verified server.
- **Build** on that page and **Plex playlists** in the track menus use it for saved recipes,
  the confirmed change and Undo. The preview beside the rules reads with this window. The track
  menus open with the selected tracks.
- **Plex music sidecars** in Tools reads the folder with this window and sends the confirmed write
  and Undo to the verified server. Undo also works from Activity or the sidecar details opened
  from that row's menu.
- **Settle this** in Activity compares the local files after an interrupted NFO, artist picture
  or album cover change. The same writer verifies your choice. If the writer changes, open
  the comparison again. You can undo a restore through the verified writer.
- **Media servers** in Tools, or its entry in Activity, uses the verified writer to preview the selected
  receipts and send refresh requests within the configured server mappings.
- **Write a cover** in Tools, Library and Review can send an exact preview, confirmed JPEG or
  PNG cover and receipt Undo to the verified server. Enter a scanned track's path in Tools,
  then choose and review the file. Folder artwork can use a reviewed image file the same way.
  Embedded and discovered choices use the desktop writer.
- **Audio leveling** and **BPM and key** use the verified server for preview and confirmed
  changes.
- **Mood** in Tools uses the verified writer's local model and saved settings. Install the
  optional mood add-on and turn on local mood analysis in Settings. **Pause**, **Continue**
  and **Cancel** control the server measurement. Each track has its own preview, confirmation
  and **Undo tag changes**.
- When an MCP server or another desktop window holds the lease, the desktop stays read-only.
- Startup recovery is left to that process, which recovers interrupted work whenever it takes the
  lease, so the desktop never marks the server's running research or its Apply in flight as
  interrupted.
- **After that process stops**, the next change you make takes the lease. The chip says
  **Recovering** while startup recovery runs (changes are refused until it has finished, usually a
  few seconds), then disappears and the window accepts changes.
- An idle window never takes the lease by itself, so a server restarted for an upgrade gets it back.
- A read-only window cannot save settings. Change them in a window that holds the lease, or through
  the server (`beatneat automation call settings.update`). A window uses the setting values it
  loaded when it started.
- **Keys are the exception.** A read-only window stores and clears keys in Windows Credential
  Manager, which needs no lease, and shows the new state at once. A reference a key needs in
  Settings is saved through the server when it holds the lease.
  [Keys in a read-only window](providers-and-accounts.md#keys-in-a-read-only-window)
- **Approve and apply now** in Review asks you to confirm the exact approval, then opens a
  separate Apply preview from the same verified writer. Cancelling Apply keeps the approval and
  leaves the files as they were. A changed proposal, file or writer requires a fresh preview.
  Several selected tracks use each proposal as shown. Select one track to review its Keep choices.
- To include a picture, [save your cover choice in Review](review-and-apply.md#deciding-and-applying)
  through the server. Check the pictures listed in the Apply confirmation. The server
  writes each approved cover after the tags. Activity can undo both together. If you select a
  different picture, approve it first.
- **Approve all** saves up to 500 approvals at a time. If you stop, the current
  group finishes. Open **Approve all** again to preview the rest. A preview
  expires after ten minutes or when the server restarts.
- If the server needs an update to run a Review action, the window tells you before asking
  for confirmation. You can keep reviewing and apply later from a window that holds writing.
- If a connection drops or the server reports an internal error while starting a Review job,
  the window checks the original request ID. It never resends the confirmed change.
- Single, bulk and album Apply previews work even when the desktop or another server holds
  the writing role. A preview can save a match in the Library if it already has that role.
  Otherwise Apply checks the recording again. The command line, HTTP API and MCP use the
  same check. A single refusal returns
  `source_changed` in `write_refusal` (HTTP 409). A bulk preview lists it in `refused` if at
  least two files remain. A refused track stops an album preview.
- **Apply** and **Bulk Apply** keep the backup choice shown in the confirmation, even if
  another window changes Settings while you decide. With a full backup, Activity can put the
  original back. With database history only, it restores the song from its saved old tags.
- If you switch **Full file backup** on while a confirmed Apply still waits or runs, the original
  is kept too. It is released only when neither the confirmation nor the current setting keeps it.
- After a batch stops, the covers of the files it kept wait for **Write them now…** in
  Activity and keep the backup protection you confirmed.
- When the server can verify that writing never began, Activity shows **Did not run** and
  how to try again. If the result is unknown, check Activity before you retry. A second window
  that submits a confirmation already used for an Apply sees why it cannot run again.

## When an action needs writing

While another program writes, a click that changes songs or a media server asks first who shall
make the change. Nothing starts before your answer. Some actions run only in this window, for
example Genres, writing loudness tags or a removal in Fingerprint look-alikes. Others, for example
**Approve & Apply**, can also run on the background server. One box opens:

- It says why the action is blocked and which program writes now, for example "The background
  server (process 4242) writes it now, so this window only reads."
- Before it opens, the window reads what the server is doing. The box names that work and what
  switching does to the server.
- It asks **Switch this window to writing?**
  - When the server has no work in flight: **Yes** takes over writing at once.
  - When it has work in flight: **Switch when the server is idle** (recommended) lets it finish
    first. **Switch now** stops it at once; a batch between two of its steps is left half done
    (recoverable).
  - **Let the server do it** appears when the background server can make the change. It then
    makes this change and the later ones, and the box does not ask again until this window has
    written. A change can wait there for other work; the activity strip names that work.
  - **No** is the default. It changes nothing, and the window stays read-only.
- Once this window writes, the action you clicked continues by itself. It checks everything
  again and asks its own questions, such as the Apply confirmation.
- If this window can't take writing over (an AI app's helper or another BeatNeat window writes,
  the server runs on another computer, or its status can't be read), the box says who writes
  and how to free writing. It has only **OK**, or **Let the server do it** and **No**.

The action continues only on what you clicked:

- If you selected other rows, or closed the window you clicked in, while this window took
  over, nothing starts. The status line says to click again.
- If you click a second action during the take-over, only your last click continues. The
  status line and the progress window say which.
- If the take-over ends without writing here, the status line says that the action did not
  start.

Buttons and menu items that are blocked only because the window is read-only stay clickable.
Their tooltip says why; a click asks as above. Anything blocked for another reason (Safe Mode,
a running job) stays unavailable.

These tools open while the window is read-only and show their results: **Fingerprint
look-alikes**, **Read cover facts**, **Loudness tags**, **Check matched tracks against
MusicBrainz** and **Research**. Only their buttons that write wait, and ask as above. Read cover
facts, the MusicBrainz check and Research run on the server when it writes and answers.

These tools also open while the window is read-only (0.9.8): **Integrity check**, **Trim song
starts and ends**, **Repair files**, **Audio leveling**, **BPM and key**, **Mood**, **Format
conversion**, **Genres** and **Write a cover**. Their check, measure, preview, write and Undo
buttons ask as above. Those that run on the server run there when it writes and answers.

## Taking over writing from the server

The **Read-only** chip, the notice in **Needs you** and **Who writes** in
**Settings > Automation > Automation access** offer the same action.

- If the server on this computer has not answered, choose **Check the server**. This only
  reads its status. If the window cannot verify the reply, check that the server is running
  on this computer and try again, or keep reading here.
- If an AI app’s helper is making changes, close the AI app that started it or keep reading
  here. If another BeatNeat window is making changes, close that window or work there.
  The chip explains who is writing. There is no takeover button in either case.
- If the server runs on another computer, you can stop it there.

When the local server answers, you can take over writing in a separate step.

1. Click the **Read-only** chip and choose **Take over writing…**.
2. Before it asks anything, the window reads what the server is doing, and the confirmation lists
   it: what runs now ("Writing now: …") and the last operation that finished, with times. It names
   the server and says what happens:
   - the server refuses new writes at once (scheduled drivers and other sessions that write through
     it are refused);
   - a batch it is already running finishes first, which can take many minutes;
   - then the server exits and stays stopped while this window writes; **when this window closes
     it starts the server again** (with **After a take-over, on close** set to
     **Leave it stopped**, it stays stopped until you start it again with
     `beatneat automation api`).
3. Choose how to ask:
   - **Wait until idle, then take over** (recommended) asks the server to drain only after it has
     run nothing for the **Take-over idle time**, so a batch that another session runs step by step
     (approve, Full Auto, verify) is not cut between its steps. It gives up after 30 minutes and
     asks nothing.
   - **Drain now** asks at once.
   - **Cancel** asks nothing of the server.
4. A small window follows the take-over: **Drain now** there stops waiting for idle, and **Stop**
   ends the take-over (before the drain request, nothing has been asked of the server).
5. While the server drains, the chip says **Taking over…** and the status line shows what is still
   running. **Stop waiting for the server** in the chip's menu stops waiting (the server keeps
   draining and exits when its batch ends).
6. Once the server has exited, the window takes the lease, runs startup recovery (**Recovering**)
   and then accepts changes. Settings the server saved while the window was read-only (from the
   browser, an agent or another tool) now show in Settings; an edit you had not saved yet stays
   unsaved. Each later save changes only the settings you changed, so it never puts the server's
   settings back.
7. By default, closing the window restarts the server with the same program and arguments,
   in the same folder. It appends output to the same log and uses the same API token so
   the programs that use the server keep working. The server takes the lease
   about 20 seconds after the window has released it. If the start fails (the program or folder is
   gone, or the server exits at once), the next time BeatNeat starts a banner says so and shows
   the command to start it. A server of an older version does not say how it was started: the
   closing window then tells you how to start it.
   - The status line says **Closing: handing writing back to the background server…** at once.
     The window then closes without waiting for the server's start, which goes on in the
     background.
8. To give writing back without closing the window, use **Give writing back** (see below).

The window stays read-only and says why when it cannot read the server's status (it then asks
nothing), cannot find the server (the server publishes `automation-api.json` when its token file is
enabled), the server does not answer or refuses the token, the file belongs to another server, or
the server has not exited within the **Take-over exit wait**. When another desktop window or the
automation MCP server holds the lease, there is nothing to drain from here: the window says how to
stop that process instead.

**Let the server continue (cancel the drain).** After a drain that has not ended within the exit
wait, or after **Stop waiting for the server**, the server keeps draining. The "Still read-only"
banner then has a **Let the server continue (cancel the drain)** button (Dismiss asks nothing), so
the server can accept writes again without a terminal (`beatneat automation drain --cancel`
does the same). The window first checks that the server answering is still the one holding the
lease (otherwise it asks nothing), then asks it to cancel its drain and shows the answer in a
banner:

- **The server accepts writes again**: the window stays read-only; **Take over writing…** asks again
  later.
- **The server was not draining**: its drain was already cancelled.
- **The server is already exiting**: its batch had finished and it has started to exit, so the
  drain can no longer be cancelled. The next change you make then takes the lease (startup recovery
  first), and the server stays stopped until you start it again.
- **Drain not cancelled** means the server refused the request or could not confirm its state.
  Older servers can also show this warning while exiting. The window stays read-only.

**Ok** (Enter, Escape) closes the notice without asking anything.

| Setting (Settings > Automation > Automation access) | Key | Default |
|---|---|---|
| After a take-over, on close | `restart_drained_server_on_close` | Start the server again (this computer's; not in profiles) |
| **Take-over idle time** | `desktop_takeover_idle_seconds` | 120 s (10-900 s): how long the server must have run nothing before *Wait until idle* asks it to drain; the wait still gives up after 30 minutes |
| **Take-over exit wait** | `desktop_takeover_wait_minutes` | 60 minutes (1-1440): how long the window waits for the drained server to exit |

These settings stay on this computer. Settings profiles neither export nor import them.

### Giving writing back

After **Take over writing…**, the background server is stopped. While it is, the top bar shows
**Writing here**, and its menu (and **Who writes** in Settings > Automation > Automation access)
offers **Give writing back**.

1. Choose **Give writing back**. The confirmation says what happens; **Cancel** changes
   nothing.
2. If something still runs in this window, the window names it and offers to wait for it, as
   for [Handing writing to the server](#handing-writing-to-the-server).
3. A small window shows each step:
   - **Starting the background server…**: BeatNeat starts it again the same way it does when
     this window closes (same program, folder, log and token).
   - **Waiting for the background server to answer…**: up to 90 seconds.
     **Cancel** stops waiting; this window keeps writing.
   - Then the hand-over: once nothing runs here, this window lets go of writing and the server
     takes it. A background read of BPM, key and mood tags pauses after the files it is
     reading, and the server continues it.
4. A banner says how it ended. **The server is writing now** means it worked: this window is
   read-only, and **Take over writing…** brings writing back.

If the server can't be started, or has not answered in time, the window keeps writing and says
why. A server that started but answers later is offered with **Hand writing to the server…**.

### Keep the automation server stopped

BeatNeat needs the library to itself at startup to move it or let you choose between
two libraries. If a move stops because the server is running, choose **Try again at the
next start**. This opens the desktop now and saves the question for later.

1. Click **Read-only** in the top bar. Choose **Check the server** if offered.
   When the server on this computer answers, choose **Take over writing…**. Check what
   the server is doing, choose **Wait until idle, then take over** and wait for the
   desktop to finish recovery. If the server runs elsewhere, stop it there.
2. In **Settings > Automation > Automation access > Advanced**, set **After a take-over,
   on close** to **Leave it stopped**. If you changed it, review the changes and click **Save**.
3. Close other apps using the library and close BeatNeat. If the server starts at sign-in,
   stay signed in. Open just the desktop, skipping any shortcut that starts both.
4. Answer the library question. To restore the previous behavior for this library, choose
   **Start the server again** in the same setting and click **Save**. Restart the server
   the way you normally do.

If the desktop cannot take over, stop the server on the computer where it runs.
If you use the command line, `beatneat automation drain` lets the current batch
finish and waits for the server to exit. Then open only the desktop.

<a id="closing-during-a-server-job"></a>
## Closing the window during a server job

A long job this window started or continued on the automation server can go on without the
window. Examples include Review's Bulk Apply and Undo, fingerprinting or identification from
a track's menu, Full Auto, a removal, Plex sync, a tool's batch and a run you continued from Home.

**When you close the window during a server job** (Settings > Automation > Automation access)
decides what happens to such a job when you close the window:

- **Keep it running on the server** (the default for now): the job finishes on the server. Home
  and Activity show its result the next time you open BeatNeat.
- **Pause it**: the window asks the server to pause the job at its next safe point. Its progress
  is kept. Continue picks it up from Home's Running and next, the activity strip or the job's own
  Start, which offers to continue from where it paused or to start over.

Some things never change, whatever you choose:

- A job that runs in the window itself (a scan, a conversion, a cover look-up, a Duplicates
  comparison, or fingerprinting while this window writes) always pauses when you close the
  window, and keeps its progress on disk.
- A server job that can't hold part-way keeps running either way.
- A job another window or program started on the server is never touched.
- Closing waits at most a few seconds for the server's answer.

| Setting (Settings > Automation > Automation access) | Key | Default |
|---|---|---|
| When you close the window during a server job | `server_job_on_window_close` | Keep it running on the server (in settings profiles) |

## Handing writing to the server

When this window writes and you start an automation API server beside it, the server runs
read-only. You can let the server write instead, without closing the window.

The window looks for such a server every 30 seconds. When one runs on this computer and answers,
the top bar shows a **Writing here** chip.

1. Click **Writing here** and choose **Hand writing to the server…**. The **Who writes** row in
   Settings > Automation > Automation access has the same button, next to the take-over
   times.
2. The confirmation says what happens. **Cancel** changes nothing.
3. If something still runs in this window (a scan, Full Auto, a write, an Undo, or queued Review
   Applies and Plex updates), the window names it and offers:
   - **Wait, then hand over**: a small window shows what it waits for. Pause the work in the
     activity strip to hand over sooner. **Cancel** there changes nothing.
   - **Cancel**: nothing changes.
4. Once nothing runs here, the window saves the interface positions that wait for their delay and
   starts no new change. A background read of BPM, key and mood tags pauses first, after the
   files it is reading; the server continues it. The window lets go of writing and asks the
   server to take it at once.
5. The window checks that the server writes now. The server checks for interrupted work first,
   so its first change can wait a moment.

Afterwards the window is read-only, and the top bar shows the **Read-only** chip. Changes that can
run on the server go through it, as in any window opened beside a running server. **Take over
writing…** brings writing back to this window.

If something goes wrong, the window says so plainly:

- **This window is writing again**: the server did not take writing within 30 seconds (it did
  not answer, refused, or is an older version). The window took writing back, after its check for
  interrupted work. The server stays read-only.
- **Another process is writing**: another process took writing first, for example the MCP server.
  The window names it and stays read-only.
- **Nothing is writing now**: neither the server nor the window could take writing (the database
  did not answer). The server takes writing by itself within about 20 seconds, and the next change
  you make here takes it back.

Closing the window waits for a hand-over that has started; it takes at most about a minute.

Automation clients can do the server's part themselves: `system.take_writing` (or
`beatneat automation take-writing`) makes a read-only server the writer at once when no other
process writes. It never takes writing from a running window.

## Restarting and draining the server

- **Recovery whenever it takes the lease.** A server recovers interrupted writes whenever it takes
  the database writer lease, also when it started while the previous process was still exiting, and
  refuses writes until recovery has finished. A client then gets HTTP 503 with
  `writer_lease_unavailable`, `writer_recovering` or `writer_draining` and a `Retry-After`, never a
  500. `GET /v1/status/busy` shows `writer.state` and `ready.writes`.
- **Upgrading.** Run `beatneat automation drain`: new writes are refused at once, the batch in
  flight finishes and returns its result, the server exits, and you start the new version.
  `--no-exit` keeps it running with writes refused until `automation drain --cancel`.
- **Runs a drain paused** (`operation_runs_resume_after_restart`, *Continue them when the server is
  back*). After `beatneat automation drain --stop-runs` (a tranche job pauses between two
  tracks), the restarted API server resumes those runs by itself once it accepts writes. Runs bound
  to a preview stay paused, and *Leave them paused* waits for `automation runs resume <run_id>`.
- **Storage outages.** A run whose storage stops answering waits **Unreachable storage wait**
  (`source_outage_wait_seconds`, 120 s), then pauses; **Runs paused by an outage**
  (`operation_runs_resume_after_outage`) resumes it once every volume it waited for answers again,
  or leaves it paused for `automation runs resume`.
- **Faster starts.** The whole-database foreign-key check runs only after a migration
  (`automation api --foreign-key-check` asks for it), and startup recovery skips the
  recovery-required entries it already judged while nothing about them changed. They stay listed in
  **Activity > All journal entries > Recovery attention**.

## Activity for automation clients

`history.activity` returns the rows the desktop's Activity shows, newest first, grouped the same way
(by transaction, batch, run and decision group): each row's `key`, `title`, `detail`, `at` and
`first_at` in UTC, `outcome`, `journal`, `operation_ids`, `count`, `writes_files`, `source`, the
Undo operation that reverses it (`undo_operation`, `undo_operation_id`), the approvals `review.unapprove`
can withdraw (`revoke_paths`) and up to 50 `tracks`. Arguments: `limit` (1 to 1,000 rows, 200 by
default), `filter` (`everything`, `file_changes`, `decisions`, `duplicates`, `plex`, `tools` or
`scans`) and `query` (words every row must contain). `history.activity.detail` with a row's `key`
returns its tracks (each with `changes`: the tags its write replaced, `before` and `after`) and the
verified steps of its journal. Both are read-only, on every interface:
`POST /v1/history/activity` and `/v1/history/activity/detail`, the MCP tools `history_activity`
and `history_activity_detail`, and `beatneat automation call history.activity`.

Use `beatneat automation call history.activity.detail` with the entry key to see
`undo_items` for individual changes, `undo_chunks` for remaining parts of a run,
`undo_albums` for album previews and `undo_unavailable` for files without a separate
Undo. Use the entry's own Undo for a whole batch. Pass an album's `operation_id`
to its listed preview. For Review, show `ready_count`, the refused files and
`left_out` before confirming `review.stopped_batch_undo.execute` with the same ID
and the preview's `confirmation_id`. For Rename, check `restored_paths` before
confirming `library.rename.undo` for that album.

## Recent changes for automation clients

`history.recent_changes` returns the rows Home's **Recent activity** shows, newest first and folded
the same way: one row per applied batch, writes of one kind within ten minutes as one row, an Undo
as a row of its own with the change it reversed marked undone. Each row has Home's title ("Wrote 12
tracks"), its kind, count and times, and the transaction it names when it is one. The row that the
latest Undo of its kind would reverse says so and names the operation that undoes it (`review.undo`,
`review.bulk_undo`, `artwork.undo` or `library.rename.undo`); that operation still takes the
transaction's id as its confirmation.

Reading the list changes nothing. It is on every interface: `POST /v1/history/recent-changes`, the
MCP tool `history_recent_changes` and `beatneat automation call history.recent_changes` (`limit`:
1 to 50 rows, 6 by default).

## Analytics for automation clients

`analytics.metrics` returns the figures [Analytics](the-desktop-app.md#analytics) shows: one tab's (`tab`, Overview by
default) or the named metrics', scoped by `filters` (`folders`, `genres`, `year_from`, `year_to`).
Each figure has its title, chart form, unit and rows, and each row its values, its share and where
its drill-down leads. `analytics.tracks` lists the tracks one bar stands for (the row's
`drill.facet` and the same filters), exactly the bar's count; `analytics.catalog` lists the tabs,
every metric and the figures left out with the reason, and with `filter_options` the folders,
genres (each in its most common spelling) and years the filters can choose, and the tracks with no
genre (`no_genre`; junk genres count as none). All three are read-only and on every interface:
`POST /v1/analytics/metrics`, `/catalog` and `/tracks`, the MCP tools `analytics_metrics`,
`analytics_catalog` and `analytics_tracks`, and `beatneat automation call analytics.metrics`.

## Automation access: tokens and the playback bridge

**Settings > Automation > Automation access**:

- The automation API server publishes its token (**API token file**,
  `automation_token_file_enabled`, on) and a playback-only token (**Playback token**,
  `automation_playback_token_enabled`, on) to files only your Windows account can read, with a
  connection file, so other programs on this PC can use the running server. The playback token may
  only play, stop, pause and resume tracks, read the player, link tracks to Plex and read status;
  anything else is refused.
- The token file locations (`automation_token_file`, `automation_playback_token_file`) default to
  the selected application folder, normally `%LOCALAPPDATA%\DanTheRealMan\BeatNeat` on Windows.
  Check the location in **Settings > Automation > Automation access**.
- The playback bridge (`beatneat automation mcp --client`, or
  `beatneat automation playback-bridge --install`) plays tracks through the running server and
  waits up to the **Bridge retry window** (`automation_client_retry_seconds`, 45 s) while the server
  restarts. The separate script reads the server connection file without opening a library.
  If it cannot tell which library to use, open the desktop to choose one, then start the server.
- **Play from the Claude app** saves `BeatNeat.mcpb`. Double-click it and choose **Install** in the
  Claude app, which then shows BeatNeat with its name, version and icon. Claude and your own pages
  there can play songs through the running server; they can't change your songs or your library.
  Save and install it again after a BeatNeat update to show the new version.
  [More about the extension](../automation/servers-clients-and-runs.md#the-extension-for-the-claude-app).
- The same group holds the take-over times (see
  [Taking over writing from the server](#taking-over-writing-from-the-server)).

## Research beside writes and background jobs

- **Research beside writes** (`research_lane_concurrent`, on): the automation server researches
  other tracks (Library processing, Deep Research) while it writes a Full Auto batch, never a track
  it is writing, so the next group is ready sooner. Off, research and writes take turns.
- **Research beside writes: held files** (`research_lane_conflict`, *Research the others*): a
  research call that names files a running write holds researches the others and lists the held ones
  (`skipped_lane_conflict`); a call whose every file is held is refused. Or the whole call is
  refused with HTTP 409 `lane_conflict`.
- **Run retention** (`operation_run_retention_days`, 30 days): how long the server keeps a finished
  background job (`beatneat automation runs`) with its per-track receipts and result.

**See also:** [Automation](../automation.md) · [The writer lease, drain and readiness](../data-safety.md#the-writer-lease-drain-and-readiness) · [Using BeatNeat with AI](../ai-and-cli-examples.md)

**[User guide](../user-guide.md)** · Previous: [Diagnostics and maintenance](diagnostics-and-maintenance.md) · Next: [The Assistant](the-assistant.md)
