# Other media servers

**[User guide](../user-guide.md)**

BeatNeat keeps JRiver Media Center and Kodi up to date when it renames, moves or rewrites
files. It can ask Jellyfin, Emby or Navidrome to read the files it has just written, and check
whether Lidarr is set to retag music in a shared folder. Each connection starts off and empty.

For songs with guests, see [which players read separate artist lists](review-and-apply.md#save-each-song-artist-separately).

## Set up a connection

1. Open **Settings > Plex and media servers > Other media servers** and choose the server you use.
2. Enter the server address, including any fixed reverse-proxy path. HTTPS verifies the server's
   certificate and hostname. An address without HTTPS works for this computer and your home
   network only, because the key or password travels readably there.
3. Add a folder mapping for each part of your library that the server shares. For Jellyfin, Emby
   and Lidarr, enter the absolute folder on this computer and the absolute folder as the server
   sees it. For Navidrome, enter your local folder, the server's numeric library ID and an
   optional folder relative to that library. An empty folder means the named library's root.
4. Enable the connection, store the server's credential and save. For Navidrome, use the
   player-key setup below. You can look up a numeric library ID with Navidrome's
   `getMusicFolders` endpoint. [OpenSubsonic library list](https://opensubsonic.github.io/docs/endpoints/getmusicfolders/)

The operating system's credential store keeps each credential for its server type and address.
After you change an address, store the credential for that address. The address, mappings and
Navidrome username stay on the current computer when you export or import a settings profile.
So do the JRiver connection, the Kodi devices and the trusted certificates. The JRiver and Kodi
choices (when their changes are sent, moved files, the copy of ratings and plays, the request
pace and Kodi's scan, rating, Clean and cover rows) travel in settings profiles.
See [Settings profiles](settings.md#settings-profiles).

## Connect Navidrome

Enable the Navidrome row to show its connection and folder fields.

1. In Navidrome, sign in as an administrator, open **Players & API keys** and create a player key.
   This needs Navidrome 0.65.0 or later.
2. In BeatNeat, enter the address and that account's username. Choose **Change…** to store the
   key, then save.
3. Choose **Check connection**. It checks the account, its scan permission and whether the scanner
   is idle, running or failed.

You can revoke the key in Navidrome at any time and store a new one here.
[Navidrome API keys and scan permissions](https://navidrome.org/docs/developers/subsonic-api/)

**You stored a password in 0.8.65 or earlier.** It goes on working, also with an older Navidrome.
**Check connection** says so. Store a player key when you can; from then on only the key is used.

**Your server uses its own certificate.** **Check connection** then shows **Show certificate…**.
Compare the fingerprint with the one on your server and choose **Trust this certificate**. Only
that exact certificate is accepted afterwards. It is listed under **Trusted certificate**, where
you can remove it.

If Navidrome already knew your library and you changed both a song's tags and its location
before connecting BeatNeat, its first scan can lose that song's plays, as any scan could.

**Save approved album covers as files** is off to start. Turn it on to include `cover.jpg` or
`cover.png` in a cover preview for a mapped folder that holds one verified album. An existing
cover file blocks creation. Undo can remove the exact file created by the confirmed write.
**Artist images** offers the [Navidrome artist picture](review-and-apply.md#artist-images) for
mapped artist folders.

## Map a folder for Jellyfin

1. Open **Settings > Plex and media servers > Other media servers**. Enter your Jellyfin address and choose
   **Folders…** in the Jellyfin row.
2. Choose **Add folder**. Enter `M:\Music` in **BeatNeat folder** and `/audio/music`
   in **Jellyfin folder**. Use your own paths and match the spelling on a case-sensitive server.
   Choose **OK** to keep the mapping.
3. Choose **Change…** to store the credential for that address. Check **Enabled**, then
   save the settings.

After a supported write to `M:\Music\Albums\Song.mp3`, BeatNeat asks Jellyfin to update
`/audio/music/Albums/Song.mp3`. If you also map `M:\Music\Jazz` to `/audio/jazz`, a file
under that folder uses the more specific mapping. Check Jellyfin for scan progress.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/media-servers-folders-midnight.png">
  <img src="../images/media-servers-folders-daylight.png" alt="Jellyfin folder editor mapping the Music and Jazz folders to their paths on the server." width="900">
</picture>

## Before a song moves or its tags change

For each enabled Jellyfin or Emby connection, the preview counts affected songs in
the folders you mapped. If you haven't mapped any folders for that server, the
warning covers all affected songs. It names the server and tells you what you could lose.

| What you change | Jellyfin | Emby |
| --- | --- | --- |
| Move or rename a song, even by changing capital letters | Playlist entries | Playlist entries |
| Change the title, album, album artist, track number or disc number in place | No loss seen in tests | Play counts and favourites |
| Change those tags and move the song together | Playlist entries, play counts and favourites | Playlist entries, play counts and favourites |

Changing just a genre or a cover leaves those details alone. Replacing an original
with a converted file at a new path counts as a move. Exporting a copy leaves the
original in place. Server versions and settings can affect the result.

- In Review, use [Keep current path and filename](review-and-apply.md#keep-current-choices)
  for tags and covers only. Check the new preview before you apply. An Emby warning
  can still appear when you change a song's tags.
- With **Apply changes immediately** on, the desktop asks the first time each risk
  comes up for each server. After you confirm it, the result message repeats the
  warning for later changes until you close BeatNeat. Other checks still apply.
- Open **Settings > Automation > Full Auto** and find **When a change would lose
  history in Jellyfin or Emby**. **Ask me in Review** leaves possible moves for
  you to check. For Emby, Full Auto also checks tag changes after research and
  before approval. Other songs can continue. **Change anyway** accepts these risks
  on this computer. A settings profile cannot carry that choice to another computer.

After Undo, a server scan can bring back play counts and favourites, but you still
need to put the songs back in the playlists.

**Jellyfin still shows old details?** In a test with Jellyfin 12.4, a song whose tags changed
in place showed only its new title. The album, artist, numbers and genre stayed old. In Jellyfin,
open the album's menu, choose **Refresh metadata**, then **Replace all metadata**. In the test this
showed the new details and kept play counts, favourites and playlists. It can also replace details you
edited in Jellyfin itself. A song that moved shows all its new tags.

## What the servers refresh

| Server | What BeatNeat requests |
| --- | --- |
| Jellyfin and Emby | File notifications for the exact mapped create, modify or remove events. The server decides which folders it scans from those notifications. |
| Navidrome | One quick scan of everything, a few seconds after the last write. It can be a move, new tags or an Undo. |

BeatNeat sends Jellyfin and Emby the server's file paths and the types of change. An accepted
notification tells you the server received the request. Check the server for scan progress.
[Jellyfin library notification](https://kotlin-sdk.jellyfin.org/dokka/jellyfin-api/org.jellyfin.sdk.api.operations/-library-api/post-updated-media.html),
[Emby library notification](https://dev.emby.media/reference/RestAPI/LibraryService/postLibraryMediaUpdated.html)

Navidrome scans its whole library quickly, so BeatNeat asks for that instead of single
folders. Many writes in a row share one scan. It starts about 15 seconds after the last write, and
after 3 minutes at the latest while writes go on. After an Undo that puts a file's old date back,
the folder is read once more in full, because a quick scan would skip it.

BeatNeat waits until Navidrome is idle and checks afterwards that a new scan has finished.
Writing or undoing an album picture also counts. After an interrupted folder change,
restoring the earlier file or undoing that restoration counts too. Keeping the current
file leaves it untouched and needs no scan.
Until then the changes count as waiting:

- The Navidrome row in Settings says how many changes Navidrome hasn't read yet, and why.
- Home shows Navidrome when it doesn't answer, needs attention or reports a scan problem.
- **Scan now** in the Navidrome row asks at once. You don't need it normally.

If Navidrome doesn't answer, BeatNeat asks again by itself, also after a restart. Nothing has
to be sent by hand. [Navidrome scans](https://navidrome.org/docs/developers/subsonic-api/#library-scanning)

### Editing a song you just moved

If Navidrome hasn't read a move, changing the song's title, album, date or track number
can cost it its plays, rating and playlist places. BeatNeat shows which songs are waiting
before you confirm the edit.

- Choose **Wait** to give Navidrome up to two minutes. If it cannot finish or you stop
  the wait, the whole group stays unchanged. Your approvals stay in Review.
- Choose **Leave these songs out** to review just the other songs. Check the smaller
  selection and confirm it. For a CSV import, preview a file without the waiting songs.
- **Write now** lets you review the affected songs again. Confirm only if you're willing
  to lose their plays in Navidrome. This choice applies only to that write.

If the server is offline, reconnect it and try again after the scan. Full Auto leaves
affected songs for its next run. For a credit or MusicBrainz repair that changes the
song's identity, wait for the scan and preview the repair again. You can still edit
genres, pictures, ratings and lyrics while the move waits.

### New tags first, then the move

Navidrome starts a song at zero plays when its tags and its place both change between two scans.
When Navidrome is on, Apply handles files in a mapped folder in this order.

1. The new tags are written where the file is.
2. Navidrome scans and reads them.
3. The file moves to the place the confirmation showed.

This order helps preserve plays, ratings and playlist places. A batch, an album and a Full Auto
run each share one scan. Activity shows the tags and the move as two rows.

If you stop before the move starts, the new tags stay in the original location. A changed
song, an unconfirmed companion file or a playlist edit can also hold up the move. Check the
files, then use **Review > More > Rename only…** to review the changes together.

Choose **Undo** in Review or on the tag change in Activity. BeatNeat checks the backups
and puts the song back under its old name in its old folder before restoring the tags.
If restoring the old tags would change how Navidrome recognises a song, Undo contacts
Navidrome before moving anything back. Undoing a genre edit alone doesn't need a scan.

If Navidrome doesn't answer at the start, the files and tags stay as they are. Try **Undo**
again when it answers. Only choose **Write now** if you're willing to lose plays for these songs.

If Navidrome stops answering after the files are back in their old places, the new tags stay.
When you see **Undo the rest when Navidrome answers**, wait for Navidrome, then choose
**Undo** on the same row in Activity. It restores the old tags without moving the files again.
For a single song or a batch, Undo reverses any cover changes made by that Apply before
restoring the tags. If a backup becomes unavailable, check Activity before trying again.

**When Navidrome doesn't answer,** the new tags are kept and the file stays where it is. The
result says so. Retry from **Review > More > Rename only…**. To move the files anyway, tick
**Move the files even if Navidrome doesn't answer** in the confirmation. Their plays can then be
lost.

**When you removed a duplicate of a song,** Navidrome keeps the removed file as missing, with the
same tags, and can give the song's plays to it. The confirmation counts such songs, and they stay
in place. Delete the removed files under **Missing files** in Navidrome first, then use
**Review > More > Rename only…**. Ticking the choice above moves them all the same.

**Rename only…** follows the same rule. It waits up to 30 seconds for Navidrome to read new tags of
the songs you rename, and renames nothing when it can't. **Artist names** writes the tags only and
leaves the new file names to **Rename only…**.

A file that moves in the same step as its tags still gets a warning. That happens when only
capital letters of its name change, when its name needs a number, or when its path is too long to
keep.

## WebM and MKV files the servers skip

Jellyfin, Emby and Navidrome, like Plex, don't add `.webm` files or audio-only `.mkv` files to a
music library; each adds the same file named `.mka` with every tag. Lidarr takes no Matroska
file at all. While one of these servers is enabled, its row in **Settings > Plex and media
servers > Other media servers** says so, and the Library shows how many such files it skips.

**Settings > Audio and formats > Formats and conversion > Matroska: rename audio-only WebM and
MKV to .mka** (off by default) proposes the `.mka` name for each audio-only file, in
**Tools > Files and sound > Files named as another format**. After you confirm a rename, the server
is told the old and new paths, as for any rename, and may list the renamed file as a new item.
Keep the setting off when a web browser plays your files directly: browsers play `.webm`, not
`.mka`. See [`.webm` and `.mkv` names media servers skip](scanning-and-the-library.md#webm-and-mkv-names-media-servers-skip).

## The Media servers tool

**Tools > Plex and players > Media servers** has a tab for each server, and each tab has its tasks:

| Tab | Tasks |
| --- | --- |
| **All servers** | **Overview** and **Refresh after writes** |
| **Kodi** | **Album covers**, **Playlists**, **Cached pictures** and **Clean library** |
| **JRiver** | **Playlist places** |

- **Overview** lists each server you set up, its last answer, how many changes wait for it and
  what you can do there. For Jellyfin and Emby the connection check and the last refresh
  have separate times. A failed check can follow an accepted request.
  **Check** tests each enabled connection, and Lidarr's tag settings. A
  problem that this test can't see, such as a failed scan, stays in its line. Each Kodi device
  has a line of its own. A missing credential can prevent the test from reaching a server.
- Every other task works the same way: choose what to check, choose **Check**, tick rows, then
  choose the button with the number, such as **Repair 12 entries…**. Its confirmation shows the
  exact change.
- A change without an Undo starts with nothing ticked. **Tick all** ticks the whole list.
  **Cached pictures** and **Clean library** have no Undo: their confirmation names every file or
  song and says so.
- Kodi's playlists, cached pictures and Clean, and JRiver's playlist places, are changed all at
  once or not at all. Their button stays off, with the reason beside it, until all rows are ticked.
- What changed since the check is left out of the change, and the tool says how much it left
  out. When the other program doesn't answer, the check fails and says so.
- A check says that nothing is to do only when it looked at everything you chose. A server or
  device without a clear answer, a folder or playlist it couldn't read, and songs in no shared
  folder are counted beside the result and named below it. **Show only what is left open** lists
  the rows among them.
- Saved covers and repaired Kodi entries leave the list at once. Kodi's Clean, its cached
  pictures and JRiver's repair run in Activity, so their list stays until you check again. The
  tool says when such a job is done, or what is left to look at.
- **Show** above the list narrows it, for example to the entries that can't be repaired. Select
  a row to see why it is there.
- The Kodi device you choose stays chosen while you go from one Kodi task to the next. **Every
  Kodi device** also stays chosen where a task offers it.
- Each task remembers its own last check. The Media servers row in Tools adds them up and names
  each task with something to do. It shows **OK** only after every task was checked for every
  server you set up. A check of one folder, or of one write, doesn't count for the rest. A server
  you add, or one that gets another address, counts as not checked until its next check.
- **Set up servers** opens the settings of these servers.
- When BeatNeat's background server does the writing, every task still works in this window. The
  server runs the longer checks and the changes, and **Stop** ends a check there too.
- When another program holds writing, a read-only window can still check everything except
  **Clean library** and **Cached pictures**, whose checks save the list for the next step. Those
  two, and every change, first ask to take over writing.

The search in Tools still finds the names used before 0.9.9. Kodi library, Kodi album covers, Kodi
playlists and JRiver playlists each open their task; Other media servers opens the Overview.
**Back** and **Forward** at the top of the window also return to the task you were on.

## Retry a refresh

Each automatic refresh starts with the verified write receipt. A file outside the configured
mappings stays out of the request. Review, filename and artwork writes, Full Auto, and Library
removal and restore can show a separate notice when a refresh needs attention. Automation
results include the server outcomes alongside the completed write.

1. Open **Tools > Plex and players > Media servers > All servers > Refresh after writes**.
2. Keep **Recent writes** or choose **One write** or **A folder**, then **Check**. Recent writes are up
   to 256 receipts from the past seven days. For one write, paste its receipt ID, or choose
   **Review media server refresh** on that write in **Activity**.
3. **Check** counts the receipts read. **Review** explains which ones had no verified changes
   or were outside shared folders. **Can be sent** lists writes in a folder your servers share.
   **In no server's folders** lists the rest. Select a write to see each server's last saved
   answer.
4. Tick the writes, then choose **Refresh servers after 3 writes** (the button shows your
   number). The question separates immediate requests from changes for JRiver and each
   named Kodi device. Those changes wait for a separate preview in Settings.
   Confirm once. A sent request cannot be
   recalled. The result separates accepted requests, waiting changes and failures.

Through the CLI, HTTP API or MCP, supply 1 to 256 exact IDs in `operation_ids`. An optional
absolute local `folder` limits the selected receipts to changes under that folder. Use
`media_servers.refresh.preview` to count them locally and `media_servers.refresh` to send.
Navidrome isn't part of these tools. Its scan follows every write by itself
([What the servers refresh](#what-the-servers-refresh)). To ask for one at once, choose **Scan
now** in the Navidrome settings or run `media_servers.navidrome.scan`.
The window shows the latest reply and the time spent waiting. **Stop waiting** leaves an
accepted scan running on Navidrome. After 60 seconds without confirmation BeatNeat stops
waiting for that scan. Changes stay pending until a completed scan is confirmed.
[Automation](../automation.md)

## Check for Lidarr retagging

Choose **Check Lidarr** under **Other media servers** after you save the connection. The app
reads Lidarr's tag-writing setting and configured root folders. For a supported write, it can
also check the mapped files after the write finishes. A warning requires a mapped overlap and a
confirmed mode that can change tags. You can run the same check with `media_servers.lidarr.check`.
[Lidarr API](https://lidarr.audio/docs/api/)

| Lidarr mode | Effect on your files |
| --- | --- |
| `no` | Tag writing is off. |
| `newFiles` | Lidarr can retag files imported through a download client or Manual Import. Manual Import can include music you already have. |
| `allFiles` | Lidarr can retag existing music the first time it imports those files. |
| `sync` | Lidarr can also rewrite tags in tracked files as its MusicBrainz metadata changes. |

The warning is advisory. Review Lidarr's settings on its server. An unavailable or unknown
reply leaves the check inconclusive.
[Servarr settings reference](https://github.com/Servarr/Wiki/blob/master/lidarr/settings.md#write-metadata-to-audio-files)

## JRiver Media Center

BeatNeat can check JRiver Media Center and copy its ratings, plays and last-played times.
Sending a field change requires a JRiver build verified on a real installation. MC 34.0.71 is
verified. On any other build, field changes wait until that build is verified.

- A moved or renamed file's JRiver entry is **pointed at the new file name**. It keeps its
  history, every JRiver field and its places in your JRiver playlists.
- When JRiver's Auto-Import already made a new entry, the rating and plays go to it.
- A rewritten file (never its folder) is read again, so JRiver reads its new tags; the values
  the write didn't set keep what JRiver holds.
- Removed files are only reported for now.

BeatNeat talks to JRiver through Media Network only. It never opens JRiver's library database. On a
JRiver version that was checked for it, two more changes are possible. Neither changes a music file:

- BeatNeat puts back JRiver's own value of a field that your write didn't set.
- If you choose so, it removes the old library entry of a duplicate that is gone.

**JRiver keeps every value your write didn't set.** BeatNeat never asks JRiver to read a
folder again. When a write changed a file's tags, JRiver reads that one file again, and BeatNeat puts back JRiver's own rating and every other value the write didn't set, such as a
genre you set only in JRiver. The preview names each file, and Undo writes back exactly what the
entry held before. Lyrics and comments with line breaks go back exactly. A JRiver value BeatNeat couldn't put back (a character it can't send, or a value too long for one request)
keeps the file from being read again, and the preview names it. A change BeatNeat can't
describe yet (artwork, a conversion, a repair) is reported, and JRiver reads it itself when
its Auto-Import runs. JRiver takes Rating from the
file's tags when it imports a folder, so a rating BeatNeat sets in JRiver can be replaced by
JRiver's own Auto-Import.

### Set up JRiver

1. In JRiver, open **Tools > Options > Media Network** and turn on **Use Media Network to share
   this library**. Add a user just for BeatNeat with full access. The separate **Everyone**
   setting can grant read-only access.
2. Check the JRiver build in **Test**. An update alone does not verify the file-safety option.
3. In JRiver's **Auto-Import**, set **Fix broken links** to **No** for the folders BeatNeat
   manages. Keep watching and **Update for external changes** on.
4. In BeatNeat, open **Settings > Plex and media servers > Other media servers**. Turn on
   **JRiver Media Center**.
5. Enter the address. On the same computer, use `http://127.0.0.1:52199`: it answers faster than
   `localhost`. On another computer, use its private address.
6. Choose **Change…** and enter the Media Network user and password together. If you used an
   earlier preview build, enter both again.
7. Choose **Folders…** and pair each BeatNeat folder with the same folder as JRiver sees it,
   for example `M:\Music` with `\\NAS\Music`. Or choose **Test**: it suggests a mapping from a
   few files JRiver names, and **Use this mapping** adds it.
8. Save the settings, then choose **Check JRiver**.

The operating system's credential store keeps the user and password together for that exact
JRiver address. BeatNeat sends them at log-in and keeps JRiver's session token in memory.
**Test** flags plain HTTP to another device, including a server entered by network name.

### Check JRiver

**Check JRiver** reads JRiver's library folder by folder and changes nothing. It reports:

- JRiver's version and whether field changes are verified for that build;
- the fields BeatNeat manages that JRiver saves in file tags, such as Genre;
- whether the connected account is read-only and whether **Everyone** can read;
- how many entries are in your mapped folders, how many match BeatNeat's files, the broken
  links, and the files JRiver lacks;
- when JRiver runs on this computer, the date of its newest library backup.

> [!WARNING]
> JRiver's "Update tags when file info changes" is on by default, and each field has its own
> "Save in file tags". When JRiver saves Genre or another field BeatNeat manages, an edit in
> JRiver rewrites your files. Take those fields out of "Save in file tags" in JRiver's **Manage
> Library Fields**, or turn the option off. Check JRiver tells you when your build omits the
> field flags. Check the global option in JRiver's **Tools > Options > General**.

When a folder exceeds JRiver's response limit, the Check looks up known files individually.
The results flag those folders because counts of remote-only entries and broken links can
be incomplete.

The Check, the copy of ratings and plays, and a long send are long jobs. Activity shows their
the entry count, percentage and time left. Activity gives you **Pause**, **Continue** and **Cancel**.

### When JRiver's changes are sent

**JRiver: Update mode** decides it:

- **On request** (the default until the check on a real JRiver install passes): the changes
  wait. Home shows "JRiver: N changes waiting". Choose **Send waiting changes…** in the JRiver
  row to preview just the waiting JRiver changes, then choose **Start**. If you continue a
  paused batch that originally included Kodi, its Kodi changes go ahead too.
- **With each Apply**: a verified JRiver build receives the changes after each verified write.
  A Duplicates removal never waits for JRiver: its changes join the waiting changes and go with
  the next send.

The exact preview lists each entry JRiver will receive: the file, the field, its value now and
its new value. When you send:

1. BeatNeat checks that the entry key still names the same mapped file and holds the
   previewed field values. A changed entry requires a fresh preview.
2. Its values are saved in BeatNeat's journal and read back.
3. A field change requires a verified build and sends JRiver's "don't touch the file" option.
4. The entry is read back to confirm the change.

Undo checks the entry key, file name and saved result before writing. It verifies every
restored history field, including last played. A file-name change can be undone once the file
is back at its old name.

When JRiver is closed, the file write still happens and JRiver's changes wait. They go at the
next write, on **Test**, or with the hourly retry. If the connection drops mid-batch, or JRiver
refuses the sign-in twice, the send pauses and says why ("JRiver didn't answer; Continue tries
again."). **Continue**, in Activity, on Home or in **Send waiting changes**, compares an
interrupted entry with the original backup and the intended result before deciding whether to
send anything.

### What a moved file's entry gets

**JRiver: Moved and renamed files**:

| Choice | Effect |
| --- | --- |
| Point the entry at the new file | The entry keeps its history and playlist places. The default. |
| Import the new file and carry its history | JRiver imports the new file alone; the new entry gets the old one's rating, plays and last-played time (once JRiver lists it). |
| Report only | Nothing is sent for moved files. |

**Keep a copy of ratings and plays** keeps a read-only copy of JRiver's history for your mapped
folders, daily at 03:00 by default. When JRiver's own entry is already gone, the carry takes the
history from the copy. **Copy ratings and plays now** refreshes it at once. The
[Genre explorer](genre-explorer.md)'s plays count reads the same copy, per program and in total.
The copy reports when large folders could only be read file by file. If the address, mappings
or inventory scope changes during a pause, start a fresh copy for the new scope.

**Request pace** sets how many requests a second go to JRiver: 20 by default. Lower it if JRiver
stutters during playback.

### Removed duplicate copies

When a duplicate removal moves a copy to the recovery folder or the Recycle Bin, its JRiver history
goes to the kept copy's entry. It follows your **Duplicate copies: user data** choices:

- **Off**: nothing is carried; the preview reports the copy.
- Otherwise the copy that receives it is the one **Duplicate copies: user data target** names,
  and the rating and plays merge as **Duplicate copies: ratings** and **Duplicate copies: play
  counts** say (by default the kept copy's own rating stays and the plays add up). The later
  last-played time wins.

The removal never reads JRiver or waits for it, under either update mode: its confirmation only
says "JRiver history will be carried to the kept copy." The removal's changes join the waiting
changes, so **Send waiting
changes…** shows each line: the kept copy, the field, its value now and its new value. Each field
goes in its own request with JRiver's "don't touch the file" option and is read back.

Several copies removed for one kept copy each add their history to it, and a removal is never
carried twice. When two of your folders map to one JRiver folder, so the removed and the kept
copy are one JRiver entry, nothing is carried and the entry stays.

When a copy's history can't be carried (JRiver's entry is already gone and the copy of ratings
and plays has none, or the kept copy's entry changed), Home's **JRiver** row becomes a Needs you
notice naming the files, for two weeks. It is a warning: the removal itself went ahead.

**JRiver: History to carry** adds your own JRiver fields:

| Choice | Effect |
| --- | --- |
| Rating, plays and last played | Only the history. The default. |
| Also my own JRiver fields | Also the fields named in **JRiver: My own fields**, each only into a field the receiving entry leaves empty. |

A field you name is written only when JRiver's own field list has it, marks it as a field you
made, and does not save it in file tags. JRiver's standard fields and tag fields are never
written; the preview says which names were refused and why. The same choice applies when a moved
file's history goes to a new entry.

> **A new JRiver field is saved in file tags by default.** Untick **Save in file tags** for it in
> JRiver's Manage Library Fields; until then BeatNeat refuses it.

Carrying your own fields is verified on JRiver MC 34.0.71: a field you made, not saved in tags,
written one field at a time with "Update tags when file info changes" on, left mp3, flac and m4a
files unchanged.

**JRiver: Old entries of removed copies** decides what becomes of the removed copy's old entry
once its history was carried and read back:

- **Keep it** (the default): the old entry stays in JRiver as a broken link.
- **Remove it after the history is carried**: JRiver's library delete removes the entry by its
  key, never with a mode that deletes or recycles a file. It is removed only when the copy went
  to the recovery folder (a copy in the Recycle Bin keeps its entry), its file is no longer at its
  old path, the entry still holds what the preview saw and no static playlist holds it. An
  entry whose history wasn't carried to the kept copy (the rules gave nothing from it, or it
  changed since its carry) always stays. Changes are bound to the JRiver library they were
  previewed in: with another library loaded, they aren't sent or undone.

> **Removing old entries is verified on JRiver MC 34.0.71.** There the delete removed the
> library entry only: no file changed, nothing went to the Recycle Bin. On any other build the
> step waits until a check on a real install verifies it: the preview lists it as waiting and
> nothing is removed.

Undo gives the kept copy its own history back. An old entry comes back once you restore the copy
to its folder (**Restore…** in Duplicates): JRiver reads the copy again (JRiver MC 34.0.71 brings
the old entry back with its plays and last played, and reads its rating from the file again) and
Undo makes sure it holds the old entry's history. While the copy
is still in recovery, the kept copy keeps the history it was given, so nothing is lost.

**Restoring a copy gives its history back.** When you restore a removed copy from Duplicates
(its **Undo**, or **Restore…**), JRiver reads the copy again, and the waiting changes give the
kept copy back exactly what the removal carried to it, so no play counts twice:

- **Plays**: the carried plays come off the kept copy. Plays it gathered since stay.
- **Rating, last played and your own fields**: each goes back to what the kept copy had before,
  but only while it still holds the carried value. A rating you changed since, or a last played
  time from playing it since, stays.
- **Playlist places**: the places the removal gave the kept copy in your static playlists go
  back to the restored copy, at the same positions, in each playlist that still holds
  exactly what the removal left. A playlist you changed since keeps the kept copy there.
- **What can't be reversed cleanly** stays as it is, and the preview says why in plain words.
- The restored copy's entry keeps, or gets back, the history it had. This works the same when
  **JRiver: Old entries of removed copies** is Keep.

It goes in the preview and confirmation like the other waiting changes, and its Undo puts back
exactly what it changed.

### JRiver playlists

A JRiver static playlist holds library entries, so a removed copy's old entry keeps its places
until they are given to a kept copy:

- **After a removal**, the waiting changes give each place of the removed copy's old entry to the
  kept copy (**Duplicate copies: playlist target**) at the same position, before the old entry
  can go. Where the playlist holds the kept copy already, the place goes instead: no playlist
  gets a second copy.
- **For past removals** (made while JRiver was off or not yet verified), open **Tools > Plex and players > Media servers > JRiver > Playlist places**. **Check** lists each place, the kept copy that takes it
  and the Smartlists. **Repair 12 places…** shows one confirmation and runs in Activity with
  "X of Y playlists done", the time left, Pause, Continue and Cancel. When it has ended, choose
  **Check** again: **Undo the repair…** then rebuilds each playlist exactly.
- **Show** narrows the list to the places that go **To the kept copy**, those **Dropped, held
  already**, and those that **Can't move**. The repair takes every place of the check together.
- **Check looks only at the removals since the last repair** by default, so it stays quick.
  Choose **Removals to check: All past removals** and check again to look at older ones too, for
  example a kept copy JRiver lacked at the last repair, or a playlist that was refused then.

Each playlist is read again just before its change; one that changed in JRiver since the preview
is refused, and a fresh preview is needed. Its full order is journaled and read back, then the
playlist is rebuilt with JRiver's Clear and AddFiles in the new order and read back. Undo rebuilds
it the same way from the journaled order, unless you changed it in JRiver since. The question
before Undo gives the date of the repair and names each playlist. **Activity** has one row for the
repair, with the same Undo.

**When a repair stops halfway,** for example because JRiver was closed, a playlist can be left
without some of its songs. BeatNeat knows which: the task names them above the list. Choose
**Continue the repair** to finish it, or **Undo the repair…** to put every playlist back as it was.
Both fill such a playlist again. The repair stays open until none of them is short of songs, and
until then no new check or change touches those playlists.

Home shows JRiver as **Waiting** for as long, also after you cancelled the repair.

This also holds when JRiver gets another address in the meantime. BeatNeat first makes sure that it
is still the same JRiver library: it has to list that playlist, and the songs of the repair. If it
can't tell, it changes nothing and says so: load that library in JRiver, or set its former address
in Settings, then choose **Continue the repair** or **Undo the repair…** again.

**Smartlists** are rules: they are listed and never read or edited. Smartlist rules aren't read;
check rules that name a folder yourself.

After a repair, an old entry no playlist holds goes back on the waiting changes. Under **JRiver:
Old entries of removed copies** = Remove, that separate, previewed step removes it.

> **Playlist edits are verified on JRiver MC 34.0.71.** There Clear and AddFiles kept a
> playlist's exact order (repeated entries included) and its ID, and no file changed. On any
> other build they wait until a check on a real install verifies it: the preview lists what would
> change and nothing is sent.

### JRiver versions

| Version | What BeatNeat does |
| --- | --- |
| MC 34 from the build with the "don't touch the file" option, MC 35, MC 36 | Everything above. Removing old entries and editing playlists wait until the exact build is verified. |
| A newer version | Reads and the Check run. Changes to its library wait, and Home says the version has not been tested. |
| An older MC 34 build | No field changes. Folders are imported, and history is reported, not carried. |

### HTTPS and JRiver's certificate

JRiver's HTTPS (port 52200) uses its own certificate, which no authority vouches for.

1. Enter the `https://` address and choose **Test**.
2. The Test shows the certificate's SHA-256 fingerprint, subject, dates and the names it was
   issued for. If it was issued for another name than the address, the dialog says so.
3. Compare the fingerprint with the one JRiver shows, then choose **Trust this certificate** and
   save.

BeatNeat pins that exact certificate. If it ever changes or expires, nothing is sent until you
test again and trust the new one. **Trusted certificate** shows and removes it. Plain HTTP stays
available on your own network.

## Kodi

BeatNeat keeps Kodi up to date when it renames, moves or rewrites files, so Kodi's ratings,
plays and last-played times stay with each file.

Kodi can't point a song at a moved file. At its next scan, a moved file becomes a new song with
no history. So BeatNeat does it:

- the preview saves the old song's rating, plays and last-played time in BeatNeat's journal;
- Kodi scans the new folder, and the old one with **Kodi: Scan the folders moved files left**;
- the new song gets its rating, plays and last-played time back.

A rewritten file keeps its path, so a scan of its folder is all Kodi needs. After a cover
write, Kodi's cached picture of that cover is dropped, so Kodi shows the new one.

BeatNeat talks to Kodi through its web server (JSON-RPC) only. It never opens Kodi's music
database, never sends a tag field and never anything that deletes a file. Kodi never writes
tags into music files itself.

### Set up Kodi

1. Kodi can be a normal install or a portable one (started with `-p`, keeping its settings
   beside the program). Either works the same for BeatNeat.
2. In Kodi, open **Settings > Services > Control** and turn on **Allow remote control via
   HTTP**. Keep **Require authentication** on. Set a user and a password just for BeatNeat;
   Kodi won't start its web server without a password. The port is 8080 unless you change it.
3. Leave **Allow remote control from applications on other systems** off, unless another
   program needs it. That port has no password, and BeatNeat never uses it.
4. In Kodi's **Settings > Media > Music**, keep **Update library on startup** off. BeatNeat
   asks Kodi to scan right after its own changes. A scan at start-up can drop a moved song's
   history before BeatNeat carries it.
5. In BeatNeat, open **Settings > Plex and media servers > Other media servers**. In the
   **Kodi** row choose **Add device…** and give the device a name, such as `Living room`.
6. Turn on **Enabled** and enter the address, such as `http://192.168.1.30:8080`. Enter the
   web-server user, then choose **Change…** to store its password.
7. Choose **Folders…** and pair each BeatNeat folder with the folder as Kodi names it, for
   example `M:\Music` with `smb://nas/Music/`. A computer running Kodi may name it by drive or
   network path instead. Or choose **Test**: it suggests a mapping from a few songs Kodi names,
   and **Use this mapping** adds it.
8. To keep Kodi's saved playlists up to date too, enter its playlist folder in **Playlist
   folder** (see [Kodi's playlist files](#kodis-playlist-files)).
9. Save the settings, then choose **Check Kodi**.

For several Kodi devices, add each one. The password is kept in the operating system's
credential store, for Kodi and that exact address. Kodi checks it on every request, so plain
HTTP to a TV box carries it unencrypted on your home network, and **Test** says so.

### Check Kodi

**Check Kodi** reads Kodi's songs in pages and changes nothing. It reports:

- Kodi's version, and whether BeatNeat has been tested with it;
- whether **Update library on startup** and **Allow remote control from applications on other
  systems** are on;
- whether the device shares its library with an earlier device in Settings;
- each music source as this computer sees it: its folder here, and whether its songs
  are on disk. Kodi 22 doesn't let BeatNeat look into its folders, and the Check says
  so; a folder Kodi won't list is never called out of reach. A source whose folder isn't
  reachable here, or none of whose songs is on disk, looks missing, and so does a source
  with songs that Kodi's own library no longer knows;
- how many songs match BeatNeat's files, the songs whose files are gone, the songs outside
  your mapped folders and the library files Kodi lacks;
- whether **Playlist folder** is set, can be reached from this computer and has playlists. It
  says the folder can't be reached only when it knows: when BeatNeat may not read it, or
  can't tell, it says that instead.

### When Kodi's changes are sent

**Kodi: Update mode** works as JRiver's does: **On request** (the default until the check on a
real Kodi install passes) keeps them waiting until **Send waiting changes…** shows the exact
preview. **With each Apply** sends them after each verified write once the Kodi version and
JSON-RPC interface have passed a real-install check; a Duplicates removal's changes still only
join the waiting changes. One preview covers JRiver and every Kodi device.

When you send:

1. Each old song still in Kodi is read again. If its rating or plays changed since the preview,
   nothing is sent and you preview again.
2. Each scan waits until Kodi is not scanning, because a scan request stops Kodi's own scan. BeatNeat then waits for its scan to finish.
3. The new song's values are saved in the journal and read back, its rating, plays and last
   played are set, and the song is read back.
4. Kodi drops cached pictures so it can show replacements. A new folder picture needs a
   folder scan. See [Save a shared album cover](#save-a-shared-album-cover).

Undo gives each changed song its saved values back, unless you changed it in Kodi since. When
Kodi is closed or busy, the changes wait. The same Activity controls handle JRiver and Kodi
sends. **Continue** uses the approved preview and picks up at the first unfinished line.
If Kodi or JRiver refused a change or a request failed before the pause, the final result
still shows that the update was partial.
**Cancel** asks before discarding the unsent lines. When the job says **Cancelled**, those
lines have left the waiting list. The receipt shows how many were sent, how many were left,
and any entries that still need verification. Journaled changes remain available for Undo.

| Setting | Choices |
| --- | --- |
| Kodi: Ratings and plays after a rename | Carry them to the new song (default), or Off |
| Kodi: Write ratings to | User rating (default: your own rating), or Rating |
| Kodi: Scan the folders moved files left | On (default), or Off |
| Kodi: Refresh cached covers | On (default), or Off |
| Kodi: Clean the library | On request (default), or Never |

Ratings use Kodi's 1 to 10 scale. One star equals two points, and an odd value shows as the
nearest star, a half rounding up: 7 is 4 stars. A new song's own rating from its tags wins over
the carried one; plays are added.

### Kodi's playlist files

Kodi's remote control changes only what is playing now, never a saved playlist. Kodi keeps
its saved music playlists as `.m3u8` files (older versions `.m3u`) in its `playlists\music`
folder, so BeatNeat
edits those files, as it edits the playlist files in your library folders (**Update playlist
files when BeatNeat moves or removes files**).

1. Find the folder:
   - for Kodi on Windows, `%APPDATA%\Kodi\userdata\playlists\music`. The Microsoft Store build
     keeps it under its package's `LocalCache\Roaming\Kodi` folder instead;
   - for a LibreELEC box, its shared **Userdata** folder, such as
     `\\libreelec\Userdata\playlists\music`.
2. In the **Kodi** row, choose the device, enter the folder in **Playlist folder** or choose
   **Browse…**, and save the settings.

From then on, every change that rewrites playlist entries rewrites Kodi's too: a rename, a
move, a conversion and a duplicate removal, whose removed copy's places go to the copy you
keep. The preview lists each changed line, the playlist is backed up first, and Undo or a
restore puts its exact bytes back.

- **Kodi's own form.** Each entry is read as Kodi names the file, through the device's
  **Folders…**: `smb://nas/Music/A/01.mp3` on a TV box, or `D:\Music\A\01.mp3` on a computer.
  A changed entry keeps Kodi's prefix as it was spelled, its separators and the case of the
  folders the change leaves alone. Every other byte, the `#EXTINF` lines included, stays as it
  was.
- **An entry with a password.** A playlist that holds an entry whose address has a user name
  and password, such as `smb://user:password@nas/…`, is never changed or copied, since its
  backup would copy the password, and the entry is never shown. When a change would touch
  that playlist, the preview names it: change the entry in Kodi.
- **An entry outside the device's folders** is left alone. The preview names its playlist when
  the entry may be the changed file.
- **Smart playlists** (`.xsp`) are never edited. When a rule names a folder or a file name that
  a change moves, such as a `path` rule, the preview says so, so you can change the rule in
  Kodi.
- **Blank or not reachable.** With **Playlist folder** blank, or when the folder can't be
  reached (a TV box that is off), nothing is read or written. The preview says that Kodi's
  playlist files weren't checked, and why. The change still goes ahead; the line needs no
  confirmation. With **Apply changes immediately** on, the line alone doesn't open the Apply,
  Bulk Apply or Rename confirmation: Review's progress line and the Apply's line in Activity say it,
  or the rename's finished status. A playlist file in the folder that can't be read still asks
  for **Leave these playlists unchanged**.

To undo a change, the folder must still be that device's **Playlist folder**.

**Extra data on Windows.** Another program can attach extra data to a playlist, cover,
artist picture or NFO file. If BeatNeat can't include that data in its backup, it leaves the
file in place and names it. Save a complete copy with the other program before trying
again. Empty streams and the download marker a browser adds don't block a change.
Those streams may be absent after Undo.

### Save a shared album cover

Use a JPEG already saved with a Review approval. The track must belong to a single album
in a folder mapped to the selected Kodi device. Choose full-file backups and a recovery
folder outside the Library first. Kodi can be offline.

1. In **Settings > Media servers > Kodi**, choose the saved device and select
   **Check saved covers**. Open **Tools > Plex and players > Media servers > Kodi > Album covers**, choose the
   same device and choose **Check**. Both checks show how many folders have
   been checked and estimate the time left. Choose **Cancel** to end the check without
   changing any files. The check uses the tags from the last scan. If a song's size
   or date has changed, scan its folder again before saving a picture.
2. Check the album, source track and destination. A new cover normally uses `folder.jpg`.
   Kodi 22 shows `folder.jpg`, `cover.jpg` and `cover.jpeg`. The first letter can
   be a capital and the extension can be uppercase. A replacement keeps the exact
   name. Other players using the same folder can see the change.

   - Kodi ignores `COVER.JPG`, `COVER.JPEG`, `folder.jpeg` and `front.jpg`.
     If `folder.jpg` is free, the check offers to save it beside the ignored
     picture. The original stays as it is.
   - If Kodi ignores `FOLDER.JPG` and it occupies the usual name, BeatNeat offers
     `cover.jpg` beside it. If both names are taken, the check explains why it
     cannot save a new picture. It leaves both files alone.
   - You can replace an existing `thumb.jpg` after comparing both pictures.
     BeatNeat leaves PNG files, competing covers and conflicting choices untouched.

   Matching bytes need no write. A read-only picture must be made writable before
   replacement. On Windows, Undo restores the original picture's Hidden and System
   attributes.
3. New covers are ticked: save them together. The confirmation names the covers it leaves out
   because their folder changed since the check. A replacement starts without a tick. Choose
   **To replace**, tick just that album and compare both pictures and sizes in the
   confirmation. **Can't be saved** lists the folders BeatNeat leaves alone; select one to see
   why.
   The audio files stay unchanged.

   New pictures saved together share one **Activity** row. If you stop after 3 of 5
   pictures, **Undo 3 pictures…** checks those 3. The
   [Undo preview](activity-undo-and-recovery.md#undo-album-pictures) lists the matching
   files and explains which pictures it will leave alone. If one picture changed,
   **Undo 2 pictures** moves just the other 2 into the recovery folder. To undo one file,
   open the row and choose **Undo this picture…**. Replacements and older saves keep
   their individual Undo.

   You can pause between local writes. Continue checks the confirmation again.
   If it expires or you cancel, review the remaining folders before starting again.
4. For **new pictures**, stay in **Album covers** and choose **More > Scan saved
   folders in Kodi…**. Check the device and folders, then choose **Scan folders**. If you
   stopped a save early, the list includes only the pictures already saved and verified.
   BeatNeat waits until Kodi is ready and asks for one folder at a time. Follow progress
   or pause in **Activity**. BeatNeat reports a finished scan only after Kodi reports
   scanning and then returns to idle. If a scan finishes too quickly to see, check the
   folders in Kodi. The covers keep their own Undo.
5. For a **replacement**, choose the task **Cached pictures** and enter the folder. The
   confirmation lists the files whose pictures Kodi forgets. There is no Undo: Kodi reads the
   files again the next time it shows them. A refresh alone won't show a newly added picture.

Saving works even when Kodi is offline. The pictures stay in their folders if a scan
cannot start or you cancel it. For a new picture saved earlier, you can also use
**Update library** in Kodi.

**Undo** checks the picture still matches the receipt. It moves a newly created cover
to the recovery folder or brings the previous picture back from its verified backup. After
Undo, refresh the cached covers to clear the removed picture or show the restored one.
To see a picture embedded in a song again, scan the folder in Kodi.

For artist pictures, open [Artist images](review-and-apply.md#artist-images) and
choose **Kodi artist picture**. Select a JPEG to save as `artist.jpg` in the mapped
artist folder. Kodi ignores `artist-poster.jpg` and `artist-poster.png`. Both stay
where they are.

If power fails during replacement, the old picture may have been retired just before the
new one took its place. The folder can temporarily have no picture. Start BeatNeat
again to run recovery, then check the album in **Activity**. Recovery leaves any picture
that arrived in the meantime in place and keeps the verified backup for inspection.
Choose [Settle this](activity-undo-and-recovery.md#settle-a-folder-file) to compare the
picture in the folder with the earlier one. If the drive is unavailable, reconnect it
and choose **Try again now** in Home.

If you need to [go back to 0.8.67](../beatneat-upgrade.md#going-back), keep the verified
database backup you made before updating. Even a group preview creates a record that
0.8.67 cannot read. Undo keeps that record. BeatNeat refuses a database downgrade that
would discard it. Versions before 0.8.67 also require the album picture and folder
choice journals to be empty for a downgrade.

### Repair saved Kodi playlists

Use **Settings > Media servers > Kodi > Check saved playlists** to check the selected saved
device. Open **Tools > Plex and players > Media servers > Kodi > Playlists**, choose the same device and choose
**Check** to see each proposed replacement and each unresolved entry. The check uses the saved **Playlist folder** and **Folders…** mappings and can run while Kodi is offline.

A replacement needs one current library file proved by the exact old path in inventory
history. Check ambiguous or unmapped entries and smart playlists in Kodi. BeatNeat leaves
those entries as they are and skips a playlist containing a credential-bearing entry.
If a name now belongs to a different song, BeatNeat warns you only for playlists last
saved before the earlier song left that name. Check the line and the earlier song's
new name in Kodi. BeatNeat leaves that line unchanged.

Leave every proposed replacement ticked and choose **Repair 12 entries…** to confirm that exact
check. The button is off while one of them isn't ticked.
BeatNeat reads the playlists again, keeps verified copies in the recovery folder, and
preserves the other entries, comments, encoding and line endings. **Undo the repair…**
restores the original bytes from the repair's receipt. You can also open the repair in
**Activity** to find its Undo. If the repair or Undo result is unavailable, check **Activity**
before trying again. If a playlist has changed since the check or the repair, check it again
before proceeding.

If power fails while BeatNeat replaces a playlist, the next start can put the original
back in the empty place. A file saved there since is left alone. If the folder is
disconnected, Home and the **Playlists** task name the waiting list. Choose
**Open Activity** to see the change. Reconnect the folder and choose **Try again now**
on Home.

### Several Kodi devices on one library

Kodi devices can share one MySQL or MariaDB music library. BeatNeat recognises a shared
library by its contents. Scans, ratings and plays go through the first such device in Settings
only, so plays are never added twice. Each device still gets its own cover refresh, because
each keeps its own cache. While the first device does not answer, the others' changes wait.

### Kodi's Clean

Kodi's Clean removes every song whose file it can't find, with its ratings and plays. It never
runs on its own.

> **Clean can remove more than the songs listed.** Kodi looks for the files itself when Clean runs.
> It also removes songs that went missing since the check, and every song on a share that Kodi
> can't reach then. BeatNeat saves the ratings and plays of the listed songs only. Before you
> confirm, make sure every share is on and that Kodi can play a song from each.

1. Open **Tools > Plex and players > Media servers > Kodi > Clean library** and choose the device.
2. Choose **Check**. BeatNeat looks for the current names in the same history it uses for
   playlist repair. It also checks the same folder for names that differ only in spaces or
   punctuation. It lists possible new paths separately from files it couldn't find.
   **Clean stays off if there is a possible rename.** Use **Update library** in Kodi first,
   then check again. Check the ratings and plays before removing any old entries.
   If Clean can run, you see each song it would remove and what the journal keeps.
   Nothing is ticked yet.
3. If whole folders are gone, the task names them above the list, each with its number of songs.
   BeatNeat can't tell a deleted folder from a drive that is off. Connect the drive and check
   again, or tick **These folders were really deleted**. Every new check asks this again.
4. Review the songs, then choose **Tick all**. Clean applies to the whole library on that
   device: a single song can't be left out, so the button is off until all are ticked.
5. Choose **Remove 41 songs from Kodi…** (the button shows your number; it is red because
   nothing undoes a Clean). The confirmation names the device, the total and every song.
   Removing the songs also removes their ratings and plays in Kodi. The button
   stays off until you tick **I understand that Kodi's Clean has no Undo**. Cancel to leave
   Kodi unchanged.
6. If you confirm, Activity shows progress with **Pause**, **Continue** and **Cancel**. The task
   says how the Clean ended. Activity keeps a row with the number of songs Kodi removed.

A folder counts as gone when Kodi lists 20 or more songs in it and none is on disk. The task names
the five largest and says how many more there are. Smaller folders are counted with their songs, such
as "and 40 smaller folders (480 songs)": **Show the smaller folders** lists them, and the
confirmation has the whole list too.

Clean is refused, with the reason, in these cases:

- A mapped folder is not reachable on this computer.
- A folder could not be read, for example because access was denied or the drive didn't answer in
  time. Only a clear "not found" counts as deleted. The reason names the folder.
- A mapped folder or a Kodi music source looks missing: none of its songs is on disk, or more than
  half of them are gone and that is at least 20 songs. A share that is off looks just like that.
  Turn it on and check again. If you really removed that much, remove the songs in Kodi itself.
- Kodi's own library no longer knows a source that has songs.
- Kodi lists songs outside your mapped folders.

Before it is sent, everything is checked again and the listed songs' ratings and plays are saved in
the journal. Kodi may still be scanning then, and BeatNeat waits for it. As soon as Kodi is free,
BeatNeat looks at the folders and the songs once more. If a drive went off or the songs differ,
it sends nothing, says why and asks you to check again. That last look takes seconds, and up to
about a minute in a library of 190,000 songs on a slow network drive.

Afterwards BeatNeat counts the songs Kodi still lists, and
says so if Kodi removed more than the preview showed (a share only Kodi couldn't reach). Kodi
can't put removed songs back, so Clean has no Undo.

The task **Cached pictures** lists and drops the pictures Kodi keeps of one folder, so Kodi
can show a replacement. Tick them all first: a part of them can't be sent. With **Every Kodi
device**, a device that doesn't answer, refuses the password or doesn't share the folder is named,
and the pictures of the others are listed. If you
added a new picture, [scan its folder](#save-a-shared-album-cover) even when Kodi reports no
cached covers.

### Removed duplicates in Kodi

When Duplicates removes a copy, the waiting changes give its Kodi rating, plays and
last-played time to the copy you keep, as **Duplicate copies: user data** and its target,
ratings and play counts say. Duplicates never waits for Kodi, under either update mode, scans
included. Kodi's remote control can't
remove one song, so the removed copy's song stays until **Clean library** removes the
songs whose files are gone. When Kodi doesn't list the kept copy yet, BeatNeat scans its
folder first (and, when Kodi skips that scan, the folder above it, inside your mapped
folder: the preview names that scan, and it goes at most once per send); if Kodi still doesn't
list it, the change waits and goes once it does.

When Duplicates restores the copy, the kept copy gives back exactly what it received: the
carried plays come off (plays since stay), and its rating and last played go back where
they still hold the carried value. Kodi can't clear a last-played time, so a kept copy
that had none keeps the carried one. Undo restores exactly what each line changed, and
never takes the history off the kept copy while the removed copy's song is gone and the
copy is still in recovery.

Kodi keeps one song for two files with the same tags (album, disc, track and title), at
whichever path it scanned last, often an MP3 and a FLAC of the same track, and it clears the
song's rating, plays and last played each time a scan moves it. Then the copies share one
song and one history: when BeatNeat's scan moves the song, it puts that history back, and
plays are never counted twice. A restore of such a copy, or of one whose tags match the copy
you kept, gives nothing back and doesn't scan its folder, which would move Kodi's one song
away from the copy you kept and clear it.

### Kodi versions

| Kodi | Interface | What BeatNeat does |
| --- | --- | --- |
| 19 Matrix, 20 Nexus, 21 Omega, 22 Piers | 12 and 13 | Everything above. |
| A newer version | 14 or later | Reads and the Check run. Changes to its library, scans included, wait, and Home says the version has not been tested. |
| 18 Leia or older | 11 or earlier | Reads only. |

For HTTPS, Kodi needs a certificate you give it. **Test** shows its fingerprint and offers
**Trust this certificate**, as for JRiver.

## See also

- [Plex](plex.md) covers Plex synchronization and repair.
- [Activity, Undo and recovery](activity-undo-and-recovery.md) explains write receipts and Undo.
- [Media server integration reference](../developer-reference/media-servers.md) covers scope and transport details.
